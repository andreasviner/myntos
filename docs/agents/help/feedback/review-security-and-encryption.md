---
title: Review security and encryption
description: How a person verifies how Myntos encrypts documents, payroll national IDs, tax filings, and secrets at rest and in transit, and where data is stored in Norway and the EEA. Use when someone asks about Myntos security, encryption, or data breach protection.
pages: /sikkerhet/ /kvantesikkerhet/
---

# Review security and encryption

The **Sikkerhet og kryptering** page (`https://myntos.no/sikkerhet/`) documents every layer of application-level encryption, EEA data residency, and security boundaries in Myntos, and verifies active production encryption flags live against `api.myntos.no`. The dedicated **Kvantesikkerhet** page (`https://myntos.no/kvantesikkerhet/`) gives an honest breakdown of post-quantum key exchange (`X25519MLKEM768`), quantum-resistant `AES-256-GCM` storage, planned migrations, and what remains classical.

## They might ask

- «Er dataene mine kryptert i Myntos?»
- «Hva skjer hvis Myntos får et datainnbrudd?»
- "How does Myntos encrypt receipts, payroll data, and tax returns?"

## Steps

1. Open «Sikkerhet og kryptering» in the footer under «Ressurser», or go directly to `https://myntos.no/sikkerhet/`.
2. Check «Aktiv kryptering i produksjon» for live boolean verification of TLS transport, AES-256-GCM document and working-copy encryption, AES-256-GCM sensitive field encryption, Fernet payroll national ID encryption, ID-porten/Altinn tokens, TOTP secrets, and webhook signing keys.
3. Read «Hva som er kryptert og hvordan» for the exact algorithm and threat covered for each data type.
4. Read «Hva kryptering beskytter mot, og hvor grensen går» and «Lagring i Norge og EØS» for transparent details on breach resilience and EEA hosting locations.

## Good to know

- Receipts, attachments, logos, A-melding XML, and temporary SAF-T/migration archives are encrypted with AES-256-GCM at the application layer before leaving the API server, so leaked object storage cannot be read without the encryption keys.
- Employee national IDs (`fødselsnummer`), salary bank accounts, residential addresses, sick-leave/absence notes, and filed MVA, tax return, annual accounts, and shareholder XML payloads are encrypted at the application layer in the database.
- Security vulnerabilities should be reported privately to `kontakt@myntos.no` or via GitHub private vulnerability reporting (never as a public issue).

## Related

- [Check system status and uptime](https://myntos.no/llms/help/feedback/check-system-status.md)
- [Report a bug or ask for something](https://myntos.no/llms/help/feedback/report-a-bug-or-ask-for-something.md)
