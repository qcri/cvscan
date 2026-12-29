"""The on-disk shape of a cvscan store: tables, indexes, and the markers that say how current it is.

`SCHEMA` is run on every open and only ever adds what is missing (`IF NOT EXISTS`). Columns added to
a table after it first shipped, and columns later dropped, are listed in `ADDED_COLUMNS` and
`RETIRED_COLUMNS` for `migrations._upgrade`. `SCHEMA_VERSION` is what `PRAGMA user_version` records
once the rows have been brought up to it.
"""

from __future__ import annotations

SCHEMA = """
CREATE TABLE IF NOT EXISTS candidates (
    id                  TEXT PRIMARY KEY,
    source_path         TEXT    NOT NULL,
    source_pages        INTEGER NOT NULL DEFAULT 0,
    ingested_at         TEXT    NOT NULL,
    extraction_model    TEXT,
    full_name           TEXT,
    email               TEXT,
    phone               TEXT,
    location            TEXT,
    headline            TEXT,
    primary_institution TEXT,
    best_degree_level   TEXT    NOT NULL,
    best_world_rank     INTEGER,
    gpa_fraction        REAL,
    publications_count  INTEGER,
    education_in_field  INTEGER NOT NULL DEFAULT 1,
    -- The position reached on each ladder of the profiles file, as ",one,two," (see `profiles`).
    -- Decided on AI years, years leading and the doctorate as well as on total experience, so it
    -- cannot be recovered from `years_experience` and is stored to filter on.
    positions           TEXT    NOT NULL DEFAULT '',
    -- A finished doctorate in computing or mathematics: what a ladder that requires a doctorate asks for.
    field_doctorate     INTEGER NOT NULL DEFAULT 0,
    -- A doctorate the candidate has *finished*, which is what closes a ladder that excludes one. Not
    -- `best_degree_level = 'doctorate'`: that is true of a first-year PhD student too, and the
    -- shortlist filter has to agree with the position tag the candidate carries.
    holds_doctorate     INTEGER NOT NULL DEFAULT 0,
    h_index             INTEGER,
    featured            INTEGER NOT NULL DEFAULT 0,
    years_experience    REAL    NOT NULL DEFAULT 0,
    -- The parts of those years, and the h-index in force. Columns rather than fields of `doc` for
    -- the same reason `years_experience` is one: they are what a shortlist is argued from, and the
    -- analyst agent is given the columns and refused `doc`, which also holds contact details and
    -- the CV's full text.
    ai_years            REAL    NOT NULL DEFAULT 0,
    leadership_years    REAL    NOT NULL DEFAULT 0,
    research_years      REAL    NOT NULL DEFAULT 0,
    effective_h_index   INTEGER,
    education_score     REAL    NOT NULL DEFAULT 0,
    experience_score    REAL    NOT NULL DEFAULT 0,
    -- 1 when the CV carries integrity flags (hidden text, invisible characters, wording addressed to
    -- an AI), for the filter that finds them. Rows read before the check existed are 0: unchecked.
    integrity_flagged   INTEGER NOT NULL DEFAULT 0,
    doc                 TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS education (
    candidate_id   TEXT    NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    position       INTEGER NOT NULL,
    institution    TEXT    NOT NULL,
    matched_name   TEXT,
    -- matched_name when the institution resolved, else the CV's own wording. Stored rather
    -- than COALESCEd at query time so the institution filter can use an index.
    display_name   TEXT    NOT NULL,
    country        TEXT,
    world_rank     INTEGER,
    degree         TEXT,
    degree_level   TEXT    NOT NULL,
    field_of_study TEXT,
    gpa_raw        TEXT,
    gpa_fraction   REAL,
    end_year       INTEGER,
    PRIMARY KEY (candidate_id, position)
);

CREATE TABLE IF NOT EXISTS experience (
    candidate_id  TEXT    NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    position      INTEGER NOT NULL,
    employer      TEXT    NOT NULL,
    title         TEXT,
    seniority     TEXT    NOT NULL,
    start         TEXT,
    end           TEXT,
    is_current    INTEGER NOT NULL DEFAULT 0,
    is_internship INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (candidate_id, position)
);

CREATE TABLE IF NOT EXISTS skills (
    candidate_id TEXT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    skill        TEXT NOT NULL,
    skill_norm   TEXT NOT NULL,
    PRIMARY KEY (candidate_id, skill_norm)
);

CREATE TABLE IF NOT EXISTS languages (
    candidate_id  TEXT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    language      TEXT NOT NULL,
    language_norm TEXT NOT NULL,
    PRIMARY KEY (candidate_id, language_norm)
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Documents that were read and found not to be CVs, by content hash. A folder of applications is
-- rescanned as it grows, and without this every cover letter and certificate in it would be sent
-- to the model again on each pass -- hundreds of calls to reach the same conclusion. `cvscan
-- ingest --force` ignores this, which is how a document filed here by mistake gets another look.
CREATE TABLE IF NOT EXISTS skipped (
    digest      TEXT PRIMARY KEY,
    reason      TEXT NOT NULL,
    source_path TEXT,
    seen_at     TEXT NOT NULL
);

-- Everything else a candidate sent in: cover letters, references, transcripts, portfolios. Held by
-- reference rather than parsed -- cvscan records that the document exists, where it came from and
-- how big it is, and serves the file itself on request. Nothing in here is read by a model, and
-- nothing in here feeds a score: a cover letter is for the reviewer to read, not for cvscan to
-- form an opinion about.
--
-- No foreign key, for the reason `tags` and `research` have none: `_delete` is the first half of
-- every upsert, and a re-ingest must not throw away the documents it is about to re-attach.
CREATE TABLE IF NOT EXISTS documents (
    candidate_id TEXT    NOT NULL,
    -- The unit whose application the document came with ('' = install-wide: no units, or found by
    -- install-wide staff). What a candidate sent one department is that department's.
    unit_id      TEXT    NOT NULL DEFAULT '',
    digest       TEXT    NOT NULL,
    filename     TEXT    NOT NULL,
    source_path  TEXT    NOT NULL,
    bytes        INTEGER NOT NULL,
    found_at     TEXT    NOT NULL,
    PRIMARY KEY (candidate_id, unit_id, digest)
);

CREATE INDEX IF NOT EXISTS idx_documents_candidate ON documents(candidate_id);

CREATE TABLE IF NOT EXISTS certifications (
    candidate_id       TEXT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    certification      TEXT NOT NULL,
    certification_norm TEXT NOT NULL,
    PRIMARY KEY (candidate_id, certification_norm)
);

-- The reviewer's own annotation, not something read off the CV. Deliberately *not* declared with
-- ON DELETE CASCADE, unlike every other table keyed to a candidate: `_delete` runs as the first
-- half of every upsert, so a cascade would throw a shortlist away on the next re-ingest or
-- rescore. `Store.delete` clears these rows explicitly instead, which is the same arrangement the
-- kept original PDFs use.
-- A candidate's public publication record, looked up by ORCID rather than read off the CV. Like
-- `tags`, and for the same reason, it is not cascaded: it comes from outside the extraction and
-- must outlive the record being re-extracted or rescored, which `_delete` does as half of an
-- upsert. `Store.delete` clears it explicitly.
CREATE TABLE IF NOT EXISTS scholar (
    candidate_id TEXT PRIMARY KEY,
    orcid        TEXT NOT NULL,
    name         TEXT,
    h_index      INTEGER NOT NULL,
    works        INTEGER,
    citations    INTEGER,
    affiliation  TEXT,
    source       TEXT NOT NULL,
    looked_up_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tags (
    candidate_id TEXT NOT NULL,
    -- The unit whose tag it is ('' = install-wide: no units, or written by install-wide staff).
    -- A unit sees and changes only its own tags; the same word in two units is two tags.
    unit_id      TEXT NOT NULL DEFAULT '',
    tag          TEXT NOT NULL,
    tag_norm     TEXT NOT NULL,
    added_at     TEXT NOT NULL,
    PRIMARY KEY (candidate_id, unit_id, tag_norm)
);

CREATE TABLE IF NOT EXISTS links (
    candidate_id TEXT NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    link         TEXT NOT NULL,
    link_norm    TEXT NOT NULL,
    PRIMARY KEY (candidate_id, link_norm)
);

-- A reviewer's conversation with the chat agent. Kept beside the candidates rather than in the
-- harness's own session files because this is the half a person reads: which candidates a question
-- was about, what was asked, and what came back. `harness_session_id` is the thread on the agent's
-- side, which is how a follow-up question keeps the first one's context.
--
-- `owner_id` is the account that started it: with accounts, a conversation is private to its owner
-- (`cvscan.api.routes.chat`). Null for one started without an account -- before the install had
-- accounts, or by the operator's command line or service token. When accounts begin, the earliest
-- admin inherits the ones from before (`migrations._own_chats`, `AccountsMixin.add_user`).
CREATE TABLE IF NOT EXISTS chat_sessions (
    id                 TEXT PRIMARY KEY,
    title              TEXT NOT NULL,
    candidate_ids      TEXT NOT NULL,
    harness_session_id TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    owner_id           TEXT REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS chat_messages (
    session_id TEXT    NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    position   INTEGER NOT NULL,
    role       TEXT    NOT NULL,
    text       TEXT    NOT NULL,
    -- What the agent did to answer, as a JSON list of "tool: detail" lines. Null on a question.
    steps      TEXT,
    created_at TEXT    NOT NULL,
    PRIMARY KEY (session_id, position)
);

-- Which conversations are being answered right now. A turn is not one write: it reads the
-- transcript, writes the question, spends a minute with the agent, then writes the answer and moves
-- the session's pointer at the harness thread. Two turns interleaved that way produce a transcript
-- holding both branches and a pointer following only one, so the next question continues a
-- conversation that never happened. A row here is one turn's claim on one conversation. In the
-- store rather than in a process, because the four surfaces are four processes.
CREATE TABLE IF NOT EXISTS chat_claims (
    session_id TEXT PRIMARY KEY REFERENCES chat_sessions(id) ON DELETE CASCADE,
    -- Who holds it. A claim that expired and was taken by somebody else must not be released by
    -- the turn that lost it: that would hand the conversation to a third turn while the second is
    -- still answering, which is the race this table exists to stop.
    token      TEXT NOT NULL,
    claimed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chat_sessions_updated ON chat_sessions(updated_at DESC);
-- A person's own conversations, newest first: what every listing reads once accounts are on.
CREATE INDEX IF NOT EXISTS idx_chat_sessions_owner ON chat_sessions(owner_id, updated_at DESC);

-- What the public record says about a candidate, as researched on one day. Versions rather than one
-- row per candidate: a dossier is a judgement made from what the web said at a moment, and running
-- it again next month produces another of those moments, not a correction of the first. A reviewer
-- keeps both, compares them, and deletes whichever they no longer want.
-- No foreign key, deliberately, and this is the same reason `tags` and `scholar` have none: every
-- rewrite of a candidate -- a re-ingest, a rescore, an h-index lookup -- is a delete and a reinsert
-- of that row, and a cascade would take hours of research with it without anybody asking. Removed
-- explicitly in `delete`, where the candidate really is going away.
CREATE TABLE IF NOT EXISTS research (
    candidate_id TEXT    NOT NULL,
    version      INTEGER NOT NULL,
    doc          TEXT    NOT NULL,
    computed_at  TEXT    NOT NULL,
    PRIMARY KEY (candidate_id, version)
);

CREATE INDEX IF NOT EXISTS idx_research_candidate ON research(candidate_id, version DESC);

-- Virtual interviews, versioned like research and kept for the same reason: an interview is a
-- judgement made on one day from what was known then, and the one before it is how a reviewer sees
-- what changed. No foreign key, for the reason `research` has none -- a rescore must not throw an
-- interview away -- so `delete` removes these explicitly.
CREATE TABLE IF NOT EXISTS interviews (
    candidate_id TEXT    NOT NULL,
    version      INTEGER NOT NULL,
    doc          TEXT    NOT NULL,
    computed_at  TEXT    NOT NULL,
    PRIMARY KEY (candidate_id, version)
);

CREATE INDEX IF NOT EXISTS idx_interviews_candidate ON interviews(candidate_id, version DESC);

-- One vector per candidate, for "who else is like this one". No foreign key, for the reason `tags`,
-- `scholar` and `research` have none: `_delete` is the first half of every upsert, and a cascade
-- would throw a corpus of vectors away on the next rescore -- an expensive thing to lose silently
-- when `text_hash` already says exactly when one has gone stale. `Store.delete` clears it.
-- What kind of work a candidate's career has been, judged once from the record rather than from
-- the document. Its own table for the reason `research` and `scholar` have theirs: it is decided
-- outside the extraction cascade, and `_delete` -- the first half of every upsert -- must not throw
-- away a judgement that a re-ingest of the same bytes would only reproduce. Removed explicitly in
-- `delete`, where the candidate really is going away.
CREATE TABLE IF NOT EXISTS focus (
    candidate_id TEXT PRIMARY KEY,
    field        TEXT NOT NULL,
    because      TEXT NOT NULL DEFAULT '',
    -- The career is something else, but there is real machine-learning work on the CV. Kept beside
    -- the field because it is exactly the candidate an exclusion would lose by accident.
    also_ai      INTEGER NOT NULL DEFAULT 0,
    -- A hash of the record text the judgement was made from. A re-ingest that rewrites the roles
    -- or the assessment leaves this not matching, and a judgement that no longer describes the
    -- record it was made from is treated as no judgement at all -- shown to nobody, and waiting to
    -- be made again -- rather than going on quietly excluding somebody on last month's reading.
    read_from    TEXT NOT NULL DEFAULT '',
    decided_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_focus_field ON focus(field);

CREATE TABLE IF NOT EXISTS embeddings (
    candidate_id TEXT PRIMARY KEY,
    model        TEXT NOT NULL,
    text_hash    TEXT NOT NULL,
    dimensions   INTEGER NOT NULL,
    vector       BLOB NOT NULL,
    computed_at  TEXT NOT NULL
);

-- Positions of the reviewer's own (`profiles.SavedPosition`), kept beside the profiles file's.
-- Read against the stored measures when a shortlist asks for one, so nothing in `candidates` is
-- written or rescored for them. `label_norm` is the casefolded label, unique so two saved positions
-- cannot be one choice in a picker.
CREATE TABLE IF NOT EXISTS saved_positions (
    id         TEXT PRIMARY KEY,
    -- The unit whose position it is ('' = install-wide). Labels are unique within a unit.
    unit_id    TEXT NOT NULL DEFAULT '',
    label_norm TEXT NOT NULL,
    doc        TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (unit_id, label_norm)
);

-- People who sign in (`cvscan.accounts`). The first row switches the install from the shared
-- password to accounts. `email` is stored casefolded; `id` is the identity, never the email.
-- `all_units`, with units on: a staff member's access to every unit's CV database. Off by default,
-- so new or promoted staff see nothing until granted; set for the staff of the moment units go on.
CREATE TABLE IF NOT EXISTS users (
    id            TEXT PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    role          TEXT NOT NULL,
    active        INTEGER NOT NULL DEFAULT 1,
    password_hash TEXT,
    created_at    TEXT NOT NULL,
    all_units     INTEGER NOT NULL DEFAULT 0
);

-- A signed-in browser. Only the token's SHA-256 is kept.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

-- A single-use link. `kind` 'invite' makes an account with a set email and role; 'reset' lets the
-- existing account `user_id` choose a new password. Only the token's SHA-256 is kept.
CREATE TABLE IF NOT EXISTS invites (
    id         TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    kind       TEXT NOT NULL DEFAULT 'invite',
    user_id    TEXT REFERENCES users(id) ON DELETE CASCADE,
    email      TEXT NOT NULL,
    role       TEXT NOT NULL,
    invited_by TEXT,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at    TEXT,
    -- With units on: the unit the person invited joins on accepting (`unit_members`).
    unit_id    TEXT
);

-- A login at the single sign-on provider linked to an account (`cvscan.sso`). `(issuer, subject)` is
-- the identity; `email` is what the provider last said, shown so people know which login is
-- linked, never used to find anyone. One login per provider per account.
CREATE TABLE IF NOT EXISTS identities (
    id           TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    issuer       TEXT NOT NULL,
    subject      TEXT NOT NULL,
    email        TEXT,
    linked_at    TEXT NOT NULL,
    last_used_at TEXT,
    UNIQUE (issuer, subject),
    UNIQUE (user_id, issuer)
);

-- A single sign-on attempt between leaving for the provider and coming back: the state (hashed),
-- the PKCE verifier and nonce, what it is for (`purpose` signin/link/invite), the account (link)
-- or link token hash (invite or reset) it is for, where to go after, and the hash of the browser
-- binding cookie. A link also keeps the hash of the session that started it, which must still be
-- that account's when the link is made. Used once, gone within minutes.
CREATE TABLE IF NOT EXISTS sso_flows (
    state_hash   TEXT PRIMARY KEY,
    purpose      TEXT NOT NULL,
    user_id      TEXT,
    session_hash TEXT,
    link_hash    TEXT,
    nonce        TEXT NOT NULL,
    verifier     TEXT NOT NULL,
    next_path    TEXT NOT NULL,
    binding_hash TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL
);

-- Every change to who may sign in and with what role, written in the same transaction as the
-- change: who made it (`actor_kind` user/service/cli/invite, and the user's id), what, to whom,
-- and the before/after values as JSON. Never holds a password, hash or token.
CREATE TABLE IF NOT EXISTS account_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         TEXT NOT NULL,
    actor_kind TEXT NOT NULL,
    actor_id   TEXT,
    action     TEXT NOT NULL,
    target_id  TEXT,
    detail     TEXT NOT NULL DEFAULT '{}'
);

-- Hiring templates (`cvscan.workflow.templates`): the YAML an admin is editing, and each published
-- version, frozen. A case points at a version, never at the template, so editing changes no case.
-- A template's `unit_id` is '' when shared by every unit, else the unit whose staff it is offered to.
-- `archived` marks a template deleted while cases follow it: gone from the list and refused to new
-- cases, its versions kept for those cases. A template no case followed is deleted outright.
CREATE TABLE IF NOT EXISTS templates (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    draft      TEXT NOT NULL,
    created_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    archived   INTEGER NOT NULL DEFAULT 0,
    unit_id    TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS template_versions (
    id           TEXT PRIMARY KEY,
    template_id  TEXT NOT NULL REFERENCES templates(id),
    number       INTEGER NOT NULL,
    source       TEXT NOT NULL,
    doc          TEXT NOT NULL,
    published_by TEXT,
    published_at TEXT NOT NULL,
    UNIQUE (template_id, number)
);

-- A hiring case: one candidate through one template version. The candidate's name is copied in,
-- so the case still reads after the candidate is removed. `unit_id` waits for units.
CREATE TABLE IF NOT EXISTS cases (
    id                  TEXT PRIMARY KEY,
    candidate_id        TEXT NOT NULL,
    candidate_name      TEXT NOT NULL,
    title               TEXT NOT NULL,
    position_ref        TEXT,
    template_version_id TEXT NOT NULL REFERENCES template_versions(id),
    unit_id             TEXT,
    state               TEXT NOT NULL DEFAULT 'open',
    outcome             TEXT,
    close_reason        TEXT,
    opened_by           TEXT NOT NULL,
    opened_at           TEXT NOT NULL,
    closed_by           TEXT,
    closed_at           TEXT,
    -- identified, or minimised: no candidate, no free text, no evidence; terminal for the workflow.
    -- `minimised_how`: request (an erasure) or retention.
    data_state          TEXT NOT NULL DEFAULT 'identified',
    minimised_at        TEXT,
    minimised_how       TEXT
);
CREATE INDEX IF NOT EXISTS idx_cases_candidate ON cases(candidate_id);

-- One row per stage of a case, copied from its template version when the case opens.
CREATE TABLE IF NOT EXISTS case_stages (
    case_id TEXT NOT NULL REFERENCES cases(id),
    idx     INTEGER NOT NULL,
    name    TEXT NOT NULL,
    state   TEXT NOT NULL DEFAULT 'waiting',
    -- The stage's own deadline (ISO-8601, UTC), which a `reveal: deadline` stage reveals at. Set
    -- when the stage opens (step 3); an assignment's deadline is that person's due date.
    deadline TEXT,
    -- Set when a coordinator opens the stage (`cvscan.workflow.stages`): from then on its rules
    -- and roster are fixed. `roster_size` is how many evaluators it opened with; a departure is
    -- replaced, or the stage is closed early, never quietly shrunk.
    opened_at    TEXT,
    opened_by    TEXT,
    roster_size  INTEGER,
    -- How and when evaluations became readable: all_submitted, deadline, closed, closed_early.
    -- Permanent. `revealed_submitted` is how many were in at that moment.
    revealed_at        TEXT,
    revealed_how       TEXT,
    revealed_submitted INTEGER,
    decided_at   TEXT,
    -- 1, then one more each time a decided stage is reopened.
    round        INTEGER NOT NULL DEFAULT 1,
    -- Free text stays here, for the case's people: the log never carries it.
    close_reason  TEXT,
    skip_reason   TEXT,
    reopen_reason TEXT,
    PRIMARY KEY (case_id, idx)
);

-- A person's part in a case: coordinator (stage NULL: the whole case), or chair, evaluator or
-- observer of one stage. Never deleted: a removal is recorded on the row. `replaces`: the assignment
-- an evaluator added after the stage opened stands in for.
-- `frozen_independence`: an evaluator's independence notes, frozen when the case is minimised and
-- the exposures they were computed from go; NULL while they are computed live. (Commented here, not
-- beside the column: SQLite's DROP COLUMN trips on a comment before a table's last column.)
CREATE TABLE IF NOT EXISTS assignments (
    id            TEXT PRIMARY KEY,
    case_id       TEXT NOT NULL REFERENCES cases(id),
    stage_idx     INTEGER,
    user_id       TEXT NOT NULL REFERENCES users(id),
    role          TEXT NOT NULL,
    deadline      TEXT,
    assigned_by   TEXT,
    assigned_at   TEXT NOT NULL,
    removed_at    TEXT,
    removed_by    TEXT,
    remove_reason TEXT,
    replaces      TEXT REFERENCES assignments(id),
    replace_reason TEXT,
    frozen_independence TEXT
);
CREATE INDEX IF NOT EXISTS idx_assignments_case ON assignments(case_id);
CREATE INDEX IF NOT EXISTS idx_assignments_user ON assignments(user_id);

-- A person's conflict-of-interest declaration for a case, one per person. `conflict` 0 is "no
-- conflict", which they may later change to a conflict; 1 is permanent: the person is out of the
-- case. `kind` says who recorded it: the person (declared) or a coordinator (entered).
CREATE TABLE IF NOT EXISTS case_declarations (
    case_id     TEXT NOT NULL REFERENCES cases(id),
    user_id     TEXT NOT NULL REFERENCES users(id),
    conflict    INTEGER NOT NULL,
    kind        TEXT NOT NULL,
    note        TEXT,
    recorded_by TEXT,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY (case_id, user_id)
);

-- An evaluator's answer in one stage. Version 1 is the original; each amendment (after the reveal
-- only) is a new version, so what was submitted before anyone else's was read stays as it was.
-- `state`: draft (its author alone reads it), submitted (immutable), or lapsed (a draft the reveal
-- overtook: frozen, still its author's alone). `after_reveal` marks anything submitted once the
-- stage's evaluations could be read.
CREATE TABLE IF NOT EXISTS evaluations (
    id             TEXT PRIMARY KEY,
    case_id        TEXT NOT NULL REFERENCES cases(id),
    stage_idx      INTEGER NOT NULL,
    assignment_id  TEXT NOT NULL REFERENCES assignments(id),
    user_id        TEXT NOT NULL REFERENCES users(id),
    version        INTEGER NOT NULL,
    answers        TEXT NOT NULL DEFAULT '{}',
    recommendation TEXT,
    state          TEXT NOT NULL DEFAULT 'draft',
    after_reveal   INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    submitted_at   TEXT,
    UNIQUE (assignment_id, version)
);
CREATE INDEX IF NOT EXISTS idx_evaluations_stage ON evaluations(case_id, stage_idx);

-- A stage's outcome, recorded by its decider with a rationale. Reopening supersedes it; the row stays.
CREATE TABLE IF NOT EXISTS stage_decisions (
    id            TEXT PRIMARY KEY,
    case_id       TEXT NOT NULL REFERENCES cases(id),
    stage_idx     INTEGER NOT NULL,
    round         INTEGER NOT NULL,
    outcome       TEXT NOT NULL,
    rationale     TEXT NOT NULL,
    decided_by    TEXT NOT NULL REFERENCES users(id),
    decided_at    TEXT NOT NULL,
    superseded_at TEXT,
    reopen_reason TEXT,
    basis         TEXT
);
CREATE INDEX IF NOT EXISTS idx_stage_decisions_stage ON stage_decisions(case_id, stage_idx);

-- The discussion on a stage, after it reveals. Never edited or deleted.
CREATE TABLE IF NOT EXISTS stage_comments (
    id         TEXT PRIMARY KEY,
    case_id    TEXT NOT NULL REFERENCES cases(id),
    stage_idx  INTEGER NOT NULL,
    user_id    TEXT NOT NULL REFERENCES users(id),
    body       TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_stage_comments_stage ON stage_comments(case_id, stage_idx, created_at);

-- Append-only log of a case: who (actor_kind user/service/system and the user's id), what, when.
-- Never holds evaluation text; written in the same transaction as the change it records.
CREATE TABLE IF NOT EXISTS case_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         TEXT NOT NULL,
    case_id    TEXT NOT NULL,
    actor_kind TEXT NOT NULL,
    actor_id   TEXT,
    kind       TEXT NOT NULL,
    detail     TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_case_events_case ON case_events(case_id, id);

-- What cvscan showed each person about each candidate that a stage may withhold, and when it first
-- did: cvscan's assessment, others' evaluations, a full decision. Kept across removal, reassignment
-- and cases; read to label an evaluation "not independent". Never holds the content itself.
-- case_id '' and stage_idx -1 for what the CV database showed, so the key has no NULLs in it.
CREATE TABLE IF NOT EXISTS exposures (
    user_id      TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    kind         TEXT NOT NULL,
    source       TEXT NOT NULL,
    case_id      TEXT NOT NULL DEFAULT '',
    stage_idx    INTEGER NOT NULL DEFAULT -1,
    first_at     TEXT NOT NULL,
    PRIMARY KEY (user_id, candidate_id, kind, source, case_id, stage_idx)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_exposures_candidate ON exposures(candidate_id, user_id);

-- The evidence a stage's evaluators read, fixed as the stage opened: the candidate's record as it
-- stood (the CV is its PDF's hash, so it cannot change) and the documents attached then, whose
-- bytes are kept in the store's own document copies. So every evaluator in the stage reads the
-- same thing, whatever is re-extracted, attached or detached while they work.
CREATE TABLE IF NOT EXISTS stage_evidence (
    case_id     TEXT NOT NULL REFERENCES cases(id),
    stage_idx   INTEGER NOT NULL,
    taken_at    TEXT NOT NULL,
    record      TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    -- 1 for a stage that was already open when the store gained evidence: kept at the upgrade,
    -- not as the stage opened, and said so to its readers.
    at_upgrade  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (case_id, stage_idx)
);
-- Units (docs/design/hiring-workflow.md, "Step 4b design: units"): departments, labs or teams of
-- the one institution an install serves. Off until an admin turns them on (`meta` key `units`).
CREATE TABLE IF NOT EXISTS units (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    name_norm   TEXT NOT NULL UNIQUE,
    created_by  TEXT,
    created_at  TEXT NOT NULL,
    archived_at TEXT
);
-- Affiliation: whose people a unit lists. Never access.
CREATE TABLE IF NOT EXISTS unit_members (
    unit_id  TEXT NOT NULL REFERENCES units(id),
    user_id  TEXT NOT NULL REFERENCES users(id),
    added_by TEXT,
    added_at TEXT NOT NULL,
    PRIMARY KEY (unit_id, user_id)
);
-- Access: a staff member's grant to a unit's CV database. Separate from affiliation, so a role
-- change or an affiliation never creates one.
CREATE TABLE IF NOT EXISTS unit_grants (
    unit_id    TEXT NOT NULL REFERENCES units(id),
    user_id    TEXT NOT NULL REFERENCES users(id),
    granted_by TEXT,
    granted_at TEXT NOT NULL,
    PRIMARY KEY (unit_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_unit_grants_user ON unit_grants(user_id);
-- A unit's record of a candidate. The CV beneath is shared; what the unit writes is its own.
-- Archived rather than deleted: kept for history and for retention to start from.
CREATE TABLE IF NOT EXISTS candidate_units (
    candidate_id TEXT NOT NULL,
    unit_id      TEXT NOT NULL REFERENCES units(id),
    how          TEXT NOT NULL,
    position_ref TEXT,
    added_by     TEXT,
    added_at     TEXT NOT NULL,
    archived_at  TEXT,
    archived_by  TEXT,
    -- The record's latest business activity, which the `records` retention period counts from:
    -- arriving, being referred or brought back, a document added, archiving, a case about the
    -- candidate closing in this unit or in none. A rescore or a lookup is not activity.
    active_at    TEXT,
    -- When retention expired it: out of the unit, its tags and documents gone. The row stays while
    -- the candidate does, so a formerly filed candidate never reads as unfiled.
    expired_at   TEXT,
    PRIMARY KEY (candidate_id, unit_id)
);
CREATE INDEX IF NOT EXISTS idx_candidate_units_unit ON candidate_units(unit_id, candidate_id);
-- Every change to units, affiliations, grants and records, in the same transaction as the change.
CREATE TABLE IF NOT EXISTS unit_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    at           TEXT NOT NULL,
    actor_kind   TEXT NOT NULL,
    actor_id     TEXT,
    action       TEXT NOT NULL,
    unit_id      TEXT,
    user_id      TEXT,
    candidate_id TEXT,
    detail       TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_unit_events_unit ON unit_events(unit_id, id);

CREATE TABLE IF NOT EXISTS stage_evidence_documents (
    case_id   TEXT NOT NULL,
    stage_idx INTEGER NOT NULL,
    digest    TEXT NOT NULL,
    filename  TEXT NOT NULL,
    bytes     INTEGER NOT NULL,
    kept      INTEGER NOT NULL,
    PRIMARY KEY (case_id, stage_idx, digest)
);
CREATE INDEX IF NOT EXISTS idx_stage_evidence_documents_digest ON stage_evidence_documents(digest);

-- Legal holds (docs/design/hiring-workflow.md, "Step 5 design"). While a hold is active nothing it
-- covers is deleted, by erasure, retention or any delete: a hold on a case covers the case and its
-- candidate; a hold on a candidate covers their corpus data and every case about them. Several may
-- cover one subject; each is released on its own. Never deleted while active.
CREATE TABLE IF NOT EXISTS holds (
    id             TEXT PRIMARY KEY,
    kind           TEXT NOT NULL,
    subject_id     TEXT NOT NULL,
    reason         TEXT NOT NULL,
    placed_by      TEXT,
    placed_at      TEXT NOT NULL,
    released_by    TEXT,
    released_at    TEXT,
    release_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_holds_subject ON holds(kind, subject_id);

-- What a hold preserved as it was placed: each covered candidate's record and documents, copied
-- like a stage's evidence, so a rescore or re-ingest after the complaint changes nothing preserved.
-- The CV itself is a document here too (its digest is the candidate's id).
CREATE TABLE IF NOT EXISTS hold_evidence (
    hold_id      TEXT NOT NULL REFERENCES holds(id),
    candidate_id TEXT NOT NULL,
    taken_at     TEXT NOT NULL,
    record       TEXT NOT NULL,
    PRIMARY KEY (hold_id, candidate_id)
);
CREATE TABLE IF NOT EXISTS hold_evidence_documents (
    hold_id      TEXT NOT NULL REFERENCES holds(id),
    candidate_id TEXT NOT NULL,
    digest       TEXT NOT NULL,
    filename     TEXT NOT NULL,
    bytes        INTEGER NOT NULL,
    kept         INTEGER NOT NULL,
    PRIMARY KEY (hold_id, candidate_id, digest)
);
CREATE INDEX IF NOT EXISTS idx_hold_evidence_documents_digest ON hold_evidence_documents(digest);

-- One row per erasure: who, when, on what request, and how much -- counts only, never a name, an
-- id or a digest of what was erased. `files_pending`: managed files the collector still owes.
-- The latest activity of a candidate's record outside units (docs/retention.md): a document added
-- or a case about them closing. Kept apart from those rows, so deleting a case under retention never
-- makes the record look older than it is. Removed with the candidate's corpus data.
CREATE TABLE IF NOT EXISTS record_activity (
    candidate_id TEXT PRIMARY KEY,
    at           TEXT NOT NULL
);

-- Each retention run, with its counts: what went, by kind, and nothing naming anyone.
CREATE TABLE IF NOT EXISTS retention_runs (
    id          TEXT PRIMARY KEY,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    trigger     TEXT NOT NULL,
    actor_id    TEXT,
    revision    INTEGER NOT NULL,
    counts      TEXT NOT NULL DEFAULT '{}',
    error       TEXT
);

CREATE TABLE IF NOT EXISTS erasures (
    id                 TEXT PRIMARY KEY,
    at                 TEXT NOT NULL,
    actor_kind         TEXT NOT NULL,
    actor_id           TEXT,
    request_ref        TEXT NOT NULL DEFAULT '',
    candidate_count    INTEGER NOT NULL,
    case_count         INTEGER NOT NULL,
    conversation_count INTEGER NOT NULL,
    files_pending      INTEGER NOT NULL DEFAULT 0,
    storage_pending    INTEGER NOT NULL DEFAULT 0,
    -- A re-applied erasure that left what a legal hold now covers: the next replay after the
    -- hold's release finishes it.
    deferred           INTEGER NOT NULL DEFAULT 0
);

-- PDFs automatic ingest must not read again: a keyed hash (HMAC, the key kept beside the erasure
-- journal, never here) of each erased CV's digest. Folder scans refuse them; an upload by staff is
-- a deliberate new application and is not refused. Rebuilt from the journal after a restore.
CREATE TABLE IF NOT EXISTS suppressed (
    mac    TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    at     TEXT NOT NULL,
    until  TEXT
);

CREATE INDEX IF NOT EXISTS idx_education_name ON education(display_name, candidate_id);
CREATE INDEX IF NOT EXISTS idx_education_country ON education(country);
CREATE INDEX IF NOT EXISTS idx_experience_employer ON experience(employer);
-- Composite: the filters test the token together with the candidate, so both belong in
-- the index or SQLite has to fetch rows to finish the predicate.
CREATE INDEX IF NOT EXISTS idx_skills_norm ON skills(skill_norm, candidate_id);
CREATE INDEX IF NOT EXISTS idx_languages_norm ON languages(language_norm, candidate_id);
CREATE INDEX IF NOT EXISTS idx_certifications_norm ON certifications(certification_norm, candidate_id);
CREATE INDEX IF NOT EXISTS idx_links_norm ON links(link_norm, candidate_id);
CREATE INDEX IF NOT EXISTS idx_candidates_scores ON candidates(education_score, experience_score);
CREATE INDEX IF NOT EXISTS idx_candidates_years ON candidates(years_experience);
CREATE INDEX IF NOT EXISTS idx_candidates_rank ON candidates(best_world_rank);
CREATE INDEX IF NOT EXISTS idx_candidates_gpa ON candidates(gpa_fraction);
CREATE INDEX IF NOT EXISTS idx_candidates_degree ON candidates(best_degree_level);
CREATE INDEX IF NOT EXISTS idx_candidates_publications ON candidates(publications_count);
CREATE INDEX IF NOT EXISTS idx_candidates_in_field ON candidates(education_in_field);
CREATE INDEX IF NOT EXISTS idx_candidates_featured ON candidates(featured);
CREATE INDEX IF NOT EXISTS idx_candidates_holds_doctorate ON candidates(holds_doctorate);
CREATE INDEX IF NOT EXISTS idx_candidates_h_index ON candidates(h_index);
CREATE INDEX IF NOT EXISTS idx_candidates_integrity ON candidates(integrity_flagged);
CREATE INDEX IF NOT EXISTS idx_tags_norm ON tags(tag_norm, unit_id);

CREATE VIRTUAL TABLE IF NOT EXISTS candidates_fts USING fts5(
    candidate_id UNINDEXED, name, text, skills,
    -- Explicit tokenizer: 'remove_diacritics 2' folds accents across the whole BMP, so a
    -- search for "Universite" finds "Université" and non-Latin scripts tokenize sanely.
    tokenize = "unicode61 remove_diacritics 2"
);
"""


