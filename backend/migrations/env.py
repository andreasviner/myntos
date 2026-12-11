"""Alembic migration environment (async engine)."""

import asyncio
from logging.config import fileConfig
from typing import Literal

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config
from sqlalchemy.schema import SchemaItem

from myntos.aarsregnskap import models as _aarsregnskap_models  # noqa: F401
from myntos.aksjonaer import models as _aksjonaer_models  # noqa: F401
from myntos.amelding import models as _amelding_models  # noqa: F401
from myntos.auth import oauth_models as _oauth_models  # noqa: F401
from myntos.auth import passkey_models as _passkey_models  # noqa: F401
from myntos.core.config import get_settings
from myntos.db.base import Base
from myntos.domain.altinn import models as _altinn_models  # noqa: F401
from myntos.domain.anlegg import models as _anlegg_models  # noqa: F401
from myntos.domain.arsoppgjor import landbruk_models as _landbruk_models  # noqa: F401
from myntos.domain.arsoppgjor import models as _arsoppgjor_models  # noqa: F401
from myntos.domain.attestering import models as _attestering_models  # noqa: F401
from myntos.domain.avtaler import models as _avtaler_models  # noqa: F401

# Imported for the side effect of registering tables on Base.metadata, which
# is what autogenerate diffs against. New model modules must be added here.
from myntos.domain.bank import models as _bank_models  # noqa: F401
from myntos.domain.bank import payment_models as _bank_payment_models  # noqa: F401
from myntos.domain.bilag import models as _bilag_models  # noqa: F401
from myntos.domain.budsjett import models as _budsjett_models  # noqa: F401
from myntos.domain.byraa import models as _byraa_models  # noqa: F401
from myntos.domain.crm import models as _crm_models  # noqa: F401
from myntos.domain.data_sharing import models as _data_sharing_models  # noqa: F401
from myntos.domain.faktura import models as _faktura_models  # noqa: F401
from myntos.domain.faktura import portal_models as _faktura_portal_models  # noqa: F401
from myntos.domain.feedback import models as _feedback_models  # noqa: F401
from myntos.domain.firmakort import models as _firmakort_models  # noqa: F401
from myntos.domain.forening import models as _forening_models  # noqa: F401
from myntos.domain.fravaer import models as _fravaer_models  # noqa: F401
from myntos.domain.frister import models as _frister_models  # noqa: F401
from myntos.domain.hr import models as _hr_models  # noqa: F401
from myntos.domain.identity import models as _identity_models  # noqa: F401
from myntos.domain.klima import models as _klima_models  # noqa: F401
from myntos.domain.konsern import models as _konsern_models  # noqa: F401
from myntos.domain.laan import models as _laan_models  # noqa: F401
from myntos.domain.lager import models as _lager_models  # noqa: F401
from myntos.domain.ledger import models as _ledger_models  # noqa: F401
from myntos.domain.leverandor import models as _leverandor_models  # noqa: F401
from myntos.domain.lonn import models as _lonn_models  # noqa: F401
from myntos.domain.mottak import autopost_models as _autopost_models  # noqa: F401
from myntos.domain.mottak import models as _mottak_models  # noqa: F401
from myntos.domain.mva import models as _mva_models  # noqa: F401
from myntos.domain.peppol import models as _peppol_models  # noqa: F401
from myntos.domain.periodisering import models as _periodisering_models  # noqa: F401
from myntos.domain.produkter import models as _produkter_models  # noqa: F401
from myntos.domain.reise import models as _reise_models  # noqa: F401
from myntos.domain.server_errors import models as _server_error_models  # noqa: F401
from myntos.domain.skatt_ekstra import models as _skatt_ekstra_models  # noqa: F401
from myntos.domain.status import models as _status_models  # noqa: F401
from myntos.domain.tilbud import models as _tilbud_models  # noqa: F401
from myntos.domain.timer import models as _timer_models  # noqa: F401
from myntos.domain.vaktplan import models as _vaktplan_models  # noqa: F401
from myntos.domain.verdipapirer import models as _verdipapirer_models  # noqa: F401
from myntos.domain.webhooks import models as _webhooks_models  # noqa: F401
from myntos.saft import models as _saft_models  # noqa: F401
from myntos.skattemelding import models as _skattemelding_models  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", get_settings().database_url)

target_metadata = Base.metadata


def include_object(
    obj: SchemaItem,
    name: str | None,
    type_: Literal[
        "schema",
        "table",
        "column",
        "index",
        "unique_constraint",
        "foreign_key_constraint",
    ],
    reflected: bool,
    compare_to: SchemaItem | None,
) -> bool:
    """Keep core autogenerate diffs away from plugin-owned ``ki_*`` tables."""
    del obj, reflected, compare_to
    return not (
        type_ == "table"
        and name is not None
        and (name.startswith("ki_") or name == "alembic_version_ki")
    )


def run_migrations_offline() -> None:
    """Emit SQL to stdout instead of connecting ('alembic upgrade --sql')."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        include_object=include_object,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
