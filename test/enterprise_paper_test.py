import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile
from docx import Document
from openpyxl import load_workbook

ROOT = Path(os.environ.get('DSH_TEST_SKILLS', Path(__file__).resolve().parents[1] /
            'packages/dsh-desktop-office/business-skills')).resolve()
BOOK = '文献对比/引用证据.json'


class Paper(unittest.TestCase):
    def invoke(self, name, *args, ok=True):
        script = ROOT / ('enterprise-' + ('paper' if name == 'paper' else 'literature')) / 'scripts' / (name + '.py')
        res = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', script, *args],
                             capture_output=True, encoding='utf8', timeout=50)
        self.assertEqual(res.returncode == 0, ok, res.stderr)
        self.assertNotIn('显著', res.stdout + res.stderr)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        Path('甲.md').write_text('方法：测量 8 个试件。\n结论：未发现显著差异。', encoding='utf8')
        Path('题录.txt').write_text('题录信息\n结论：显著差异。', encoding='utf8')
        self.invoke('evidence', '甲.md', '题录.txt')

    def test_review(self):
        self.invoke('paper', BOOK)
        file = Path('论文初稿/论文初稿.docx')
        text = ZipFile(file).read('word/document.xml').decode()
        for word in ('未发现显著差异', '第2行', 'w:bookmarkStart', 'w:anchor', '甲.md'):
            self.assertIn(word, text)
        for word in ('题录.txt', '图 1', '本组试验结果'):
            self.assertNotIn(word, text)
        self.assertEqual(list(file.parent.iterdir()), [file])
        before = file.read_bytes()
        self.invoke('paper', BOOK, ok=False)
        self.assertEqual(before, file.read_bytes())

    def test_reject(self):
        self.invoke('paper', BOOK, '--cite', 'E000000000000', ok=False)
        data = json.loads(Path(BOOK).read_text('utf8'))
        data['evidence'][0]['loc'] = '第9行'
        Path('错页.json').write_text(json.dumps(data), encoding='utf8')
        self.invoke('paper', '错页.json', ok=False)
        Path('甲.md').write_text('结论：显著差异。', encoding='utf8')
        self.invoke('paper', BOOK, ok=False)
        self.assertFalse(Path('论文初稿').exists())

    def test_contrast(self):
        rows = json.loads(Path(BOOK).read_text('utf8'))['evidence']
        method = next(r['id'] for r in rows if r['topic'] == '方法')
        result = next(r['id'] for r in rows if r['topic'] == '结论')
        self.invoke('paper', BOOK, '--contrast', method, '伪造短语', result, '显著差异', ok=False)
        self.invoke('paper', BOOK, '--contrast', method, '试件', result, '显著差异')
        doc = Document('论文初稿/论文初稿.docx')
        self.assertIn('“试件”与“显著差异”', next(p.text for p in doc.paragraphs if '研究问题' in p.text))

    def test_update(self):
        for out, last, mean in [('初稿', 3, 2), ('重跑', 7, 4)]:
            data = Path('位移.csv')
            data.write_text(f'工况,位移(mm)\n甲,1\n甲,{last}\n乙,2\n乙,\n', encoding='utf8')
            digest = hashlib.sha256(data.read_bytes()).hexdigest()
            self.invoke('paper', BOOK, '--data', data, '--out-dir', out)
            folder = Path(out)
            file = folder / '论文初稿.docx'
            self.assertIn(digest, ZipFile(file).read('word/document.xml').decode())
            doc = Document(file)
            self.assertIn('均值极差', ''.join(p.text for p in doc.paragraphs))
            self.assertTrue(doc.inline_shapes)
            self.assertEqual(float(doc.tables[0].cell(1, 2).text), mean)
            self.assertEqual(load_workbook(folder/'试验分析.xlsx', data_only=True).worksheets[0]['C6'].value, mean)
            self.assertIn(f'data-mean="{mean}.0"', (folder/'分组对比.svg').read_text('utf8'))
            self.assertIn('第 5 行', (folder/'分析简报.md').read_text('utf8'))


if __name__ == '__main__':
    unittest.main()
