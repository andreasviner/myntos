/**
 * Tab 3 controller («Mva-kompensasjon, OSS/VOEC og driftsmidler») for `/toll-og-mva/`.
 *
 * Extracted from `toll-og-mva.astro` to keep the page below the 800-line soft
 * limit, guard downloads against double clicks, and fail closed on scope writes.
 */

import {
  downloadMvaCompensationXml,
  downloadOssVoecCsv,
  getAssetScopeSummary,
  getMvaCompensation,
  getOssVoecSummary,
  putAssetScopeTag,
} from '../api_skatt_ekstra';
import { createRequestSequence, refreshAfterWrite } from '../async_guards';
import { el, setStatus, triggerBlobDownload } from '../dom';
import { sanitizeDownloadFilename } from '../faktura/downloads';
import { companyFileSlug, formatDecimalInput, kroner } from '../format';
import { canInCompany } from '../session';
import { schemeLabel, validateKommuneNumber } from '../skatt_ekstra';
import { errorMessage, type CustomsContext } from './shared';

export interface KompensasjonOssScopeController {
  loadKompensasjon: () => Promise<void>;
  loadOssVoec: () => Promise<void>;
  loadAssetScopeSummary: (throwOnError?: boolean) => Promise<void>;
}

export function initKompensasjonOssScope(
  ctx: CustomsContext,
  makeTile: (label: string, value: string) => HTMLElement,
): KompensasjonOssScopeController {
  const kompSeq = createRequestSequence();
  const ossSeq = createRequestSequence();
  const assetScopeSeq = createRequestSequence();

  async function loadKompensasjon(): Promise<void> {
    const ticket = kompSeq.next();
    const statusNode = el('#komp-status');
    setStatus(statusNode, '');
    const rawPeriod = el<HTMLSelectElement>('#komp-period').value;
    const period = rawPeriod ? Number(rawPeriod) : null;
    try {
      const data = await getMvaCompensation(ctx.company().id, ctx.year(), period);
      if (!kompSeq.isCurrent(ticket)) return;
      el('#komp-tiles').replaceChildren(
        makeTile('Grunnlag totalt', kroner(data.total_basis_nok)),
        makeTile('Kompensasjonsberettiget mva', kroner(data.total_eligible_vat_nok)),
        makeTile('Kompensasjonsbeløp (hele kr)', kroner(data.kompensasjonsbelop_kr)),
        makeTile(
          'Minstegrense (20 000 kr)',
          data.over_minimum_threshold ? 'Over minstegrense' : 'Under minstegrense',
        ),
      );
      el<HTMLTableSectionElement>('#komp-rows').replaceChildren(
        ...data.lines.map((ln) => {
          const tr = document.createElement('tr');
          [
            ln.mva_kode,
            kroner(ln.basis_nok),
            kroner(ln.vat_amount_nok),
            kroner(ln.rounded_vat_kr),
            String(ln.line_count),
          ].forEach((txt, idx) => {
            const td = document.createElement('td');
            if (idx > 0) td.className = 'num';
            td.textContent = txt;
            tr.append(td);
          });
          return tr;
        }),
      );
    } catch (err) {
      if (!kompSeq.isCurrent(ticket)) return;
      setStatus(statusNode, errorMessage(err, 'Kunne ikke hente mva-kompensasjon.'));
    }
  }

  async function loadOssVoec(): Promise<void> {
    const ticket = ossSeq.next();
    const statusNode = el('#oss-status');
    setStatus(statusNode, '');
    const rawQ = el<HTMLSelectElement>('#oss-quarter').value;
    const quarter = rawQ ? Number(rawQ) : null;
    try {
      const data = await getOssVoecSummary(ctx.company().id, ctx.year(), quarter);
      if (!ossSeq.isCurrent(ticket)) return;
      el('#oss-tiles').replaceChildren(
        makeTile('VOEC netto (NO)', kroner(data.total_voec_net_nok)),
        makeTile('VOEC mva (NO)', kroner(data.total_voec_vat_nok)),
        makeTile('EU OSS netto', kroner(data.total_eu_oss_net_nok)),
        makeTile('EU OSS mva', kroner(data.total_eu_oss_vat_nok)),
      );
      el<HTMLTableSectionElement>('#oss-rows').replaceChildren(
        ...data.rows.map((r) => {
          const tr = document.createElement('tr');
          [
            schemeLabel(r.scheme),
            r.country_code,
            `${formatDecimalInput(r.vat_rate_percent)} %`,
            kroner(r.net_nok),
            kroner(r.vat_nok),
            kroner(r.gross_nok),
            `${r.invoice_count} fakt. / ${r.credit_note_count} kred.`,
          ].forEach((txt, idx) => {
            const td = document.createElement('td');
            if (idx >= 2) td.className = 'num';
            td.textContent = txt;
            tr.append(td);
          });
          return tr;
        }),
      );
    } catch (err) {
      if (!ossSeq.isCurrent(ticket)) return;
      setStatus(statusNode, errorMessage(err, 'Kunne ikke hente OSS/VOEC-oversikt.'));
    }
  }

  async function loadAssetScopeSummary(throwOnError = false): Promise<void> {
    const ticket = assetScopeSeq.next();
    const tbody = el<HTMLTableSectionElement>('#scope-rows');
    try {
      const data = await getAssetScopeSummary(ctx.company().id, ctx.year());
      if (!assetScopeSeq.isCurrent(ticket)) return;
      tbody.replaceChildren(
        ...data.buckets.map((b) => {
          const tr = document.createElement('tr');
          const naering = b.naering_code
            ? `${b.naering_code} ${b.naering_name ?? ''}`.trim()
            : 'Ikke gruppert';
          const kommune = b.kommune_number
            ? `${b.kommune_number} ${b.kommune_name ?? ''}`.trim()
            : 'Ikke angitt';
          [
            naering,
            kommune,
            b.saldogruppe.toUpperCase(),
            String(b.asset_count),
            kroner(b.total_cost),
            kroner(b.net_cost_basis),
            kroner(b.estimated_tax_closing),
          ].forEach((txt, idx) => {
            const td = document.createElement('td');
            if (idx >= 3) td.className = 'num';
            td.textContent = txt;
            tr.append(td);
          });
          return tr;
        }),
      );
    } catch (err) {
      if (!assetScopeSeq.isCurrent(ticket)) return;
      if (throwOnError) throw err;
      setStatus(el('#scope-status'), errorMessage(err, 'Kunne ikke hente driftsmiddelgruppering.'));
    }
  }

  el('#komp-refresh').addEventListener('click', () => void loadKompensasjon());
  const kompXmlBtn = el<HTMLButtonElement>('#komp-xml-btn');
  kompXmlBtn.addEventListener('click', async () => {
    const company = ctx.company();
    if (!canInCompany(company, 'ledger:read') || kompXmlBtn.disabled) return;
    kompXmlBtn.disabled = true;
    setStatus(el('#komp-status'), '');
    const rawPeriod = el<HTMLSelectElement>('#komp-period').value;
    const period = rawPeriod ? Number(rawPeriod) : null;
    try {
      const year = ctx.year();
      const blob = await downloadMvaCompensationXml(company.id, year, period);
      triggerBlobDownload(
        blob,
        sanitizeDownloadFilename(
          `mva-kompensasjon-${companyFileSlug(company)}-${year}.xml`,
          `mva-kompensasjon-${year}.xml`,
        ),
      );
    } catch (err) {
      setStatus(el('#komp-status'), errorMessage(err, 'Kunne ikke laste ned XML.'));
    } finally {
      kompXmlBtn.disabled = false;
    }
  });

  el('#oss-refresh').addEventListener('click', () => void loadOssVoec());
  const ossCsvBtn = el<HTMLButtonElement>('#oss-csv-btn');
  ossCsvBtn.addEventListener('click', async () => {
    const company = ctx.company();
    if (!canInCompany(company, 'ledger:read') || ossCsvBtn.disabled) return;
    ossCsvBtn.disabled = true;
    setStatus(el('#oss-status'), '');
    const rawQ = el<HTMLSelectElement>('#oss-quarter').value;
    const quarter = rawQ ? Number(rawQ) : null;
    try {
      const year = ctx.year();
      const blob = await downloadOssVoecCsv(company.id, year, quarter);
      triggerBlobDownload(
        blob,
        sanitizeDownloadFilename(
          `oss-voec-${companyFileSlug(company)}-${year}.csv`,
          `oss-voec-${year}.csv`,
        ),
      );
    } catch (err) {
      setStatus(el('#oss-status'), errorMessage(err, 'Kunne ikke laste ned CSV.'));
    } finally {
      ossCsvBtn.disabled = false;
    }
  });

  el<HTMLFormElement>('#scope-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    if (!ctx.mayWrite()) return;
    const form = event.currentTarget as HTMLFormElement;
    const statusNode = el('#scope-status');
    const submitBtn = el<HTMLButtonElement>('#scope-submit');
    setStatus(statusNode, '');
    const fd = new FormData(form);
    const assetId = Number(fd.get('asset_id'));
    const kommuneNumber = String(fd.get('kommune_number') ?? '').trim();
    if (!Number.isInteger(assetId) || assetId < 1) {
      setStatus(statusNode, 'Oppgi en gyldig driftsmiddel-ID.');
      return;
    }
    const kErr = validateKommuneNumber(kommuneNumber);
    if (kErr !== null) {
      setStatus(statusNode, kErr);
      return;
    }
    submitBtn.disabled = true;
    try {
      await putAssetScopeTag(ctx.company().id, assetId, {
        naering_code: String(fd.get('naering_code') ?? '').trim() || null,
        naering_name: String(fd.get('naering_name') ?? '').trim() || null,
        kommune_number: kommuneNumber || null,
        kommune_name: String(fd.get('kommune_name') ?? '').trim() || null,
      });
      await refreshAfterWrite(
        () => loadAssetScopeSummary(true),
        statusNode,
        `Lagret næring- og kommunetilknytning på driftsmiddel #${assetId}.`,
      );
    } catch (err) {
      setStatus(statusNode, errorMessage(err, 'Kunne ikke lagre tilknytning.'));
    } finally {
      submitBtn.disabled = false;
    }
  });

  return { loadKompensasjon, loadOssVoec, loadAssetScopeSummary };
}
