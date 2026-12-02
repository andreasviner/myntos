---
title: Change language between Norwegian and English
description: How a person switches Myntos between Norwegian Bokmål and English using the EN/NO toggle in the header or the Språk / Language setting on Din konto (/konto/), including how the saved preference follows them across devices, emails, AI chat, BankID/ID-porten, and the Employee and Timesheets portals. Use when someone asks how to switch Myntos to English or back to Norwegian.
pages: /konto/
---

# Change language between Norwegian and English

Myntos defaults to Norwegian Bokmål (`nb`) and supports full English (`en`) across the accounting app, the Employee portal (`ansatt.myntos.no`), the Timesheets portal (`timelister.myntos.no`), API error messages, account emails, AI chat, BankID / ID-porten consent screens, and generated PDFs such as invoices, quotes, reminders, and payslips.

## They might ask

- "Can I use Myntos in English?"
- "How do I switch Myntos to English?"
- «Hvordan bytter jeg språk til engelsk?»
- «Hvordan får jeg Myntos tilbake på norsk?»

## Steps

1. **Quick toggle on any page:** press the **EN** (or **NO**) button in the top-right header next to the theme toggle. The page switches immediately without losing your place.
2. **Saved account preference:** open the menu at the top right, press «Din konto» / **Your account** (`https://myntos.no/konto/`), and scroll to the **Språk** / **Language** card.
3. Choose **Norsk (bokmål)** or **English** in the **Språk i Myntos** / **Language in Myntos** selector. Myntos saves the choice to your account immediately (`PATCH /api/v1/account/preferences`) and confirms «Språkinnstillingen er lagret.» / "Language preference saved.".

## Good to know

- **Follows your account across devices and portals.** When signed in, switching language saves `preferred_language` on your account, so new browsers, account emails (verification, password reset, invitations, key alerts), AI chat replies, BankID / ID-porten logins (`ui_locales=en`), and payslip PDFs automatically use your chosen language.
- **Cross-portal links preserve your language** (`?lang=en`) when jumping between `myntos.no`, `ansatt.myntos.no`, and `timelister.myntos.no`.
- **Statutory Norwegian terms stay exact.** Even in English, Norwegian legal terms and identifiers (such as NS 4102 account numbers, MVA, Altinn, A-melding, RF-1086, RR-0002, and SAF-T) keep their official names so filings to Skatteetaten and Brønnøysundregistrene remain unambiguous.
- **Invoice language is per document.** Sales invoices and quotes can still be issued in Norwegian or English independently of your UI language, and payment reminders automatically match the invoice's language.

## Related

- [Change your name or e-mail address](https://myntos.no/llms/help/your-account/change-your-name-or-email-address.md)
- [See where you are signed in, and sign out other devices](https://myntos.no/llms/help/your-account/sign-out-other-devices.md)
