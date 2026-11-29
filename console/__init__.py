"""The owner console: one place for the owner to see and run every institute (docs/owner-console.md).

A separate small web app (its own SQLite database, its own address, owner-only sign-in with a two-step code). It never
touches an institute's database: it talks to each institute's private API (/internal/console/*, app/licence/router.py)
with that institute's own secret key, over the server's internal network.
"""
