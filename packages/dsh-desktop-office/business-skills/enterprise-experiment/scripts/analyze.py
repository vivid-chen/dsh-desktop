"""Read local measurements without changing the input or running formulas."""
import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
import re
from statistics import mean, stdev
import sys
from zipfile import ZipFile

LENGTH = {'mm': 1, 'cm': 10, 'm': 1000, 'μm': .001}
ALIASES = {'毫米': 'mm', '厘米': 'cm', '米': 'm', '微米': 'μm', 'µm': 'μm', 'um': 'μm'}
COLUMNS = {
    'group': '组 组别 组名 分组 试验组 组号 批次 工况 group batch',
    'id': '编号 试样编号 样品编号 样本编号 试件编号 试验编号 测点编号 样本id id sample_id',
    'unit_column': '单位 计量单位 测量单位 unit units',
    'value': '数值 值 测量值 测量结果 实测值 试验值 试验结果 读数 位移 直径 厚度 长度 高度 尺寸 温度 压力 应力 载荷 变形量 宽度 value measurement reading',
}
SIZE = 16 * 1024 * 1024
MAX_ROWS = 20000


class Invalid(ValueError):
    """Safe guidance to show when no report should be generated."""


def local(path):
    path = Path(path)
    if path.anchor or ':' in str(path) or '..' in path.parts:
        raise Invalid('请选择当前工作区内的文件，使用相对路径。')
    root = current = Path.cwd()
    for part in path.parts:
        current /= part
        if current.is_symlink() or current.is_junction():
            raise Invalid('请直接选择工作区内的原文件，不使用链接。')
    if not current.resolve().is_relative_to(root) or not path.is_file():
        raise Invalid('找不到工作区中的文件，请核对相对路径。')
    if path.stat().st_size > SIZE:
        raise Invalid('文件超过 16 MiB，请按工况拆分，保持同组样本在一起。')
    return path


def require_size(rows, cols):
    if cols > 256 or rows > MAX_ROWS + 1 or rows * cols > 300000:
        raise Invalid('数据范围过大，请清理空行列或按工况拆分（上限 2 万行、256 列、30 万格）。')


def choices(names):
    return '、'.join(names[:12]) + (' 等' if len(names) > 12 else '')


def read_table(path, sheet):
    if path.suffix.lower() == '.csv':
        if sheet:
            raise Invalid('CSV 没有工作表，请去掉 --sheet。')
        rows = []
        with path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.reader(stream, strict=True)
            for cells in reader:
                require_size(len(rows) + 1, len(cells))
                if rows and len(cells) > len(rows[0][1]):
                    raise Invalid(f'第 {reader.line_num} 行比表头多列，请检查分隔符并去掉数字千位逗号。')
                rows.append((reader.line_num, cells, set()))
        return '', rows, set()
    if path.suffix.lower() != '.xlsx':
        raise Invalid('请使用 .xlsx 或 UTF-8 逗号分隔的 .csv 文件。')
    from openpyxl import load_workbook
    from openpyxl.utils.cell import column_index_from_string
    with ZipFile(path) as package:
        if len(package.infolist()) > 3000 or sum(x.file_size for x in package.infolist()) > 4 * SIZE:
            raise Invalid('工作簿展开后过大，请单独保存数据页再试。')
        for entry in package.infolist():
            if entry.filename.lower().endswith(('.xml', '.rels')):
                xml = package.read(entry).replace(b'\0', b'')
                if b'<!DOCTYPE' in xml or b'<!ENTITY' in xml:
                    raise Invalid('工作簿含不支持的 XML 声明，请另存为 CSV。')
    book = load_workbook(path, keep_links=False)
    try:
        names = [ws.title for ws in book.worksheets if ws.sheet_state == 'visible']
        if not names:
            raise Invalid('没有可见工作表。请先确认并显示要分析的数据页。')
        if not sheet and len(names) == 1:
            sheet = names[0]
        if sheet not in names:
            raise Invalid('请用 --sheet 指定要分析的工作表，可选 ' + choices(names))
        ws = book[sheet]
        require_size(ws.max_row, ws.max_column)
        hidden = set()
        for name, dim in ws.column_dimensions.items():
            if dim.hidden:
                hidden.update(range((dim.min or column_index_from_string(name)) - 1,
                                    dim.max or column_index_from_string(name)))
        rows = []
        for n, cells in enumerate(ws.iter_rows(), 1):
            if ws.row_dimensions[n].hidden:
                rows.append((n, None, set()))
                continue
            errors = {i for i, c in enumerate(cells) if c.data_type in ('f', 'e')}
            values = [None if i in errors or i in hidden else c.value for i, c in enumerate(cells)]
            rows.append((n, values, errors - hidden))
        return sheet, rows, hidden
    finally:
        book.close()


