"""Domestic & cross-border payments (PIS) and payroll endpoints for ZTL V2."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from myntos.domain.bank.errors import OpenBankingRemoteError

from .errors import (
    _friendly_ztl_error_message,
    _parse_datetime,
    _parse_decimal,
    _parse_error_detail,
    _parse_payment_status,
    _parse_sca,
    _redact_log_message,
    _safe_path_segment,
    _translate_field_errors,
)
from .transport import MAX_PROGRESS_PDF_BYTES, _parse_json_decimal, _ZtlTransportBase
from .types import (
    PsuContext,
    ZtlApprovalResult,
    ZtlCancellationResult,
    ZtlPayeeVerification,
    ZtlPaymentCreation,
    ZtlPaymentStatus,
    ZtlPayrollCancellationResult,
    ZtlPayrollCreation,
    ZtlPayrollTxStatus,
    logger,
)


class _ZtlPaymentsMixin(_ZtlTransportBase):
    """Domestic/cross-border payment initiation, FX preflight, VoP, approval, cancel & payroll."""

    # --- Domestic & Cross-Border Payments (PIS) ---------------------------------

    async def create_domestic_payment(
        self,
        *,
        consent_id: str,
        psu: PsuContext,
        payload: dict[str, Any],
    ) -> ZtlPaymentCreation:
        raw, req_id = await self._request(
            "POST",
            "/api/v2/payments",
            action_nb="opprettelse av innenlandsbetaling",
            json_body=payload,
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("paymentId"):
            raise OpenBankingRemoteError("ZTL Payment returnerte et ufullstendig betalingssvar.")
        return ZtlPaymentCreation(
            payment_id=str(raw["paymentId"]).strip(),
            payment_status=_parse_payment_status(raw.get("paymentStatus"), ztl_request_id=req_id),
            ztl_request_id=req_id,
        )

    async def create_cross_border_payment(
        self,
        *,
        consent_id: str,
        psu: PsuContext,
        payload: dict[str, Any],
    ) -> ZtlPaymentCreation:
        raw, req_id = await self._request(
            "POST",
            "/api/v2/payments/cross-border",
            action_nb="opprettelse av utenlandsbetaling",
            json_body=payload,
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("paymentId"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig svar for utenlandsbetaling."
            )
        cost_raw = raw.get("costAmount")
        cost_obj: dict[str, Any] = cost_raw if isinstance(cost_raw, dict) else {}
        return ZtlPaymentCreation(
            payment_id=str(raw["paymentId"]).strip(),
            payment_status=_parse_payment_status(raw.get("paymentStatus"), ztl_request_id=req_id),
            cost_amount=_parse_decimal(cost_obj.get("amount")),
            cost_currency=(
                str(cost_obj["currency"]).strip().upper() if cost_obj.get("currency") else None
            ),
            exchange_rate=str(raw["exchangeRate"]).strip() if raw.get("exchangeRate") else None,
            quote_expires_at=_parse_datetime(raw.get("quoteExpiryTime")),
            ztl_request_id=req_id,
        )

    async def approve_payments(
        self,
        *,
        consent_id: str,
        psu: PsuContext,
        payment_ids: Sequence[str],
        callback_url: str,
        preferred_sca_method: str = "Redirect",
    ) -> ZtlApprovalResult:
        raw, req_id = await self._request(
            "POST",
            "/api/v2/payments/approve",
            action_nb="godkjenning av betaling i banken",
            json_body={
                "payments": list(payment_ids),
                "callbackUrl": callback_url,
                "preferredScaMethod": preferred_sca_method,
            },
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("status"):
            raise OpenBankingRemoteError("ZTL Payment returnerte et ufullstendig godkjenningssvar.")
        return ZtlApprovalResult(
            approval_id=str(raw["id"]).strip(),
            status=str(raw["status"]).strip(),
            sca=_parse_sca(raw.get("sca")),
            ztl_request_id=req_id,
        )

    async def get_payment_status(self, payment_id: str) -> ZtlPaymentStatus:
        raw, req_id = await self._request(
            "GET",
            f"/api/v2/payments/{_safe_path_segment(payment_id, label='betalings-ID')}/status",
            action_nb="statusoppslag på betaling",
        )
        return _parse_payment_status(raw, ztl_request_id=req_id)

    async def get_payment_progress_pdf(self, payment_id: str) -> tuple[bytes, str | None]:
        """Download ZTL cross-border payment progress PDF (``GET .../progress-pdf``)."""
        raw, req_id = await self._request(
            "GET",
            f"/api/v2/payments/{_safe_path_segment(payment_id, label='betalings-ID')}/progress-pdf",
            action_nb="henting av betalingsbevis (PDF)",
            expect_bytes=True,
            max_bytes=MAX_PROGRESS_PDF_BYTES,
        )
        if not isinstance(raw, (bytes, bytearray)) or not bytes(raw).startswith(b"%PDF"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte ikke en gyldig PDF for betalingsbeviset."
            )
        return bytes(raw), req_id

    async def validate_fx_payment(
        self, payload: dict[str, Any]
    ) -> tuple[bool, list[str], str | None]:
        """Pre-flight validate an international/FX payment via ``POST /api/fx/payments/validate``.

        Returns ``(True, [], ztl_request_id)`` on HTTP 200 and
        ``(False, errors, ztl_request_id)`` on HTTP 400/422 validation failures
        without logging an operator ERROR.
        """
        response, req_id, creds = await self._send_request(
            "POST",
            "/api/fx/payments/validate",
            action_nb="validering av utenlandsbetaling",
            json_body=payload,
        )
        if 200 <= response.status_code < 300:
            return True, [], req_id
        detail = _parse_error_detail(response)
        if response.status_code in (400, 422):
            errors = _translate_field_errors(detail)
            if not errors:
                errors = [
                    _friendly_ztl_error_message(detail, action_nb="validering av utenlandsbetaling")
                ]
            return False, errors, detail.ztl_request_id or req_id
        logger.error(
            "ZTL API POST /api/fx/payments/validate failed (%s): "
            "HTTP %d failure=%s reason=%s ztl-request-id=%s",
            creds.environment,
            detail.http_status,
            detail.failure_code or "none",
            _redact_log_message(detail.message),
            detail.ztl_request_id or "none",
        )
        self._raise_for_ztl_error(detail, action_nb="validering av utenlandsbetaling")
        raise OpenBankingRemoteError(
            "Uventet feil fra ZTL Payment ved validering av utenlandsbetaling."
        )

    async def verify_payee(
        self,
        *,
        beneficiary_name: str,
        account: str,
        bic: str | None = None,
    ) -> ZtlPayeeVerification:
        """Standalone Verification of Payee (``POST /api/v2/verification-of-payee``).

        ZTL marks this endpoint "coming soon": HTTP 404/405/501 degrades cleanly to
        ``ZtlPayeeVerification(available=False, result=None)`` rather than raising.
        """
        body: dict[str, Any] = {
            "beneficiaryName": beneficiary_name.strip(),
            "account": account.strip(),
        }
        if bic and bic.strip():
            body["bic"] = bic.strip().upper()
        response, req_id, creds = await self._send_request(
            "POST",
            "/api/v2/verification-of-payee",
            action_nb="mottakerkontroll (Verification of Payee)",
            json_body=body,
        )
        if response.status_code in (404, 405, 501):
            logger.info(
                "ZTL Verification of Payee unavailable (%s): HTTP %d",
                creds.environment,
                response.status_code,
            )
            return ZtlPayeeVerification(
                available=False,
                result=None,
                reason="ENDPOINT_NOT_AVAILABLE",
                ztl_request_id=req_id,
            )
        if 200 <= response.status_code < 300:
            try:
                raw: Any = _parse_json_decimal(response.content)
            except (UnicodeDecodeError, ValueError, RecursionError) as error:
                raise OpenBankingRemoteError(
                    "ZTL Payment returnerte et uleselig svar ved mottakerkontroll."
                ) from error
            if not isinstance(raw, dict):
                raise OpenBankingRemoteError(
                    "ZTL Payment returnerte et ufullstendig svar ved mottakerkontroll."
                )
            vop_raw = raw.get("verificationOfPayee")
            vop: dict[str, Any] = vop_raw if isinstance(vop_raw, dict) else {}
            val_errs: list[dict[str, str]] = []
            for err in raw.get("validationErrors") or []:
                if isinstance(err, dict):
                    val_errs.append(
                        {
                            "code": str(err.get("code") or "").strip(),
                            "reason": str(err.get("reason") or "").strip(),
                            "path": str(err.get("path") or "").strip(),
                        }
                    )
            return ZtlPayeeVerification(
                available=True,
                result=str(vop["result"]).strip() if vop.get("result") else None,
                verification_id=(
                    str(vop["verificationId"]).strip() if vop.get("verificationId") else None
                ),
                matched_name=str(vop["matchedName"]).strip() if vop.get("matchedName") else None,
                evidence_source=(
                    str(vop["evidenceSource"]).strip() if vop.get("evidenceSource") else None
                ),
                evidence_scheme=(
                    str(vop["evidenceScheme"]).strip() if vop.get("evidenceScheme") else None
                ),
                reason=str(vop["reason"]).strip() if vop.get("reason") else None,
                checked_at=_parse_datetime(vop.get("checkedAt")),
                validation_errors=tuple(val_errs),
                ztl_request_id=req_id,
            )

        detail = _parse_error_detail(response)
        logger.error(
            "ZTL API POST /api/v2/verification-of-payee failed (%s): "
            "HTTP %d failure=%s reason=%s ztl-request-id=%s",
            creds.environment,
            detail.http_status,
            detail.failure_code or "none",
            _redact_log_message(detail.message),
            detail.ztl_request_id or "none",
        )
        self._raise_for_ztl_error(detail, action_nb="mottakerkontroll (Verification of Payee)")
        raise OpenBankingRemoteError("Uventet feil fra ZTL Payment ved mottakerkontroll.")

    async def get_payment_approval_status(
        self,
        *,
        consent_id: str,
        approval_id: str,
        psu: PsuContext,
    ) -> ZtlApprovalResult:
        raw, req_id = await self._request(
            "GET",
            f"/api/v2/payments/approve/{_safe_path_segment(approval_id, label='godkjennings-ID')}",
            action_nb="statusoppslag på betalingsgodkjenning",
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("status"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig svar for godkjenningsstatus."
            )
        return ZtlApprovalResult(
            approval_id=str(raw["id"]).strip(),
            status=str(raw["status"]).strip(),
            sca=_parse_sca(raw.get("sca")),
            ztl_request_id=req_id,
        )

    async def cancel_payment(
        self,
        *,
        consent_id: str,
        payment_id: str,
        callback_url: str,
        psu: PsuContext | None = None,
        preferred_sca_method: str = "Redirect",
    ) -> ZtlCancellationResult:
        raw, req_id = await self._request(
            "POST",
            "/api/v2/payments/cancel",
            action_nb="kansellering av betaling",
            json_body={
                "paymentId": payment_id,
                "callbackUrl": callback_url,
                "preferredScaMethod": preferred_sca_method,
            },
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("cancellationRequestStatus"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig kanselleringssvar."
            )
        return ZtlCancellationResult(
            cancellation_id=str(raw["id"]).strip() if raw.get("id") else None,
            cancellation_request_status=str(raw["cancellationRequestStatus"]).strip(),
            current_status=_parse_payment_status(
                raw.get("currentPaymentStatus"), ztl_request_id=req_id
            ),
            sca=_parse_sca(raw.get("sca")),
            reason=str(raw["reason"]).strip() if raw.get("reason") else None,
            ztl_request_id=req_id,
        )

    # --- Payroll (Norway NOK-to-NOK) --------------------------------------------

    async def create_payroll(
        self,
        *,
        consent_id: str,
        psu: PsuContext,
        payload: dict[str, Any],
    ) -> ZtlPayrollCreation:
        raw, req_id = await self._request(
            "POST",
            "/api/v2/payroll",
            action_nb="opprettelse av lønnsutbetaling",
            json_body=payload,
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("payrollId"):
            raise OpenBankingRemoteError("ZTL Payment returnerte et ufullstendig lønnssvar.")
        txs = self._parse_payroll_transactions(raw.get("transactions"))
        return ZtlPayrollCreation(
            payroll_id=str(raw["payrollId"]).strip(),
            transactions=txs,
            ztl_request_id=req_id,
        )

    async def approve_payroll(
        self,
        *,
        consent_id: str,
        psu: PsuContext,
        payroll_ids: Sequence[str],
        callback_url: str,
    ) -> ZtlApprovalResult:
        raw, req_id = await self._request(
            "POST",
            "/api/v2/payroll/approve",
            action_nb="godkjenning av lønnsutbetaling",
            json_body={"payrolls": list(payroll_ids), "callbackUrl": callback_url},
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("id") or not raw.get("status"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig godkjenningssvar for lønn."
            )
        return ZtlApprovalResult(
            approval_id=str(raw["id"]).strip(),
            status=str(raw["status"]).strip(),
            sca=_parse_sca(raw.get("sca")),
            ztl_request_id=req_id,
        )

    async def get_payroll_status(
        self, payroll_id: str
    ) -> tuple[tuple[ZtlPayrollTxStatus, ...], str | None]:
        raw, req_id = await self._request(
            "GET",
            f"/api/v2/payroll/{_safe_path_segment(payroll_id, label='lønnsutbetalings-ID')}/status",
            action_nb="statusoppslag på lønnsutbetaling",
        )
        rows = raw.get("transactions") if isinstance(raw, dict) else []
        return self._parse_payroll_transactions(rows), req_id

    async def cancel_payroll(
        self,
        *,
        consent_id: str,
        payroll_id: str,
        callback_url: str,
        psu: PsuContext | None = None,
    ) -> ZtlPayrollCancellationResult:
        raw, req_id = await self._request(
            "POST",
            "/api/v2/payroll/cancel",
            action_nb="kansellering av lønnsutbetaling",
            json_body={"payrollId": payroll_id, "callbackUrl": callback_url},
            extra_headers={"consent-id": consent_id},
            psu=psu,
        )
        if not isinstance(raw, dict) or not raw.get("cancellationRequestStatus"):
            raise OpenBankingRemoteError(
                "ZTL Payment returnerte et ufullstendig kanselleringssvar for lønn."
            )
        return ZtlPayrollCancellationResult(
            cancellation_id=str(raw["id"]).strip() if raw.get("id") else None,
            cancellation_request_status=str(raw["cancellationRequestStatus"]).strip(),
            current_payroll_status=str(raw.get("currentPayrollStatus") or "Unknown").strip(),
            sca=_parse_sca(raw.get("sca")),
            reason=str(raw["reason"]).strip() if raw.get("reason") else None,
            ztl_request_id=req_id,
        )

    def _parse_payroll_transactions(self, raw: Any) -> tuple[ZtlPayrollTxStatus, ...]:
        if not isinstance(raw, list):
            return ()
        out: list[ZtlPayrollTxStatus] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            out.append(
                ZtlPayrollTxStatus(
                    end_to_end_id=str(item.get("endToEndId") or "").strip(),
                    status=str(item.get("payrollStatus") or "Unknown").strip(),
                    status_reason=(
                        str(item["payrollStatusReason"]).strip()
                        if item.get("payrollStatusReason")
                        else None
                    ),
                    timestamp=_parse_datetime(item.get("timestamp")),
                )
            )
        return tuple(out)
