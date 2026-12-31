# Hiring cases

A **hiring case** takes one candidate through the stages of a **template**: for example an
application review, then an interview. People take part through assignments, and anyone asked to
judge the candidate first says whether they have a conflict of interest.

This covers steps 2 and 3 of the hiring workflow ([design](design/hiring-workflow.md)):
templates, cases, assignments and conflicts of interest, then evaluations, reveals, discussion and
decisions. The point of it all is **independent judgement**: evaluators write without seeing each
other's views, or cvscan's, until the stage's rule says so.

Cases need [accounts](accounts.md): each case has a person as its coordinator.

## Templates

Admins write templates on the **Templates** page (Cases, then Templates). It has three
ready-made templates to start from: *Faculty search*, *Engineering loop* and *Fellowship panel*.

The editor has two tabs that edit the same template:

- **Form**: the template as an outline. Each stage is one line, with its number of questions,
  when its evaluations are revealed and who decides; open it to edit its name, its questions
  (kind, required, scale and the words for each point, choice options), its recommendation, and,
  folded under *Who sees what, and the decision*, its rules. Each question is one line too, with
  its kind, and opens to edit, one at a time. The description and the outcomes of a case fold
  away the same way. Stages and questions can be added, moved and removed.
- **YAML**: the template as text. Changes made on the Form tab edit this text in place, so
  comments and layout written here are kept.

While the YAML has a syntax error or a half-written stage or question, or reuses parts through
anchors and aliases (`&name`, `*name`), the Form tab sends you to the YAML tab instead. The page
checks the template as you type, says above the form whether it is valid, and lists each problem
by its stage and field. **Save draft** and **Publish** stay in view as the form scrolls. For example:

```
stage 2 ("Interview"): reveal: quorum_or_close needs a quorum
```

**Publish** freezes the YAML as the next numbered version. A case keeps the version it started
with, so editing or republishing a template never changes an open case. When opening a case,
staff can pick an earlier version, so every candidate for one position follows the same
procedure.

**Delete** removes a template. If no case has used it, it is deleted with its draft and every
published version. If cases follow it, they keep the version they started with and carry on as
before: the template leaves the list, no new case can use it, and it can no longer be edited.
The dialog says which of the two will happen, and how many cases follow the template, before
anything is deleted.

A template sets, for each stage:

| Key | What it decides | Values (default first) |
|---|---|---|
| `form` | What each evaluator fills in | fields of type `scale`, `choice`, `pass_fail`, `text` |
| `recommendation` | The overall recommendation | default `strong yes, yes, no, strong no` |
| `reveal` | When evaluators see each other's evaluations | `all_submitted`, `quorum_or_close` (with `quorum`), `deadline`, `sealed` |
| `ai_visibility` | When cvscan's own assessment is shown | `after_reveal`, `after_submission`, `always`, `never` |
| `chair_access` | What the chair reads before the reveal | `status_only`, `after_own_submission`, `as_submitted` |
| `earlier_stages` | What evaluators see of earlier stages | `decision_only`, `nothing`, `full` |
| `decision` | How the stage is decided, and by whom | `rule`: `single`, `vote` (optional `at_least`), `consensus`; `decider`: `chair`, `coordinator`; `outcomes` |

The template's own `outcomes` (default `hired, not hired`) are how a case can be closed;
`withdrawn` is always available as well.

Rules that contradict each other are refused at publication. For example, `rule: consensus` with
`reveal: sealed` is refused: evaluators who never see each other's evaluations cannot reach
consensus on them. So is `chair_access: after_own_submission` with `reveal: sealed`: a chair who
evaluates would read the other evaluators, which `sealed` rules out.

In these files only `true` and `false` are booleans, so `yes` and `no` stay words. A key written
twice is an error rather than silently taking the second value.

## Cases

Staff and admins open a case from a candidate's page, on its **Process** tab (or **More
actions**, then **Start a hiring case**). They pick a published template (and a version, if there is more than one), can give a
position, and confirm that they have no conflict of interest with the candidate. The person who
opens the case becomes its **coordinator**.

On the case page, coordinators (and admins):

- **Assign someone** as an evaluator, chair or observer of one stage, with an optional deadline,
  or as another coordinator.
