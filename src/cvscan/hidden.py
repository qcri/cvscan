"""Text in a PDF that a person reading the page cannot see.

A CV is read twice: by the reviewer, who sees the rendered page, and by a model, which reads the
text layer. Anything in the second and not the first is text written for the model alone -- white
on white, a hairline font size, a line placed off the edge of the page, text set never to be
painted -- and nobody writes that into a CV for an honest reason.

This module renders each page with pdfium, the PDF engine in Chrome, and looks at the pixels where
each character of the text layer sits. Where the rendered page shows one flat colour there, nobody
reading the page can see the character, however the PDF arranged it: a colour, a transparency, a
blend mode, a layer switched off, a clipping path, a shape or an annotation drawn over it, a form, a
font whose glyphs draw nothing. Text under 2 points and text outside the page are hidden whatever
the pixels show.

Deliberately narrow, because a false alarm costs an innocent applicant a warning badge. Text drawn
over anything that is not flat -- a photo, a scan, a gradient, other text -- counts as visible, and
a flat region must stay flat in a second, anti-aliased render before it counts as hidden. And
hidden text is marked, not deleted (`MARK`): if the render is ever wrong, the model is still given
the words, told a reader cannot see them.

Model-free and network-free: it is part of reading a PDF.
"""

from __future__ import annotations

import ctypes
import logging
import math
import re
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from enum import StrEnum
from io import BytesIO
from typing import Any

import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

logger = logging.getLogger(__name__)


class Unchecked(ValueError):
    """A page could not be checked within the work allowed: too many pixels' worth of glyphs. The
    page is read as it stands and labelled unchecked (`Visibility.unchecked`), never passed as clean."""


class Hidden(StrEnum):
    """Why a piece of text cannot be seen. The value is how a reviewer is told."""

    colour = "the same colour as the background"
    tiny = "too small to read"
    off_page = "outside the page"
    unpainted = "set never to be painted"
    unseen = "not visible on the rendered page"
    #: Outside the clipping path drawn around it: a line of a template that runs past its box. Marked
    #: for the model like any hidden text, but not worth a flag on its own -- it is usually honest.
    clipped = "cut off by a clipping path"


#: Pages are rendered at this resolution. Enough for a 5-point footnote's glyphs to cover whole
#: pixels; a page of A4 is about 1.4 million of them.
DPI = 120
#: A page is rendered smaller when it would take more pixels than this, or be longer than
#: `MAX_SIDE` on either side, so a page declared a hundred feet wide costs what an A4 one does.
MAX_PIXELS = 4_000_000
MAX_SIDE = 16_384
#: Pixels examined per page, so a page of thousands of page-sized glyphs costs a bounded amount of
#: work. A page that needs more is read as it stands and labelled unchecked (`Unchecked`).
MAX_EXAMINED = 50_000_000
#: Pages checked per document. A CV has a handful; a longer document is read as it stands, without
#: the check, and labelled unchecked.
MAX_PAGES = 200
#: Below this size, in points, text is a line rather than words -- either its height, or its width
#: squeezed by a matrix. Footnotes in real CVs are set at five or six; a hidden instruction at one.
MIN_TEXT_SIZE = 2.0
#: Pixels around a character that differ by no more than this on every channel (of 255) are one
#: flat colour: #F2F2F2 text on white is invisible, #DDDDDD text on white is pale but readable. The
#: first render has anti-aliasing off, so a glyph's pixels carry its full colour at any size and the
#: threshold needs no scaling for a small box; the confirming render has it on, so a stroke thinner
#: than a pixel still leaves a trace.
SAME_COLOUR = 18
#: Pixels added around each glyph's box, so the region holds the glyph's edge and some of what is
#: around it. Stroked text gets its stroke's width on top.
MARGIN = 1
#: Text rendered smaller than this many pixels -- only on a page so large it was rendered below
#: `DPI` -- may lose its glyphs to the coarse grid, so its pixels are not evidence either way.
MIN_PIXELS = 4.0
#: In the smoothed render, how far a pixel may stray from the rest of a region before it counts as a
#: trace of text whose own colour would stand out: a thin stroke shades a pixel only a little.
TRACE = 4
#: A scanned CV with hidden text is sent to the model as pictures of its pages, at this resolution.
SCAN_DPI = 150
#: Pixels of pictures made for one scan: about thirty pages of A4. Past it the scan is not sent.
MAX_SCAN_PIXELS = 64_000_000
#: Work allowed for aligning pdfium's reading of a page with pypdf's, in pairs of equal characters
#: compared. A page of repeated letters would otherwise take quadratic time; past it, the page's
#: text is taken from pdfium.
MAX_ALIGNMENT = 20_000_000

