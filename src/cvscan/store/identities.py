"""Logins at the single sign-on provider linked to accounts, and sign-ins on their way through it.

Only three things link a login to an account, each logged in the account history: the person, signed
in, linking from their account page; an invite link (the account is made with the login); a reset
link (the login is added to the existing account). The provider's email is never used to find an
account. See docs/design/hiring-workflow.md, "Step 5c".
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

from ..accounts import Actor, User, token_digest
from .accounts import AccountsMixin, EmailTaken, NoAdmin, _now, _record, _user

Purpose = Literal["signin", "link", "invite"]
PURPOSES: frozenset[str] = frozenset({"signin", "link", "invite"})

#: How long someone has at the provider before the attempt is forgotten.
FLOW_MINUTES = 10
#: Attempts outstanding at once. Starting one costs nothing but a row, so the table is capped.
MAX_PENDING_FLOWS = 1000


class SsoRefused(Exception):
    """A sign-in, link or unlink that cannot go ahead. `code` is one the web app words for people."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


#: No account has this login linked.
NOT_LINKED = "not_linked"
#: The account the login belongs to, or the one asking to link it, is switched off.
ACCOUNT_OFF = "account_off"
#: The login is already linked to someone else.
LINKED_ELSEWHERE = "linked_elsewhere"
#: The account already has a different login from this provider.
ALREADY_LINKED = "already_linked"
#: The sign-in that started a link has ended (signed out, password changed, sessions revoked).
SIGNED_OUT = "signed_out"
#: The attempt is unknown, used, expired, or came back to another browser.
EXPIRED = "expired"
#: The invite or reset link is used, withdrawn or expired.
LINK_UNUSABLE = "link_unusable"
#: The invite's email already has an account.
EMAIL_TAKEN = "email_taken"
#: The install has no admin yet.
NO_ADMIN = "no_admin"
#: Too many attempts are outstanding.
BUSY = "busy"
#: Unlinking would leave the account with no way to sign in.
NEEDS_PASSWORD = "needs_password"


@dataclass(frozen=True, slots=True)
class Flow:
    """An attempt taken back from the store when the provider returns."""

    purpose: Purpose
    user_id: str | None
    #: For a link: the hash of the session that started it.
    session_hash: str | None
    link_hash: str | None
    nonce: str
    verifier: str
    next_path: str


def subject_tag(subject: str) -> str:
    """What the account history keeps of a subject: enough to tell two apart, not the identifier."""
    return hashlib.sha256(subject.encode("utf-8")).hexdigest()[:16]


def _identity(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "issuer": row["issuer"],
        "email": row["email"],
        "linked_at": row["linked_at"],
        "last_used_at": row["last_used_at"],
    }


