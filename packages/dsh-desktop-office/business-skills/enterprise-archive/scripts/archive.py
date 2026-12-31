"""Review explicitly selected records. Never enumerate or move files."""
import argparse
from collections import defaultdict, Counter
from io import BytesIO
from pathlib import Path
import re
import runpy
import sys
from unicodedata import normalize

from docx import Document
from docx.shared import Cm, Pt, RGBColor
from docx.oxml.ns import qn
from openpyxl import Workbook

ledger = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'enterprise-secretary/scripts/ledger.py'))
Invalid, require = ledger['Invalid'], ledger['require']
HEAD = ['编号', '材料名称', '版本', '页数', '密级', '签审依据', '出处']
WIDTH = [15, 28, 13, 9, 14, 26, 30]
SIDES = ['应交', '实有']
LIMIT = '仅核对登记内容。实物、权限、密级、签章、档号与保管期限须由责任人员核实。未执行移交。'


def missing(value):
    text = re.sub(r'\s+', '', normalize('NFKC', value))
    compact = ''.join(c for c in text if c.isalnum()).casefold()
    return (not compact or compact in {'无','暂无','无记录','空白','空','不适用','未录入','未登记','暂缺',
                                      '待','待完善','待录入','待审核','tbd','na','none','null','unknown'}
            or re.fullmatch(r'x{2,}', compact)
            or re.search(r'待[填核补定查]|待确认|未确认|未填|未提供|未明确|未确定|无依据|未知|不详|请填写', compact)
            or '<<' in text or text.startswith('×'))


