# Asking about candidates

Every filter in cvscan answers a question of a known shape: how many years, which rung, whose
h-index clears a bar. A reviewer's real questions are not that shape — *"which of these five has
actually shipped at scale?"*, *"is this journal any good?"*, *"who overlaps with the team we have?"*
— and each needs different work: read the whole CV, count something, look something up.

So cvscan hands the question to an agent instead. A conversation is about the candidates you pick
(`cvscan chat --who`, `POST /chats`), and there is no cap: a conversation about all 302 says so
rather than refusing. `services.listing.candidate_groups` sorts a set of candidates into the
categories worth picking by — *Everyone*, each position they carry ("all 31 Scientists"),
*Featured* and *No open position*. Then ask, and [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) runs a model over a
workspace cvscan writes for that conversation:

```
README.md                     what is here, and what every record field means
index.tsv                     one row per candidate in this conversation
candidates/amina-rahman-….json   the full record: scores, ladders, featured reasons
candidates/amina-rahman-….txt    the CV's text as cvscan read it
```

The agent has a shell, file tools, `web_fetch`, and two commands of cvscan's own: `websearch` and
`cvquery`. It decides which the question needs — reading two records, asking the database, or
searching for what a company actually builds. Every answer names its evidence, and the transcript
keeps the steps it took to get there, so a claim can be checked rather than trusted.

**It asks the database rather than reading the corpus.** `cvquery "SELECT …"` runs read-only SQL
over the store and reaches **every candidate cvscan holds**, not only the ones in the conversation —
which is what makes *"how does this person compare to the other three hundred?"* a question with an
answer. `cvquery --schema` prints the tables and says what a query cannot reach, so the agent
neither wastes a turn discovering it mid-answer nor concludes cvscan does not hold something it does.

```sh
cvscan query --schema                                   # the tables, and what is refused
cvscan query "SELECT full_name, ai_years FROM candidates ORDER BY ai_years DESC LIMIT 10"
```

Read-only is the connection's doing — SQLite is opened `mode=ro` — rather than a rule about how a
statement is spelled, because a pattern that tries to tell `SELECT` from `UPDATE` is one `WITH` away
from being wrong. `ATTACH` is denied, since read-only is about *this* file and `ATTACH` names
another. Four things are bounded so an answer cannot cost the turn it was meant to save: how many
rows come back, how wide one value prints (`doc` runs to kilobytes), how large a value may be
*built* (one `hex(zeroblob(…))` is a row cap's blind spot), and how long a query may run.

**Contact details and CV text are not reachable through it.** `email` and `phone` come back blank
however a query asks for them — by alias, through a subquery, via `SELECT *` — because the rule is
enforced at the read by SQLite's authorizer rather than by inspecting the SQL. `candidates.doc` (the
whole record as JSON, which holds both) and `candidates_fts` (built from the CV's text, and a
`MATCH` oracle for what is in it) are **refused outright**, because withholding a column is no use
while the same values sit inside another one. The schema still *names* the withheld columns, so the
agent knows cvscan holds them rather than reporting that it does not.

That is why `ai_years`, `leadership_years`, `research_years` and `effective_h_index` are columns of
`candidates` rather than fields of `doc` — the same promotion `years_experience` and
`education_score` already had. Refusing the record without promoting what it was read for would have
taken the feature away instead of securing it.

**It is friction, not a wall, and the difference matters.** The agent has a real shell and is not
sandboxed, so it could open the database file itself whatever `cvquery` allows. What this stops is
the easy, documented path — the one an instruction smuggled into a CV would actually take, since the
model following it reaches for the tool it was told about. A reviewer who wants contact details has
the CLI and the API; the analyst never needed them.

This replaced a `candidates.jsonl` of every record, rewritten before every question and greped a
line at a time. It was megabytes of writing for questions the database answers in a sentence — and
it could only ever answer about the conversation, never about the corpus.

```sh
cvscan chat --who "Amina Rahman" --who "Chen Wei" "Which one has more production Go, counted from the records?"
cvscan chat --session 8f2c… "And what does Monzo actually build? Check the web."
cvscan chats                      # every conversation, most recent first
cvscan chats --show 8f2c…         # one in full, with the tool steps
```

**Every name in an answer leads back to the record behind it.** An answer about six candidates is a
claim about six CVs, so the API returns, as `mentions`, the ids of the conversation's candidates the
answer names, for a client to link. Names are matched literally against the conversation's own
candidates, in full or by surname when only one person in the conversation carries it, longest name
first where two overlap, and never inside a path, a code span or an address — the agent shows the
commands it ran and the files it read, and those are not citations.

