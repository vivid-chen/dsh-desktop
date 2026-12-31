"""Offline draft from revalidated local quotations and a single analysis snapshot."""
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import runpy
import sys

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
evidence = runpy.run_path(str(ROOT / 'enterprise-literature/scripts/evidence.py'))
report = runpy.run_path(str(ROOT / 'enterprise-experiment/scripts/report.py'))
api = report['api']
number = report['number']
require = evidence['require']
NAVY, TEAL = '16314C', '00756D'


def tag(element, **attrs):
    node = OxmlElement('w:' + element)
    for key, value in attrs.items():
        node.set(qn('w:' + key), str(value))
    return node


def paragraph(doc, text='', size=11, color=NAVY, bold=False):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(5)
    p.paragraph_format.line_spacing = 1.17
    if bold:
        p.paragraph_format.keep_with_next = True
    run = p.add_run(text)
    run.bold = bold
    run.font.size = Pt(size)
    run.font.color.rgb = RGBColor.from_string(color)
    return p


def cite(p, index, loc):
    link = tag('hyperlink', anchor=f'Source{index}')
    run = tag('r')
    fmt = tag('rPr')
    fmt.extend([tag('color', val=TEAL), tag('sz', val=18)])
    text = tag('t')
    text.text = f' [{index} · {loc}]'
    run.extend([fmt, text])
    link.append(run)
    p._p.append(link)


def plot(d):
    """Numeric row keys refer to the editable table, independent of host fonts."""
    groups = d['groups']
    domain = [r['value'] for r in d['rows'] if r['value'] is not None]
    domain += [g['mean'] + direction * (g['sd'] or 0) for direction in (-1, 1) for g in groups]
    lo, hi = min(domain), max(domain)
    if lo == hi:
        width = abs(lo)*.1 or 1
        lo, hi = lo-width, hi+width
    def x(v):
        return 145 + 960*(v-lo)/(hi-lo)
    bottom = 20 + 49*len(groups)
    img = Image.new('RGB', (1240, bottom+60), 'white')
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=24)
    for i in range(5):
        pos = 145+240*i
        draw.line((pos, 10, pos, bottom), '#C4D5DE', 2)
        draw.text((pos, bottom+24), number(lo+(hi-lo)*i/4), font=font, fill='#'+NAVY, anchor='mm')
    for i, g in enumerate(groups):
        y = 44+49*i
        draw.text((50, y), str(i+1), font=font, fill='#'+NAVY, anchor='mm')
        for j, row in enumerate(d['valid'][g['group']]):
            draw.circle((x(row['value']), y+(-13 if j % 2 else 13)), 6, '#'+TEAL)
        m, s = g['mean'], g['sd']
        if s:
            a, b = x(m-s), x(m+s)
            draw.line((a,y,b,y), '#'+NAVY, 4)
            for pos in (a,b):
                draw.line((pos,y-7,pos,y+7), '#'+NAVY, 3)
        draw.rectangle((x(m)-7,y-7,x(m)+7,y+7), '#'+NAVY)
    buf = BytesIO()
    img.save(buf, 'PNG')
    buf.seek(0)
    return buf


