"""Reading and curating the store: `search`, `show` and `stats`, plus the small housekeeping commands
(`rank`, `remove`, `tag`, `untag`, `tags`).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import JustifyMethod
from rich.markup import escape
from rich.table import Table

from .. import profiles
from ..models import DEGREE_ABBREVIATIONS, POSITIONS, ROLE_LABELS, Candidate, DegreeLevel, IntegrityKind
from ..rankings import load_table
from ..scoring import breakdown_lines, is_ongoing_role
from ..search import ROLE_PRESETS, Role, SearchQuery, SkillsMatch, Sort, describe_custom, for_custom, for_role
from ..services.positions import PositionNotFound, find_position
from .common import DEFAULT_DB, DbOption, _existing, _one, console, errors
from .ingest import _print_sources


def search(
    db: DbOption = Path(DEFAULT_DB),
    q: Annotated[str | None, typer.Option("-q", "--query", help="Free-text search over the CV body.")] = None,
    skill: Annotated[list[str] | None, typer.Option("--skill", help="Repeatable. All must match by default.")] = None,
    any_skill: Annotated[bool, typer.Option("--any-skill", help="Match any listed skill instead of all.")] = False,
    university: Annotated[list[str] | None, typer.Option("--university", help="Repeatable, exact name.")] = None,
    country: Annotated[list[str] | None, typer.Option("--country", help="Repeatable, institution country.")] = None,
    max_rank: Annotated[int | None, typer.Option("--max-rank", help="Best institution rank at or above this.")] = None,
    exclude_unranked: Annotated[bool, typer.Option("--exclude-unranked")] = False,
    gpa_min: Annotated[float | None, typer.Option("--gpa-min", help="Minimum GPA as a 0-1 fraction of scale.")] = None,
    gpa_max: Annotated[float | None, typer.Option("--gpa-max", help="Maximum GPA as a 0-1 fraction of scale.")] = None,
    years_min: Annotated[float | None, typer.Option("--years-min")] = None,
    years_max: Annotated[float | None, typer.Option("--years-max")] = None,
    degree: Annotated[list[DegreeLevel] | None, typer.Option("--degree", help="Highest degree level.")] = None,
    edu_min: Annotated[float | None, typer.Option("--edu-min", help="Minimum education score.")] = None,
    exp_min: Annotated[float | None, typer.Option("--exp-min", help="Minimum experience score.")] = None,
    employer: Annotated[str | None, typer.Option("--employer", help="Substring of an employer name.")] = None,
    title: Annotated[str | None, typer.Option("--title", help="Substring of a job title.")] = None,
    current: Annotated[bool, typer.Option("--current", help="Only candidates in a current role.")] = False,
    language: Annotated[list[str] | None, typer.Option("--language", help="Repeatable, all must match.")] = None,
    certification: Annotated[
        list[str] | None, typer.Option("--certification", help="Repeatable, all must match.")
    ] = None,
    email: Annotated[str | None, typer.Option("--email", help="Substring of the email, e.g. a domain.")] = None,
    phone: Annotated[str | None, typer.Option("--phone", help="Substring of the phone number.")] = None,
    location: Annotated[str | None, typer.Option("--location", help="Substring of the candidate's location.")] = None,
    headline: Annotated[str | None, typer.Option("--headline", help="Substring of the CV's summary line.")] = None,
    link: Annotated[str | None, typer.Option("--link", help="Substring of any link, e.g. github.")] = None,
    publications_min: Annotated[int | None, typer.Option("--publications-min", min=0)] = None,
    tag: Annotated[
        list[str] | None,
        typer.Option("--tag", help="Repeatable. Any of them by default; --all-tags requires every one."),
    ] = None,
    all_tags: Annotated[bool, typer.Option("--all-tags", help="Require every --tag rather than any.")] = False,
    untagged: Annotated[bool, typer.Option("--untagged", help="Only candidates with no tags at all.")] = False,
    h_index_min: Annotated[
        int | None,
        typer.Option("--h-index-min", help="Only candidates whose h-index -- stated or looked up -- is at least this."),
    ] = None,
    doctorate_only: Annotated[
        bool,
        typer.Option("--doctorate-only", help="Only candidates with a computing-related doctorate."),
    ] = False,
    featured_only: Annotated[
        bool,
        typer.Option(
            "--featured-only",
            help="Keep only featured CVs: by default a top-tier institution or a well-known technology employer "
            "(the `featured` rule in the profiles file).",
            # Out of the help where the profiles file turns the label off; refused below if given.
            hidden=not profiles.FEATURED.enabled,
        ),
    ] = False,
    flagged_only: Annotated[
        bool,
        typer.Option(
            "--flagged-only",
            help="Only CVs carrying integrity flags: hidden text, invisible characters, or wording addressed to an AI.",
        ),
    ] = False,
    in_field_only: Annotated[
        bool,
        typer.Option(
            "--in-field-only",
            help="Drop CVs whose education scored zero: no computing-related degree, or no industry experience.",
        ),
    ] = False,
    role: Annotated[
        Role | None,
        typer.Option("--role", help="Shortlist for a position: sets the years band and the ranking."),
    ] = None,
    saved: Annotated[
        str | None,
        typer.Option(
            "--saved", help="Shortlist for a saved position, by id (`cvscan position list`). Not with --role."
        ),
    ] = None,
    sort: Annotated[Sort | None, typer.Option("--sort")] = None,
    limit: Annotated[int, typer.Option("--limit", min=0, help="Maximum rows to show.")] = 25,
    offset: Annotated[int, typer.Option("--offset", min=0, help="Rows to skip, for paging with --limit.")] = 0,
    as_json: Annotated[bool, typer.Option("--json", help="Emit full records as JSON.")] = False,
) -> None:
    """Filter and search ingested CVs."""
    query = SearchQuery(
        q=q,
        institutions=university or [],
        countries=country or [],
        max_world_rank=max_rank,
        include_unranked=not exclude_unranked,
        gpa_min=gpa_min,
        gpa_max=gpa_max,
        years_min=years_min,
        years_max=years_max,
        skills=skill or [],
        skills_match=SkillsMatch.any if any_skill else SkillsMatch.all,
        degree_levels=degree or [],
        education_score_min=edu_min,
        experience_score_min=exp_min,
        employer=employer,
        title=title,
        current_role_only=current,
        languages=language or [],
        certifications=certification or [],
        email=email,
        phone=phone,
        location=location,
        headline=headline,
        link=link,
        publications_min=publications_min,
        in_field_only=in_field_only,
        featured_only=featured_only,
        flagged_only=flagged_only,
        h_index_min=h_index_min,
        doctorate_only=doctorate_only,
        tags=tag or [],
        tags_match=SkillsMatch.all if all_tags else SkillsMatch.any,
        untagged_only=untagged,
        sort=sort or (Sort.relevance if q else Sort.combined),
        limit=limit,
        offset=offset,
    )
    if role is not None and saved is not None:
        errors.print("[red]Name one position: --role or --saved, not both.[/]")
        raise typer.Exit(2)
    if featured_only and not profiles.FEATURED.enabled:
        errors.print("[red]--featured-only: the Featured label is turned off in the profiles file.[/]")
        raise typer.Exit(2)
    if role is not None:
        query = for_role(query, role)
        errors.print(f"[dim]{escape(ROLE_PRESETS[role].label)}: {escape(ROLE_PRESETS[role].describe())}[/]")
    store = _existing(db)
    if saved is not None:
        try:
            own = find_position(store, saved).position
        except PositionNotFound as exc:
            errors.print(f"[red]{escape(str(exc))}.[/] `cvscan position list` shows the saved ones.")
            raise typer.Exit(1) from None
        query = for_custom(query, own)
        errors.print(f"[dim]{escape(own.label)}: {escape(describe_custom(own))}[/]")
    candidates = store.search(query)
    total = store.count_matching(query)

    if as_json:
        console.print_json(json.dumps([c.model_dump(mode="json") for c in candidates]))
        return
    if not total:
        console.print("[yellow]No matches.[/]")
        return
    if not candidates:
        # `--limit 0`, or an offset past the end: matches exist, none were asked for.
        console.print(f"[yellow]{total} match, none shown.[/]")
        return
    console.print(_results_table(candidates))
    shown = f"{len(candidates)} of {total} shown" if len(candidates) != total else f"{total} shown"
    console.print(f"[dim]{shown}. `cvscan show <name>` for detail.[/]")


#: Skills shown in the table before the count takes over.
TABLE_SKILLS = 5
#: Width the fixed columns need, including padding; the rest goes to skills.
TABLE_FIXED_WIDTH = 76


def _bar(bar: int | None) -> str:
    """A position's expected figure beside the candidate's, when the profiles file sets one."""
    return f" (bar {bar})" if bar is not None else ""


def _marked(candidate: Candidate) -> str:
    """A candidate's name with whatever has to travel beside it in a table row.

    `★` is the Featured label. `⌕` says there is no document behind this record -- it was built
    from a web search -- which a reviewer scanning a result table has to be able to see without
    opening it, because every number on the row means something weaker for such a profile. `⚠`
    says the CV tried to game the screening; `cvscan show` says how.
    """
    carried = (
        ("[green]★[/]", candidate.featured),
        ("[yellow]⌕[/]", candidate.from_search),
        ("[red]⚠[/]", bool(candidate.integrity_warnings)),
    )
    marks = "".join(mark for mark, on in carried if on)
    return f"{marks} {candidate.display_name}" if marks else candidate.display_name


def _results_table(candidates: list[Candidate], width: int | None = None) -> Table:
    """Fixed-width columns first, skills last with whatever room is left over.

    Rich shrinks every column proportionally once a table overflows, so the widest and
    least important column is sized to the terminal instead -- and dropped when the
    terminal is too narrow to show it without eating into the scores.
    """
    width = width or console.width
    skills_width = width - TABLE_FIXED_WIDTH
    table = Table(box=None, pad_edge=False, header_style="bold")
    justify: JustifyMethod
    for name, justify, column_width in (
        ("name", "left", 20),
        ("institution", "left", 26),
        ("rank", "right", 5),
        ("gpa", "right", 4),
        ("deg", "left", 3),
        # No "fits" column: the band follows from the years, and a twelve-character label here
        # costs the candidate's name on an eighty-column terminal. `cvscan show` names it.
        ("net yrs", "right", 7),
        ("edu", "right", 3),
        ("exp", "right", 3),
    ):
        table.add_column(name, justify=justify, max_width=column_width, overflow="ellipsis", no_wrap=True)
    if skills_width >= 12:
        table.add_column("skills", max_width=skills_width, overflow="ellipsis", no_wrap=True)

    for candidate in candidates:
        row = [
            # Markers rather than columns: the name column is already the widest, a marker
            # belongs next to what it qualifies, and at 80 columns there is no room for another.
            _marked(candidate),
            candidate.primary_institution or "-",
            str(candidate.best_world_rank or "-"),
            f"{candidate.representative_gpa:.2f}" if candidate.representative_gpa is not None else "-",
            DEGREE_ABBREVIATIONS[candidate.best_degree_level],
            f"{candidate.years_experience:.1f}",
            f"{candidate.education_score.total:.0f}",
            f"{candidate.experience_score.total:.0f}",
        ]
        if skills_width >= 12:
            skills = candidate.cv.skills
            shown = ", ".join(skills[:TABLE_SKILLS])
            if len(skills) > TABLE_SKILLS:
                shown += f" +{len(skills) - TABLE_SKILLS}"
            row.append(shown)
        table.add_row(*row)
    return table


# --------------------------------------------------------------------------- show


def show(
    who: Annotated[str, typer.Argument(help="Candidate name, id prefix, or part of the filename.")],
    db: DbOption = Path(DEFAULT_DB),
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Show one candidate in full, including the score breakdown."""
    matches = _existing(db).find(who)
    if not matches:
        errors.print(f"[red]No candidate matching {who!r}.[/]")
        raise typer.Exit(1)
    if len(matches) > 1:
        errors.print(f"[yellow]{len(matches)} candidates match {who!r}:[/]")
        for candidate in matches:
            errors.print(f"  {candidate.id[:8]}  {candidate.display_name}  {candidate.source_path}")
        raise typer.Exit(1)

    candidate = matches[0]
    if as_json:
        console.print_json(candidate.model_dump_json())
        return

    cv = candidate.cv
    console.print(f"[bold]{candidate.display_name}[/]  [dim]{candidate.id[:12]}[/]")
    contact = " | ".join(filter(None, [cv.email, cv.phone, cv.location, *cv.links]))
    if contact:
        console.print(f"[dim]{contact}[/]")
    if cv.headline:
        console.print(f"\n{cv.headline}")
    if candidate.from_search:
        # Above the scores, not under them: a reviewer who reads this record as a CV reads an
        # education score as a fact about a transcript, and it is a fact about a web page.
        console.print("\n[yellow]Built from a web search. No CV was supplied.[/]")
        if (sourced := candidate.sourced) is not None:
            console.print(
                f"[dim]{sourced.confidence:.0%} confident this is one person · "
                f"{len(sourced.kept)} source(s) kept · {sourced.namesakes_rejected} namesake(s) rejected[/]"
            )
    if warnings := candidate.integrity_warnings:
        # Above the scores, like the web-search notice: it changes how everything below should be read.
        console.print("\n[red]⚠ This CV looks like it tries to manipulate automated screening.[/]")
        for flag in warnings:
            console.print(f"  [red]-[/] {escape(flag.detail)}")
            if flag.excerpt:
                console.print(f"    [dim]{escape(flag.excerpt)}[/]")
    for flag in candidate.integrity_flags:
        if flag.kind is IntegrityKind.not_checked:
            console.print(f"\n[dim]{escape(flag.detail)}[/]")
    if candidate.featured:
        console.print(f"\n[green]★ Featured[/] [dim]for {', '.join(candidate.featured_for)}[/]")

    console.print(
        f"\n[bold]Education score {candidate.education_score.total:.1f}[/]"
        f"   [bold]Experience score {candidate.experience_score.total:.1f}[/]"
        f"   [dim]{candidate.years_experience:.1f} yrs net experience"
        f" · fits {escape(' / '.join(ROLE_LABELS[r] for r in candidate.fits_roles))}[/]"
    )
    if (rung := candidate.research_role) is not None:
        # The research record, whether or not it earned the label: where a rung sets an h-index bar it is what
        # the Featured label is decided by, so a reviewer reading one of these CVs needs the number
        # and the bar even -- especially -- when the bar was missed.
        origin = f" via {candidate.scholar_source}" if candidate.h_index_from_register else ""
        index = (
            f"h-index {candidate.effective_h_index}{origin}"
            if candidate.effective_h_index is not None
            else "no h-index found"
        )
        papers = (
            f"{cv.publications_count} publications" if cv.publications_count is not None else "no publication count"
        )
        console.print(
            f"  [dim]{escape(ROLE_LABELS[rung])} record: {index}{_bar(POSITIONS[rung].h_index_bar)}"
            f" · {papers}{_bar(POSITIONS[rung].publications_bar)}"
            f" · {candidate.ai_years:.1f} yrs of AI work, {candidate.leadership_years:.1f} leading[/]"
        )

    for label, breakdown in (("education", candidate.education_score), ("experience", candidate.experience_score)):
        heading, *notes = breakdown_lines(label, breakdown)
        console.print(f"  [dim]{heading}[/]")
        for note in notes:
            console.print(f"    [dim]- {note}[/]")

    if cv.education:
        console.print("\n[bold]Education[/]")
        for edu, match in zip(cv.education, candidate.university_matches, strict=False):
            resolved = (
                f"rank {match.world_rank} as {match.matched_name} (confidence {match.confidence:.2f})"
                if match.matched
                else "not in the ranking table"
            )
            grade = f" | {edu.gpa_raw}" if edu.gpa_raw else ""
            console.print(f"  {edu.degree or edu.degree_level.value} - {edu.institution}{grade}")
            console.print(f"    [dim]{edu.end_year or '?'} | {resolved}[/]")

    if cv.experience:
        console.print("\n[bold]Experience[/]")
        for role in cv.experience:
            ongoing = is_ongoing_role(role, today=candidate.scored_as_of)
            span = f"{role.start or '?'} to {'present' if ongoing else (role.end or '?')}"
            tag = " [dim](internship)[/]" if role.is_internship else ""
            console.print(f"  {role.title or 'role'} - {role.employer}{tag}")
            console.print(f"    [dim]{span} | seniority {role.seniority.value}[/]")

    for label, values in (("Skills", cv.skills), ("Languages", cv.languages), ("Certifications", cv.certifications)):
        if values:
            console.print(f"\n[bold]{label}[/]\n  {', '.join(values)}")
    if candidate.sourced is not None:
        _print_sources(candidate.sourced)
        console.print(
            f"\n[dim]searched on {candidate.sourced.built_at:%Y-%m-%d} "
            f"| composed by {candidate.extraction_model} | no document[/]"
        )
        return
    console.print(
        f"\n[dim]source: {candidate.source_path} ({candidate.source_pages}p) "
        f"| extracted by {candidate.extraction_model}[/]"
    )


