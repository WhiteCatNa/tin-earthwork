#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成汇报演示《高铁两期土方约束TIN软件应用与精度分析》（17 页，16:9）。

- 图表均为 PowerPoint 原生图表，可在软件内直接改数；颜色、字体取自主题，可整体更换。
- 数字读自 docs/paper_cahsr/ 下的归档试验结果，与论文一致。
- 三维地形图由 tools/render_cahsr_terrain.py 生成，界面截图由 cpp/tools/ui_snapshot.cpp 生成。
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_MARKER_STYLE, XL_TICK_LABEL_POSITION, XL_TICK_MARK
from pptx.enum.dml import MSO_LINE, MSO_THEME_COLOR as TC
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

ROOT = Path(__file__).resolve().parents[1]
CAHSR = ROOT / "docs" / "paper_cahsr"
ASSET = CAHSR / "ppt_assets"
OUT = ROOT / "docs" / "paper" / "高铁两期土方约束TIN软件应用与精度分析_汇报演示.pptx"

FONT = "Microsoft YaHei"
THEME = {
    "dk1": "17262A", "lt1": "FFFFFF", "dk2": "10282C", "lt2": "EEF3F3",
    "accent1": "00897B", "accent2": "D9730D", "accent3": "C8553D", "accent4": "2F6FA3",
    "accent5": "5C6B70", "accent6": "C9D1D4", "hlink": "00897B", "folHlink": "5C6B70",
}
INK, WHITE, DARK, PALE = TC.TEXT_1, TC.BACKGROUND_1, TC.TEXT_2, TC.BACKGROUND_2
TEAL, ORANGE, RED, BLUE, MUTED, GREY = TC.ACCENT_1, TC.ACCENT_2, TC.ACCENT_3, TC.ACCENT_4, TC.ACCENT_5, TC.ACCENT_6
GRID = {2: GREY, 5: RGBColor(0x9A, 0xA7, 0xAC), 10: RGBColor(0x66, 0x75, 0x7B), 20: RGBColor(0x36, 0x45, 0x4B)}
AMBER = RGBColor(0xF2, 0xA3, 0x3A)
MIST = RGBColor(0xC7, 0xD8, 0xD8)


# ---------------------------------------------------------------- 模板
def set_color(fmt: Any, color: Any) -> None:
    if isinstance(color, RGBColor):
        fmt.rgb = color
    else:
        fmt.theme_color = color


def new_deck() -> Any:
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    master = prs.slide_master
    theme_part = next(r.target_part for r in master.part.rels.values() if r.reltype.endswith("/theme"))
    t = etree.fromstring(theme_part.blob)
    A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    t.set("name", "两期土方")
    scheme = t.find(f".//{A}clrScheme")
    scheme.set("name", "两期土方")
    for el in scheme:
        key = etree.QName(el).localname
        for c in list(el):
            el.remove(c)
        etree.SubElement(el, f"{A}srgbClr").set("val", THEME[key])
    for tag in ("majorFont", "minorFont"):
        f = t.find(f".//{A}{tag}")
        for k in ("latin", "ea", "cs"):
            f.find(f"{A}{k}").set("typeface", FONT if k != "cs" else "")
        for extra in f.findall(f"{A}font"):
            f.remove(extra)
    theme_part._blob = etree.tostring(t, xml_declaration=True, encoding="UTF-8", standalone=True)

    # 仅保留“仅标题”和“空白”两个版式
    layouts = master.slide_layouts
    for i, lay in reversed(list(enumerate(layouts))):
        if i in (5, 6):
            lay._element.cSld.set("name", {5: "内容页", 6: "全图页"}[i])
        else:
            layouts.remove(lay)
    title_style = master._element.find(qn("p:txStyles")).find(qn("p:titleStyle")).find(qn("a:lvl1pPr"))
    title_style.set("algn", "l")
    rpr = title_style.find(qn("a:defRPr"))
    rpr.set("sz", "3200")
    rpr.set("b", "1")
    for holder in [master] + list(master.slide_layouts):
        for sh in list(holder.placeholders):
            kind = sh.placeholder_format.type
            name = str(kind)
            if "TITLE" in name:
                sh.left, sh.top, sh.width, sh.height = Inches(0.6), Inches(0.42), Inches(12.13), Inches(0.8)
                bp = sh.text_frame._txBody.find(qn("a:bodyPr"))
                for k in ("lIns", "rIns", "tIns", "bIns"):
                    bp.set(k, "0")
                sh.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
            elif "SLIDE_NUMBER" in name:
                sh.left, sh.top, sh.width, sh.height = Inches(11.73), Inches(6.98), Inches(1.0), Inches(0.28)
            elif "BODY" in name:
                sh.left, sh.top, sh.width, sh.height = Inches(0.6), Inches(1.5), Inches(12.13), Inches(5.2)
            else:
                sh._element.getparent().remove(sh._element)
    return prs


