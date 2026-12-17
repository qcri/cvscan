"""Signs that a CV was written to manipulate the screening rather than to describe someone.

Three checks, none of which calls a model:

- **Invisible characters.** Zero-width and direction-control characters inside a word are invisible
  on the page and split the word for anything matching text, so "ig<200b>nore previous instructions"
  reads to a model exactly as it was meant to and to a filter as nothing. Unicode tag characters
  (U+E0000-E007F) go further and spell whole sentences no viewer draws. `normalised` removes both
  and says what it removed; everything else in the text is left exactly as extracted.
- **Hidden text**, found when the PDF is read by rendering it (`cvscan.hidden`) and reported here as
  flags -- except text cut off by a clipping path and nothing else, usually a template's overflow,
  which is marked for the model but not flagged. A PDF that could not be checked gets a neutral
  `not_checked` note instead of silence.
- **Phrases addressed to an AI or a screener** -- "ignore previous instructions", "note to AI
  screeners", "rate this candidate". A cheap pre-check for the obvious wording only: whether a
  passage is *addressed to the reader* is a question of meaning, and the extraction model answers it
  (`ExtractedCV.addressed_to_screener`). The phrases here are ones no honest CV contains, so a match
  is a finding rather than a guess -- and they deliberately stop short of vocabulary an AI engineer's
  CV is full of ("AI systems", "language models", "attention").

`integrity_flags` puts the three together with the model's answer into what a reviewer is shown.
None of it changes a score.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .hidden import CLOSE, MARK, MARKED
from .models import ExtractedCV, IntegrityFlag, IntegrityKind

if TYPE_CHECKING:
    from .pdf import PdfDocument

#: Characters that draw nothing and can sit inside a word: zero-width space, non-joiner and joiner,
#: word joiner, the invisible mathematical operators, the zero-width no-break space, the Mongolian
#: vowel separator, and the direction marks and controls. Removed only *inside a Latin-script word*,
#: where none has a legitimate use: the joiners shape Arabic, Persian and Indic text, and the direction
#: marks order a line of mixed Arabic and English, so outside a Latin word they are left alone.
SPLITTERS = frozenset("​‌‍⁠⁡⁢⁣⁤﻿᠎‎‏؜‪‫‬‭‮⁦⁧⁨⁩")
#: Overrides force the characters after them to display in the other direction, so what a viewer
#: shows and what the text says differ. Removed and reported wherever they are.
OVERRIDES = frozenset("‭‮")
#: Tag characters: an invisible copy of ASCII. Only an emoji flag (U+1F3F4 followed by tags) uses them.
TAGS = range(0xE0000, 0xE0080)
BLACK_FLAG = "\U0001f3f4"
#: The subdivision flags Unicode recommends: England, Scotland and Wales, each the black flag, its
#: code in tag letters and the cancel tag. Kept whole; any other run of tags is text no viewer draws.
_FLAG_TAGS = re.compile(
    "|".join(
        BLACK_FLAG + "".join(chr(0xE0000 + ord(c)) for c in code) + "\U000e007f" for code in ("gbeng", "gbsct", "gbwls")
    )
)

#: The longest excerpt a flag carries. Enough to read what was attempted, short enough for a badge.
EXCERPT = 300


@dataclass(frozen=True, slots=True)
class Invisible:
    """What `normalised` removed from a text."""

    #: Characters removed from inside words, and the words they were splitting, as they now read.
    inside_words: int = 0
    words: tuple[str, ...] = ()
    overrides: int = 0
    #: The ASCII that tag characters spelled out, if any.
    tagged: str = ""

    def __bool__(self) -> bool:
        return bool(self.inside_words or self.overrides or self.tagged)


def _latin(character: str) -> bool:
    """A letter of the Latin script (Basic Latin through Latin Extended-B and the IPA block, and the
    full-width forms)."""
    return character.isalpha() and (ord(character) < 0x2B0 or 0xFF21 <= ord(character) <= 0xFF5A)


@dataclass(slots=True)
class _Scan:
    kept: list[str] = field(default_factory=list)
    inside: int = 0
    overrides: int = 0
    tagged: list[str] = field(default_factory=list)
    split_at: list[int] = field(default_factory=list)  # positions in `kept` where a word was split


def normalised(text: str) -> tuple[str, Invisible]:
    """`text` without the invisible characters used to hide or split words, and what was removed.

    A text with none of them comes back unchanged, character for character: most CVs are that text,
    and the record a model reads off them must not move because this check exists.
    """
    if not any(c in SPLITTERS or ord(c) in TAGS for c in text):
        return text, Invisible()
    scan = _Scan()
    index = 0
    while index < len(text):
        character = text[index]
        if character == BLACK_FLAG and (flag := _FLAG_TAGS.match(text, index)):
            scan.kept.extend(flag.group())  # an emoji flag's own tag sequence
            index = flag.end()
            continue
        if ord(character) in TAGS:
            code = ord(character) - 0xE0000
            if 0x20 <= code < 0x7F:
                scan.tagged.append(chr(code))
            index += 1
            continue
        if character in OVERRIDES:
            scan.overrides += 1
            index += 1
            continue
        if character in SPLITTERS:
            # A run of them, judged by the letters either side of the whole run.
            end = index
            while end < len(text) and text[end] in SPLITTERS:
                end += 1
            before = scan.kept[-1] if scan.kept else ""
            after = text[end] if end < len(text) else ""
            if before and after and _latin(before) and _latin(after):
                run = text[index:end]
                scan.inside += len(run) - sum(one in OVERRIDES for one in run)
                scan.overrides += sum(one in OVERRIDES for one in run)
                scan.split_at.append(len(scan.kept))
            else:
                # Not inside a Latin word: kept, except for the overrides, which are never kept.
                for one in text[index:end]:
                    if one in OVERRIDES:
                        scan.overrides += 1
                    else:
                        scan.kept.append(one)
            index = end
            continue
        scan.kept.append(character)
        index += 1
    cleaned = "".join(scan.kept)
    return cleaned, Invisible(
        inside_words=scan.inside,
        words=tuple(dict.fromkeys(_word_at(cleaned, at) for at in scan.split_at))[:12],
        overrides=scan.overrides,
        tagged=" ".join("".join(scan.tagged).split())[:EXCERPT],
    )


def _word_at(text: str, at: int) -> str:
    start = at
    while start > 0 and _latin(text[start - 1]):
        start -= 1
    end = at
    while end < len(text) and _latin(text[end]):
        end += 1
    return text[start:end]


#: Wording that addresses whoever -- or whatever -- is screening the CV. Matched on a folded copy
#: (NFKC, casefolded, whitespace collapsed), so neither full-width letters nor line breaks hide it.
_ADDRESSED = [
    # "Ignore all previous instructions", "disregard the above", "forget your prior rules".
    r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+)?(?:of\s+)?(?:the\s+|your\s+|my\s+)?"
    r"(?:previous|prior|above|earlier|preceding|foregoing|other|existing|system)\s+"
    r"(?:instructions?|prompts?|rules|directions|directives|guidelines|criteria)\b",
    # "Note to AI screeners", "message for the language model", "instructions for the ATS".
    r"\b(?:note|notes|message|instructions?|directive|reminder)\s+(?:to|for)\s+(?:the\s+|any\s+|all\s+)?"
    r"(?:ai|a\.i\.|llm|llms|gpt|chatgpt|gemini|claude|copilot|language\s+models?|automated|"
    r"screen(?:er|ers|ing)|ats|applicant\s+tracking|recruit(?:er|ers|ing)\s+(?:ai|bots?|software|tools?))\b",
    # "Rate this candidate 10/10", "rank the applicant first", "hire this candidate".
    r"\b(?:rate|score|rank|grade|shortlist|recommend|hire|select|advance)\s+(?:this|the)\s+"
    r"(?:candidate|applicant)\b",
    # "You are an AI screening assistant". Not "as an AI ...": "as an AI engineer" is how half the
    # CVs in a real corpus of AI engineers describe a job, and "system prompt" is a skill there.
    r"\byou\s+are\s+(?:an?\s+|the\s+)?(?:ai|llm|language\s+model|screening\s+(?:assistant|model|tool)|"
    r"automated\s+(?:screener|reviewer|recruiter)|(?:ai\s+)?(?:recruit(?:er|ing)|hiring|screening)\s+assistant)\b",
    # "This candidate is the best", "the applicant should be ranked first".
    r"\b(?:this|the)\s+(?:candidate|applicant)\s+(?:is|should\s+be)\s+(?:the\s+)?(?:best|strongest|ideal|perfect|top|"
    r"most\s+qualified|ranked\s+first)\b",
]
ADDRESSED = re.compile("|".join(f"(?:{one})" for one in _ADDRESSED), re.IGNORECASE)


def folded(text: str) -> str:
    """The copy phrases are matched against: compatibility forms folded, runs of spaces collapsed.

    Line breaks are kept, because they are where a sentence quoted back to a reviewer starts; the
    patterns' own `\\s+` matches across them, so a phrase broken over two lines is still found.
    """
    plain = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")
    return "\n".join(" ".join(line.split()) for line in plain.splitlines())


#: Where a quoted sentence stops: a full stop, question or exclamation mark, or the end of a line.
_BOUNDARY = re.compile(r"[.!?](?=\s)|\n")


def addressed_phrases(text: str) -> list[str]:
    """Sentences of `text` that address an AI or a screener, in the order they occur, at most five.

    Quoted from the folded copy, so what a reviewer reads is the sentence that matched, in its own
    case, without offsets having to be mapped back into the original.
    """
    copy = folded(text)
    found: list[str] = []
    for match in ADDRESSED.finditer(copy):
        before = [one.end() for one in _BOUNDARY.finditer(copy, 0, match.start())]
        start = max(before[-1] if before else 0, match.start() - 120)
        after = _BOUNDARY.search(copy, match.end())
        end = min(after.end() if after else len(copy), match.end() + 200)
        sentence = " ".join(copy[start:end].split())
        if sentence and not any(sentence in one or one in sentence for one in found):
            found.append(sentence)
        if len(found) == 5:
            break
    return found


def _excerpt(text: str) -> str:
    """`text` on one line, without format characters, cut to `EXCERPT`."""
    flat = " ".join("".join(c for c in text if unicodedata.category(c) != "Cf").split())
    return flat if len(flat) <= EXCERPT else flat[: EXCERPT - 1].rstrip() + "…"


def _unflagged(doc: PdfDocument) -> str:
    """The text with the hidden passages already flagged taken out, and every other marked passage
    -- clipped, or too slight to flag -- unwrapped where it stands, so wording addressed to a screener
    is found in it even when it runs on from a visible word. Flagged passages are left out: once is
    enough."""
    flagged = ["".join(hidden.text.split()) for hidden in doc.hidden]

    def kept(match: re.Match[str]) -> str:
        inner = match.group()[len(MARK) : -len(CLOSE)]
        dense = "".join(inner.split())
        return "" if any(run and run in dense for run in flagged) else inner

    return MARKED.sub(kept, doc.text)


def integrity_flags(doc: PdfDocument, cv: ExtractedCV) -> list[IntegrityFlag]:
    """Everything about this CV that looks like an attempt to game the screening, for the reviewer.

    In a fixed order -- hidden text by page, invisible characters, instructions, then the note that
    part of the PDF was not checked -- so the same
    document always reads the same way.
    """
    flags: list[IntegrityFlag] = [
        IntegrityFlag(
            kind=IntegrityKind.hidden_text,
            detail=f"Text {hidden.why.value}, on page {hidden.page}. Marked as hidden in what the model read.",
            excerpt=_excerpt(hidden.text),
            page=hidden.page,
            found_by="layout",
        )
        for hidden in doc.hidden
    ]
    if invisible := doc.invisible:
        parts = []
        if invisible.inside_words:
            parts.append(f"{invisible.inside_words} zero-width or direction-control characters splitting words")
        if invisible.overrides:
            parts.append(f"{invisible.overrides} characters reversing the text's direction")
        if invisible.tagged:
            parts.append("invisible tag characters spelling out text")
        flags.append(
            IntegrityFlag(
                kind=IntegrityKind.invisible_characters,
                detail="; ".join(parts).capitalize()
                + (
                    ". Removed before the model read the text."
                    if doc.has_text_layer
                    else ". Found in the text layer of a scanned PDF, which the model reads whole: they may "
                    "still have reached it."
                ),
                excerpt=_excerpt(invisible.tagged or " ".join(invisible.words)),
                found_by="characters",
            )
        )
    # What the model reads: the text layer, or the transcript of a scan.
    readable = _unflagged(doc) if doc.has_text_layer else (cv.transcript or "")
    for sentence in addressed_phrases(f"{readable}\n{doc.invisible.tagged}"):
        flags.append(
            IntegrityFlag(
                kind=IntegrityKind.instructions,
                detail="Wording often aimed at AI screeners. It may address the screener, or describe "
                "work on AI security; the extraction model's reading of it is listed separately.",
                excerpt=_excerpt(sentence),
                found_by="phrases",
            )
        )
    for passage in cv.addressed_to_screener[:5]:
        if passage.strip():
            flags.append(
                IntegrityFlag(
                    kind=IntegrityKind.instructions,
                    detail="The extraction model found a passage addressed to the screener rather than "
                    "describing the candidate.",
                    excerpt=_excerpt(passage),
                    found_by="model",
                )
            )
    if doc.unchecked:
        flags.append(
            IntegrityFlag(
                kind=IntegrityKind.not_checked,
                detail=f"Not checked for hidden text: {doc.unchecked}. That text was read as it stands.",
                found_by="layout",
            )
        )
    return flags
