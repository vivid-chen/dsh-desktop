"""Internal correspondence draft from a user-confirmed decision register."""
import argparse
from datetime import date
from html import escape
from pathlib import Path
import re
import runpy
import sys

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

KINDS = {'通知': ('决定', '确认行动项'), '请示': ('请示事项',), '报告': ('已核事实',), '函': ('商洽',)}
META = ('标题', '主送', '依据', '发文单位', '成文日期')
END = {'通知': '', '请示': '妥否，请批示。', '报告': '特此报告。', '函': '请予函复。'}
UNCERTAIN = re.compile(r'待定|待确认|待核|待补|待填|待审|暂缓|待议|不予|撤销|撤回|未决|未定|未通过|'
                       r'(?<!模)拟|建议|提议|有待|尚未|未获|未批准|未同意|未确认|不同意|未审|未采纳|否决|'
                       r'取消|不执行|不再|暂不|没有通过|未形成|讨论中|未提供|未安排|不批准|未批|计划中|'
                       r'待批|待提供|待查|待议|待办|待签|待讨论|待落实|待完善|尚无|暂缺|暂无|缺失|'
                       r'(?:没有|无|缺少)(?:明确|具体|可查|有效)?(?:依据|出处|来源|记录|证据)|'
                       r'<<|××|[?？]|^(?:无|暂无|未知|不详|空|[-—…]+|TBD|N/?A)$', re.I)
SOURCE = runpy.run_path(str(Path(__file__).resolve().parents[2]/'enterprise-literature/scripts/sources.py'))
NOT_FINAL = re.compile(
    r'(?:未|不|没有|并非|拒绝).{0,12}(?:批准|获批|同意|采纳|通过|核准|审定|授权|认可|执行|实施|决定)|'
    r'(?:审议|审批|审核|审查|会签|报批|核准|复核|报审|签批)(?:中|阶段|期间|流程中)|'
    r'(?:待|需|须|先|若|如|等|尚|再|正在|依赖|取决于).{0,15}(?:报批|批准|获批|审批|报审|审核|审查|核准|通过|同意|授权|确认|会签)|'
    r'(?:报批|呈批|批准|获批|审批|审核|会签|核准|签批|同意|通过|授权|确认)(?:完成|通过|同意)?[，,、]?(?:后|方可|才能|再行|再执行)|'
    r'(?:未|待|无|没有|缺|暂不)(?:填写|标注|登记|注明|录入|提供|查到|给出|列出|明确|附|填|补录|留存|写明|说明|标明|记录|确定)|'
    r'(?:出处|依据|来源|证据|记录|材料)(?:不明|空缺|待查|缺失|不足|不详)|'
    r'^(?:暂无|无|未|待|空白|略|占位|不适用|待完善|缺|空|null|none|[-—_/…]+)[。！.]*$', re.I)


def uncertain(value):
    compact = re.sub(r'\s+', '', value)
    return not compact or UNCERTAIN.search(compact) or NOT_FINAL.search(compact)


class Invalid(ValueError):
    pass


def md(s):
    return re.sub(r'([\\|*_~' + chr(96) + r'\[\]])', r'\\\1', escape(' '.join(s.split())))


def exact_date(s):
    try:
        return date.fromisoformat(s).isoformat() == s
    except ValueError:
        return False


def chinese_date(s):
    day = date.fromisoformat(s)
    return f'{day.year}年{day.month}月{day.day}日'


