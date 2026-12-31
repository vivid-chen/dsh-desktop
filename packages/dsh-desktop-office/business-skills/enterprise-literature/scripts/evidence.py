"""Local exact-quote evidence. No inference about publication or semantic support."""
import argparse
from itertools import combinations
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
import runpy
import sys

sources_api = runpy.run_path(str(Path(__file__).resolve().with_name('sources.py')))
read_source = sources_api['read_source']
HEADINGS = {'方法': '方法|材料与方法|研究方法|methods?|methodology',
            '样本量': '样本量|样本|sample size', '结论': '结论|结果|研究结果|results?|conclusions?',
            '局限': '局限|局限性|不足|limitations?', '摘要': '摘要|abstract'}
HINTS = {'方法': r'采用|使用|测量方法|研究设计|measured|using',
         '样本量': r'样本量|[nN]\s*[=＝]\s*\d|\d+\s*(?:个|名|例|组|份|件|台|samples?|subjects?|specimens?)',
         '结论': r'结果表明|发现|显示|观察到|we found', '局限': r'局限|不足|仅限|未考察|不能直接|limited'}
META = r'^(?:(?:仅有?|只有)?题录|书目信息|参考文献|文献目录|bibliography|references)\b|(?:未提供|缺少|无|未获)全文'
FIELDS = {'topic', 'quote', 'path', 'loc'}
FACETS = {'研究对象': '研究对象|试验对象|研究人群|population',
          '工况': '工况|试验条件|实验条件|conditions?', '指标': '指标|测量指标|outcome'}


def require(ok, reason='证据文件格式不符，请重新从原件生成。'):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    require(len(dict(pairs)) == len(pairs))
    return dict(pairs)


def load(path):
    try:
        file, info = sources_api['local_file'](path)
        require(info.st_size <= 2_000_000)
        return json.loads(file.read_bytes().decode('utf-8-sig'), object_pairs_hook=unique)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError('无法读取本地证据或选句，请检查权限、文件及编码。') from None


def sentences(doc):
    heading = None
    for block in doc['blocks']:
        # Preserve wrapped lines in PDF quotes; never join different physical pages.
        parts = []
        for raw in block['text'].splitlines(keepends=True):
            line = raw.strip()
            label = re.sub(r'^[#*\s\d.、]+', '', line).rstrip('*：: ')
            stop = re.fullmatch('参考文献|references|bibliography', label, re.I)
            title = next((k for k, pat in HEADINGS.items() if re.fullmatch(pat, label, re.I)), None)
            if title or stop or not parts or not block['loc'].startswith(('PDF', 'OCR')) or not line or \
                    re.search(r'[。！？.!?]$', parts[-1].strip()) or re.match(r'^[^：:\s]{1,8}[：:]', line) or \
                    not parts[-1].strip() or parts[-1].strip() in HEADINGS:
                parts.append('参考文献' if stop else title or raw)
            else:
                require(len(parts[-1]) + len(raw) < 100_000, 'PDF 断行无法可靠识别，请改用核对后的文字稿。')
                parts[-1] += raw
            if stop:
                break
        for part in parts:
            if part == '参考文献':
                return
            if part in HEADINGS:
                heading = part
                continue
            for quote in re.split(r'(?<=[。！？])|(?<=[.!?])\s+', part):
                quote = quote.strip()
                if len(quote) < 5 or len(quote) > 350 or re.search(META, quote, re.I):
                    continue
                topics = [k for k, pat in (HEADINGS | FACETS).items() if re.match(rf'({pat})\s*[：:]', quote, re.I)]
                if heading and not topics:
                    topics.append(heading)
                for key, pattern in HINTS.items():
                    if re.search(pattern, quote, re.I) and (not topics or key == '样本量'):
                        topics.append(key)
                yield block['loc'], quote, topics
                heading = None


def eligible(doc):
    first = doc['blocks'][0]['text'].strip()
    start = '\n'.join(b['text'][:400] for b in doc['blocks'][:3])
    return not (re.search(META, first, re.I) or re.search('题录|仅(?:有|提供)?摘要|书目|未提供全文|无全文|abstract only', start[:150], re.I)
                or re.search(r'题录|仅摘要|书目', Path(doc['path']).stem))


