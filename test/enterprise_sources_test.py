"""Synthetic full-text inputs only. Run with the prepared Python, -I -B."""
import hashlib
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from docx import Document

script = Path(os.environ.get('DSH_TEST_SOURCES', Path(__file__).resolve().parents[1] /
    'packages/dsh-desktop-office/business-skills/enterprise-literature/scripts/sources.py'))
read = runpy.run_path(str(script))['read_source']


def make_pdf(path, pages, password=None):
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
    pdf = PdfWriter()
    for text in pages:
        page = pdf.add_blank_page(612, 792)
        if not text:
            continue
        font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
            NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
        page['/Resources'][NameObject('/Font')] = DictionaryObject({NameObject('/F'): font})
        stream = DecodedStreamObject()
        stream.set_data(f'BT /F 12 Tf 20 680 Td ({text}) Tj ET'.encode('ascii'))
        page[NameObject('/Contents')] = pdf._add_object(stream)
    if password:
        pdf.encrypt(password)
    pdf.write(str(path))


def fixtures(root):
    root.mkdir(exist_ok=True)
    make_pdf(root / '模拟研究A.pdf', ['Synthetic study A', None, 'Methods: 12 samples. Conclusion: displacement increased.'])
    paper = Document()
    paper.add_heading('模拟研究B', 0)
    paper.add_paragraph('')
    paper.add_paragraph('结论：位移下降，尚需重复验证。')
    table = paper.add_table(rows=1, cols=2)
    table.cell(0, 0).text = '方法：低温循环'
    table.cell(0, 1).text = '样本量：8'
    paper.save(root / '模拟研究B.docx')
    (root / '仅题录.txt').write_text('题录：模拟研究C，正文未提供。', encoding='utf-8')


class Sources(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(folder.name)

    def test_pdf(self):
        fixtures(Path('样例'))
        p = Path('样例/模拟研究A.pdf')
        raw = p.read_bytes()
        d = read(str(p))
        self.assertEqual(d['path'], '样例/模拟研究A.pdf')
        self.assertEqual(d['sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual([b['loc'] for b in d['blocks']], ['PDF第1页', 'PDF第3页'])
        self.assertIn('12 samples', d['blocks'][1]['text'])
        self.assertIn('第2页', str(d['warnings']))
        self.assertEqual(raw, p.read_bytes())

    def test_rejects_unreadable_pdf(self):
        for pages, pwd, reason in [([None], None, '文字'), (['private'], 'pw', '加密')]:
            make_pdf('a.pdf', pages, pwd)
            with self.assertRaisesRegex(ValueError, reason):
                read('a.pdf')
        Path('a.pdf').write_bytes(b'%PDF-1.7\n')
        with self.assertRaises(ValueError):
            read('a.pdf')

    def test_word(self):
        fixtures(Path('.'))
        d = read('模拟研究B.docx')
        self.assertEqual([b['loc'] for b in d['blocks']], ['正文第1段', '正文第3段', '表1第1行'])
        self.assertIn('8', d['blocks'][-1]['text'])
        self.assertIn('位移下降', d['blocks'][1]['text'])

    def test_malformed_docx(self):
        with ZipFile('bad.docx', 'w') as z:
            z.writestr('word/document.xml', '<!DOCTYPE malicious><x/>')
        with self.assertRaises(ValueError):
            read('bad.docx')

    def test_word_hidden_text(self):
        doc = Document()
        doc.add_paragraph('模拟研究')
        doc.add_paragraph().add_run('不可引').font.hidden = True
        doc.save('a.docx')
        d = read('a.docx')
        self.assertEqual(len(d['blocks']), 1)
        self.assertIn('第2段', str(d['warnings']))

    def test_page_numbers_are_not_full_text(self):
        make_pdf('a.pdf', ['1', '2'])
        with self.assertRaisesRegex(ValueError, '文字'):
            read('a.pdf')

    def test_text(self):
        file = Path('参考.MD')
        file.write_bytes(b'\xef\xbb\xbfFirst\r\n\r\nLast')
        d = read(file)
        self.assertEqual(d['blocks'], [{'loc':'第1行','text':'First'}, {'loc':'第3行','text':'Last'}])
        file.write_text('changed')
        self.assertNotEqual(read(file)['sha256'], d['sha256'])
        file.unlink()
        with self.assertRaises(ValueError):
            read(file)

    def test_preserved_timestamp(self):
        f = Path('copy.txt')
        f.write_text('copy')
        os.utime(f, (1_600_000_000, 1_600_000_000))
        self.assertEqual(read(f)['blocks'][0]['text'], 'copy')

    def test_limits(self):
        for data in [b'\x00', b'\xff', b'  ', b'A'*2_000_001, b'A'*17_000_000]:
            Path('a.txt').write_bytes(data)
            with self.assertRaises(ValueError):
                read('a.txt')

    def test_paths(self):
        Path('a.txt').write_text('private')
        for bad in ['../a.txt', Path('a.txt').absolute(), '.', 'http://invalid/', 'a.txt:xxx', 'a.xls']:
            with self.assertRaises(ValueError):
                read(bad)
        Path('sub').mkdir()
        Path('sub/doc.txt').write_text('private')
        if os.name == 'nt':
            subprocess.run(['cmd.exe', '/c', 'mklink', '/J', 'link', 'sub'], check=True, stdout=subprocess.DEVNULL)
        else:
            Path('link').symlink_to('sub')
        with self.assertRaises(ValueError):
            read('link/doc.txt')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--fixtures':
        fixtures(Path(sys.argv[2]))
    else:
        unittest.main()
