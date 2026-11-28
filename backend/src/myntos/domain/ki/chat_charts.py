"""Analyse-backed chart directives, streaming filter, and live hydration for KI chat.

KI chat reuses the exact same deterministic chart pipeline as ``/analyse/``
(:mod:`myntos.domain.analyse.datasets` and :mod:`myntos.domain.analyse.charts`).
The model never invents chart numbers, colours, or SVG markup: it emits a
fenced ````diagram```` block naming a dataset, view, and period from the live
dataset registry, and the backend validates the request and computes every
figure straight from the company's books (docs/analyse.md rules 2, 10, 11).

Stored messages keep only the compact validated :class:`ChatChartRequest`
specs in ``ki_chat_message.charts`` (matching ``ki_report.body``). Every API
read hydrates them live from the ledger so numbers stay exact and datasets
requiring KI tags are automatically omitted if KI is later switched off.
"""

from __future__ import annotations

import calendar
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from myntos.domain.analyse import datasets, figures
from myntos.domain.analyse.charts import (
    MAX_BAR_SLICES,
    MAX_DONUT_SLICES,
    MAX_STACKED_SERIES,
    Chart,
    ChartView,
)
from myntos.domain.analyse.errors import (
    ChartRequestError,
    InvalidAnalysisPeriodError,
    UnknownDatasetError,
)
from myntos.domain.ki.errors import KiTurnedOffError
from myntos.domain.ledger.models import Company

#: Maximum charts accepted from a single assistant answer, bounding DB work.
MAX_CHARTS_PER_MESSAGE = 4

_OPEN_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*diagram[ \t]*$", re.IGNORECASE)
_YEAR_RE = re.compile(r"^(20\d{2})$")
_YEAR_MONTH_RE = re.compile(r"^(20\d{2})-(0[1-9]|1[0-2])$")