def item(doc, fields):
    require(isinstance(fields, dict) and fields.keys() == FIELDS and all(isinstance(x, str) for x in fields.values()))
    quote, topic, loc = fields['quote'], fields['topic'], fields['loc']
    require(topic in HEADINGS | FACETS and fields['path'] == doc['path'] and eligible(doc), '题录或来源不符，请补充全文。')
    require(5 <= len(quote) <= 350 and quote.strip() == quote, '请给出 5 到 350 字的连续原文。')
    if '_quotes' not in doc:
        docs = {}
        for where, q, _ in sentences(doc):
            docs.setdefault(where, set()).add(q)
        doc['_quotes'] = docs
    originals = doc['_quotes'].get(loc, set())
    matches = {quote} if quote in originals else {q for q in originals if quote in q}
    require(len(matches) == 1, '所选页段找不到唯一正文原句，请核对位置，保留完整句子和否定词。')
    # Restore the entire sentence before assigning a citation ID, including negation and conditions.
    result = dict(fields, quote=matches.pop(), sha256=doc['sha256'])
    digest = sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    return dict(id='E' + digest[:12], **result)


def verify(path, ids=None, *, allowed=None, documents=None):
    """Reopen every original and return only reconstructed, uniquely addressed quotes."""
    obj = load(path)
    require(isinstance(obj, dict) and obj.get('version') == 1)
    entries = obj.get('evidence')
    require(isinstance(entries, list) and len(entries) <= 160)
    if allowed is not None:
        # Check the whole list before opening even the first source. An OCR sidecar
        # delegates to a second file, so it cannot satisfy this single-file scope.
        require(all(isinstance(r, dict) and isinstance(r.get('path'), str) and r['path'] in allowed
                    and not r['path'].lower().endswith('.ocr.json') for r in entries),
                '含未指定来源或 OCR 校对稿。请核对授权范围，扫描件与原图须单独核查。')
    checked = {}
    sources, hashes = {}, set()
    for row in entries:
        require(isinstance(row, dict) and row.keys() == FIELDS | {'id', 'sha256'} and
                all(isinstance(v, str) for v in row.values()))
        name = row['path']
        if name not in sources:
            require(len(sources) < 16)
            try:
                sources[name] = read_source(name)
            except (OSError, ValueError):
                raise ValueError('无法重新读取来源，请检查文件和授权后重新生成。') from None
            digest = sources[name]['sha256']
            require(digest not in hashes, '重复文件，请重新生成证据。')
            hashes.add(digest)
        doc = sources[name]
        require(doc['sha256'] == row['sha256'], '原件版本变化，请重新阅读并生成证据。')
        fresh = item(doc, {k: row[k] for k in FIELDS})
        require(fresh == row and row['id'] not in checked, '编号重复或与原件不符，请重新生成证据。')
        checked[row['id']] = fresh
    if documents is not None:
        documents.update(sources)
    if ids is None:
        return list(checked.values())
    require(isinstance(ids, list) and all(isinstance(i, str) and i in checked for i in ids)
            and len(ids) == len(set(ids)), '引用编号重复或不存在，请重新选取。')
    return [checked[i] for i in ids]


def md(value):
    clean = ' '.join(value.split())
    return re.sub(r'([\\|*_~\[\]$!])', r'\\\1', escape(clean)).replace('://', ':&#47;&#47;')


def pick(doc, query):
    found = {}
    for loc, quote, topics in sentences(doc):
        for topic in topics:
            row = dict(path=doc['path'], loc=loc, quote=quote, topic=topic)
            if topic not in found or (query and query in quote and query not in found[topic]['quote']):
                found[topic] = row
    return [item(doc, row) for row in found.values()]


def output_folder(args):
    require(1 <= len(args.files) <= 16, '请一次选择 1 至 16 份本地文献。')
    out = Path(args.out_dir)
    require(not out.anchor and len(out.parts) == 1 and out.name != '..' and ':' not in out.name and
            not out.is_reserved() and not out.name.endswith((' ', '.')) and out.name.isprintable(),
            '请使用工作区内的单个新目录名。')
    require(not out.exists(), '已有结果，请使用新的输出目录名。')
    return out


