"""Offline check of the actual Word citations, never rendering or following links."""
import argparse
from io import BytesIO
import os
from pathlib import Path
import re
import runpy
from zipfile import ZipFile
from lxml import etree

E = runpy.run_path(str(Path(__file__).resolve().parents[2]/'enterprise-literature/scripts/evidence.py'))
S = E['sources_api']
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
UNSAFE = {W + name for name in ('del ins moveFrom moveTo vanish webHidden specVanish instrText '
          'fldSimple fldChar delText txbxContent object pict sym footnoteReference endnoteReference').split()}
MARK = re.compile(r'[\[［【]\s*\d|[（(]\s*\d+(?:\s*[,，、–-]\s*\d+)*\s*[）)]|[“「『"]|[¹²³⁰⁴-⁹]|(?:19|20)\d\d[)）]')
LINK = re.compile(r' \[([1-9]\d*) · ([^]\n]+)\]')


def read_docx(path):
    file, before = S['local_file'](path)
    same = S['same_version']
    if file.suffix.lower() != '.docx':
        raise ValueError
    with file.open('rb') as stream:
        data = stream.read(S['MAX_BYTES'] + 1)
        if not same(before, os.fstat(stream.fileno())) or len(data) != before.st_size:
            raise ValueError
    if not same(before, S['local_file'](path)[1]):
        raise ValueError
    with ZipFile(BytesIO(data)) as z:
        parts = [p for p in z.infolist() if p.filename == 'word/document.xml']
        if len(parts) != 1 or parts[0].file_size > S['MAX_BYTES']:
            raise ValueError
        root = etree.fromstring(z.read(parts[0]), etree.XMLParser(
            resolve_entities=False, no_network=True, load_dtd=False, collect_ids=False))
    body = root.find(W+'body')
    if root.getroottree().docinfo.doctype or body is None or len(body) > 50000:
        raise ValueError
    return body


def visible(node):
    return ''.join((n.text or '') if n.tag == W+'t' else
                   '\n' if n.tag in (W+'br', W+'cr') else '\t' if n.tag == W+'tab' else ''
                   for n in node.iter())


def inspect(body, evidence):
    errors, manual, passed = [], [], []
    texts, links, pars = {}, {}, {}
    for p in body:
        if p.tag != W+'p':
            if p.tag != W+'sectPr':
                manual.append('表格或嵌套内容未核，请单独核对。')
            continue
        i = len(pars)+1
        pars[i] = p
        texts[i], links[i] = '', []
        if any(n.tag in UNSAFE for n in p.iter()):
            manual.append(f'第 {i} 段含修订、隐藏文字或特殊内容，未读取。请用定稿复核。')
            continue
        texts[i] = visible(p)
        links[i] = list(p.iter(W+'hyperlink'))

    def fail(i, reason):
        section_name = '参考材料' if i >= ref else '文献结果' if start < i < end else '正文'
        errors.append(f'{section_name} · 第 {i} 段 · {reason}')

    def section(name):
        return next((i for i, t in texts.items() if t == name), 0)

    start, end, ref = map(section, ('文献结果与适用范围', '讨论与局限', '参考材料与原文核对'))
    if not evidence or not (0 < start < end < ref):
        manual.append('缺少配套证据或非助手初稿格式。请逐处对照原件和参考表，无法自动确认。')
        for i, t in texts.items():
            if links[i] or MARK.search(t):
                manual.append(f'第 {i} 段 · 疑似引语或编号，请补齐来源、位置和证据编号。')
        return errors, manual, passed

    by_id = {r['id']: r for r in evidence}
    refs, used, paths, broken = {}, set(), set(), set()
    bookmarks = [b.get(W+'name') for b in body.iter(W+'bookmarkStart')]
    i = ref+2
    while i <= len(pars):
        if texts[i].startswith('表 1 与图 1　') and i == len(pars):
            manual.append(f'第 {i} 段 · 试验表和图请用原始测量表复算。')
            break
        number = str(len(refs)+1)
        previous = len(errors)
        anchor = 'Source'+number
        head = re.fullmatch(r'\[(\d+)\]  (.+)', texts[i])
        marks = [b for b in pars[i].findall(W+'bookmarkStart') if b.get(W+'name') == anchor]
        if not head or head[1] != number or head[2] in paths or bookmarks.count(anchor) != 1 or \
                len(marks) != 1 or marks[0].get(W+'id') is None or not any(
                b.get(W+'id') == marks[0].get(W+'id') for b in pars[i].findall(W+'bookmarkEnd')):
            fail(i, '参考编号、来源或跳转书签异常，请从所选证据重建参考表。')
        name = head[2] if head else ''
        paths.add(name)
        rows = {}
        for pair in texts.get(i+1, '').split('　'):
            row = by_id.get(pair.split(' · ')[-1])
            if not row or row['path'] != name or pair != row['loc']+' · '+row['id'] or row['id'] in rows:
                fail(i+1, '参考页段或证据编号缺失、重复或不符，请与证据表逐项核对。')
                break
            rows[row['id']] = row
        if not rows or texts.get(i+2) != 'SHA-256  '+next(iter(rows.values()))['sha256']:
            fail(i+2, '无法确认来源版本，请核对参考表摘要与原件后重新生成。')
        refs[number] = (i, name, rows)
        if previous != len(errors):
            broken.add(number)
        i += 3
    if not refs:
        fail(ref, '缺少参考材料，请从证据表恢复。')

    current = None
    for i in range(1, ref):
        t, ls = texts[i], links[i]
        direct = start < i < end
        heading = re.fullmatch(r'(\d+)　(.+)', t) if direct else None
        if heading and not ls:
            current = heading[1]
            if current not in refs or heading[2] != refs[current][1]:
                fail(i, '来源标题与参考编号不符，请核对文献顺序。')
            continue
        if direct and len(ls) != 1:
            fail(i, '缺少唯一的引文链接，请从原稿恢复句末编号和跳转。')
            continue
        if not ls:
            if MARK.search(re.sub(r'「[^「」]+\.(?:csv|xlsx)」', '', t, flags=re.I)):
                manual.append(f'第 {i} 段 · 未关联证据的短语或编号，请核对来源。')
            continue
        offset = 0
        for link in ls:
            label = visible(link)
            m = LINK.fullmatch(label)
            if not m or m[1] not in refs or link.get(R) is not None or link.get(W+'anchor') != 'Source'+m[1]:
                fail(i, '编号或跳转目标异常，请恢复指向参考表的内部链接。')
                continue
            num, loc = m.groups()
            rows = [r for r in refs[num][2].values() if r['loc'] == loc]
            if direct:
                # python-docx emits one w:br per CR and per LF, including both in Windows CRLF.
                matches = [r for r in rows if t.endswith('　“'+r['quote'].replace('\r', '\n')+'”'+label)]
                topics = ' / '.join(r['topic'] for r in matches)
                if num != current or not matches or t != topics+'　“'+matches[0]['quote'].replace('\r', '\n')+'”'+label:
                    fail(i, '引句、页段或证据对应不符，请对照原件检查否定词、数值、单位和编号。')
                    continue
                used.update(r['id'] for r in matches)
                if num in broken:
                    manual.append(f'文献结果 · 第 {i} 段 · 先修复参考项 [{num}] 再核。')
                    continue
                passed.append(f"第 {i} 段 · [{num}] {loc} · "+'、'.join(r['id'] for r in matches))
            else:
                pos = t.find(label, offset)
                phrase = re.search('“([^“”]+)”$', t[offset:pos])
                offset = pos+len(label)
                if not phrase or not any(phrase[1] in r['quote'] for r in rows):
                    fail(i, '讨论短语或位置不符，请回原句核对，勿截掉限定条件。')
                else:
                    manual.append(f'第 {i} 段 · [{num}] 短语可定位，请人工核对语义和比较条件。')
    for i, _, rows in refs.values():
        if not rows or rows.keys() - used:
            fail(i, '有未配对的参考证据，请补回引句或移除多余记录。')
    return errors, manual, passed


