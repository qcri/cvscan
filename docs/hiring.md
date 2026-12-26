# Hiring cases

A **hiring case** takes one candidate through the stages of a **template**: for example an
application review, then an interview. People take part through assignments, and anyone asked to
judge the candidate first says whether they have a conflict of interest.

This is step 2 of the hiring workflow ([design](design/hiring-workflow.md)). It covers templates,
cases, assignments and conflicts of interest. Evaluations, reveals and decisions come in step 3:
until then a stage shows as *Not started*.

Cases need [accounts](accounts.md): each case has a person as its coordinator.

## Templates

Admins write templates in YAML on the **Templates** page (Cases, then Templates). It has three
ready-made templates to start from: *Faculty search*, *Engineering loop* and *Fellowship panel*.
The page checks the YAML as you type, and names each problem by its stage and field. For example:

```
stage 2 ("Interview"): reveal: quorum_or_close needs a quorum
```

**Publish** freezes the YAML as the next numbered version. A case keeps the version it started
with, so editing or republishing a template never changes an open case. When opening a case,
staff can pick an earlier version, so every candidate for one position follows the same
procedure.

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

Staff and admins open a case from a candidate's page: **More actions**, then **Start a hiring
case**. They pick a published template (and a version, if there is more than one), can give a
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

A case someone has no part in answers *not found*, so the app does not reveal that it exists.

Members land on **Your assignments**: one row per case, with *Conflict question first* until they
answer.

## Not yet

These come with evaluations in step 3:

- Members reading the candidate's CV and documents through their case.
- Staff with a conflict being kept away from that candidate in the CV database itself. They keep
  database-wide access, as they had before the case.
- Replacing someone who recuses after a stage has started. No stage can start before step 3.
- A stage-wide deadline for `reveal: deadline`. The column exists; it is set when a stage opens.
