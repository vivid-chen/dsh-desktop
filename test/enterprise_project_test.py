import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile
from docx import Document
from openpyxl import load_workbook
from pptx import Presentation

ROOT = Path(os.environ.get('DSH_TEST_SKILLS', Path(__file__).resolve().parents[1] /
            'packages/dsh-desktop-office/business-skills')).resolve()
BOOK, DRAFT, REFS = '文献对比/引用证据.json', '论文初稿/论文初稿.docx', '工作台/题录补录.xlsx'


def invoke(name='project', *args):
    folder = 'literature' if name == 'evidence' else name
    path = ROOT / ('enterprise-' + folder) / 'scripts' / (name + '.py')
    with patch.object(sys, 'argv', [str(path), *args]), patch('socket.socket.connect', side_effect=AssertionError):
        runpy.run_path(str(path), run_name='__main__')


class Project(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        Path('甲.md').write_text('方法：对照 12 个试件。\n结论：未发现显著差异。', encoding='utf8')
        Path('乙.md').write_text('结论：另一组存在偏差。', encoding='utf8')
        invoke('evidence', '甲.md', '乙.md')

    def test_roundtrip(self):
        Path('表.csv').write_text('工况,编号,位移,单位\n甲,A,-2,mm\n乙,B,0,mm\n乙,C,4,mm\n', encoding='utf8')
        invoke('paper', BOOK, '--data', '表.csv')
        invoke('project', BOOK, '--draft', DRAFT, '--title', '<script>科研 & 复核', '--data', '表.csv')
        html = Path('工作台/项目首页.html').read_text('utf8')
        self.assertIn('&lt;script&gt;', html)
        self.assertNotIn('<script', html)
        self.assertIn('第2行', html)
        slides = Presentation('工作台/科研汇报.pptx')
        text = '\n'.join(shape.text for slide in slides.slides for shape in slide.shapes if shape.has_text_frame)
        for term in ['未发现显著差异', 'mm', '-2', '第2行']:
            self.assertIn(term, text)
        for file in Path('工作台').glob('*x'):
            with ZipFile(file) as z:
                for rel in (f for f in z.namelist() if f.endswith('.rels')):
                    self.assertNotIn(b'TargetMode="External"', z.read(rel))
        wb = load_workbook(REFS)
        for i, value in enumerate(['某甲', '题目A', '刊名', 2020, 8, 4, '1-3'], 3):
            wb.active.cell(2, i).value = value
        wb.save('已填.xlsx')
        invoke('project', BOOK, '--refs', '已填.xlsx', '--out-dir', '第二版')
        refs = '\n'.join(p.text for p in Document('第二版/参考文献.docx').paragraphs)
        self.assertIn('[1] 某甲. 题目A[J]. 刊名, 2020, 8(4): 1-3.', refs)
        self.assertIn('待补', refs)
        for cell, value in [('C2', '=1+1'), ('C2', '某甲'), ('B2', '错误来源'), ('J2', '错误摘要')]:
            wb = load_workbook('已填.xlsx')
            wb.active[cell] = value
            if cell == 'C2' and value == '某甲':
                wb.active[cell].hyperlink = 'https://example.invalid/'
            wb.save('异常.xlsx')
            with self.assertRaises(SystemExit):
                invoke('project', BOOK, '--refs', '异常.xlsx', '--out-dir', '拒绝')
        self.assertFalse(Path('拒绝').exists())
        Path('表.csv').write_text('工况,编号,位移,单位\n甲,A,3,mm\n', encoding='utf8')
        with self.assertRaisesRegex(SystemExit, '原表摘要'):
            invoke('project', BOOK, '--draft', DRAFT, '--data', '表.csv', '--out-dir', '冲突')
        with self.assertRaises(SystemExit):
            invoke('project', BOOK)

    def test_binds_to_draft_order_and_paginates(self):
        import json
        ids = [r['id'] for r in json.loads(Path(BOOK).read_text('utf8'))['evidence']]
        invoke('paper', BOOK, '--cite', ids[-1], '--cite', ids[0])
        invoke('project', BOOK, '--draft', DRAFT)
        self.assertEqual(load_workbook(REFS).active['B2'].value, '乙.md')
        Path('表.csv').write_text('工况,编号,位移,单位\n'+''.join(
            f'加载{i},A{i},{i},mm\n' for i in range(7)), encoding='utf8')
        invoke('project', BOOK, '--data', '表.csv', '--out-dir', '分组')
        self.assertEqual(len(Presentation('分组/科研汇报.pptx').slides), 6)

    def test_rejects_stale_and_untrusted(self):
        invoke('paper', BOOK)
        with ZipFile(DRAFT) as z, ZipFile('改.docx', 'w') as dest:
            for part in z.namelist():
                dest.writestr(part, z.read(part).replace(b'SHA-256  ', b'SHA-256  1') if part == 'word/document.xml' else z.read(part))
        for args in [('--draft', '改.docx'), ('--out-dir', '../上级'), ('--refs', '../表.xlsx')]:
            with self.assertRaises(SystemExit):
                invoke('project', BOOK, *args)
        Path('甲.md').write_text('方法：已发生变化。', encoding='utf8')
        with self.assertRaises(SystemExit):
            invoke('project', BOOK)
        self.assertFalse(Path('工作台').exists())


if __name__ == '__main__':
    unittest.main()
