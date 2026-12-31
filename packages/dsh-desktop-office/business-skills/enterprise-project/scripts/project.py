"""Reopen authorized sources and build a local, immutable research snapshot."""
from hashlib import sha256
import json
from html import escape
from io import BytesIO
from pathlib import Path
import re
import runpy
import sys
from zipfile import ZipFile

from docx import Document
from docx.shared import Cm, Pt
from lxml import etree
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill

ROOT = Path(__file__).resolve().parents[2]
audit = runpy.run_path(str(ROOT/'enterprise-audit/scripts/audit.py'))
report = runpy.run_path(str(ROOT/'enterprise-experiment/scripts/report.py'))
api, source = report['api'], audit['S']['local_file']
slides = runpy.run_path(str(Path(__file__).with_name('slides.py')))
HEAD = ['编号', '来源', '作者', '题名', '刊名', '年份', '卷', '期', '页码或文章号', '版本 SHA-256']
BAD = '题录格式有误。请保留原模板的编号、来源及版本，按列填入纯文本，不使用公式或外链。'


class Problem(ValueError):
    pass


def check(ok, reason=BAD):
    if not ok:
        raise Problem(reason)


def package(path, suffix):
    file = source(path)[0]
    check(file.suffix.lower() == suffix, '请核对文件类型。')
    data = file.read_bytes()
    limit = 64 << 20 if suffix == '.docx' else 16 << 20
    with ZipFile(BytesIO(data)) as z:
        check(len(z.namelist()) <= 800 and len(set(z.namelist())) == len(z.namelist())
              and sum(item.file_size for item in z.infolist()) <= limit)
        for name in z.namelist():
            check(not re.search('externalLinks|embeddings/|activeX|connections.xml|macrosheet|vbaProject|[.]bin$', name, re.I))
            if not name.lower().endswith(('.rels', '.xml')):
                continue
            raw = z.read(name)
            check(not re.search(b'<!DOCTYPE|<!ENTITY', raw.replace(b'\0', b'')))
            if name.lower().endswith('.rels'):
                root = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True))
                check(all(x.get('TargetMode', 'Internal') == 'Internal' for x in root))
    return data


def bind_draft(path, entries, data):
    package(path, '.docx')
    body = audit['read_docx'](path)
    errors, manual, passed = audit['inspect'](body, entries)
    check(not errors and passed, '稿件编号或引文无法对应。请先运行论文引用核查，使用配套的助手初稿。')
    texts = [audit['visible'](p) for p in body if p.tag == audit['W']+'p']
    if data:
        stamps = [line for line in texts if line.startswith('表 1 与图 1　')]
        check(len(stamps)==1 and stamps[0].endswith('SHA-256  '+data['digest']),
              '缺少原表摘要或与稿件版本不一致，请复算并刷新论文，或不选稿件。')
    ids = [part.split(' · ')[-1] for line in texts[texts.index('参考材料与原文核对')+3::3]
           for part in line.split('　')]
    lookup = {r['id']: r for r in entries}
    return [lookup[k] for k in ids], f'{len(passed)} 处引句一致，{len(manual)} 项需人工核查'


def read_refs(path, rows):
    book = load_workbook(BytesIO(package(path, '.xlsx')), keep_links=False)
    ws = book.active
    check(len(book.sheetnames) == 1 and ws.sheet_state == 'visible' and ws.max_row == len(rows)+1
          and ws.max_column == len(HEAD) and [c.value for c in ws[1]] == HEAD)
    check(not any(d.hidden for dims in [ws.row_dimensions, ws.column_dimensions] for d in dims.values()))
    for row, cells in zip(rows, ws.iter_rows(min_row=2)):
        check(all(c.data_type in ('s', 'n', 'inlineStr') and not c.hyperlink for c in cells))
        values = [str(c.value).strip() if c.value is not None else '' for c in cells]
        check(values[:2] == row[:2] and values[-1] == row[-1])
        row[2:-1] = values[2:-1]
        check(all(len(v) <= 300 and v.isprintable() and not v.startswith(('=', '+', '-', '@')) for v in row[2:-1]))
        check(not row[5] or re.fullmatch(r'[1-9]\d{3}', row[5]), '年份请填写四位数字或留空。')


