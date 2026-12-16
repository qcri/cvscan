"""What a service raises when a workflow cannot do what it was asked.

Each interface maps these onto its own wording and status codes. The features' own failures --
`ResearchUnavailable`, `InterviewUnavailable`, `ExtractionError`, `NothingFound`, `ChatUnavailable`
-- pass through unchanged: they already say what went wrong.
"""

from __future__ import annotations

from collections.abc import Sequence


class ServiceError(Exception):
    """Base of every error raised by `cvscan.services`."""


class NotConfigured(ServiceError):
    """The feature is not set up on this deployment. The message says what would turn it on."""


class CandidateGone(ServiceError):
    """The candidate was deleted while the work ran, so its result was dropped rather than stored."""

    def __init__(self, candidate_id: str) -> None:
        super().__init__(f"no candidate {candidate_id}")
        self.candidate_id = candidate_id


class NeedsConfirmation(ServiceError):
    """The run would spend money on a basis the caller has not been told about.

    `warning` is the sentence to show them; running again with `confirmed=True` is the informed
    choice, and the warning is then recorded on the result. `against` is the older version the run
    would use instead, or None when it would use none.
    """

    def __init__(self, warning: str, *, against: int | None = None) -> None:
        super().__init__(warning)
        self.warning = warning
        self.against = against


class VersionUnreadable(ServiceError):
    """The version asked for is stored but will not parse: something to delete, not to run again."""

    def __init__(self, version: int) -> None:
        super().__init__(f"version {version} is stored but will not read")
        self.version = version


class VersionNotFound(ServiceError):
    """No version by that number is stored."""

    def __init__(self, version: int) -> None:
        super().__init__(f"no version {version}")
        self.version = version


class NoneReadable(ServiceError):
    """Versions are stored and not one of them will parse. `stored` is every number, newest first."""

    def __init__(self, stored: Sequence[int]) -> None:
        self.stored = tuple(stored)
        super().__init__(f"none of the stored version(s) {', '.join(f'v{one}' for one in self.stored)} will read")
