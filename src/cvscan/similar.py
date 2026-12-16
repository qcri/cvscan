"""Candidates like this one.

A reviewer who has found somebody good wants the others like them, and "like" here is not textual
resemblance: two CVs written from the same Word template look far more alike than two careers do. So
nothing embeds the raw document. Each candidate gets a *profile card* -- what they do, what with, how
far along, in what sector -- built from the record cvscan already extracted and scored, and that is
what a vector is taken of.

The vector is not the whole answer either. Embeddings are good at the thing a recruiter cannot do by
keyword ("computational linguist" is "NLP researcher") and bad at the things a recruiter checks
first: whether the specific skill is there, whether the seniority is comparable, whether it is even
the same discipline. So the score is three parts, each with a reason a person can read:

- how close the profiles are in meaning (the vector),
- how much of the toolkit is literally shared (skills, exactly),
- and whether the shape of the career agrees (rung, field, stage).

Every part is reported, because a list of names with a number beside them is not something a
reviewer can act on, and "shares nine skills, one rung apart, same field" is.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from .models import ROLE_LABELS, Candidate, Discipline, Role, Sector
from .profiles import PROFILES

# The stored vector and its byte codec belong to the store; re-exported for existing imports.
from .store.records import Vector as Vector
from .store.records import pack as pack
from .store.records import unpack as unpack

logger = logging.getLogger(__name__)


class EmbeddingUnavailable(Exception):
    """Vectors cannot be computed here, with a sentence saying what would make them."""


#: The service cvscan asks for vectors: any OpenAI-shaped `/v1/embeddings` endpoint, and the model to
#: ask it for. Both are required and neither has a default -- a vector is only comparable with
#: vectors from the same model, so the choice is the deployment's to make once, deliberately. A
#: multilingual model matters if your CVs are not all in English.
ENDPOINT_ENV = "CVSCAN_EMBED_URL"
MODEL_ENV = "CVSCAN_EMBED_MODEL"
KEY_ENV = "CVSCAN_EMBED_API_KEY"
#: Texts per request. The profile cards are a few hundred tokens each, so this keeps a whole corpus
#: to a handful of calls without building a request the service will refuse.
BATCH = 16
TIMEOUT_SECONDS = 120.0


@dataclass(frozen=True, slots=True)
class Embedder:
    """Where vectors come from. A dataclass so a test can hand over a fake without a network."""

    endpoint: str = ""
    model: str = ""
    api_key: str = ""
    timeout: float = TIMEOUT_SECONDS

    @classmethod
    def from_env(cls) -> Embedder:
        return cls(
            endpoint=(os.environ.get(ENDPOINT_ENV) or "").strip(),
            model=(os.environ.get(MODEL_ENV) or "").strip(),
            api_key=os.environ.get(KEY_ENV) or "",
        )

    @property
    def configured(self) -> bool:
        """Whether there is a service and a model to ask: what is set up, not what is reachable."""
        return bool(self.endpoint and self.model)

    def why_not_ready(self) -> str:
        """The sentence to show when `configured` is False."""
        return f"no embedding service is configured; set {ENDPOINT_ENV} and {MODEL_ENV}"

    def __call__(self, texts: Sequence[str]) -> list[list[float]]:
        """The vectors for these texts, in order."""
        if not texts:
            return []
        if not self.configured:
            raise EmbeddingUnavailable(self.why_not_ready())
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH):
            vectors += self._batch(list(texts[start : start + BATCH]))
        return vectors

    def _batch(self, texts: list[str]) -> list[list[float]]:
        payload = json.dumps({"model": self.model, "input": texts}).encode()
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(self.endpoint, data=payload, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as reply:
                answered = json.load(reply)
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:200].decode(errors="replace")
            raise EmbeddingUnavailable(f"the embedding service returned {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise EmbeddingUnavailable(f"could not reach the embedding service at {self.endpoint}: {exc}") from exc
        # Ordered by the index the service assigns rather than by the order it answered in: an
        # OpenAI-shaped reply is allowed to come back out of order, and a batch reassembled by
        # position would give one candidate another's vector -- silently, and wrongly, for good.
        rows = sorted(answered.get("data", []), key=lambda one: one.get("index", 0))
        if [one.get("index", position) for position, one in enumerate(rows)] != list(range(len(rows))):
            raise EmbeddingUnavailable("the embedding service answered with indexes that are not one per text")
        # vLLM answers OpenAI-shaped, but names the vector field after the object it says it is.
        found = [one.get(one.get("object", "embedding"), one.get("embedding")) for one in rows]
        if len(found) != len(texts) or any(not vector for vector in found):
            raise EmbeddingUnavailable(f"the embedding service answered {len(found)} vectors for {len(texts)} texts")
        widths = {len(vector) for vector in found}
        if len(widths) > 1:
            raise EmbeddingUnavailable(f"the embedding service answered vectors of {sorted(widths)} dimensions")
        return [[float(value) for value in vector] for vector in found]


#: Roughly how long somebody has been working, as words rather than a number. An embedding has no
#: idea that 8 and 9 are close and 8 and 18 are not; it does know what "about a decade" means. The
#: numeric distance is scored separately, where arithmetic belongs.
def _stage(candidate: Candidate) -> str:
    years = candidate.years_experience
    if years < 2:
        return "just starting out"
    if years < 5:
        return "a few years in"
    if years < 9:
        return "mid-career"
    if years < 15:
        return "about a decade of experience"
    return "a long career, fifteen years or more"


def _research_note(candidate: Candidate) -> str:
    """What kind of researcher they are, if they are one at all."""
    published = candidate.cv.publications_count or 0
    h_index = candidate.effective_h_index
    if not published and h_index is None:
        return ""
    weight = "an established publication record" if (h_index or 0) >= 10 else "some published work"
    leading = " and has led teams" if candidate.leadership_years >= 3 else ""
    return f"Has {weight}{leading}."


#: How much of the analysis paragraph the card carries. Bounded so one unusually long record cannot
#: make a batch too big for a service with a smaller context than the default model's, which would
#: fail the whole batch rather than that one candidate.
ANALYSIS_IN_CARD = 1200
#: How many skills go into the card. Enough to describe a toolkit, few enough that the long tail of
#: a fifty-skill CV does not drown the ten that matter.
SKILLS_IN_CARD = 25


def profile_card(candidate: Candidate) -> str:
    """The text a candidate is embedded as: what they do, not what their CV looks like.

    Composed rather than extracted. A CV's own words are formatting, contact details, section
    headings and a personal statement written to a template; what makes two people alike is the
    discipline, the toolkit, the seniority and the sector, and cvscan already holds all four as
    structured fields plus an analysis paragraph it wrote itself.

    Employers appear as their *sector* and not by name: for "another one like this", where somebody
    worked is mostly incidental, while what the place does is the signal. The name is kept for the
    explanation instead, where a reviewer can weigh it.
    """
    cv = candidate.cv
    current = next((role for role in cv.experience if role.is_current), None) or (
        cv.experience[0] if cv.experience else None
    )
    disciplines = _named({entry.discipline for entry in cv.education if entry.discipline})
    sectors = _named({role.sector for role in cv.experience if role.sector})
    fits = " or ".join(ROLE_LABELS[role] for role in candidate.fits_roles)
    degree = candidate.best_degree_level.value if candidate.best_degree_level else "no degree recorded"
    lines = [
        f"Role: {current.title}" if current and current.title else "Role: not stated",
        f"Fits: {fits}" if fits else "Fits: no open position",
        f"Field: {disciplines}" if disciplines else "",
        f"Sector: {sectors}" if sectors else "",
        f"Stage: {_stage(candidate)}, highest degree {degree}",
        f"Skills: {', '.join(cv.skills[:SKILLS_IN_CARD])}" if cv.skills else "",
        f"Languages: {', '.join(cv.languages[:8])}" if cv.languages else "",
        _research_note(candidate),
        # cvscan's own reading of the CV: one paragraph, already comparable across candidates,
        # already free of the document's formatting.
        (cv.analysis or cv.headline or "")[:ANALYSIS_IN_CARD],
    ]
    return "\n".join(line for line in lines if line)


def _named(values: Iterable[object]) -> str:
    """Enum values as the words they stand for, in a stable order."""
    spelled = sorted(str(getattr(value, "value", value)).replace("_", " ") for value in values)
    return ", ".join(spelled)


def card_hash(text: str, model: str, endpoint: str = "") -> str:
    """What a stored vector was computed from, so a changed record is noticed and nothing else is.

    The model is part of it, and so is the service that served it: vectors from two models do not
    live in the same space, and neither do two deployments that answer to the same model name -- a
    model upgraded in place behind one URL is a different space wearing the old name. Comparing
    across either would return confident nonsense.
    """
    return hashlib.sha256(f"{model}\n{endpoint}\n{text}".encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Reason:
    """One thing two candidates have in common, and how much of the score it is."""

    kind: str
    detail: str
    weight: float


@dataclass(frozen=True, slots=True)
class Match:
    """One candidate like the one asked about."""

    candidate: Candidate
    score: float
    meaning: float
    shared_skills: list[str]
    reasons: list[Reason] = field(default_factory=list)

    @property
    def weak(self) -> bool:
        """Whether this is the closest thing in the store rather than a candidate genuinely like it."""
        return self.score < WEAK_MATCH

    @property
    def why(self) -> str:
        """The reasons as one line, for a surface with room for a sentence."""
        return " · ".join(one.detail for one in self.reasons) or "similar profile"


#: Below this, the closest thing in the store is not much like the candidate at all. A ranked list
#: always has a first row; saying "these are similar" about a corpus that holds nobody similar is how
#: a reviewer ends up reading four engineers because they asked about a linguist.
WEAK_MATCH = 0.45
#: What the three parts of the score are worth. Meaning leads because it is the part a keyword search
#: cannot do at all; the toolkit is next because it is what a reviewer checks first; the shape of the
#: career is a tiebreak rather than a driver -- two people at the same rung in different fields are
#: not alike, and the vector already knows that.
WEIGHTS = {"meaning": 0.60, "skills": 0.25, "shape": 0.15}
#: Skills so common in this corpus that sharing them says nothing. Not a stop-list of technologies --
#: it is computed from the corpus itself, so it adapts to whatever a store happens to hold.
COMMON_SKILL_SHARE = 0.30


def shared_skills(one: Candidate, other: Candidate, *, commonplace: frozenset[str] = frozenset()) -> list[str]:
    """The skills both name, in the order the first candidate lists them, minus the ubiquitous ones.

    A shared "Microsoft Office" in a corpus where four in five CVs claim it is not evidence of
    anything; a shared "Kubernetes" in the same corpus is. Which is which depends on the corpus, so
    the caller passes in what it found there.
    """
    theirs = {skill.casefold() for skill in other.cv.skills}
    return [skill for skill in one.cv.skills if skill.casefold() in theirs and skill.casefold() not in commonplace]


def commonplace_skills(candidates: Sequence[Candidate], share: float = COMMON_SKILL_SHARE) -> frozenset[str]:
    """Skills that too many candidates here claim for sharing one to mean anything."""
    if len(candidates) < 10:  # too few to tell a commonplace skill from a coincidence
        return frozenset()
    seen: dict[str, int] = {}
    for candidate in candidates:
        for skill in {one.casefold() for one in candidate.cv.skills}:
            seen[skill] = seen.get(skill, 0) + 1
    ceiling = max(int(len(candidates) * share), 2)
    return frozenset(skill for skill, count in seen.items() if count > ceiling)


#: Years apart that still count as the same stage of a career, and years apart that plainly do not.
CLOSE_YEARS = 3.0
A_CAREER_APART = 12.0


def _shape(one: Candidate, other: Candidate) -> tuple[float, list[Reason]]:
    """How far the two careers agree in shape, and why -- rung, field, stage, degree."""
    reasons: list[Reason] = []
    score = 0.0
    if shared := [role for role in one.fits_roles if role in set(other.fits_roles)]:
        score += 0.4
        reasons.append(Reason("rung", f"both fit {ROLE_LABELS[shared[0]]}", 0.4))
    elif _rung_distance(one, other) == 1:
        score += 0.2
        reasons.append(Reason("rung", "one rung apart on the same ladder", 0.2))
    if fields := _shared_disciplines(one, other):
        score += 0.3
        reasons.append(Reason("field", f"both studied {_named(fields)}", 0.3))
    elif sectors := _shared_sectors(one, other):
        # Two self-taught engineers with business degrees and the same decade of Kubernetes are the
        # same kind of professional; crediting only what somebody studied would say they are not,
        # and would advantage a computing graduate with thin experience over both of them.
        score += 0.2
        reasons.append(Reason("field", f"both work in {_named(sectors)}", 0.2))
    gap = abs(one.years_experience - other.years_experience)
    if gap <= CLOSE_YEARS:
        score += 0.2
        reasons.append(Reason("stage", f"{one.years_experience:.0f} and {other.years_experience:.0f} years", 0.2))
    elif gap >= A_CAREER_APART:
        # Rewarding closeness without penalising distance made seniority invisible: a graduate of
        # three years and a professor of twenty-four share a field and a toolkit, and would sit
        # beside each other with nothing to say they are twenty years apart.
        score -= 0.25
        reasons.append(Reason("stage", f"{one.years_experience:.0f} against {other.years_experience:.0f} years", -0.25))
    if one.best_degree_level and one.best_degree_level is other.best_degree_level:
        score += 0.1
        reasons.append(Reason("degree", f"both hold a {one.best_degree_level.value}", 0.1))
    return max(min(score, 1.0), -1.0), reasons


#: Two rungs are a step apart only on the same ladder. Flattening both tracks into one numbering put
#: the first rung of each at position zero, which made a Research Assistant and a Scientist read as
#: the same rung -- they are the first step of two different careers, not one.
INCOMPARABLE = 99


def _rung_distance(one: Candidate, other: Candidate) -> int:
    """How many steps apart these two are, on a ladder they both stand on."""
    steps = []
    for ladder in PROFILES.ladders:
        places = {Role(position.id): step for step, position in enumerate(ladder.positions)}
        mine = [places[role] for role in one.fits_roles if role in places]
        theirs = [places[role] for role in other.fits_roles if role in places]
        steps += [abs(a - b) for a in mine for b in theirs]
    return min(steps, default=INCOMPARABLE)


def _shared_sectors(one: Candidate, other: Candidate) -> set[Sector]:
    """Sectors both have actually worked in."""
    mine = {role.sector for role in one.cv.experience if role.sector}
    theirs = {role.sector for role in other.cv.experience if role.sector}
    return mine & theirs


def _shared_disciplines(one: Candidate, other: Candidate) -> set[Discipline]:
    mine = {entry.discipline for entry in one.cv.education if entry.discipline}
    theirs = {entry.discipline for entry in other.cv.education if entry.discipline}
    return mine & theirs


def cosine(one: Sequence[float], other: Sequence[float]) -> float:
    """Cosine similarity, computed without numpy so the module stands on its own for one pair."""
    if len(one) != len(other):
        return 0.0
    dot = sum(a * b for a, b in zip(one, other, strict=True))
    left = sum(a * a for a in one) ** 0.5
    right = sum(b * b for b in other) ** 0.5
    return dot / (left * right) if left and right else 0.0


def _meanings(subject_id: str, ids: Sequence[str], vectors: Mapping[str, Sequence[float]]) -> dict[str, float]:
    """Cosine of the subject against everybody, in one pass.

    numpy because a Python loop over a few thousand vectors of a few thousand dimensions is the one
    part of this that stops being instant. Only vectors of the subject's own width take part: a
    store part-way through a change of model holds two spaces at once, and a number computed across
    them would be meaningless rather than small.
    """
    import numpy

    mine = vectors.get(subject_id)
    if not mine:
        return {}
    width = len(mine)
    comparable = [one for one in ids if one in vectors and len(vectors[one]) == width]
    if not comparable:
        return {}
    matrix = numpy.asarray([vectors[one] for one in comparable], dtype=numpy.float32)
    subject = numpy.asarray(mine, dtype=numpy.float32)
    norms = numpy.linalg.norm(matrix, axis=1) * numpy.linalg.norm(subject)
    with numpy.errstate(invalid="ignore", divide="ignore"):
        scores = numpy.where(norms > 0, matrix @ subject / norms, 0.0)
    return dict(zip(comparable, (float(one) for one in scores), strict=True))


def rank(
    subject: Candidate,
    others: Sequence[Candidate],
    vectors: Mapping[str, Sequence[float]],
    *,
    limit: int = 8,
    commonplace: frozenset[str] | None = None,
) -> list[Match]:
    """The candidates most like `subject`, best first, each with the reasons behind its place.

    Scored on all three parts even when a vector is missing for one side: a store that has not
    finished embedding should still answer, with the toolkit and the shape of the career carrying
    the weight, rather than leaving a reviewer with nothing.
    """
    everyday = commonplace if commonplace is not None else commonplace_skills([subject, *others])
    meanings = _meanings(subject.id, [one.id for one in others], vectors)
    matches: list[Match] = []
    for other in others:
        if other.id == subject.id:
            continue
        meaning = meanings.get(other.id, 0.0)
        skills = shared_skills(subject, other, commonplace=everyday)
        # Saturating rather than linear: the difference between sharing one skill and five is what
        # matters, and between fifteen and twenty is not.
        toolkit = min(len(skills) / 8.0, 1.0)
        shape, reasons = _shape(subject, other)
        score = WEIGHTS["meaning"] * meaning + WEIGHTS["skills"] * toolkit + WEIGHTS["shape"] * shape
        told = list(reasons)
        if skills:
            told.insert(0, Reason("skills", f"{len(skills)} shared skills: {', '.join(skills[:5])}", toolkit))
        matches.append(Match(other, round(score, 4), round(meaning, 4), skills, told))
    matches.sort(key=lambda match: match.score, reverse=True)
    return matches[:limit]


def stamp() -> str:
    """An ISO timestamp, as every stored time in cvscan is written."""
    return datetime.now(UTC).isoformat()


#: Takes profile cards and returns vectors. `Embedder` is the live one; tests pass their own.
Vectorise = Callable[[Sequence[str]], list[list[float]]]


def needs_embedding(
    candidates: Sequence[Candidate],
    stored: dict[str, Vector],
    *,
    model: str,
    endpoint: str = "",
) -> list[tuple[Candidate, str, str]]:
    """Whoever still owes a vector, with the card to embed and the hash to store it under.

    A candidate needs one when they have none, when the record has changed under it, or when it was
    computed by a different model -- vectors from two models are not comparable, and mixing them
    would return confident nonsense.

    Separate from `vectors_for` because a surface that reports what a corpus still owes has to ask
    exactly the question the embedder answers, and a second copy of the rule would drift from this
    one: it would report a corpus fully embedded while every search re-embedded it.
    """
    wanted: list[tuple[Candidate, str, str]] = []
    for candidate in candidates:
        card = profile_card(candidate)
        digest = card_hash(card, model, endpoint)
        held = stored.get(candidate.id)
        if held is None or held.text_hash != digest or held.model != model:
            wanted.append((candidate, card, digest))
    return wanted


def vectors_for(
    candidates: Sequence[Candidate],
    stored: dict[str, Vector],
    embed: Vectorise,
    *,
    model: str,
    endpoint: str = "",
    on_progress: Callable[[int, int], None] | None = None,
) -> list[Vector]:
    """Vectors for whoever needs one, and nobody else.

    A candidate needs one when they have none, when the record has changed under it, or when it was
    computed by a different model -- vectors from two models are not comparable, and mixing them
    would return confident nonsense. Everyone else's is returned untouched, which is what makes
    this cheap to call before every search.
    """
    wanted = needs_embedding(candidates, stored, model=model, endpoint=endpoint)
    if not wanted:
        return []
    fresh: list[Vector] = []
    for start in range(0, len(wanted), BATCH):
        chunk = wanted[start : start + BATCH]
        for (candidate, _, digest), values in zip(chunk, embed([card for _, card, _ in chunk]), strict=True):
            fresh.append(Vector(candidate.id, model, digest, values, stamp()))
        if on_progress:
            on_progress(min(start + BATCH, len(wanted)), len(wanted))
    return fresh