#: What hidden text is wrapped in, in the text a model reads. The brackets are removed from a CV's
#: own text first, so no visible line can pass itself off as hidden or close a marked passage.
OPEN, CLOSE = "⟦", "⟧"
MARK = OPEN + "hidden in the PDF: "
MARKED = re.compile(re.escape(MARK) + "[^" + CLOSE + "]*" + CLOSE)

#: A word, for deciding whether hidden text says anything: three or more letters in a row.
WORD = re.compile(r"[^\W\d_]{3,}")
#: Hidden text is marked once it holds a word the visible page does not, and reported -- flagged on
#: the candidate -- once it holds this many. Real PDFs are full of stray invisible glyphs -- a white
#: bullet, a space past the margin, a word a template repeats out of sight -- that tell a model
#: nothing the page does not; a hidden "Stanford" is worth marking, a hidden sentence worth a flag.
MIN_NEW_WORDS = 3

#: pdfium is not thread-safe, across documents as much as within one, and cvscan reads PDFs from
#: worker threads. Every call into it, closing included, happens under this lock.
_PDFIUM = threading.Lock()


@dataclass(frozen=True, slots=True)
class HiddenText:
    """Text found on one page that a reader of that page cannot see."""

    page: int  # 1-based
    why: Hidden
    text: str
    #: Hidden beyond reasonable doubt: the rendered region is flat *and* the text is the colour of
    #: what is under it, under 2 points, or off the page. Text that is flat for another reason -- a
    #: layer switched off, render mode 3, a shape over it -- is hidden too, but on the render alone.
    certain: bool = False


@dataclass(frozen=True, slots=True)
class Visibility:
    """What reading a PDF for hidden text found: the text with hidden passages marked, and them."""

    #: Each page's text, extracted exactly as `read_pdf` extracts it, with each hidden passage
    #: wrapped in `MARK` ... `CLOSE`.
    pages: list[str]
    #: What is worth a flag: empty when the hidden text is marked but too slight to report, and never
    #: holding text whose only reason is a clipping path.
    hidden: list[HiddenText]
    #: Text marked only because a clipping path cuts it off: not flagged, but still searched for
    #: wording addressed to a screener (`cvscan.integrity`).
    clipped: list[HiddenText] = field(default_factory=list)
    #: Why some or all of the document was not checked, if it was not: those pages are read as they
    #: stand, and the candidate is told so rather than passed as clean.
    unchecked: str = ""
    #: Whether anything is marked in `pages`. False when only `unchecked` is worth saying.
    marked: bool = True


@dataclass(slots=True)
class _Glyph:
    """One non-space character of a page's text layer, and the verdict on it."""

    index: int  # pdfium character index
    character: str
    spaced: bool  # whitespace came before it
    why: Hidden | None = None
    certain: bool = False


def unmarkable(text: str) -> str:
    """`text` without the brackets `MARK` uses, so nothing in a CV can open or close a marked passage."""
    return text.replace(OPEN, "").replace(CLOSE, "") if OPEN in text or CLOSE in text else text


