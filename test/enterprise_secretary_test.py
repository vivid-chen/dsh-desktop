from datetime import datetime
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

ROOT = Path(os.environ.get('DSH_TEST_SKILLS', Path(__file__).resolve().parents[1] /
            'packages/dsh-desktop-office/business-skills')).resolve()
SCRIPT = ROOT / 'enterprise-secretary/scripts/secretary.py'


class Secretary(unittest.TestCase):
    def run_tool(self, *args):
        with patch.object(sys, 'argv', [str(SCRIPT), *args]), patch('socket.socket.connect', side_effect=AssertionError):
            runpy.run_path(str(SCRIPT), run_name='__main__')

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        self.run_tool('--out-dir', '模板')
        self.w = load_workbook('模板/登记表.xlsx')
        self.t, self.m = self.w['任务书'], self.w['材料登记']
        self.t.append(['A', '开题', '甲', '2026-03-02', '报告', 'V2', '任务书第3页'])
        self.m.append(['A', '报告', 'V1', '已签审', '已完成', '清单第4行'])

    def check(self, out):
        self.w.save('材料.xlsx')
        self.run_tool('材料.xlsx', '--as-of', '2026-03-03', '--out-dir', out)
        return load_workbook(out+'/验收检查.xlsx')

    def test_followup(self):
        self.t.append(['B', '中期', '', datetime(2026,3,3), '图纸'])
        self.t.append(['C', '终期', '乙', '2026-02-30'])
        self.m.append(['X', '图纸'])
        self.w = self.check('初查')
        text = str(list(self.w['逐项检查'].values))
        for key in ['逾期', '版本不符', '今天到期', '缺件', '日期无效', '未关联', '责任人', '任务书第2行', '材料登记第2行']:
            self.assertIn(key, text)
        self.w['材料登记']['C2'] = 'V2'
        for sample in ['已完成','未完成','无','未提交']:
            self.w['材料登记']['E2'] = sample
            self.assertIn('完成依据', str(list(self.check('二查'+sample)['逐项检查'].values)[1]))
        self.w['材料登记']['E2'] = '签批单第1页'
        self.assertIn('待人工验收', str(list(self.check('三查')['逐项检查'].values)[1]))
        with self.assertRaises(SystemExit):
            self.check('初查')

    def test_conflicts(self):
        self.t.append(['A', '另一条'])
        self.m.append(['A', '图纸'])
        self.assertIn('重号', str(list(self.check('核对')['逐项检查'].values)))
        self.t.delete_rows(3)
        self.assertIn('多份', str(list(self.check('冲突')['逐项检查'].values)))

    def test_rollover(self):
        self.run_tool('--meeting', '--out-dir', '会议')
        form = load_workbook('会议/登记表.xlsx')
        def run(folder, *args):
            form.save('本月.xlsx')
            self.run_tool('--meeting', '本月.xlsx', '--out-dir', folder, '--as-of', '2026-03-03', *args)
            return str(list(load_workbook(folder+'/会议督办.xlsx')['督办台账'].values))
        ws = form['本次会议']
        ws.append(['A','行动项','复测','甲','2026-02-28','推进中','','上次第1条'])
        ws.append(['B','行动项','复盘','乙','2026-03-03','已完成','','上次第2条'])
        ws.append(['C','建议','待议'])
        text = run('二月')
        self.assertIn('完成依据', text)
        self.assertNotIn('待议', text)
        ws.delete_rows(2, 3)
        ws.append(['B','行动项','复盘','乙','2026-03-03','已完成','回执第2页','本次第3条'])
        previous = ('--previous', '二月/会议督办.xlsx')
        text = run('三月', *previous)
        self.assertIn('逾期', text)
        self.assertIn('完成有据', text)
        self.run_tool('--meeting','三月/会议督办.xlsx','--as-of','2026-03-03','--out-dir','复查')
        self.assertIn('复测', str(list(load_workbook('复查/会议督办.xlsx')['督办台账'].values)))
        ws['D2'] = '甲'
        self.assertIn('冲突', run('冲突', *previous))

    def test_no_automatic_reopening(self):
        self.run_tool('--meeting', '--out-dir', '会')
        w = load_workbook('会/登记表.xlsx')
        ws = w['本次会议']
        ws.append(['A001','行动项','复测','甲','2026-02-28','已完成','验收单第2页','原会议第1条'])
        def run(folder, *previous):
            w.save('行动.xlsx')
            self.run_tool('--meeting', '行动.xlsx', '--as-of','2026-03-03','--out-dir',folder,*previous)
            book = load_workbook(folder+'/会议督办.xlsx')
            return list(book['接续清单'].values)[1:], list(book['督办台账'].values)[1:]
        original, _ = run('上期')
        previous = ('--previous','上期/会议督办.xlsx')
        self.assertEqual(run('未变', *previous)[0], original)
        for name,state,proof,origin in [('重开','未完成','验收单第2页','新会第2条'),
                                        ('抹除','已完成','','新会第2条'),('替换','已完成','其他证明','新会第2条'),
                                        ('删出处','已完成','验收单第2页','')]:
            with self.subTest(name=name):
                ws['F2'], ws['G2'], ws['H2'] = state, proof, origin
                records, checks = run(name, *previous)
                self.assertEqual(2, len(records))
                self.assertEqual(original[0], records[0])
                self.assertEqual((state, proof or None, origin or None), records[1][5:])
                self.assertEqual(['冲突待核']*2, [row[1] for row in checks])

    def test_gaps_and_hidden(self):
        self.t.append([])
        self.t.append(['B','期末'])
        result = self.check('留空')
        self.assertEqual('B', result['任务书']['A4'].value)
        self.assertIn('任务书第4行', str(list(result['逐项检查'].values)))
        self.t.row_dimensions[4].hidden = True
        with self.assertRaises(SystemExit):
            self.check('隐藏')

    def test_suggestion(self):
        self.run_tool('--meeting', '--out-dir', '会')
        w = load_workbook('会/登记表.xlsx')
        w['本次会议'].append(['X','建议','延期','甲','2026-01-01','已完成'])
        w['本次会议'].append(['X','行动项','开会','甲','2026-01-01','已完成','已完成','第3行'])
        w.save('行动.xlsx')
        self.run_tool('--meeting', '行动.xlsx','--out-dir','汇总')
        result = load_workbook('汇总/会议督办.xlsx')
        self.assertNotIn('延期', str(list(result['接续清单'].values)))
        self.assertNotIn('完成有据', str(list(result['督办台账'].values)))

    def test_unsafe(self):
        for field, value in [('value', '=1+1'), ('value', '+cmd'), ('value', 'x'*501),
                             ('hyperlink', 'https://example.invalid/')]:
            setattr(self.t['C2'], field, value)
            with self.assertRaises(SystemExit):
                self.check('拒绝')
        self.assertFalse(Path('拒绝').exists())
        for args in [('../材料.xlsx',), ('--out-dir', '../越界'), ('--out-dir', '..'), ('--as-of', '昨日')]:
            with self.assertRaises(SystemExit):
                self.run_tool(*args)


if __name__ == '__main__':
    unittest.main()
