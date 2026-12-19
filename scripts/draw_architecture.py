"""Draw docs/images/architecture-{light,dark}.svg, the diagram at the top of README's "How it works".

Run from the repository root after changing it: `python scripts/draw_architecture.py docs/images`.
"""

import sys
from pathlib import Path
from xml.sax.saxutils import escape

W, H = 1100, 640
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"

THEMES = {
    "light": dict(
        text="#1f2328",
        muted="#59636e",
        line="#8c959f",
        box="#f6f8fa",
        boxline="#d1d9e0",
        card="#ffffff",
        ext="#ffffff",
        extline="#d1d9e0",
        shadow="#1f2328",
        shadow_op=0.10,
        accents=["#0969da", "#8250df", "#1a7f37", "#9a6700", "#cf222e"],
        tints=["#ddf4ff", "#fbefff", "#dafbe1", "#fff8c5", "#ffebe9"],
    ),
    "dark": dict(
        text="#e6edf3",
        muted="#9198a1",
        line="#656c76",
        box="#151b23",
        boxline="#3d444d",
        card="#0d1117",
        ext="#0d1117",
        extline="#3d444d",
        shadow="#000000",
        shadow_op=0.45,
        accents=["#4493f8", "#ab7df8", "#3fb950", "#d29922", "#f85149"],
        tints=["#0c2d6b", "#271052", "#033a16", "#4b3000", "#5d0f12"],
    ),
}


def text(x, y, s, size=15, weight=400, fill="text", anchor="start", family=FONT, t=None):
    return (
        f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" font-weight="{weight}" '
        f'fill="{t.get(fill, fill)}" text-anchor="{anchor}">{escape(s)}</text>'
    )


def rect(x, y, w, h, fill, stroke=None, r=12, dash=None, sw=1.2, shadow=False):
    s = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}"'
    if stroke:
        s += f' stroke="{stroke}" stroke-width="{sw}"'
    if dash:
        s += f' stroke-dasharray="{dash}"'
    if shadow:
        s += ' filter="url(#sh)"'
    return s + "/>"


def arrow(x1, y1, x2, y2, color, dash=None, width=2.0, marker="ah"):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (
        f'<path d="M{x1},{y1} L{x2},{y2}" stroke="{color}" stroke-width="{width}" fill="none"{d} '
        f'marker-end="url(#{marker})"/>'
    )


def path(d, color, dash=None, width=1.8, marker="ahm"):
    da = f' stroke-dasharray="{dash}"' if dash else ""
    return f'<path d="{d}" stroke="{color}" stroke-width="{width}" fill="none"{da} marker-end="url(#{marker})"/>'


def pill(x, y, w, label, t, color, tint, size=13.5, h=28):
    return rect(x, y, w, h, tint, color, r=h / 2, sw=1) + text(
        x + w / 2, y + h / 2 + size * 0.36, label, size, 600, color, "middle", t=t
    )


def stage(x, y, w, h, n, title, lines, t, i):
    a, tint = t["accents"][i], t["tints"][i]
    out = [
        rect(x, y, w, h, t["card"], t["boxline"], r=14, shadow=True),
        f'<rect x="{x}" y="{y}" width="{w}" height="6" rx="3" fill="{a}"/>',
        f'<circle cx="{x + 22}" cy="{y + 34}" r="6" fill="{a}" stroke="{tint}" stroke-width="3"/>',
        text(x + 36, y + 40, title, 17, 700, t=t),
    ]
    for k, line in enumerate(lines):
        out.append(text(x + 16, y + 72 + k * 20, line, 13.5, 400, "muted", t=t))
    return out