class ChatChartRequest(BaseModel):
    """One validated chart request stored on ``ki_chat_message.charts``."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    datasett: str = Field(min_length=1)
    visning: ChartView
    fra: date
    til: date
    sammenlign: bool = True
    topp: int = datasets.TOPP_DEFAULT

    def dedupe_key(self) -> tuple[str, ChartView, date, date, bool, int]:
        return (self.datasett, self.visning, self.fra, self.til, self.sammenlign, self.topp)


def trailing_12_months(today: date) -> figures.Period:
    """From the 1st of the month 11 months ago through ``today`` (12 calendar months)."""
    year = today.year
    month = today.month - 11
    while month <= 0:
        month += 12
        year -= 1
    return figures.Period(date(year, month, 1), today)


def dataset_menu(*, ki_enabled: bool, has_hva_tags: bool) -> str:
    """Live menu of Analyse datasets the chat model may ask to draw.

    Datasets marked ``needs_tags`` are offered only when KI is on *and* the
    company already has tagged vouchers, so the model does not draw an all-unread
    «Ikke lest ennå» donut before ``/analyse/`` has read the books.
    """
    lines = ["Tilgjengelige diagrammer (datasett | visninger | parametere | innhold):"]
    for ds in datasets.DATASETS:
        if ds.needs_tags and not (ki_enabled and has_hva_tags):
            continue
        views = ", ".join(ds.views)
        param_names = ", ".join(p.name for p in ds.parameters)
        lines.append(f"- {ds.name} | {views} | {param_names} | {ds.label}: {ds.description}")
    return "\n".join(lines)


def _extract_json_dict(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def _parse_date(value: object, *, is_end: bool) -> date | None:
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    try:
        return date.fromisoformat(cleaned)
    except ValueError:
        pass
    ym = _YEAR_MONTH_RE.match(cleaned)
    if ym:
        year, month = int(ym.group(1)), int(ym.group(2))
        day = calendar.monthrange(year, month)[1] if is_end else 1
        return date(year, month, day)
    yr = _YEAR_RE.match(cleaned)
    if yr:
        year = int(yr.group(1))
        return date(year, 12, 31) if is_end else date(year, 1, 1)
    return None


def _parse_bool(value: object, *, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "ja", "1", "yes"):
            return True
        if lowered in ("false", "nei", "0", "no"):
            return False
    return default


def _clamp_topp(value: object, *, dataset_name: str, view: ChartView) -> int:
    parsed = datasets.TOPP_DEFAULT
    if isinstance(value, int) and not isinstance(value, bool):
        parsed = value
    elif isinstance(value, str) and value.strip().isdigit():
        parsed = int(value.strip())

    if dataset_name == "hva_per_maned":
        max_topp = MAX_STACKED_SERIES - 1
    elif view == "smultring":
        max_topp = MAX_DONUT_SLICES - 1
    elif view == "stolper":
        max_topp = MAX_BAR_SLICES - 1
    else:
        max_topp = datasets.TOPP_MAX

    return max(datasets.TOPP_MIN, min(parsed, max_topp))


def _resolve_period(obj: dict[str, Any], *, today: date) -> figures.Period | None:
    raw_fra = obj.get("fra") if "fra" in obj else obj.get("from")
    raw_til = obj.get("til") if "til" in obj else obj.get("to")

    fra = _parse_date(raw_fra, is_end=False)
    til = _parse_date(raw_til, is_end=True)

    # Reject explicit unparseable date strings rather than silently drawing the wrong period.
    if raw_fra is not None and str(raw_fra).strip() != "" and fra is None:
        return None
    if raw_til is not None and str(raw_til).strip() != "" and til is None:
        return None

    if fra is None and til is None:
        raw_period = obj.get("periode") if "periode" in obj else obj.get("period")
        if isinstance(raw_period, str):
            norm = raw_period.strip().lower().replace("_", "-")
            if norm in ("siste-12", "siste-12-maneder", "siste-12-måneder", "last-12"):
                return trailing_12_months(today)
            if norm in ("i-fjor", "forrige-ar", "forrige-år", "last-year"):
                last_year = today.year - 1
                return figures.Period(date(last_year, 1, 1), date(last_year, 12, 31))
            yr = _YEAR_RE.match(norm)
            if yr:
                year = int(yr.group(1))
                end = today if year == today.year else date(year, 12, 31)
                return figures.Period(date(year, 1, 1), end)
        return figures.Period(date(today.year, 1, 1), today)

    end = til or today
    start = fra or date(end.year, 1, 1)
    try:
        return figures.period(start, end)
    except InvalidAnalysisPeriodError:
        return None


def parse_chart_request(raw: str, *, today: date, ki_enabled: bool) -> ChatChartRequest | None:
    """Validate one ````diagram```` block into a :class:`ChatChartRequest`, or ``None``."""
    obj = _extract_json_dict(raw)
    if obj is None:
        return None

    raw_name = obj.get("datasett") if "datasett" in obj else obj.get("dataset")
    if not isinstance(raw_name, str):
        return None
    name = raw_name.strip()
    ds = datasets.REGISTRY.get(name)
    if ds is None:
        return None
    if ds.needs_tags and not ki_enabled:
        return None

    raw_view = obj.get("visning") if "visning" in obj else obj.get("view")
    view: ChartView = ds.views[0]
    if isinstance(raw_view, str):
        candidate = raw_view.strip().lower()
        for allowed in ds.views:
            if candidate == allowed:
                view = allowed
                break

    period = _resolve_period(obj, today=today)
    if period is None:
        return None

    raw_compare = obj.get("sammenlign") if "sammenlign" in obj else obj.get("compare")
    sammenlign = _parse_bool(raw_compare, default=True)

    raw_topp = obj.get("topp") if "topp" in obj else obj.get("top")
    topp = _clamp_topp(raw_topp, dataset_name=ds.name, view=view)

    return ChatChartRequest(
        datasett=ds.name,
        visning=view,
        fra=period.fra,
        til=period.til,
        sammenlign=sammenlign,
        topp=topp,
    )


def _could_be_opening_fence(prefix: str) -> bool:
    """Whether a line prefix (no newline yet) can still grow into ```` ```diagram ````."""
    idx = 0
    length = len(prefix)
    while idx < length and idx < 3 and prefix[idx] == " ":
        idx += 1
    if idx == length:
        return True
    fence_char = prefix[idx]
    if fence_char not in ("`", "~"):
        return False
    fence_start = idx
    while idx < length and prefix[idx] == fence_char:
        idx += 1
    fence_len = idx - fence_start
    if idx == length:
        return True
    if fence_len < 3:
        return False
    while idx < length and prefix[idx] in (" ", "\t"):
        idx += 1
    if idx == length:
        return True
    rest = prefix[idx:]
    target = "diagram"
    if len(rest) <= len(target):
        return target.startswith(rest.lower())
    if rest[: len(target)].lower() != target:
        return False
    return all(ch in (" ", "\t") for ch in rest[len(target) :])


