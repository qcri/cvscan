# Your own tables

Docker Compose mounts this directory read-only at `/config` (override with `CVSCAN_CONFIG_DIR`).
Put the files here that are yours rather than cvscan's, and point at them in `.env`:

| File | Setting | Format |
|---|---|---|
| a university ranking table | `CVSCAN_RANKINGS=/config/university_ranks.tsv` | written by `scripts/import_rankings.py` |
| a top-employer table | `CVSCAN_EMPLOYERS=/config/employers.tsv` | as `src/cvscan/data/top_employers.tsv` |
| your positions | `CVSCAN_PROFILES=/config/profiles.json` | as `src/cvscan/data/profiles.json` |

Everything here except this file is ignored by git: a licensed ranking export must not be committed.
