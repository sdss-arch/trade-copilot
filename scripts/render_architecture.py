"""Render the repository architecture diagrams from a shared, fixed-layout specification.

Requires Pillow from the existing dev extras. Generates SVG, PNG and diagrams.net files.
"""
from __future__ import annotations

from html import escape
import math
from pathlib import Path
import xml.etree.ElementTree as ET

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "diagrams"
SCALE = 2
INK = "#19334F"
MUTED = "#536B83"
BLUE = "#68A9EE"
LINE = "#8CAFD5"
PANEL = "#F3F7FD"
MINT = "#EAF7F0"
PEACH = "#FFF0DD"
LILAC = "#F1EDF9"
GRAY = "#EEF2F6"
WHITE = "#FFFFFF"

def font_path(bold=False):
    candidates = [
        Path("C:/Windows/Fonts/msyhbd.ttc" if bold else "C:/Windows/Fonts/msyh.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold
             else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/System/Library/Fonts/PingFang.ttc"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    raise RuntimeError("Install Microsoft YaHei or Noto Sans CJK to render Chinese labels.")

class Diagram:
    def __init__(self, name, title, subtitle, height):
        self.name, self.title = name, title
        self.width, self.height = 1600, height
        self.image = Image.new("RGB", (self.width * SCALE, height * SCALE), WHITE)
        self.draw = ImageDraw.Draw(self.image)
        self.ops = []
        self.fonts = {}
        self.rect(0, 0, 1600, height, WHITE, WHITE, radius=0)
        self.text(148, 55, title, size=34, bold=True, align="left")
        self.text(148, 94, subtitle, size=16, color=MUTED, align="left")
        self.rect(1400, 37, 144, 38, MINT, "#A6C9B3", radius=7)
        self.text(1472, 56, "当前实现", size=16, color="#2B6950")
        self.line([(148, 120), (1544, 120)], color=LINE, width=2)

    def font(self, size, bold=False):
        key = (size, bold)
        if key not in self.fonts:
            self.fonts[key] = ImageFont.truetype(font_path(bold), round(size * SCALE))
        return self.fonts[key]

    def rect(self, x, y, w, h, fill=WHITE, stroke=LINE, radius=4, dashed=False):
        self.ops.append(("rect", x, y, w, h, fill, stroke, radius, dashed))
        box = (x*SCALE, y*SCALE, (x+w)*SCALE, (y+h)*SCALE)
        self.draw.rounded_rectangle(box, radius=radius*SCALE, fill=fill,
                                    outline=None if dashed else stroke, width=2*SCALE)
        if dashed:
            self.line([(x,y),(x+w,y),(x+w,y+h),(x,y+h),(x,y)], stroke, 2, True, record=False)

    def line(self, points, color=LINE, width=2, dashed=False, arrow=False, record=True):
        if record:
            self.ops.append(("line", points, color, width, dashed, arrow))
        scaled = [(round(x*SCALE), round(y*SCALE)) for x,y in points]
        if dashed:
            for (x1,y1),(x2,y2) in zip(scaled, scaled[1:]):
                length = math.hypot(x2-x1,y2-y1)
                for offset in range(0, math.ceil(length), 13*SCALE):
                    end = min(offset+7*SCALE,length)
                    if length:
                        self.draw.line([(x1+(x2-x1)*offset/length,y1+(y2-y1)*offset/length),
                                        (x1+(x2-x1)*end/length,y1+(y2-y1)*end/length)],
                                       fill=color,width=width*SCALE)
        else:
            self.draw.line(scaled,fill=color,width=width*SCALE,joint="curve")
        if arrow:
            (x1,y1),(x2,y2)=points[-2:]
            angle=math.atan2(y2-y1,x2-x1)
            tip=(x2*SCALE,y2*SCALE)
            wings=[((x2-12*math.cos(angle)+s*5*math.sin(angle))*SCALE,
                    (y2-12*math.sin(angle)-s*5*math.cos(angle))*SCALE) for s in (-1,1)]
            self.draw.polygon([tip,*wings],fill=color)

    def text(self,x,y,label,size=18,color=INK,bold=False,align="center",max_width=None):
        lines=label.split("\n")
        while max_width and size > 12 and any(
            self.draw.textlength(line,font=self.font(size,bold)) > max_width*SCALE for line in lines
        ):
            size-=1
        if max_width and any(self.draw.textlength(line,font=self.font(size,bold)) > max_width*SCALE for line in lines):
            raise ValueError(f"Text exceeds its box: {label}")
        self.ops.append(("text",x,y,label,size,color,bold,align))
        step=size*1.48
        for i,line in enumerate(lines):
            cy=y+(i-(len(lines)-1)/2)*step
            self.draw.text((x*SCALE,cy*SCALE),line,font=self.font(size,bold),fill=color,
                           anchor="lm" if align=="left" else "mm")

    def box(self,x,y,w,h,label,fill="#CDE4FC",stroke="#91B5DB",size=18,
            bold=False,dashed=False):
        self.rect(x,y,w,h,fill,stroke,8,dashed)
        self.text(x+w/2,y+h/2,label,size,bold=bold,max_width=w-26)

    def panel(self,x,y,w,h,title,fill=PANEL):
        self.rect(x,y,w,h,fill,LINE,0)
        if title:
            self.text(x+18,y+24,title,18,bold=True,align="left",max_width=w-36)

    def layer(self,label,y,h):
        self.line([(126,y+2),(116,y+2),(116,y+h-2),(126,y+h-2)],color="#7892AE")
        self.text(74,y+h/2,"\n".join(label),22,color=MUTED,bold=True)

    def arrow(self,points,color="#5092D5",dashed=False):
        self.line(points,color,3,dashed,True)

    def footer(self,first,second=""):
        y=self.height-60
        self.line([(148,y-20),(1544,y-20)],color="#DDE5EE",width=1)
        self.text(148,y,first,14,color=MUTED,align="left")
        if second:
            self.text(148,y+25,second,14,color=MUTED,align="left")

    def save(self):
        svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" height="{self.height}" viewBox="0 0 {self.width} {self.height}" role="img" aria-labelledby="title desc">',
             f'<title id="title">{escape(self.title)} · Trade Copilot</title>',
             '<desc id="desc">Trade Copilot 当前实现的中文架构图。可编辑源文件与说明见同目录 README。</desc>',
             '<defs><marker id="arrow5092D5" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto" markerUnits="userSpaceOnUse"><path d="M0 0L10 4L0 8Z" fill="#5092D5"/></marker><marker id="arrowB9843D" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto" markerUnits="userSpaceOnUse"><path d="M0 0L10 4L0 8Z" fill="#B9843D"/></marker></defs>']
        model=ET.Element("mxGraphModel",dx="1600",dy=str(self.height),grid="1",gridSize="10",
                         page="1",pageScale="1",pageWidth="1600",pageHeight=str(self.height))
        root=ET.SubElement(model,"root")
        ET.SubElement(root,"mxCell",id="0")
        ET.SubElement(root,"mxCell",id="1",parent="0")
        for i,op in enumerate(self.ops,2):
            kind=op[0]
            if kind=="rect":
                _,x,y,w,h,fill,stroke,r,dashed=op
                dash=' stroke-dasharray="8 5"' if dashed else ""
                svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" stroke="{stroke}" stroke-width="2"{dash}/>')
                style=f"rounded={int(bool(r))};arcSize=10;whiteSpace=wrap;html=1;fillColor={fill};strokeColor={stroke};strokeWidth=2;dashed={int(dashed)};"
                cell=ET.SubElement(root,"mxCell",id=str(i),value="",style=style,vertex="1",parent="1")
                ET.SubElement(cell,"mxGeometry",x=str(x),y=str(y),width=str(w),height=str(h),**{"as":"geometry"})
            elif kind=="text":
                _,x,y,label,size,color,bold,align=op
                lines=label.split("\n")
                step=size*1.48
                anchor="start" if align=="left" else "middle"
                for n,line in enumerate(lines):
                    cy=y+(n-(len(lines)-1)/2)*step
                    svg.append(f'<text x="{x}" y="{cy}" font-family="Microsoft YaHei, Noto Sans CJK SC, PingFang SC, sans-serif" font-size="{size}" font-weight="{700 if bold else 400}" fill="{color}" text-anchor="{anchor}" dominant-baseline="central">{escape(line)}</text>')
                text_w=max(self.draw.textlength(line,font=self.font(size,bold))/SCALE for line in lines)+8
                text_h=step*len(lines)
                cell=ET.SubElement(root,"mxCell",id=str(i),value="<br>".join(escape(line) for line in lines),
                                   style=f"text;html=1;strokeColor=none;fillColor=none;align={align};verticalAlign=middle;fontFamily=Microsoft YaHei;fontSize={size};fontColor={color};fontStyle={int(bold)};whiteSpace=wrap;",
                                   vertex="1",parent="1")
                ET.SubElement(cell,"mxGeometry",x=str(x if align=="left" else x-text_w/2),
                              y=str(y-text_h/2),width=str(text_w),height=str(text_h),**{"as":"geometry"})
            elif kind=="line":
                _,points,color,width,dashed,arrow=op
                coords=" ".join(f"{x},{y}" for x,y in points)
                attrs=(' stroke-dasharray="8 5"' if dashed else "")+(f' marker-end="url(#arrow{color[1:]})"' if arrow else "")
                svg.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linejoin="round"{attrs}/>')
                cell=ET.SubElement(root,"mxCell",id=str(i),style=f"edgeStyle=none;rounded=0;html=1;strokeColor={color};strokeWidth={width};dashed={int(dashed)};endArrow={'block' if arrow else 'none'};endFill=1;",edge="1",parent="1")
                geometry=ET.SubElement(cell,"mxGeometry",relative="1",**{"as":"geometry"})
                ET.SubElement(geometry,"mxPoint",x=str(points[0][0]),y=str(points[0][1]),**{"as":"sourcePoint"})
                ET.SubElement(geometry,"mxPoint",x=str(points[-1][0]),y=str(points[-1][1]),**{"as":"targetPoint"})
                if len(points)>2:
                    array=ET.SubElement(geometry,"Array",**{"as":"points"})
                    for px,py in points[1:-1]:
                        ET.SubElement(array,"mxPoint",x=str(px),y=str(py))
        svg.append("</svg>")
        (OUT/f"{self.name}.svg").write_text("\n".join(svg)+"\n",encoding="utf-8")
        self.image.save(OUT/f"{self.name}.png",optimize=True)
        mxfile=ET.Element("mxfile",host="app.diagrams.net",version="26.0.0")
        page=ET.SubElement(mxfile,"diagram",id=self.name,name=self.title)
        page.append(model)
        ET.indent(mxfile,space="  ")
        ET.ElementTree(mxfile).write(OUT/f"{self.name}.drawio",encoding="utf-8",xml_declaration=True)
        print(f"{self.name}: SVG + PNG ({self.width*SCALE}x{self.height*SCALE}) + drawio")

def technical_framework():
    d=Diagram("technical-framework","技术框架图",
              "TRADE COPILOT   /   接入 → 业务编排 → 共享内核 → 数据存储",1190)
    d.layer("接入",154,124)
    for x,title,label in [
        (148,"命令行","Python CLI · argparse / asyncio"),
        (622,"HTTP 客户端","REST / JSON · OpenAPI 文档"),
        (1096,"事件与定时","ESP webhook · scheduler tick")]:
        d.panel(x,154,448,124,title)
        d.box(x+20,207,408,48,label,fill=BLUE,size=18)
    d.line([(846,278),(846,298),(1320,298),(1320,278)],width=2)
    d.arrow([(372,278),(372,292),(136,292),(136,520),(148,520)])
    d.text(230,302,"CLI 直连业务运行时",14,color=MUTED)
    d.arrow([(846,278),(846,320)])
    d.layer("接口",326,88)
    d.panel(148,326,1396,88,"HTTP 控制面",fill="#FCE9E9")
    for x,w,label in [(398,304,"FastAPI · Uvicorn"),(726,310,"Pydantic v2"),(1060,464,"API Key / HMAC · 按配置启用")]:
        d.box(x,348,w,44,label,fill=BLUE,size=18)
    d.arrow([(658,414),(658,450)])
    d.layer("服务",456,388)
    d.panel(148,456,1020,130,"业务编排 · app/track_a",MINT)
    for x,label in [
        (168,"客户开发\nb2b_account_acquisition"),
        (500,"RFQ 研判\nrfq_triage"),
        (832,"客户再激活\nb2b_reactivation")]:
        d.box(x,506,316,60,label,fill="#BDE6D7",size=17)
    d.arrow([(658,586),(658,616)])
    d.panel(148,622,1020,222,"共享内核 · app/kernel",PANEL)
    for x,label in [
        (168,"持久化工作流\n检查点 · 人工中断 · 定时恢复"),
        (500,"瀑布流补全\n成本排序 · 验证门 · 事实缓存"),
        (832,"Agent 运行时\n工具白名单 · 有界自修复")]:
        d.box(x,674,316,64,label,fill="#CDE4FC",size=17)
    d.box(168,758,480,62,"事实断言与联系策略\n工厂事实 · 页脚 · 抑制名单 · 发信池",size=17)
    d.box(668,758,480,62,"实体本体与三层记忆\nHARD_FACT · EPISODIC · PROCEDURAL",size=16)
    d.panel(1192,456,352,174,"外部适配 · 按配置启用",PEACH)
    for y,label in [(504,"LLM / VLM · OpenAI 兼容"),(544,"邮箱验证 · MillionVerifier"),(584,"ESP · Instantly / Smartlead")]:
        d.box(1210,y,316,32,label,fill="#F7CFA0",size=16)
    d.arrow([(1168,548),(1189,548)])
    d.panel(1192,652,352,192,"横向支撑",MINT)
    for y,label in [(700,"网站调研 · DNS/MX · 抓取"),(742,"文档处理 · PDF / DOCX / 图纸"),(784,"配置加载 · .env / 环境变量")]:
        d.box(1210,y,316,36,label,fill="#BDE6D7",size=16)
    d.arrow([(658,844),(658,876)])
    d.layer("存储",882,126)
    d.panel(148,882,1396,126,"数据存储 · 默认 SQLite",GRAY)
    d.box(168,932,638,54,"SQLite 运行时\n实体 · 事实 · 信号账本 · 工作流检查点",fill="#D6DFE9",size=17)
    d.box(830,932,338,54,"本地向量检索\n哈希嵌入 · 余弦相似度",fill="#D6DFE9",size=17)
    d.box(1192,932,332,54,"PostgreSQL + pgvector\n适配器已提供 · 尚未接入",fill=PEACH,stroke="#C19E65",size=16,dashed=True)
    d.layer("交付",1038,66)
    d.panel(148,1038,1396,66,"",fill="#E1EAF5")
    d.box(168,1052,310,38,"Python 3.12+ · asyncio",fill="#BBD5F2",size=17)
    d.box(500,1052,648,38,"GitHub Actions · unittest · CodeQL · Dependabot",fill="#BBD5F2",size=17)
    d.box(1170,1052,354,38,"Docker · Docker Compose",fill="#BBD5F2",size=17)
    d.footer("实线模块：当前实现。虚线模块：尚未接入当前 API / CLI 运行时。",
             "模型、验证、ESP 默认可使用 no-op 实现；网站与 DNS 查询仍可能访问网络。")
    d.save()

def technical_logic():
    d=Diagram("technical-logic","技术逻辑图",
              "TRADE COPILOT   /   创建运行 → 节点执行 → 检查点 → 分支与信号恢复",1230)
    d.layer("接入",154,108)
    d.panel(148,154,1396,108,"任务创建",PANEL)
    for x,label in [(168,"API / CLI\n提交任务与初始状态"),(514,"选择 WorkflowDefinition\n注册节点与入口"),
                    (860,"生成 run_id\n创建 workflow_runs"),(1206,"进入 RUNNING\n开始 step_until_pause")]:
        d.box(x,198,318,46,label,fill=BLUE,size=16)
    for x in (486,832,1178):
        d.arrow([(x,221),(x+25,221)])
    d.arrow([(622,262),(622,300)])
    d.layer("执行",306,420)
    d.panel(148,306,948,420,"持久化工作流引擎 · DurableWorkflowEngine",MINT)
    d.box(172,364,266,68,"读取当前运行\ncurrent_node + state",fill="#BDE6D7",size=18)
    d.box(496,364,266,68,"执行业务节点\nawait handler(state)",fill="#BDE6D7",size=18)
    d.box(820,364,252,68,"正常返回\nTransition",fill="#BDE6D7",size=18)
    d.arrow([(438,398),(490,398)])
    d.arrow([(762,398),(814,398)])
    d.arrow([(946,432),(946,492)])
    d.box(496,498,576,76,"保存 workflow_checkpoints\n更新节点、业务数据与运行状态并提交",fill="#CDE4FC",size=18)
    d.arrow([(629,432),(629,468),(305,468),(305,492)],color="#B9843D")
    d.box(172,498,266,76,"节点异常 → FAILED\n记录 error_message",fill=PEACH,stroke="#D4B181",size=17)
    d.arrow([(784,574),(784,630)])
    d.box(172,636,900,64,"依据 Transition 继续、等待或结束\n正常节点完成后保存检查点；外部调用发生在检查点写入之前",fill="#FFFFFF",size=17)
    d.panel(1120,306,424,420,"节点能力与执行边界",PANEL)
    for y,label in [(364,"工厂知识与本体记忆"),(438,"模型 / 网站调研 / 邮箱验证 / ESP"),(512,"PDF / DOCX / 图纸解析")]:
        d.box(1140,y,384,52,label,size=17)
    d.box(1140,602,384,94,"外部副作用与状态写入\n不是同一事务\n不保证投递恰好一次",fill=PEACH,stroke="#D4B181",size=17)
    d.arrow([(622,726),(622,760)])
    d.layer("分支",766,134)
    d.panel(148,766,1396,134,"状态转移",PANEL)
    for x,label,fill in [
        (168,"Next\nRUNNING · 下一节点","#CDE4FC"),
        (442,"Interrupt\nWAITING_HUMAN",PEACH),
        (716,"SleepUntil\nWAITING_TIMER",PEACH),
        (990,"Complete\nCOMPLETED",MINT),
        (1264,"Cancel\nCANCELLED",GRAY)]:
        d.box(x,820,260,58,label,fill=fill,size=17)
    d.layer("恢复",936,96)
    d.panel(148,936,1396,96,"信号恢复 · 重新进入节点执行",MINT)
    for x,label in [(168,"人工补充 / 批准 / 拒绝\nsend_signal → RUNNING"),
                    (638,"显式定时扫描到期运行\nTIMER_FIRED → RUNNING"),
                    (1108,"Next 直接继续；终态退出\n异常进入 FAILED 供排查")]:
        d.box(x,978,416,44,label,fill="#BDE6D7",size=14)
    d.layer("事件",1068,76)
    d.panel(148,1068,1396,76,"",PEACH)
    for x,label in [(168,"ESP webhook\n按配置启用 HMAC"),(514,"幂等信号\nprovider + event_id"),
                    (860,"匹配账号\n取消活跃工作流"),(1206,"结果处理\n抑制 / 域名健康 / 归因")]:
        d.box(x,1082,318,48,label,fill="#F7CFA0",size=16)
    for x in (486,832,1178):
        d.arrow([(x,1106),(x+25,1106)])
    d.footer("状态恢复通过 send_signal / tick_due_timers 驱动；启动 API 不会自动启动定时扫描。",
             "ESP 重复事件直接返回；取消依赖账号匹配。无分布式工作租约，不承诺并行执行安全。")
    d.save()

def business_architecture():
    d=Diagram("business-architecture","业务架构图",
              "TRADE COPILOT   /   业务角色 × 三类工作流 × 共享业务支撑",1130)
    d.layer("角色",154,100)
    d.panel(148,154,1396,100,"业务参与者 · 通过 CLI / API 协作",PANEL)
    for x,label in [(168,"外贸业务人员 · 客户调研与跟进"),(638,"车间技术人员 · 图纸与工艺复核"),(1108,"工厂负责人 · 知识维护与商务确认")]:
        d.box(x,202,416,34,label,fill=BLUE,size=16)
    d.layer("业务能力",292,568)
    columns=[
        (148,"01  客户开发",[
            ("公司域名与采购信号","网站 / DNS / 出货 CSV",GRAY),
            ("联系人补全与开发信","缓存 → 探测 → 抓取 → 验证",MINT),
            ("人工补录与审核","联系人补充 · 开发信批准",PEACH),
            ("客户触达与跟进","ESP 投递 · 到期跟进检查",LILAC)]),
        (622,"02  RFQ 研判",[
            ("询价需求与资料","文本 / PDF / 工程图纸",GRAY),
            ("需求解析与信息补全","结构化拆解 · 缺失信息提示",MINT),
            ("人工复核与商务确认","图纸核对 · 单价 / 付款 / 交期",PEACH),
            ("报价回复草稿","需求摘要 + 人工确认的商务条件",LILAC)]),
        (1096,"03  客户再激活",[
            ("工厂事件","原料价 / 认证 / 产能 / 运费",GRAY),
            ("匹配沉睡客户","资格筛选 · 事实约束 · 草稿",MINT),
            ("人工批准再次触达","APPROVE_REACTIVATION",PEACH),
            ("再激活触达记录","复用投递与跟进节点",LILAC)])
    ]
    for x,title,cards in columns:
        d.panel(x,292,448,568,"",PANEL)
        d.box(x+20,312,408,46,title,fill=BLUE,size=22,bold=True)
        for idx,(main,detail,fill) in enumerate(cards):
            y=390+idx*112
            d.box(x+30,y,388,76,main+"\n"+detail,fill=fill,size=18,
                  stroke="#D4B181" if fill==PEACH else LINE)
            if idx<3:
                d.arrow([(x+224,y+76),(x+224,y+106)])
        d.text(x+224,832,["开发信与联系结果","需求与报价内容","再触达与信号结果"][int((x-148)/474)],
               16,color=MUTED)
    d.arrow([(826,860),(826,896)])
    d.arrow([(866,902),(866,866)])
    d.layer("支撑",902,120)
    d.panel(148,902,1396,120,"共享业务支撑",MINT)
    for x,label in [
        (168,"工厂知识资产\n产品 · 材料 · 认证 · 交期"),
        (638,"联系与发送策略\n事实断言 · 页脚 · 抑制名单 · 域名池"),
        (1108,"客户与结果记忆\n客户实体 · 交互信号 · 流程经验")]:
        d.box(x,950,416,56,label,fill="#BDE6D7",size=17)
    d.footer("琥珀色为人工环节。图示角色表示业务职责，当前系统未实现角色权限体系。",
             "RFQ 只生成回复草稿；跟进完成标记不等同于自动续发。当前范围不含订单、收款与物流。")
    d.save()

if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    technical_framework()
    technical_logic()
    business_architecture()