def _is_closing_fence(line: str, *, fence_char: str, fence_len: int) -> bool:
    stripped = line.rstrip("\r")
    idx = 0
    length = len(stripped)
    while idx < length and idx < 3 and stripped[idx] == " ":
        idx += 1
    start = idx
    while idx < length and stripped[idx] == fence_char:
        idx += 1
    if idx - start < fence_len:
        return False
    return all(ch in (" ", "\t") for ch in stripped[idx:])


@dataclass(frozen=True)
class StreamStep:
    """Text safe to emit as SSE ``delta`` and any raw ````diagram```` blocks just closed."""

    text: str
    diagram_blocks: tuple[str, ...] = ()


class ChartStreamFilter:
    """Separates fenced ````diagram```` blocks from streamed markdown with minimal buffering.

    Normal prose tokens pass through immediately without waiting for newlines.
    Only a line starting with up to three spaces followed by backticks or tildes
    is buffered until it either opens a ````diagram```` block or proves to be
    ordinary text / another code block (such as ```` ```json ```` or inline
    ```` `6300` ````), in which case it flushes immediately.
    """

    def __init__(self) -> None:
        self._at_line_start = True
        self._pending = ""
        self._in_diagram = False
        self._fence_char = ""
        self._fence_len = 0
        self._diagram_lines: list[str] = []
        self._diagram_current_line = ""

    def feed(self, chunk: str) -> StreamStep:
        if not chunk:
            return StreamStep(text="")
        out: list[str] = []
        blocks: list[str] = []
        i = 0
        n = len(chunk)

        while i < n:
            if self._in_diagram:
                nl = chunk.find("\n", i)
                if nl == -1:
                    self._diagram_current_line += chunk[i:]
                    break
                self._diagram_current_line += chunk[i:nl]
                line = self._diagram_current_line
                self._diagram_current_line = ""
                i = nl + 1
                if _is_closing_fence(line, fence_char=self._fence_char, fence_len=self._fence_len):
                    blocks.append("\n".join(self._diagram_lines))
                    self._diagram_lines = []
                    self._in_diagram = False
                    self._fence_char = ""
                    self._fence_len = 0
                    self._at_line_start = True
                else:
                    self._diagram_lines.append(line.rstrip("\r"))
                continue

            if not self._at_line_start:
                nl = chunk.find("\n", i)
                if nl == -1:
                    out.append(chunk[i:])
                    break
                out.append(chunk[i : nl + 1])
                self._at_line_start = True
                i = nl + 1
                continue

            ch = chunk[i]
            i += 1
            if ch == "\n":
                match = _OPEN_FENCE_RE.match(self._pending.rstrip("\r"))
                if match is not None:
                    fence = match.group(1)
                    self._in_diagram = True
                    self._fence_char = fence[0]
                    self._fence_len = len(fence)
                    self._diagram_lines = []
                    self._diagram_current_line = ""
                    self._pending = ""
                else:
                    out.append(self._pending + "\n")
                    self._pending = ""
                    self._at_line_start = True
                continue

            self._pending += ch
            if not _could_be_opening_fence(self._pending.rstrip("\r")):
                out.append(self._pending)
                self._pending = ""
                self._at_line_start = False

        return StreamStep(text="".join(out), diagram_blocks=tuple(blocks))

    def finish(self) -> StreamStep:
        out: list[str] = []
        blocks: list[str] = []
        if self._in_diagram:
            if self._diagram_current_line:
                if _is_closing_fence(
                    self._diagram_current_line,
                    fence_char=self._fence_char,
                    fence_len=self._fence_len,
                ):
                    blocks.append("\n".join(self._diagram_lines))
                else:
                    self._diagram_lines.append(self._diagram_current_line.rstrip("\r"))
                    blocks.append("\n".join(self._diagram_lines))
            elif self._diagram_lines:
                blocks.append("\n".join(self._diagram_lines))
            self._diagram_lines = []
            self._diagram_current_line = ""
            self._in_diagram = False
        elif self._pending:
            if _OPEN_FENCE_RE.match(self._pending.rstrip("\r")) is None:
                out.append(self._pending)
            self._pending = ""
        self._at_line_start = True
        return StreamStep(text="".join(out), diagram_blocks=tuple(blocks))


