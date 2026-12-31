"""Create local, traceable descriptive statistics and an editable report."""
from collections import Counter, defaultdict
from html import escape
import math
from pathlib import Path
import re
import runpy
import sys
import unicodedata

import xlsxwriter

api = runpy.run_path(str(Path(__file__).resolve().with_name('analyze.py')))
Invalid = api['Invalid']
NAVY, TEAL, INK, MUTED = '#17304B', '#007D79', '#183950', '#456077'
AMBER, PALE = '#9C480B', '#ECF6F5'


def number(val):
    return '—' if val is None else f'{val:.6g}'


def short(s, limit=26):
    width = 0
    for i, c in enumerate(s):
        width += 1 if unicodedata.east_asian_width(c) in 'NaH' else 2
        if width > limit:
            return s[:i] + '…'
    return s


def summary(data):
    groups, rows = data['groups'], data['rows']
    if len(groups) > 100:
        raise Invalid('超过 100 组，请检查分组列是否为编号列，或分批出图。')
    valid = defaultdict(list)
    pending = []
    for r in rows:
        if r['value'] is None:
            pending.append(r)
        else:
            valid[r['group']].append(r)
    metric = api['column_name'](data['columns']['value'])[0]
    unit = data['unit'] or '单位未标注'
    source = data['source'] + ('  /  ' + data['sheet'] if data['sheet'] else '')
    counts = f"{len(groups)} 组   ·   有效 {len(rows)-len(pending)} / {len(rows)}   ·   待核 {len(pending)}"
    return dict(**data, valid=valid, pending=pending, metric=metric, label=unit, origin=source,
                totals=Counter(r['group'] for r in rows), counts=counts)


def md(s):
    return re.sub(r'([\\|*_~\x60\[\]])', r'\\\1', escape(' '.join(s.split())))


def brief(d):
    groups = d['groups']
    context = '仅一组有有效值，无法作组间比较。' if len(groups) == 1 else '下表仅比较有效记录的均值和分布。'
    if len(groups) > 1:
        means = [g['mean'] for g in groups]
        context = f"各组均值范围为 {number(min(means))} 至 {number(max(means))} {md(d['label'])}。" + context
    lines = [f"# {md(d['metric'])} · {md(d['label'])}", '', d['counts'], '',
             context + ' n 为测量次数，不代表独立样本数。不能据此判断显著性或因果关系。', '',
             '| 组别 | 有效 n | 均值 | 样本标准差 |', '| --- | ---: | ---: | ---: |']
    for g in groups:
        lines.append(f"| {md(g['group'])} | {g['n']} | {number(g['mean'])} | {number(g['sd'])} |")
    if any(g['n'] == 1 for g in groups):
        lines.extend(['', '— 表示仅一次测量，不能估算样本标准差。'])
    if d['warnings']:
        lines.extend(['', '## 核对提示', '', *['- ' + md(w) for w in d['warnings']]])
    if d['pending']:
        lines.extend(['', '以下记录未参与计算，请核对原表后另存并重新生成。', ''])
        for r in d['pending'][:20]:
            lines.append(f"- 第 {r['row']} 行 · {md(r['group']) or '未分组'} · {md(r['status'])}")
        if len(d['pending']) > 20:
            lines.append('- 其余详见「记录明细」末尾。')
    lines.extend(['', '## 复核路径', '', md(d['origin']), '',
                  ' · '.join(md(c) for c in d['columns'].values()), '',
                  '打开「试验分析.xlsx」，从「分组统计」查看明细位置，再按「记录明细」的源行号核对原表。'])
    return '\n'.join(lines) + '\n'


