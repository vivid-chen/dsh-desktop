import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch
from openpyxl import Workbook, load_workbook

ROOT = Path(os.environ.get('DSH_TEST_SKILLS', Path(__file__).resolve().parents[1] /
            'packages/dsh-desktop-office/business-skills')).resolve()
SCRIPT = ROOT/'enterprise-templates/scripts/templates.py'
BOOK = Path('目录/单位模板中心.xlsx')
HEADER = ['用途', '模板名称', '适用范围', '版本', '有效期至', '发布依据', '性质']


def sample(path):
    book = Workbook()
    sheet = book.active
    sheet.title = '单位登记'
    for row in [HEADER,
                ['通知', '会议通知', '办公室', 'V1', '2099-05-01', '甲文第1条', '正式'],
                ['通知', '会议通知', '办公室', 'V2', '2099-05-01', '乙文第2条', '正式'],
                ['通知', '作废通知', '办公室', 'V0', '2000-01-01', '', '正式'],
                ['通知', '通知示例', '办公室', 'V3', '2099-01-01', '甲文第3条', '正式'],
                ['科技报告', '研究报告', '课题组', 'V1', '2099-03-01', '丙文第1条', '正式'],
                ['归档', '卷内目录', '', '', '2025-02-29', '', '示例']]:
        sheet.append(row)
    with Path(path).open('xb') as stream:
        book.save(stream)


class Templates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        self.main = runpy.run_path(str(SCRIPT))['main']

    def invoke(self, *args, out='目录'):
        with patch.object(sys, 'argv', [str(SCRIPT), '--out-dir', out, *args]), patch('socket.socket.connect', side_effect=AssertionError):
            self.main()

    def test_catalog_and_reuse(self):
        self.invoke()
        book = load_workbook(BOOK)
        catalog = dict((r[0], str(r)) for r in list(book['模板目录'].values)[1:])
        for purpose, skill in [('通知', 'enterprise-official'), ('科技报告', 'enterprise-tech-report'),
                               ('归档', 'enterprise-archive'), ('报销', 'enterprise-finance')]:
            self.assertIn(skill, catalog[purpose])
        self.assertIn('government-notice', catalog['通知'])
        self.assertEqual(list(book['单位登记'].values), [tuple(HEADER)])
        self.invoke('--register', str(BOOK), '--purpose', '通知', out='重选')
        self.assertEqual(load_workbook('重选/单位模板中心.xlsx')['模板目录'].max_row, 2)
        with self.assertRaises(ValueError):
            self.invoke()

    def test_conflicting_versions_missing_source_and_examples(self):
        sample('登记.xlsx')
        self.invoke('--register', '登记.xlsx')
        book = load_workbook(BOOK)
        self.assertEqual(list(book['单位登记'].values), list(load_workbook('登记.xlsx').active.values))
        checks = [str(row) for row in list(book['核对结果'].values)[1:]]
        for index in (0, 1):
            self.assertIn('冲突', checks[index])
            self.assertIn('单位登记!' + str(index + 2), checks[index])
        self.assertIn('过期', checks[2])
        self.assertIn('缺发布依据', checks[2])
        self.assertIn('示例', checks[3])
        self.assertIn('候选', checks[4])
        self.assertIn('日期无效', checks[5])
        self.assertIn('缺版本', checks[5])

    def test_missing_basis_placeholders(self):
        sample('登记.xlsx')
        book = load_workbook('登记.xlsx')
        for i, marker in enumerate(('未填写', '—', '无依据'), 2):
            book.active[f'F{i}'] = marker
        book.save('占位.xlsx')
        self.invoke('--register', '占位.xlsx')
        for row in list(load_workbook(BOOK)['核对结果'].values)[1:4]:
            self.assertIn('缺发布依据', row[4])
            self.assertIn('暂停套用', row[5])

    def test_reject_formula_and_external_path(self):
        sample('登记.xlsx')
        book = load_workbook('登记.xlsx')
        book.active['F2'] = '=1+2'
        book.save('公式.xlsx')
        for path in ('公式.xlsx', str(Path('登记.xlsx').resolve())):
            with self.assertRaises(ValueError):
                self.invoke('--register', path)
            self.assertFalse(BOOK.exists())


if __name__ == '__main__':
    unittest.main()
