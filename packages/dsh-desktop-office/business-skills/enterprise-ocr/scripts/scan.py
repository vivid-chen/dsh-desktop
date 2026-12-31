"""Offline OCR of horizontal, single-column pages. Nothing is evidence before review."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import runpy
import sys
import sysconfig

sources = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'enterprise-literature/scripts/sources.py'))
MAX_PIXELS = 14_000_000
MAX_PAGES = 12


def check(ok, message='校对稿不完整或已变化，请重新识别并逐页核对。'):
    if not ok:
        raise ValueError(message)


def read(path):
    file, before = sources['local_file'](path)
    with file.open('rb') as f:
        check(sources['same_version'](before, os.fstat(f.fileno())))
        data = f.read(sources['MAX_BYTES'] + 1)
        check(len(data) == before.st_size and sources['same_version'](before, os.fstat(f.fileno())))
    check(sources['same_version'](before, sources['local_file'](path)[1]))
    return data


def open_scan(path, data):
    from PIL import Image, ImageOps
    suffix = Path(path).suffix.lower()
    if suffix == '.pdf':
        import pypdfium2 as pdf
        try:
            doc = pdf.PdfDocument(data)
        except Exception:
            raise ValueError('PDF 无法读取，请提供未加密且完整的扫描件。') from None
        check(1 <= len(doc) <= 500, 'PDF 应为 1 至 500 页。')
        def render(n):
            page = doc[n-1]
            w, h = page.get_size()
            check(0 < w <= 7200 and 0 < h <= 7200, '页面尺寸异常，请先裁切。')
            scale = min(2.5, 3400 / max(w, h))
            bitmap = page.render(scale=scale, grayscale=True)
            return bitmap.to_pil().convert('L').copy()
        return len(doc), render
    check(suffix in ('.png', '.jpg', '.jpeg'), '请选择 PNG、JPG 或扫描 PDF。')
    image = Image.open(BytesIO(data), formats=('JPEG','PNG'))
    check(image.width * image.height <= MAX_PIXELS and not getattr(image, 'is_animated', False),
          '请使用不超过 1400 万像素的单帧图片。')
    def render_image(n):
        pixels = ImageOps.exif_transpose(image)
        if 'A' in pixels.getbands() or 'transparency' in pixels.info:
            pixels = Image.alpha_composite(Image.new('RGBA', pixels.size, 'white'), pixels.convert('RGBA'))
        return pixels.convert('L')
    return 1, render_image


def engine():
    import onnxruntime as ort
    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.log_severity_level = 4
    model = Path(sysconfig.get_path('purelib')) / 'dsh_ocr_assets' / 'rec.onnx'
    session = ort.InferenceSession(str(model), options, providers=['CPUExecutionProvider'])
    vocab = [''] + session.get_modelmeta().custom_metadata_map['character'].splitlines() + [' ']
    return session, vocab


def recognize(image, session, vocab):
    import numpy as np
    from PIL import Image, ImageOps
    # Horizontal projection; avoid interpreting a nearly blank scan as an empty citation.
    image = ImageOps.autocontrast(image)
    ink = np.asarray(image) < 160
    rows = np.flatnonzero(ink.sum(axis=1) >= max(2, image.width//600))
    bands = np.split(rows, np.flatnonzero(np.diff(rows) > max(3, image.height//800))+1)
    check(len(bands) <= 100, '行数过多或扫描噪声较多，请分栏裁切后识别。')
    lines = []
    for band in bands:
        if len(band) < 5:
            continue
        cols = np.flatnonzero(ink[band].sum(axis=0) >= 2)
        if len(cols) < 4:
            continue
        left, right = int(cols[0]), int(cols[-1])+1
        top, bottom = int(band[0]), int(band[-1])+1
        pad = max(2, (bottom-top)//8)
        crop = ImageOps.expand(image.crop((left, top, right, bottom)), pad, 255)
        width = max(8, round(48*crop.width/crop.height))
        check(width <= 4096, '行宽异常，请裁切直立的单栏文字。')
        resized = crop.resize((width, 48), Image.Resampling.BILINEAR)
        tensor = np.zeros((1, 3, 48, max(width, 320)), dtype=np.float32)
        tensor[:, :, :, :width] = np.asarray(resized, dtype=np.float32)/127.5-1
        probs = session.run(None, {session.get_inputs()[0].name: tensor})[0][0]
        ids = probs.argmax(axis=1)
        line = ''.join(vocab[i] for j, i in enumerate(ids) if i and (not j or i != ids[j-1])).strip()
        if line:
            lines.append(line)
    return '\n'.join(lines)


RISKS = [
    ('金额（核币种、小数点和正负号）', r'金额|费用|价税|合计|元|圆|[¥￥$€£]|\b(?:CNY|RMB|USD|EUR)\b|\d[.．]\d'),
    ('日期（核起止与年月日）', r'日期|期限|\d\s*[年月日]|\d{1,4}[-./]\d{1,2}[-./]\d{1,4}|(?:19|20)\d{6}'),
    ('编号（核前导零、字母和数字）', r'编号|票号|号码|文号|序号|号\b|\bNo[. ]|[a-z][-_]?\d|\d{5}'),
    ('否定词（核是否漏字或反义）', r'不|无|未|非|否|勿|禁|严禁|拒绝|撤销|\b(?:no|not|never|without|cannot)\b'),
]


def page_risks(page, content):
    # Line numbers refer to the first-pass TXT, not coordinates in the original image.
    lines = [f'第{page}页 · 待核']
    if not content.strip():
        return lines + ['未识别出文字，请对照原件补录或重新识别。']
    for n, line in enumerate(content.splitlines(), 1):
        hits = [label for label, pattern in RISKS if re.search(pattern, line, re.I)]
        if not hits and re.search(r'\d', line):
            hits.append('数字（核数值和单位）')
        if hits:
            lines.append(f"第{n}行 · " + '、'.join(hits))
    if len(lines) == 1:
        lines.append('未命中常见疑点，仍需逐行核对漏识、断行和语义。')
    return lines


def digest(obj):
    return sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def unique(pairs):
    check(len(pairs) == len(dict(pairs)))
    return dict(pairs)


def validate(path, approved):
    check(str(path).endswith('.ocr.json'))
    raw = read(path)
    check(len(raw) <= 2_000_000)
    doc = json.loads(raw.decode('utf-8-sig'), object_pairs_hook=unique)
    check(isinstance(doc, dict) and doc.get('version') == 1)
    check(doc.get('reviewed') is approved, '请先对照原图逐页校正并确认，再用已核稿引用。')
    check(doc.pop('digest', None) == digest(doc))
    name = doc['source']
    check(isinstance(name, str))
    data = read(name)
    check(doc['sha256'] == sha256(data).hexdigest(), '原件版本已变化，请重新识别并校对。')
    total, _ = open_scan(name, data)
    pages = doc['pages']
    check(isinstance(pages, list) and 1 <= len(pages) <= MAX_PAGES and doc['total'] == total)
    last = 0
    for page in pages:
        n = page['page']
        check(type(n) is int and last < n <= total and page['confirmed'] is approved)
        last = n
        if approved:
            check(valid_text(page['text']))
    return doc, sha256(raw).hexdigest()


def valid_text(t):
    return (isinstance(t, str) and 0 < len(t.strip()) <= len(t) <= 30000
            and all(c.isprintable() or c in '\t\n\r\u3000' for c in t))


def read_reviewed(path):
    try:
        doc, sig = validate(path, True)
        return dict(path=Path(path).as_posix(), sha256=sig,
                    blocks=[dict(loc=f"OCR第{p['page']}页", text=p['text']) for p in doc['pages']],
                    warnings=[f"OCR 校对稿 · 原件 {doc['source']} · SHA-256 {doc['sha256']}",
                              '页码按扫描原件物理页计。确认标记不是电子签名，须回原图复核。'])
    except ValueError as exc:
        if type(exc) is ValueError:
            raise
        raise ValueError('无法核对校对稿，请确认编码及授权。') from None
    except Exception:
        raise ValueError('无法读取校对稿或扫描原件，请检查文件及授权。') from None


def numbers(value, total):
    check(value or value is None and total <= MAX_PAGES, '请指定最多 12 个物理页，如 --pages 2,4,5。')
    try:
        ns = [int(n) for n in value.split(',')] if value else list(range(1, total+1))
    except ValueError:
        raise ValueError('请使用逗号分隔物理页码。') from None
    check(1 <= len(ns) <= MAX_PAGES and sorted(set(ns)) == ns and 1 <= ns[0] <= ns[-1] <= total,
          '请按升序指定最多 12 个不重复且有效的物理页码。')
    return ns


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('path')
    opts = parser.add_mutually_exclusive_group()
    opts.add_argument('--pages')
    opts.add_argument('--confirm')
    parser.add_argument('--out-dir', required=True)
    a = parser.parse_args()
    out = Path(a.out_dir)
    check(not out.anchor and len(out.parts)==1 and out.name!='..' and ':' not in a.out_dir
          and not out.exists() and not out.is_reserved(), '请给出未占用的工作区目录名。')
    files = {}
    if a.confirm is not None:
        doc, _ = validate(a.path, False)
        check(a.confirm and numbers(a.confirm, doc['total']) == [p['page'] for p in doc['pages']],
              '请核完所有选定页再逐一列出页码确认。')
        for p in doc['pages']:
            content = read(Path(a.path).with_name(f"第{p['page']}页.txt")).decode('utf-8-sig').strip()
            check(valid_text(content), f"第{p['page']}页为空、过长或含控制字符，请对照原页校正。")
            p.update(text=content, confirmed=True)
        doc['reviewed'] = True
        target = '已核.ocr.json'
    else:
        data = read(a.path)
        total, render = open_scan(a.path, data)
        ns = numbers(a.pages, total)
        session, vocab = engine()
        pages = []
        risks = ['逐页风险清单 · 待核，不能作为依据',
                 '按原件物理页和初次识别 TXT 行号定位。规则可能漏报，请对照原图逐行核实并确认全部选定页。']
        for n in ns:
            content = recognize(render(n), session, vocab)
            risks.extend(['', *page_risks(n, content)])
            files[f'第{n}页.txt'] = content
            pages.append(dict(page=n, confirmed=False))
            if not content:
                print(f'第{n}页未识别出文字，请裁切重试或对照原图补录。')
        doc = dict(version=1, source=Path(a.path).as_posix(), sha256=sha256(data).hexdigest(),
                   total=total, reviewed=False, pages=pages)
        target = '待核.ocr.json'
        files['逐页风险清单.txt'] = '\n'.join(risks) + '\n'
    check(sha256(read(doc['source'])).hexdigest() == doc['sha256'], '原件发生变化，请重新校对。')
    doc['digest'] = digest(doc)
    files[target] = json.dumps(doc, ensure_ascii=False, indent=2)
    out.mkdir()
    created = []
    try:
        for name, content in files.items():
            path = out/name
            with path.open('x', encoding='utf-8', newline='\n') as stream:
                created.append(path)
                stream.write(content)
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        out.rmdir()
        raise
    print(f"共 {len(doc['pages'])} 页。", '已保存核对稿。' if doc['reviewed'] else '请查看逐页风险清单，对照原图校对文字。')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.stderr.reconfigure(encoding='utf8')
    try:
        main()
    except ValueError as exc:
        sys.exit(str(exc) if type(exc) is ValueError or isinstance(exc, sources['Invalid']) else '文本或校对稿格式不符。')
    except Exception:
        sys.exit('离线识别失败，请检查文件、工作区授权、页面格式和安装资源。')
