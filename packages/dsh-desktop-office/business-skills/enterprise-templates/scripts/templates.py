"""Local index of template workflows and explicitly provided registration metadata."""
import argparse
from collections import Counter
from datetime import date
from pathlib import Path
import re
import runpy
import sys

from openpyxl import Workbook

ledger = runpy.run_path(str(Path(__file__).resolve().parents[2]/'enterprise-secretary/scripts/ledger.py'))
REGISTER = ['用途', '模板名称', '适用范围', '版本', '有效期至', '发布依据', '性质']
DIRECTORY = ['用途', '所需材料', '目标技能', '可用入口（均非单位正式版）']
RESULT = ['出处', '用途', '模板名称', '版本', '核对结果', '下一步', '核对日']
CATALOG = [
    ('通知', '已确认事项、主送、责任人、期限和反馈要求', 'enterprise-official', '通知示例 government-notice'),
    ('请示', '主送、单一请示事项和理由', 'enterprise-official', '请示提纲'),
    ('报告', '主送、已核事实和出处', 'enterprise-official', '报告提纲'),
    ('函', '收函单位、商洽事项和依据', 'enterprise-official', '函件提纲'),
    ('会议纪要', '会议信息、决定和待办', 'meeting-recap', '纪要示例 meeting-minutes'),
    ('科技报告', '研究目标、试验条件、数据与结论出处', 'enterprise-tech-report', '研究报告或自测试报告框架'),
    ('验收', '任务书条款、交付清单、证明材料', 'enterprise-secretary', '验收台账'),
    ('归档', '归档要求、项目和材料清单', 'enterprise-archive', '归档核对表'),
    ('报销', '报销事项、票据和金额出处', 'enterprise-finance', '报销核对表'),
    ('合同', '主体、金额、期限与付款约定出处', 'enterprise-finance', '合同核对表'),
]
PURPOSES = [row[0] for row in CATALOG]


def check_rows(rows, purpose, today):
    counts = Counter(values[0] for _, values in rows)
    for i, values in rows:
        use, title, scope, version, expiry, basis, kind = values
        if purpose and use != purpose:
            continue
        issues = ['缺' + key for key, value in zip(REGISTER, values)
                  if value.upper() in ('', '待核', '待定', '未知', '无', '待补', '待确认', '未填写', '—',
                                       '无依据', '未提供', '暂无', '无出处', '不详', '/', 'N/A', '待补充')]
        if use not in PURPOSES:
            issues.append('用途与目录不符')
        if use and counts[use] > 1:
            issues.append('同用途冲突，核对适用范围与版本')
        if expiry:
            try:
                if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', expiry):
                    raise ValueError
                if date.fromisoformat(expiry) < today:
                    issues.append('已过期')
            except ValueError:
                issues.append('日期无效')
        if kind != '正式' or re.search('示例|样例|样稿|范例|草稿|government-notice|meeting-minutes', ' '.join(values), re.I):
            issues.append('示例或性质未核实，不能作为正式版')
        yield [f'单位登记!{i}', use, title, version, '；'.join(issues) or '候选，尚未核实',
               '暂停套用，核准后重新登记' if issues else '核对发布原件、适用范围和现行版本后由本人选择', today.isoformat()]


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--out-dir', required=True)
    parser.add_argument('--purpose', choices=PURPOSES)
    parser.add_argument('--register')
    args = parser.parse_args()
    out = ledger['output'](args.out_dir)
    rows = []
    if args.register is not None:
        rows = ledger['read'](args.register, {'单位登记': REGISTER}, ('模板目录', '核对结果'))['单位登记']
    catalog = [r for r in CATALOG if not args.purpose or r[0] == args.purpose]
    today = date.today()
    checks = list(check_rows(rows, args.purpose, today))
    if not checks:
        checks.append(['模板目录', args.purpose or '全部', '', '', '暂无对应登记',
                       '按目录准备材料，补录单位模板和发布依据。内置示例仅供参考', today.isoformat()])
    book = Workbook()
    book.remove(book.active)
    sheet = ledger['write_sheet']
    sheet(book, '模板目录', DIRECTORY, catalog, [16, 44, 32, 40])
    # Keep blank gaps so references still point to the input's original row numbers.
    indexed = dict(rows)
    entries = [indexed.get(i, ['']*len(REGISTER)) for i in range(2, max(indexed, default=1)+1)]
    sheet(book, '单位登记', REGISTER, entries, [16, 28, 26, 14, 18, 36, 14])
    sheet(book, '核对结果', RESULT, checks, [20, 14, 24, 12, 52, 36, 16])
    out.mkdir()
    dest = out/'单位模板中心.xlsx'
    with dest.open('xb') as stream:
        try:
            book.save(stream)
        except BaseException:
            stream.close()
            dest.unlink(missing_ok=True)
            out.rmdir()
            raise
    print('已生成单位模板中心。先看核对结果，再按目录准备材料，核准版本和依据后选择模板。')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.stderr.reconfigure(encoding='utf8')
    try:
        main()
    except ledger['Invalid'] as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit('无法生成目录，请检查工作区授权、登记表格式和目标目录。')
