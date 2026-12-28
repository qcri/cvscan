"""Accounts, sessions, invite and reset links, and the account history. Nothing about candidates
reads these tables.

Sessions and links are stored by the SHA-256 of their token; the token itself exists only in the
response that created it. Every change to an account, a link or a password is written to
`account_events` in the same transaction as the change, with who made it.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from ..accounts import AccountRole, Actor, User, normal_email, token_digest
from .base import StoreBase
from .migrations import unowned_chats_to_first_admin

#: How long a sign-in lasts.
SESSION_DAYS = 7
#: How long an invite link can be used.
INVITE_DAYS = 7


class EmailTaken(ValueError):
    """Another account already has this email."""


class NoAdmin(ValueError):
    """There is no active admin yet: the first account comes from `cvscan admin create`."""


class LastAdmin(ValueError):
    """The change would leave the install with no active admin."""


class AccountOff(ValueError):
    """The account is switched off: switch it on before giving it a reset link."""


def _now() -> datetime:
    return datetime.now(UTC)


class UnitGone(Exception):
    """The unit an invite names does not exist or is archived."""


def _user(row: sqlite3.Row) -> User:
    return User(
        id=row["id"],
        email=row["email"],
        name=row["name"],
        role=AccountRole(row["role"]),
        active=bool(row["active"]),
        created_at=row["created_at"],
        all_units=bool(row["all_units"]),
    )


def _record(conn: sqlite3.Connection, actor: Actor, action: str, target_id: str | None, **detail: object) -> None:
    conn.execute(
        "INSERT INTO account_events (at, actor_kind, actor_id, action, target_id, detail) VALUES (?,?,?,?,?,?)",
        (_now().isoformat(), actor.kind, actor.id, action, target_id, json.dumps(detail, sort_keys=True)),
    )


class AccountsMixin(StoreBase):
    """People, their sessions, the links that bring them in or reset them, and the history."""

    def has_accounts(self) -> bool:
        """Whether the install has switched to accounts: any account at all, active or not."""
        with self.connect() as conn:
            return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None

    def users(self) -> list[User]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY created_at, id").fetchall()
        return [_user(row) for row in rows]

    def user(self, user_id: str) -> User | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _user(row) if row else None

    def user_by_email(self, email: str) -> tuple[User, str] | None:
        """The account with this email and its password hash."""
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (normal_email(email),)).fetchone()
        return (_user(row), row["password_hash"]) if row else None

    def add_user(self, email: str, name: str, role: AccountRole, password_hash: str, *, actor: Actor) -> User:
        try:
            with self.connect() as conn:
                # The write lock first, so "is this the first account" is still true when the
                # handover below runs: two first accounts made at once must not both adopt.
                conn.execute("BEGIN IMMEDIATE")
                first = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
                user = self._insert_user(conn, email, name, role, password_hash)
                _record(conn, actor, "user.created", user.id, email=user.email, name=user.name, role=user.role.value)
                # The first account ends the shared login. Its conversations, from before anyone
                # could be told apart, go to this admin in the same transaction, so there is no
                # moment when they exist and nobody may open them.
                if first and role is AccountRole.ADMIN and (handed := unowned_chats_to_first_admin(conn)):
                    _record(conn, actor, "chats.adopted", user.id, conversations=handed[1])
                return user
        except sqlite3.IntegrityError as exc:
            raise EmailTaken(email) from exc

    @staticmethod
    def _insert_user(
        conn: sqlite3.Connection, email: str, name: str, role: AccountRole, password_hash: str | None
    ) -> User:
        user_id = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO users (id, email, name, role, active, password_hash, created_at) VALUES (?,?,?,?,1,?,?)",
            (user_id, normal_email(email), name.strip(), role.value, password_hash, _now().isoformat()),
        )
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _user(row)

    @staticmethod
    def _admins_left(conn: sqlite3.Connection, without: str) -> int:
        return conn.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'admin' AND active = 1 AND id != ?", (without,)
        ).fetchone()[0]

    def update_user(
        self,
        user_id: str,
        *,
        actor: Actor,
        role: AccountRole | None = None,
        active: bool | None = None,
        email: str | None = None,
        name: str | None = None,
    ) -> User | None:
        """Change a role, switch an account off or on, or correct its email or name. The id stays, so
        the person keeps everything tied to them. Switching off, or a role change, ends its sessions.

        `LastAdmin` when the change would leave no active admin, checked in the same transaction;
        `EmailTaken` when another account has the email.
        """
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None:
                return None
            current = _user(row)
            new_role = role or current.role
            new_active = current.active if active is None else active
            new_email = current.email if email is None else normal_email(email)
            new_name = current.name if name is None or not name.strip() else name.strip()
            was_admin = current.role is AccountRole.ADMIN and current.active
            losing_admin = was_admin and (new_role is not AccountRole.ADMIN or not new_active)
            if losing_admin and self._admins_left(conn, user_id) == 0:
                raise LastAdmin(user_id)
            try:
                conn.execute(
                    "UPDATE users SET role = ?, active = ?, email = ?, name = ? WHERE id = ?",
                    (new_role.value, int(new_active), new_email, new_name, user_id),
                )
            except sqlite3.IntegrityError as exc:
                raise EmailTaken(new_email) from exc
            if new_role is not current.role or new_active != current.active:
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            before = {
                "role": current.role.value,
                "active": current.active,
                "email": current.email,
                "name": current.name,
            }
            after = {"role": new_role.value, "active": new_active, "email": new_email, "name": new_name}
            changed = {key: [before[key], after[key]] for key in before if before[key] != after[key]}
            if changed:
                _record(conn, actor, "user.changed", user_id, **changed)
            return _user(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())

    def set_password(
        self,
        user_id: str,
        password_hash: str,
        *,
        actor: Actor,
        keep_session: str | None = None,
        was: str | None = None,
    ) -> bool:
        """Replace a password and end every other session of the account.

        With `was`, only if the stored hash is still that one -- the one the caller just checked the
        old password against -- so a change cannot overwrite a newer reset. False when it was not.
        """
        with self.connect() as conn:
            if was is None:
                if not conn.execute(
                    "UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id)
                ).rowcount:
                    return False
            elif not conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ? AND password_hash = ?", (password_hash, user_id, was)
            ).rowcount:
                return False
            conn.execute(
                "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                (user_id, token_digest(keep_session) if keep_session else ""),
            )
            _record(conn, actor, "password.changed" if actor.id == user_id else "password.set", user_id)
        return True

    # Sessions

    def open_session(self, user_id: str, token: str, *, password_hash: str | None = None) -> bool:
        """Open a session for an active account. False if it is switched off, or -- with
        `password_hash` -- if its password changed since the caller checked it, so a sign-in racing
        a reset cannot come out holding a session the reset meant to end."""
        with self.connect() as conn:
            return self._insert_session(conn, user_id, token, password_hash=password_hash)

    @staticmethod
    def _insert_session(
        conn: sqlite3.Connection, user_id: str, token: str, *, password_hash: str | None = None
    ) -> bool:
        """`open_session` inside the caller's transaction."""
        now = _now()
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now.isoformat(),))
        return bool(
            conn.execute(
                "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) "
                "SELECT ?, id, ?, ? FROM users WHERE id = ? AND active = 1 AND (? IS NULL OR password_hash = ?)",
                (
                    token_digest(token),
                    now.isoformat(),
                    (now + timedelta(days=SESSION_DAYS)).isoformat(),
                    user_id,
                    password_hash,
                    password_hash,
                ),
            ).rowcount
        )

    def session_user(self, token: str) -> User | None:
        """The active account a session token stands for, or None if it is unknown, expired or switched off."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT users.* FROM sessions JOIN users ON users.id = sessions.user_id "
                "WHERE sessions.token_hash = ? AND sessions.expires_at > ? AND users.active = 1",
                (token_digest(token), _now().isoformat()),
            ).fetchone()
        return _user(row) if row else None

    def close_session(self, token: str) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_digest(token),))

    # Invite and reset links

    def add_invite(
        self,
        token: str,
        email: str,
        role: AccountRole,
        invited_by: str | None,
        *,
        actor: Actor,
        unit_id: str | None = None,
    ) -> dict[str, str | None]:
        """An invite link; with `unit_id`, the person joins that unit on accepting. The unit is
        checked live in the same transaction: an archived unit takes no invites."""
        now = _now()
        invite_id = uuid.uuid4().hex
        expires = (now + timedelta(days=INVITE_DAYS)).isoformat()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if unit_id is not None and (
                conn.execute("SELECT 1 FROM units WHERE id = ? AND archived_at IS NULL", (unit_id,)).fetchone() is None
            ):
                raise UnitGone()
            conn.execute(
                "INSERT INTO invites (id, token_hash, kind, email, role, invited_by, created_at, expires_at, unit_id) "
                "VALUES (?,?,'invite',?,?,?,?,?,?)",
                (
                    invite_id,
                    token_digest(token),
                    normal_email(email),
                    role.value,
                    invited_by,
                    now.isoformat(),
                    expires,
                    unit_id,
                ),
            )
            _record(
                conn,
                actor,
                "invite.created",
                None,
                invite=invite_id,
                email=normal_email(email),
                role=role.value,
                **({"unit": unit_id} if unit_id else {}),
            )
        return {
            "id": invite_id,
            "kind": "invite",
            "email": normal_email(email),
            "role": role.value,
            "expires_at": expires,
            "unit_id": unit_id,
        }

    def add_reset(self, token: str, user_id: str, *, actor: Actor) -> dict[str, str] | None:
        """A link that lets an existing, active account choose a new password. Any earlier unused
        reset link for the account stops working. None if there is no such account; `AccountOff`
        if it is switched off."""
        now = _now()
        link_id = uuid.uuid4().hex
        expires = (now + timedelta(days=INVITE_DAYS)).isoformat()
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None:
                return None
            user = _user(row)
            if not user.active:
                raise AccountOff(user_id)
            conn.execute("DELETE FROM invites WHERE kind = 'reset' AND user_id = ? AND used_at IS NULL", (user_id,))
            conn.execute(
                "INSERT INTO invites (id, token_hash, kind, user_id, email, role, invited_by, created_at, expires_at) "
                "VALUES (?,?,'reset',?,?,?,?,?,?)",
                (
                    link_id,
                    token_digest(token),
                    user_id,
                    user.email,
                    user.role.value,
                    actor.id,
                    now.isoformat(),
                    expires,
                ),
            )
            _record(conn, actor, "reset.created", user_id, link=link_id)
        return {"id": link_id, "kind": "reset", "email": user.email, "role": user.role.value, "expires_at": expires}

    def invites(self) -> list[dict[str, str | None]]:
        """Links not yet used, newest first, expired ones included so they can be seen and removed."""
        with self.connect() as conn:
            # A reset link shows its account's current email, which an admin may have corrected
            # since the link was made; an invite keeps the email it was made for.
            rows = conn.execute(
                "SELECT invites.id, kind, COALESCE(users.email, invites.email) AS email, invites.role, "
                "invited_by, invites.created_at, expires_at, invites.unit_id FROM invites "
                "LEFT JOIN users ON users.id = invites.user_id "
                "WHERE used_at IS NULL ORDER BY invites.created_at DESC"
            ).fetchall()
        return [dict(row) for row in rows]

    def unused_link(self, link_id: str) -> dict[str, str] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, kind, email, role, unit_id FROM invites WHERE id = ? AND used_at IS NULL", (link_id,)
            ).fetchone()
        return dict(row) if row else None

    def delete_invite(self, link_id: str, *, actor: Actor) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT kind, email, user_id FROM invites WHERE id = ? AND used_at IS NULL", (link_id,)
            ).fetchone()
            if (
                row is None
                or not conn.execute("DELETE FROM invites WHERE id = ? AND used_at IS NULL", (link_id,)).rowcount
            ):
                return False
            _record(conn, actor, f"{row['kind']}.withdrawn", row["user_id"], link=link_id, email=row["email"])
        return True

    def invite(self, token: str) -> dict[str, str] | None:
        """A link that can still be used: unused and unexpired. For a reset link, `name` is the
        account's."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT invites.id, invites.kind, invites.user_id, COALESCE(users.email, invites.email) AS email, "
                "COALESCE(users.role, invites.role) AS role, invites.expires_at, users.name AS name "
                "FROM invites LEFT JOIN users ON users.id = invites.user_id "
                "WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?",
                (token_digest(token), _now().isoformat()),
            ).fetchone()
        return dict(row) if row else None

    def accept_invite(self, token: str, name: str | None, password_hash: str) -> User | None:
        """Use a link, in one transaction, and mark it used. An invite makes its account; a reset
        link sets the account's password and ends its sessions. None if it cannot be used."""
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id, kind, user_id, email, role, unit_id FROM invites "
                "WHERE token_hash = ? AND used_at IS NULL AND expires_at > ?",
                (token_digest(token), _now().isoformat()),
            ).fetchone()
            if row is None:
                return None
            if row["kind"] == "reset":
                if not conn.execute(
                    "UPDATE users SET password_hash = ? WHERE id = ? AND active = 1", (password_hash, row["user_id"])
                ).rowcount:
                    return None
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (row["user_id"],))
                conn.execute("UPDATE invites SET used_at = ? WHERE id = ?", (_now().isoformat(), row["id"]))
                _record(conn, Actor("invite", row["user_id"]), "reset.used", row["user_id"], link=row["id"])
                return _user(conn.execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone())
            return self._join_by_invite(conn, row, name or "", password_hash)

    def _join_by_invite(self, conn: sqlite3.Connection, row: sqlite3.Row, name: str, password_hash: str | None) -> User:
        """Make the account an unused invite row stands for, inside the caller's write transaction,
        and mark the invite used. `password_hash` None makes an account that signs in by SSO only."""
        if not conn.execute("SELECT 1 FROM users WHERE role = 'admin' AND active = 1").fetchone():
            # Only `cvscan admin create` makes the first account, so an install never switches
            # to accounts with nobody able to manage them.
            raise NoAdmin()
        try:
            user = self._insert_user(conn, row["email"], name, AccountRole(row["role"]), password_hash)
        except sqlite3.IntegrityError as exc:
            raise EmailTaken(row["email"]) from exc
        conn.execute("UPDATE invites SET used_at = ? WHERE id = ?", (_now().isoformat(), row["id"]))
        _record(
            conn,
            Actor("invite", user.id),
            "user.created",
            user.id,
            email=user.email,
            name=user.name,
            role=user.role.value,
            invite=row["id"],
        )
        # Joins the unit the invite named, if it is still live: an account is still made for
        # an invite into a unit archived since, only without the unit.
        if (
            row["unit_id"]
            and conn.execute("SELECT 1 FROM units WHERE id = ? AND archived_at IS NULL", (row["unit_id"],)).fetchone()
        ):
            conn.execute(
                "INSERT INTO unit_members (unit_id, user_id, added_by, added_at) VALUES (?,?,?,?) "
                "ON CONFLICT DO NOTHING",
                (row["unit_id"], user.id, None, _now().isoformat()),
            )
            conn.execute(
                "INSERT INTO unit_events (at, actor_kind, actor_id, action, unit_id, user_id, detail) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    _now().isoformat(),
                    "invite",
                    user.id,
                    "member.added",
                    row["unit_id"],
                    user.id,
                    json.dumps({"invite": row["id"]}),
                ),
            )
        return user

    # History

    def account_events(self, limit: int = 200) -> list[dict[str, Any]]:
        """The account history, newest first."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT e.*, a.name AS actor_name, t.name AS target_name FROM account_events e "
                "LEFT JOIN users a ON a.id = e.actor_id LEFT JOIN users t ON t.id = e.target_id "
                "ORDER BY e.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [{**dict(row), "detail": json.loads(row["detail"])} for row in rows]