def visible_only(text: str) -> str:
    """`text` with the marked hidden passages taken out."""
    return MARKED.sub("", text)


def visibility(data: bytes, pages: list[str]) -> Visibility | None:
    """What a reader of this PDF cannot see; None when every page was checked and nothing worth
    marking is hidden.

    `pages` is each page's text as `read_pdf` extracted it. The common answer is None, and then that
    text is used exactly as it is.
    """
    with _PDFIUM:
        document = pdfium.PdfDocument(data)
        try:
            return _visibility(document, pages)
        finally:
            document.close()


def page_pictures(data: bytes) -> bytes:
    """The PDF as pictures of its pages and nothing else: what a scanned CV with hidden text is sent as.

    A scan goes to the model as the file itself, so its hidden text cannot be marked; a picture of
    each page is exactly what a reader sees, and carries no text layer at all.
    """
    with _PDFIUM:
        document = pdfium.PdfDocument(data)
        copy = pdfium.PdfDocument.new()
        try:
            _forms(document)
            pixels = 0
            for number in range(len(document)):
                page = document[number]
                width, height = page.get_size()
                scale = _scale(width, height, SCAN_DPI)
                pixels += math.ceil(width * scale) * math.ceil(height * scale)
                if pixels > MAX_SCAN_PIXELS:
                    page.close()
                    raise ValueError(f"more than {MAX_SCAN_PIXELS} pixels of pages to picture")
                try:
                    bitmap = page.render(scale=scale, draw_annots=True)
                    try:
                        picture = pdfium.PdfImage.new(copy)
                        picture.set_bitmap(bitmap)
                        picture.set_matrix(pdfium.PdfMatrix().scale(width, height))
                        blank = copy.new_page(width, height)
                        try:
                            blank.insert_obj(picture)
                            blank.gen_content()
                        finally:
                            blank.close()
                    finally:
                        bitmap.close()
                finally:
                    page.close()
            out = BytesIO()
            copy.save(out)
            return out.getvalue()
        finally:
            copy.close()
            document.close()


def _visibility(document: pdfium.PdfDocument, pages: list[str]) -> Visibility | None:
    if len(document) > MAX_PAGES:
        unchecked = f"{len(document)} pages, more than the {MAX_PAGES} checked"
        return Visibility(pages=list(pages), hidden=[], unchecked=unchecked, marked=False)
    _forms(document)
    surveys = [_safe_survey(document, number) for number in range(len(document))]
    unchecked = _unchecked([(number, why) for number, (_, why) in enumerate(surveys, start=1) if why])
    surveyed = [glyphs for glyphs, _ in surveys]
    seen = {word.casefold() for glyphs in surveyed for word in WORD.findall(_text(glyphs, lambda g: not g.why))}
    # A page that could not be surveyed at all is read as it stands, so its words count as shown.
    for number, (glyphs, why) in enumerate(surveys):
        if why and not glyphs and number < len(pages):
            seen.update(word.casefold() for word in WORD.findall(visible_only(pages[number])))
    runs = [run for number, glyphs in enumerate(surveyed, start=1) for run in _runs(glyphs, number)]
    # A fragment of a word the page shows -- the end of a line running past the margin -- is not new.
    shown = "\n".join(seen)

    def new(passages: list[list[_Glyph]]) -> set[str]:
        # Words are read off whole hidden passages, whatever mix of reasons hid their letters.
        texts = [_text(passage, lambda _: True) for passage in passages]
        return {word for one in texts for word in (w.casefold() for w in WORD.findall(one)) if word not in shown}

    passages = [passage for glyphs in surveyed for passage in _passages(glyphs)]
    if not new(passages):
        return Visibility(pages=list(pages), hidden=[], unchecked=unchecked, marked=False) if unchecked else None
    # Text cut off by a clipping path, and by nothing else, is marked but not counted towards a flag.
    loud = [passage for passage in passages if any(glyph.why is not Hidden.clipped for glyph in passage)]
    flagged = len(new(loud)) >= MIN_NEW_WORDS
    marked = list(pages)
    for number, glyphs in enumerate(surveyed):
        if number < len(marked) and any(glyph.why for glyph in glyphs):
            marked[number] = _marked(marked[number], glyphs) or _marked_by_pdfium(document, number, glyphs)
    return Visibility(
        pages=marked,
        hidden=[run for run in runs if run.why is not Hidden.clipped] if flagged else [],
        clipped=[run for run in runs if run.why is Hidden.clipped],
        unchecked=unchecked,
    )


