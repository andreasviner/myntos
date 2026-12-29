---
title: Subscribe to deadlines in your calendar (.ics)
description: How an owner or administrator in Myntos activates, copies, rotates, or disables the company's revocable iCal (.ics) deadline subscription feed on «Frister» (/frister/) for Apple Calendar, Google Calendar, or Outlook. Use when someone asks how to get MVA, skattemelding, or årsregnskap deadlines into their calendar app.
pages: /frister/
skill: myntos-frister
---

# Subscribe to deadlines in your calendar (.ics)

Myntos can generate a private, revocable `.ics` calendar subscription link for
each company so statutory deadlines (MVA-melding, skattemelding, årsregnskap,
aksjonærregisteroppgave, and forskuddsskatt) appear automatically in Apple
Kalender, Google Kalender, or Outlook with reminders 7 days and 1 day before
each deadline.

## They might ask

- «Hvordan får jeg mva-fristene inn i kalenderen min?»
- «Har Myntos en iCal- eller .ics-lenke for frister?»
- «Hvordan deaktiverer eller bytter jeg kalenderlenken?»
- "How do I subscribe to Myntos deadlines in Google Calendar or Apple Calendar?"

## Before they start

- Any role with access to the books («Leser», «Revisor», «Medlem»,
  «Regnskapsfører», «Administrator» or «Eier») can see whether the calendar link
  is active.
- Only an «Eier» or «Administrator» can activate, rotate, or disable the link.
- The feed contains only statutory deadline dates, recipient names, and the
  company name and org.nr. It never contains accounting amounts, bank balances,
  or voucher data.

## Steps

### Activate and subscribe

1. Open «Frister» (`https://myntos.no/frister/`, reached via «Oversikt» →
   «Alle frister →»).
2. Scroll to the card «Abonner i kalender (.ics)».
3. Click «Aktiver kalenderlenke».
4. Click «Kopier lenke» next to «Din unike kalenderlenke (vises bare denne
   gangen)».
5. Add the link as a subscribed calendar ("From URL" / "Nytt
   kalenderabonnement") in Apple Kalender, Google Kalender, or Outlook.

### Rotate or disable the link

- If the link was shared by mistake, click «Lag ny lenke (roter)» to issue a
  new link. Every copy of the old link stops working immediately.
- To turn off the feed completely, click «Deaktiver kalenderlenke».

## Good to know

- Myntos stores only a cryptographic hash of the link, so the full URL is shown
  once when you activate or rotate it. If you need the link on another device
  later, rotate it to get a fresh URL.
- Deadlines in the feed already move off weekends and official Norwegian public
  holidays (fixed and movable holidays) to the next Norwegian business day.

## Related

- [See your deadlines](https://myntos.no/llms/help/overview/see-your-deadlines.md)
- An agent with a key can check whether the feed is active (never the raw URL):
  [myntos-frister](https://myntos.no/llms/skills/myntos-frister.md)
