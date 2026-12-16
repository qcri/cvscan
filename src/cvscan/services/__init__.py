"""The workflows each interface offers, written once.

The CLI and the API parse their input, call one of these, and present what comes back in
their own words. A service takes the store and plain arguments, returns domain objects and raises
domain exceptions (`services.errors`, plus the features' own `ResearchUnavailable`,
`InterviewUnavailable`, `ExtractionError`, `NothingFound` and `ChatUnavailable`). Nothing here
prints, answers HTTP or draws a widget; where an interface shows the steps of a long run, it passes
a `progress` callback.

Modules: `interviews` (run, read, list, notices), `research` (run, read, list), `profiles` (a
person from a description), `ingest` (uploads), `listing` (the table, its CSV and the chat groups),
`settings` (the OpenAlex lookup wiring), `errors`.
"""
