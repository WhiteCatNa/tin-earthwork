#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成汇报演示《高铁两期土方约束TIN软件应用与精度分析》（16:9）。

- 图表、表格、断面图均为 PowerPoint 原生对象，可直接改数、改线；数字读自 docs/paper_cahsr/ 的归档试验结果。
- 沙盘图由 tools/render_cahsr_model.py 渲染，平面图由 tools/plot_cahsr_deck_maps.py 绘制，
  界面截图由 cpp/tools/ui_snapshot.cpp 生成。
- 颜色只用来区分数据：红=挖方，蓝=填方，绿=约束TIN，灰=方格网，橙=高程基准。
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

FONT, LATIN = "Microsoft YaHei", "Arial"
THEME = {
    "dk1": "1B1B1B", "lt1": "FFFFFF", "dk2": "3A3F42", "lt2": "F0F0EE",
    "accent1": "00796B", "accent2": "D9730D", "accent3": "B0432B", "accent4": "2F6796",
    "accent5": "5F6468", "accent6": "C6CACC", "hlink": "00796B", "folHlink": "5F6468",
}
INK, WHITE, DARK, PALE = TC.TEXT_1, TC.BACKGROUND_1, TC.TEXT_2, TC.BACKGROUND_2
TEAL, ORANGE, RED, BLUE, MUTED, GREY = TC.ACCENT_1, TC.ACCENT_2, TC.ACCENT_3, TC.ACCENT_4, TC.ACCENT_5, TC.ACCENT_6
GRID = {2: RGBColor(0xCF, 0xD2, 0xD4), 5: RGBColor(0xA9, 0xAE, 0xB1), 10: RGBColor(0x7C, 0x82, 0x86), 20: RGBColor(0x4A, 0x4F, 0x53)}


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
            f.find(f"{A}{k}").set("typeface", {"latin": LATIN, "ea": FONT, "cs": ""}[k])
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
    rpr.set("sz", "2800")
    rpr.set("b", "1")
    for holder in [master] + list(master.slide_layouts):
        for sh in list(holder.placeholders):
            kind = sh.placeholder_format.type
            name = str(kind)
            if "TITLE" in name:
                sh.left, sh.top, sh.width, sh.height = Inches(0.6), Inches(0.4), Inches(12.13), Inches(0.7)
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
    """一页幻灯片。full=True 时先铺满整页图片，标题压在图片空白处。"""

    def __init__(self, prs: Any, title: Optional[str], notes: str, source: str = "", full: Optional[Tuple[Path, str]] = None) -> None:
        self.s = prs.slides.add_slide(prs.slide_layouts[0 if title else 1])
        if full:
            pic = self.picture(full[0], 0, 0, 13.333, 7.5, full[1])
            tree = self.s.shapes._spTree
            tree.remove(pic._element)
            tree.insert(2, pic._element)
        if title:
            self.s.shapes.title.text_frame.text = title
        self.numbered, self.full = bool(title), bool(full)
        self.steps: List[List[Tuple[Any, str]]] = []
        if source:
            self.text(0.6, 6.98, 10.8, 0.28, source, 11, INK if full else MUTED, name="说明")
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

    def poly(self, pts, fill=None, line=None, *, lw=1.5, closed=True, name="图形", alpha=None, dash=False):
        fb = self.s.shapes.build_freeform(Inches(pts[0][0]), Inches(pts[0][1]), scale=1.0)
        fb.add_line_segments([(Inches(a), Inches(b)) for a, b in pts[1:]], close=closed)
        return self._style(fb.convert_to_shape(), fill, line, lw, name, None, alpha, dash)

    def line(self, x1, y1, x2, y2, color=INK, lw=1.5, *, dash=False, arrow=False, both=False, name="线"):
        c = self.s.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
        c.name = name
        st = c._element.find(qn("p:style"))
        if st is not None:
            c._element.remove(st)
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

    # ---- 动画：只做淡入和擦除，进入本页后按讲解顺序自动出现，不占用点击
    def since(self, n: int) -> List[Any]:
        return list(self.s.shapes)[n:]

    def play(self, *step: Tuple[Any, str]) -> None:
        self.steps.append(list(step))

    def play_all(self, shapes: List[Any], eff: str = "fade") -> None:
        self.steps.append([(q, eff) for q in shapes])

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
            f.size, f.bold = Pt(16), True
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
        bp = ca._element.find(qn("c:txPr")).find(qn("a:bodyPr"))
        bp.set("rot", "0")
        bp.set("vert", "horz")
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

    # ---- 表格：只留横线，不填底色
    def table(self, x, y, widths, rows, *, row_h=0.5, size=16, head=14, align=None, bold_rows=(), colors=None, name="表格"):
        nr, nc = len(rows), len(rows[0])
        gf = self.s.shapes.add_table(nr, nc, Inches(x), Inches(y), Inches(sum(widths)), Inches(sum(row_h) if isinstance(row_h, list) else row_h * nr))
        gf.name = name
        tbl = gf.table
        tp = tbl._tbl.tblPr
        for k in ("firstRow", "bandRow"):
            tp.set(k, "0")
        sid = tp.find(qn("a:tableStyleId"))
        if sid is not None:
            sid.text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"  # 无样式、无网格
        for c, w in enumerate(widths):
            tbl.columns[c].width = Inches(w)
        for r, row in enumerate(rows):
            tbl.rows[r].height = Inches(row_h[r] if isinstance(row_h, list) else row_h)
            for c, val in enumerate(row):
                cell = tbl.cell(r, c)
                hd = r == 0
                col = (colors or {}).get((r, c), MUTED if hd else INK)
                self._fill_text(cell.text_frame, val, head if hd else size, col, (r in bold_rows) or (r, c) in (colors or {}), (align or "l" * nc)[c], "m", 1.1)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                cell.margin_left = 0 if c == 0 else Inches(0.08)
                cell.margin_right = Inches(0.08)
                cell.margin_top = cell.margin_bottom = Inches(0.04)
                pr = cell._tc.get_or_add_tcPr()
                for side in ("lnL", "lnR", "lnT", "lnB"):
                    ln = etree.SubElement(pr, qn(f"a:{side}"))
                    heavy = (side == "lnT" and r == 0) or (side == "lnB" and r == nr - 1)
                    if side in ("lnL", "lnR"):
                        ln.set("w", "0")
                        etree.SubElement(ln, qn("a:noFill"))
                    else:
                        ln.set("w", "15875" if heavy else "6350")
                        sf = etree.SubElement(ln, qn("a:solidFill"))
                        etree.SubElement(sf, qn("a:schemeClr")).set("val", "tx1" if heavy or (hd and side == "lnB") or (r == 1 and side == "lnT") else "accent6")
                etree.SubElement(pr, qn("a:noFill"))
        return gf

    # ---- 引出标注：从图上一点拉直线到文字
    def callout(self, px, py, tx, ty, head, body="", *, w=3.2, color=INK, size=18, below=False):
        n0 = len(self.s.shapes)
        self.dot(px, py, 0.05, color, name="标注点")
        self.line(px, py, px if tx is None else tx, ty, color, 1.25, name="标注线")
        x = px if tx is None else tx
        n = 1 if not body else 1 + (body.count("\n") + 1)
        h = 0.4 + 0.3 * (n - 1)
        self.text(x + 0.1, ty if below else ty - 0.02, w, h, [[(head, {"bold": True, "size": size + 2})]] + ([] if not body else body.split("\n")), 16, INK, name=f"标注 {head}", line=1.05)
        self.play_all(self.since(n0))

    def finish(self) -> None:
        num = next((q for q in self.s.slide_layout.placeholders if "SLIDE_NUMBER" in str(q.placeholder_format.type)), None)
        if num is not None and self.numbered:
            el = copy.deepcopy(num._element)  # 换新编号，否则会与页内图形重号、被动画误带
            el.nvSpPr.cNvPr.set("id", str(max(q.shape_id for q in self.s.shapes) + 1))
            self.s.shapes._spTree.append(el)
            self.s.shapes[-1].text_frame.paragraphs[0].alignment = PP_ALIGN.RIGHT
            if self.full:  # 压在图片上时用深色
                for rp in self.s.shapes[-1]._element.iter(qn("a:rPr")):
                    for old in rp.findall(qn("a:solidFill")):
                        rp.remove(old)
                    f = etree.Element(qn("a:solidFill"))
                    etree.SubElement(f, qn("a:schemeClr")).set("val", "tx1")
                    rp.insert(0, f)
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
                    f'<p:par><p:cTn id="{sid}" fill="hold"><p:stCondLst><p:cond delay="{k * 700}"/></p:stCondLst>'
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


