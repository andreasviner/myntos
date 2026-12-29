---
title: Use and regenerate two-factor authentication (2FA) recovery codes
description: How a person saves, copies, or downloads 2FA recovery codes (myntos-gjenopprettingskoder.txt), checks how many unused codes remain, and generates fresh recovery codes on /konto/ when setting up or replacing an authenticator app. Use when someone asks about 2FA recovery codes or losing their authenticator phone.
pages: /konto/ /logg-inn/
---

# Use and regenerate two-factor authentication (2FA) recovery codes

When you enable «Tofaktorautentisering (2FA)» on «Din konto» (`/konto/`),
Myntos gives you a set of one-time recovery codes (`gjenopprettingskoder`) so
you can still sign in if you lose your phone or switch to a new authenticator
app. Each recovery code works once and is shown only when generated.

## They might ask

- «Hvordan laster jeg ned eller lager nye gjenopprettingskoder for 2FA?»
- «Hva gjør jeg hvis jeg har mistet mobilen med autentiseringsappen?»
- «Hvor mange ubrukte gjenopprettingskoder har jeg igjen?»
- «Slutter gamle gjenopprettingskoder å virke hvis jeg lager nye?»
- "How do I use or regenerate 2FA recovery codes in Myntos?"

## Before they start

- Open «Din konto» (`https://myntos.no/konto/`) and scroll to
  «Tofaktorautentisering (2FA)».
- Regenerating codes requires your current Myntos password and a valid 6-digit
  app code or unused recovery code.
- Store your recovery codes somewhere safe outside your phone (for example a
  password manager or printed copy in a locked drawer).

## Steps

### Save your recovery codes when turning on 2FA

1. After confirming «Engangskode fra appen» and pressing «Bekreft og slå på»,
   Myntos displays your recovery codes once.
2. Press «Kopier kodene» to copy them to your clipboard, or press «Last ned som
   tekstfil» to download `myntos-gjenopprettingskoder.txt`.
3. Once safely stored, press «Jeg har lagret kodene» to clear them from the
   screen.

### Generate new recovery codes (if running low or misplaced)

1. On `https://myntos.no/konto/`, look at the «Tofaktorautentisering (2FA)»
   section. It shows how many unused codes (`ubrukte gjenopprettingskoder`) you
   have left.
2. Press «Lag nye gjenopprettingskoder».
3. Enter «Passordet ditt» and a valid code in «Engangskode fra appen eller
   gjenopprettingskode», then press «Lag nye koder».
4. Myntos generates a fresh set, signs out all other sessions, and immediately
   invalidates all previous codes («Nye gjenopprettingskoder er laget. De gamle
   virker ikke lenger.»).
5. Press «Kopier kodene» or «Last ned som tekstfil», then press «Jeg har lagret
   kodene».

### Sign in with a recovery code

1. On `https://myntos.no/logg-inn/`, enter your email and password as normal.
2. When prompted for your 2FA code, enter one unused recovery code instead of
   the 6-digit app code.
3. Once signed in, go to `/konto/` to set up your new authenticator app (or
   generate a fresh batch of recovery codes if few remain).

## If something stops them

| What they see | Why | What to do |
| --- | --- | --- |
| Old recovery code is rejected during login | That code was already used once, or you generated a new set with «Lag nye gjenopprettingskoder» | Try a different unused code from your latest saved file |
| Lost both authenticator app and all recovery codes | Without either factor, 2FA cannot be bypassed from the password login form (and BankID cannot be linked alongside password/2FA) | If you previously registered a passkey, you can still sign in with it; otherwise contact `kontakt@myntos.no` to verify your identity and reset 2FA (disabling or rotating 2FA on `/konto/` requires an app or recovery code) |

## Good to know

- Recovery codes cannot be viewed again after you press «Jeg har lagret kodene»
  or reload the page. If you forgot to save them, simply press «Lag nye
  gjenopprettingskoder» to create a fresh set.
- You can turn off 2FA temporarily via «Slå av tofaktorautentisering» when
  migrating to a new phone, then immediately run «Sett opp
  tofaktorautentisering» again.

## Related

- [Turn on two-factor authentication](https://myntos.no/llms/help/your-account/turn-on-two-factor-authentication.md)
- [Manage mobile devices with Face ID or biometric login](https://myntos.no/llms/help/your-account/manage-mobile-biometric-devices.md)
- [Sign out other devices](https://myntos.no/llms/help/your-account/sign-out-other-devices.md)
