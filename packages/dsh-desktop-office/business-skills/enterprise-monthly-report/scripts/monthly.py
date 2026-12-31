"""Create an editable monthly review and a traceable action register in the workspace."""
import argparse
from io import BytesIO
import json
from math import ceil
from pathlib import Path
import re
import sys
from unicodedata import east_asian_width

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

INK, BLUE, TEAL, AMBER = "173451", "21537A", "086960", "974810"
MUTED, PAPER, ALERT = "47617A", "EFF5FA", "FFF0D7"
FONT = "Microsoft YaHei"
FIELDS = "project department progress amount task owner due".split()


def require(ok):
    if not ok:
        raise ValueError()


def limit(ok):
    if not ok:
        sys.exit("核对表过大。请按部门或项目拆分后重试，保留同一项目的全部来源。")


def local(name):
    path, base = Path(name), Path.cwd()
    require(not path.anchor and ":" not in name and ".." not in path.parts and path.name)
    current = base
    for part in path.parts:
        current /= part
        require(not current.is_symlink() and not getattr(current, "is_junction", lambda: False)())
    require(current.resolve().is_relative_to(base))
    return current


def valid(value):
    require(isinstance(value, str))
    limit(len(value) <= 8000)
    return not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", value)


def read_report(path):
    require(path.is_file() and path.suffix.lower() == ".json")
    limit(path.stat().st_size <= 32 * 1024 * 1024)
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    require(type(data["version"]) is int and data["version"] == 1)
    require(re.fullmatch(r"[1-9]\d{3}-(?:0[1-9]|1[0-2])", data["month"]))
    require(isinstance(data["rows"], list) and data["rows"])
    require(valid(data.get("summary", "")))
    require(isinstance(data["warnings"], list))
    limit(len(data["rows"]) <= 5000 and len(data["warnings"]) <= 10000)
    require(all(valid(w) for w in data["warnings"]))
    for row in data["rows"]:
        require(all(valid(row[k]) for k in FIELDS) and any(row[k].strip() for k in FIELDS))
        require(type(row["conflict"]) is bool and isinstance(row["sources"], list) and row["sources"])
        require(all(valid(s) and s.strip() for s in row["sources"]))
        limit(len("\n".join(row["sources"]).encode("utf-16-le")) <= 65534)
    return data


def word_report(data, tasks, conflicts):
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.1)
    section.top_margin = section.bottom_margin = Cm(1.9)
    section.footer_distance = Cm(0.9)

    def write(p, value, size=10.5, color=INK, bold=False):
        r = p.add_run(value)
        r.font.name, r.font.size, r.font.bold = FONT, Pt(size), bold
        r.font.color.rgb = RGBColor.from_string(color)
        r._element.rPr.rFonts.set(qn("w:eastAsia"), FONT)

    def line(before=0, after=4, style=None):
        p = doc.add_paragraph(style=style)
        fmt = p.paragraph_format
        fmt.space_before, fmt.space_after, fmt.line_spacing = Pt(before), Pt(after), 1.22
        return p

    def heading(title):
        write(line(8, 5, "Heading 1"), title, 13, BLUE, True)

    rows = data["rows"]
    month = data["month"]
    pending = sum(not row["owner"].strip() or not row["due"].strip() for row in tasks)
    status = "待核对" if conflicts or pending or data["warnings"] else "待复核"
    title = line(0, 6, "Title")
    write(title, f"{month[:4]}年{int(month[5:])}月工作月报", 21, INK, True)
    write(title, "    " + status, 11, AMBER, True)
    summary = line()
    write(summary, f"本月归集 {len(rows)} 条记录，形成 {len(tasks)} 项待办。", 11, TEAL, True)
    if pending:
        write(summary, f"其中 {pending} 项待补负责人或期限。", 11, AMBER)
    if data.get("summary"):
        write(line(), data["summary"])
    if conflicts:
        heading("需确认的金额")
        for project in dict.fromkeys(r["project"] for r in conflicts):
            p = line()
            write(p, (project or "项目待核") + "　", 10.5, AMBER, True)
            write(p, "；".join((r["department"] or "部门待核") + "填报 " + r["amount"] + r["ref"]
                               for r in conflicts if r["project"] == project))
        write(line(), "请核对各部门填报依据和统计口径，确认前保留原值。", 9.5, MUTED)
    heading("本月进展")
    for row in rows:
        p = line()
        if row["project"]:
            write(p, row["project"] + "　", bold=True)
        if row["department"]:
            write(p, row["department"] + "　", 10, TEAL)
        write(p, row["progress"] or "进展待核")
        if row["amount"] and not row["conflict"]:
            write(p, "　填报金额 " + row["amount"])
        write(p, row["ref"], 9, MUTED)
    heading("后续待办")
    if not tasks:
        write(line(), "材料中未列明待办事项。")
    else:
        table = doc.add_table(rows=0, cols=4)
        table.autofit = False
        for col, width in zip(table.columns, (4.3, 6.3, 2.6, 3.6)):
            col.width = Cm(width)
        records = [(r["project"] or r["department"] or "待核", r["task"] + r["ref"],
                    r["owner"].strip() or "待定", r["due"].strip() or "待定") for r in tasks]
        for index, cells in enumerate([("项目", "待办事项", "负责人", "截止日期"), *records]):
            tr = table.add_row()
            if not index:
                tr._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
            for cell, value in zip(tr.cells, cells):
                bg = OxmlElement("w:shd")
                bg.set(qn("w:fill"), BLUE if not index else ("E9F1F7" if index % 2 else "F6F9FB"))
                cell._tc.get_or_add_tcPr().append(bg)
                p = cell.paragraphs[0]
                p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(3)
                write(p, value, 9.5, "FFFFFF" if not index else AMBER if value == "待定" else INK, not index)
    heading("材料与出处")
    for row in rows:
        p = line(0, 2)
        write(p, row["ref"] + "  ", 9, BLUE, True)
        write(p, "；".join(row["sources"]), 9, MUTED)
    for warning in data["warnings"]:
        write(line(2, 2), "提示　" + warning, 9, AMBER)
    foot = section.footer.paragraphs[0]
    write(foot, month + "    月度工作记录      /      ", 9, MUTED)
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    foot._p.append(field)
    return doc


