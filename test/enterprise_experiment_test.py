"""E01 real CSV and Excel cases, executed by the bundled interpreter."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from openpyxl import Workbook

SCRIPT = Path(__file__).resolve().parents[1] / 'packages/dsh-desktop-office/business-skills/enterprise-experiment/scripts/analyze.py'
api = runpy.run_path(str(SCRIPT))
collect, Invalid = api['analyze'], api['Invalid']


class Experiment(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        Path(temp.name, 'work').mkdir()
        os.chdir(Path(temp.name, 'work'))

    def csv(self, content):
        file = Path('数据.csv')
        file.write_text(content, encoding='utf-8-sig')
        return file

    def test_e01(self):
        file = self.csv('分组,编号,测量值,单位\n甲,A1,1,mm\n甲,,2,mm\n甲,,3,mm\n甲,A4,,mm\n'
                        '乙,A1,0.2,cm\n甲,A5,7,mm\n甲,A5,8,mm\n')
        original = file.read_bytes()
        data = collect(file)
        self.assertEqual(data['groups'], [dict(group='甲', n=3, mean=2, sd=1),
                                          dict(group='乙', n=1, mean=2, sd=None)])
        self.assertEqual(data['rows'][4]['factor'], 10)
        self.assertIn('缺失', data['rows'][3]['status'])
        for row in data['rows'][5:]:
            self.assertEqual(row['duplicates'], [7, 8])
            self.assertIsNone(row['value'])
        self.assertEqual(collect(file, keep_duplicates=True)['groups'][0]['n'], 5)
        self.assertEqual(file.read_bytes(), original)

    def test_selection(self):
        file = self.csv('批次,温度(℃),位移（mm）\nA,3,0\nA,6,1\nA,6,9900\n')
        with self.assertRaisesRegex(Invalid, '温度.*位移'):
            collect(file)
        self.assertEqual(collect(file, value='位移（mm）')['groups'][0]['n'], 3)
        self.assertEqual(collect(file, value='温度(℃)')['unit'], '℃')

    def test_units_errors_and_cli(self):
        file = self.csv('数值,单位\n0,毫米\n1000,μm\n0.003,m\n2,kg\nNaN,mm\n'
                        'private-marker,mm\n=5,mm\n1,\n')
        data = collect(file, unit='mm')
        self.assertEqual([r['value'] for r in data['rows']], [0, 1, 3] + [None]*5)
        cmd = [sys.executable, '-I', '-B', str(SCRIPT), str(file), '--unit', 'mm']
        check = subprocess.run(cmd, capture_output=True, check=True)
        self.assertNotIn(b'private-marker', check.stdout + check.stderr)
        self.assertEqual(json.loads(check.stdout)['groups'], data['groups'])
        self.assertEqual(collect(self.csv('读数\n1 mm\n2 cm\n'))['groups'][0]['mean'], 10.5)
        self.assertEqual(collect(self.csv('读数\n2\n5\n'))['groups'][0]['mean'], 3.5)

    def test_excel(self):
        book, path = Workbook(), Path('样本.xlsx')
        sheet = book.active
        sheet.title = '一组'
        sheet.append(['组别', '位移/mm', '备注'])
        for value in [0, 10, 20, '=3+3', '#REF!', '']:
            sheet.append(['A', value, 'note'])
        sheet.row_dimensions[4].hidden = True
        sheet.column_dimensions['C'].hidden = True
        book.create_sheet('二组')
        book.create_sheet('private-marker').sheet_state = 'hidden'
        book.save(path)
        with self.assertRaisesRegex(Invalid, '一组.*二组') as err:
            collect(path)
        self.assertNotIn('private-marker', str(err.exception))
        data = collect(path, sheet='一组')
        self.assertEqual(data['groups'][0]['mean'], 5)
        self.assertEqual(data['rows'][2]['raw'], '')
        self.assertTrue(all(row['value'] is None for row in data['rows'][2:]))
        self.assertNotIn('=3+3', str(data))

    def test_paths_and_empty(self):
        file = self.csv('数值\n无\n')
        for name in [file, file.resolve(), '../数据.csv', '不存在.xlsx']:
            with self.assertRaises(Invalid):
                collect(name)
        with self.assertRaisesRegex(Invalid, '重复'):
            collect(self.csv('编号,值\nA,2\nA,4\n'))
        with self.assertRaises(Invalid):
            collect(self.csv('组别,分组,读数\nA,B,3\n'))

    def test_guidance(self):
        data = self.csv('阶段,变形(mm),温升\n一,1,2\n二,2,3\n')
        with self.assertRaisesRegex(Invalid, '变形.*温升'):
            collect(data, value='错列')
        rows = collect(data, value='变形(mm)', group='阶段', unit='μm')['rows']
        self.assertEqual(rows[0]['value'], 1000)
        with self.assertRaisesRegex(Invalid, '单位'):
            collect(self.csv('实测值,单位\n1,mm\n2,MPa\n'))
        with self.assertRaisesRegex(Invalid, '单位'):
            collect(self.csv('实测值,单位\n1,mm\n'), unit='s')
        with self.assertRaisesRegex(Invalid, '表头'):
            collect(self.csv('1,2\n3,4\n'), value='1')

    def test_invalid_units_and_numbers(self):
        data = collect(self.csv('直径(mm)\n1e\n1.002\n0.2 cm\n'))
        self.assertEqual(data['groups'][0]['n'], 1)
        self.assertIn('单位', data['rows'][2]['status'])
        with self.assertRaisesRegex(Invalid, '数值列'):
            collect(self.csv('位移X(mm),位移Y(mm),位移\n1,2,3\n'))

    def test_underflow(self):
        data = collect(self.csv('值,单位\n1e-400,m\n-1e-400,m\n1e-320,μm\n1e-140,μm\n0,m\n-0.00e-400,μm\n1e-140,m\n'), unit='m')
        self.assertEqual([r['value'] for r in data['rows']], [None]*4 + [0, 0, 1e-140])
        self.assertIn('换算', data['rows'][3]['status'])
        extreme = collect(self.csv('值\n1e-999999999999999999999\n0e-999999999999999999999\n2\n'))
        self.assertEqual([r['value'] for r in extreme['rows']], [None, 0, 2])
        with self.assertRaisesRegex(Invalid, '过小'):
            collect(self.csv('值\n1e-400\n'))

    def test_source_units(self):
        results = collect(self.csv('直径(mm),单位\n1,mm\n2,cm\n'))
        self.assertIn('单位', results['rows'][1]['status'])
        file = self.csv('位移\n1\n2\n')
        with self.assertRaisesRegex(Invalid, 'source-unit'):
            collect(file, unit='mm')
        results = collect(file, source_unit='cm', unit='mm')
        self.assertEqual(results['groups'][0]['mean'], 15)
        self.assertIn('确认', str(results['warnings']))
        with self.assertRaises(Invalid) as ctx:
            collect(self.csv('位移\n无\n'))
        self.assertNotIn('keep-duplicates', str(ctx.exception))
        with self.assertRaisesRegex(Invalid, '第 2 行'):
            collect(self.csv('位移\n1,000\n'))
        bad = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', str(SCRIPT), '--unit'], capture_output=True)
        self.assertIn('参数', bad.stderr.decode())

    def test_link_rejection(self):
        target = Path.cwd().parent / 'external'
        target.mkdir()
        (target / 'data.csv').write_text('value\n2\n', encoding='utf8')
        if os.name == 'nt':
            subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', 'linked', str(target)], check=True, capture_output=True)
        else:
            Path('linked').symlink_to(target, target_is_directory=True)
        with self.assertRaisesRegex(Invalid, '链接'):
            collect('linked/data.csv')


if __name__ == '__main__':
    unittest.main()
