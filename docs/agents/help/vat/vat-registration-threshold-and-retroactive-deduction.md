---
title: Become VAT-registered (50 000 kr threshold, etterfakturering, and § 8-6)
description: How a person tracks the 50 000 kr (or 140 000 kr) MVA registration threshold on the overview and uses /mva-registrering/ in Myntos, including «Ikke-medregnet omsetning (siste 12 mnd.)» diagnostics, «Ekstern omsetning før oppstart» for mid-year movers, activating VAT registration, supplemental VAT invoicing (etterfakturering), and retroactive input VAT deduction (tilbakegående avgiftsoppgjør, mval § 8-6). Use when someone asks about crossing 50 000 kr, why imported revenue is not counted, adding prior-program turnover before moving to Myntos, becoming VAT-registered, etterfakturering av mva, or tilbakegående avgiftsoppgjør.
pages: / /mva-registrering/ /mva/
skill: myntos-mva-registrering
---

# Become VAT-registered (50 000 kr threshold, etterfakturering, and § 8-6)

When a Norwegian business passes 50 000 kr in taxable turnover over any
rolling 12-month period (140 000 kr for charitable organisations), it must
register in Merverdiavgiftsregisteret. Myntos tracks this automatically on the
overview («Mål: Bli mva-registrert») and walks the person through registration,
etterfakturering av mva, and tilbakegående avgiftsoppgjør (mval § 8-6) on
«Mva-registrering».

## They might ask

- «Hvordan ser jeg hvor langt unna 50 000 kr-grensen for mva jeg er?»
- «Hva gjør jeg når jeg passerer 50 000 kr i omsetning i Myntos?»
- «Teller fakturaer importert fra et annet regnskapsprogram med i 50 000 kr-grensen for mva-registrering?»
- «Hvorfor vises ikke deler av omsetningen i 50 000 kr-målet, og hvordan legger jeg inn ekstern omsetning før oppstart?»
- «Hvordan etterfakturerer jeg mva i Myntos?»
- «Hvordan fører jeg tilbakegående avgiftsoppgjør i Myntos?»
- "How do I become VAT-registered and claim pre-registration VAT in Myntos?"

## Before they start

- Anyone with read access can view the progress bar and candidates.
- Changing goal settings or activating VAT registration requires
  «Administrator» or «Eier».
- Issuing etterfakturering or booking tilbakegående avgiftsoppgjør requires
  «Medlem», «Regnskapsfører», «Administrator», or «Eier».
- While the application is pending at Skatteetaten, invoices must still be
  issued without VAT (with a note that VAT will be invoiced once approved).
- If the business has mixed activity (both taxable/zero-rated sales and
  VAT-exempt sales under mval kap. 3 such as healthcare, education, or
  culture), pick «Unntatt mva (utenfor mva-loven)» on exempt lines in «Faktura»
  (or «Salg unntatt mva (utenfor mva-loven)» in «Inn og ut») so they post to
  account `3200` and stay excluded from the 50 000 kr threshold. Both ordinary
  taxable sales and zero-rated (fritatt, kap. 6) sales such as books and
  exports post to `3000–3199` and count toward the threshold under mval § 2-1.

## Steps

1. While the business is not yet VAT-registered, check the «Mål: Bli
   mva-registrert» progress bar on the overview (`https://myntos.no/`), or open
   «Mva-registrering» directly (`https://myntos.no/mva-registrering/`). Once
   the company is VAT-registered, the overview card hides automatically and the
   wizard stays available at `https://myntos.no/mva-registrering/`.
2. Review rolling 12-month taxable turnover, open draft projections, and (once
   crossed) the crossing date and invoice:
   - Check **«Ikke-medregnet omsetning (siste 12 mnd.)»** if any posted or
     imported revenue was left out of the 50 000 kr bar. It breaks down
     excluded amounts by account, VAT code, and journal (for example imported
     sales on `3200`–`3999` or SAF-T code `6`) with voucher links and guidance
     on reclassifying taxable sales to `3100` if needed.
   - If the business moved to Myntos mid-year with **opening balances only**
     (so prior-system sales vouchers are not in Myntos), open
     **«Ekstern omsetning før oppstart»** and record the self-attested
     prior-system taxable turnover amount, the date it applies as of, and an
     optional note.
     It is added to the rolling 12-month threshold total while the date sits
     inside the 12-month window and is used solely for threshold tracking
     (never for MVA-melding or Skattemelding).
   - Permanently VAT-exempt companies can press «Skjul mål» to hide the card
     from the overview; charitable organisations can enable the 140 000 kr
     threshold.
