"""Offline source locations. All names refer to files under the current workspace."""
from hashlib import sha256
from io import BytesIO
import logging
import os
from pathlib import Path
import re
import stat
from zipfile import ZipFile


MAX_BYTES = 16 * 1024 * 1024
MAX_TEXT = 2_000_000
MAX_BLOCKS = 50_000


class Invalid(ValueError):
    pass


def local_file(path):
    if not isinstance(path, (str, Path)) or not str(path).isprintable():
        raise Invalid('请使用工作区内的相对文件名。')
    file = Path(path)
    if (file.anchor or not file.parts or '\\' in file.as_posix() or ':' in str(path)
            or any(p.endswith((' ', '.')) or Path(p).is_reserved() for p in file.parts)):
        raise Invalid('仅允许工作区内的相对路径，请去掉盘符、链接或上级目录。')
    root = current = Path.cwd()
    for part in file.parts:
        current /= part
        info = current.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise Invalid('请提供工作区内的原文件，不使用链接或目录联接。')
    if not stat.S_ISREG(info.st_mode) or not current.resolve().is_relative_to(root):
        raise Invalid('请选择工作区中的单个常规文件。')
    if info.st_size > MAX_BYTES:
        raise Invalid('文件超过 16 MiB，请拆分后保留原始页码对应表。')
    return file, info


def same_version(first, current):
    # Windows stat and fstat can disagree on ctime for an unchanged copied file.
    return (os.path.samestat(first, current) and first.st_size == current.st_size
            and first.st_mtime_ns == current.st_mtime_ns)


def pdf(data, notes):
    try:
        from pypdf import PdfReader
    except ImportError:
        raise Invalid('缺少离线 PDF 组件，请修复安装资源或使用可定位的文字版。') from None
    # Parser warnings can contain document fragments. Surface location-only hints instead.
    logger = logging.getLogger('pypdf')
    propagate = logger.propagate
    sink = logging.NullHandler()
    logger.addHandler(sink)
    logger.propagate = False
    try:
        doc = PdfReader(BytesIO(data))
        if doc.is_encrypted:
            raise Invalid('PDF 已加密，请在获准后提供可读副本。')
        if len(doc.pages) > 500:
            raise Invalid('PDF 超过 500 页，请分卷处理并保留原始页码对应表。')
        notes.append('按 PDF 物理页从 1 计数。文字层可能有错字、栏序或断行差异，请回原页核查。')
        for i, page in enumerate(doc.pages, 1):
            loc = f'PDF第{i}页'
            try:
                text = page.extract_text()
            except Exception:
                notes.append(f'{loc} 文字提取异常，已跳过，请检查原页。')
                continue
            if (not text.strip() or '\ufffd' in text or '\x00' in text or
                    re.fullmatch(r'[\s–-]*(?:第|page)?\s*\d+(?:\s*(?:/|of)\s*\d+)?\s*页?[\s–-]*', text, re.I)):
                notes.append(f'{loc} 无可用文字或字形缺失，请核对扫描页或提供文字版。')
                continue
            yield loc, text
    finally:
        logger.removeHandler(sink)
        logger.propagate = propagate


