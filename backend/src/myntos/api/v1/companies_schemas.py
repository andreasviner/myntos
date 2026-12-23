"""Pydantic request/response schemas for ``/api/v1/companies``."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from myntos.domain.data_sharing.models import DataSharingLevel
from myntos.domain.faktura import logo as logo_service
from myntos.domain.faktura.models import PdfStyle


class BankAccountResponse(BaseModel):
    """One company bank, broker, or deposit account, as stored.

    For ``account_kind == "norsk_bank"``, ``account`` is eleven digits with no
    separators, the form the EHF file and the PDF use. For ``aksjemegler``,
    ``utenlandsk_bank``, and ``annet``, ``account`` holds the IBAN, depot number,
    or external reference (up to 64 chars) and ``ledger_account_number`` holds
    its ``1960``-series GL account (e.g. ``1960``, ``1961``).
    """

    id: int
    account: str
    account_kind: Literal["norsk_bank", "aksjemegler", "utenlandsk_bank", "annet"] = "norsk_bank"
    label: str | None
    bank_name: str | None = None
    iban: str | None = None
    bic: str | None = None
    currency: str = "NOK"
    ledger_account_number: str | None = None
    is_primary: bool
    ocr_enabled: bool = False
    ocr_kid_format: Literal["dato_faktura", "aar_faktura", "faktura", "unik"] = "unik"
    ocr_kid_length: int | None = 10
    ocr_kid_modulus: Literal["mod10", "mod11"] = "mod10"


class CompanyResponse(BaseModel):
    id: int
    organization_id: int
    orgnr: str | None
    is_private: bool = False
    is_test: bool = False
    name: str
    address_line: str | None
    postal_code: str | None
    city: str | None
    currency_code: str
    vat_registered: bool
    vat_registered_from: date | None
    vat_registered_until: date | None
    in_foretaksregisteret: bool
    organisation_form: str | None
    bank_accounts: list[BankAccountResponse]
    ki_enabled: bool
    agent_access_enabled: bool
    data_sharing: DataSharingLevel
    industry_code: str | None
    industry_description: str | None
    website: str | None
    phone: str | None
    email: str | None
    parent_orgnr: str | None
    register_synced_at: datetime | None
    verified: bool
    verified_at: datetime | None
    plan: str
    wound_up_on: date | None = None
    first_financial_year: int | None = None
    has_logo: bool = False
    logo_version: str | None = None
    logo_layout: logo_service.LogoLayout = logo_service.LogoLayout.SIDE_BY_SIDE
    invoice_pdf_style: PdfStyle = PdfStyle.STANDARD
    invoice_email_style: PdfStyle = PdfStyle.STANDARD
    email_logo_layout: logo_service.EmailLogoLayout = logo_service.EmailLogoLayout.SIDE_BY_SIDE
    invoice_bcc_email: str | None = None
    recurring_default_channel: Literal["auto", "ehf", "epost", "ehf_og_epost", "ingen"] = "auto"
    recurring_setup_completed: bool = False
    recurring_setup_completed_at: datetime | None = None
    unbooked_incoming_count: int = 0
    setup_pending_steps: list[str] = Field(default_factory=list)
    role: str
    permissions: list[str]


class CreateCompanyRequest(BaseModel):
    organization_id: int
    orgnr: str | None = Field(default=None, max_length=11)
    is_private: bool = False
    is_test: bool = False
    seed_sample_data: bool = Field(
        default=False,
        description=(
            "Optional for test companies (is_test=true): pre-populates the practice "
            "books with synthetic Norwegian customers, a supplier, products, sample "
            "vouchers, and editable invoice drafts so the user can explore reports "
            "and workflows immediately. Ignored/rejected when is_test=false."
        ),
    )
    name: str | None = Field(default=None, max_length=255)
    address_line: str | None = Field(default=None, max_length=255)
    postal_code: str | None = Field(default=None, max_length=16)
    city: str | None = Field(default=None, max_length=128)
    first_financial_year: int | None = Field(default=None, ge=2000, le=2100)
    vat_registered: bool = False
    in_foretaksregisteret: bool = False
    organisation_form: str | None = Field(default=None, max_length=16)
    bank_account: str | None = Field(default=None, max_length=34)
    plan: str | None = Field(default=None, max_length=32)
    billing_interval: Literal["monthly", "yearly"] = Field(default="monthly")
    terms_accepted: bool = Field(default=False)
    # Validated in the route via identity_service.validate_email_address() so
    # typos return localized 422 invalid_email rather than raw Pydantic 422s.
    billing_email: str | None = Field(
        default=None, max_length=320, json_schema_extra={"format": "email"}
    )

    @model_validator(mode="after")
    def _validate_company_mode(self) -> CreateCompanyRequest:
        if not self.is_test and not (self.name and self.name.strip()):
            raise ValueError("Selskapsnavn må fylles ut")
        if self.seed_sample_data and not self.is_test:
            raise ValueError("Eksempeldata kan bare legges inn for testforetak")
        return self


class ConfirmCompanyRequest(BaseModel):
    """What the person has already said yes to. Optional: no body is all false."""

    even_if_claimed: bool = Field(
        default=False,
        description=(
            "True when the person has been told that another account in Myntos "
            "has confirmed this company already, and wants to confirm it here too. "
            "Send it only after showing them that, never on the first attempt."
        ),
    )


class UpdateCompanyRequest(BaseModel):
    """Every field omitted is left alone.

    The orgnr is here, unlike the other keys in this system, because it is nine
    digits somebody typed and a typo in it is worth being able to correct. It
    stops being editable the moment ownership is confirmed (see
    :func:`myntos.domain.ledger.service.update_company_profile`).
    """

    orgnr: str | None = Field(default=None, min_length=9, max_length=11)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    address_line: str | None = Field(default=None, max_length=255)
    postal_code: str | None = Field(default=None, max_length=16)
    city: str | None = Field(default=None, max_length=128)
    # Company reply-to / contact email used as Reply-To on outgoing invoice emails.
    # Sent as null or empty string to clear; validated via validate_email_address().
    email: str | None = Field(default=None, max_length=320, json_schema_extra={"format": "email"})
    # Optional default blind copy (BCC) address for outgoing recurring/document emails.
    # Sent as null or empty string to clear; validated via validate_email_address().
    invoice_bcc_email: str | None = Field(
        default=None, max_length=320, json_schema_extra={"format": "email"}
    )
    recurring_default_channel: Literal["auto", "ehf", "epost", "ehf_og_epost", "ingen"] | None = (
        None
    )
    complete_recurring_setup: bool | None = None
    vat_registered: bool | None = None
    # Sent as null to clear it, which is why the route reads whether the key
    # was present rather than whether it is None.
    vat_registered_from: date | None = None
    vat_registered_until: date | None = None
    in_foretaksregisteret: bool | None = None
    organisation_form: str | None = Field(default=None, max_length=16)
    ki_enabled: bool | None = None
    # Earliest financial year in Myntos. Changing it is subject to bookkeeping
    # safeguards (see :func:`myntos.domain.ledger.service.change_first_financial_year`).
    first_financial_year: int | None = Field(default=None, ge=2000, le=2100)


class CompanyLogoItemResponse(BaseModel):
    """One company's logo packaged as a data URL for the multi-company selector."""

    company_id: int
    logo_version: str
    content_type: str
    data_url: str


class CompanyLogosResponse(BaseModel):
    """Logos for the caller's companies that have one uploaded."""

    logos: list[CompanyLogoItemResponse]


class CompanySetupStepResponse(BaseModel):
    """One actionable company onboarding/setup step."""

    code: str
    title: str
    description: str
    completed: bool
    status: Literal["ferdig", "pagaar", "mangler", "krever_plan"]
    status_note: str | None = None
    href: str
    action_label: str
    required_permission: str
    can_complete: bool
    info_href: str | None = None
    info_label: str | None = None


class CompanySetupResponse(BaseModel):
    """Guided account setup checklist («Oppsett») for one company."""

    company_id: int
    paid_plan_active: bool
    paid_plan_label: str | None = None
    bank_integration_available: bool
    total_count: int
    completed_count: int
    remaining_count: int
    actionable_remaining_count: int
    all_done: bool
    steps: list[CompanySetupStepResponse]
    advanced_steps: list[CompanySetupStepResponse] = Field(default_factory=list)
