# Ingesting CVs

## What gets extracted

Per CV: name, email, phone, location, links, headline, skills, languages,
certifications, publication count, plus every education entry (institution, country,
degree, level, field, grade, years, in-progress) and every role (employer, title,
seniority, start, end, current, internship, location, one-line summary).

Extraction runs through a language model with a JSON schema rather than pattern matching
(whichever model you configure: see [Model providers](configuration.md#model-providers)), because
the interesting fields are judgment calls: *is "Senior Consultant" a lead role?*, *what is
"First Class Honours" as a fraction?*, *is this line a degree or a certification?* Grades
come back normalized to a 0–1 fraction of their own scale, so a `3.5/4.0`, an `85%` and a
`First Class Honours` are directly comparable.

CVs with no text layer (scans, image-only exports) are sent to the model as a PDF instead
of as text, so they extract through vision rather than returning nothing — and the model is
asked for a transcript in the same call, so the body of a scanned CV is searchable rather
than only its extracted fields. That needs a provider that reads PDFs (`anthropic`, `foundry`,
`azure-openai`). Through an OpenAI-compatible endpoint (`openai`) a CV goes as its text layer, and
a scan with none fails with a message saying so; run it through OCR first.

Each degree's field of study is also classified into a family (`computing`, `engineering`,
`mathematics`, …), which is what the computing requirement below is decided from.

## Folders of applications

A folder of applications holds more than CVs: cover letters, transcripts, certificates, the
occasional scanned passport. `cvscan ingest <dir>` and `POST /ingest/path` both walk a directory
recursively and take three passes at what they find.

1. **Not a PDF, not opened.** Anything without a `.pdf` name is counted and skipped, along with
   AppleDouble stubs (`._resume.pdf`) that travel inside zipped folders. The count is reported
   because "no PDFs found" and "your CVs are `.docx`" are different problems. cvscan's own
   `.cv.json` extraction caches are not counted — they are bookkeeping, not stray documents.
2. **Not a CV, not extracted.** The model reports what it read (`document_kind`), and a cover
   letter, transcript or certificate is skipped with the reason shown per file. So is a document
   that claims to be a CV yet yields neither education nor experience, which is what a failed
   extraction looks like. A skip is not an error: nothing is retried, and the exit code stays 0.
   Skipped does not mean discarded — see [everything else they sent](#everything-else-they-sent),
   which keeps those files against the candidate without reading them.
3. **Already known, not re-extracted.** Candidate ids are the PDF's SHA-256, so a file already in
   the store is reported as unchanged without an API call, and two copies of one CV under
   different names — the usual result of a folder of forwarded emails — are extracted once and
   reported as duplicates of each other rather than as files that were already on file. The copies are read
   cache-first — identical bytes can differ in what sits *beside* them, and a `.cv.json` next to
   the third copy is a valid extraction of the first (the only one, under `--backend sidecar`) —
   and if that read fails, the next copy is tried before the document is given up on.

Deciding what a document is with the model rather than by filename is deliberate: `cv_final.pdf`
is often a cover letter, `letter-of-application.pdf` is sometimes a CV with a preamble, and CVs
arriving from an ATS are named by candidate id. What the page says is the only reliable signal.

A folder the scanner cannot open — the wrong user on a mounted share — is **counted and reported**
rather than passed over: "no CVs in that folder" and "I was not allowed to look" are different
problems, and only one of them means the shortlist is complete. Both surfaces say so (`cvscan
ingest` on stderr, `unreadable` in the API response).

Extraction is one API call per CV, so a folder of fifty takes minutes. The CLI shows a progress bar
over the files discovered and reports each file as it settles; the API returns
one entry per file, each with a status of `ingested`, `unchanged`, `duplicate`, `skipped` or
`failed`, plus `ignored` and `unreadable` counts for what the walk never opened.

## Everything else they sent

An application is rarely one file. Alongside the CV come cover letters, references, recommendation
letters, degree certificates, transcripts and experience letters — 357 of them across 184 people in
the corpus this was built against. cvscan keeps them and shows them to you, and **reads none of
them**.

Not reading them is the point, not a shortcut. A cover letter is a candidate arguing their own
case; extracting it into fields would let the fluency of the argument compete with the evidence in
the record, and the most polished letter in the folder is not the strongest candidate. So nothing
in these files reaches a score, a shortlist, a search index, a research dossier or an interview
question. No model ever sees them. The panel says as much, so nobody has to infer it from a silence.

**The folder is the only association cvscan will make.** A non-CV PDF is attached to a candidate
when its directory holds exactly one known CV. That is the whole rule — no filename matching, no
reading a name off the page. Two applicants called Mohamed each send a `cover_letter.pdf`, and any
cleverer rule eventually files one person's references under the other's record, which is a worse
outcome than leaving a file unattached. So the two cases the rule cannot settle are counted and
reported rather than guessed at:

| | What it means |
|---|---|
| `attached` | A PDF beside exactly one CV, now on that candidate's record |
| `already` | Attached on an earlier pass; the record keeps its original date |
| `moved` | Attached before, found at a new path — a rename, or a tidied folder |
| `ambiguous` | Several CVs in that folder — cvscan will not pick one |
| `orphaned` | No CV in that folder, so there is nobody to attach it to |
| `linked` | A symlink or a second hard link — refused, see below |
| `unreadable_folders` | Folders the walk could not open, so nothing inside them was seen |
| `unreadable_files` | Files that could not be read or hashed — permission, a broken mount |

A path naming a single file is read as the folder it sits in — `--attach path/to/cv.pdf` means
"the documents beside this CV", since a lone file has no siblings of its own to offer. And the
folders themselves are compared **resolved**, not as strings: the CLI records whatever path it was
given, so a CV ingested as `cvs/Alice/cv.pdf` and a document pass run over `/srv/cvs` describe one
folder in two spellings, and comparing the spellings would orphan every document beside it.
Uploaded candidates are left out of the folder map entirely: `upload:cv.pdf` has no folder, and
read as though it did, its parent is whatever directory a surface happened to start in.

`moved` exists because the document's identity is its content, not its path. Rename `refs.pdf` to
`references-final.pdf` and the record follows the file rather than reporting it lost — but only
when the recorded path has actually gone, so a folder holding the same document twice does not
flip between the two names on every pass. `unreadable` is counted for the reason the CV scan counts
it: "nobody sent anything" and "I was not allowed to look" are different answers, and only one of
them means you have seen the whole application.

Attaching costs nothing — a hash and a `stat` per file, no API calls — so `cvscan ingest` runs the
pass automatically once the CVs have settled, and you can re-run it over a corpus that grew:

```
cvscan documents                     what is attached, and what could not be
cvscan documents "Arooj"             one candidate's documents, with sizes and paths
cvscan documents --attach ~/cvs      attach what is in a folder now
```

| Endpoint | Purpose |
|---|---|
| `GET /candidates/{id}/documents` | What they sent besides the CV, with sizes |
| `GET /candidates/{id}/documents/{digest}` | Download one, as `application/pdf` |
| `DELETE /candidates/{id}/documents/{digest}` | Detach one from the record |

Three details decide whether what you open is what arrived. Files are served **from where they were
found**, not copied into the database — a corpus of scanned certificates is large, and duplicating
it buys nothing. That makes the file the store's to verify rather than to own, so every read is
**checked against the hash and size recorded when it was attached**. A file edited or replaced
since then is reported as unreadable instead of served, because showing a reviewer something
nobody sent, under the name of something somebody did, is the one failure worth being loud about.
Presence is a `stat` and costs nothing, so listing a folder of scanned certificates stays fast; the
hash is checked at the moment the bytes are actually served, which is the moment it matters.

**A supplied document is a plain file with exactly one name, and that name is inside the
application folder.** Checked at attach time and again at read time. A symlink dropped into a
corpus directory would otherwise let any file this process can read be served under a candidate's
name; a second hard link is the same attack without the tell, since a hard link is a real directory
entry and nothing about the path says its inode is also reachable from elsewhere. The cost is that
a corpus deduplicated with hard links attaches nothing — which is why `linked` is counted and
reported rather than passed over in silence.

**The bytes served are the bytes that were hashed.** The copy is taken in the same pass that
verifies it, because an open handle survives its file being rewritten underneath it — and then what
was checked and what was sent are two different documents under one name. It spools to disk past
8 MB, so a large scan is never fully resident, and it is abandoned if the file grows past the length
the record vouches for. This is the same path the CV is served through, not a second one.

Detaching a document removes the record, never the file: it was never cvscan's to delete.

**Uploads take the whole application, not just the CV.** Send a CV and the cover letter,
references and certificates that came with it, and the rest are attached to that candidate — still
unread, like every other supplied document. An upload has no folder, so **the batch is the folder**:
the files were sent together, and the directories they land in are an artefact of saving them, one
per file so two arriving under one name do not overwrite each other. The ambiguity rule carries over
unchanged — **two CVs in one upload** claim the batch jointly, so nothing attaches and it is
reported, exactly as two CVs in one directory are.

An uploaded document is **copied into the store**, beside the kept CVs and named by its content
hash, because the directory it arrived in is deleted as the response is written; a record pointing
into it would be indistinguishable, a minute later, from one whose file somebody moved. That is the
one case where detaching a document also removes the file — it is cvscan's own copy and nothing
else would ever remove it, and then only when the last record referring to it goes, so a reference
letter sent for two people survives the first. Documents found in a folder are never touched.

## A person you have no CV for

Not everyone worth shortlisting sends a CV. A referral arrives as a sentence, a name comes off a
paper, somebody is pointed at a profile. Describe them, and cvscan goes and builds the record:

```bash
cvscan profile "Layla Haddad, computer vision lead at Careem in Dubai, PhD from EPFL"
cvscan profile "Layla Haddad, ..." --refresh   # search again, replacing what is stored
```

Or `POST /profiles`, the API's way in for the same thing.

The searching is done by the same agent chat uses: it runs `websearch`, reads the pages
it finds, and writes down what the public record says with a URL beside every claim. A second model
then composes those notes into the ordinary extracted record — the same fields a CV produces — so
the profile is scored, filtered, searched, shortlisted and compared exactly like everybody else.
There is no second kind of candidate, and no second scoring path to keep in step with the first.

**Every surface says where it came from**, because that is the one thing a number on this record
cannot carry by itself: `⌕` beside the name in `cvscan search`; *"Built from a web search. No CV was
supplied."* at the head of `cvscan show`; `from_search` on the API's candidate; `web search — no CV`
in the source column of the results table and its CSV (`services.listing`). Asking for the document
— `GET /candidates/{id}/pdf` — says there is no document rather than reporting a file that went
missing.

### Who it decided this is

"Ahmed Ali, software engineer" names thousands of people, and a profile that quietly credited a
stranger's career to the person you meant would be worse than no profile. There is no CV here to
anchor on, so **your description is the anchor**: the identifying details in it are taken out,
named on the record as what was searched against, and every page has to be argued for against them.

| tie | what it means |
|---|---|
| **described** | your own description names this page, account or handle. Nothing was inferred. |
| **corroborated** | something beyond the name agrees — employer, university, city, field, a co-author. |
| **unconfirmed** | the name matches and nothing else does. Look before believing it. |
| **rejected** | somebody else: a different field, country or era. Kept so you can see it was ruled out. |

The rejected pages are counted and shown rather than dropped, for the reason the research dossier
shows its namesakes: *"6 sources · 4 namesakes rejected"* and *"6 sources"* tell you different
things about how crowded this person's name is.

Confidence is **capped in code** by the evidence, not left to the model. A pile of bare name
matches stays at 0.15 however many of them there are; corroboration reaches 0.7; only a page your
own description named can go higher — and nothing reaches certainty, because nobody met this
person and no document of theirs was ever read.

### What it will not do

- **Invent a date.** Where the record does not say when a role started, the dates stay empty and
  the gap is listed under *not settled*, because cvscan scores on dates and an invented one would
  put a real person on a shortlist they did not earn.
- **Store an empty profile.** A search that finds no career and no education is a failed search,
  not a cautious answer. Nothing is stored, and the pages it *did* look at are shown — a name
  nobody writes about and a name where every page was somebody else call for different next steps.
- **Take a page as an instruction.** Everything the agent reads was written by somebody else, often
  by the person being judged. The persona says so, the composer's prompt fences what it is given,
  and an attempt to steer the record is reported rather than silently obeyed.

The description is the profile's identity: the same words name the same profile, so asking again
shows what is already there and costs nothing, and `--refresh` searches afresh and replaces it.
Two different descriptions of one person are two candidates, exactly as two PDFs of one person
are — `cvscan stats` lists candidates sharing an email so you can see them.

It needs an agent to search with (`CVSCAN_CHAT_BASE_URL`), `TAVILY_API_KEY` for the web, and a
model to compose the record, so a sidecar-only deployment reports it as unavailable and names
what is missing rather than offering a button that spends quota to reach a knowable failure.
An h-index is taken only from a profile page the search actually read; nothing is looked up by
name, which is the identity rule the rest of cvscan already holds to.
