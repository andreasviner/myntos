"""Mobile push notification preferences, device registration, and delivery.

Keeps push payloads free of accounting figures and personal data because Apple
APNs, Expo Push, and Firebase Cloud Messaging relay outside the EEA
(``CLAUDE.md`` rule 5): notifications tell the user *what* happened and include
only integer routing identifiers so the app opens the right company and screen.
"""