def main():
    cli = argparse.ArgumentParser(allow_abbrev=False)
    cli.add_argument('draft')
    cli.add_argument('--evidence')
    cli.add_argument('--out-dir', default='引用核查')
    a = cli.parse_args()
    folder = Path(a.out_dir)
    if folder.anchor or len(folder.parts) != 1 or ':' in a.out_dir or folder.is_reserved() or \
            folder.name.endswith((' ', '.')) or not a.out_dir.isprintable():
        raise SystemExit('请使用工作区内未占用的单层目录名。')
    try:
        body = read_docx(a.draft)
    except Exception:
        raise SystemExit('请检查 Word 稿的工作区权限、文件格式和大小（限 16 MiB）。') from None
    try:
        evidence = E['verify'](a.evidence) if a.evidence else []
    except Exception:
        raise SystemExit('无法复核证据或原件，请检查权限和版本，必要时重新校对及取证。') from None
    errors, manual, passed = inspect(body, evidence)
    report = ['# 论文引用核查', '', f'直接引句与原件文字一致 {len(passed)} 处 · 需修正 {len(errors)} 项 · 待核 {len(manual)} 项',
              '', '如参考表有误，请先修复并重新核查。一致数仅指句文及定位，不代表版本、语义、题录或发表真实性。'
              '段号按正文顶层段落计，含空段。表格、图、页眉页脚、批注和注释等不在自动核查范围。']
    for title, items in [('优先修正', errors), ('请作者确认', manual), ('引句定位', passed)]:
        if items:
            report.extend(['', '## '+title, ''] + ['- '+s for s in items])
    if any(r['loc'].startswith('OCR') for r in evidence):
        report += ['', '扫描件追溯 · 按参考编号查 Word 末尾校对稿路径，再查配套「文献对比.md」的「阅读提示」中对应原件名与 SHA-256。按 OCR 物理页回原图核字。']
    report += ['', '请回原页确认否定条件和量纲。受控知识仅在授权知识窗重新对照，不能用本报告代替。']
    try:
        folder.mkdir()
        with (folder/'引用核查.md').open('x', encoding='utf8') as out:
            out.write('\n'.join(report)+'\n')
    except OSError:
        raise SystemExit('请换用未占用、可写入的工作区新目录。') from None
    print(f'核查已完成，需修正 {len(errors)} 项，待核 {len(manual)} 项。')


if __name__ == '__main__':
    main()
