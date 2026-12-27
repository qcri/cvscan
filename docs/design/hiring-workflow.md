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
