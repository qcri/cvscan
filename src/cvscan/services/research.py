"""Research dossiers: run one, read one, list them."""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel, Field

from ..models import Candidate
from ..research import (
    FIELD_LABEL,
    READING_NOTE,
    READS_AS,
    TRACK_LABELS,
    Dossier,
    Evidence,
    FrontierFit,
    PublicationRecord,
    Researcher,
    Track,
    why_no_publications,
)
from ..research import lookup_enabled as research_enabled
from ..research import why_not_ready as why_no_research
from ..research.models import CHOSEN_HEADING, CLAIM_SAID
from ..store import Store
from ..store.generation import StaleWork
from ._versions import read_version
from .errors import CandidateGone, NotConfigured

Progress = Callable[[str], None]


def research_versions(store: Store, candidate_id: str) -> list[tuple[int, Dossier | None]]:
    """Every stored version, newest first, with its dossier or None when that row will not read.

    The unreadable ones are listed rather than dropped: a version an older build wrote is still one
    a reviewer put there, and it has to be explained and deletable rather than invisible.
    """
    # Numbers first: a version written between the two reads is then left out, rather than listed
    # as "will not read" because its document was read before it existed.
    numbers = store.research_numbers(candidate_id)
    kept = {one.version: one for one in store.research_versions(candidate_id)}
    return [(number, kept.get(number)) for number in numbers]


def read_research(store: Store, candidate_id: str, version: int | None = None) -> Dossier | None:
    """The dossier asked for (default: the newest that reads), or None when none is stored at all.

    Raises `VersionUnreadable`, `VersionNotFound` or `NoneReadable` for the three other misses.
    """
    return read_version(
        store.research_for(candidate_id, version), version, lambda: store.research_numbers(candidate_id)
    )


def run_research(
    store: Store,
    candidate: Candidate,
    *,
    researcher: Researcher | None = None,
    progress: Progress | None = None,
) -> Dossier:
    """Research one candidate, store the dossier as the next version, and return it as stored.

    Always a new version: a dossier is what the web said on one day, not a fact to be corrected.
    Raises `NotConfigured` when research cannot run here, `CandidateGone` when the candidate was
    deleted while it ran; `ResearchUnavailable` and `ExtractionError` pass through.
    """
    if not research_enabled():
        raise NotConfigured(why_no_research())
    say = progress or (lambda _line: None)
    # A removal while this runs (an erasure, a delete) voids it: see `cvscan.store.generation`. Taken
    # before the record is read, and the record read again after, so what the research starts from
    # is what the generation describes -- not a copy the caller loaded before an erasure.
    started = store.removal_generation()
    current = store.get(candidate.id)
    if current is None:
        raise CandidateGone(candidate.id)
    say("Reading the handles the CV states, then GitHub and the web")
    fresh = (researcher or Researcher()).about(current)
    say(f"Judging {len(fresh.findings)} source(s)")
    stored = store.remember_research(current.id, fresh, started=started)
    if stored is None:
        # Dropped rather than left hanging from nobody, or written about someone erased meanwhile.
        raise _not_kept(store, current.id)
    return stored


def _not_kept(store: Store, candidate_id: str) -> Exception:
    """Why a result was not stored: its candidate is gone, or something was removed while it ran."""
    return CandidateGone(candidate_id) if store.get(candidate_id) is None else StaleWork()


CLAIM_TONE = {
    "verified": "good",
    "probably": "good",
    "unconfirmed": "doubt",
    "not-found": "doubt",
    "unchecked": "plain",
}


class ClaimReading(BaseModel):
    said: str = Field(description="The outcome in a reviewer's words.")
    tone: str = Field(description="good, doubt or plain.")
    described: str = Field(description="Year, venue, citations and seat, as one line.")


