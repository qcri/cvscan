"""The erasure journal: what was erased, kept outside the database so a restore cannot undo it.

An erasure writes an *intent* line, flushed to disk, before the database commits, and a *done* line
after. `cvscan erasures reapply` executes every intent again, idempotently, so a crash on either side
of the commit -- or a database restored from before it -- still ends with the person erased.

The journal names no one. A CV is identified by a keyed hash of its digest (HMAC-SHA256 with a key
kept in the same directory and nowhere else), so the journal alone cannot tell whether a given PDF
was ever here; cases and conversations by their own random ids. It is still pseudonymous personal
data, kept only as long as the operator keeps backups (`prune`), and readable by the service alone
(the directory is 0700, its files 0600).

The directory is beside the database by default (`<db>-erasures`) and set apart with
`CVSCAN_ERASURE_JOURNAL`. Back it up separately from the database: restoring both from the same
night rolls the journal back with the database, which is the one thing it exists to prevent.
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

JOURNAL_ENV = "CVSCAN_ERASURE_JOURNAL"
_KEY = "key"
_LOG = "journal.jsonl"
_LOCK = ".lock"


class JournalError(Exception):
    """The journal cannot be trusted as it is: an operator must restore it, never work around it."""


class JournalKeyMissing(JournalError):
    """The journal has entries but its key is gone: no erased CV could be recognised any more."""


class JournalCorrupt(JournalError):
    """A complete line in the middle of the journal does not parse: an erasure may be unreadable."""


@dataclass(frozen=True, slots=True)
class Intent:
    """One erasure as the journal knows it."""

    id: str
    at: str
    #: The erased candidates, by keyed hash of their id (their CV's digest): who a replay erases.
    macs: tuple[str, ...]
    cases: tuple[str, ...]
    conversations: tuple[str, ...]
    done: bool = False
    #: Keyed hashes of documents attached to them: suppressed from automatic ingest, nothing more.
    #: Never used to find candidates -- an attached PDF can be someone else's CV.
    documents: tuple[str, ...] = ()
    #: Anything a later build adds, carried through a prune untouched.
    extra: dict[str, Any] = field(default_factory=dict)


#: How deep each thread is inside `ErasureJournal.lock()`, per journal directory: shared by every
#: `ErasureJournal` object for that directory, since the store makes a new one wherever it needs it,
#: and a second `flock` on the same file from the same process through another descriptor would wait
#: for the first forever.
_DEPTH = threading.local()


class ErasureJournal:
    """An append-only file of erasure intents and completions, and the key its hashes use."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    @contextmanager
    def lock(self) -> Iterator[None]:
        """Exclusive, across processes and threads, for an erasure's whole life (intent, commit, done
        or failed), a replay of one entry, an append and a prune. Reentrant within a thread. Always
        taken before the database's write lock, never inside it, so the two never deadlock."""
        key = str(self.directory.absolute())
        depths: dict[str, int] = _DEPTH.__dict__.setdefault("by_directory", {})
        if depths.get(key):
            depths[key] += 1
            try:
                yield
            finally:
                depths[key] -= 1
            return
        self._ensure()
        descriptor = os.open(self.directory / _LOCK, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            depths[key] = 1
            try:
                yield
            finally:
                depths[key] = 0
                fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)

    @property
    def log(self) -> Path:
        return self.directory / _LOG

    def _ensure(self) -> None:
        if not self.directory.is_dir():
            self.directory.mkdir(parents=True, exist_ok=True)
            os.chmod(self.directory, 0o700)
            _sync_dir(self.directory.parent)

    def key(self) -> bytes:
        """The install's journal key, made on first use. Lost key, lost matching: kept with the journal.

        Made only for a journal with no entries. One that has entries and no key cannot recognise any
        CV it lists: that raises `JournalKeyMissing` rather than quietly matching nothing.
        """
        path = self.directory / _KEY
        if path.is_file():
            return _read_key(path)
        if self.log.is_file() and self.log.stat().st_size:
            raise JournalKeyMissing(
                f"The erasure journal in {self.directory} has entries but no key. Restore the key file from "
                "the backup of this directory; without it, erased CVs can no longer be recognised."
            )
        self._ensure()
        made = secrets.token_bytes(32)
        partial = path.with_name(f"{_KEY}.{secrets.token_hex(4)}.partial")
        descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            handle.write(made.hex())
            handle.flush()
            os.fsync(handle.fileno())
        try:
            # Two processes making the key at once: the first rename wins and both read it back.
            os.link(partial, path)
        except FileExistsError:
            pass
        finally:
            partial.unlink(missing_ok=True)
        _sync_dir(self.directory)
        return _read_key(path)

    def mac(self, digest: str) -> str:
        """The keyed hash a CV's digest is known by here."""
        return hmac.new(self.key(), digest.encode(), hashlib.sha256).hexdigest()

    def write_intent(self, intent: Intent) -> None:
        """Record an erasure about to happen, durably, before anything is deleted."""
        self._append(
            {
                "id": intent.id,
                "at": intent.at,
                "state": "intent",
                "macs": list(intent.macs),
                "cases": list(intent.cases),
                "conversations": list(intent.conversations),
                "documents": list(intent.documents),
            }
        )

    def write_done(self, erasure_id: str, at: str) -> None:
        self._append({"id": erasure_id, "at": at, "state": "done"})

    def write_failed(self, erasure_id: str, at: str) -> None:
        """The erasure's transaction failed and was rolled back, and whoever asked was told: it is
        not an obligation to finish. (A crash writes nothing, and its erasure is finished.)"""
        self._append({"id": erasure_id, "at": at, "state": "failed"})

    def _append(self, line: dict[str, Any]) -> None:
        with self.lock():
            descriptor = os.open(self.log, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(descriptor, "r+b") as handle:
                _cut_torn_tail(handle)
                handle.write((json.dumps(line, sort_keys=True) + "\n").encode())
                handle.flush()
                os.fsync(handle.fileno())
            # Every time, not only when the file is new: a sync that failed once (and rolled its
            # erasure back) must not leave every later erasure resting on an entry never made durable.
            _sync_dir(self.directory)
            _sync_dir(self.directory.parent)

    def intents(self) -> list[Intent]:
        """Every erasure the journal holds, oldest first, each marked done or not.

        A torn last line (a crash mid-write, with no newline) is skipped: its erasure never reached
        the database, since the intent is flushed before the commit begins; the next append cuts it
        off. Any other line that does not parse raises `JournalCorrupt`: an erasure may be in it. An
        erasure that failed and was rolled back (`write_failed`) is left out.
        """
        if not self.log.is_file():
            return []
        found: dict[str, Intent] = {}
        done: set[str] = set()
        failed: set[str] = set()
        text = self.log.read_text()
        lines = text.split("\n")
        torn = lines.pop()  # '' when the file ends with a newline, as every complete write does
        del torn
        for number, raw in enumerate(lines, start=1):
            try:
                line = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise JournalCorrupt(
                    f"Line {number} of the erasure journal {self.log} does not parse. Restore the journal "
                    "from its backup before erasing or reapplying."
                ) from exc
            if not isinstance(line, dict) or not isinstance(line.get("id"), str):
                continue
            if line.get("state") == "done":
                done.add(line["id"])
            elif line.get("state") == "failed":
                failed.add(line["id"])
            elif line.get("state") == "intent":
                known = {"id", "at", "state", "macs", "cases", "conversations", "documents"}
                found[line["id"]] = Intent(
                    id=line["id"],
                    at=str(line.get("at", "")),
                    macs=tuple(str(one) for one in line.get("macs", [])),
                    cases=tuple(str(one) for one in line.get("cases", [])),
                    conversations=tuple(str(one) for one in line.get("conversations", [])),
                    documents=tuple(str(one) for one in line.get("documents", [])),
                    extra={key: value for key, value in line.items() if key not in known},
                )
        return [
            Intent(
                id=one.id,
                at=one.at,
                macs=one.macs,
                cases=one.cases,
                conversations=one.conversations,
                done=one.id in done,
                documents=one.documents,
                extra=one.extra,
            )
            for one in found.values()
            if one.id not in failed
        ]

    def macs(self) -> set[str]:
        return {mac for intent in self.intents() for mac in (*intent.macs, *intent.documents)}

    def prune(self, before: datetime) -> int:
        """Drop erasures completed before `before` (the oldest backup still kept). How many went.

        An intent never marked done stays whatever its age: it is the obligation `reapply` exists
        to discharge. Rewritten through a new file and a rename, so a crash leaves the old one.
        """
        with self.lock():
            return self._prune(before)

    def _prune(self, before: datetime) -> int:
        intents = self.intents()
        cut = before.isoformat()
        kept = [one for one in intents if not (one.done and one.at < cut)]
        if len(kept) == len(intents):
            return 0
        partial = self.log.with_name(f"{_LOG}.{secrets.token_hex(4)}.partial")
        descriptor = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            for one in kept:
                line = {
                    **one.extra,
                    "id": one.id,
                    "at": one.at,
                    "state": "intent",
                    "macs": list(one.macs),
                    "cases": list(one.cases),
                    "conversations": list(one.conversations),
                    "documents": list(one.documents),
                }
                handle.write(json.dumps(line, sort_keys=True) + "\n")
                if one.done:
                    handle.write(json.dumps({"id": one.id, "at": one.at, "state": "done"}) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        partial.replace(self.log)
        _sync_dir(self.directory)
        return len(intents) - len(kept)


def journal_for(database: Path) -> ErasureJournal:
    """The journal of the store at `database`: `CVSCAN_ERASURE_JOURNAL`, or beside the database."""
    configured = os.environ.get(JOURNAL_ENV, "").strip()
    return ErasureJournal(Path(configured) if configured else database.with_name(database.name + "-erasures"))


#: What a filesystem answers when it cannot sync a directory at all: nothing to make durable there.
_UNSUPPORTED = {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EISDIR, errno.EBADF}


def _sync_dir(directory: Path) -> None:
    """Make a new or renamed entry in `directory` durable. A filesystem that cannot sync directories
    is accepted; a real I/O error is raised, so an erasure never commits on an entry that may vanish."""
    try:
        descriptor = os.open(directory, os.O_RDONLY)
    except OSError as exc:
        if exc.errno in _UNSUPPORTED:
            return
        raise
    try:
        os.fsync(descriptor)
    except OSError as exc:
        if exc.errno not in _UNSUPPORTED:
            raise
    finally:
        os.close(descriptor)


def _read_key(path: Path) -> bytes:
    """The key, refused unless it is exactly what `key()` writes: 32 bytes, hex."""
    try:
        key = bytes.fromhex(path.read_text().strip())
    except ValueError as exc:
        raise JournalKeyMissing(
            f"The erasure journal's key in {path} is not readable: restore it from backup."
        ) from exc
    if len(key) != 32:
        raise JournalKeyMissing(f"The erasure journal's key in {path} is not readable: restore it from backup.")
    return key


def _cut_torn_tail(handle: Any) -> None:
    """Cut a last line left without its newline by a crash mid-write, so the next line starts clean
    rather than being glued onto the fragment and lost with it. Called under the journal lock."""
    end = handle.seek(0, os.SEEK_END)
    if not end:
        return
    handle.seek(end - 1)
    if handle.read(1) == b"\n":
        return
    # Walk back to the last newline; everything after it is the fragment.
    position = end
    while position > 0:
        step = min(4096, position)
        position -= step
        handle.seek(position)
        chunk = handle.read(step)
        at = chunk.rfind(b"\n")
        if at >= 0:
            handle.truncate(position + at + 1)
            return
    handle.truncate(0)
