"""
QC Traveller generator.

Reads a single Tekla "Traveller Report" .xsr (plain-text) export and produces a
formatted QC Traveller PDF: one row per individual piece (Qty expanded), grouped
by Finish Code, with a ruled sign-off grid (Dim / Pass / Weld / Paint / Load /
Load) and a Loaded-by / Signature / Date block for traceability.

Expected report columns:
    Ass Mk | Qty | Length | Profile | Name | Lot | Finish | Wt

Usage:
    python qc_traveller.py <report.xsr> <output.pdf>
"""

import io
import os
import re
import sys

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, PageTemplate, Frame, Table,
                                TableStyle, PageBreak, Flowable,
                                NextPageTemplate)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LOGO_PATH = os.path.join(SCRIPT_DIR, "duggan_logo.png")

# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

# Data row: Mark | Qty | Length | Profile | Name(may contain spaces) | Lot | Finish | Wt
# Deliberately tolerant: marks may carry a revision suffix (BB18843A), lengths
# may be decimal, and Finish may be BLANK (some items have no paint/finish
# spec, e.g. a bare packer). The finish token, when present, starts with a
# letter (F107, F28, ...) which distinguishes it from the numeric weight, so an
# absent finish is unambiguous.
ROW_RE = re.compile(
    r"^\s+([A-Za-z]+\d+[A-Za-z]*)\s+(\d+)\s+([\d.]+)\s+(\S+)\s+(.+?)\s+(\d+)\s+(?:([A-Za-z]\S*)\s+)?([\d.]+)\s*$"
)

# The report's own tally, used to verify nothing was silently dropped:
#   " Totals for report    (104 Assemblies)  ..."
TOTALS_RE = re.compile(r"Totals for report\s+\((\d+)\s+Assemblies\)")


def parse_report(path):
    """Parse the traveller .xsr -> (meta, rows).

    meta["reported_total"] carries the assembly count printed by Tekla at the
    bottom of the report (None if absent) so callers can verify the parse.
    """
    meta = {"contract": "", "load": "", "date": "", "reported_total": None}
    rows = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            # header fields
            m = re.search(r"TRAVELLER REPORT - Load\s+(\S+)", line)
            if m and not meta["load"]:
                meta["load"] = m.group(1)
            m = re.search(r"Contract No:\s*(\S+)", line)
            if m and not meta["contract"]:
                meta["contract"] = m.group(1)
            m = re.search(r"Date:\s*([\d.]+)", line)
            if m and not meta["date"]:
                meta["date"] = m.group(1)
            m = TOTALS_RE.search(line)
            if m:
                meta["reported_total"] = int(m.group(1))
            # data rows
            m = ROW_RE.match(line)
            if not m:
                continue
            rows.append({
                "mark": m.group(1),
                "qty": int(m.group(2)),
                "length": int(round(float(m.group(3)))),
                "profile": m.group(4),
                "name": m.group(5).strip(),
                "finish": (m.group(7) or "").strip(),
                "wt": float(m.group(8)),
            })
    return meta, rows


# ---------------------------------------------------------------------------
# Profile -> Item conversion
# ---------------------------------------------------------------------------

def convert_profile(profile):
    p = profile.strip()

    m = re.fullmatch(r"D(\d+)", p)                                 # D16 -> 16-DIA
    if m:
        return f"{m.group(1)}-DIA"

    if p.startswith("NUT"):
        return p

    m = re.fullmatch(r"(?:FLT|PLT)(\d+(?:\.\d+)?)\*[\d.]+", p)     # plate -> <t>PLT
    if m:
        return f"{_num(m.group(1))}PLT"

    m = re.fullmatch(r"CLL[\d.]+\*[\d.]+\*(\d+(?:\.\d+)?)", p)     # liner -> <t>PLT
    if m:
        return f"{_num(m.group(1))}PLT"

    m = re.fullmatch(r"PFC-([\d.]+)\*([\d.]+)\*([\d.]+)", p)       # PFC
    if m:
        return f"PFC{_num(m.group(1))}X{_num(m.group(2))}X{_num(m.group(3))}"

    m = re.fullmatch(r"(SHS|RHS)([\d.]+)\*([\d.]+)\*([\d.]+)", p)  # SHS/RHS
    if m:  # wall thickness keeps its decimal (e.g. 10.0), so use raw tokens
        return f"{m.group(1)}{m.group(2)}X{m.group(3)}X{m.group(4)}"

    m = re.fullmatch(r"CHS([\d.]+)\*([\d.]+)", p)                  # CHS -> ...CHS
    if m:
        return f"{m.group(1)}X{m.group(2)}CHS"

    m = re.fullmatch(r"RSA([\d.]+)\*([\d.]+)\*([\d.]+)", p)        # RSA -> ...RSA
    if m:
        return f"{_num(m.group(1))}X{_num(m.group(2))}X{_fmt1(m.group(3))}RSA"

    m = re.fullmatch(r"(UC|UB)([\d.]+)\*([\d.]+)\*([\d.]+)", p)    # UC/UB
    if m:
        return f"{_num(m.group(2))}X{_num(m.group(3))}X{_num(m.group(4))}{m.group(1)}"

    return p                                                       # fallback