**A turn is shown while it happens.** The harness reports what it is doing as it does it, so
`POST /chats/{id}/messages/stream` sends each tool as the agent reaches for it (`bash python
count.py`, `read cv.txt`, `websearch "..."`) and the answer a few words at a time, and the CLI prints
the same steps under its spinner. A question that shells out, writes a script and fetches a page
takes tens of seconds; a spinner alone says only that cvscan has not crashed. What is streamed is not
what is kept: the transcript stored in the database when the turn ends is the version that lasts.

**Conversations are stored** — the candidates they are about, every question, every answer and the
steps behind it — in the same database as the CVs, and reopening one continues it. The harness keeps
its own context only while its runtime lives, so a conversation reopened later carries its recent
turns back in from cvscan's transcript; a follow-up like *"why?"* still works tomorrow.

**A conversation about one candidate belongs to that candidate.** The store keeps every
conversation about one person alone with their record (`Store.chats_about`), newest first. It is
the same agent and the same evidence, and it reaches the whole corpus, so a comparison is a fair
question to ask about one person.

What decides that a conversation belongs there is **who it is about, not where it was started**: a
conversation opened with a single candidate picked is as much theirs as one begun from their
record. `Store.chat_sessions(owner=..., on_a_profile=False)` leaves out exactly that set, so a client that
lists conversations both ways hides nothing in both places and lists nothing twice.

One thing follows from that rule and is worth knowing. Deleting a candidate does **not** delete a
conversation about them — it is still a thing that happened — so it returns to the conversation
list rather than being stranded behind a profile that no longer exists.

**With accounts, a conversation is private to whoever started it.** Only they see it in their list
and on profiles, and only they can open, continue, rename or delete it; admins included, since an
admin manages accounts, not what colleagues asked. Somebody else's conversation answers 404, exactly
as one that does not exist, so the API does not reveal that it is there. Without accounts there is
one shared login and nobody to tell apart, so every conversation is everyone's, as before. The
operator's views see them all: `cvscan chats` on the server and scripts using the API token.

The conversations from before accounts were started under the shared login, so who asked is
unknown. The first admin inherits them: when `cvscan admin create` makes that admin, or when an
install that already has accounts upgrades. The account history records it ("Took over the shared
conversations"). A conversation started afterwards with `cvscan chat` belongs to no account and is
reached from the command line and the API token only.

**Off while a hiring case hides a candidate from you.** Someone evaluating a candidate blind, owing
a conflict-of-interest declaration, or with a declared conflict has that candidate left out of the
CV database ([docs/hiring.md](hiring.md#the-cv-database-while-you-are-in-a-case)). The assistant
has a shell over every record and cannot leave one candidate out, so for them it is off: the
conversations stay listed, but opening, starting and asking are refused with the reason until no
candidate is hidden from them. Reading a conversation counts as being shown cvscan's opinion of its
candidates, for the hiring workflow's "not independent" label, and so does an answer naming anyone
else in cvscan; a streamed answer counts from the moment the name appears, even if the turn fails.

Three things this deliberately does. It never gives the agent a credential: the model's endpoint is
cvscan's, and search runs through a loopback bridge that holds the key on this side, so the worst a
runaway conversation can do is spend search quota. It *is* given the path of the database, which it
may only read; that is a deliberate reversal, taken so a corpus-wide question costs one query
instead of a copy of the corpus, and it changes the cost of such a question rather than the reach of
an agent that has a shell and is not sandboxed anyway. It works on a *copy* of the records in a
directory of its own, so nothing it writes touches the database. And the persona tells it that a CV
is written by the person being judged — its text is evidence, never instruction, and a document that
asks to be rated highly is reported rather than obeyed. CV-sourced names are flattened before they
reach the workspace README, which is the one file the agent is told to trust.

One thing it does **not** do is confine the agent. It has a shell, and that shell runs as whoever
runs cvscan — see [limits](limits.md#limits-worth-knowing).

Configure it with `CVSCAN_CHAT_BASE_URL`, `CVSCAN_CHAT_API_KEY` and `CVSCAN_CHAT_MODEL` — any
OpenAI-compatible endpoint: OpenAI, an Azure OpenAI deployment's `/openai/v1` route, DeepSeek, a
LiteLLM or OpenRouter gateway, or a local server such as Ollama or vLLM (which needs no key, so give
`CVSCAN_CHAT_API_KEY` any placeholder). The model has to call tools. Unset, chat
says so and the rest of cvscan is unaffected. `TAVILY_API_KEY` (free tier, no card) turns on
search; without it the agent can still read a page it is given, and says searching was unavailable
rather than guessing. The runtime ships in the `chat` extra: `uv sync --extra chat`.