def results(doc, d):
    paragraph(doc, '本组试验结果', 14, TEAL, True)
    groups = d['groups']
    means = [g['mean'] for g in groups]
    def rate(g):
        return g['n'] / d['totals'][g['group']]
    least = min(groups, key=rate)
    finding = f"组间均值极差为 {number(max(means)-min(means))} {d['label']}。" if len(groups)>1 else '仅一个组有有效测量，无法比较组间差异。'
    if rate(least)<1:
        finding += f"表 1 中，{least['group']} 组的纳入比例最低（{least['n']}/{d['totals'][least['group']]}）。"
    paragraph(doc, finding+'结果仅描述纳入的测量，不据此推断总体趋势。')
    paragraph(doc, f"表 1　{d['metric']}（{d['label']}）　　{d['counts']}", 10, NAVY, True)
    grid = doc.add_table(rows=0, cols=4)
    grid.autofit = False
    for col, width in zip(grid.columns, (5, 3.5, 3.5, 4)):
        col.width = Cm(width)
    def line(values, i):
        row = grid.add_row()
        if not i:
            row._tr.get_or_add_trPr().append(tag('tblHeader'))
        for j, (cell, value) in enumerate(zip(row.cells, values)):
            cell._tc.get_or_add_tcPr().append(tag('shd', fill=(TEAL if not i else 'EFF5F7' if i%2 else 'F8FAFB')))
            p = cell.paragraphs[0]
            p.alignment = int(j > 0)
            p.paragraph_format.space_after = p.paragraph_format.space_before = Pt(2)
            run = p.add_run(str(value))
            run.font.size = Pt(10)
            run.font.color.rgb = RGBColor.from_string(NAVY if i else 'FFFFFF')
    line(('序号 / 组别', '有效 n / 总数', '均值', '样本标准差'), 0)
    for i, g in enumerate(d['groups'], 1):
        line((f"{i}　{g['group']}", f"{g['n']} / {d['totals'][g['group']]}", number(g['mean']), number(g['sd'])), i)
    if len(d['groups']) <= 12:
        doc.add_picture(plot(d), width=Cm(15.8))
        doc.paragraphs[-1].paragraph_format.keep_with_next = True
        paragraph(doc, f"图 1　各组{d['metric']}（{d['label']}）。纵轴对应表 1 序号。方块为均值，圆点为测量值，横线表示均值 ± 1 个样本标准差。重叠点按表内次数统计。", 9)
    else:
        paragraph(doc, '图 1　分组测量结果见随稿文件「分组对比.svg」。', 10)
    if d['pending']:
        rows = '、'.join(str(r['row']) for r in d['pending'][:15])
        paragraph(doc, f"未纳入的原表行号为 {rows}" + (' 等' if len(d['pending']) > 15 else '') +
                  '。逐行原因见「试验分析.xlsx」记录明细。', 10, '924600')
    if d['warnings']:
        paragraph(doc, '。'.join(d['warnings'][:8]), 9, '924600')


def write(file, title, entries, contrast, d):
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.5)
    sec.top_margin = sec.bottom_margin = Cm(2)
    normal = doc.styles['Normal']
    normal.font.name, normal.font.size = 'Arial', Pt(11)
    normal.element.rPr.rFonts.set(qn('w:eastAsia'), 'Microsoft YaHei')
    sec.header.paragraphs[0].text = '研究初稿    /    作者复核用'
    sec.footer.paragraphs[0]._p.append(tag('fldSimple', instr='PAGE'))
    by_id = {r['id']:r for r in entries}
    sources = {}
    for r in entries:
        sources.setdefault(r['path'], len(sources)+1)
    paragraph(doc, title or (d['metric']+'的分组观察与文献对照' if d else '本地文献对比研究'), 19, NAVY, True)
    abstract = f'本研究对照 {len(sources)} 份材料的原文'
    if d:
        groups = d['groups']
        a, b = [fn(groups, key=lambda g: g['mean']) for fn in (min, max)]
        abstract += f"，并分析 {len(d['rows'])-len(d['pending'])} 次有效测量。"
        if a['mean'] == b['mean']:
            abstract += f"{d['metric']}均值为 {number(a['mean'])} {d['label']}。"
        else:
            abstract += f"{d['metric']}均值在 {a['group']} 组最低（{number(a['mean'])} {d['label']}），在 {b['group']} 组最高（{number(b['mean'])} {d['label']}）。"
    else:
        abstract += '，按研究设计、结论和适用边界整理可回查的论据。'
    if contrast:
        abstract += f'重点考察“{contrast[1]}”与“{contrast[3]}”的可比性。'
    paragraph(doc, '摘要　'+abstract)
    paragraph(doc, '引言与方法', 14, TEAL, True)
    focus = f'“{contrast[1]}”与“{contrast[3]}”' if contrast else '所选材料中的观察结果'
    paragraph(doc, f'研究问题是{focus}能否在相同条件下比较。按原件逐条核对摘句、页段及版本，保留结论的限定条件。')
    if d:
        paragraph(doc, f"从「{d['origin']}」按{d['columns'].get('group','整体')}统计{d['metric']}。n 为有效测量次数，单次测量不估算样本标准差（—）。")
        results(doc, d)
        doc.add_page_break()
    paragraph(doc, '文献结果与适用范围', 14, TEAL, True)
    for name, i in sources.items():
        paragraph(doc, f'{i}　{name}', 11, TEAL, True)
        unique = defaultdict(list)
        for r in entries:
            if r['path'] == name:
                unique[r['loc'],r['quote']].append(r['topic'])
        for (loc, quote), topics in unique.items():
            cite(paragraph(doc, ' / '.join(topics)+'　“'+quote+'”', 10), i, loc)
    paragraph(doc, '讨论与局限', 14, TEAL, True)
    if contrast:
        p = paragraph(doc, '待作者复核　两处表述分别涉及')
        for k in (0,2):
            r = by_id[contrast[k]]
            p.add_run(('和' if k else '')+'“'+contrast[k+1]+'”')
            cite(p, sources[r['path']], r['loc'])
        p.add_run('。若两者的定义或观测时点不同，即使结果方向不同，也不能据此认定结论相互否定。建议统一测量定义后，在匹配条件下复核差异是否保留。')
    else:
        paragraph(doc, '待作者复核　需逐一比较研究对象、观察时点和结果定义，明确哪些结论能在相同条件下复现。')
    if d:
        paragraph(doc, '测量次数不代表独立样本量。上述组均值仅描述纳入记录，不能据此判定显著性、因果关系或对文献的验证。')
    paragraph(doc, '参考材料与原文核对', 14, TEAL, True)
    paragraph(doc, '编号可从正文跳转。文件名用于定位，出版信息与论据适用性须由作者确认。', 9)
    for name, i in sources.items():
        rows = [r for r in entries if r['path'] == name]
        p = paragraph(doc, f'[{i}]  {name}', 10, NAVY, True)
        p._p.insert(1,tag('bookmarkStart', id=i, name=f'Source{i}'))
        p._p.append(tag('bookmarkEnd', id=i))
        paragraph(doc, '　'.join(f"{r['loc']} · {r['id']}" for r in rows), 9)
        paragraph(doc, 'SHA-256  '+rows[0]['sha256'], 8)
    if d:
        paragraph(doc, '表 1 与图 1　'+d['origin']+'　原始表 SHA-256  '+d['digest'], 8)
    doc.save(file)