class Page:
    """一页幻灯片及其自动播放的进入效果。"""

    def __init__(self, prs: Any, title: Optional[str], notes: str, source: str = "", dark: bool = False) -> None:
        self.s = prs.slides.add_slide(prs.slide_layouts[0 if title else 1])
        self.steps: List[List[Tuple[Any, str]]] = []
        if dark:
            self.s.background.fill.solid()
            set_color(self.s.background.fill.fore_color, DARK)
        if title:
            self.s.shapes.title.text_frame.text = title
        if not dark:
            lay_num = next((p for p in self.s.slide_layout.placeholders if "SLIDE_NUMBER" in str(p.placeholder_format.type)), None)
            if lay_num is not None:
                self.s.shapes._spTree.append(copy.deepcopy(lay_num._element))
                num = self.s.shapes[-1]
                num.text_frame.paragraphs[0].alignment = PP_ALIGN.RIGHT
        if source:
            self.text(0.6, 6.98, 10.8, 0.28, source, 10.5, MUTED, name="数据来源")
        self.s.notes_slide.notes_text_frame.text = notes

    # ---- 基本元素
    def text(self, x, y, w, h, content, size=16, color=INK, *, bold=False, align="l", anchor="t", name="文本", line=1.0, after=0):
        """content 为字符串，或段落列表；段落可为字符串或 (文字, {size,color,bold}) 片段列表。"""
        box = self.s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        box.name = name
        self._fill_text(box.text_frame, content, size, color, bold, align, anchor, line, after)
        return box

    @staticmethod
    def _fill_text(tf, content, size, color, bold, align, anchor, line=1.0, after=0):
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}[anchor]
        paras = content if isinstance(content, list) else [content]
        for i, para in enumerate(paras):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.alignment = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}[align]
            p.line_spacing = line
            p.space_after = Pt(after if i < len(paras) - 1 else 0)
            for run in (para if isinstance(para, list) else [(para, {})]):
                txt, o = run if isinstance(run, tuple) else (run, {})
                r = p.add_run()
                r.text = txt
                r.font.size = Pt(o.get("size", size))
                r.font.bold = o.get("bold", bold)
                set_color(r.font.color, o.get("color", color))

    def shape(self, kind, x, y, w, h, fill=PALE, line=None, *, lw=1.0, name="图形", radius=None, alpha=None, dash=False):
        sh = self.s.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
        return self._style(sh, fill, line, lw, name, radius, alpha, dash)

    @staticmethod
    def _style(sh, fill, line, lw, name, radius=None, alpha=None, dash=False):
        sh.name = name
        sh.shadow.inherit = False
        style = sh._element.find(qn("p:style"))
        if style is not None:
            sh._element.remove(style)  # 去掉默认样式自带的阴影
        if radius is not None:
            sh.adjustments[0] = radius
        if fill is None:
            sh.fill.background()
        else:
            sh.fill.solid()
            set_color(sh.fill.fore_color, fill)
            if alpha is not None:
                clr = sh.fill._xPr.find(qn("a:solidFill"))[0]
                etree.SubElement(clr, qn("a:alpha")).set("val", str(int(alpha * 1000)))
        if line is None:
            sh.line.fill.background()
        else:
            set_color(sh.line.color, line)
            sh.line.width = Pt(lw)
            if dash:
                sh.line.dash_style = MSO_LINE.DASH
        return sh

    def card(self, x, y, w, h, fill=PALE, name="底板"):
        return self.shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, y, w, h, fill, name=name, radius=0.12 / min(w, h))

    def poly(self, pts, fill=None, line=None, *, lw=1.5, closed=True, name="图形", alpha=None, dash=False):
        fb = self.s.shapes.build_freeform(Inches(pts[0][0]), Inches(pts[0][1]), scale=1.0)
        fb.add_line_segments([(Inches(a), Inches(b)) for a, b in pts[1:]], close=closed)
        return self._style(fb.convert_to_shape(), fill, line, lw, name, None, alpha, dash)

    def line(self, x1, y1, x2, y2, color=INK, lw=1.5, *, dash=False, arrow=False, both=False, name="线"):
        c = self.s.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
        c.name = name
        set_color(c.line.color, color)
        c.line.width = Pt(lw)
        if dash:
            c.line.dash_style = MSO_LINE.DASH
        ln = c.line._get_or_add_ln()
        if both:
            etree.SubElement(ln, qn("a:headEnd")).set("type", "triangle")
        if arrow or both:
            etree.SubElement(ln, qn("a:tailEnd")).set("type", "triangle")
        return c

    def dot(self, x, y, r=0.07, color=INK, name="点"):
        return self.shape(MSO_SHAPE.OVAL, x - r, y - r, 2 * r, 2 * r, color, name=name)

    def badge(self, x, y, d, label, fill=TEAL, size=18):
        b = self.shape(MSO_SHAPE.OVAL, x, y, d, d, fill, name=f"序号{label}")
        self._fill_text(b.text_frame, label, size, WHITE, True, "c", "m")
        return b

    def picture(self, path: Path, x, y, w, h, alt: str, rounded=False):
        pic = self.s.shapes.add_picture(str(path), Inches(x), Inches(y), Inches(w), Inches(h))
        pic.name = alt[:20]
        pic._element.nvPicPr.cNvPr.set("descr", alt)
        if rounded:
            pic.auto_shape_type = MSO_SHAPE.ROUNDED_RECTANGLE
            av = pic._element.spPr.find(qn("a:prstGeom")).get_or_add_avLst()
            gd = etree.SubElement(av, qn("a:gd"))
            gd.set("name", "adj")
            gd.set("fmla", "val 2000")
        return pic

    # ---- 图表
    def chart(self, kind, x, y, w, h, cats, series, *, colors, fmt="0.0", labels=True, legend=True, gap=60, overlap=-5,
              vmax=None, vmin=None, log=False, title="", axis_title="", name="图表", val_axis=False, size=12, label_only=None):
        cd = CategoryChartData()
        cd.categories = cats
        for n, v in series:
            cd.add_series(n, v)
        gf = self.s.shapes.add_chart(kind, Inches(x), Inches(y), Inches(w), Inches(h), cd)
        gf.name = name
        gf._element.nvGraphicFramePr.cNvPr.set("descr", name)
        ch = gf.chart
        ch.font.size = Pt(size)
        set_color(ch.font.color, MUTED)
        ch.has_title = bool(title)
        if title:
            tf = ch.chart_title.text_frame
            tf.text = title
            f = tf.paragraphs[0].runs[0].font
            f.size, f.bold = Pt(14), True
            set_color(f.color, INK)
            ch.chart_title.include_in_layout = False
        ch.has_legend = legend and len(series) > 1
        if ch.has_legend:
            ch.legend.position = XL_LEGEND_POSITION.TOP
            ch.legend.include_in_layout = False
            ch.legend.font.size = Pt(size)
            set_color(ch.legend.font.color, INK)
        va, ca = ch.value_axis, ch.category_axis
        va.visible = val_axis
        va.has_major_gridlines = val_axis
        if val_axis:
            set_color(va.major_gridlines.format.line.color, GREY)
            va.major_gridlines.format.line.width = Pt(0.5)
            va.format.line.fill.background()
            va.major_tick_mark = XL_TICK_MARK.NONE
            va.tick_labels.number_format, va.tick_labels.number_format_is_linked = "General", False
        if vmax is not None:
            va.maximum_scale = vmax
        va.minimum_scale = vmin if vmin is not None else (None if log else 0)
        if log:
            sc = va._element.find(qn("c:scaling"))
            lb = etree.Element(qn("c:logBase"))
            lb.set("val", "10")
            sc.insert(0, lb)
        if axis_title:
            va.has_title = True
            va.axis_title.text_frame.text = axis_title
            f = va.axis_title.text_frame.paragraphs[0].runs[0].font
            f.size, f.bold = Pt(size), False
            set_color(f.color, MUTED)
        ca.major_tick_mark = XL_TICK_MARK.NONE
        set_color(ca.format.line.color, GREY)
        ca.tick_labels.font.size = Pt(size)
        set_color(ca.tick_labels.font.color, INK)
        ca.tick_label_position = XL_TICK_LABEL_POSITION.LOW
        plot = ch.plots[0]
        is_line = kind in (XL_CHART_TYPE.LINE_MARKERS, XL_CHART_TYPE.LINE)
        if not is_line:
            plot.gap_width, plot.overlap = gap, overlap
        for i, ser in enumerate(plot.series):
            c = colors[i] if len(series) > 1 or not isinstance(colors[0], list) else None
            if is_line:
                col, dash = c
                ser.smooth = False
                set_color(ser.format.line.color, col)
                ser.format.line.width = Pt(2.5)
                if dash:
                    ser.format.line.dash_style = MSO_LINE.DASH
                ser.marker.style, ser.marker.size = XL_MARKER_STYLE.CIRCLE, 8
                ser.marker.format.fill.solid()
                set_color(ser.marker.format.fill.fore_color, WHITE if dash else col)
                set_color(ser.marker.format.line.color, col)
            elif c is None:
                for k, pc in enumerate(colors[0]):
                    pt = ser.points[k]
                    pt.format.fill.solid()
                    set_color(pt.format.fill.fore_color, pc)
            else:
                ser.format.fill.solid()
                set_color(ser.format.fill.fore_color, c)
            if labels and (label_only is None or i in label_only):
                dl = ser.data_labels
                dl.show_value = True
                dl.number_format, dl.number_format_is_linked = fmt, False
                dl.font.size = Pt(size)
                set_color(dl.font.color, INK)
                dl.position = XL_LABEL_POSITION.ABOVE if is_line else XL_LABEL_POSITION.OUTSIDE_END
        return gf

    # ---- 动画：进入本页后依次自动播放，不占用点击
    def play(self, *step: Tuple[Any, str]) -> None:
        self.steps.append(list(step))

    def finish(self) -> None:
        sld = self.s._element
        P = "http://schemas.openxmlformats.org/presentationml/2006/main"
        timing = ""
        if self.steps:
            ids = iter(range(3, 9999))
            outer, body, bld = next(ids), "", ""
            for k, step in enumerate(self.steps):
                inner = ""
                sid = next(ids)
                for j, (sh, eff) in enumerate(step):
                    e, a, b = next(ids), next(ids), next(ids)
                    preset, sub, filt, dur = {"wipe": (22, 8, "wipe(left)", 700), "up": (22, 4, "wipe(down)", 600), "fade": (10, 0, "fade", 450)}[eff]
                    spid = sh.shape_id
                    tag = etree.QName(sh._element).localname
                    grp = ' grpId="0"' if tag in ("sp", "graphicFrame") else ""
                    if tag == "sp":
                        bld += f'<p:bldP spid="{spid}" grpId="0"{" animBg=" + chr(34) + "1" + chr(34) if sh.shape_type != 17 else ""}/>'
                    elif tag == "graphicFrame":
                        bld += f'<p:bldGraphic spid="{spid}" grpId="0"><p:bldAsOne/></p:bldGraphic>'
                    node = "afterEffect" if j == 0 else "withEffect"
                    tgt = f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
                    inner += (
                        f'<p:par><p:cTn id="{e}" presetID="{preset}" presetClass="entr" presetSubtype="{sub}" fill="hold"{grp} nodeType="{node}">'
                        f'<p:stCondLst><p:cond delay="0"/></p:stCondLst><p:childTnLst>'
                        f'<p:set><p:cBhvr><p:cTn id="{a}" dur="1" fill="hold"><p:stCondLst><p:cond delay="0"/></p:stCondLst></p:cTn>{tgt}'
                        f'<p:attrNameLst><p:attrName>style.visibility</p:attrName></p:attrNameLst></p:cBhvr><p:to><p:strVal val="visible"/></p:to></p:set>'
                        f'<p:animEffect transition="in" filter="{filt}"><p:cBhvr><p:cTn id="{b}" dur="{dur}"/>{tgt}</p:cBhvr></p:animEffect>'
                        f'</p:childTnLst></p:cTn></p:par>'
                    )
                body += (
                    f'<p:par><p:cTn id="{sid}" fill="hold"><p:stCondLst><p:cond delay="{k * 550}"/></p:stCondLst>'
                    f'<p:childTnLst>{inner}</p:childTnLst></p:cTn></p:par>'
                )
            timing = (
                f'<p:timing xmlns:p="{P}"><p:tnLst><p:par><p:cTn id="1" dur="indefinite" restart="never" nodeType="tmRoot"><p:childTnLst>'
                f'<p:seq concurrent="1" nextAc="seek"><p:cTn id="2" dur="indefinite" nodeType="mainSeq"><p:childTnLst>'
                f'<p:par><p:cTn id="{outer}" fill="hold"><p:stCondLst><p:cond delay="indefinite"/><p:cond evt="onBegin" delay="0"><p:tn val="2"/></p:cond></p:stCondLst>'
                f'<p:childTnLst>{body}</p:childTnLst></p:cTn></p:par></p:childTnLst></p:cTn>'
                f'<p:prevCondLst><p:cond evt="onPrev" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:prevCondLst>'
                f'<p:nextCondLst><p:cond evt="onNext" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:nextCondLst>'
                f'</p:seq></p:childTnLst></p:cTn></p:par></p:tnLst><p:bldLst>{bld}</p:bldLst></p:timing>'
            ).replace("<p:bldLst></p:bldLst>", "")
        after = sld.find(qn("p:clrMapOvr"))
        trans = etree.fromstring(f'<p:transition xmlns:p="{P}" spd="med"><p:fade/></p:transition>')
        after.addnext(trans)
        if timing:
            trans.addnext(etree.fromstring(timing))


