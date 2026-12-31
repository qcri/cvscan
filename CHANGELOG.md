# Changelog

All notable changes to cvscan are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). Until 1.0, a minor version may change
the stored schema; the store upgrades itself when opened, and the notes say when it does.

## [Unreleased]

### Added

- Admins can **delete a hiring case** opened by mistake, for a test or twice: the bin on its card
  in a candidate's **Process** tab, or **Delete this case…** on the case page. A reason (opened by
  mistake, a duplicate, a test, other) is kept in the account history; a legal hold refuses it; what its evaluators read stays on
  record for the candidate's other cases ([docs/hiring.md](docs/hiring.md#deleting-a-case)).

- The template editor reads as an outline: stages and questions are one line each and open to
  edit, rules and outcomes fold away, and **Save draft** and **Publish** stay in view. A
  four-stage template that took a dozen screens now fits on one.

### Changed

- **Delete this CV** is a bin button on the candidate's toolbar, next to the ⋯ menu it was
  hidden in. Under a legal hold it stays in place, dimmed, and says why. The confirmation now says
  plainly that cvscan's copy of the PDF goes, hiring cases keep their record, and the original
  file in the CV folder stays.

### Fixed

- The university rank on a candidate's line read like the candidate's own place ("#24
  worldwide"), and could belong to a different university from the one named beside it: on one
  deployment, 37 of 203 ranked candidates. Each rank now sits on its university, "National
  University of Singapore, ranked #24", and a better-ranked second university is named too ("also
  Qatar University, ranked #298"). The table column is **Uni rank**, the filter **University rank**.
- On a phone, a candidate's page was wider than the screen: with the hiring **Process** tab, the
  tab row no longer fit. It now scrolls sideways.
- On phones narrower than 400 pixels (360 is common), pages were wider than the screen: the top
  bar did not fit, and in the template editor a fieldset would not shrink. The wordmark now gives
  way below 400 pixels, and every page fits at 320.
- Admins can **delete a template**. One no case has used goes entirely; one that cases follow
  leaves the list and takes no new cases, while its cases keep their version
  ([docs/hiring.md](docs/hiring.md)).
- README: a "Hire as a team" section with a recorded hiring case and pictures of a case, an
  evaluation, a revealed stage and the People page, recorded from the synthetic samples by
  `npm run hiring-media`. The roadmap drops team accounts, which are done.
- **Personal accounts** ([docs/accounts.md](docs/accounts.md)), the first step of hiring workflows
  with independent evaluations ([design](docs/design/hiring-workflow.md)). Off until you make the
  first admin with `cvscan admin create`; until then nothing changes. Then:
  - Roles admin, staff (the whole CV database, as before) and member (only what they are assigned).
  - Invite and password-reset links made on the new People page, no email server needed.
  - A history of every account change (`cvscan admin history`).
  - `CVSCAN_ACCOUNTS=required` refuses a database without accounts, such as an old backup.
  - Every API route declares who may use it; an undeclared route is admin-only.
- API responses are marked `Cache-Control: private, no-store`.
- **Hiring cases** ([docs/hiring.md](docs/hiring.md)), the second step. Needs accounts.
  - Templates in YAML on the new Templates page, checked as you type. Published versions are
    frozen, and a case keeps its version. Three ready-made templates are included.
  - Staff and admins open a case from a candidate's page, assign chairs, evaluators and observers
    per stage, and close it with an outcome. Every change goes into the case's history.
  - Everyone assigned declares any conflict of interest before seeing more than the candidate's
    name. A conflict is permanent and takes the person out of the case. Members get an inbox of
    their cases.

- **Blind evaluations** ([docs/hiring.md](docs/hiring.md#stages-and-evaluations)), the third
  step of hiring workflows.
  - Coordinators open a stage, which fixes who evaluates. Evaluators write private drafts, saved as
    they type, and submit; a submission never changes.
  - Four reveal rules: when all have submitted, at a quorum or when closed, at a deadline, or
    sealed. Revealing early needs a reason and stays visible. Chair access follows the template,
    and every early read is recorded. Someone who has not submitted by the reveal can still
    submit, reading nobody else's evaluation until they do.
  - After the reveal: a discussion, amendments kept beside the original, a count of
    recommendations for the decider, and a decision with a rationale. Reopening needs a reason.
  - A replacement for someone who recused, with a reason, or a stage marked as needing
    intervention. A stage opens only if someone can decide it, and a decision is refused if the
    evaluations changed while the decider was reading them.
  - A stage page with the candidate beside the evaluation (two tabs on a phone), and inbox rows
    that say what to do next. cvscan's own assessment stays hidden until the stage allows.
  - Schema: new tables `evaluations`, `stage_decisions` and `stage_comments`, and new columns on
    `case_stages` and `assignments`, added when the store is opened. No schema version change.

- **Independence beyond the case** ([docs/hiring.md](docs/hiring.md#the-cv-database-while-you-are-in-a-case)),
  the last part of the third step.
  - Staff and admins who evaluate a candidate blind, owe a declaration, or have a conflict no longer
    meet that candidate anywhere in the CV database: lists, search, exports, pages, files, similar
    candidates, duplicates. The list says how many are left out; the page says why and links to the
    case. The assistant is off for them meanwhile.
  - A record of what cvscan showed each person that a stage may withhold. An evaluator shown any of
    it before submitting is marked **Not independent**, with what and when, for everyone on the
    stage; the assign form warns beforehand.
  - The evidence each stage's evaluators read is fixed when the stage opens: the record and the
    documents attached then, kept even if the record changes or a document goes.
  - Schema: new tables `exposures`, `stage_evidence` and `stage_evidence_documents`, added when the
    store is opened. No schema version change.

- **The hiring interface** ([docs/hiring.md](docs/hiring.md)), the fourth step.
  - A **Process** tab on the candidate's page: their cases, each stage and where it stands, your
    part, and a button to start a case. The Cases page shows the stages too.
  - A **form editor** for templates beside the YAML. It edits the YAML in place, so comments and
    layout are kept.
  - **Assign someone** says when the person already has a part in another open case about the same
    candidate, before they are assigned.
  - The members' inbox is ordered by what is most pressing, with *Due* and *Overdue since* dates and
    each case's position. A chair is asked to record the decision once their stage reveals.
  - The Process tab includes cases opened on another CV of the same person (the same email).
  - API: `GET /cases/{case_id}/other-cases` (named cases, and a count of those the asker cannot
    read); `candidate_id`, `position_ref` and `stages` on the cases list, whose `candidate_id`
    filter now takes in the person's other records; `position_ref` and `mine: to_decide` on
    `/assignments/mine`. No schema change.

- **Units** ([docs/units.md](docs/units.md)), the second part of the fourth step: departments,
  labs or teams, each with its own part of the CV database. Off until an admin turns them on, and
  then for good; staff whose accounts are active at that moment keep the whole database.
  - A candidate belongs to the units that have a record of them: received there, built for them,
    referred, or added by hand. The CV and its extraction are shared, so nothing is read twice.
  - Staff granted some units see only those units' candidates, tags, saved positions, documents,
    templates and cases. Others' candidates answer *not found*; counts and facets cover only theirs.
    The assistant and whole-database jobs (embeddings, rescoring, the review, publication lookups)
    stay with admins and staff who see every unit.
  - A Units page under People: make, rename and archive units, grants, each unit's people, filing
    the candidates from before units. Unit pickers in the Library, on Start a case, Save as a
    position and New template; a units line with **Add or refer** on the candidate's page; invites
    into a unit. `cvscan units …` and `cvscan ingest --unit`.
  - Every change goes into a unit history (`GET /unit-events`, `cvscan units history`).
  - Schema: new tables `units`, `unit_members`, `unit_grants`, `candidate_units` and `unit_events`;
    new columns `users.all_units`, `invites.unit_id` and `templates.unit_id`; `tags`,
    `saved_positions` and `documents` are rebuilt with a `unit_id` in their keys. All done when the
    store is opened, with existing rows install-wide. No schema version change.

- **Erasure and legal holds** ([docs/erasure.md](docs/erasure.md)), the first part of the fifth step.
  Admins only.
  - **Erase on request** from a candidate's page or `cvscan erase`. A plan first: the records and
    cases in scope, suggestions with reasons (same email) that count only when ticked, open cases to
    end, conversations deleted with it, mentions elsewhere (reported, not changed), and the person's
    files in folders cvscan does not own. Typed confirmation; a plan that changed meanwhile is
    refused and shown again. Records hidden from the admin stop the web plan; the CLI completes it.
    A record matching missed can be added by its id.
  - Their records, files, research, interviews and conversations are deleted, and their cases
    **minimised**: no candidate, no free text, no evidence; the scores, outcomes, dates and frozen
    independence labels stay. A minimised case takes no change.
  - **Legal holds** on a candidate or a case: every delete of what they cover is refused (409),
    including a conversation that lists them, and a copy of the record and documents as they were is
    kept until the hold is released.
  - An **erasure journal** outside the database (`CVSCAN_ERASURE_JOURNAL`; a volume of its own in
    compose) makes erasures survive crashes and restored backups: `cvscan erasures reapply`, also run
    by the API before it serves (it refuses to start if it cannot) and daily. An erasure is never
    run twice, so a CV sent again afterwards stays. Folder scans skip an erased CV and the person's
    attached documents; uploads and `cvscan ingest --force` do not.
  - Work started before an erasure (research, interviews, lookups, embeddings, chat answers) is
    thrown away rather than written, and says so: 409 in the API with "run it again", and the
    h-index pass counts it as `discarded`. Deleted rows are overwritten (`secure_delete`); managed
    files nobody refers to are collected daily and by `cvscan erasures collect`.
  - A **Holds & erasures** page under People.
  - Schema: new tables `holds`, `hold_evidence`, `hold_evidence_documents`, `erasures` and
    `suppressed`; new columns `cases.data_state`, `cases.minimised_at`, `cases.minimised_how` and
    `assignments.frozen_independence`, added when the store is opened. No schema version change.

- **Data retention** ([docs/retention.md](docs/retention.md)), the second part of the fifth step.
  Admins only.
  - Periods per install for candidate records, case content (minimised), case history (deleted),
    research and interviews, conversations, events and logs, and how long backups are kept (the
    erasure journal is pruned to it). Each is not set, keep, or a number of days; until one is set,
    retention removes nothing. Case content cannot outlast case history.
  - Never removed: anything on legal hold, a record or research of a candidate with an open case,
    a candidate's CV while any record of theirs is left, a conversation listing someone on hold, and
    anything with an unreadable date.
  - A **Data retention** page under People: the periods, what they would remove before they are
    saved, what is due now by kind and unit with what stays and why (counts, no names), **Run
    now** (refused if the periods changed since), and past runs. Two admins saving at once: the
    second is told and keeps their draft beside the first's. `cvscan retention show|set|preview|run [--dry-run]|runs`; the API runs it daily.
  - Expired sign-in sessions and unused invites go a month after they lapse, accepted invites a
    year after use, with no setting.
  - Schema: new columns `candidate_units.active_at` (filled in from arrival or archiving) and
    `candidate_units.expired_at`, and tables `record_activity` (filled in from documents and case
    closings) and `retention_runs`, added when the store is opened. No
    schema version change.

- **Single sign-on** ([docs/accounts.md](docs/accounts.md#single-sign-on)), the third part of the
  fifth step. Sign in with any OpenID Connect provider (Entra ID, Google, Okta, Keycloak and
  others), set up with `CVSCAN_OIDC_ISSUER`, `CVSCAN_OIDC_CLIENT_ID`, `CVSCAN_OIDC_CLIENT_SECRET` (or
  `_FILE`), `CVSCAN_OIDC_LABEL` and `CVSCAN_PUBLIC_URL`.
  - It is an extra way into an existing account and never makes one by itself. A login is linked
    from Your account, by joining with an invite link, or with a reset link. An email is never
    matched, and group claims grant nothing.
  - Authorization code flow with PKCE, state and nonce. The ID token's signature, issuer, audience,
    expiry and nonce are all checked. An attempt works once, from the browser that started it.
  - Pages: *Continue with …* on the sign-in, invite and reset pages; a Single sign-on panel on Your
    account; an SSO mark and *Unlink single sign-on* for admins on People. The history records
    links and unlinks.
  - Schema: new tables `identities` and `sso_flows`, added when the store is opened. No schema
    version change.

- **Private conversations.** With accounts, each chat conversation is visible only to the person
  who started it, admins included ([docs/chat.md](docs/chat.md)). The ones from before accounts go
  to the first admin, and the account history says so. Without accounts nothing changes.

### Upgrade notes

- The store adds an owner to each conversation when it is first opened by this version; no
  re-index. On an install that already has accounts, existing conversations become the earliest
  admin's.
- Once accounts are on, a script that calls the API with `CVSCAN_API_TOKEN` must also send
  `X-Cvscan-Via: service`. Before accounts, nothing changes.
- Docker compose now mounts a `cvscan-erasures` volume at `/erasures` for the erasure journal, and
  the image sets `CVSCAN_ERASURE_JOURNAL=/erasures`: mount a volume there when running the image
  without compose. Back it up apart from the database, and never restore an older copy over a newer
  one. Outside Docker, the journal sits beside the database (`<database>-erasures`) unless
  `CVSCAN_ERASURE_JOURNAL` says otherwise. To restore a backup, follow
  [docs/erasure.md](docs/erasure.md#erasures-survive-restores-and-crashes).
- Retention removes nothing until an admin sets a period (People → Data retention, or
  `cvscan retention set`). The page shows what periods would remove before they are saved; once
  saved, records whose latest activity is older than the period go at the next daily run.

### Security

- **pypdf 7.4.2**, up from 6.16.1: closes 25 advisories, most of them a crafted PDF that hangs the
  parser or exhausts memory. Every uploaded CV is read with pypdf, so update any deployment.
- Pillow 13.0.0 (used by the tests only) and certifi 2026.11.20.
- A request the model could not read is logged by its length, no longer by its words, which can
  name a candidate.

### Changed

- **A university ranking now ships with cvscan**: the open CWTS Leiden Ranking Open Edition 2026
  (CC0), about 3,000 universities ordered by their number of highly cited papers. Deployments that
  set `CVSCAN_RANKINGS` are unaffected. Others now score institutions instead of treating every one
  as unranked: run `cvscan rescore` after upgrading, and see
  [University rankings](docs/rankings.md) for what this ranking measures and how to keep the old
  behaviour.

## [0.1.0] - 2026-12-17

First public release.

### Added
- Ingest PDF CVs (single files, folders, uploads) and extract a structured record with any LLM:
  Claude on the Claude API or Microsoft Foundry, GPT through an Azure Responses API endpoint, or any
  OpenAI-compatible Chat Completions endpoint (OpenAI, Azure OpenAI, Ollama, vLLM, LM Studio,
  OpenRouter, a LiteLLM proxy, Gemini, Mistral, DeepSeek, Groq). See docs/configuration.md,
  "Model providers".
- Transparent education and experience scores, tags, an analysis paragraph and interview questions
  for each candidate.
- Positions as data: ladders, thresholds, doctorate rules and ranking per position in a JSON file
  (`CVSCAN_PROFILES`); the store re-places every candidate when the file changes, without model
  calls.
- Positions from a job ad: `POST /positions/draft`, `cvscan position draft` and the web app's
  *Draft from a job ad* read an advert into a position, quoting the advert for every rule; a second
  model call checks each rule and only confirmed rules are applied. Drafts can be saved, edited and
  ranked with. See docs/positions.md, "Positions from a job ad".
- A configurable Featured label (institution rank, months at a listed employer, an employer table,
  or off), and per position `featured_first`. See docs/positions.md, "The Featured rule".
- CV integrity checks: text a reader of the PDF cannot see is found by rendering the page and
  marked, not followed; zero-width, direction-control and tag characters are removed; wording
  addressed to an AI or a screener is flagged. Findings show as an *Integrity warning* badge with a
  filter. See docs/security-model.md.
- Shortlisting, filtering and full-text search from the command line, a REST API and a web app
  (`web/`, Next.js), documented in docs/web.md.
- Research on a candidate's public record (publications, GitHub, the web), each claim with its
  source; a virtual interview; similar-candidate search over embeddings; a chat agent over the
  corpus.
- Profiles of people you have no CV for, built from public sources.
- An accuracy benchmark over synthetic CVs with an answer key (`scripts/benchmark.py`); results
  in docs/benchmark.md.
- `cvscan.llm`, a provider-neutral model port with one adapter per wire format; adding a provider
  is one class.

### Notes
- Licensed under the Apache License 2.0. No warranty and no liability.
- No university ranking ships with cvscan: published rankings are licensed. Import the one you hold
  with `scripts/import_rankings.py` and point `CVSCAN_RANKINGS` at it. Curated institution aliases
  ship in `cvscan/data/university_aliases.tsv`.
- Until 1.0, a minor version may change the stored schema; the store upgrades itself when opened.