#: Columns added to a table after it first shipped, as `{table: {name: declaration}}`. Tables and
#: indexes are covered by the `IF NOT EXISTS` clauses above, but those cannot add a column to a
#: table that already exists, so a store written by an earlier build needs these.
#:
#: Keyed by table rather than listing `candidates` alone, which is what it did until `focus` grew
#: a column and nobody could add it here. The result was a live store whose `user_version` read
#: the current number over a `focus` table missing `read_from`: browsing worked, and every single
#: `upsert` raised `no such column`, which is to say the corpus could no longer be added to. A
#: column added to any table needs a line here, and `test_store` now checks that from the schema
#: itself rather than trusting this list to be remembered.
ADDED_COLUMNS: dict[str, dict[str, str]] = {
    "users": {"all_units": "all_units INTEGER NOT NULL DEFAULT 0"},
    # `active_at` is filled in for older rows by `migrations._date_records`.
    "candidate_units": {"active_at": "active_at TEXT", "expired_at": "expired_at TEXT"},
    "invites": {"unit_id": "unit_id TEXT"},
    "templates": {"unit_id": "unit_id TEXT NOT NULL DEFAULT ''"},
    "case_stages": {
        "opened_at": "opened_at TEXT",
        "opened_by": "opened_by TEXT",
        "roster_size": "roster_size INTEGER",
        "revealed_at": "revealed_at TEXT",
        "revealed_how": "revealed_how TEXT",
        "revealed_submitted": "revealed_submitted INTEGER",
        "decided_at": "decided_at TEXT",
        "round": "round INTEGER NOT NULL DEFAULT 1",
        "close_reason": "close_reason TEXT",
        "skip_reason": "skip_reason TEXT",
        "reopen_reason": "reopen_reason TEXT",
    },
    "assignments": {
        "replaces": "replaces TEXT REFERENCES assignments(id)",
        "replace_reason": "replace_reason TEXT",
        "frozen_independence": "frozen_independence TEXT",
    },
    "candidates": {
        "publications_count": "publications_count INTEGER",
        "education_in_field": "education_in_field INTEGER NOT NULL DEFAULT 1",
        "featured": "featured INTEGER NOT NULL DEFAULT 0",
        "h_index": "h_index INTEGER",
        "positions": "positions TEXT NOT NULL DEFAULT ''",
        "field_doctorate": "field_doctorate INTEGER NOT NULL DEFAULT 0",
        "holds_doctorate": "holds_doctorate INTEGER NOT NULL DEFAULT 0",
        "ai_years": "ai_years REAL NOT NULL DEFAULT 0",
        "leadership_years": "leadership_years REAL NOT NULL DEFAULT 0",
        "research_years": "research_years REAL NOT NULL DEFAULT 0",
        "effective_h_index": "effective_h_index INTEGER",
        # No re-index and no version bump: every row written before this column existed was read
        # before the check existed, and 0 -- nothing found -- is all the store can say about it.
        "integrity_flagged": "integrity_flagged INTEGER NOT NULL DEFAULT 0",
    },
    # The fingerprint of the record a judgement was made from. Stores judged before it existed
    # carry '' and are treated as unjudged, because a judgement whose provenance the database
    # cannot show is one no reader here is entitled to trust.
    "focus": {"read_from": "read_from TEXT NOT NULL DEFAULT ''"},
    # Step 5: a minimised case keeps no candidate, free text or evidence ("Step 5 design").
    "cases": {
        "data_state": "data_state TEXT NOT NULL DEFAULT 'identified'",
        "minimised_at": "minimised_at TEXT",
        "minimised_how": "minimised_how TEXT",
    },
}


