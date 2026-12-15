"""The document archive: papers a company keeps beside its books.

What it has to get right: the file comes back byte for byte; the format is
the bytes' and not the upload's claim; nothing is filed under another
company's customer, loan or contract; a document outlives what it is filed
under; and deleting one removes its file, not only its row.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from myntos.domain.dokumentarkiv import service
from tests.conftest import join_company, register, write
from tests.test_cashflow_api import OTHER_ORGNR, PDF_BYTES, create_company, png_bytes
from tests.test_laan import _sample_loan_payload

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ODT_TYPE = "application/vnd.oasis.opendocument.text"


def _zip(members: dict[str, bytes], *, stored_first: str | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        if stored_first is not None:
            archive.writestr(
                zipfile.ZipInfo(stored_first), members[stored_first], zipfile.ZIP_STORED
            )
        for name, data in members.items():
            if name != stored_first:
                archive.writestr(name, data)
    return buffer.getvalue()


def docx_bytes() -> bytes:
    return _zip({"[Content_Types].xml": b"<Types/>", "word/document.xml": b"<w:document/>"})


def odt_bytes() -> bytes:
    return _zip(
        {"mimetype": ODT_TYPE.encode("ascii"), "content.xml": b"<office:document/>"},
        stored_first="mimetype",
    )


def _company(client: TestClient, email: str = "kari@example.no") -> int:
    session = register(client, email)
    return int(create_company(client, session["memberships"][0]["organization_id"])["id"])


def _upload(
    client: TestClient,
    company_id: int,
    content: bytes = PDF_BYTES,
    name: str = "laneavtale.pdf",
    **fields: Any,
) -> Any:
    return write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/dokumentarkiv",
        files={"file": (name, content, "application/octet-stream")},
        data={key: str(value) for key, value in fields.items()},
    )


def _loan(client: TestClient, company_id: int) -> int:
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/laan",
        json=_sample_loan_payload(
            name="Aksjonærlån fra Kari", lender_name="Kari Nordmann", loan_type="aksjonaerlan"
        ),
    )
    assert made.status_code == 201, made.text
    return int(made.json()["id"])


def _party(client: TestClient, company_id: int, name: str = "Kunde AS") -> int:
    made = write(
        client,
        "POST",
        f"/api/v1/companies/{company_id}/parties",
        json={"party_type": "kunde", "name": name},
    )
    assert made.status_code == 201, made.text
    return int(made.json()["id"])


def _stored_files(tmp_path: Path) -> list[Path]:
    return [path for path in (tmp_path / "bilag").rglob("*") if path.is_file()]


# --- Sniffing ---------------------------------------------------------------------


# Ids by hand: a ZIP's bytes carry the time it was made, so ids derived from
# them differ between xdist workers and the collection is refused.
@pytest.mark.parametrize(
    ("content", "expected"),
    [
        pytest.param(PDF_BYTES, "application/pdf", id="pdf"),
        pytest.param(png_bytes(), "image/png", id="png"),
        pytest.param(docx_bytes(), DOCX_TYPE, id="docx"),
        pytest.param(
            _zip({"[Content_Types].xml": b"<Types/>", "xl/workbook.xml": b"<w/>"}),
            XLSX_TYPE,
            id="xlsx",
        ),
        pytest.param(odt_bytes(), ODT_TYPE, id="odt"),
        # A ZIP that is none of the office formats is not "some archive".
        pytest.param(_zip({"readme.txt": b"hei"}), None, id="plain-zip"),
        # OOXML's marker without a main part says nothing about what it is.
        pytest.param(_zip({"[Content_Types].xml": b"<Types/>"}), None, id="ooxml-no-main-part"),
        pytest.param(
            _zip({"mimetype": b"application/zip"}, stored_first="mimetype"),
            None,
            id="opendocument-unknown-type",
        ),
        pytest.param(b"PK\x03\x04 not really a zip", None, id="broken-zip"),
        pytest.param(b"<html><script>alert(1)</script></html>", None, id="html"),
        pytest.param(b"plain text", None, id="text"),
    ],
)
def test_the_format_is_what_the_bytes_say(content: bytes, expected: str | None) -> None:
    assert service.sniff_archive_content_type(content) == expected


def test_an_opendocument_type_name_is_read_no_further_than_its_limit() -> None:
    """A forged size on ``mimetype`` must not make the sniff inflate anything."""
    oversized = _zip({"mimetype": b"x" * 4096}, stored_first="mimetype")
    assert service.sniff_archive_content_type(oversized) is None


# --- Filing and finding -----------------------------------------------------------


def test_a_loan_agreement_is_filed_under_its_loan_and_comes_back_unchanged(
    client: TestClient,
) -> None:
    company_id = _company(client)
    loan_id = _loan(client, company_id)

    made = _upload(client, company_id, title="Låneavtale aksjonærlån", loan_id=loan_id)
    assert made.status_code == 201, made.text
    body = made.json()
    assert body["company_id"] == company_id
    assert body["title"] == "Låneavtale aksjonærlån"
    assert body["filename"] == "laneavtale.pdf"
    # The type is the bytes', not the application/octet-stream the upload claimed.
    assert body["content_type"] == "application/pdf"
    assert body["byte_size"] == len(PDF_BYTES)
    assert body["loan_id"] == loan_id
    assert body["loan_name"] == "Aksjonærlån fra Kari"
    assert body["party_id"] is None
    assert isinstance(body["uploaded_by_user_id"], int)
    assert body["uploaded_by_user_id"] > 0
    assert body["uploaded_by_name"] == "Kari Nordmann"

    under_loan = client.get(
        f"/api/v1/companies/{company_id}/dokumentarkiv", params={"loan_id": loan_id}
    )
    assert under_loan.status_code == 200
    assert [row["id"] for row in under_loan.json()] == [body["id"]]
    other_loan = client.get(
        f"/api/v1/companies/{company_id}/dokumentarkiv", params={"loan_id": loan_id + 999}
    )
    assert other_loan.json() == []

    downloaded = client.get(f"/api/v1/companies/{company_id}/dokumentarkiv/{body['id']}/fil")
    assert downloaded.status_code == 200
    assert downloaded.content == PDF_BYTES
    assert downloaded.headers["content-type"] == "application/pdf"
    # Never rendered in the site's own origin.
    assert downloaded.headers["content-disposition"].startswith("attachment;")
    assert downloaded.headers["x-content-type-options"] == "nosniff"


def test_a_word_file_is_taken_and_a_nameless_one_gets_a_title(client: TestClient) -> None:
    company_id = _company(client)
    made = _upload(client, company_id, docx_bytes(), "Leieavtale kontor.docx")
    assert made.status_code == 201, made.text
    assert made.json()["content_type"] == DOCX_TYPE
    # No title typed: the file's name, without its extension.
    assert made.json()["title"] == "Leieavtale kontor"


def test_the_archive_lists_newest_first_and_filters_combine(client: TestClient) -> None:
    company_id = _company(client)
    party_id = _party(client, company_id)
    loan_id = _loan(client, company_id)
    first = _upload(client, company_id, title="Bare kunde", party_id=party_id).json()
    second = _upload(
        client, company_id, title="Kunde og lån", party_id=party_id, loan_id=loan_id
    ).json()
    third = _upload(client, company_id, title="Ikke arkivert under noe").json()

    everything = client.get(f"/api/v1/companies/{company_id}/dokumentarkiv").json()
    assert [row["id"] for row in everything] == [third["id"], second["id"], first["id"]]
    under_party = client.get(
        f"/api/v1/companies/{company_id}/dokumentarkiv", params={"party_id": party_id}
    ).json()
    assert {row["id"] for row in under_party} == {first["id"], second["id"]}
    assert under_party[0]["party_name"] == "Kunde AS"
    both = client.get(
        f"/api/v1/companies/{company_id}/dokumentarkiv",
        params={"party_id": party_id, "loan_id": loan_id},
    ).json()
    assert [row["id"] for row in both] == [second["id"]]


@pytest.mark.parametrize(
    ("content", "status", "code"),
    [
        pytest.param(b"", 415, "unsupported_document", id="empty"),
        pytest.param(b"plain text", 415, "unsupported_document", id="text"),
        pytest.param(_zip({"readme.txt": b"hei"}), 415, "unsupported_document", id="plain-zip"),
    ],
)
def test_what_is_not_a_document_we_take_is_refused_and_nothing_is_stored(
    client: TestClient, tmp_path: Path, content: bytes, status: int, code: str
) -> None:
    company_id = _company(client)
    before = _stored_files(tmp_path)
    refused = _upload(client, company_id, content, "notat.txt")
    assert refused.status_code == status, refused.text
    assert refused.json()["code"] == code
    assert _stored_files(tmp_path) == before
    assert client.get(f"/api/v1/companies/{company_id}/dokumentarkiv").json() == []


def test_a_file_over_the_limit_is_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "MAX_DOCUMENT_BYTES", len(PDF_BYTES) - 1)
    company_id = _company(client)
    refused = _upload(client, company_id)
    assert refused.status_code == 413, refused.text
    assert refused.json()["code"] == "document_too_large"


def test_nothing_is_filed_under_another_companys_customer_loan_or_contract(
    client: TestClient, tmp_path: Path
) -> None:
    """The ids are this company's or they do not exist: the same 404 either way."""
    session = register(client, "kari@example.no")
    organization_id = session["memberships"][0]["organization_id"]
    mine = int(create_company(client, organization_id)["id"])
    sibling = int(create_company(client, organization_id, orgnr=OTHER_ORGNR)["id"])
    their_party = _party(client, sibling, "Søsterens kunde AS")
    their_loan = _loan(client, sibling)
    their_contract = write(
        client,
        "POST",
        f"/api/v1/companies/{sibling}/avtaler/kontrakter",
        json={
            "title": "Søsterens avtale",
            "counterparty_name": "Lev AS",
            "start_date": "2026-01-01",
        },
    ).json()["id"]
    before = _stored_files(tmp_path)

    for field, value, code in (
        ("party_id", their_party, "party_not_found"),
        ("loan_id", their_loan, "loan_not_found"),
        ("contract_id", their_contract, "contract_not_found"),
    ):
        refused = _upload(client, mine, PDF_BYTES, "laneavtale.pdf", **{field: value})
        assert refused.status_code == 404, refused.text
        assert refused.json()["code"] == code

    # Refused before the file was written: nothing was left behind.
    assert _stored_files(tmp_path) == before
    assert client.get(f"/api/v1/companies/{mine}/dokumentarkiv").json() == []

    # Refiling an existing document is held to the same wall.
    document_id = _upload(client, mine).json()["id"]
    moved = write(
        client,
        "PATCH",
        f"/api/v1/companies/{mine}/dokumentarkiv/{document_id}",
        json={"loan_id": their_loan},
    )
    assert moved.status_code == 404, moved.text
    assert (
        client.get(f"/api/v1/companies/{mine}/dokumentarkiv/{document_id}").json()["loan_id"]
        is None
    )


