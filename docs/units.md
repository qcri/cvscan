# Units

One cvscan install often serves several departments, labs or teams. Each should see the candidates
who applied to it, or were referred to it, and keep its own notes. Units divide the CV database
that way. The CV and what cvscan read from it stay shared, so a CV sent to two departments is read
and scored once.

Units need [accounts](accounts.md). They are off until an admin turns them on. While they are off,
cvscan works as it always has.

## Turning units on

Open **People → Units** and choose **Turn units on**, or on the server:

```sh
cvscan units on
cvscan units create "Physics"
cvscan units create "Chemistry"
```

Turning units on cannot be undone. Archiving every unit does not turn them off again. Nobody loses
access at the switch: the staff whose accounts are active at that moment keep the whole CV database, shown
as **Staff who see every unit** on the Units page. Staff added later see only the units an admin
grants them.

At first every candidate is in no unit, and only admins and staff who see every unit find them. The
Units page offers to file them all into one unit (`cvscan units file Physics --unfiled`). You can
refer or archive single candidates afterwards.

## What a unit holds

| | Whose |
|---|---|
| The CV, its extraction and cvscan's scores | Shared by every unit that has a record of the candidate |
| A candidate's record in a unit | The unit's. How it got there: an upload or scan into the unit, a profile built for it, a referral, or added by hand |
| Tags, saved positions, documents attached to a candidate | The unit's own, or install-wide (made by someone who sees every unit, readable by everyone) |
| Templates | An admin makes each for one unit, or for every unit |
| Cases | Opened for one unit, fixed when they open |

A candidate belongs to every unit that has an unarchived record of them. Uploading a CV that cvscan
already has gives the unit a record of that candidate, without reading the CV again.

## Who sees what

| | Sees |
|---|---|
| Admin | Every unit, and candidates in no unit |
| Staff who see every unit | The same, and they may use the assistant |
| Staff granted some units | Candidates with a record in those units; those units' tags, positions, documents, templates and cases; install-wide ones too |
| Member | Only the cases they are assigned to, as before |

For staff granted only some units, a candidate outside them answers *not found*, as if it did not
exist. The same goes for their files, similar candidates, duplicates and exports. Counts such as
the library total and the filter facets cover only their units.

They see only their own units on a candidate's page. **Add or refer** can send the candidate to
another unit: that unit gets the CV, but none of the referring unit's tags, notes or cases.

Work that covers the whole database stays with admins and staff who see every unit. That means
computing embeddings, rescoring, the scoring review and publication lookups. **The assistant** reads every record in cvscan, so it
cannot keep to some units. It is off for staff granted only some units.

## Bringing candidates in

With units on, the Library asks which unit new candidates go into. Staff with one unit file into it
without being asked. The choice applies to uploads, folder scans and profiles built from the web.
The CLI takes `--unit`:

```sh
cvscan ingest ./cvs/physics --unit Physics
```

Someone who sees every unit can also choose **No unit**: only admins and staff who see every unit
will find those candidates until someone files them.

## Cases

A case is opened for one of the units holding the candidate, and keeps that unit. Its staff see it
on their Cases page and on the candidate's Process tab. Staff with one such unit are not asked. The
case can use that unit's templates and the templates for every unit. Admins and staff who see every
unit may open a case for no unit, which only they see.

Cases opened before units were on belong to no unit.

## People

Each unit has two lists, on the Units page:

- **Staff who use its CV database:** staff granted the unit (`cvscan units grant Physics
  rana@example.org`).
- **People listed in it:** the people committees are picked from, usually members. Being listed
  gives no access: a member still sees only the cases they are assigned to.

An invite can name a unit. Whoever accepts it is listed in that unit. Staff granted only some units
see, invite and withdraw invites only for their own units.

## Archiving

Archiving a unit stops new records, uploads, cases, templates and invites into it, and its grants
stop counting. It is refused while the unit has open cases. Its records stay, so a candidate filed
only there stays out of other units' sight.

Archiving one unit's record of a candidate takes the candidate out of that unit. It is refused while
the unit has an open case about them. Adding the candidate again restores the record.

## History

Every change is recorded: units made, renamed or archived; grants; people listed; records added,
referred or archived. Admins find it at `GET /unit-events` or `cvscan units history`.

## Command line

| Command | Does |
|---|---|
| `cvscan units on` | Turn units on, for good |
| `cvscan units list [--archived]` | The units, with records, staff, people and open cases |
| `cvscan units create NAME` · `rename UNIT NAME` · `archive UNIT` | Manage units |
| `cvscan units grant UNIT EMAIL` · `revoke UNIT EMAIL` | A staff member's access to one unit |
| `cvscan units everything EMAIL --on/--off` | A staff member's access to every unit |
| `cvscan units add UNIT EMAIL` · `remove UNIT EMAIL` · `people UNIT` | A unit's people |
| `cvscan units file UNIT [IDS…] [--unfiled]` | Give a unit records of candidates |
| `cvscan units history` | The history |

A unit can be named by its id or its name, in any case. Other commands, such as `cvscan search`
and `cvscan tag`, act on the whole database, as someone who sees every unit would; tags they add
are install-wide.

## Not yet

- Unit administrators: only admins manage units and grants.
- Moving a case to another unit, or one case shared by two units.