def build(args):
    out = output_folder(args)
    selections = load(args.select) if args.select else None
    if args.select:
        require(isinstance(selections, list) and 1 <= len(selections) <= 160)
    evidence, pending, notes, hits = [], [], [], []
    seen, grouped = {}, {}
    skipped = args.offset
    require(skipped >= 0 and len(args.find or '') <= 120, '请缩短关键词至 120 字内并使用非负偏移量。')
    for name in args.files:
        try:
            doc = read_source(name)
        except (ValueError, OSError) as exc:
            pending.append(f'{name} · ' + (str(exc) if isinstance(exc, ValueError) else '无法读取，检查权限'))
            continue
        name = doc['path']
        if doc['sha256'] in seen:
            notes.append(f'{name} 与 {seen[doc["sha256"]]} 内容相同，已合并。')
            continue
        seen[doc['sha256']] = name
        notes.extend(f'{name} · {w}' for w in doc['warnings'])
        if not eligible(doc):
            pending.append(f'{name} · 请补充全文，题录不作引文。')
            continue
        if selections is None:
            rows = pick(doc, args.find)
        else:
            rows = [item(doc, d) for d in selections if isinstance(d, dict) and d.get('path') == name]
        if rows:
            grouped[name] = rows
            evidence.extend(rows)
        else:
            pending.append(f'{name} · 无已选证据，请定位原句或补充正文。')
        if args.find is not None:
            for block in doc['blocks']:
                for index in range(0, len(block['text']), 450):
                    chunk = block['text'][index:index+450+max(0, len(args.find)-1)]
                    if args.find.casefold() not in chunk.casefold():
                        continue
                    if skipped:
                        skipped -= 1
                    elif len(hits) < 21:
                        hits.append(f'{name} · {block["loc"]} · 字符 {index+1} 起 · {chunk}')
    require(selections is None or len(selections) == len(evidence),
            '选句与已选全文不一致，请检查路径、重复件及题录。')
    require(len({r['id'] for r in evidence}) == len(evidence), '请删除重复选句。')
    lines = ['# 文献阅读与对比', '', f'{len(grouped)} 份有摘录 · {len(evidence)} 条原文 · {len(pending)} 份待补', '',
             '已按本地文件定位摘录。分类和语义需人工复核，未验证出版信息。', '']
    if not grouped:
        lines[4] = '本批没有可直接引用的正文。请先补充文字版全文或选取有页段位置的完整原句。'
    if len(grouped) > 1:
        conclusions = [r['quote'] for r in evidence if r['topic'] == '结论']
        signs = {bool(re.search('未观察|不显著|下降|减小|降低|未发现|无明显|decreas|no effect', q, re.I)) for q in conclusions}
        hint = '检测到方向或否定措辞差异，需检查是否为同一指标。' if len(signs) > 1 else ''
        lines.extend(['**方向核对**　' + hint + '先比样本、工况和测量指标。结论相反或未观察到效应时应并列保留，勿直接合并。', ''])
    for topic in ('结论', '方法', '样本量', '局限', '摘要', *FACETS):
        if topic in FACETS and not any(r['topic'] == topic for r in evidence):
            continue
        if not grouped or topic == '摘要' and not any(r['topic'] == topic for r in evidence):
            continue
        lines += [f'## {topic}', '', '| 材料 | 原文 | 位置 | 编号 |', '|---|---|---|---|']
        for name, rows in grouped.items():
            matches = [r for r in rows if r['topic'] == topic]
            if not matches:
                lines.append(f'| {md(name)} | 未选取，请核对全文 | — | — |')
            for row in matches:
                lines.append(f'| {md(name)} | {md(row["quote"])} | {md(row["loc"])} | {row["id"]} |')
        lines.append('')
    for heading, data in [('待补全文或选句', pending), ('阅读提示', notes), ('分段阅读 · 不直接作为引文', hits[:20])]:
        if data:
            lines += [f'## {heading}', '', *['- ' + md(s) for s in data], '']
    if args.find is not None:
        if len(hits) > 20:
            lines.append(f'还有匹配段落，下一批使用 --offset {args.offset+20}。')
        if not hits:
            lines.append('未找到对应片段。请缩短关键词或更换检索词。')
    lines += ['', '## 文件版本 · SHA-256', '', *[f'- {md(v)} · `{k}`' for k, v in seen.items()]]
    data = json.dumps(dict(version=1, evidence=evidence, pending=pending), ensure_ascii=False, indent=2)
    require(len(data.encode()) <= 2_000_000, '摘录太多，请分批处理。')
    out.mkdir()
    outputs = [out / '文献对比.md', out / '引用证据.json']
    try:
        outputs[0].write_text('\n'.join(lines) + '\n', encoding='utf8')
        outputs[1].write_text(data, encoding='utf8')
    except BaseException:
        for path in outputs:
            path.unlink(missing_ok=True)
        out.rmdir()
        raise
    print(lines[2])



CAUTION = re.compile(r'未|不|无|没有|并非|尚难|不能|不足|置信|显著性|变化不大|'
                     r'\b(?:no|not|without|neither|never|insignificant|non[- ]?significant|failed to)\b', re.I)
