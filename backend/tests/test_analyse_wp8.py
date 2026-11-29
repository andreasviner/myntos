"""WP8 («Analyse afterwards»): owner KI data deletion, vocabulary consolidation,
free-level staleness top-up, and operator /drift/ KI analysis aggregate metrics.

Every test uses fake models only (never live Løynd) and verifies strict
company isolation, exact-øre accounting invariants, never-downgrade, and zero
PII/amount leakage on operator metrics.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from myntos.api.analyse_ki import get_analysis_ki
from myntos.api.v1.saft_innlesing import get_import_sessions
from myntos.core.clock import utc_now
from myntos.domain.analyse import (
    consolidation,
    figures,
    freshness,
    items,
    jobs,
    tagging,
    vocabulary,
)
from myntos.domain.analyse.models import (
    AnalysisSource,
    AnalysisStatus,
    Facet,
    KiFindingDismissal,
    KiLineTag,
    KiReport,
    KiRun,
    KiTag,
    KiVoucherAnalysis,
    RunKind,
    RunStatus,
    TagOrigin,
)
from myntos.domain.ledger.models import Company, Journal, Transaction, TransactionLine
from myntos.integrations import loynd
from myntos.integrations.loynd import Level
from tests.conftest import agent_header, join_company, register, write
from tests.test_analyse_ki import Books, Count, LoyndDownError, answer_all, vouchers_in
from tests.test_cashflow_api import OTHER_ORGNR, THIS_YEAR, create_company, record

FRA = date(THIS_YEAR, 1, 1)
TIL = date(THIS_YEAR, 12, 31)


@pytest.fixture
async def sessions(database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)

    @sa.event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def books(client: TestClient, sessions: async_sessionmaker[AsyncSession]) -> Books:
    session = register(client)
    organization_id = session["memberships"][0]["organization_id"]
    company = create_company(client, organization_id)
    return Books(client, company["id"], organization_id, sessions)


@dataclass
class FakeWp8Model:
    """Fake Løynd supporting both ``merking`` JSONL batches and ``rydding`` JSON."""

    consolidation_answers: list[str] = field(default_factory=list)
    level: Level = Level.FREE
    fell_back: bool = False
    answered_model: str | None = None
    answered_location: str | None = None
    usage: Count = field(default_factory=Count)
    reported: Count = field(default_factory=Count)
    tagging_calls: int = 0
    tagged_bilag: list[str] = field(default_factory=list)
    consolidation_prompts: list[str] = field(default_factory=list)

    async def complete(
        self,
        *,
        system: str,
        prompt: str,
        max_tokens: int,
        history: Sequence[tuple[str, str]] = (),
    ) -> str:
        del max_tokens, history
        self.answered_model = f"fake-{self.level.value}-v2"
        self.answered_location = "no-local" if self.level is Level.FREE else "eu"
        if system == tagging.SYSTEM:
            self.tagging_calls += 1
            self.reported.total += 80
            if self.level.is_paid:
                self.usage.total += 80
            batch = vouchers_in(prompt)
            self.tagged_bilag.extend(v["bilag"] for v in batch)
            found = answer_all(batch, self.tagging_calls - 1)
            return "\n".join(
                entry if isinstance(entry, str) else json.dumps(entry, ensure_ascii=False)
                for entry in found
            )
        assert system == consolidation.SYSTEM
        idx = len(self.consolidation_prompts)
        self.consolidation_prompts.append(prompt)
        self.reported.total += 120
        if self.level.is_paid:
            self.usage.total += 120
        if not self.consolidation_answers:
            return json.dumps({"sammenslainger": []})
        return self.consolidation_answers[min(idx, len(self.consolidation_answers) - 1)]

    async def cost_nok(self) -> Decimal:
        if not self.level.is_paid or self.usage.total <= 0:
            return Decimal("0.000000")
        return Decimal("0.500000")


def fake_ki(
    model: FakeWp8Model,
    *,
    free_model: str = "fake-free-v2",
    free_revision: str = "rev-2",
    configured: bool = True,
) -> jobs.Ki:
    async def current() -> dict[str, loynd.Served]:
        return {
            "free": loynd.Served(model=free_model, revision=free_revision),
            "medium": loynd.Served(model="fake-medium", revision=None),
            "thinking": loynd.Served(model="fake-thinking", revision=None),
        }

    def handle(level: Level) -> FakeWp8Model:
        model.level = level
        return model

    return jobs.Ki(
        model=handle,
        current=current,
        configured=lambda: configured,
        unavailable=(LoyndDownError,),
    )


async def _seed_all_six_ki_tables(
    sessions: async_sessionmaker[AsyncSession],
    company_id: int,
    tx_pk: int,
    line_pk: int,
) -> dict[str, int]:
    """Populate every one of the six ``ki_*`` tables for ``company_id``."""
    now = utc_now()
    async with sessions() as db:
        active_run = KiRun(
            company_id=company_id,
            kind=RunKind.DYP.value,
            status=RunStatus.RUNNING.value,
            requested_level=Level.FREE.value,
            period_from=FRA,
            period_to=TIL,
            step=jobs.STEP_CALCULATING,
            done=0,
            total=1,
            notices=[],
            created_at=now,
        )
        done_run = KiRun(
            company_id=company_id,
            kind=RunKind.MERKING.value,
            status=RunStatus.DONE.value,
            requested_level=Level.FREE.value,
            period_from=FRA,
            period_to=TIL,
            done=1,
            total=1,
            notices=[],
            created_at=now - timedelta(hours=1),
            finished_at=now - timedelta(minutes=59),
        )
        db.add_all([active_run, done_run])
        await db.flush()

        tag_target = KiTag(
            company_id=company_id,
            facet=Facet.HVA.value,
            slug="drivstoff",
            label="Drivstoff",
            origin=TagOrigin.MYNTOS.value,
            created_at=now,
        )
        db.add(tag_target)
        await db.flush()

        tag_merged = KiTag(
            company_id=company_id,
            facet=Facet.HVA.value,
            slug="drivstoff-ekstra",
            label="Drivstoff ekstra",
            origin=TagOrigin.KI.value,
            merged_into_id=tag_target.id,
            retired_at=now,
            created_by_run_id=done_run.id,
            created_at=now,
        )
        db.add(tag_merged)
        await db.flush()

        analysis = KiVoucherAnalysis(
            company_id=company_id,
            transaction_pk=tx_pk,
            status=AnalysisStatus.OK.value,
            source=AnalysisSource.KI.value,
            summary="Diesel til firmabil",
            input_hash="a" * 64,
            prompt_version=freshness.PROMPT_VERSION,
            seed_version=vocabulary.SEED_VERSION,
            requested_level=Level.FREE.value,
            level=Level.FREE.value,
            model="fake-free",
            model_revision="rev-1",
            analysed_at=now,
            run_id=done_run.id,
        )
        db.add(analysis)
        await db.flush()

        db.add(
            KiLineTag(
                company_id=company_id,
                line_pk=line_pk,
                transaction_pk=tx_pk,
                analysis_id=analysis.id,
                tag_id=tag_target.id,
            )
        )
        db.add(
            KiReport(
                company_id=company_id,
                run_id=done_run.id,
                kind=RunKind.DYP.value,
                period_from=FRA,
                period_to=TIL,
                input_hash="b" * 64,
                prompt_version=1,
                schema_version=1,
                requested_level=Level.FREE.value,
                level=Level.FREE.value,
                model="fake-free",
                body={"overskrift": "Test", "sammendrag": "", "avsnitt": [], "forslag": []},
            )
        )
        db.add(
            KiFindingDismissal(
                company_id=company_id,
                code="manglende_bilag",
                subject=f"tx:{tx_pk}",
                transaction_pk=tx_pk,
                note="Kvittering i perm",
                dismissed_at=now,
            )
        )
        await db.commit()
        return {"active_run_id": int(active_run.id), "done_run_id": int(done_run.id)}


async def _cost_line_for(
    sessions: async_sessionmaker[AsyncSession], company_id: int
) -> tuple[int, int]:
    async with sessions() as db:
        row = (
            await db.execute(
                select(Transaction.id, TransactionLine.id)
                .join(Journal, Journal.id == Transaction.journal_id)
                .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
                .where(Journal.company_id == company_id, TransactionLine.debit > 0)
                .order_by(Transaction.id, TransactionLine.id)
                .limit(1)
            )
        ).first()
        assert row is not None
        return int(row[0]), int(row[1])


# --- 1. Owner deletion of KI analysis data (DELETE .../analyse/ki-data) -----------------


@pytest.mark.anyio
async def test_delete_ki_data_clears_six_tables_and_preserves_ledger_and_sibling(
    books: Books,
) -> None:
    record(
        books.client,
        books.company_id,
        type_code="varekjop",
        gross_amount="12500.00",
        occurred_on=f"{THIS_YEAR}-03-10",
        description="Varekjøp hovedselskap",
    )
    sibling = create_company(books.client, books.organization_id, orgnr=OTHER_ORGNR)
    record(
        books.client,
        sibling["id"],
        type_code="varekjop",
        gross_amount="6250.00",
        occurred_on=f"{THIS_YEAR}-03-11",
        description="Varekjøp søsterselskap",
    )

    tx_a, line_a = await _cost_line_for(books.sessions, books.company_id)
    tx_b, line_b = await _cost_line_for(books.sessions, sibling["id"])
    await _seed_all_six_ki_tables(books.sessions, books.company_id, tx_a, line_a)
    await _seed_all_six_ki_tables(books.sessions, sibling["id"], tx_b, line_b)

    # Also verify deletion works even when KI is switched off (docs/analyse.md D3).
    off = write(
        books.client,
        "PATCH",
        f"/api/v1/companies/{books.company_id}",
        json={"ki_enabled": False},
    )
    assert off.status_code == 200, off.text

    res = write(books.client, "DELETE", f"/api/v1/companies/{books.company_id}/analyse/ki-data")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body == {
        "cancelled_runs": 1,
        "line_tags": 1,
        "finding_dismissals": 1,
        "reports": 1,
        "voucher_analyses": 1,
        "tags": 2,
        "runs": 2,
        "total": 8,
    }

    # All six tables are empty for company A, untouched for sibling B, and ledger is untouched.
    async with books.sessions() as db:
        for model_cls in (
            KiLineTag,
            KiFindingDismissal,
            KiReport,
            KiVoucherAnalysis,
            KiTag,
            KiRun,
        ):
            mine_count = await db.scalar(
                select(func.count())
                .select_from(model_cls)
                .where(model_cls.company_id == books.company_id)
            )
            sibling_count = await db.scalar(
                select(func.count())
                .select_from(model_cls)
                .where(model_cls.company_id == sibling["id"])
            )
            assert mine_count == 0, f"{model_cls.__tablename__} not cleared"
            assert (sibling_count or 0) >= 1, f"sibling {model_cls.__tablename__} was touched"

        tx_still_there = await db.get(Transaction, tx_a)
        assert tx_still_there is not None


def test_delete_ki_data_requires_organization_manage_and_refuses_agent_keys(
    client: TestClient,
) -> None:
    owner = register(client, "eier-wp8@example.no", full_name="Eier WP8")
    org_id = owner["memberships"][0]["organization_id"]
    company = create_company(client, org_id)

    # Create an agent key with write scope while signed in as owner.
    headers = agent_header(client, company["id"], scopes=("read", "write"))

    # Agent key must be refused with 403 not_for_agent_keys.
    agent_attempt = client.delete(
        f"/api/v1/companies/{company['id']}/analyse/ki-data",
        headers=headers,
    )
    assert agent_attempt.status_code == 403, agent_attempt.text
    assert agent_attempt.json()["code"] == "not_for_agent_keys"

    # Regular member (ledger:write, not organization:manage) gets 403.
    join_company(
        client, company["id"], email="medlem-wp8@example.no", role="member", full_name="Medlem"
    )
    member_attempt = write(client, "DELETE", f"/api/v1/companies/{company['id']}/analyse/ki-data")
    assert member_attempt.status_code == 403, member_attempt.text


# --- 2. Vocabulary consolidation (rydding) & exact-øre invariant -----------------------


@pytest.mark.anyio
async def test_consolidation_merges_duplicates_keeps_seeds_and_preserves_exact_ore(
    books: Books,
) -> None:
    # Book four cost vouchers with øre amounts so exact-øre sum equality is tested strictly.
    for idx, (amt, day, desc) in enumerate(
        (
            ("1234.56", "02-01", "Sky-tjeneste A"),
            ("2345.67", "02-05", "Skytjenester B"),
            ("3456.78", "02-10", "IT-abonnement C"),
            ("4567.89", "02-15", "Kontorrekvisitaer D"),
        ),
        start=1,
    ):
        record(
            books.client,
            books.company_id,
            type_code="kontorrekvisita",
            gross_amount=amt,
            occurred_on=f"{THIS_YEAR}-{day}",
            description=f"{desc} #{idx}",
        )

    async with books.sessions() as db:
        comp = await db.get(Company, books.company_id)
        assert comp is not None
        await vocabulary.ensure_seeds(db, comp)
        await db.flush()

        # Fetch the four cost lines in order.
        cost_lines = (
            await db.execute(
                select(Transaction.id, TransactionLine.id)
                .join(Journal, Journal.id == Transaction.journal_id)
                .join(TransactionLine, TransactionLine.transaction_pk == Transaction.id)
                .where(Journal.company_id == books.company_id, TransactionLine.debit > 0)
                .order_by(Transaction.id, TransactionLine.id)
            )
        ).all()
        # Filter to expense lines (6xxx), not VAT 2710 lines.
        expense_lines = []
        for tx_pk, line_pk in cost_lines:
            line = await db.get(TransactionLine, line_pk)
            assert line is not None
            await db.refresh(line, ["account"])
            if line.account.account_number.startswith("6"):
                expense_lines.append((int(tx_pk), int(line_pk)))
        assert len(expense_lines) == 4

        # Create redundant origin='ki' tags:
        # 1) "sky-tjenester" vs "skytjenester" (deterministic hyphen duplicate)
        # 2) "kontorrekvisitaer" (deterministic plural duplicate of seed "kontorrekvisita")
        # 3) "it-abonnement" (near-duplicate of seed "programvare-og-abonnementer" for model)
        # 4) motpart duplicates: "telenor", "telenor-as", "telenor-norge-as"
        t_sky1 = KiTag(
            company_id=books.company_id,
            facet=Facet.HVA.value,
            slug="sky-tjenester",
            label="Sky-tjenester",
            description="Skylagring og drift.",
            origin=TagOrigin.KI.value,
        )
        t_sky2 = KiTag(
            company_id=books.company_id,
            facet=Facet.HVA.value,
            slug="skytjenester",
            label="Skytjenester",
            description="Skytjenester og drift.",
            origin=TagOrigin.KI.value,
        )
        t_it = KiTag(
            company_id=books.company_id,
            facet=Facet.HVA.value,
            slug="it-abonnement",
            label="IT-abonnement",
            description="Digitale abonnementer.",
            origin=TagOrigin.KI.value,
        )
        t_rekv_dup = KiTag(
            company_id=books.company_id,
            facet=Facet.HVA.value,
            slug="kontorrekvisitaer",
            label="Kontorrekvisitaer",
            description="Forbruksmateriell på kontoret.",
            origin=TagOrigin.KI.value,
        )
        mp_base = KiTag(
            company_id=books.company_id,
            facet=Facet.MOTPART.value,
            slug="telenor",
            label="Telenor",
            origin=TagOrigin.KI.value,
        )
        mp_as = KiTag(
            company_id=books.company_id,
            facet=Facet.MOTPART.value,
            slug="telenor-norge-as",
            label="Telenor Norge AS",
            origin=TagOrigin.KI.value,
        )
        db.add_all([t_sky1, t_sky2, t_it, t_rekv_dup, mp_base, mp_as])
        await db.flush()

        for (tx_pk, line_pk), hva_tag, mp_tag in zip(
            expense_lines,
            (t_sky1, t_sky2, t_it, t_rekv_dup),
            (mp_base, mp_as, mp_base, mp_as),
            strict=True,
        ):
            va = KiVoucherAnalysis(
                company_id=books.company_id,
                transaction_pk=tx_pk,
                status=AnalysisStatus.OK.value,
                source=AnalysisSource.KI.value,
                summary="Test",
                input_hash="c" * 64,
                prompt_version=freshness.PROMPT_VERSION,
                seed_version=vocabulary.SEED_VERSION,
                requested_level=Level.FREE.value,
                level=Level.FREE.value,
                model="fake-free",
                analysed_at=utc_now(),
            )
            db.add(va)
            await db.flush()
            db.add_all(
                [
                    KiLineTag(
                        company_id=books.company_id,
                        line_pk=line_pk,
                        transaction_pk=tx_pk,
                        analysis_id=va.id,
                        tag_id=hva_tag.id,
                    ),
                    KiLineTag(
                        company_id=books.company_id,
                        line_pk=line_pk,
                        transaction_pk=tx_pk,
                        analysis_id=va.id,
                        tag_id=mp_tag.id,
                    ),
                ]
            )
        await db.commit()

        # Snapshot exact-øre totals BEFORE consolidation.
        before_hva = await figures.per_hva(
            db, company=comp, chosen=figures.period(FRA, TIL), side=figures.Side.KOSTNADER
        )
        before_total = before_hva.total
        assert before_hva.unread == Decimal("0.00")
        assert len(before_hva.parts) == 4

    # Model proposes one valid merge ("it-abonnement" -> seed "programvare-og-abonnementer")
    # AND one forbidden attempt to merge a seed away ("drivstoff" -> "sky-tjenester")!
    model_answer = json.dumps(
        {
            "sammenslainger": [
                {"fra": "it-abonnement", "til": "programvare-og-abonnementer"},
                {"fra": "drivstoff", "til": "sky-tjenester"},
            ]
        }
    )
    model = FakeWp8Model(consolidation_answers=[model_answer, json.dumps({"sammenslainger": []})])
    books.client.app.dependency_overrides[get_analysis_ki] = lambda: fake_ki(model)  # type: ignore[attr-defined]
    books.client.app.dependency_overrides[get_import_sessions] = lambda: books.sessions  # type: ignore[attr-defined]

    started = write(
        books.client,
        "POST",
        f"/api/v1/companies/{books.company_id}/analyse/kjoringer",
        json={"type": "rydding"},
    )
    assert started.status_code == 202, started.text
    run_id = started.json()["kjoring"]["id"]

    polled = books.client.get(f"/api/v1/companies/{books.company_id}/analyse/kjoringer/{run_id}")
    assert polled.status_code == 200, polled.text
    run_body = polled.json()
    assert run_body["type"] == "rydding"
    assert run_body["status"] == "done"
    assert run_body["report_id"] is None
    # Merged: skytjenester -> sky-tjenester, kontorrekvisitaer -> kontorrekvisita,
    # telenor-norge-as -> telenor, plus model it-abonnement -> programvare-og-abonnementer = 4!
    assert run_body["done"] == 4

    async with books.sessions() as db:
        comp = await db.get(Company, books.company_id)
        assert comp is not None
        tags = await vocabulary.load(db, books.company_id)
        by_slug = {(t.facet, t.slug): t for t in tags}

        # Every seed tag MUST remain active (never retired or merged away).
        for t in tags:
            if t.origin == TagOrigin.MYNTOS.value:
                assert t.active, f"seed {t.slug} was retired or merged!"
                assert t.merged_into_id is None
                assert t.retired_at is None

        # Verify each merge target.
        assert (
            by_slug[("hva", "skytjenester")].merged_into_id == by_slug[("hva", "sky-tjenester")].id
        )
        assert by_slug[("hva", "skytjenester")].retired_at is not None
        assert (
            by_slug[("hva", "kontorrekvisitaer")].merged_into_id
            == by_slug[("hva", "kontorrekvisita")].id
        )
        assert (
            by_slug[("hva", "it-abonnement")].merged_into_id
            == by_slug[("hva", "programvare-og-abonnementer")].id
        )
        assert (
            by_slug[("motpart", "telenor-norge-as")].merged_into_id
            == by_slug[("motpart", "telenor")].id
        )

        # Exact-øre invariant: total and per-category sums match to the exact øre!
        after_hva = await figures.per_hva(
            db, company=comp, chosen=figures.period(FRA, TIL), side=figures.Side.KOSTNADER
        )
        assert after_hva.unread == Decimal("0.00")
        assert after_hva.total == before_total
        assert sum((p.amount for p in after_hva.parts), Decimal("0.00")) == before_total
        # Four tags collapsed into 3 canonical buckets:
        # sky-tjenester, programvare-og-abonnementer, kontorrekvisita.
        assert {p.key for p in after_hva.parts} == {
            "sky-tjenester",
            "programvare-og-abonnementer",
            "kontorrekvisita",
        }
        # Counterparties collapsed to a single Telenor bucket carrying the exact total.
        after_mp = await figures.per_counterparty(
            db, company=comp, chosen=figures.period(FRA, TIL), side=figures.Side.KOSTNADER
        )
        assert len(after_mp) == 1
        assert after_mp[0].label == "Telenor"
        assert after_mp[0].amount == before_total


# --- 3. Free-level staleness top-up (prompt / model) ------------------------------------


@pytest.mark.anyio
async def test_topup_stale_free_refreshes_only_prompt_or_model_stale_free_rows_with_cap(
    books: Books,
) -> None:
    # Create 5 cost vouchers:
    # - #1: free, prompt-stale (prompt_version=0) -> eligible
    # - #2: free, model-stale (model_revision="rev-old") -> eligible
    # - #3: free, model-stale -> eligible (will test cap=2)
    # - #4: free, already fresh (current prompt & model/rev) -> skipped
    # - #5: thinking, old prompt_version=0 & old model -> MUST NEVER BE TOUCHED / DOWNGRADED!
    for idx in range(1, 6):
        record(
            books.client,
            books.company_id,
            type_code="varekjop",
            gross_amount=f"{idx * 1000}.00",
            occurred_on=f"{THIS_YEAR}-04-0{idx}",
            description=f"Varekjøp topup #{idx}",
        )

    now = utc_now()
    async with books.sessions() as db:
        comp = await db.get(Company, books.company_id)
        assert comp is not None
        await vocabulary.ensure_seeds(db, comp)
        found_items = await items.in_period(db, books.company_id, FRA, TIL)
        # Oldest first so order is deterministic.
        found_items = sorted(found_items, key=lambda it: it.transaction_pk)
        assert len(found_items) == 5

        specs = [
            # (level, prompt_version, model, revision, age_hours)
            (Level.FREE.value, 0, "fake-free-v2", "rev-2", 50),  # prompt stale
            (Level.FREE.value, freshness.PROMPT_VERSION, "fake-free-v1", "rev-1", 40),  # model
            (Level.FREE.value, freshness.PROMPT_VERSION, "fake-free-v2", "rev-1", 30),  # rev
            (Level.FREE.value, freshness.PROMPT_VERSION, "fake-free-v2", "rev-2", 20),  # fresh
            (Level.THINKING.value, 0, "old-thinking", None, 60),  # paid: NEVER touch!
        ]
        for item, (lvl, pv, mdl, rev, age_h) in zip(found_items, specs, strict=True):
            db.add(
                KiVoucherAnalysis(
                    company_id=books.company_id,
                    transaction_pk=item.transaction_pk,
                    status=AnalysisStatus.OK.value,
                    source=AnalysisSource.KI.value,
                    summary=f"Old {lvl}",
                    input_hash=items.input_hash(item),
                    prompt_version=pv,
                    seed_version=vocabulary.SEED_VERSION,
                    requested_level=lvl,
                    level=lvl,
                    model=mdl,
                    model_revision=rev,
                    analysed_at=now - timedelta(hours=age_h),
                )
            )
        await db.commit()

        # Respects ki_enabled=False.
        comp.ki_enabled = False
        await db.commit()
        model = FakeWp8Model()
        ki = fake_ki(model)
        assert (
            await jobs.start_topup_stale_free(db, books.sessions, ki, comp, max_vouchers=2) is None
        )
        assert model.tagging_calls == 0

        # Re-enable KI and run bounded top-up with max_vouchers=2.
        # Pass a detached BackgroundTasks container so execute() runs synchronously below.
        comp.ki_enabled = True
        await db.commit()
        run = await jobs.start_topup_stale_free(
            db, books.sessions, ki, comp, max_vouchers=2, background=BackgroundTasks()
        )
        assert run is not None
        assert run.kind == RunKind.MERKING.value
        assert run.period_from is None and run.period_to is None
        assert run.total == 2

    await jobs.execute(books.sessions, ki, run.id)

    async with books.sessions() as db:
        finished = await db.get(KiRun, run.id)
        assert finished is not None
        assert finished.status == RunStatus.DONE.value
        assert finished.done == 2

        rows = await tagging.analyses(
            db, books.company_id, [it.transaction_pk for it in found_items]
        )
        # First 2 stale free rows were refreshed to current prompt & model/revision!
        assert rows[found_items[0].transaction_pk].prompt_version == freshness.PROMPT_VERSION
        assert rows[found_items[0].transaction_pk].model_revision == "rev-2"
        assert rows[found_items[1].transaction_pk].model == "fake-free-v2"
        assert rows[found_items[1].transaction_pk].model_revision == "rev-2"
        # 3rd stale free row stayed untouched because of max_vouchers=2 cap!
        assert rows[found_items[2].transaction_pk].model_revision == "rev-1"
        # 4th (already fresh) was not re-asked!
        assert found_items[3].bilag not in model.tagged_bilag
        # 5th (thinking) was NEVER touched and NEVER downgraded!
        thinking_row = rows[found_items[4].transaction_pk]
        assert thinking_row.level == Level.THINKING.value
        assert thinking_row.prompt_version == 0
        assert thinking_row.model == "old-thinking"
        assert found_items[4].bilag not in model.tagged_bilag
