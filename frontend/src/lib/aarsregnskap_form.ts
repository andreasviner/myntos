/**
 * Draft form payload reader for `/aarsregnskap/` (RR-0002).
 *
 * Extracted from `src/pages/aarsregnskap.astro` so dividend and FTE inputs
 * parse Norwegian thousands-dot numbers cleanly via `number_parse.ts`.
 */

import type { AarsregnskapCustomNote } from './api';
import { parseBoardMembersText } from './aarsregnskap';
import { el } from './dom';
import { normalizeNorwegianDecimal, parseNorwegianNumber } from './number_parse';

function readNumericField(selector: string): number {
  const raw = el<HTMLInputElement>(selector).value;
  return parseNorwegianNumber(raw, { decimals: 2 }) ?? 0;
}

export function readAarsregnskapDraftPayload(
  year: number,
  customNotes: AarsregnskapCustomNote[],
) {
  const dividendRaw =
    normalizeNorwegianDecimal(el<HTMLInputElement>('#d-dividend').value, { decimals: 2 }) || '0';
  const aarsverkRaw =
    normalizeNorwegianDecimal(el<HTMLInputElement>('#n-aarsverk').value, { decimals: 2 }) || '0';

  return {
    aar: year,
    small_company: el<HTMLInputElement>('#d-small').checked,
    is_parent: el<HTMLInputElement>('#d-parent').checked,
    winding_up_accounts: el<HTMLInputElement>('#d-winding').checked,
    auditor_elected_out: el<HTMLInputElement>('#d-no-audit').checked,
    prepared_by_external_accountant: el<HTMLInputElement>('#d-ext-prep').checked,
    external_accountant_assistance: el<HTMLInputElement>('#d-ext-assist').checked,
    approval_date: el<HTMLInputElement>('#d-approval-date').value || null,
    confirming_representative: el<HTMLInputElement>('#d-rep').value.trim() || null,
    contact_email: el<HTMLInputElement>('#d-email').value.trim() || null,
    dividend_proposed: dividendRaw,
    board_meeting_date: el<HTMLInputElement>('#d-board-date').value || null,
    board_place: el<HTMLInputElement>('#d-board-place').value.trim() || null,
    board_members: parseBoardMembersText(el<HTMLTextAreaElement>('#d-board-members').value),
    general_meeting_date: el<HTMLInputElement>('#d-gm-date').value || null,
    general_meeting_place: el<HTMLInputElement>('#d-gm-place').value.trim() || null,
    general_meeting_chair: el<HTMLInputElement>('#d-gm-chair').value.trim() || null,
    general_meeting_cosigner: el<HTMLInputElement>('#d-gm-cosigner').value.trim() || null,
    notes: {
      regnskapsprinsipper: el<HTMLTextAreaElement>('#n-prinsipper').value,
      usikkerhet_fortsatt_drift: el<HTMLInputElement>('#n-usikker-drift').checked,
      usikkerhet_fortsatt_drift_tekst: el<HTMLTextAreaElement>('#n-usikker-tekst').value,
      antall_aarsverk: aarsverkRaw,
      har_otp_plikt: el<HTMLInputElement>('#n-otp-plikt').checked,
      lonnskostnad_fritekst: el<HTMLTextAreaElement>('#n-lonn-tekst').value,
      aksjekapital_tekst: el<HTMLTextAreaElement>('#n-aksje-tekst').value,
      anleggsmidler_fritekst: el<HTMLTextAreaElement>('#n-anlegg-tekst').value,
      skatt_tekst: el<HTMLTextAreaElement>('#n-skatt-tekst').value,
      bundne_bankinnskudd: readNumericField('#n-bundne'),
      gjeld_over_fem_aar: readNumericField('#n-gjeld-5'),
      pantstillelser_gjeld: readNumericField('#n-pant-gjeld'),
      pantsatte_eiendeler_verdi: readNumericField('#n-pant-verdi'),
      garantiforpliktelser: readNumericField('#n-garantier'),
      laan_til_styret: readNumericField('#n-laan-styret'),
      laan_til_daglig_leder: readNumericField('#n-laan-dl'),
      gjeld_fritekst: el<HTMLTextAreaElement>('#n-gjeld-tekst').value,
      laan_fritekst: el<HTMLTextAreaElement>('#n-laan-tekst').value,
      ytterligere_opplysninger: el<HTMLTextAreaElement>('#n-ytterligere').value,
      egendefinerte_noter: customNotes,
    },
  };
}
