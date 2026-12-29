"""Minimalistic HTML & plain-text email composer matching Myntos's 5 invoice styles."""

from __future__ import annotations

import base64
import html
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import urlparse

from myntos.core.brand import active_brand
from myntos.domain.faktura.logo import (
    LOGO_CONTENT_TYPE,
    EmailLogoImage,
    EmailLogoLayout,
    LogoImage,
    LogoLayout,
)
from myntos.domain.faktura.models import DEFAULT_PDF_STYLE, PdfStyle
from myntos.domain.ledger.bankkonto import format_iban


def email_logo_content_id() -> str:
    """Return the inline CID for company logos, scoped to the active brand's domain."""
    raw = (active_brand().website_url or "").strip()
    parsed = urlparse(raw if "://" in raw else f"https://{raw}") if raw else None
    host = (parsed.hostname or "").strip().lower() if parsed is not None else ""
    if host.startswith("www."):
        host = host[4:]
    domain = host or "myntos.no"
    return f"company-logo@{domain}"


_MONTHS_NB = (
    "jan.",
    "feb.",
    "mar.",
    "apr.",
    "mai",
    "jun.",
    "jul.",
    "aug.",
    "sep.",
    "okt.",
    "nov.",
    "des.",
)
_MONTHS_EN = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


def format_email_date(day: date, *, language: str = "nb") -> str:
    """Format a date cleanly for human email reading (``15. jan. 2027`` / ``15 Jan 2027``)."""
    if language == "en":
        return f"{day.day} {_MONTHS_EN[day.month - 1]} {day.year}"
    return f"{day.day}. {_MONTHS_NB[day.month - 1]} {day.year}"


def is_norwegian_bban(account: str | None) -> bool:
    """Whether ``account`` is an 11-digit ASCII Norwegian BBAN (not a foreign IBAN)."""
    if not account:
        return False
    cleaned = account.strip().replace(".", "").replace(" ", "")
    return len(cleaned) == 11 and cleaned.isascii() and cleaned.isdigit()


_IBAN_COMPACT_RE = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$", re.ASCII)


def _looks_like_iban(value: str | None) -> bool:
    if not value:
        return False
    compact = value.strip().replace(" ", "").replace(".", "").replace("-", "").upper()
    return bool(_IBAN_COMPACT_RE.match(compact))


def format_norwegian_account(account: str) -> str:
    """Format an 11-digit Norwegian account number as ``XXXX.XX.XXXXX``."""
    if is_norwegian_bban(account):
        digits = account.strip().replace(".", "").replace(" ", "")
        return f"{digits[:4]}.{digits[4:6]}.{digits[6:]}"
    return account.strip()


def format_email_amount(value: Decimal, currency_code: str = "NOK", *, language: str = "nb") -> str:
    """Format a monetary amount cleanly for outbound document emails."""
    formatted = f"{value.quantize(Decimal('0.01')):,.2f}".replace(",", " ").replace(".", ",")
    if currency_code == "NOK":
        return f"NOK {formatted}" if language == "en" else f"{formatted} kr"
    return f"{currency_code} {formatted}"


@dataclass(frozen=True)
class _EmailTheme:
    preset: PdfStyle
    font_family: str
    outer_bg: str
    card_bg: str
    card_border: str
    card_radius: str
    top_bar_bg: str | None
    header_bg: str | None
    header_fg: str
    header_muted: str
    header_divider: str
    seller_tracking: str
    ink: str
    muted: str
    summary_bg: str | None
    summary_border: str
    summary_radius: str
    amount_color: str
    button_bg: str
    button_fg: str
    button_radius: str
    footer_border: str


_SANS = (
    "system-ui,-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif"
)
_SERIF = "Georgia,'Times New Roman',Times,serif"

