# Erasure and legal holds

A candidate may ask to be forgotten. A complaint or an appeal may require the opposite: that nothing
about a candidate is deleted until it is settled. cvscan does both, for admins:

- **Erasure** removes one person now: their records, files and conversations go, and their hiring
  cases are **minimised** to scores, outcomes and dates.
- A **legal hold** stops every deletion of what it covers, keeps a copy of it as it was when the hold
  was placed, and lasts until an admin releases it.

Both need [accounts](accounts.md). [Retention periods](retention.md), after which data goes by
itself, share the machinery below (minimising, the hold check, the file collector).

What stays after an erasure is **pseudonymised, not anonymous**. A minimised case keeps the scores
evaluators gave and the dates things happened, so someone who already knows who the case was about
could recognise it.

## Erasing someone

On the candidate's page, admins choose **More actions → Erase on request…**. On the server:

```sh
cvscan erase 4f2c…e1 --ref DSR-2026-014
```

The dialog shows a plan before anything is deleted:

- **People's records.** The record you chose, and others cvscan suggests with the reason: another
  record with the same email, or a case whose record is already deleted with the same name. Each
  shows its units and the start of its id. A suggestion is erased only if you tick it. A record the
  matching missed (another email, another spelling) can be added by pasting its id. cvscan cannot
  know who sent the request; checking that is up to you.
- **Hiring cases.** Every case about a chosen record. Each open case must be ticked **End this
  case**: it closes with no hiring outcome, and its history says an admin ended it on request.
- **Also deleted.** Conversations listing the person, their CV copy, documents, research, virtual
  interviews, tags, unit records and every score derived from their CV.
- **Mentioned elsewhere.** Other conversations, other candidates' research and interviews, and
  evaluations, comments and rationales in other cases, templates and saved positions that contain
  the person's email, or their full name if it has at least two words and no other candidate or
  account shares it (compared ignoring case and spacing). These are reported and left as they are.
  You may delete a whole conversation with the erasure, by ticking it, unless it also lists someone
  on legal hold; anything else you edit where it is. A first name or a description cannot be found
  this way. A mention inside a record or case hidden from you is counted but not placed.
- **Files cvscan does not own.** The person's PDFs in folders cvscan reads, such as the folder set
  by `CVSCAN_CVS_DIR`. cvscan deletes only its own copies. It lists these files again after the
  erasure, for you to delete where they are.

To confirm, type `erase`. The optional **request reference** is kept with the erasure; leave the
person's name out of it.

The plan you read is the plan that runs. If anything changes between reading and confirming, such
as a new case, record, document or hold, nothing is erased. The dialog shows the new plan and asks
again.