# --- Changing and deleting --------------------------------------------------------


def test_a_document_can_be_renamed_refiled_and_unfiled(client: TestClient) -> None:
    company_id = _company(client)
    party_id = _party(client, company_id)
    loan_id = _loan(client, company_id)
    document_id = _upload(client, company_id, title="Skisse", loan_id=loan_id).json()["id"]
    url = f"/api/v1/companies/{company_id}/dokumentarkiv/{document_id}"

    renamed = write(client, "PATCH", url, json={"title": "  Signert   låneavtale "})
    assert renamed.status_code == 200, renamed.text
    # Spacing is tidied; the loan it was filed under is left alone.
    assert renamed.json()["title"] == "Signert låneavtale"
    assert renamed.json()["loan_id"] == loan_id

    refiled = write(client, "PATCH", url, json={"party_id": party_id, "loan_id": None})
    assert refiled.status_code == 200, refiled.text
    assert refiled.json()["party_id"] == party_id
    assert refiled.json()["party_name"] == "Kunde AS"
    assert refiled.json()["loan_id"] is None
    assert refiled.json()["title"] == "Signert låneavtale"

    for blank in ({"title": "   "}, {"title": None}):
        refused = write(client, "PATCH", url, json=blank)
        assert refused.status_code == 422, refused.text
    assert client.get(url).json()["title"] == "Signert låneavtale"


