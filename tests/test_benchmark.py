"""The extraction benchmark's comparison code, and a whole run against a faked model.

No test here calls a real model: the benchmark proper is run by hand (docs/benchmark.md).
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

from cvscan.llm import Call, LLMRateLimited, Reply
from cvscan.llm.base import joined
from cvscan.models import DegreeLevel, Education, ExperienceItem, ExtractedCV, Seniority

ROOT = Path(__file__).resolve().parent.parent


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("cvscan_benchmark", ROOT / "scripts" / "benchmark.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up while the class is built
    spec.loader.exec_module(module)
    return module


bench = _load()
ALIASES = bench.Aliases.load(bench.ALIASES_PATH)


def _role(employer: str, title: str, start: str, end: str, **kw: object) -> ExperienceItem:
    return ExperienceItem(
        employer=employer,
        title=title,
        seniority=kw.pop("seniority", Seniority.mid),
        start=start,
        end=end,
        is_current=end == "present",
        **kw,
    )


def _edu(institution: str, level: DegreeLevel, end: int, start: int | None = None) -> Education:
    return Education(institution=institution, degree_level=level, end_year=end, start_year=start)


REFERENCE = ExtractedCV(
    full_name="Amina Rahman",
    email="amina.rahman@example.com",
    phone="+974 5555 0142",
    education=[
        _edu("Hamad Bin Khalifa University", DegreeLevel.doctorate, 2020),
        _edu("Qatar University", DegreeLevel.bachelors, 2016),
    ],
    experience=[
        _role("Northwind Research Institute", "Senior Research Scientist", "2021-03", "present"),
        _role("Peninsula Telecom", "Machine Learning Engineer", "2020-01", "2021-02"),
        _role("Northwind Research Institute", "Research Intern", "2015-06", "2015-09", is_internship=True),
    ],
    skills=["Python", "PyTorch", "Retrieval-Augmented Generation", "Node.js"],
)


# ----------------------------------------------------------------------------- normalisation


@pytest.mark.parametrize(
    ("left", "right", "same"),
    [
        ("Institut Spécialisé de Technologie Appliquée", "Institut Specialise de Technologie Appliquee", True),
        ("The University of Oslo", "university of oslo", True),
        ("Univ. of Oslo", "University of Oslo", True),
        (
            "Norwegian University of Science and Technology (NTNU)",
            "Norwegian University of Science and Technology",
            True,
        ),
        ("University of Oslo", "University of Bergen", False),
        ("University of Glasgow", "Glasgow Caledonian University", False),  # no fuzzy matching
        ("Universidade de São Paulo", "Universidade de Sao Paolo", False),  # nor spelling slips
    ],
)
def test_institution_names_compare_folded_but_not_fuzzily(left: str, right: str, same: bool) -> None:
    assert bench.same_name("institution", left, right, ALIASES) is same


def test_curated_university_aliases_count_and_shared_ones_do_not() -> None:
    assert bench.same_name("institution", "MIT", "Massachusetts Institute of Technology", ALIASES)
    # "NTNU" names a Norwegian and a Taiwanese university, so it confirms neither.
    assert not bench.same_name("institution", "NTNU", "Norwegian University of Science and Technology", ALIASES)


def test_titles_expand_abbreviations_and_employers_drop_legal_forms() -> None:
    assert bench.same_name("title", "Sr. DevOps Engineer", "Senior DevOps Engineer", ALIASES)
    assert not bench.same_name("title", "DevOps Engineer", "Senior DevOps Engineer", ALIASES)
    assert bench.same_name("employer", "Havelsoft AG", "Havelsoft", ALIASES)
    assert bench.same_name("employer", "Fjordline Cloud AS", "Fjordline Cloud", ALIASES)


def test_skills_fold_punctuation_and_aliases_but_keep_plus_and_hash() -> None:
    assert bench.skill_key("Node.js") == bench.skill_key("NodeJS") == bench.skill_key("node js")
    assert bench.skill_key("C++") != bench.skill_key("C")
    assert bench.skill_key("C#") != bench.skill_key("C")
    assert ALIASES.canonical("skill", bench.skill_key("RAG")) == ALIASES.canonical(
        "skill", bench.skill_key("Retrieval-Augmented Generation")
    )


def test_dates_compare_exactly_with_ongoing_markers_folded() -> None:
    assert bench.date_key("Present") == bench.date_key(None, ongoing=True) == "present"
    assert bench.date_key("2019-03") != bench.date_key("2019")


# ----------------------------------------------------------------------------- one CV


def test_a_perfect_extraction_scores_perfectly() -> None:
    score = bench.compare(REFERENCE, REFERENCE, ALIASES)
    metrics = bench.run_metrics([score])
    for name in ("name_exact", "education_precision", "education_recall", "experience_precision", "skills_recall"):
        assert metrics[name] == 1.0, name
    assert metrics["years_mae"] == metrics["education_score_mae"] == metrics["experience_score_mae"] == 0.0


def test_the_same_employer_twice_pairs_each_role_with_its_own() -> None:
    swapped = REFERENCE.model_copy(update={"experience": list(reversed(REFERENCE.experience))})
    score = bench.compare(REFERENCE, swapped, ALIASES)
    assert score.experience.correct == 3


def test_each_kind_of_error_costs_what_it_should() -> None:
    extracted = REFERENCE.model_copy(
        update={
            "full_name": "Amina Rahman PhD",
            "phone": "(+974) 5555-0142",  # same digits: formatting is not an error
            # One degree right, one with the wrong level: aligned on the institution, not correct.
            "education": [
                _edu("Hamad Bin Khalifa University", DegreeLevel.doctorate, 2020),
                _edu("Qatar University", DegreeLevel.masters, 2016),
            ],
            # The intern role is missing, the second has the wrong end, and one role is invented.
            "experience": [
                _role("Northwind Research Institute", "Senior Research Scientist", "2021-03", "present"),
                _role("Peninsula Telecom", "Machine Learning Engineer", "2020-01", "2021-03"),
                _role("Gulf Widgets", "Consultant", "2018-01", "2019-01"),
            ],
            "skills": ["python", "PyTorch", "RAG", "Excel"],
        }
    )
    score = bench.compare(REFERENCE, extracted, ALIASES)
    metrics = bench.run_metrics([score])
    assert metrics["name_exact"] == 0.0
    assert metrics["phone_exact"] == 1.0
    assert (metrics["education_precision"], metrics["education_recall"]) == (0.5, 0.5)
    assert metrics["education_institution_accuracy"] == 1.0
    assert metrics["education_degree_level_accuracy"] == 0.5
    assert metrics["experience_precision"] == pytest.approx(1 / 3)
    assert metrics["experience_recall"] == pytest.approx(1 / 3)
    # Only the two real roles are paired; the invented one shares nothing with the missing intern.
    assert metrics["experience_employer_accuracy"] == 1.0
    assert metrics["experience_dates_accuracy"] == 0.5
    assert (metrics["skills_precision"], metrics["skills_recall"]) == (0.75, 0.75)
    assert metrics["years_mae"] > 0


def test_unrelated_entries_are_never_paired_to_make_a_match() -> None:
    extracted = REFERENCE.model_copy(update={"experience": [_role("Gulf Widgets", "Consultant", "2010-01", "2011-01")]})
    score = bench.compare(REFERENCE, extracted, ALIASES)
    assert score.experience.pairs == []
    assert (score.experience.correct, score.experience.extracted, score.experience.reference) == (0, 1, 3)


def test_an_invented_education_start_year_is_an_error() -> None:
    extracted = REFERENCE.model_copy(
        update={"education": [_edu("Hamad Bin Khalifa University", DegreeLevel.doctorate, 2020, start=2016)]}
    )
    score = bench.compare(REFERENCE, extracted, ALIASES)
    assert score.education.correct == 0
    assert score.education.pairs[0].fields == {
        "institution": True,
        "degree_level": True,
        "dates": False,
        "status": True,
    }


def test_spread_is_mean_and_sample_sd_over_defined_runs() -> None:
    assert bench.spread([0.5, 1.0, None]) == {"mean": 0.75, "sd": pytest.approx(0.35355, abs=1e-4), "runs": 2}
    assert bench.spread([None]) == {"mean": None, "sd": None, "runs": 0}


# ----------------------------------------------------------------------------- the reference set


def test_every_reference_parses_and_has_what_the_benchmark_scores() -> None:
    cvs = bench.corpus(bench.DEFAULT_CORPORA)
    assert len(cvs) >= 20
    assert sum(not cv.has_text for cv in cvs) == 1  # the image-only CV
    for cv in cvs:
        assert cv.reference.full_name and cv.reference.email, cv.slug
        assert cv.reference.education and cv.reference.experience and cv.reference.skills, cv.slug
        for role in cv.reference.experience:
            assert bench.date_key(role.start) is not None, cv.slug
        assert "@example." in cv.reference.email, cv.slug


def _make_cvs() -> ModuleType:
    spec = importlib.util.spec_from_file_location("cvscan_make_cvs", ROOT / "benchmarks" / "make_cvs.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_new_references_match_their_pages() -> None:
    """Every fact the benchmark scores is printed on the page, as the page's own layout writes it.

    The saved reference must also be exactly what the generator defines, so the two cannot drift.
    The image-only CV is checked by eye: it has no text to compare with.
    """
    from cvscan.pdf import read_pdf

    make = _make_cvs()
    for slug, sample in make.SAMPLES.items():
        pdf = ROOT / "benchmarks" / "cvs" / f"{slug}.pdf"
        saved = ExtractedCV.model_validate_json(pdf.with_suffix(".pdf.cv.json").read_text(encoding="utf-8"))
        assert saved == sample.cv, slug
        document = read_pdf(pdf)
        if not document.has_text_layer:
            continue
        page = " ".join(document.text.split())
        cv, look = sample.cv, sample.look
        for fact in (cv.full_name, cv.email, cv.phone):
            assert fact is None or fact in page, (slug, fact)
        for role in cv.experience:
            assert role.employer in page and (role.title or "") in page, (slug, role.employer)
            assert f"{look.role_date(role.start)} – {look.role_date(role.end)}" in page, (slug, role.start)
        for one in cv.education:
            assert make.institution(one, look) in page and (one.degree or "") in page, (slug, one.degree)
            assert make.years(one, look) in page, (slug, one.degree)
        # The skills line, exactly: the reference lists the Skills section and nothing else.
        skills = look.skills_text or ", ".join(cv.skills)
        assert " ".join(skills.replace("<b>", "").replace("</b>", "").replace("&nbsp;", " ").split()) in page, slug


# ----------------------------------------------------------------------------- a whole run, faked


class FakeAdapter:
    """Answers each CV with its own reference, except where told to fail or to mangle one."""

    endpoint = "fake:benchmark"
    reads_pdf = False
    schema_enforcement = "never"
    credential_hint = ""

    def __init__(self, references: dict[str, ExtractedCV], *, fail: str | None = None, rename: str | None = None):
        self.references = references
        self.fail = fail
        self.rename = rename

    def send(self, call: Call) -> Reply:
        text = joined(call.prompt)
        name = next(name for name in self.references if name in text)
        if name == self.fail:
            raise LLMRateLimited("slow down", status_code=429)
        cv = self.references[name]
        if name == self.rename:
            cv = cv.model_copy(update={"full_name": "Somebody Else"})
        return Reply(text=cv.model_dump_json(), usage=(1000, 200))


def test_a_faked_run_writes_results_and_counts_failures_against_the_model(tmp_path: Path) -> None:
    cvs = bench.corpus(bench.DEFAULT_CORPORA)
    references = {cv.reference.full_name: cv.reference for cv in cvs if cv.has_text}
    failing, renamed = sorted(references)[:2]
    adapter = FakeAdapter(references, fail=failing, rename=renamed)

    code = bench.main(
        ["--model", "openai=fake-model@fake", "--runs", "2", "--out", str(tmp_path), "--workers", "2"],
        make_adapter=lambda spec: adapter,
    )

    assert code == 0
    report = json.loads((tmp_path / "results.json").read_text())
    (model,) = report["models"]
    text_cvs = report["text_cvs"]
    assert model["runs_scored"] == 2
    # One CV fails every run and stays in the denominator as an empty extraction.
    assert len(model["failures"]) == 2
    assert model["metrics"]["name_exact"]["mean"] == pytest.approx((text_cvs - 2) / text_cvs)
    assert model["metrics"]["experience_precision"]["mean"] == 1.0
    assert model["metrics"]["experience_recall"]["mean"] < 1.0
    assert model["metrics"]["experience_recall"]["sd"] == 0.0
    assert model["input_tokens"]["mean"] == 1000
    # The image-only CV cannot be read by a text-only provider; it is reported, not averaged in.
    assert model["scanned"] and all(row["error"] for row in model["scanned"])
    table = (tmp_path / "results.md").read_text()
    assert "| Name, exact |" in table and "fake" in table and "0 / 2" in table

    # The saved extractions are reused: a second call sends nothing.
    silent = FakeAdapter({})
    assert (
        bench.main(
            ["--model", "openai=fake-model@fake", "--runs", "2", "--out", str(tmp_path)],
            make_adapter=lambda spec: silent,
        )
        == 0
    )
    # And the report can be rebuilt with no model named at all.
    assert bench.main(["--report-only", "--runs", "2", "--out", str(tmp_path)]) == 0


def test_a_model_spec_names_a_known_provider() -> None:
    assert bench.ModelSpec.parse("openai=gemini-3.1-pro-preview@gemini") == bench.ModelSpec(
        "openai", "gemini-3.1-pro-preview", "gemini"
    )
    with pytest.raises(ValueError):
        bench.ModelSpec.parse("openia=gpt")


# ----------------------------------------------------------------------------- token usage


def test_each_adapter_reports_the_tokens_its_provider_counted() -> None:
    from types import SimpleNamespace

    from cvscan.llm import anthropic_messages, azure_responses, openai_chat

    chat = {
        "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 3},
    }
    call = Call(model="m", system="", prompt="", max_tokens=10)
    assert openai_chat._answer(chat, call).usage == (12, 3)
    assert openai_chat._answer({"choices": [{"message": {"content": "{}"}}]}, call).usage is None

    responses = {"output": [], "status": "completed", "usage": {"input_tokens": 40, "output_tokens": 7}}
    assert azure_responses._answer(responses).usage == (40, 7)

    message = SimpleNamespace(
        content=[], stop_reason="end_turn", usage=SimpleNamespace(input_tokens=5, output_tokens=2)
    )
    assert anthropic_messages._reply(message).usage == (5, 2)


# ----------------------------------------------------------------------------- review findings


def test_pairing_does_not_depend_on_the_order_entries_are_listed() -> None:
    """Greedy pairing would take R1-G1 first and leave one pair; the best pairing has two."""
    reference = [_role("A", "T1", "2010-01", "2011-01"), _role("A", "T2", "2012-01", "2013-01")]
    extracted = [_role("A", "T1", "2012-01", "2013-01"), _role("B", "T1", "2010-01", "2011-01")]

    def fields(r: ExperienceItem, g: ExperienceItem) -> dict[str, bool]:
        return bench.experience_fields(r, g, ALIASES)

    forward = bench.align(reference, extracted, fields, anchor="employer")
    backward = bench.align(reference, list(reversed(extracted)), fields, anchor="employer")
    assert len(forward) == len(backward) == 2
    assert sorted(sum(f.values()) for _, _, f in forward) == sorted(sum(f.values()) for _, _, f in backward)


def test_titles_keep_what_distinguishes_them() -> None:
    assert not bench.same_name("title", "C++ Developer", "C# Developer", ALIASES)
    assert not bench.same_name("title", "Software Engineer (Backend)", "Software Engineer (Frontend)", ALIASES)
    # A legal form is only dropped from the end of an employer's name.
    assert not bench.same_name("employer", "AS Analytics", "Analytics", ALIASES)


def test_an_end_date_contradicting_the_current_flag_is_wrong() -> None:
    reference = _role("A", "T", "2020-01", "present")
    contradictory = reference.model_copy(update={"end": "2021-01", "is_current": True})
    assert not bench.experience_fields(reference, contradictory, ALIASES)["dates"]
    unflagged = reference.model_copy(update={"is_current": False})  # "present" with the flag unset
    assert bench.experience_fields(reference, unflagged, ALIASES)["dates"]


def test_a_degree_in_progress_read_as_finished_is_wrong() -> None:
    reference = Education(institution="X", degree_level=DegreeLevel.bachelors, end_year=2027, in_progress=True)
    finished = reference.model_copy(update={"in_progress": False})
    assert not bench.education_fields(reference, finished, ALIASES)["status"]


def test_one_defined_run_shows_no_spread_and_says_so() -> None:
    assert bench._cell({"mean": 1.0, "sd": None, "runs": 1}, "pct", 3) == "100.0% ± n/a (1 of 3 runs)"
    assert bench._cell({"mean": 0.5, "sd": 0.1, "runs": 3}, "pct", 3) == "50.0% ± 10.0"


def test_missing_results_refuse_a_report_unless_asked_for_a_partial_one(tmp_path: Path) -> None:
    cvs = bench.corpus(bench.DEFAULT_CORPORA)
    references = {cv.reference.full_name: cv.reference for cv in cvs if cv.has_text}
    adapter = FakeAdapter(references)
    args = ["--model", "openai=fake@fake", "--runs", "1", "--out", str(tmp_path)]
    assert bench.main(args, make_adapter=lambda spec: adapter) == 0
    next((tmp_path / "raw" / "fake" / "run1").glob("*.json")).unlink()
    assert bench.main(["--report-only", "--runs", "1", "--out", str(tmp_path)]) == 1
    assert bench.main(["--report-only", "--runs", "1", "--out", str(tmp_path), "--partial"]) == 0
    assert "PARTIAL RESULTS" in (tmp_path / "results.md").read_text()


def test_saved_results_are_never_reused_for_another_model(tmp_path: Path) -> None:
    cvs = bench.corpus(bench.DEFAULT_CORPORA)
    adapter = FakeAdapter({cv.reference.full_name: cv.reference for cv in cvs if cv.has_text})
    assert (
        bench.main(
            ["--model", "openai=one@same", "--runs", "1", "--out", str(tmp_path)], make_adapter=lambda s: adapter
        )
        == 0
    )
    with pytest.raises(SystemExit, match="its own @label"):
        bench.main(
            ["--model", "openai=two@same", "--runs", "1", "--out", str(tmp_path)], make_adapter=lambda s: adapter
        )
    with pytest.raises(SystemExit):
        bench.main(
            ["--model", "openai=a@x", "--model", "openai=b@x", "--out", str(tmp_path)], make_adapter=lambda s: adapter
        )


def test_every_reported_metric_is_the_same_whatever_order_entries_are_listed_in() -> None:
    """Equally good pairings exist here; the one chosen must not depend on the input order."""
    reference = REFERENCE.model_copy(
        update={
            "experience": [
                _role("A", "T", "2010-01", "2011-01", seniority=Seniority.senior),
                _role("A", "U", "2012-01", "2013-01", seniority=Seniority.mid),
            ]
        }
    )
    extracted = reference.model_copy(update={"experience": [_role("A", "T", "2012-01", "2013-01")]})
    flipped = reference.model_copy(update={"experience": list(reversed(reference.experience))})
    assert bench.compare(reference, extracted, ALIASES) == bench.compare(flipped, extracted, ALIASES)


def test_a_report_for_a_named_model_refuses_another_models_results(tmp_path: Path) -> None:
    cvs = bench.corpus(bench.DEFAULT_CORPORA)
    adapter = FakeAdapter({cv.reference.full_name: cv.reference for cv in cvs if cv.has_text})
    assert (
        bench.main(["--model", "openai=one@x", "--runs", "1", "--out", str(tmp_path)], make_adapter=lambda s: adapter)
        == 0
    )
    assert bench.main(["--report-only", "--model", "openai=two@x", "--runs", "1", "--out", str(tmp_path)]) == 1


def test_a_retried_attempt_counts_only_if_it_was_the_same_extraction(tmp_path: Path) -> None:
    cvs = bench.corpus(bench.DEFAULT_CORPORA)
    adapter = FakeAdapter({cv.reference.full_name: cv.reference for cv in cvs if cv.has_text})
    assert (
        bench.main(["--model", "openai=m@m", "--runs", "1", "--out", str(tmp_path)], make_adapter=lambda s: adapter)
        == 0
    )
    final = next(p for p in (tmp_path / "raw" / "m" / "run1").glob("*.json") if "aisha" not in p.name)
    record = json.loads(final.read_text())
    attempt = final.with_name(final.stem + ".attempt-1.json")
    attempt.write_text(json.dumps({**record, "seconds": 600.0, "error": "timed out"}))
    assert bench.main(["--report-only", "--runs", "1", "--out", str(tmp_path)]) == 0
    report = json.loads((tmp_path / "results.json").read_text())
    assert report["models"][0]["latency_seconds"]["n"] == report["text_cvs"] + 1
    # An attempt from another setup is not pooled: the column is reported incomplete instead.
    attempt.write_text(json.dumps({**record, "config": {**record["config"], "model": "other"}, "seconds": 1.0}))
    assert bench.main(["--report-only", "--runs", "1", "--out", str(tmp_path)]) == 1
    # Re-extracting replaces the attempts that belonged to the old result.
    assert (
        bench.main(
            ["--model", "openai=m@m", "--runs", "1", "--out", str(tmp_path), "--fresh"], make_adapter=lambda s: adapter
        )
        == 0
    )
    assert not attempt.exists()
