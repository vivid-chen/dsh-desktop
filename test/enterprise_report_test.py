import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

import openpyxl

REPORT = Path(os.environ.get('DSH_TEST_REPORT', Path(__file__).resolve().parents[1] /
    'packages/dsh-desktop-office/business-skills/enterprise-experiment/scripts/report.py')).resolve()


class Report(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / 'analyze.py').write_text('raise Exception("workspace")')

    def generate(self, folder, data, success=True):
        src = self.root / '测量.csv'
        src.write_text('组别,编号,位移,单位\n' + data, encoding='utf8')
        before = src.read_bytes()
        proc = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', REPORT, src.name, '--out-dir', folder],
                              cwd=self.root, capture_output=True, encoding='utf8', timeout=30)
        self.assertEqual(proc.returncode == 0, success, proc.stderr)
        self.assertEqual(before, src.read_bytes())
        return self.root / folder

    def test_recalculate(self):
        for revision, last, mean in [('初版', 3, 2), ('更新', 6, 3)]:
            folder = self.generate(revision, f'甲,a,1,mm\n甲,b,2,mm\n甲,c,{last},mm\n乙<&,d,0.2,cm\n甲,e,,mm')
            book = folder / '试验分析.xlsx'
            stats, rows = openpyxl.load_workbook(book).worksheets
            self.assertEqual(len(stats._charts), 1)
            series = stats._charts[0].series[0].val.numRef
            self.assertIn('$C$6:$C$7', series.f)
            self.assertEqual(series.numCache.pt[0].v, mean)
            self.assertIn('记录明细', stats['C6'].value)
            self.assertTrue(rows['H9'].value.startswith('='))
            stats, rows = openpyxl.load_workbook(book, data_only=True).worksheets
            self.assertEqual([stats['B6'].value, stats['C6'].value, rows['H9'].value], [3, mean, 2])
            self.assertIsNone(stats['D7'].value)
            self.assertIsNone(rows['H10'].value)
            svg = ET.parse(folder / '分组对比.svg')
            self.assertEqual(len(svg.findall('.//*[@data-row]')), 4)
            self.assertEqual(svg.find('.//*[@data-mean]').get('data-mean'), str(float(mean)))
            brief = (folder / '分析简报.md').read_text(encoding='utf8')
            self.assertIn(f'甲 | 3 | {mean} |', brief)
            self.assertIn('第 6 行', brief)

    def test_write_failure(self):
        (self.root / '测试.csv').write_text('位移(mm)\n1\n', encoding='utf8')
        script = runpy.run_path(str(REPORT))
        before = Path.cwd()
        self.addCleanup(os.chdir, before)
        os.chdir(self.root)
        with patch.object(sys, 'argv', ['report.py', '测试.csv']), patch('xlsxwriter.Workbook', side_effect=OSError):
            with self.assertRaises(OSError):
                script['main']()
        self.assertFalse((self.root / '试验分析结果').exists())

    def test_boundaries(self):
        data = '一,x,1,m\n一,x,2,m\n二,=1,3,m\n三,<script>,0,m\n四,{=1},4,m'
        folder = self.generate('安全', data)
        snapshot = (folder / '试验分析.xlsx').read_bytes()
        self.generate('安全', data, False)
        self.assertEqual(snapshot, (folder / '试验分析.xlsx').read_bytes())
        self.assertFalse(self.generate('无数据', '甲,b,,m', False).exists())
        self.generate('../不允许', data, False)
        rows = openpyxl.load_workbook(folder / '试验分析.xlsx').worksheets[1]
        self.assertEqual(next(c for c in rows['C'] if c.value == '=1').data_type, 's')
        self.assertEqual(next(c for c in rows['C'] if c.value == '{=1}').data_type, 's')
        self.assertIn('编号重复', (folder / '分析简报.md').read_text(encoding='utf8'))


if __name__ == '__main__':
    unittest.main()
