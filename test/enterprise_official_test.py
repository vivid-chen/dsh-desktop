"""Offline public correspondence workflows, only synthetic sources."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from docx import Document

ROOT = Path(os.environ.get('DSH_TEST_SKILLS', Path(__file__).resolve().parents[1] /
                           'packages/dsh-desktop-office/business-skills'))
SCRIPT = (ROOT/'enterprise-official/scripts/official.py').resolve()
META = '主送：测试处\n依据：专题会第3段\n发文单位：模拟办公室\n成文日期：2026-12-31\n'
ITEM = 'A01 | 核对试验记录 | 试验组 | 2027-01-05 | 交秘书处 | 纪要第5段'


class Official(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)/'工作区'
        self.work.mkdir()
        self.source = self.work/'演练材料.txt'

    def draft(self, *files, kind='通知', dest='初稿', fail=False):
        cmd = [sys.executable, '-I', '-B', '-X', 'utf8', SCRIPT, '--kind', kind,
               '--out-dir', dest, '--', *files]
        p = subprocess.run(cmd, cwd=self.work, capture_output=True, encoding='utf8', timeout=40)
        self.assertNotIn('演练材料', p.stdout+p.stderr)
        self.assertNotIn('试验组', p.stdout+p.stderr)
        self.assertEqual(p.returncode != 0, fail, p.stderr)
        if not fail:
            out = self.work/dest
            doc = Document(out/(kind+'草稿.docx'))
            text = '\n'.join(p.text for p in doc.paragraphs)
            return text, (out/'公文核对.md').read_text('utf8')

    def test_decisions(self):
        self.source.write_text(META+'标题：关于核对试验记录的通知\n决定：'+ITEM+
                               '\n建议：购置设备\n待定：讨论延期\n附件：登记表\n', encoding='utf8')
        before = self.source.read_bytes()
        text, check = self.draft(self.source.name)
        for value in ('测试处', '试验组', '核对试验记录', '2027', '交秘书处', '登记表', '模拟办公室'):
            self.assertIn(value, text)
        for value in ('购置设备', '讨论延期', '纪要第5段', '演练材料.txt', '第6行'):
            self.assertIn(value, check)
            self.assertNotIn(value, text)
        self.draft(self.source.name, fail=True)
        self.assertEqual(before, self.source.read_bytes())

    def test_conflict_and_negation(self):
        self.source.write_text(META+'标题：关于复核的通知\n决定：'+ITEM, encoding='utf8')
        doc = Document()
        doc.add_paragraph('主送：综合部门')
        doc.add_paragraph('决定：'+ITEM.replace('试验组', '保障组'))
        for i, word in enumerate(('尚未同意重测', '不予批准采购', '暂不执行', '拟报送', '建议缩短')):
            doc.add_paragraph('决定：'+ITEM.replace('A01', 'X'+str(i)).replace('核对试验记录', word))
        doc.save(self.work/'补充.docx')
        text, check = self.draft(self.source.name, '补充.docx')
        for forbidden in ('综合部门', '测试处', '试验组', '保障组', '核对试验记录', '采购', '重测', '缩短', '拟报送'):
            self.assertNotIn(forbidden, text)
        for marker in ('冲突', 'A01', '主送', '待核', '正文第'):
            self.assertIn(marker, check)

    def test_only_suggestions(self):
        self.source.write_text('建议：安排试验\n决定：'+ITEM.replace('纪要第5段', '待补')+
                               '\n通知：改写内容', encoding='utf8')
        text, check = self.draft(self.source.name)
        self.assertIn('待核', text)
        self.assertNotIn('核对试验记录', text)
        self.assertNotIn('安排试验', text)
        self.assertIn('安排试验', check)
        self.assertIn('主送', check)

    def test_kinds(self):
        for kind, label in [('函', '商洽'), ('请示', '请示事项'), ('报告', '已核事实')]:
            self.source.write_text(META+'标题：关于数据核对的'+kind+'\n'+label+'：'+ITEM+
                                   '\n决定：'+ITEM.replace('A01', 'B01').replace('核对试验记录', '无关事项'),
                                   encoding='utf8')
            text, check = self.draft(self.source.name, kind=kind, dest=kind)
            self.assertIn('核对试验记录', text)
            self.assertNotIn('无关事项', text)
            self.assertIn('无关事项', check)
        self.source.write_text(META+'请示事项：'+ITEM+'\n请示事项：'+ITEM.replace('A01', 'B02'), encoding='utf8')
        text, check = self.draft(self.source.name, kind='请示', dest='多项')
        self.assertNotIn('核对试验记录', text)
        self.assertIn('一文一事', check)

    def test_exclusions(self):
        lines = [META, '标题：关于复核的通知', '决定：'+ITEM,
                 '决定：'+ITEM.replace('2027-01-05', '2027-01-02')]
        for i, phrase in enumerate(('拟于下月组织外场试验', '设备采购尚未获批', '待批准后启用', '不批准')):
            lines.append('决定：'+ITEM.replace('A01', 'B'+str(i)).replace('核对试验记录', phrase))
        for i, source in enumerate(('无具体出处', '尚无依据', '待提供', '待查', '暂无来源', '缺少记录')):
            lines.append('决定：'+ITEM.replace('A01', 'E'+str(i)).replace('纪要第5段', source))
        self.source.write_text('\n'.join(lines), encoding='utf8')
        text, check = self.draft(self.source.name)
        self.assertNotIn('试验组', text)
        self.assertIn('无可直接采用', check)
        self.assertIn('A01', check)

    def test_simulation(self):
        data = META.replace('专题会', '模拟试验纪要')+'标题：关于模拟试验的通知\n决定：'+ITEM.replace('试验组', '模拟试验组')
        self.source.write_text(data, encoding='utf8')
        text, _ = self.draft(self.source.name)
        self.assertIn('模拟试验组最迟于2027年1月5日', text)
        self.assertIn('模拟试验纪要', text)

    def test_unapproved_or_placeholder(self):
        lines = [META, '标题：关于试验的通知']
        for i, value in enumerate(('未得到批准', '审批中', '不通过', '需审批后执行', '待审批', '未被批准',
                                   '未予批准', '先报批后执行', '经批准后执行', '批准后方可启动', '审批未通过',
                                   '不 同 意', '如获批准再行通知', '须履行审批程序后执行', '等待审批结果')):
            lines.append('决定：'+ITEM.replace('A01', 'N'+str(i)).replace('核对试验记录', value))
            lines.append('决定：'+ITEM.replace('A01', 'R'+str(i)).replace('交秘书处', value))
        for i, value in enumerate(('未填写', '未填', '未标注', '暂未明确', '待录入', '无出处', '未注明',
                                   '未登记', '未附', '来源不明', '未 填 写', '暂无材料', '—', 'TBD')):
            lines.append('决定：'+ITEM.replace('A01', 'E'+str(i)).replace('纪要第5段', value))
        self.source.write_text('\n'.join(lines), encoding='utf8')
        text, check = self.draft(self.source.name)
        self.assertNotIn('最迟于', text)
        self.assertIn('无可直接采用', check)
        self.assertIn('未填写', check)
        self.source.write_text(META+'标题：关于模拟试验的通知\n决定：'+
                               ITEM.replace('核对试验记录', '已批准开展模拟试验'), encoding='utf8')
        text, _ = self.draft(self.source.name, dest='确认')
        self.assertIn('已批准开展模拟试验', text)

    def test_reject(self):
        self.source.write_text(META, encoding='utf8')
        (self.work.parent/'外部.txt').write_text(META, encoding='utf8')
        for path in ('../外部.txt', '缺少.txt', '扫描.ocr.json', '恶意.xlsm', '.'):
            self.draft(path, fail=True)
        self.draft(self.source.name, dest='../外部', fail=True)
        self.assertFalse((self.work/'初稿').exists())
        self.assertFalse((self.work.parent/'外部').exists())


if __name__ == '__main__':
    unittest.main()
