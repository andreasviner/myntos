"""Operator CLI for ZTL Payment V2 connectivity, webhooks, and background sweeps.

Split out of :mod:`myntos.integrations.ztl_sync` so the background sweep engine
and the operator CLI stay focused and modular. Invoke via
``python -m myntos.integrations.ztl_sync <subcommand>`` (or call
:func:`myntos.integrations.ztl_sync.main`).
"""

from __future__ import annotations

import argparse
import asyncio
import os
import stat
from collections import Counter
from pathlib import Path

from myntos.core.config import get_settings
from myntos.db.session import get_session_factory
from myntos.integrations import ztl
from myntos.integrations.ztl import (
    DEFAULT_WEBHOOK_EVENT_TYPES,
    ZTL_CLIENT,
    ZtlClient,
    ZtlWebhookSubscription,
)
from myntos.storage import get_storage


def _select_subscription(
    subs: tuple[ZtlWebhookSubscription, ...],
    *,
    subscription_id: str | None,
    target_url: str | None,
) -> ZtlWebhookSubscription | None:
    if subscription_id:
        wanted = subscription_id.strip()
        for sub in subs:
            if sub.subscription_id == wanted:
                return sub
        return None
    if target_url:
        wanted_url = target_url.strip().rstrip("/")
        for sub in subs:
            if sub.target_url.rstrip("/") == wanted_url:
                return sub
    if len(subs) == 1:
        return subs[0]
    return None


def _write_secret_file(path: Path, secret: str) -> None:
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in secret):
        raise ValueError("Webhook signing secret contains invalid control characters")
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    fd_owned = True
    try:
        os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        handle = os.fdopen(fd, "w", encoding="utf-8")
        fd_owned = False
        with handle:
            handle.write(f"ZTL_WEBHOOK_SIGNING_SECRET={secret}\n")
    except Exception:
        if fd_owned:
            os.close(fd)
        raise


def _resolve_bearer_from_env(bearer_env: str | None) -> str | None:
    if not bearer_env:
        return None
    env_name = bearer_env.strip()
    raw = os.environ.get(env_name, "").strip()
    if raw:
        return raw
    if env_name == "ZTL_WEBHOOK_BEARER_TOKEN":
        token = get_settings().ztl_webhook_bearer_token
        if token is not None and token.get_secret_value().strip():
            return token.get_secret_value().strip()
    return None


async def _cmd_check(client: ZtlClient = ZTL_CLIENT) -> int:
    settings = get_settings()
    creds = ztl.resolve_credentials()
    env = ztl.resolve_environment()
    print(f"environment:                {env}")
    if creds is None:
        print("credentials:                MISSING")
        return 1
    print(f"api_base_url:               {creds.api_base_url}")
    print(f"oidc_base_url:              {creds.oidc_base_url}")
    print(f"onboarding_base_url:        {creds.onboarding_base_url}")
    print(f"partner_id_set:             {bool(creds.partner_id)}")
    print(f"webhook_secret_configured:  {settings.ztl_webhook_configured}")

    await client._get_access_token(creds, force_refresh=True)
    print("oauth2_token:               OK")

    bank_counts: list[str] = []
    for cc in ("NO", "SE", "DK"):
        banks = await client.list_supported_banks(cc, force_refresh=True)
        bank_counts.append(f"{cc}={len(banks)}")
    print(f"supported_banks:            {', '.join(bank_counts)}")

    company_types = await client.list_supported_company_types("NO")
    codes = ", ".join(ct.code for ct in company_types) or "-"
    print(f"supported_company_types_no: {len(company_types)} ({codes})")

    subs = await client.list_webhook_subscriptions()
    print(f"webhook_subscriptions:      {len(subs)}")
    for sub in subs:
        print(
            f"  - id={sub.subscription_id} enabled={sub.enabled} "
            f"url={sub.target_url} bearer={sub.has_bearer_token} "
            f"events={','.join(sub.event_types)}"
        )
    return 0