def bibliography(folder, rows):
    book, doc = Workbook(), Document()
    ws = book.active
    ws.title, ws.freeze_panes = '期刊题录', 'C2'
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 'landscape', 1, 1
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    for i, row in enumerate([HEAD, *rows], 1):
        ws.row_dimensions[i].height = 32 if i == 1 else 50
        for j, text in enumerate(row, 1):
            c = ws.cell(i, j, text)
            c.data_type, c.number_format = 's', '@'
            c.alignment = Alignment(wrap_text=True, vertical='center')
            c.font = Font(name='Arial', color='FFFFFF' if i == 1 else '17304B', bold=i == 1)
            shade = '17304B' if i == 1 else 'E4F2F2' if j in (1,2,10) else 'FFF4DA' if not text else 'FFFFFF'
            c.fill = PatternFill('solid', fgColor=shade)
            ws.column_dimensions[c.column_letter].width = [9, 30, 20, 36, 22, 10, 9, 9, 17, 28][j-1]
    book.save(folder/'题录补录.xlsx')
    doc.add_heading('参考文献', 0)
    doc.add_paragraph('期刊顺序编码草稿  /  请按原刊复核出版信息。缺项或非期刊来源须人工补正。')
    for row in rows:
        author, title, journal, year, volume, issue, pages = [v or '〔待补'+k+'〕' for k,v in zip(HEAD[2:-1],row[2:-1])]
        kind = '[J]' if row[4] else '〔待核类型〕'
        text = f'[{row[0]}] {author}. {title}{kind}. {journal}, {year}, {volume}({issue}): {pages}.'
        p = doc.add_paragraph(text)
        p.paragraph_format.left_indent, p.paragraph_format.first_line_indent = Cm(0.9), Cm(-0.9)
        p.paragraph_format.space_after, p.paragraph_format.line_spacing = Pt(10), 1.3
        p.paragraph_format.keep_together = True
    doc.save(folder/'参考文献.docx')


def home(folder, a, rows, entries, status, data):
    missing = sum(any(not v for v in r[2:-1]) for r in rows)
    todo = [f'在「题录补录.xlsx」补齐 {missing} 条题录的浅黄色字段，保留蓝色列。' if missing else '按原刊核对作者、出版信息与编号。']
    if not a.draft:
        todo.append('用论文写作助手生成初稿，再带回稿件核查引用编号。')
    if data and data['pending']:
        todo.append(f"在试验数据分析中复查 {len(data['pending'])} 行未纳入的数据。")
    todo.append('投影前复核「科研汇报.pptx」的原文语境、计量单位及适用范围。')
    cards = []
    for row in rows:
        locations = '、'.join(dict.fromkeys(r['loc'] for r in entries if r['path']==row[1]))
        gaps = '、'.join(k for k,x in zip(HEAD[2:-1],row[2:-1]) if not x)
        badge = '待补 ' + gaps if gaps else '待作者复核'
        original = next(r['original'] for r in entries if r['path'] == row[1])
        label = original + ' / 校对稿 ' + row[1] if original != row[1] else original
        cards.append(f'<article><b>[{row[0]}]　{escape(row[3] or original)}</b><p>{escape(label)} · {escape(locations)}</p><small>{badge}</small></article>')
    stats = data['counts'] if data else '未选试验表，仅整理文献'
    html = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{escape(a.title)} · 科研项目工作台</title><style>