def svg(d):
    groups = d['groups']
    height = 240 + len(groups) * 78
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="{height}" viewBox="0 0 1200 {height}" '
             'font-family="Arial, Microsoft YaHei, Noto Sans CJK SC, sans-serif">',
             '<rect width="100%" height="100%" fill="#fff"/>']
    def text(x, y, value, size=15, color=INK, align='start', bold=400):
        parts.append(f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" '
                     f'font-weight="{bold}" fill="{color}">{escape(value)}</text>')
    def line(x, y, xx, yy, color=TEAL, width=2):
        parts.append(f'<path d="M{x},{y} L{xx},{yy}" stroke="{color}" stroke-width="{width}"/>')
    def mean(x, y):
        parts.append(f'<path d="M{x},{y-8} l8,8 -8,8 -8,-8 Z" fill="{NAVY}" stroke="white"/>')
    text(34, 45, short(d['metric'], 30) + '  /  ' + short(d['label'], 14), 25, NAVY, bold=700)
    text(1166, 43, d['counts'], 17, AMBER if d['pending'] else TEAL, 'end', 600)
    parts.append(f'<circle cx="40" cy="82" r="4.5" fill="{TEAL}"/>')
    text(54, 87, '测量值', color=MUTED)
    mean(153, 82)
    text(168, 87, '均值', color=MUTED)
    line(242, 82, 270, 82)
    for x in [242, 270]:
        line(x, 76, x, 88)
    text(282, 87, '均值 ± 1 个样本标准差', color=MUTED)
    text(1166, 87, 'n 为测量次数，单点不估算标准差', color=MUTED, align='end')
    top, bottom = 146, height - 94
    text(34, 128, '组别', 14, MUTED)
    text(897, 128, '有效 n / 总数', 14, MUTED, 'end')
    text(1166, 128, '均值 ± 标准差', 14, MUTED, 'end')
    for i in range(0, len(groups), 2):
        parts.append(f'<rect x="22" y="{top+78*i}" width="1156" height="78" fill="#F3F8FA"/>')
    domain = [r['value'] for r in d['rows'] if r['value'] is not None]
    domain += [g['mean'] + sign * (g['sd'] or 0) for g in groups for sign in (-1, 1)]
    lo, hi = min(domain), max(domain)
    if hi == lo:
        offset = abs(lo) * .1 or 1
        lo, hi = lo - offset, hi + offset
    rough = (hi-lo) / 5
    scale = 10 ** math.floor(math.log10(rough))
    step = next(n * scale for n in [1, 2, 2.5, 5, 10, 20] if n * scale >= rough)
    start = math.floor(lo / step)
    stop = math.ceil(hi / step)
    def px(v):
        return round(273 + 488 * ((v / step - start) / (stop - start)), 2)
    ticks = [k * step for k in range(start, stop + 1)]
    if len(set(map(number, ticks))) != len(ticks):
        raise Invalid('数值过于接近，请先以共同基准计算差值再作图，以免刻度被舍入。')
    for tick in ticks:
        x = px(tick)
        line(x, top, x, bottom, '#93ABA7' if tick == 0 else '#D7E4E7', 1)
        text(x, bottom+24, number(tick), 12, MUTED, 'middle')
    for i, g in enumerate(groups):
        y = top + 39 + 78*i
        name, avg, sd = g['group'], g['mean'], g['sd']
        parts.append(f'<g data-mean="{avg}"><title>{escape(name)}</title>')
        text(34, y+6, short(name, 24), 16, NAVY, bold=600)
        text(897, y+5, f"{g['n']} / {d['totals'][name]}", 16, INK, 'end')
        text(1166, y+5, number(avg) + ' ± ' + number(sd) if sd is not None else number(avg), 15, INK, 'end', 600)
        for j, r in enumerate(d['valid'][name]):
            x = px(r['value'])
            cy = y + (-13, 13, -23, 23)[j % 4]
            parts.append(f'<circle data-row="{r["row"]}" cx="{x}" cy="{cy}" r="4.5" fill="{TEAL}" '
                         f'opacity=".8"><title>第 {r["row"]} 行 · {number(r["value"])}</title></circle>')
        if sd is not None and sd > 0:
            a, b = px(avg-sd), px(avg+sd)
            line(a, y, b, y, TEAL, 3)
            for x in [a, b]:
                line(x, y-6, x, y+6)
        mean(px(avg), y)
        parts.append('</g>')
    text(34, height-32, '来源  ' + short(d['origin'], 54), 14, MUTED)
    note = '待核行未计入，详见记录明细' if d['pending'] else '仅作描述统计，不作显著性判断'
    text(1166, height-32, note, 14, AMBER if d['pending'] else MUTED, 'end')
    return '\n'.join(parts) + '</svg>\n'


