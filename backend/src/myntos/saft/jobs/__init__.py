"""SAF-T files read, compared and posted on the server, while the person does something else.

A farm's year is 600 vouchers and reads in seconds; a shop's is a hundred
thousand lines and a 50 MB upload. Done in the browser's requests, as it was,
that is a tab that must stay open through an upload, a read, a hundred small
requests adding accounts and parties, a second upload, a second read and a
third for the post. The report that this was slow is why this package exists.

So a file is uploaded **once**, into a :class:`~myntos.saft.models.SaftImport`
whose files are kept in the working store (:mod:`myntos.storage.working`, put
there by :mod:`myntos.saft.intake`), and everything after happens here, in
the background of the request that started it (FastAPI's ``BackgroundTasks``,
which run after the answer has been sent):

1. :func:`read` parses the files and runs the whole move
   (:func:`myntos.saft.move.apply`) in a transaction that is **rolled back**.
   What it did is the review, and because it is the posting itself, undone, the
   review and the post cannot disagree. A comparison
   (:func:`myntos.saft.compare.compare`) is read the same way and is then done.
2. :func:`post`, when the person says yes, runs the move again and commits it,
   all of it or nothing. The books may have moved since the review (a payment
   registered in the meantime): then nothing is posted, the import is back to
   ``ready`` with the review as it now stands, and the person reads it again.

The page polls the import and may be closed at any point after the upload: the
work does not belong to the page.

**The documents behind the vouchers go the same way** (``purpose`` ``vedlegg``,
since 2026-10-22): the old program's printout is uploaded once,
:func:`read_documents` reads it and stores the plan, and
:func:`post_documents` puts the documents in the bilag archive on the person's
yes. One difference, and it is the archive's: the review is not the post
rolled back, because a file written to the document store stays written. Both
run :func:`myntos.saft.documents.plan`, the review writes nothing, and the
post goes ahead only while the plan is still the one the person saw.

**The documents in the old program's export come after the books**
(since 2026-10-27). An upload of Fiken's complete export keeps the ZIP whole
beside its SAF-T files (``FileKind.EXPORT``); :func:`read` adds what is in it to
the review (``archives``), and :func:`post`, once the books are committed,
copies every file into the document store (:mod:`myntos.saft.archive`). The
books are one transaction and the documents are hundreds of files, so the post
marks itself as done with the books (``posted_at``, ``result``) **in the books'
own transaction**: a restart after it keeps the documents and does not post
again. An export whose books are already in Myntos (brought over before the
documents were kept) may be posted for its documents alone. When the store
fails halfway, the import is ``posted`` with ``documents_not_kept``, keeps its
files, and posting it again keeps the rest.

**One process.** Which imports are being worked on is kept in this process
(:data:`_running`), as the agent keys' counters are, which is exact with the one
uvicorn process this deployment runs. A restart (every deploy) stops the work
in the middle; :func:`resume` runs at startup and starts it again. Nothing is
lost by that: a read stores nothing until it is done, a post is one
transaction that either committed or did not, and the documents after it are
kept once each however often they are started.
"""

from __future__ import annotations

from .documents_worker import (
    _printout_content,
    _printouts,
    _reviewed,
    post_documents,
    read_documents,
)
from .ledger_worker import (
    _archives,
    _documents_reason,
    _documents_stopped,
    _inspect_stored,
    _keep_documents,
    _post_books,
    _PrefixedStream,
    _prepare_sources,
    _read_bounded,
    _read_stored_xml,
    post,
    read,
)
from .lifecycle import (
    _expire,
    _mark_posting,
    create,
    discard,
    documents_in,
    documents_left,
    files_kept,
    get,
    is_running,
    list_for,
    postable,
    resume,
    resume_in_background,
    start_mapping_update,
    start_posting,
    sweep,
)
from .reviews import (
    _CAMEL_BOUNDARY,
    _code,
    _finding,
    _money,
    _sentence,
    comparison_review,
    documents_review,
    move_review,
)
from .state import (
    _ACTIVE,
    _ORPHAN_GRACE,
    _SETTLED,
    DOCUMENTS_NOT_KEPT,
    FILE_LIFETIME,
    ImportBusyError,
    ImportedDocumentNotFoundError,
    ImportNotFoundError,
    ImportNotPostableError,
    Sessions,
    _aware,
    _company,
    _empty_files,
    _files,
    _finish,
    _gone,
    _kept,
    _keys,
    _legacy_content,
    _let_go,
    _live_progress,
    _load,
    _may,
    _progress,
    _resumed,
    _running,
    _set_live_progress,
    forget,
    live_progress,
    logger,
)

__all__ = [
    "DOCUMENTS_NOT_KEPT",
    "FILE_LIFETIME",
    "_ACTIVE",
    "_CAMEL_BOUNDARY",
    "_ORPHAN_GRACE",
    "_SETTLED",
    "ImportBusyError",
    "ImportNotFoundError",
    "ImportNotPostableError",
    "ImportedDocumentNotFoundError",
    "Sessions",
    "_PrefixedStream",
    "_archives",
    "_aware",
    "_code",
    "_company",
    "_documents_reason",
    "_documents_stopped",
    "_empty_files",
    "_expire",
    "_files",
    "_finding",
    "_finish",
    "_gone",
    "_inspect_stored",
    "_keep_documents",
    "_kept",
    "_keys",
    "_legacy_content",
    "_let_go",
    "_live_progress",
    "_load",
    "_mark_posting",
    "_may",
    "_money",
    "_post_books",
    "_prepare_sources",
    "_printout_content",
    "_printouts",
    "_progress",
    "_read_bounded",
    "_read_stored_xml",
    "_resumed",
    "_reviewed",
    "_running",
    "_sentence",
    "_set_live_progress",
    "comparison_review",
    "create",
    "discard",
    "documents_in",
    "documents_left",
    "documents_review",
    "files_kept",
    "forget",
    "get",
    "is_running",
    "list_for",
    "live_progress",
    "logger",
    "move_review",
    "post",
    "post_documents",
    "postable",
    "read",
    "read_documents",
    "resume",
    "resume_in_background",
    "start_mapping_update",
    "start_posting",
    "sweep",
]
