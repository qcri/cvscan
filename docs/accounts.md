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

## Single sign-on

People can also sign in with your institution's login (Microsoft Entra ID, Google Workspace,
Okta, Keycloak, or any other OpenID Connect provider), as an extra way into their cvscan account.
It never makes an account by itself, and an email address is never enough to get into an account.

**Set it up.** Register cvscan at your provider as a *web application* (a confidential client)
with the redirect URI `https://<where people open cvscan>/api/sso/callback`, then set in `.env`:

| Setting | Meaning |
|---|---|
| `CVSCAN_OIDC_ISSUER` | The provider's issuer URL, exactly as its `/.well-known/openid-configuration` states it, e.g. `https://login.microsoftonline.com/<tenant>/v2.0`. Must be https. |
| `CVSCAN_OIDC_CLIENT_ID` | The client id the provider gave cvscan. |
| `CVSCAN_OIDC_CLIENT_SECRET` | Its secret. Or `CVSCAN_OIDC_CLIENT_SECRET_FILE`, a file holding it. Only the API reads it. |
| `CVSCAN_OIDC_LABEL` | What the button says after "Continue with", e.g. `QCRI account`. Defaults to the issuer's host. |
| `CVSCAN_PUBLIC_URL` | Where people open the web app, e.g. `https://cvscan.example.org`. The redirect URI is built from it, never from a request. |

Restart the API. If some of these are set and some not, or the issuer is not https, the API
refuses to start and says what is wrong. Single sign-on only shows once accounts are on.

**Who can sign in with it.** Only someone whose provider login is linked to their account. There
are three ways to link a login:

- **From Your account.** Someone signed in with their password chooses *Link*, signs in at the
  provider, and the login is theirs.
- **With an invite link.** The invite page offers *Join with …*. The account is made with that
  login and no password, and the name comes from the provider.
- **With a reset link.** For an existing account, the reset page offers *Link … and sign in*. The
  login is added to the account and the password stays as it is.

A provider login that is not linked is refused, even when its email matches an account. Group and
role claims from the provider are never read: roles and units are given in cvscan only.

**Unlinking.** Someone can unlink their own login from Your account if they have a password, and
their other sessions end. An admin can unlink anyone's from the row menu on People, and all that
person's sessions end. Someone with no password signs in only through the provider; an admin's
reset link gives them a password. Switching an account off stops its single sign-on too.

**How it is checked.** The authorization code flow with PKCE, `state` and `nonce`. The API
exchanges the code using the secret and checks the ID token: the provider's signature (by its
published keys, never `none` or a shared secret), the exact issuer, the audience, the expiry, and
the nonce. An attempt is tied to the browser that started it, works once, and lapses after ten
minutes. Signing out of cvscan does not sign you out of the provider.

The history records each login linked and unlinked, and how it was linked. It keeps a short hash
of the provider's identifier, never the identifier itself.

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
links made, used or withdrawn, passwords set, and single sign-on logins linked and unlinked. Admins see the latest 50 on People; `cvscan admin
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
