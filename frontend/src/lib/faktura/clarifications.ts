/**
 * Pure, extensible client helpers for `DraftClarification` follow-up questions
 * and confirmations across `/faktura/`, `/`, and `/ki/`.
 *
 * Every clarification type returned by the backend (buyer register confirmation,
 * multiple customer/register candidates, VAT code conflict, gross-vs-net price
 * adjustment, missing fields, or future clarification types) is handled through
 * these generic helpers so no UI surface needs per-question branching.
 */
import type {
  ClarificationOption,
  ClarificationPatch,
  DraftClarification,
  DraftedLine,
  FakturaDraft,
  Party,
  RegisterBuyerSuggestion,
} from '../api';
import type { ChatActionProposal } from '../api_autopost';
import { formatBuyerAddressLine, formatBuyerOrgnr } from '../faktura-buyer';
import { t } from '../i18n';
import {
  acceptRegisterBuyerSuggestion,
  dismissRegisterBuyerSuggestion,
} from '../invoice-proposal';
import { extractBuyerSuggestionFromAction } from './inline_invoice_payload';

const digitsOnly = (value: string | null | undefined): string =>
  (value ?? '').replace(/\D+/g, '');

function buildLegacyBuyerClarification(
  suggestion: RegisterBuyerSuggestion,
  originalBuyerName: string | null,
): DraftClarification {
  const orgFmt = formatBuyerOrgnr(suggestion.orgnr);
  const metaParts: string[] = [];
  if (
    suggestion.address_line?.trim() ||
    suggestion.postal_code?.trim() ||
    suggestion.city?.trim()
  ) {
    metaParts.push(
      formatBuyerAddressLine({
        addressLine: suggestion.address_line ?? '',
        postalCode: suggestion.postal_code ?? '',
        city: suggestion.city ?? '',
        country: suggestion.country || 'NO',
      }),
    );
  }
  if (suggestion.bankrupt) metaParts.push(t('Under konkurs', 'In bankruptcy'));
  else if (suggestion.under_liquidation) {
    metaParts.push(t('Under avvikling', 'Under liquidation'));
  }
  const orig = originalBuyerName?.trim() ?? '';
  return {
    key: 'buyer_register_confirm',
    kind: 'confirm',
    question: t(
      `Mente du «${suggestion.name}» (org.nr. ${orgFmt})?`,
      `Did you mean "${suggestion.name}" (org. no. ${orgFmt})?`,
    ),
    meta: metaParts.join(' · ') || null,
    blocking: true,
    options: [
      {
        id: 'accept',
        label: t('Ja, fortsett', 'Yes, continue'),
        style: 'primary',
        patch: {
          buyer_name: suggestion.name,
          buyer_orgnr: suggestion.orgnr,
          buyer_orgnr_source: 'enhetsregisteret',
          buyer_is_business: true,
          buyer_address_line: suggestion.address_line,
          buyer_postal_code: suggestion.postal_code,
          buyer_city: suggestion.city,
          buyer_country: suggestion.country || 'NO',
          buyer_suggestion_choice: 'accept',
        },
      },
      {
        id: 'dismiss',
        label:
          orig !== ''
            ? t(`Nei, bruk «${orig}»`, `No, keep "${orig}"`)
            : t('Nei', 'No'),
        style: 'secondary',
        patch: {
          clear_buyer_orgnr: true,
          buyer_suggestion_choice: 'dismiss',
        },
      },
    ],
  };
}

function parseOption(raw: unknown): ClarificationOption | null {
  if (typeof raw !== 'object' || raw === null) return null;
  const rec = raw as Record<string, unknown>;
  if (typeof rec.id !== 'string' || typeof rec.label !== 'string') return null;
  const id = rec.id.trim();
  const label = rec.label.trim();
  if (!id || !label) return null;
  return {
    id,
    label,
    detail: typeof rec.detail === 'string' ? rec.detail : null,
    style: rec.style === 'primary' ? 'primary' : 'secondary',
    patch:
      typeof rec.patch === 'object' && rec.patch !== null
        ? (rec.patch as ClarificationPatch)
        : null,
    reply_text: typeof rec.reply_text === 'string' ? rec.reply_text : null,
  };
}

