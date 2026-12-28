# Data retention

Retention periods say how long cvscan keeps personal data. Once a period is up, the data goes by
itself. [Erasure](erasure.md) is the other way data leaves: one person, on request, now.

Nothing is removed by retention until an admin sets a period. Until then, the page says retention
has not been set up. Expired sign-in sessions and unused invites still go a month after they lapse,
and accepted invites a year after use.

## Setting the periods

Admins choose **People → Data retention**. On the server:

```sh
cvscan retention show
cvscan retention set records=365 case_content=180 case_history=730 research=90 chats=90 events=365 backups=90
cvscan retention set chats=keep research=unset
```

Each setting is **not set** (nothing goes under it), **keep**, or a number of days.

| Setting | What goes | Counted from |
|---|---|---|
| Candidate records (`records`) | A candidate's record in a unit expires: it leaves the unit, with that unit's tags and documents. When the candidate has no record left, their CV and everything derived from it go too. Without units, the record is install-wide. | The record's latest activity: arriving, being referred or brought back, a document added, archiving, a case about the candidate closing. A rescore or a lookup is not activity. |
| Case content (`case_content`) | A closed case is [minimised](erasure.md#what-a-minimised-case-keeps). | The case's closing |
| Case history (`case_history`) | The minimised case itself, with its history. | The case's closing |
| Research and interviews (`research`) | Research dossiers and virtual interviews. | When each was made |
| Conversations (`chats`) | Conversations. | Their last message |
| Events and logs (`events`) | Unit and account history, released holds, the list of skipped files. | When written |
| Backups kept for (`backups`) | Entries of the [erasure journal](erasure.md#erasures-survive-restores-and-crashes). Set it to how long you keep backups: a restore of a backup older than that cannot happen, so the entry is no longer needed. An erasure still unfinished is kept. | When the erasure was made |

Case content cannot be kept longer than case history: saving that is refused.

While you change a period, the page shows what the new periods would remove, before anything is
saved. If another admin saves while you are editing, your save is refused, and your changes stay
on the page beside theirs.

## What never goes

- Anything on [legal hold](erasure.md#legal-holds).
- A candidate's record, or their research, while a case about them is open. Their last record
  waits for a case about them in any unit, since it takes their CV with it.
- A candidate's CV and derived data while any record of theirs is left. Their conversations,
  research and install-wide tags and documents go with the CV, whatever their own periods.
- A conversation that also lists someone on legal hold.
- Anything whose date cannot be read. It is reported, never removed on a guess.
- Events about a candidate on legal hold.

## Preview and runs

The page shows what is due now, by kind and unit, and how many stay and why. Counts only: no
names. **Run now** removes what is due. If another admin changed the periods since the page worked
it out, the run is refused and the page shows the new figures.

Each item is checked again just before it goes, in its own transaction. Something that gained a
hold, an open case or new activity in the meantime stays. If the periods change during a run, the
run stops, and what it removed until then is recorded.

The API runs retention once a day by itself. With several API processes, one runs it. A run that
did not finish is tried again an hour later. You can also run it from cron or a systemd timer:

```sh
cvscan retention preview          # what would go, and what stays and why
cvscan retention run --dry-run    # the same
cvscan retention run
cvscan retention runs             # past runs and their counts
```

Every run is recorded with its counts, and names no one. A run is only finished once the files it
freed are deleted and the database is compacted, so that nothing removed can be read back from it;
if a file cannot be deleted or the database is busy, the run says so, and the API tries again
within the hour (`cvscan retention run` exits 1, for cron to report).

A candidate whose last record went is kept out of folder scans for one `records` period, so a
watched folder does not bring the application back with a new clock. Uploading the CV in the web
app, or `cvscan ingest --force`, reads it as a new application.

Files cvscan manages go with the rows that referred to them, through the same
[file collector](erasure.md#physical-deletion) erasure uses. Backups, snapshots and files in
folders cvscan reads but does not own are yours to handle.

## Restoring a backup

Retention needs no journal. After a restore, the next run removes again whatever is past its
period.
