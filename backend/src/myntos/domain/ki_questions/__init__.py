"""Anonymous, PII-redacted log of user questions asked to Myntos's AIs.

Recorded across every AI surface (front-page router, KI-chat, contextual help
drawer, employee portals, invoice drafting, and bilag descriptions/follow-ups)
so the operator can see what users actually ask for and improve Myntos.

By construction, the table carries **no** ``company_id``, **no** ``user_id``,
**no** IP address, and **no** foreign keys, and every prompt passes through
:func:`myntos.domain.ki_questions.redact.redact_question` before touching the
database. Rows expire automatically after ``KI_QUESTION_LOG_RETENTION_DAYS``
(30 days by default). See ``docs/operator.md`` and ``/personvern/``.
"""
