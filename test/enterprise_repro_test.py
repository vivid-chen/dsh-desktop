"""S23 · offline source-to-statistic comparisons, including installation replay."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1] / 'packages/dsh-desktop-office/business-skills'
REPORT = Path(os.environ.get('DSH_TEST_REPORT',
              Path(os.environ.get('DSH_TEST_SKILLS', ROOT)) / 'enterprise-experiment/scripts/report.py')).resolve()


class Reproduction(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name, '课题')
        self.work.mkdir()
        self.src = self.work / '原表.csv'
        self.data = '组别,编号,位移,单位\n甲,1,1,mm\n甲,2,3,mm\n甲,3,private_marker,mm\n乙,4,0.2,cm\n'
        self.src.write_text(self.data, encoding='utf8')
        self.base = '基准/复算基准.json'

    def generate(self, name, *options, fail=False):
        cmd = [sys.executable, '-I', '-B', '-X', 'utf8', REPORT, '--out-dir', name, *options, '--', self.src.name]
        result = subprocess.run(cmd, cwd=self.work, encoding='utf8', capture_output=True, timeout=30)
        folder = self.work / name
        self.assertNotIn('private_marker', result.stdout + result.stderr)
        self.assertEqual(result.returncode != 0, fail, result.stderr)
        if fail:
            self.assertFalse(folder.exists())
            return result.stderr
        return (folder / '复现检查.md').read_text('utf8')

    def test_same_and_exclusions(self):
        initial = self.generate('基准', '--record')
        self.assertIn('未做跨次比较', initial)
        path = self.work / self.base
        original = path.read_bytes()
        self.assertNotIn(b'private_marker', original)
        info = json.loads(original)['record']
        self.assertEqual(info['sha256'], hashlib.sha256(self.src.read_bytes()).hexdigest())
        self.assertEqual(info['groups'][0]['mean'], 2)
        self.assertEqual(info['columns']['value'], '位移')
        check = self.generate('复核', '--compare', self.base)
        for phrase in ('复算一致', '第 4 行', '不是可计算', '仪器', '待人工核对', '基准', '本次'):
            self.assertIn(phrase, check)
        self.assertEqual(original, path.read_bytes())

    def test_same_mean_different_rows_and_units(self):
        self.generate('基准', '--record')
        self.src.write_text(self.data.replace(',1,1,', ',1,3,').replace(',2,3,', ',2,1,'), encoding='utf8')
        check = self.generate('交换', '--compare', self.base)
        self.assertNotIn('复算一致', check)
        for phrase in ('原件', '有差异', '第 2 行', '第 3 行'):
            self.assertIn(phrase, check)
        self.src.write_text(self.data, encoding='utf8')
        check = self.generate('改单位', '--compare', self.base, '--unit', 'cm')
        for phrase in ('目标单位', 'mm', 'cm', '0.2', '有差异'):
            self.assertIn(phrase, check)

    def test_xlsx_duplicate_policy(self):
        self.src = self.work / '测量.xlsx'
        wb = Workbook()
        wb.active.append(['编号', '位移(mm)'])
        for n in (1, 2, 2):
            wb.active.append([n, 2])
        wb.save(self.src)
        self.generate('基准', '--record')
        check = self.generate('改口径', '--compare', self.base, '--keep-duplicates')
        self.assertIn('重复编号', check)
        self.assertIn('有差异', check)
        self.assertIn('第 3 行', check)
        self.assertIn('第 4 行', check)

    def test_untrusted_baseline(self):
        self.generate('基准', '--record')
        path = self.work / self.base
        original = path.read_bytes()
        for index, rel in enumerate(('../外部.json', '缺失.json', '原表.csv')):
            self.generate('拒绝' + str(index), '--compare', rel, fail=True)
        data = json.loads(original)
        data['record']['groups'][0]['mean'] = 999
        path.write_text(json.dumps(data), encoding='utf8')
        self.assertIn('基准', self.generate('篡改', '--compare', self.base, fail=True))
        path.write_bytes(original[:-1])
        self.generate('截断', '--compare', self.base, fail=True)

    def test_recomputed_checksum_cannot_enable_paths(self):
        self.generate('基准', '--record')
        path = self.work / self.base
        data = json.loads(path.read_bytes())
        data['record']['options']['path'] = '../other.csv'
        data['checksum'] = hashlib.sha256(json.dumps(
            data['record'], ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        path.write_text(json.dumps(data), encoding='utf8')
        self.generate('路径注入', '--compare', self.base, fail=True)

    def test_settings_that_prevent_replay(self):
        self.generate('不允许空白单位', '--record', '--unit', ' mm ', fail=True)


if __name__ == '__main__':
    unittest.main()