- **Record a conflict** they already know of.
- **Close the case** with one of the template's outcomes.
- See every declaration, with its note, and the case's history.

Rules the app enforces:

- A stage has one chair. A chair who reads evaluations `as_submitted` cannot also evaluate in that
  stage. An evaluator is not also an observer of the same stage.
- Coordinators are staff or admins. A case always keeps at least one coordinator.
- A closed case cannot change.

The **Process** tab on a candidate's page lists their cases: each one's template, its stages and
where each stands, and your part. Cases opened on another CV of the same person (the same email)
are listed too, and say so, so nobody opens a second case for someone who already has one. The **Cases** page shows the same stages for every case, with
the position under the title.

### Deleting a case

Admins can delete a case opened by mistake, for a test or twice: the bin on its card in the
**Process** tab, or **Delete this case…** on the case page. They pick why: opened by mistake, a
duplicate of another case, a test, or another reason. The case and everything
under it go, for everyone: stages, assignments, evaluations, decisions, comments and the case's
log. The candidate's record stays.

- **Refused under a legal hold** on the case or on its candidate ([erasure.md](erasure.md)).
- **Recorded.** The History on the People page keeps who deleted it, when, the template, whether it
  was open or how it closed, and the reason, but not who the candidate was: that entry outlives
  the case, and the person may later ask to be forgotten. That is why the reason is a fixed choice
  and not free text, which could name them.
- **What its evaluators read is kept.** If an evaluator read a stage's evaluations or decision
  there, the candidate's other cases still say so in their independence notes, as "a stage of
  another case about this candidate".
- **Not for real cases.** A case that decided something is closed, so its decision can be
  accounted for; retention later minimises it and, at the end of its period, deletes it.

On the API: `POST /cases/{id}/delete` with `{"reason": "mistake"}` (or `duplicate`, `test`,
`other`), admins only.

### Parts in other cases about the same candidate

When a coordinator picks someone in **Assign someone**, the form says if that person already has a
part in another open case about the same candidate (or another record of theirs with the same
email), and which; a case the coordinator cannot read is counted but not named. While the check
runs, **Assign** waits; if it fails, the form says so, and assigning then takes a deliberate
**Assign without the check**. Two parts can pull against each other: what a chair or observer reads here that
a stage there withholds marks their evaluation there **not independent**, and evaluating blind
there hides the candidate from them in the CV database. The form warns; it does not refuse.

## Stages and evaluations

A stage moves through these states:

| State | What happens |
|---|---|
| Not started | People are assigned. Nobody evaluates yet. |
| Evaluating | Evaluators write. Nobody reads anyone else's evaluation, except a chair whose rule allows it. |
| Revealed | The evaluations are shown together. The panel discusses, evaluators may amend, the decider decides. |
| Decided | The outcome is recorded with a rationale. |
| Skipped | A coordinator skipped the stage, with a reason. |

**Opening.** A coordinator opens a stage with **Open for evaluation**, once every earlier stage is
decided or skipped. A stage with `reveal: deadline` needs a deadline; others may have one.
Opening fixes who evaluates. Until the decision, an evaluator is never added, only **replaced**,
with a reason, and only if the person replaced recused or was removed before submitting. Each
place on the roster is refilled from its latest holder, so the roster never grows, and a
replacement is never someone who could have read the stage: anyone with a part in it or in a later
stage, or who coordinates the case. The original assignment stays on
record. If nobody replaces them, the stage shows that it **needs intervention**, because its rule
can no longer be met as it stands.

Opening also checks that someone can decide the stage. A decider who evaluates a later stage whose
`earlier_stages` hides this one, or who evaluates in this stage when it is sealed, cannot decide it:
the stage then asks for another chair or coordinator before it opens.

**Writing.** Each evaluator answers the stage's questions and gives an overall recommendation. The
draft is saved as they type and only they can read it. Submitting asks for confirmation and
submits exactly what is on screen. A submitted evaluation never changes.

**The reveal.** The stage's `reveal` rule decides when evaluations are shown:

| Rule | Revealed when |
|---|---|
| `all_submitted` | every evaluator still in the stage has submitted |
| `quorum_or_close` | a coordinator closes the stage, once `quorum` evaluations are in |
| `deadline` | the stage's deadline passes (checked whenever someone next looks at the case) |
| `sealed` | every evaluator has submitted; evaluators then never read each other's evaluations, only the decider and observers do |

A coordinator can also **reveal early**, before the rule does, with a reason and at least one
evaluation submitted. The stage then says *revealed early*, with how many had submitted, for good.
A reveal is permanent. An evaluator who had not submitted keeps their draft and can still submit,
until the decision. Until they do, they read none of the others' evaluations, nor the discussion,
so a late evaluation is still their own; it is marked *submitted after the reveal*. The same holds
for someone who replaces an evaluator after the reveal. Before they submit they read only the
outcome of any earlier decision, not its rationale. Once a stage is decided, whoever had not
submitted can read it, and so can no longer add a first evaluation, even if it is reopened.

**Chairs.** `chair_access` says what a chair reads while the stage is still evaluating:
`status_only` (who has submitted), `after_own_submission` (everything, once the chair's own
evaluation is in) or `as_submitted` (each evaluation as it arrives; such a chair does not evaluate).
Each early read that shows someone else's evaluation is recorded, once for each new submission
the chair could read.

**After the reveal.**

- **Discussion:** a thread under the evaluations, for the stage's people and the coordinators.
  Messages cannot be edited or deleted. It closes with the decision.
- **Amendments:** an evaluator may amend their evaluation until the decision. The original stays,
  and everyone who reads the stage sees both, the new one marked *amended after the reveal*. Not
  in sealed stages.
- **The decision:** the decider (the chair or a coordinator, as the template says) sees a count of
  the recommendations, marked as a count and not a decision, then records an outcome with a
  rationale. The system never decides. The decision keeps the evaluations it rested on; if they
  change while the decider is reading (an amendment, a late submission, a recusal), the page asks
  them to read again, and a decision sent on the old evaluations is refused.
- **Reopening:** a coordinator can reopen a decided stage, with a reason, while no later stage has
  started. The earlier decision stays on record as superseded, with the reason for reopening.

**cvscan's own assessment** (its scores, summary and interview questions for the candidate) is an
opinion like an evaluator's. Each stage's `ai_visibility` says when its evaluators see it:
`after_submission` once they have submitted, `after_reveal` once the stage has revealed and they
have submitted, `never` not while the case is open, `always` from the start. The strictest of
their stages wins.

**The candidate.** People with a part in a case read the candidate through the case: the extracted
CV, the CV file and the candidate's documents, on the left of the stage page. On a phone the
candidate and the evaluation are two tabs.

**The evidence is fixed when a stage opens.** Opening a stage keeps a copy of the candidate's record
and of every document attached at that moment. Everyone on the stage reads that copy, even if the
CV is extracted again, a document is attached or removed, or a file moves while they work. The CV
file itself never changes: a candidate is their CV's hash. The page says when the copy was made.
A stage's page shows that stage's copy to everyone who reads it, whatever other stages they are on;
a coordinator can switch to the record as it is now, or to another stage's copy. Someone on a
stage that has not opened yet reads the copy of their latest open stage, never the record as it is
now; until one of their stages opens, there is nothing to read yet. A stage that was
already open when an install was upgraded to this version gets its copy at the upgrade, and the
page says so.

**Not independent.** cvscan keeps a record of what it showed each person that a stage may
withhold: its assessment (on the candidate page, in the list's scores, in an export, among similar
candidates, in a research or interview verdict, through the assistant, or through a case), other
people's evaluations of a stage, and a decision's full rationale. An evaluator who was shown any of
these before submitting, where their stage would have withheld it, is marked **Not independent**.
Everyone on the stage sees the mark beside their name and on their evaluation, with what they saw
and when, including whether it was before the case opened. Seeing scores in the candidate list or
when uploading a CV counts, since those show the scores. Through the assistant, it counts for the
conversation's candidates and for anyone else its answer names. Another committee's evaluations
always count, even where a stage shows its own case's earlier stages in full. What someone read about
the person's other records (an earlier CV with the same email) counts too, and says so. The evaluation still counts. When a
coordinator picks someone as an evaluator, the assign form says beforehand whether this would
happen. The record starts when an install is upgraded to this version, and it knows only what
cvscan itself showed.

