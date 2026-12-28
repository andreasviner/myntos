"""Single registry of every core ORM model module.

Alembic autogenerate (``migrations/env.py``), live schema verification
(``myntos.db.verify_schema``), and schema parity tests all need every core
``Base`` subclass imported before inspecting ``Base.metadata``. Keeping the
list in one place prevents a newly added model module from silently dropping
out of migrations or schema checks.
"""

from __future__ import annotations

import importlib

CORE_MODEL_MODULES: tuple[str, ...] = (
    "myntos.aarsregnskap.models",
    "myntos.aksjonaer.models",
    "myntos.amelding.models",
    "myntos.auth.oauth_models",
    "myntos.auth.passkey_models",
    "myntos.domain.altinn.models",
    "myntos.domain.anlegg.models",
    "myntos.domain.arsoppgjor.landbruk_models",
    "myntos.domain.arsoppgjor.models",
    "myntos.domain.attestering.models",
    "myntos.domain.avtaler.models",
    "myntos.domain.bank.models",
    "myntos.domain.bank.payment_models",
    "myntos.domain.bilag.context_models",
    "myntos.domain.bilag.models",
    "myntos.domain.budsjett.models",
    "myntos.domain.byraa.models",
    "myntos.domain.crm.models",
    "myntos.domain.data_sharing.models",
    "myntos.domain.dokumentarkiv.models",
    "myntos.domain.faktura.models",
    "myntos.domain.faktura.portal_models",
    "myntos.domain.feedback.models",
    "myntos.domain.firmakort.models",
    "myntos.domain.forening.models",
    "myntos.domain.fravaer.models",
    "myntos.domain.frister.models",
    "myntos.domain.hr.models",
    "myntos.domain.identity.models",
    "myntos.domain.klima.models",
    "myntos.domain.koblinger.models",
    "myntos.domain.konsern.models",
    "myntos.domain.laan.models",
    "myntos.domain.lager.models",
    "myntos.domain.ledger.company_submodels",
    "myntos.domain.ledger.models",
    "myntos.domain.ledger.period_lock_models",
    "myntos.domain.ledger.voucher_models",
    "myntos.domain.leverandor.models",
    "myntos.domain.lonn.models",
    "myntos.domain.lonn.tax_card_models",
    "myntos.domain.mottak.autopost_models",
    "myntos.domain.mottak.models",
    "myntos.domain.mva.models",
    "myntos.domain.notifications.models",
    "myntos.domain.peppol.models",
    "myntos.domain.periodisering.models",
    "myntos.domain.produkter.models",
    "myntos.domain.reise.models",
    "myntos.domain.server_errors.models",
    "myntos.domain.skatt_ekstra.models",
    "myntos.domain.status.models",
    "myntos.domain.tilbud.models",
    "myntos.domain.timer.models",
    "myntos.domain.vaktplan.models",
    "myntos.domain.verdipapirer.models",
    "myntos.domain.webhooks.models",
    "myntos.saft.models",
    "myntos.skattemelding.models",
)


def load_all_core_models() -> None:
    """Import every core ORM model module so ``Base.metadata`` is complete."""
    for module_name in CORE_MODEL_MODULES:
        importlib.import_module(module_name)