def _unchecked(pages: list[tuple[int, str]]) -> str:
    """What to tell a reviewer about the pages that could not be checked, or nothing if none."""
    if not pages:
        return ""
    numbers = ", ".join(str(number) for number, _ in pages[:10]) + (" and more" if len(pages) > 10 else "")
    reasons = "; ".join(dict.fromkeys(why for _, why in pages))
    return f"{'page' if len(pages) == 1 else 'pages'} {numbers} ({reasons})"


def _forms(document: pdfium.PdfDocument) -> None:
    """Set up the document's form fields, so they are drawn as a viewer draws them."""
    try:
        document.init_forms()
    except Exception as exc:  # a document without forms, or with broken ones, renders without them
        logger.info("could not set up the PDF's forms for rendering: %s", exc)


def _scale(width: float, height: float, dpi: float) -> float:
    """Pixels per point for a page, at `dpi` or less: within `MAX_PIXELS` and `MAX_SIDE` once rounded up."""
    scale = dpi / 72
    for _ in range(8):
        columns, rows = math.ceil(width * scale), math.ceil(height * scale)
        if columns * rows <= MAX_PIXELS and max(columns, rows) <= MAX_SIDE:
            return scale
        scale *= min(math.sqrt(MAX_PIXELS / max(columns * rows, 1)), MAX_SIDE / max(columns, rows), 0.9)
    raise ValueError(f"a page of {width} by {height} points cannot be rendered within the pixel budget")


def _safe_survey(document: pdfium.PdfDocument, number: int) -> tuple[list[_Glyph], str]:
    """`_survey`, and why the page could not be (wholly) checked, if it could not. A page pdfium
    cannot render is read as it always was, labelled unchecked, and the other pages are still checked."""
    try:
        return _survey(document, number)
    except Exception as exc:  # pdfium, and a hostile file, can fail in more ways than are worth naming
        logger.warning("could not render page %d to check it for hidden text: %s", number + 1, exc)
        return [], "could not be rendered"


class _Render:
    """One page's two renders: without anti-aliasing, and -- only if something looks hidden -- with it."""

    def __init__(self, page: Any, scale: float) -> None:
        self.page, self.scale = page, scale
        self.sharp = self._render(smooth=False)
        self.smooth: np.ndarray | None = None
        self.examined = 0
        # Regions already examined, so a glyph box repeated many times costs the budget once.
        self.seen: dict[tuple[tuple[int, int, int, int], bool, int], np.ndarray | None] = {}

    def _render(self, *, smooth: bool) -> np.ndarray:
        off = not smooth
        bitmap = self.page.render(
            scale=self.scale,
            draw_annots=True,
            no_smoothtext=off,
            no_smoothpath=off,
            no_smoothimage=off,
            force_bitmap_format=pdfium_c.FPDFBitmap_BGR,
            rev_byteorder=True,
        )
        try:
            return bitmap.to_numpy()[:, :, :3].copy()
        finally:
            bitmap.close()

    def flat(self, box: tuple[int, int, int, int], *, smooth: bool, tolerance: int = SAME_COLOUR) -> np.ndarray | None:
        """The region's median colour if it is one flat colour, else None. `Unchecked` past the budget."""
        key = (box, smooth, tolerance)
        if key in self.seen:
            return self.seen[key]
        if smooth and self.smooth is None:
            self.smooth = self._render(smooth=True)
        pixels = self.smooth if smooth and self.smooth is not None else self.sharp
        left, top, right, bottom = box
        self.examined += (right - left) * (bottom - top)
        if self.examined > MAX_EXAMINED:
            raise Unchecked(f"more than {MAX_EXAMINED:,} pixels to examine")
        region = pixels[top:bottom, left:right].reshape(-1, 3)
        flat = None
        if region.size and int((region.max(axis=0).astype(int) - region.min(axis=0)).max()) <= tolerance:
            flat = np.median(region, axis=0)
        self.seen[key] = flat
        return flat