def stats(db: DbOption = Path(DEFAULT_DB), top: Annotated[int, typer.Option(help="Rows per facet.")] = 10) -> None:
    """Summarize what is in the database."""
    facets = _existing(db).facets()
    console.print(f"[bold]{facets.total}[/] candidate(s) in {db}")
    if not facets.total:
        return
    low, high = facets.years_experience
    ranks = (
        f"institution ranks {facets.world_ranks[0]}-{facets.world_ranks[1]}"
        if facets.world_ranks
        else "no institution matched the ranking table"
    )
    console.print(f"net experience {low:.1f}-{high:.1f} yrs | {ranks}")
    duplicates = _existing(db).probable_duplicates()
    if duplicates:
        console.print("\n[bold yellow]Probable duplicate people[/] [dim](same email, different files)[/]")
        for email, names in duplicates:
            console.print(f"  {email}: {', '.join(names)}")

    for label, rows in (
        ("Institutions", facets.institutions),
        ("Countries", facets.countries),
        ("Skills", facets.skills),
        ("Employers", facets.employers),
        ("Degree levels", facets.degree_levels),
    ):
        if not rows:
            continue
        console.print(f"\n[bold]{label}[/]")
        for name, count in rows[:top]:
            console.print(f"  {count:>3}  {name}")


