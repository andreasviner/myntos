/**
 * File-upload prefill controller for `/inngaende-balanse/`:
 * - SAF-T (XML/ZIP) opening-balance prefill & missing account/party onboarding
 * - Saldobalanse CSV/Excel prefill
 * - Saldobalanse / årsregnskap PDF preview (`POST .../inngaende-balanse/pdf/forhandsvis`)
 */

import { isZeroDecimal } from '../amount';
import {
  ApiError,
  createAccount,
  createParty,
  listParties,
  previewOpeningBalancePdf,
  readSaft,
  readSaldobalanse,
  type Company,
  type OpeningArchiveSource,
  type OpeningLine,
  type OpeningPdfPreview,
  type OpeningState,
  type Party,
  type SaftOpening,
} from '../api';
import { createRequestSequence, refreshFailedNotice, refreshSafely } from '../async_guards';
import { el, setStatus, show } from '../dom';
import { kroner, orgnummer } from '../format';
import { t } from '../i18n';
import { canInCompany } from '../session';

const SAFT_NOTES = new Set([
  'udisponert_resultat',
  'mva_flyttet_til_2740',
  'kontoer_slatt_sammen',
  'gruppering_avviker',
  'gruppering_fra_filen_brukes_ikke',
  'reskontro_avviker',
  'bankkonto_utenfor_1920',
]);

export interface OpeningFileUploadDeps {
  getCompany: () => Company;
  getState: () => OpeningState;
  setParties: (next: Party[]) => void;
  setArchiveSource: (source: OpeningArchiveSource | undefined) => void;
  fillLines: (lines: OpeningLine[]) => void;
  renderList: (target: HTMLUListElement, items: string[]) => void;
  formStatus: HTMLParagraphElement;
}

