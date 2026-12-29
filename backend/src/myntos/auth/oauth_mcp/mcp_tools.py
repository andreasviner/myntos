"""Remote MCP tool schemas, annotations, widget bindings, and role-based filtering."""

from __future__ import annotations

from typing import Any, Final

from myntos.domain.identity.access import Permission, has_permission

from .mcp_widgets import tool_meta_for_widget, widget_uri_for_tool

MCP_PROTOCOL_VERSION: Final[str] = "2025-03-26"
SUPPORTED_MCP_PROTOCOL_VERSIONS: Final[tuple[str, ...]] = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
)

_READ_ANNOTATIONS: Final[dict[str, bool]] = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}

_DRAFT_WRITE_ANNOTATIONS: Final[dict[str, bool]] = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "idempotentHint": False,
    "openWorldHint": False,
}


def _with_widget_meta(tool: dict[str, Any]) -> dict[str, Any]:
    uri = widget_uri_for_tool(str(tool["name"]))
    if uri is None:
        return tool
    return {**tool, "_meta": tool_meta_for_widget(uri)}


_RAW_ACCOUNTING_MCP_TOOLS: Final[list[dict[str, Any]]] = [
    {
        "name": "get_company_overview",
        "description": (
            "Return company profile, active features, and current-year cash-flow summary "
            "(total_in, total_out, net, cash_position, vat_position) for the pinned company."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "year": {
                    "type": "integer",
                    "description": "Financial year to summarize (defaults to current year).",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_vouchers",
        "description": (
            "List posted cash-flow vouchers for the token's pinned company, newest first."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "year": {"type": "integer", "description": "Optional financial year filter."},
                "search": {"type": "string", "description": "Optional description/party search."},
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "default": 25,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_resultat_balanse",
        "description": (
            "Compute Norwegian Resultatregnskap (P&L) and Balanse (Balance Sheet) for a date range "
            "or financial year directly from the immutable double-entry ledger."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "year": {"type": "integer", "description": "Full calendar year (e.g. 2026)."},
                "from_date": {"type": "string", "description": "Start date YYYY-MM-DD."},
                "to_date": {"type": "string", "description": "End date YYYY-MM-DD."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_invoices",
        "description": (
            "List sales invoices, credit notes, and drafts for the token's pinned company, "
            "including derived payment state (ubetalt, delvis_betalt, betalt, kreditert), "
            "remaining balance, overdue flag, and unpaid totals. Pass payment_status='unpaid' "
            "or 'overdue' to answer questions like 'Which invoices are unpaid?'."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["utkast", "utstedt"],
                    "description": "Optional invoice status filter.",
                },
                "payment_status": {
                    "type": "string",
                    "enum": ["all", "unpaid", "overdue", "paid", "partial", "credited"],
                    "description": (
                        "Optional payment settlement filter for issued invoices "
                        "(e.g. 'unpaid' or 'overdue')."
                    ),
                },
                "search": {"type": "string", "description": "Optional search by number or buyer."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_purchases",
        "description": (
            "List supplier invoices and supplier credit notes (leverandørfakturaer / kjøp on "
            "account 2400) for the pinned company, with due dates, unpaid/overdue totals in NOK, "
            "and derived payment state."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["all", "unpaid", "overdue", "paid", "partial", "reversed"],
                    "description": "Optional payment status filter (default 'all').",
                    "default": "all",
                },
                "search": {
                    "type": "string",
                    "description": "Optional search by supplier name, invoice number, or note.",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_vat_summary",
        "description": (
            "Compute the Norwegian VAT (MVA) overview for every termin in a calendar year, "
            "showing output VAT, input VAT, net VAT payable or refundable, filing deadlines, "
            "filed status, and settlement account 2740 balance."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "year": {
                    "type": "integer",
                    "description": "Calendar year to summarize (defaults to current year).",
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_deadlines",
        "description": (
            "List upcoming and overdue Norwegian statutory deadlines (MVA, a-melding, "
            "skattemelding, aksjonærregisteroppgave, årsregnskap) for the pinned company."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "search_kontohjelp",
        "description": (
            "Search Norwegian NS 4102 accounting guidance, booking scenarios, and glossary terms "
            "tailored to the pinned company's chart of accounts, org form, and VAT status."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Norwegian search query (e.g. 'kaffe', '6540').",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_agent_permissions",
        "description": (
            "Inspect the exact permissions, scopes, approval requirements, and hard security "
            "guardrails of this MCP connection for the pinned company. Shows clearly what the "
            "agent can read and prepare as drafts, and confirms that irreversible posting "
            "and external sending (invoices, filings, payments) are blocked or held for human "
            "approval on /godkjenning/."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "list_projects",
        "description": (
            "List time-tracking and consulting projects (prosjekter) for the pinned company, "
            "including customer link, billing type (timepris/fastpris), linked accounting "
            "dimension, budgets, and live unbilled hours and rebill outlays."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "active_only": {
                    "type": "boolean",
                    "description": "Only return active projects (default false).",
                    "default": False,
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_project_report",
        "description": (
            "Compute a Norwegian project profitability report (prosjektrapport / prosjektregnskap) "
            "for one project or all projects in the pinned company, showing billed NOK revenue, "
            "draft invoices, unbilled WIP, internal labor cost, direct rebill and GL dimension "
            "expenses (including subcontractor bills tagged to the project), gross margin "
            "(dekningsbidrag), gross margin %, and remaining budget."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "integer",
                    "description": "Optional single project id; omit to report all projects.",
                },
                "active_only": {
                    "type": "boolean",
                    "description": "When project_id is omitted, only include active projects.",
                    "default": False,
                },
                "include_subprojects": {
                    "type": "boolean",
                    "description": "Roll up child projects when project_id is provided.",
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_dimension_report",
        "description": (
            "Compute annual and monthly income, costs, and net result per accounting dimension "
            "value (for example PROSJEKT or AVDELING) directly from posted general ledger lines."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "year": {
                    "type": "integer",
                    "description": "Calendar financial year (defaults to current year).",
                },
                "dimension_code": {
                    "type": "string",
                    "description": (
                        "Optional dimension code or kind filter (e.g. 'PROSJEKT' or 'AVDELING'); "
                        "omit to return all active dimensions."
                    ),
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "create_invoice_draft",
        "description": (
            "Create an editable sales invoice draft (utkast) in NOK or a foreign currency "
            "(such as GBP, EUR, or USD) in the pinned company. Requires direct write scope and "
            "ledger:write permission; never issues, posts, or sends an invoice. Pass an optional "
            "`idempotency_key` (e.g. a UUID) so retries return the original draft instead of "
            "creating a duplicate."
        ),
        "annotations": _DRAFT_WRITE_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "buyer_name": {"type": "string", "description": "Customer name (if no party_id)."},
                "buyer_country": {
                    "type": "string",
                    "description": "Optional 2-letter ISO buyer country code (e.g. 'NO', 'GB').",
                },
                "party_id": {"type": "integer", "description": "Existing customer party id."},
                "due_date": {"type": "string", "description": "Optional due date YYYY-MM-DD."},
                "currency_code": {
                    "type": "string",
                    "description": "Optional ISO 4217 currency code (default 'NOK', e.g. 'GBP').",
                },
                "exchange_rate": {
                    "type": "string",
                    "description": (
                        "Optional NOK per 1 unit exchange rate for foreign-currency drafts; "
                        "omit to use Norges Bank's rate at issue."
                    ),
                },
                "language": {
                    "type": "string",
                    "enum": ["nb", "en"],
                    "description": "Optional invoice PDF language ('nb' or 'en').",
                },
                "project_reference": {
                    "type": "string",
                    "description": "Optional project code printed on the invoice (e.g. 'P-001').",
                },
                "note": {"type": "string", "description": "Optional note on invoice."},
                "idempotency_key": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "description": (
                        "Optional client-generated unique key (1-128 printable ASCII characters, "
                        "e.g. a UUID) so retries return the original draft instead of creating "
                        "a duplicate."
                    ),
                },
                "lines": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 500,
                    "items": {
                        "type": "object",
                        "properties": {
                            "description": {"type": "string"},
                            "quantity": {
                                "type": "string",
                                "description": "Decimal string, e.g. '2'",
                            },
                            "unit_price": {
                                "type": "string",
                                "description": (
                                    "Unit price in invoice currency excl. VAT, e.g. '1250.00'"
                                ),
                            },
                            "tax_code": {
                                "type": "string",
                                "description": (
                                    "SAF-T sales VAT code ('3','31','33','5','6','52','0')."
                                ),
                                "default": "3",
                            },
                        },
                        "required": ["description", "quantity", "unit_price"],
                    },
                },
            },
            "required": ["lines"],
            "additionalProperties": False,
        },
    },
    {
        "name": "upload_to_mottak",
        "description": (
            "Upload 1 to 10 receipt photos or PDF invoices (PDF, PNG, JPEG, WebP, GIF, or HEIC; "
            "max 25 MB total per call) directly into the pinned company's Mottatt inbox "
            "(source_kind='opplasting', status='ny') so a person can review, match against bank "
            "lines, or book them later on PC or in the app. Requires direct write scope and "
            "ledger:write permission; never posts to the ledger or sends anything externally. "
            "Pass base64-encoded file bytes (raw base64 or a data:...;base64,... URI) in `files`. "
            "Pass an optional `idempotency_key` (e.g. a UUID) so retries return the original "
            "upload instead of creating duplicates."
        ),
        "annotations": _DRAFT_WRITE_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "files": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 10,
                    "description": "1 to 10 receipt images or PDF invoices to upload into Mottatt.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "filename": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 255,
                                "description": (
                                    "Original filename with extension, e.g. 'kvittering.jpg' or "
                                    "'faktura-42.pdf'."
                                ),
                            },
                            "content_base64": {
                                "type": "string",
                                "minLength": 1,
                                "description": (
                                    "Base64-encoded file bytes (raw base64 or a "
                                    "data:...;base64,... URI). Validated strictly by magic bytes "
                                    "(PDF, PNG, JPEG, WebP, GIF, HEIC)."
                                ),
                            },
                        },
                        "required": ["filename", "content_base64"],
                        "additionalProperties": False,
                    },
                },
                "note": {
                    "type": "string",
                    "maxLength": 255,
                    "description": (
                        "Optional short note stored as the subject in Mottatt (max 255 chars)."
                    ),
                },
                "idempotency_key": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "description": (
                        "Optional client-generated unique key (1-128 printable ASCII characters, "
                        "e.g. a UUID) so retries return the original upload instead of creating "
                        "duplicates."
                    ),
                },
            },
            "required": ["files"],
            "additionalProperties": False,
        },
    },
]

ACCOUNTING_MCP_TOOLS: Final[list[dict[str, Any]]] = [
    _with_widget_meta(tool) for tool in _RAW_ACCOUNTING_MCP_TOOLS
]

EMPLOYEE_MCP_TOOLS: Final[list[dict[str, Any]]] = [
    {
        "name": "list_my_projects",
        "description": (
            "List active projects and activity presets the signed-in user is allowed to log hours "
            "on in the pinned company. Returns project id, code, name, and activities only, with "
            "zero billing rates, budgets, or customer financials."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "get_my_week",
        "description": (
            "Return the signed-in user's own ISO weekly timesheet (Mon-Sun), Norwegian public "
            "holidays, flexitime balance, arbeidsmiljøloven § 10-4 warnings, and period status, "
            "strictly non-financial and scoped to the caller alone."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "week_date": {
                    "type": "string",
                    "description": (
                        "Any date YYYY-MM-DD inside the desired ISO week (defaults to today)."
                    ),
                }
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "log_my_hours",
        "description": (
            "Log a time entry strictly for the signed-in user on an allowed active project. "
            "Requires direct write scope and time:self:write permission. Provide one duration "
            "input: `duration` ('H:MM' like '1:20' or decimal hours like '1.5'), "
            "`duration_minutes` (1..1440), `hours` (decimal string), or both `started_at` and "
            "`ended_at` (`HH:MM` Norwegian time or ISO-8601). Pass an optional `idempotency_key` "
            "(e.g. a UUID) so retries after timeouts return the original registration instead of "
            "creating duplicates."
        ),
        "annotations": _DRAFT_WRITE_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "Allowed active project id."},
                "worked_on": {"type": "string", "description": "Work date YYYY-MM-DD."},
                "duration": {
                    "type": "string",
                    "description": (
                        "Exact duration as H:MM (e.g. '1:20') or decimal hours (e.g. '1.5'). "
                        "Prefer this or duration_minutes over rounded decimals to preserve exact "
                        "minutes through invoicing."
                    ),
                },
                "duration_minutes": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 1440,
                    "description": "Exact duration in whole minutes (e.g. 80 for 1 h 20 min).",
                },
                "hours": {"type": "string", "description": "Decimal hours, e.g. '7.50'."},
                "started_at": {
                    "type": "string",
                    "description": "Optional start time HH:MM or ISO-8601.",
                },
                "ended_at": {
                    "type": "string",
                    "description": "Optional end time HH:MM or ISO-8601.",
                },
                "break_minutes": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 480,
                    "default": 0,
                },
                "activity": {"type": "string", "description": "Activity label, e.g. 'Utvikling'."},
                "description": {"type": "string", "description": "Optional work description."},
                "entry_kind": {
                    "type": "string",
                    "enum": ["normal", "overtid_50", "overtid_100", "kveld_helg", "avspasering"],
                    "default": "normal",
                },
                "billable": {"type": "boolean", "default": True},
                "idempotency_key": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 128,
                    "description": (
                        "Optional client-generated unique key (1-128 printable ASCII characters, "
                        "e.g. a UUID) so retries return the original registration instead of "
                        "creating a duplicate."
                    ),
                },
            },
            "required": ["project_id", "worked_on"],
            "additionalProperties": False,
        },
    },
    {
        "name": "start_my_clock",
        "description": (
            "Start the signed-in user's live stopwatch on an allowed active project. "
            "Requires direct write scope and time:self:write permission."
        ),
        "annotations": _DRAFT_WRITE_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "Allowed active project id."},
                "activity": {"type": "string", "default": ""},
                "description": {"type": "string", "default": ""},
                "entry_kind": {
                    "type": "string",
                    "enum": ["normal", "overtid_50", "overtid_100", "kveld_helg", "avspasering"],
                    "default": "normal",
                },
                "billable": {"type": "boolean", "default": True},
            },
            "required": ["project_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "stop_my_clock",
        "description": (
            "Stop the signed-in user's active stopwatch and record the elapsed time as a time "
            "entry. Requires direct write scope and time:self:write permission."
        ),
        "annotations": _DRAFT_WRITE_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "break_minutes": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 480,
                    "default": 0,
                },
                "activity": {"type": "string"},
                "description": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_my_shifts",
        "description": (
            "List the signed-in employee's own published shifts and open unassigned published "
            "shifts in a date range. Zero staffing costs and zero colleagues' shifts."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "date_from": {"type": "string", "description": "Start date YYYY-MM-DD."},
                "date_to": {"type": "string", "description": "End date YYYY-MM-DD."},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_my_vacation_balance",
        "description": (
            "Return the signed-in employee's own annual vacation balance and own absence records. "
            "Zero colleagues' data."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {
                "year": {"type": "integer", "description": "Calendar year (defaults to current)."}
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_my_payslips",
        "description": (
            "List posted payslip summaries belonging solely to the signed-in employee. "
            "Zero colleagues' salary data."
        ),
        "annotations": _READ_ANNOTATIONS,
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
]


_ACCOUNTING_WRITE_TOOL_NAMES: frozenset[str] = frozenset(
    {"create_invoice_draft", "upload_to_mottak"}
)


def _tools_for_role(role: Any) -> list[dict[str, Any]]:
    """Return only the MCP tools the caller's role is actually permitted to use."""
    tools: list[dict[str, Any]] = []
    if has_permission(role, Permission.LEDGER_READ):
        can_write = has_permission(role, Permission.LEDGER_WRITE)
        for tool in ACCOUNTING_MCP_TOOLS:
            if can_write or tool["name"] not in _ACCOUNTING_WRITE_TOOL_NAMES:
                tools.append(tool)
    employee_perm_by_tool: dict[str, Permission] = {
        "list_my_projects": Permission.TIME_SELF_READ,
        "get_my_week": Permission.TIME_SELF_READ,
        "log_my_hours": Permission.TIME_SELF_WRITE,
        "start_my_clock": Permission.TIME_SELF_WRITE,
        "stop_my_clock": Permission.TIME_SELF_WRITE,
        "get_my_shifts": Permission.EMPLOYEE_SELF_READ,
        "get_my_vacation_balance": Permission.EMPLOYEE_SELF_READ,
        "list_my_payslips": Permission.EMPLOYEE_SELF_READ,
    }
    for tool in EMPLOYEE_MCP_TOOLS:
        needed = employee_perm_by_tool.get(tool["name"])
        if needed is not None and has_permission(role, needed):
            tools.append(tool)
    return tools
