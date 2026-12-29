/**
 * Validation and payload builders for employee expense & travel claims
 * (`ansatt.myntos.no/utlegg/`).
 *
 * Kept pure in `src/lib/` so Vitest directly guards backend enum contracts
 * (`ItemKind` = `utlegg` | `kjoring` | `diett`) and draft attachment gating
 * (`can_attach_receipt`).
 */

import type { PortalClaim } from './api';
import { t } from './i18n';
import { parsePositiveAmount, parsePositiveKm } from './number_parse';

export type SelfClaimType = 'utlegg' | 'reiseregning';
export type SelfClaimItemKind = 'utlegg' | 'kjoring' | 'diett';

export interface SelfClaimFormInput {
  claimType: string;
  title: string;
  itemKind: string;
  occurredOn: string;
  description: string;
  amountRaw: string;
  kmRaw: string;
  diettType: string;
}

export interface SelfClaimPayload {
  claim_type: SelfClaimType;
  title: string;
  items: [
    {
      item_kind: SelfClaimItemKind;
      occurred_on: string;
      description: string;
      gross_amount?: string;
      km?: string;
      diett_type?: string;
      quantity?: number;
    },
  ];
}

export type ClaimBuildResult =
  | { ok: true; payload: SelfClaimPayload }
  | { ok: false; error: string; focusField: 'title' | 'date' | 'desc' | 'amount' | 'km' | 'diett' };

export function buildSelfClaimPayload(input: SelfClaimFormInput): ClaimBuildResult {
  const claim_type: SelfClaimType =
    input.claimType === 'reiseregning' ? 'reiseregning' : 'utlegg';
  const title = input.title.trim();
  const occurred_on = input.occurredOn.trim();
  const description = input.description.trim();

  if (!title) {
    return {
      ok: false,
      error: t('Oppgi en tittel for utlegget.', 'Enter a title for the expense.'),
      focusField: 'title',
    };
  }
  if (!occurred_on) {
    return {
      ok: false,
      error: t('Velg en dato.', 'Choose a date.'),
      focusField: 'date',
    };
  }
  if (!description) {
    return {
      ok: false,
      error: t('Oppgi en kort beskrivelse.', 'Enter a brief description.'),
      focusField: 'desc',
    };
  }

  const item_kind: SelfClaimItemKind =
    input.itemKind === 'kjoring' || input.itemKind === 'diett' ? input.itemKind : 'utlegg';
  const item: SelfClaimPayload['items'][0] = { item_kind, occurred_on, description };

  if (item_kind === 'utlegg') {
    const amt = parsePositiveAmount(input.amountRaw);
    if (amt === null) {
      return {
        ok: false,
        error: t('Oppgi gyldig beløp.', 'Enter a valid amount.'),
        focusField: 'amount',
      };
    }
    item.gross_amount = amt;
  } else if (item_kind === 'kjoring') {
    const km = parsePositiveKm(input.kmRaw);
    if (km === null) {
      return {
        ok: false,
        error: t('Oppgi antall kilometer.', 'Enter number of kilometres.'),
        focusField: 'km',
      };
    }
    item.km = km;
  } else {
    const diett = input.diettType.trim();
    if (!diett) {
      return {
        ok: false,
        error: t('Velg en diettype.', 'Choose a per diem type.'),
        focusField: 'diett',
      };
    }
    item.diett_type = diett;
    item.quantity = 1;
  }

  return {
    ok: true,
    payload: { claim_type, title, items: [item] },
  };
}

/**
 * Only attempt automatic receipt upload after creating a claim when the server
 * reports `can_attach_receipt === true` (booked voucher exists). Draft claims
 * return `can_attach_receipt === false` because `/vedlegg` refuses unbooked
 * claims with 409 `claim_not_bookable`.
 */
export function shouldAutoAttachReceipt(
  created: Pick<PortalClaim, 'id' | 'can_attach_receipt'> | null | undefined,
  pendingFile: File | null,
): boolean {
  return Boolean(pendingFile && created && created.id > 0 && created.can_attach_receipt === true);
}
