"""Reading the text of an openly licensed paper, fetched only from a public address."""

from __future__ import annotations

import logging
import urllib.error
import urllib.parse
import urllib.request

from .models import Publication
from .register import TIMEOUT_SECONDS

logger = logging.getLogger(__name__)


#: Most a paper may be before cvscan declines to read it. Generous for a PDF of an article, and
#: bounded so a mislabelled link to a dataset or a thesis cannot become the largest thing in a run.
MOST_A_PAPER_CAN_BE = 20 * 1024 * 1024
#: How much of a paper reaches the judge. The opening pages carry the problem, the approach and the
#: claims; a whole paper would crowd out everything else it is being weighed against.
PAPER_TEXT_LIMIT = 12_000


#: Redirects a paper fetch will follow. Publishers and repositories redirect once or twice; a chain
#: longer than this is not a paper being served.
MOST_REDIRECTS = 3


def _public_host(url: str) -> bool:
    """Whether a URL points somewhere on the public internet.

    The address in `best_oa_location.pdf_url` is a third party's, reached because a register listed
    it. A register entry that redirects to `169.254.169.254` or to something on the host's own
    network would have cvscan fetching an internal service and handing it to a model, so every hop
    is checked rather than only the first.
    """
    import ipaddress
    import socket

    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return False
    try:
        found = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    for entry in found:
        address = ipaddress.ip_address(entry[4][0])
        if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved:
            return False
    return bool(found)


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """Hands each redirect back rather than following it, so every hop can be checked first."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise _Redirected(newurl)


class _Redirected(Exception):
    def __init__(self, where: str) -> None:
        super().__init__(where)
        self.where = where


def _fetch_pdf(url: str, *, timeout: float) -> bytes:
    """Fetch a PDF, checking the destination at every hop and reading no more than a paper's worth."""
    opener = urllib.request.build_opener(_NoRedirects)
    for _ in range(MOST_REDIRECTS + 1):
        if not _public_host(url):
            logger.info("refusing to fetch %s: not a public address", url)
            return b""
        request = urllib.request.Request(url, headers={"User-Agent": "cvscan (+https://github.com)"})
        try:
            with opener.open(request, timeout=timeout) as reply:
                if "pdf" not in (reply.headers.get("Content-Type") or "").casefold():
                    return b""
                return reply.read(MOST_A_PAPER_CAN_BE + 1)
        except _Redirected as hop:
            url = urllib.parse.urljoin(url, hop.where)
    logger.info("gave up on %s after %d redirects", url, MOST_REDIRECTS)
    return b""


def read_paper(work: Publication, *, timeout: float = TIMEOUT_SECONDS) -> str:
    """The text of an openly licensed paper, for a work the register has no abstract for.

    Only where the register itself points at a free copy, which is the limit of what is actually
    established: OpenAlex lists a location it believes is readable without payment, not a licence.
    So cvscan fetches nothing that would have to be got past a paywall, and says no more about the
    copy than that it was free to read. Roughly half the works with no abstract have one, which is
    exactly the gap this fills.

    Failure is silence rather than an exception. A missing paper costs a sentence of description in
    a section that has the title, the venue, the year and the citations without it.
    """
    if not work.pdf_url or work.abstract:
        return ""
    try:
        data = _fetch_pdf(work.pdf_url, timeout=timeout)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        logger.info("could not read %s: %s", work.pdf_url, exc)
        return ""
    if not data:
        return ""
    if len(data) > MOST_A_PAPER_CAN_BE:
        logger.info("%s is larger than %d bytes; not read", work.pdf_url, MOST_A_PAPER_CAN_BE)
        return ""
    from ..pdf import text_of  # local: pypdf is heavy, and only a live run with an open paper needs it

    return text_of(data, PAPER_TEXT_LIMIT)
