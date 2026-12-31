"""Offline subset adapted from 科技报告/工具/tech_report.py (A2C10205), report.schema.json.
Reuse its build_document flow, configure_section, fields, SEQ and evidence layout.
No template macros, project default metadata or arbitrary output paths.
"""
import argparse, json, math, re, runpy, sys
from io import BytesIO
from pathlib import Path
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from PIL import Image

sources = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'enterprise-literature/scripts/sources.py'))
KINDS = {'software_research': '研究报告', 'software_test': '自测试报告',
         'software_manual': '软件使用说明书', 'requirements_design': '软件需求设计文档'}
META = {'title': '题名', 'report_id': '项目编号', 'classification': '密级', 'project_code': '课题代号',
        'archive_no': '档案号', 'report_no': '报告编号', 'organization': '编制单位', 'date': '编制日期',
        'authors': '完成者', 'summary': '摘要'}


class Guidance(ValueError):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Guidance('请指定新目录、清单和单独获准的插图。')


def check(ok, message='请核对清单中的字段、类型、长度及表格列数。'):
    if not ok:
        raise Guidance(message)


def plain(value, limit=500):
    check(isinstance(value, str) and len(value) <= limit)
    return value.strip()


def items(value, limit=100):
    check(isinstance(value, list) and len(value) <= limit)
    return value


def read(name, limit):
    path, info = sources['local_file'](name)
    with path.open('rb') as stream:
        raw = stream.read(limit+1)
    check(len(raw) <= limit and sources['same_version'](info, path.lstat()), '材料超限或已变化，请重新选择。')
    return raw


def unique(pairs):
    check(len(dict(pairs)) == len(pairs), '清单字段重复，请先核对。')
    return dict(pairs)


def element(parent, tag, **values):
    node = OxmlElement('w:' + tag)
    for key, val in values.items():
        node.set(qn('w:' + key), str(val))
    parent.append(node)
    return node


def configure_section(section):
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(2.5)
    section.bottom_margin = Cm(2.5)
    section.left_margin = Cm(2.5)
    section.right_margin = Cm(2.5)
    section.header_distance = Cm(1.5)
    section.footer_distance = Cm(1.5)


def add_field(paragraph, instruction, cached_text=''):
    element(paragraph.add_run()._r, 'fldChar', fldCharType='begin', dirty='true')
    instr = element(paragraph.add_run()._r, 'instrText')
    instr.set(qn('xml:space'), 'preserve')
    instr.text = f' {instruction} '
    element(paragraph.add_run()._r, 'fldChar', fldCharType='separate')
    paragraph.add_run(cached_text)
    element(paragraph.add_run()._r, 'fldChar', fldCharType='end')


def font(run, size, family='宋体', bold=False):
    run.font.name, run.font.size, run.font.bold = 'Times New Roman', Pt(size), bold
    run._element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), family)
    run.font.color.rgb = RGBColor(0, 0, 0)


def centered(doc, value='', size=12, before=0, family='宋体'):
    p = doc.add_paragraph()
    p.alignment = 1
    p.paragraph_format.space_before = Pt(before)
    font(p.add_run(value), size, family, family == '黑体')
    return p


def table(doc, rows, header=True):
    t = doc.add_table(rows=0, cols=len(rows[0]))
    t.style = 'Table Grid'
    if not header:
        t.columns[0].width, t.columns[1].width = Cm(3), Cm(13)
    for i, values in enumerate(rows):
        check(len(items(values, 8)) == len(t.columns))
        row = t.add_row()
        if not i and header:
            element(row._tr.get_or_add_trPr(), 'tblHeader', val=1)
        for j, (cell, value) in enumerate(zip(row.cells, values)):
            check(isinstance(value, str) or type(value) in (int, float) and math.isfinite(value))
            p = cell.paragraphs[0]
            p.paragraph_format.line_spacing = 1.2
            p.paragraph_format.space_before = Pt(4)
            strong = not (i if header else j)
            if strong:
                element(cell._tc.get_or_add_tcPr(), 'shd', fill='E8EFF5')
            font(p.add_run(plain(str(value), 1500) or '待核'), 10.5, bold=strong)


def illustration(doc, name, allowed, width):
    if name not in allowed:
        return False
    with Image.open(BytesIO(read(str(name), 5_000_000)), formats=['JPEG', 'PNG']) as image:
        check(image.width * image.height <= 8_000_000, '插图像素过多，请先缩小。')
        check(type(width) in (int, float) and 1 <= width <= 16)
        image.thumbnail((1800, 1800))
        rgb = image.convert('RGB')
        rgb.info.clear()
        buf = BytesIO()
        rgb.save(buf, 'PNG')
        p = centered(doc)
        p.paragraph_format.keep_with_next = True
        p.add_run().add_picture(buf, width=Cm(min(width, 15 * rgb.width / rgb.height)))
    return True


