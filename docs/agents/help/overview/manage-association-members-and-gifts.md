---
title: Manage association members, gifts and momskompensasjon
description: How a Norwegian association or nonprofit maintains its member register, generates exempt annual dues (kontingent) draft invoices, records donor gifts with Gaveinnberetning CSV/XML export, and calculates simplified-model momskompensasjon on /forening/ in Myntos.
pages: /forening/
skill: myntos-forening
---

# Manage association members, gifts and momskompensasjon

The «Lag og forening» page (`https://myntos.no/forening/`) gives Norwegian
associations, sports clubs, and nonprofits a member register, one-click
kontingent draft invoicing, a donor gift register with annual Gaveinnberetning,
and a simplified-model momskompensasjon calculator.

## They might ask

- «Hvordan fakturerer jeg medlemskontingent i Myntos?»
- «Hvordan lager jeg gaveinnberetning til Skatteetaten?»
- «Hvor beregner foreningen momskompensasjon etter forenklet modell?»

## Before they start

- Reading the member register, Gaveinnberetning exports, and momskompensasjon
  works for any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier»).
- Adding members, creating kontingent draft invoices, and registering gifts
  require «Medlem» or higher (`ledger:write`).

## Steps

1. Open «Lag og forening» (`https://myntos.no/forening/`) and pick «År» in the
   top right.
2. Under «Medlemsregister og kontingent»:
   - Press «Nytt medlem», fill in «Fullt navn», «Medlemskategori», and
     «Årskontingent (NOK)», and press «Lagre medlem».
   - Press «Opprett kontingentfakturaer» to generate draft invoices (VAT code 0)
     for every active member with dues above 0 kr. Open «Faktura» (`/faktura/`)
     to review and issue the drafts.
3. Under «Gaveregister og gaveinnberetning (skatteloven § 6-50)»:
   - Press «Registrer gave», fill in «Givers navn», «Org.nr. eller
     fødselsnummer (maskeres automatisk)», «Gavedato», and «Beløp (NOK)», and
     press «Lagre gave».
   - Review «Årlig oppsummering per giver (gaveinnberetning)» (applying the
     500 kr minimum and 25 000 kr maximum deduction per donor) and press
     «Last ned CSV» or «Last ned XML».
4. Under «Momskompensasjon – forenklet modell», enter any «Fradragsposter» and
   press «Beregn momskompensasjon» to compute 8 % up to 7 000 000 kr and 6 %
   above 7 000 000 kr (100 000 kr minimum threshold).

## Good to know

- Any 11-digit national ID entered for a donor is masked to `DDMMYY*****`
  automatically before storage so plaintext fnr is never kept unencrypted.
- Kontingent invoices are created as drafts (`utkast`) so you can verify them
  before issuing.

## Related

- API skill: [myntos-forening](https://myntos.no/llms/skills/myntos-forening.md)
