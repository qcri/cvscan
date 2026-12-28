# Design: hiring workflows with independent evaluations

Status: **draft for approval** (2026-12-26). Nothing here is built yet.

## Why

cvscan stops at the shortlist. What happens next (interviews, scorecards, the committee's
decision) lives in email threads and spreadsheets, where the first opinion voiced anchors everyone
after it. This module lets an institution run its own hiring procedure inside cvscan, with each
evaluator's judgement recorded **before** they see anyone else's, the way ACL Rolling Review keeps
reviews hidden until all are in.

It has to fit any institution and any procedure: a faculty search, a three-round engineering loop,
a fellowship panel. So the procedure is data (a template), not code.

## Decisions taken

The four open questions went to a committee (gpt-6.3-astra and gemini-4-carbon, answering
independently, then once more after seeing each other's answers); the owner settled the one split.

| # | Question | Decision |
|---|---|---|
| 1 | Identity | **Local accounts first**, joined by single-use invite links that work without email. OIDC later as an extra sign-in method; SAML only through an OIDC broker. |
| 1b | Linking an SSO login to a local account | **Never automatically by email.** OIDC identities are keyed by `(issuer, subject)`; linking needs the user signed in to both, or a logged admin action. |
| 2 | cvscan's AI assessment while evaluating | **Hidden until the stage reveals** (default). Per stage: `after_reveal`, `after_submission`, `always`, `never`. |
| 3 | Chair reading evaluations before reveal | **Default `status_only`**; two opt-in modes give the chair flexibility (owner's call, 2026-12-26) — see [Chair access](#chair-access-before-reveal). |
| 4 | Tenancy | **One institution per install.** Departments and committees live inside it; a second organisation runs its own install. |

Raised by both committee members and adopted: access to the **existing** cvscan pages is cut down
to assigned cases ([Access](#access-to-the-rest-of-cvscan)); templates are versioned and a case
keeps its version; reveal cannot be undone; retention and erasure are configurable; conflicts of
interest are declared before an evaluator opens a case.

## Concepts

| Concept | What it is |
|---|---|
| **User** | A person with an account. Internal ID, never the email, is their identity. |
| **Unit** | A department, lab or team. Optional; scopes who coordinates what and which templates and candidates a unit sees. |
| **Template** | A reusable procedure: an ordered list of stages. Edited freely; each published edit is a new **template version**. |
| **Stage** | One step: its evaluation form, reveal rule, AI-visibility rule, chair-access mode, earlier-stage visibility, decision rule, quorum. |
| **Form** | The fields an evaluator fills: criteria (scale 1–N with anchors, pass/fail, choice, free text), required comments, an overall recommendation. |
| **Case** | One candidate through one template version, for one position. Started from the candidate sheet or the shortlist. |
| **Assignment** | A user's part in a stage of a case: evaluator, chair or observer, with a deadline. |
| **Evaluation** | One evaluator's answer to one assignment. `draft → submitted`, then after reveal optional **amendments**, each a new version with the original kept. |
| **Decision** | A stage's outcome (advance, reject, hold, or a custom label) or the case's final outcome, with a written rationale and the person who made it. |
| **Event** | One audit-log line: who, what, when, on which case. Append-only. |

## Roles

A role is held **per install** (admin, staff, member) or **per case** (everything else); one person
can coordinate one case and evaluate in another.

| Role | Can |
|---|---|
| Admin | Manage users, units, templates, retention, install settings. Does **not** read evaluations by being admin. |
| Staff | Install-wide: the whole CV database as cvscan works today, and inviting members. Scoped to granted units once units exist (a staff grant per unit, with an install-wide grant for compatibility). Being staff does not make anyone a case's coordinator. |
| Member | Install-wide: nothing until assigned to a case. |
| Coordinator (per case) | Given per case: start it, assign people, set deadlines, close stages, record decisions where the stage says so. A coordinator who is also an evaluator elsewhere is restricted there like any evaluator. |
| Chair | Runs a case: assigns, chases, closes stages, records decisions. **Evaluating is separate and optional:** a chair evaluates only if also given an evaluator assignment in that stage. Reads evaluations early only as the stage's chair mode allows. |
| Evaluator | See their assigned candidates' material, write their own evaluation, join discussion after reveal. |
| Observer | Read a case after reveal (HR, a dean). Never writes. |

## Independence rules

These hold on the **server**. The API never sends what a user may not see; hiding it in the page
is not a protection.

1. **Blind until reveal.** Before a stage reveals, an evaluator receives only their own evaluation.
   No other scores, comments, recommendations, averages or counts of "yes".
2. **What every assigned person may see before reveal:** who is assigned, who has submitted, when,
   who is late. Nothing about content.
3. **Reveal** happens by the stage's rule:
   - `all_submitted` — when every assigned evaluator has submitted;
   - `quorum_or_close` — the coordinator closes it once at least the quorum has submitted (covers no-shows);
   - `deadline` — at the deadline, with whatever is in;
   - `sealed` — never to evaluators; only the decider and observers see the evaluations.
4. **Reveal is permanent.** It cannot be undone: once read, independence cannot be restored.
5. **After reveal** evaluators see each other's evaluations, discuss in a thread on the stage, and
   may amend their own. Amendments are marked as made after reveal and the submitted version stays
   visible beside them.
6. **Earlier stages.** Each stage sets what its evaluators see of earlier stages: `nothing`,
   `decision_only` (default) or `full`.
7. **cvscan's AI output is an opinion too.** Scores, verdicts, assessment paragraphs, ranks,
   strengths and weaknesses, the virtual interview's verdict, research verdicts, and any ordering
   that reveals them follow the stage's AI-visibility rule (default `after_reveal`). The CV,
   documents, job description and criteria are always visible to assigned evaluators.
8. **Conflict of interest.** Before an assigned evaluator sees anything but the candidate's name,
   they declare no conflict or a conflict. A declared conflict, or one entered by the coordinator,
   removes them from the case **permanently**, including after reveal, and is logged.
9. **The policy is shown.** An evaluator sees the stage's rules (reveal, AI visibility, chair mode)
   before they start, so nobody is surprised about who reads their words when.

### Chair access before reveal

Per stage, one of:

| Mode | Chair sees before reveal | Chair may evaluate in the stage? |
|---|---|---|
| `status_only` (default) | Who is assigned, who submitted, when | Yes |
| `after_own_submission` | Submitted evaluations, once the chair has submitted their own; the chair's evaluation is then locked until reveal | Yes |
| `as_submitted` | Each evaluation as it is submitted | **No** — enforced; for non-voting HR or compliance readers |

A chair who is **not an evaluator** in the stage has nothing to submit, so `after_own_submission`
does not apply to them: they choose between `status_only` and `as_submitted`. The template sets the
mode per stage, and the case sets per stage whether the chair also evaluates; if the chair is not an
evaluator, a stage in `after_own_submission` treats them as `status_only`.

Every early read is an event in the log. Drafts are never readable by anyone but their author. A
stage's chair mode cannot be changed once anyone has submitted in it.

## Decision rules

Per stage, one of: **single decider** (a named role or person, often a chair who did not evaluate), **vote** (majority or a threshold
such as 3 of 4, optional veto by named people), or **consensus** recorded by the chair after
discussion. Whichever it is, a decision carries a written rationale and is attributed to a person;
the system never decides. A tally shown to the decider is a count of recommendations, not a verdict.

## Lifecycle

```
case:  open ─▶ stage 1 … stage n ─▶ closed (hired | rejected | withdrawn | custom)
stage: waiting ─▶ evaluating ─▶ revealed ─▶ decided          (skipped / reopened are logged exceptions)
```

- **No-shows:** the coordinator unassigns or replaces; `quorum_or_close` lets the stage go on.
- **Reopening** a decided stage needs a reason, is logged, and leaves submitted evaluations locked.
- **Withdrawal** closes the case; data then follows retention.
- **The same candidate, a new position:** a new case, linked to the earlier ones; whether evaluators
  see the earlier ones follows the earlier-stage visibility rule.
- **Versioning:** a case keeps the template version it started with. Any exception (a skipped
  stage, an extended deadline, a changed rule) records who, when, why, and before/after.

## Access to the rest of cvscan

This is the largest change and must ship **with** the workflow, not after it. Today anyone signed
in sees the whole corpus; an evaluator who could open the normal candidate page or search would see
the AI score and every other applicant.

| Surface | Admin / staff | Evaluator / observer |
|---|---|---|
| Candidate list, search, similar, rankings, shortlists, export, tags | As today, scoped to their unit if units are on | **No access** |
| Candidate sheet | As today | Only candidates in their active cases; AI fields stripped per the stage rule |
| Documents | As today | Their assigned candidates' documents |
| Chat agent (has a shell over all records) | As today; unavailable to anyone whose access is scoped to units, since it cannot honour a scope | **No access** |
| Research, virtual interview, ingestion, positions | As today | Read only, through the case, per the AI rule |

Enforcement is one dependency on every API route: the request's **principal** (user + roles) and a
**policy check** that every route declares. Routes that declare nothing are refused for
non-admins, so a route added later is closed by default. Serialisers take the principal and drop
fields the policy hides, so no route can forget to strip an AI score.

## Identity and sessions

- The **API owns identity** because the API enforces the rules. Tables: `users`, `credentials`
  (password hash, scrypt), `identities` (`issuer`, `subject`) for OIDC later, `sessions`,
  `invites` (single-use, expiring, hashed token).
- **First run:** `cvscan admin create` on the command line makes the first admin; there is no
  self-registration. Others join by invite links an admin (any role) or staff member (members
  only) creates, copy-paste or by email if SMTP is set. A forgotten password is a reset link an
  admin makes; the CLI is the break-glass path.
- **The web app** keeps its sign-in page; it now posts to the API, which sets a session the Next.js
  proxy forwards on every call. `CVSCAN_UI_PASSWORD` keeps working only while no user exists, as
  today's single shared login; creating the first admin switches the install to accounts.
- `CVSCAN_API_TOKEN` stays as a **service principal** for the CLI and scripts, with admin rights
  and no evaluation-reading rights.
- Per-install settings: session lifetime, invite expiry, allowed email domains, optional TOTP.

## Data model (new tables)

```
users(id, email, name, status, created_at)                    credentials(user_id, hash, updated_at)
identities(issuer, subject, user_id)                          sessions(id_hash, user_id, expires_at, …)
invites(token_hash, email, role, unit_id, expires_at, used_at)
units(id, name)                                               unit_members(unit_id, user_id, role)
templates(id, unit_id, name)                                  template_versions(id, template_id, number, doc JSON, published_at)
cases(id, candidate_id, position_ref, template_version_id, state, outcome, opened_by, opened_at, closed_at)
stages(case_id, index, state, revealed_at, decided_at)
assignments(id, case_id, stage_index, user_id, role, deadline, conflict, removed_at)
evaluations(id, assignment_id, version, answers JSON, recommendation, state, after_reveal, submitted_at)
comments(id, case_id, stage_index, user_id, body, created_at)
decisions(id, case_id, stage_index NULL=final, outcome, rationale, decided_by, decided_at)
events(id, at, user_id, case_id, kind, detail JSON)            -- append-only
```

The template's stage definitions live in `template_versions.doc` as JSON validated by a schema,
so a new kind of field or rule is a schema change, not a migration. Example:

```yaml
name: Faculty search
stages:
  - name: Interview
    form:
      - {id: research, label: Research record, scale: 5, anchors: {1: weak, 5: outstanding}}
      - {id: teaching, label: Teaching, scale: 5}
      - {id: notes, label: Comments, text: required}
    recommendation: [strong hire, hire, no hire, strong no hire]
    reveal: all_submitted
    ai_visibility: after_reveal
    chair_access: status_only
    earlier_stages: decision_only
    decision: {vote: majority}
    quorum: 3
```

## API (outline)

```
POST /auth/signin · /auth/signout · /invites · /invites/{token}/accept      GET /me
CRUD /users · /units · /templates   POST /templates/{id}/publish
POST /cases                         GET /cases?mine=1 · /cases/{id}
POST /cases/{id}/stages/{i}/assignments · /close · /reveal · /decision · /reopen
GET  /assignments/mine
PUT  /assignments/{id}/conflict · /assignments/{id}/evaluation   POST …/evaluation/submit · /amend
GET  /cases/{id}/stages/{i}/evaluations   (answers per the rules above, else 403)
POST /cases/{id}/stages/{i}/comments     (after reveal only)
GET  /cases/{id}/events · /cases/{id}/export
```

## Retention and erasure

- Per install, a retention period for each kind of data: CVs and documents, AI output, evaluations,
  discussion, decisions, events. The admin confirms these at setup.
- **Erase a candidate** removes the CV, documents, name, contact details, embeddings, AI output and
  free-text evaluations, and keeps an anonymised record: timestamps, numeric scores, decisions,
  events with personal fields blanked. A **legal hold** on a case suspends erasure and retention.

## Interface

- **Candidate sheet:** a *Process* tab — start a case, see its stages, and (per role) assignments,
  status, revealed evaluations side by side, discussion, decisions.
- **My assignments:** an inbox of what is due, with deadlines and the conflict prompt first.
- **Evaluation page:** the CV and documents on one side, the form on the other; the stage's rules
  in a short line at the top; AI panels absent until the rule allows them.
- **Admin:** users and invites, units, templates (YAML or form editor), retention.
- Screenshots and demos use the synthetic sample corpus only.

## Build order

Each step ships with tests and review, and is its own PR to main.

1. **Accounts and access** — users, invites, sessions, the principal, the default-deny policy on
   every existing route, the web sign-in. No workflow yet; on its own it replaces the shared password.
2. **Templates and cases** — template schema and versions, cases, assignments, conflict declaration.
3. **Evaluations and reveal** — forms, drafts, submission, the four reveal rules, chair modes, AI
   visibility, amendments, discussion, decisions, events. Split in two: **3a** (done) the
   evaluation core, the stage page and the case-scoped candidate packet; **3b** (done) hiding AI
   output on every corpus surface, gating conflicted staff off the candidate's corpus pages, an
   exposures ledger and per-stage evidence snapshots.
4. **Interface** — split in two: **4a** (done) the Process tab, the template form editor, the
   warning about parts in other cases, the inbox order; **4b** units.
5. **Retention and erasure**, then **OIDC**.

## Tests that prove the guarantees

- For every route and every role, a table-driven test that an evaluator gets 403 or a stripped
  body, generated from the route list so a new route without a policy fails the suite.
- Blindness: no response to evaluator B before reveal contains any byte of evaluator A's answers.
- AI visibility: under each rule, the AI fields appear and disappear at the right moment.
- Chair modes: `as_submitted` cannot submit; `after_own_submission` cannot edit after reading.
- Conflict: a conflicted user is refused everywhere on the case, before and after reveal.
- Reveal is irreversible; template edits do not change running cases; erasure leaves no CV text.

## Review round 1 (gpt-6.1-sol, 2026-12-26)

Verdict: not approvable as written; 25 findings, four blockers. How the design now answers them:

**1. Admins and the service token.** Workflow content (evaluations, comments, tallies, decision
rationales, events that carry content) is guarded by a **case check that applies to every
principal**, admins and the service token included; neither has implicit access. App admins are
trusted to manage accounts, so an admin *can* assign themselves to a case — but only prospectively,
visibly to the case, and an assignment made after a stage has begun is labelled. Anyone with the
host, the database or a backup is outside the guarantee, and the docs say so.

**2. Overlapping roles.** Restrictions **intersect** for content. While a person holds an
unsubmitted evaluator assignment for a candidate, every surface they reach — coordinator pages,
search, export, chat included — hides that candidate's AI output and other evaluations, whatever
their role. Participation narrows privilege; it never widens it.

**3. Exposure belongs to a person.** An `exposures` ledger records, per person and candidate, what
they have been shown (AI assessment, another evaluation, a revealed stage) and when, kept across
removal and reassignment. Assigning someone already exposed to what a stage hides is allowed only
with the assignment marked **not independent**, visible to everyone on the case. The guarantee is
narrowed honestly: independence from what cvscan disclosed after the case began; it cannot undo
earlier screening or off-platform knowledge.

**4. Rule changes cannot manufacture a reveal.** Every disclosure rule of a stage (reveal rule, AI
visibility, chair mode, earlier-stage visibility, quorum, roster) **freezes when the first evaluator
opens the stage**. After that the only disclosure-widening action is *close early*, which reveals
and stamps the stage permanently "revealed early — N of M submitted". Removing an outstanding
evaluator after the freeze is shown the same way.

Also adopted for steps 2–3, from the other findings:
- Initial submissions are immutable; at reveal, unsubmitted drafts freeze and anything submitted
  later is labelled "after reveal" (8). `sealed` is a separate audience rule, not a reveal (7).
- A disclosure matrix **by data category** (evaluation text, scores, tallies, rationales, AI output,
  generated documents, events) enforced in shared access functions that exports, downloads and
  streams also use (5, 17); generated artifacts are classed as AI output, not candidate material.
- Conflict clearance gates every candidate resource, including documents and exports (6).
- Tallies and decisions become available only after reveal, to the named decider (9); roster,
  quorum and vote semantics are defined exactly before step 3 starts (10, 21).
- Authoritative state in tables (stage deadline, frozen rules, roster version, decider, round
  number), transitions as conditional updates in one transaction with their event (11, 12).
- Cases get an owning unit (13). The evaluation packet (CV, documents, criteria, AI output) is
  snapshotted per stage so every evaluator sees the same evidence (20).
- Principal-dependent responses are `Cache-Control: private, no-store` (16). Events have actor
  types (person, service, system) and never carry evaluation text or secrets (23).
- Erasure is described as deletion plus pseudonymisation, not anonymisation; free text in comments
  and rationales is erased too (19).
- Scope claim narrowed: ordered stages, one form per stage, per-candidate decisions. Parallel
  panels, slate decisions, branches and anonymous reviewer identities are not supported yet (22).
- Tests: noninterference style — vary evaluator A's content, assert B's observable responses are
  identical except permitted status — plus role-combination, exposure-history and race tests (24).

**Step 1 as built (accounts):** browser requests carry only the person's session; a bad or missing
session fails closed and never falls back to the service token (14). Accounts cannot be deleted,
only switched off, so the switch from the shared password is one-way. Switching off, a role change
or a password change ends sessions at once (25). Invite links are bearer credentials: they prove
possession of the link, not identity (15). Passwords use scrypt (standard library) rather than
argon2id, to add no dependency.

## Not in scope

Scheduling and calendars, candidate-facing portals, offers and onboarding, email beyond invites and
reminders, multi-organisation hosting, calibration analytics.

## Conceptual implementation review of step 1 (2026-12-26)

gpt-6.3-astra, gemini-4-carbon and gpt-6.1-sol reviewed the step-1 code independently for
conceptual problems only. What changed:

1. **Every route is declared**, and an undeclared one is admin-only (it was open to coordinators,
   contrary to "refused for non-admins" above). A test fails if a route is not declared. Account
   listing and inviting have their own level, never open before accounts exist.
2. **The service is chosen, not inferred.** It was "token present, web marker absent", so a web
   server left on an older version passed its users through as admin. Now a script must send
   `X-Cvscan-Via: service` with the token. (Separate credentials for the web app and for scripts
   remain a later option.)
3. **Coordinator is no longer an account role.** The install-wide role is *staff* (the CV
   database); case coordination is a per-case assignment (step 2).
4. **Staff invite members** and see the account directory, so committees do not wait on an admin.
5. **Reset links** for forgotten passwords, from People; the CLI is for when no admin can sign in.
6. **Name and email edits** keep the user id, so history follows the person.
7. **Account history** (`account_events`), written in the change's transaction, from step 1 rather
   than step 3: who made, re-roled, switched off or reset whom, and when.
8. **`CVSCAN_ACCOUNTS=required`** makes accounts a deployment setting, not a fact read off the
   database, so restoring an old backup cannot reopen the shared password.
9. **The API marks responses `private, no-store`** itself rather than relying on the web proxy.

Rejected: "the HTTPS check ignores CVSCAN_TRUST_PROXY" (the existing check behaved the same; the
two were merged), and "accepting an invite while signed in replaces the session" (a deliberate act
that needs a new password). Carried to step 2: the chat agent cannot honour a unit scope.



## Step 2 review (gpt-6.3-astra, gemini-4-carbon), carried to step 3

- **Recusal is always possible.** A conflict is recordable even by a case's last coordinator. The
  case then needs a coordinator, and an admin appoints one. Step 3 must keep this: a recusal
  after a stage has started needs an audited **replacement** (the original assignment and its
  removal stay on record). If no one can be found, the stage is marked as needing intervention,
  so quorum and decision rules cannot become impossible to meet.
- **Conflict clearance must gate the corpus too.** A staff member with a conflict, or with a
  declaration still owed, for a candidate must not read that candidate's pages, documents,
  search hits or chat context. Members need a case-scoped candidate packet, filtered by the
  stage's `ai_visibility`.
- **`sealed` semantics.** Evaluators never see each other's evaluations. The decider and observers
  read them when the stage closes. The chair's access before then follows `chair_access`.
  `consensus` and `after_own_submission` are refused with `sealed`.
- **A stage-wide deadline** (`case_stages.deadline`, UTC) drives `reveal: deadline`. An
  assignment's deadline is only that person's due date.

## Step 3a review (gpt-6.3-astra, gemini-4-carbon, then gpt-6.1-sol), carried to step 3b

Fixed in 3a: roster places refilled from their latest holder only; a replacement never someone who
could have read the stage (a part in it or a later stage, or coordination); submission carries the
confirmed answers; one definition of who may decide, checked at opening; evaluators who had not
submitted by the reveal (and replacements) read nobody else's evaluation until they submit, and
only the outcome of an earlier decision; no first evaluation after a decision; each AI-visibility
rule judged on its own terms; a decision bound to the evaluations its decider read; reasons for
replacements and reopenings kept per act; the candidate packet only for the case's people; early
reads logged once per new submission read.

Carried to 3b, with the exposures ledger: what a person has already been shown elsewhere in the
case. A coordinator or observer of an earlier stage, or an evaluator who has seen cvscan's
assessment there, can still be assigned to evaluate a later stage whose rules would have withheld
it. Refusing outright would forbid the common panel that sits on every stage, so 3b records each
exposure and labels the evaluation as not independent.

## Step 3b as built

- **Narrowing, not stripping.** A candidate the corpus would have to show stripped (an evaluator
  under a hiding AI rule) is left out of the corpus altogether for that person, like a conflicted
  or undeclared one. Stripping field by field across a dozen surfaces would leave orderings and
  counts that still reveal the score; leaving the candidate out leaves nothing to leak, and the
  person reads them through the case under the case's rules. One rule decides it
  (`cvscan.workflow.narrowing`), the same `assessment_visible` the packet uses.
- **Enforced in one place for routes that name a candidate** (the app-wide access check refuses any
  route with a `{candidate_id}` the person may not see), and per route for lists. A test calls
  every staff GET route as a narrowed person and fails if any byte of the candidate appears.
- **The assistant** (the chat-agent question) is off for anyone narrowed: it has a shell over the
  whole store, and no filter on its inputs could keep one candidate out of what it reads.
- **The hidden count says nothing about anyone:** it counts every left-out candidate, never those
  matching the filters, so a search cannot ask whether a hidden candidate scores above a line.
- **Exposures** are kept at the first showing per person, candidate, kind, source and stage. The
  label is computed from them against each stage's rules, so it never drifts from the rules.
  Coordinators and observers become exposed by what they actually read, not by their role.
- **Evidence** is copied in the opening's transaction; documents go into the store's own
  content-addressed copies, which the document clean-up now leaves alone while any stage evidence
  holds them. Erasure (step 5) must remove these copies and the exposure rows with the candidate.
- **Review follow-ups kept for later steps.** (1) A person is still a PDF: conflicts and
  narrowing reach the person's other records through a shared email, but an audited, manual
  person link belongs with step 5's erasure, which must also erase by person. (2) Concurrent
  roles in two cases about one candidate (a coordinator here, a blind evaluator there) are
  surfaced as "not independent" after the fact; the step-4 assignment form should warn before
  assigning. (3) The assistant being off while anything is hidden is a real cost for staff on long
  searches; the way back is an agent run over a copy of the store without the hidden records.
  (4) Candidate deletion keeps cases, stage evidence and exposures; step 5's erasure removes them,
  and works for an admin with a conflict (from the command line, which is never narrowed).

## Step 4a as built

- **The form editor edits the YAML, not a copy of it.** Each change is applied to the parsed YAML
  document (the `yaml` library's document model) and written back, so comments, key order and
  quoting survive a round trip through the form. A template stays one text; the form is a view of
  it, and the server's checks stay the only judge of validity.
- **Parts in other cases** (review follow-up (2) of step 3b) are named in the assign form, from
  `GET /cases/{case_id}/other-cases`: open cases only, about the same person (records sharing an
  email count), coordinators only. It warns rather than refuses: a small department may have no one
  else, and the "not independent" label still records what happens.
- **The inbox order** is computed in the browser from `/assignments/mine`: conflict question,
  overdue, by deadline, undated, waiting, nothing to do. Deadlines are read as the API reads them
  (a date is due at the end of that day, UTC).
- **Review round (gpt-6.3-astra, gemini-4-carbon).** Taken: assigning waits for the independence
  checks, and a failed check needs a deliberate choice; the overlap answer separates *that* a part
  exists from *which* cases the asker may read (`unseen`), ready for units; a half-written draft
  sends the form's user to the YAML tab instead of failing; scale words are a mapping, lists of
  words are edited item by item (comments kept), and text over several lines becomes a block;
  moments without a zone are UTC in display as in ranking; a chair's decision is in the inbox; the
  Process tab counts the person's other records. Not taken: hiding stage states from members of a
  case. The case page has shown every stage's state to everyone on the case since step 2: where a
  stage stands is the procedure, not its content, and `earlier_stages` governs evaluations and
  rationales, which stay hidden.

## Step 4b design: units (reviewed by gpt-6.3-astra and gemini-4-carbon, then gpt-6.1-sol)

**Scope.** One institution per install; units are departments, labs or teams inside it. A unit
scopes which candidates a staff member's CV database holds, the unit's own annotations on them,
which positions and templates they use, and which cases they may open. Units are off until an admin
turns them on (an install setting, `units: on`); off, cvscan behaves exactly as today. Turning
units on is one-way, and archiving the last unit never turns them off.

### Authority stays where it is

- **Coordination stays per case** (step 1: being staff never makes anyone a case's coordinator).
  A unit grant lets staff browse the unit's candidates and **open** a case for the unit (the opener
  becomes its first coordinator). Seeing that a unit's case exists (title, template, stage states,
  coordinators) is allowed to the unit's staff on the Process tab and the Cases page; reading or
  changing its workflow content needs a part in the case, as today.
- **Affiliation is not authority.** Two tables: `unit_members(unit_id, user_id, added_by, added_at)`
  (affiliation: whose people a unit lists) and `unit_grants(unit_id, user_id, granted_by,
  granted_at)` (staff access to the unit's CV database). A role change or an affiliation never
  creates a grant.
- **Install-wide access is an explicit grant:** `users.all_units` defaults to **0**; turning units on
  sets it to 1 for staff existing at that moment (compatibility). New or promoted staff start with
  no access until an admin grants units or install-wide access. Admins always see everything.
  Removing a staff member's last grant leaves them an empty CV database; it never widens.

### The unit's recruitment record

- `candidate_units(candidate_id, unit_id, how, position_ref, added_by, added_at, archived_at)`: a
  unit's record of a candidate (how: upload, ingest, sourced, position, referral, manual). The CV,
  its extraction, documents the candidate sent, and cvscan's AI-derived material (score, research
  dossier, interview plan, field judgement -- all computed from the CV and the public web, not
  written by a unit) are shared beneath it, content-addressed as today.
- **What a unit writes is the unit's:** `tags.unit_id` and `saved_positions.unit_id` (NULL =
  install-wide/legacy, seen by install-wide staff and admins). A unit sees and edits only its own
  tags and positions; tag lists and facets come from the tags the viewer may see. Chats are already
  private to their owner (step: private chats) and stay so.
- **Re-uploading a PDF that is already in the store** creates the uploader's unit record (shared
  CV beneath), and shows nothing another unit wrote: no tags, no positions, no other unit's name.
- **Archiving, not detaching:** a unit's record is archived (hidden from the unit's CV database,
  kept for history and retention) and cannot be archived while the unit has an open case for the
  candidate (409, naming the case). Referral to another unit (an explicit action) creates the other
  unit's record; it copies nothing the first unit wrote.
- `positions` (saved) carry a unit; uploading or adding candidates into a unit's position creates
  their record in that unit.

### Scoping

- **CV database** for scoped staff: candidates with an unarchived record in their units. One
  per-person access value beside step 3b's narrowing: `scope` (an allow-list of units, or
  install-wide) and `hidden` (case-driven). Out-of-scope candidates are simply absent -- never
  counted as hidden; the hidden count counts only in-scope candidates withheld by a case.
  Enforced in the same two places as narrowing: the app-wide check on routes naming
  `{candidate_id}` (answered as not found, like a case outside one's part) and the SQL of every list,
  search, export, ranking and similar-candidates query, so rankings are computed over the scope.
- **The assistant** is off for scoped staff (it has a shell over the whole store).
- **Metadata about other units is not disclosed:** a candidate's page shows only the viewer's units;
  the Process tab and Cases page list the viewer's units' cases and cases they have a part in; the
  other-cases warning at assignment says only that "this person has other recruitment
  responsibilities about this candidate that may affect independence" when the overlapping case is
  outside the asker's view (no count, no unit), and names cases the asker can see.
- **Cases** carry `unit_id`, fixed when opened, from the candidate's records in units the opener
  holds; a case references the unit record it was opened from. Cases opened before units were on
  have no unit and belong to install-wide staff and admins.
- **Templates:** `templates.unit_id` NULL (shared) or a unit (offered to its staff); admins write
  templates.
- **People:** scoped staff see their units' affiliated people and invite members into a unit they
  hold; an existing account can be affiliated by exact email (no answer reveals whether an email
  that is not affiliated exists). **Assign someone** lists the case unit's people and any account
  found by exact email (cross-department committee members).
- **Units archived:** no new records, uploads, cases, templates or invites into it; it cannot be
  archived with open cases; grants to it stop giving corpus access; its records and closed cases
  stay for history and retention.

### Step 5 interplay

Retention runs per unit record (start: the record's last activity -- its archive date, its latest
case's closing) and per case, never per CV; the shared CV and derived material go only when no
record, case or stage evidence still needs them. Erasure by person removes every record, case,
evidence copy, exposure and tag; events are pseudonymised, not deleted. OIDC signs into an existing
account; group claims never create grants.

### Not in 4b

Unit administrators (delegation), moving cases between units, multi-unit cases (a joint search has
one owning unit and cross-unit members), per-unit retention settings.

**Final review (gpt-6.1-sol) adopted.** (1) Authorship is not an access boundary: documents that
arrive with a unit's application (`documents.unit_id`, the ingesting or attaching unit) belong to
that unit's record; only the CV, its extraction and AI material computed from the CV and the
public web alone are shared. (2) Every read and change of a unit-owned object (a tag, a saved
position, a document) resolves the object's own unit and checks it, beside the candidate check;
a destination unit given by the client is checked too; case participation never confers corpus or
annotation access. (3) For step 5: every retention subject has a start (a record's `added_at`,
advanced by named activity), and legacy candidates in no unit fall under an install-wide record.
(4) For step 5: erasure resolves an audited set of candidate ids for the person (explicit links
between CV versions, never a blind merge by email) before traversing records, cases, evidence and
exposures; kept events lose identifying links.

## Step 4b as built

As designed, with these choices made while building and reviewing it (gpt-6.3-astra and
gemini-4-carbon, then gpt-6.1-sol and its confirmation round):

- **Turning units on** gives `all_units` to the staff whose accounts are active at that moment, so
  nobody loses access at the switch; staff made, promoted or switched back on later start with no
  unit. One-way.
- **Unfiled** means never filed: the corpus from before units and uploads into no unit. A candidate
  archived from every unit is not unfiled (that was a choice) and bulk filing leaves them. Bulk
  filing is one transaction and refuses an archived unit.
- **Filing after ingest** is all-or-none and runs after the CVs are read: a unit archived meanwhile
  is a 409 that says the CVs are stored in no unit; a CV that turns out to be someone a case hides
  from the sender (the same email) is not filed. A restored record takes the new arrival's how and
  date, which retention counts from.
- **Saved positions:** a unit's position gets a random id suffix, so an id never says that another
  unit used the same title; label clashes are checked inside the write against the stored unit.
- **Template versions** are readable to staff who see the template's unit, or who take part in a
  case following it; otherwise they answer as missing.
- **Documents sent twice** (two units, two places) are one document: listed from the copy still
  present, served and frozen from the first copy that verifies against the digest.
- **The web** resolves every unit choice through one rule (`resolveUnitChoice`): wait until the
  units are known; use a scoped person's only unit; never send a unit that has gone, nor turn it
  into "no unit".
- **Declined from review:** listing a document hashes nothing (a size check only, so a listing of
  many scans stays cheap); a copy replaced with other bytes of the same length can still name the
  listing, while serving and stage evidence use the first copy that verifies.

## Step 5 design: retention, erasure, holds

Personal data leaves cvscan two ways: **erasure** of one person, on request, by an admin; and
**retention**, periods after which data goes by itself. They share their mechanics (one disposition
code path, one file collector, one hold check) but not their policy: retention removes what a
period has ended for; erasure removes the person now, whatever the periods say, except under a
hold. What stays after either is **pseudonymised, not anonymous**, and the docs never say otherwise.

Delivered in three PRs: **5a** holds, erasure and the machinery under both (nothing is deleted on a
schedule yet); **5b** retention periods and the sweep; **5c** OIDC sign-in.

### Data states

| Subject | States | Notes |
|---|---|---|
| A unit record (`candidate_units`) | live → archived → **expired** | Expired rows stay while the candidate does, so a formerly filed candidate never turns "unfiled" again (step 4b's definition). |
| The install-wide record | exists only for a candidate never filed in any unit | Units off: every candidate has one. Never inferred from "no live unit rows". |
| A candidate's corpus data | present → **removed** | The CV and everything derived from it; see the contract. |
| A case | identified → **minimised** → deleted | `cases.data_state`, `minimised_at`. Minimised = no candidate, no free text, no evidence. |

A minimised case is terminal for the workflow: no reopening, assigning, evaluating, deciding,
evidence or link to a live candidate. Its page and export use a restricted view: template version,
stages and their dates, roster (staff stay named: they are accountable, not the subject),
submitted structured answers, outcomes, the frozen independence labels, and "Removed under the
retention policy" or "Removed on request" where text or evidence was. `candidate_id` and
`candidate_name` become `''`; the case's own random id is the only identifier left, so two
minimised cases of one person are not linkable through cvscan.

### Holds

- `holds(id, kind, subject_id, reason, placed_by, placed_at, released_by, released_at,
  release_reason)`, `kind` = `candidate` or `case`. Several holds may cover one subject; each is
  released on its own. A hold on a case covers that case and its candidate; a hold on a candidate
  covers the candidate's corpus data and every case about them. Candidates can be held before any
  case exists (a complaint at screening).
- **One check, every destructive path**: `Store.held(conn, candidate_ids, case_ids)`, called inside
  the deleting transaction by: candidate delete (page, API, CLI), detaching a document, deleting a
  research or interview version, deleting a conversation that includes a held candidate,
  erasure, retention. A refused delete answers 409 "On legal hold".
- Admins place and release holds (candidate page, case page, `cvscan hold ...`); reasons are seen by
  admins only. Active holds never expire; released ones follow the events period (5b).

### The personal-data contract

Every table and column is classified in code (`cvscan.store.disposition`): what corpus removal,
case minimisation and erasure do to it. A test fails when a table or column is added unclassified,
and a canary test fills every classified field of a synthetic person (name, email, phone, ORCID,
filename, source path, a distinctive sentence, the PDF digest) plus an unrelated person sharing a
document, erases the first, then searches every table, JSON value, the full-text index and every
managed file: the canaries survive nowhere outside the contract's stated exceptions, and the other
person is unchanged.

**Corpus removal** (erasure, or the last record expiring under 5b): the candidate row and its child
tables, the full-text rows, scholar, research, interviews, field of work, embedding, links, every
tag and document row of every unit, every unit record, `unit_events.candidate_id` set to `''` and
details rebuilt from an allow-list, the original PDF and kept copies nobody else refers to, and
conversations whose candidate list includes them (with their agent workspace and harness
directories). Exposures stay while an identified case needs them for its labels.

**Case minimisation** (erasure, or `case_content` under 5b):
- `cases`: candidate id and name `''`; title replaced by the position's label or the template's name;
  `close_reason` cleared; `data_state = 'minimised'`.
- `case_stages`: close, skip and reopen reasons cleared. `assignments`: remove and replace reasons
  cleared. `case_declarations`: notes cleared; the conflict flag stays.
- `evaluations`: drafts and lapsed drafts deleted. Submitted versions keep only answers whose field
  the case's frozen template declares as scale, pass/fail or choice and whose value is one of its
  options; anything else, unknown or malformed, is dropped. The recommendation stays only if it is
  one the template offers. Each keeps its **independence label, frozen** at minimisation (computed
  from exposures first; unknown when the history is incomplete, never "independent" by default).
- `stage_decisions`: rationale and reopen reason replaced by a removal marker; outcome, decider,
  round and basis stay. `stage_comments`: deleted; the count is logged.
- `stage_evidence`, `stage_evidence_documents`: deleted; files collected.
- `exposures` of the case deleted; the candidate's corpus exposures go once neither a corpus record
  nor an identified case of theirs remains.
- `case_events`: details rebuilt from a per-kind allow-list (stage, round, outcome, count, template
  version, staff ids); `case.opened` loses its candidate id.

**Not candidate data, not touched:** accounts, sessions, invites, account events (expired sessions
and invites are cleaned under 5b), templates, saved positions, units and grants.

**Other conversations** (not listing the person, but possibly naming them): never rewritten.
Erasure reports conversations whose text, steps or title contain the person's email, or their full
name as whole words when the name is at least two words and not shared by another candidate or an
account; the admin sees owner, date and match count (not the text) and may delete them whole,
each ticked. The docs say a first name or a description cannot be found this way.

### Erasure

- **Who:** admins, from a candidate's page, a case's page (for a case whose candidate is already
  deleted) or `cvscan erase`. Erasing does not grant reading: the preview shows record names,
  emails, units, case titles and states, counts, and blockers -- never evaluations, notes or hold
  reasons. In the web, if any record in scope is hidden from the acting admin (a conflict or a
  blind role), the preview says so and stops: another admin, or the command line, which is never
  narrowed, completes it. Nothing is silently left out.
- **Scope, verified per request:** cvscan suggests the person's other records and cases with the
  reason for each (same email; same name on a case whose candidate is gone); nothing is included
  without being ticked, and records can be added by id. The person's identity and the request's
  authority are checked outside cvscan; the admin records the request reference (free text kept in
  the erasure record, so keep it free of the person's name).
- **Blockers:** any hold in scope (409, naming the cases the admin may see). Open cases are listed
  and must each be ticked "End this case": the case closes with no hiring outcome, close category
  `erasure`, its open stages close, drafts are deleted, and the event says an admin ended it.
- **Bound to its preview:** `POST /erasures` carries the preview's fingerprint; execution re-plans
  inside `BEGIN IMMEDIATE`, and any change (a new case, record, hold or document) answers 412 with a
  fresh preview.
- **Record:** `erasures(id, at, actor_kind, actor_id, request_ref, candidate_count, case_count,
  conversation_count, files_pending)` -- counts only, no digests, names or tokens.
- **Survives restores and rescans:** each erasure appends to an erasure journal **outside** the
  database (`<data>/erasures.jsonl`): the erasure id, keyed hashes (HMAC with an install secret) of
  the erased PDF digests, and the minimised case ids. Ingest refuses a PDF whose keyed hash is in
  the journal (`--force` overrides, logged), so tomorrow's folder scan does not bring the person
  back; `cvscan erasures reapply` re-runs the journal after a database restore. The result also
  lists source files of the person still in watched folders outside the store: cvscan deletes only
  its own copies, and says so.
- **Writes in flight:** research, interviews, focus, embeddings, scholar, documents, tags and unit
  records are written only if the candidate still exists, checked in the writing transaction; a
  chat turn whose conversation was deleted discards its answer.
- **Storage:** connections use `PRAGMA secure_delete=ON`; erasure ends with an FTS optimise and a
  WAL checkpoint. The docs state what this does not cover (filesystem snapshots, backups) and give
  a backup protocol: restore into a closed environment, run `cvscan erasures reapply`, then serve.

### One file collector

Managed files (original PDFs, kept document copies, chat workspaces and harness directories) are
deleted only by a reachability collector: it holds the database's write lock while it reads what
the tables reference and removes what they do not. Any writer that adds a reference to an existing
file does so in a write transaction that first checks the file is there (copying it again if not),
so a reference and the collector can never cross. It runs after every erasure or delete, at start-up,
and daily; failures are reported (`files_pending`) rather than counted as done.

### Retention (5b)

Settings per install (admin → Data retention; `cvscan retention ...`). Each is **not set**, *keep*,
or a number of days; until set, nothing is deleted and the page says retention has not been set up.

| Setting | Removes | Counted from |
|---|---|---|
| `records` | A unit record (→ expired) with that unit's tags and documents; the install-wide record; when none is left: corpus removal | The record's latest business activity: arriving, being referred or brought back, a document added to it, archiving, closing of a case about the candidate in that unit or in no unit. A rescore or lookup is not activity. |
| `case_content` | Case minimisation | The case's closing |
| `case_history` | The minimised case itself, with its events | The case's closing |
| `research` | Research dossiers and virtual interviews (named as such; other AI output lives in the record and goes with it) | When made |
| `chats` | Conversations | Last message |
| `events` | Unit and account events, released holds, the skipped-files list, journal entries | When written |

Never removed by retention: anything held; a record, or research, of a candidate with an open case
(in that unit, or in no unit); the corpus data of a candidate with any record left; events of an
open case. Expired sessions and unused invites go 30 days after expiry, without a setting.

The sweep plans per subject and acts per subject, each in its own `BEGIN IMMEDIATE` transaction
that re-checks eligibility. The command line is the canonical runner (`cvscan retention run
[--dry-run]`, for cron or a timer); the API also runs it once a day, using `meta`'s last-run time
claimed in a write transaction (no lease). The page shows the preview grouped by unit and kind,
with what is protected and why, as of when it was computed; *Run now* carries the preview's
fingerprint and refuses a changed plan. Each run is recorded with its counts.

### Not in step 5

Retention per unit. A persistent person graph (scope is verified per request). Staff-account
retention beyond sessions and invites. Deleting files in folders cvscan watches but does not own.

### Settled after gpt-6.1-sol's review

- **Journal before the commit.** Erasure writes an *intent* line (erasure id, keyed hashes of the
  PDF digests, case ids, conversation ids) and fsyncs it before the database commits, then a *done*
  line after. `cvscan erasures reapply` executes every intent idempotently, so a crash on either
  side of the commit ends erased. The journal and its key live at `CVSCAN_ERASURE_JOURNAL`
  (default `<data>/erasure-journal/`, mode 0700), never in the database, and the docs say to back it
  up apart from the database (a database restore must not roll it back). Entries are kept for the
  `backups` setting (how long the operator keeps backups; default 90 days), then dropped.
- **Holds preserve, not only refuse.** Placing a hold snapshots each covered candidate's record and
  documents (the stage-evidence mechanism: `hold_evidence`, `hold_evidence_documents`, files kept
  by the collector), so a rescore or re-ingest after the complaint cannot change what is preserved.
  A case hold covers that case and its candidate's corpus, not their other cases.
- **Stale work.** `meta.removal_generation` goes up with every corpus removal or minimisation. Slow
  work (research, interviews, h-index lookups, field of work, embeddings, chat turns) reads it at
  start and writes only if it is unchanged, else discards and says why ("the store changed while
  this ran; run it again"); a discarded chat turn removes its own files. Ingest checks the
  suppression list inside its writing transaction.
- **Suppression** is a database table (`suppressed(mac, reason, until)`, keyed hash only), rebuilt
  from the journal by `reapply`. It blocks *automatic* ingest (folder scans, `cvscan ingest` without
  `--force`); an upload by staff is a deliberate new application and goes through, logged. Erasure
  entries last as long as the journal's; retention removals (5b) add entries lasting one `records`
  period, so a watched folder does not bring an expired application back with a fresh clock.
- **What a minimised case keeps** is a closed list: template version id (the shared template is
  institution procedure, not the candidate's data, and is never rewritten), stage names and dates,
  roster, submitted structured answers as option values, outcomes as the template's codes,
  `basis` only if it parses as evaluation-version references, frozen labels. Purpose and lifetime:
  defending the decision, for `case_history`. Templates, saved positions and other people's
  records that happen to name the person are reported, not changed.
- **Incidental references.** Besides conversations, erasure reports (counts and where) other
  candidates' research, evaluations and comments that contain the person's email or full name, for
  the admin to review. Directly associated data is erased; incidental references are reported, never
  rewritten, and the result says which is which.
- **Physical storage.** After erasure: FTS `optimize`, then `wal_checkpoint(TRUNCATE)`; a busy
  checkpoint is reported as storage pending and retried by the collector. No claim of forensic
  deletion; the docs cover encryption at rest, snapshots and backups.
- **Collector** works in bounded batches, rechecking references under each write transaction.
- **Deletion graph** (5b's `case_history`) is explicit and ordered: comments, decisions, evaluations,
  declarations, assignments (replacements first), evidence documents, evidence, exposures, stages,
  events, case. New columns and tables come with migration entries and upgraded-store tests.
- **Precedence (5b)**: data about a candidate never outlives their corpus data (research, chats and
  install-wide tags and documents go with it, whatever their own periods); `case_content` may not
  exceed `case_history` (refused when saved); research is protected while any case of the candidate
  is open; holds beat everything. Unit records carry `active_at`, set only by business actions,
  migrated as the later of `added_at` and `archived_at`; a record with an unreadable date is
  reported, never removed.
- **Runs (5b)**: the command line is the runner; the API's daily catch-up records attempt and success
  separately and retries an attempt that never succeeded. Scheduled runs re-check each subject in
  its own transaction under a policy revision (no whole-plan fingerprint); *Run now* from a preview
  refuses only if the policy revision changed. Accepted invites go a year after use.

## Step 5a as built

Holds, erasure and the machinery under both, as designed above, with these differences:

- **Journal path.** `CVSCAN_ERASURE_JOURNAL`, default `<database>-erasures/` (beside the database,
  mode 0700), `/erasures` in the image on its own volume. Entries are not pruned yet: how long
  backups are kept is a 5b setting, and an entry dropped too early would let a restore undo an
  erasure.
- **Failed is not crashed.** An erasure whose transaction raises is rolled back, the admin is told,
  and the journal records it as failed so `reapply` does not finish it later. Only an intent with
  neither a *done* nor a *failed* line (the process died) is finished. If the erasure row turns out
  to have committed, it stands.
- **Reapply runs itself.** The API runs `reapply` and the pending-work pass (file collector, FTS
  optimise and checkpoint for erasures marked pending) at start-up and daily. One entry that fails
  does not stop the others.
- **Minimised title** is the template's name; the position reference stays (it names the post, not
  the person).
- **Case events** keep structure and dates on minimisation (stage, round, outcome, role, assignment,
  user, deadline, replaces, was/now); free-text reasons go.
- **Web.** Erase dialog (candidate page; case page when the record is already gone), hold controls on
  both pages, *Holds & erasures* under People, minimised-case notice. Suggestions keep their place
  when ticked; the confirm button waits for the re-planned scope.

## Step 5b as built

Retention as designed above, with these differences:

- **Preview is counts only.** By kind and unit, with what stays and why; no names, so it shows an
  admin nothing a narrowed admin could not see. It reads the policy and every count in one
  snapshot, and works out which record is a candidate's last as the sweep will meet it. Unsaved
  periods can be previewed (`POST /retention/preview`). *Run now* and a save carry the revision
  they were made from and are refused if it changed.
- **Each subject is re-checked in its own write transaction**, which also checks that the policy
  is still the run's revision: a change stops the run, and what it removed until then stays
  recorded (counts are written with each removal).
- **Research is planned per candidate but removed by the row**, each row's date compared as a time;
  unreadable rows stay and are reported even when other rows of the candidate's go. Bulk removals
  compare with `julianday()`, so an offset or a malformed value never decides; events about a held
  candidate stay.
- **A candidate's last record waits for an open case about them in any unit**, since expiring it
  takes their CV; a record that is not the last waits only for a case in its unit or in none.
- **`backups` not set keeps the journal for good.** The design's 90-day default would drop entries
  for an operator who never said how long they keep backups; an entry dropped too early lets a
  restore undo an erasure. `events` does not touch the journal: only `backups` does.
- **Activity is stored, never derived from rows retention deletes.** Unit records carry
  `active_at`; a record outside units counts from the later of `ingested_at` (a rescore keeps it; a
  re-ingest is a new arrival) and `record_activity.at`, set by a document added outside units and a
  case about the candidate closing. Deriving it from cases would let deleting a case under
  `case_history` make the record look years older.
- **An expired unit record is also archived** (`archived_at` kept or set), so every reader that
  shows live records already leaves it out; bringing it back clears both.
- **Retention suppression lives in the database only** (`suppressed.until` = one `records` period),
  not in the journal: after a restore the next run removes again what is past its period.
- **Daily run**: claimed in `meta` (`retention.last_attempt`, `retention.last_success`) in a write
  transaction; due 23 hours after the last success, retried an hour after an attempt that did not
  finish. A running daily sweep refreshes its attempt with each removal, so a long run is not
  taken for a dead one. While nothing is set, only the lapsed sign-ins and invites go.
- **Sessions and invites** go a month after they lapse, accepted invites a year after use, whatever
  the settings.
- **Cleanup is owed until done.** Every removal writes a fresh `retention.cleanup_owed` token in its
  transaction: deleted rows stay readable in the database file until a checkpoint, and some leave
  managed files. Collection and settling clear it only if the token is unchanged; a file that cannot
  be deleted, or a checkpoint a reader holds back, makes the run unfinished (its error says which),
  and the API looks again within the hour.

## Step 5c design: single sign-on (OIDC)

OIDC is an **extra way into an existing account**, never a way to make one on its own (decision 1b).
One provider per install (one institution per install, decision 4); identities are keyed by
`(issuer, subject)`, so a second provider later needs no migration.

### Configuration (API process)

| Variable | Meaning |
|---|---|
| `CVSCAN_OIDC_ISSUER` | The provider's issuer URL, exactly as its discovery document states it. `https`, or `http` on loopback for testing. |
| `CVSCAN_OIDC_CLIENT_ID`, `CVSCAN_OIDC_CLIENT_SECRET` (or `_FILE`) | A confidential client registered at the provider. The secret lives only in the API's environment. |
| `CVSCAN_OIDC_LABEL` | What the button says: "Continue with *label*" (e.g. "QCRI account"). |
| `CVSCAN_PUBLIC_URL` | Where people reach the web app; the redirect URI to register is `CVSCAN_PUBLIC_URL/api/sso/callback`. Never derived from a request's Host header. |

Some set and some not, or an issuer that is not https, stops the API at start with the reason.
Nothing set: no button anywhere. SSO needs accounts on: with the shared password it is hidden.

### Flow

Authorization code with PKCE (S256), `state` and `nonce`, scopes `openid email profile`, query
response mode. The API does every step that needs the secret or decides who someone is; the web app
only carries the browser.

1. **Start.** The browser opens `/api/sso/start?purpose=…&next=…`. The web app asks the API, which
   stores a flow (`sso_flows`: hashed state, verifier, nonce, purpose, the account or link it is for,
   a local `next` path, the hash of a browser binding, ten minutes to live) and returns the
   provider's authorization URL and the binding. The web app puts the binding in an httpOnly,
   SameSite=Lax cookie scoped to `/api/sso` and redirects.
2. **Callback.** The provider sends the browser to `/api/sso/callback?code&state`. The web app sends
   code, state and the binding cookie to the API and clears the cookie. The API **consumes** the flow
   (single use, unexpired, binding matches, so a callback URL planted in someone else's browser does
   nothing), exchanges the code with the verifier and secret, and checks the ID token: signature by
   the provider's published keys (an unknown key id refetches the keys, at most once a minute);
   algorithm asymmetric and one the provider advertises (never `none` or HMAC); issuer exactly the
   configured one; audience includes the client id (and `azp` is it when there are several);
   `exp`/`iat` with a minute's leeway; nonce equal to the flow's. The access token is not used.
3. **Outcome** by purpose:
   - **sign in**: the identity's account, if active, gets a session as a password sign-in would.
     An identity linked to nobody is refused with how to get linked; it never makes or finds an
     account, by email or otherwise.
   - **link** (started signed in, from Account): links the identity to the account that started it,
     if that account is still active and the identity is not linked to someone else. Logged.
   - **invite or reset link**: the admin's link is the logged admin action. An invite makes its
     account with no password and this identity, and signs in; a reset link links the identity to
     its account (password unchanged) and signs in. The link is used up in the same transaction.

Errors come back to the sign-in, invite or account page as a fixed code the page words; text from
the provider is logged, never shown.

### Accounts, history and removal

- `identities(id, user_id, issuer, subject, email, linked_at, last_used_at)`, unique on
  `(issuer, subject)` and on `(user_id, issuer)`. `email` is the provider's claim, shown so people
  know which login is linked; updated on sign-in; never used to match anyone. Group or role claims
  are never read and never grant anything.
- Account history records `identity.linked` (who, which provider, whether by Account, invite or
  reset) and `identity.unlinked`; never a token or subject in clear (the subject's SHA-256 prefix).
- **Unlinking.** Someone may unlink their own login only if they have a password (otherwise they
  would lock themselves out); their other sessions end. An admin may unlink anyone's; all that
  account's sessions end. Switching an account off already stops SSO sign-in.
- An account with no password signs in only by SSO; an admin's reset link gives it a password.
- Signing out ends the cvscan session only. Signing out of the provider (RP-initiated or
  back-channel logout) is not in 5c.

### Pages

- **Sign in:** "Continue with *label*" above the email form, divided by "or".
- **Invite / reset link:** the same button as an alternative to choosing a password.
- **Account:** a "Single sign-on" panel: the linked login (provider, its email, when linked, last
  used) with Unlink, or a Link button.
- **People:** an "SSO" mark on linked accounts; admins can unlink from the row's menu, with a
  confirmation that says sessions end.

## Step 5c as built

As designed, with what the reviews (gpt-6.3-astra and gemini-4-carbon, then gpt-6.1-sol over
four rounds) added:

- **A link is bound to the session that started it.** The attempt keeps that session's hash, and
  the link is written only while the session is still the account's, in the same transaction: a
  sign-out, password change, switch-off or admin unlink during the round trip ends the authority to
  link.
- **One cookie per attempt**, named after a hash of its state, holding the binding, the page a
  failure returns to, and where a sign-in was going. Two tabs do not undo each other, and a failed
  sign-in keeps `next`.
- **Redirects are relative** (`Location: /path`) and pass `safeNext`; the API also refuses dot
  segments, encoded or not, so "/a/..//host" cannot become another site.
- **Provider calls are bounded three ways:** httpx's per-wait timeout, a 1 MB cap, and a 20-second
  deadline on the whole call. Answers are asked for and accepted only unencoded; the deadline is
  checked on every raw read, and a timer closes the call's own client at the deadline, so a stall
  in the headers ends too.
- **Keys:** kept at most an hour; fetched again when the matching key fails to verify (a key
  rotated under the same id, or published without one); at most one fetch a minute, shared by
  concurrent callers, and a failure is remembered for that minute.
- **ID token:** issuer compared exactly after PyJWT's own check (PyJWT 2.10.1 or newer); `alg` must
  be a string, asymmetric, and advertised; the nonce is compared as bytes.
- **Configuration:** any of the variables set, label or public URL included, means all of issuer,
  client id, secret and public URL are needed; ports and issuer queries are checked at start.
- **Errors** are fixed codes worded by the page (own keys only); "declined" provider errors
  (consent, interaction, account selection) read as cancelled, not as the provider failing.
- Unfinished attempts also go with the daily cleanup of lapsed sessions.