async def _cmd_status(client: ZtlClient = ZTL_CLIENT) -> int:
    settings = get_settings()
    creds = ztl.resolve_credentials()
    print(f"environment:                {ztl.resolve_environment()}")
    print(f"api_base_url:               {creds.api_base_url if creds else '-'}")
    print(f"webhook_secret_configured:  {settings.ztl_webhook_configured}")
    subs = await client.list_webhook_subscriptions()
    print(f"subscriptions:              {len(subs)}")
    for sub in subs:
        print(
            f"\n[{sub.subscription_id}] enabled={sub.enabled} "
            f"bearer={sub.has_bearer_token} url={sub.target_url}"
        )
        print(f"  events: {', '.join(sub.event_types)}")
        page = await client.list_webhook_deliveries(sub.subscription_id, limit=50)
        counts = Counter(d.status for d in page.deliveries)
        summary_str = ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) if counts else "none"
        print(f"  recent_deliveries ({len(page.deliveries)}): {summary_str}")
        if page.deliveries:
            latest = page.deliveries[0]
            print(
                f"  latest: id={latest.delivery_id} event={latest.event_type} "
                f"status={latest.status} http={latest.last_response_code or '-'} "
                f"attempts={latest.attempt_count}"
            )
    return 0


async def _cmd_on(
    *,
    target_url: str,
    event_types: list[str],
    bearer_env: str | None,
    output_path: Path | None,
    client: ZtlClient = ZTL_CLIENT,
) -> int:
    bearer_token = _resolve_bearer_from_env(bearer_env)
    if bearer_env and not bearer_token:
        print(f"Environment variable {bearer_env} is empty or unset; aborting.")
        return 1

    subs = await client.list_webhook_subscriptions()
    existing = _select_subscription(subs, subscription_id=None, target_url=target_url)
    if existing is not None:
        updated = await client.update_webhook_subscription(
            existing.subscription_id,
            target_url=target_url,
            event_types=event_types,
        )
        if bearer_token:
            updated = await client.rotate_webhook_bearer_token(
                updated.subscription_id, bearer_token=bearer_token
            )
        print(
            f"Updated ZTL webhook subscription {updated.subscription_id} "
            f"-> {updated.target_url} ({', '.join(updated.event_types)})"
        )
        return 0

    if output_path is None:
        print("Pass --secret-out <path> to create a ZTL webhook (signing key is never printed).")
        return 2
    created = await client.create_webhook_subscription(
        target_url=target_url,
        event_types=event_types,
        bearer_token=bearer_token,
    )
    print(
        f"Created ZTL webhook subscription {created.subscription.subscription_id} "
        f"-> {created.subscription.target_url} ({', '.join(created.subscription.event_types)})"
    )
    _write_secret_file(output_path, created.signing_secret)
    print(f"Saved one-time webhook key file (mode 0600) to {output_path}")
    return 0


async def _cmd_off(
    *,
    subscription_id: str | None,
    target_url: str | None,
    client: ZtlClient = ZTL_CLIENT,
) -> int:
    subs = await client.list_webhook_subscriptions()
    target = _select_subscription(subs, subscription_id=subscription_id, target_url=target_url)
    if target is None:
        print("No matching ZTL webhook subscription found.")
        return 1
    await client.delete_webhook_subscription(target.subscription_id)
    print(f"Deleted ZTL webhook subscription {target.subscription_id} ({target.target_url}).")
    return 0


async def _cmd_test(
    *,
    subscription_id: str | None,
    target_url: str | None,
    client: ZtlClient = ZTL_CLIENT,
) -> int:
    subs = await client.list_webhook_subscriptions()
    target = _select_subscription(subs, subscription_id=subscription_id, target_url=target_url)
    if target is None:
        print("No matching ZTL webhook subscription found.")
        return 1
    result = await client.test_webhook_subscription(target.subscription_id)
    print(f"subscription_id: {target.subscription_id}")
    print(f"delivery_id:     {result.delivery_id}")
    print(f"succeeded:       {result.succeeded}")
    if result.error:
        print(f"error:           {result.error}")
    return 0 if result.succeeded else 1