DIRECTIONS = {'上升': r'上升|增加|升高|增大|提高|\bincreas|\brose\b',
              '下降': r'下降|降低|减小|减少|\bdecreas|\breduc|\bfell\b'}
CONDITION = re.compile(r'(?<![\d.])[-+−]?\d+(?:\.\d+)?\s*(?:°\s*C|℃|[kM]?Pa|[kM]?N|[kM]?Hz|rpm|m/s|%)(?![a-zA-Z])|常温|室温|低温|高温')
AXES = ('研究对象', '工况', '指标', '方法', '样本量', '结论')
LABEL = {**HEADINGS, **FACETS}


def outline(rows):
    fields = {}
    hints = set()
    for r in rows:
        title, quote = r['topic'], r['quote']
        value = re.sub(rf'^({LABEL[title]})\s*[：:]\s*', '', quote, flags=re.I)
        fields.setdefault(title, set()).add(value)
        if title in ('工况', '方法', '结论'):
            hints.update(CONDITION.findall(quote))
    return fields, hints


def compare(left, right, labels):
    a, h = left
    b, k = right
    notes = []
    if h and k and h != k:
        notes.append('条件线索不同，请核准单位、载荷和温度')
    elif (h or k) and not (a.get('工况') and b.get('工况')):
        notes.append('请核准方法及结论中的条件线索')
    different = [x for x in AXES[:-1] if a.get(x) and b.get(x) and a[x] != b[x]]
    if different:
        notes.append('、'.join(different) + '原文不同，先确认定义或分层')
    for label, fields, hints in zip(labels, (a, b), (h, k)):
        missing = [x for x in AXES if not fields.get(x) and not (x == '工况' and hints)]
        if missing:
            notes.append(f'{label} 证据不足，补选' + '、'.join(missing))
    results = [x.get('结论', set()) for x in (a, b)]
    if any(CAUTION.search(q) for values in results for q in values):
        notes.append('有否定或限定措辞，区分未观察到、无效与反向变化')
    if any(len(x) > 1 for f in (a, b) for axis, x in f.items() if axis in AXES):
        notes.append('多组证据，请按同一终点和时点分别对照')
    if notes:
        return '；'.join(notes)
    signs = [{key for key, pattern in DIRECTIONS.items() if re.search(pattern, next(iter(v)), re.I)}
             for v in results]
    if len(signs[0]) == len(signs[1]) == 1 and signs[0] != signs[1]:
        return '潜在分歧，仅方向用词不同。请核实参照组、统计区间和测量时点'
    return '已选条件文字相同。请核实效应大小、误差和参照组，暂不合并'


def contextualize(doc, r):
    """Show nearby text separately. Never treat context snippets as verified quotes."""
    blocks = doc['blocks']
    for i, block in enumerate(blocks):
        if block['loc'] != r['loc']:
            continue
        text = block['text']
        if text.count(r['quote']) != 1:
            return '原句在页段内有重复或断行，须回原页确认上下文'
        before, _, after = text.partition(r['quote'])
        before = before.strip() or (blocks[i-1]['text'] if i else '')
        after = after.strip() or (blocks[i+1]['text'] if i+1 < len(blocks) else '')
        parts = []
        if before:
            parts.append('前文 …' + md(before[-72:]))
        if after:
            parts.append('后文 ' + md(after[:72]) + '…')
        return ' / '.join(parts) or '无相邻文字，请核对全文'
    return '请核对原页'


def preview(doc):
    # Labels only. Never infer a publication, edition or author from the filename.
    terms = {}
    for block in doc['blocks'][:8]:
        for line in block['text'][:2000].splitlines()[:20]:
            match = re.fullmatch(r'\s*(题名|标题|作者|年份|版本|DOI|Title)\s*[:：]\s*(.{1,180})', line, re.I)
            if match:
                key = match[1].lower()
                terms.setdefault('题名' if key in ('标题', 'title') else key, (match[2].strip(), block['loc']))
    return terms