def missing(text):
    return not text or re.search(r'待补|待填|待核|待定|未提供|不详|<<|××|^(?:无|暂无|未知|[-—…?？]+|n/?a|tbd|null)$', text, re.I)


def build_document(data, manifest_dir, allowed, pending):
    check(isinstance(data, dict) and data.get('report_type') in KINDS, '请先选择研究、自测试、需求设计或使用手册类型。')
    kind = KINDS[data['report_type']]
    meta = {k: plain(data.get(k, ''), 1200 if k == 'summary' else 150) for k in META}
    check(not meta['report_id'] or re.fullmatch('[0-9]{4}', meta['report_id']), '项目编号应为四位数字。')
    meta['关键词'] = '、'.join(plain(x, 40) for x in items(data.get('keywords', []), 15))
    for k, value in meta.items():
        if missing(value):
            pending.append('补核' + META.get(k, k))
            meta[k] = value or '待核'
    doc = Document()
    font(doc.styles['Normal'], 12)
    doc.styles['Normal'].paragraph_format.line_spacing = 1.5
    for n in range(1, 4):
        font(doc.styles[f'Heading {n}'], 18 - 2*n, '黑体', True)
    element(doc.settings.element, 'updateFields', val='true')
    configure_section(doc.sections[0])
    doc.core_properties.title = meta['title']

    def section(fmt=None, start=None):
        sec = doc.add_section()
        sec.footer.is_linked_to_previous = False
        # add_section clones sectPr. Inherited restart markers add phantom odd pages.
        for old in sec._sectPr.findall(qn('w:pgNumType')):
            sec._sectPr.remove(old)
        if fmt:
            node = element(sec._sectPr, 'pgNumType', fmt=fmt)
            if start:
                node.set(qn('w:start'), '1')
            p = sec.footer.paragraphs[0]
            p.alignment = 1
            add_field(p, 'PAGE', '1')

    def cover(simple=False):
        p = doc.add_paragraph()
        p.alignment = 2
        font(p.add_run('内部草稿    密级  ' + meta['classification']), 14, '黑体')
        if not simple:
            for k in ['project_code', 'archive_no', 'report_no']:
                doc.add_paragraph(META[k] + '    ' + meta[k])
            add_field(doc.add_paragraph('总页数    '), 'NUMPAGES', '待更新')
        centered(doc, '科 技 报 告', 36, 62 if not simple else 120, '黑体')
        centered(doc, meta['title'], 22, 24, '黑体')
        if not meta['title'].endswith(kind):
            centered(doc, kind, 15, 8)
        centered(doc, meta['organization'], 16, 75, '黑体')
        centered(doc, meta['date'], 16, 6, '黑体')

    cover()
    section('upperRoman')
    centered(doc, '辑 要 页', 14, family='黑体')
    table(doc, [['报告类型', kind]] + [[META.get(k, k), v] for k, v in meta.items()], False)
    section()
    cover(True)
    section('upperRoman')
    for title, code in [('目 次', r'TOC \o "1-3" \h \z \u'), ('插图清单', r'TOC \h \c "图"'), ('附表清单', r'TOC \h \c "表"')]:
        centered(doc, title, 15, 12, '黑体').paragraph_format.keep_with_next = True
        add_field(doc.add_paragraph(), code, '请更新域')
    section('decimal', True)
    counts = {'表': 0, '图': 0}

    def caption(label, text):
        check(sum(counts.values()) < 60, '请将图表按章节拆分处理。')
        counts[label] += 1
        index = counts[label]
        key = str(sum(counts.values()))
        bookmark = 'Object' + key
        ref = doc.add_paragraph('参见' + label)
        ref.paragraph_format.keep_with_next = True
        add_field(ref, 'REF ' + bookmark, str(index))
        ref.add_run('。')
        p = centered(doc, label + ' ')
        p.paragraph_format.keep_with_next = label == '表'
        element(p._p, 'bookmarkStart', id=key, name=bookmark)
        add_field(p, f'SEQ {label} \\* ARABIC', str(index))
        element(p._p, 'bookmarkEnd', id=key)
        p.add_run('  ' + plain(text, 150))
        return ref

    numbers = [0, 0, 0]
    depth = 0
    cells = 0
    inserted = 0
    for part in items(data.get('sections', [])):
        level = part['level']
        check(type(level) is int and 1 <= level <= min(depth+1, 3), '请从一级标题开始，章节不得跳级。')
        depth = level
        numbers[level-1:] = [numbers[level-1]+1] + [0]*(3-level)
        title = plain(part['title'], 150)
        check(title)
        doc.add_heading('.'.join(map(str, numbers[:level])) + '  ' + title, level)
        paragraphs = [plain(v, 5000) for v in items(part.get('paragraphs', []))]
        bullets = [plain(v, 1000) for v in items(part.get('bullets', []))]
        if not any(not missing(v) for v in paragraphs + bullets):
            doc.add_paragraph('待核补正文')
            pending.append('补第 ' + str(numbers[0]) + ' 章正文')
        for value in filter(None, paragraphs):
            doc.add_paragraph(value).paragraph_format.first_line_indent = Pt(24)
        for value in filter(None, bullets):
            doc.add_paragraph(value, style='List Bullet')
        for figure in items(part.get('figures', []), 20):
            name = manifest_dir / plain(figure.get('path', ''))
            number = counts['图']+1
            before = len(doc.paragraphs)
            if name in allowed:
                inserted += 1
                check(inserted <= 12, '每份报告至多嵌入 12 张插图。')
            if not illustration(doc, name, allowed, figure.get('width_cm', 13)):
                centered(doc, f'〔待补图 {number} · 需获准的脱敏原图〕', 11).paragraph_format.keep_with_next = True
                pending.append(f'补图 {number}，核实原图及使用权限')
            ref = caption('图', figure['caption'])
            doc.paragraphs[before]._p.addprevious(ref._p)
        for t in items(part.get('tables', []), 20):
            caption('表', t['caption'])
            check(t['headers'] and t['rows'])
            cells += len(t['headers']) * (len(t['rows']) + 1)
            check(cells <= 3000, '正文表格累计超出 3000 格，请改为摘要表。')
            table(doc, [items(t['headers'], 8)] + items(t['rows']))
    check(depth, '请至少提供一章正文。')
    doc.add_heading(f'{numbers[0]+1}  结论与证据', 1)
    doc.add_paragraph('以下按材料登记，源码、运行测试和业务验收分开核实。状态需回原件确认。')
    rows = [['序号', '结论或功能', '证据类型', '来源定位', '材料所载状态']]
    for n, e in enumerate(items(data.get('evidence', [])), 1):
        row = [plain(v) for v in [e.get('claim') or e.get('title', ''), e.get('type', ''),
                                 e.get('source') or e.get('path', ''), e.get('status', '')]]
        source_only = re.search(r'源代?码|代码|静态|source|code', row[1], re.I)
        promotion = source_only and re.search(r'验收|运行|实测|测试通过|上线|accept', row[-1], re.I)
        if any(missing(v) for v in row) or promotion:
            row[-1] = '待核'
        if '待' in row[-1]:
            pending.append(f'补核证据 {n} 的结论、类型、来源或状态')
        if promotion:
            pending.append(f'证据 {n} 仅有代码依据，请另附实测或验收记录')
        rows.append([str(n)] + row)
    if len(rows) > 1:
        caption('表', '结论与证据对应关系')
        table(doc, rows)
    else:
        doc.add_paragraph('待核 · 尚未提供证据清单。')
        pending.append('补结论与证据清单')
    return doc