## Conflicts of interest

Everyone assigned to a case is asked about conflicts before anything else, coordinators
included. Coordinators choose the evaluators and can decide stages, so they must be independent
too. Until someone answers, they see only the candidate's name, the stages' rules and their own
assignments. This applies to admins too.

- **No conflict:** they see the case, its coordinators and the people in their own stages. They
  can still **Declare a conflict** later, from the case page. Anyone who can see a case, assigned
  or not, can recuse themself this way.
- **Conflict:** permanent. They are taken off every assignment in the case, see nothing more of
  it, and cannot be assigned to it again. This applies to admins too.

A conflict can always be recorded, even by a case's only coordinator. The case then shows that it
needs a coordinator, and an admin assigns one.

A coordinator can record a conflict on someone's behalf. Only the person themself can declare that
they have no conflict. Notes are seen by coordinators only. The case history records who declared
what and when, but never the note.

## Who sees what

| | Cases list | A case |
|---|---|---|
| Admin | every case | everything, unless they have a conflict or owe a declaration |
| Staff | every case | coordinators: everything; otherwise the case, its stages and coordinators |
| Member | only cases they are assigned to | after declaring, the case, its coordinators and the people in their stages |

Evaluations, discussions and decisions need a part in the case. An admin or staff member who is
not assigned manages a stage but reads none of them. Within a stage:

| | While evaluating | After the reveal |
|---|---|---|
| Evaluator | their own evaluation | once they have submitted: everyone's (not in sealed stages), the discussion, the decision |
| Chair | as `chair_access` allows | everything; the count, if they decide |
| Observer | who has submitted | everything |
| Coordinator | who has submitted | everything (in sealed stages, only if they decide) |
| Someone from a later stage | nothing | once decided, as that later stage's `earlier_stages` says |

A case someone has no part in answers *not found*, so the app does not reveal that it exists.

With [units](units.md) on, each case belongs to one unit, fixed when it opens. Staff see the cases of
their units and those they have a part in; admins and staff who see every unit see every case.

Members land on **Your assignments**: one row per case, with its position and the next thing they
need to do, such as *Answer the conflict question*, *Evaluate*, *Record the decision* (a chair, once the stage
has revealed) or *Submitted — waiting for the others*. The rows are ordered by what is most pressing: the conflict question first, then overdue
work, then work by its deadline, then work without one, then cases waiting on someone else. A
deadline shows as *Due* or, once passed, *Overdue since*; an assignment's deadline is a day, due by
its end (UTC).

## The CV database while you are in a case

Staff and admins have the whole CV database. Taking part in a case narrows that, never widens it.
While one of these is true, the candidate is left out of everything in the CV database for that
person: the list, search, exports, similar candidates, duplicates, the candidate's page, files,
tags, research and interviews.

- **Evaluating blind:** an open case's rules hide cvscan's assessment from them now. The candidate
  comes back once the rules allow it, for example after the reveal and their own submission.
- **A declaration still owed** in an open case about the candidate.
- **A conflict of interest** declared or entered in any case about the candidate, open or closed.

The same person's other records are left out too: cvscan treats records with the same email as
one person, as the duplicates list does.

The candidate list says how many candidates are left out, never which or why each one. Opening a
left-out candidate's page says why and links to the case. Such a person cannot open another case
about the candidate, and uploading the candidate's CV again does not show cvscan's scores.

**The assistant** reads every record in cvscan and cannot leave one candidate out. So it is off for
anyone with a candidate left out: they keep their list of conversations, but cannot open one,
start one or ask anything until no candidate is left out for them.

Re-extracting a left-out candidate's CV (uploading it again with *force*) leaves their record as
it is. Scripts using the API token and installs without accounts are never narrowed. Counts across the
whole database, such as the filter facets, still include everyone.

## Not yet

- Deleting a candidate from the CV database does not remove their hiring cases, the copies their
  stages read, or what cvscan recorded showing them. To remove a person everywhere, an admin
  [erases](erasure.md) them: their cases are minimised. After a [retention period](retention.md),
  records, cases, research and conversations go by themselves.
- Records of one person are matched by email only; there is no way yet to link records by hand.