_THEMES: dict[PdfStyle, _EmailTheme] = {
    PdfStyle.STANDARD: _EmailTheme(
        preset=PdfStyle.STANDARD,
        font_family=_SANS,
        outer_bg="#f5f7f6",
        card_bg="#ffffff",
        card_border="1px solid #e2e8e5",
        card_radius="10px",
        top_bar_bg=None,
        header_bg=None,
        header_fg="#10201c",
        header_muted="#52645d",
        header_divider="1px solid #e8eeeb",
        seller_tracking="0",
        ink="#10201c",
        muted="#52645d",
        summary_bg="#f8faf9",
        summary_border="1px solid #e3eae7",
        summary_radius="8px",
        amount_color="#10201c",
        button_bg="#0b7a61",
        button_fg="#ffffff",
        button_radius="8px",
        footer_border="1px solid #e8eeeb",
    ),
    PdfStyle.MODERNE: _EmailTheme(
        preset=PdfStyle.MODERNE,
        font_family=_SANS,
        outer_bg="#f2f7f5",
        card_bg="#ffffff",
        card_border="1px solid #d1e2dc",
        card_radius="10px",
        top_bar_bg="#0b7a61",
        header_bg=None,
        header_fg="#0b7a61",
        header_muted="#4d645d",
        header_divider="1px solid #dbe9e4",
        seller_tracking="0",
        ink="#10201c",
        muted="#4d645d",
        summary_bg="#f1f7f5",
        summary_border="1px solid #cde0d8",
        summary_radius="8px",
        amount_color="#0b7a61",
        button_bg="#0b7a61",
        button_fg="#ffffff",
        button_radius="8px",
        footer_border="1px solid #dbe9e4",
    ),
    PdfStyle.KLASSISK: _EmailTheme(
        preset=PdfStyle.KLASSISK,
        font_family=_SERIF,
        outer_bg="#f7f6f2",
        card_bg="#ffffff",
        card_border="1px solid #d8d4cb",
        card_radius="4px",
        top_bar_bg=None,
        header_bg=None,
        header_fg="#1c1e1e",
        header_muted="#5d605d",
        header_divider="3px double #2e3030",
        seller_tracking="0.02em",
        ink="#1c1e1e",
        muted="#5d605d",
        summary_bg=None,
        summary_border="1px solid #d8d4cb",
        summary_radius="0",
        amount_color="#1c1e1e",
        button_bg="#1c1e1e",
        button_fg="#ffffff",
        button_radius="4px",
        footer_border="1px solid #ddd9d0",
    ),
    PdfStyle.MINIMALISTISK: _EmailTheme(
        preset=PdfStyle.MINIMALISTISK,
        font_family=_SANS,
        outer_bg="#ffffff",
        card_bg="#ffffff",
        card_border="none",
        card_radius="0",
        top_bar_bg=None,
        header_bg=None,
        header_fg="#1d2020",
        header_muted="#666b6b",
        header_divider="1px solid #e6e8e8",
        seller_tracking="0.04em",
        ink="#1d2020",
        muted="#666b6b",
        summary_bg=None,
        summary_border="1px solid #e6e8e8",
        summary_radius="0",
        amount_color="#1d2020",
        button_bg="#1d2020",
        button_fg="#ffffff",
        button_radius="6px",
        footer_border="1px solid #e6e8e8",
    ),
    PdfStyle.KONTRAST: _EmailTheme(
        preset=PdfStyle.KONTRAST,
        font_family=_SANS,
        outer_bg="#f2f5f9",
        card_bg="#ffffff",
        card_border="1px solid #c5d1e0",
        card_radius="8px",
        top_bar_bg=None,
        header_bg="#1b2e4b",
        header_fg="#ffffff",
        header_muted="#cfdbe8",
        header_divider="none",
        seller_tracking="0.01em",
        ink="#171f2b",
        muted="#516075",
        summary_bg="#f4f7fb",
        summary_border="1px solid #b8c7da",
        summary_radius="6px",
        amount_color="#1b2e4b",
        button_bg="#1b2e4b",
        button_fg="#ffffff",
        button_radius="6px",
        footer_border="1px solid #dde4ee",
    ),
}