def draw(name):
    t = THEMES[name]
    o = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
        f'role="img" aria-labelledby="title desc">',
        '<title id="title">How cvscan works</title>',
        '<desc id="desc">CV PDFs are read and checked for hidden text, a language model of your choice '
        "fills a strict schema, plain Python scores the result, SQLite stores it, and the web app, REST "
        "API and command line read it. Research and the virtual interview run only on request.</desc>",
        "<defs>",
        f'<filter id="sh" x="-10%" y="-10%" width="120%" height="140%"><feDropShadow dx="0" dy="2" '
        f'stdDeviation="3" flood-color="{t["shadow"]}" flood-opacity="{t["shadow_op"]}"/></filter>',
        f'<marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
        f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{t["text"]}"/></marker>',
        f'<marker id="ahm" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
        f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{t["line"]}"/></marker>',
        "</defs>",
    ]

    # The machine boundary.
    mx, my, mw, mh = 196, 16, 888, 408
    o.append(rect(mx, my, mw, mh, t["box"], t["boxline"], r=18, sw=1.4))
    o.append(text(mx + 22, my + 32, "Your machine", 16, 700, t=t))
    note = "· docker compose up · the CVs and your data are stored here"
    o.append(text(mx + 132, my + 32, note, 14, 400, "muted", t=t))

    # Inputs.
    o.append(rect(16, 80, 156, 92, t["card"], t["boxline"], r=14, shadow=True))
    o += [
        f'<g transform="translate(32,98)">'
        f'<path d="M0,0 h18 l8,8 v26 h-26 z" fill="{t["tints"][0]}" stroke="{t["accents"][0]}" stroke-width="1.3"/>'
        f'<path d="M18,0 v8 h8" fill="none" stroke="{t["accents"][0]}" stroke-width="1.3"/></g>',
        text(68, 114, "CV PDFs", 16, 700, t=t),
        text(68, 134, "a folder or", 13, 400, "muted", t=t),
        text(68, 151, "an upload", 13, 400, "muted", t=t),
    ]
    o.append(rect(16, 236, 156, 92, t["card"], t["boxline"], r=14, shadow=True))
    o += [
        text(32, 262, "Your rules", 16, 700, t=t),
        text(32, 284, "positions file", 13, 400, "muted", t=t),
        text(32, 302, "university ranking", 13, 400, "muted", t=t),
        text(32, 320, "(Leiden bundled)", 13, 400, "muted", t=t),
    ]

    # The pipeline.
    sy, sh, sw_, gap, x0 = 70, 160, 150, 20, 216
    stages = [
        ("Read", ["text layer of each", "page; hidden text", "and AI-addressed", "phrases flagged"]),
        ("Extract", ["a model fills a", "strict schema:", "degrees, roles,", "dates, skills"]),
        ("Score", ["plain Python,", "no model; every", "point itemised", "and explained"]),
        ("Store", ["SQLite + FTS5;", "the extraction is", "the source of truth", ""]),
    ]
    xs = []
    for i, (title, lines) in enumerate(stages):
        x = x0 + i * (sw_ + gap)
        xs.append(x)
        o += stage(x, sy, sw_, sh, i + 1, title, [ln for ln in lines if ln], t, i)
    for i in range(3):
        o.append(arrow(xs[i] + sw_ + 2, sy + sh / 2, xs[i + 1] - 3, sy + sh / 2, t["text"]))
    o.append(arrow(174, 126, x0 - 3, 126, t["text"]))
    o.append(path(f"M174,282 H{xs[2] + sw_ / 2} V{sy + sh + 3}", t["line"], marker="ahm"))

    # Ways in.
    ux = x0 + 4 * (sw_ + gap)
    uw = mx + mw - 20 - ux
    o.append(rect(ux, sy, uw, sh, t["card"], t["boxline"], r=14, shadow=True))
    o.append(f'<rect x="{ux}" y="{sy}" width="{uw}" height="6" rx="3" fill="{t["accents"][4]}"/>')
    o.append(text(ux + 16, sy + 40, "Use it", 17, 700, t=t))
    for k, lab in enumerate(["Web app", "REST API", "Command line"]):
        o.append(pill(ux + 16, sy + 56 + k * 33, uw - 32, lab, t, t["accents"][4], t["tints"][4]))
    o.append(arrow(xs[3] + sw_ + 2, sy + sh / 2, ux - 3, sy + sh / 2, t["text"]))

    # On request.
    iy, ih = 290, 112
    ix = xs[2]
    iw = mx + mw - 20 - ix
    o.append(rect(ix, iy, iw, ih, t["card"], t["boxline"], r=14, dash="6 5", sw=1.4))
    o.append(text(ix + 16, iy + 30, "On request", 16, 700, t=t))
    o.append(text(ix + 112, iy + 30, "· nothing runs until you ask", 13.5, 400, "muted", t=t))
    labels = ["Research", "Virtual interview", "Chat"]
    pw = (iw - 32 - 2 * 12) / 3
    for k, lab in enumerate(labels):
        o.append(pill(ix + 16 + k * (pw + 12), iy + 56, pw, lab, t, t["accents"][1], t["tints"][1], h=34))
    o.append(path(f"M{xs[3] + sw_ / 2},{sy + sh + 2} V{iy - 3}", t["line"], marker="ahm"))

    # Outside the machine.
    ey, eh = 470, 150
    # The model.
    lx, lw = 196, 580
    o.append(rect(lx, ey, lw, eh, t["ext"], t["extline"], r=18, sw=1.4, shadow=True))
    o.append(text(lx + 22, ey + 34, "A language model you choose", 16, 700, t=t))
    o.append(text(lx + 22, ey + 56, "sees CV text when extracting and when you ask", 13.5, 400, "muted", t=t))
    models = [
        ("Ollama · vLLM", "on your machine"),
        ("OpenAI-compatible", "any endpoint"),
        ("Anthropic", "or via Foundry"),
        ("Azure OpenAI", "Responses API"),
    ]
    cw = (lw - 44 - 3 * 10) / 4
    for k, (a, b) in enumerate(models):
        cx = lx + 22 + k * (cw + 10)
        local = k == 0
        o.append(
            rect(
                cx,
                ey + 76,
                cw,
                54,
                t["tints"][2] if local else t["box"],
                t["accents"][2] if local else t["boxline"],
                r=10,
                sw=1.1,
            )
        )
        o.append(text(cx + cw / 2, ey + 99, a, 13, 700, t["accents"][2] if local else "text", "middle", t=t))
        o.append(text(cx + cw / 2, ey + 118, b, 12, 400, "muted", "middle", t=t))
    # Public record.
    px, pw2 = 796, 288
    o.append(rect(px, ey, pw2, eh, t["ext"], t["extline"], r=18, sw=1.4, shadow=True))
    o.append(text(px + 22, ey + 34, "The public record", 16, 700, t=t))
    o.append(text(px + 22, ey + 56, "only for research you start", 13.5, 400, "muted", t=t))
    srcs = ["Web search", "GitHub", "OpenAlex"]
    sw2 = (pw2 - 32 - 2 * 10) / 3
    for k, s in enumerate(srcs):
        cx = px + 16 + k * (sw2 + 10)
        o.append(rect(cx, ey + 76, sw2, 54, t["box"], t["boxline"], r=10, sw=1.1))
        o.append(text(cx + sw2 / 2, ey + 108, s, 13, 700, "text", "middle", t=t))

    # Lines out of the machine.
    ex = xs[1] + sw_ / 2
    o.append(path(f"M{xs[1] + sw_ / 2},{sy + sh + 2} V{ey - 4}", t["line"], dash="5 5", marker="ahm"))
    o.append(path(f"M{ix + 70},{iy + ih + 2} V{ey - 4}", t["line"], dash="5 5", marker="ahm"))
    o.append(path(f"M{px + pw2 / 2},{iy + ih + 2} V{ey - 4}", t["line"], dash="5 5", marker="ahm"))
    del ex
    o.append("</svg>")
    return "\n".join(o) + "\n"


if __name__ == "__main__":
    out = Path(sys.argv[1])
    for name in THEMES:
        (out / f"architecture-{name}.svg").write_text(draw(name))
