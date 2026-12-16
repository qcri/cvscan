"""Reading one stored version, telling "stored but unreadable" apart from "absent"."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from .errors import NoneReadable, VersionNotFound, VersionUnreadable


def read_version[T](found: T | None, version: int | None, stored: Callable[[], Sequence[int]]) -> T | None:
    """`found` if it read; otherwise the error that says which of the misses this was.

    None only when nothing at all is stored and no version was named. A row an older build wrote
    is still a version somebody put there, and "will not read" is a thing to act on -- delete it --
    where a bare "not found" sends them to make one that already exists.
    """
    if found is not None:
        return found
    numbers = stored()
    if version is not None:
        raise VersionUnreadable(version) if version in numbers else VersionNotFound(version)
    if numbers:
        raise NoneReadable(numbers)
    return None
