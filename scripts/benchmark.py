"""Extraction accuracy by model: extract synthetic CVs and compare selected fields with a reference.

Each CV is a PDF with a hand-checked reference extraction beside it (`<name>.pdf.cv.json`). The
script extracts every CV with each model, `--runs` times, compares the result with the reference
on the fields it scores, and writes `results.json` and `results.md`. See docs/benchmark.md for the
method, the fields compared and what each number means.

    # one command: every CV, three runs, each model named
    uv run python scripts/benchmark.py --model azure-openai=gpt-6.1-sol --model foundry=claude-opus-5

    # recompute the tables from the saved extractions, without calling a model
    uv run python scripts/benchmark.py --report-only

A model is `provider=model`, the provider being one of cvscan's (`openai`, `anthropic`, `foundry`,
`azure-openai`) and configured by the usual environment variables (docs/configuration.md). An
optional `@label` names its column: `openai=gemini-3.1-pro-preview@gemini-pro`.

The matching is deliberately strict and mechanical -- normalised strings, an explicit alias list,
exact dates -- so that a wrong answer shows up as one. No model judges another model's output.
Only synthetic CVs: never point this at real candidates' documents.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from functools import cache, partial
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from cvscan.extract import (
    DEFAULT_EFFORT,
    SCANNED_INSTRUCTION,
    SYSTEM_PROMPT,
    USER_INSTRUCTION,
    ExtractionError,
    LLMExtractor,
)
from cvscan.llm import DEFAULT_MAX_TOKENS, LLM, Adapter, Call, LLMError, Provider, Reply, build_adapter, build_llm
from cvscan.models import Education, ExperienceItem, ExtractedCV, is_ongoing
from cvscan.pdf import read_pdf
from cvscan.rankings import bundled_aliases, normalize
from cvscan.scoring import Scorer, education_score, experience_score, net_years_of_experience

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CORPORA = (ROOT / "samples", ROOT / "benchmarks" / "cvs")
DEFAULT_OUT = ROOT / "benchmarks" / "results"
ALIASES_PATH = ROOT / "benchmarks" / "aliases.json"
#: Years and scores are measured against this date, so a rerun next year reproduces today's table.
SCORED_AS_OF = date(2026, 12, 1)
REFERENCE_SUFFIX = ".cv.json"

# ----------------------------------------------------------------------------- normalisation

#: Abbreviations expanded word by word before names are compared. Short and unambiguous only:
#: "Eng" could be engineer or engineering, so it is not here.
ABBREVIATIONS = {
    "sr": "senior",
    "snr": "senior",
    "jr": "junior",
    "univ": "university",
    "uni": "university",
    "inst": "institute",
    "intl": "international",
    "dept": "department",
    "mgr": "manager",
    "assoc": "associate",
    "asst": "assistant",
    "dr": "doctor",
    "st": "saint",
}
#: Legal-form suffixes that say nothing about which organisation it is, dropped from the end of an
#: employer's name only.
LEGAL_FORMS = frozenset(
    {"ltd", "limited", "inc", "llc", "plc", "gmbh", "ag", "sa", "sas", "sarl", "bv", "as", "asa", "co", "corp"}
)
#: A parenthesised aside on an organisation's name -- "(NTNU)" -- dropped before it is compared.
_ASIDE = re.compile(r"\([^)]*\)")
NAME_KINDS = ("institution", "employer", "title")


def name_key(value: str | None, kind: str = "institution") -> str:
    """A name folded for comparison: no accents, case or punctuation, abbreviations expanded.

    Built on the ranking table's own `normalize`: "Institut Spécialisé" and "Institut Specialise"
    are one name. Per kind:

    - institution and employer: a parenthesised aside is dropped, so "Norwegian University of
      Science and Technology (NTNU)" is the name without its acronym; an employer also loses a
      trailing legal form ("Havelsoft AG" is "Havelsoft");
    - title: nothing is dropped, and `+` and `#` are kept, so "C++ Developer" is not "C#
      Developer" and "Engineer (Backend)" is not "Engineer (Frontend)".
    """
    if not value:
        return ""
    if kind == "title":
        kept = "+#"
    else:
        value, kept = _ASIDE.sub(" ", value), ""
    folded = "".join(ch if ch.isalnum() or ch in kept else " " for ch in normalize(value))
    words = [ABBREVIATIONS.get(word, word) for word in folded.split()]
    if words and words[0] == "the":
        words = words[1:]
    if kind == "employer":
        while len(words) > 1 and words[-1] in LEGAL_FORMS:
            words.pop()
    return " ".join(words)


def skill_key(value: str) -> str:
    """A skill folded for comparison: "Node.js", "NodeJS" and "node js" are one skill; "C" and "C++" are not."""
    decomposed = unicodedata.normalize("NFKD", value)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()
    return "".join(ch for ch in stripped if ch.isalnum() or ch in "+#")


def date_key(value: str | None, *, ongoing: bool = False) -> str | None:
    """A role date as compared: `YYYY-MM` or `YYYY` as written, `present` for an ongoing marker.

    `ongoing` (the role's `is_current` flag) stands in only for a missing end date: a real date
    is kept as written, so an end of 2020-01 on a role flagged current is not read as `present`.
    """
    if is_ongoing(value) or (value is None and ongoing):
        return "present"
    if value is None:
        return None
    return value.strip()


@dataclass(frozen=True, slots=True)
class Aliases:
    """Names that mean the same thing, per kind, as folded keys: each maps to one canonical key.

    Institutions also take cvscan's curated university aliases ("MIT", "ETH Zurich"), exactly --
    never fuzzily, because a fuzzy match is how a wrong institution gets counted as right.
    """

    institution: dict[str, str] = field(default_factory=dict)
    employer: dict[str, str] = field(default_factory=dict)
    title: dict[str, str] = field(default_factory=dict)
    skill: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = ALIASES_PATH, *, universities: bool = True) -> Aliases:
        raw: dict[str, dict[str, list[str]]] = json.loads(path.read_text(encoding="utf-8")) if path else {}
        kinds: dict[str, dict[str, str]] = {"institution": {}, "employer": {}, "title": {}, "skill": {}}
        keys: dict[str, Callable[[str], str]] = {kind: partial(name_key, kind=kind) for kind in NAME_KINDS}
        keys["skill"] = skill_key
        if universities:
            # An alias two universities share ("NTNU" is in Norway and in Taiwan) resolves to neither.
            claimed: dict[str, set[str]] = {}
            for uni in bundled_aliases():
                for alias in uni.aliases:
                    claimed.setdefault(name_key(alias, "institution"), set()).add(name_key(uni.name, "institution"))
            kinds["institution"] = {alias: names.pop() for alias, names in claimed.items() if len(names) == 1}
        for kind, groups in raw.items():
            if kind.startswith("_"):
                continue  # a comment
            for canonical, variants in groups.items():
                for variant in variants:
                    kinds[kind][keys[kind](variant)] = keys[kind](canonical)
        return cls(**kinds)

    def canonical(self, kind: str, key: str) -> str:
        table: dict[str, str] = getattr(self, kind)
        return table.get(key, key)


NO_ALIASES = Aliases()


def same_name(kind: str, left: str | None, right: str | None, aliases: Aliases) -> bool:
    """Whether two names agree once folded and resolved through the alias list. Two blanks agree."""
    return aliases.canonical(kind, name_key(left, kind)) == aliases.canonical(kind, name_key(right, kind))


# ----------------------------------------------------------------------------- entry matching


@dataclass(frozen=True, slots=True)
class EntryFields:
    """Which fields of one aligned pair (reference entry, extracted entry) were right."""

    fields: dict[str, bool]

    @property
    def all_right(self) -> bool:
        return all(self.fields.values())


@dataclass(frozen=True, slots=True)
class EntryScore:
    """Entries of one kind on one CV: how many each side had, and how the aligned pairs fared."""

    reference: int
    extracted: int
    pairs: list[EntryFields]

    @property
    def correct(self) -> int:
        """Pairs with every compared field right: the true positives of precision and recall."""
        return sum(pair.all_right for pair in self.pairs)


def education_fields(ref: Education, got: Education, aliases: Aliases) -> dict[str, bool]:
    return {
        "institution": same_name("institution", ref.institution, got.institution, aliases),
        "degree_level": ref.degree_level == got.degree_level,
        "dates": (ref.start_year, ref.end_year) == (got.start_year, got.end_year),
        # Finished or still in progress, a degree or not ("expected 2027"; a bootcamp).
        "status": (ref.in_progress, ref.conferred_degree) == (got.in_progress, got.conferred_degree),
    }


def experience_fields(ref: ExperienceItem, got: ExperienceItem, aliases: Aliases) -> dict[str, bool]:
    return {
        "employer": same_name("employer", ref.employer, got.employer, aliases),
        "title": same_name("title", ref.title, got.title, aliases),
        "dates": _role_dates(ref) == _role_dates(got),
    }


def _role_dates(role: ExperienceItem) -> tuple[str | None, str | None, bool]:
    """Start, end and whether the role is flagged current: a contradiction between the last two is an error."""
    end = date_key(role.end, ongoing=role.is_current)
    return date_key(role.start), end, role.is_current or end == "present"


def align[Entry](
    reference: Sequence[Entry],
    extracted: Sequence[Entry],
    compare: Callable[[Entry, Entry], dict[str, bool]],
    *,
    anchor: str,
) -> list[tuple[int, int, dict[str, bool]]]:
    """Pair reference entries with extracted ones, one to one, as well as they can be paired.

    A pair is only allowed when its `anchor` field (institution, employer) agrees, or when every
    other field does -- so a role at the right employer with the wrong title is paired and its title
    counted wrong, while two unrelated roles are never paired to manufacture a match. Among the
    allowed pairings the one chosen maximises, in order: fully correct pairs, then pairs, then
    agreeing fields. It is found exactly (not greedily), and ties between equally good pairings are
    broken by a fixed order of the entries' content, so the result does not depend on the order
    either side lists its entries. Entries left unpaired count against recall (reference) or
    precision (extracted).
    """
    # Entries are visited in a fixed order of their content, so that among equally good pairings
    # the same one is chosen however either side happened to list its entries.
    ref_order = sorted(range(len(reference)), key=lambda i: _content(reference[i]))
    got_order = sorted(range(len(extracted)), key=lambda j: _content(extracted[j]))
    reference = [reference[i] for i in ref_order]
    extracted = [extracted[j] for j in got_order]
    allowed: dict[tuple[int, int], dict[str, bool]] = {}
    for i, ref in enumerate(reference):
        for j, got in enumerate(extracted):
            fields = compare(ref, got)
            others = [ok for name, ok in fields.items() if name != anchor]
            if fields[anchor] or all(others):
                allowed[(i, j)] = fields

    @cache
    def best(i: int, used: int) -> tuple[tuple[int, int, int], tuple[tuple[int, int], ...]]:
        """The best pairing of reference entries i.. with the extracted entries not in `used`."""
        if i == len(reference):
            return (0, 0, 0), ()
        choice = best(i + 1, used)  # leave reference entry i unpaired
        for j in range(len(extracted)):
            fields = allowed.get((i, j))
            if fields is None or used & (1 << j):
                continue
            (correct, pairs, agree), rest = best(i + 1, used | (1 << j))
            value = (correct + all(fields.values()), pairs + 1, agree + sum(fields.values()))
            if value > choice[0]:
                choice = (value, ((i, j), *rest))
        return choice

    _, chosen = best(0, 0)
    return sorted(((ref_order[i], got_order[j], allowed[(i, j)]) for i, j in chosen), key=lambda p: p[:2])


def _content(entry: object) -> str:
    return entry.model_dump_json() if isinstance(entry, BaseModel) else repr(entry)


# ----------------------------------------------------------------------------- one CV


@dataclass(frozen=True, slots=True)
class CvScore:
    """One extraction of one CV compared with its reference."""

    name: bool
    email: bool
    phone: bool
    education: EntryScore
    experience: EntryScore
    skills_reference: int
    skills_extracted: int
    skills_correct: int
    seniority_pairs: int
    seniority_right: int
    years_error: float
    education_score_error: float
    experience_score_error: float


def phone_key(value: str | None) -> str:
    return "".join(ch for ch in value or "" if ch.isdigit())


def text_key(value: str | None) -> str:
    return " ".join((value or "").casefold().split())


def compare(reference: ExtractedCV, extracted: ExtractedCV, aliases: Aliases, *, today: date = SCORED_AS_OF) -> CvScore:
    """Compare one extraction with its reference, field by field."""
    edu_pairs = align(
        reference.education, extracted.education, lambda r, g: education_fields(r, g, aliases), anchor="institution"
    )
    exp_pairs = align(
        reference.experience, extracted.experience, lambda r, g: experience_fields(r, g, aliases), anchor="employer"
    )
    ref_skills = {aliases.canonical("skill", skill_key(s)) for s in reference.skills if skill_key(s)}
    got_skills = {aliases.canonical("skill", skill_key(s)) for s in extracted.skills if skill_key(s)}
    return CvScore(
        name=bool(reference.full_name) and text_key(reference.full_name) == text_key(extracted.full_name),
        email=text_key(reference.email) == text_key(extracted.email),
        phone=phone_key(reference.phone) == phone_key(extracted.phone),
        education=EntryScore(
            len(reference.education), len(extracted.education), [EntryFields(f) for _, _, f in edu_pairs]
        ),
        experience=EntryScore(
            len(reference.experience), len(extracted.experience), [EntryFields(f) for _, _, f in exp_pairs]
        ),
        skills_reference=len(ref_skills),
        skills_extracted=len(got_skills),
        skills_correct=len(ref_skills & got_skills),
        seniority_pairs=len(exp_pairs),
        seniority_right=sum(
            reference.experience[i].seniority == extracted.experience[j].seniority for i, j, _ in exp_pairs
        ),
        years_error=abs(
            net_years_of_experience(reference, today=today) - net_years_of_experience(extracted, today=today)
        ),
        education_score_error=abs(_education_total(reference) - _education_total(extracted)),
        experience_score_error=abs(
            experience_score(reference, today=today).total - experience_score(extracted, today=today).total
        ),
    )


_SCORER = Scorer(today=SCORED_AS_OF)


def _education_total(cv: ExtractedCV) -> float:
    return education_score(cv, _SCORER.match_institutions(cv)).total


# ----------------------------------------------------------------------------- aggregation


def ratio(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def run_metrics(scores: Sequence[CvScore]) -> dict[str, float | None]:
    """Corpus-level numbers for one run: micro-averaged precision and recall, mean absolute errors."""
    n = len(scores)

    def total(get: Callable[[CvScore], float]) -> float:
        return float(sum(get(s) for s in scores))

    metrics: dict[str, float | None] = {
        "name_exact": ratio(total(lambda s: s.name), n),
        "email_exact": ratio(total(lambda s: s.email), n),
        "phone_exact": ratio(total(lambda s: s.phone), n),
    }
    for kind, fields in (
        ("education", ("institution", "degree_level", "dates", "status")),
        ("experience", ("employer", "title", "dates")),
    ):
        entries = [getattr(s, kind) for s in scores]
        correct = sum(e.correct for e in entries)
        metrics[f"{kind}_precision"] = ratio(correct, sum(e.extracted for e in entries))
        metrics[f"{kind}_recall"] = ratio(correct, sum(e.reference for e in entries))
        pairs = [pair for e in entries for pair in e.pairs]
        for name in fields:
            metrics[f"{kind}_{name}_accuracy"] = ratio(sum(p.fields[name] for p in pairs), len(pairs))
    metrics["skills_precision"] = ratio(total(lambda s: s.skills_correct), total(lambda s: s.skills_extracted))
    metrics["skills_recall"] = ratio(total(lambda s: s.skills_correct), total(lambda s: s.skills_reference))
    metrics["seniority_agreement"] = ratio(total(lambda s: s.seniority_right), total(lambda s: s.seniority_pairs))
    metrics["years_mae"] = ratio(total(lambda s: s.years_error), n)
    metrics["education_score_mae"] = ratio(total(lambda s: s.education_score_error), n)
    metrics["experience_score_mae"] = ratio(total(lambda s: s.experience_score_error), n)
    return metrics


def spread(values: Iterable[float | None]) -> dict[str, float | None]:
    """Mean and sample standard deviation over runs, ignoring runs where the metric is undefined."""
    present = [v for v in values if v is not None]
    if not present:
        return {"mean": None, "sd": None, "runs": 0}
    return {
        "mean": statistics.fmean(present),
        "sd": statistics.stdev(present) if len(present) > 1 else None,
        "runs": len(present),
    }


# ----------------------------------------------------------------------------- the corpus


@dataclass(frozen=True, slots=True)
class BenchCv:
    pdf: Path
    reference: ExtractedCV
    #: False for an image-only PDF: a text-only provider cannot read it at all.
    has_text: bool
    sha256: str

    @property
    def slug(self) -> str:
        return self.pdf.stem


def corpus(directories: Sequence[Path]) -> list[BenchCv]:
    """Every PDF with a reference beside it, in a stable order. A PDF without one is an error."""
    found: list[BenchCv] = []
    for directory in directories:
        for pdf in sorted(directory.glob("*.pdf")):
            reference = pdf.with_suffix(pdf.suffix + REFERENCE_SUFFIX)
            if not reference.is_file():
                raise SystemExit(f"{pdf}: no reference {reference.name} beside it")
            document = read_pdf(pdf)
            found.append(
                BenchCv(
                    pdf=pdf,
                    reference=ExtractedCV.model_validate_json(reference.read_text(encoding="utf-8")),
                    has_text=document.has_text_layer,
                    sha256=document.sha256,
                )
            )
    slugs = [cv.slug for cv in found]
    if len(set(slugs)) != len(slugs):
        raise SystemExit("two benchmark CVs share a file name; names must be unique across directories")
    return found


# ----------------------------------------------------------------------------- running a model


@dataclass(frozen=True, slots=True)
class ModelSpec:
    provider: str
    model: str
    label: str

    @classmethod
    def parse(cls, text: str) -> ModelSpec:
        spec, _, label = text.partition("@")
        provider, sep, model = spec.partition("=")
        if not sep or not provider or not model:
            raise argparse.ArgumentTypeError(f"{text!r}: expected provider=model[@label]")
        Provider(provider)  # an unknown provider fails here, before any model is called
        return cls(provider=provider, model=model, label=label or model)


@dataclass(slots=True)
class Metered:
    """An adapter that adds up the tokens its replies report. One per extraction."""

    inner: Adapter
    input_tokens: int = 0
    output_tokens: int = 0
    counted: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def endpoint(self) -> str:
        return self.inner.endpoint

    @property
    def reads_pdf(self) -> bool:
        return self.inner.reads_pdf

    @property
    def schema_enforcement(self) -> Any:
        return self.inner.schema_enforcement

    @property
    def credential_hint(self) -> str:
        return self.inner.credential_hint

    def send(self, call: Call) -> Reply:
        reply = self.inner.send(call)
        if reply.usage is not None:
            with self._lock:
                self.input_tokens += reply.usage[0]
                self.output_tokens += reply.usage[1]
                self.counted = True
        return reply


#: Builds the adapter for a provider. Replaced in tests by one that answers without a network.
AdapterFactory = Callable[[ModelSpec], Adapter]


def real_adapter(spec: ModelSpec) -> Adapter:
    return build_adapter(Provider(spec.provider))


#: What the extraction was asked: a saved result made under another prompt or schema is stale.
PROMPT_SHA256 = hashlib.sha256(
    "\n".join(
        [
            SYSTEM_PROMPT,
            USER_INSTRUCTION,
            SCANNED_INSTRUCTION,
            json.dumps(ExtractedCV.model_json_schema(), sort_keys=True),
        ]
    ).encode()
).hexdigest()


def endpoint_id(endpoint: str) -> str:
    """Which endpoint served a model, as a hash: two gateways can serve models of one name, but
    their URLs are deployment details that do not belong in a published result."""
    return hashlib.sha256(endpoint.encode()).hexdigest()[:16]


def provenance(spec: ModelSpec, cv: BenchCv, *, endpoint: str, effort: str, max_tokens: int | None) -> dict[str, Any]:
    """Everything a saved extraction depends on. A saved result is reused only if all of it still holds."""
    return {
        "provider": spec.provider,
        "model": spec.model,
        "endpoint": endpoint_id(endpoint),
        "effort": effort,
        "max_tokens": max_tokens or DEFAULT_MAX_TOKENS,
        "pdf_sha256": cv.sha256,
        "prompt_sha256": PROMPT_SHA256,
    }


#: The fields that make a column one model: every record under a label must agree on them.
SETUP_FIELDS = ("provider", "model", "endpoint", "effort", "max_tokens")


def extract_one(
    spec: ModelSpec, cv: BenchCv, *, make_adapter: AdapterFactory, effort: str, max_tokens: int | None
) -> dict[str, Any]:
    """Extract one CV once. Never raises: a failure is a result, recorded with what it said.

    Time and tokens are recorded for a failure too: a model that fails slowly has still spent them.
    """
    adapter = make_adapter(spec)
    record: dict[str, Any] = {
        "cv": cv.slug,
        "model": spec.label,
        "config": provenance(spec, cv, endpoint=adapter.endpoint, effort=effort, max_tokens=max_tokens),
        "extraction": None,
        "error": None,
        "usage": None,
    }
    started = time.perf_counter()
    metered: Metered | None = None
    try:
        metered = Metered(adapter)
        llm = LLM(adapter=metered, model=spec.model)
        extractor = LLMExtractor(llm=llm, effort=effort, **({"max_tokens": max_tokens} if max_tokens else {}))
        record["extraction"] = extractor.extract(read_pdf(cv.pdf)).model_dump(mode="json")
    except (ExtractionError, LLMError) as exc:
        record["error"] = str(exc)[:500]
    finally:
        record["seconds"] = round(time.perf_counter() - started, 2)
        if metered is not None and metered.counted:
            record["usage"] = {"input_tokens": metered.input_tokens, "output_tokens": metered.output_tokens}
    return record


def safe_label(label: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in label)


def raw_path(out: Path, spec_label: str, run: int, slug: str) -> Path:
    return out / "raw" / safe_label(spec_label) / f"run{run}" / f"{slug}.json"


def is_current(record: dict[str, Any], cv: BenchCv) -> bool:
    """Whether a saved extraction was made from this PDF with this prompt and schema."""
    config = record.get("config") or {}
    return config.get("pdf_sha256") == cv.sha256 and config.get("prompt_sha256") == PROMPT_SHA256


def run_model(
    spec: ModelSpec,
    cvs: Sequence[BenchCv],
    *,
    runs: int,
    out: Path,
    workers: int,
    make_adapter: AdapterFactory,
    effort: str,
    max_tokens: int | None,
    fresh: bool,
    log: Callable[[str], None],
) -> None:
    """Extract every CV `runs` times, saving each result as it lands. Saved results are reused unless `fresh`."""
    jobs = []
    for run in range(1, runs + 1):
        for cv in cvs:
            path = raw_path(out, spec.label, run, cv.slug)
            if path.exists() and not fresh:
                saved = json.loads(path.read_text(encoding="utf-8"))
                wanted = provenance(
                    spec, cv, endpoint=make_adapter(spec).endpoint, effort=effort, max_tokens=max_tokens
                )
                saved_config = saved.get("config") or {}
                if saved_config == wanted:
                    continue
                if [saved_config.get(name) for name in SETUP_FIELDS] != [wanted[name] for name in SETUP_FIELDS]:
                    raise SystemExit(
                        f"{path} was made by another model, endpoint or setting "
                        f"({saved_config.get('provider')}={saved_config.get('model')}): give this one its own "
                        f"@label, or pass --fresh to replace every run"
                    )
                # The same setup, but the PDF or the prompt changed since: extract it again.
            jobs.append((run, cv, path))

    def work(job: tuple[int, BenchCv, Path]) -> None:
        run, cv, path = job
        for stale in path.parent.glob(f"{cv.slug}.attempt-*.json"):
            stale.unlink()  # attempts belonged to the result being replaced
        record = extract_one(spec, cv, make_adapter=make_adapter, effort=effort, max_tokens=max_tokens)
        record["run"] = run
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        status = "failed: " + record["error"][:120] if record["error"] else "ok"
        log(f"{spec.label} run {run} {cv.slug}: {record['seconds']}s {status}")

    with ThreadPoolExecutor(max_workers=max(workers, 1)) as pool:
        list(pool.map(work, jobs))


# ----------------------------------------------------------------------------- the report


EMPTY = ExtractedCV()


def model_report(
    label: str, cvs: Sequence[BenchCv], runs: int, out: Path, aliases: Aliases, expected: ModelSpec | None = None
) -> dict[str, Any]:
    """Everything measured for one model, from its saved extractions.

    Every record in the column must come from one setup (provider, model, endpoint, effort and token
    budget) -- `expected`'s provider and model when given -- or it is reported as missing rather than
    pooled. Earlier attempts lost to infrastructure (`<cv>.attempt-<n>.json`, kept by hand when a
    request is retried) count toward latency and tokens, not accuracy.
    """
    setups: Counter[tuple[Any, ...]] = Counter()
    per_run: list[dict[str, float | None]] = []
    latencies: list[float] = []
    tokens_in: list[int] = []
    tokens_out: list[int] = []
    failures: list[dict[str, Any]] = []
    scanned: list[dict[str, Any]] = []
    per_cv: dict[str, list[dict[str, Any]]] = {}
    missing: list[str] = []
    for run in range(1, runs + 1):
        scores: list[CvScore] = []
        for cv in cvs:
            path = raw_path(out, label, run, cv.slug)
            if not path.exists():
                missing.append(f"run {run} {cv.slug}: never extracted")
                continue
            record = json.loads(path.read_text(encoding="utf-8"))
            if not is_current(record, cv):
                missing.append(f"run {run} {cv.slug}: extracted from another version of the PDF or prompt")
                continue
            config = record.get("config") or {}
            if expected and (config.get("provider"), config.get("model")) != (expected.provider, expected.model):
                missing.append(f"run {run} {cv.slug}: made by {config.get('provider')}={config.get('model')}")
                continue
            setups[tuple(config.get(name) for name in SETUP_FIELDS)] += 1
            extracted = ExtractedCV.model_validate(record["extraction"]) if record["extraction"] else EMPTY
            score = compare(cv.reference, extracted, aliases)
            row = {"run": run, "error": record["error"], "seconds": record["seconds"], **_cv_summary(score)}
            per_cv.setdefault(cv.slug, []).append(row)
            if not cv.has_text:
                scanned.append(row)
                continue  # reported on its own: a text-only provider cannot read it by design
            # Earlier attempts of this same extraction -- same setup, PDF and prompt -- lost to the
            # network and retried. Their time counts; their (absent) answers do not.
            for retried in sorted(path.parent.glob(f"{cv.slug}.attempt-*.json")):
                earlier = json.loads(retried.read_text(encoding="utf-8"))
                if earlier.get("config") != config:
                    missing.append(f"run {run} {cv.slug}: {retried.name} is from another setup or version")
                    continue
                latencies.append(earlier["seconds"])
                if earlier.get("usage"):
                    tokens_in.append(earlier["usage"]["input_tokens"])
                    tokens_out.append(earlier["usage"]["output_tokens"])
            # A failed extraction stays in the corpus as an empty one: dropping it would score a
            # model only on the CVs it managed to read.
            scores.append(score)
            if record["error"]:
                failures.append({"run": run, "cv": cv.slug, "error": record["error"]})
            # Every attempt, failed or not: a model that fails slowly has still taken the time.
            latencies.append(record["seconds"])
            if record.get("usage"):
                tokens_in.append(record["usage"]["input_tokens"])
                tokens_out.append(record["usage"]["output_tokens"])
        if scores:
            per_run.append(run_metrics(scores))
    if len(setups) > 1:
        missing.append(f"the column mixes {len(setups)} setups: {sorted(setups.items(), key=str)}")
    names = per_run[0].keys() if per_run else []
    return {
        "label": label,
        "setup": dict(zip(SETUP_FIELDS, next(iter(setups)), strict=True)) if len(setups) == 1 else None,
        "runs_scored": len(per_run),
        "missing": missing,
        "metrics": {name: spread(run[name] for run in per_run) for name in names},
        "failures": failures,
        "latency_seconds": _summary(latencies),
        "input_tokens": _summary(tokens_in),
        "output_tokens": _summary(tokens_out),
        "scanned": scanned,
        "per_cv": per_cv,
    }


def _cv_summary(score: CvScore) -> dict[str, Any]:
    return {
        "name": score.name,
        "email": score.email,
        "phone": score.phone,
        "experience_correct": score.experience.correct,
        "experience_reference": score.experience.reference,
        "education": _entries(score.education),
        "experience": _entries(score.experience),
        "skills": f"{score.skills_correct}/{score.skills_reference} found, {score.skills_extracted} extracted",
        "years_error": round(score.years_error, 2),
        "education_score_error": round(score.education_score_error, 2),
        "experience_score_error": round(score.experience_score_error, 2),
    }


def _entries(entries: EntryScore) -> str:
    return f"{entries.correct}/{entries.reference} right, {entries.extracted} extracted"


def _summary(values: Sequence[float]) -> dict[str, float | None]:
    if not values:
        return {"mean": None, "median": None, "n": 0}
    return {"mean": statistics.fmean(values), "median": statistics.median(values), "n": len(values)}


#: Rows of the Markdown table, in order: (metric key, label, kind). Kind formats the number.
TABLE_ROWS: tuple[tuple[str, str, str], ...] = (
    ("name_exact", "Name, exact", "pct"),
    ("email_exact", "Email, exact", "pct"),
    ("phone_exact", "Phone, digits exact", "pct"),
    ("education_precision", "Education entries, precision", "pct"),
    ("education_recall", "Education entries, recall", "pct"),
    ("education_institution_accuracy", "Education: institution, on paired entries", "pct"),
    ("education_degree_level_accuracy", "Education: degree level, on paired entries", "pct"),
    ("education_dates_accuracy", "Education: start and end years, on paired entries", "pct"),
    ("education_status_accuracy", "Education: in progress / not a degree, on paired entries", "pct"),
    ("experience_precision", "Experience entries, precision", "pct"),
    ("experience_recall", "Experience entries, recall", "pct"),
    ("experience_employer_accuracy", "Experience: employer, on paired entries", "pct"),
    ("experience_title_accuracy", "Experience: title, on paired entries", "pct"),
    ("experience_dates_accuracy", "Experience: start and end dates, on paired entries", "pct"),
    ("seniority_agreement", "Seniority agrees with reference (judgement)", "pct"),
    ("skills_precision", "Skills, precision", "pct"),
    ("skills_recall", "Skills, recall", "pct"),
    ("years_mae", "Years of experience, mean abs. error", "years"),
    ("education_score_mae", "Education score, mean abs. difference", "points"),
    ("experience_score_mae", "Experience score, mean abs. difference", "points"),
)


def _cell(stat: dict[str, float | None] | None, kind: str, runs: int) -> str:
    """Mean ± SD; the number of runs when fewer than all defined the metric, and no SD from one."""
    if not stat or stat.get("mean") is None:
        return "n/a"
    mean, sd = stat["mean"], stat.get("sd")
    assert mean is not None
    scale, unit = (100.0, "%") if kind == "pct" else (1.0, "")
    digits = 1 if kind == "pct" else 2
    text = f"{scale * mean:.{digits}f}{unit}"
    text += f" ± {scale * sd:.{digits}f}" if sd is not None else " ± n/a"
    if (defined := int(stat.get("runs") or 0)) < runs:
        text += f" ({defined} of {runs} runs)"
    return text


def markdown(report: dict[str, Any]) -> str:
    models = report["models"]
    head = "| Metric | " + " | ".join(m["label"] for m in models) + " |"
    rule = "|---|" + "---|" * len(models)
    lines = []
    if any(m["missing"] for m in models):
        lines += [
            "**PARTIAL RESULTS**: some extractions are missing or stale (see results.json, `missing`); "
            "these numbers do not cover the whole set and must not be compared or published.",
            "",
        ]
    lines += [
        f"CVs with a text layer: {report['text_cvs']}; image-only: {report['scanned_cvs']}. "
        f"Runs per model: {report['runs']}. Cells are mean ± sample standard deviation over runs.",
        "",
        head,
        rule,
    ]
    for key, label, kind in TABLE_ROWS:
        cells = (_cell(m["metrics"].get(key), kind, report["runs"]) for m in models)
        lines.append(f"| {label} | " + " | ".join(cells) + " |")

    def plain(values: Iterable[str]) -> str:
        return " | ".join(values) + " |"

    lines.append(
        "| Failed extractions (of CVs × runs) | "
        + plain(f"{len(m['failures'])} / {report['text_cvs'] * report['runs']}" for m in models)
    )
    lines.append(
        "| Latency per attempt, median s | " + plain(_number(m["latency_seconds"]["median"], "{:.1f}") for m in models)
    )
    lines.append(
        "| Tokens per attempt, mean in / out (attempts counted) | "
        + plain(
            f"{_number(m['input_tokens']['mean'], '{:,.0f}')} / {_number(m['output_tokens']['mean'], '{:,.0f}')}"
            f" ({m['input_tokens']['n']})"
            for m in models
        )
    )
    lines.append(
        "| Image-only PDF: completed / name right / roles right | " + plain(_scanned_cell(m["scanned"]) for m in models)
    )
    return "\n".join(lines) + "\n"


def _number(value: float | None, pattern: str) -> str:
    return "n/a" if value is None else pattern.format(value)


def _scanned_cell(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "n/a"
    completed = sum(1 for row in rows if not row["error"])
    named = sum(1 for row in rows if row["name"])
    right = sum(row["experience_correct"] for row in rows)
    roles = sum(row["experience_reference"] for row in rows)
    return f"{completed}/{len(rows)} runs; {named}/{len(rows)}; {right}/{roles}"


def build_report(
    cvs: Sequence[BenchCv],
    labels: Sequence[str],
    runs: int,
    out: Path,
    aliases: Aliases,
    specs: Sequence[ModelSpec] = (),
) -> dict[str, Any]:
    expected = {spec.label: spec for spec in specs}
    return {
        "scored_as_of": SCORED_AS_OF.isoformat(),
        "runs": runs,
        "text_cvs": sum(cv.has_text for cv in cvs),
        "scanned_cvs": sum(not cv.has_text for cv in cvs),
        "cvs": [str(cv.pdf.relative_to(ROOT)) if cv.pdf.is_relative_to(ROOT) else str(cv.pdf) for cv in cvs],
        "models": [model_report(label, cvs, runs, out, aliases, expected.get(label)) for label in labels],
    }


def saved_labels(out: Path) -> list[str]:
    raw = out / "raw"
    return sorted(p.name for p in raw.iterdir() if p.is_dir()) if raw.is_dir() else []


# ----------------------------------------------------------------------------- command line


def main(argv: Sequence[str] | None = None, *, make_adapter: AdapterFactory = real_adapter) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--model", action="append", type=ModelSpec.parse, default=[], help="provider=model[@label]")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--cvs", action="append", type=Path, help="directory of PDFs with references (repeatable)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--workers", type=int, default=4, help="concurrent extractions per model")
    parser.add_argument("--effort", default=DEFAULT_EFFORT)
    parser.add_argument("--max-tokens", type=int, default=None)
    parser.add_argument("--fresh", action="store_true", help="re-extract even where a saved result exists")
    parser.add_argument("--report-only", action="store_true", help="only recompute the report from saved results")
    parser.add_argument("--aliases", type=Path, default=ALIASES_PATH)
    parser.add_argument("--partial", action="store_true", help="write a report even if extractions are missing")
    args = parser.parse_args(argv)

    labels = [spec.label for spec in args.model]
    if len({safe_label(label) for label in labels}) != len(labels):
        parser.error("two models share a label (or labels that differ only in punctuation); give each its own @label")
    cvs = corpus(args.cvs or DEFAULT_CORPORA)
    aliases = Aliases.load(args.aliases)
    out: Path = args.out
    if not args.report_only:
        if not args.model:
            parser.error("name at least one --model, or pass --report-only")
        if make_adapter is real_adapter:
            for spec in args.model:  # a missing key or endpoint fails now, not after other models ran
                try:
                    build_llm(spec.model, provider=Provider(spec.provider))
                except LLMError as exc:
                    parser.error(f"{spec.provider}={spec.model}: {exc}")
        with ThreadPoolExecutor(max_workers=len(args.model)) as pool:
            futures = [
                pool.submit(
                    run_model,
                    spec,
                    cvs,
                    runs=args.runs,
                    out=out,
                    workers=args.workers,
                    make_adapter=make_adapter,
                    effort=args.effort,
                    max_tokens=args.max_tokens,
                    fresh=args.fresh,
                    log=lambda line: print(line, file=sys.stderr, flush=True),
                )
                for spec in args.model
            ]
            for future in futures:
                future.result()
    report = build_report(cvs, labels or saved_labels(out), args.runs, out, aliases, args.model)
    incomplete = [f"{m['label']}: {line}" for m in report["models"] for line in m["missing"]]
    if incomplete and not args.partial:
        print("\n".join(incomplete[:20]), file=sys.stderr)
        print(f"{len(incomplete)} extraction(s) missing or stale; rerun, or pass --partial", file=sys.stderr)
        return 1
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "results.md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
