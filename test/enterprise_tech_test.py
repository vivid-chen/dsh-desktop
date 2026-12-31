"""S25 synthetic manifests and installation checks."""
import os, json, subprocess, sys, tempfile, unittest
from pathlib import Path
from docx import Document
from PIL import Image

ROOT = Path(os.environ.get('DSH_TEST_SKILLS', Path(__file__).resolve().parents[1] / 'packages/dsh-desktop-office/business-skills'))
SCRIPT = (ROOT / 'enterprise-tech-report/scripts/tech.py').resolve()


class Tech(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.data = dict(title='模拟软件', report_id='0201', report_type='software_test', sections=[
            dict(level=1, title='条件', paragraphs=['private_marker'], figures=[dict(path='位置.png', caption='测点')],
                 tables=[dict(headers=['行', '值'], rows=[[1, 0]], caption='测量')])])

    def render(self, name, *args, fail=False):
        p = self.work / '资料.json'
        p.write_text(json.dumps(self.data), encoding='utf8')
        raw = p.read_bytes()
        r = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', SCRIPT, '--out-dir', name, *args, '--', p.name],
                           cwd=self.work, capture_output=True, encoding='utf8', timeout=25)
        self.assertEqual(r.returncode != 0, fail, r.stderr)
        self.assertNotIn('private_marker', r.stderr + r.stdout)
        self.assertEqual(raw, p.read_bytes())
        return self.work / name

    def test_types_and_fields(self):
        Image.new('RGB', (50, 80)).save(self.work / '位置.png')
        for kind in ['software_test', 'software_research', 'software_manual', 'requirements_design']:
            self.data['report_type'] = kind
            root = self.render(kind, '--image', '位置.png')
            doc = Document(root / '科技报告.docx')
            self.assertEqual(len(doc.sections), 5)
            self.assertEqual(len(doc.inline_shapes), 1)
            for token in ['REF ', 'SEQ ', 'TOC ', '待核', 'private_marker', 'NUMPAGES']:
                self.assertIn(token, doc._element.xml)
            self.assertIn('PAGE', doc.sections[-1].footer._element.xml)
            self.assertIn('待核', (root / '待核清单.md').read_text('utf8'))
            self.assertEqual(doc.tables[1].cell(1, 1).text, '0')

    def test_no_implicit_read_or_overwrite(self):
        (self.work / '位置.png').write_bytes(b'not a picture')
        root = self.render('存档')
        doc = root / '科技报告.docx'
        before = doc.read_bytes()
        self.assertIn('待补图', Document(doc)._element.xml)
        self.render('存档', fail=True)
        self.assertEqual(before, doc.read_bytes())
        self.render('坏图', '--image', '位置.png', fail=True)

    def test_reject_invalid(self):
        self.render('../越界', fail=True)
        self.render('坏图', '--image', '../位置.png', fail=True)
        for n, value in enumerate([[], [{'level': 3}], [{'level': 1, 'title': '异常', 'tables': [{}]}]]):
            self.data['sections'] = value
            self.assertFalse(self.render(str(n), fail=True).exists())

    def test_empty_prose_and_unproven_status(self):
        self.data['sections'] = [dict(level=1, title='目标', paragraphs=['   '], bullets=['\t'])]
        self.data['evidence'] = [
            dict(claim='演练', type=t, source=s, status='已验收')
            for t, s in [('源码', '待补'), ('源代码', '功能甲第 3 行'), ('验收', '<<待填写>>'),
                         ('验收', '验收单第 3 页')]]
        root = self.render('待核')
        doc = Document(root / '科技报告.docx')
        notes = (root / '待核清单.md').read_text('utf8')
        for i in (1, 2, 3):
            with self.subTest(i=i):
                self.assertEqual(doc.tables[-1].cell(i, 4).text, '待核')
                self.assertIn(f'补核证据 {i}', notes)
        self.assertEqual(doc.tables[-1].cell(4, 4).text, '已验收')
        self.assertIn('补第 1 章正文', notes)
        self.assertIn('待核补正文', doc._element.xml)

    def test_evidence_not_a_grant(self):
        self.data['evidence'] = [dict(claim='功能演示', type='源码', status='已验收'),
                                 dict(claim='测试记录', source='样本甲第 3 页', type='测试', status='人工复核待办')]
        self.data['source_roots'] = ['../other']
        self.data['sections'][0]['figures'][0]['path'] = '../other/demo.png'
        root = self.render('证据')
        doc = Document(root / '科技报告.docx')
        self.assertEqual(doc.tables[-1].cell(1, 4).text, '待核')
        self.assertIn('补核证据 1', (root / '待核清单.md').read_text('utf8'))
        self.assertNotIn('../other', doc._element.xml)
        self.assertEqual(doc._element.xml.count('w:pgNumType w:fmt="decimal" w:start="1"'), 1)
        self.assertNotIn('w:pgNumType w:fmt="upperRoman" w:start="1"', doc._element.xml)


if __name__ == '__main__':
    unittest.main()
