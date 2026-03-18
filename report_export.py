import json
import os
import zipfile
from typing import Any, Dict, Iterable, List, Tuple


# -------------------------
# helpers
# -------------------------
def _load_json(path: str):
    if not path or not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _safe_str(x) -> str:
    try:
        if x is None:
            return ""
        if isinstance(x, (dict, list)):
            return json.dumps(x, ensure_ascii=False)
        return str(x)
    except Exception:
        return ""


def _zip_names(zip_path: str) -> list[str]:
    if not zip_path or not os.path.exists(zip_path):
        return []
    try:
        with zipfile.ZipFile(zip_path, "r") as z:
            return list(z.namelist())
    except Exception:
        return []


def _flatten_json(obj: Any, prefix: str = "") -> List[Tuple[str, str]]:
    """
    Flatten nested dict/list to (key_path, value_str) rows.
    Examples:
      players.A.name -> "NIKOS"
      total.adjusted_total -> "123.4"
      sets[0].duration_s -> "60"
    """
    rows: List[Tuple[str, str]] = []

    def rec(o: Any, p: str):
        if isinstance(o, dict):
            for k, v in o.items():
                kp = f"{p}.{k}" if p else str(k)
                rec(v, kp)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                kp = f"{p}[{i}]"
                rec(v, kp)
        else:
            rows.append((p if p else ".", _safe_str(o)))

    rec(obj, prefix)
    return rows


def _truncate(s: str, max_len: int = 3000) -> str:
    if s is None:
        return ""
    s = str(s)
    if len(s) <= max_len:
        return s
    return s[: max_len - 20] + " ... [truncated]"


