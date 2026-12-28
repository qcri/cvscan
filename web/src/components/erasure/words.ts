/** What an erasure is asked for: records (by candidate id) and cases (by case id). */
export interface Scope {
  candidates: string[];
  cases: string[];
}

const PLURAL: Record<string, string> = {
  "research dossier": "research dossiers",
  "virtual interview": "virtual interviews",
  evaluation: "evaluations",
  comment: "comments",
  "decision rationale": "decision rationales",
  conversation: "conversations",
};

/** The words of the erasure dialog, in one place so the page and its tests agree. */
export const erasureWords = {
  title: "Erase on request",
  lead: "For a person who asked to be forgotten. Their records, files and conversations are deleted. Their hiring cases keep a structured record of the decision: the form's answers, outcomes, dates and who took part, with nothing naming them. This cannot be undone.",
  noRecord: "No record of theirs is left in the CV database: only the case below.",
  heldConversation: "lists someone on legal hold, so it stays",
  doneTitle: "Erased",
  doneLead:
    "The erasure is recorded with counts only. It is applied again on its own if a backup is ever restored.",
  gone: "record already deleted; its data remains",
  cases:
    "A case is minimised: the candidate, every note, comment and rationale go; the form's scores, the outcome and the dates stay, so the hiring decision can still be accounted for.",
  endCase: "End this case now, with no hiring outcome. Everyone on it sees that it ended.",
  incidental:
    "The person's name or email appears in what others wrote. cvscan reports it and leaves it as it is: edit or delete it there if the request covers it.",
  outside:
    "The person's files are also in folders cvscan reads but does not own. cvscan does not delete them: do that where they are.",
  /** "3 mentions in evaluations". */
  kind(kind: string, count: number): string {
    const what = PLURAL[kind] ?? kind;
    return `mention${count === 1 ? "" : "s"} in ${what}`;
  },
};