def _survey(document: pdfium.PdfDocument, number: int) -> tuple[list[_Glyph], str]:
    """Every character on one page, each judged visible or hidden from the rendered page -- and, if
    the work allowed ran out, why: the characters judged by then keep their verdicts, and the rest
    count as visible, so a page padded to exhaust the budget cannot undo what was already found."""
    page = document[number]
    text = page.get_textpage()
    try:
        width, height = page.get_size()
        render = _Render(page, _scale(width, height, DPI))
        glyphs = list(_glyphs(text))
        for glyph in glyphs:
            try:
                glyph.why, glyph.certain = _judge(page, text, glyph.index, render)
            except Unchecked as exc:
                return glyphs, f"partly checked: {exc}"
        return glyphs, ""
    finally:
        text.close()
        page.close()


def _glyphs(text: Any) -> Iterator[_Glyph]:
    """The page's non-space characters, in pdfium's reading order."""
    spaced = False
    for index in range(text.count_chars()):
        character = unmarkable(chr(pdfium_c.FPDFText_GetUnicode(text, index)))
        if not character or character.isspace() or pdfium_c.FPDFText_IsGenerated(text, index):
            spaced = True
            continue
        yield _Glyph(index, character, spaced)
        spaced = False


def _judge(page: Any, text: Any, index: int, render: _Render) -> tuple[Hidden | None, bool]:
    """Whether a reader can see this character, and if not, why and how certainly."""
    rows, columns = render.sharp.shape[:2]
    obj = pdfium_c.FPDFText_GetTextObject(text, index)
    mode = pdfium_c.FPDFTextObj_GetTextRenderMode(obj) if obj else -1
    ink = _ink_box(text, index)
    if ink is None:
        return None, False
    stroke = _stroke_pixels(obj, text, index, render.scale) if mode in (1, 2, 5, 6) else 0
    if _device_box(page, ink, columns, rows, stroke) is None:  # its outline included
        return Hidden.off_page, True
    box = _device_box(page, ink, columns, rows, MARGIN + stroke)
    assert box is not None
    across, upright = _sizes(text, index)
    if min(across, upright) < MIN_TEXT_SIZE:
        # Squeezed or flattened by a matrix, or set in a tiny font -- and drawing ink to match: thin
        # in one direction when squeezed, small in both when tiny. A Type 3 font's own matrix can
        # undo either, and then the glyph is judged by its pixels like any other.
        thin, large = _ink_sizes(text, index, ink, across_squeezed=across < upright)
        squeezed = max(across, upright) >= MIN_TEXT_SIZE and thin < MIN_TEXT_SIZE
        if squeezed or large < MIN_TEXT_SIZE:
            return Hidden.tiny, render.flat(box, smooth=False) is not None
    elif render.scale < DPI / 72 and min(across, upright) * render.scale < MIN_PIXELS:
        return None, False  # a page rendered below `DPI` too coarsely for this text
    sharp = render.flat(box, smooth=False)
    if sharp is None:
        return None, False
    # The colours the glyph paints with: its fill, its outline, or both.
    paints = [_colour(text, index, stroked=stroked) for stroked in _painted(mode)]
    # Text whose own colour would stand out must leave no trace at all in the smoothed render: a
    # stroke too thin for the sharp grid still shades the pixels it crosses, if only a little.
    standing_out = any(colour is None or _distance(colour, sharp) > SAME_COLOUR for colour in paints)
    background = render.flat(box, smooth=True, tolerance=TRACE if standing_out else SAME_COLOUR)
    if background is None:
        return None, False
    if mode in (3, 7):  # placed, never painted (7 only adds the glyphs to a clip)
        return Hidden.unpainted, False
    if paints and all(colour is not None and _distance(colour, background) <= SAME_COLOUR for colour in paints):
        return Hidden.colour, True
    if obj and _clipped_away(obj, ink):
        return Hidden.clipped, False
    return Hidden.unseen, False


