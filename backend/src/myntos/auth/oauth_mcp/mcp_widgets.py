"""Brand-themed MCP Apps & OpenAI Apps SDK inline HTML widget resources.

Exposes self-contained ``ui://`` HTML templates served via MCP ``resources/list``
and ``resources/read`` with ``text/html;profile=mcp-app``. Each widget listens to
both the open MCP Apps JSON-RPC ``postMessage`` protocol
(``ui/notifications/tool-result``) and ChatGPT's Apps SDK runtime
(``window.openai.toolOutput`` / ``openai:set_globals``), so one template works
across ChatGPT, Claude, Gemini/ADK MCP hosts, and MCP Inspector.

All untrusted accounting text (customer names, supplier names, invoice numbers,
descriptions) is written strictly via ``textContent`` (never ``innerHTML``) so
text read from a company's books can never execute script inside the iframe.
"""

from __future__ import annotations

import html as html_lib
import json
from dataclasses import dataclass
from typing import Any, Final

from myntos import ext
from myntos.ext import BrandConfig

MCP_APP_MIME_TYPE: Final[str] = "text/html;profile=mcp-app"


@dataclass(frozen=True)
class WidgetSpec:
    """Descriptor for one inline MCP UI card template."""

    uri: str
    kind: str
    name: str
    description: str
    tool_name: str
    app_path: str


WIDGET_SPECS: Final[tuple[WidgetSpec, ...]] = (
    WidgetSpec(
        uri="ui://widget/invoices.html",
        kind="invoices",
        name="Sales invoices card",
        description=(
            "Inline accounting card showing sales invoices, unpaid/overdue balances, "
            "and outstanding totals."
        ),
        tool_name="list_invoices",
        app_path="/faktura/",
    ),
    WidgetSpec(
        uri="ui://widget/purchases.html",
        kind="purchases",
        name="Supplier bills card",
        description=(
            "Inline accounting card showing supplier invoices (leverandørfakturaer), "
            "due dates, and open accounts payable."
        ),
        tool_name="list_purchases",
        app_path="/leverandorfaktura/",
    ),
    WidgetSpec(
        uri="ui://widget/vat.html",
        kind="vat",
        name="VAT overview card",
        description=(
            "Inline Norwegian VAT (MVA) card showing output VAT, input VAT, net payable "
            "or refund, filing deadlines, and status per termin."
        ),
        tool_name="get_vat_summary",
        app_path="/mva/",
    ),
    WidgetSpec(
        uri="ui://widget/overview.html",
        kind="overview",
        name="Company overview card",
        description=(
            "Inline financial summary card showing cash-flow totals, net result, cash "
            "position, and VAT position for the active company."
        ),
        tool_name="get_company_overview",
        app_path="/",
    ),
    WidgetSpec(
        uri="ui://widget/invoice-draft.html",
        kind="invoice_draft",
        name="Invoice draft card",
        description=(
            "Inline confirmation card for a newly created editable sales invoice draft "
            "(utkast), with net, VAT, and total payable."
        ),
        tool_name="create_invoice_draft",
        app_path="/faktura/",
    ),
    WidgetSpec(
        uri="ui://widget/mottak-upload.html",
        kind="mottak_upload",
        name="Mottatt upload card",
        description=(
            "Inline confirmation card for receipts and PDF invoices uploaded into Mottatt "
            "for later review, bank matching, or bookkeeping."
        ),
        tool_name="upload_to_mottak",
        app_path="/innkommende/",
    ),
)

WIDGET_BY_URI: Final[dict[str, WidgetSpec]] = {w.uri: w for w in WIDGET_SPECS}
WIDGET_BY_TOOL: Final[dict[str, WidgetSpec]] = {w.tool_name: w for w in WIDGET_SPECS}


def widget_uri_for_tool(tool_name: str) -> str | None:
    """Return the ``ui://`` template URI bound to ``tool_name``, if any."""
    spec = WIDGET_BY_TOOL.get(tool_name)
    return spec.uri if spec is not None else None