def sheet(book, name, headers, widths, rows):
    ws = book.create_sheet(name)
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = "landscape", 1, 0
    ws.freeze_panes, ws.print_title_rows = "A2", "1:1"
    for i, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = width

    def put(i, values):
        lines = 1
        for j, (value, width) in enumerate(zip(values, widths), 1):
            require(len(value) <= 32767)
            c = ws.cell(i, j)
            c.value = value
            c.data_type = "s"  # Preserve arbitrary user text as literal data, even '=...'.
            alert = value in ("待定", "金额冲突")
            color = "FFFFFF" if i == 1 else AMBER if alert else INK
            fill = BLUE if i == 1 else ALERT if alert else PAPER if i % 2 == 0 else "FFFFFF"
            c.font = Font(name=FONT, size=10, bold=i == 1 or alert, color=color)
            c.fill = PatternFill("solid", fgColor=fill)
            c.alignment = Alignment(vertical="center", wrap_text=True, horizontal="left", indent=1)
            lines = max(lines, sum(max(1, ceil(sum(2 if east_asian_width(ch) in "WFA" else 1 for ch in line)
                                              / (width - 5))) for line in value.split("\n")))
        ws.row_dimensions[i].height = min(400, 11 + 19 * lines)

    put(1, headers.split())
    for i, row in enumerate(rows, 2):
        put(i, row)
    ws.auto_filter.ref = ws.dimensions


def workbook(data, tasks, conflicts):
    book = Workbook()
    book.remove(book.active)
    book.properties.title = data["month"] + "月报待办与核对记录"
    sheet(book, "待办", "编号 项目 部门 待办事项 负责人 截止日期 核对状态 原始出处",
          (10, 22, 18, 36, 16, 18, 18, 46),
          ((r["ref"], r["project"], r["department"], r["task"], r["owner"].strip() or "待定",
            r["due"].strip() or "待定", "金额冲突" if r["conflict"] else "待复核", r["origin"]) for r in tasks))
    sheet(book, "金额核对", "编号 项目 填报部门 填报金额 状态 原始出处", (10, 22, 18, 20, 18, 46),
          ((r["ref"], r["project"], r["department"], r["amount"], "金额冲突", r["origin"]) for r in conflicts))
    sheet(book, "来源明细", "编号 项目 部门 进展 填报金额 原始出处", (10, 22, 18, 42, 19, 46),
          ((r["ref"], r["project"], r["department"], r["progress"], r["amount"], r["origin"]) for r in data["rows"]))
    sheet(book, "材料提示", "月份 核对事项", (18, 84),
          ((data["month"], message) for message in data["warnings"]))
    return book


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source")
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()
    dest = local(args.out_dir)
    require(dest.parent.is_dir() and not dest.exists())
    data = read_report(local(args.source))
    for i, row in enumerate(data["rows"], 1):
        row["ref"] = f" [{i}]"
        row["origin"] = "\n".join(row["sources"])
    tasks = [r for r in data["rows"] if r["task"].strip()]
    conflicts = [r for r in data["rows"] if r["conflict"] and r["amount"].strip()]
    # Finish both encoders before reserving the exclusive destination.
    word, excel = BytesIO(), BytesIO()
    word_report(data, tasks, conflicts).save(word)
    workbook(data, tasks, conflicts).save(excel)
    dest.mkdir(mode=0o700)
    created = []
    try:
        for suffix, buffer in [("月报.docx", word), ("待办.xlsx", excel)]:
            path = dest / (data["month"] + suffix)
            with path.open("xb") as stream:
                created.append(path)
                stream.write(buffer.getbuffer())
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        dest.rmdir()
        raise


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit("未生成月报。请检查核对表、安装依赖、工作区权限和新输出目录。")
