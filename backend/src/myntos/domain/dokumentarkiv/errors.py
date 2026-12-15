"""Domain errors for the document archive.

A file that is empty, too large or of a format we do not take is refused with
the bilag archive's own errors (``unsupported_document``, 415, and
``document_too_large``, 413), so a client that uploads to both learns one set
of codes. A customer, loan or contract that is not this company's is refused
with that thing's own not-found error.
"""

from myntos.domain.ledger.errors import AccountNotFoundError, InvalidReportPeriodError


class ArchiveDocumentNotFoundError(AccountNotFoundError):
    """No document with this id is in this company's document archive."""


class InvalidArchiveDocumentError(InvalidReportPeriodError):
    """The title or the filing of an archive document is not acceptable."""
