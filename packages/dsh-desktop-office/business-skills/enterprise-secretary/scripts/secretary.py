"""Check confirmed milestone and meeting registers, never the contents of referenced files."""
import argparse
from collections import defaultdict
from datetime import date
from io import BytesIO
from pathlib import Path
import runpy
import sys
from zipfile import ZipFile
from openpyxl import Workbook

ledger = runpy.run_path(str(Path(__file__).resolve().with_name('ledger.py')))
read, sheet, require = (ledger[k] for k in ('read', 'write_sheet', 'require'))
TASK = {'任务书': '事项编号 里程碑 责任人 截止日期 必交材料 要求版本 任务书出处'.split(),
        '材料登记': '事项编号 材料名称 实际版本 签审状态 完成依据 材料出处'.split()}
MEET = '事项编号 类别 事项 责任人 截止日期 状态 完成依据 会议出处'.split()
EMPTY = {'', '待定', '待核', '已完成', '已提交', '已签审', '无', '无依据', '待确认', '暂无', '完成', '无须', '无记录', '未完成', '待补'}
EMPTY.update({'未签审','未提交','未提供','无凭据','未签字','无材料','无附件','已办结','已关闭','待核实','待补充','暂无依据','无证明','—','/','未知'})


def timing(text, day):
    if text in EMPTY:
        return '待补日期'
    try:
        d = date.fromisoformat(text)
        if text != d.isoformat():
            raise ValueError
    except ValueError:
        return '日期无效'
    return '逾期' if d < day else '今天到期' if d == day else '未到期'


def index(rows):
    groups = defaultdict(list)
    for i, row in rows:
        groups[row[0]].append((i, row))
    return groups


def checklist(tables, day):
    tasks, receipts = tables['任务书'], tables['材料登记']
    planned, found = index(tasks), index(receipts)
    for i, (key, stage, owner, due, title, ver, where) in tasks:
        problems = ['补'+k for k,v in zip(('里程碑','责任人','必交材料','要求版本','任务书出处'),
                                          (stage,owner,title,ver,where)) if v in EMPTY]
        clock = timing(due, day)
        if clock in ('待补日期','日期无效'):
            problems.append('核实截止日期')
        if key in EMPTY or len(planned[key]) > 1:
            problems.append('补编号' if key in EMPTY else '重号，拆分编号')
        if not found[key]:
            problems.append('缺件，登记材料')
        if len(found[key]) > 1:
            problems.append('多份材料，确认有效版本')
        loc = f'任务书第{i}行'
        if key not in EMPTY and len(planned[key]) == len(found[key]) == 1:
            j, (_, name, revision, signed, proof, origin) = found[key][0]
            loc += f'、材料登记第{j}行'
            if name != title:
                problems.append('名称不符')
            if revision != ver or revision in EMPTY:
                problems.append('版本不符或缺失')
            if signed != '已签审':
                problems.append('核实签审')
            if proof in EMPTY or origin in EMPTY:
                problems.append('补完成依据和材料出处')
        yield [key, clock, stage, owner, due, title, '；'.join(problems) or '待人工验收', loc]
    for j, (key, name, *_) in receipts:
        if key in EMPTY or len(planned.get(key,())) != 1 or len(found[key]) != 1:
            yield [key,'未关联','','','',name,'核对任务编号、重号或重复材料',f'材料登记第{j}行']


def follow(old, current, day):
    carried, now = index(old), index([(i,r) for i,r in current if r[1] not in ('建议','决定','待定')])
    for key in dict.fromkeys([*carried, *now]):
        earlier, latest = carried[key], now[key]
        conflict = key in EMPTY or len(earlier)>1 or len(latest)>1
        if earlier and latest:
            a, b = earlier[0][1], latest[0][1]
            conflict |= any(x not in EMPTY and x != y for x,y in zip(a[1:5], b[1:5]))
            if a[5] == '已完成' and a[6] not in EMPTY:
                conflict |= a[5:7] != b[5:7] or (a[7] not in EMPTY and b[7] in EMPTY)
        for i, row in ((earlier+latest) if conflict else (latest or earlier)):
            _, kind, task, owner, due, state, proof, where = row
            clock = timing(due, day)
            todo = []
            if conflict:
                todo.append('编号或内容冲突，核对原记录')
            if kind != '行动项':
                todo.append('核对类别，不督办')
            for field, value in zip(('事项','责任人','状态','会议出处'),(task,owner,state,where)):
                if value in EMPTY and not (field == '状态' and value in ('已完成','未完成')):
                    todo.append('补'+field)
            if clock in ('待补日期','日期无效'):
                todo.append('核实日期')
            if state == '已完成':
                if proof in EMPTY:
                    todo.append('补完成依据')
                if not todo:
                    clock = '完成有据'
            source = '本次会议' if any(r is row for _,r in latest) else '前次行动项'
            if conflict:
                clock = '冲突待核'
            yield row, [key,clock,task,owner,due,state,'；'.join(todo) or ('复核凭据' if clock=='完成有据' else '跟进进展'),f'{source}第{i}行']


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, '请检查输入参数，使用 --help 查看用法。')