def clean(value):
    text = '' if value is None else str(value).strip()
    if len(text) > 500 or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', text):
        raise Invalid('测量字段过长或含控制字符，请核对所选列。')
    return text


def normalize(unit):
    unit = clean(unit)
    return ALIASES.get(unit, unit)


def column_name(title):
    label = re.fullmatch(r'(.+?)\s*(?:[（(\[]([^（）()\[\]]+)[）)\]]|/(\S+))', title)
    if not label:
        return title, ''
    return label[1].strip(), normalize(label[2] or label[3])


def select(headers, requested):
    positions = {}
    for key in COLUMNS:
        explicit = requested[key]
        hits = [i for i, h in enumerate(headers) if h and
                (h == explicit if explicit else column_name(h)[0].lower() in COLUMNS[key].split())]
        if key == 'value' and not explicit:
            available = [i for i, h in enumerate(headers) if h and i not in positions.values()]
            hits = [i for i in available if i in hits or column_name(headers[i])[1]] or available
        if len(hits) > 1 or (not hits and (explicit or key == 'value')):
            label = dict(value='数值', group='分组', id='编号', unit_column='单位')[key]
            names = [headers[i] for i in hits] or list(filter(bool, headers))
            if len(set(names)) != len(names):
                raise Invalid(f'{label}列表头重复，请为各列设置不同名称。')
            raise Invalid(f'请用 --{key.replace("_", "-")} 指定{label}列，可选 ' + choices(names))
        if hits:
            positions[key] = hits[0]
    if len(set(positions.values())) != len(positions):
        raise Invalid('分组、数值、编号和单位需选择不同的列。')
    return positions


def number(raw):
    if not raw:
        return None, '', '数值缺失'
    if raw.startswith('='):
        return None, '', '公式或错误，请先核对静态值'
    m = re.fullmatch(r'([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([a-zA-Zμµ毫米微厘℃°%]*)', raw)
    if m and m[2].lower() != 'e' and math.isfinite(val := float(m[1])) and abs(val) <= 1e140:
        if abs(val) < 1e-140 and not Decimal(m[1].lower().partition('e')[0]).is_zero():
            return None, '', '非零数值过小（绝对值低于 1e-140），请核对指数或改用较小单位'
        return val, normalize(m[2]), ''
    return None, '', '不是可计算的有限数值'


def parse_row(n, cells, errors, positions, header_unit):
    item = dict(row=n, group='', id='', raw='', number=None, unit='', factor=None,
                value=None, status='', duplicates=[])
    if cells is None:
        item['status'] = '隐藏行'
        return item
    def field(name):
        i = positions.get(name)
        return clean(cells[i]) if i is not None and i < len(cells) else ''
    item.update(group=field('group') if 'group' in positions else '整体', id=field('id'), raw=field('value'))
    item['number'], suffix, reason = number(item['raw'])
    explicit = normalize(field('unit_column'))
    item['unit'] = explicit or suffix or header_unit
    if errors.intersection(positions.values()) or any(field(k).startswith('=') for k in positions):
        item['status'] = '公式或错误，请先核对静态值'
    elif not item['group']:
        item['status'] = '分组缺失'
    elif len(set(filter(bool, [suffix, explicit, header_unit]))) > 1:
        item['status'] = '单位标注冲突，请核对表头、数值及单位列'
    else:
        item['status'] = reason
    return item


