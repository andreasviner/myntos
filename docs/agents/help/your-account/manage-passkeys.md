---
title: Manage passkeys (WebAuthn / Face ID / Touch ID)
description: How a person registers a hardware-backed or synced WebAuthn passkey (Face ID, Touch ID, Windows Hello, password manager, or security key) under Passnøkler on /konto/, removes an old passkey, and satisfies a company's mandatory 2FA policy. Use when someone asks how to add or remove a passkey in Myntos.
pages: /konto/
---

# Manage passkeys (WebAuthn / Face ID / Touch ID)

«Passnøkler (WebAuthn / Face ID / Touch ID)» on «Din konto» (`/konto/#passnokler`)
lets you register phishing-resistant FIDO2 passkeys using Face ID, Touch ID,
Windows Hello, a passkey-capable password manager, or a physical security key
(such as YubiKey).

## They might ask

- «Hvordan legger jeg til en passnøkkel (Face ID / Touch ID / YubiKey) i Myntos?»
- «Hvordan fjerner jeg en gammel eller mistet passnøkkel?»
- «Teller en passnøkkel som tofaktorautentisering (2FA) når selskapet krever 2FA?»
- "How do I register or remove a WebAuthn passkey on my Myntos account?"

## Before they start

- Open «Din konto» from the top-right user menu (or go to
  `https://myntos.no/konto/#passnokler`).
- Use a modern browser that supports WebAuthn (`PublicKeyCredential`).
- Accounts that sign in exclusively with Norwegian BankID cannot add passkeys
  (BankID merchant terms forbid linking alternative sign-in methods to a BankID
  account).

## Steps: Register a new passkey

1. Open `https://myntos.no/konto/#passnokler` and find the card «Passnøkler
   (WebAuthn / Face ID / Touch ID)».
2. Enter a recognizable label under «Navn på passnøkkel» (for example «MacBook
   Pro Touch ID» or «iPhone Face ID»). If the account has a password, confirm
   it in «Bekreft passordet ditt» (passwordless Google, Microsoft, or Apple
   accounts instead need a recent sign-in within the last 10 minutes), and enter
   a code in «Engangskode (2FA)» if two-factor authentication is active.
3. Press «Registrer ny passnøkkel».
4. Confirm with Face ID, Touch ID, Windows Hello, your password manager, or your
   hardware security key when the browser prompts you.
5. Myntos verifies the cryptographic WebAuthn attestation (ES256 or RS256) and
   confirms «Passnøkkelen «<navn>» er registrert og klar til bruk.».

## Steps: Remove a passkey

1. Under «Passnøkler (WebAuthn / Face ID / Touch ID)», find the passkey you want
   to revoke.
2. Press «Fjern» beside that passkey. Myntos immediately invalidates it and
   confirms «Passnøkkelen «<navn>» er fjernet.».
3. If the device was lost or stolen, also open the «Enheter og økter» tab on
   `/konto/#enheter` under «Innloggingene dine» and press «Logg ut alle andre
   enheter».

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| «Kontoen logger inn med BankID og kan ikke legge til passnøkler.» | The account is a BankID-only account | Keep signing in with BankID, or switch to e-mail sign-in first if you want passkeys |
| «Nettleseren din støtter ikke WebAuthn-passnøkler (PublicKeyCredential).» | Older browser or restricted WebView | Open `/konto/` in an updated Safari, Chrome, Edge, or Firefox browser |
| «Registrering av passnøkkel ble avbrutt eller feilet.» | The OS prompt was cancelled or timed out | Press «Registrer ny passnøkkel» again and complete the biometric/key prompt |

## Good to know

- **Counts as 2FA:** Having at least one active passkey satisfies a company's
  mandatory 2FA policy («Pålagt tofaktorautentisering (2FA-policy)» on `/byraa/`).
- **Zero-trust storage:** Only the public key (PEM) and signature counter are
  stored in Myntos; your private key never leaves your device or passkey vault.
- **Account deletion:** Deleting your Myntos account automatically deletes all
  registered passkeys.

## Related

- [Turn on two-factor authentication](https://myntos.no/llms/help/your-account/turn-on-two-factor-authentication.md)
- [Manage mobile devices with Face ID or biometric login](https://myntos.no/llms/help/your-account/manage-mobile-biometric-devices.md)
- [Sign out other devices](https://myntos.no/llms/help/your-account/sign-out-other-devices.md)
