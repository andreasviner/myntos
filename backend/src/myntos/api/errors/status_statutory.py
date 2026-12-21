"""HTTP status mappings for statutory filings, tax, SAF-T, payroll, and absence errors."""

from __future__ import annotations

from fastapi import status

from myntos.aarsregnskap.errors import (
    AarsregnskapChangedError,
    AarsregnskapConfirmationRequiredError,
    AarsregnskapDocumentNotFoundError,
    AarsregnskapFilingNotFoundError,
    AarsregnskapNotReadyError,
    AarsregnskapNotSubmittableError,
    AarsregnskapRemoteError,
    AarsregnskapSubmissionNotAvailableError,
    InvalidAarsregnskapDataError,
)
from myntos.aksjonaer.errors import (
    AksjonaerConfirmationRequiredError,
    AksjonaerDocumentNotFoundError,
    AksjonaerFilingNotFoundError,
    AksjonaerNotReadyError,
    AksjonaerPrefillNotFoundError,
    AksjonaerRemoteError,
    AksjonaerSubmissionNotAvailableError,
    DuplicateShareClassError,
    InvalidAksjonaerDataError,
    ShareClassInUseError,
    ShareClassNotFoundError,
    ShareEventNotFoundError,
    ShareholderInUseError,
    ShareholderNotFoundError,
)
from myntos.amelding.errors import (
    AmeldingAlreadyClosedError,
    AmeldingNotAvailableError,
    AmeldingNotFiledElsewhereError,
    AmeldingNotFoundError,
    AmeldingNotReadyError,
    AmeldingRemoteError,
    InvalidAmeldingDataError,
)
from myntos.domain.arsoppgjor.errors import (
    FarmListConflictError,
    FarmListInvalidError,
    FinancialYearNotFoundError,
    InvalidFarmTaxCardError,
    InvalidOpeningBalanceError,
    InvalidSaldobalanseError,
    InvalidWindingUpDateError,
    NoOpeningBalanceError,
    OpeningBalanceExistsError,
    OpeningBalanceNotAllowedError,
    ReopeningReasonRequiredError,
    WindingUpConflictError,
    YearNotClosableError,
    YearNotReopenableError,
)
from myntos.domain.fravaer.errors import (
    AbsenceNotFoundError,
    AbsenceOverlapError,
    AbsenceStateError,
    InntektsmeldingNotFoundError,
    InvalidAbsenceDataError,
    NavForespoerselNotFoundError,
    NavInntektsmeldingNotAvailableError,
    NavInntektsmeldingRemoteError,
    NavInntektsmeldingStateError,
    NavSykmeldingNotFoundError,
)
from myntos.domain.lonn.errors import (
    DuplicateEmployeeError,
    DuplicatePayCodeError,
    EmployeeBenefitNotFoundError,
    EmployeeDeductionNotFoundError,
    EmployeeNotFoundError,
    EmploymentNotFoundError,
    InvalidPayrollDataError,
    NavRefundNotFoundError,
    NavRefundStateError,
    PayCodeNotFoundError,
    PayrollPiiNotAvailableError,
    PayrollRunConflictError,
    PayrollRunNotFoundError,
    PayrollRunStateError,
    PayslipNotFoundError,
    SkattekortNotAvailableError,
    SkattekortRemoteError,
)
from myntos.domain.mva.errors import (
    AdjustmentNotFoundError,
    ConfirmationRequiredError,
    FilingNotFoundError,
    FilingNotSubmittableError,
    InvalidAdjustmentError,
    InvalidPeriodError,
    MeldingChangedError,
    MeldingNotBuildableError,
    NothingNewToFileError,
    NotVatRegisteredError,
    PeriodNotOverError,
    SubmissionFailedError,
    UnsupportedCategoryError,
)
from myntos.domain.skatt_ekstra.errors import CustomsAltinnRemoteError
from myntos.domain.verdipapirer.errors import (
    FormueValuationNotFoundError,
    InvalidFormueValuationError,
    InvalidOwnedSecurityError,
    OwnedSecurityNotFoundError,
    SecurityStateError,
    SecurityTransactionNotFoundError,
)
from myntos.saft.errors import (
    SaftImportError,
    SaftYearNotFoundError,
    UnsupportedSaftVersionError,
)
from myntos.saft.jobs import (
    ImportBusyError,
    ImportedDocumentNotFoundError,
    ImportNotFoundError,
    ImportNotPostableError,
)
from myntos.skattemelding.errors import (
    InvalidSkattemeldingImportError,
    SkattemeldingAnswerRequiredError,
    SkattemeldingAttachmentInvalidError,
    SkattemeldingAttachmentNotFoundError,
    SkattemeldingChangedError,
    SkattemeldingConfirmationRequiredError,
    SkattemeldingFilingNotFoundError,
    SkattemeldingNotAvailableError,
    SkattemeldingNotReadyError,
    SkattemeldingNotSubmittableError,
    SkattemeldingValidationJobNotFoundError,
    SkattemeldingYearNotSupportedError,
)

