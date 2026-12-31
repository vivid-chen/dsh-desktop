"""Offline reconciliation, exercising only synthetic examples."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from openpyxl import Workbook, load_workbook

ROOT = Path(os.environ.get('DSH_TEST_SKILLS', Path(__file__).resolve().parents[1] /
            'packages/dsh-desktop-office/business-skills')).resolve()
SCRIPT = ROOT / 'enterprise-finance/scripts/finance.py'
EXP = '明细编号 票号 票面金额 票面币种 票面口径 票据出处 报销金额 报销币种 报销口径 报销出处 核实状态'.split()
CON = '合同编号 约定主体 约定金额 约定币种 约定口径 约定期限 约定付款 合同出处 登记主体 登记金额 登记币种 登记口径 登记期限 登记付款 登记出处 核实状态'.split()
BILL = 'B01 0001 20.10 CNY 含税 票据甲第1页 20.1 CNY 含税 申请单第6行 原件已核'.split()
DEAL = 'H01 甲方 40 CNY 含税 2026-12-31 分期 合同甲第3页 甲方 40.00 CNY 含税 2026-12-31 分期 台账第9行 逐页已核'.split()


def sample(contract=False):
    wb = Workbook()
    ws = wb.active
    ws.title = '合同登记' if contract else '报销登记'
    ws.append(CON if contract else EXP)
    if contract:
        ws.append(DEAL)
        ws.append(['H02', *DEAL[1:7], '合同乙第5页', '乙方', '41', 'CNY', '含税',
                   '2027-01-01', '一次付清', '台账第10行', '原件已核'])
    else:
        ws.append(BILL)
        ws.append(['B02', '0002', '20.10', *BILL[3:5], '票据乙第1页', '20.11', *BILL[7:9], '申请单第7行', BILL[-1]])
        ws.append(['B03', '0002', *BILL[2:5], '票据乙第1页', *BILL[6:9], '申请单第8行', BILL[-1]])
        ws.append(['B04', '0004', None, *BILL[3:5], '票据丁第1页', '0', *BILL[7:9], '申请单第9行', BILL[-1]])
        ws.append(['B05', '0005', *BILL[2:5], '扫描件第2页', '21', *BILL[7:9], '申请单第10行', '待核'])
    return wb


class Finance(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)

    def tool(self, *args):
        log = StringIO()
        with patch.object(sys, 'argv', [str(SCRIPT), *args]), patch('socket.socket.connect', side_effect=AssertionError), \
                redirect_stdout(log), redirect_stderr(log):
            try:
                runpy.run_path(str(SCRIPT), run_name='__main__')
            finally:
                for secret in ('票据甲', '合同乙', '私密'):
                    self.assertNotIn(secret, log.getvalue())

    def check(self, wb, mode='expense', out='成果'):
        wb.save('私密.xlsx')
        self.tool('check', '--mode', mode, '--input', '私密.xlsx', '--confirmed', '--out', out)
        return load_workbook(out+'/核对.xlsx')

    def test_blank(self):
        for mode, header in [('expense', EXP), ('contract', CON)]:
            self.tool('blank', '--mode', mode, '--out', mode)
            book = load_workbook(mode+'/登记.xlsx')
            self.assertEqual(list(book.active.values), [tuple(header)])
            with self.assertRaises(SystemExit):
                self.check(book, mode)

    def test_expenses(self):
        book = self.check(sample())
        self.assertEqual(book.sheetnames, ['核对清单', '报销登记'])
        rows = list(book.active.values)[1:]
        self.assertEqual(rows[-1][0], 'B01')
        self.assertIn('未见差异', str(rows[-1]))
        self.assertEqual(sum('重复票号' in str(r) for r in rows), 2)
        for word in ('0.01', '票据乙第1页', '申请单第7行', '报销登记第3行', '金额差异'):
            self.assertIn(word, str(rows[0]))
        self.assertIn('票面金额', str(rows[2]))
        for row in rows[2:4]:
            self.assertNotIn('金额差异', str(row))
        self.assertIn('待核', str(rows[3]))
        self.assertEqual(list(book['报销登记'].values), list(sample().active.values))

    def test_contract(self):
        rows = list(self.check(sample(True), 'contract').active.values)
        self.assertIn('未见差异', str(rows[2]))
        for word in ('主体', '期限', '付款', '金额差异', '合同乙第5页', '台账第10行'):
            self.assertIn(word, str(rows[1]))

    def test_incomplete_or_unconfirmed_locations(self):
        wb = sample()
        wb.active.delete_rows(2, 5)
        for i, label in enumerate(('第2页', '未核扫描件第1页', '票据第1页（待核）', '12页', '待确认第2行')):
            row = [f'F{i}', f'T{i}', *BILL[2:]]
            row[5 if i % 2 else 9] = label
            wb.active.append(row)
        results = list(self.check(wb).active.values)[1:]
        self.assertEqual(len(results), 5)
        for row in results:
            self.assertEqual(row[1], '待复核')
            self.assertIn('无法定位', row[2])
            self.assertFalse(row[-1])

    def test_no_inference(self):
        wb = sample()
        ws = wb.active
        ws.delete_rows(3, 4)
        ws.append([])
        ws.append(['B01', '0002', '100', 'USD', '未税', *BILL[5:]])
        ws.append(['B03', '0003', '100', *BILL[3:5], '', *BILL[6:]])
        ws.append(['', '0004', *BILL[2:]])
        ws.append(['B05', '0005', '1e3', *BILL[3:]])
        rows = str(list(self.check(wb).active.values))
        for word in ('编号重复', '币种', '口径', '票据出处', '明细编号', '报销登记第4行', '金额格式'):
            self.assertIn(word, rows)
        self.assertNotIn('金额差异', rows)
        self.assertNotIn('未见差异', rows)

    def test_decimal(self):
        wb = sample()
        wb.active['C2'] = '9007199254740993.01'
        wb.active['G2'] = '9007199254740993.00'
        self.assertIn('-0.01', str(list(self.check(wb).active.values)[1]))

    def test_boundaries(self):
        wb = sample()
        wb.save('私密.xlsx')
        for args in [('--input', '私密.xlsx'), ('--input', '../私密.xlsx', '--confirmed'),
                     ('--input', str(Path('私密.xlsx').resolve()), '--confirmed')]:
            with self.assertRaises(SystemExit):
                self.tool('check', '--mode', 'expense', '--out', '成果', *args)
        for value in ('=SUM(1)', '@私密'):
            wb.active['C2'] = value
            with self.assertRaises(SystemExit):
                self.check(wb)
        self.assertFalse(Path('成果').exists())
        with self.assertRaises(SystemExit):
            self.check(sample(), out='../越界')
        self.check(sample())
        old = Path('成果/核对.xlsx').read_bytes()
        with self.assertRaises(SystemExit):
            self.check(sample(True), 'contract')
        self.assertEqual(Path('成果/核对.xlsx').read_bytes(), old)


if __name__ == '__main__':
    unittest.main()