def main():
    parser = api['ArgumentParser'](description='从本地原件核对引文并撰写初稿。', allow_abbrev=False)
    api['add_arguments'](parser)
    parser.add_argument('--title', default='')
    parser.add_argument('--cite', action='append')
    parser.add_argument('--contrast', nargs=4, metavar=('编号甲','短语甲','编号乙','短语乙'))
    parser.add_argument('--data')
    parser.add_argument('--out-dir', default='论文初稿')
    opts = vars(parser.parse_args())
    book, title, ids, contrast, data, out = (opts.pop(k) for k in ('path','title','cite','contrast','data','out_dir'))
    folder = Path(out)
    require(not folder.anchor and len(folder.parts)==1 and folder.name!='..' and ':' not in out and
            not folder.exists(), '请使用工作区内未占用的新目录名，保留原有成果。')
    def plain(value):
        return value.isprintable() and not re.search(r'[\[\]【】]|://|doi\s*:|10\.\d{4,}/',value,re.I)
    require(plain(title) and len(title)<=100, '请使用不含引用、链接或换行的简短标题。')
    entries = evidence['verify'](book, ids)
    require(entries, '尚无可引用的原句，请用全文重新生成证据。')
    if contrast:
        for i in (0,2):
            term = contrast[i+1]
            require(plain(term) and 2<=len(term)<=36 and any(r['id']==contrast[i] and term in r['quote'] for r in entries),
                    '比较短语必须取自所选编号的原句，请核对编号和用词。')
    d = None
    if data:
        file = api['local'](data)
        digest = sha256(file.read_bytes()).hexdigest()
        d = report['summary'](api['analyze'](data, **opts))
        require(sha256(file.read_bytes()).hexdigest()==digest, '读取时数据发生变化，请重新生成。')
        d['digest'] = digest
    else:
        require(not any(opts.values()), '请用 --data 指定待分析的试验原表。')
    files = [folder / name for name in ('论文初稿.docx', '试验分析.xlsx', '分组对比.svg', '分析简报.md')]
    folder.mkdir()
    try:
        if d:
            report['workbook'](files[1], d)
            files[2].write_text(report['svg'](d), encoding='utf8')
            files[3].write_text(report['brief'](d), encoding='utf8')
        write(files[0], title, entries, contrast, d)
    except BaseException:
        for file in files:
            file.unlink(missing_ok=True)
        folder.rmdir()
        raise
    print(f'已重验 {len(entries)} 条引文，生成论文初稿。', d['counts'] if d else '未使用试验数据。')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.stderr.reconfigure(encoding='utf8')
    try:
        main()
    except ValueError as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit('无法完成论文。请检查原件、目录权限与安装级资源。')
