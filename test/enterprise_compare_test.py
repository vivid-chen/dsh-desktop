"""Synthetic materials only. Exercise installed or source scripts without a model."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(os.environ.get('DSH_TEST_EVIDENCE', Path(__file__).resolve().parents[1] /
    'packages/dsh-desktop-office/business-skills/enterprise-literature/scripts/evidence.py')).resolve()
BOOK = Path('初选/引用证据.json')
FILES = ['甲/试验.md', '乙/试验.md', '丙.txt', '丁.txt', '缺项.txt', '方法.txt']
TEXT = """题名：台架动态响应
研究对象：钢板试样。
方法：采用激光记录。
工况：恒温20 ℃。
指标：跨中位移。
样本量：12件。
结论：跨中位移降低。
局限：只试一种厚度。"""


class Compare(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(root.name)
        examples = [TEXT, TEXT.replace('降低', '上升'), TEXT.replace('跨中位移降低', '未观察到跨中位移降低'),
                    TEXT.replace('20 ℃', '40 ℃'), '结论：跨中位移降低。', '方法：在室温 20 ℃ 下进行测试。\n结论：跨中位移上升。']
        for name, content in zip(FILES, examples):
            path = Path(name)
            path.parent.mkdir(exist_ok=True)
            path.write_text(content, encoding='utf8')
        self.cli('--out-dir', '初选', '--', *FILES)
        self.data = json.loads(BOOK.read_text(encoding='utf8'))

    def cli(self, *args, ok=True):
        proc = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', SCRIPT, *args],
                              capture_output=True, encoding='utf8', timeout=30)
        self.assertEqual(proc.returncode == 0, ok, proc.stderr)
        for forbidden in ('跨中位移', '试验.md'):
            self.assertNotIn(forbidden, proc.stdout + proc.stderr)
        return proc.stderr

    def test_report(self):
        self.cli('--review', BOOK, '--out-dir', '核查', '--', *FILES)
        result = Path('核查/证据核查与深度对比.md').read_text(encoding='utf8')
        for text in ('同名', '题录', '局限', '未观察到跨中位移降低', '第7行', '20 ℃', '条件线索'):
            self.assertIn(text, result)
        for row in self.data['evidence']:
            self.assertIn(row['id'], result)
        for pair, text in [('A / B', '潜在分歧'), ('A / C', '否定'), ('A / D', '工况'), ('A / E', '证据不足')]:
            line = next(x for x in result.splitlines() if pair in x)
            self.assertIn(text, line)
            if pair != 'A / B':
                self.assertNotIn('潜在分歧', line)
        self.cli('--review', BOOK, '--out-dir', '核查', '--', *FILES, ok=False)

    def test_allowlist_and_tampering(self):
        rows = self.data['evidence']
        for k, val in [('quote', '原文没有这个引句。'), ('loc', '第2页'), ('id', 'E00'), ('path', '未授权.md')]:
            Path('改.json').write_text(json.dumps(dict(self.data, evidence=[dict(rows[0], **{k: val})])), encoding='utf8')
            self.cli('--review', '改.json', '--out-dir', '越权', '--', *FILES, ok=False)
        self.cli('--review', BOOK, '--out-dir', '越权', '--', *FILES[1:], ok=False)
        self.cli('--review', BOOK, '--out-dir', '../越权', '--', *FILES, ok=False)
        self.cli('--review', BOOK, '--out-dir', '越权', ok=False)
        Path(FILES[0]).write_text(TEXT + '\n修订', encoding='utf8')
        self.assertIn('版本', self.cli('--review', BOOK, '--out-dir', '越权', '--', *FILES, ok=False))
        self.assertFalse(Path('越权').exists())

    def test_no_implicit_access(self):
        api = runpy.run_path(str(SCRIPT))
        with patch.dict(api['verify'].__globals__, read_source=lambda _: self.fail('unexpected source read')):
            with self.assertRaises(ValueError):
                api['verify'](BOOK, allowed={FILES[0]})

    def test_plain_language_and_cross_format(self):
        files = ['甲/台架.md', '乙/台架.txt']
        for path, temp, effect in zip(files, ('20', '40'), ('观察到', '未观察到')):
            Path(path).write_text(f'方法：在常温 {temp} ℃下采用激光位移计测量跨中稳态位移。\n'
                                  f'结论：加装支撑后，{effect}跨中稳态位移降低。', encoding='utf8')
        self.cli('--out-dir', '选句', '--', *files)
        self.cli('--review', '选句/引用证据.json', '--out-dir', '核查', '--', *files)
        report = Path('核查/证据核查与深度对比.md').read_text(encoding='utf8')
        line = next(x for x in report.splitlines() if 'A / B' in x)
        for token in ('同名', '条件线索不同', '核准', '否定', '样本量'):
            self.assertIn(token, line)
        self.assertNotIn('补选研究对象、工况', line)


if __name__ == '__main__':
    unittest.main()