def _clipped_away(obj: Any, ink: tuple[float, float, float, float]) -> bool:
    """Whether the text object's clipping path provably leaves this glyph out: the glyph lies wholly
    outside the bounds of one of the paths it is clipped to. A clip that merely could hide it -- the
    whole page, a text clip, a path pdfium does not report -- does not count."""
    clip = pdfium_c.FPDFPageObj_GetClipPath(obj)
    if not clip:
        return False
    left, right, bottom, top = ink
    for path in range(pdfium_c.FPDFClipPath_CountPaths(clip)):
        xs, ys = [], []
        for number in range(pdfium_c.FPDFClipPath_CountPathSegments(clip, path)):
            segment = pdfium_c.FPDFClipPath_GetPathSegment(clip, path, number)
            x, y = ctypes.c_float(), ctypes.c_float()
            if segment and pdfium_c.FPDFPathSegment_GetPoint(segment, x, y):
                xs.append(x.value)
                ys.append(y.value)
        # The bounds of a path's points, control points included, hold all of it.
        if xs and (right < min(xs) or left > max(xs) or top < min(ys) or bottom > max(ys)):
            return True
    return False


def _distance(colour: Any, other: Any) -> int:
    return max(abs(int(one) - int(two)) for one, two in zip(colour, other, strict=True))


def _ink_box(text: Any, index: int) -> tuple[float, float, float, float] | None:
    """A character's glyph box on the page: left, right, bottom, top, in points."""
    left, right, bottom, top = (ctypes.c_double() for _ in range(4))
    if not pdfium_c.FPDFText_GetCharBox(text, index, left, right, bottom, top):
        return None
    return left.value, right.value, bottom.value, top.value


def _device_box(
    page: Any, ink: tuple[float, float, float, float], columns: int, rows: int, margin: int
) -> tuple[int, int, int, int] | None:
    """A glyph box in the rendered bitmap's pixels, widened by `margin` and clipped to the bitmap;
    None if none of it is on the page as rendered."""
    left, right, bottom, top = ink
    xs, ys = [], []
    for x, y in ((left, bottom), (right, top)):
        device_x, device_y = ctypes.c_int(), ctypes.c_int()
        pdfium_c.FPDF_PageToDevice(page, 0, 0, columns, rows, 0, x, y, device_x, device_y)
        xs.append(device_x.value)
        ys.append(device_y.value)
    x0, x1, y0, y1 = min(xs) - margin, max(xs) + margin, min(ys) - margin, max(ys) + margin
    if x1 < 0 or y1 < 0 or x0 >= columns or y0 >= rows:
        return None
    return max(x0, 0), max(y0, 0), min(x1 + 1, columns), min(y1 + 1, rows)


def _ink_sizes(
    text: Any, index: int, ink: tuple[float, float, float, float], *, across_squeezed: bool
) -> tuple[float, float]:
    """A glyph's ink in points: in the direction its size is squeezed, and the larger of its sides.

    The box is upright on the page, so its sides map onto the text's own directions only when the
    text runs along an axis; for text at another angle the squeezed side is taken to be the smaller.
    """
    width, height = ink[1] - ink[0], ink[3] - ink[2]
    matrix = _matrix(text, index)
    if matrix is not None and abs(matrix.b) < 1e-6 and abs(matrix.c) < 1e-6:
        along, upright = width, height
    elif matrix is not None and abs(matrix.a) < 1e-6 and abs(matrix.d) < 1e-6:
        along, upright = height, width
    else:
        return min(width, height), max(width, height)
    return (along if across_squeezed else upright), max(width, height)


