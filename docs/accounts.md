# Accounts

Out of the box cvscan signs people in with one shared password (`CVSCAN_UI_PASSWORD`). That is fine
for one team, and not enough once people must see different things — an interviewer who should see
only the candidate they are asked to evaluate, not the whole corpus. Accounts give each person their
own sign-in and a role.

## Switching to accounts

On the server, make the first admin:

```sh
cvscan admin create --email you@example.org --name "Your Name"     # asks for a password
docker compose exec api cvscan admin create --email you@example.org --name "Your Name"   # under compose
```

From that moment the install uses accounts: the web app asks for an email and password, and the
shared password signs nobody in. The switch is one-way — accounts are switched off, never deleted.
For a scripted setup the password can come from `CVSCAN_ADMIN_PASSWORD` instead of the prompt.

Then make it a requirement of the deployment: set `CVSCAN_ACCOUNTS=required` in `.env` and restart.
Without it, "accounts are on" means only "the database has accounts", so restoring a backup from
before the switch, or mounting the wrong volume, would quietly bring the shared password back. With
it, a database without accounts is refused (503 on everything but the health check) until the right
one is mounted.

Everyone else joins by an **invite link**: an admin or staff member opens **People**, enters an
email (admins also pick a role), and sends the link themselves (cvscan sends no email). A link works once, for 7 days, and is shown
only when it is made; only its hash is stored. Whoever holds the link can use it, so send it the way
you would send a password.

## Roles

| Role | Sees |
|---|---|
| Admin | Everything. On People: roles, switching accounts off, editing names and emails, reset links, the history. |
| Staff | The whole CV database — candidates, search, positions, the library, research, chat — as cvscan was. On People: who has an account, and inviting members. |
| Member | Only the hiring cases they are assigned to, from their Inbox ([hiring](hiring.md)). |

Conversations with the chat agent are the exception to "everything": each is private to the person
who started it, admins included ([chat](chat.md)). The ones from before accounts go to the first admin.

Once [units](units.md) are on, staff see only the units an admin grants them, unless they are
given every unit; staff whose accounts were active when units were turned on keep every unit.

These are the only install-wide roles. Running a hiring case, chairing it and evaluating in it are
given per case, so someone can coordinate one search and sit on another as an evaluator.

The API enforces this, not the web app. Every route is declared with who may reach it
(`cvscan.api.access`), a test fails if one is not, and a route nobody declared is refused to
everyone but admins.

## Sessions and passwords

- A sign-in lasts 7 days. Signing out ends it at the API, so a copied cookie stops working.
- Passwords: 12 to 256 characters, hashed with scrypt.
- Five failed sign-ins for one email within 15 minutes make the next wait. Anyone can trigger this
  for an address by failing on purpose; the brake is per email, short, and the price of slowing
  guessing.
- Changing a role, switching an account off, or a new password ends that person's other sessions
  at once.
- **Forgotten password:** an admin opens People, picks *Make password reset link* on the person's
  row, and sends the link. It works once, for 7 days; the person chooses a new password and keeps
  their account and everything tied to it. If no admin can sign in, `cvscan admin password EMAIL`
  sets one from the server.
- **New name or email:** an admin edits it on People. It is the same account, so the person's
  history stays theirs. If an address passes to a different person, give that person a new
  account; never edit the old one over to them.
- The last active admin cannot be demoted or switched off.

## History

Every change to an account is recorded with who made it and when, in the same transaction as the
change: accounts made, role changes, switching off and on, name and email edits, invite and reset
links made, used or withdrawn, and passwords set. Admins see the latest 50 on People; `cvscan admin
history` lists them all. The history never holds a password, hash or link.

## Scripts and the API token

With accounts on, a script is the **service**, with an admin's rights, only when it says so: it
sends `CVSCAN_API_TOKEN` *and* `X-Cvscan-Via: service`.

```sh
curl -H "Authorization: Bearer $CVSCAN_API_TOKEN" -H "X-Cvscan-Via: service" http://localhost:8077/candidates
```

The web app holds the same token, so the token alone is not enough: a request with the token and
no session or marker is anonymous. That way a web server left on an older version cannot pass its
users through as the service. Before accounts exist, the token works as it always has. With
accounts on and no token configured, there is no service.

Every API response is marked `Cache-Control: private, no-store`, since what it holds depends on who
asked; a cache in front of the API must not share it.

Anyone with the server, the database file or a backup is outside all of this.