# -------------------------
# XLSX
# -------------------------
def export_xlsx(match_path: str, hits_path: str | None = None, out_path: str | None = None) -> str | None:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, Alignment
        from openpyxl.utils import get_column_letter
    except Exception as e:
        print("XLSX export skipped (openpyxl missing):", e)
        return None

    match = _load_json(match_path) or {}
    file_info = match.get("file") or {}
    zip_info = match.get("zip") or {}
    attachments = match.get("attachments") or {}

    # ✅ attachment key is now "valid_hits"
    if hits_path is None:
        try:
            hits_path = (attachments.get("valid_hits") or {}).get("path")
        except Exception:
            hits_path = None

    hits = _load_json(hits_path) if hits_path else None
    hits_list = (hits or {}).get("hits", []) if isinstance(hits, dict) else []

    if out_path is None:
        base = os.path.splitext(match_path)[0]
        out_path = base + ".xlsx"

    wb = Workbook()
    bold = Font(bold=True)

    # ---------------- Summary ----------------
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = "SpeedRacket Pro - Match Report"
    ws["A1"].font = Font(bold=True, size=14)

    match_info = match.get("match") or {}
    total = match.get("total") or {}
    gs = match.get("game_stats") or {}
    players = match.get("players") or {}

    rows = [
        ("saved_at_iso", match.get("saved_at_iso", "")),
        ("schema", match.get("schema", "")),
        ("match_id", match.get("match_id", "")),
        ("mode", (match.get("environment") or {}).get("mode", "") or match_info.get("mode", "")),
        ("end_reason", match_info.get("end_reason", "")),
        ("sets_finished", match_info.get("sets_finished", "")),
        ("total_set_time_s", match_info.get("total_set_time_s", "")),
        ("total_adjusted", total.get("adjusted_total", "")),
        ("total_raw", total.get("raw_total", "")),
        ("penalty", total.get("penalty", "")),
        ("auto_leveling_enabled", total.get("auto_leveling_enabled", "")),
        ("avg_speed_kmh", gs.get("avg_speed_kmh", "")),
        ("avg_distance_m", gs.get("avg_distance_m", "")),
        ("total_valid_hits", gs.get("total_valid_hits", "")),
        ("playerA", (players.get("A") or {}).get("name", "A")),
        ("playerA_2", (players.get("A") or {}).get("name2", "")),
        ("playerB", (players.get("B") or {}).get("name", "B")),
        ("playerB_2", (players.get("B") or {}).get("name2", "")),
    ]

    r0 = 3
    for i, (k, v) in enumerate(rows):
        r = r0 + i
        ws[f"A{r}"], ws[f"B{r}"] = k, _safe_str(v)
        ws[f"A{r}"].font = bold
        ws[f"A{r}"].alignment = Alignment(horizontal="left")

    # Files & attachments
    r = r0 + len(rows) + 2
    ws[f"A{r}"] = "FILES"
    ws[f"A{r}"].font = Font(bold=True, size=12)

    zip_path = _safe_str(zip_info.get("path") or file_info.get("zip_path") or "")
    file_rows = [
        ("match.json", os.path.abspath(match_path)),
        ("hits.json", _safe_str(hits_path)),
        ("zip.path", zip_path),
        ("zip.created", _safe_str(zip_info.get("created", ""))),
        ("zip.checksum_sha256", _safe_str(zip_info.get("checksum_sha256", ""))),
    ]
    for i, (k, v) in enumerate(file_rows, start=1):
        ws[f"A{r+i}"], ws[f"B{r+i}"] = k, v
        ws[f"A{r+i}"].font = bold

    ws.column_dimensions["A"].width = 26
    ws.column_dimensions["B"].width = 85

    # ---------------- Hits ----------------
    ws2 = wb.create_sheet("Hits")
    headers = ["kind", "player", "speed_kmh", "distance_m", "flight_s", "score", "set_index", "t_epoch"]
    ws2.append(headers)
    for c in range(1, len(headers) + 1):
        ws2.cell(row=1, column=c).font = bold
    ws2.freeze_panes = "A2"
    ws2.auto_filter.ref = f"A1:{get_column_letter(len(headers))}1"

    for h in hits_list:
        ws2.append([
            h.get("kind"),
            h.get("player"),
            float(h.get("speed_kmh", 0.0) or 0.0),
            float(h.get("distance_m", 0.0) or 0.0),
            float(h.get("flight_s", 0.0) or 0.0),
            float(h.get("score", 0.0) or 0.0),
            int(h.get("set_index", 0) or 0),
            float(h.get("t_epoch", 0.0) or 0.0),
        ])

    widths = [10, 8, 12, 12, 10, 10, 10, 16]
    for i, w in enumerate(widths, start=1):
        ws2.column_dimensions[get_column_letter(i)].width = w
        
    # ✅ format numeric columns to 2 decimals
    # columns: C speed_kmh, D distance_m, E flight_s, F score, H t_epoch
    for row in range(2, ws2.max_row + 1):
        for col in (3, 4, 5, 6, 8):
            ws2.cell(row=row, column=col).number_format = "0.00"

    # ---------------- Attachments ----------------
    ws3 = wb.create_sheet("Attachments")
    ws3.append(["key", "filename", "path", "count", "note"])
    for c in range(1, 6):
        ws3.cell(row=1, column=c).font = bold
    ws3.freeze_panes = "A2"

    for k, info in (attachments or {}).items():
        if isinstance(info, dict):
            ws3.append([
                _safe_str(k),
                _safe_str(info.get("filename")),
                _safe_str(info.get("path")),
                _safe_str(info.get("count")),
                _safe_str(info.get("note")),
            ])
        else:
            ws3.append([_safe_str(k), "", _safe_str(info), "", ""])

    ws3.column_dimensions["A"].width = 18
    ws3.column_dimensions["B"].width = 30
    ws3.column_dimensions["C"].width = 90
    ws3.column_dimensions["D"].width = 10
    ws3.column_dimensions["E"].width = 50

    # ---------------- FULL JSON (flattened) ----------------
    ws4 = wb.create_sheet("Match_JSON")
    ws4.append(["key_path", "value"])
    ws4["A1"].font = bold
    ws4["B1"].font = bold
    ws4.freeze_panes = "A2"
    ws4.auto_filter.ref = "A1:B1"

    flat = _flatten_json(match)
    for k, v in flat:
        ws4.append([k, _truncate(v, 32000)])  # excel cell limit safety

    ws4.column_dimensions["A"].width = 55
    ws4.column_dimensions["B"].width = 120

    try:
        wb.save(out_path)
        return out_path
    except Exception as e:
        print("XLSX export failed:", e)
        return None