def main():
    p = Parser(allow_abbrev=False, description='空输入生成登记表。填好后选表核查，另存新目录。')
    p.add_argument('file', nargs='?', help='任务或会议登记表.xlsx')
    p.add_argument('--meeting', action='store_true', help='按会议行动项跟踪')
    p.add_argument('--previous', help='上一期会议督办.xlsx')
    p.add_argument('--as-of', default=date.today().isoformat(), help='基准日 YYYY-MM-DD')
    p.add_argument('--out-dir', default='检查结果', help='未使用的新目录')
    a = p.parse_args()
    require(not a.previous or a.meeting and a.file, '请同时选择会议模式和本次登记表。')
    require(timing(a.as_of, date.today()) not in ('日期无效','待补日期'), '基准日请填 YYYY-MM-DD。')
    day, folder = date.fromisoformat(a.as_of), ledger['output'](a.out_dir)
    schema = {'本次会议': MEET} if a.meeting else TASK
    optional = ('使用说明','督办台账','接续清单','前次行动项') if a.meeting else ('使用说明','逐项检查')
    tables = read(a.file, schema, optional) if a.file else {k:[] for k in schema}
    book = Workbook()
    book.remove(book.active)
    heading = ['事项编号','进度提示','事项' if a.meeting else '里程碑','责任人','截止日期',
               '登记状态' if a.meeting else '必交材料','下一步','核对行']
    if a.meeting:
        require(not a.previous or '前次行动项' not in tables, '请用新登记表和上一期结果接续，不要混用两期结果。')
        historical = read(a.previous, {'接续清单':MEET}, optional+('本次会议',))['接续清单'] if a.previous else tables.get('前次行动项', [])
        records = list(follow(historical, tables['本次会议'], day))
        rows, name = [check for _,check in records], '督办台账'
        guide = ['本次会议按决定、建议、待定、行动项逐条登记。未知类别仅提示核对。', '已完成需有可定位的完成依据。请人工核验，不会自动通知或销号。',
                 '跨期时另选上次结果，按接续清单匹配。更新沿用原编号、事项、责任人和期限。']
    else:
        rows, name = list(checklist(tables, day)), '逐项检查'
        guide = ['任务书每项必交材料一行，编号唯一。按相同编号登记材料，缺项留空。','签审状态填已签审或未签审。完成依据填写签批记录位置，不能只写已完成。',
                 '出处如任务书第 3 页、清单第 5 行。只对照登记信息，未检查文件和签章真实性。']
    require(len(rows)<=2000, '结果超过 2000 项，请按项目分批。')
    if a.file:
        require(any(tables.values()) or a.previous, '登记表为空，请先在输入页填写事项。')
        sheet(book,name,heading,rows,[14,15,26,14,16,22,42,26])
    guide += ['编号示例 A01，日期示例 2026-12-31。每格最多 500 字，使用单行文本，不填公式或链接。',
              '填写输入页，再请助手检查并保存新目录。所有结果按原密级保管。']
    if a.file:
        guide.insert(0, f'本次列出 {len(rows)} 行，期限已过 {sum(r[1]=="逾期" for r in rows)} 行，今天到期 {sum(r[1]=="今天到期" for r in rows)} 行。')
    else:
        guide.insert(0, '请切换到「本次会议」从第 2 行开始填。' if a.meeting else '先在「任务书」填要求，再到「材料登记」填现状，均从第 2 行开始。')
    sheet(book,'使用说明',['核查基准日',a.as_of],[[i,v] for i,v in enumerate(guide,1)],[20,85])
    if a.meeting and a.file:
        tables.update({'前次行动项':historical, '接续清单':[(0,row) for row,_ in records]})
    for title, items in tables.items():
        headers = MEET if a.meeting else TASK[title]
        values = [r for _,r in items]
        if title != '接续清单' and items:
            lookup = dict(items)
            values = [lookup.get(i,['']*len(headers)) for i in range(2,items[-1][0]+1)]
        sheet(book,title,headers,values,
              [15,14,35,14,16,15,32,30] if a.meeting else [16,26,14,16,25,16,30] if title=='任务书' else [16,26,16,16,32,30])
    filename = ('会议督办.xlsx' if a.meeting else '验收检查.xlsx') if a.file else '登记表.xlsx'
    buffer = BytesIO()
    book.save(buffer)
    with ZipFile(buffer) as z:
        require(sum(f.file_size for f in z.infolist()) <= 16 << 20 and len(buffer.getbuffer()) <= 16 << 20,
                '结果内容过多，请分批生成，以便下一期继续读取。')
    folder.mkdir()
    output = folder/filename
    with output.open('xb') as stream:
        stream.write(buffer.getbuffer())
    print(f'{a.as_of} 检查 {len(rows)} 行，期限已过 {sum(r[1]=="逾期" for r in rows)} 行。请逐项复核。' if a.file else '已生成登记表，请先看使用说明。')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.stderr.reconfigure(encoding='utf8')
    try:
        main()
    except ledger['Invalid'] as e:
        sys.exit(str(e))
    except Exception:
        sys.exit('请核对工作区权限、文件格式与版本。仅支持不超过 16 MiB 的本地静态 Excel 表。')
