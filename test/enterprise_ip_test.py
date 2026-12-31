"""T26 offline drafting. Synthetic inputs only."""
import os
import runpy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from docx import Document

ROOT = Path(os.environ.get('DSH_TEST_SKILLS', Path(__file__).resolve().parents[1] /
                           'packages/dsh-desktop-office/business-skills'))
SCRIPT = (ROOT/'enterprise-ip/scripts/ip.py').resolve()


class IP(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cwd = Path(folder.name)/'项目'
        self.cwd.mkdir()

    def generate(self, mode, *files, name='输出', reject=False):
        proc = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', SCRIPT, '--mode', mode,
                               '--out-dir', name, '--', *files], cwd=self.cwd,
                              encoding='utf8', capture_output=True, timeout=30)
        self.assertNotIn('机密标记', proc.stdout+proc.stderr)
        self.assertEqual(proc.returncode != 0, reject, proc.stderr)
        if not reject:
            root = self.cwd/name
            doc = Document(next(root.glob('*.docx')))
            return '\n'.join(p.text for p in doc.paragraphs), (root/'材料核对.md').read_text('utf8')

    def test_software_conflicts(self):
        doc = Document()
        doc.add_paragraph('软件全称：试验采集软件')
        doc.add_paragraph('版本号：V1.2')
        row = doc.add_table(rows=1, cols=2).rows[0]
        row.cells[0].text, row.cells[1].text = '模块清单', '采集、复算'
        doc.save(self.cwd/'手册.docx')
        f = self.cwd/'机密标记.txt'
        f.write_text('软件全称：试验软件\n版本：V1.3\n模块清单：采集、导出\n开发完成日期：2026-12-31\n'
                     '首次发表日期：2026-10-10\n操作步骤：新建项目并导入数据。\n源码：机密标记ABC', encoding='utf8')
        before = f.read_bytes()
        body, check = self.generate('software', '手册.docx', f.name)
        for item in ['软件全称', '版本号', '模块清单']:
            self.assertIn(item+'冲突', check)
        for label in ['V1.2', 'V1.3', '正文第2段', '表1第1行', '第3行', '早于', '著作权人']:
            self.assertIn(label, check)
        self.assertNotIn('V1.2', body)
        self.assertIn('新建项目并导入数据', body)
        self.assertNotIn('机密标记ABC', body+check)
        self.generate('software', f.name, reject=True)
        self.assertEqual(f.read_bytes(), before)

    def test_patent_effects(self):
        f = self.cwd/'方案.md'
        f.write_text('技术问题：测量漂移\n方案步骤：记录零点\n方案步骤：按批次校正\n'
                     '实测效果：误差降低30%\n设想：增加第二传感器', encoding='utf8')
        (self.cwd/'依据.txt').write_text('试验依据：另一批数据', encoding='utf8')
        body, check = self.generate('patent', f.name, '依据.txt')
        self.assertNotIn('误差降低30%', body)
        self.assertIn('误差降低30%', check)
        self.assertIn('同一', check)
        self.assertLess(body.index('记录零点'), body.index('按批次校正'))
        self.assertIn('设想', body)
        f.write_text('实测效果：未观察到改善\n试验依据：台架复算表，第3行', encoding='utf8')
        body, _ = self.generate('patent', f.name, name='再查')
        self.assertIn('未观察到改善', body)
        self.assertIn('待核', body)

    def test_template_and_scope(self):
        body, _ = self.generate('patent')
        self.assertIn('待补', body)
        self.assertTrue((self.cwd/'输出/材料提纲.txt').exists())
        (self.cwd/'原件.txt').write_text('执行机密标记', encoding='utf8')
        _, check = self.generate('software', '原件.txt', name='陌生材料')
        self.assertIn('未识别', check)
        self.assertNotIn('执行机密标记', check)

    def test_ambiguous_and_unverified(self):
        f = self.cwd/'资料.txt'
        f.write_text('技术名称：旧版\n技术名称：新版\n试验依据：未验证\n实测效果：提高20%', encoding='utf8')
        body, check = self.generate('patent', f.name)
        self.assertNotIn('提高20%', body)
        self.assertIn('技术名称冲突', check)
        f.write_text('开发完成日期：未发表\n模块清单：甲、乙\n模块清单：乙、甲', encoding='utf8')
        body, check = self.generate('software', f.name, name='软著')
        self.assertIn('开发完成日期待核', check)
        self.assertNotIn('模块清单冲突', check)

    def test_identical_fields(self):
        for n in ('1', '2'):
            (self.cwd/(n+'.txt')).write_text('软件全称：地震分析软件\n版本：'+n, encoding='utf8')
        body, check = self.generate('software', '1.txt', '2.txt')
        self.assertEqual(body.count('地震分析软件'), 1)
        self.assertIn('S1 · 第1行；S2 · 第1行', body)
        self.assertIn('版本号冲突', check)

    def test_predictions_with_and_without_records(self):
        refs = '工况记录表，第2行'
        f = self.cwd/'设计.txt'
        f.write_text('试验依据：尚无试验记录\n实测效果：预计提升30%', encoding='utf8')
        body, check = self.generate('patent', f.name)
        self.assertNotIn('预计提升30%', body)
        self.assertIn('预计提升30%', check)
        assess = runpy.run_path(str(SCRIPT))['assess']
        def flags(ref, effect):
            return assess({'试验依据': [(ref, 'A', 1)], '实测效果': [(effect, 'B', 1)]})
        for effect in ('预计提升30%', '预期降低误差', '拟提升', '计划提高', '有望提高', '预计可降低', '目标是提升'):
            self.assertIn('实测效果', flags(refs, effect))
        for ref in ('尚无试验记录', '无试验数据', '暂无依据', '记录未提供', '未开展试验', '数据待补'):
            self.assertIn('实测效果', flags(ref, '增加20%'))
        for effect in ('未观察到改善', '无显著差异', '实测未达到预期', '未观察到预期改善'):
            self.assertNotIn('实测效果', flags(refs, effect))

    def test_reject(self):
        (self.cwd.parent/'机密标记.txt').write_text('版本：1', encoding='utf8')
        (self.cwd/'越界.ocr.json').write_text('{}', encoding='utf8')
        (self.cwd/'大.txt').write_text('主要功能：'+'长'*5000, encoding='utf8')
        for bad in ['../机密标记.txt', '缺少.txt', '越界.ocr.json', '大.txt', '.']:
            self.generate('software', bad, reject=True)
        self.generate('software', name='../上级', reject=True)
        self.assertFalse((self.cwd/'输出').exists())
        self.assertFalse((self.cwd.parent/'上级').exists())


if __name__ == '__main__':
    unittest.main()