async def _cmd_deliveries(
    *,
    subscription_id: str | None,
    target_url: str | None,
    status_filter: str | None,
    cursor: str | None,
    limit: int,
    client: ZtlClient = ZTL_CLIENT,
) -> int:
    subs = await client.list_webhook_subscriptions()
    target = _select_subscription(subs, subscription_id=subscription_id, target_url=target_url)
    if target is None:
        print("No matching ZTL webhook subscription found.")
        return 1
    page = await client.list_webhook_deliveries(
        target.subscription_id,
        cursor=cursor,
        status=status_filter,
        limit=limit,
    )
    print(f"subscription_id: {target.subscription_id} ({len(page.deliveries)} deliveries)")
    for d in page.deliveries:
        created = d.created_at.isoformat() if d.created_at else "-"
        http_label = str(d.last_response_code or "-")
        print(
            f"  {d.delivery_id}  {d.status:<11}  http={http_label:<4} "
            f"attempts={d.attempt_count:<2}  {d.event_type}  {created}"
            + (f"  err={d.last_error}" if d.last_error else "")
        )
    if page.next_cursor:
        print(f"next_cursor:     {page.next_cursor}")
    return 0


async def _cmd_retry(
    *,
    delivery_id: str,
    subscription_id: str | None,
    target_url: str | None,
    client: ZtlClient = ZTL_CLIENT,
) -> int:
    subs = await client.list_webhook_subscriptions()
    target = _select_subscription(subs, subscription_id=subscription_id, target_url=target_url)
    if target is None:
        print("No matching ZTL webhook subscription found.")
        return 1
    res = await client.retry_webhook_delivery(target.subscription_id, delivery_id)
    print(f"Queued retry for delivery {res.delivery_id} on subscription {target.subscription_id}.")
    return 0


async def _cmd_rotate_secret(
    *,
    subscription_id: str | None,
    target_url: str | None,
    output_path: Path | None,
    client: ZtlClient = ZTL_CLIENT,
) -> int:
    subs = await client.list_webhook_subscriptions()
    target = _select_subscription(subs, subscription_id=subscription_id, target_url=target_url)
    if target is None:
        print("No matching ZTL webhook subscription found.")
        return 1
    if output_path is None:
        print("Pass --secret-out <path> to rotate the webhook key (signing key is never printed).")
        return 2
    rotated = await client.rotate_webhook_secret(target.subscription_id)
    print(f"Rotated signing key for subscription {rotated.subscription_id}.")
    _write_secret_file(output_path, rotated.signing_secret)
    print(f"Saved rotated webhook key file (mode 0600) to {output_path}")
    return 0


async def _cmd_sweep(*, sync_ais: bool, client: ZtlClient = ZTL_CLIENT) -> int:
    from myntos.integrations import ztl_sync

    sessions = get_session_factory()
    summary = await ztl_sync.sync_once(sessions, get_storage, client=client, sync_ais=sync_ais)
    print(f"onboardings_updated:   {summary.onboardings_updated}")
    print(f"payments_updated:      {summary.payments_updated}")
    print(f"consents_updated:      {summary.consents_updated}")
    print(f"consents_expiring_soon:{summary.consents_expiring_soon}")
    print(f"accounts_synced:       {summary.accounts_synced}")
    print(f"lines_new:             {summary.lines_new}")
    print(f"accounts_rate_limited: {summary.accounts_rate_limited}")
    print(f"errors:                {summary.errors}")
    return 0 if summary.errors == 0 else 1


