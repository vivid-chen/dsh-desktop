import os, subprocess, sys, tempfile, unittest
from pathlib import Path
from docx import Document
from openpyxl import load_workbook

ROOT = Path(os.environ.get('DSH_TEST_SKILLS', Path(__file__).resolve().parents[1] / 'packages/dsh-desktop-office/business-skills'))
SCRIPT = (ROOT / 'enterprise-archive/scripts/archive.py').resolve()


class Archive(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name) / '工作区'
        self.work.mkdir()

    def cli(self, folder, *paths, compare=False, bad=False):
        r = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', SCRIPT, '--out-dir', folder,
                            *(['--compare'] if compare else []), '--', *paths],
                           cwd=self.work, capture_output=True, encoding='utf8', timeout=30)
        self.assertEqual(bool(r.returncode), bad, r.stderr)
        self.assertNotIn('私密', r.stdout+r.stderr)
        return self.work/folder

    def register(self):
        f = self.cli('模板')/'归档登记.xlsx'
        book = load_workbook(f)
        row = ['001', '总结', 'A', '5', '内部', '审签表第2页', '目录第1项']
        book['应交'].append(row)
        book['实有'].append(row)
        return book, f

    def test_archive(self):
        b, f = self.register()
        b['实有']['C2'] = 'B'
        b['实有']['D2'] = '4'
        b['实有']['F2'] = '已签审'
        for tag, label in [('002', '私密'), ('003','月报'), ('003','重复')]:
            b['应交'].append([tag,label])
        b['实有'].append(['004','样本'])
        b['实有'].append([None,'报告'])
        b.save(f)
        before = f.read_bytes()
        out = self.cli('初查', '模板/归档登记.xlsx')
        book = load_workbook(out/'归档核对.xlsx')
        result = str(list(book['逐项核对'].values))
        for tag in ['版本','页数','签审','缺件','额外','重复','编号','应交第2行','实有第2行']:
            self.assertIn(tag,result)
        self.assertIn('缺件', Document(out/'归档说明.docx')._element.xml)
        self.cli('初查', '模板/归档登记.xlsx', bad=True)
        self.assertEqual(f.read_bytes(), before)

    def test_compare(self):
        doc = Document()
        doc.add_paragraph('软件全称　试验工具　[S1 · 第1行；S2 · 第1行]')
        row = doc.add_table(rows=1, cols=2).rows[0]
        row.cells[0].text, row.cells[1].text = '项目编号','0109'
        doc.add_paragraph('版本号　V1.0')
        doc.save(self.work/'草稿.docx')
        (self.work/'记录.txt').write_text('软件全称：试验工具\n版本号：V2.0\n单位：mm\n指标：=2+3',encoding='utf8')
        (self.work/'私密.md').write_text('无可识别信息',encoding='utf8')
        files = ['草稿.docx','记录.txt','私密.md']
        book = load_workbook(self.cli('结果',*files,compare=True)/'跨文档核对.xlsx')
        first = str(list(book['核对摘要'].values)[1])
        for term in ['版本号', 'S1', 'V1.0', 'S2', 'V2.0']:
            self.assertIn(term, first)
        result = str([list(ws.values) for ws in book])
        for tag in ['冲突','未识别','正文第1段','表1第1行','0109','第2行','V2.0','=2+3']:
            self.assertIn(tag,result)
        self.assertNotIn('试验工具　[',result)
        self.assertFalse(any(c.data_type=='f' for ws in book for row in ws for c in row))
        self.cli('越界','草稿.docx','../私密.txt',compare=True,bad=True)
        self.cli('重复','记录.txt','记录.txt',compare=True,bad=True)
        self.assertFalse((self.work/'越界').exists())

    def test_no_claims(self):
        for n in [1, 2]:
            (self.work/f'{n}.txt').write_text(f'版本号：待补材料{n}', encoding='utf8')
        output = self.cli('无值','1.txt','2.txt',compare=True)
        first = str(list(load_workbook(output/'跨文档核对.xlsx')['核对摘要'].values)[1])
        self.assertIn('未识别', first)
        self.assertNotIn('相同', first)

    def test_placeholder_sources(self):
        for n in ('甲','乙'):
            (self.work/n).mkdir()
            (self.work/n/'同名.txt').write_text(
                f'{n}\n版本号：—\n项目名称：未填写\n编制日期：待确认\n题名：？？\n软件全称：记录工具\n'
                + ('项目编号：待核' if n=='甲' else '项目编号：01'), encoding='utf8')
        output = self.cli('同名','甲/同名.txt','乙/同名.txt',compare=True)
        wb = load_workbook(output/'跨文档核对.xlsx')
        summary = {r[0]:r[1] for r in list(wb['核对摘要'].values)[1:]}
        self.assertEqual(summary['软件全称'],'已提取文字相同')
        self.assertEqual(summary['项目编号'],'证据不足')
        for tag in ['版本号','项目名称','编制日期','题名']:
            self.assertEqual(summary[tag], '未识别有效值')
        self.assertIn('同名材料', str(list(wb['来源'].values)))

    def test_placeholder_ids(self):
        b, f = self.register()
        ids = [None,'   ','—','未填','待确认','……','？？','（待补）','N/A','___','未 填 写','暂无','不详','XXX']
        for code in ids:
            for title in ['应交','实有']:
                b[title].append([code, '报告','1','1','内部','审签表第3行','清单1'])
        b.save(f)
        result = self.cli('缺号','模板/归档登记.xlsx')
        sheet = load_workbook(result/'归档核对.xlsx')['逐项核对']
        self.assertEqual(sum('补编号后再配对' in r[3] for r in list(sheet.values)[1:]),2*len(ids))

    def test_refuse(self):
        b, f = self.register()
        b['应交']['A2']='=1+2'
        b.save(f)
        self.cli('拒绝','模板/归档登记.xlsx',bad=True)
        self.cli('../拒绝',bad=True)
        self.assertFalse((self.work/'拒绝').exists())


if __name__ == '__main__':
    unittest.main()