def tool_meta_for_widget(uri: str) -> dict[str, Any]:
    """Return dual MCP Apps + OpenAI Apps SDK metadata linking a tool to ``uri``."""
    return {
        "ui": {"resourceUri": uri},
        "openai/outputTemplate": uri,
        "openai/widgetAccessible": False,
    }


def list_widget_resources(*, brand: BrandConfig | None = None) -> list[dict[str, Any]]:
    """Return MCP ``resources/list`` entries themed for the active deployment brand."""
    active_brand = brand or ext.brand()
    return [
        {
            "uri": spec.uri,
            "name": f"{active_brand.name}: {spec.name}",
            "description": spec.description,
            "mimeType": MCP_APP_MIME_TYPE,
            "_meta": {
                "ui": {"prefersBorder": True},
                "openai/widgetPrefersBorder": True,
            },
        }
        for spec in WIDGET_SPECS
    ]


def _safe_hex_color(value: str, fallback: str) -> str:
    cleaned = value.strip()
    if len(cleaned) in {4, 7} and cleaned.startswith("#"):
        body = cleaned[1:]
        if all(ch in "0123456789abcdefABCDEF" for ch in body):
            return cleaned
    return fallback


def render_widget_html(uri: str, *, brand: BrandConfig | None = None) -> str | None:
    """Render a self-contained HTML widget for ``uri``, or ``None`` if unknown."""
    spec = WIDGET_BY_URI.get(uri)
    if spec is None:
        return None
    from myntos.core import brand as core_brand

    active_brand = brand or ext.brand()
    accent = _safe_hex_color(active_brand.accent_color, "#0b7a61")
    ink = _safe_hex_color(active_brand.ink_color, "#10201c")
    website = (
        brand.website_url.rstrip("/") if brand is not None else core_brand.public_website_url()
    )
    brand_name = active_brand.name
    monogram = (brand_name[:1] or "M").upper()
    open_url = f"{website}{spec.app_path}"

    config_json = json.dumps(
        {
            "kind": spec.kind,
            "brandName": brand_name,
            "openUrl": open_url,
        },
        ensure_ascii=False,
    ).replace("<", "\\u003c")

    escaped_title = html_lib.escape(f"{brand_name} - {spec.name}")
    escaped_brand = html_lib.escape(brand_name)
    escaped_monogram = html_lib.escape(monogram)
    escaped_open_url = html_lib.escape(open_url, quote=True)

    return f"""<!doctype html>
<html lang="nb">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>{escaped_title}</title>
<style>
  :root {{
    --accent: {accent};
    --ink: {ink};
    --bg: #ffffff;
    --bg-muted: #f6f8f7;
    --fg: #141c1a;
    --muted: #5a6965;
    --line: rgba(16, 32, 28, 0.11);
    --warn-bg: #fcf3e3;
    --warn-fg: #7c490d;
    --danger-bg: #fdeceb;
    --danger-fg: #a4201f;
    --ok-bg: #e3f3ed;
    --ok-fg: #0b6b54;
  }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      --bg: #1b1d21;
      --bg-muted: #23262b;
      --fg: #e7ecea;
      --muted: #98a2a8;
      --line: rgba(255, 255, 255, 0.11);
      --warn-bg: rgba(240, 180, 41, 0.16);
      --warn-fg: #f3c45d;
      --danger-bg: rgba(255, 143, 138, 0.16);
      --danger-fg: #ff9c97;
      --ok-bg: rgba(56, 183, 145, 0.16);
      --ok-fg: #5bd3ad;
    }}
  }}
  :root[data-theme="dark"] {{
    --bg: #1b1d21;
    --bg-muted: #23262b;
    --fg: #e7ecea;
    --muted: #98a2a8;
    --line: rgba(255, 255, 255, 0.11);
    --warn-bg: rgba(240, 180, 41, 0.16);
    --warn-fg: #f3c45d;
    --danger-bg: rgba(255, 143, 138, 0.16);
    --danger-fg: #ff9c97;
    --ok-bg: rgba(56, 183, 145, 0.16);
    --ok-fg: #5bd3ad;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 0;
    background: transparent;
    color: var(--fg);
    font: 14px/1.45 -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", system-ui, sans-serif;
    -webkit-font-smoothing: antialiased;
  }}
  .card {{
    background: var(--bg);
    border: 1px solid var(--line);
    border-radius: 16px;
    overflow: hidden;
  }}
  .head {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 12px 16px;
    border-bottom: 1px solid var(--line);
  }}
  .brand {{
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-weight: 600;
    font-size: 13.5px;
    letter-spacing: -0.01em;
  }}
  .mark {{
    width: 22px;
    height: 22px;
    border-radius: 6px;
    background: var(--accent);
    color: #ffffff;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    font-size: 12px;
    font-weight: 700;
    flex: none;
  }}
  .summary {{
    font-size: 12.5px;
    color: var(--muted);
    font-variant-numeric: tabular-nums;
    text-align: right;
  }}
  .rows {{
    display: flex;
    flex-direction: column;
  }}
  .row {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 11px 16px;
    border-bottom: 1px solid var(--line);
  }}
  .row:last-child {{ border-bottom: 0; }}
  .row-main {{
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
  }}
  .doc-ico {{
    width: 18px;
    height: 18px;
    color: var(--muted);
    flex: none;
  }}
  .row-text {{
    display: flex;
    flex-direction: column;
    min-width: 0;
  }}
  .row-title {{
    font-weight: 500;
    color: var(--fg);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .row-sub {{
    font-size: 12px;
    color: var(--muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }}
  .row-end {{
    display: flex;
    align-items: center;
    gap: 8px;
    flex: none;
  }}
  .amount {{
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }}
  .pill {{
    font-size: 11px;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 999px;
    white-space: nowrap;
  }}
  .pill-ok {{ background: var(--ok-bg); color: var(--ok-fg); }}
  .pill-warn {{ background: var(--warn-bg); color: var(--warn-fg); }}
  .pill-danger {{ background: var(--danger-bg); color: var(--danger-fg); }}
  .kpis {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(128px, 1fr));
    gap: 1px;
    background: var(--line);
  }}
  .kpi {{
    background: var(--bg);
    padding: 12px 16px;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }}
  .kpi-label {{ font-size: 12px; color: var(--muted); }}
  .kpi-val {{ font-size: 16px; font-weight: 650; font-variant-numeric: tabular-nums; }}
  .empty {{
    padding: 18px 16px;
    color: var(--muted);
    font-size: 13.5px;
  }}
  .foot {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 10px 16px;
    background: var(--bg-muted);
    border-top: 1px solid var(--line);
    font-size: 12px;
    color: var(--muted);
  }}
  .foot a {{
    color: var(--accent);
    font-weight: 600;
    text-decoration: none;
  }}
  .foot a:hover {{ text-decoration: underline; }}
</style>
</head>
<body>
<div class="card" id="app-card">
  <div class="head">
    <span class="brand">
      <span class="mark" aria-hidden="true">{escaped_monogram}</span>
      <span id="brand-title">{escaped_brand}</span>
    </span>
    <span class="summary" id="head-summary">Laster …</span>
  </div>
  <div id="content"><div class="empty">Venter på regnskapsdata …</div></div>
  <div class="foot">
    <span id="foot-note">{escaped_brand}</span>
    <a href="{escaped_open_url}" target="_blank" rel="noopener noreferrer">
      Åpne i {escaped_brand} ↗
    </a>
  </div>
</div>
<script>
(function () {{
  var CFG = {config_json};
  var contentEl = document.getElementById("content");
  var summaryEl = document.getElementById("head-summary");
  var footNoteEl = document.getElementById("foot-note");

  function fmtMoney(val, currency) {{
    var n = Number(val);
    if (!Number.isFinite(n)) return String(val || "0");
    var hasDecimals = Math.abs(n % 1) > 0.004;
    var formatted = new Intl.NumberFormat("nb-NO", {{
      minimumFractionDigits: hasDecimals ? 2 : 0,
      maximumFractionDigits: hasDecimals ? 2 : 0
    }}).format(n);
    var cur = (currency || "NOK").toUpperCase();
    return cur === "NOK" ? formatted + " kr" : cur + " " + formatted;
  }}

  function makeIcon() {{
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 20 20");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.6");
    svg.setAttribute("class", "doc-ico");
    svg.setAttribute("aria-hidden", "true");
    var p = document.createElementNS("http://www.w3.org/2000/svg", "path");
    p.setAttribute("d", "M6 2.5h5.5L15.5 6.5v11h-9.5a1 1 0 0 1-1-1v-13a1 1 0 0 1 1-1Z");
    var l1 = document.createElementNS("http://www.w3.org/2000/svg", "path");
    l1.setAttribute("d", "M11.5 2.5v4h4M7.5 10h5M7.5 13h3.5");
    svg.appendChild(p);
    svg.appendChild(l1);
    return svg;
  }}

  function makePill(text, tone) {{
    var s = document.createElement("span");
    s.className = "pill pill-" + tone;
    s.textContent = text;
    return s;
  }}

  function makeRow(title, subtitle, amountText, pill) {{
    var row = document.createElement("div");
    row.className = "row";
    var main = document.createElement("div");
    main.className = "row-main";
    main.appendChild(makeIcon());
    var txt = document.createElement("div");
    txt.className = "row-text";
    var t = document.createElement("span");
    t.className = "row-title";
    t.textContent = title;
    txt.appendChild(t);
    if (subtitle) {{
      var sub = document.createElement("span");
      sub.className = "row-sub";
      sub.textContent = subtitle;
      txt.appendChild(sub);
    }}
    main.appendChild(txt);
    var end = document.createElement("div");
    end.className = "row-end";
    if (pill) end.appendChild(pill);
    var amt = document.createElement("span");
    amt.className = "amount";
    amt.textContent = amountText;
    end.appendChild(amt);
    row.appendChild(main);
    row.appendChild(end);
    return row;
  }}

  function renderInvoices(data) {{
    var items = Array.isArray(data.invoices) ? data.invoices : [];
    var sum = data.summary || {{}};
    summaryEl.textContent = sum.unpaid_count
      ? sum.unpaid_count + " ubetalte · " + fmtMoney(sum.unpaid_total_nok, "NOK")
      : items.length + " fakturaer";
    footNoteEl.textContent = sum.overdue_count
      ? sum.overdue_count + " forfalt (" + fmtMoney(sum.overdue_total_nok, "NOK") + ")"
      : "Salgsfakturaer";
    contentEl.textContent = "";
    if (!items.length) {{
      var empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = "Ingen fakturaer funnet for dette utvalget.";
      contentEl.appendChild(empty);
      return;
    }}
    var list = document.createElement("div");
    list.className = "rows";
    items.slice(0, 12).forEach(function (inv) {{
      var label = inv.document_number
        ? "Faktura " + inv.document_number
        : (inv.status === "utkast" ? "Utkast #" + inv.id : "Dokument #" + inv.id);
      var parts = [];
      if (inv.buyer_name) parts.push(inv.buyer_name);
      if (inv.due_date) parts.push("Forfall " + inv.due_date);
      var hasOpen = inv.outstanding_amount !== undefined &&
        inv.outstanding_amount !== null &&
        Number(inv.outstanding_amount) > 0;
      var amtVal = hasOpen ? inv.outstanding_amount : inv.payable;
      var pill = null;
      if (inv.overdue) pill = makePill("Forfalt", "danger");
      else if (inv.payment_state === "delvis_betalt") pill = makePill("Delvis betalt", "warn");
      else if (inv.payment_state === "betalt") pill = makePill("Betalt", "ok");
      else if (inv.status === "utkast") pill = makePill("Utkast", "warn");
      var moneyText = fmtMoney(amtVal, inv.currency_code);
      list.appendChild(makeRow(label, parts.join(" · "), moneyText, pill));
    }});
    contentEl.appendChild(list);
  }}

  function renderPurchases(data) {{
    var items = Array.isArray(data.purchases) ? data.purchases : [];
    var sum = data.summary || {{}};
    summaryEl.textContent = sum.unpaid_count
      ? sum.unpaid_count + " ubetalte · " + fmtMoney(sum.unpaid_total_nok, "NOK")
      : items.length + " leverandørfakturaer";
    footNoteEl.textContent = sum.overdue_count
      ? sum.overdue_count + " forfalt (" + fmtMoney(sum.overdue_total_nok, "NOK") + ")"
      : "Leverandørfakturaer (2400)";
    contentEl.textContent = "";
    if (!items.length) {{
      var empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = "Ingen leverandørfakturaer funnet for dette utvalget.";
      contentEl.appendChild(empty);
      return;
    }}
    var list = document.createElement("div");
    list.className = "rows";
    items.slice(0, 12).forEach(function (p) {{
      var supplier = p.supplier_name || "Leverandør";
      var label = supplier + (p.invoice_number ? " · " + p.invoice_number : "");
      var sub = p.due_date ? "Forfall " + p.due_date : (p.invoice_date || "");
      var amtVal = p.outstanding_amount !== undefined && Number(p.outstanding_amount) > 0
        ? p.outstanding_amount
        : p.gross_amount;
      var pill = null;
      if (p.overdue) pill = makePill("Forfalt", "danger");
      else if (p.payment_state === "delvis_betalt") pill = makePill("Delvis betalt", "warn");
      else if (p.payment_state === "betalt") pill = makePill("Betalt", "ok");
      list.appendChild(makeRow(label, sub, fmtMoney(amtVal, p.currency_code), pill));
    }});
    contentEl.appendChild(list);
  }}

  function renderVat(data) {{
    var periods = Array.isArray(data.periods) ? data.periods : [];
    summaryEl.textContent = "MVA " + (data.year || "");
    footNoteEl.textContent = data.vat_registered ? "MVA-registrert" : "Ikke MVA-registrert";
    contentEl.textContent = "";
    if (!periods.length) {{
      var empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = "Ingen MVA-terminer funnet for valgt år.";
      contentEl.appendChild(empty);
      return;
    }}
    var list = document.createElement("div");
    list.className = "rows";
    periods.forEach(function (term) {{
      var sub = "Frist " + term.deadline + " · Utg. " +
        fmtMoney(term.output_vat, "NOK") + " / Inng. " +
        fmtMoney(term.input_vat, "NOK");
      var pill = term.filed
        ? makePill("Levert", "ok")
        : (term.overdue ? makePill("Forfalt", "danger") : makePill("Åpen", "warn"));
      list.appendChild(makeRow(term.label, sub, fmtMoney(term.net_vat, "NOK"), pill));
    }});
    contentEl.appendChild(list);
  }}

  function renderOverview(data) {{
    var yearSuffix = data.financial_year ? " · " + data.financial_year : "";
    summaryEl.textContent = (data.name || "") + yearSuffix;
    footNoteEl.textContent = data.orgnr ? "Org.nr. " + data.orgnr : "Regnskapsoversikt";
    contentEl.textContent = "";
    var grid = document.createElement("div");
    grid.className = "kpis";
    [
      ["Innbetalt", fmtMoney(data.total_in, "NOK")],
      ["Utbetalt", fmtMoney(data.total_out, "NOK")],
      ["Netto", fmtMoney(data.net, "NOK")],
      ["MVA-saldo", fmtMoney(data.vat_position, "NOK")]
    ].forEach(function (pair) {{
      var box = document.createElement("div");
      box.className = "kpi";
      var l = document.createElement("span");
      l.className = "kpi-label";
      l.textContent = pair[0];
      var v = document.createElement("span");
      v.className = "kpi-val";
      v.textContent = pair[1];
      box.appendChild(l);
      box.appendChild(v);
      grid.appendChild(box);
    }});
    contentEl.appendChild(grid);
  }}

  function renderDraft(data) {{
    summaryEl.textContent = "Fakturautkast #" + (data.id || "");
    footNoteEl.textContent = "Utkastet er lagret, ikke utstedt eller sendt";
    contentEl.textContent = "";
    var list = document.createElement("div");
    list.className = "rows";
    list.appendChild(
      makeRow(
        data.buyer_name || "Kunde",
        (data.line_count || 0) + " linjer · MVA " + fmtMoney(data.vat_total, data.currency_code),
        fmtMoney(data.payable, data.currency_code),
        makePill("Utkast", "warn")
      )
    );
    contentEl.appendChild(list);
  }}

  function renderMottakUpload(data) {{
    var docs = Array.isArray(data.documents) ? data.documents : [];
    var count = typeof data.uploaded_count === "number" ? data.uploaded_count : docs.length;
    summaryEl.textContent = count === 1 ? "1 bilag lastet opp" : count + " bilag lastet opp";
    footNoteEl.textContent = "Klar i Innboks for senere bokføring, ingenting er bokført ennå";
    contentEl.textContent = "";
    if (!docs.length) {{
      var empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = "Ingen filer ble lastet opp.";
      contentEl.appendChild(empty);
      return;
    }}
    var list = document.createElement("div");
    list.className = "rows";
    docs.slice(0, 10).forEach(function (doc) {{
      var title = doc.subject || doc.filename || ("Bilag #" + doc.id);
      var subParts = [];
      if (doc.hint_vendor && doc.hint_vendor !== title) subParts.push(doc.hint_vendor);
      if (doc.filename && doc.filename !== title) subParts.push(doc.filename);
      if (doc.hint_date) subParts.push(doc.hint_date);
      var amtText = doc.hint_gross_amount ? fmtMoney(doc.hint_gross_amount, "NOK") : "";
      var pill = doc.possible_duplicate_reason
        ? makePill("Mulig duplikat", "warn")
        : makePill("I Innboks", "ok");
      list.appendChild(makeRow(title, subParts.join(" · "), amtText, pill));
    }});
    contentEl.appendChild(list);
  }}

  function render(payload) {{
    if (!payload || typeof payload !== "object") return;
    if (CFG.kind === "invoices") renderInvoices(payload);
    else if (CFG.kind === "purchases") renderPurchases(payload);
    else if (CFG.kind === "vat") renderVat(payload);
    else if (CFG.kind === "overview") renderOverview(payload);
    else if (CFG.kind === "invoice_draft") renderDraft(payload);
    else if (CFG.kind === "mottak_upload") renderMottakUpload(payload);
  }}

  function syncTheme() {{
    if (window.openai && window.openai.theme) {{
      document.documentElement.setAttribute("data-theme", window.openai.theme);
    }}
  }}

  function readOpenAi() {{
    syncTheme();
    if (window.openai && window.openai.toolOutput) {{
      render(window.openai.toolOutput);
    }}
  }}

  window.addEventListener("openai:set_globals", readOpenAi);
  window.addEventListener("message", function (ev) {{
    if (window.parent && window.parent !== window && ev.source !== window.parent) return;
    var msg = ev.data;
    if (!msg || typeof msg !== "object") return;
    if (msg.method === "ui/notifications/tool-result" && msg.params) {{
      var sc = msg.params.structuredContent;
      var first = Array.isArray(msg.params.content) ? msg.params.content[0] : null;
      if (sc && typeof sc === "object") {{
        render(sc);
      }} else if (first && first.text) {{
        try {{ render(JSON.parse(first.text)); }} catch (_e) {{}}
      }}
    }}
    if (msg.method === "ui/notifications/host-context-changed" && msg.params && msg.params.theme) {{
      var nextTheme = msg.params.theme;
      if (nextTheme === "dark" || nextTheme === "light") {{
        document.documentElement.setAttribute("data-theme", nextTheme);
      }}
    }}
  }});

  try {{
    if (window.parent && window.parent !== window) {{
      window.parent.postMessage({{
        jsonrpc: "2.0",
        id: 1,
        method: "ui/initialize",
        params: {{
          protocolVersion: "2026-01-26",
          appInfo: {{ name: CFG.brandName, version: "1.0.0" }}
        }}
      }}, "*");
      window.parent.postMessage({{
        jsonrpc: "2.0",
        method: "ui/notifications/initialized",
        params: {{}}
      }}, "*");
    }}
  }} catch (_err) {{}}

  readOpenAi();
}})();
</script>
</body>
</html>
"""
