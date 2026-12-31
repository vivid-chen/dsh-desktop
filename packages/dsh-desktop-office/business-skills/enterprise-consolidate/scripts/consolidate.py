"""Collect traceable monthly records from local Office and UTF-8 material."""
import argparse
import csv
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import re
import sys
import warnings
from zipfile import ZipFile

FIELDS = dict(zip("项目 部门 进展 金额 待办 负责人 截止日期 月份".split(),
                  "project department progress amount task owner due month".split()))
MONTH = re.compile(r"(?<!\d)(\d{4})\s*[-/.年]\s*(\d{1,2})(?!\d)\s*月?")
AMOUNT = re.compile(r"([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(万?元)")
LIMIT = 16 * 1024 * 1024


class Invalid(ValueError):
    pass


def local(name):
    path = Path(name)
    if path.anchor or ":" in name or ".." in path.parts:
        raise Invalid("请使用工作区内的相对路径")
    root = Path.cwd()
    current = root
    for part in path.parts:
        current /= part
        if current.is_symlink() or getattr(current, "is_junction", lambda: False)():
            raise Invalid("请使用工作区内的原始文件，不能使用链接")
    if not current.resolve().is_relative_to(root):
        raise Invalid("路径超出工作区")
    return path


def text(value):
    if value is None:
        return ""
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    value = str(value).strip()
    if len(value) > 8000 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", value):
        raise Invalid("存在过长字段或控制字符，请先整理材料")
    return value


def amount_key(value):
    match = AMOUNT.fullmatch(value)
    if not match:
        return value
    number, unit = match.groups()
    return Decimal(number.replace(",", "") + ("e4" if unit == "万元" else ""))