def stable_dz(d: Any) -> np.ndarray:
    """稳定区两期高差（mm），供直方图使用。"""
    # 稳定区：施工范围外接矩形以外的像元（与论文图6b一致）
    X, Y = np.meshgrid(d["xs"].astype(float), d["ys"].astype(float))
    out = ~((X >= 253780) & (X <= 254610) & (Y >= 4060970) & (Y <= 4061390))
    return ((d["z2021"].astype(float) - d["z2019"].astype(float))[out]) * 1000


YELLOW = RGBColor(0xE8, 0xB6, 0x3A)


def site_labels(p: Page, m: Dict[str, Tuple[float, float]]) -> None:
    """竣工沙盘上的地物标注；m 为各地物在页面上的位置（英寸）。"""
    for key, top, head, body, w in (("西引道", 6.0, "西引道", "两侧有边沟", 2.4), ("跨线缺口", 2.05, "跨线缺口", "宽46 m，桥跨位置", 2.6),
                                    ("取土坑", 2.05, "取土坑", "最大挖深8.06 m", 2.6), ("东引道", 6.0, "东引道", "最大填高10.60 m", 2.6)):
        x, y = m[key]
        p.callout(x, y, None, top, head, body, w=w)


def errors(p: Page, m: Dict[str, Tuple[float, float]]) -> None:
    """缺口近景上的四处易错位置。"""
    x, y = m["跨线缺口"]
    p.callout(x, y, None, 1.32, "缺口", "三角网直接跨过去，\n把没动的地也算进来", w=3.3)
    x, y = m["坡脚零线"]
    p.callout(x, y, None, 1.32, "坡脚", "格子里有挖有填，\n取平均就抵消了", w=3.0)
    x, y = m["农田"]
    p.callout(x, y, None, 5.55, "没动过的地", "两期高程起算面不一致，\n整片都会多算或少算", w=3.4)
    q = p.text(9.75, 1.3, 3.4, 1.1, [[("坐标太大", {"bold": True, "size": 20})], "整数部分就有六七位，", "快要共线的点容易判错方向"], 16, INK, line=1.05, name="标注 坐标太大")
    p.play((q, "fade"))


def section(p: Page, npz: Any) -> None:
    """A—A′断面，按实测高程绘制，全部为可编辑图形。"""
    xs, ys = npz["xs"] - 253800.0, npz["ys"] - 4060980.0
    j = int(np.argmin(np.abs(xs - 520)))
    s = (ys >= 0) & (ys <= 262)
    Y, a, b = ys[s], npz["z2019"][s, j].astype(float), npz["z2021_aligned"][s, j].astype(float)
    k = 11.4 / 262  # 英寸/米
    X0, base = 1.15, 5.95
    fx = lambda v: X0 + v * k
    fz = lambda z: base - (z - 80) * k * 5
    for z in (80, 85, 90, 95):
        p.line(X0, fz(z), X0 + 11.4, fz(z), GREY, 0.75, name="高程线")
        p.text(0.5, fz(z) - 0.17, 0.52, 0.34, f"{z}", 14, MUTED, align="r", anchor="m", name="高程")
    p.text(0.45, fz(95) - 0.62, 1.6, 0.34, "高程（m）", 14, MUTED, anchor="m")
    d = b - a
    fills = []
    sign = np.where(d >= 0, 1, -1)
    cutp = np.r_[0, np.nonzero(np.diff(sign))[0] + 1, len(Y)]
    for i0, i1 in zip(cutp[:-1], cutp[1:]):
        q = slice(max(i0 - 1, 0), min(i1 + 1, len(Y)))
        if np.abs(d[q]).max() < 0.35:
            continue
        pts = [(fx(u), fz(v)) for u, v in zip(Y[q], b[q])] + [(fx(u), fz(v)) for u, v in zip(Y[q][::-1], a[q][::-1])]
        fills.append(p.poly(pts, BLUE if sign[i0] > 0 else RED, None, name="填方" if sign[i0] > 0 else "挖方"))
    g19 = p.poly([(fx(u), fz(v)) for u, v in zip(Y, a)], None, MUTED, lw=1.75, closed=False, name="2019年地面", dash=True)
    g21 = p.poly([(fx(u), fz(v)) for u, v in zip(Y, b)], None, INK, lw=2.5, closed=False, name="2021年地面")
    n0 = len(p.s.shapes)
    for u, col, off in ((86.5, WHITE, -1.0), (172.5, WHITE, 0.1)):
        i = int(np.argmin(np.abs(Y - u)))
        p.line(fx(Y[i]), fz(a[i]), fx(Y[i]), fz(b[i]), col, 1.75, both=True, name="尺寸线")
        p.text(fx(Y[i]) + off, (fz(a[i]) + fz(b[i])) / 2 - 0.2, 0.95, 0.4, f"{abs(d[i]):.2f} m", 18, col, bold=True, anchor="m", name="尺寸")
    p.text(fx(70) - 1.0, fz(97.6) - 0.35, 2.2, 0.4, "东引道路堤", 20, BLUE, bold=True, align="c", anchor="m")
    p.text(fx(180) - 1.1, fz(90) - 0.52, 2.2, 0.4, "取土坑", 20, RED, bold=True, align="c", anchor="m")
    p.play((g19, "wipe"))
    p.play((g21, "wipe"))
    p.play_all(fills + p.since(n0))
    p.text(X0, base + 0.1, 1.2, 0.36, "A′（南）", 16, INK, bold=True, anchor="m")
    p.text(X0 + 10.2, base + 0.1, 1.2, 0.36, "A（北）", 16, INK, bold=True, align="r", anchor="m")
    p.line(X0 + 7.3, 1.62, X0 + 7.9, 1.62, MUTED, 1.75, dash=True, name="图例2019")
    p.text(X0 + 8.0, 1.44, 1.3, 0.36, "2019年", 16, INK, anchor="m")
    p.line(X0 + 9.5, 1.62, X0 + 10.1, 1.62, INK, 2.5, name="图例2021")
    p.text(X0 + 10.2, 1.44, 1.3, 0.36, "2021年", 16, INK, anchor="m")
    L = 50 * k
    p.line(X0 + 5.7 - L / 2, base + 0.32, X0 + 5.7 + L / 2, base + 0.32, INK, 2.5, name="比例尺")
    p.text(X0 + 5.7 + L / 2 + 0.1, base + 0.14, 1.0, 0.36, "50 m", 14, INK, anchor="m")


PLAN = (-31.5, 808.5, -67.75, 404.75)  # 正射底图范围（工点局部坐标，m）