body{{margin:auto;padding:4% 5%;max-width:1040px;background:#f2f6f8;color:#17304b;font:16px/1.65 "Microsoft YaHei","Noto Sans CJK SC",sans-serif;overflow-wrap:anywhere}}
header,section,aside{{padding:20px 26px;border-radius:12px;background:white;margin-bottom:20px}}
header{{color:white;background:#17304b;border-left:7px solid #18aea6}} h1{{font-size:28px;margin:8px 0}} h2{{font-size:19px;margin:0 0 12px}}
main{{display:grid;grid-template-columns:3fr 2fr;gap:20px;align-items:start}} b{{color:#006861}} small{{color:#89450a}} aside{{background:#e1f3ef}}
article{{padding:14px 0;border-top:1px solid #dce5e9}} p{{margin:6px 0;color:#435b70}} li{{margin-bottom:10px}} ol{{padding-left:22px}}
@media(max-width:750px){{main{{display:block}}}} @media print{{article,aside{{break-inside:avoid}} header{{color:#17304b;background:white}}}}
</style><header>科研项目工作台　 /　 本地快照<h1>{escape(a.title)}</h1>
{len(rows)} 份原件　 ·　 {len(entries)} 条引文已回查　 ·　 {missing} 条题录待补</header>
<main><div><section><h2>项目材料</h2><b>论文　{escape(a.draft or '未选稿件')}</b><p>{status}</p>
<b>试验　{escape(a.data or '未选原表')}</b><p>{escape(stats)}</p></section>
<section><h2>参考文献.docx　 /　 原文定位</h2>{''.join(cards)}</section></div>
<div><aside><h2>接下来做什么</h2><ol>{''.join('<li>'+t+'</li>' for t in todo)}</ol></aside>
<section><h2>刷新工作台</h2><p>在 DSH 选择「科研项目工作台」，指定原证据、题录和本次材料，保存到新目录。</p>
<b>证据　{escape(a.path)}</b><p>本页不会自动更新。知识库内容仅在已授权知识窗核对。成果须按原密级保管。</p></section></div></main></html>"""
    (folder/'项目首页.html').write_text(html, encoding='utf8')


def main():
    p = api['ArgumentParser'](allow_abbrev=False)
    api['add_arguments'](p)
    for name in ['draft', 'data', 'refs']:
        p.add_argument('--'+name)
    p.add_argument('--title', default='科研项目')
    p.add_argument('--out-dir', default='工作台')
    a = p.parse_args()
    folder = Path(a.out_dir)
    check(re.fullmatch(r'[\w -]{1,64}', a.out_dir) and a.out_dir.strip() == a.out_dir and not folder.is_reserved()
          and not folder.exists() and not folder.is_symlink(), '请在工作区使用未占用的新目录名，仅用文字、数字、空格、下划线或短横线。')
    check(a.title.strip() and a.title.isprintable() and len(a.title)<=60, '请提供 1 至 60 字的单行项目名。')
    entries = audit['E']['verify'](a.path)
    check(entries, '请在文献对比中提供全文并选取引句。')
    data, status = None, '按证据顺序编号，尚未与 Word 稿核对'
    options = {k:v for k,v in vars(a).items() if k not in ('path','title','draft','data','refs','out_dir')}
    if a.data:
        file = source(a.data)[0]
        if file.suffix.lower() == '.xlsx':
            package(a.data, '.xlsx')
        digest = sha256(file.read_bytes()).hexdigest()
        data = report['summary'](api['analyze'](a.data, **options))
        check(len(data['label']) <= 12, '单位名称较长，请核实并使用规范缩写。')
        check(digest == sha256(file.read_bytes()).hexdigest(), '试验表已变化，请重新读取。')
        data['digest'] = digest
    else:
        check(not any(options.values()), '请指定试验原表。')
    if a.draft:
        entries, status = bind_draft(a.draft, entries, data)
    sources = dict.fromkeys((r['path'],r['sha256']) for r in entries)
    for name,digest in sources:
        original = name
        if name.lower().endswith('.ocr.json'):
            raw = source(name)[0].read_bytes()
            check(sha256(raw).hexdigest()==digest,'扫描校对稿版本已变化，请重新生成证据。')
            original = json.loads(raw.decode('utf-8-sig'))['source']
        for row in entries:
            if row['path']==name:
                row['original'] = original
    rows = [[str(i),name,*(['']*7),digest] for i,(name,digest) in enumerate(sources,1)]
    if a.refs:
        read_refs(a.refs, rows)
    folder.mkdir()
    try:
        bibliography(folder, rows)
        slides['build'](folder/'科研汇报.pptx', a.title, rows, entries, data)
        home(folder, a, rows, entries, status, data)
    except BaseException:
        for name in ('题录补录.xlsx','参考文献.docx','科研汇报.pptx','项目首页.html'):
            (folder/name).unlink(missing_ok=True)
        folder.rmdir()
        raise
    print(f'已生成工作台。{len(rows)} 份原件，{len(entries)} 条引文已回查。')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.stderr.reconfigure(encoding='utf8')
    try:
        main()
    except Problem as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit('请检查工作区权限、文献版本、安装资源和输入格式。请用原始题录表和静态试验表。')
