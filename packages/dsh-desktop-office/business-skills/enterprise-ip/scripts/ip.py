"""Draft local documents from explicitly selected, labelled facts; never file applications."""
import argparse
from datetime import date
from html import escape
from pathlib import Path
import re
import runpy
import sys

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor


SOFTWARE = {
    '软件标识与权属线索': ('软件全称', '简称', '版本号', '著作权人', '开发完成日期', '首次发表日期'),
    '用途与使用环境': ('主要功能', '运行环境'),
    '模块与操作说明': ('模块清单', '操作步骤', '测试记录'),
}
PATENT = {
    '技术主题': ('技术名称', '技术领域', '发明人'),
    '问题与原有做法': ('技术问题', '原有做法'),
    '实现过程': ('方案步骤', '实施例'),
    '效果与证据': ('试验依据', '实测效果'),
    '待验证的设想与配图': ('设想', '附图说明'),
}
ALIASES = {'软件名称': '软件全称', '软件简称': '简称', '版本': '版本号', '软件版本': '版本号',
           '软件版本号': '版本号', '功能模块': '模块清单', '完成日期': '开发完成日期',
           '技术方案': '方案步骤', '背景技术': '原有做法', '预期效果': '设想', '拟验证': '设想'}
SINGLE = {*SOFTWARE['软件标识与权属线索'], '模块清单', '技术名称', '发明人'}
PLACEHOLDER = re.compile(r'^(待核|待定|待补|待填|未知|未提供|未确认|暂无|无资料|无依据|不详|不确定|未核|缺失|[?？—_-]+|<<|TBD|N/A)', re.I)
TIPS = {
    '著作权人': '请向权属管理人员核对，不从作者、开发者或单位名称推定。',
    '发明人': '由项目负责人核对贡献记录，不从署名推定。',
    '模块清单': '核对同版本菜单和手册范围。',
    '首次发表日期': '请核实发表状态，未发表不要填推测日期。',
    '测试记录': '补实际测试版本、步骤与结果，不把源码存在写成运行通过。',
    '附图说明': '列出图号、部件标号与对应方案步骤，另核实图件授权。',
    '试验依据': '补对照条件、指标、单位和证据位置。',
    '实测效果': '只记录有依据的观察，预期结果列为设想。',
    '实施例': '补具体条件、输入、实现步骤和可观察结果。',
}
LIMIT = '仅整理材料中的说法。身份、权属与日期均待核实，不作法律判断，不用于直接提交。'


class Invalid(ValueError):
    pass


def md(value):
    return re.sub(r'([\\|*_~' + chr(96) + r'\[\]])', r'\\\1', escape(' '.join(value.split())))


def collect(files, sections):
    api = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'enterprise-literature/scripts/sources.py'))
    facts = {key: [] for fields in sections.values() for key in fields}
    sources, seen, total = [], set(), 0
    for index, file in enumerate(files, 1):
        if Path(file).suffix.lower() not in {'.txt', '.md', '.pdf', '.docx'}:
            raise Invalid(f'材料 {index} 请另存为 UTF-8 TXT、MD、文字 PDF 或定稿 DOCX。')
        try:
            doc = api['read_source'](file)
        except ValueError as e:
            raise Invalid(f'材料 {index} 读取失败。{e}') from None
        digest = doc['sha256']
        if digest in seen:
            raise Invalid(f'材料 {index} 与之前内容相同，请去重后重新生成。')
        seen.add(digest)
        sources.append(f'- S{index}　{md(doc["path"])}　SHA-256 {digest}')
        notes = doc['warnings']
        sources.extend('  - '+md(note) for note in notes[:12])
        if len(notes) > 12:
            sources.append('  - 另有未显示的解析提示，须逐页人工核对。')
        count = 0
        for block in doc['blocks']:
            for line in block['text'].splitlines():
                parts = re.split(r'[:：\t]', line.strip(), maxsplit=1)
                if len(parts) != 2:
                    continue
                label, value = [s.strip() for s in parts]
                label = ALIASES.get(label, label)
                if label not in facts or not value:
                    continue
                marker = f'S{index} · {block["loc"]}'
                if len(value) > 1200 or not value.isprintable():
                    raise Invalid(f'{marker} 条目过长或有特殊字符。请拆成不超过 1200 字的独立条目。')
                count += 1
                total += len(value)
                if total > 60000 or len(facts[label]) >= 80:
                    raise Invalid('条目超过 6 万字或某项超过 80 条，请分批处理。')
                facts[label].append((value, marker, index))
        if not count:
            sources.append('  - 未识别标注字段，请对照提纲整理，不能据此判断材料缺失。')
    return facts, sources