def rank(
    name: Annotated[str, typer.Argument(help="Institution name to resolve.")],
    country: Annotated[str | None, typer.Option(help="Narrows the match.")] = None,
) -> None:
    """Resolve an institution name against the bundled ranking table."""
    match = load_table().lookup(name, country)
    if not match.matched:
        console.print(f"[yellow]{name!r} did not match any entry.[/]")
        raise typer.Exit(1)
    console.print(
        f"{match.matched_name} | {match.country} | world rank {match.world_rank} | confidence {match.confidence:.2f}"
    )


def remove(
    who: Annotated[str, typer.Argument(help="Candidate id (prefix accepted).")],
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Delete a candidate from the database."""
    store = _existing(db)
    candidate = _one(store, who)
    store.delete(candidate.id)
    console.print(f"Removed {candidate.display_name}.")


def tag_command(
    who: Annotated[str, typer.Argument(help="Candidate name or id (prefix accepted).")],
    tags: Annotated[list[str], typer.Argument(help="Tags to add.")],
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Tag a candidate with your own labels."""
    store = _existing(db)
    candidate = _one(store, who)
    now = store.add_tags(candidate.id, tags)
    if now is None:
        # Deleted between being found and being tagged.
        errors.print(f"[red]No candidate matching {who!r}.[/]")
        raise typer.Exit(1)
    console.print(f"{candidate.display_name}: {', '.join(now) or 'no tags'}")


def untag_command(
    who: Annotated[str, typer.Argument(help="Candidate name or id (prefix accepted).")],
    tags: Annotated[list[str], typer.Argument(help="Tags to remove.")],
    db: DbOption = Path(DEFAULT_DB),
) -> None:
    """Remove tags from a candidate."""
    store = _existing(db)
    candidate = _one(store, who)
    now = store.remove_tags(candidate.id, tags)
    console.print(f"{candidate.display_name}: {', '.join(now) or 'no tags'}")


def tags_command(db: DbOption = Path(DEFAULT_DB)) -> None:
    """List every tag in use and how many candidates carry it."""
    counts = _existing(db).facets().tags
    if not counts:
        console.print("No tags yet. `cvscan tag <name> shortlist` adds one.")
        return
    table = Table(box=None, pad_edge=False)
    table.add_column("tag")
    table.add_column("cvs", justify="right")
    for tag, count in counts:
        table.add_row(tag, str(count))
    console.print(table)
