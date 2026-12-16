"""The exceptions a store raises. All are `StoreError`, so a caller can catch the family."""

from __future__ import annotations


class StoreError(Exception):
    """The database path cannot be used as asked."""


class StoreNotFound(StoreError, FileNotFoundError):
    """The requested database does not exist and creating one was not asked for."""


class ProfilesMismatch(StoreError):
    """The store's positions were placed under a different profiles file than this process reads.

    Refused rather than written: a row placed under one file in a store recorded as placed under
    another would never be placed again, because the store believes it already is.
    """


class StoreUpgradePending(StoreError):
    """A query was asked of a store whose rows still have to be brought up to this build.

    Raised rather than answered, because the answer would be wrong in a way nobody could see: a
    filter over a column an unfinished upgrade left null reports "no such candidates" about
    candidates that are sitting in the database.
    """


class StoreUnusable(StoreError):
    """The path exists but is not a usable cvscan database."""
