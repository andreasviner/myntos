"""Wave 13 regression tests for db.session.run_uninterruptible and EN error regex cleanup.

Covers `#377` (`#376` items #4 and #23):
- `#376` #4: Canonical ``myntos.db.session.run_uninterruptible`` completes the
  inner coroutine even under repeated caller cancellation before re-raising
  ``asyncio.CancelledError``, returns normal results intact, and propagates
  inner exceptions cleanly even if the caller was also cancelled.
- `#376` #23: Removed the superseded ``EEA_DOC_MAIL_SMTP_HOST`` /
  ``Cloudflare-kontoepost`` regex from ``core/error_messages_en.py`` while
  keeping the live document-email unavailable translation intact.
"""

from __future__ import annotations

import asyncio

import pytest

from myntos.core import error_messages_en
from myntos.db.session import run_uninterruptible


@pytest.mark.asyncio
async def test_wave13_run_uninterruptible_normal_and_cancelled() -> None:
    """#376 #4: run_uninterruptible finishes inner work before re-raising CancelledError."""

    # Normal completion returns inner value.
    async def _ok() -> str:
        await asyncio.sleep(0)
        return "committed"

    assert await run_uninterruptible(_ok()) == "committed"

    # Repeated caller cancellations wait for inner task to finish before re-raising.
    started = asyncio.Event()
    release = asyncio.Event()
    finished = False

    async def _critical_commit() -> None:
        nonlocal finished
        started.set()
        await release.wait()
        finished = True

    caller = asyncio.create_task(run_uninterruptible(_critical_commit()))
    await started.wait()
    caller.cancel()
    await asyncio.sleep(0)
    caller.cancel()
    await asyncio.sleep(0)
    assert not caller.done()
    assert not finished

    release.set()
    with pytest.raises(asyncio.CancelledError):
        await caller
    assert finished is True

    # If inner coroutine raises while caller was cancelled, inner exception wins.
    started2 = asyncio.Event()
    release2 = asyncio.Event()

    async def _failing_commit() -> None:
        started2.set()
        await release2.wait()
        raise RuntimeError("db commit failed")

    caller2 = asyncio.create_task(run_uninterruptible(_failing_commit()))
    await started2.wait()
    caller2.cancel()
    await asyncio.sleep(0)
    release2.set()
    with pytest.raises(RuntimeError, match="db commit failed"):
        await caller2


def test_wave13_superseded_doc_mail_smtp_regex_removed() -> None:
    """#376 #23: Superseded EEA_DOC_MAIL_SMTP_HOST regex is gone; live doc-mail EN stays."""
    for pattern, _ in error_messages_en._PATTERNS_EN:
        assert "EEA_DOC_MAIL_SMTP_HOST" not in pattern.pattern
        assert "Cloudflare-kontoepost" not in pattern.pattern

    live_nb = (
        "E-postutsending av dokumenter er midlertidig utilgjengelig. Prøv igjen senere, eller "
        "bruk kundelenke eller last ned PDF i stedet."
    )
    translated = error_messages_en.localize_text(live_nb, language="en")
    assert translated == (
        "Email delivery of documents is temporarily unavailable. Please try again later, "
        "or use a share link or download the PDF instead."
    )


def test_wave13_ztl_currency_mismatch_en_translation(monkeypatch: pytest.MonkeyPatch) -> None:
    """#381 (#376 #3): ZTL payment currency mismatch error translates cleanly to EN."""
    untranslated: list[str] = []

    def _spy(text: str, *, source: str, code: str | None = None) -> None:
        untranslated.append(f"{source}:{code}:{text}")

    monkeypatch.setattr(error_messages_en, "report_untranslated_text", _spy)
    nb = (
        "Valutaen på betalingen (EUR) samsvarer ikke med valutaen på "
        "leverandørfaktura INV-(2025)-42 (NOK)."
    )
    en = error_messages_en.translate_error_detail("invalid_open_banking_request", nb, language="en")
    assert en == (
        "The payment currency (EUR) does not match the currency on supplier invoice "
        "INV-(2025)-42 (NOK)."
    )
    assert untranslated == []
