# Security policy

cvscan handles personal data: CVs, contact details, and research about real people. Please treat a
weakness in it accordingly.

## Reporting a vulnerability

Report it privately through GitHub's
[private vulnerability reporting](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability)
("Report a vulnerability" on the repository's **Security** tab), or by email to
[uabbas@hbku.edu.qa](mailto:uabbas@hbku.edu.qa). Do not open a public issue, and do
not attach real CVs or personal data to a report: a synthetic file that reproduces the problem is
enough.

You should hear back within five working days. Once a fix is released the advisory is published,
crediting you unless you prefer otherwise.

## Supported versions

Only the latest release receives security fixes.

## What is in scope

- The REST API and the web app: authentication (`CVSCAN_API_TOKEN`, `CVSCAN_UI_PASSWORD`), path
  confinement of server-side ingest (`CVSCAN_CV_ROOT`), and anything that exposes one candidate's
  data where it should not be.
- Injection through CV content: a PDF or text that makes cvscan run, write or fetch something it
  should not.
- Secrets reaching logs, error messages, stored records or the browser.

## Known limits, by design

These are documented and are not vulnerabilities in themselves:

- **The chat agent is not sandboxed.** It has a shell with the permissions of whoever runs cvscan.
  Run it in the container, which is the containment. See [Limits](docs/limits.md).
- **CV text is untrusted input to a language model.** Extraction and the chat agent read text written
  by applicants; a CV can try to steer them. Scores come from code, but from extracted facts. Hidden
  text, invisible characters and wording addressed to an AI are found, kept away from the model where
  they are hidden, and flagged on the candidate; what that covers and misses, with measurements, is
  in [CVs that try to manipulate the model](docs/security-model.md).
- The API binds to loopback by default. Publishing it wider without `CVSCAN_API_TOKEN`, or the web
  app without `CVSCAN_UI_PASSWORD`, exposes candidates' personal data.
- **Sign-in attempts are limited per web process.** The web app runs as one Node process, which
  holds the counts in memory; a restart forgets them. A deployment that runs several replicas
  should rate-limit `POST /api/session` at its reverse proxy, since each replica counts alone.

## Handling personal data

cvscan stores everything in one local SQLite file and sends CV text only to the model provider you
configure (and, for research, the search and bibliographic services you enable). Whoever runs it is
the data controller for the CVs they load: keep the database on storage you control, delete
candidates you no longer have a reason to hold (`cvscan remove`), and check the terms of the model
provider you choose.
