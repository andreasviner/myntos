"""«KI-revisor»: deterministic accounting checks plus AI review (docs/analyse.md, WP7).

The checks in :mod:`.checks` run purely on the ledger and stored KI tags;
:mod:`.review` builds the bounded prompt, enforces severity floors and voucher
grounding on the model's answer, and excludes dismissed findings from future
prompts; :mod:`.dismissals` stores and undoes «Dette er riktig» marks per
company.
"""

from __future__ import annotations

from myntos.domain.analyse.revisor import checks, dismissals, review

__all__ = ["checks", "dismissals", "review"]
