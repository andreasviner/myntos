---
title: Use Kontohjelp, the accounting glossary and contextual page help
description: How a person looks up which NS 4102 account and VAT code to use («Hvilken konto?»), reads the plain-language Regnskapsordbok, searches all help articles on /kontohjelp/, and opens the in-app «? Hjelp» contextual help drawer on any working page in Myntos. Use when someone asks where to find Kontohjelp, the accounting glossary, or help for the page they are on.
pages: /kontohjelp/ /
skill: myntos-kontohjelp
---

# Use Kontohjelp, the accounting glossary and contextual page help

Kontohjelp answers everyday Norwegian bookkeeping questions in plain bokmål
(which NS 4102 account to use, which SAF-T VAT code applies, whether a cost is
tax-deductible, and what differs between AS and ENK). It is available in two
places: as a full public reference page at `/kontohjelp/` (also without signing
in), and as a slide-over side drawer right inside every signed-in page so you
can look up an account without leaving the form you are filling in.

## They might ask

- «Hvor finner jeg Kontohjelp i Myntos?»
- «Hvilken konto fører jeg overtidsmat eller programvare fra utlandet på?»
- «Hvor er regnskapsordboken i Myntos?»
- «Hvordan åpner jeg hjelp for siden jeg står på?»
- "Where can I look up Norwegian NS 4102 accounts and VAT rules in Myntos?"

## Before they start

- Anyone can open `https://myntos.no/kontohjelp/` without signing in.
- Signing in unlocks two extras: the «? Hjelp» contextual drawer in the top
  bar on every page, and company-aware results tailored to the active company's
  live kontoplan, AS/ENK form and VAT registration status. Every role
  (including «Leser» and «Revisor») has access.

## Steps

### Open the contextual help drawer on any working page

1. While signed in on any working page (for example «Betaling», «Faktura» or
   «Leverandørfakturaer»), click «? Hjelp» in the top bar next to the company
   menu, or press the `?` key on your keyboard while not typing in a text
   field.
2. To look up an account, rule, glossary term or help article while staying on
   the page, type in the search field at the top of the drawer (for example
   «overtidsmat», «programvare utland» or «7770»). Click an account number badge
   to copy it to your clipboard, or click a matching help article button to read
   it inline.
3. Below the mascot under «Spør meg om hva som helst», type a question in the
   text field and press «Spør» (or `Enter`) to ask Myntos KI directly about your
   company's books or the page you are on (choosing «KI-nivå» when available).
   Click «Full KI-chat →» to continue on «KI», or «Tøm» to clear the reply. When
   KI is switched off or your role cannot start a KI chat, submitting searches
   Kontohjelp and help articles instead.
4. At the bottom of the drawer under «Hjelpeartikler», click any help article
   button for the current page (or «Vis alle» to see the rest) to read the
   step-by-step instructions right inside the drawer, then click
   «← Tilbake til sidehjelp» to go back.
5. Click «Kontohjelp og ordbok →» in the drawer footer to open the
   full page, click «Gi tilbakemelding» to report a bug or wish without leaving
   the page, or press `Escape` / click «Lukk» to return to your work.

### Use the full Kontohjelp and Regnskapsordbok page

1. Open `https://myntos.no/kontohjelp/` (also linked as «Kontohjelp og ordbok»
   in the company menu at the top right, in the «Kom i gang» menu when signed
   out, and under «Kom i gang» in the footer).
2. In the «Spør meg om hva som helst» box at the top:
   - Type any accounting question, cost, term or 4-digit account number. While
     you type, matching accounts and help articles appear right underneath.
   - When signed in with KI switched on, pick a «KI-nivå» («Lite», «Medium»
     or «Smart») — or attach/paste a screenshot with «Legg ved bilde» — and
     press «Spør» (or `Enter`) to stream a live answer grounded in the active
     company's books. Click «Åpne full KI-chat →» to continue on «KI», or
     «Tøm svar» to clear the reply.
   - Click one of the quick topic buttons right below the box (such as
     «Programvare utland», «Overtidsmat» or «Hjemmekontor») for instant
     account and article suggestions.
3. Click any of the four section buttons below the prompt to browse without
   clutter:
   - «Hvilken konto?»: practical booking scenarios with recommended account,
     alternatives, MVA rule, tax deductibility badge, legal reference and a
     direct link to book in Myntos.
   - «Kontoplan (NS 4102)»: searchable list of accounts filterable by class
     (1 to 8). When signed in with «Tilpass til selskapet» ticked, this shows
     your company's actual accounts including any custom accounts you added.
   - «Regnskapsordbok»: plain-language explanations of Norwegian accounting
     terms with concrete examples.
   - «Hjelpeartikler»: jumps to the categorized help-article links at the
     bottom of the page, with a topic selector («Alle temaer») and a
     «Filtrer artikler …» filter; click any article link to read it inline.
4. Click any 4-digit account badge to copy the account number, or follow the
   link on a card (such as «Før under Betaling →» or «Registrer under Anlegg →»)
   to go straight to the right page in Myntos.

## Good to know

- When you are signed in and «Tilpass til selskapet» is switched on, scenarios
  automatically match your company's organisation form (AS or ENK), warn you if
  the company is not VAT-registered, and show whether the recommended account
  is already active in your kontoplan («Aktiv i din kontoplan») or links to
  «Legg til på Kontoplan →».
- Pressing `?` while typing inside an input field or text area types a normal
  question mark and does not open the drawer.
- Kontohjelp gives practical guidance grounded in NS 4102, skatteloven and
  merverdiavgiftsloven, but does not replace advice from a state-authorised
  accountant or auditor in complex cases.

## Related

- [Understand the chart of accounts](https://myntos.no/llms/help/chart-of-accounts/understand-the-chart-of-accounts.md)
- [Choose what a payment was for](https://myntos.no/llms/help/payments/choose-what-a-payment-was-for.md)
- [Find the pages that are not in the menu](https://myntos.no/llms/help/overview/find-the-pages-not-in-the-menu.md)
- An agent with a key (or without one for public lookup) can call the same API:
  [myntos-kontohjelp](https://myntos.no/llms/skills/myntos-kontohjelp.md)
