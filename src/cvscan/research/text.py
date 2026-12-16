"""Making strangers' text safe to store, to show and to quote into a prompt.

Everything research handles was written by somebody else -- a page, a profile, an abstract, the CV
itself -- and all of it ends up either rendered in front of a reviewer or fenced inside a prompt.
`plain` flattens a line of it, `linkable` decides whether a URL may become a link, and `quoted`
defuses the markers that fence quoted evidence. Standard library only.
"""

from __future__ import annotations

import re
import urllib.parse

#: Markdown that would render as something other than text: links, images, and the fences that would
#: let a snippet pose as structure. Stripped from every string the model echoes back, because those
#: strings began life as pages written by strangers and end it rendered in front of a reviewer.
MARKUP = re.compile(r"!?\[[^\]]*\]\([^)]*\)|[<>`|]|^\s*(?:#{1,6}|[-*]{3,})\s*", re.MULTILINE)


#: A `\uXXXX` that arrived as six literal characters rather than as the character it names. Models
#: emit these into JSON string values often enough that six of thirty-eight stored dossiers carry
#: one, and a reviewer reads "line for line \u2014 Apple from June 2025" on the page.
ESCAPED = re.compile(r"\\u([0-9a-fA-F]{4})")


def _unescaped(found: re.Match[str]) -> str:
    """The character an escape names, when it names a character worth having.

    Control codes and surrogates are left as they were written. A `\\u0000` decoded into a real NUL
    would be a byte this text is about to be stored and rendered with, which is worse than the six
    characters it arrived as -- and nothing a reviewer needs to read is in that range.
    """
    written = chr(int(found.group(1), 16))
    return written if written.isprintable() or written.isspace() else found.group(0)


def plain(text: str | None, limit: int = 2000) -> str:
    """One line of a hostile page's prose, safe to store and to show.

    Sanitised on the way in as well as escaped on the way out: a dossier is persisted and read
    later, possibly by a surface that renders markdown, and a search result that talked the model
    into echoing a link should not become a link a reviewer can click.

    The unescaping happens first, and the order is the whole of it: `\u003cscript` unescaped after
    the markup strip would be a `<` that arrived on the page behind the guard meant to remove it.
    """
    written = ESCAPED.sub(_unescaped, text or "")
    stripped = MARKUP.sub(" ", written)
    return " ".join(stripped.split())[:limit]


#: The only schemes a finding may point at. A `javascript:` or `data:` URL in a rendered link is an
#: attack, and no legitimate source needs either.
LINKABLE = ("http://", "https://")


def linkable(url: str) -> str:
    """A finding's URL if it is safe to render as a link, else the empty string.

    Trimmed at the ends only. Whitespace or control characters *inside* a URL mean it is malformed
    -- `https://example.com/\n@evil.example` is two things stuck together -- and what a browser does
    with it is its own business, so cvscan does not make it a link.
    """
    cleaned = (url or "").strip()
    if any(character.isspace() or ord(character) < 0x20 for character in cleaned):
        return ""
    if not cleaned.lower().startswith(LINKABLE):
        return ""
    # A host, not merely something after the slashes: `https:///foo` and `https://?q=x` are nowhere
    # a reviewer can go, and a link to nowhere in a dossier is a link that looks checked and is not.
    host = urllib.parse.urlsplit(cleaned).hostname or ""
    # A dot for a name or an IPv4 address, a colon for an IPv6 literal. Either is somewhere to go;
    # `https:///foo` and `https://?q=x` are not.
    return cleaned if "." in host.strip(".") or ":" in host else ""


#: The markers that fence quoted evidence in the bar prompt. Text inside a fence that contains one
#: can close it and continue as though it were the prompt, so every quoted string is defused first.
#: The prompt's standing instruction is the second line of defence, not the first.
FENCE = re.compile(r"<<<|>>>")


def quoted(text: str | None, limit: int = 2000) -> str:
    """One string of somebody else's writing, safe to put inside a fenced block of a prompt."""
    return FENCE.sub("<", plain(text, limit))
