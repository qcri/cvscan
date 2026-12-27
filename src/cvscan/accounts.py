"""People who sign in: their roles, how a password is kept, and the tokens that stand for them.

Until the first account exists, cvscan behaves as it always has (one shared password in the web
app, one API token). Creating the first admin (`cvscan admin create`) switches the install to
accounts: from then on every request from the web app has to carry a signed-in person's session.

Passwords are hashed with scrypt from the standard library, so this adds no dependency. Session and
invite tokens are random and only their SHA-256 is stored: a copy of the database signs nobody in.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel


class AccountRole(StrEnum):
    """What a person may do across the install.

    Only these are install-wide. Coordinating a hiring case, chairing it and evaluating in it are
    held per case (the workflow's own assignments), so one person can run one search and sit on
    another as an evaluator.
    """

    #: Manages people and settings, and does everything staff do.
    ADMIN = "admin"
    #: Uses the whole CV database as cvscan works today: candidates, search, positions, research,
    #: chat. Can invite members.
    STAFF = "staff"
    #: Sees only what they are assigned to. Until hiring cases exist, that is nothing.
    MEMBER = "member"


#: Roles that use the whole CV database.
CORPUS_ROLES = frozenset({AccountRole.ADMIN, AccountRole.STAFF})


@dataclass(frozen=True, slots=True)
class Actor:
    """Who made an account change, for the account history."""

    #: `user` (signed in), `service` (the API token), `cli` (`cvscan admin` on the server),
    #: `invite` (the person accepting an invite or reset link, before they hold a session), or
    #: `upgrade` (the store itself, bringing a database from an earlier build up to date).
    kind: str
    id: str | None = None


CLI = Actor("cli")


class User(BaseModel):
    id: str
    email: str
    name: str
    role: AccountRole
    active: bool
    created_at: str
    #: With units on: a staff member's access to every unit's CV database (`cvscan.store.units`).
    all_units: bool = False


#: The shortest password accepted. Length beats composition rules (NIST SP 800-63B).
MIN_PASSWORD = 12
#: The longest, so a megabyte "password" cannot be used to make the hash expensive.
MAX_PASSWORD = 256
#: scrypt cost: 2^15 x 8 x 128 bytes = 32 MiB and roughly a tenth of a second per check.
_N, _R, _P = 2**15, 8, 1


def normal_email(email: str) -> str:
    """The form an email is stored and looked up in: trimmed and casefolded."""
    return email.strip().casefold()


def password_problem(password: str) -> str | None:
    """Why a new password is refused, or None."""
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters."
    if len(password) > MAX_PASSWORD:
        return f"Use at most {MAX_PASSWORD} characters."
    return None


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


#: At most this many hashes at once: each takes 32 MiB, and a burst of sign-ins or invite
#: acceptances must not be able to exhaust a small container's memory.
_HASHING = threading.BoundedSemaphore(4)


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    with _HASHING:
        return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=128 * 1024 * 1024, dklen=32)


def hash_password(password: str) -> str:
    """`scrypt$N$r$p$salt$hash`, so the cost can be raised later without breaking stored hashes."""
    salt = secrets.token_bytes(16)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(_scrypt(password, salt, _N, _R, _P))}"


#: Checked when no account matches, so a wrong email takes as long as a wrong password.
_DUMMY = hash_password(secrets.token_urlsafe(16))


def password_matches(password: str, stored: str | None) -> bool:
    """Whether `password` matches `stored`, in the same time whether or not there is an account."""
    if len(password) > MAX_PASSWORD:
        password = password[:MAX_PASSWORD]
    kind, n, r, p, salt, digest = (stored or _DUMMY).split("$")
    if kind != "scrypt":
        return False
    same = hmac.compare_digest(_scrypt(password, _unb64(salt), int(n), int(r), int(p)), _unb64(digest))
    return same and stored is not None


def new_token() -> str:
    """A secret for a session or an invite link: 256 random bits."""
    return secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    """What is stored for a token. Unsalted on purpose: the token is random, and is looked up by it."""
    return hashlib.sha256(token.encode()).hexdigest()