3. Submit the registration application via «Registrer hos Skatteetaten». Once
   approved, press «Hent fra Enhetsregisteret» or fill in «Registrert fra» and
   press «Aktiver mva-registrering».
4. Under «Etterfakturering av mva», pick each 0 % invoice issued on or after
   crossing the threshold, choose the VAT rate, press «Forhåndsvis
   etterfakturering» to verify the credit note, new VAT invoice, per-line VAT
   codes (adjust individual lines to `0 % fritatt (kode 5)`, `0 % utførsel
   (kode 52)`, or `Unntatt mva (kode 6)` on mixed invoices), and any automatic
   payment transfer, then press «Utsted kreditnota og ny faktura med mva». This
   is irreversible.
5. Under «Tilbakegående avgiftsoppgjør (§ 8-6)», tick eligible pre-registration
   purchases from the last three years (verifying VAT amounts from the original
   receipts), optionally add manual lines, check the booking date, and press
   «Før tilbakegående avgiftsoppgjør». Copy the suggested note («Kopier
   merknad») when submitting the first VAT return on «Mva-melding».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Selskapet er ikke registrert i Merverdiavgiftsregisteret på …» | They tried to run etterfakturering or tilbakegående avgiftsoppgjør before activating VAT registration | Complete step 3 first («Aktiver mva-registrering») with the date from Skatteetaten |
| «Dette bilaget er allerede med i et tilbakegående avgiftsoppgjør» | The same pre-registration voucher was already claimed | Reverse the existing claim under «Bokførte tilbakegående oppgjør» if it needs to be corrected |
| «Fakturaen er allerede etterfakturert» | A replacement VAT invoice was already created for that 0 % invoice | Find the replacement invoice under «Faktura» |

## Good to know

- Issuing etterfakturering atomically creates a full credit note for the 0 %
  invoice, issues a compliant replacement invoice with VAT and EHF XML, and
  transfers any existing customer payment so only the VAT difference stays
  unpaid.
- A booked tilbakegående avgiftsoppgjør cannot be edited, only reversed with
  «Reverser», which frees the linked purchase vouchers again.
- If pre-registration turnover in the first VAT termin must be reported on VAT
  code 6, or if etterfakturert VAT must be shifted between termins, use
  «MVA-justeringer» (`https://myntos.no/mva-justeringer/`).
- **Imported turnover from another program:** Skatteetaten counts all taxable
  turnover over 12 months across both your previous program and Myntos. The
  MVA registration application itself must always be submitted at Skatteetaten
  (neither Myntos nor AI chat can submit it for you). Imported vouchers
  (journal `IMPORT`) booked on accounts `3000-3199` without VAT code `6` count
  automatically toward the 50 000 kr bar on «Mva-registrering». If your
  previous program (for example Fiken, Conta, Visma, or Tripletex) booked
  pre-registration sales to `3200`/`3220` or with SAF-T code `6`, they land in
  excluded income; if those sales are actually taxable under mval § 2-1, you
  can reclassify them to `3100` without code `6` via a manual voucher so the
  progress bar reflects them. Never mark earlier periods as «Sendt fra et annet
  program» on «Mva-melding» before the company was VAT-registered (no VAT
  returns existed before registration). Automated «Etterfakturering av mva»
  covers 0 % invoices issued inside Myntos; imported 0 % invoices from an
  earlier program are handled by issuing a VAT invoice or credit/reissue after
  activating VAT registration.

## Related

- [Move VAT between termins and report pre-registration turnover on code 6](https://myntos.no/llms/help/vat/move-vat-between-termins-and-report-code-6.md)
- [Set VAT registration start and end dates](https://myntos.no/llms/help/vat/set-vat-registration-start-and-end-dates.md)
- [Send the MVA-melding](https://myntos.no/llms/help/vat/send-the-vat-return.md)
- An agent with a key can do this through the API:
  [myntos-mva-registrering](https://myntos.no/llms/skills/myntos-mva-registrering.md)
