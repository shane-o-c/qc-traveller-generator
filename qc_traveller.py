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
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (BaseDocTemplate, PageTemplate, Frame, Table,
                                TableStyle, Spacer, KeepTogether, PageBreak,
                                Flowable, NextPageTemplate)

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
# PDF rendering (ruled grid via platypus Table)
# ---------------------------------------------------------------------------

PAGE = A4
LEFT = 12 * mm
RIGHT = 12 * mm

# Page geometry (both render passes must agree so the measured layout matches).
TOP_FIRST = 70          # top margin on page 1 (leaves room for the banner)
BOT = 30                # bottom margin on every page
FIRST_H = PAGE[1] - TOP_FIRST - BOT - 30   # usable height, page 1
REST_H = PAGE[1] - 45 - BOT                # usable height, later pages

HEADERS = ["Mark", "Description", "Item", "Length", "Dim",
           "Pass", "Weld", "Paint", "Load", "Load"]

# Column widths (points). Data columns wider, sign-off columns even.
COL_W = [46, 92, 150, 52, 34, 40, 40, 40, 40, 40]

LIGHT = colors.Color(0.90, 0.92, 0.95)   # header band tint


def make_meta_header(doc):
    """The one-off Contract / Load banner drawn on page 1."""
    def draw(canvas, d):
        canvas.saveState()
        # logo top-right
        if os.path.exists(LOGO_PATH):
            iw, ih = 150, 41
            canvas.drawImage(LOGO_PATH, PAGE[0] - RIGHT - iw, PAGE[1] - 20 - ih,
                             iw, ih, mask="auto", preserveAspectRatio=True)
        # title
        canvas.setFont("Helvetica-Bold", 18)
        canvas.drawString(LEFT + 90, PAGE[1] - 38, "QC TRAVELLER")
        canvas.restoreState()
    return draw


def build_table_data(groups):
    data = [HEADERS]
    styles = []      # extra TableStyle commands keyed by absolute row index
    spans = []
    r = 1
    total_count = 0
    total_wt = 0.0
    for finish, items in groups:
        # finish sub-header row (items with no finish code group under "—")
        data.append([f"Finish Code:   {finish or '—'}"] + [""] * 9)
        spans.append(("SPAN", (0, r), (9, r)))
        styles.append(("FONT", (0, r), (0, r), "Helvetica-Bold", 9.5))
        styles.append(("BACKGROUND", (0, r), (9, r), LIGHT))
        r += 1
        gcount = 0
        gwt = 0.0
        for p in items:
            data.append([
                p["mark"], p["desc"], p["item"], f"{p['length']}mm",
                "", "", "", "", "", "",
            ])
            gcount += 1
            gwt += p["wt"]
            r += 1
        # group totals row
        data.append([
            "", f"Assembly Totals: {gcount}", "", "", "",
            f"Weight: {gwt/1000:.3f}", "", "", "", "",
        ])
        spans.append(("SPAN", (5, r), (9, r)))
        styles.append(("FONT", (1, r), (9, r), "Helvetica-Bold", 8.5))
        styles.append(("LINEABOVE", (0, r), (9, r), 0.5, colors.black))
        r += 1
        total_count += gcount
        total_wt += gwt

    return data, styles, spans, total_count, total_wt


def build_footer(total_count, total_wt):
    """Sign-off block: report totals, DRAWINGS/SHIMS/BOLTS checkboxes, trailer,
    and Loaded-by / Signature / Date fields for traceability."""
    flow = [Spacer(1, 4)]
    W = PAGE[0] - LEFT - RIGHT

    # Report totals
    tot = Table([[f"Report Totals:  {total_count}",
                  f"Weight:  {total_wt/1000:.3f} t"]],
                colWidths=[W * 0.5, W * 0.5])
    tot.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, -1), "Helvetica-Bold", 11),
        ("LINEABOVE", (0, 0), (-1, 0), 1.0, colors.black),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    flow.append(tot)

    # Manual QC tick-boxes: Bolts / Shims / Drawings, spread across the width
    bw = 16  # checkbox size (square)
    third = W / 3.0
    checks = Table(
        [["", "Bolts", "", "Shims", "", "Drawings"]],
        colWidths=[bw, third - bw, bw, third - bw, bw, third - bw],
        rowHeights=[bw],
    )
    checks.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, -1), "Helvetica-Bold", 10),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BOX", (0, 0), (0, 0), 0.9, colors.black),   # Bolts box
        ("BOX", (2, 0), (2, 0), 0.9, colors.black),   # Shims box
        ("BOX", (4, 0), (4, 0), 0.9, colors.black),   # Drawings box
        ("LEFTPADDING", (1, 0), (1, 0), 6),
        ("LEFTPADDING", (3, 0), (3, 0), 6),
        ("LEFTPADDING", (5, 0), (5, 0), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    flow.append(Spacer(1, 8))
    flow.append(checks)

    # Signature / date block
    sign = Table(
        [["Loaded by (print):", "", "", ""],
         ["Signature:", "", "Date:", ""]],
        colWidths=[95, W * 0.45 - 95, 40, W * 0.55 - 40],
        rowHeights=[24, 24],
    )
    sign.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, -1), "Helvetica-Bold", 10),
        ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
        ("LINEBELOW", (1, 0), (1, 0), 0.8, colors.black),
        ("LINEBELOW", (1, 1), (1, 1), 0.8, colors.black),
        ("LINEBELOW", (3, 1), (3, 1), 0.8, colors.black),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    flow.append(Spacer(1, 4))
    flow.append(sign)
    return flow


