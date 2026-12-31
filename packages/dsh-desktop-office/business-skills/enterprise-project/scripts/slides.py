"""Editable text and drawing shapes, without external assets or chart workbooks."""
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE

NAVY, TEAL, SLATE, PAPER, MINT = '17304B','00736F','435B70','F2F6F8','D6EEE9'


def compact(value, size):
    value = ' '.join(value.split())
    return value if len(value) <= size else value[:size-1]+'…'


def build(path, title, rows, entries, data):
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)

    def box(x, y, w, h, color):
        obj = page.shapes.add_shape(MSO_SHAPE.RECTANGLE, *map(Inches, (x,y,w,h)))
        obj.fill.solid()
        obj.fill.fore_color.rgb = RGBColor.from_string(color)
        obj.line.fill.background()

    def text(x, y, w, h, value, size=18, color=NAVY, bold=False):
        tf = page.shapes.add_textbox(*map(Inches, (x,y,w,h))).text_frame
        tf.margin_top = tf.margin_bottom = tf.margin_left = tf.margin_right = 0
        tf.word_wrap, tf.auto_size, tf.vertical_anchor = True, MSO_AUTO_SIZE.NONE, MSO_ANCHOR.MIDDLE
        p = tf.paragraphs[0]
        p.line_spacing = 1.1
        r = p.add_run()
        r.text = value
        r.font.name, r.font.size, r.font.bold = 'Microsoft YaHei', Pt(size), bold
        r.font.color.rgb = RGBColor.from_string(color)

    def start(section, headline):
        nonlocal page
        page = deck.slides.add_slide(deck.slide_layouts[6])
        box(0,0,13.333,.09,TEAL)
        text(.7,.31,11,.36,section,14,TEAL,True)
        text(.7,.77,12,.69,headline,30,NAVY,True)
        box(.7,6.86,11.93,.015,MINT)
        text(.7,6.92,11,.4,'科研汇报   /   工作稿，按原材料密级保管',12,SLATE)
        text(12,6.92,.6,.4,f'{len(deck.slides):02}',13,TEAL,True)

    page = deck.slides.add_slide(deck.slide_layouts[6])
    box(0,0,13.333,7.5,NAVY)
    box(.8,.87,.75,.09,'47C7B5')
    text(.8,1.12,11.7,.5,'科研项目    /    进展汇报',18,MINT,True)
    text(.8,1.8,11.7,3.4,title,34,'FFFFFF',True)
    text(.8,5.55,11.7,.55,f'{len(rows)} 份材料   ·   {len(entries)} 条已回查引文',21,'FFFFFF')
    text(.8,6.18,11.7,.5,data['counts'] if data else '文献整理阶段   ·   未提供试验原表',18,MINT)
    start('01    /    材料与方法','原件回查与分析范围')
    stages = [('文献取证',f'按原件版本逐句回查，共 {len(rows)} 份材料。扫描页按人工校对稿定位，需对照原图。'),
              ('数据处理','按组计算有效测量的算术均值。待核行不参与计算。' if data else '未提供试验原表，本次仅展示文献证据。'),
              ('解释边界','原文一致性不代表结论可复现。请复核研究对象、条件和量纲。')]
    for i,(label, body) in enumerate(stages):
        y = 1.84+1.56*i
        box(.7,y,11.93,1.35,PAPER)
        text(.95,y,2.12,1.35,label,21,TEAL,True)
        text(3.2,y,9.05,1.35,body,19)

    if data:
        groups = data['groups']
        low, high = min(0,min(g['mean'] for g in groups)), max(0,max(g['mean'] for g in groups))
        scale = 5.25 / (high-low or 1)
        zero = 3.66-low*scale
        for k in range(0,len(groups),6):
            start('02    /    试验结果     ·     '+data['counts'],compact(data['metric'],9)+'均值  /  '+data['label'])
            text(.7,1.48,12,.38,'原表　'+compact(data['origin'],45)+'   ·   SHA-256 '+data['digest'][:12],13,SLATE)
            for x,w,label in [(.7,2,'分组'),(3.66,5,'均值对比（零线为基准）'),(9.22,2,'均值'),(11.5,1.5,'测量次数')]:
                text(x,2,w,.4,label,15,TEAL,True)
            for j,g in enumerate(groups[k:k+6]):
                y = 2.5+j*.69
                text(.7,y,2.85,.57,f"{k+j+1}. "+compact(g['group'],9),16)
                box(3.66,y+.13,5.25,.3,PAPER)
                width = g['mean']*scale
                if abs(width) > .002:
                    box(zero+min(0,width),y+.13,abs(width),.3,TEAL if width>0 else 'B86631')
                box(zero,y+.04,.012,.48,SLATE)
                text(9.22,y,2.15,.57,f"{g['mean']:.6g}",16,NAVY,True)
                text(11.62,y,1,.57,str(g['n']),16)

    for k in range(0,len(rows),3):
        start('03    /    原文定位','文献摘录与核查线索')
        for j,(num,name,*fields) in enumerate(rows[k:k+3]):
            options = [r for r in entries if r['path']==name]
            r = min(options, key=lambda e: (e['topic'] not in ('结论','局限'), len(e['quote'])))
            y = 1.72+1.67*j
            box(.7,y,11.93,1.48,PAPER)
            label = compact(r['original'],15)+' / '+compact(name,14) if name!=r['original'] else compact(name,29)
            text(.92,y+.05,11.5,.45,f"[{num}]  {label}  /  {r['loc']}  ·  {r['id']}",14,TEAL,True)
            q = ' '.join(r['quote'].split())
            excerpt = '“'+q+'”' if len(q)<=69 else '原句较长，请按上方编号回到证据表查看完整原句与限定条件。'
            text(.92,y+.5,11.5,.92,excerpt,18)
    start('04    /    复核清单','需要作者确认的事项')
    notes = ['核对文献的语境与否定条件，按原刊补正题录，不能仅凭文件名确认出版事实。',
             '按试验表复核异常行与分组。测量次数不等于独立样本量，均值差不代表统计显著。' if data else '如需试验对照，请补充带单位的原始测量表，并重新生成工作台。',
             '图示中的省略号表示缩写。完整来源与页段见项目首页。受控知识仅在授权知识窗内另行核对。']
    for i,note in enumerate(notes):
        text(.7,1.58+1.49*i,1.1,1.25,f'0{i+1}',26,TEAL,True)
        text(1.9,1.58+1.49*i,10.5,1.25,note,19)
    deck.save(path)