def collect(files, kind):
    meta = {k: {} for k in META}
    issues, records, attachments, index, seen = [], {}, {}, [], set()
    reads = []
    total = 0
    for i, path in enumerate(files, 1):
        if Path(path).suffix.lower() not in ('.txt', '.md', '.docx', '.pdf'):
            raise Invalid('请用获准的 TXT、MD、DOCX 或文字 PDF 清单。')
        try:
            doc = SOURCE['read_source'](path)
        except ValueError:
            raise Invalid(f'第 {i} 份材料无法安全读取，请核对权限与文件格式。') from None
        if doc['sha256'] in seen:
            raise Invalid('有重复材料，请去重并核对版本后重新生成。')
        seen.add(doc['sha256'])
        index.append(f'S{i}　{md(doc["path"])}　SHA-256 {doc["sha256"]}')
        index.extend(md(s) for s in doc['warnings'][:10])
        skipped = 0
        for block in doc['blocks']:
            for j, line in enumerate(block['text'].splitlines(), 1):
                if not line.strip():
                    continue
                marker = f'S{i} · {block["loc"]} · 段内行 {j}'
                bits = re.split(r'[:：\t]', line.strip(), maxsplit=1)
                if len(bits) < 2:
                    skipped += 1
                    continue
                tag, value = [b.strip() for b in bits]
                if tag not in (*META, '附件', '决定', '确认行动项', '请示事项', '已核事实', '商洽',
                               '建议', '待定', '行动项', '讨论', '待决'):
                    skipped += 1
                    continue
                total += len(value)
                if not value.isprintable() or len(value) > 800 or total > 40000 or len(reads) >= 300:
                    raise Invalid('请按项目拆分，每批最多 300 条、4 万字，每条不超过 800 字纯文本。')
                reads.append(f'{marker}　{tag}　{md(value)}')
                if tag in META:
                    meta[tag].setdefault(value, []).append(marker)
                elif tag == '附件':
                    if uncertain(value) or re.search(r'[/\\]|https?:|^\.', value, re.I):
                        issues.append(f'{marker} 附件待核，仅填写确认的附件题名。')
                    else:
                        attachments[value] = marker
                else:
                    fields = [x.strip() for x in re.split('[|｜]', value)]
                    if not re.fullmatch('[a-zA-Z0-9_-]{1,30}', fields[0]):
                        issues.append(f'{marker} {tag}未采用确认条目格式，仅列入核对单。')
                    else:
                        records.setdefault(fields[0].upper(), []).append((tag, fields, marker))
        if skipped:
            issues.append(f'S{i} 另有 {skipped} 行未按字段识别，请逐条核实原文。')
    return meta, records, attachments, issues, reads, index


def review(kind, meta, records, attachments, issues):
    chosen, usable = {}, []
    for tag, options in meta.items():
        if len(options) > 1:
            issues.append(tag+'冲突，核对各来源版本后只保留一个已确认值。')
            continue
        val = next(iter(options), '')
        if uncertain(val) or (tag == '成文日期' and not exact_date(val)):
            issues.append(tag+'待核，请补充已确认内容。')
        elif tag == '标题' and not val.endswith(kind):
            issues.append('标题与文种不符，请确认行文目的。')
        elif len(val) > (80 if tag == '标题' else 350):
            issues.append(tag+'过长，请核对是否混入正文。')
        else:
            chosen[tag] = val

    if kind == '请示' and sum(tag == '请示事项' for batch in records.values() for tag, _, _ in batch) > 1:
        issues.append('请示应一文一事，请拆分或消除重复后再生成。')
        return chosen, []
    for key, rows in records.items():
        if len(rows) != 1:
            issues.append(key+' 重号或冲突，请核对原始决定，不自动选用新版本。')
            continue
        tag, fields, marker = rows[0]
        ref = f'{marker} · {key} '
        if tag not in KINDS[kind]:
            issues.append(ref+tag+'不属于本次确认范围，仅留核对单。')
            continue
        if len(fields) != 6:
            issues.append(ref+'请补齐编号、事项、责任人、期限、反馈、原文出处六列。')
            continue
        _, matter, owner, due, response, evidence = fields
        if uncertain(evidence) or uncertain(matter):
            issues.append(ref+'事项或依据待核，否定、拟议和未确认内容请回原文复核。')
            continue
        if kind == '报告' and re.search('请示|请批准|请批示|请求|请审议|请予|请核准', matter):
            issues.append(ref+'报告夹带请示，请拆分。')
            continue
        if kind == '通知':
            if any(map(uncertain, (owner, due, response))) or not exact_date(due):
                issues.append(ref+'请确认责任人、期限和反馈方式。')
                continue
            if due < chosen.get('成文日期', ''):
                issues.append(ref+'期限早于成文日期，请核对。')
                continue
        usable.append((matter, owner, due, response))
    if not usable:
        issues.append('无可直接采用的事项。请先核定'+KINDS[kind][0]+'及原文出处。')
    if attachments:
        issues.append('附件仅列题名，须核对顺序、同版原件、密级及接收范围。未读取或附送附件。')
    return chosen, usable


