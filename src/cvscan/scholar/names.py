"""Whether two names are one person, and the ORCIDs a text states.

Pure string work: no network. The identity rule every lookup in this package rests on lives here,
so the dossier types can apply it without importing the code that asks the register.
"""

from __future__ import annotations

import itertools
import re
import unicodedata

#: An ORCID as written anywhere: on its own, or inside a URL. Hyphenated in groups of four, which is
#: the only form ORCID itself displays, so this needs no judgment -- and deliberately *not* sixteen
#: bare digits: the checksum passes about one random sixteen-digit string in eleven, and a CV is full
#: of account, phone and ISBN numbers. The hyphens plus the checksum are what make a match a fact
#: rather than a coincidence.
_ORCID = re.compile(r"\b(\d{4})-(\d{4})-(\d{4})-(\d{3}[\dX])\b", re.IGNORECASE)


def valid_orcid(identifier: str) -> bool:
    """Whether `identifier` passes ORCID's own checksum.

    ISO 7064 MOD 11-2 over the first fifteen digits. A CV full of dates and phone numbers throws up
    plenty of sixteen-digit strings; this is what separates an identifier from a coincidence.
    """
    digits = identifier.replace("-", "").upper()
    if len(digits) != 16 or not digits[:15].isdigit():
        return False
    total = 0
    for digit in digits[:15]:
        total = (total + int(digit)) * 2
    remainder = total % 11
    check = (12 - remainder) % 11
    return digits[15] == ("X" if check == 10 else str(check))


def orcids_in(text: str) -> list[str]:
    """Every valid ORCID in `text`, in order, without repeats."""
    found = ("-".join(match.groups()).upper() for match in _ORCID.finditer(text or ""))
    return list(dict.fromkeys(identifier for identifier in found if valid_orcid(identifier)))


#: Name fragments, and the shortest worth comparing on its own: two letters match too much across a
#: corpus -- "Al", "Di", "Le", "bin". Names built entirely of short parts ("Li He", a two-character
#: CJK name) have nothing else to offer, so those fall back to every fragment.
_NAME_TOKEN = re.compile(r"[^\W\d_]{3,}", re.UNICODE)
_ANY_TOKEN = re.compile(r"[^\W\d_]+", re.UNICODE)


#: Latin letters that carry no combining mark to strip, so NFKD leaves them as they are: "Łukasz" and
#: "Lukasz" are one name written two ways, and a register may hold either.
_TRANSLITERATIONS = str.maketrans(
    {"ł": "l", "ø": "o", "đ": "d", "ð": "d", "þ": "th", "ß": "ss", "æ": "ae", "œ": "oe", "ı": "i", "ħ": "h"}
)


#: Every shape an apostrophe takes in a name, since a PDF picks whichever its font had.
_APOSTROPHES = frozenset("'\u2019\u02bc\u2018\u0060\u00b4")


def _parts(name: str) -> list[str]:
    """A name's own pieces, in order: accents folded, case and punctuation gone.

    Every dash becomes a space and every apostrophe closes up, whichever code point the PDF used:
    text lifted out of a PDF carries U+2010, U+2011 and U+2013 as readily as "-", and U+2019 as
    readily as "'", and matching only the ASCII pair would leave the same name unmatched over a
    typographic detail nobody can see. So "D'Arcy" is "darcy" and "Al-Sayed" is "al", "sayed".
    """
    folded = unicodedata.normalize("NFKD", name).casefold().translate(_TRANSLITERATIONS)
    plain = "".join(
        " " if unicodedata.category(character) == "Pd" else "" if character in _APOSTROPHES else character
        for character in folded
        if not unicodedata.combining(character)
    )
    return [match.group() for match in _ANY_TOKEN.finditer(plain)]


def _fragments(name: str, pattern: re.Pattern[str] = _NAME_TOKEN) -> set[str]:
    """The pieces of a name to match on, including the ways it may have been written joined up.

    A register writes a compound name whichever way it likes, so both spellings are offered: the
    parts on their own, and each part joined to the next where the first is two letters -- one
    syllable of a name written apart in one place and joined in another ("Mi Na Park" and "Mi-Na
    Park" are one person, and only the joined form gives a long word to match on).
    """
    parts = _parts(name)
    joined = [first + second for first, second in itertools.pairwise(parts) if len(first) == 2]
    return {piece for piece in (*parts, *joined) if pattern.fullmatch(piece)}


