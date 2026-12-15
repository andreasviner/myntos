"""Account-number constants used by årsavslutning (year-end close).

Kept in a leaf module with no intra-domain imports so ``kontoplan.LOCKED_ACCOUNTS``
can lock these accounts without creating a top-level import cycle back through
``arsoppgjor.closing`` and ``ledger.service``.
"""

from __future__ import annotations

SHARE_EQUITY = "2050"  # Annen egenkapital
UNCOVERED_LOSS = "2080"  # Udekket tap (balance)
PRIVATE_ACCOUNT = "2060"  # Privatkonto
TAX_PAYABLE = "2500"  # Betalbar skatt, ikke fastsatt
TAX_COST = "8300"  # Betalbar skatt
ENK_RESULT = "8800"  # Årsresultat overført egenkapital
AS_TRANSFER = "8960"  # Overføringer annen egenkapital
AS_UNCOVERED = "8990"  # Udekket tap (disposition)