STATUTORY_STATUS_BY_ERROR: dict[type[Exception], int] = {
    # --- MVA-melding ---
    # 404 like every other sub-resource: another company's filing does not exist.
    FilingNotFoundError: status.HTTP_404_NOT_FOUND,
    AdjustmentNotFoundError: status.HTTP_404_NOT_FOUND,
    InvalidAdjustmentError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidPeriodError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    UnsupportedCategoryError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 422: the ledger holds a code the melding cannot carry. The person has to
    # change a voucher, not retry.
    MeldingNotBuildableError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ConfirmationRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # 409 for the states that refuse a well-formed request: not registered, the
    # period still running, a filing past the point of sending, and a ledger
    # that moved after the check. The last one is the important one: the
    # answer is to look again, and the frontend branches on its code to say so.
    NotVatRegisteredError: status.HTTP_409_CONFLICT,
    PeriodNotOverError: status.HTTP_409_CONFLICT,
    FilingNotSubmittableError: status.HTTP_409_CONFLICT,
    MeldingChangedError: status.HTTP_409_CONFLICT,
    NothingNewToFileError: status.HTTP_409_CONFLICT,
    # 502: Skatteetaten or Altinn refused or could not be reached.
    SubmissionFailedError: status.HTTP_502_BAD_GATEWAY,
    # --- Skattemelding ---
    # The MVA-melding's choices, for the same reasons: another company's
    # filing is not found; a year Myntos has no schema for, or one still
    # running, and an unconfirmed figure are the request's fault; the books'
    # own state (a feil in the review, books that moved after the check, a
    # filing past sending) refuses a well-formed request.
    SkattemeldingFilingNotFoundError: status.HTTP_404_NOT_FOUND,
    SkattemeldingYearNotSupportedError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SkattemeldingConfirmationRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SkattemeldingAnswerRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidSkattemeldingImportError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # Skatteetaten's state, not the request's: still preparing the melding, or
    # refusing to for this company.
    SkattemeldingNotAvailableError: status.HTTP_409_CONFLICT,
    SkattemeldingNotReadyError: status.HTTP_409_CONFLICT,
    SkattemeldingNotSubmittableError: status.HTTP_409_CONFLICT,
    SkattemeldingChangedError: status.HTTP_409_CONFLICT,
    # --- SAF-T ---
    # 404: the year is a thing the company does or does not have, like a filing.
    SaftYearNotFoundError: status.HTTP_404_NOT_FOUND,
    UnsupportedSaftVersionError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # Reading another program's file: what was sent is the problem.
    SaftImportError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # An import on the server: another company's is not found, like every
    # sub-resource; one being worked on is the state of things, not the request.
    ImportNotFoundError: status.HTTP_404_NOT_FOUND,
    ImportedDocumentNotFoundError: status.HTTP_404_NOT_FOUND,
    ImportBusyError: status.HTTP_409_CONFLICT,
    ImportNotPostableError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Inngående balanse og årsavslutning ---
    FinancialYearNotFoundError: status.HTTP_404_NOT_FOUND,
    # 409 for every refusal that comes from the state the books are in rather
    # than from what was sent: a year that is closed or not over, an opening
    # balance already standing, a voucher that is corrected elsewhere.
    OpeningBalanceNotAllowedError: status.HTTP_409_CONFLICT,
    OpeningBalanceExistsError: status.HTTP_409_CONFLICT,
    NoOpeningBalanceError: status.HTTP_409_CONFLICT,
    YearNotReopenableError: status.HTTP_409_CONFLICT,
    WindingUpConflictError: status.HTTP_409_CONFLICT,
    # 422: what was sent cannot be posted as it is. The two carrying findings
    # are answered by their routes with the list rather than through here.
    InvalidOpeningBalanceError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    YearNotClosableError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidSaldobalanseError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    ReopeningReasonRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidWindingUpDateError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # The farm's count and private uttak: each refusal a subclass of one of
    # these, so the code says which list (count_exists, no_uttak, …).
    FarmListConflictError: status.HTTP_409_CONFLICT,
    FarmListInvalidError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidFarmTaxCardError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    # --- Aksjeeierbok og aksjonærregisteroppgaven (RF-1086) ---
    ShareClassNotFoundError: status.HTTP_404_NOT_FOUND,
    ShareholderNotFoundError: status.HTTP_404_NOT_FOUND,
    ShareEventNotFoundError: status.HTTP_404_NOT_FOUND,
    AksjonaerFilingNotFoundError: status.HTTP_404_NOT_FOUND,
    AksjonaerDocumentNotFoundError: status.HTTP_404_NOT_FOUND,
    DuplicateShareClassError: status.HTTP_409_CONFLICT,
    ShareClassInUseError: status.HTTP_409_CONFLICT,
    ShareholderInUseError: status.HTTP_409_CONFLICT,
    AksjonaerNotReadyError: status.HTTP_409_CONFLICT,
    AksjonaerPrefillNotFoundError: status.HTTP_409_CONFLICT,
    InvalidAksjonaerDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    AksjonaerConfirmationRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    AksjonaerSubmissionNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    AksjonaerRemoteError: status.HTTP_502_BAD_GATEWAY,
    # --- Årsregnskap til Regnskapsregisteret (RR-0002) ---
    AarsregnskapFilingNotFoundError: status.HTTP_404_NOT_FOUND,
    AarsregnskapDocumentNotFoundError: status.HTTP_404_NOT_FOUND,
    AarsregnskapNotReadyError: status.HTTP_409_CONFLICT,
    AarsregnskapChangedError: status.HTTP_409_CONFLICT,
    AarsregnskapNotSubmittableError: status.HTTP_409_CONFLICT,
    InvalidAarsregnskapDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    AarsregnskapConfirmationRequiredError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    AarsregnskapSubmissionNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    AarsregnskapRemoteError: status.HTTP_502_BAD_GATEWAY,
    # --- Lønn og a-melding ---
    EmployeeNotFoundError: status.HTTP_404_NOT_FOUND,
    EmployeeBenefitNotFoundError: status.HTTP_404_NOT_FOUND,
    EmployeeDeductionNotFoundError: status.HTTP_404_NOT_FOUND,
    PayCodeNotFoundError: status.HTTP_404_NOT_FOUND,
    EmploymentNotFoundError: status.HTTP_404_NOT_FOUND,
    PayrollRunNotFoundError: status.HTTP_404_NOT_FOUND,
    PayslipNotFoundError: status.HTTP_404_NOT_FOUND,
    NavRefundNotFoundError: status.HTTP_404_NOT_FOUND,
    AmeldingNotFoundError: status.HTTP_404_NOT_FOUND,
    DuplicateEmployeeError: status.HTTP_409_CONFLICT,
    DuplicatePayCodeError: status.HTTP_409_CONFLICT,
    PayrollRunStateError: status.HTTP_409_CONFLICT,
    PayrollRunConflictError: status.HTTP_409_CONFLICT,
    NavRefundStateError: status.HTTP_409_CONFLICT,
    AmeldingNotReadyError: status.HTTP_409_CONFLICT,
    AmeldingAlreadyClosedError: status.HTTP_409_CONFLICT,
    AmeldingNotFiledElsewhereError: status.HTTP_409_CONFLICT,
    InvalidPayrollDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidAmeldingDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SkattekortRemoteError: status.HTTP_502_BAD_GATEWAY,
    AmeldingRemoteError: status.HTTP_502_BAD_GATEWAY,
    PayrollPiiNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    SkattekortNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    AmeldingNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    # --- Verdipapirer, formuesverdier og skattemelding-vedlegg ---
    OwnedSecurityNotFoundError: status.HTTP_404_NOT_FOUND,
    FormueValuationNotFoundError: status.HTTP_404_NOT_FOUND,
    SecurityTransactionNotFoundError: status.HTTP_404_NOT_FOUND,
    SecurityStateError: status.HTTP_409_CONFLICT,
    InvalidOwnedSecurityError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    InvalidFormueValuationError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SkattemeldingAttachmentNotFoundError: status.HTTP_404_NOT_FOUND,
    SkattemeldingAttachmentInvalidError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    SkattemeldingValidationJobNotFoundError: status.HTTP_404_NOT_FOUND,
    # --- Ferie, fravær og NAV Inntektsmelding ---
    AbsenceNotFoundError: status.HTTP_404_NOT_FOUND,
    InntektsmeldingNotFoundError: status.HTTP_404_NOT_FOUND,
    NavForespoerselNotFoundError: status.HTTP_404_NOT_FOUND,
    NavSykmeldingNotFoundError: status.HTTP_404_NOT_FOUND,
    AbsenceOverlapError: status.HTTP_409_CONFLICT,
    AbsenceStateError: status.HTTP_409_CONFLICT,
    NavInntektsmeldingStateError: status.HTTP_409_CONFLICT,
    InvalidAbsenceDataError: status.HTTP_422_UNPROCESSABLE_CONTENT,
    NavInntektsmeldingRemoteError: status.HTTP_502_BAD_GATEWAY,
    NavInntektsmeldingNotAvailableError: status.HTTP_503_SERVICE_UNAVAILABLE,
    # --- Tolletaten (Altinn 3 Correspondence) ---
    CustomsAltinnRemoteError: status.HTTP_502_BAD_GATEWAY,
}