def main():
    parser = Parser(allow_abbrev=False)
    parser.add_argument('manifest')
    parser.add_argument('--out-dir', required=True)
    parser.add_argument('--image', action='append', default=[])
    args = parser.parse_args()
    name = args.out_dir
    check(Path(name).name == name and name not in ('', '..') and not re.search(r'[\\/:]', name)
          and not Path(name).is_reserved() and name.isprintable() and not name.endswith(('.', ' ')),
          '请使用当前工作区内未占用的新目录名。')
    out = Path(name)
    check(not out.exists(), '目录已存在，请换新目录名。')
    data = json.loads(read(args.manifest, 500000).decode('utf-8-sig'), object_pairs_hook=unique)
    allowed = {sources['local_file'](p)[0] for p in items(args.image, 12)}
    pending = []
    doc = build_document(data, Path(args.manifest).parent, allowed, pending)
    notes = ['# 待核清单', '', '当前为内部草稿。请核对密级、来源、版本与签审信息。', '']
    notes += ['- ' + item for item in pending]
    notes += ['', '在 Word 全选并按 F9，检查页码、目录、题注、交叉引用及缺图。WPS 请单独更新并复查分页。']
    buf = BytesIO()
    doc.save(buf)
    out.mkdir()
    report, todo = out/'科技报告.docx', out/'待核清单.md'
    try:
        report.write_bytes(buf.getvalue())
        todo.write_text('\n'.join(notes)+'\n', encoding='utf8')
    except BaseException:
        report.unlink(missing_ok=True)
        todo.unlink(missing_ok=True)
        out.rmdir()
        raise
    print(f'已生成科技报告草稿，另有 {len(pending)} 项待核。')


if __name__ == '__main__':
    try:
        main()
    except Guidance as error:
        sys.exit(str(error))
    except Exception:
        sys.exit('未能生成。请检查清单格式、图表、文件授权及新目录名。')