def main(argv: list[str] | None = None, *, client: ZtlClient = ZTL_CLIENT) -> int:
    """Operator CLI for ZTL Payment V2 connectivity, webhooks, and background sweeps."""
    settings = get_settings()
    parser = argparse.ArgumentParser(
        prog="python -m myntos.integrations.ztl_sync",
        description="Manage ZTL Payment V2 connectivity, webhook subscriptions, and PSD2 sweeps.",
    )
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("check", help="Read-only connectivity, bank, company-type, and webhook check.")
    sub.add_parser("status", help="List configured ZTL webhook subscriptions and delivery stats.")

    p_on = sub.add_parser("on", help="Create or update the ZTL webhook subscription.")
    p_on.add_argument(
        "--url",
        default=settings.effective_ztl_webhook_url,
        help="Target HTTPS webhook URL (default: ZTL_WEBHOOK_URL).",
    )
    p_on.add_argument(
        "--bearer-env",
        default=None,
        help="Optional env var holding the webhook bearer token (never pass secrets on CLI).",
    )
    p_on.add_argument(
        "--event-types",
        nargs="+",
        default=list(DEFAULT_WEBHOOK_EVENT_TYPES),
        help="ZTL webhook event types to subscribe to.",
    )
    p_on.add_argument(
        "--secret-out",
        dest="output_path",
        type=Path,
        default=None,
        help="Write the one-time signing key to a mode-0600 file.",
    )

    p_off = sub.add_parser("off", help="Delete the matching ZTL webhook subscription.")
    p_off.add_argument("--id", dest="subscription_id", default=None)
    p_off.add_argument("--url", default=settings.effective_ztl_webhook_url)

    p_test = sub.add_parser("test", help="Trigger a ZTL webhook.test delivery.")
    p_test.add_argument("--id", dest="subscription_id", default=None)
    p_test.add_argument("--url", default=settings.effective_ztl_webhook_url)

    p_deliv = sub.add_parser("deliveries", help="List recent webhook deliveries.")
    p_deliv.add_argument("--id", dest="subscription_id", default=None)
    p_deliv.add_argument("--url", default=settings.effective_ztl_webhook_url)
    p_deliv.add_argument(
        "--status",
        choices=("PENDING", "IN_PROGRESS", "DELIVERED", "FAILED"),
        default=None,
    )
    p_deliv.add_argument("--cursor", default=None)
    p_deliv.add_argument("--limit", type=int, default=20)

    p_retry = sub.add_parser("retry", help="Queue a manual retry for a webhook delivery.")
    p_retry.add_argument("delivery_id")
    p_retry.add_argument("--id", dest="subscription_id", default=None)
    p_retry.add_argument("--url", default=settings.effective_ztl_webhook_url)

    p_rot = sub.add_parser("rotate-secret", help="Rotate the ZTL webhook HMAC signing secret.")
    p_rot.add_argument("--id", dest="subscription_id", default=None)
    p_rot.add_argument("--url", default=settings.effective_ztl_webhook_url)
    p_rot.add_argument("--secret-out", dest="output_path", type=Path, default=None)

    p_sweep = sub.add_parser("sweep", help="Run one ZTL background sweep pass now.")
    p_sweep.add_argument("--no-ais", action="store_true", help="Skip unattended AIS sync.")

    args = parser.parse_args(argv)

    if args.action == "check":
        return asyncio.run(_cmd_check(client=client))
    if args.action == "status":
        return asyncio.run(_cmd_status(client=client))
    if args.action == "on":
        return asyncio.run(
            _cmd_on(
                target_url=args.url,
                event_types=args.event_types,
                bearer_env=args.bearer_env,
                output_path=args.output_path,
                client=client,
            )
        )
    if args.action == "off":
        return asyncio.run(
            _cmd_off(
                subscription_id=args.subscription_id,
                target_url=args.url,
                client=client,
            )
        )
    if args.action == "test":
        return asyncio.run(
            _cmd_test(
                subscription_id=args.subscription_id,
                target_url=args.url,
                client=client,
            )
        )
    if args.action == "deliveries":
        return asyncio.run(
            _cmd_deliveries(
                subscription_id=args.subscription_id,
                target_url=args.url,
                status_filter=args.status,
                cursor=args.cursor,
                limit=args.limit,
                client=client,
            )
        )
    if args.action == "retry":
        return asyncio.run(
            _cmd_retry(
                delivery_id=args.delivery_id,
                subscription_id=args.subscription_id,
                target_url=args.url,
                client=client,
            )
        )
    if args.action == "rotate-secret":
        return asyncio.run(
            _cmd_rotate_secret(
                subscription_id=args.subscription_id,
                target_url=args.url,
                output_path=args.output_path,
                client=client,
            )
        )
    if args.action == "sweep":
        return asyncio.run(_cmd_sweep(sync_ais=not args.no_ais, client=client))
    return 2