def _resolve_theme(style: PdfStyle | str | None) -> _EmailTheme:
    raw = style if style is not None else DEFAULT_PDF_STYLE
    if isinstance(raw, PdfStyle):
        return _THEMES.get(raw, _THEMES[PdfStyle.STANDARD])
    try:
        return _THEMES[PdfStyle(str(raw).strip().lower())]
    except ValueError:
        return _THEMES[PdfStyle.STANDARD]


def _render_summary_rows(summary_lines: list[str], theme: _EmailTheme) -> str:
    rows: list[str] = []
    total = len(summary_lines)
    for idx, line in enumerate(summary_lines):
        label, sep, val = line.partition(":")
        border_bottom = (
            f"border-bottom:1px solid {theme.footer_border.split()[-1]};" if idx < total - 1 else ""
        )
        is_amount = idx == 0
        if sep:
            val_style = (
                f"font-weight:600;font-size:16px;letter-spacing:-0.01em;color:{theme.amount_color};"
                if is_amount
                else f"font-weight:400;font-size:14px;letter-spacing:0.01em;color:{theme.ink};"
            )
            rows.append(
                "<tr>"
                f'<td style="padding:9px 0;{border_bottom}font-family:{theme.font_family};'
                f'font-size:13px;color:{theme.muted};vertical-align:top">'
                f"{html.escape(label.strip())}</td>"
                f'<td align="right" style="padding:9px 0 9px 16px;{border_bottom}'
                f"font-family:{_SANS};{val_style}"
                "font-variant-numeric:lining-nums tabular-nums;white-space:nowrap;"
                'vertical-align:top">'
                f"{html.escape(val.strip())}</td>"
                "</tr>"
            )
        else:
            rows.append(
                "<tr>"
                f'<td colspan="2" style="padding:9px 0;{border_bottom}'
                f'font-family:{theme.font_family};font-size:14px;color:{theme.ink}">'
                f"{html.escape(line)}</td>"
                "</tr>"
            )
    return "".join(rows)


def _resolve_logo_layout(layout: EmailLogoLayout | LogoLayout | str | None) -> EmailLogoLayout:
    if isinstance(layout, EmailLogoLayout):
        return layout
    if isinstance(layout, LogoLayout):
        return EmailLogoLayout(layout.value)
    if isinstance(layout, str) and layout.strip():
        if layout.strip().lower() == "switcher_only":
            return EmailLogoLayout.NONE
        try:
            return EmailLogoLayout(layout.strip().lower())
        except ValueError:
            return EmailLogoLayout.SIDE_BY_SIDE
    return EmailLogoLayout.SIDE_BY_SIDE


def email_logo_data_url(logo: LogoImage | EmailLogoImage) -> str:
    """Encode a normalised company logo as a ``data:`` URL for browser email previews."""
    encoded = base64.b64encode(logo.jpeg_bytes).decode("ascii")
    return f"data:{LOGO_CONTENT_TYPE};base64,{encoded}"


def _fit_logo_dimensions(
    width_px: int | None,
    height_px: int | None,
    *,
    max_w: int,
    max_h: int,
) -> tuple[int, int] | None:
    if not width_px or not height_px or width_px <= 0 or height_px <= 0:
        return None
    scale = min(max_w / width_px, max_h / height_px, 1.0)
    return max(1, round(width_px * scale)), max(1, round(height_px * scale))