def docx(data, notes):
    from lxml import etree
    # Parse only the main document part. Never traverse package relationships.
    with ZipFile(BytesIO(data)) as package:
        names = package.namelist()
        if names.count('word/document.xml') != 1 or len(names) > 4000:
            raise Invalid('无法确定 Word 正文，请重新另存为 DOCX。')
        info = package.getinfo('word/document.xml')
        if info.file_size > MAX_BYTES:
            raise Invalid('Word 正文结构过大，请按章节拆分。')
        root = etree.fromstring(package.read(info), parser=etree.XMLParser(
            resolve_entities=False, no_network=True, load_dtd=False, recover=False))
    if root.getroottree().docinfo.doctype:
        raise Invalid('不读取含外部声明的 Word 正文，请另存为纯文本。')
    w = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    body = root.find(w + 'body')
    if body is None:
        raise Invalid('无法读取 DOCX 正文，请另存为普通 Word 文档或纯文本。')
    notes.append('Word 正文段号含空段，表格另按表号和行号定位。未读页眉、脚注及图片。')

    def paragraph(p):
        for node in p.iter():
            if node.tag in (w+'vanish', w+'webHidden', w+'del', w+'ins', w+'moveFrom', w+'moveTo',
                            w+'fldChar', w+'fldSimple', w+'txbxContent', w+'instrText'):
                return None
        return ''.join(node.text or '' if node.tag == w+'t' else '\t' if node.tag == w+'tab'
                       else '\n' if node.tag in (w+'br', w+'cr') else '' for node in p.iter())

    def cell(c):
        if c.find(w+'tbl') is not None:
            return None
        parts = [paragraph(p) for p in c.findall(w+'p')]
        return None if None in parts else '\n'.join(parts)

    pnum = tnum = 0
    for item in body:
        if item.tag == w+'p':
            pnum += 1
            text = paragraph(item)
            if text is None:
                notes.append(f'正文第{pnum}段含隐藏内容、域或修订，已跳过，请提供定稿。')
            elif text.strip():
                yield f'正文第{pnum}段', text
        elif item.tag == w+'tbl':
            tnum += 1
            for n, row in enumerate(item.findall(w+'tr'), 1):
                cells = [cell(c) for c in row.findall(w+'tc')]
                if None in cells or row.find(f'{w}trPr/{w}del') is not None:
                    notes.append(f'表{tnum}第{n}行结构复杂或含修订，已跳过。')
                elif any(c.strip() for c in cells):
                    yield f'表{tnum}第{n}行', '\t'.join(cells)
        elif item.tag != w+'sectPr':
            notes.append('另有复杂 Word 内容未解析，请另存文字版核对。')


def plain(data):
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise Invalid('请将 TXT 或 Markdown 另存为 UTF-8 编码。') from None
    for n, line in enumerate(text.splitlines(), 1):
        if line.strip():
            yield f'第{n}行', line


def read_source(path):
    """Return original text blocks and the digest of the exact bytes parsed."""
    try:
        file, before = local_file(path)
        if file.name.lower().endswith('.ocr.json'):
            import runpy
            reader = Path(__file__).resolve().parents[2] / 'enterprise-ocr/scripts/scan.py'
            if reader.resolve(strict=True) != reader:
                raise Invalid('请检查离线 OCR 安装目录。')
            try:
                return runpy.run_path(str(reader))['read_reviewed'](file)
            except ValueError as exc:
                raise Invalid(str(exc)) from None
        if re.fullmatch(r'第\d+页\.txt', file.name, re.I) and (file.parent/'待核.ocr.json').exists():
            raise Invalid('这是 OCR 校对页，请逐页对照扫描件并确认，再使用已核.ocr.json。')
        kind = file.suffix.lower()
        if kind not in {'.pdf', '.docx', '.txt', '.md'}:
            raise Invalid('请提供文字 PDF、DOCX、UTF-8 TXT 或 MD 文件。')
        with file.open('rb') as source:
            if not same_version(before, os.fstat(source.fileno())):
                raise Invalid('读取前文件已变化，请检查版本后重试。')
            data = source.read(MAX_BYTES + 1)
            if len(data) != before.st_size or not same_version(before, os.fstat(source.fileno())):
                raise Invalid('文件过大或读取中发生变化，请检查版本后重试。')
        notes, blocks = [], []
        length = 0
        records = pdf(data, notes) if kind == '.pdf' else docx(data, notes) if kind == '.docx' else plain(data)
        for loc, text in records:
            length += len(text)
            if length > MAX_TEXT or len(blocks) >= MAX_BLOCKS:
                raise Invalid('正文超过 200 万字符或 5 万个定位区段，请按章节拆分。')
            if any(ord(c) < 32 and c not in '\t\r\n' for c in text):
                raise Invalid('正文含无法核对的控制字符，请提供可读文字版。')
            blocks.append({'loc': loc, 'text': text})
        if not blocks:
            raise Invalid('没有可核对的文字，请提供可读原件或在内网完成 OCR 后人工核对。')
        if not same_version(before, local_file(path)[1]):
            raise Invalid('读取中文件已变化，请检查版本后重试。')
        return {'path': file.as_posix(), 'sha256': sha256(data).hexdigest(),
                'blocks': blocks, 'warnings': notes}
    except Invalid:
        raise
    except (FileNotFoundError, PermissionError, NotADirectoryError):
        raise Invalid('找不到材料或访问权限不足，请重新选择已获授权的文件。') from None
    except Exception:
        raise Invalid('材料无法读取，请核对文件类型、加密状态及文件完整性。') from None