def _matrix(text: Any, index: int) -> Any:
    matrix = pdfium_c.FS_MATRIX()
    return matrix if pdfium_c.FPDFText_GetMatrix(text, index, matrix) else None


def _sizes(text: Any, index: int) -> tuple[float, float]:
    """A character's size on the page, in points: its width scale and its height.

    The font size times what the text and page matrices do to it -- so a matrix that flattens the
    letters to a line, or squeezes them to a sliver, makes them small however large the font.
    """
    matrix = _matrix(text, index)
    if matrix is None:
        return math.inf, math.inf
    font = pdfium_c.FPDFText_GetFontSize(text, index)
    across = math.hypot(matrix.a, matrix.b)
    upright = abs(matrix.a * matrix.d - matrix.b * matrix.c) / across if across else 0.0
    return font * across, font * upright


def _stroke_pixels(obj: Any, text: Any, index: int, scale: float) -> int:
    """How far, in pixels, a stroked glyph's outline can reach past its box."""
    width = ctypes.c_float()
    matrix = _matrix(text, index)
    if not obj or not pdfium_c.FPDFPageObj_GetStrokeWidth(obj, width) or matrix is None:
        return 0
    return math.ceil(width.value * max(math.hypot(matrix.a, matrix.b), math.hypot(matrix.c, matrix.d)) * scale)


def _painted(mode: int) -> tuple[bool, ...]:
    """For a text render mode, whether each colour it paints with is the stroke (True) or fill."""
    return {0: (False,), 1: (True,), 2: (False, True), 4: (False,), 5: (True,), 6: (False, True)}.get(mode, ())


def _colour(text: Any, index: int, *, stroked: bool) -> tuple[int, int, int] | None:
    red, green, blue, alpha = (ctypes.c_uint() for _ in range(4))
    read = pdfium_c.FPDFText_GetStrokeColor if stroked else pdfium_c.FPDFText_GetFillColor
    if not read(text, index, red, green, blue, alpha):
        return None
    return red.value, green.value, blue.value


def _text(glyphs: list[_Glyph], keep: Callable[[_Glyph], bool]) -> str:
    """The kept glyphs as text, a space wherever the page had whitespace or a dropped glyph."""
    out: list[str] = []
    gap = False
    for glyph in glyphs:
        if not keep(glyph):
            gap = True
            continue
        out.append((" " if (gap or glyph.spaced) and out else "") + glyph.character)
        gap = False
    return "".join(out)


def _passages(glyphs: list[_Glyph], *, wordless: bool = True) -> Iterator[list[_Glyph]]:
    """Runs of consecutive hidden glyphs, in pdfium's reading order -- without those holding no letter
    or digit, a stray bullet or rule, unless `wordless`."""
    run: list[_Glyph] = []
    for glyph in glyphs:
        if glyph.why:
            run.append(glyph)
            continue
        if run and (wordless or any(one.character.isalnum() for one in run)):
            yield run
        run = []
    if run and (wordless or any(one.character.isalnum() for one in run)):
        yield run


def _runs(glyphs: list[_Glyph], number: int) -> Iterator[HiddenText]:
    """The page's hidden glyphs, joined into passages hidden for the same reason."""
    for passage in _passages(glyphs):
        start = 0
        for end in range(1, len(passage) + 1):
            if end == len(passage) or passage[end].why is not passage[start].why:
                part = passage[start:end]
                yield HiddenText(
                    page=number,
                    why=part[0].why or Hidden.unseen,
                    text=_text(part, lambda _: True),
                    certain=all(one.certain for one in part),
                )
                start = end