export function mountOpeningFileUploads(deps: OpeningFileUploadDeps): {
  clearUploads: () => void;
} {
  let saftFile: File | null = null;
  let saftRead: SaftOpening | null = null;
  const uploadSeq = createRequestSequence();

  const pdfBox = el<HTMLDivElement>('#pdf-preview-box');
  const pdfSummary = el<HTMLParagraphElement>('#pdf-preview-summary');
  const pdfMethodBadge = el<HTMLSpanElement>('#pdf-method-badge');
  const pdfAiNote = el<HTMLParagraphElement>('#pdf-ai-note');
  const pdfWarnings = el<HTMLUListElement>('#pdf-warnings');
  const pdfSkippedDetails = el<HTMLDetailsElement>('#pdf-skipped-details');
  const pdfSkippedSummary = el<HTMLElement>('#pdf-skipped-summary');
  const pdfSkippedList = el<HTMLUListElement>('#pdf-skipped-list');
  const fileInput = el<HTMLInputElement>('#csv');
  const pdfBtn = el<HTMLButtonElement>('#pdf-preview-trigger');
  const pdfInput = el<HTMLInputElement>('#pdf-file-input');

  function renderSaft(read: SaftOpening | null): void {
    const accounts = read?.accounts_to_add ?? [];
    const partiesToAdd = read?.parties_to_add ?? [];
    show(el('#saft-missing'), accounts.length + partiesToAdd.length > 0);
    el('#saft-missing-intro').textContent = t(
      `Filen har saldoer på ${accounts.length} kontoer som ikke er i kontoplanen, og åpne poster på ${partiesToAdd.length} kunder og leverandører som ikke er registrert. De legges til med navnet, nummeret og grupperingen fra filen.`,
      `The file contains balances on ${accounts.length} accounts not yet in your chart of accounts, and open items for ${partiesToAdd.length} unregistered customers and suppliers. They will be added with the name, number, and grouping from the file.`,
    );
    deps.renderList(
      el<HTMLUListElement>('#saft-accounts'),
      accounts.map(
        (add) => `${add.number} ${add.description} (fra ${add.source_accounts.join(', ')})`,
      ),
    );
    deps.renderList(
      el<HTMLUListElement>('#saft-parties'),
      partiesToAdd.map(
        (add) =>
          `${add.party_id ?? ''} ${add.name} (${add.party_type === 'kunde' ? 'kunde' : 'leverandør'}` +
          `${add.orgnr === null ? '' : `, org.nr. ${orgnummer(add.orgnr)}`})`.trim(),
      ),
    );
    const company = deps.getCompany();
    const mayWrite = canInCompany(company, 'ledger:write');
    const mayChart = canInCompany(company, 'ledger:chart');
    el<HTMLButtonElement>('#saft-add').disabled = !mayWrite || (accounts.length > 0 && !mayChart);
    show(el('#saft-add-hint'), accounts.length > 0 && !mayChart);
    deps.renderList(
      el<HTMLUListElement>('#saft-notes'),
      (read?.findings ?? []).filter((f) => SAFT_NOTES.has(f.code)).map((f) => f.message),
    );
  }

  function renderPdfPreview(preview: OpeningPdfPreview | null): void {
    if (preview === null) {
      pdfWarnings.replaceChildren();
      pdfSkippedList.replaceChildren();
      pdfSkippedDetails.open = false;
      show(pdfBox, false);
      return;
    }

    const pagesText =
      preview.page_count === 1
        ? t('1 side', '1 page')
        : t(`${preview.page_count} sider`, `${preview.page_count} pages`);
    const balText = preview.balanced
      ? t('Balanserer (debet = kredit)', 'Balanced (debit = credit)')
      : t(`Differanse: ${kroner(preview.difference)}`, `Difference: ${kroner(preview.difference)}`);
    pdfSummary.textContent = t(
      `Leste ${preview.lines.length} balansekontoer (${pagesText}) · ${balText}`,
      `Read ${preview.lines.length} balance-sheet accounts (${pagesText}) · ${balText}`,
    );

    const isAi = preview.extraction_method === 'ki_fallback';
    pdfMethodBadge.dataset.method = preview.extraction_method;
    pdfMethodBadge.textContent = isAi
      ? t('KI-assistert tolkning', 'AI-assisted extraction')
      : t('Deterministisk avlesning', 'Deterministic extraction');
    show(pdfAiNote, isAi);

    deps.renderList(pdfWarnings, preview.warnings);

    const skipped = preview.income_statement_lines ?? [];
    if (skipped.length > 0) {
      pdfSkippedSummary.textContent = t(
        `${skipped.length} resultatkontoer (3000–8999) ble hoppet over`,
        `${skipped.length} income-statement accounts (3000–8999) were skipped`,
      );
      pdfSkippedList.replaceChildren(
        ...skipped.map((line) => {
          const li = document.createElement('li');
          const hasDebit = !isZeroDecimal(line.debit, { emptyIsZero: true });
          const amt = hasDebit ? kroner(line.debit) : kroner(line.credit);
          const side = hasDebit ? t('Debet', 'Debit') : t('Kredit', 'Credit');
          li.textContent = `${line.account_number} ${line.description ?? line.account_description ?? ''} · ${side} ${amt}`.trim();
          return li;
        }),
      );
      show(pdfSkippedDetails, true);
    } else {
      pdfSkippedList.replaceChildren();
      show(pdfSkippedDetails, false);
    }

    show(pdfBox, true);
  }

  async function readSaftFile(file: File, ticket: number): Promise<void> {
    const company = deps.getCompany();
    const read = await readSaft(company.id, file);
    if (!uploadSeq.isCurrent(ticket)) return;
    saftFile = file;
    saftRead = read;
    deps.setArchiveSource({
      source_kind: 'saft',
      source_filename: read.source_filename ?? file.name,
      source_sha256: read.source_sha256 ?? null,
      archive_saldobalanse: true,
    });
    deps.fillLines(read.lines);
    renderSaft(read);
    const which = read.source.balances === 'inngaende' ? 'inngående' : 'utgående';
    const whichEn = read.source.balances === 'inngaende' ? 'opening' : 'closing';
    const year = read.source.start_date.slice(0, 4);
    setStatus(
      deps.formStatus,
      t(
        `Leste ${read.lines.length} linjer fra SAF-T-filen${read.source.software ? ` fra ${read.source.software}` : ''} (${which} saldoer for ${year}). Saldobalansen arkiveres automatisk som PDF-bilag ved føring.`,
        `Read ${read.lines.length} lines from the SAF-T file${read.source.software ? ` from ${read.source.software}` : ''} (${whichEn} balances for ${year}). The trial balance is automatically archived as a PDF voucher on posting.`,
      ),
      'ok',
    );
  }

  async function readPdfFile(file: File, ticket: number): Promise<void> {
    const company = deps.getCompany();
    setStatus(
      deps.formStatus,
      t('Leser saldobalanse fra PDF …', 'Reading trial balance from PDF …'),
    );
    const preview = await previewOpeningBalancePdf(company.id, file);
    if (!uploadSeq.isCurrent(ticket)) return;
    deps.setArchiveSource({
      source_kind: 'saldobalanse',
      source_filename: preview.source_filename ?? file.name,
      source_sha256: preview.source_sha256 ?? null,
      archive_saldobalanse: true,
    });
    deps.fillLines(preview.lines);
    renderPdfPreview(preview);
    const errorCount = preview.findings.filter((f) => f.severity === 'feil').length;
    if (errorCount > 0) {
      setStatus(
        deps.formStatus,
        t(
          `Leste ${preview.lines.length} balansekontoer fra PDF (${errorCount} funn å rette før føring). Trykk «Kontroller» for å se detaljer.`,
          `Read ${preview.lines.length} balance-sheet accounts from PDF (${errorCount} issues to fix before posting). Press "Validate" to see details.`,
        ),
      );
    } else {
      setStatus(
        deps.formStatus,
        t(
          `Leste ${preview.lines.length} balansekontoer fra PDF. Kontroller linjene og trykk «Kontroller» før føring.`,
          `Read ${preview.lines.length} balance-sheet accounts from PDF. Review the lines and press "Validate" before posting.`,
        ),
        'ok',
      );
    }
  }

  function handleUploadedFile(file: File): void {
    const ticket = uploadSeq.next();
    setStatus(deps.formStatus, '');
    saftFile = null;
    saftRead = null;
    deps.setArchiveSource(undefined);
    renderSaft(null);
    renderPdfPreview(null);

    const isPdf = /\.pdf$/i.test(file.name) || file.type === 'application/pdf';
    const reading = isPdf
      ? readPdfFile(file, ticket)
      : /\.(xml|zip)$/i.test(file.name)
        ? readSaftFile(file, ticket)
        : readSaldobalanse(deps.getCompany().id, file).then((review) => {
            if (!uploadSeq.isCurrent(ticket)) return;
            deps.setArchiveSource({
              source_kind: 'saldobalanse',
              source_filename: review.source_filename ?? file.name,
              source_sha256: review.source_sha256 ?? null,
              archive_saldobalanse: true,
            });
            deps.fillLines(review.lines);
            const errorCount = review.findings.filter((f) => f.severity === 'feil').length;
            if (errorCount > 0) {
              setStatus(
                deps.formStatus,
                t(
                  `Leste ${review.lines.length} kontoer fra filen (${errorCount} funn å rette før føring). Trykk «Kontroller» for å se detaljer.`,
                  `Read ${review.lines.length} accounts from the file (${errorCount} issues to fix before posting). Press "Validate" to see details.`,
                ),
              );
            } else {
              setStatus(
                deps.formStatus,
                t(
                  `Leste ${review.lines.length} kontoer fra filen. Saldobalansen arkiveres automatisk som PDF-bilag ved føring.`,
                  `Read ${review.lines.length} accounts from the file. The trial balance is automatically archived as a PDF voucher on posting.`,
                ),
                'ok',
              );
            }
          });

    reading.catch((error: unknown) => {
      if (!uploadSeq.isCurrent(ticket)) return;
      setStatus(
        deps.formStatus,
        error instanceof ApiError
          ? error.message
          : t('Vi fikk ikke lest filen.', 'Could not read the file.'),
      );
    });
  }

  fileInput.addEventListener('change', () => {
    const file = fileInput.files?.[0];
    if (file !== undefined) handleUploadedFile(file);
  });

  pdfBtn.addEventListener('click', () => {
    pdfInput.value = '';
    pdfInput.click();
  });

  pdfInput.addEventListener('change', () => {
    const file = pdfInput.files?.[0];
    if (file !== undefined) handleUploadedFile(file);
  });

  el('#saft-add').addEventListener('click', () => {
    const read = saftRead;
    const file = saftFile;
    if (read === null || file === null) return;
    const company = deps.getCompany();
    if (!canInCompany(company, 'ledger:write')) return;
    if (read.accounts_to_add.length > 0 && !canInCompany(company, 'ledger:chart')) return;
    const state = deps.getState();
    const button = el<HTMLButtonElement>('#saft-add');
    if (button.disabled) return;
    const ticket = uploadSeq.next();
    const label = button.textContent;
    button.disabled = true;
    setStatus(deps.formStatus, '');
    const year = state.year ?? Number(read.source.start_date.slice(0, 4));
    const total = read.accounts_to_add.length + read.parties_to_add.length;
    let done = 0;
    let added = 0;
    const steps = async (): Promise<void> => {
      for (const add of read.accounts_to_add) {
        if (!uploadSeq.isCurrent(ticket)) return;
        done += 1;
        button.textContent = t(
          `Legger til konto ${add.number} … ${done} av ${total}`,
          `Adding account ${add.number} … ${done} of ${total}`,
        );
        await createAccount(company.id, year, {
          number: add.number,
          description: add.description,
          account_type: add.account_type,
          grouping_category: add.grouping_category,
          grouping_code: add.grouping_code,
        });
        added += 1;
      }
      for (const add of read.parties_to_add) {
        if (!uploadSeq.isCurrent(ticket)) return;
        done += 1;
        button.textContent = t(
          `Legger til ${add.name} … ${done} av ${total}`,
          `Adding ${add.name} … ${done} of ${total}`,
        );
        await createParty(company.id, {
          party_type: add.party_type,
          name: add.name,
          orgnr: add.orgnr,
          party_id: add.party_id,
          address_line: add.address_line,
          postal_code: add.postal_code,
          city: add.city,
        });
        added += 1;
      }
    };
    steps()
      .then(async () => {
        if (!uploadSeq.isCurrent(ticket)) return;
        const addedMsg = t(
          `La til ${read.accounts_to_add.length} kontoer og ${read.parties_to_add.length} kunder og leverandører.`,
          `Added ${read.accounts_to_add.length} accounts and ${read.parties_to_add.length} customers and suppliers.`,
        );
        const ok = await refreshSafely(async () => {
          deps.setParties(await listParties(company.id));
          await readSaftFile(file, ticket);
        });
        if (!uploadSeq.isCurrent(ticket)) return;
        setStatus(
          deps.formStatus,
          ok
            ? t(
                `La til ${read.accounts_to_add.length} kontoer og ${read.parties_to_add.length} kunder og leverandører, og leste filen på nytt. Se over linjene og kontroller.`,
                `Added ${read.accounts_to_add.length} accounts and ${read.parties_to_add.length} customers and suppliers, and re-read the file. Review the lines and validate.`,
              )
            : refreshFailedNotice(addedMsg),
          'ok',
        );
      })
      .catch((error: unknown) => {
        if (!uploadSeq.isCurrent(ticket)) return;
        const base =
          error instanceof ApiError
            ? error.message
            : t('Vi fikk ikke lagt til alt.', 'Could not add everything.');
        setStatus(
          deps.formStatus,
          added > 0
            ? t(
                `${base} ${added} av ${total} ble lagt til før dette.`,
                `${base} ${added} of ${total} were added before this.`,
              )
            : base,
        );
      })
      .finally(() => {
        button.textContent = label;
        const current = deps.getCompany();
        const currentAccounts = saftRead?.accounts_to_add ?? [];
        button.disabled =
          !canInCompany(current, 'ledger:write') ||
          (currentAccounts.length > 0 && !canInCompany(current, 'ledger:chart'));
      });
  });

  return {
    clearUploads(): void {
      uploadSeq.invalidate();
      saftFile = null;
      saftRead = null;
      renderSaft(null);
      renderPdfPreview(null);
    },
  };
}