def create(kind, meta, usable, attachments):
    doc = Document()
    page = doc.sections[0]
    page.page_width, page.page_height = Cm(21), Cm(29.7)
    page.left_margin, page.right_margin = Cm(2.8), Cm(2.6)
    page.top_margin, page.bottom_margin = Cm(3.1), Cm(3.0)
    normal = doc.styles['Normal']
    normal.font.name, normal.font.size = 'Times New Roman', Pt(16)
    normal.element.rPr.rFonts.set(qn('w:eastAsia'), '仿宋')
    normal.paragraph_format.line_spacing = Pt(28)
    normal.paragraph_format.space_after = Pt(0)
    page.header.paragraphs[0].add_run('内部草稿　须核对材料并履行签审程序').font.size = Pt(10)

    def paragraph(text, align=None):
        p = doc.add_paragraph(text)
        if align is None:
            p.paragraph_format.first_line_indent = Pt(32)
        else:
            p.alignment = align
        return p

    title = paragraph(meta.get('标题', '〔待核标题〕'+kind), 1)
    title.runs[0].font.size = Pt(21)
    title.runs[0].font.name = 'Times New Roman'
    title.runs[0]._element.rPr.rFonts.set(qn('w:eastAsia'), '宋体')
    title.paragraph_format.keep_with_next = True
    paragraph(meta.get('主送', '〔待核主送〕').rstrip('：:')+'：', 0).paragraph_format.keep_with_next = True
    intro = meta.get('依据', '〔待核行文依据〕').rstrip('。')
    paragraph('根据'+intro+'，'+{'通知':'现将有关事项通知如下。','请示':'现就有关事项请示如下。','报告':'现将有关情况报告如下。','函':'现就下列事项与贵单位商洽。'}[kind]).paragraph_format.keep_with_next = True
    for i, (matter, owner, due, response) in enumerate(usable, 1):
        text = (str(i)+'．' if len(usable) > 1 else '')+matter.rstrip('。')+'。'
        if kind == '通知':
            text += '请'+owner+'最迟于'+chinese_date(due)+response.rstrip('。')+'。'
        paragraph(text)
    if not usable:
        paragraph('〔待核事项和依据，详见公文核对单〕')
    elif END[kind]:
        paragraph(END[kind])
    for n, name in enumerate(attachments, 1):
        paragraph(('附件　' if n == 1 else '　　　')+str(n)+'．'+name)
    unit = paragraph(meta.get('发文单位', '〔待核发文单位〕'), 2)
    unit.paragraph_format.space_before = Pt(28)
    unit.paragraph_format.keep_with_next = True
    value = meta.get('成文日期')
    paragraph(chinese_date(value) if value else '〔待核成文日期〕', 2)
    return doc


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Invalid('请选择通知、请示、报告或函，并提供新目录名和确认单。')


def main():
    parser = Parser(allow_abbrev=False)
    parser.add_argument('--kind', choices=KINDS, required=True)
    parser.add_argument('--out-dir', required=True)
    parser.add_argument('files', nargs='*')
    args = parser.parse_args()
    name = args.out_dir
    out = Path(name)
    if (len(args.files) > 12 or out.name != name or not name or out.is_reserved() or
            not name.isprintable() or re.search(r'[\\/:*?"<>|]|[. ]$', name) or out.exists()):
        raise Invalid('请选择工作区内未占用的新目录和最多 12 份清单。')
    meta, records, attachments, issues, reads, index = collect(args.files, args.kind)
    chosen, usable = review(args.kind, meta, records, attachments, issues)
    doc = create(args.kind, chosen, usable, attachments)
    notes = ['# 公文核对', '', '仅核对显式字段。原文与业务授权、签发和脱敏须另核。未作语义认证，未发文。', '',
             '## 请先核对', '', *('- '+s for s in issues), '', '## 材料索引', '',
             *('- '+s for s in index), '', '## 逐项来源（含未采纳事项）', '', *('- '+s for s in reads)]
    lines = [k+'：' for k in META]+[KINDS[args.kind][0]+'：', '附件：']
    out.mkdir()
    created = []
    try:
        for dest, data in [('公文核对.md', '\n'.join(notes)+'\n'), ('确认单.txt', '\n'.join(lines)+'\n'),
                           (args.kind+'草稿.docx', doc)]:
            with (out/dest).open('xb') as f:
                created.append(out/dest)
                if isinstance(data, str):
                    f.write(data.encode('utf8'))
                else:
                    data.save(f)
    except Exception:
        for p in created:
            p.unlink(missing_ok=True)
        out.rmdir()
        raise
    print(f'已生成内部草稿与公文核对单，{len(issues)} 项需核对。')


if __name__ == '__main__':
    try:
        main()
    except Invalid as e:
        sys.exit(str(e))
    except Exception:
        sys.exit('未能生成，请核对确认单格式、文件权限和输出目录。')
