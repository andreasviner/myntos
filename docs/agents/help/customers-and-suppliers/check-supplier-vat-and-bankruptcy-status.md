---
title: Check supplier and customer VAT registration and bankruptcy status in Brreg
description: How a person runs Registerkontroll (Brreg / MVA) for all parties or Sjekk Brreg on a single customer or supplier on /parter/ to catch bankruptcy (konkurs), deletion, forced dissolution, or missing MVA registration before paying or claiming VAT. Use when someone asks how to check Brreg or MVA status of a supplier in Myntos.
pages: /parter/
skill: myntos-parter
---

# Check supplier and customer VAT registration and bankruptcy status in Brreg

Before you deduct input VAT from a supplier invoice or extend credit to a
customer, you need to know whether the Norwegian organisation is actually active
and registered in Merverdiavgiftsregisteret. On «Hvem du handler med»
(`/parter/`), «Registerkontroll (Brreg / MVA)» checks every party's
organisasjonsnummer directly against Brønnøysundregistrene.

## They might ask

- «Hvordan sjekker jeg om en leverandør er registrert i mva-registeret?»
- «Hvordan kjører jeg registerkontroll mot Brønnøysundregistrene på /parter/?»
- «Hvordan oppdager jeg om en kunde eller leverandør er konkurs eller slettet?»
- «Hva betyr Ikke i mva-registeret i tabellen under Registrerte parter?»
- "How do I verify supplier VAT and bankruptcy status in Myntos?"

## Before they start

- Anyone with access to the company — including «Leser» and «Revisor» — can run
  «Registerkontroll (Brreg / MVA)» on `/parter/`.
- A party must have a valid 9-digit Norwegian organisasjonsnummer (`Orgnr`) to
  be checked against Brønnøysundregistrene.

## Steps

### Check a supplier while adding them

1. Open `https://myntos.no/parter/` under «Legg til».
2. Enter the 9-digit organisasjonsnummer and press «Sjekk i Brreg». Myntos
   fetches the company's official name, address, and whether it is registered in
   Merverdiavgiftsregisteret, automatically updating «Leverandøren fakturerer
   med mva (sjekk mva-registeret)».
3. Press «Lagre».

### Run a register check across all registered parties

1. Under «Registrerte parter» on `https://myntos.no/parter/`, click
   «Registerkontroll (Brreg / MVA)».
2. Wait while Myntos checks every party with a 9-digit org.nr. against
   Brønnøysundregistrene. A status line summarizes how many parties were checked
   and how many warnings were found.
3. Read the «Registerkontroll» column for each row to spot:
   - Bankruptcy (`konkurs`), forced dissolution (`tvangsoppløsning`), or deleted
     company (`slettet`).
   - «Ikke i mva-registeret» on a supplier that billed you with VAT.
4. To re-check a single party later, press «Sjekk Brreg» on that row.

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Ikke i mva-registeret» on a supplier whose invoice shows 25 % MVA | The supplier is not registered in Merverdiavgiftsregisteret (or was deregistered) | Do **not** deduct input VAT until the supplier proves valid MVA registration or sends a corrected invoice without VAT |
| Warning that a customer is in bankruptcy (`konkurs`) | Brønnøysundregistrene shows insolvency proceedings | Stop extending new credit, document your claim to the estate (`bostyrer`), and check whether unpaid VAT can be reclaimed as bad debt (`tap på krav`) |
| «Skriv inn et 9-sifret organisasjonsnummer først.» | The org.nr. field is empty or has fewer/more than 9 digits | Enter all 9 digits without letters (spaces are ignored), then press «Sjekk i Brreg» |

## Good to know

- Under Norwegian VAT rules, deducting input VAT from an invoice issued by an
  unregistered supplier can be disallowed in an audit — running
  «Registerkontroll (Brreg / MVA)» before paying new suppliers protects you.
- Foreign suppliers do not have a Norwegian 9-digit org.nr. and are skipped by
  Brreg checks.

## Related

- [Add a supplier](https://myntos.no/llms/help/customers-and-suppliers/add-a-supplier.md)
- [See your customers and suppliers](https://myntos.no/llms/help/customers-and-suppliers/see-your-customers-and-suppliers.md)
- [Claim back VAT on a customer who never paid](https://myntos.no/llms/help/vat/claim-back-vat-on-a-customer-who-never-paid.md)
- An agent with a key can look up and update parties through the API:
  [myntos-parter](https://myntos.no/llms/skills/myntos-parter.md)