class IdentitiesMixin(AccountsMixin):
    """SSO attempts and the logins linked to accounts."""

    # Attempts

    def start_sso(
        self,
        *,
        state: str,
        nonce: str,
        verifier: str,
        purpose: Purpose,
        next_path: str,
        binding: str,
        user_id: str | None = None,
        session_token: str | None = None,
        link_token: str | None = None,
    ) -> None:
        """Keep an attempt until the provider sends the browser back. `SsoRefused` when a link is for
        an account that is off, the invite or reset link cannot be used, or too many are waiting."""
        now = _now()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("DELETE FROM sso_flows WHERE expires_at <= ?", (now.isoformat(),))
            if conn.execute("SELECT COUNT(*) FROM sso_flows").fetchone()[0] >= MAX_PENDING_FLOWS:
                raise SsoRefused(BUSY)
            link_hash = None
            if purpose == "link":
                if (
                    user_id is None
                    or not conn.execute("SELECT 1 FROM users WHERE id = ? AND active = 1", (user_id,)).fetchone()
                ):
                    raise SsoRefused(ACCOUNT_OFF)
            elif purpose == "invite":
                link_hash = token_digest(link_token or "")
                if not conn.execute(
                    "SELECT 1 FROM invites WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?",
                    (link_hash, now.isoformat()),
                ).fetchone():
                    raise SsoRefused(LINK_UNUSABLE)
            conn.execute(
                "INSERT INTO sso_flows (state_hash, purpose, user_id, session_hash, link_hash, nonce, verifier, "
                "next_path, binding_hash, created_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    token_digest(state),
                    purpose,
                    user_id if purpose == "link" else None,
                    token_digest(session_token) if purpose == "link" and session_token else None,
                    link_hash,
                    nonce,
                    verifier,
                    next_path,
                    token_digest(binding),
                    now.isoformat(),
                    (now + timedelta(minutes=FLOW_MINUTES)).isoformat(),
                ),
            )

    def take_sso_flow(self, state: str, binding: str) -> Flow:
        """The attempt `state` names, removed so it is used once. `SsoRefused(EXPIRED)` if it is
        unknown, expired, or `binding` is not the cookie of the browser that started it -- a
        callback planted in someone else's browser."""
        with self.connect() as conn:
            row = conn.execute(
                "DELETE FROM sso_flows WHERE state_hash = ? RETURNING *", (token_digest(state),)
            ).fetchone()
        if (
            row is None
            or row["expires_at"] <= _now().isoformat()
            or not secrets.compare_digest(row["binding_hash"], token_digest(binding))
        ):
            raise SsoRefused(EXPIRED)
        return Flow(
            purpose=row["purpose"],
            user_id=row["user_id"],
            session_hash=row["session_hash"],
            link_hash=row["link_hash"],
            nonce=row["nonce"],
            verifier=row["verifier"],
            next_path=row["next_path"],
        )

    def forget_sso_flows(self) -> int:
        """Remove attempts nobody came back from."""
        with self.connect() as conn:
            return conn.execute("DELETE FROM sso_flows WHERE expires_at <= ?", (_now().isoformat(),)).rowcount

    # Outcomes

    def sso_sign_in(self, issuer: str, subject: str, email: str | None, session_token: str) -> User:
        """Open a session for the account this login is linked to. `SsoRefused` if none is, or the
        account is off."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT users.*, identities.id AS identity_id FROM identities "
                "JOIN users ON users.id = identities.user_id WHERE issuer = ? AND subject = ?",
                (issuer, subject),
            ).fetchone()
            if row is None:
                raise SsoRefused(NOT_LINKED)
            if not row["active"] or not self._insert_session(conn, row["id"], session_token):
                raise SsoRefused(ACCOUNT_OFF)
            conn.execute(
                "UPDATE identities SET last_used_at = ?, email = ? WHERE id = ?",
                (_now().isoformat(), email, row["identity_id"]),
            )
            return _user(row)

    def link_identity(
        self,
        user_id: str,
        issuer: str,
        subject: str,
        email: str | None,
        *,
        actor: Actor,
        session_hash: str | None = None,
    ) -> str:
        """Link a login to an active account, from that account's own page; the login's id.

        With `session_hash`, only while that session -- the one that started the attempt -- is
        still the account's and unexpired, checked in the same transaction: a password change, a
        switch-off or an admin's unlink that ended it also ends the authority to link."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM users WHERE id = ? AND active = 1", (user_id,)).fetchone():
                raise SsoRefused(ACCOUNT_OFF)
            if (
                session_hash is not None
                and not conn.execute(
                    "SELECT 1 FROM sessions WHERE token_hash = ? AND user_id = ? AND expires_at > ?",
                    (session_hash, user_id, _now().isoformat()),
                ).fetchone()
            ):
                raise SsoRefused(SIGNED_OUT)
            self._link(conn, user_id, issuer, subject, email, actor=actor, via="account")
            return conn.execute(
                "SELECT id FROM identities WHERE issuer = ? AND subject = ?", (issuer, subject)
            ).fetchone()["id"]

    def sso_use_link(
        self, link_hash: str, issuer: str, subject: str, email: str | None, name: str | None, session_token: str
    ) -> User:
        """Use an invite link (make the account, with this login and no password) or a reset link
        (add this login to its account, password unchanged), and sign in -- one transaction, so the
        link is used exactly when the login is linked."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id, kind, user_id, email, role, unit_id FROM invites "
                "WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?",
                (link_hash, _now().isoformat()),
            ).fetchone()
            if row is None:
                raise SsoRefused(LINK_UNUSABLE)
            if row["kind"] == "reset":
                found = conn.execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone()
                if found is None or not found["active"]:
                    raise SsoRefused(ACCOUNT_OFF)
                user = _user(found)
                actor = Actor("invite", user.id)
                self._link(conn, user.id, issuer, subject, email, actor=actor, via="reset", link=row["id"])
                conn.execute("UPDATE invites SET used_at = ? WHERE id = ?", (_now().isoformat(), row["id"]))
                _record(conn, actor, "reset.used", user.id, link=row["id"], sso=True)
            else:
                try:
                    user = self._join_by_invite(conn, row, name or row["email"].split("@")[0], None)
                except EmailTaken as exc:
                    raise SsoRefused(EMAIL_TAKEN) from exc
                except NoAdmin as exc:
                    raise SsoRefused(NO_ADMIN) from exc
                self._link(conn, user.id, issuer, subject, email, actor=Actor("invite", user.id), via="invite")
            if not self._insert_session(conn, user.id, session_token):
                raise SsoRefused(ACCOUNT_OFF)
            conn.execute(
                "UPDATE identities SET last_used_at = ?, email = ? WHERE issuer = ? AND subject = ?",
                (_now().isoformat(), email, issuer, subject),
            )
            return user

    @staticmethod
    def _link(
        conn: sqlite3.Connection,
        user_id: str,
        issuer: str,
        subject: str,
        email: str | None,
        *,
        actor: Actor,
        via: str,
        link: str | None = None,
    ) -> None:
        held = conn.execute(
            "SELECT user_id, subject FROM identities "
            "WHERE (issuer = ? AND subject = ?) OR (user_id = ? AND issuer = ?)",
            (issuer, subject, user_id, issuer),
        ).fetchall()
        for row in held:
            if row["user_id"] != user_id:
                raise SsoRefused(LINKED_ELSEWHERE)
            if row["subject"] != subject:
                raise SsoRefused(ALREADY_LINKED)
        if held:
            return  # this very login, linked already: nothing changes, nothing to record
        identity_id = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO identities (id, user_id, issuer, subject, email, linked_at) VALUES (?,?,?,?,?,?)",
            (identity_id, user_id, issuer, subject, email, _now().isoformat()),
        )
        _record(
            conn,
            actor,
            "identity.linked",
            user_id,
            identity=identity_id,
            issuer=issuer,
            subject=subject_tag(subject),
            via=via,
            **({"link": link} if link else {}),
        )

    # Linked logins

    def identities(self, user_id: str | None = None) -> list[dict[str, Any]]:
        """Linked logins, of one account or of everyone, oldest first."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM identities WHERE ? IS NULL OR user_id = ? ORDER BY linked_at, id", (user_id, user_id)
            ).fetchall()
        return [_identity(row) for row in rows]

    def unlink_identity(
        self,
        identity_id: str,
        *,
        actor: Actor,
        user_id: str,
        own: bool = False,
        keep_session: str | None = None,
    ) -> bool:
        """Unlink one of `user_id`'s logins, checked in the same transaction. `own` (the person
        unlinking their own): only if they have a password, and their other sessions end; otherwise
        (an admin) every session of the account ends. False if `user_id` has no such login."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT identities.*, users.password_hash FROM identities JOIN users ON users.id = identities.user_id "
                "WHERE identities.id = ? AND identities.user_id = ?",
                (identity_id, user_id),
            ).fetchone()
            if row is None:
                return False
            if own and not row["password_hash"]:
                raise SsoRefused(NEEDS_PASSWORD)
            conn.execute("DELETE FROM identities WHERE id = ?", (identity_id,))
            conn.execute(
                "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                (row["user_id"], token_digest(keep_session) if own and keep_session else ""),
            )
            _record(
                conn,
                actor,
                "identity.unlinked",
                row["user_id"],
                identity=identity_id,
                issuer=row["issuer"],
                subject=subject_tag(row["subject"]),
            )
        return True

    def has_password(self, user_id: str) -> bool:
        with self.connect() as conn:
            row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
        return bool(row and row["password_hash"])