def _build_logo_box(
    *,
    escaped_seller: str,
    theme: _EmailTheme,
    logo_src: str,
    logo_layout: EmailLogoLayout,
    logo_width_px: int | None,
    logo_height_px: int | None,
) -> str:
    if logo_layout is EmailLogoLayout.COMPACT_NAME:
        max_w, max_h = 188, 46
    elif logo_layout is EmailLogoLayout.STACKED:
        max_w, max_h = 156, 40
    elif logo_layout is EmailLogoLayout.TOP_RIGHT:
        max_w, max_h = 132, 40
    else:
        max_w, max_h = 124, 34

    fitted = _fit_logo_dimensions(logo_width_px, logo_height_px, max_w=max_w, max_h=max_h)
    dim_attrs = f' width="{fitted[0]}" height="{fitted[1]}"' if fitted is not None else ""
    dim_css = (
        f"width:{fitted[0]}px;height:{fitted[1]}px;"
        if fitted is not None
        else f"max-width:{max_w}px;max-height:{max_h}px;width:auto;height:auto;"
    )
    img_tag = (
        f'<img src="{html.escape(logo_src, quote=True)}" alt="{escaped_seller}"{dim_attrs} '
        f'style="display:block;{dim_css}max-width:{max_w}px;max-height:{max_h}px;border:0">'
    )
    # Normalised logos have a white background; on dark-header themes (Kontrast),
    # frame the logo in a crisp white badge so it sits intentionally on navy.
    if theme.header_bg:
        return (
            '<span style="display:inline-block;background:#ffffff;padding:5px 9px;'
            f'border-radius:6px;line-height:0">{img_tag}</span>'
        )
    return img_tag


def _render_header_content(
    *,
    seller_name: str,
    heading: str,
    theme: _EmailTheme,
    logo_src: str | None,
    logo_layout: EmailLogoLayout,
    logo_width_px: int | None,
    logo_height_px: int | None,
) -> str:
    seller_transform = (
        "text-transform:uppercase;font-size:11px;"
        if theme.preset is PdfStyle.MINIMALISTISK
        else "font-size:13px;"
    )
    escaped_seller = html.escape(seller_name)
    text_only_seller = (
        f'<div style="{seller_transform}letter-spacing:{theme.seller_tracking};'
        f'color:{theme.header_muted};font-weight:600;margin:0 0 6px">'
        f"{escaped_seller}</div>"
    )
    heading_weight = "700" if theme.preset is PdfStyle.KLASSISK else "600"
    heading_tracking = "0" if theme.preset is PdfStyle.KLASSISK else "-0.015em"
    heading_html = (
        f'<h1 style="margin:0;font-size:20px;line-height:1.3;font-weight:{heading_weight};'
        f"letter-spacing:{heading_tracking};font-variant-numeric:lining-nums tabular-nums;"
        f'color:{theme.header_fg};font-family:{theme.font_family}">'
        f"{html.escape(heading)}</h1>"
    )
    if not logo_src or logo_layout is EmailLogoLayout.NONE:
        return f"{text_only_seller}{heading_html}"

    logo_box = _build_logo_box(
        escaped_seller=escaped_seller,
        theme=theme,
        logo_src=logo_src,
        logo_layout=logo_layout,
        logo_width_px=logo_width_px,
        logo_height_px=logo_height_px,
    )

    if logo_layout is EmailLogoLayout.TOP_RIGHT:
        right_logo_box = (
            logo_box
            if theme.header_bg
            else f'<span style="display:inline-block;line-height:0">{logo_box}</span>'
        )
        return (
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="0">'
            "<tr>"
            f'<td style="vertical-align:top;padding:0 16px 0 0;font-family:{theme.font_family}">'
            f"{text_only_seller}{heading_html}</td>"
            '<td align="right" valign="top" '
            'style="vertical-align:top;text-align:right;padding:0;line-height:0;white-space:nowrap">'
            f"{right_logo_box}</td>"
            "</tr></table>"
        )

    if logo_layout is EmailLogoLayout.COMPACT_NAME:
        return f'<div style="margin:0 0 10px;line-height:0">{logo_box}</div>{heading_html}'

    if logo_layout is EmailLogoLayout.STACKED:
        return (
            f'<div style="margin:0 0 8px;line-height:0">{logo_box}</div>'
            f"{text_only_seller}{heading_html}"
        )

    # SIDE_BY_SIDE: logo, thin vertical rule, and seller name aligned cleanly via table.
    rule_color = "rgba(255,255,255,0.28)" if theme.header_bg else "#cbd6d2"
    brand_table = (
        '<table role="presentation" cellpadding="0" cellspacing="0" style="margin:0 0 12px">'
        "<tr>"
        f'<td style="vertical-align:middle;padding:0;line-height:0">{logo_box}</td>'
        f'<td style="vertical-align:middle;padding:0 12px">'
        f'<span style="display:block;width:1px;height:24px;background:{rule_color};'
        'font-size:0;line-height:0">&nbsp;</span></td>'
        f'<td style="vertical-align:middle;padding:0">'
        f'<div style="{seller_transform}letter-spacing:{theme.seller_tracking};'
        f'color:{theme.header_muted};font-weight:600;margin:0">{escaped_seller}</div>'
        "</td></tr></table>"
    )
    return f"{brand_table}{heading_html}"