def build() -> None:
    D = load_all()
    bm, rw, fair = D["bm"], D["rw"], D["fair"]
    npz = np.load(CAHSR / "public_data" / "cahsr_american_ave_2019_2021.npz")
    O = np.asarray(bm["metadata"]["origin_en"], float)
    rings = {c: np.asarray(bm["references"][c]["ring_en"], float) - O for c in "AB"}
    marks = lambda n: {k: (u * 13.333, v * 7.5) for k, (u, v) in json.loads((ASSET / f"{n}.json").read_text(encoding="utf-8")).items()}
    prs = new_deck()
    pages: List[Page] = []

    def page(*a, **k) -> Page:
        pages.append(Page(prs, *a, **k))
        return pages[-1]

    DATA = "数据：USGS 3DEP 1 m裸地地形，2019年、2021年"
    sA, sB = bm["static_shared"]["A"], bm["static_shared"]["B"]
    cut_ref = bm["references"]["B"]["reference_010"][0]
    num = lambda v: f"{v:,.0f}".replace(",", " ") if abs(v) >= 10000 else f"{v:.0f}"

    # 封面 --------------------------------------------------------------
    p = page(None, "各位专家好，我汇报的题目是《高铁两期土方约束TIN软件应用与精度分析》。屏幕上是这次试验用的工点，加州高铁美利坚大道立交，用公开的激光雷达地形做成的沙盘。蓝色是填起来的引道，红色是挖下去的取土坑和边沟。为了看得清楚，高度放大了2.5倍。",
             full=(ASSET / "cover.jpg", "加州高铁美利坚大道立交竣工地形沙盘，蓝色为填方，红色为挖方"))
    p.text(0.7, 0.75, 11.5, 1.6, ["高铁两期土方约束TIN软件", "应用与精度分析"], 42, INK, bold=True, line=1.08, name="标题")
    p.text(0.72, 2.55, 9.0, 0.75, ["蒋志伟　李邵岩　助理工程师", "安徽铁建工程有限公司"], 18, INK, line=1.25, name="作者单位")

    # 问题 --------------------------------------------------------------
    p = page("同一批测点，20 m方格网少算了1.9万方挖方",
             "先看一个结果。这个工点用同样的2363个测点，分别用TIN和不同格距的方格网算挖方。参照值是14.6万方。TIN少算不到3千方，20米方格网少算了将近1.9万方。测量没有问题，点也是同一批，差别全在算法上。下面就讲差在哪里、怎么避免。",
             "工况1B。参照值由两期1 m地形在收方边界内按0.10 m步长求积得到")
    p.text(0.6, 1.75, 3.6, 0.4, "挖方参照值", 18, MUTED, name="说明")
    p.text(0.6, 2.15, 3.8, 0.8, [[(num(cut_ref), {"size": 40, "bold": True}), (" m³", {"size": 20})]], name="参照值")
    p.text(0.6, 3.35, 3.5, 2.2, ["2363个测点完全相同。", "方格网的角点高程，", "也只用这批测点插值。"], 18, INK, line=1.3)
    short = [(n, cut_ref - sB[k]["volume"][0], c) for n, k, c in
             [("软件（约束TIN）", "split", TEAL)] + [(f"{g} m方格网", f"indep_grid_{g}m", GRID[10]) for g in (2, 5, 10, 20)]]
    gf = p.chart(XL_CHART_TYPE.BAR_CLUSTERED, 4.7, 1.45, 8.1, 5.2, [a for a, *_ in short], [("少算的挖方", [round(b) for _, b, _ in short])], colors=[[c for *_, c in short]],
                 fmt="#\\ ##0", gap=55, vmax=21500, size=18, title="比参照值少算的挖方（m³）", name="各算法少算的挖方")
    gf.chart.category_axis.reverse_order = True
    p.play((gf, "wipe"))

    # 工点 --------------------------------------------------------------
    m = marks("site_2019")
    p = page("试验工点：加州高铁美利坚大道立交", "工点在加州弗雷斯诺县。美国地质调查局在2019年和2021年各扫过一次，正好一次在施工前，一次在竣工后。这张图东西1060米、南北620米，是1米一个点的地形，一共65.7万个点。这是2019年的样子，中间有一条南北向的线路，两边是农田和料堆。", DATA + "；高度放大2.5倍",
             full=(ASSET / "site_2019.jpg", "施工前地形沙盘"))
    p.text(0.6, 1.08, 9.0, 0.45, "2019年，施工前。图幅1060 m × 620 m，1 m地形65.7万个点", 20, INK, name="时间")
    p = page("试验工点：加州高铁美利坚大道立交", "这是2021年，同一个角度。东西两侧填起了引道，从上面跨过中间的线路；北边挖了取土坑。填得最高的地方10.6米，挖得最深的地方8.06米。中间46米宽的缺口是桥跨，没有填土。这个工点2020年11月通车。", DATA + "；高度放大2.5倍",
             full=(ASSET / "site_2021.jpg", "竣工后地形沙盘，蓝色为填方，红色为挖方"))
    p.text(0.6, 1.08, 6.0, 0.45, "2021年，竣工后", 20, INK, name="时间")
    site_labels(p, marks("site_2021"))

    # 平面 --------------------------------------------------------------
    p = page("两个收方边界，都带凹口", "收方边界按实际挖填范围来划。工况1A只算西引道，难在两侧边沟只有3到6米宽。工况1B算全线，难在中间46米的缺口，而且北边的取土坑紧挨着引道坡脚，挖和填贴在一起。")
    top, k = 1.3, 840 / 13.333
    y_hi = PLAN[3] - 47
    pic = p.picture(ASSET / "plan.jpg", 0, top, 13.333, 7.5 - top, "两期高差平面图")
    H = 840 / 16 * 9
    pic.crop_top, pic.crop_bottom = 47 / H, 1 - (47 + (7.5 - top) * k) / H
    at = lambda x, y: ((x - PLAN[0]) / k, top + (y_hi - y) / k)
    p.poly([at(*q) for q in rings["B"]], None, INK, lw=2.5, name="工况1B边界")
    p.poly([at(*q) for q in rings["A"]], None, YELLOW, lw=2.5, name="工况1A边界")
    p.line(*at(520, -4), *at(520, 240), INK, 1.5, dash=True, name="断面线")
    for t, yy in (("A", 250), ("A′", -14)):
        a, b = at(520, yy)
        p.text(a - 0.3, b - 0.18, 0.6, 0.36, t, 16, INK, bold=True, align="c", anchor="m", name="断面号")
    a, b = at(20, 232)
    p.text(a, b, 4.6, 1.0, [[("工况1A　西引道", {"bold": True, "size": 20})], "25 192 m²，1109个测点", "路堤变宽，边沟只有3～6 m宽"], 16, INK, line=1.15, name="工况1A")
    p.line(a, b - 0.1, a + 0.9, b - 0.1, YELLOW, 4, name="图例1A")
    a, b = at(560, 306)
    p.text(a, b, 4.2, 1.0, [[("工况1B　全线和取土坑", {"bold": True, "size": 20})], "85 075 m²，2363个测点", "中间有46 m缺口，挖填挨在一起"], 16, INK, line=1.15, name="工况1B")
    p.line(a, b - 0.1, a + 0.9, b - 0.1, INK, 4, name="图例1B")

    # 断面 --------------------------------------------------------------
    section(page("A—A′断面：路堤填高7.4 m，取土坑挖深7.6 m", "这是刚才那条A—A′线切下来的断面，按实测地形画的。先是2019年的地面，再是2021年的地面。左边是引道路堤，右边是取土坑，两者之间只隔着一小段平地。坡脚这种地方，挖和填就在几米之内换过来，格子一大就会混在一起。", DATA + "（已改正基准）；高度放大5倍"), npz)

    # 四处易错 ----------------------------------------------------------
    p = page("算这种工点，有四个地方容易出错", "从缺口这边看过去，容易出错的地方有四处。第一是缺口，三角网不加边界约束，会直接跨过去，把没动的地也算进来。第二是坡脚，一个格子里又有挖又有填，取平均就抵消了。第三是大片没动过的地，如果两期高程起算面不一致，每平方米都会差一点，加起来就很多。第四在屏幕上看不出来：国家坐标有六七位整数，计算机存的位数有限，三个点快要共线的时候，可能判错方向，网就会乱。",
             full=(ASSET / "gap.jpg", "从跨线缺口看两侧引道的沙盘近景"))
    errors(p, marks("gap"))

    # 误差成因 ----------------------------------------------------------
    p = page("这四处为什么会错", "把刚才四个地方画成简图看一下道理。第一，边界凹进去的地方，三角形直接连过去，橙色这块本来不该算，也算进来了。第二，一个格子或者一个三角形里，一边挖一边填，取平均以后正负抵消，两边都少算。第三，两期起算面差一个δ，面积有多大，方量就差面积乘以δ。第四，北坐标整数部分有7位，把有效数字占掉了，中间那个点到底在线的左边还是右边，算出来可能是反的。前三个影响方量，第四个影响构网。")
    heads = [("边界凹口被连上", ["凹口外侧也连成三角形，", "没动的地算进了方量"]), ("挖填互相抵消", ["同一格里有挖有填，", "取平均后两边都少算"]),
             ("起算面不一致", ["两期差一个δ，净方就", "多出或少掉 面积×δ"]), ("坐标位数太长", ["整数部分占了7位，", "快要共线的点会判反"])]
    X4 = [0.6 + i * 3.11 for i in range(4)]
    marks_ = [len(p.s.shapes)]
    # a 凹边界
    X, Y = X4[0] + 0.05, 1.95
    U = lambda q: [(X + a * 2.5, Y + b * 2.3) for a, b in q]
    ring = [(0, .15), (1, 0), (1, .34), (.5, .42), (.5, .62), (1, .7), (1, 1), (0, .85)]
    p.poly(U(ring), GRID[2], INK, lw=2, name="收方边界")
    p.poly(U([(1, .34), (.5, .42), (.5, .62), (1, .7)]), ORANGE, ORANGE, name="多算区域", alpha=55, dash=True)
    p.text(X + 1.35, Y + 1.0, 1.1, 0.4, "多算", 16, INK, bold=True, align="c", anchor="m")
    marks_.append(len(p.s.shapes))
    # b 跨零
    zx, zy = X4[1] + 0.05, 3.1
    p.poly([(zx, zy), (zx + 1.2, zy), (zx, zy - 1.1)], RED, None, name="挖")
    p.poly([(zx + 1.2, zy), (zx + 2.6, zy), (zx + 2.6, zy + 1.2)], BLUE, None, name="填")
    p.line(zx - 0.05, zy, zx + 2.65, zy, INK, 1.5, dash=True, name="设计面")
    p.text(zx + 0.1, zy - 0.46, 0.4, 0.36, "挖", 16, WHITE, bold=True, anchor="m")
    p.text(zx + 2.1, zy + 0.12, 0.4, 0.36, "填", 16, WHITE, bold=True, anchor="m")
    p.text(zx + 1.0, zy - 0.45, 1.2, 0.36, "零线", 16, INK, anchor="m")
    p.dot(zx + 1.2, zy, 0.06, INK, name="零点")
    marks_.append(len(p.s.shapes))
    # c 基准
    X = X4[2] + 0.05
    prof = [(0, .62), (.5, .56), (.95, .1), (1.6, .1), (2.05, .56), (2.6, .62)]
    p.poly([(X + a, 2.25 + b) for a, b in prof], None, GRID[10], lw=2.25, closed=False, name="一期起算", dash=True)
    p.poly([(X + a, 3.0 + b) for a, b in prof], None, ORANGE, lw=2.5, closed=False, name="二期起算")
    p.line(X + 1.28, 2.4, X + 1.28, 3.06, INK, 1.5, both=True, name="偏移量")
    p.text(X + 1.42, 2.5, 0.5, 0.42, "δ", 22, INK, bold=True, anchor="m")
    marks_.append(len(p.s.shapes))
    # d 坐标
    X = X4[3] + 0.05
    p.text(X, 2.0, 2.75, 0.6, [[("4061138", {"color": ORANGE}), (".500", {"color": INK})]], 30, bold=True, anchor="m", name="坐标示例")
    p.text(X, 2.6, 2.75, 0.36, "北坐标（m）", 14, MUTED, anchor="m")
    p.line(X + 0.1, 4.0, X + 2.4, 3.35, GRID[5], 2, name="边")
    for a, b, c in ((0.1, 4.0, INK), (2.4, 3.35, INK), (1.32, 3.6, ORANGE)):
        p.dot(X + a, b, 0.09, c)
    p.text(X + 1.25, 3.85, 1.6, 0.36, "左边？右边？", 16, INK, anchor="m")
    marks_.append(len(p.s.shapes))
    allsh = list(p.s.shapes)
    for i, (h, t) in enumerate(heads):
        g = allsh[marks_[i]:marks_[i + 1]]
        n0 = len(p.s.shapes)
        p.text(X4[i], 4.75, 2.95, 0.45, h, 20, INK, bold=True, anchor="m")
        p.text(X4[i], 5.28, 2.95, 1.0, t, 18, INK, line=1.2)
        p.play_all(g + p.since(n0))

    # 基准 --------------------------------------------------------------
    med = bm["metadata"]["datum_coregistration"]["median_bias_mm"]
    dz = stable_dz(npz)
    reg = {(r["kind"], r["mm"]): r["mean"][2] for r in bm["rtk_case_1B"]["regimes"] if r["kind"] in ("datum_real_uncorrected",) or (r["kind"], r["mm"]) == ("iid", 4)}
    extra = reg[("datum_real_uncorrected", 80.86)] - reg[("iid", 4)]
    p = page("没动过的地，两期高程差了81 mm", "算量之前先查基准。我们在施工区外取了29.6万个点，这些地方没有动过，两期高程相减应该在零附近。结果整体偏了81毫米。我们用中位数来改正，这样不受个别异常点影响。不改的话，全线净方要多计6880方，相当于净方的三分之一。这个差靠多测点抵消不了，只能每期都联测施工区外的稳定点。这81毫米里有多少是地面沉降、多少是测量系统差，这次没有分开。",
             DATA + "；施工区外295 857个像元")
    lo, hi, step = -250, 100, 10
    cnt, _ = np.histogram(dz, bins=np.arange(lo, hi + step, step))
    share, mids = cnt / len(dz) * 100, np.arange(lo, hi, step)
    cats = [str(int(v)).replace("-", "−") for v in mids]
    gf = p.chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 4.3, 1.45, 8.6, 5.3, cats, [("像元占比（%）", [round(float(v), 2) for v in share])],
            colors=[[ORANGE if v <= med < v + step else GRID[5] for v in mids]], labels=False, gap=6, size=16, name="稳定区高差分布", title="2021年减2019年的高程差（mm），每柱10 mm", vmax=math.ceil(max(share)) + 1)
    # 固定绘图区位置，刻度数字单独标，各种软件打开都一致
    gf.chart.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.NONE
    pa = gf.chart._chartSpace.find(".//" + qn("c:plotArea"))
    old = pa.find(qn("c:layout"))
    if old is not None:
        pa.remove(old)
    C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
    pa.insert(0, etree.fromstring(f'<c:layout xmlns:c="{C}"><c:manualLayout><c:layoutTarget val="inner"/><c:xMode val="edge"/><c:yMode val="edge"/>'
                                  '<c:x val="0.02"/><c:y val="0.13"/><c:w val="0.96"/><c:h val="0.75"/></c:manualLayout></c:layout>'))
    x0, wd, yb = 4.3 + 8.6 * 0.02, 8.6 * 0.96, 1.45 + 5.3 * 0.88
    for v in range(lo, hi + 1, 50):
        x = x0 + wd * (v - lo) / (hi - lo)
        p.line(x, yb, x, yb + 0.07, INK, 0.75, name="刻度")
        p.text(x - 0.5, yb + 0.1, 1.0, 0.32, str(v).replace("-", "−"), 16, INK, align="c", name="刻度值")
    p.text(0.6, 1.95, 3.6, 0.4, "中位数", 18, MUTED)
    p.text(0.6, 2.35, 3.8, 0.8, [[("−80.86", {"size": 40, "bold": True, "color": ORANGE}), (" mm", {"size": 20, "color": ORANGE})]], name="中位数")
    p.text(0.6, 3.4, 3.5, 0.8, ["两期基准一致的话，", "这个图应当以0为中心。"], 18, INK, line=1.25)
    p.text(0.6, 4.65, 3.5, 0.4, "不改正，工况1B净方多计", 18, MUTED)
    p.text(0.6, 5.05, 3.8, 0.8, [[(f"{extra:.0f}", {"size": 40, "bold": True, "color": ORANGE}), (" m³", {"size": 20, "color": ORANGE})]], name="多计净方")

    # 软件：组成 ----------------------------------------------------------
    p = page("软件的组成", "先说软件是怎么搭的。左边是能导进来的数据，手簿导出的测点表、南方CASS的数据文件、点云、地形文件都可以。中间是计算内核，用C++写的，导进来以后先平移坐标再构网，按边界裁，沿零线切，然后算挖填方，核对和误差估计也在里面。内核上面接两个端，桌面端给人用，命令行端用来批量算，两个端用的是同一个内核。我们另外用Python独立写了一套程序来对，挖填方的差小于百万分之一方。后面看桌面端怎么算这个工点。",
             "构网用时在Apple M4上测得")
    cols = [(0.6, 3.3, "导入", ["测点表 XLSX、CSV、DAT", "点云 LAS", "地形 LandXML、ASC", "边界、坡折线 DXF"]),
            (4.75, 3.85, "计算内核（C++）", ["坐标平移，构三角网", "按凹边界裁剪", "沿零线切开，算挖填方", "方格网、断面核对", "两期基准改正，误差估计", "点云抽稀，补点建议"])]
    boxes = []
    for x, w, h, ls in cols:
        n0 = len(p.s.shapes)
        p.shape(MSO_SHAPE.RECTANGLE, x, 1.55, w, 3.75, None, INK, lw=1.25, name=h)
        p.text(x + 0.22, 1.72, w - 0.4, 0.45, h, 20, INK, bold=True, anchor="m")
        p.line(x + 0.22, 2.28, x + w - 0.22, 2.28, INK, 0.75, name="分隔线")
        p.text(x + 0.22, 2.42, w - 0.3, 2.8, ls, 18, INK, line=1.28)
        boxes.append(p.since(n0))
    n0 = len(p.s.shapes)
    for y, h, ls in ((1.55, "桌面端", ["macOS、Windows", "看图，改边界，查三角形"]), (3.5, "命令行端", ["批量计算", "导出图纸、明细和报告"])):
        p.shape(MSO_SHAPE.RECTANGLE, 9.45, y, 3.283, 1.8, None, INK, lw=1.25, name=h)
        p.text(9.67, y + 0.14, 2.9, 0.42, h, 20, INK, bold=True, anchor="m")
        p.text(9.67, y + 0.66, 3.0, 1.0, ls, 18, INK, line=1.25)
    boxes.append(p.since(n0))
    n0 = len(p.s.shapes)
    p.line(3.98, 3.42, 4.67, 3.42, INK, 2, arrow=True, name="箭头")
    a_in = p.since(n0)
    n0 = len(p.s.shapes)
    p.line(8.68, 2.45, 9.37, 2.45, INK, 2, arrow=True, name="箭头")
    p.line(8.68, 4.4, 9.37, 4.4, INK, 2, arrow=True, name="箭头")
    a_out = p.since(n0)
    p.play_all(boxes[0]), p.play_all(a_in + boxes[1]), p.play_all(a_out + boxes[2])
    p.text(0.6, 5.65, 12.1, 0.95, ["两个端共用一个内核。与独立编写的Python程序相比，挖、填方之差小于0.000 001 m³。", "60万个点构网0.13秒，占内存70 MB，普通电脑就能算。"], 18, INK, line=1.25)

    # 软件：导入 ----------------------------------------------------------
    ui = json.loads((ASSET / "ui_values.json").read_text(encoding="utf-8"))
    SW = "tin-earthwork桌面端，工况1B"

    def shot(p, name, x, y, w, ratio, alt):
        pic = p.picture(ASSET / name, x, y, w, w * ratio, alt)
        pic.line.width = Pt(0.75)
        set_color(pic.line.color, GREY)
        return y + w * ratio

    p = page("导入两期测点，画好收方边界", "第一步，把两期测点导进来，施工前一期，竣工后一期。右边是测点表，点号、坐标、高程、高差都列出来，重复点、异常高程软件会先查一遍。第二步画收方边界，可以在图上手画，也可以从文件导入。这个工况一共2363个测点，边界66个拐点，凹进去的地方照实画，不用拉成矩形。", SW)
    shot(p, "ui_load_map.png", 0.6, 1.4, 7.9, 578 / 989, "软件里导入的测点和收方边界")
    shot(p, "ui_load_table.png", 8.8, 1.4, 3.93, 4.617 / 3.93, "软件里的测点表")
    s_ = p.s.shapes[-1]
    s_.crop_bottom = 1 - 4.617 / (3.93 * 685 / 401)
    p.text(0.6, 6.2, 12.1, 0.5, "2363个测点，每点有两期高程。边界66个拐点，凹进去的地方照实画。", 18, INK, anchor="m")

    # 软件：算量 ----------------------------------------------------------
    p = page("点一次计算，构网和方量同时出来", "点一下计算，三角网和方量就都出来了。挖方14万3千方，填方12万4千方，净挖1万9千6百方。中间图上红的是挖，蓝的是填，橙色线是零线。右边下面是每个三角形的明细，点哪一行图上就定位到哪个三角形，对账的时候可以一个一个查。这个工况算一次不到一秒，改了边界马上可以重算。", SW)
    shot(p, "ui_calc_full.png", 3.75, 1.35, 9.583, 9 / 16, "软件算完工况1B的界面")
    vol = sB["split"]["volume"]
    p.table(0.6, 1.35, [0.95, 1.95], [["", "m³"], ["挖方", num(vol[0])], ["填方", num(vol[1])], ["净方", num(vol[2])]], row_h=[0.45, 0.68, 0.68, 0.68], size=20, align="lr",
            colors={(1, 1): RED, (2, 1): BLUE, (3, 1): INK}, name="软件算量结果")
    p.text(0.6, 4.2, 2.9, 2.2, ["3563个三角形，", "其中509个跨零线。", "", "每个三角形的挖填方", "都能单独查。"], 18, INK, line=1.2)

    # 软件：跨零三角形 -----------------------------------------------------
    p = page("零线穿过的三角形，切开来算", "这是软件里选中的一个三角形，在东引道南边的坡脚。三个角，一个填了1.81米，另外两个挖了0.53米和1.09米。如果三个高差取平均，正负一抵，整块就只剩3.7方填方，挖方是零。软件沿零线把它切成两块，挖13.4方，填17.2方。全工况有509个这样的三角形，不切开的话，挖方和填方各要少算381方。", SW + "，编号2427的三角形，面积58.86 m²")
    shot(p, "ui_tri_map.png", 0.6, 1.4, 7.2, 556 / 911, "软件中选中的跨零三角形")
    pt = lambda u, v: (0.6 + 7.2 * u, 1.4 + 7.2 * 556 / 911 * v)
    for (u, v), t, dx, dy, al in (((0.513, 0.197), "填1.81 m", 0.12, -0.42, "l"), ((0.391, 0.617), "挖0.53 m", -1.32, -0.2, "r"), ((0.596, 0.684), "挖1.09 m", 0.14, -0.12, "l")):
        a, b = pt(u, v)
        q = p.text(a + dx, b + dy, 1.2, 0.35, t, 16, INK, bold=True, align=al, anchor="m", name="顶点高差")
        p.play((q, "fade"))
    p.table(8.2, 1.4, [2.05, 1.2, 1.283], [["算法", "挖方", "填方"], [["三个高差", "取平均"], "0", "3.7 m³"], [["沿零线", "切开"], "13.4 m³", "17.2 m³"]], row_h=[0.45, 0.95, 0.95], size=18, align="lrr",
            bold_rows=(2,), name="跨零三角形算法对比")
    cut_gap = sB["split"]["volume"][0] - sB["unsplit"]["volume"][0]
    p.text(8.2, 4.1, 4.55, 1.0, [[("V = A p³ ÷ [3 (p+q)(p+r)]", {"size": 20})], "p是单独一侧的高差，q、r是另外两个"], 16, INK, line=1.25, name="公式")
    p.text(8.2, 5.2, 4.5, 0.9, ["全工况509个跨零三角形，", f"不切开，挖、填各少算{cut_gap:.0f} m³。"], 18, INK, line=1.2)

    # 软件：核对 ----------------------------------------------------------
    p = page("算完，在软件里换两种办法核对", "算完不能只信一个数。软件里可以换两种办法核对。一种是叠方格网，一种是切平行断面。断面法和TIN比，挖方差0.2%，填方差2%，两种算法对得上。方格网取5米时也很接近，取20米差了6.4%。要说明一下，软件里核对用的方格网，角点高程是从三角网上取的，边界也按实际裁，所以比工地上手算的方格网要准，它只用来查错。后面做精度对比，用的是按测点单独插值的传统方格网。", SW + "。核对用方格网的角点高程取自三角网，只用来查错；后面的精度对比另用测点插值的传统方格网")
    b1 = shot(p, "ui_grid_map.png", 0.6, 1.85, 6.3, 275 / 860, "软件里叠加20米方格网")
    p.text(0.6, 1.38, 6.0, 0.4, "叠20 m方格网", 18, INK, bold=True, anchor="m")
    shot(p, "ui_sec_map.png", 0.6, b1 + 0.65, 6.3, 275 / 860, "软件里的平行断面位置")
    p.text(0.6, b1 + 0.18, 6.0, 0.4, "切断面，间距20 m，共40条", 18, INK, bold=True, anchor="m")
    rel = lambda v: f"{100 * (v / vol[0] - 1):+.1f}%".replace("-", "−")
    rows = [["", "挖方（m³）", "填方（m³）", "挖方相差"], ["软件TIN", num(vol[0]), num(vol[1]), "—"]]
    rows += [[t, num(ui[k][0]), num(ui[k][1]), rel(ui[k][0])] for t, k in (("平行断面，20 m", "sections20"), ("方格网，5 m", "grid5"), ("方格网，10 m", "grid10"), ("方格网，20 m", "grid20"))]
    p.table(7.3, 1.38, [1.85, 1.25, 1.25, 1.083], rows, row_h=0.42, size=16, head=13, align="lrrr", bold_rows=(1,), name="软件内核对结果")
    shot(p, "ui_sec_plot.png", 7.3, 4.05, 3.35, 334 / 401, "软件里的K0+520断面")
    p.text(10.85, 4.1, 1.95, 2.4, [[("K0+520断面", {"bold": True})], "左边是东引道，", "右边是取土坑。", "填高7.08 m，", "挖深7.55 m。"], 16, INK, line=1.2, name="断面说明")

    # 软件：导出 ----------------------------------------------------------
    p = page("图纸和计算明细直接导出", "核对没问题，就可以导出。左边是平面图，挖填分区、零线、边界和断面位置都在上面，箭头是软件给的土方调配建议。右边是断面图，每条断面都标了挖填面积和段间方量。左下是明细表，3563个三角形一行一个，面积、高差、挖填方都有，监理要抽查哪个都能查到，刚才那个2427号也在里面。图纸可以在CAD里打开。", SW + "导出文件")
    p.text(0.6, 1.35, 5.9, 0.4, "平面图", 18, INK, bold=True, anchor="m")
    shot(p, "exp_plan.png", 0.6, 1.8, 5.95, 560 / 1688, "软件导出的平面图")
    p.text(6.85, 1.35, 5.8, 0.4, "断面图", 18, INK, bold=True, anchor="m")
    shot(p, "exp_sections.png", 6.85, 1.8, 5.883, 1400 / 2320, "软件导出的断面图")
    p.text(0.6, 3.95, 5.9, 0.4, "逐三角形明细（共3563行）", 18, INK, bold=True, anchor="m")
    det = [["编号", "面积 m²", "平均高差 m", "挖方 m³", "填方 m³", "类型"]] + [[r[0], f"{float(r[4]):.2f}", f"{float(r[5]):.2f}".replace("-", "−"), f"{float(r[6]):.2f}", f"{float(r[7]):.2f}", r[9].replace("（零填挖线分割）", "")] for r in ui["detail"]]
    p.table(0.6, 4.4, [0.85, 0.95, 1.15, 1.0, 1.0, 1.0], det, row_h=0.38, size=16, head=13, align="lrrrrr", name="逐三角形明细")
    p.text(6.85, 5.6, 5.9, 0.9, ["图纸DXF、SVG　明细CSV　报告TXT、HTML", "地形面LandXML、ASC、OBJ、STL、GLB"], 16, INK, line=1.3, name="导出格式")

    # 对比：算法 ----------------------------------------------------------
    p = page("同一段坡脚，两种算法怎么算", "下面讲软件结果和传统方格网的精度对比。先看两种算法差在哪里。这是东引道北坡脚130米长的一段，黑线是零线。左边是软件的三角网，黄色的三角形被零线穿过，切开来，挖归挖、填归填。右边是10米方格网，每个格子四个角的高差取平均，打斜线的格子四个角有挖有填，也只能整格算成挖或者填，挖和填就互相抵消了。边界也一样，格子压在边界上，要么整格算进来，要么整格不要。两种算法用的测点完全一样，方格网的角点高程也是由这些测点插值出来的。",
             "工况1B东引道北坡脚，图幅130 m × 72 m；黑线为零线")
    for i, (f, h, t, alt) in enumerate([("map_zero_tin.png", "软件：约束TIN", "零线穿过的三角形切开，挖、填分开计；\n边界上的三角形按边界裁", "约束三角网与零线"),
                                        ("map_zero_grid.png", "传统：10 m方格网", "四个角高差取平均，整格算挖或算填；\n压在边界上的格子整取整舍", "10米方格网与零线")]):
        x = 0.6 + i * 6.165
        p.text(x, 1.4, 5.9, 0.45, h, 20, INK, bold=True, anchor="m")
        p.picture(ASSET / f, x, 1.95, 5.965, 5.965 * 72 / 130, alt)
        p.text(x, 5.95, 5.95, 0.8, t.split("\n"), 18, INK, line=1.15, name="算法说明")
    for x, c, t in ((0.6, RED, "挖方"), (1.65, BLUE, "填方"), (2.7, YELLOW, "跨零线")):
        p.shape(MSO_SHAPE.RECTANGLE, x, 5.48, 0.22, 0.22, c, name=f"图例{t}")
        p.text(x + 0.31, 5.39, 1.6, 0.4, t, 16, INK, anchor="m")
    p.text(6.765, 5.39, 5.9, 0.4, "白斜线：四个角有挖有填的格子", 16, INK, anchor="m")

    # 对比：方量 ----------------------------------------------------------
    refB = bm["references"]["B"]["reference_010"]
    p = page("工况1B：软件和方格网的方量对照", "这张表是全线的方量对照，单位都是方。第一行是参照值，用两期1米地形直接求积得到的。软件挖方少2975方，填方少1821方，净方少1154方。方格网从2米到20米，挖方都少6千方以上。最明显的是20米方格网，挖方少1万8千多方，净方只剩9243方，不到参照值的一半。要是拿它去结算或者安排弃土，差得就多了。",
             "参照值由两期1 m地形在收方边界内按0.10 m步长求积得到；各算法用同一批2363个测点")
    sg = lambda v: ("+" if v > 0 else "−") + num(abs(v))
    rows = [["m³", "挖方", "与参照差", "填方", "与参照差", "净方", "与参照差"], ["参照值", *[x for v in refB for x in (num(v), "")]]]
    for n, q in [("软件（约束TIN）", "split")] + [(f"{g} m方格网", f"indep_grid_{g}m") for g in (2, 5, 10, 20)]:
        rows.append([n, *[x for v, r in zip(sB[q]["volume"], refB) for x in (num(v), sg(v - r))]])
    p.table(0.6, 1.45, [2.733, 1.6, 1.5, 1.6, 1.5, 1.6, 1.6], rows, row_h=[0.5] + [0.68] * 6, size=20, head=16, align="lrrrrrr",
            colors={**{(2, c): TEAL for c in range(7)}, **{(6, c): RED for c in (2, 4, 6)}}, name="方量对照表")
    p.text(0.6, 6.2, 12.1, 0.5, "20 m方格网的净方不到参照值的一半。", 18, INK, anchor="m")

    # 对比：误差 ----------------------------------------------------------
    M = [("软件（TIN）", "split", TEAL)] + [(f"{g} m方格网", f"indep_grid_{g}m", GRID[g]) for g in (2, 5, 10, 20)]
    r2f = lambda v: round(abs(float(v)), 1)  # 图上只显示一位，直接按一位取舍，避免两次舍入
    p = page("测点相同，软件的误差比2～20 m方格网都小", "全部算下来，两个工况里TIN的误差都比方格网小。工况1A的挖方几乎都来自窄边沟，差别最明显：TIN是10.3%，20米方格网到了66.9%。TIN自己在窄沟里也有10%，说明沟底的点还不够。另外要说清楚：如果边界上没有实测高程，2到5米方格网和TIN就差不多了。",
             "参照值由两期1 m地形求积得到；工况1B净方误差以挖填总量为分母")
    g1 = p.chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0.5, 1.4, 7.7, 4.75, ["挖方", "填方", "净方"], [(n, [r2f(v) for v in sB[q]["error_pct"]]) for n, q, _ in M],
            colors=[c for *_, c in M], title="工况1B全线，误差（%）", name="工况1B误差", gap=45, overlap=0, vmax=14.5, size=14)
    g2 = p.chart(XL_CHART_TYPE.BAR_CLUSTERED, 8.5, 1.4, 4.4, 4.75, [n for n, *_ in M], [("挖方误差", [r2f(sA[q]["error_pct"][0]) for _, q, _ in M])],
                 colors=[[c for *_, c in M]], title="工况1A边沟挖方，误差（%）", name="工况1A挖方误差", gap=45, vmax=80, size=14)
    g2.chart.category_axis.reverse_order = True
    p.play((g1, "up"))
    p.play((g2, "wipe"))
    p.text(0.6, 6.3, 12.1, 0.45, "收方边界没有实测高程时，2～5 m方格网的总量精度与软件相当。", 18, INK, anchor="m", name="适用条件")

    # 对比：误差位置 -------------------------------------------------------
    er = json.loads((ASSET / "map_err.json").read_text(encoding="utf-8"))
    p = page("误差落在哪里：软件和10 m方格网", "总量里正负误差会抵消，所以再看每个地方差多少。我们把工点分成10米见方的小块，一块一块和参照值比，颜色越深差得越多。上面是软件，深色的地方很少，主要在桥台那两处，那里高差变得很陡，测点跟不上。下面是10米方格网，取土坑的坑沿、引道坡脚、桥台两侧都是深色。把每块的误差加起来，软件是1万方出头，方格网将近2万5千方，是软件的2.4倍。",
             "工况1B。每块误差＝挖、填方与参照值之差的绝对值之和，除以块面积折成厚度")
    eh = 7.9 * 226 / 794
    for i, (k, h) in enumerate((("tin", "软件（约束TIN）"), ("grid", "10 m方格网"))):
        y = 1.4 + i * 2.72
        n0 = len(p.s.shapes)
        p.picture(ASSET / f"map_err_{k}.png", 0.6, y + 0.3, 7.9, eh, h + "误差分布图")
        p.text(0.6, y, 4.0, 0.4, h, 18, INK, bold=True, anchor="m")
        p.play_all(p.since(n0))
    t_, g_ = er["tin"], er["grid"]
    p.table(9.0, 1.45, [1.65, 1.0, 1.083], [["", "软件", "方格网"], [["各块误差", "合计（m³）"], num(t_[0]), num(g_[0])], [["误差超过", "0.3 m的块"], str(t_[1]), str(g_[1])], ["总块数", str(t_[2]), str(g_[2])]],
            row_h=[0.45, 0.95, 0.95, 0.62], size=18, align="lrr", colors={(1, 1): TEAL, (2, 1): TEAL}, name="逐块误差统计")
    for i, c in enumerate(("F3F1EC", "F0C39A", "D9730D", "8E2F12", "4A1408")):
        p.shape(MSO_SHAPE.RECTANGLE, 9.0 + i * 0.746, 5.35, 0.746, 0.26, RGBColor.from_string(c), name="误差色标")
    p.text(9.0, 5.0, 3.7, 0.3, "每块误差厚度", 14, MUTED, anchor="m")
    p.text(9.0, 5.66, 1.2, 0.3, "0", 14, INK, anchor="m")
    p.text(10.26, 5.66, 1.2, 0.3, "0.5 m", 14, INK, align="c", anchor="m")
    p.text(11.33, 5.66, 1.4, 0.3, "1 m以上", 14, INK, align="r", anchor="m")

    # 分区 --------------------------------------------------------------
    zones = rw["geomorphic_zones"]["case_1B_zones"]
    p = page("误差主要出在零线和边界附近", "再看误差出在哪里。橙色是零线和边界附近的地方，面积占四成，方量只有7%。平缓的地方，TIN和2米方格网差不多。橙色这一带，TIN误差7.5%，方格网从10米加密到2米，误差还在17%以上，格子再小也没用。所以平缓地段用方格网没问题，坡脚、边沟和边界附近要用TIN。",
             "工况1B。分区误差＝挖、填方绝对误差之和÷该区挖填总量")
    p.picture(ASSET / "map_zones.png", 0.6, 1.5, 5.9, 5.9 * 262 / 820, "工况1B三类分区平面图")
    tot = sum(z["true_gross_m3"] for z in zones)
    zrow = [["", "分区", "面积", "方量", "软件误差"]]
    for z, t in zip(zones, ("平缓主体", "陡坡台阶", "零线和边界附近")):
        zrow.append(["", t, f"{z['area_share_pct']:.1f}%", f"{100 * z['true_gross_m3'] / tot:.1f}%", f"{z['tin']['err_pct']:.1f}%"])
    p.table(0.6, 3.75, [0.4, 2.2, 1.05, 1.05, 1.2], zrow, row_h=0.6, size=18, align="llrrr", name="分区占比表")
    for r, c in enumerate((RGBColor(0x8F, 0xA3, 0xAD), RGBColor(0x56, 0x70, 0x7C), ORANGE)):
        p.shape(MSO_SHAPE.RECTANGLE, 0.6, 3.75 + 0.6 * (r + 1) + 0.18, 0.24, 0.24, c, name="分区图例")
    ser = [("软件（TIN）", [round(z["tin"]["err_pct"], 1) for z in zones])] + [(f"{g} m方格网", [round(z["grids"][f"grid_{g}m"]["err_pct"], 1) for z in zones]) for g in (2, 5, 10, 20)]
    p.chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 6.75, 1.4, 6.2, 5.4, ["平缓主体", "陡坡台阶", "零线和边界附近"], ser, colors=[TEAL] + [GRID[g] for g in (2, 5, 10, 20)],
            name="分区误差", title="分区误差（%）", gap=18, overlap=0, vmax=80, size=12)

    # 布点图 ------------------------------------------------------------
    U = {r["n"]: r["mean"]["tin"] for r in fair["uniform"]}
    B = {r["n"]: r["mean"]["tin"] for r in fair["breakline"]}
    p = page("同样800个点，沿坡肩坡脚布，误差更小", "布点也有讲究。两张图都是800个内部测点。左边均匀布，误差2.48%。右边拿出45%的点沿坡肩、坡脚、沟底布，误差降到1.78%。换算一下，要达到同样精度，可以少布大约三成的内部测点。不过点要够，如果总共只有200个点，都放到坡折线上，平面上就控制不住了，误差反而从6.56%升到8.15%。所以先均匀布一遍，再沿坡肩坡脚加密。坡折线是从竣工地形的坡度变化里找出来的，外业走一遍坡肩坡脚就能做到。",
             "工况1B东侧；误差为全工况挖、填方误差的平均值，随机布点5次取平均；边界测点均为1163个")
    for i, (f, h, v, c) in enumerate([("map_pts_uniform.png", "均匀布点", U[800], INK), ("map_pts_breakline.png", "55%均匀，45%沿坡折线", B[800], TEAL)]):
        x = 0.6 + i * 6.165
        p.picture(ASSET / f, x, 1.4, 5.965, 5.965 * 236 / 394, h + "平面图")
        p.text(x, 5.1, 3.9, 0.6, h, 20, INK, bold=True, anchor="m")
        p.text(x + 3.2, 5.05, 2.765, 0.7, [[("误差 ", {"size": 18}), (f"{v:.2f}%", {"size": 32, "bold": True, "color": c})]], align="r", anchor="m", name="误差")
    p.text(0.6, 5.95, 12.1, 0.5, "红点沿坡肩、坡脚、沟底布。达到同样精度可少布约三成测点；点太少（200个）时仍应先均匀布。", 18, INK, anchor="m")

    # 现场 --------------------------------------------------------------
    p = page("用到工地上，要做好这三件事", "落到工地上是三件事。每期测量都要联测施工区外没动过的点，算量之前先核对基准。布点先均匀布一遍，再沿坡肩、坡脚、沟底和桥台缺口加密，收方边界一定要实测。算量用带边界约束的TIN，沿零线切开；平缓地段用2到5米方格网核对就行，坡脚、窄沟、斜边界不要用10米以上的格子。")
    rows = [["", "怎么做", "这次试验的依据"],
            ["测基准", ["每期都联测施工区外没动过的点，", "算量前先核对、改正"], ["基准差81 mm，", "净方多计6880 m³"]],
            ["布测点", ["先均匀布，再沿坡肩、坡脚、沟底加密；", "收方边界和桥台缺口要实测高程"], ["800点以上时，", "可少布约三成内部测点"]],
            ["算方量", ["按凹边界约束，沿零线切开；", "平缓地段可用2～5 m方格网核对"], ["零线、边界附近误差：", "软件7.5%，方格网17%以上"]]]
    p.table(0.6, 1.45, [1.9, 6.0, 4.233], rows, row_h=[0.5, 1.5, 1.5, 1.5], size=20, head=16, bold_rows=(), colors={(r, 0): INK for r in (1, 2, 3)}, name="现场做法表")

    # 不足 --------------------------------------------------------------
    p = page("结论和还没有解决的问题", "最后总结一下。同一批测点，软件的挖方误差2.0%，20米方格网12.9%。误差主要出在零线和边界附近，这些地方要用软件算；平缓地段2到5米方格网就够用。边界上没有实测高程的话，两种办法总量差不多，所以边界一定要测。还有几个问题没有解决。第一，只做了一个工点，做法可以参考，误差的具体数字不要直接套用。第二，测点是从激光雷达地形里抽出来的，没有包含现场立尺、对中这些误差。第三，81毫米里沉降和测量误差各占多少，没有分开。下一步想在国内在建的工点上，用RTK实测数据再做一遍。",
             full=(ASSET / "end.jpg", "从东南方向看工点沙盘"))
    for x, h, ls in ((0.6, "这次得到的", ["挖方误差：软件2.0%，20 m方格网12.9%。", "误差主要在零线和边界附近，这里要用软件算。", "平缓地段，2～5 m方格网就够用。", "边界没有实测高程时，两种办法总量相当。"]),
                     (7.0, "还没有解决的", ["只做了一个工点，误差数字不能直接套用。", "测点取自激光雷达地形，没有现场立尺误差。", "81 mm里沉降和测量误差各占多少，没有分开。", "下一步用国内在建工点的RTK数据再做一遍。"])):
        n0 = len(p.s.shapes)
        p.text(x, 1.2, 5.8, 0.42, h, 20, INK, bold=True, anchor="m")
        p.text(x, 1.68, 6.1, 1.6, ls, 18, INK, line=1.2, name=h)
        p.play_all(p.since(n0))

    # 封底 --------------------------------------------------------------
    p = page(None, "我的汇报完了，请各位专家批评指正。", full=(ASSET / "cover.jpg", "加州高铁美利坚大道立交竣工地形沙盘"))
    p.text(0.7, 0.75, 11.5, 0.9, "汇报完毕，请各位专家批评指正", 38, INK, bold=True, name="致谢")
    p.text(0.72, 1.85, 9.0, 0.75, ["蒋志伟　李邵岩", "安徽铁建工程有限公司"], 18, INK, line=1.25, name="作者单位")

    # ================ 备用页（答疑时用） ================
    def backup(title, notes, source=""):
        q = page(title, notes, source)
        q.text(11.0, 0.52, 1.733, 0.4, "备用页", 14, MUTED, align="r", anchor="m", name="备用页")
        return q

    reg_ = {(r["kind"], r["mm"], r.get("length", 0)): r for r in bm["rtk_case_1B"]["regimes"]}
    base = reg_[("iid", 4, 0)]["mean"][2]
    p = backup("多测点能压住随机误差，压不住基准差", "如果专家问为什么一定要先改基准，看这张图。同样是10毫米的误差，每个点各偏各的，两千多个点抵消下来，净方只差24方；如果是整体偏10毫米，就是851方，一点也抵消不掉。这个工点整体偏了81毫米，不改的话净方多计6880方。",
               "工况1B；随机误差各模拟300次，取净方标准差")
    rows = [("各点独立，10 mm", reg_[("iid", 10, 0)]["sd"][2], GRID[10])] + [(f"{L} m内相关，10 mm", reg_[("correlated", 10, L)]["sd"][2], GRID[10]) for L in (20, 50, 100)]
    rows += [("整体偏移，10 mm", reg_[("datum", 10, 0)]["mean"][2] - base, ORANGE), ("本工点偏移，81 mm", extra, ORANGE)]
    gf = p.chart(XL_CHART_TYPE.BAR_CLUSTERED, 0.5, 1.4, 8.6, 5.4, [r[0] for r in rows], [("净方影响", [round(r[1]) for r in rows])], colors=[[r[2] for r in rows]], fmt="0", gap=50, vmax=7800, size=16,
                 name="高程误差对净方的影响", title="对净方的影响（m³）")
    gf.chart.category_axis.reverse_order = True
    p.text(9.5, 1.95, 3.3, 3.5, ["不改基准，净方多计", [("6880", {"size": 40, "bold": True, "color": ORANGE}), (" m³", {"size": 20, "color": ORANGE})], "", "占净方的33.2%，", "占挖填总量的2.5%。", "", "每期都要联测", "施工区外的稳定点。"], 18, INK, line=1.2)

    p = backup("点太少时，还是先均匀布", "如果问布点到底要多少，看这张。200个点的时候沿坡折线布，误差反而从6.56%升到8.15%；400个点基本持平；800个以上，沿坡折线布才划算。方格网也是一样的规律，只是误差都比TIN大。", "工况1B；5次随机布点的平均值")
    ns = [str(r["n"]) for r in fair["uniform"]]
    pick = lambda s, q: [round(r["mean"][q], 2) for r in fair[s]]
    p.chart(XL_CHART_TYPE.LINE_MARKERS, 0.5, 1.4, 7.6, 5.4, ns, [("5 m方格网，均匀", pick("uniform", "grid_5m")), ("5 m方格网，沿坡折线", pick("breakline", "grid_5m")), ("软件，均匀", pick("uniform", "tin")), ("软件，沿坡折线", pick("breakline", "tin"))],
            colors=[(GRID[5], True), (GRID[10], False), (TEAL, True), (TEAL, False)], vmax=16, val_axis=True, labels=False, size=14, name="布点方式与误差", title="挖填平均误差（%）与内部测点数")
    rows = [["内部测点", "均匀", "沿坡折线"]] + [[f"{n}", f"{U[n]:.2f}%", f"{B[n]:.2f}%"] for n in (200, 400, 800, 1600, 3200)]
    p.text(8.6, 1.45, 4.1, 0.4, "软件（TIN）误差", 18, INK, bold=True, anchor="m")
    p.table(8.6, 1.95, [1.5, 1.25, 1.383], rows, row_h=0.62, size=18, align="lrr", colors={(1, 2): RED, **{(r, 2): TEAL for r in (3, 4, 5)}}, name="布点误差表")
    p.text(8.6, 5.95, 4.1, 0.8, "200个点时沿坡折线布，误差反而更大。", 16, INK, line=1.15)

    tri_r = {r["n"]: r for r in rw["cahsr_scaling"]["triangulation"]}
    p = backup("构网速度和判号可靠性", "如果问速度和可靠性，看这张。左边是构网用时，60万个点0.13秒。对比的Qhull是通用程序，计时还包含Python调用的开销，这个倍数不能套到其他专业软件上。右边是在工点坐标附近造的1.2万组快要共线的点，不平移坐标直接展开算，最高有84.3%判反；软件一组都没有判错。要说明的是，先作差再相乘的常规写法这次也没有判错，所以关键是先平移坐标。",
               "Apple M4，构网预热后计时3次取中位数；Qhull经SciPy调用，计时含Python开销。判号每档2000组，以有理数精确计算为准")
    lab = lambda n: f"{n // 10000}万" if n >= 10000 else f"{n}"
    p.chart(XL_CHART_TYPE.LINE_MARKERS, 0.5, 1.4, 6.1, 4.35, [lab(n) for n in tri_r], [("SciPy/Qhull", [round(r["qhull_median_ms"], 2) for r in tri_r.values()]), ("软件", [round(r["cpp_median_ms"], 2) for r in tri_r.values()])],
            colors=[(GRID[10], False), (TEAL, False)], log=True, vmin=0.1, vmax=10000, val_axis=True, labels=False, size=14, name="构网用时", title="构网用时（ms，对数坐标）与点数")
    pr = D["kern"]["predicates"]
    sup = str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹")
    p.chart(XL_CHART_TYPE.LINE_MARKERS, 6.8, 1.4, 6.1, 4.35, ["10" + str(round(math.log10(r["epsilon"]))).translate(sup) for r in pr], [("不平移，直接展开", [round(r["methods"]["expanded"]["pct"], 1) for r in pr]), ("软件", [round(r["methods"]["robust"]["pct"], 1) for r in pr])],
            colors=[(GRID[10], False), (TEAL, False)], vmax=100, val_axis=True, labels=False, size=14, name="判号误判率", title="误判率（%）与偏离直线的距离（m）")
    big = tri_r[600000]
    p.text(0.6, 5.95, 5.9, 0.85, [f"60万点：软件{big['cpp_median_ms']:.1f} ms，{big['cpp_rss_mb']:.0f} MB；", f"Qhull {big['qhull_median_ms']:.0f} ms，{big['qhull_rss_mb']:.0f} MB。"], 18, INK, line=1.2)
    p.text(6.9, 5.95, 5.9, 0.85, ["12 000组近共线点，软件和常规写法都没有误判；", "不平移直接展开，最高误判84.3%。"], 18, INK, line=1.2)

    tr = bm["thinning_cahsr_200k"]["trials"]
    mean = lambda q, w, t: float(np.mean([r[q][w] for r in tr if abs(r["tolerance"] - t) < 1e-6]))
    nn = np.load(ASSET / "thin_surfaces.npz")["n"]
    p = backup("同样只留3%的点，按格距抽稀，路堤端头走了样", "如果问点云怎么抽稀，看这张。三张图是东引道靠缺口这一头，都是用抽稀后的点重新构网画出来的。左边是原始的20万点。中间按容差抽，只留3%，坡肩坡脚还在，最大误差0.3米。右边按格距抽，留的点数一样，端头的坡面已经走样，最大误差5.3米。下面是三档容差的结果，规律一样。总方量两种办法差得都不多，1.1%以内，但要放样、要画断面，就得按容差抽。容差设0.08米的时候，复核下来平均0.087米，会略微超一点。",
               "2021年地形抽取20万点；表中为3组试验平均；沙盘为其中一组，高度放大2.5倍")
    for i, (f, h, a) in enumerate([("full", "原始点云", f"{nn[0] - 4:,}".replace(",", " ") + "个点"), ("adaptive", "按容差0.30 m抽稀", f"留{nn[1]}个点"), ("grid", "按格距抽稀", f"留{nn[2]}个点")]):
        x = 0.35 + i * 4.2
        p.picture(ASSET / f"thin_{f}.png", x, 1.0, 3.7, 3.7 * 0.8, h + "后的地形")
        p.text(x + 0.25, 3.98, 3.9, 0.4, [[(h, {"bold": True}), ("　" + a, {})]], 18, INK, anchor="m")
    tol = (0.08, 0.15, 0.30)
    rows = [["容差", *[f"{t:.2f} m" for t in tol]], ["保留的点", *[f"{mean('adaptive', 'retention_pct', t):.1f}%" for t in tol]],
            ["按容差抽稀，最大误差", *[f"{mean('adaptive', 'max_residual_m', t):.2f} m" for t in tol]], ["按格距抽同样多的点，最大误差", *[f"{mean('grid', 'max_residual_m', t):.2f} m" for t in tol]]]
    p.table(0.6, 4.65, [5.0, 2.37, 2.37, 2.393], rows, row_h=[0.45, 0.52, 0.52, 0.52], size=18, head=16, align="lrrr", colors={**{(2, c): TEAL for c in (1, 2, 3)}, **{(3, c): RED for c in (1, 2, 3)}}, name="抽稀误差表")

    for pg in pages:
        pg.finish()
    prs.core_properties.title = "高铁两期土方约束TIN软件应用与精度分析"
    prs.core_properties.author = "蒋志伟；李邵岩"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    prs.save(OUT)
    print(f"已生成 {OUT}（{len(pages)}页，{OUT.stat().st_size / 1e6:.1f} MB）")


if __name__ == "__main__":
    build()
