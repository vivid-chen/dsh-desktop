"""Exercise the actual Python CLI and reopen each file independently."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from docx import Document
from openpyxl import load_workbook

SCRIPT = Path(__file__).resolve().parents[1] / "packages/dsh-desktop-office/business-skills/enterprise-monthly-report/scripts/monthly.py"


class Report(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "workspace"
        self.root.mkdir()
        self.source = self.root / "汇总.json"
        row = dict(project="装置", department="一处", progress="复核中", amount="12万元", task="确认",
                   owner="", due="2026-12-03", conflict=True, sources=["一.docx · 表1第2行", "二.md · 第3行"])
        self.data = dict(version=1, month="2026-11", summary="完成安装复测", warnings=["归属待核"],
                         rows=[row, dict(row, department="二处", amount="13万元", task="=1+2",
                                         owner="赵工", due="", sources=["三.xlsx · 明细!2"])])

    def invoke(self, source="汇总.json", dest="月报"):
        self.source.write_text(json.dumps(self.data), encoding="utf8")
        original = self.source.read_bytes()
        result = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), source, "--out-dir", dest],
                                cwd=self.root, capture_output=True, timeout=25)
        self.assertEqual(original, self.source.read_bytes())
        self.assertNotIn("装置".encode(), result.stderr + result.stdout)
        return result.returncode

    def test_editable_report(self):
        self.assertEqual(self.invoke(), 0)
        target = self.root / "月报"
        doc = Document(target / "2026-11月报.docx")
        content = "\n".join([p.text for p in doc.paragraphs] +
                            [cell.text for table in doc.tables for row in table.rows for cell in row.cells])
        for word in ["12万元", "13万元", "待定", "归属待核", "完成安装复测", "2026-12-03", "二.md · 第3行"]:
            self.assertIn(word, content)
        self.assertNotIn("25万元", content)
        book = load_workbook(target / "2026-11待办.xlsx")
        self.assertEqual(book.sheetnames, ["待办", "金额核对", "来源明细", "材料提示"])
        for sheet in book:
            self.assertTrue(sheet.freeze_panes and sheet.auto_filter.ref)
            self.assertFalse(any(c.data_type == "f" for row in sheet for c in row))
        actions = [c.value for row in book.active for c in row]
        self.assertIn("=1+2", actions)
        self.assertEqual(actions.count("待定"), 2)
        book.close()
        original = [f.read_bytes() for f in sorted(target.iterdir())]
        self.assertNotEqual(self.invoke(), 0)
        self.assertEqual(original, [f.read_bytes() for f in sorted(target.iterdir())])

    def test_without_actions_or_conflicts(self):
        self.data = dict(version=1, month="2026-11", warnings=[],
                         rows=[dict(self.data["rows"][0], task="", amount="", conflict=False)])
        self.assertEqual(self.invoke(), 0)
        doc = Document(self.root / "月报/2026-11月报.docx")
        self.assertIn("材料中未列明待办事项。", [p.text for p in doc.paragraphs])
        self.assertEqual(len(doc.tables), 0)
        book = load_workbook(self.root / "月报/2026-11待办.xlsx")
        self.assertEqual([s.max_row for s in book], [1, 1, 2, 1])
        book.close()

    def test_invalid_input_leaves_no_output(self):
        original = self.data
        for patch in [dict(rows=[]), dict(rows=[{}]), dict(month="2026-13"), dict(warnings="x"),
                      dict(summary="bad\x00text"), dict(rows=[dict(self.data["rows"][0], sources=[])])]:
            self.data = {**original, **patch}
            self.assertNotEqual(self.invoke(), 0)
            self.assertFalse((self.root / "月报").exists())
        self.data = dict(original, rows=[dict(original["rows"][0], sources=["一"] * 17000)])
        self.assertNotEqual(self.invoke(), 0)
        self.assertFalse((self.root / "月报").exists())

    def test_workspace(self):
        link = self.root / "linked"
        if os.name == "nt":
            subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", link, self.root.parent], check=True, capture_output=True)
        else:
            link.symlink_to(self.root.parent, target_is_directory=True)
        for out in ["../outside", "linked/outside", str(self.root / "outside")]:
            self.assertNotEqual(self.invoke(dest=out), 0)
        self.assertFalse((self.root.parent / "outside").exists())
        self.assertNotEqual(self.invoke(source=str(self.source)), 0)


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1].endswith("monthly.py"):
        SCRIPT = Path(sys.argv.pop()).resolve()
    unittest.main()