_SAFE_DATA_LOGO_RE = re.compile(
    r"^data:image/(?:jpeg|jpg|png|webp);base64,[A-Za-z0-9+/=]+$",
    re.ASCII,
)
_SAFE_CID_LOGO_RE = re.compile(r"^cid:[A-Za-z0-9._@+-]+$", re.ASCII)


def _safe_logo_src(logo_src: str | None) -> str | None:
    """Allow only inline ``cid:`` or base64 ``data:image/...`` logo sources."""
    if not logo_src:
        return None
    if any(
        ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch in "\u0085\u2028\u2029" or ch.isspace()
        for ch in logo_src
    ):
        return None
    if _SAFE_CID_LOGO_RE.match(logo_src) or _SAFE_DATA_LOGO_RE.match(logo_src):
        return logo_src
    return None


def _safe_http_url(url: str | None) -> str | None:
    """Allow only absolute ``http`` / ``https`` URLs without control characters."""
    if not url:
        return None
    if any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or ch in "\u0085\u2028\u2029" for ch in url):
        return None
    cleaned = url.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return None
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return cleaned


def compose_email_bodies(
    *,
    heading: str,
    seller_name: str,
    summary_lines: list[str],
    custom_message: str | None,
    portal_url: str | None,
    language: str = "nb",
    reply_to: str | None = None,
    style: PdfStyle | str | None = None,
    logo_src: str | None = None,
    logo_layout: EmailLogoLayout | LogoLayout | str | None = None,
    logo_width_px: int | None = None,
    logo_height_px: int | None = None,
) -> tuple[str, str]:
    """Build matching plain-text and styled HTML bodies for an invoice, quote, or reminder.

    The HTML layout mirrors the chosen email style (``standard``, ``moderne``,
    ``klassisk``, ``minimalistisk``, or ``kontrast``) using inline table CSS so
    it renders cleanly in Gmail, Apple Mail, and Outlook without external images.
    When ``logo_src`` is supplied (a ``cid:`` URI for real MIME delivery or a
    ``data:`` URI for browser previews) and ``logo_layout`` is not ``none``,
    embeds the company logo in the email header.
    """
    theme = _resolve_theme(style)
    resolved_logo_layout = _resolve_logo_layout(logo_layout)
    safe_portal_url = _safe_http_url(portal_url)
    safe_logo_src = _safe_logo_src(logo_src)
    is_en = language == "en"
    portal_prefix = (
        "View and download the document here:" if is_en else "Se og last ned dokumentet her:"
    )
    cta_label = "Open document" if is_en else "Åpne dokumentet"
    sign_off = "Best regards," if is_en else "Med vennlig hilsen,"
    html_lang = "en" if is_en else "nb"
    has_reply_to = bool(reply_to and reply_to.strip())
    footer_note = (
        (
            "Questions? Reply directly to this email."
            if is_en
            else "Spørsmål? Svar direkte på denne e-posten."
        )
        if has_reply_to
        else (
            f"Note: This email cannot be replied to directly. Please contact {seller_name} "
            "if you have any questions."
            if is_en
            else (
                f"Merk: Denne e-posten kan ikke besvares direkte. Ta kontakt med {seller_name} "
                "ved spørsmål."
            )
        )
    )

    text_parts = [heading, "", *summary_lines]
    if custom_message and custom_message.strip():
        text_parts.extend(["", custom_message.strip()])
    if safe_portal_url:
        text_parts.extend(["", f"{portal_prefix} {safe_portal_url}"])
    text_parts.extend(["", f"{sign_off}\n{seller_name}"])
    if not has_reply_to:
        text_parts.extend(["", footer_note])
    text_body = "\n".join(text_parts)

    top_bar_html = (
        f'<tr><td style="height:4px;background:{theme.top_bar_bg};font-size:0;line-height:0">'
        "&nbsp;</td></tr>"
        if theme.top_bar_bg
        else ""
    )
    header_pad = "24px 28px" if theme.header_bg else "26px 28px 18px"
    header_bg_css = f"background:{theme.header_bg};" if theme.header_bg else ""
    header_div_css = (
        f"border-bottom:{theme.header_divider};" if theme.header_divider != "none" else ""
    )
    header_inner_html = _render_header_content(
        seller_name=seller_name,
        heading=heading,
        theme=theme,
        logo_src=safe_logo_src,
        logo_layout=resolved_logo_layout,
        logo_width_px=logo_width_px,
        logo_height_px=logo_height_px,
    )

    summary_rows = _render_summary_rows(summary_lines, theme)
    if theme.summary_bg:
        summary_block = (
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="background:{theme.summary_bg};border:{theme.summary_border};'
            f'border-radius:{theme.summary_radius};margin:0 0 20px">'
            f'<tr><td style="padding:10px 18px">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">'
            f"{summary_rows}</table></td></tr></table>"
        )
    else:
        summary_block = (
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="border-top:{theme.summary_border};border-bottom:{theme.summary_border};'
            f'margin:0 0 20px"><tr><td style="padding:6px 0">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">'
            f"{summary_rows}</table></td></tr></table>"
        )

    custom_html = (
        f'<p style="margin:0 0 20px;font-family:{theme.font_family};font-size:14px;'
        f'line-height:1.6;color:{theme.ink};white-space:pre-line">'
        f"{html.escape(custom_message.strip())}</p>"
        if custom_message and custom_message.strip()
        else ""
    )
    cta_html = (
        f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:4px 0 22px">'
        "<tr><td>"
        f'<a href="{html.escape(safe_portal_url, quote=True)}" '
        f'style="display:inline-block;padding:10px 20px;background:{theme.button_bg};'
        f"color:{theme.button_fg};text-decoration:none;border-radius:{theme.button_radius};"
        f'font-size:14px;font-weight:600;font-family:{theme.font_family}">'
        f"{html.escape(cta_label)}</a>"
        "</td></tr></table>"
        if safe_portal_url
        else ""
    )

    outer_pad = "12px 8px" if theme.preset is PdfStyle.MINIMALISTISK else "24px 16px"
    html_body = (
        f'<!doctype html><html lang="{html_lang}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="color-scheme" content="light">'
        '<meta name="supported-color-schemes" content="light"></head>'
        f'<body style="margin:0;padding:0;background:{theme.outer_bg};'
        f'font-family:{theme.font_family};color:{theme.ink};-webkit-font-smoothing:antialiased">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="background:{theme.outer_bg}"><tr><td align="center" style="padding:{outer_pad}">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="max-width:560px;background:{theme.card_bg};border:{theme.card_border};'
        f'border-radius:{theme.card_radius};overflow:hidden">'
        f"{top_bar_html}"
        f'<tr><td style="padding:{header_pad};{header_bg_css}{header_div_css}'
        f'font-family:{theme.font_family}">'
        f"{header_inner_html}"
        "</td></tr>"
        f'<tr><td style="padding:22px 28px 24px;font-family:{theme.font_family}">'
        f"{custom_html}"
        f"{summary_block}"
        f"{cta_html}"
        f'<p style="margin:0;font-size:14px;line-height:1.55;color:{theme.muted}">'
        f"{html.escape(sign_off)}<br>"
        f'<strong style="color:{theme.ink};font-weight:600">{html.escape(seller_name)}</strong></p>'
        f'<p style="margin:18px 0 0;padding-top:14px;border-top:{theme.footer_border};'
        f'font-size:12px;line-height:1.5;color:{theme.muted}">{html.escape(footer_note)}</p>'
        "</td></tr>"
        "</table></td></tr></table></body></html>"
    )
    return text_body, html_body