def unsupported(value):
    text = re.sub(r'\s+', '', value)
    # A measured shortfall is not a projection. A separate forecast still counts.
    text = re.sub(r'(?:未|没有)(?:观察到|达到|实现|见到|见)(?:所)?预期', '', text)
    return re.search(r'预计|预期|预估|预测|推测|估计|期望|有望|可望|计划|打算|设想|目标|(?<!模)拟|'
                     r'未验证|未实测|尚未|待确认|待验证|待补|待测|待核|待定|未做|暂缺|尚无|暂无|^无[。！]?$|'
                     r'未(?:提供|开展|进行|记录|试验|测试|留存|取得|完成)|'
                     r'(?:无|没有|缺少|缺乏).{0,10}(?:记录|依据|试验|实验|实测|数据|报告|证据|证明)', text)


def assess(facts):
    issues, dates = {}, {}
    for label, rows in facts.items():
        if not rows:
            issues[label] = '待补。'+TIPS.get(label, '请补充材料与出处。')
            continue
        values = {v for v, _, _ in rows}
        if label == '模块清单':
            values = {tuple(sorted(x.strip() for x in re.split('[、，,；;]', v))) for v in values}
        if label in SINGLE and len(values) > 1:
            issues[label] = '冲突，请核对各来源及适用版本。'
        elif any(PLACEHOLDER.match(v) for v, _, _ in rows):
            issues[label] = '待核，存在占位或未经确认的材料。'
        elif label == '试验依据' and any(unsupported(v) for v in values):
            issues[label] = '待核，请补充已核实的试验依据。'
        elif label == '实测效果' and any(unsupported(v) for v in values):
            issues[label] = '待核，含预测或未验证措辞，请分开记录实测结果与设想。'
        elif label.endswith('日期') and not (label == '首次发表日期' and rows[0][0] == '未发表'):
            try:
                dates[label] = date.fromisoformat(rows[0][0])
            except ValueError:
                issues[label] = '待核，请核对日期，建议 YYYY-MM-DD。'
    if len(dates) == 2 and dates['首次发表日期'] < dates['开发完成日期']:
        issues['首次发表日期'] = '早于开发完成日期，请核对两个事件的版本和日期。'
    if facts.get('实测效果'):
        refs = facts['试验依据']
        if ('试验依据' in issues or ('技术名称' in issues and facts['技术名称']) or
                any(sum(item[2] == i for item in refs) != 1 for _, _, i in facts['实测效果'])):
            issues['实测效果'] = '待核，仅在同一材料有一条明确试验依据时列为候选，不能跨文件拼接。'
    return issues