def workbook(path, d):
    with xlsxwriter.Workbook(path, {'in_memory': True, 'strings_to_formulas': False,
                                    'strings_to_urls': False}) as book:
        def style(fg=INK, bg='#FFFFFF', **kw):
            return book.add_format(dict(font_name='Microsoft YaHei', font_size=10, font_color=fg,
                                        bg_color=bg, valign='vcenter', **kw))
        banner = style('#FFFFFF', NAVY, bold=True)
        header = style('#FFFFFF', TEAL, bold=True)
        muted = style(MUTED, '#F0F5F8', text_wrap=True)
        note = style(AMBER if d['pending'] else TEAL, PALE, bold=True)
        warning = style(AMBER, '#FFF3DF', text_wrap=True)
        band = [style(text_wrap=True), style(bg='#F4F9FA', text_wrap=True)]
        formats = {}
        def num(value, parity, highlight=False):
            fmt = 'General'
            if value is not None and value != 0:
                if abs(value) < .0001 or abs(value) >= 1e7:
                    fmt = '0.000000E+00'
                elif not float(value).is_integer():
                    fmt = '0.000000'
            key = parity, fmt, highlight
            if key not in formats:
                formats[key] = style(TEAL if highlight else INK, ['#FFFFFF', '#F4F9FA', '#FFF3DF'][parity],
                                     bold=highlight, align='center', num_format=fmt)
            return formats[key]
        def sheet(name, title, widths, headers, hint):
            ws = book.add_worksheet(name)
            ws.hide_gridlines(2)
            ws.freeze_panes(5, 1)
            ws.set_landscape()
            ws.fit_to_pages(1, 0)
            ws.repeat_rows(0, 4)
            for col, width in enumerate(widths):
                ws.set_column(col, col, width)
            for i, (text, fmt, height) in enumerate([(title, banner, 31), (d['origin'], muted, 28),
                                                     (d['counts'], note, 24), (hint, muted, 32)]):
                ws.set_row(i, height)
                ws.merge_range(i, 0, i, len(widths)-1, '', fmt)
                ws.write_string(i, 0, text, fmt)
            ws.set_row(4, 26)
            ws.write_row(4, 0, headers, header)
            return ws
        stats = sheet('分组统计', d['metric'] + '   /   ' + d['label'], [29, 11, 19, 19, 22],
                      ['组别', '有效 n', '均值', '样本标准差', '记录明细行号'],
                      'n 为有效测量次数。单次测量不估算样本标准差。分组按源表首次有效记录排序，图示各组均值。')
        rows = sheet('记录明细', '测量记录   /   ' + d['columns']['value'],
                     [11, 24, 16, 18, 13, 16, 13, 19, 36],
                     ['源行号', '组别', '编号', '原始读数', '原单位', '数值', '系数', '换算值 ' + d['label'], '核对结果'],
                     '换算值 = 数值 × 系数。有效记录按组排列，待核项列在末尾。请在原表副本中修正后重新生成，勿重排此表。')
        index = 5
        def detail(r, i, parity):
            ok = r['value'] is not None
            fmt = band[parity] if ok else warning
            status = r['status']
            if r['duplicates']:
                status += ' · 重复涉及 ' + '、'.join(map(str, r['duplicates'][:5])) + ' 行'
            rows.set_row(i, 32 if ok else 48)
            for col, key in enumerate(('row', 'group', 'id', 'raw', 'unit', 'number', 'factor')):
                value = r[key]
                if isinstance(value, str):
                    rows.write_string(i, col, value, fmt)
                else:
                    rows.write(i, col, value, num(value, parity if ok else 2))
            rows.write(i, 8, status, fmt)
            if ok:
                rows.write_formula(i, 7, f'=F{i+1}*G{i+1}', num(r['value'], parity, True), r['value'])
            else:
                rows.write_blank(i, 7, None, fmt)
        for n, g in enumerate(d['groups']):
            first, i, p = index + 1, n + 5, n % 2
            for r in d['valid'][g['group']]:
                detail(r, index, p)
                index += 1
            span = f"'记录明细'!H{first}:H{index}"
            stats.set_row(i, 32)
            stats.write_string(i, 0, g['group'], band[p])
            stats.write_formula(i, 1, f'=COUNT({span})', num(g['n'], p), g['n'])
            stats.write_formula(i, 2, f'=AVERAGE({span})', num(g['mean'], p, True), g['mean'])
            stats.write_formula(i, 3, f'=IF(B{i+1}>1,STDEV({span}),"")', num(g['sd'], p),
                                '' if g['sd'] is None else g['sd'])
            stats.write_string(i, 4, f'H{first} : H{index}', band[p])
        for r in d['pending']:
            detail(r, index, 0)
            index += 1
        count = len(d['groups'])
        chart = book.add_chart({'type': 'bar'})
        chart.add_series({'name': '均值', 'categories': ['分组统计', 5, 0, count+4, 0],
                          'values': ['分组统计', 5, 2, count+4, 2],
                          'fill': {'color': TEAL}, 'border': {'none': True}})
        chart.set_title({'name': '各组均值   /   ' + d['label']})
        chart.set_legend({'none': True})
        chart.set_y_axis({'reverse': True})
        chart.set_size({'width': 668, 'height': max(285, count*35 + 100)})
        stats.insert_chart(count + 6, 0, chart)


def main():
    parser = api['ArgumentParser'](description='生成可复算试验表、分组图和简报。', allow_abbrev=False)
    api['add_arguments'](parser)
    parser.add_argument('--out-dir', default='试验分析结果', help='工作区内的新目录名')
    args = vars(parser.parse_args())
    out = Path(args.pop('out_dir'))
    if out.anchor or len(out.parts) != 1 or out.name == '..' or ':' in out.name:
        raise Invalid('请给出当前工作区中的新目录名，例如 位移分析第二版。')
    d = summary(api['analyze'](**args))
    plot = svg(d)
    try:
        out.mkdir()
    except FileExistsError:
        raise Invalid('目录或文件已存在，请用新的输出目录名保留旧结果。') from None
    files = [out / name for name in ('分组对比.svg', '试验分析.xlsx', '分析简报.md')]
    try:
        files[0].write_text(plot, encoding='utf8')
        workbook(files[1], d)
        files[2].write_text(brief(d), encoding='utf8')
    except BaseException:
        for path in files:
            path.unlink(missing_ok=True)
        out.rmdir()
        raise
    print(d['counts'], *files, sep='\n')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.stderr.reconfigure(encoding='utf8')
    try:
        main()
    except Invalid as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit('未能生成完整报告，请检查目录名、可写权限、磁盘空间和安装资源。')