class _EndMarker(Flowable):
    """Zero-height probe: records the page and y where it lands, i.e. where the
    table ended on the last page. Used to pin the footer to the page bottom."""
    page = None
    y = None

    def wrap(self, availWidth, availHeight):
        return (0, 0)

    def drawOn(self, canvas, x, y, _sW=0):
        self.page = canvas.getPageNumber()
        self.y = y

    def draw(self):
        pass


def _flowables_height(flowables, avail_w):
    tmp = Canvas(io.BytesIO())
    return sum(f.wrapOn(tmp, avail_w, 1_000_000)[1] for f in flowables)


def _make_table(groups):
    data, extra, spans, tcount, twt = build_table_data(groups)
    last = len(data) - 1
    style_cmds = [
        ("GRID", (0, 0), (-1, last), 0.5, colors.black),
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 9),
        ("BACKGROUND", (0, 0), (-1, 0), LIGHT),
        ("FONT", (0, 1), (-1, last), "Helvetica", 8.5),
        ("ALIGN", (3, 0), (3, last), "RIGHT"),   # Length right-aligned
        ("ALIGN", (5, 0), (9, 0), "CENTER"),     # sign-off headers
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        # thicker rule after Length to separate data from sign-off grid
        ("LINEAFTER", (3, 0), (3, last), 1.2, colors.black),
    ]
    style_cmds += extra + spans
    table = Table(data, colWidths=COL_W, repeatRows=1)
    table.setStyle(TableStyle(style_cmds))
    return table, tcount, twt


def render(groups, meta, out_path):
    W = PAGE[0] - LEFT - RIGHT

    def on_first(canvas, d):
        make_meta_header(d)(canvas, d)
        canvas.saveState()
        y = PAGE[1] - 56
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawString(LEFT, y, "Contract")
        canvas.setFont("Helvetica", 10)
        canvas.drawString(LEFT + 70, y, meta["contract"])
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawString(LEFT + 260, y, "Load")
        canvas.setFont("Helvetica", 10)
        canvas.drawString(LEFT + 300, y, meta["load"])
        y -= 16
        canvas.setFont("Helvetica-Bold", 10)
        canvas.drawString(LEFT, y, "Date")
        canvas.setFont("Helvetica", 10)
        canvas.drawString(LEFT + 70, y, meta["date"])
        canvas.restoreState()

    def _frame(fid, h):
        # zero padding so the pin-to-bottom arithmetic below is exact
        return Frame(LEFT, BOT, W, h, id=fid,
                     leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)

    def templates():
        return [
            PageTemplate(id="first", frames=[_frame("f", FIRST_H)], onPage=on_first),
            PageTemplate(id="rest", frames=[_frame("r", REST_H)]),
        ]

    table1, tcount, twt = _make_table(groups)
    footer_h = _flowables_height(build_footer(tcount, twt), W)

    # --- Pass 1: lay out the table alone to find where it ends on the last page ---
    marker = _EndMarker()
    probe = BaseDocTemplate(io.BytesIO(), pagesize=PAGE, leftMargin=LEFT,
                            rightMargin=RIGHT, topMargin=TOP_FIRST, bottomMargin=BOT)
    probe.addPageTemplates(templates())
    probe.build([NextPageTemplate("rest"), table1, marker])
    end_y = marker.y if marker.y is not None else BOT
    free = end_y - BOT              # blank space between table end and bottom margin

    # --- Pass 2: real render, footer pinned to the bottom of the last page ---
    EPS = 2
    table2, _, _ = _make_table(groups)
    footer = KeepTogether(build_footer(tcount, twt))
    story = [NextPageTemplate("rest"), table2]
    if free >= footer_h:
        # footer fits under the table: push it down to the page bottom
        story.append(Spacer(1, max(0, free - footer_h - EPS)))
    else:
        # no room — footer goes on its own page, bottom-aligned there
        story.append(PageBreak())
        story.append(Spacer(1, max(0, REST_H - footer_h - EPS)))
    story.append(footer)

    doc = BaseDocTemplate(out_path, pagesize=PAGE, leftMargin=LEFT,
                          rightMargin=RIGHT, topMargin=TOP_FIRST, bottomMargin=BOT)
    doc.addPageTemplates(templates())
    doc.build(story)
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
