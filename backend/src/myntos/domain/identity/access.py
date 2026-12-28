"""What each organization role is allowed to do.

Pure functions over :class:`~myntos.domain.identity.models.OrganizationRole`:
no database, no HTTP. Keeping the role → permission table in one place is the
point: the alternative is ``if role == OWNER or role == ADMIN`` scattered across
endpoints, which is how an authorization rule ends up being enforced in four
places and forgotten in a fifth.

The ledger permissions are declared here even though nothing enforces them yet
(there are no ledger endpoints), because the roles are meaningless without
them: the reason a fourth role exists is that a company wants to give its
auditor read access without giving them the ability to post.
"""

import enum
from collections.abc import Mapping

from myntos.domain.identity.errors import LastOwnerError, PermissionDeniedError
from myntos.domain.identity.models import OrganizationRole


class Permission(enum.StrEnum):
    """A single capability, checked at the point of use."""

    ORGANIZATION_READ = "organization:read"
    ORGANIZATION_MANAGE = "organization:manage"
    ORGANIZATION_DELETE = "organization:delete"
    # Reserved for the paid tiers. Owner-only, deliberately: whoever can move
    # money must be someone the organization chose, not anyone an admin invited.
    BILLING_MANAGE = "billing:manage"
    MEMBER_READ = "member:read"
    MEMBER_MANAGE = "member:manage"
    LEDGER_READ = "ledger:read"
    LEDGER_WRITE = "ledger:write"
    # Closing a financial year, and reopening one. Apart from writing because
    # it is a statement about the whole year rather than one more entry in it:
    # it locks every colleague out of the year, and reopening changes books
    # somebody may already have relied on. Admins and owners, like the other
    # decisions about the company itself.
    LEDGER_CLOSE = "ledger:close"
    # Changing the kontoplan: adding, renaming and deactivating accounts and
    # choosing their næringsspesifikasjon posts. Not part of ledger:write,
    # because it changes what *every* member's entries default to and what the
    # skattemelding says the books contain. A bookkeeper invited to post
    # payments should not be able to move a cost account onto the balance
    # sheet's grouping by accident; whoever administers the books may.
    LEDGER_CHART = "ledger:chart"
    # Making, seeing and stopping a server's integration keys. Owner-only, by
    # the owner's decision of 2026-11-26 (docs/agents-and-api.md rule 15): an
    # integration key sends invoices to customers without anybody's yes, so
    # whoever makes one must be somebody the company chose, as for billing.
    INTEGRATION_MANAGE = "integration:manage"
    # Creating and using AI agent keys for this company. Held by viewer and
    # above, and by ansatt (strictly narrowed to self-scoped time/employee
    # routes, never ledger:read), but deliberately withheld from revisor: an
    # external auditor reads the books, exports SAF-T and checks the audit trail
    # directly without minting long-lived automated credentials.
    AGENT_KEY_CREATE = "agent_key:create"
    # Self-scoped time tracking on timelister.myntos.no (own hours, live clock,
    # own timesheet periods, and non-financial project list). Deliberately
    # separate from ledger:read/write so invited staff and their AI have zero
    # visibility into the company's books, rates, or colleagues.
    TIME_SELF_READ = "time:self:read"
    TIME_SELF_WRITE = "time:self:write"
    # Self-scoped employee portal on ansatt.myntos.no (own payslips, own shifts
    # and open shifts, own vacation/absence, own expense/travel claims).
    EMPLOYEE_SELF_READ = "employee:self:read"
    EMPLOYEE_SELF_WRITE = "employee:self:write"
    # Isolated employee KI assistant sharing the company's KI quota and models
    # with context restricted strictly to the caller's own hours, shifts,
    # vacation, payslips, and allowed project names (never books or colleagues).
    EMPLOYEE_KI = "employee:ki"
    # Pre-sales quote and order confirmation capabilities, kept distinct from
    # ledger:read/write so a salesperson can draft, edit, and send quotes and
    # order confirmations, manage customers, and pick products without ever
    # seeing invoices, suppliers, bank accounts, payroll, or the books.
    QUOTES_READ = "quotes:read"
    QUOTES_WRITE = "quotes:write"
    # Outgoing sales invoicing capabilities, kept distinct from ledger:read/write
    # so a sales/invoicing role can issue invoices, credit notes, reminders,
    # recurring invoices, and maintain products without seeing general ledger
    # vouchers, bank balances, payment booking, suppliers, payroll, or settings.
    INVOICES_READ = "invoices:read"
    INVOICES_WRITE = "invoices:write"
    CUSTOMERS_READ = "customers:read"
    CUSTOMERS_WRITE = "customers:write"
    PRODUCTS_READ = "products:read"
    PRODUCTS_WRITE = "products:write"