#: Columns earlier builds wrote and this one drops, as `{table: {column: its index}}`. Dropped
#: rather than left, because a column nothing writes any more reads NULL on every row a rescore
#: touches, and the analyst agent reads columns: an empty `science_role` told it there were no
#: scientists. `positions` and `field_doctorate` answer what they did -- `doctorate_in_field` was
#: an earlier build's flag for "the research ladder applies", unwritten since.
RETIRED_COLUMNS: dict[str, dict[str, str]] = {
    "candidates": {
        "science_role": "idx_candidates_science_role",
        "doctorate_in_field": "idx_candidates_doctorate",
    }
}


#: `meta` key holding the `SCORING_VERSION` the stored scores were computed with.
SCORING_KEY = "scoring_version"
#: `meta` key holding the fingerprint of the profiles file the stored positions were placed by.
PROFILES_KEY = "profiles"
#: Prefixed to that fingerprint, with a token of the rescore's own, while a rescore is under way.
RESCORING = "rescoring:"


#: The oldest SQLite that can run these writes. 3.35 is where `RETURNING` arrived, which is what
#: lets a research version be allocated by the statement that stores it and a chat message be
#: appended only while its turn still holds the conversation.
NEEDS_SQLITE = (3, 35, 0)


#: Bumped whenever an upgrade needs more than the `IF NOT EXISTS` clauses above -- currently, any
#: change that adds a filterable field. Recorded in `PRAGMA user_version`, and only *after* the
#: re-index that fills the new rows has finished, so an upgrade interrupted halfway (a crash, a
#: killed container, a second process opening the file meanwhile) is retried on the next open
#: rather than skipped because the schema already looks current.
SCHEMA_VERSION = 12