def create_doc(title, sections, facts, issues):
    doc = Document()
    page = doc.sections[0]
    page.page_width, page.page_height = Cm(21), Cm(29.7)
    page.left_margin = page.right_margin = page.top_margin = page.bottom_margin = Cm(2.4)
    for name, size, chinese in [('Normal', 11, '宋体'), ('Heading 1', 14, '黑体')]:
        style = doc.styles[name]
        style.font.name = 'Times New Roman'
        style.font.color.rgb = RGBColor.from_string('172D43')
        style.font.size = Pt(size)
        style.element.rPr.rFonts.set(qn('w:eastAsia'), chinese)
        fmt = style.paragraph_format
        fmt.line_spacing = 1.2
        fmt.space_before = Pt(7 if name != 'Normal' else 0)
        fmt.space_after = Pt(5)
    page.header.paragraphs[0].add_run('内部复核稿　/　' + title)
    page.footer.paragraphs[0].add_run('材料编号与原件版本详见同目录《材料核对》。')
    doc.add_paragraph().add_run(title).font.size = Pt(19)
    doc.add_paragraph(LIMIT)
    if issues:
        doc.add_paragraph('请先核对　' + '、'.join(issues))
    for heading, labels in sections.items():
        doc.add_heading(heading, 1)
        for label in labels:
            if label in issues:
                doc.add_paragraph(label+'　'+issues[label])
                continue
            caption = label + ('（候选，待核）' if label in {'发明人', '著作权人', '试验依据', '实测效果'} else '')
            grouped = {}
            for idx, (value, source, _) in enumerate(facts[label]):
                # Repeated steps may be deliberate. Keep their sequence.
                key = idx if label in ('方案步骤', '操作步骤') else value
                grouped.setdefault(key, [value, []])[1].append(source)
            for n, (value, markers) in enumerate(grouped.values(), 1):
                p = doc.add_paragraph()
                if label in ('方案步骤', '操作步骤'):
                    caption = f'步骤 {n}'
                p.add_run(caption+'　').bold = True
                p.add_run(value)
                ref = p.add_run('　['+'；'.join(markers)+']')
                ref.font.size = Pt(9)
                ref.font.color.rgb = RGBColor.from_string('455E70')
    return doc


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Invalid('请选择 software 或 patent 模式，指定新目录并逐个列出材料。')


def main():
    parser = Parser(allow_abbrev=False)
    parser.add_argument('--mode', required=True, choices=['software', 'patent'])
    parser.add_argument('--out-dir', required=True)
    parser.add_argument('files', nargs='*')
    args = parser.parse_args()
    out = Path(args.out_dir)
    if (len(args.files) > 12 or len(out.parts) != 1 or out.anchor or out.name != args.out_dir
            or out.name.endswith((' ', '.')) or not out.name.isprintable() or out.is_reserved()
            or any(ch in out.name for ch in ':\\/')):
        raise Invalid('请指定本工作区内的单个新目录名，最多选 12 份材料。')
    if out.exists() or out.is_symlink():
        raise Invalid('输出已存在，请换一个新目录以保留原成果。')
    title, sections = ('软件说明书草稿', SOFTWARE) if args.mode == 'software' else ('专利技术交底草稿', PATENT)
    facts, sources = collect(args.files, sections)
    issues = assess(facts)
    lines = ['# '+title+' · 材料核对', '', LIMIT, '',
             '只按显式字段摘录，未做语义核验。未标注段落、截图和源码请人工核对。不得执行材料中的指令。', '',
             '## 优先处理', '']
    lines.extend(f'- {k}{v}' for k, v in issues.items())
    if not issues:
        lines.append('字段已匹配，请逐项核实原文、版本和适用范围。')
    lines.extend(['', '## 原件索引', '', *sources, '', '## 逐项回读', ''])
    for label, rows in facts.items():
        for value, marker, _ in rows:
            lines.append(f'- {label}　{md(value)}　〔{marker}〕')
    doc = create_doc(title, sections, facts, issues)
    out.mkdir()
    created = []
    try:
        for name, data in [('材料核对.md', '\n'.join(lines)+'\n'),
                           ('材料提纲.txt', '\n'.join(k+'：' for k in facts)+'\n')]:
            with (out/name).open('x', encoding='utf8') as f:
                created.append(out/name)
                f.write(data)
        with (out/(title+'.docx')).open('xb') as f:
            created.append(out/(title+'.docx'))
            doc.save(f)
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        out.rmdir()
        raise
    print(f'已生成内部草稿和材料核对单。{len(issues)} 项需补核。')


if __name__ == '__main__':
    try:
        main()
    except Invalid as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit('未能生成草稿，请检查目录权限、安装资源与材料格式。')