def review(args):
    out = output_folder(args)
    require(not args.select and args.find is None and not args.offset, '请先完成选句，再单独核查。')
    allowed = [Path(name).as_posix() for name in args.files]
    require(len(set(allowed)) == len(allowed), '请去掉重复来源。')
    docs = {}
    verified = verify(args.review, allowed=set(allowed), documents=docs)
    require(verified, '没有可核查的原句。请先补充获准全文并选取正文。')
    groups = {chr(65+i): [r for r in verified if r['path'] == name] for i, name in enumerate(allowed)}
    metadata = {name: preview(doc) for name, doc in docs.items()}
    outlines = {key: outline(rows) for key, rows in groups.items()}
    lines = ['# 证据核查与深度对比', '',
             f'{len(docs)} 份原件 · {len(verified)} 条原句与版本、页段、编号相符 · {len(allowed)-len(docs)} 份无已选证据', '',
             '核查仅证明局部文字可回查。主题由选句指定，线索按字面提取，语义、题录、发表情况及引用是否恰当需人工复核。', '',
             '| 代号 | 来源 | 结论原句及位置 |', '|---|---|---|']
    for key, name in zip(groups, allowed):
        results = [md(r['quote']) + ' · ' + md(r['loc']) for r in groups[key] if r['topic'] == '结论']
        lines.append(f'| {key} | {md(name)} | ' + ('<br>'.join(results) or '待补结论原句') + ' |')
    if len(groups) > 1:
        lines.extend(['', '## 哪些可以比较', '', '| 材料 | 先核实这些差异 |', '|---|---|'])
        for i, j in combinations(groups, 2):
            x, y = allowed[ord(i)-65], allowed[ord(j)-65]
            t, u = (metadata.get(name, {}).get('题名') for name in (x, y))
            same = Path(x).stem.casefold() == Path(y).stem.casefold() or (t and u and t[0] == u[0])
            flag = '同名或同题，先核版本及重复发表，勿作独立样本。' if same else ''
            lines.append(f'| {i} / {j} | {flag}{compare(outlines[i], outlines[j], (i, j))} |')
    lines.extend(['', '## 逐篇证据', '',
                  '条件线索可能只是结果数值。上下文只供回读，可能截断或跨段，不作引句。缺项表示未选到，不能推断原文没有。'])
    for key, name in zip(groups, allowed):
        lines += ['', f'### {key} · {md(name)}', '']
        if name not in docs:
            lines.append('没有已选证据，本次未读取。请检查是否只有题录、摘要或重复副本，补选正文后再核查。')
            continue
        doc = docs[name]
        lines += [f'文件版本 SHA-256 `{doc["sha256"]}`', '']
        terms = metadata[name]
        for title, (value, loc) in terms.items():
            lines.append(f'- {title}候选 · {md(value)} · {md(loc)}')
        missing = [k for k in ('题名', '作者', '年份', '版本', 'doi') if k not in terms]
        lines.append('- 题录待核 · ' + ('、'.join(missing) if missing else '请对照版权页和卷期'))
        lines.extend('- ' + md(note) for note in doc['warnings'])
        hints = outlines[key][1]
        lines += ['- 条件线索 · ' + ('、'.join(md(h) for h in sorted(hints)[:12]) or '请检查方法段与图表单位'),
                  '', '| 核查项 | 连续原句 | 位置与编号 |', '|---|---|---|']
        for axis in (*AXES, '局限', '摘要'):
            matches = [r for r in groups[key] if r['topic'] == axis]
            if not matches and axis != '摘要':
                prompt = '请核准上方条件线索' if axis == '工况' and hints else '待补选或人工确认'
                lines.append(f'| {axis} | {prompt} | — |')
            for r in matches:
                flag = ' · 留意否定或限定' if CAUTION.search(r['quote']) else ''
                lines.append(f'| {axis}{flag} | {md(r["quote"])} | {md(r["loc"])} · {r["id"]} |')
        for r in groups[key]:
            if r['topic'] == '结论':
                lines.extend(['', f'回读 {r["id"]} · {contextualize(doc, r)}'])
    lines += ['', '写作前逐条核对原句的适用范围、否定词和后文修正，再用本次核过的证据编号与原件核稿。']
    out.mkdir()
    try:
        with (out / '证据核查与深度对比.md').open('x', encoding='utf8') as stream:
            stream.write('\n'.join(lines) + '\n')
    except Exception:
        raise ValueError('保存未完成，请勿使用残留结果。检查权限和空间后换新目录重试。') from None
    print(lines[2])


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.stderr.reconfigure(encoding='utf8')
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('files', nargs='*')
    parser.add_argument('--out-dir', default='文献对比')
    parser.add_argument('--select')
    checks = parser.add_mutually_exclusive_group()
    checks.add_argument('--verify')
    checks.add_argument('--review')
    parser.add_argument('--find')
    parser.add_argument('--offset', type=int, default=0)
    args = parser.parse_args()
    try:
        if args.review is not None:
            review(args)
        elif args.verify:
            print(f'已回查 {len(verify(args.verify))} 条本地引文。')
        else:
            build(args)
    except ValueError as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit('读取或保存失败，请核对工作区、文件权限及安装资源。')