# ---------------------------------------------------------------- 数据与平面图
def load_all() -> Dict[str, Any]:
    j = lambda n: json.loads((CAHSR / n).read_text(encoding="utf-8"))
    return {"bm": j("cahsr_master_benchmark.json"), "rw": j("cahsr_rework_experiments.json"),
            "fair": j("cahsr_sampling_fairness.json")["strategies"], "kern": j("cahsr_kernel_recheck.json")}


def plan_map(bm: Dict[str, Any]) -> np.ndarray:
    """绘制高差平面图，并返回稳定区两期高差（mm）供直方图使用。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm
    import sys
    sys.path.insert(0, str(ROOT / "tools"))
    from generate_cahsr_rework_figures import hillshade

    d = np.load(CAHSR / "public_data" / "cahsr_american_ave_2019_2021.npz")
    o = np.asarray(bm["metadata"]["origin_en"], float)
    x, y = d["xs"] - o[0], d["ys"] - o[1]
    rings = {c: np.asarray(bm["references"][c]["ring_en"], float) - o for c in "AB"}
    fig = plt.figure(figsize=(8.0, 4.4), dpi=300)
    ax = fig.add_axes([0, 0, 1, 1])
    ext = [x[0], x[-1], y[0], y[-1]]
    ax.imshow(0.55 + 0.45 * hillshade(d["z2021"].astype(float)), cmap="gray", origin="lower", extent=ext, vmin=0, vmax=1)
    h = d["h_cut_pos"].astype(float)
    cm = LinearSegmentedColormap.from_list("cf", ["#1F5C8C", "#7FAFD0", "#FFFFFF", "#E59C8B", "#B23C25"])
    rgba = cm(TwoSlopeNorm(0, -9, 7)(h))
    rgba[..., 3] = np.clip(np.abs(h) / 1.2, 0, 1) * 0.88
    ax.imshow(rgba, origin="lower", extent=ext)
    for c, col, lw in (("B", "#17262A", 2.2), ("A", "#D9730D", 2.6)):
        r = np.vstack([rings[c], rings[c][:1]])
        ax.plot(r[:, 0], r[:, 1], color=col, lw=lw)
    ax.set_xlim(-25, 805)
    ax.set_ylim(-100, -100 + 830 * 4.4 / 8.0)
    ax.axis("off")
    ASSET.mkdir(exist_ok=True)
    fig.savefig(ASSET / "plan_map.png")
    plt.close(fig)

    # 稳定区：施工范围外接矩形以外的像元（与论文图6b一致）
    X, Y = np.meshgrid(d["xs"].astype(float), d["ys"].astype(float))
    out = ~((X >= 253780) & (X <= 254610) & (Y >= 4060970) & (Y <= 4061390))
    return ((d["z2021"].astype(float) - d["z2019"].astype(float))[out]) * 1000


def build() -> None:
    D = load_all()
    bm, rw, fair, kern = D["bm"], D["rw"], D["fair"], D["kern"]
    dz = plan_map(bm)
    prs = new_deck()
    pages: List[Page] = []

    def page(*a, **k) -> Page:
        pages.append(Page(prs, *a, **k))
        return pages[-1]

    SRC = "数据：USGS 3DEP 1 m裸地DEM（2019年、2021年），加州高铁美利坚大道立交"

    # 1 封面 ------------------------------------------------------------
    p = page(None, "各位专家好。本次汇报的题目是《高铁两期土方约束TIN软件应用与精度分析》。背景是用真实两期激光雷达地形渲染的加州高铁美利坚大道立交：青色是填方，橙色是挖方，网格就是软件生成的约束三角网。", dark=True)
    p.picture(ASSET / "hero.png", 0, 0, 13.333, 7.5, "加州高铁美利坚大道立交2021年地形与约束三角网三维图")
    p.text(0.7, 5.0, 12.0, 0.8, "高铁两期土方约束TIN软件应用与精度分析", 38, WHITE, bold=True, anchor="m", name="标题")
    p.text(0.7, 5.82, 12.0, 0.4, "以美国加州高铁美利坚大道立交2019年、2021年两期激光雷达地形为例", 18, MIST, name="副标题")
    p.text(0.7, 6.55, 9.0, 0.4, [[("蒋志伟", {"bold": True}), ("  助理工程师        ", {"color": MIST}), ("李邵岩", {"bold": True}), ("  助理工程师", {"color": MIST})]], 16, WHITE, name="作者")
    p.text(9.0, 6.55, 3.73, 0.4, "安徽铁建工程有限公司", 16, WHITE, align="r", name="单位")

    # 2 结论 ------------------------------------------------------------
    p = page("两期土方要算准：先配准，再布点，后剖分", "先说结论。第一，两期高程基准差了8厘米，不改正，净方多计6880方。第二，测点足够多时，沿坡折线布点可以少布约三成内部测点。第三，算量时沿零线剖分三角形，零线与边界带误差为7.5%，同一批测点下方格网在17%以上。后面逐项说明依据。", SRC)
    cols = [
        ("1", "先配准", "6880", " m³", "不改正基准，净方多计的量", "两期高程基准相差−80.86 mm，\n多计量占净方的33.2%", ORANGE),
        ("2", "再布点", "约3", " 成", "可少布的内部测点", "800～1600点时，\n达到与均匀布点相同的精度", TEAL),
        ("3", "后剖分", "7.5", " %", "零线与边界带的TIN误差", "同一批测点下，\n2～20 m方格网为17%～74%", TEAL),
    ]
    for i, (n, head, big, unit, cap, det, c) in enumerate(cols):
        x = 0.6 + i * 4.143
        bg = p.card(x, 1.6, 3.843, 4.95)
        p.badge(x + 0.35, 1.95, 0.5, n, c)
        p.text(x + 1.0, 1.95, 2.6, 0.5, head, 22, INK, bold=True, anchor="m")
        b = p.text(x + 0.35, 2.85, 3.3, 1.1, [[(big, {"size": 60, "bold": True, "color": c}), (unit, {"size": 22, "color": c, "bold": True})]], anchor="m", name="关键数字")
        p.text(x + 0.35, 4.2, 3.2, 0.7, cap, 17, INK, bold=True)
        p.text(x + 0.35, 5.15, 3.2, 1.0, det.split("\n"), 14, MUTED, line=1.25)
        p.play((b, "fade"))

    # 3 误差来源 --------------------------------------------------------
    p = page("复杂工点的土方误差有四个来源", "等宽平缓的路基段，方格网和断面法够用。但变宽引道、边沟、跨线缺口这些地方，不同方法的结果常常对不上。原因归为四类：边界外多算、挖填互相抵消、两期高程基准不一致、大坐标把有效位数占掉。前三类影响方量，第四类影响构网是否可靠。")
    heads = [("边界失真", "凹口外侧被跨接成三角形，\n方格网在斜边界出现锯齿"), ("跨零抵消", "同一单元有挖有填，\n按平均高差算会互相抵消"),
             ("基准偏移", "两期起算面差 δ，\n净方就多出或少掉 A·δ"), ("大坐标舍入", "整数位占掉有效数字，\n近共线点可能判错方位")]
    for i, (h, t) in enumerate(heads):
        x = 0.6 + i * 3.085
        p.card(x, 1.6, 2.875, 3.1)
        p.text(x, 5.0, 2.875, 0.45, h, 22, INK, bold=True)
        p.text(x, 5.55, 2.875, 1.1, t.split("\n"), 15, MUTED, line=1.25)
    # a 凹边界
    X, Y = 0.95, 2.12
    U = lambda q: [(X + a * 2.15, Y + b * 2.05) for a, b in q]
    p.poly(U([(0, .15), (1, 0), (1, .34), (.5, .42), (.5, .62), (1, .7), (1, 1), (0, .85)]), TEAL, None, name="收方边界", alpha=35)
    p.poly(U([(0, .15), (1, 0), (1, .34), (.5, .42), (.5, .62), (1, .7), (1, 1), (0, .85)]), None, TEAL, lw=2, name="收方边界线")
    a1 = p.poly(U([(1, .34), (.5, .42), (.5, .62), (1, .7)]), ORANGE, ORANGE, name="多算区域", alpha=45, dash=True)
    a2 = p.text(X + 1.12, Y + 0.93, 0.98, 0.3, "多算", 14, INK, bold=True, align="c", anchor="m")
    p.play((a1, "wipe"), (a2, "fade"))
    # b 跨零
    X = 0.6 + 3.085
    zx, zy = X + 0.3, 3.12
    p.poly([(zx, zy), (zx + 1.05, zy), (zx, zy - 0.95)], RED, None, name="挖")
    p.poly([(zx + 1.05, zy), (zx + 2.27, zy), (zx + 2.27, zy + 1.05)], BLUE, None, name="填")
    p.line(zx - 0.1, zy, zx + 2.37, zy, INK, 1.25, dash=True, name="零线")
    p.text(zx + 0.08, zy - 0.4, 0.4, 0.3, "挖", 14, WHITE, bold=True, anchor="m")
    p.text(zx + 1.8, zy + 0.1, 0.4, 0.3, "填", 14, WHITE, bold=True, anchor="m")
    p.text(zx + 1.2, zy - 0.42, 1.1, 0.3, "零线", 12, MUTED, anchor="m")
    # c 基准
    X = 0.6 + 2 * 3.085 + 0.3
    prof = [(0, .55), (.45, .5), (.85, .1), (1.4, .1), (1.8, .5), (2.27, .55)]
    p.poly([(X + a, 2.52 + b) for a, b in prof], None, MUTED, lw=2, closed=False, name="一期地形", dash=True)
    p.poly([(X + a, 3.12 + b) for a, b in prof], None, ORANGE, lw=2.5, closed=False, name="二期地形")
    p.line(X + 1.12, 2.67, X + 1.12, 3.17, INK, 1.5, both=True, name="偏移量")
    p.text(X + 1.25, 2.73, 0.4, 0.36, "δ", 18, INK, bold=True, anchor="m")
    # d 大坐标
    X = 0.6 + 3 * 3.085
    p.text(X, 2.25, 2.875, 0.6, [[("4061138", {"color": ORANGE}), (".500", {"color": TEAL})]], 26, bold=True, align="c", anchor="m", name="坐标示例")
    p.text(X, 2.83, 2.875, 0.3, "北坐标（m）：整数部分已占7位", 12, MUTED, align="c", anchor="m")
    p.line(X + 0.45, 4.0, X + 2.45, 3.5, GREY, 1.5, name="边")
    for a, b, c in ((0.45, 4.0, INK), (2.45, 3.5, INK), (1.5, 3.7, ORANGE)):
        p.dot(X + a, b, 0.08, c)
    p.text(X + 1.15, 3.9, 1.7, 0.3, "在左侧还是右侧？", 12, MUTED, align="l", anchor="m")

    # 4 工点 ------------------------------------------------------------
    p = page("试验工点：加州高铁美利坚大道立交", "试验数据没有用人工构造的地形，而是选了一处真实高铁工点。它位于加州弗雷斯诺县，2020年11月通车，2019年和2021年两次机载激光雷达扫描正好在施工前后。左边是施工前，右边是竣工后，蓝色是新填的引道路堤，红色是取土坑和边沟。为便于观察，竖向夸大了2.5倍。", SRC + "；三维图竖向夸大2.5倍")
    ims = []
    for i, (f, t, alt) in enumerate([("site_2019.png", "2019年　施工前", "施工前三维地形"), ("site_2021.png", "2021年　竣工后", "竣工后三维地形，蓝色为填方，红色为挖方")]):
        x = 0.6 + i * 6.165
        ims.append(p.picture(ASSET / f, x, 1.95, 5.965, 3.355, alt))
        p.text(x, 1.5, 3.0, 0.4, t, 18, INK, bold=True, anchor="m")
    for k, (c, t) in enumerate(((BLUE, "填方"), (RED, "挖方"))):
        p.shape(MSO_SHAPE.OVAL, 11.0 + k * 0.95, 1.62, 0.16, 0.16, c, name=f"图例{t}")
        p.text(11.22 + k * 0.95, 1.5, 0.6, 0.4, t, 14, MUTED, anchor="m")
    p.play((ims[1], "wipe"))
    for i, (v, u, t) in enumerate([("1060 × 620", " m", "截取范围"), ("65.7", " 万", "1 m像元，无空洞"), ("10.60", " m", "最大填高"), ("8.06", " m", "最大挖深")]):
        x = 0.6 + i * 3.085
        p.text(x, 5.55, 2.9, 0.6, [[(v, {"size": 30, "bold": True, "color": TEAL}), (u, {"size": 16, "color": TEAL, "bold": True})]], anchor="m", name="工点参数")
        p.text(x, 6.17, 2.9, 0.35, t, 14, MUTED)

    # 5 工况 ------------------------------------------------------------
    p = page("两个工况的收方边界都是凹形", "沿实际施工变形边界划了两个工况。工况1A是西侧引道，难点在于路堤变宽、两侧边沟只有3到6米宽。工况1B是全线，难点在于中间有46米宽的跨线缺口，北侧还紧挨着取土坑。1B挖填接近平衡，更能考验跨零计算。", SRC)
    p.picture(ASSET / "plan_map.png", 0.6, 1.6, 8.0, 4.4, "两期高差平面图与两个工况的收方边界")
    p.text(0.6, 6.15, 8.0, 0.4, [[("橙线", {"color": ORANGE, "bold": True}), ("　工况1A　　", {}), ("黑线", {"bold": True}), ("　工况1B　　", {}), ("红色", {"color": RED, "bold": True}), ("　挖方　　", {}), ("蓝色", {"color": BLUE, "bold": True}), ("　填方", {})]], 14, MUTED, name="图例")
    for y, c, t, rows in ((1.6, ORANGE, "工况1A　西引道", [("面积", "25 192 m²"), ("测点", "600内部＋509边界"), ("难点", "变宽路堤，边沟宽3～6 m")]),
                          (4.25, INK, "工况1B　全线与取土坑", [("面积", "85 075 m²"), ("测点", "1200内部＋1163边界"), ("难点", "46 m跨线缺口，挖填相邻")])):
        p.card(8.95, y, 3.783, 2.3)
        p.text(9.25, y + 0.22, 3.3, 0.4, t, 18, c, bold=True, anchor="m")
        for k, (a, b) in enumerate(rows):
            p.text(9.25, y + 0.8 + k * 0.45, 0.7, 0.35, a, 14, MUTED, anchor="m")
            p.text(9.9, y + 0.8 + k * 0.45, 2.75, 0.35, b, 14, INK, anchor="m")

    # 6 基准 ------------------------------------------------------------
    med = bm["metadata"]["datum_coregistration"]["median_bias_mm"]
    p = page("两期高程基准差了81 mm，要先改正", "算量前先查基准。在施工区外取了29.6万个没动过的像元，把两期高程相减。如果基准一致，分布应该以零为中心，实际中位数在−80.86毫米。我们用中位数作为改正量，它不受少量异常点影响。这里只把它当作基准差处理，没有区分地面沉降和测量系统差。", SRC + "；施工区外稳定像元")
    p.text(0.6, 1.75, 4.2, 1.1, [[("−80.86", {"size": 54, "bold": True, "color": ORANGE}), (" mm", {"size": 22, "bold": True, "color": ORANGE})]], anchor="m", name="关键数字")
    p.text(0.6, 2.9, 4.0, 0.4, "稳定区高差的中位数", 18, INK, bold=True)
    p.text(0.6, 3.75, 4.0, 2.4, ["施工区外取295 857个未扰动像元", "基准一致时，中位数应接近零", "竣工高程加回80.86 mm后，再计算两期高差"], 16, INK, line=1.2, after=12)
    lo, hi, step = -260, 100, 10
    cnt, _ = np.histogram(dz, bins=np.arange(lo, hi + step, step))
    share = cnt / len(dz) * 100
    mids = np.arange(lo, hi, step)
    cats = [str(int(m)).replace("-", "−") if m % 50 == 0 else " " for m in mids]
    colr = [ORANGE if m <= med < m + step else RGBColor(0x9F, 0xCB, 0xC7) for m in mids]
    gf = p.chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 5.1, 1.55, 7.63, 4.85, cats, [("像元占比（%）", [round(float(v), 2) for v in share])],
                 colors=[colr], labels=False, gap=8, name="稳定区高差分布直方图", title="稳定区2021年与2019年高程之差（mm）的分布", vmax=math.ceil(max(share)) + 1)
    p.play((gf, "up"))

    # 7 软件 ------------------------------------------------------------
    p = page("软件四步完成一次两期收方", "软件由C++计算内核、桌面端和命令行端组成，共用一个内核。右边是工况1B的实际运行界面。操作分四步：载入两期测点和边界，构网并剖分零线，用方格网或断面在同一张图上复核，最后导出图纸和明细。工况1B全流程14.7毫秒，其中零线积分只占0.2毫秒。", "界面：tin-earthwork桌面端计算工况1B；用时在Apple M4上测得")
    for i, (h, t) in enumerate([("载入", "两期测点和收方边界，检查重号、越界和自交"), ("剖分", "约束构网，沿零线切开跨零三角形"), ("复核", "叠加方格网、断面和三维视图互相核对"), ("导出", "DXF图、点表和逐三角形明细")]):
        y = 1.6 + i * 1.22
        p.badge(0.6, y + 0.05, 0.5, str(i + 1))
        p.text(1.3, y, 2.9, 0.4, h, 20, INK, bold=True, anchor="m")
        p.text(1.3, y + 0.43, 2.95, 0.7, t, 14, MUTED, line=1.1)
    pic = p.picture(CAHSR / "ui_cahsr_2d.png", 4.6, 1.6, 8.133, 4.575, "桌面端计算工况1B的界面截图", rounded=True)
    pic.line.width = Pt(0.75)
    set_color(pic.line.color, GREY)
    p.text(4.6, 6.3, 8.133, 0.4, [[("2363", {"bold": True, "color": TEAL}), (" 个测点　　", {}), ("3563", {"bold": True, "color": TEAL}), (" 个三角形　　", {}), ("510", {"bold": True, "color": TEAL}), (" 个跨零　　全流程 ", {}), ("14.7 ms", {"bold": True, "color": TEAL})]], 16, INK, anchor="m", name="运行指标")
    p.play((pic, "fade"))

    # 8 剖分 ------------------------------------------------------------
    p = page("沿零线切开三角形，挖填不再抵消", "用一个例子说明。三角形平面面积100平方米，三个顶点一个挖2米、两个各填1米。平均高差正好是零，按平均高差算，挖填都是零。沿零线切开后，挖方29.6方，填方29.6方。净方没变，但挖方和填方都算出来了。公式是解析的，不需要加密网格。", "示例：三角形平面面积A = 100 m²，顶点高差 +2 m、−1 m、−1 m（挖为正）")

    def tri(x0, split):
        T, L, R = (x0 + 2.1, 1.95), (x0, 4.75), (x0 + 4.2, 4.75)
        if split:
            f = 2 / 3
            m1 = (T[0] + (L[0] - T[0]) * f, T[1] + (L[1] - T[1]) * f)
            m2 = (T[0] + (R[0] - T[0]) * f, T[1] + (R[1] - T[1]) * f)
            sh = [p.poly([T, m1, m2], RED, None, name="挖方部分"), p.poly([m1, L, R, m2], BLUE, None, name="填方部分"),
                  p.line(*m1, *m2, WHITE, 3, name="零线")]
            p.text(T[0] - 0.7, 3.05, 1.4, 0.4, "挖", 20, WHITE, bold=True, align="c", anchor="m")
            p.text(T[0] - 0.7, 4.1, 1.4, 0.4, "填", 20, WHITE, bold=True, align="c", anchor="m")
            p.text(m2[0] + 0.12, m2[1] - 0.2, 0.7, 0.4, "零线", 14, MUTED, anchor="m")
        else:
            sh = [p.poly([T, L, R], GREY, None, name="整体计算")]
            p.text(T[0] - 0.9, 3.65, 1.8, 0.4, "平均高差 0", 16, INK, bold=True, align="c", anchor="m")
        p.text(T[0] + 0.15, T[1] - 0.2, 0.9, 0.35, "+2 m", 14, INK, bold=True, anchor="m")
        p.text(L[0] - 0.1, 4.83, 0.9, 0.35, "−1 m", 14, INK, bold=True, anchor="m")
        p.text(R[0] - 0.8, 4.83, 0.9, 0.35, "−1 m", 14, INK, bold=True, align="r", anchor="m")
        return sh

    tri(1.35, False)
    s2 = tri(7.78, True)
    p.text(0.6, 1.45, 3.0, 0.4, "按平均高差计算", 18, MUTED, bold=True, anchor="m")
    p.text(7.03, 1.45, 3.0, 0.4, "沿零线剖分", 18, TEAL, bold=True, anchor="m")
    p.text(1.35, 5.3, 4.2, 0.55, [[("挖 0　　填 0", {"bold": True})]], 24, MUTED, align="c", anchor="m", name="结果")
    r2 = p.text(7.33, 5.3, 5.1, 0.55, [[("挖 29.6", {"color": RED}), ("　　", {}), ("填 29.6", {"color": BLUE}), ("  m³", {"size": 16, "color": MUTED})]], 24, bold=True, align="c", anchor="m", name="结果")
    p.text(0.6, 6.15, 12.13, 0.5, "一挖两填时　V挖 = A·p³ / [ 3(p+q)(p+r) ]，　V填 = V挖 − A(p−q−r)/3　　p、q、r为顶点高差的绝对值", 15, INK, align="c", anchor="m", name="公式")
    p.play((s2[0], "fade"), (s2[1], "fade"), (r2, "fade"))

    # 9 整体精度 --------------------------------------------------------
    sA, sB = bm["static_shared"]["A"], bm["static_shared"]["B"]
    M = [("约束TIN", "split", TEAL)] + [(f"{g} m方格网", f"indep_grid_{g}m", GRID[g]) for g in (2, 5, 10, 20)]
    r2f = lambda v: round(abs(float(v)), 2)
    p = page("同一批测点下，TIN误差低于方格网", "这是整体精度。所有方法用完全相同的测点，方格网直接由测点插值，不借用三角网面。左图是工况1B，TIN的挖方误差2.03%，填方1.45%，都是最低的。右图是工况1A的挖方，几乎全部来自窄边沟，差别最大：TIN是10.3%，20米方格网到了66.9%。同时要说明，如果边界没有实测高程，2到5米方格网的总量精度与TIN相当。", "参照值：两期DEM在边界内按0.10 m步长求积；工况1B净方误差以挖填总量为分母")
    g1 = p.chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0.6, 1.5, 7.5, 4.35, ["挖方", "填方", "净方"], [(n, [r2f(v) for v in sB[k]["error_pct"]]) for n, k, _ in M],
                 colors=[c for *_, c in M], title="工况1B全线　相对误差（%）", name="工况1B误差柱状图", gap=45, vmax=14.5)
    g2 = p.chart(XL_CHART_TYPE.BAR_CLUSTERED, 8.5, 1.5, 4.233, 4.35, [n for n, *_ in M], [("挖方误差", [r2f(sA[k]["error_pct"][0]) for _, k, _ in M])],
                 colors=[[c for *_, c in M]], title="工况1A边沟挖方　相对误差（%）", name="工况1A挖方误差条形图", gap=45, vmax=78)
    g2.chart.category_axis.reverse_order = True
    p.card(0.6, 6.05, 12.133, 0.7)
    p.text(0.9, 6.05, 11.6, 0.7, [[("适用条件　", {"bold": True, "color": ORANGE}), ("若边界没有实测高程，2～5 m方格网的总量精度与TIN相当，TIN的优势主要在局部", {})]], 15, INK, anchor="m")
    p.play((g1, "up"))
    p.play((g2, "wipe"))

    # 10 分区 -----------------------------------------------------------
    zones = rw["geomorphic_zones"]["case_1B_zones"]
    p = page("差距集中在零线与边界带", "再看误差出在哪里。把工况1B分成三个区。平缓主体区占了一半方量，TIN和2米方格网差别很小，1.8%对2.2%。真正拉开差距的是零线与边界带：方量只占7%，面积占到四成，TIN误差7.5%，2到10米方格网在17%到19%之间，加密格距也降不下来。所以平缓地段用方格网没问题，过渡地段要用约束TIN。", "工况1B；分区误差 = 挖、填方绝对误差之和 ÷ 该区挖填总量")
    ser = [("约束TIN", [round(z["tin"]["err_pct"], 1) for z in zones])] + [(f"{g} m方格网", [round(z["grids"][f"grid_{g}m"]["err_pct"], 1) for z in zones]) for g in (2, 5, 10, 20)]
    gf = p.chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0.6, 1.5, 8.6, 5.2, ["平缓主体区", "陡坡台阶区", "零线与边界带"], ser, colors=[TEAL] + [GRID[g] for g in (2, 5, 10, 20)],
                 name="分区误差柱状图", title="分区相对误差（%）", gap=45, vmax=80)
    p.card(9.5, 1.6, 3.233, 4.95)
    p.text(9.8, 1.85, 2.7, 0.4, "零线与边界带", 18, INK, bold=True, anchor="m")
    for k, (v, t) in enumerate([("39.9%", "占收方面积"), ("7.1%", "占挖填总量")]):
        p.text(9.8, 2.5 + k * 1.15, 2.7, 0.6, v, 32, ORANGE, bold=True, anchor="m", name="占比")
        p.text(9.8, 3.1 + k * 1.15, 2.7, 0.35, t, 14, MUTED)
    p.text(9.8, 4.95, 2.7, 1.4, "格距由10 m加密到2 m，误差仍在17%以上，根源不在格距", 15, INK, line=1.25)
    p.play((gf, "up"))

    # 11 布点 -----------------------------------------------------------
    p = page("先均匀、再沿坡折线，可少布约三成测点", "测点怎么布也有讲究。实线是沿坡折线布点，55%的点均匀控制，45%沿坡肩、坡脚和沟底。800个点时，TIN误差从2.48%降到1.78%；换算下来，达到同样精度可以少布27%到31%的内部测点。但是只有200个点时，坡折线把面上的控制点占掉了，误差反而更大。所以顺序是先均匀控面，再沿坡折线加密。每组试验做了5次取平均。", "工况1B；5组随机测点均值；边界点均为1163个；坡折线由竣工地形坡度变化识别；纵轴为对数坐标")
    ns = [str(r["n"]) for r in fair["uniform"]]
    pick = lambda s, k: [round(r["mean"][k], 2) for r in fair[s]]
    gf = p.chart(XL_CHART_TYPE.LINE_MARKERS, 0.6, 1.5, 7.9, 5.2, ns, [("5 m方格网，均匀", pick("uniform", "grid_5m")), ("5 m方格网，坡折线", pick("breakline", "grid_5m")), ("TIN，均匀", pick("uniform", "tin")), ("TIN，坡折线", pick("breakline", "tin"))],
                 colors=[(GRID[10], True), (GRID[10], False), (TEAL, True), (TEAL, False)], log=True, vmin=0.1, vmax=100, val_axis=True, fmt="0.0#", label_only=[3], name="布点方式收敛折线图", title="挖填平均误差（%）随内部测点数的变化")
    dl = gf.chart.plots[0].series[3].data_labels
    dl.position = XL_LABEL_POSITION.BELOW
    for idx in (1, 0):  # 前两档曲线靠得近，不标数
        el = etree.fromstring(f'<c:dLbl xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"><c:idx val="{idx}"/><c:delete val="1"/></c:dLbl>')
        dl._element.insert(0, el)
    for k, (c, h, a, b, t) in enumerate([(TEAL, "800个内部测点", "2.48%", "1.78%", "坡折线布点有效"), (ORANGE, "200个内部测点", "6.56%", "8.15%", "面上控制不足，误差反而增大")]):
        y = 1.6 + k * 2.55
        p.card(8.9, y, 3.833, 2.35)
        p.text(9.2, y + 0.2, 3.3, 0.35, h, 16, INK, bold=True, anchor="m")
        p.text(9.2, y + 0.75, 3.4, 0.65, [[(a, {"color": MUTED, "size": 22}), ("  →  ", {"color": MUTED, "size": 20}), (b, {"color": c, "size": 32, "bold": True})]], anchor="m", name="误差变化")
        p.text(9.2, y + 1.65, 3.3, 0.4, t, 14, MUTED, anchor="m")
    p.play((gf, "wipe"))

    # 12 误差传递 -------------------------------------------------------
    reg = {(r["kind"], r["mm"], r.get("length", 0)): r for r in bm["rtk_case_1B"]["regimes"]}
    base = reg[("iid", 4, 0)]["mean"][2]
    p = page("观测噪声会抵消，基准偏移不会", "这一页解释为什么先配准。单点误差同样是10毫米：各点独立时，两千多个点互相抵消，净方标准差只有24方；误差在100米范围内相关时，升到451方；如果是整体偏10毫米，就是851方，一点都抵消不掉。本工点实测偏了81毫米，对应6880方。所以多测点解决不了基准问题，只能靠联测稳定点。", "工况1B；随机误差各模拟300次，取净方标准差；基准偏移为确定性偏差")
    rows = [("10 mm 独立噪声", reg[("iid", 10, 0)]["sd"][2], TEAL)] + [(f"10 mm 相关噪声（{L} m）", reg[("correlated", 10, L)]["sd"][2], TEAL) for L in (20, 50, 100)]
    rows += [("10 mm 整体偏移", reg[("datum", 10, 0)]["mean"][2] - base, ORANGE), ("80.86 mm 本工点偏移", reg[("datum_real_uncorrected", 80.86, 0)]["mean"][2] - base, ORANGE)]
    gf = p.chart(XL_CHART_TYPE.BAR_CLUSTERED, 0.6, 1.5, 8.5, 5.2, [r[0] for r in rows], [("净方影响", [round(r[1]) for r in rows])], colors=[[r[2] for r in rows]], fmt="0", gap=45, vmax=7800,
                 name="误差对净方影响条形图", title="对净方的影响（m³）")
    gf.chart.category_axis.reverse_order = True
    p.card(9.5, 1.6, 3.233, 4.95)
    p.text(9.8, 1.95, 2.7, 0.9, [[("287", {"size": 48, "bold": True, "color": ORANGE}), (" 倍", {"size": 20, "bold": True, "color": ORANGE})]], anchor="m", name="关键数字")
    p.text(9.8, 2.95, 2.7, 1.1, "本工点基准偏移的影响，相当于10 mm独立噪声的倍数", 15, INK, line=1.25)
    p.text(9.8, 4.55, 2.7, 1.7, ["占净方的33.2%", "占挖填总量的2.5%", "增加测点无法消除"], 15, MUTED, after=8)
    p.play((gf, "wipe"))

    # 13 性能 -----------------------------------------------------------
    tri_r = rw["cahsr_scaling"]["triangulation"]
    p = page("60万点构网用时0.13秒", "性能方面，60万个点构网用时0.13秒，内存70兆，机载点云的内业处理够用。对照对象是Python里常用的Qhull，它是面向任意维数的通用程序，还包含Python调用开销，所以这个加速比只说明常用脚本方案与本内核的差别，不能推广到其他专用程序。可靠性方面，在工点坐标附近构造了1.2万组近共线点，没有出现误判。", "Apple M4，预热后3次计时取中位数；Qhull经SciPy调用；纵轴为对数坐标，横轴各档不等距")
    show = [r for r in tri_r]
    lab = lambda n: f"{n // 10000}万" if n >= 10000 else f"{n / 1000:g}千"
    gf = p.chart(XL_CHART_TYPE.LINE_MARKERS, 0.6, 1.5, 7.4, 5.2, [lab(r["n"]) for r in show], [("SciPy/Qhull", [round(r["qhull_median_ms"], 2) for r in show]), ("本文内核", [round(r["cpp_median_ms"], 2) for r in show])],
                 colors=[(GRID[10], False), (TEAL, False)], log=True, vmin=0.1, vmax=10000, val_axis=True, labels=False, name="构网用时折线图", title="构网用时（ms）随测点数的变化")
    for k, (v, u, t) in enumerate([("44.6", " 倍", "60万点时Qhull与本文用时之比；x86服务器复测为59.0倍"), ("70", " MB", "60万点时的峰值内存，Qhull为1136 MB"), ("0", " 误判", "12 000组近共线点；未平移坐标的写法最高误判84.3%")]):
        y = 1.6 + k * 1.7
        p.card(8.4, y, 4.333, 1.5)
        p.text(8.65, y, 1.9, 1.5, [[(v, {"size": 32, "bold": True, "color": TEAL}), (u, {"size": 14, "bold": True, "color": TEAL})]], anchor="m", name="指标")
        p.text(10.6, y, 1.95, 1.5, t, 14, INK, anchor="m", line=1.1)
    p.play((gf, "wipe"))

    # 14 抽稀 -----------------------------------------------------------
    tr = bm["thinning_cahsr_200k"]["trials"]
    mean = lambda m, k, t: float(np.mean([r[m][k] for r in tr if abs(r["tolerance"] - t) < 1e-6]))
    tols = (0.08, 0.15, 0.30)
    p = page("容差抽稀能保住坡肩和台阶", "点云太密时要抽稀。对比两种办法，保留的点数完全相同。按固定格距抽稀，会把坡肩和台阶上的点删掉，最大残差4到5米。按容差抽稀，残差基本控制在设定值附近。两种方法的总方量差别都不大，区别在局部形态。补充一点：容差0.08米时，复核残差平均0.087米，略超设定值，原因是规则像元四点共圆，重新构网时对角线取法不同。", "2021年DEM抽取20万点，3组均值；两种方法保留点数相同")
    gf = p.chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 5.4, 1.5, 7.33, 5.2, [f"容差{t:.2f} m（保留{mean('adaptive', 'retention_pct', t):.1f}%）" for t in tols],
                 [("容差抽稀", [round(mean("adaptive", "max_residual_m", t), 2) for t in tols]), ("等点数格网抽稀", [round(mean("grid", "max_residual_m", t), 2) for t in tols])],
                 colors=[TEAL, GRID[10]], fmt="0.00", name="抽稀最大残差柱状图", title="最大高程残差（m）", gap=70, vmax=6)
    # 示意剖面
    p.card(0.6, 1.6, 4.5, 3.0)
    prof = [(0.0, 0.95), (0.9, 0.9), (1.55, 0.1), (2.6, 0.08), (3.25, 0.9), (3.9, 0.95)]
    P0 = lambda q: [(0.9 + a, 2.05 + b) for a, b in q]
    p.poly(P0(prof), None, TEAL, lw=2.5, closed=False, name="容差抽稀剖面")
    for a, b in P0(prof):
        p.dot(a, b, 0.06, TEAL)
    gp = [(0.0, 0.95), (1.3, 0.41), (2.6, 0.08), (3.9, 0.95)]
    p.poly([(a, b + 1.3) for a, b in P0(prof)], None, GREY, lw=1.5, closed=False, name="原始剖面", dash=True)
    p.poly([(a, b + 1.3) for a, b in P0(gp)], None, GRID[10], lw=2.5, closed=False, name="格网抽稀剖面")
    for a, b in P0(gp):
        p.dot(a, b + 1.3, 0.06, GRID[10])
    p.text(0.9, 1.75, 2.0, 0.3, "容差抽稀", 13, TEAL, bold=True, anchor="m")
    p.text(0.9, 3.1, 1.2, 0.3, "格网抽稀", 13, MUTED, bold=True, anchor="m")
    p.text(0.6, 4.85, 4.5, 1.8, ["坡肩、台阶处的点由残差决定去留", "固定格距会跳过坡肩，陡坡被削平", "两者的总方量偏差都在1.1%以内"], 15, INK, after=9, line=1.15)
    p.play((gf, "up"))

    # 15 规程 -----------------------------------------------------------
    p = page("现场按三步执行", "把试验结论落到现场，就是三步。第一步配准，每期都联测施工区外的稳定点，算量前先核对。第二步布点，先均匀控面，再沿坡肩、坡脚、沟底和桥台缺口加密，边界点要实测高程。第三步算量，用凹边界约束和零线剖分；平缓地段可以用2到5米方格网复核，零线附近、窄沟和斜边界不要用10米以上格距。")
    for i, (h, l1, l2, why) in enumerate([
        ("配准", "每期联测施工区外的稳定点", "算量前检核并改正两期高程偏移", "偏移81 mm，净方多计6880 m³"),
        ("布点", "先均匀控面，再沿坡肩、坡脚、沟底加密", "收方边界和桥台缺口实测高程", "达到同等精度少布约三成内部测点"),
        ("算量", "凹边界约束，沿零线剖分", "平缓地段可用2～5 m方格网复核", "过渡带TIN 7.5%，方格网超17%"),
    ]):
        y = 1.6 + i * 1.72
        bg = p.card(0.6, y, 12.133, 1.5)
        p.badge(0.95, y + 0.4, 0.7, str(i + 1), size=24)
        t0 = p.text(1.95, y, 1.3, 1.5, h, 26, INK, bold=True, anchor="m")
        p.text(3.45, y, 5.2, 1.5, [l1, l2], 17, INK, anchor="m", after=6)
        p.text(9.1, y, 3.35, 1.5, [[("依据", {"size": 12, "color": MUTED})], [(why, {"color": TEAL, "bold": True})]], 15, anchor="m", after=3, name="依据")

    # 16 局限 -----------------------------------------------------------
    p = page("哪些结论可以直接用，哪些还要验证", "最后说明适用范围。做法可以直接用，具体数值不要照搬。我们只做了一处工点，测点是从DEM里抽取的，没有包含外业立尺误差。81毫米的偏移也没有分清多少是沉降、多少是测量系统差。下一步计划用国内在建工点的RTK实测数据再检验一次。")
    for x, c, h, items in ((0.6, TEAL, "可以直接采用", ["先配准、再布点、后剖分的作业顺序", "平缓地段用2～5 m方格网复核", "零线、窄沟和斜边界处用约束TIN", "点云按容差抽稀，不按固定格距"]),
                           (6.8, ORANGE, "还需进一步验证", ["误差数值来自一处工点，不宜照搬", "测点抽自DEM，未含外业立尺误差", "81 mm偏移未区分沉降与系统差", "下一步用国内在建工点RTK数据检验"])):
        p.card(x, 1.6, 5.933, 4.95)
        p.text(x + 0.4, 1.9, 5.1, 0.5, h, 22, c, bold=True, anchor="m")
        for k, t in enumerate(items):
            p.dot(x + 0.5, 3.02 + k * 0.82, 0.06, c)
            p.text(x + 0.8, 2.72 + k * 0.82, 4.9, 0.6, t, 17, INK, anchor="m")

    # 17 封底 -----------------------------------------------------------
    p = page(None, "回到开头这句话：先配准，再布点，后剖分。汇报完毕，请各位专家批评指正。", dark=True)
    p.picture(ASSET / "hero.png", 0, 0, 13.333, 7.5, "加州高铁美利坚大道立交三维地形")
    p.text(0.7, 5.0, 12.0, 0.8, "先配准，再布点，后剖分", 38, WHITE, bold=True, anchor="m", name="标题")
    p.text(0.7, 5.95, 12.0, 0.45, "汇报完毕，请批评指正", 20, MIST, name="致谢")
    p.text(0.7, 6.55, 8.0, 0.4, "蒋志伟　李邵岩", 16, WHITE, bold=True, name="作者")
    p.text(9.0, 6.55, 3.73, 0.4, "安徽铁建工程有限公司", 16, WHITE, align="r", name="单位")

    for pg in pages:
        pg.finish()
    prs.core_properties.title = "高铁两期土方约束TIN软件应用与精度分析"
    prs.core_properties.author = "蒋志伟；李邵岩"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    prs.save(OUT)
    print(f"已生成 {OUT}（{len(pages)}页，{OUT.stat().st_size / 1e6:.1f} MB）")


if __name__ == "__main__":
    build()