# -------------------------
# PDF
# -------------------------
def export_pdf(match_path: str, hits_path: str | None = None, out_path: str | None = None) -> str | None:
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib import colors
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
        from reportlab.lib.styles import getSampleStyleSheet
    except Exception as e:
        print("PDF export skipped (reportlab missing):", e)
        return None

    match = _load_json(match_path) or {}
    file_info = match.get("file") or {}
    zip_info = match.get("zip") or {}
    attachments = match.get("attachments") or {}

    # ✅ attachment key is now "valid_hits"
    if hits_path is None:
        try:
            hits_path = (attachments.get("valid_hits") or {}).get("path")
        except Exception:
            hits_path = None

    hits = _load_json(hits_path) if hits_path else None
    hits_list = (hits or {}).get("hits", []) if isinstance(hits, dict) else []

    if out_path is None:
        base = os.path.splitext(match_path)[0]
        out_path = base + ".pdf"

    styles = getSampleStyleSheet()
    doc = SimpleDocTemplate(out_path, pagesize=A4, topMargin=28, bottomMargin=28, leftMargin=28, rightMargin=28)
    story = []

    story.append(Paragraph("SpeedRacket Pro – Match Report", styles["Title"]))
    story.append(Spacer(1, 10))

    match_info = match.get("match") or {}
    total = match.get("total") or {}
    gs = match.get("game_stats") or {}
    players = match.get("players") or {}

    rows = [
        ["saved_at_iso", _safe_str(match.get("saved_at_iso", ""))],
        ["schema", _safe_str(match.get("schema", ""))],
        ["match_id", _safe_str(match.get("match_id", ""))],
        ["mode", _safe_str((match.get("environment") or {}).get("mode", "") or match_info.get("mode", ""))],
        ["end_reason", _safe_str(match_info.get("end_reason", ""))],
        ["sets_finished", _safe_str(match_info.get("sets_finished", ""))],
        ["total_adjusted", _safe_str(total.get("adjusted_total", ""))],
        ["total_raw", _safe_str(total.get("raw_total", ""))],
        ["penalty", _safe_str(total.get("penalty", ""))],
        ["avg_speed_kmh", _safe_str(gs.get("avg_speed_kmh", ""))],
        ["avg_distance_m", _safe_str(gs.get("avg_distance_m", ""))],
        ["total_valid_hits", _safe_str(gs.get("total_valid_hits", ""))],
        ["playerA", _safe_str((players.get("A") or {}).get("name", "A"))],
        ["playerA_2", _safe_str((players.get("A") or {}).get("name2", ""))],
        ["playerB", _safe_str((players.get("B") or {}).get("name", "B"))],
        ["playerB_2", _safe_str((players.get("B") or {}).get("name2", ""))],
    ]

    tbl = Table(rows, colWidths=[170, 310])
    tbl.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.5),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
    ]))
    story.append(tbl)
    story.append(Spacer(1, 10))

    story.append(Paragraph("Files & Attachments", styles["Heading2"]))
    zip_path = _safe_str(zip_info.get("path") or file_info.get("zip_path") or "")
    file_rows = [
        ["match.json", os.path.abspath(match_path)],
        ["hits.json", _safe_str(hits_path)],
        ["zip.path", zip_path],
        ["zip.created", _safe_str(zip_info.get("created", ""))],
        ["zip.checksum_sha256", _safe_str(zip_info.get("checksum_sha256", ""))],
        ["hits rows in attachment", str(len(hits_list))],
    ]
    tbl2 = Table(file_rows, colWidths=[170, 310])
    tbl2.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.8),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
    ]))
    story.append(tbl2)
    story.append(Spacer(1, 8))

    if isinstance(attachments, dict) and attachments:
        story.append(Paragraph("match.json attachments[]", styles["Heading3"]))
        arows = [["key", "filename", "path", "count"]]
        for k, info in attachments.items():
            if isinstance(info, dict):
                arows.append([
                    _safe_str(k),
                    _safe_str(info.get("filename")),
                    _safe_str(info.get("path")),
                    _safe_str(info.get("count")),
                ])
            else:
                arows.append([_safe_str(k), "", _safe_str(info), ""])

        atbl = Table(arows, colWidths=[90, 120, 220, 50])
        atbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
            ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
            ("FONTSIZE", (0, 0), (-1, -1), 8.2),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ]))
        story.append(atbl)
        story.append(Spacer(1, 8))

    if zip_path:
        names = _zip_names(zip_path)
        if names:
            preview = ", ".join(names[:12])
            if len(names) > 12:
                preview += f" … (+{len(names)-12} more)"
            story.append(Paragraph(f"ZIP content preview: {preview}", styles["Normal"]))

    # ---------------- FULL JSON (flattened) ----------------
    story.append(PageBreak())
    story.append(Paragraph("Full match.json (flattened)", styles["Heading1"]))
    story.append(Spacer(1, 6))

    flat = _flatten_json(match)

    # Split into pages to avoid huge single table memory
    CHUNK = 55
    for i in range(0, len(flat), CHUNK):
        chunk = flat[i:i + CHUNK]
        trows = [["key_path", "value"]] + [[k, _truncate(v, 900)] for (k, v) in chunk]
        jt = Table(trows, colWidths=[190, 290])
        jt.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
            ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
            ("FONTSIZE", (0, 0), (-1, -1), 7.6),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
            ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ]))
        story.append(jt)
        story.append(Spacer(1, 8))

    try:
        doc.build(story)
        return out_path
    except Exception as e:
        print("PDF export failed:", e)
        return None


# -------------------------
# wrapper
# -------------------------
def export_reports(match_path: str, hits_path: str | None = None) -> tuple[str | None, str | None]:
    xlsx_path = None
    try:
        xlsx_path = export_xlsx(match_path, hits_path)
    except Exception as e:
        print("XLSX export crashed:", e)
        xlsx_path = None

    # PDF disabled
    pdf_path = None
    print("created:", "-", "/", xlsx_path if xlsx_path else "-")
    return pdf_path, xlsx_path
