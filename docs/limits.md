# Limits worth knowing

- **The chat agent is not sandboxed.** It has a shell, and that shell runs with the permissions of
  whoever runs cvscan: in the container, that reaches the mounted CV directory and the database. The
  harness ships a sandbox and cvscan does not use it — composed in, with bubblewrap installed and
  verified working, a question that answers in seconds instead answered nothing in minutes, on the
  host and in the container alike. A chat that hangs is worse than one that is honest about its
  blast radius, so: run it in the container rather than on a workstation, and treat a corpus of CVs
  from strangers as what it is — untrusted text that an agent with a shell is reading. The
  containment is the container; `cvscan.chat.confined()` reports whether the machine could do
  better. Worth revisiting when the harness leaves developer preview.
- **A CV can try to manipulate the model reading it.** Hidden text, invisible characters and
  wording addressed to an AI are found when the PDF is read, kept from the model where hidden, and
  flagged; text covered by a later shape or a clipping path, and fewer than three hidden words, are
  not. See [CVs that try to manipulate the model](security-model.md).
- **A research dossier is a judgement about a real person, from public pages written by strangers.**
  cvscan holds it to what its sources can carry — per-source verdicts, a confidence ceiling enforced
  in code, and a URL on every claim — but a `corroborated` verdict is still an inference, and an
  `unconfirmed` one is barely evidence at all. Read the sources before acting on the summary, and
  treat the dossier as something to check rather than something to trust. It is also *published
  information about an applicant*: keep it inside the hiring decision it was gathered for.
- The chat depends on a **developer-preview** dependency whose own README promises breaking changes,
  so `deepseek-harness-sdk` is pinned exactly. Upgrading it is a change to test, not to take.
- The bundled ranking (Leiden, open) measures research output only, and by count, so it favours
  large research universities; one you import is only as good as its source, and every ranking
  reflects its own methodology. An unmatched institution scores neutrally, not poorly. See
  [University rankings](rankings.md).
- Scores are a transparent heuristic for **sorting and shortlisting**, not a hiring
  decision. Rank and GPA correlate with opportunity as much as with ability; read the
  breakdown before acting on the number, and treat neutral defaults as "unknown".
- **The continuity component measures circumstance, not capability.** Career breaks,
  caring responsibilities, contract work and job searching all read as discontinuity. It is
  capped at 20% of the experience score and every deduction is spelled out in the
  breakdown — and if it is not appropriate for your process, set
  `Weights(years=0.7, seniority=0.3, continuity=0.0)` and `cvscan rescore`.
- Extraction quality is model-dependent. Spot-check sidecars for CVs that matter. Very long
  academic CVs can exhaust the output budget; extraction fails loudly rather than returning
  a partial record, and `cvscan ingest --max-tokens` is the knob.
- `Candidate` validates that its education and ranking-match lists correspond one to one,
  and that check runs when a stored record is read back. It is the right invariant — every
  view reads the two lists in lockstep — but it means a future schema change that
  invalidates stored records needs a re-ingest rather than a silent partial read.
- Text search covers the PDF's text layer, or the model's transcript when there is no text
  layer. Diacritics are folded. A CV ingested from a sidecar with neither text nor transcript
  is searchable only through its extracted fields.
