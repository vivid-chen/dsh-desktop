"""Compare two explicitly sourced entries per stable record, without aggregation."""
import argparse
from collections import Counter
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import re
import runpy
import sys
from zipfile import ZipFile

from openpyxl import Workbook

ledger = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'enterprise-secretary/scripts/ledger.py'))
require, sheet = ledger['require'], ledger['write_sheet']
EXPENSE = '明细编号 票号 票面金额 票面币种 票面口径 票据出处 报销金额 报销币种 报销口径 报销出处 核实状态'.split()
CONTRACT = '合同编号 约定主体 约定金额 约定币种 约定口径 约定期限 约定付款 合同出处 登记主体 登记金额 登记币种 登记口径 登记期限 登记付款 登记出处 核实状态'.split()
SCHEMAS = {'expense': ('报销登记', EXPENSE), 'contract': ('合同登记', CONTRACT)}
CHECKED = {'原件已核', '逐页已核'}
UNKNOWN = {'', '待核', '待核实', '未核', '待确认', '待补', '待补充', '无', '未知', '暂无', '未提供', '不详', '无依据', '无出处', '无记录', '未填写', '不明', '—', '/', '？', '?', 'N/A'}
MONEY = re.compile(r'[0-9]{1,18}(?:\.[0-9]{1,6})?')
RESULT = '编号 核对结果 差异与缺项 下一步 登记位置 左侧出处 右侧出处 金额差额（右减左）'.split()


def located(value):
    text = re.sub(r'\s+', '', value)
    if re.search(r'未核|待核|待复核|未复核|未确认|待确认|未经核|待补|未校对|待校对|未逐页', text):
        return False
    pos = re.search(r'第?(?:[0-9一二三四五六七八九十]+[页条段行款]|[页条段行款][0-9]+)', text)
    if not pos:
        return False
    title = text[:pos.start()].strip('，,。:：;；（([【')
    return title.upper() not in UNKNOWN and bool(re.search(r'[a-zA-Z\u3400-\u9fff]', title))


def compare(item, pairs, errors, steps, can_subtract):
    """Never infer zero, convert currencies or round a value to fit."""
    amount, currency, basis = pairs
    valid = True
    for left, right in (currency, basis):
        if item[left] in UNKNOWN or item[right] in UNKNOWN:
            valid = False
        elif item[left] != item[right]:
            errors.append(left[-2:] + '不同')
            steps.append('核清' + left[-2:] + '，不作换算')
            valid = False
    a, b = (item[key] for key in amount)
    if not valid or not can_subtract:
        return ''
    delta = Decimal(b) - Decimal(a)
    if delta:
        errors.append('金额差异')
        steps.append('对照两处原件复算金额')
    return format(delta, 'f')


def checks(title, fields, rows):
    expense = fields == EXPENSE
    sources = ('票据出处', '报销出处') if expense else ('合同出处', '登记出处')
    prefixes = ('票面', '报销') if expense else ('约定', '登记')
    pairs = [tuple(p + k for p in prefixes) for k in ('金额', '币种', '口径')]
    ids = Counter(values[0] for _, values in rows)
    tickets = Counter(v[1] for _, v in rows if expense and v[-1] in CHECKED and located(v[5]))
    for i, values in rows:
        item = dict(zip(fields, values))
        key = values[0]
        errors, steps = [], []
        missing = [k for k in fields if item[k] in UNKNOWN]
        if missing:
            errors.append('缺项 ' + '、'.join(missing))
            steps.append('据原件补齐缺项')
        if key not in UNKNOWN and ids[key] > 1:
            errors.append('编号重复')
            steps.append('核对编号归属，逐条分清')
        verified = item['核实状态'] in CHECKED
        if not verified:
            errors.append('待核，未作比对')
            steps.append('复核两侧原件，扫描件逐页确认')
        left, right = (item[k] for k in sources)
        for k in sources:
            if item[k] not in UNKNOWN and not located(item[k]):
                errors.append(k + '无法定位')
                steps.append('补材料名及页、条、段或行')
        if expense and verified and located(left) and values[1] not in UNKNOWN and tickets[values[1]] > 1:
            errors.append('重复票号')
            steps.append('按票号回查登记行，不合并或累计')
        valid_amount = True
        for k in pairs[0]:
            if item[k] in UNKNOWN:
                valid_amount = False
            elif not MONEY.fullmatch(item[k]):
                errors.append(k + '格式有误')
                steps.append('按非负十进制文本补录，整数最多18位、小数最多6位')
                valid_amount = False
        delta = ''
        if verified and located(left) and located(right):
            stable = key not in UNKNOWN and ids[key] == 1
            delta = compare(item, pairs, errors, steps, stable and valid_amount)
            if stable and not expense:
                for name in ('主体', '期限', '付款'):
                    a, b = item['约定'+name], item['登记'+name]
                    if a not in UNKNOWN and b not in UNKNOWN and a != b:
                        errors.append(name + '与约定不一致')
                        steps.append('对照原条款复核' + name)
        status = '待复核' if errors else '未见差异'
        yield [key, status, '；'.join(errors) or '仅限已登记字段',
               '；'.join(dict.fromkeys(steps)) or '人工核实原件与适用范围，不代表审批结论',
               f'{title}第{i}行', left, right, delta]


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, '请指定报销或合同、工作区内的新目录，核对时须选定登记表并取得确认。\n')


def main():
    parser = Parser(description='生成财务或合同登记表，或核对已确认的双侧登记。', allow_abbrev=False)
    parser.add_argument('action', choices=['blank', 'check'])
    parser.add_argument('--mode', required=True, choices=SCHEMAS)
    parser.add_argument('--input')
    parser.add_argument('--confirmed', action='store_true')
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    check = args.action == 'check'
    require((check and args.confirmed and args.input) or (not check and not args.confirmed and args.input is None),
            '核对前请本人确认登记表和出处。空表无需提供输入。')
    folder = ledger['output'](args.out)
    title, fields = SCHEMAS[args.mode]
    book = Workbook()
    book.remove(book.active)
    values = []
    if check:
        rows = ledger['read'](args.input, {title: fields}, optional=('核对清单',))[title]
        require(rows, '请先从第 2 行登记材料，再确认并核对。')
        result = sorted(checks(title, fields, rows), key=lambda row: row[1] == '未见差异')
        pending = sum(row[1] == '待复核' for row in result)
        sheet(book, '核对清单', RESULT, result, [18, 15, 40, 55, 24, 28, 28, 27])
        lookup = dict(rows)
        values = [lookup.get(i, ['']*len(fields)) for i in range(2, rows[-1][0]+1)]
    sheet(book, title, fields, values, [28 if k.endswith(('出处', '付款', '主体')) else 19 for k in fields])
    data = BytesIO()
    book.save(data)
    with ZipFile(data) as z:
        require(sum(f.file_size for f in z.infolist()) <= 16 << 20 and len(data.getbuffer()) <= 16 << 20,
                '请分批核对，输出超过可重读的大小。')
    folder.mkdir()
    with (folder / ('核对.xlsx' if check else '登记.xlsx')).open('xb') as stream:
        stream.write(data.getbuffer())
    print(f'共 {len(rows)} 行，待复核 {pending} 行。先看核对清单，再据原件修订登记页。'
          if check else '已生成空白登记表。请从第 2 行登记两侧纯值和出处，确认后再核对。')


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf8')
    try:
        main()
    except ledger['Invalid'] as error:
        sys.exit(str(error))
    except Exception:
        sys.exit('请检查工作区权限、本地纯值表格和新目录。仅支持不超过 16 MiB 的 .xlsx 文件。')
