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
BOOK = '文献对比/引用证据.json'
TEXT = '合成测试材料\n方法：采用台架测量。\n样本量为12件。\n结论：位移上升。\n局限：只测试一种温度。'


def save(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False), encoding='utf8')


class Evidence(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(root.name)
        self.verify = runpy.run_path(str(SCRIPT))['verify']
        for folder, direction in [('甲', '上升'), ('乙', '下降'), ('副本', '上升')]:
            Path(folder).mkdir()
            Path(folder, '试验.md').write_text(TEXT.replace('上升', direction), encoding='utf8')
        Path('题录.md').write_text('仅题录。结论：不应被采纳。', encoding='utf8')

    def run_cli(self, *args, success=True):
        proc = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', SCRIPT, *args],
                              capture_output=True, encoding='utf8', timeout=30)
        self.assertEqual(success, proc.returncode == 0, proc.stderr)
        self.assertNotIn('位移上升', proc.stdout + proc.stderr)
        return proc

    def test_compare(self):
        self.run_cli('甲/试验.md', '乙/试验.md', '副本/试验.md', '题录.md')
        rows = self.verify(BOOK)
        self.assertEqual({r['path'] for r in rows}, {'甲/试验.md', '乙/试验.md'})
        self.assertTrue({'方法', '样本量', '结论', '局限'} <= {r['topic'] for r in rows})
        report = Path('文献对比/文献对比.md').read_text(encoding='utf8')
        for term in ('位移上升', '位移下降', '方向', '待补', '第4行'):
            self.assertIn(term, report)
        self.assertNotIn('不应被采纳', report)
        self.run_cli('--verify', BOOK)
        self.run_cli('甲/试验.md', success=False)
        self.assertEqual(self.verify(BOOK), rows)

    def test_integrity(self):
        self.run_cli('甲/试验.md')
        obj = json.loads(Path(BOOK).read_text(encoding='utf8'))
        row = obj['evidence'][0]
        self.assertEqual(self.verify(BOOK, [row['id']]), [row])
        for ids in [['E000000000000'], [row['id']] * 2]:
            with self.assertRaises(ValueError):
                self.verify(BOOK, ids)
        for change in [{'quote': '伪造来源。'}, {'loc': '第3行'}, {'id': '冒用'}, {'path': '题录.md'}]:
            save('变更.json', dict(obj, evidence=[dict(row, **change)]))
            with self.assertRaises(ValueError):
                self.verify('变更.json')
        save('变更.json', dict(obj, evidence=[row, row]))
        with self.assertRaises(ValueError):
            self.verify('变更.json')
        with patch('pathlib.Path.read_bytes', side_effect=PermissionError), self.assertRaises(ValueError):
            self.verify(BOOK)
        Path('甲/试验.md').write_text(TEXT + '\n新版本', encoding='utf8')
        with self.assertRaises(ValueError):
            self.verify(BOOK)
        Path('甲/试验.md').unlink()
        self.run_cli('--verify', BOOK, success=False)

    def test_context_and_bibliography(self):
        Path('原文.md').write_text('结论：本次复测未观察到位移随载荷增加而增大。\n参考文献\n结论：位移上升。', encoding='utf8')
        choice = dict(path='原文.md', loc='第1行', topic='结论', quote='位移随载荷增加而增大。')
        save('选句.json', [choice])
        self.run_cli('--select', '选句.json', '原文.md')
        row = self.verify(BOOK)[0]
        self.assertIn('未观察到', row['quote'])
        save('选句.json', [dict(choice, quote='位移上升。', loc='第3行')])
        self.run_cli('--out-dir', '误引', '--select', '选句.json', '原文.md', success=False)
        self.run_cli('--out-dir', '自动', '原文.md')
        self.assertEqual(len(self.verify('自动/引用证据.json')), 1)

    def test_metadata_only(self):
        for i, title in enumerate(['题录信息', '文献题录', '仅摘要', '仅供题录', '仅有题录', '摘要（未提供全文）']):
            Path(f'{i}.txt').write_text(f'{title}\n题名：位移\n结论：位移增加。', encoding='utf8')
        self.run_cli(*(f'{i}.txt' for i in range(6)))
        self.assertEqual(self.verify(BOOK), [])
        self.assertEqual(len(json.loads(Path(BOOK).read_text(encoding='utf8'))['pending']), 6)

    def test_page_context(self):
        api = self.verify.__globals__
        doc = dict(path='研究.pdf', sha256='0'*64, blocks=[
            dict(loc='PDF第1页', text='方法\n采用台架测试。\n结论\n未发现\n加载过程中发生位移上升。'),
            dict(loc='PDF第2页', text='2 参考文献\n其他文献指出位移上升。')])
        fields = dict(topic='结论', loc='PDF第1页', path='研究.pdf', quote='加载过程中发生位移上升。')
        self.assertIn('未发现', api['item'](doc, fields)['quote'])
        with self.assertRaises(ValueError):
            api['item'](doc, dict(fields, loc='PDF第2页', quote='位移上升。'))
        self.run_cli('甲/试验.md')
        with patch.dict(api, read_source=lambda _: (_ for _ in ()).throw(PermissionError())), self.assertRaises(ValueError):
            self.verify(BOOK)

    def test_select_search_and_escape(self):
        Path('甲/试验.md').write_text(TEXT + '\n结论：位移上升。\n限制 <a> ![x](https://invalid)', encoding='utf8')
        selection = [dict(path='甲/试验.md', loc=f'第{i}行', topic='结论', quote='结论：位移上升。') for i in (4, 6)]
        save('选句.json', selection)
        self.run_cli('--select', '选句.json', '甲/试验.md')
        self.assertEqual(len({r['id'] for r in self.verify(BOOK)}), 2)
        save('选句.json', [dict(selection[0], loc='第2行')])
        self.run_cli('--out-dir', '误引', '--select', '选句.json', '甲/试验.md', success=False)
        self.assertFalse(Path('误引').exists())
        self.run_cli('--out-dir', '搜索', '--find', '限制', '甲/试验.md')
        view = Path('搜索/文献对比.md').read_text(encoding='utf8')
        self.assertNotIn('<a>', view)
        self.assertNotIn('![x](', view)
        self.run_cli('--out-dir', '../越界', '甲/试验.md', success=False)
        self.run_cli('--out-dir', '异常', '--select', '../选句.json', '甲/试验.md', success=False)


if __name__ == '__main__':
    unittest.main()