class PublicationsReading(BaseModel):
    doubted: str = Field(description="Said before anything else when the record may not be theirs; else empty.")
    shown_as: str = Field(description="The heading: the standing, or the name for a doubted or claims-only record.")
    counted: str
    checked: str = Field(description="How the claimed titles were checked, for the claims list.")
    withdrawal: str = Field(description="What the register says was retracted; empty when nothing was.")
    reading_note: str
    field_label: str
    reads_as: str
    chosen_heading: str = Field(description="What the works listed are: the most cited, the newest, or some.")
    claims: list[ClaimReading] = Field(description="One per claim, in the record's order.")
    works: list[str] = Field(description="Each listed work described in one line, in the record's order.")
    retracted_works: list[str] = Field(description="Each retracted work in one line.")


class TrackReading(BaseModel):
    track: str = Field(description="scientist or engineer.")
    label: str = Field(description="'as a scientist' or 'as an engineer'.")
    score: int
    rests_on: list[Evidence] = Field(description="The strengths behind this number.")


class FrontierReading(BaseModel):
    score: int | None
    band: str
    track: str = Field(description="The track they fit, as words: 'as a scientist'.")
    scored: list[TrackReading]


class DossierReading(BaseModel):
    """What a dossier says, worded for a reader: the lines every surface shows the same way."""

    counted: str
    different_name: str = Field(
        description="A warning when the record's name no longer matches the one researched; else empty."
    )
    no_publications: str = Field(description="Why there is no published work to show, when there is none.")
    publications: PublicationsReading | None = None
    frontier: FrontierReading | None = None


def _publications(record: PublicationRecord) -> PublicationsReading:
    doubt = record.doubted
    whose = "that ORCID" if record.found_by != "claims" else "their claimed papers"
    if doubt:
        shown = f"the record found under {whose}"
    elif not record.top:
        shown = "published work"
    else:
        shown = record.standing.value
    return PublicationsReading(
        doubted=doubt,
        shown_as=shown,
        counted=record.counted,
        checked=record.checked,
        withdrawal=f"{record.withdrawal}, as the register has it." if record.retracted and record.withdrawal else "",
        reading_note=READING_NOTE,
        field_label=FIELD_LABEL,
        reads_as=READS_AS,
        chosen_heading=CHOSEN_HEADING.get(record.ranked_by, "Their work"),
        claims=[
            ClaimReading(
                said=CLAIM_SAID.get(one.outcome, one.outcome),
                tone=CLAIM_TONE.get(one.outcome, "plain"),
                described=one.described,
            )
            for one in record.claims
        ],
        works=[one.described for one in record.top],
        retracted_works=[
            " · ".join(part for part in (str(one.year or "undated"), one.title, one.venue) if part)
            for one in record.retracted_works
        ],
    )


def _frontier(fit: FrontierFit) -> FrontierReading:
    scored = [
        TrackReading(track=track.value, label=TRACK_LABELS[track.value], score=value, rests_on=fit.evidence_for(track))
        for track, value in ((Track.scientist, fit.as_scientist), (Track.engineer, fit.as_engineer))
        if value is not None
    ]
    return FrontierReading(
        score=fit.score, band=fit.band, track=TRACK_LABELS.get(fit.fits.value, fit.fits.value), scored=scored
    )


def reading(dossier: Dossier, candidate: Candidate) -> DossierReading:
    """The dossier's derived lines, for a client that shows it."""
    different = (
        f"This was researched as “{dossier.researched_as}”, and the record now reads “{candidate.display_name}”. "
        "The identity judgement below was made about the earlier name — worth re-running before you rely on it."
        if dossier.about_a_different_name(candidate.display_name)
        else ""
    )
    return DossierReading(
        counted=dossier.counted,
        different_name=different,
        no_publications="" if dossier.publications else why_no_publications(candidate, dossier),
        publications=_publications(dossier.publications) if dossier.publications else None,
        frontier=_frontier(dossier.frontier) if dossier.frontier and not dossier.frontier.unjudgeable else None,
    )