function parseClarification(raw: unknown): DraftClarification | null {
  if (typeof raw !== 'object' || raw === null) return null;
  const rec = raw as Record<string, unknown>;
  if (typeof rec.key !== 'string' || typeof rec.question !== 'string') return null;
  const key = rec.key.trim();
  const question = rec.question.trim();
  if (!key || !question) return null;
  const kind =
    rec.kind === 'confirm' || rec.kind === 'choice' || rec.kind === 'input'
      ? rec.kind
      : 'choice';
  const options = Array.isArray(rec.options)
    ? rec.options.map(parseOption).filter((item): item is ClarificationOption => item !== null)
    : [];
  const allowFreeText = Boolean(rec.allow_free_text) || kind === 'input';
  if (options.length === 0 && !allowFreeText) return null;
  return {
    key,
    kind,
    question,
    meta: typeof rec.meta === 'string' ? rec.meta : null,
    blocking: rec.blocking !== false,
    options,
    allow_free_text: allowFreeText,
    input_placeholder:
      typeof rec.input_placeholder === 'string' ? rec.input_placeholder : null,
    input_submit_label:
      typeof rec.input_submit_label === 'string' ? rec.input_submit_label : null,
  };
}

/**
 * Return all pending blocking clarifications for a `FakturaDraft`, falling back
 * to synthesizing `buyer_register_confirm` if only `buyer_register_suggestion`
 * was provided by an older backend.
 */
export function getDraftClarifications(proposal: FakturaDraft): DraftClarification[] {
  const explicit = (proposal.clarifications ?? []).filter((c) => c.blocking !== false);
  if (explicit.length > 0) return explicit;
  if (proposal.buyer_register_suggestion != null) {
    return [
      buildLegacyBuyerClarification(proposal.buyer_register_suggestion, proposal.buyer_name),
    ];
  }
  return [];
}

/**
 * Return all pending blocking clarifications for an `utkast_faktura` chat action
 * proposal, with backwards-compatible fallback to `buyer_register_suggestion`.
 */
export function getChatActionClarifications(proposal: ChatActionProposal): DraftClarification[] {
  const rawList = proposal.payload.clarifications;
  if (Array.isArray(rawList)) {
    const parsed = rawList
      .map(parseClarification)
      .filter((item): item is DraftClarification => item !== null && item.blocking !== false);
    if (parsed.length > 0) return parsed;
  }
  const suggestion = extractBuyerSuggestionFromAction(proposal);
  if (suggestion !== null) {
    const origName =
      typeof proposal.payload.buyer_name === 'string' ? proposal.payload.buyer_name : null;
    return [buildLegacyBuyerClarification(suggestion, origName)];
  }
  return [];
}

/**
 * Apply one user-selected clarification option patch to a `FakturaDraft`,
 * removing the answered clarification while preserving any remaining ones.
 */