def _num(s):
    return s[:-2] if s.endswith(".0") else s


def _fmt1(s):
    return f"{float(s):.1f}"


# ---------------------------------------------------------------------------
# Build the piece list
# ---------------------------------------------------------------------------

def build_pieces(rows):
    """Expand each assembly row into one piece per Qty; drop loose nuts."""
    pieces = []
    for r in rows:
        name = r["name"]
        profile = r["profile"]
        if name.upper().endswith("NUT") or profile.startswith("NUT"):
            continue  # loose nuts handled by the footer BOLTS checkbox
        item = convert_profile(profile)
        per_piece_wt = r["wt"] / r["qty"] if r["qty"] else r["wt"]
        for _ in range(r["qty"]):
            pieces.append({
                "mark": r["mark"],
                "desc": name,
                "item": item,
                "length": r["length"],
                "finish": r["finish"],
                "wt": per_piece_wt,
            })
    return pieces


def group_by_finish(pieces):
    groups = {}
    for p in pieces:
        groups.setdefault(p["finish"], []).append(p)
    return [(f, groups[f]) for f in sorted(groups)]  # lexicographic, as sample PDF


# ---------------------------------------------------------------------------
# PDF rendering
#
# Geometry is taken from the approved template "QC Traveller - (blank).pdf"
# (A4 portrait). Vertical positions in the comments are points from page top.
# ---------------------------------------------------------------------------

PAGE = A4
LEFT = RIGHT = 36
W = PAGE[0] - LEFT - RIGHT

BOT = 54                              # table/sign-off never go below this
FIRST_H = PAGE[1] - 272 - BOT         # page 1: table starts under the title block
REST_H = PAGE[1] - 36 - BOT           # later pages: table starts at the top margin

HEADERS = ["Mark", "Description", "Item", "Length", "Dim",
           "Pass", "Weld", "Paint", "Load", "Load"]

# Column proportions from the template, scaled to the full table width.
_COL_REL = [44.07, 97.31, 117.51, 49.57, 31.21, 36.72, 36.72, 36.72, 36.72, 36.72]
COL_W = [c * W / sum(_COL_REL) for c in _COL_REL]

HEADER_H = 16.4
FINISH_H = 17
ROW_H = 17        # template has 20; reduced to keep travellers shorter

GREY = colors.HexColor(0xE0E0E0)      # header / finish code / totals bands
THIN = 0.75
THICK = 1.75


def _register_fonts():
    """Arial as in the template; Helvetica (same metrics) if it isn't there."""
    fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    try:
        pdfmetrics.registerFont(TTFont("Arial", os.path.join(fonts, "arial.ttf")))
        pdfmetrics.registerFont(TTFont("Arial-Bold", os.path.join(fonts, "arialbd.ttf")))
        return "Arial", "Arial-Bold"
    except Exception:
        return "Helvetica", "Helvetica-Bold"


FONT, BOLD = _register_fonts()


def _draw_title_block(c, meta):
    """Page 1 only: logo, sticker outline, title and contract/load/date box."""
    top = PAGE[1]
    right = PAGE[0] - RIGHT
    c.saveState()
    if os.path.exists(LOGO_PATH):
        c.drawImage(LOGO_PATH, LEFT, top - 132, 203.47, 56, mask="auto")

    # sticker position
    c.setStrokeGray(0.5)
    c.setLineWidth(0.9)
    c.setDash(4, 3)
    c.circle(right - 66, top - 104, 66)
    c.setDash()
    c.setFillGray(0.45)
    c.setFont(FONT, 8)
    c.drawCentredString(right - 66, top - 107, "STICKER")

    # title
    c.setStrokeGray(0)
    c.setFillGray(0)
    c.setLineWidth(THIN)
    c.rect(LEFT, top - 202, W, 30)
    c.setFont(BOLD, 15)
    c.drawCentredString(PAGE[0] / 2, top - 192, "QC TRAVELLER")

    # contract / load / date
    split = LEFT + W * 0.79
    y = top - 202
    for label, value in (("Contract:", meta["contract"]),
                         ("Load No.:", meta["load"]),
                         ("Date:", meta["date"])):
        y -= 20
        c.setLineWidth(THIN)
        c.rect(LEFT, y, W, 20)
        c.setLineWidth(THICK)
        c.line(split, y, split, y + 20)
        c.setFont(BOLD, 10)
        c.drawRightString(split - 7, y + 6, label)
        c.setFont(FONT, 10)
        c.drawString(split + 7, y + 6, value)
    c.restoreState()


