# Command line

## Commands

```
cvscan ingest PATHS...   ingest PDFs or directories (recursive, concurrent, resumable),
                         with a progress bar over the files discovered; each CV is stored
                         before it is reported, and memory stays bounded by --workers
                         rather than by batch size
cvscan profile TEXT      build a candidate from a description of a person, by searching
                         the public record; no CV needed, and marked everywhere as built
                         from a search rather than read off a document
cvscan query SQL         ask the store in read-only SQL; --schema prints the tables
                         (this is what the chat agent runs as `cvquery`)
cvscan focus             decide each candidate's field of work, so a shortlist can
                         exclude the kinds it is not hiring; --again re-decides all
cvscan search            filter and free-text search; --role or --saved shortlists for a position
cvscan position draft F  draft a position from a job advert, each rule quoted from it;
                         --save keeps it, --json prints it to edit
cvscan position list     every position, the file's and the saved, with how many fit;
                         also save, show, edit and delete for saved positions
cvscan show NAME         one candidate in full, with the score breakdown
cvscan stats             counts and facets across the store
cvscan rescore           recompute rankings and scores from stored extractions
cvscan review            write the assessment and interview questions for CVs without them
cvscan rank NAME         resolve an institution against the ranking table
cvscan documents [NAME]  what a candidate sent besides their CV, kept unread;
                         --attach DIR attaches what is beside each CV now
cvscan tag NAME TAG...   add your own tags to a candidate
cvscan untag NAME TAG... remove tags from a candidate
cvscan admin create      make an account; the first (an admin) switches the web app to
                         accounts -- see accounts.md; also admin list, admin password
cvscan units on          divide the CV database among departments, labs or teams; also
                         create, grant, file, history ... -- see units.md; ingest --unit
                         files new candidates into one
cvscan erase ID...       erase people on request; their cases are minimised -- see
                         erasure.md; also erasures list|reapply|collect
cvscan hold place ...    a legal hold: nothing it covers can be deleted; also hold list,
                         hold release
cvscan retention run     remove what retention periods have ended for -- see retention.md;
                         also retention show|set|preview|runs, run --dry-run
cvscan tags              every tag in use, with how many CVs carry it
cvscan scholar           look up h-indexes by the ORCIDs written on the CVs
cvscan chat              ask an agent about one or more CVs
cvscan chats             list conversations, or print one
cvscan research NAME     what the public record says about a candidate, and whether it is them
cvscan similar NAME      who else in the store is like this candidate, and why
cvscan websearch         search the web (what the chat agent calls)
cvscan remove NAME       delete a candidate
cvscan serve             serve the REST API (docs at /docs)
```

`--db` (or `CVSCAN_DB`) selects the database; the default is `./cvscan.db`. Only `ingest`
and `profile` create one — they are the two commands that add a candidate, and every other
command fails on a path that does not exist, rather than reporting an empty result for a
mistyped filename. Candidate ids
are the PDF's content hash, so re-ingesting an unchanged file is a no-op, and the same CV
under two filenames is extracted once — not once per file. Two *different* PDFs of the same
person stay two candidates; `cvscan stats` lists candidates sharing an email so you can see
them rather than double-count someone.
