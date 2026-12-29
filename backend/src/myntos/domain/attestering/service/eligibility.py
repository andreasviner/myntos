"""Strictest-union approval policy evaluation and step verification for attestering.

Shared across approval request workflows (:mod:`.requests`), payment/payout
blocking guards (:mod:`myntos.domain.attestering._guards`), and push
notification recipient resolution (:mod:`myntos.domain.notifications.service.events`)
so every check applies the exact same role, designated-approver, fallback, and
two-person rules.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from myntos.domain.attestering.models import (
    AttesteringRule,
    RequiredApproverRole,
)
from myntos.domain.attestering.service.rules import (
    _REQUIRED_ROLE_RANK,
    EffectiveRuleMatch,
    _role_satisfies,
)
from myntos.domain.identity.access import Permission, has_permission
from myntos.domain.identity.models import OrganizationRole


def is_valid_designated_approver(
    user_id: int,
    required_role: RequiredApproverRole,
    active_member_roles: Mapping[int, OrganizationRole],
) -> bool:
    """Return whether ``user_id`` is an active designated approver for ``required_role``.

    For non-OWNER rules, any active non-deleted member holding ``ledger:write``
    may act as the designated approver (for instance a department head with the
    ``member`` role). For ``OWNER`` rules, the designated approver must still
    hold ``OrganizationRole.OWNER``; demotion or deactivation falls back to
    another active owner.
    """
    role = active_member_roles.get(user_id)
    if role is None or not has_permission(role, Permission.LEDGER_WRITE):
        return False
    if required_role is RequiredApproverRole.OWNER:
        return role is OrganizationRole.OWNER
    return True


def effective_rules_list(
    effective: EffectiveRuleMatch | None,
    fallback_rule: AttesteringRule | None = None,
) -> tuple[AttesteringRule, ...]:
    """Return the active matching rules, falling back to a snapshotted rule when none match."""
    if effective is not None and effective.matching_rules:
        return effective.matching_rules
    if fallback_rule is not None:
        return (fallback_rule,)
    return ()


def _strictest_required_role(rules: Sequence[AttesteringRule]) -> RequiredApproverRole:
    if not rules:
        return RequiredApproverRole.ADMIN
    return max(
        (RequiredApproverRole(r.required_role) for r in rules),
        key=lambda r: _REQUIRED_ROLE_RANK[r],
    )


def _active_designated_ids(
    rules: Sequence[AttesteringRule],
    active_member_roles: Mapping[int, OrganizationRole],
) -> tuple[int, ...]:
    ordered: list[int] = []
    for rule in rules:
        uid = rule.approver_user_id
        if uid is None or uid in ordered:
            continue
        if is_valid_designated_approver(
            uid, RequiredApproverRole(rule.required_role), active_member_roles
        ):
            ordered.append(uid)
    return tuple(ordered)


def steps_satisfy_rules(
    rules: Sequence[AttesteringRule],
    approved_actor_ids: Iterable[int],
    active_member_roles: Mapping[int, OrganizationRole],
    *,
    min_approvals: int = 1,
) -> bool:
    """Return True iff the distinct ``approved_actor_ids`` satisfy every rule in ``rules``."""
    actors = set(approved_actor_ids)
    required_min = max(1, min_approvals)
    if len(actors) < required_min:
        return False

    if not rules:
        qualified = sum(
            1
            for uid in actors
            if uid in active_member_roles
            and _role_satisfies(active_member_roles[uid], RequiredApproverRole.ADMIN)
        )
        return qualified >= required_min

    for rule in rules:
        req_role = RequiredApproverRole(rule.required_role)
        needed = 2 if rule.require_two_approvers else 1
        if len(actors) < needed:
            return False
        designated = rule.approver_user_id
        if designated is not None:
            if is_valid_designated_approver(designated, req_role, active_member_roles):
                if designated not in actors:
                    return False
                if needed == 2:
                    others = actors - {designated}
                    if not any(
                        uid in active_member_roles
                        and _role_satisfies(active_member_roles[uid], req_role)
                        for uid in others
                    ):
                        return False
            else:
                # Designated approver left, was deactivated/deleted, or was
                # demoted below OWNER on an OWNER rule. Fallback requires
                # organization:manage AND _role_satisfies(role, req_role) so an
                # ADMIN can never substitute on an OWNER rule.
                has_fallback = any(
                    uid in active_member_roles
                    and has_permission(active_member_roles[uid], Permission.ORGANIZATION_MANAGE)
                    and _role_satisfies(active_member_roles[uid], req_role)
                    for uid in actors
                )
                if not has_fallback:
                    return False
                if needed == 2:
                    qualified = sum(
                        1
                        for uid in actors
                        if uid in active_member_roles
                        and _role_satisfies(active_member_roles[uid], req_role)
                    )
                    if qualified < 2:
                        return False
        else:
            qualified = sum(
                1
                for uid in actors
                if uid in active_member_roles
                and _role_satisfies(active_member_roles[uid], req_role)
            )
            if qualified < needed:
                return False
    return True


def required_approvals_for_rules(
    rules: Sequence[AttesteringRule],
    active_member_roles: Mapping[int, OrganizationRole],
    *,
    min_approvals: int = 1,
) -> int:
    """Return required approval steps (1 or 2) needed to satisfy the union of ``rules``."""
    if min_approvals >= 2 or any(r.require_two_approvers for r in rules):
        return 2
    active_designated = _active_designated_ids(rules, active_member_roles)
    if len(active_designated) >= 2:
        return 2
    if len(active_designated) == 1 and not steps_satisfy_rules(
        rules, active_designated, active_member_roles, min_approvals=1
    ):
        # Single designated approver alone does not satisfy another matching
        # stricter rule (for example an OWNER rule alongside a designated member).
        return 2
    return 1


def _refusal_reason(
    rules: Sequence[AttesteringRule],
    *,
    user_id: int,
    role: OrganizationRole,
    approved_actors: set[int],
    active_member_roles: Mapping[int, OrganizationRole],
    needed: int,
) -> str:
    """Produce a clear Norwegian Bokmål explanation for why ``user_id`` cannot approve."""
    for rule in rules:
        req_role = RequiredApproverRole(rule.required_role)
        designated = rule.approver_user_id
        if designated is not None:
            if is_valid_designated_approver(designated, req_role, active_member_roles):
                if designated not in approved_actors and user_id != designated:
                    if needed == 1:
                        return (
                            "denne regelen krever godkjenning fra den bestemte godkjenneren "
                            "som er valgt"
                        )
                    if approved_actors:
                        return "trinn to krever godkjenning fra den bestemte godkjenneren i regelen"
                    return (
                        "du har ikke tilstrekkelig rolle eller er ikke valgt godkjenner for "
                        "denne regelen"
                    )
                if (
                    needed == 2
                    and designated in approved_actors
                    and not _role_satisfies(role, req_role)
                ):
                    return f"trinn to krever rollen «{req_role.value}» eller høyere"
            elif not (
                has_permission(role, Permission.ORGANIZATION_MANAGE)
                and _role_satisfies(role, req_role)
            ):
                if req_role is RequiredApproverRole.OWNER:
                    return (
                        "valgt godkjenner har ikke lenger tilgang til selskapet; bare eier "
                        "kan godkjenne som reserve"
                    )
                return (
                    "valgt godkjenner har ikke lenger tilgang til selskapet; bare "
                    "administrator eller eier kan godkjenne som reserve"
                )
    strictest = _strictest_required_role(rules)
    if needed == 2 and approved_actors:
        return f"trinn to krever rollen «{strictest.value}» eller høyere"
    return f"denne attesteringen krever rollen «{strictest.value}» eller høyere"


def actor_eligible_for_rules(
    rules: Sequence[AttesteringRule],
    *,
    user_id: int,
    role: OrganizationRole,
    approved_actors: set[int],
    active_member_roles: Mapping[int, OrganizationRole],
    min_required_approvals: int = 1,
) -> tuple[bool, str | None]:
    """Return ``(eligible, refusal_reason)`` for a human user on an open request.

    Evaluates against the full strictest union of ``rules`` rather than a
    single snapshotted rule so designated-approver constraints, ``OWNER``
    fallbacks, and newly added stricter rules can never be bypassed.
    """
    if not has_permission(role, Permission.LEDGER_WRITE):
        return False, "rollen din har bare lesetilgang og kan ikke attestere dokumenter"

    sim_roles = dict(active_member_roles)
    sim_roles[user_id] = role
    needed = required_approvals_for_rules(rules, sim_roles, min_approvals=min_required_approvals)
    candidate_actors = approved_actors | {user_id}

    if len(candidate_actors) >= needed:
        if steps_satisfy_rules(rules, candidate_actors, sim_roles, min_approvals=needed):
            return True, None
        return False, _refusal_reason(
            rules,
            user_id=user_id,
            role=role,
            approved_actors=approved_actors,
            active_member_roles=sim_roles,
            needed=needed,
        )

    # Step 1 of a 2-step request: allow ``user_id`` only if they satisfy at
    # least one rule's step-1 requirement and leave a completable step 2.
    missing_designated = [uid for uid in _active_designated_ids(rules, sim_roles) if uid != user_id]
    if len(missing_designated) > 1:
        return False, _refusal_reason(
            rules,
            user_id=user_id,
            role=role,
            approved_actors=approved_actors,
            active_member_roles=sim_roles,
            needed=needed,
        )
    if len(missing_designated) == 1:
        partner = missing_designated[0]
        if steps_satisfy_rules(rules, {user_id, partner}, sim_roles, min_approvals=2):
            return True, None
        return False, _refusal_reason(
            rules,
            user_id=user_id,
            role=role,
            approved_actors=approved_actors,
            active_member_roles=sim_roles,
            needed=needed,
        )

    # No other active designated approver remains. Allow ``user_id`` on step 1
    # iff there exists a valid hypothetical step-2 partner (highest role OWNER,
    # non-designated) such that ``{user_id, partner}`` satisfies every active
    # rule. This preserves strict 2-approver role rules (e.g. a MEMBER cannot
    # take step 1 of an ADMIN 2-step rule) while avoiding asymmetric step-1
    # deadlocks when combining a 1-step OWNER rule with a 2-step ADMIN rule or
    # a designated MEMBER rule with a departed-approver OWNER fallback rule.
    hypothetical_partner_id = min(min(sim_roles, default=0), 0) - 1
    sim_with_partner = dict(sim_roles)
    sim_with_partner[hypothetical_partner_id] = OrganizationRole.OWNER
    if steps_satisfy_rules(
        rules,
        {user_id, hypothetical_partner_id},
        sim_with_partner,
        min_approvals=needed,
    ):
        return True, None
    return False, _refusal_reason(
        rules,
        user_id=user_id,
        role=role,
        approved_actors=approved_actors,
        active_member_roles=sim_roles,
        needed=needed,
    )
