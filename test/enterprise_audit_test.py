import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile
from docx import Document
from PIL import Image, ImageDraw

ROOT = Path(os.environ.get('DSH_TEST_SKILLS', Path(__file__).resolve().parents[1] /
            'packages/dsh-desktop-office/business-skills')).resolve()
BOOK = '文献对比/引用证据.json'


def invoke(name, *args):
    folder = {'evidence': 'literature', 'scan': 'ocr'}.get(name, name)
    path = ROOT / ('enterprise-' + folder) / 'scripts' / (name + '.py')
    with patch.object(sys, 'argv', [str(path), *args]), patch('socket.socket.connect', side_effect=AssertionError):
        runpy.run_path(str(path), run_name='__main__')


class Audit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)

    def audit(self, name, folder, *args):
        invoke('audit', name, '--out-dir', folder, *args)
        return Path(folder, '引用核查.md').read_text('utf8')

    def test_native(self):
        p = Path('甲.md')
        p.write_text('方法：测量 8 个试件。\n结论：未发现显著差异。', encoding='utf8')
        invoke('evidence', '甲.md')
        invoke('paper', BOOK)
        draft = '论文初稿/论文初稿.docx'
        ok = self.audit(draft, '初核', '--evidence', BOOK)
        self.assertIn('一致 2', ok)
        self.assertNotIn('未发现', ok)
        with ZipFile(draft) as z:
            for i, (a,b) in enumerate([('未发现','发现'), ('[1 · 第2行]', '[1 · 第1行]'),
                    ('w:anchor="Source1"', 'w:anchor="Source2"'), ('[1 · 第2行]', ''),
                    ('SHA-256  ', 'SHA-256  1'), ('第1行 · E', '第1行 · A')]):
                with ZipFile('修改.docx', 'w') as zz:
                    for f in z.namelist():
                        v = z.read(f)
                        if f=='word/document.xml':
                            self.assertIn(a.encode(), v)
                            v = v.replace(a.encode(), b.encode(), 1)
                        zz.writestr(f, v)
                self.assertIn('## 优先修正', self.audit('修改.docx', str(i), '--evidence', BOOK))
        p.write_text('替换内容', encoding='utf8')
        with self.assertRaises(SystemExit):
            self.audit(draft, '换版', '--evidence', BOOK)
        self.assertFalse(Path('换版').exists())

    def test_generic(self):
        doc = Document()
        doc.add_paragraph('摘要见文献[3]。')
        doc.save('外部稿.docx')
        self.assertIn('第 1 段', self.audit('外部稿.docx', '清单'))
        with self.assertRaises(SystemExit):
            self.audit('外部稿.docx', '清单')

    def test_scan(self):
        image = Image.new('RGB', (800, 200), 'white')
        ImageDraw.Draw(image).text((30, 60), 'Methods: 8 samples.', fill='black', font_size=46)
        image.save('page.png')
        invoke('scan', 'page.png', '--out-dir', '校对')
        path = Path('校对/第1页.txt')
        path.write_text('结论：未发现\n明显差异。', encoding='utf8')
        read = runpy.run_path(str(ROOT/'enterprise-literature/scripts/sources.py'))['read_source']
        for f in [path, '校对/待核.ocr.json']:
            with self.assertRaises(ValueError):
                read(f)
        invoke('scan', '校对/待核.ocr.json', '--confirm', '1', '--out-dir', '核对')
        invoke('evidence', '核对/已核.ocr.json')
        self.assertIn('OCR第1页', Path(BOOK).read_text('utf8'))
        invoke('paper', BOOK)
        self.assertIn('一致 1', self.audit('论文初稿/论文初稿.docx', '核验', '--evidence', BOOK))
        Path('page.png').write_bytes(b'changed')
        with self.assertRaises(SystemExit):
            invoke('audit', '论文初稿/论文初稿.docx', '--evidence', BOOK)


if __name__ == '__main__':
    unittest.main()
