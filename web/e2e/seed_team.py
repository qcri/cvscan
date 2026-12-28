"""A fictional hiring team for recording the hiring pictures and demo: `seed_team.py <db> <password>`.

Making the first account switches the install to accounts, which the rest of the e2e suite does not
expect, so `start-api.sh` runs this only when HIRING_MEDIA_DIR is set. Every person here is invented,
on example.org, and they all share the given password.
"""

from __future__ import annotations

import sys

from cvscan.accounts import CLI, AccountRole, hash_password
from cvscan.store import Store

TEAM = [
    ("rania@example.org", "Rania Haddad", "admin"),
    ("sam@example.org", "Sam Torres", "staff"),
    ("maya@example.org", "Maya Ortiz", "member"),
    ("lina@example.org", "Lina Petrova", "member"),
    ("yusuf@example.org", "Yusuf Aziz", "member"),
]

store = Store(sys.argv[1])
hashed = hash_password(sys.argv[2])
for email, name, role in TEAM:
    store.add_user(email, name, AccountRole(role), hashed, actor=CLI)