def build_table_data(groups):
    data = [HEADERS]
    heights = [HEADER_H]
    styles = []      # extra TableStyle commands keyed by absolute row index
    total_count = 0
    total_wt = 0.0
    for finish, items in groups:
        # finish sub-header row (items with no finish code group under "—")
        r = len(data)
        data.append([f"Finish Code:  {finish or '—'}"] + [""] * 9)
        heights.append(FINISH_H)
        styles += [
            ("SPAN", (0, r), (9, r)),
            ("FONT", (0, r), (0, r), BOLD, 10),
            ("BACKGROUND", (0, r), (9, r), GREY),
            ("BOTTOMPADDING", (0, r), (9, r), 1),
            # never strand the finish code at the foot of a page
            ("NOSPLIT", (0, r), (0, r + 1)),
        ]
        gwt = 0.0
        for p in items:
            data.append([p["mark"], p["desc"], p["item"], f"{p['length']}mm"]
                        + [""] * 6)
            heights.append(ROW_H)
            gwt += p["wt"]
        # group totals row
        r = len(data)
        data.append(["", f"Assembly Totals: {len(items)}", "", "", "",
                     f"Weight: {gwt/1000:.3f}", "", "", "", ""])
        heights.append(ROW_H)
        styles += [
            ("SPAN", (5, r), (9, r)),
            ("ALIGN", (5, r), (9, r), "LEFT"),
            ("FONT", (0, r), (9, r), BOLD, 8.5),
            ("NOSPLIT", (0, r - 1), (0, r)),    # nor the totals at the top of one
        ]
        total_count += len(items)
        total_wt += gwt

    return data, heights, styles, total_count, total_wt


def _make_table(groups):
    data, heights, extra, tcount, twt = build_table_data(groups)
    table = Table(data, colWidths=COL_W, rowHeights=heights, repeatRows=1)
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), THIN, colors.black),
        # thicker rule after Length separates data from the sign-off grid
        ("LINEAFTER", (3, 0), (3, -1), THICK, colors.black),
        ("FONT", (0, 0), (-1, 0), BOLD, 9.5),
        ("BACKGROUND", (0, 0), (-1, 0), GREY),
        ("FONT", (0, 1), (-1, -1), FONT, 8.5),
        ("ALIGN", (3, 0), (3, -1), "RIGHT"),
        ("ALIGN", (4, 0), (9, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 1),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ] + extra))
    return table, tcount, twt


class _Footer(Flowable):
    """Totals band, Bolts/Shims/Drawings tick-boxes and loader's sign-off.

    Takes up `space` points and draws itself at the bottom of them, which is
    what pins it to the foot of the last page.
    """
    HEIGHT = 122.2       # including the 10pt gap above the totals band

    def __init__(self, total_count, total_wt, space):
        super().__init__()
        self.total_count = total_count
        self.total_wt = total_wt
        self.space = space

    def wrap(self, availWidth, availHeight):
        return W, self.space

    def draw(self):
        c = self.canv
        c.setLineWidth(THIN)

        # totals band
        c.setFillColor(GREY)
        c.rect(0, 89, W, 23.2, stroke=1, fill=1)
        c.setFillGray(0)
        for x, label, value in (
                (6, "Report Totals:", str(self.total_count)),
                (W / 2 + 6, "Weight:", f"{self.total_wt/1000:.3f} t")):
            c.setFont(BOLD, 11)
            c.drawString(x, 96.6, label)
            c.drawString(x + c.stringWidth(label, BOLD, 11) + 6, 96.6, value)

        # tick-boxes
        c.setFont(BOLD, 10)
        for i, label in enumerate(("Bolts", "Shims", "Drawings")):
            x = 6 + i * W / 3
            c.rect(x, 68, 13, 13)
            c.drawString(x + 19, 71, label)

        # sign-off
        c.drawString(6, 35, "Loaded by (print):")
        c.line(95, 30, W * 0.45, 30)
        c.drawString(6, 5, "Signature:")
        c.line(95, 0, W * 0.45, 0)
        c.drawString(W * 0.45 + 6, 5, "Date:")
        c.line(W * 0.45 + 40, 0, W, 0)


class _EndMarker(Flowable):
    """Zero-height probe: records the page and y where the table ended."""
    page = None
    y = None

    def wrap(self, availWidth, availHeight):
        return (0, 0)

    def drawOn(self, canvas, x, y, _sW=0):
        self.page = canvas.getPageNumber()
        self.y = y


