import type { TranslationBundle } from '../../types';
import core from './company_admin_core';
import drift from './company_admin_drift';
import kontohjelp from './company_admin_kontohjelp';

const bundle: TranslationBundle = {
  exact: {
    ...core.exact,
    ...drift.exact,
    ...kontohjelp.exact,
    'Become VAT-registered (50 000 kr threshold, etterfakturering, and § 8-6)':
      'Become VAT-registered (50 000 kr threshold, etterfakturering, and § 8-6)',
    'What a receipt or invoice (bilag) must legally show':
      'What a receipt or invoice (bilag) must legally show',
    'Understand VOEC tax and import VAT for Norwegian businesses':
      'Understand VOEC tax and import VAT for Norwegian businesses',
    'Sett opp for et selskap med organisasjonsnummer, som privatperson uten firma, eller opprett et testforetak for å prøve Myntos først.':
      'Set up books for a company with an organisation number, as a private individual without a business, or create a test company to try Myntos first.',
    'Testforetak for øving og testing': 'Test company for practice and testing',
    'Et øvingsregnskap med full NS 4102-kontoplan, mva-koder og en syntetisk testkonto (1234.56.78903). Du kan øve på bilag, faktura og rapporter uten å påvirke ekte regnskap.':
      'A practice set of books with the full NS 4102 chart of accounts, VAT codes, and a synthetic bank account (1234.56.78903). You can practice bookkeeping, invoicing, and reports without affecting real accounts.',
    'Fakturaer i et testforetak får ikke lovpålagt fakturanummer og merkes som testfaktura. Innsending til Altinn, Skatteetaten, EHF, bank og e-post er deaktivert, og du kan slette testforetaket med en gang uten fem års oppbevaringsplikt.':
      'Invoices in a test company do not receive statutory invoice numbers and are marked as test invoices. Submissions to Altinn, Skatteetaten, EHF, bank, and email are disabled, and you can delete the test company immediately without the five-year retention lock.',
    Eksempelnavn: 'Example name',
    'Nordlys Test AS': 'Nordlys Test AS',
    'Nytt forslag': 'New suggestion',
    'Et automatisk eksempelnavn. Du kan beholde det, trykke «Nytt forslag» eller skrive ditt eget.':
      'An automatically generated example name. You can keep it, press "New suggestion", or type your own.',
    'AS (aksjeselskap)': 'AS (limited company)',
    'ENK (enkeltpersonforetak)': 'ENK (sole proprietorship)',
    'Velg om du vil øve på et aksjeselskap eller et enkeltpersonforetak.':
      'Choose whether you want to practice with a limited company (AS) or a sole proprietorship (ENK).',
    'Første regnskapsår': 'First financial year',
    'Mva-registrert (anbefales for å teste mva og faktura)':
      'VAT-registered (recommended for testing VAT and invoices)',
    'Du kan ha opptil 3 testforetak samtidig på kontoen.':
      'You can have up to 3 test companies on your account at the same time.',
    'Fyll inn eksempeltall (kunder, bilag og fakturautkast)':
      'Pre-fill sample data (customers, vouchers, and invoice drafts)',
    'Gir deg et ferdig utfylt øvingsregnskap å klikke rundt i. Fjern haken hvis du vil starte helt tomt.':
      'Gives you a ready-made practice ledger to click around in. Uncheck if you want to start completely blank.',
    'Dette er et testforetak. Alle testbilag, testfakturaer og opplastede vedlegg slettes med en gang uten fem års oppbevaringsplikt, og kan ikke hentes tilbake.':
      'This is a test company. All test vouchers, test invoices, and uploaded attachments are deleted immediately with no five-year retention lock, and cannot be recovered.',
    'er slettet. Alle testdata er fjernet med en gang.':
      'has been deleted. All test data has been removed immediately.',
    'Review and book synced webshop and POS settlements':
      'Review and book synced webshop and POS settlements',
    'Connect a webshop, payment provider, or POS system':
      'Connect a webshop, payment provider, or POS system',
    'Grunnleggende tilkoblinger': 'Core connections',
    'Aksjonærregisteroppgaven (RF-1086), årsregnskap, NAV og Skatteetaten direkte fra Myntos.':
      'Shareholder register return (RF-1086), annual accounts, NAV, and the Norwegian Tax Administration directly from Myntos.',
    'E-faktura (Peppol / EHF)': 'E-invoicing (Peppol / EHF)',
    'Send og motta elektroniske bedriftsfakturaer (EHF 3.0) direkte gjennom Peppol.':
      'Send and receive electronic business invoices (EHF 3.0) directly via Peppol.',
    'Sanntidssaldo, automatisk kontoutskriftssynk og direkte BankID-betalinger fra Myntos.':
      'Real-time balance, automatic bank statement sync, and direct BankID payments from Myntos.',
    'Delt selskapse-postboks (Microsoft 365 / IMAP) med ren lesetilgang for Myntos KI.':
      'Shared company mailbox (Microsoft 365 / IMAP) with read-only access for Myntos AI.',
    'Bare eiere og administratorer kan koble til eller endre tredjepartstilkoblinger for selskapet.':
      'Only owners and administrators can connect or edit third-party connections for this company.',
    'Aktive tilkoblinger': 'Active connections',
    'Åpne synkroniserte oppgjør →': 'Open synced settlements →',
    'Tilgjengelige tilkoblinger': 'Available connections',
    'Filtrer etter kategori': 'Filter by category',
    Nettbutikk: 'Webshop',
    Kassasystem: 'POS',
    Webhook: 'Webhook',
    'Filtrer leverandører …': 'Filter providers …',
    'Filtrer tredjepartstilkoblinger': 'Filter third-party connections',
    'Ingen tilkoblinger passer filteret.': 'No connections match the filter.',
    'Koble til': 'Connect',
    'Koble til nettbutikk, betalingsformidler eller kassasystem gratis (0 kr). Oppgjør og dagssalg oversettes automatisk til balanserte bilag med riktig mva og gebyrsplitt i':
      'Connect a webshop, payment provider, or POS system for free (NOK 0). Settlements and daily sales are automatically translated into balanced vouchers with the right VAT and fee splits in',
    'Koble til direkte med ett klikk via OAuth 2.0 (eller bruk API-nøkkel under).':
      'Connect directly in one click via OAuth 2.0 (or use an API key below).',
    'Koble til med OAuth →': 'Connect with OAuth →',
    'Lagre signeringshemmeligheten nå.': 'Save the signing secret now.',
    'Den vises bare denne ene gangen, og brukes til å signere innkommende hendelser med':
      'It is only shown this once, and is used to sign incoming events with',
    'Webhook-URL': 'Webhook URL',
    'Kopier URL': 'Copy URL',
    Signeringshemmelighet: 'Signing secret',
    'Eksempel på JSON-format for kassasystem og nettbutikk':
      'Sample JSON format for POS and webshop',
    'Slik finner du nøklene og setter opp tilkoblingen':
      'How to find the keys and set up this connection',
    'Navn på tilkoblingen': 'Connection name',
    'F.eks. Nettbutikk eller Kasse 1': 'E.g. Webshop or Register 1',
    'Webhook-mottak': 'Webhook reception',
    'Egen webhook-hemmelighet fra leverandøren (valgfritt)':
      'Custom webhook secret from the provider (optional)',
    'La stå tomt for at Myntos genererer en hemmelighet':
      'Leave blank to let Myntos generate a secret',
    'Hvis leverandøren gir deg en egen signeringshemmelighet for webhook, kan du lime den inn her, eller la Myntos lage en ny.':
      'If the provider gives you a custom webhook signing secret, you can paste it here, or let Myntos generate a new one.',
    Bokføringsinnstillinger: 'Bookkeeping settings',
    'Standard mva-kode når leverandøren ikke sender mva-fordeling':
      'Default VAT code when the provider does not send a VAT breakdown',
    'Bruk satser fra leverandøren (bekreft ved tvil)':
      'Use rates from provider (confirm if ambiguous)',
    '3 – Utgående mva høy sats (25 %)': '3 – Output VAT high rate (25 %)',
    '31 – Utgående mva middels sats (15 %)': '31 – Output VAT medium rate (15 %)',
    '33 – Utgående mva lav sats (12 %)': '33 – Output VAT low rate (12 %)',
    '5 – Fritatt for mva (0 %)': '5 – Exempt from VAT (0 %)',
    '6 – Utenfor merverdiavgiftsloven (0 %)': '6 – Outside the VAT Act (0 %)',
    '52 – Utførsel / eksport (0 %)': '52 – Export (0 %)',
    '0 – Ikke mva-pliktig selskap': '0 – Non-VAT-registered company',
    'Motkonto for oppgjør': 'Settlement contra account',
    '1580 Oppgjørskonto (anbefalt ved bankavstemming)':
      '1580 Settlement clearing account (recommended with bank reconciliation)',
    '1920 Bankinnskudd direkte': '1920 Bank account directly',
    'Automatisk henting': 'Automatic sync',
    'Hver 6. time (anbefalt)': 'Every 6 hours (recommended)',
    'Hver time': 'Every hour',
    Daglig: 'Daily',
    'Kun manuelt / webhook': 'Manual / webhook only',
    'Bokfør automatisk når alt stemmer (kjent mva, NOK, balanse og åpen periode). Oppgjør med usikker mva eller avvik stopper alltid i Oppgjør for godkjenning.':
      'Post automatically when everything matches (known VAT, NOK, balanced, open period). Settlements with uncertain VAT or discrepancies always stop in Settlements for approval.',
    'Test tilkoblingen mot leverandøren ved lagring':
      'Test the connection against the provider on save',
    'Fjerner du tilkoblingen, slettes lagrede nøkler og synkroniseringen stopper. Allerede bokførte bilag i regnskapet beholdes uendret.':
      'Removing the connection deletes stored credentials and stops syncing. Already booked vouchers in the ledger remain unchanged.',
    'Bekreft fjerning': 'Confirm removal',
    'Lagre tilkobling': 'Save connection',
  },
  patterns: [...(core.patterns ?? []), ...(kontohjelp.patterns ?? [])],
};

export default bundle;
