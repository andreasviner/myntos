"""Remote MCP tool schemas, protocol version constants, and role-based filtering."""

from __future__ import annotations

from typing import Any, Final

from myntos.domain.identity.access import Permission, has_permission

MCP_PROTOCOL_VERSION: Final[str] = "2025-03-26"
SUPPORTED_MCP_PROTOCOL_VERSIONS: Final[tuple[str, ...]] = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
)

ACCOUNTING_MCP_TOOLS: Final[list[dict[str, Any]]] = [
    {
        "name": "get_company_overview",
        "description": (
            "Return company profile, active features, and current-year cash-flow summary "
            "(total_in, total_out, net, cash_position, vat_position) for the pinned company."
        ),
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
            "List sales invoices, credit notes, and drafts for the token's pinned company."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["utkast", "utstedt"],
                    "description": "Optional invoice status filter.",
                },
                "search": {"type": "string", "description": "Optional search by number or buyer."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 25},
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
        "name": "create_invoice_draft",
        "description": (
            "Create an editable sales invoice draft (utkast) in the pinned company. Requires "
            "direct write scope and ledger:write permission; never issues or sends an invoice."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "buyer_name": {"type": "string", "description": "Customer name (if no party_id)."},
                "party_id": {"type": "integer", "description": "Existing customer party id."},
                "due_date": {"type": "string", "description": "Optional due date YYYY-MM-DD."},
                "note": {"type": "string", "description": "Optional note on invoice."},
                "lines": {
                    "type": "array",
                    "minItems": 1,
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
                                "description": "Unit price NOK excl. VAT, e.g. '1250.00'",
                            },
                            "tax_code": {
                                "type": "string",
                                "description": "SAF-T sales VAT code ('3','31','33','5','6','0').",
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
]

EMPLOYEE_MCP_TOOLS: Final[list[dict[str, Any]]] = [
    {
        "name": "list_my_projects",
        "description": (
            "List active projects and activity presets the signed-in user is allowed to log hours "
            "on in the pinned company. Returns project id, code, name, and activities only, with "
            "zero billing rates, budgets, or customer financials."
        ),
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
            "Requires direct write scope and time:self:write permission. Provide either `hours` "
            "or both `started_at` and `ended_at` (`HH:MM` Norwegian time or ISO-8601)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "Allowed active project id."},
                "worked_on": {"type": "string", "description": "Work date YYYY-MM-DD."},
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
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
]

MCP_TOOLS: Final[list[dict[str, Any]]] = [*ACCOUNTING_MCP_TOOLS, *EMPLOYEE_MCP_TOOLS]


def _tools_for_role(role: Any) -> list[dict[str, Any]]:
    """Return only the MCP tools the caller's role is actually permitted to use."""
    tools: list[dict[str, Any]] = []
    if has_permission(role, Permission.LEDGER_READ):
        tools.extend(ACCOUNTING_MCP_TOOLS)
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