@dataclass(frozen=True)
class SampleEmailPreview:
    """Unsaved sample invoice email rendered for the live style & logo preview modal."""

    style: PdfStyle
    logo_layout: EmailLogoLayout
    subject: str
    text_body: str
    html_body: str
    reply_to: str | None
    has_logo: bool


def build_sample_email_preview(
    *,
    seller_name: str,
    reply_to: str | None,
    document_number: str,
    issue_date: date,
    bank_account: str | None,
    payment_reference: str | None,
    style: PdfStyle,
    logo_layout: EmailLogoLayout,
    logo: LogoImage | EmailLogoImage | None,
    portal_base_url: str,
    language: str = "nb",
    iban: str | None = None,
    bic: str | None = None,
) -> SampleEmailPreview:
    """Compose a realistic sample invoice email using the company's real branding and bank info."""
    is_en = language == "en"
    due_date = issue_date + timedelta(days=14)
    sample_amount = Decimal("12500.00")
    portal_url = f"{portal_base_url.rstrip('/')}/vis-dokument/#token=eksempel"
    has_norwegian_account = is_norwegian_bban(bank_account)
    effective_iban = (iban or "").strip() or (
        bank_account.strip()
        if bank_account and not has_norwegian_account and _looks_like_iban(bank_account)
        else None
    )
    effective_bic = (bic or "").strip() or None

    if is_en:
        subject = f"Invoice {document_number} from {seller_name}"
        heading = f"Invoice {document_number}"
        summary_lines = [
            f"Amount: {format_email_amount(sample_amount, 'NOK', language='en')}",
            f"Due date: {format_email_date(due_date, language='en')}",
        ]
        if bank_account and (has_norwegian_account or not effective_iban):
            summary_lines.append(f"Account number: {format_norwegian_account(bank_account)}")
        if effective_iban:
            summary_lines.append(f"IBAN: {format_iban(effective_iban)}")
        if effective_bic:
            summary_lines.append(f"BIC/SWIFT: {effective_bic}")
        if payment_reference:
            summary_lines.append(f"KID: {payment_reference}")
        custom_message = (
            "Thank you for your business. Please find your invoice attached as a PDF, "
            "or open it directly using the link below."
        )
    else:
        subject = f"Faktura {document_number} fra {seller_name}"
        heading = f"Faktura {document_number}"
        summary_lines = [
            f"Beløp: {format_email_amount(sample_amount, 'NOK', language='nb')}",
            f"Forfallsdato: {format_email_date(due_date, language='nb')}",
        ]
        if bank_account and (has_norwegian_account or not effective_iban):
            summary_lines.append(f"Kontonummer: {format_norwegian_account(bank_account)}")
        if not has_norwegian_account:
            if effective_iban:
                summary_lines.append(f"IBAN: {format_iban(effective_iban)}")
            if effective_bic:
                summary_lines.append(f"BIC/SWIFT: {effective_bic}")
        if payment_reference:
            summary_lines.append(f"KID: {payment_reference}")
        custom_message = (
            "Takk for oppdraget. Fakturaen ligger vedlagt som PDF, og du kan også åpne "
            "og laste den ned via lenken under."
        )

    use_logo = logo is not None and logo_layout is not EmailLogoLayout.NONE
    text_body, html_body = compose_email_bodies(
        heading=heading,
        seller_name=seller_name,
        summary_lines=summary_lines,
        custom_message=custom_message,
        portal_url=portal_url,
        language="en" if is_en else "nb",
        reply_to=reply_to,
        style=style,
        logo_src=email_logo_data_url(logo) if use_logo and logo is not None else None,
        logo_layout=logo_layout,
        logo_width_px=logo.width_px if use_logo and logo is not None else None,
        logo_height_px=logo.height_px if use_logo and logo is not None else None,
    )
    return SampleEmailPreview(
        style=style,
        logo_layout=logo_layout,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        reply_to=reply_to,
        has_logo=logo is not None,
    )