def clean_markdown(text: str) -> str:
    """Tidy whitespace left behind after removing ````diagram```` blocks."""
    collapsed = re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n"))
    return collapsed.strip()


def extract_charts(
    raw_answer: str, *, today: date, ki_enabled: bool
) -> tuple[str, list[ChatChartRequest]]:
    """Strip ````diagram```` blocks from ``raw_answer`` and return clean text + validated specs."""
    stream_filter = ChartStreamFilter()
    step = stream_filter.feed(raw_answer)
    tail = stream_filter.finish()
    text = clean_markdown(step.text + tail.text)
    raw_blocks = (*step.diagram_blocks, *tail.diagram_blocks)

    specs: list[ChatChartRequest] = []
    seen: set[tuple[str, ChartView, date, date, bool, int]] = set()
    for block in raw_blocks:
        if len(specs) >= MAX_CHARTS_PER_MESSAGE:
            break
        parsed = parse_chart_request(block, today=today, ki_enabled=ki_enabled)
        if parsed is None:
            continue
        key = parsed.dedupe_key()
        if key in seen:
            continue
        seen.add(key)
        specs.append(parsed)
    return text, specs


async def build_chart(
    db: AsyncSession,
    company: Company,
    spec: ChatChartRequest,
    *,
    chart_id: str | None = None,
) -> Chart | None:
    """Build one live :class:`Chart` from the books via the Analyse dataset registry."""
    try:
        ds = datasets.get(spec.datasett)
        periode = figures.period(spec.fra, spec.til)
        built = await ds.chart(
            db,
            company,
            datasets.Params(
                periode=periode,
                sammenlign=spec.sammenlign,
                topp=spec.topp,
                view=spec.visning,
            ),
        )
    except (UnknownDatasetError, ChartRequestError, InvalidAnalysisPeriodError, KiTurnedOffError):
        return None
    if chart_id is not None:
        return built.model_copy(update={"id": chart_id})
    return built


async def hydrate_charts(
    db: AsyncSession,
    company: Company,
    raw_specs: Sequence[ChatChartRequest | dict[str, Any]],
    *,
    id_prefix: str,
) -> list[tuple[ChatChartRequest, Chart]]:
    """Hydrate stored or newly parsed chart specs into live :class:`Chart` objects."""
    pairs: list[tuple[ChatChartRequest, Chart]] = []
    for raw in raw_specs:
        if len(pairs) >= MAX_CHARTS_PER_MESSAGE:
            break
        if isinstance(raw, ChatChartRequest):
            spec = raw
        elif isinstance(raw, dict):
            try:
                spec = ChatChartRequest.model_validate(raw)
            except ValidationError:
                continue
        else:
            continue
        chart = await build_chart(
            db,
            company,
            spec,
            chart_id=f"{id_prefix}-{len(pairs)}-{spec.datasett}",
        )
        if chart is not None:
            pairs.append((spec, chart))
    return pairs


def history_summary(raw_specs: Sequence[Any]) -> str:
    """Compact one-line summary of charts shown in a prior turn for conversation history."""
    parts: list[str] = []
    for raw in raw_specs:
        if not isinstance(raw, dict):
            continue
        datasett = raw.get("datasett")
        visning = raw.get("visning")
        fra = raw.get("fra")
        til = raw.get("til")
        if not datasett:
            continue
        bits = [str(datasett)]
        if visning:
            bits.append(f"visning={visning}")
        if fra and til:
            bits.append(f"periode={fra}..{til}")
        parts.append(", ".join(bits))
    if not parts:
        return ""
    return "\n".join(f"[Diagram vist: {p}]" for p in parts)


def preview_for_charts(raw_specs: Sequence[Any]) -> str:
    """Sidebar preview fallback when an assistant turn answered purely with a chart."""
    for raw in raw_specs:
        if isinstance(raw, dict):
            name = raw.get("datasett")
            if isinstance(name, str) and name in datasets.REGISTRY:
                return f"Graf: {datasets.REGISTRY[name].label}"
    return "Graf"
