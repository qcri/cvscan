## What and why

<!-- The problem this solves, and the approach. Link the issue if there is one. -->

## How it was checked

<!-- Tests added or changed; for a change to scoring, extraction or shortlisting, what it did to
real-looking outputs before and after (the samples are a good baseline). -->

## Checklist

- [ ] `uv run ruff check . && uv run ruff format --check .` pass
- [ ] `uv run pytest` passes, with no network and no credentials
- [ ] User-visible behaviour is documented (`docs/`, `README.md`) and noted in `CHANGELOG.md`
- [ ] No real CV, personal data, secret or licensed data is included
- [ ] A change to scores or stored fields bumps `SCORING_VERSION` / `SCHEMA_VERSION` as needed