export function applyClarificationOptionToDraft(
  proposal: FakturaDraft,
  clarification: DraftClarification,
  option: ClarificationOption,
  parties: readonly Party[],
): FakturaDraft {
  const remaining = getDraftClarifications(proposal).filter(
    (item) => item.key !== clarification.key,
  );
  const patch = option.patch ?? null;

  let next: FakturaDraft = { ...proposal, clarifications: remaining };
  if (clarification.key === 'buyer_register_confirm') {
    if (patch?.buyer_suggestion_choice === 'accept' && proposal.buyer_register_suggestion != null) {
      next = {
        ...acceptRegisterBuyerSuggestion(proposal, parties),
        clarifications: remaining,
      };
      return next;
    }
    if (patch?.buyer_suggestion_choice === 'dismiss') {
      next = {
        ...dismissRegisterBuyerSuggestion(proposal),
        clarifications: remaining,
      };
      return next;
    }
  }

  if (patch === null) return next;

  if (patch.clear_party) {
    next.party_id = null;
    next.party_match = null;
  }
  if (patch.party_id !== undefined && patch.party_id !== null) {
    const matched = parties.find((p) => p.id === patch.party_id);
    next.party_id = patch.party_id;
    next.party_match = 'navn';
    if (matched !== undefined) {
      next.buyer_name = matched.name;
      next.buyer_orgnr = matched.orgnr;
      next.buyer_is_business = matched.orgnr !== null;
    }
  }
  if (patch.clear_buyer_orgnr) {
    next.buyer_orgnr = null;
    next.buyer_orgnr_source = null;
  }
  if (patch.buyer_orgnr !== undefined && patch.buyer_orgnr !== null) {
    const targetDigits = digitsOnly(patch.buyer_orgnr);
    const matchedByOrgnr =
      targetDigits.length === 9 && next.party_id === null
        ? parties.find((p) => digitsOnly(p.orgnr) === targetDigits)
        : undefined;
    if (matchedByOrgnr !== undefined) {
      next.party_id = matchedByOrgnr.id;
      next.party_match = 'orgnr';
      next.buyer_name = matchedByOrgnr.name;
      next.buyer_orgnr = matchedByOrgnr.orgnr;
      next.buyer_is_business = true;
    } else {
      next.buyer_orgnr = patch.buyer_orgnr;
      if (patch.buyer_name !== undefined && patch.buyer_name !== null) {
        next.buyer_name = patch.buyer_name;
      }
    }
    if (patch.buyer_orgnr_source !== undefined) {
      next.buyer_orgnr_source = patch.buyer_orgnr_source;
    }
  } else if (patch.buyer_name !== undefined && patch.buyer_name !== null) {
    next.buyer_name = patch.buyer_name;
  }

  if (patch.buyer_is_business !== undefined && patch.buyer_is_business !== null) {
    next.buyer_is_business = patch.buyer_is_business;
  }

  const hasTextAddr = Boolean(
    next.buyer_address_line?.trim() ||
      next.buyer_postal_code?.trim() ||
      next.buyer_city?.trim(),
  );
  if (!hasTextAddr && next.party_id === null) {
    if (patch.buyer_address_line !== undefined && patch.buyer_address_line !== null) {
      next.buyer_address_line = patch.buyer_address_line;
    }
    if (patch.buyer_postal_code !== undefined && patch.buyer_postal_code !== null) {
      next.buyer_postal_code = patch.buyer_postal_code;
    }
    if (patch.buyer_city !== undefined && patch.buyer_city !== null) {
      next.buyer_city = patch.buyer_city;
    }
  }

  if (patch.invoice_email !== undefined && patch.invoice_email !== null) {
    next.invoice_email = patch.invoice_email;
  }
  if (patch.delivery_date !== undefined && patch.delivery_date !== null) {
    next.delivery_date = patch.delivery_date;
  }
  if (patch.delivery_place !== undefined && patch.delivery_place !== null) {
    next.delivery_place = patch.delivery_place;
  }
  if (patch.due_date !== undefined && patch.due_date !== null) {
    next.due_date = patch.due_date;
  }
  if (patch.buyer_reference !== undefined && patch.buyer_reference !== null) {
    next.buyer_reference = patch.buyer_reference;
  }
  if (patch.order_reference !== undefined && patch.order_reference !== null) {
    next.order_reference = patch.order_reference;
  }
  if (patch.currency_code !== undefined && patch.currency_code !== null) {
    next.currency_code = patch.currency_code;
  }
  if (patch.language !== undefined && patch.language !== null) {
    next.language = patch.language;
  }
  if (patch.note !== undefined && patch.note !== null) {
    next.note = patch.note;
  }

  if (Array.isArray(patch.lines) && patch.lines.length > 0) {
    next.lines = patch.lines.map(
      (ln): DraftedLine => ({
        description: ln.description,
        quantity: String(ln.quantity),
        unit_code: ln.unit_code,
        unit_price: String(ln.unit_price),
        tax_code: ln.tax_code,
        ...(ln.discount_percent !== undefined ? { discount_percent: ln.discount_percent } : {}),
        ...(ln.income_account_number !== undefined
          ? { income_account_number: ln.income_account_number }
          : {}),
      }),
    );
  } else if (patch.tax_code != null || patch.unit_price != null) {
    next.lines = next.lines.map((ln, idx) => {
      if (patch.line_index !== undefined && patch.line_index !== null && patch.line_index !== idx) {
        return ln;
      }
      return {
        ...ln,
        ...(patch.tax_code != null ? { tax_code: patch.tax_code } : {}),
        ...(patch.unit_price != null ? { unit_price: String(patch.unit_price) } : {}),
      };
    });
  }

  if (clarification.key === 'buyer_register_confirm' || clarification.key === 'buyer_candidates') {
    next.buyer_register_suggestion = null;
  }

  return next;
}

/**
 * Combine an original draft prompt with the user's answer to a free-text
 * follow-up clarification so re-running AI extraction keeps all prior details.
 */
export function buildClarificationFollowUpPrompt(
  originalPrompt: string | undefined,
  clarification: DraftClarification,
  answerText: string,
): string {
  const answer = answerText.trim();
  const base = (originalPrompt ?? '').trim();
  if (!base) return answer;
  if (!answer) return base;
  if (clarification.key === 'missing_buyer') {
    return `${base}\n${t('Kjøper', 'Buyer')}: ${answer}`;
  }
  if (clarification.key === 'missing_price') {
    return `${base}\n${t('Pris eks. mva', 'Price excl. VAT')}: ${answer}`;
  }
  return `${base}\n${answer}`;
}
