/**
 * ENK farm tax-card section (`#skattekort`) extracted from `/buskap/`.
 *
 * Keeps `buskap.astro` focused on the livestock/inventory count workflow while
 * sharing its `YearRequestGuard` so switching financial years can never save or
 * render a tax card onto the wrong year.
 */

import {
  ApiError,
  updateFarmTaxCard,
  type Company,
  type FarmTaxCardState,
} from './api';
import { isZeroDecimal, normaliseAmount } from './amount';
import { el, setStatus, show } from './dom';
import { formatDecimalInput, kroner } from './format';

export interface BuskapTaxCardDeps {
  getCompany: () => Company | null;
  mayWrite: () => boolean;
  matchesActiveYear: (year: number | null | undefined) => boolean;
}

export interface BuskapTaxCardController {
  render(card: FarmTaxCardState): void;
  hide(): void;
  clearStatus(): void;
}

function renderSummaryPairs(target: HTMLElement, rows: [string, string][]): void {
  target.replaceChildren(
    ...rows.flatMap(([label, value]) => {
      const dt = document.createElement('dt');
      dt.textContent = label;
      const dd = document.createElement('dd');
      dd.textContent = value;
      return [dt, dd];
    }),
  );
}

export function mountBuskapTaxCard(deps: BuskapTaxCardDeps): BuskapTaxCardController {
  const skStatus = el<HTMLParagraphElement>('#sk-status');
  const skForm = el<HTMLFormElement>('#skattekort-form');
  const saveBtn = el<HTMLButtonElement>('#sk-save');
  let loadedYear: number | null = null;
  let saving = false;
  let loadSeq = 0;
  let saveSeq = 0;

  function render(card: FarmTaxCardState): void {
    loadSeq += 1;
    loadedYear = card.year;
    const mayWrite = deps.mayWrite();
    show(el('#skattekort'), true);
    el<HTMLAnchorElement>('#sk-skatt-link').href = `/skattemelding/#${card.year}`;

    if (!card.allowed) {
      el('#sk-refusal').textContent =
        card.refusal ??
        'Jordbrukskonto, tømmerkonto og jordbruksfradrag gjelder bare enkeltpersonforetak (ENK).';
      show(el('#sk-refusal'), true);
      show(skForm, false);
      return;
    }

    show(el('#sk-refusal'), false);
    show(skForm, true);

    el<HTMLInputElement>('#sk-driftsenhet').value = card.driftsenhet;
    el<HTMLInputElement>('#sk-kommune').value = card.kommunenummer ?? '';

    const jk = card.jordbrukskonto;
    el<HTMLInputElement>('#sk-jk-aktiv').checked = jk.aktiv;
    el<HTMLInputElement>('#sk-jk-ib').value = formatDecimalInput(jk.inngaaende_saldo);
    el<HTMLInputElement>('#sk-jk-overfort').value = formatDecimalInput(jk.overfoert_fra_drift);
    el<HTMLInputElement>('#sk-jk-sats').value = formatDecimalInput(jk.valgt_sats);
    el('#sk-jk-hint').textContent =
      `Lovfestet sats for ${card.year}: minst ${formatDecimalInput(jk.lovfestet_sats)} % ved positivt grunnlag ` +
      `(tillatt ${formatDecimalInput(jk.min_sats)}–${formatDecimalInput(jk.max_sats)} %). Regnskapsresultat: ${kroner(card.regnskapsresultat)}.`;
    const jkHasFradrag = !isZeroDecimal(jk.fradragsfoering);
    renderSummaryPairs(el('#sk-jk-summary'), [
      ['Grunnlag på jordbrukskonto', kroner(jk.grunnlag)],
      [
        jkHasFradrag ? 'Fradragsføring' : 'Inntektsføring',
        jkHasFradrag ? kroner(jk.fradragsfoering) : kroner(jk.inntektsfoering),
      ],
      ['Utgående saldo', kroner(jk.utgaaende_saldo)],
      ['Skattemessig effekt på resultatet', kroner(jk.skattemessig_effekt)],
    ]);

    const tk = card.toemmerkonto;
    el<HTMLInputElement>('#sk-tk-aktiv').checked = tk.aktiv;
    el<HTMLInputElement>('#sk-tk-ib').value = formatDecimalInput(tk.inngaaende_saldo);
    el<HTMLInputElement>('#sk-tk-overfort').value = formatDecimalInput(tk.overfoert_fra_skogbruk);
    el<HTMLInputElement>('#sk-tk-sats').value = formatDecimalInput(tk.valgt_sats);
    el('#sk-tk-hint').textContent =
      `Tillatt sats ved dette grunnlaget: ${formatDecimalInput(tk.min_sats)}–${formatDecimalInput(tk.max_sats)} % ` +
      '(minst 20 % ved grunnlag fra 30 000 kr; 100 % hvis positivt grunnlag er under 30 000 kr).';
    const tkHasFradrag = !isZeroDecimal(tk.fradragsfoering);
    renderSummaryPairs(el('#sk-tk-summary'), [
      ['Grunnlag på tømmerkonto', kroner(tk.grunnlag)],
      [
        tkHasFradrag ? 'Fradragsføring' : 'Inntektsføring',
        tkHasFradrag ? kroner(tk.fradragsfoering) : kroner(tk.inntektsfoering),
      ],
      ['Utgående saldo', kroner(tk.utgaaende_saldo)],
      ['Skattemessig effekt på resultatet', kroner(tk.skattemessig_effekt)],
    ]);

    const jf = card.jordbruksfradrag;
    el<HTMLInputElement>('#sk-jf-vilkaar').checked = jf.vilkaar_oppfylt;
    el<HTMLInputElement>('#sk-jf-grunnlag').value =
      jf.grunnlag_overstyrt === null ? '' : formatDecimalInput(jf.grunnlag_overstyrt);
    el<HTMLInputElement>('#sk-jf-ektefelle').value = formatDecimalInput(jf.ektefelle_andel_prosent);
    el('#sk-jf-hint').textContent =
      `${jf.satser.kilde}: bunnfradrag ${kroner(jf.satser.bunnfradrag)} + ${formatDecimalInput(jf.satser.tilleggssats_prosent)} % av overskytende, ` +
      `maksimalt ${kroner(jf.satser.maksimalt_fradrag)}. Beregnet grunnlag fra regnskapet: ${kroner(jf.grunnlag_fra_regnskap)}.`;
    const jfRows: [string, string][] = [
      ['Grunnlag for beregning', kroner(jf.grunnlag)],
      ['Estimert jordbruksfradrag totalt', kroner(jf.totalt_fradrag)],
      [
        `Innehavers andel (${formatDecimalInput(jf.innehaver_andel_prosent)} %)`,
        kroner(jf.innehaver_fradrag),
      ],
    ];
    if (!isZeroDecimal(jf.ektefelle_andel_prosent)) {
      jfRows.push([
        `Ektefelles andel (${formatDecimalInput(jf.ektefelle_andel_prosent)} %)`,
        kroner(jf.ektefelle_fradrag),
      ]);
    }
    renderSummaryPairs(el('#sk-jf-summary'), jfRows);

    for (const input of skForm.querySelectorAll<HTMLInputElement>('input')) {
      input.disabled = !mayWrite;
    }
    saveBtn.disabled = !mayWrite || saving;
    show(el('#sk-actions'), mayWrite);
  }

  function hide(): void {
    loadSeq += 1;
    saving = false;
    loadedYear = null;
    show(el('#skattekort'), false);
  }

  function clearStatus(): void {
    setStatus(skStatus, '');
  }

  skForm.addEventListener('submit', (event) => {
    event.preventDefault();
    const company = deps.getCompany();
    if (
      company === null ||
      !deps.mayWrite() ||
      saving ||
      loadedYear === null ||
      !deps.matchesActiveYear(loadedYear)
    ) {
      return;
    }
    const targetYear = loadedYear;
    setStatus(skStatus, '');

    const parseMoney = (selector: string, label: string): string | null => {
      const raw = el<HTMLInputElement>(selector).value.trim();
      const norm = normaliseAmount(raw === '' ? '0' : raw, 2);
      if (norm === null) {
        setStatus(skStatus, `Ugyldig beløp i feltet «${label}».`);
        return null;
      }
      return isZeroDecimal(norm) ? '0' : norm;
    };

    const parseOptionalMoney = (selector: string, label: string): string | null | undefined => {
      const raw = el<HTMLInputElement>(selector).value.trim();
      if (raw === '') return null;
      const norm = normaliseAmount(raw, 2);
      if (norm === null) {
        setStatus(skStatus, `Ugyldig beløp i feltet «${label}».`);
        return undefined;
      }
      return isZeroDecimal(norm) ? '0' : norm;
    };

    const jkIb = parseMoney('#sk-jk-ib', 'Inngående saldo (jordbrukskonto)');
    if (jkIb === null) return;
    const jkOverfort = parseMoney('#sk-jk-overfort', 'Overført fra årets jordbruksdrift');
    if (jkOverfort === null) return;
    const jkSats = parseOptionalMoney('#sk-jk-sats', 'Sats for jordbrukskonto');
    if (jkSats === undefined) return;

    const tkIb = parseMoney('#sk-tk-ib', 'Inngående saldo (tømmerkonto)');
    if (tkIb === null) return;
    const tkOverfort = parseMoney('#sk-tk-overfort', 'Overført fra skogbruk');
    if (tkOverfort === null) return;
    const tkSats = parseOptionalMoney('#sk-tk-sats', 'Sats for tømmerkonto');
    if (tkSats === undefined) return;

    const jfGrunnlag = parseOptionalMoney('#sk-jf-grunnlag', 'Overstyrt grunnlag');
    if (jfGrunnlag === undefined) return;
    const ektefelle = parseMoney('#sk-jf-ektefelle', 'Ektefelleandel (%)');
    if (ektefelle === null) return;

    const kommune = el<HTMLInputElement>('#sk-kommune').value.trim();
    const capturedLoadSeq = loadSeq;
    const mySaveSeq = ++saveSeq;
    saving = true;
    saveBtn.disabled = true;

    updateFarmTaxCard(company.id, {
      aar: targetYear,
      driftsenhet: el<HTMLInputElement>('#sk-driftsenhet').value.trim() || null,
      kommunenummer: kommune === '' ? null : kommune,
      jordbrukskonto_aktiv: el<HTMLInputElement>('#sk-jk-aktiv').checked,
      jordbruk_inngaaende_saldo: jkIb,
      jordbruk_overfoert_fra_drift: jkOverfort,
      jordbruk_sats: jkSats,
      toemmerkonto_aktiv: el<HTMLInputElement>('#sk-tk-aktiv').checked,
      toemmer_inngaaende_saldo: tkIb,
      toemmer_overfoert_fra_skogbruk: tkOverfort,
      toemmer_sats: tkSats,
      jordbruksfradrag_vilkaar_oppfylt: el<HTMLInputElement>('#sk-jf-vilkaar').checked,
      jordbruksfradrag_grunnlag_overstyrt: jfGrunnlag,
      ektefelle_andel_prosent: ektefelle,
    })
      .then((updated) => {
        if (capturedLoadSeq !== loadSeq || !deps.matchesActiveYear(targetYear)) return;
        saving = false;
        render(updated);
        setStatus(
          skStatus,
          `Skattekortet for ${targetYear} er lagret og inngår i skattemeldingen.`,
          'ok',
        );
      })
      .catch((error: unknown) => {
        if (capturedLoadSeq !== loadSeq || !deps.matchesActiveYear(targetYear)) return;
        setStatus(
          skStatus,
          error instanceof ApiError ? error.message : 'Vi fikk ikke lagret skattekortet.',
        );
      })
      .finally(() => {
        if (mySaveSeq === saveSeq) {
          saving = false;
          saveBtn.disabled = !deps.mayWrite();
        }
      });
  });

  return { render, hide, clearStatus };
}