_TILBUD: frozenset[Permission] = frozenset(
    {
        Permission.QUOTES_READ,
        Permission.QUOTES_WRITE,
        Permission.CUSTOMERS_READ,
        Permission.CUSTOMERS_WRITE,
        Permission.PRODUCTS_READ,
    }
)
_FAKTURA: frozenset[Permission] = _TILBUD | {
    Permission.INVOICES_READ,
    Permission.INVOICES_WRITE,
    Permission.PRODUCTS_WRITE,
}
_EMPLOYEE: frozenset[Permission] = frozenset(
    {
        Permission.TIME_SELF_READ,
        Permission.TIME_SELF_WRITE,
        Permission.EMPLOYEE_SELF_READ,
        Permission.EMPLOYEE_SELF_WRITE,
        Permission.EMPLOYEE_KI,
        Permission.AGENT_KEY_CREATE,
    }
)
_REVISOR: frozenset[Permission] = frozenset(
    {
        Permission.ORGANIZATION_READ,
        Permission.MEMBER_READ,
        Permission.LEDGER_READ,
        Permission.INVOICES_READ,
        Permission.QUOTES_READ,
        Permission.CUSTOMERS_READ,
        Permission.PRODUCTS_READ,
    }
)
_VIEWER: frozenset[Permission] = _REVISOR | {
    Permission.AGENT_KEY_CREATE,
    Permission.TIME_SELF_READ,
    Permission.EMPLOYEE_SELF_READ,
}
_MEMBER: frozenset[Permission] = _VIEWER | {
    Permission.LEDGER_WRITE,
    Permission.INVOICES_WRITE,
    Permission.QUOTES_WRITE,
    Permission.CUSTOMERS_WRITE,
    Permission.PRODUCTS_WRITE,
    Permission.TIME_SELF_WRITE,
    Permission.EMPLOYEE_SELF_WRITE,
    Permission.EMPLOYEE_KI,
}
_REGNSKAPSFORER: frozenset[Permission] = _MEMBER | {
    Permission.LEDGER_CLOSE,
    Permission.LEDGER_CHART,
}
_ADMIN: frozenset[Permission] = _REGNSKAPSFORER | {
    Permission.ORGANIZATION_MANAGE,
    Permission.MEMBER_MANAGE,
}
_OWNER: frozenset[Permission] = _ADMIN | {
    Permission.ORGANIZATION_DELETE,
    Permission.BILLING_MANAGE,
    Permission.INTEGRATION_MANAGE,
}

ROLE_PERMISSIONS: Mapping[OrganizationRole, frozenset[Permission]] = {
    OrganizationRole.OWNER: _OWNER,
    OrganizationRole.ADMIN: _ADMIN,
    OrganizationRole.REGNSKAPSFORER: _REGNSKAPSFORER,
    OrganizationRole.MEMBER: _MEMBER,
    OrganizationRole.VIEWER: _VIEWER,
    OrganizationRole.REVISOR: _REVISOR,
    OrganizationRole.EMPLOYEE: _EMPLOYEE,
    OrganizationRole.FAKTURA: _FAKTURA,
    OrganizationRole.TILBUD: _TILBUD,
}


def permissions_for(role: OrganizationRole) -> frozenset[Permission]:
    return ROLE_PERMISSIONS[role]


def has_permission(role: OrganizationRole, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]


def require_permission(role: OrganizationRole, permission: Permission) -> None:
    """Raise :class:`PermissionDeniedError` unless ``role`` carries ``permission``."""
    if not has_permission(role, permission):
        raise PermissionDeniedError(f"role '{role.value}' lacks permission '{permission.value}'")


def require_can_grant_role(actor_role: OrganizationRole, target_role: OrganizationRole) -> None:
    """Check that ``actor_role`` may hand out ``target_role``.

    Two rules. First, managing members at all needs
    :attr:`Permission.MEMBER_MANAGE`. Second, the one that is easy to miss:
    only an owner may create another owner: without it an admin could promote
    themselves to owner and take over billing and deletion rights, which makes
    the owner/admin distinction decorative.
    """
    require_permission(actor_role, Permission.MEMBER_MANAGE)
    if target_role is OrganizationRole.OWNER and actor_role is not OrganizationRole.OWNER:
        raise PermissionDeniedError("only an owner can grant the owner role")


def require_can_change_member(actor_role: OrganizationRole, current_role: OrganizationRole) -> None:
    """Check that ``actor_role`` may modify or remove a member holding ``current_role``.

    The mirror of :func:`require_can_grant_role`: demoting or removing an owner
    is an owner-only act, or an admin could simply delete the owners instead of
    promoting themselves.
    """
    require_permission(actor_role, Permission.MEMBER_MANAGE)
    if current_role is OrganizationRole.OWNER and actor_role is not OrganizationRole.OWNER:
        raise PermissionDeniedError("only an owner can modify another owner")


def require_owner_remains(
    *, owner_count: int, current_role: OrganizationRole, new_role: OrganizationRole | None
) -> None:
    """Refuse changes that would leave an organization with no owner.

    ``new_role`` is ``None`` when the member is being removed. An organization
    without an owner cannot be billed, cannot appoint anyone, and cannot be
    deleted; it is unrecoverable without operator intervention, so it must not
    be reachable through the API.
    """
    if current_role is not OrganizationRole.OWNER:
        return
    if new_role is OrganizationRole.OWNER:
        return
    if owner_count <= 1:
        raise LastOwnerError(
            "the organization would be left without an owner; appoint another owner first"
        )
