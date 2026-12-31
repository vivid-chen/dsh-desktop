import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(os.environ.get('DSH_TEST_SKILLS', Path(__file__).resolve().parents[1] /
            'packages/dsh-desktop-office/business-skills')).resolve()
SCRIPT = ROOT / 'enterprise-ocr/scripts/scan.py'
BOOK = Path('已核/已核.ocr.json')
DRAFT = Path('校对/待核.ocr.json')


def sample():
    font = next((p for p in [Path('C:/Windows/Fonts/msyh.ttc'), Path('/System/Library/Fonts/PingFang.ttc'),
                             Path('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc')] if p.is_file()), None)
    image = Image.new('RGB', (1300, 440), 'white')
    lines = ['台架试验记录', '结论：未发现明显差异。', '试件数量为 12 个。'] if font else ['Test report', 'Sample size 12']
    for i, line in enumerate(lines):
        ImageDraw.Draw(image).text((90, 50+i*94), line, font=ImageFont.truetype(str(font), 56) if font else ImageFont.load_default(54), fill='black')
    image.save('扫描.pdf', save_all=True, append_images=[image], resolution=150)
    image.save('扫描.png')
    return font


class Scan(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        self.api = runpy.run_path(str(SCRIPT))
        self.read = self.api['read_reviewed']
        self.font = sample()

    def invoke(self, *args):
        with patch.object(sys, 'argv', [str(SCRIPT), *map(str, args)]), patch('socket.socket.connect', side_effect=AssertionError):
            self.api['main']()

    def test_risks_by_physical_page(self):
        lines = ['编号 A0123\n金额 ￥12.50 元\n2026年12月1日 未批准', '']
        with patch.dict(self.api['main'].__globals__, engine=lambda: (None, None), recognize=lambda *_: lines.pop(0)):
            self.invoke('扫描.pdf', '--pages', '1,2', '--out-dir', '校对')
        risks = Path('校对/逐页风险清单.txt').read_text(encoding='utf8')
        for marker in ['待核', '第1页', '第1行', '编号', '第2行', '金额', '第3行', '日期', '否定词', '第2页', '未识别', '补录']:
            self.assertIn(marker, risks)
        self.assertNotIn('A0123', risks)
        self.assertNotIn('12.50', risks)
        with self.assertRaises(ValueError):
            self.read(str(DRAFT))

    def test_real_page(self):
        self.invoke('扫描.pdf', '--pages', 2, '--out-dir', '校对')
        risks = Path('校对/逐页风险清单.txt').read_text(encoding='utf8')
        self.assertIn('第2页', risks)
        self.assertNotIn('第1页', risks)
        with self.assertRaises(ValueError):
            self.read(str(DRAFT))
        line = Path('校对/第2页.txt')
        text = line.read_text(encoding='utf8')
        if self.font:
            self.assertIn('未发现', text)
        self.assertIn('12', text)
        line.write_text('结论：未发现明显差异。', encoding='utf8')
        with self.assertRaises(ValueError):
            self.invoke(DRAFT, '--confirm', 1, '--out-dir', '已核')
        self.invoke(DRAFT, '--confirm', 2, '--out-dir', '已核')
        d = self.read(str(BOOK))
        self.assertEqual(d['blocks'], [dict(loc='OCR第2页', text='结论：未发现明显差异。')])
        self.assertIn('扫描.pdf', str(d['warnings']))
        with self.assertRaises(ValueError):
            self.invoke(DRAFT, '--confirm', 2, '--out-dir', '已核')
        copy = BOOK.read_bytes()
        BOOK.write_text(copy.decode().replace('未发现', '发现'), encoding='utf8')
        with self.assertRaises(ValueError):
            self.read(str(BOOK))
        BOOK.write_bytes(copy)
        Path('扫描.pdf').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            self.read(str(BOOK))

    def test_paths_and_pages(self):
        for path, pages in [('扫描.pdf', '1,1'), ('扫描.pdf', '3'), ('扫描.png', '0'), ('../扫描.png', '1'),
                            (str(Path('扫描.png').resolve()), '1')]:
            with self.assertRaises(ValueError):
                self.invoke(path, '--pages', pages, '--out-dir', '校对')
        self.assertFalse(DRAFT.parent.exists())
        self.invoke('扫描.png', '--out-dir', '校对')
        self.assertIn('12', Path('校对/第1页.txt').read_text(encoding='utf8'))
        obj = json.loads(DRAFT.read_text(encoding='utf8'))
        obj['pages'] *= 2
        DRAFT.write_text(json.dumps(obj), encoding='utf8')
        with self.assertRaises(ValueError):
            self.invoke(DRAFT, '--confirm', 1, '--out-dir', '已核')

    def test_multiple_review(self):
        self.invoke('扫描.pdf', '--pages', '1,2', '--out-dir', '校对')
        with self.assertRaises(ValueError):
            self.invoke(DRAFT, '--confirm', '1', '--out-dir', '已核')
        Path('校对/第2页.txt').write_text('  ', encoding='utf8')
        with self.assertRaises(ValueError):
            self.invoke(DRAFT, '--confirm', '1,2', '--out-dir', '已核')
        Path('校对/第2页.txt').write_text('第2页校正内容。', encoding='utf8')
        self.invoke(DRAFT, '--confirm', '1,2', '--out-dir', '已核')
        obj = self.read(str(BOOK))
        self.assertEqual([b['loc'] for b in obj['blocks']], ['OCR第1页', 'OCR第2页'])
        with patch('os.fstat', side_effect=PermissionError), self.assertRaises(ValueError):
            self.read(str(BOOK))

    def test_blank_alpha_and_selection(self):
        with self.assertRaises(ValueError):
            self.invoke('扫描.png', '--pages', '', '--out-dir', '校对')
        image = Image.new('RGBA', (700, 240), (0,0,0,0))
        ImageDraw.Draw(image).text((40, 60), 'Sample 12', font=ImageFont.load_default(72), fill='black')
        image.save('透明.png')
        self.invoke('透明.png', '--out-dir', '透明')
        self.assertIn('12', Path('透明/第1页.txt').read_text(encoding='utf8'))
        Image.new('L', (400, 300), 255).save('空白.jpg')
        self.invoke('空白.jpg', '--out-dir', '空白')
        with self.assertRaises(ValueError):
            self.invoke('空白/待核.ocr.json', '--confirm', 1, '--out-dir', '已核')


if __name__ == '__main__':
    unittest.main()