Erasing does not let an admin read anything new. The plan shows names, emails, case titles and
counts, never evaluations, notes or hold reasons. If a record or case in the plan is hidden from
you (you have a conflict, or a blind role, in one of the person's cases), the web app stops and
says so. Another admin, or `cvscan erase` on the server, completes it. Nothing is silently left
out. The same goes for holds: one on something hidden from you is not listed to you, and you cannot
place or release it.

If the answer to **Erase for good** is lost (the connection dropped), the dialog says it cannot
tell whether the erasure finished: check **Holds & erasures** before trying again.

**Holds & erasures** (People → Holds & erasures) lists every erasure: when, by whom, the reference
and counts. No erased person is named there.

## What a minimised case keeps

| Kept | Gone |
|---|---|
| The template version, the stages and their dates | The candidate's id and name; the title becomes the template's name |
| Who was assigned, in which role, and their declarations (yes or no) | Declaration notes, close, skip, reopen, remove and replace reasons |
| Submitted answers to scale, pass/fail and choice fields, as the template's values | Every free-text answer, every draft |
| Recommendations the template offers, outcomes, decisions and who made them | Decision rationales (they read *Removed on request.*), stage discussions |
| Each evaluator's independence label, frozen as it stood | The evidence each stage read, and what cvscan recorded showing each person |
| The case's history: which stage opened, closed or was decided, and when, by whom | Anything else an event carried: only each kind's own fields, as ids, codes and dates, are kept |

So a minimised case is not anonymous in every sense: its structure, dates and the staff on it stay,
which is what lets the institution account for the decision. Nothing in it names the candidate.

A minimised case takes no change. It cannot be reopened, assigned or decided, and it links to no
candidate. Its page says it was minimised and why.

## Legal holds

On a candidate's page or a case's page, admins choose **Place a legal hold…** and give a reason.
On the server:

```sh
cvscan hold place candidate 4f2c…e1 "Complaint received 2026-12-01, ref C-17"
cvscan hold list
cvscan hold release 9a1b… "Complaint closed"
```

- A hold on a **candidate** covers their record and every case about them. A hold on a **case**
  covers that case and the candidate's record, not their other cases.
- While a hold covers something, nothing can delete it: deleting the CV, detaching a document,
  deleting research or an interview, deleting a conversation that lists the candidate, or erasing.
  Each is refused with *On legal hold*. The page shows **On legal hold** beside the name, and the
  delete and erase actions are greyed out.
- Placing a hold keeps a copy of the record and its documents, CV included, as they are at that
  moment, so a re-import or rescore afterwards cannot change what is preserved. Releasing the hold
  deletes the copy.
- Several holds can cover one candidate. Each is released on its own, with a reason: releasing
  from a candidate's or case's page asks which hold, showing what it is on and when it was placed.
- Only admins see holds and their reasons. Active holds never expire.

## Erasures survive restores and crashes

An erasure must not come undone when the database is restored from last night's backup, and
tomorrow's folder scan must not bring the person back.

- **The erasure journal.** Before deleting anything, cvscan writes the erasure to a journal outside
  the database and flushes it to disk. Once the database has committed, it marks the entry done.
  The journal holds no names. It keeps keyed hashes of the erased CVs (with a key stored beside the
  journal), and the ids of the cases and conversations involved. It lives at
  `CVSCAN_ERASURE_JOURNAL` (default: the database's path plus `-erasures`; `/erasures` in the
  Docker image, its own volume), in a folder only cvscan's user can read.
- **Reapplying.** `cvscan erasures reapply` applies every erasure in the journal that the database
  does not record: one a restored backup predates, or one a crash interrupted before its commit.
  An erasure the database already records is never run again, so a CV the person sends again
  afterwards stays. A hold placed since is respected: what it covers is left, the erasure is listed
  as *Held back by a hold*, and it finishes once the hold is released. An erasure that failed and
  was rolled back, and that the admin was told about, is not applied.
- **Starting the API.** The API reapplies the journal before it serves its first request, and does
  not start if it cannot (an unreadable journal, a missing key, an entry that fails): serving the
  database as it is could bring an erased person back. The error says what to fix. After that it
  re-checks daily, for erasures a hold was holding back, and retries within the hour a file it
  could not yet delete.
- **Restoring a backup.**
  1. Stop cvscan, and restore the database without serving it.
  2. Make sure cvscan will read the same journal as before, with its `key` file. The default
     location follows the database's path, so if you restore to a different path, set
     `CVSCAN_ERASURE_JOURNAL` to the original journal folder.
  3. Run `cvscan erasures reapply`. It exits non-zero, naming each erasure it could not apply, if
     any failed: fix the cause and run it again until it finishes cleanly.
  4. Serve.

  Entries are kept for the `backups` [retention setting](retention.md) (how long you keep backups),
  or for good while it is not set.

  **Back up the journal apart from the database, and never restore an older journal over a newer
  one**: the journal is what says what was erased since the backup was made. A journal that has
  entries but has lost its `key` is refused rather than used: restore the key from the journal's
  own backup.
- **Folder scans.** Ingesting a folder skips a PDF that was erased, and any document that was
  attached to the person, and says so, with or without `force` in the API. An attached document
  that is itself another person's CV on record is not kept out: that person was not erased. Uploading a CV in the
  web app goes through: a person sending their CV again is applying again. So does
  `cvscan ingest --force` on the server.
- **Work in progress.** Research, interviews, h-index lookups, embeddings and chat answers that
  started before an erasure are thrown away rather than written, and say so. Run them again.

## Physical deletion

Deleted rows are overwritten in the database file (`secure_delete`). After an erasure, cvscan
compacts the search index and checkpoints the write-ahead log. If another process holds the
database open, it finishes this later, and **Holds & erasures** shows the erasure as *Finishing*.
The erasure deletes the files cvscan manages for the person (CV copy, kept documents,
conversation workspaces) by name, at once. One that cannot be deleted yet stays counted against the
erasure, and the next daily pass, or `cvscan erasures collect`, tries again; the erasure shows
*Finishing* until it is gone. A failure is logged without the file's name.

Not covered: backups, filesystem snapshots, copies people downloaded, and files in folders cvscan
reads but does not own. These are yours to handle.

## API

All admin-only. See `/docs` on the API for the shapes.

| Route | |
|---|---|
| `POST /erasures/plan` | The plan for erasing `candidate_ids` and `case_ids`. 403 if a record is hidden from you |
| `POST /erasures` | Erase as planned: the plan's `fingerprint`, `end_cases`, `conversations` to delete, `request_ref`. 412 with the new plan if it changed; 409 if refused (a hold, an open case not ended) |
| `GET /erasures` | Erasures done, newest first, counts only |
| `GET /holds` | Holds, newest first; `active`, or `candidate_id` / `case_id` for the active holds covering one |
| `POST /holds` | Place a hold: `kind` (`candidate` or `case`), `subject_id`, `reason` |
| `POST /holds/{id}/release` | Release a hold, with a `reason` |

Any delete refused by a hold, from any route, answers 409.