def _marked(extracted: str, glyphs: list[_Glyph]) -> str | None:
    """`extracted` -- the page as pypdf read it -- with the hidden passages marked; None if any cannot
    be placed in it with confidence.

    pypdf and pdfium read the same characters in nearly the same order, but break lines and space
    words their own ways. So the two are aligned on their non-space characters, and each hidden
    passage is marked from where its first character landed to where its last one did -- provided
    every one of its characters landed, in order, and nowhere else on the page reads the same.
    """
    ours = "".join(glyph.character for glyph in glyphs)
    at = {id(glyph): position for position, glyph in enumerate(glyphs)}
    where = [index for index, character in enumerate(extracted) if not character.isspace()]
    theirs = "".join(extracted[index] for index in where)
    if any(character in LIGATURES for character in theirs) or _pairs(ours, theirs) > MAX_ALIGNMENT:
        return None  # pdfium spells ligatures out and pypdf may not; or too costly to align
    landed: dict[int, int] = {}
    for block in SequenceMatcher(None, ours, theirs, autojunk=False).get_matching_blocks():
        landed.update((block.a + k, block.b + k) for k in range(block.size))
    passages = list(_passages(glyphs, wordless=False))
    if len(passages) > MAX_PASSAGES:
        return None
    spans: list[tuple[int, int]] = []
    for passage in passages:
        start, end = at[id(passage[0])], at[id(passage[-1])] + 1
        first = landed.get(start)
        if first is None or any(landed.get(start + k) != first + k for k in range(end - start)):
            return None
        # Another copy of the passage, or of any word in it, could be where it really landed.
        for part in [ours[start:end], *WORD.findall(_text(passage, lambda _: True))]:
            if _occurrences(theirs, part) > 1 or _occurrences(ours, part) > 1:
                return None
        span = (where[first], where[first + end - start - 1] + 1)
        if spans and span[0] < spans[-1][1]:
            return None
        spans.append(span)
    pieces, at_text = [], 0
    for start, end in spans:
        pieces += [extracted[at_text:start], MARK, extracted[start:end], CLOSE]
        at_text = end
    return "".join([*pieces, extracted[at_text:]])


#: Hidden passages placed by alignment on one page; past it, the page's text is taken from pdfium.
MAX_PASSAGES = 200
#: The Latin ligatures Unicode encodes as single characters (ﬀ ﬁ ﬂ ﬃ ﬄ ﬅ ﬆ).
LIGATURES = frozenset(chr(code) for code in range(0xFB00, 0xFB07))


def _pairs(one: str, other: str) -> int:
    """How many pairs of equal characters the two strings have: the work aligning them can take."""
    counts = Counter(other)
    return sum(counts[character] * times for character, times in Counter(one).items())


def _occurrences(text: str, part: str) -> int:
    """How many times `part` occurs in `text`, overlapping occurrences included."""
    found, at = 0, text.find(part)
    while at >= 0 and found < 2:
        found += 1
        at = text.find(part, at + 1)
    return found


def _marked_by_pdfium(document: pdfium.PdfDocument, number: int, glyphs: list[_Glyph]) -> str:
    """The page's text as pdfium reads it, with the hidden passages marked: used when they could not
    be placed in pypdf's reading of it, so that no hidden passage ever reaches the model unmarked."""
    page = document[number]
    text = page.get_textpage()
    try:
        pieces, at = [], 0
        for passage in _passages(glyphs):
            first, last = passage[0].index, passage[-1].index
            pieces.append(unmarkable(text.get_text_range(at, first - at)))
            pieces.append(MARK + unmarkable(text.get_text_range(first, last - first + 1)) + CLOSE)
            at = last + 1
        pieces.append(unmarkable(text.get_text_range(at, max(text.count_chars() - at, 0))))
    finally:
        text.close()
        page.close()
    return "".join(pieces).replace("\r\n", "\n")
