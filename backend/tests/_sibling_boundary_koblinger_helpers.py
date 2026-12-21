"""Commerce connector fixture builders for ``test_sibling_company_boundary.py``."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable
from datetime import date

from fastapi.testclient import TestClient

from myntos.core.clock import utc_now
from tests.conftest import write

THIS_YEAR = utc_now().year


def a_commerce_connection(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A generic signed-webhook commerce connection owned by the sibling company."""
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/koblinger",
        json={
            "provider": "generic_webhook",
            "display_name": "Hemmelig Kasse 1",
            "verify_connection": False,
        },
    )
    assert created.status_code == 201, created.text
    conn_id = int(created.json()["connection"]["id"])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/koblinger")
        assert owner.status_code == 200, owner.text
        assert any(c["id"] == conn_id for c in owner.json()["connections"])

    return conn_id, readable


def a_commerce_event(client: TestClient, company_id: int) -> tuple[int, Callable[[], None]]:
    """A staged commerce event ingested via signed webhook for the sibling company."""
    created = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/koblinger",
        json={
            "provider": "generic_webhook",
            "display_name": "Hemmelig Nettbutikk",
            "verify_connection": False,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    public_id = body["connection"]["public_id"]
    secret = body["webhook_secret"]
    assert isinstance(secret, str) and secret

    payload = {
        "event_id": f"sibling-ev-{company_id}-{public_id[:8]}",
        "event_kind": "settlement",
        "event_date": date(THIS_YEAR, 4, 15).isoformat(),
        "reference": "SETT-SIBLING-1",
        "description": "Hemmelig oppgjør",
        "currency": "NOK",
        "sales_lines": [{"tax_code": "3", "gross_amount": "1250.00"}],
        "fees": "25.00",
        "net_amount": "1225.00",
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()

    hook = client.post(
        f"/api/v1/webhooks/koblinger/{public_id}",
        content=raw,
        headers={
            "Content-Type": "application/json",
            "X-Myntos-Signature": f"sha256={sig}",
        },
    )
    assert hook.status_code == 200, hook.text
    event_id = int(hook.json()["event_ids"][0])

    def readable() -> None:
        owner = client.get(f"/api/v1/companies/{company_id}/koblinger/hendelser/{event_id}")
        assert owner.status_code == 200, owner.text
        assert owner.json()["id"] == event_id

    return event_id, readable
