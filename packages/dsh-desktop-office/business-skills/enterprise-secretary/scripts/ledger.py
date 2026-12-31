"""Offline, bounded worksheets for human-confirmed registers."""
from datetime import datetime
from io import BytesIO
import os
from pathlib import Path
import re
import runpy
from zipfile import ZipFile
from lxml import etree
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

source = runpy.run_path(str(Path(__file__).resolve().parents[2]/'enterprise-literature/scripts/sources.py'))


class Invalid(ValueError):
    pass


def require(ok, msg='请用原模板和纯值表格，去掉公式、外链、隐藏内容、合并格及额外工作表。'):
    if not ok:
        raise Invalid(msg)


def output(name):
    p = Path(name)
    require(len(p.parts) == 1 and not p.anchor and name == p.name and not p.is_reserved()
            and not re.search(r'[\\/:*?"<>|]|[. ]$', name) and name.isprintable() and not os.path.lexists(p),
            '请将结果保存到工作区内尚未使用的新目录，目录名不含路径。')
    return p


def read(path, schemas, optional=()):
    file, before = source['local_file'](path)
    require(file.suffix.lower() == '.xlsx', '请另存为纯值 .xlsx 工作簿。')
    with file.open('rb') as stream:
        require(source['same_version'](before, os.fstat(stream.fileno())))
        data = stream.read(source['MAX_BYTES']+1)
        require(len(data) == before.st_size and source['same_version'](before, os.fstat(stream.fileno())))
    with ZipFile(BytesIO(data)) as z:
        names = z.namelist()
        require(len(names) == len(set(names)) <= 200 and sum(f.file_size for f in z.infolist()) <= 16 << 20)
        for name in names:
            require(not re.search(r'externallinks|activex|embeddings|macrosheet|connections|vba|\.bin$', name, re.I))
            if name.lower().endswith(('.xml', '.rels')):
                raw = z.read(name)
                require(not re.search(b'<!DOCTYPE|<!ENTITY', raw.replace(b'\0', b'')))
                root = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True))
                require(not root.xpath('//*[@TargetMode!="Internal" or local-name()="f" or local-name()="hyperlink" or local-name()="externalReference"]'))
                if name.startswith('xl/worksheets/'):
                    require(len(root.findall('.//{*}c')) <= 24000 and not root.findall('.//{*}mergeCell'))
    book = load_workbook(BytesIO(data), keep_links=False)
    require(set(schemas) <= set(book.sheetnames) <= set(schemas).union(optional) and not book.defined_names)
    tables = {}
    for ws in book:
        require(ws.sheet_state == 'visible' and not ws.merged_cells.ranges and
                not any(d.hidden for dims in (ws.column_dimensions, ws.row_dimensions) for d in dims.values()))
        require(ws.max_row <= 2001 and ws.max_column <= 32, '请拆分为每表最多 2000 行记录，清理多余空白行列。')
        if ws.title not in schemas and not (ws.title=='前次行动项' and '本次会议' in schemas):
            continue
        header = schemas.get(ws.title) or schemas['本次会议']
        require([c.value for c in ws[1]] == header, f'请按模板恢复「{ws.title}」首行列名和顺序。')
        rows = tables[ws.title] = []
        for i, cells in enumerate(ws.iter_rows(min_row=2), 2):
            values = []
            for c in cells:
                v = c.value
                if isinstance(v, datetime) and v.time() == datetime.min.time():
                    v = v.date()
                text = '' if v is None else str(v).strip()
                require(c.data_type in ('s','n','d','inlineStr') and not c.hyperlink and len(text) <= 500
                        and not text.startswith(('=', '+', '-', '@')) and text.isprintable(),
                        f'请检查「{ws.title}」{c.coordinate}，使用 500 字以内的单行纯值，去除公式和特殊前缀。')
                values.append(text)
            if any(values):
                rows.append((i, values))
    return tables


def write_sheet(wb, title, headers, rows, widths):
    ws = wb.create_sheet(title)
    ws.freeze_panes = 'B2'
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 'landscape', 1, 0
    ws.print_title_rows = '1:1'
    for n, row in enumerate([headers, *rows], 1):
        ws.row_dimensions[n].height = 30 if n == 1 else 54
        for j, value in enumerate(row, 1):
            c = ws.cell(n, j, str(value))
            c.data_type, c.number_format = 's', '@'
            c.font = Font(name='Arial', color='FFFFFF' if n == 1 else '17304B', bold=n == 1 or j == 1)
            c.alignment = Alignment(wrap_text=True, vertical='center')
            shade = '17304B' if n == 1 else 'FFF1DE' if value in ('逾期','今天到期') else 'E7F5F4' if n%2 == 0 else 'F4F7FB'
            c.fill = PatternFill('solid', fgColor=shade)
            if n == 1:
                ws.column_dimensions[c.column_letter].width = widths[j-1]
    if not rows:
        for c in ws[1]:
            ws.column_dimensions[c.column_letter].number_format = '@'
    if rows:
        ws.auto_filter.ref = ws.dimensions
    return ws