class Collection:
    def __init__(self, month):
        self.month = month
        self.rows = {}
        self.warnings = []
        self.locations = 0
        self.period = ""

    def record(self, fields, source):
        period = fields.pop("month", "") or self.period
        if period:
            match = MONTH.fullmatch(period)
            if not match or f"{match[1]}-{int(match[2]):02d}" != self.month:
                self.warnings.append(f"{source} 月份无效或非目标月，已排除")
                return
        else:
            self.warnings.append(f"{source} 未标注月份，归属待核")
        key = tuple(fields.get(k, "") for k in FIELDS.values() if k != "month")
        if not any(key):
            self.warnings.append(f"{source} 无可用内容，已排除")
            return
        row = self.rows.setdefault(key, dict(zip(FIELDS.values(), key), sources=[], conflict=False))
        row["sources"].append(source)
        self.locations += 1
        if self.locations > 5000 or len(self.warnings) > 10000:
            raise Invalid("记录过多，请按部门拆分")
        if row["amount"] and not AMOUNT.fullmatch(row["amount"]):
            self.warnings.append(f"{source} 金额单位或格式待核")
        if not row["project"] and row["amount"]:
            self.warnings.append(f"{source} 项目缺失，无法核对金额")

    def excerpt(self, line, source):
        line = text(line)
        if not line:
            return
        matches = list(MONTH.finditer(line))
        heading = re.fullmatch(r"(?:#+\s*)?(?:月份[：:]\s*)?(\d{4}[-/.年]\d{1,2}月?)(?:月报|工作月报)?", line)
        if heading:
            self.period = heading[1]
            return
        if len({(m[1], int(m[2])) for m in matches}) > 1:
            self.warnings.append(f"{source} 涉及多个月份，已排除，请拆分核对")
            return
        self.record({"progress": line, "month": matches[0][0] if matches else ""}, source)

    def table(self, records):
        columns = unit = None
        for source, raw in records:
            cells = [text(v) for v in raw]
            if not any(cells):
                continue
            if columns is None:
                if sum(bool(c) for c in cells) == 1 and not set(cells).intersection(FIELDS):
                    self.excerpt(next(c for c in cells if c), source)
                    continue
                unit = ""
                columns = {}
                for i, title in enumerate(cells):
                    amount = re.fullmatch(r"金额[（(](万?元)[）)]", title)
                    key = "amount" if amount else FIELDS.get(title)
                    if key is None:
                        if title:
                            self.warnings.append(f"{source} 第{i+1}列表头未识别，请核对原件")
                        continue
                    if key in columns:
                        raise Invalid("表头重复，无法确定字段归属")
                    columns[key] = i
                    if amount:
                        unit = amount[1]
                if not set(columns).intersection(("project", "progress", "task")):
                    raise Invalid("表头须包含项目、进展或待办，请整理为标准列")
                continue
            fields = {k: cells[i] if i < len(cells) else "" for k, i in columns.items()}
            if unit and re.fullmatch(r"[+-]?[\d,.]+", fields["amount"]):
                fields["amount"] += unit
            if fields.get("month"):
                fields["month"] = re.sub(r"^(\d{4}-\d\d)-\d\d$", r"\1", fields["month"])
            self.record(fields, source)

    def lines(self, path):
        pending = []
        with path.open(encoding="utf-8-sig") as stream:
            for n, line in enumerate(stream, 1):
                point = f"{path} · 第{n}行"
                if "|" in line and path.suffix.lower() == ".md":
                    cells = line.strip().removeprefix("|").removesuffix("|").split("|")
                    if not all(re.fullmatch(r"\s*:?-+:?\s*", c) for c in cells):
                        pending.append((point, cells))
                    continue
                if pending:
                    self.table(pending)
                    pending.clear()
                self.excerpt(line, point)
            if pending:
                self.table(pending)

    def read(self, path):
        self.period = ""
        suffix = path.suffix.lower()
        if suffix in (".docx", ".xlsx"):
            with ZipFile(path) as archive:
                if len(archive.infolist()) > 3000 or sum(f.file_size for f in archive.infolist()) > 4 * LIMIT:
                    raise Invalid("Office 材料过大，请先拆分")
                for entry in archive.infolist():
                    if entry.filename.lower().endswith((".xml", ".rels")):
                        xml = archive.read(entry).replace(b"\x00", b"")
                        if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
                            raise Invalid("不支持带 DTD 的材料")
        if suffix == ".docx":
            from docx import Document
            from docx.table import Table
            doc = Document(path)
            paragraphs = tables = 0
            for block in doc.iter_inner_content():
                if isinstance(block, Table):
                    tables += 1
                    self.table((f"{path} · 表{tables}第{i}行", [c.text for c in row.cells])
                               for i, row in enumerate(block.rows, 1))
                else:
                    paragraphs += 1
                    self.excerpt(block.text, f"{path} · 第{paragraphs}段")
        elif suffix == ".xlsx":
            from openpyxl import load_workbook
            # The streaming reader drops hidden row/column metadata.
            book = load_workbook(path, keep_links=False)
            try:
                for sheet in book.worksheets:
                    if sheet.sheet_state != "visible":
                        self.warnings.append(f"{path} · {sheet.title} 隐藏表未读取")
                        continue
                    if any(col.hidden for col in sheet.column_dimensions.values()):
                        self.warnings.append(f"{path} · {sheet.title} 含隐藏列，请核对后另存可见列，本表已跳过")
                        continue
                    self.period = ""
                    if sheet.max_column > 256 or sheet.max_row > 20000 or sheet.max_row * sheet.max_column > 200000:
                        raise Invalid("工作表过大，请拆分或清理空行列")
                    def records():
                        for n, row in enumerate(sheet.iter_rows(), 1):
                            point = f"{path} · {sheet.title}!{n}"
                            if sheet.row_dimensions[n].hidden:
                                self.warnings.append(f"{point} 隐藏行已排除")
                                continue
                            if any(c.data_type in ("f", "e") for c in row):
                                self.warnings.append(f"{point} 有公式或错误值，已排除，请核对静态值")
                                continue
                            yield point, [c.value for c in row]
                    self.table(records())
            finally:
                book.close()
        elif suffix == ".csv":
            with path.open(encoding="utf-8-sig", newline="") as stream:
                reader = csv.reader(stream, strict=True)
                self.table((f"{path} · 第{reader.line_num}行", row) for row in reader)
        elif suffix in (".md", ".txt"):
            self.lines(path)
        else:
            raise Invalid("仅支持 DOCX、XLSX、UTF-8 CSV、TXT 和 MD")

    def result(self):
        if not self.rows:
            raise Invalid("没有可用的目标月记录，请核对月份和材料")
        amounts = {}
        for row in self.rows.values():
            if row["project"] and row["amount"]:
                amounts.setdefault(row["project"], set()).add(amount_key(row["amount"]))
        for row in self.rows.values():
            row["conflict"] = len(amounts.get(row["project"], ())) > 1
        return dict(version=1, month=self.month, rows=list(self.rows.values()), warnings=self.warnings)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--month", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("materials", nargs="+")
    args = parser.parse_args()
    if not re.fullmatch(r"[1-9]\d{3}-(?:0[1-9]|1[0-2])", args.month):
        raise Invalid("月份应为 YYYY-MM")
    out = local(args.output)
    if out.suffix.lower() != ".json" or out.exists():
        raise Invalid("请指定尚不存在的 JSON 文件")
    files = list(dict.fromkeys(local(name) for name in args.materials))
    if len(files) > 32 or not all(f.is_file() for f in files) or sum(f.stat().st_size for f in files) > LIMIT:
        raise Invalid("文件无效或超过 32 个文件、合计 16 MiB 的限制")
    collected = Collection(args.month)
    for n, path in enumerate(files, 1):
        before = collected.locations
        try:
            collected.read(path)
        except Invalid as exc:
            raise Invalid(f"第{n}份材料：{exc}") from None
        except Exception:
            raise Invalid(f"第{n}份材料无法读取，请检查格式或编码") from None
        if before == collected.locations:
            collected.warnings.append(f"{path} 未提取到目标月记录")
    body = json.dumps(collected.result(), ensure_ascii=False, indent=2).encode("utf-8")
    with out.open("xb") as stream:
        try:
            stream.write(body)
            stream.flush()
        except OSError:
            stream.close()
            out.unlink()
            raise


if __name__ == "__main__":
    sys.stderr.reconfigure(encoding="utf-8")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        try:
            main()
        except Invalid as error:
            sys.exit(str(error))
        except OSError:
            sys.exit("请检查工作区文件权限或剩余空间")