def test_deleting_a_document_removes_its_file_for_good(client: TestClient, tmp_path: Path) -> None:
    company_id = _company(client)
    before = set(_stored_files(tmp_path))
    document_id = _upload(client, company_id).json()["id"]
    assert len(set(_stored_files(tmp_path)) - before) == 1
    url = f"/api/v1/companies/{company_id}/dokumentarkiv/{document_id}"

    deleted = write(client, "DELETE", url)
    assert deleted.status_code == 204, deleted.text
    assert set(_stored_files(tmp_path)) == before
    for path in (url, f"{url}/fil"):
        gone = client.get(path)
        assert gone.status_code == 404
        assert gone.json()["code"] == "archive_document_not_found"
    assert write(client, "DELETE", url).status_code == 404


def test_a_document_outlives_the_loan_it_was_filed_under(client: TestClient) -> None:
    """Deleting the loan leaves the agreement in the archive, unfiled, not gone."""
    company_id = _company(client)
    loan_id = _loan(client, company_id)
    document_id = _upload(client, company_id, loan_id=loan_id).json()["id"]

    removed = write(client, "DELETE", f"/api/v1/companies/{company_id}/laan/{loan_id}")
    assert removed.status_code == 204, removed.text

    kept = client.get(f"/api/v1/companies/{company_id}/dokumentarkiv/{document_id}")
    assert kept.status_code == 200, kept.text
    assert kept.json()["loan_id"] is None
    assert kept.json()["loan_name"] is None
    assert (
        client.get(f"/api/v1/companies/{company_id}/dokumentarkiv/{document_id}/fil").content
        == PDF_BYTES
    )


def test_a_viewer_reads_the_archive_but_cannot_change_it(client: TestClient) -> None:
    company_id = _company(client)
    document_id = _upload(client, company_id).json()["id"]
    join_company(client, company_id, email="leser@example.no", role="viewer")
    url = f"/api/v1/companies/{company_id}/dokumentarkiv"

    assert client.get(url).status_code == 200
    assert client.get(f"{url}/{document_id}/fil").content == PDF_BYTES
    assert _upload(client, company_id).status_code == 403
    assert write(client, "PATCH", f"{url}/{document_id}", json={"title": "X"}).status_code == 403
    assert write(client, "DELETE", f"{url}/{document_id}").status_code == 403


def test_the_complete_export_carries_the_archive(client: TestClient) -> None:
    company_id = _company(client)
    _upload(client, company_id, title="Låneavtale")
    exported = client.get(f"/api/v1/companies/{company_id}/eksport/komplett")
    assert exported.status_code == 200, exported.text
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        names = archive.namelist()
        filed = [name for name in names if name.startswith("dokumentarkiv/")]
        assert len(filed) == 1
        assert archive.read(filed[0]) == PDF_BYTES
        assert "dokumentarkiv/" in archive.read("README.txt").decode("utf-8")