def calculate(rows, unit, keep, source_unit):
    if not rows:
        raise Invalid('表头下没有测量记录，请补充数据或选择其他工作表。')
    assumed = [r for r in rows if not r['unit'] and not r['status']]
    if source_unit:
        for r in assumed:
            r['unit'] = source_unit
    known = {r['unit'] for r in rows if not r['status'] and r['unit']}
    if unit and not known and assumed:
        raise Invalid('没有原始单位，确认后用 --source-unit 指定原始单位，--unit 仅指定目标单位。')
    if not unit and known:
        if len(known) == 1:
            unit = next(iter(known))
        elif known <= LENGTH.keys():
            unit = 'mm'
        else:
            raise Invalid('含不可直接换算的单位，请用 --unit 指定要分析的单位，可选 ' + choices(sorted(known)))
    ids = defaultdict(list)
    values = defaultdict(list)
    for r in rows:
        if r['group'] and r['id']:
            ids[r['group'], r['id']].append(r['row'])
    for r in rows:
        indices = ids.get((r['group'], r['id']), [])
        if len(indices) > 1:
            r['duplicates'] = indices
            if not keep:
                r['status'] = '编号重复待核' + ('；' + r['status'] if r['status'] else '')
        if r['status']:
            continue
        src = r['unit']
        if src == unit:
            r['factor'] = 1
        elif src in LENGTH and unit in LENGTH:
            r['factor'] = LENGTH[src] / LENGTH[unit]
        else:
            r['status'] = '单位不兼容' if src else '单位缺失'
            continue
        converted = r['number'] * r['factor']
        if r['number'] and abs(converted) < 1e-140:
            r['status'] = '换算后数值过小（绝对值低于 1e-140），请改用较小目标单位'
            continue
        r['value'] = converted
        r['status'] = '有效'
        values[r['group']].append(r['value'])
    issues = Counter(r['status'] for r in rows if r['value'] is None)
    if not values:
        hint = '确认重复测量后可用 --keep-duplicates。' if any(r['duplicates'] for r in rows) else ''
        where = '、'.join(str(r['row']) for r in rows[:5])
        raise Invalid(f'无有效数据。请核对第 {where} 行等记录，{choices(list(issues))}。' + hint)
    warnings = [f'{reason} {count} 行' for reason, count in issues.items()]
    if source_unit and assumed:
        warnings.append(f'按用户确认将 {len(assumed)} 行未标注的原始单位设为 {source_unit}')
    if not unit:
        warnings.append('未标注单位，请确认测量口径')
    if keep and any(r['duplicates'] for r in rows):
        warnings.append('已按确认保留重复编号，重复测量不代表独立样本')
    return unit, [dict(group=g, n=len(v), mean=mean(v), sd=stdev(v) if len(v) > 1 else None)
                  for g, v in values.items()], warnings


def analyze(path, *, sheet=None, value=None, group=None, id=None, unit_column=None,
            unit=None, source_unit=None, keep_duplicates=False):
    try:
        file = local(path)
        sheet, table, hidden = read_table(file, sheet)
        if not table or not table[0][1] or table[0][2]:
            raise Invalid('请把可见的列名放在首行，表头不能含公式或错误。')
        headers = [clean(v) for v in table[0][1]]
        if all(not h or number(h)[0] is not None for h in headers):
            raise Invalid('首行缺少可识别表头，请加上列名，例如“组别、编号、位移、单位”。')
        positions = select(headers, dict(value=value, group=group, id=id, unit_column=unit_column))
        header_unit = column_name(headers[positions['value']])[1]
        rows = [parse_row(n, cells, errors, positions, header_unit) for n, cells, errors in table[1:]
                if cells is None or errors or any(c is not None and c != '' for c in cells)]
        target, groups, warnings = calculate(rows, normalize(unit), keep_duplicates, normalize(source_unit))
        if hidden:
            warnings.append('隐藏列未读取')
        return dict(source=str(file), sheet=sheet, unit=target, groups=groups, rows=rows, warnings=warnings,
                    columns={key: headers[i] for key, i in positions.items()})
    except Invalid:
        raise
    except Exception:
        raise Invalid('未能读取材料，请检查文件格式、UTF-8 编码和访问权限。') from None


class ArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        option = re.search(r'--[a-z-]+', message)
        where = option[0] if option else '文件路径'
        self.exit(2, f'参数不完整或有误，请检查 {where}。例如 台架位移.csv --value 位移 --unit mm，详见 --help。\n')


def add_arguments(parser):
    parser.add_argument('path', help='工作区中的 CSV 或 XLSX')
    for key, title in [('sheet', '工作表'), ('value', '数值列'), ('group', '分组列'), ('id', '编号列'),
                       ('unit-column', '单位列'), ('unit', '目标单位'), ('source-unit', '确认后补全缺失的原始单位')]:
        parser.add_argument('--' + key, help=title)
    parser.add_argument('--keep-duplicates', action='store_true', help='确认重复编号为重复测量后才启用')


if __name__ == '__main__':
    parser = ArgumentParser(description='试验数据预检，按组统计均值和样本标准差。', allow_abbrev=False)
    add_arguments(parser)
    try:
        result = analyze(**vars(parser.parse_args()))
        problems = [r['row'] for r in result['rows'] if r['value'] is None]
        result.pop('rows')
        result['problem_count'] = len(problems)
        result['problem_rows'] = problems[:30]
        result['group_count'] = len(result['groups'])
        result['groups'] = result['groups'][:30]
        print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    except Invalid as exc:
        sys.exit(str(exc))