def _build(out, meta, story, page_total):
    def page_no(c):
        # contract and load on every page, so a loose sheet can be traced
        c.saveState()
        c.setFont(FONT, 8)
        c.drawString(LEFT, 18,
                     f"Contract: {meta['contract']}    Load No.: {meta['load']}")
        c.drawRightString(PAGE[0] - RIGHT, 18,
                          f"Page {c.getPageNumber()} of {page_total}")
        c.restoreState()

    def on_first(c, _doc):
        _draw_title_block(c, meta)
        page_no(c)

    def on_rest(c, _doc):
        page_no(c)

    def frame(fid, h):
        # zero padding so the measured free space is exact
        return Frame(LEFT, BOT, W, h, id=fid, leftPadding=0, rightPadding=0,
                     topPadding=0, bottomPadding=0)

    doc = BaseDocTemplate(
        out, pagesize=PAGE, title="QC Traveller",
        subject=f"{meta['contract']} Load {meta['load']}", author="Duggan Steel")
    doc.addPageTemplates([
        PageTemplate(id="first", frames=[frame("f", FIRST_H)], onPage=on_first),
        PageTemplate(id="rest", frames=[frame("r", REST_H)], onPage=on_rest),
    ])
    doc.build([NextPageTemplate("rest")] + story)


def render(groups, meta, out_path):
    # Pass 1: table alone, to find which page it ends on and the space left.
    table, tcount, twt = _make_table(groups)
    marker = _EndMarker()
    _build(io.BytesIO(), meta, [table, marker], 0)
    free = marker.y - BOT
    pages = marker.page

    # Pass 2: footer pinned to the foot of the last page. It only gets a page
    # of its own when the table genuinely leaves no room for it.
    table, _, _ = _make_table(groups)
    story = [table]
    if free < _Footer.HEIGHT:
        story.append(PageBreak())
        pages += 1
        free = REST_H
    story.append(_Footer(tcount, twt, free - 0.01))   # 0.01: float rounding
    _build(out_path, meta, story, pages)
    return tcount, twt


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def read_meta(report_path):
    """Cheap header read — returns {contract, load, date} without generating.

    Used by the GUI to route a dropped report to the right contract's folder
    before doing the (heavier) PDF render.
    """
    meta, _rows = parse_report(report_path)
    return meta


def generate_traveller(report_path, out_path):
    """Parse a traveller .xsr and write the QC Traveller PDF to out_path.

    Returns a summary dict: contract, load, date, rows, pieces, weight_t,
    groups, missing_names. Raises ValueError if the file has no assembly rows
    (i.e. it isn't a recognised traveller report).
    """
    meta, rows = parse_report(report_path)
    if not rows:
        raise ValueError("no assembly rows found — not a traveller report")

    # Verify the parse against the report's own tally: if Tekla says N
    # assemblies but we parsed a different quantity total, rows were dropped
    # (or double-counted) and the traveller would be wrong. Refuse to produce
    # a silently-incomplete QC document.
    qty_sum = sum(r["qty"] for r in rows)
    expected = meta.get("reported_total")
    if expected is not None and qty_sum != expected:
        raise ValueError(
            f"parsed {qty_sum} assemblies but the report says {expected} — "
            f"some rows were not recognised; traveller NOT generated")

    pieces = build_pieces(rows)
    groups = group_by_finish(pieces)
    missing = sorted({r["mark"] for r in rows if not r["name"].strip()})
    count, wt = render(groups, meta, out_path)
    return {
        "contract": meta["contract"],
        "load": meta["load"],
        "date": meta["date"],
        "rows": len(rows),
        "pieces": count,
        "weight_t": wt / 1000.0,
        "groups": [f for f, _ in groups],
        "missing_names": missing,
        "out_path": out_path,
    }


def main():
    if len(sys.argv) < 3:
        sys.exit("usage: python qc_traveller.py <report.xsr> <output.pdf>")
    report_path, out_path = sys.argv[1], sys.argv[2]

    result = generate_traveller(report_path, out_path)
    if result["missing_names"]:
        m = result["missing_names"]
        print(f"WARNING: {len(m)} rows have no Name (blank Description): "
              f"{', '.join(m[:10])}{'...' if len(m) > 10 else ''}")
    print(f"Contract {result['contract']}  Load {result['load']}  Date {result['date']}")
    print(f"Parsed {result['rows']} assembly rows -> {result['pieces']} pieces")
    print(f"Groups: {result['groups']}")
    print(f"Report Totals: {result['pieces']} pieces, {result['weight_t']:.3f} t")
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