def _two_letter_parts(name: str) -> set[str]:
    """The two-letter pieces of a name: real parts, unlike the single letters of an initialled form,
    and too short to be evidence on their own."""
    return {part for part in _parts(name) if len(part) == 2}


def names_agree(candidate: str | None, found: str | None) -> bool:
    """Whether these two names are the same person, as far as two names can say.

    A CV is not the only place an ORCID appears on it: a publication list carries coauthors' and a
    reference section carries a supervisor's, and picking one of those would put a stranger's
    h-index on this candidate's shortlist -- the exact harm that made this lookup ORCID-only in the
    first place. So the profile that comes back has to be named like the candidate.

    Two shared words and no word that disagrees. Two is because one is not enough on a corpus where
    Khan, Ali and Ahmed are the commonest surnames there are: "Sara Khan" is not "Imran Khan". And
    counting shared words is not enough on its own once names run to three -- "Sara Ali Khan" and
    "Imran Ali Khan" share two of them and are two different people -- so every long word of one
    name must appear in the other, and a name that brings a word the other lacks disagrees however
    much of the rest it shares. One shared word is enough only when the
    *register* is the abbreviated side -- "S. A. Dar", "M. Al Sayed" -- since there is no second word
    there to share. Not the other way round: a candidate name the extraction cut down to "Khan" is
    still held to two, or it would take the first coauthor of that surname. Diacritics are folded,
    punctuation and word order ignored, and fragments under three letters are not evidence on their
    own -- though a two-letter part is a name part rather than a droppable initial, so where those
    disagree the long words have to carry the match two-to-one.

    Fails closed on a missing name either side: with nothing to compare, an ORCID from a publication
    list would be accepted on trust, and the rule this feeds says an h-index that cannot be
    established is no h-index at all.
    """
    if not candidate or not found:
        return False
    ours, theirs_parts = _parts(candidate), _parts(found)
    if not ours or not theirs_parts:
        return False
    if not any(len(part) >= 3 for part in (*ours, *theirs_parts)):
        # Neither name has a long word to match on -- "Li He", "Ng An", a two-character CJK name --
        # which would otherwise be unmatchable however exactly they agree, denying a real candidate
        # their label. Held to every part agreeing, since short words are the weakest evidence there
        # is: "Li He" is "He Li" and nothing else.
        return set(ours) == set(theirs_parts)
    if set(ours) == set(theirs_parts):
        # The same words in some order. The strongest evidence two names can offer, and the only
        # rule here that is symmetric by construction: "Wei Li" and "Li Wei" are one person written
        # two ways, and which of them the CV happened to carry must not decide whether they match.
        return True
    mine, theirs = _fragments(candidate), _fragments(found)
    if not mine or not theirs:
        # One side has a real word and the other has none to match it with -- a CV whose name came
        # out as "Li" against a coauthor's "Wei Li". Nothing here establishes the same person.
        return False
    # One shared word is enough only when the *register* is the abbreviated side -- "S. A. Dar",
    # "M. Al Sayed" -- or when neither name has a second word to offer. A candidate name the
    # extraction cut down to "Khan" must not take the first coauthor called Imran Khan, so a short
    # candidate name against a fuller profile is held to two.
    if not (mine <= theirs or theirs <= mine):
        # Every long word of one name has to appear in the other. Counting shared words alone is
        # not enough once names run to three: "Sara Ali Khan" and "Imran Ali Khan" share two, and
        # are two different people who happen to carry the same family names -- which on this corpus
        # is not a corner case but the common shape of a name. What distinguishes them is the word
        # each has that the other does not, so a name that brings one is a name that disagrees.
        return False
    needed = 1 if len(theirs) == 1 else 2
    if _two_letter_parts(candidate) != _two_letter_parts(found):
        # A two-letter fragment is a name part, not an initial: "Li", "Ng", "bin". Dropping those
        # from the sets above is what would let "Li Wei" match a coauthor called "Wei Zhang" on the
        # one word they share, so where they do not agree the long words have to carry the match on
        # their own -- which two of them can, and one cannot.
        needed = 2
    return len(mine & theirs) >= needed