def sheet(book, title, labels, rows, widths):
    ws = ledger['write_sheet'](book, title, labels, rows, widths)
    for n, row in enumerate(rows, 2):
        lines = max((2*len(str(v))+w-1)//w for v, w in zip(row, widths))
        ws.row_dimensions[n].height = min(395, max(36, lines*17+8))
    return ws


def guide(book):
    sheet(book, '填写说明', ['先做什么', '填写与复核'], [
        ['1　每项一行', '应交按要求登记，实有按收件登记。编号是两表共同的材料标识，用文本保留前导零。'],
        ['2　记录来源', '版本与密级照原件，页数为正整数。应交写签审要求，实有写签审记录编号或位置。出处写清单名、行号或页段。'],
        ['3　逐项处理', '两表分别填，不要用空行代替缺件。重号保留各行，未知项留空。禁止公式、合并格和外部链接。'],
        ['4　再核', '最多每表 2000 行，单格 500 字以内。回到原登记表修正，另选新目录复核。' + LIMIT]
    ], [22, 84])


def checks(expected, actual):
    flags = []
    if not expected:
        flags.append('额外登记，核对范围')
    if not actual:
        flags.append('缺件，补登记或收件')
    if max(len(expected), len(actual)) > 1:
        flags.append('编号重复，不自动配对')
    if len(expected) == len(actual) == 1:
        a, b = expected[0][1], actual[0][1]
        diff = [HEAD[i] for i in range(1, 5) if a[i] != b[i] and not (missing(a[i]) or missing(b[i]))]
        if diff:
            flags.append('、'.join(diff)+'不同，请查原件')
    return flags


def archive(book, path):
    tables = ledger['read'](path, {side: HEAD for side in SIDES}, ['填写说明'])
    indexed = defaultdict(lambda: [[], []])
    rows, counts = [], Counter()
    for i, side in enumerate(SIDES):
        for n, record in tables[side]:
            key = record[0] if not missing(record[0]) else (side, n)
            indexed[key][i].append((n, record))
    require(indexed, '两表都没有登记，先填入材料与出处。')
    for key, (a, b) in indexed.items():
        shared = checks(a, b) if isinstance(key, str) else ['补编号后再配对']
        alerts = set(shared)
        for side, entries in zip(SIDES, (a, b)):
            for n, row in entries:
                flags = shared.copy()
                absent = [HEAD[k] for k, value in enumerate(row) if missing(value)]
                if absent:
                    flags.append('补核'+'、'.join(absent))
                if row[3] and not re.fullmatch('[1-9][0-9]*', row[3]):
                    flags.append('页数须为正整数')
                if side == '实有' and row[5] and (re.search('未|待|缺|暂无|无签|无记录|拒绝|退回|不通过|免签', row[5])
                        or not re.search(r'\d|第[一二三四五六七八九十]+[页行段]', row[5])):
                    flags.append('签审依据待补定位')
                alerts.update(flags)
                rows.append([row[0], '待核' if flags else '待验原件', f'{side}第{n}行',
                             '；'.join(flags) or '对照原件与签审记录', *row[1:]])
        counts.update(alerts)
    rows.sort(key=lambda row: row[1] != '待核')
    sheet(book, '逐项核对', ['编号', '状态', '登记位置', '差异与下一步', *HEAD[1:]], rows,
          [15, 13, 15, 40, *WIDTH[1:]])
    for side in SIDES:
        sheet(book, side, HEAD, [row for _, row in tables[side]], WIDTH)
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    style = doc.styles['Normal']
    style.font.name = 'Times New Roman'
    style.font.size = Pt(12)
    style.element.rPr.rFonts.set(qn('w:eastAsia'), '宋体')
    title = doc.add_paragraph()
    title.paragraph_format.keep_with_next = True
    run = title.add_run('归档说明（内部核对稿）')
    run.font.size = Pt(18)
    for obj in [run, doc.styles['Heading 1']]:
        obj.font.name = 'Arial'
        obj.font.color.rgb = RGBColor.from_string('000000')
        obj.element.rPr.rFonts.set(qn('w:eastAsia'), '黑体')
    doc.add_paragraph(f'依据所选登记表，应交 {len(tables["应交"])} 行，实有 {len(tables["实有"])} 行。'
                      '按编号对照，空编号逐行单列，重号不自动配对。')
    doc.add_paragraph(LIMIT)
    doc.add_heading('先处理哪些问题', 1)
    for label, total in counts.most_common(8):
        doc.add_paragraph(f'{label}（涉及 {total} 个登记组）', 'List Bullet')
    if not counts:
        doc.add_paragraph('已登记字段未发现明显差异，请逐项查验原件和签审记录。')
    doc.add_heading('补件与复核', 1)
    for key, status, loc, msg, title, *_ in [r for r in rows if r[1]=='待核'][:6]:
        doc.add_paragraph(f'{loc}　{key or "缺编号"}　{title or "缺名称"}　{msg}')
    doc.add_paragraph('正文仅列前六条待核记录。全部条目和原始出处见《归档核对.xlsx》逐项核对页。'
                      '请在原登记表补齐后另存复核，按单位流程另行移交。')
    return doc


FIELDS = '项目编号 项目名称 课题代号 报告编号 题名 密级 编制单位 编制日期 日期 软件全称 简称 版本号 开发完成日期 首次发表日期 技术名称 指标 单位 测量值 样本量 截止日期'.split()
ALIASES = {'软件名称':'软件全称', '软件简称':'简称', '软件版本':'版本号', '版本':'版本号', '软件版本号':'版本号'}
FIELDS_RE = re.compile(r'^('+'|'.join(FIELDS+list(ALIASES))+r')(?: *[:：\t] *|　+)(.*)$')


def compare(book, files):
    require(2 <= len(files) <= 12, '请选择 2 至 12 份已获准的不同正文。')
    sources, seen, facts = [], set(), defaultdict(lambda: defaultdict(list))
    stems = Counter(Path(name).stem.casefold() for name in files)
    number = 0
    for i, name in enumerate(files, 1):
        require(Path(name).suffix.lower() in ('.txt', '.md', '.pdf', '.docx'), '请用文字 PDF、DOCX、TXT 或 MD。')
        doc = ledger['source']['read_source'](name)
        require(doc['sha256'] not in seen, '材料内容重复，请保留一份再核对。')
        seen.add(doc['sha256'])
        code = f'S{i}'
        start = number
        for block in doc['blocks']:
            for line in block['text'].splitlines():
                hit = FIELDS_RE.match(line.strip())
                if not hit:
                    continue
                key, value = hit.groups()
                value = re.sub(r'　\[S\d+ · .+\]$', '', value).strip()
                number += 1
                require(number <= 2000 and len(value) <= 500, '请分批核对，每批最多 2000 条，单项 500 字。')
                facts[ALIASES.get(key,key)][code].append((value,block['loc']))
        notice = '同名材料，先核版本与范围。' if stems[Path(name).stem.casefold()] > 1 else ''
        sources.append([code, name, number-start or '未识别', doc['sha256'],
                        notice + ('；'.join(doc['warnings'][:4]) or '仅显式字段，需回原件核实')])
    summary, detail = [], []
    for label in FIELDS:
        if label not in facts:
            continue
        values, gaps = defaultdict(list), []
        for code, *_ in sources:
            entries = facts[label].get(code, [])
            incomplete = not entries
            for raw, loc in entries or [('', '—')]:
                valid = not (missing(raw) or re.match('冲突|未确认|未识别', raw))
                if valid:
                    if code not in values[raw]:
                        values[raw].append(code)
                else:
                    incomplete = True
                detail.append([label, code, loc, raw, '仅提取' if valid else '未识别或待核'])
            if incomplete:
                gaps.append(code)
        result = ('未识别有效值' if not values else '原值冲突' if len(values)>1
                  else '证据不足' if gaps else '已提取文字相同')
        hint = '请先核实项目、版本和适用范围'
        if label in ('指标','测量值','单位','样本量'):
            hint = '逐项确认工况、指标与单位，不直接合并'
        preview = []
        for value, ids in list(values.items())[:3]:
            source = '、'.join(ids[:3]) + ('等' if len(ids)>3 else '')
            preview.append(source+'　'+(value[:20]+'…' if len(value)>20 else value))
        if len(values)>3:
            preview.append('其余见原值定位')
        summary.append([label, result, '；'.join(preview) or '—', '、'.join(gaps) or '—', hint])
    if not summary:
        summary.append(['无可比字段','未识别有效值','—','全部未识别','请按字段和出处补充明确记录'])
    order = ['原值冲突','证据不足','未识别有效值','已提取文字相同']
    summary.sort(key=lambda row: order.index(row[1]))
    sheet(book,'核对摘要',['字段','字面结果','原值预览 · S 编号见来源','缺失或待核','下一步'],summary,[17,19,43,20,34])
    sheet(book,'原值定位',['字段','材料','位置','原值','状态'],detail,[21,12,18,54,22])
    sheet(book,'来源',['材料','原件','提取数','版本 SHA-256','解析提示（前四项）'],sources,[12,33,14,40,40])


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Invalid('请指定本次登记表，或带 --compare 选择多份正文。')


def main():
    parser = Parser(allow_abbrev=False)
    parser.add_argument('files', nargs='*')
    parser.add_argument('--compare', action='store_true')
    parser.add_argument('--out-dir', required=True)
    args = parser.parse_args()
    out = ledger['output'](args.out_dir)
    book = Workbook()
    book.remove(book.active)
    products = {}
    if args.compare:
        compare(book, args.files)
        name = '跨文档核对.xlsx'
    elif args.files:
        require(len(args.files)==1, '归档时请选择一份已确认的登记表。')
        products['归档说明.docx'] = archive(book, args.files[0])
        name = '归档核对.xlsx'
    else:
        guide(book)
        for side in SIDES:
            sheet(book, side, HEAD, [], WIDTH)
        name = '归档登记.xlsx'
    products[name] = book
    buffers = {}
    for filename, product in products.items():
        buf = BytesIO()
        product.save(buf)
        buffers[filename] = buf.getvalue()
    out.mkdir()
    for filename, raw in buffers.items():
        with (out/filename).open('xb') as stream:
            stream.write(raw)
    print('已生成内部核对材料。请先看差异和出处，再核实原件。')


if __name__ == '__main__':
    try:
        main()
    except Invalid as error:
        sys.exit(str(error))
    except Exception:
        sys.exit('核对未完成，请检查材料格式、权限和新目录，保留原件另选目录重试。')
