#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the 16-slide 16:9 widescreen PowerPoint presentation with:
  1. GENUINE MOVING VECTOR ICONS (`图标能动`): multi-shape native DrawingML vector
     icons on every slide powered by OOXML `<p:animRot>` (360° rotating C++20
     gears & target rings), `<p:animScale autoRev="1" repeatCount="2">` (pulsing
     RTK GNSS signal waves & alert beacons), and `<p:anim>` coordinate motion
     (sweeping LiDAR laser beams, sliding two-epoch datum leveling bars, and
     physically splitting zero-line triangle cones/wedges).
  2. GENUINE LIVE-ANIMATED VECTOR CHARTS (`图表能动`): every bar chart and line
     chart in the deck is drawn directly as crisp, infinite-resolution PowerPoint
     vector shapes (`MSO_SHAPE` + `FreeformBuilder`), where EVERY individual bar
     grows upward sequentially from the x-axis (`wipe(up)`) and EVERY curve draws
     smoothly from left to right (`wipe(left)`) with vertex markers & value badges
     popping along the trajectory.
  3. 3 Native PowerPoint Morph (`p159:morph`) transitions across paired visual slides.
  4. 100% Unified CAHSR CP1 two-epoch real benchmark numbers, zero fake `0.00%`,
     zero AI hype clichés, and full automated OOXML validation.
"""
from __future__ import annotations

import json
import math
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parents[1]
CAHSR_DIR = ROOT / "docs" / "paper_cahsr"
ASSET_DIR = CAHSR_DIR / "ppt_assets"
OUT_PPTX = ROOT / "docs" / "paper" / "高铁两期土方约束TIN软件研发与精度分析_汇报演示.pptx"

SLIDE_W = 13.333
SLIDE_H = 7.500

# Palette
C_DARK_BG = RGBColor(0x0B, 0x19, 0x2C)
C_DARK_CARD = RGBColor(0x13, 0x27, 0x43)
C_DARK_BORDER = RGBColor(0x28, 0x4B, 0x7A)
C_LIGHT_BG = RGBColor(0xF4, 0xF7, 0xFB)
C_WHITE = RGBColor(0xFF, 0xFF, 0xFF)
C_INK = RGBColor(0x0F, 0x17, 0x2A)
C_SLATE = RGBColor(0x47, 0x55, 0x69)
C_MUTED = RGBColor(0x64, 0x74, 0x8B)
C_BORDER = RGBColor(0xCB, 0xD5, 0xE1)
C_GRID = RGBColor(0xE2, 0xE8, 0xF0)

C_NAVY = RGBColor(0x16, 0x33, 0x5B)
C_BLUE = RGBColor(0x1F, 0x5A, 0xA6)
C_SKY = RGBColor(0x02, 0x84, 0xC7)
C_CYAN = RGBColor(0x0E, 0xA5, 0xE9)
C_TEAL = RGBColor(0x0F, 0x76, 0x6E)
C_EMERALD = RGBColor(0x10, 0xB9, 0x81)
C_RED = RGBColor(0xC8, 0x4B, 0x31)
C_AMBER = RGBColor(0xD9, 0x77, 0x06)
C_GOLD = RGBColor(0xFA, 0xCC, 0x15)
C_PURPLE = RGBColor(0x7C, 0x3A, 0xED)

C_SOFT_BLUE = RGBColor(0xEF, 0xF6, 0xFF)
C_SOFT_TEAL = RGBColor(0xF0, 0xFD, 0xFA)
C_SOFT_RED = RGBColor(0xFE, 0xF2, 0xF2)
C_SOFT_AMBER = RGBColor(0xFF, 0xFB, 0xEB)

FONT_CN = "PingFang SC"

P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
P14_NS = "http://schemas.microsoft.com/office/powerpoint/2010/main"
P159_NS = "http://schemas.microsoft.com/office/powerpoint/2015/09/main"


# ==============================================================================
# Extended OOXML Animation Engine (Entrances + Rotations + Motion + Pulses)
# ==============================================================================
@dataclass
class AnimAction:
    spid: int
    effect: str = "float_up"
    # Supported effects:
    #   Entrances: fade | float_up | float_right | wipe_right | wipe_up | pop_in
    #   Emphases / Motions (shape stays visible, actively moves/rotates/pulses!):
    #     pulse | pulse_2x | rot_360 | rot_180 | sweep_x | slide_up_lock | split_up_left | split_down_right
    delay_ms: int = 0
    dur_ms: int = 460
    is_shape_text: bool = True


@dataclass
class AnimBeat:
    auto_on_enter: bool = False
    actions: List[AnimAction] = field(default_factory=list)


class SlideAnimator:
    def __init__(self, slide) -> None:
        self.slide = slide
        self.beats: List[AnimBeat] = []

    def add_beat(self, actions: Sequence[AnimAction], *, auto_on_enter: bool = False) -> None:
        clean = [a for a in actions if a is not None]
        if clean:
            self.beats.append(AnimBeat(auto_on_enter=auto_on_enter, actions=list(clean)))

    def set_transition(self, kind: str = "fade", dur_ms: int = 700) -> None:
        sld = self.slide._element
        for child in list(sld):
            if etree.QName(child).localname in ("transition", "AlternateContent"):
                sld.remove(child)
        if kind == "morph":
            xml_str = (
                f'<mc:AlternateContent xmlns:mc="{MC_NS}" xmlns:p="{P_NS}" '
                f'xmlns:p14="{P14_NS}" xmlns:p159="{P159_NS}">'
                f'<mc:Choice Requires="p159">'
                f'<p:transition spd="med" p14:dur="{dur_ms}"><p159:morph option="byObject"/></p:transition>'
                f'</mc:Choice>'
                f'<mc:Fallback><p:transition spd="med"><p:fade thruBlk="0"/></p:transition></mc:Fallback>'
                f'</mc:AlternateContent>'
            )
        else:
            xml_str = (
                f'<p:transition xmlns:p="{P_NS}" xmlns:p14="{P14_NS}" spd="med" p14:dur="{dur_ms}">'
                f'<p:fade thruBlk="0"/></p:transition>'
            )
        self._insert_in_sld(etree.fromstring(xml_str), slot="transition")

    def commit(self) -> None:
        if not self.beats:
            return
        sld = self.slide._element
        for child in list(sld):
            if etree.QName(child).localname == "timing":
                sld.remove(child)

        next_id = 3

        def alloc_id() -> int:
            nonlocal next_id
            cid = next_id
            next_id += 1
            return cid

        beat_xmls: List[str] = []
        entr_spids: List[int] = []

        for beat in self.beats:
            outer_id = alloc_id()
            outer_cond = '<p:cond delay="0"/>' if beat.auto_on_enter else '<p:cond delay="indefinite"/>'
            action_pars: List[str] = []
            for idx, act in enumerate(beat.actions):
                wrap_id = alloc_id()
                eff_id = alloc_id()
                node_type = "withEffect" if beat.auto_on_enter else ("clickEffect" if idx == 0 else "withEffect")
                beh_xml, p_class, p_id, p_sub = self._build_behaviors(act, alloc_id)
                if p_class == "entr" and act.is_shape_text and act.spid not in entr_spids:
                    entr_spids.append(act.spid)
                action_pars.append(
                    f'<p:par><p:cTn id="{wrap_id}" fill="hold">'
                    f'<p:stCondLst><p:cond delay="{act.delay_ms}"/></p:stCondLst>'
                    f'<p:childTnLst><p:par>'
                    f'<p:cTn id="{eff_id}" presetID="{p_id}" presetClass="{p_class}" '
                    f'presetSubtype="{p_sub}" fill="hold" grpId="0" nodeType="{node_type}">'
                    f'<p:stCondLst><p:cond delay="0"/></p:stCondLst>'
                    f'<p:childTnLst>{beh_xml}</p:childTnLst>'
                    f'</p:cTn></p:par></p:childTnLst></p:cTn></p:par>'
                )
            beat_xmls.append(
                f'<p:par><p:cTn id="{outer_id}" fill="hold">'
                f'<p:stCondLst>{outer_cond}</p:stCondLst>'
                f'<p:childTnLst>{"".join(action_pars)}</p:childTnLst>'
                f'</p:cTn></p:par>'
            )

        bld_xml = ""
        if entr_spids:
            bld_xml = "<p:bldLst>" + "".join(f'<p:bldP spid="{sid}" grpId="0"/>' for sid in entr_spids) + "</p:bldLst>"

        timing_str = (
            f'<p:timing xmlns:p="{P_NS}"><p:tnLst><p:par>'
            f'<p:cTn id="1" dur="indefinite" restart="never" nodeType="tmRoot"><p:childTnLst>'
            f'<p:seq concurrent="1" nextAc="seek">'
            f'<p:cTn id="2" dur="indefinite" nodeType="mainSeq"><p:childTnLst>{"".join(beat_xmls)}</p:childTnLst></p:cTn>'
            f'<p:prevCondLst><p:cond evt="onPrev" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:prevCondLst>'
            f'<p:nextCondLst><p:cond evt="onNext" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:nextCondLst>'
            f'</p:seq></p:childTnLst></p:cTn></p:par></p:tnLst>{bld_xml}</p:timing>'
        )
        self._insert_in_sld(etree.fromstring(timing_str), slot="timing")

    def _build_behaviors(self, act: AnimAction, alloc_id) -> Tuple[str, str, int, int]:
        spid, dur = act.spid, act.dur_ms

        # --- Genuine Moving Icon & Diagram Emphasis / Motion Behaviors ---
        if act.effect == "pulse":
            bid = alloc_id()
            return (
                f'<p:animScale><p:cBhvr><p:cTn id="{bid}" dur="{min(dur, 300)}" autoRev="1"/>'
                f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr>'
                f'<p:by x="106000" y="106000"/></p:animScale>'
            ), "emph", 26, 0

        if act.effect == "pulse_2x":
            bid = alloc_id()
            return (
                f'<p:animScale><p:cBhvr><p:cTn id="{bid}" dur="320" repeatCount="2000" autoRev="1"/>'
                f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr>'
                f'<p:by x="118000" y="118000"/></p:animScale>'
            ), "emph", 26, 0

        if act.effect in ("rot_360", "rot_180"):
            bid = alloc_id()
            ang = 21600000 if act.effect == "rot_360" else 10800000
            return (
                f'<p:animRot by="{ang}"><p:cBhvr>'
                f'<p:cTn id="{bid}" dur="{max(dur, 900)}" fill="hold"/>'
                f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
                f'<p:attrNameLst><p:attrName>r</p:attrName></p:attrNameLst>'
                f'</p:cBhvr></p:animRot>'
            ), "emph", 8, 0

        if act.effect == "sweep_x":
            bid = alloc_id()
            return (
                f'<p:anim calcmode="lin" valueType="num"><p:cBhvr additive="base">'
                f'<p:cTn id="{bid}" dur="520" repeatCount="2000" autoRev="1"/>'
                f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
                f'<p:attrNameLst><p:attrName>ppt_x</p:attrName></p:attrNameLst></p:cBhvr>'
                f'<p:tavLst>'
                f'<p:tav tm="0"><p:val><p:strVal val="#ppt_x-0.010"/></p:val></p:tav>'
                f'<p:tav tm="100000"><p:val><p:strVal val="#ppt_x+0.010"/></p:val></p:tav>'
                f'</p:tavLst></p:anim>'
            ), "path", 0, 0

        if act.effect == "slide_up_lock":
            bid = alloc_id()
            return (
                f'<p:anim calcmode="lin" valueType="num"><p:cBhvr additive="base">'
                f'<p:cTn id="{bid}" dur="620" fill="hold"/>'
                f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
                f'<p:attrNameLst><p:attrName>ppt_y</p:attrName></p:attrNameLst></p:cBhvr>'
                f'<p:tavLst>'
                f'<p:tav tm="0"><p:val><p:strVal val="#ppt_y+0.011"/></p:val></p:tav>'
                f'<p:tav tm="100000"><p:val><p:strVal val="#ppt_y"/></p:val></p:tav>'
                f'</p:tavLst></p:anim>'
            ), "path", 0, 0

        if act.effect in ("split_up_left", "split_down_right"):
            bx = alloc_id()
            by_id = alloc_id()
            sgn = "-" if act.effect == "split_up_left" else "+"
            return (
                f'<p:anim calcmode="lin" valueType="num"><p:cBhvr additive="base">'
                f'<p:cTn id="{bx}" dur="420" autoRev="1"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
                f'<p:attrNameLst><p:attrName>ppt_x</p:attrName></p:attrNameLst></p:cBhvr>'
                f'<p:tavLst><p:tav tm="0"><p:val><p:strVal val="#ppt_x"/></p:val></p:tav>'
                f'<p:tav tm="100000"><p:val><p:strVal val="#ppt_x{sgn}0.006"/></p:val></p:tav></p:tavLst></p:anim>'
                f'<p:anim calcmode="lin" valueType="num"><p:cBhvr additive="base">'
                f'<p:cTn id="{by_id}" dur="420" autoRev="1"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
                f'<p:attrNameLst><p:attrName>ppt_y</p:attrName></p:attrNameLst></p:cBhvr>'
                f'<p:tavLst><p:tav tm="0"><p:val><p:strVal val="#ppt_y"/></p:val></p:tav>'
                f'<p:tav tm="100000"><p:val><p:strVal val="#ppt_y{sgn}0.008"/></p:val></p:tav></p:tavLst></p:anim>'
            ), "path", 0, 0

        # --- Entrance Behaviors ---
        set_id = alloc_id()
        set_xml = (
            f'<p:set><p:cBhvr><p:cTn id="{set_id}" dur="1" fill="hold">'
            f'<p:stCondLst><p:cond delay="0"/></p:stCondLst></p:cTn>'
            f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
            f'<p:attrNameLst><p:attrName>style.visibility</p:attrName></p:attrNameLst></p:cBhvr>'
            f'<p:to><p:strVal val="visible"/></p:to></p:set>'
        )

        if act.effect == "fade":
            fid = alloc_id()
            return set_xml + (
                f'<p:animEffect transition="in" filter="fade">'
                f'<p:cBhvr><p:cTn id="{fid}" dur="{dur}"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr></p:animEffect>'
            ), "entr", 10, 0

        if act.effect == "wipe_right":
            wid = alloc_id()
            return set_xml + (
                f'<p:animEffect transition="in" filter="wipe(left)">'
                f'<p:cBhvr><p:cTn id="{wid}" dur="{dur}"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr></p:animEffect>'
            ), "entr", 22, 8

        if act.effect == "wipe_up":
            # Smooth bar growth upward from the x-axis!
            wid = alloc_id()
            mid = alloc_id()
            return set_xml + (
                f'<p:animEffect transition="in" filter="wipe(up)">'
                f'<p:cBhvr><p:cTn id="{wid}" dur="{dur}"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr></p:animEffect>'
                f'<p:anim calcmode="lin" valueType="num"><p:cBhvr additive="base">'
                f'<p:cTn id="{mid}" dur="{dur}" fill="hold"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
                f'<p:attrNameLst><p:attrName>ppt_y</p:attrName></p:attrNameLst></p:cBhvr>'
                f'<p:tavLst><p:tav tm="0"><p:val><p:strVal val="#ppt_y+0.015"/></p:val></p:tav>'
                f'<p:tav tm="100000"><p:val><p:strVal val="#ppt_y"/></p:val></p:tav></p:tavLst></p:anim>'
            ), "entr", 22, 4

        if act.effect == "pop_in":
            fid = alloc_id()
            sid = alloc_id()
            return set_xml + (
                f'<p:animEffect transition="in" filter="fade">'
                f'<p:cBhvr><p:cTn id="{fid}" dur="{min(dur, 260)}"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr></p:animEffect>'
                f'<p:animScale><p:cBhvr><p:cTn id="{sid}" dur="220" autoRev="1"/>'
                f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr>'
                f'<p:by x="115000" y="115000"/></p:animScale>'
            ), "entr", 23, 16

        if act.effect == "float_right":
            fid = alloc_id()
            mid = alloc_id()
            return set_xml + (
                f'<p:animEffect transition="in" filter="fade">'
                f'<p:cBhvr><p:cTn id="{fid}" dur="{dur}"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr></p:animEffect>'
                f'<p:anim calcmode="lin" valueType="num"><p:cBhvr additive="base">'
                f'<p:cTn id="{mid}" dur="{dur}" fill="hold"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
                f'<p:attrNameLst><p:attrName>ppt_x</p:attrName></p:attrNameLst></p:cBhvr>'
                f'<p:tavLst><p:tav tm="0"><p:val><p:strVal val="#ppt_x-0.020"/></p:val></p:tav>'
                f'<p:tav tm="100000"><p:val><p:strVal val="#ppt_x"/></p:val></p:tav></p:tavLst></p:anim>'
            ), "entr", 42, 8

        fid = alloc_id()
        mid = alloc_id()
        return set_xml + (
            f'<p:animEffect transition="in" filter="fade">'
            f'<p:cBhvr><p:cTn id="{fid}" dur="{dur}"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr></p:animEffect>'
            f'<p:anim calcmode="lin" valueType="num"><p:cBhvr additive="base">'
            f'<p:cTn id="{mid}" dur="{dur}" fill="hold"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
            f'<p:attrNameLst><p:attrName>ppt_y</p:attrName></p:attrNameLst></p:cBhvr>'
            f'<p:tavLst><p:tav tm="0"><p:val><p:strVal val="#ppt_y+0.024"/></p:val></p:tav>'
            f'<p:tav tm="100000"><p:val><p:strVal val="#ppt_y"/></p:val></p:tav></p:tavLst></p:anim>'
        ), "entr", 42, 4

    def _insert_in_sld(self, el, slot: str) -> None:
        sld = self.slide._element
        order = {"cSld": 0, "clrMapOvr": 1, "transition": 2, "AlternateContent": 2, "timing": 3, "extLst": 4}
        target_rank = 2 if slot == "transition" else 3
        for idx, child in enumerate(list(sld)):
            if order.get(etree.QName(child).localname, 99) > target_rank:
                sld.insert(idx, el)
                return
        sld.append(el)


# ==============================================================================
# Core DrawingML Primitives
# ==============================================================================
def set_slide_bg(slide, color: RGBColor) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def set_run_font(run, size_pt: float, color: RGBColor = C_INK, bold: bool = False, font_name: str = FONT_CN) -> None:
    run.font.size = Pt(size_pt)
    run.font.color.rgb = color
    run.font.bold = bold
    run.font.name = font_name
    rPr = run._r.get_or_add_rPr()
    for tag in ("latin", "ea", "cs"):
        qtag = f"{{{A_NS}}}{tag}"
        ex = rPr.find(qtag)
        if ex is not None:
            rPr.remove(ex)
        el = etree.SubElement(rPr, qtag)
        el.set("typeface", font_name)


def add_shape(
    slide, shp_type, x: float, y: float, w: float, h: float, *,
    fill: Optional[RGBColor] = C_WHITE, border: Optional[RGBColor] = C_BORDER,
    border_pt: float = 1.0, radius: Optional[float] = None, name: Optional[str] = None,
):
    shp = slide.shapes.add_shape(shp_type, Inches(x), Inches(y), Inches(w), Inches(h))
    if radius is not None and len(shp.adjustments) > 0:
        shp.adjustments[0] = radius
    if fill is None:
        shp.fill.background()
    else:
        shp.fill.solid()
        shp.fill.fore_color.rgb = fill
    if border is None or border_pt <= 0:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = border
        shp.line.width = Pt(border_pt)
    if name:
        shp.name = name
    return shp


def add_rect(slide, x: float, y: float, w: float, h: float, *, fill=C_WHITE, border=C_BORDER, border_pt=1.0, radius=0.04, name=None):
    st = MSO_SHAPE.ROUNDED_RECTANGLE if radius > 0 else MSO_SHAPE.RECTANGLE
    return add_shape(slide, st, x, y, w, h, fill=fill, border=border, border_pt=border_pt, radius=(radius if radius > 0 else None), name=name)


def add_line(slide, x1: float, y1: float, x2: float, y2: float, *, color: RGBColor = C_BORDER, width_pt: float = 1.0):
    conn = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    conn.line.color.rgb = color
    conn.line.width = Pt(width_pt)
    return conn


def add_polyline(slide, pts: Sequence[Tuple[float, float]], *, color: RGBColor, width_pt: float = 2.4, close: bool = False, fill: Optional[RGBColor] = None):
    fb = slide.shapes.build_freeform(Inches(pts[0][0]), Inches(pts[0][1]))
    fb.add_line_segments([(Inches(px), Inches(py)) for px, py in pts[1:]], close=close)
    shp = fb.convert_to_shape()
    if fill is None:
        shp.fill.background()
    else:
        shp.fill.solid()
        shp.fill.fore_color.rgb = fill
    shp.line.color.rgb = color
    shp.line.width = Pt(width_pt)
    return shp


def add_textbox(
    slide, x: float, y: float, w: float, h: float,
    lines: Sequence[Tuple[str, float, RGBColor, bool]], *,
    align: PP_ALIGN = PP_ALIGN.LEFT, anchor: MSO_ANCHOR = MSO_ANCHOR.TOP,
    line_spacing: float = 1.22, space_after_pt: float = 2.5, name: Optional[str] = None,
):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = tf.margin_right = Inches(0.03)
    tf.margin_top = tf.margin_bottom = Inches(0.02)
    for i, (txt, sz, col, bld) in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = line_spacing
        p.space_after = Pt(space_after_pt if i < len(lines) - 1 else 0)
        r = p.add_run()
        r.text = txt
        set_run_font(r, sz, col, bold=bld)
    return tb


# ==============================================================================
# Moving Vector Icon Factory (`图标要能动` — Returns AnimActions!)
# ==============================================================================
def add_moving_icon(
    slide, kind: str, cx: float, cy: float, size: float = 0.44,
    accent: RGBColor = C_BLUE, base_delay: int = 0, dark: bool = False,
) -> List[AnimAction]:
    """Draws a multi-shape custom vector engineering icon centered at (cx, cy)
    and returns synchronized entrance + continuous/active motion AnimActions!"""
    acts: List[AnimAction] = []
    r = size / 2.0
    bg_c = C_DARK_CARD if dark else C_WHITE

    if kind == "gear":
        # Rotating C++20 engine gear + core hub
        disc = add_shape(slide, MSO_SHAPE.OVAL, cx - r, cy - r, size, size, fill=bg_c, border=accent, border_pt=1.1)
        gear = add_shape(slide, MSO_SHAPE.GEAR_6, cx - r * 0.76, cy - r * 0.76, size * 0.76, size * 0.76, fill=accent, border=None)
        hub = add_shape(slide, MSO_SHAPE.OVAL, cx - r * 0.26, cy - r * 0.26, size * 0.26, size * 0.26, fill=bg_c, border=None)
        acts.extend([
            AnimAction(disc.shape_id, "pop_in", base_delay, 260, False),
            AnimAction(gear.shape_id, "fade", base_delay + 40, 220, False),
            AnimAction(hub.shape_id, "fade", base_delay + 60, 200, False),
            AnimAction(gear.shape_id, "rot_360", base_delay + 120, 1250, False),
        ])

    elif kind == "tin_zero":
        # Triangle mesh + 3 vertex nodes + sweeping red zero-line!
        pad = add_rect(slide, cx - r, cy - r, size, size, fill=bg_c, border=accent, border_pt=1.1, radius=0.22)
        tri = add_shape(slide, MSO_SHAPE.ISOSCELES_TRIANGLE, cx - r * 0.68, cy - r * 0.62, size * 0.68, size * 0.64, fill=C_SOFT_BLUE, border=C_NAVY, border_pt=1.3)
        zline = add_rect(slide, cx - r * 0.58, cy + r * 0.02, size * 0.58, 0.036, fill=C_RED, border=None, radius=0.4)
        n1 = add_shape(slide, MSO_SHAPE.OVAL, cx - 0.035, cy - r * 0.68, 0.07, 0.07, fill=C_BLUE, border=None)
        n2 = add_shape(slide, MSO_SHAPE.OVAL, cx - r * 0.72, cy + r * 0.52, 0.07, 0.07, fill=C_RED, border=None)
        n3 = add_shape(slide, MSO_SHAPE.OVAL, cx + r * 0.56, cy + r * 0.52, 0.07, 0.07, fill=C_RED, border=None)
        acts.extend([
            AnimAction(pad.shape_id, "fade", base_delay, 220, False),
            AnimAction(tri.shape_id, "pop_in", base_delay + 60, 280, False),
            AnimAction(n1.shape_id, "pop_in", base_delay + 120, 220, False),
            AnimAction(n2.shape_id, "pop_in", base_delay + 170, 220, False),
            AnimAction(n3.shape_id, "pop_in", base_delay + 220, 220, False),
            AnimAction(zline.shape_id, "wipe_right", base_delay + 260, 380, False),
            AnimAction(zline.shape_id, "pulse_2x", base_delay + 650, 320, False),
        ])

    elif kind == "radar":
        # GNSS RTK receiver mast + 2 pulsing concentric signal rings!
        outer = add_shape(slide, MSO_SHAPE.OVAL, cx - r, cy - r, size, size, fill=None, border=accent, border_pt=1.2)
        mid = add_shape(slide, MSO_SHAPE.OVAL, cx - r * 0.64, cy - r * 0.64, size * 0.64, size * 0.64, fill=None, border=C_CYAN, border_pt=1.3)
        core = add_shape(slide, MSO_SHAPE.OVAL, cx - r * 0.25, cy - r * 0.25, size * 0.25, size * 0.25, fill=accent, border=None)
        acts.extend([
            AnimAction(core.shape_id, "pop_in", base_delay, 240, False),
            AnimAction(mid.shape_id, "fade", base_delay + 80, 240, False),
            AnimAction(outer.shape_id, "fade", base_delay + 160, 240, False),
            AnimAction(mid.shape_id, "pulse_2x", base_delay + 220, 340, False),
            AnimAction(outer.shape_id, "pulse_2x", base_delay + 380, 340, False),
        ])

    elif kind == "datum_align":
        # Reference datum bar + shifted 2021 datum bar physically gliding upward into alignment!
        pad = add_rect(slide, cx - r, cy - r, size, size, fill=bg_c, border=accent, border_pt=1.1, radius=0.22)
        ref_b = add_rect(slide, cx - r * 0.66, cy - 0.055, size * 0.66, 0.042, fill=C_NAVY, border=None, radius=0.3)
        mov_b = add_rect(slide, cx - r * 0.66, cy + 0.025, size * 0.66, 0.042, fill=C_TEAL, border=None, radius=0.3)
        acts.extend([
            AnimAction(pad.shape_id, "fade", base_delay, 220, False),
            AnimAction(ref_b.shape_id, "wipe_right", base_delay + 60, 300, False),
            AnimAction(mov_b.shape_id, "fade", base_delay + 120, 250, False),
            AnimAction(mov_b.shape_id, "slide_up_lock", base_delay + 240, 620, False),
        ])

    elif kind == "lidar":
        # Airborne LiDAR scanner + sweeping vertical laser beam!
        pad = add_rect(slide, cx - r, cy - r, size, size, fill=bg_c, border=accent, border_pt=1.1, radius=0.22)
        uav = add_shape(slide, MSO_SHAPE.DIAMOND, cx - r * 0.48, cy - r * 0.68, size * 0.48, size * 0.30, fill=accent, border=None)
        beam = add_shape(slide, MSO_SHAPE.ISOSCELES_TRIANGLE, cx - r * 0.45, cy - r * 0.32, size * 0.45, size * 0.85, fill=C_CYAN, border=None)
        acts.extend([
            AnimAction(pad.shape_id, "fade", base_delay, 220, False),
            AnimAction(uav.shape_id, "pop_in", base_delay + 60, 260, False),
            AnimAction(beam.shape_id, "fade", base_delay + 120, 260, False),
            AnimAction(beam.shape_id, "sweep_x", base_delay + 220, 520, False),
        ])

    elif kind == "target":
        # Rotating target lock-on ring + center bullseye
        ring = add_shape(slide, MSO_SHAPE.DONUT, cx - r * 0.85, cy - r * 0.85, size * 0.85, size * 0.85, fill=accent, border=None)
        dot = add_shape(slide, MSO_SHAPE.OVAL, cx - r * 0.24, cy - r * 0.24, size * 0.24, size * 0.24, fill=C_RED, border=None)
        acts.extend([
            AnimAction(ring.shape_id, "fade", base_delay, 250, False),
            AnimAction(dot.shape_id, "pop_in", base_delay + 100, 240, False),
            AnimAction(ring.shape_id, "rot_180", base_delay + 160, 950, False),
            AnimAction(dot.shape_id, "pulse_2x", base_delay + 300, 300, False),
        ])

    else:  # "alert"
        pad = add_shape(slide, MSO_SHAPE.DIAMOND, cx - r * 0.88, cy - r * 0.88, size * 0.88, size * 0.88, fill=accent, border=None)
        dot = add_shape(slide, MSO_SHAPE.OVAL, cx - r * 0.22, cy - r * 0.22, size * 0.22, size * 0.22, fill=C_WHITE, border=None)
        acts.extend([
            AnimAction(pad.shape_id, "pop_in", base_delay, 260, False),
            AnimAction(dot.shape_id, "fade", base_delay + 80, 200, False),
            AnimAction(pad.shape_id, "pulse_2x", base_delay + 200, 320, False),
        ])
    return acts


# ==============================================================================
# Card & Chrome Helpers (Integrated with Moving Vector Icons!)
# ==============================================================================
def add_card(
    slide, x: float, y: float, w: float, h: float, *,
    title: str, bullets: Sequence[str], accent: RGBColor = C_BLUE,
    fill: RGBColor = C_WHITE, border: RGBColor = C_BORDER,
    title_size: float = 13.5, body_size: float = 10.8,
    title_color: Optional[RGBColor] = None, body_color: RGBColor = C_SLATE,
    badge: Optional[str] = None, icon_kind: Optional[str] = None,
    icon_delay: int = 0, dark: bool = False, name: Optional[str] = None,
) -> Tuple[object, List[AnimAction]]:
    card = add_rect(slide, x, y, w, h, fill=fill, border=border, border_pt=1.15, radius=0.045, name=name)
    tf = card.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.TOP
    tf.margin_left = Inches(0.18)
    tf.margin_right = Inches(0.56 if icon_kind else 0.14)
    tf.margin_top = Inches(0.11)
    tf.margin_bottom = Inches(0.08)

    p0 = tf.paragraphs[0]
    p0.alignment = PP_ALIGN.LEFT
    p0.line_spacing = 1.16
    p0.space_after = Pt(4.5 if bullets else 0.0)
    if badge:
        rb = p0.add_run()
        rb.text = f"【{badge}】 "
        set_run_font(rb, title_size - 0.5, accent, bold=True)
    rt = p0.add_run()
    rt.text = title
    set_run_font(rt, title_size, title_color or (C_WHITE if dark else C_INK), bold=True)

    for idx, btxt in enumerate(bullets):
        p = tf.add_paragraph()
        p.alignment = PP_ALIGN.LEFT
        p.line_spacing = 1.22
        p.space_after = Pt(2.6 if idx < len(bullets) - 1 else 0.0)
        r = p.add_run()
        r.text = btxt
        set_run_font(r, body_size, body_color, bold=False)

    add_rect(slide, x + 0.01, y + 0.10, 0.055, max(0.20, h - 0.20), fill=accent, border=None, radius=0.3)

    acts = [AnimAction(card.shape_id, "float_up", icon_delay, 430)]
    if icon_kind:
        acts.extend(add_moving_icon(slide, icon_kind, x + w - 0.30, y + 0.28, size=0.38, accent=accent, base_delay=icon_delay + 120, dark=dark))
    return card, acts


def add_kpi_card(
    slide, x: float, y: float, w: float, h: float, *,
    number: str, label: str, sub: str = "", accent: RGBColor = C_BLUE,
    fill: RGBColor = C_WHITE, border: Optional[RGBColor] = None,
    num_size: float = 20.0, dark: bool = False, name: Optional[str] = None,
):
    card = add_rect(slide, x, y, w, h, fill=fill, border=border or accent, border_pt=1.25, radius=0.055, name=name)
    tf = card.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = tf.margin_right = Inches(0.10)
    tf.margin_top = tf.margin_bottom = Inches(0.05)

    p0 = tf.paragraphs[0]
    p0.alignment = PP_ALIGN.CENTER
    p0.line_spacing = 1.08
    p0.space_after = Pt(2.0)
    r0 = p0.add_run()
    r0.text = number
    set_run_font(r0, num_size, accent, bold=True)

    p1 = tf.add_paragraph()
    p1.alignment = PP_ALIGN.CENTER
    p1.line_spacing = 1.15
    p1.space_after = Pt(1.5 if sub else 0)
    r1 = p1.add_run()
    r1.text = label
    set_run_font(r1, 11.2, C_WHITE if dark else C_INK, bold=True)

    if sub:
        p2 = tf.add_paragraph()
        p2.alignment = PP_ALIGN.CENTER
        p2.line_spacing = 1.14
        r2 = p2.add_run()
        r2.text = sub
        set_run_font(r2, 9.6, RGBColor(0xCB, 0xD5, 0xE1) if dark else C_SLATE)
    return card


def add_pic_contained(
    slide, img_path: Path, x: float, y: float, max_w: float, max_h: float, *,
    frame_fill: Optional[RGBColor] = C_WHITE, frame_border: Optional[RGBColor] = C_BORDER, pad: float = 0.07,
):
    from PIL import Image
    with Image.open(img_path) as im:
        pw, ph = im.size
    frame = add_rect(slide, x, y, max_w, max_h, fill=frame_fill, border=frame_border, border_pt=1.0, radius=0.03) if (frame_fill or frame_border) else None
    aw, ah = max_w - 2 * pad, max_h - 2 * pad
    asp = pw / ph
    if aw / ah > asp:
        h, w = ah, ah * asp
    else:
        w, h = aw, aw / asp
    pic = slide.shapes.add_picture(str(img_path), Inches(x + (max_w - w) / 2), Inches(y + (max_h - h) / 2), width=Inches(w), height=Inches(h))
    return pic, frame


def add_slide_chrome(
    slide, slide_no: int, total_slides: int, section_tag: str, title: str, subtitle: str = "", *,
    dark: bool = False, header_icon: str = "gear",
) -> List[AnimAction]:
    set_slide_bg(slide, C_DARK_BG if dark else C_LIGHT_BG)
    add_rect(slide, 0.0, 0.0, SLIDE_W, 0.055, fill=C_CYAN if dark else C_NAVY, border=None, radius=0)

    pill = add_rect(
        slide, 0.48, 0.20, 2.32, 0.30,
        fill=RGBColor(0x17, 0x36, 0x5D) if dark else C_NAVY,
        border=C_CYAN if dark else None, border_pt=0.8 if dark else 0, radius=0.25,
    )
    ptf = pill.text_frame
    ptf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = ptf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = section_tag
    set_run_font(r, 10.5, C_GOLD if dark else C_WHITE, bold=True)

    t_sz = 19.8 if len(title) >= 26 else 21.0
    t_lines = [(title, t_sz, C_WHITE if dark else C_INK, True)]
    if subtitle:
        s_sz = 10.2 if len(subtitle) >= 48 else 10.8
        t_lines.append((subtitle, s_sz, RGBColor(0x94, 0xA3, 0xB8) if dark else C_SLATE, False))
    tb = add_textbox(slide, 2.92, 0.15 if subtitle else 0.19, 9.30, 0.78, t_lines, line_spacing=1.14, space_after_pt=1.8)

    # Active animated header icon on top-right of every slide!
    ic_acts = add_moving_icon(slide, header_icon, 12.58, 0.48, size=0.44, accent=(C_CYAN if dark else C_BLUE), base_delay=60, dark=dark)

    add_rect(slide, 0.48, 0.98, 12.37, 0.015, fill=C_DARK_BORDER if dark else C_BORDER, border=None, radius=0)

    prog_y = 7.18
    add_rect(slide, 0.48, prog_y, 12.37, 0.04, fill=C_DARK_CARD if dark else C_GRID, border=None, radius=0)
    add_rect(slide, 0.48, prog_y, 12.37 * (slide_no / total_slides), 0.04, fill=C_CYAN if dark else C_BLUE, border=None, radius=0)

    foot_col = RGBColor(0x94, 0xA3, 0xB8) if dark else C_MUTED
    add_textbox(slide, 0.48, 7.23, 9.2, 0.24, [("安徽铁建工程有限公司  |  高铁两期土方约束 TIN 软件应用与精度分析（加州高铁 CP1 全同源实证）  |  蒋志伟、李邵岩", 9.0, foot_col, False)])
    add_textbox(slide, 11.45, 7.23, 1.40, 0.24, [(f"{slide_no:02d} / {total_slides:02d}", 9.8, C_GOLD if dark else C_NAVY, True)], align=PP_ALIGN.RIGHT)

    return [AnimAction(pill.shape_id, "fade", 0, 320), AnimAction(tb.shape_id, "float_right", 60, 400)] + ic_acts


# ==============================================================================
# Live-Animated Native Vector Chart Engine (`图表要能动`!)
# ==============================================================================
def draw_animated_bar_chart(
    slide, x: float, y: float, w: float, h: float, *,
    title: str, y_label: str, categories: Sequence[str],
    series: Sequence[Tuple[str, Sequence[float], RGBColor]],
    y_max: float, y_ticks: Sequence[float],
    val_fmt: str = "{:.1f}", base_delay: int = 0,
) -> List[AnimAction]:
    """Draws a crisp 100% vector grouped bar chart and returns AnimActions where
    every individual bar grows upward sequentially from the baseline (`wipe_up`)!"""
    acts: List[AnimAction] = []
    card = add_rect(slide, x, y, w, h, fill=C_WHITE, border=C_BORDER, border_pt=1.1, radius=0.03)
    acts.append(AnimAction(card.shape_id, "fade", base_delay, 320, False))

    add_textbox(slide, x + 0.16, y + 0.08, w - 0.32, 0.32, [(title, 12.2, C_INK, True)], align=PP_ALIGN.CENTER)

    # Legend strip at top
    n_ser = len(series)
    leg_w = min(2.75, (w - 0.50) / max(n_ser, 1))
    lx0 = x + (w - n_ser * leg_w) / 2.0
    for s_i, (sname, _, scol) in enumerate(series):
        lx = lx0 + s_i * leg_w
        add_rect(slide, lx, y + 0.41, 0.18, 0.11, fill=scol, border=C_INK, border_pt=0.5, radius=0.1)
        add_textbox(slide, lx + 0.21, y + 0.36, leg_w - 0.22, 0.22, [(sname, 8.8, C_INK, True)])

    # Plot box (extra top margin so y_label sits cleanly below legend)
    px0, py0 = x + 0.68, y + 0.86
    pw, ph = w - 0.88, h - 1.48
    by_base = py0 + ph

    # Gridlines & Y ticks
    for yv in y_ticks:
        gy = by_base - (yv / y_max) * ph
        add_line(slide, px0, gy, px0 + pw, gy, color=(C_INK if yv == 0 else C_GRID), width_pt=(1.1 if yv == 0 else 0.7))
        lbl = f"{yv:.0f}" if yv == int(yv) else f"{yv:.1f}"
        add_textbox(slide, x + 0.18, gy - 0.11, 0.46, 0.22, [(lbl, 8.8, C_SLATE, False)], align=PP_ALIGN.RIGHT)
    add_line(slide, px0, py0, px0, by_base, color=C_INK, width_pt=1.1)
    add_textbox(slide, x + 0.06, py0 - 0.23, 2.00, 0.20, [(y_label, 8.5, C_SLATE, True)])

    # Bars & X categories
    n_cat = len(categories)
    grp_w = pw / n_cat
    bar_w = min(0.32, (grp_w * 0.74) / n_ser)
    tot_bw = n_ser * bar_w

    step_delay = base_delay + 180
    for c_i, cat in enumerate(categories):
        cx_g = px0 + (c_i + 0.5) * grp_w
        add_textbox(slide, cx_g - grp_w * 0.49, by_base + 0.05, grp_w * 0.98, 0.54, [(cat, 8.5, C_INK, True)], align=PP_ALIGN.CENTER, line_spacing=1.12)
        bx_start = cx_g - tot_bw / 2.0
        for s_i, (_, svals, scol) in enumerate(series):
            val = float(svals[c_i])
            bh = max(0.025, min(1.0, val / y_max) * ph)
            bx = bx_start + s_i * bar_w
            by = by_base - bh
            bar_shp = add_rect(slide, bx, by, bar_w * 0.90, bh, fill=scol, border=C_INK, border_pt=0.55, radius=0.0)
            if val_fmt == "auto_res":
                v_str = f"{val:.3f}" if val < 0.5 else f"{val:.2f}"
            else:
                v_str = val_fmt.format(val)
            v_tb = add_textbox(slide, bx - 0.12, max(py0 - 0.19, by - 0.22), bar_w * 0.90 + 0.24, 0.20, [(v_str, 7.6, scol, True)], align=PP_ALIGN.CENTER)
            acts.append(AnimAction(bar_shp.shape_id, "wipe_up", step_delay, 380, False))
            acts.append(AnimAction(v_tb.shape_id, "fade", step_delay + 150, 240))
            step_delay += 48
    return acts


def draw_animated_line_chart(
    slide, x: float, y: float, w: float, h: float, *,
    title: str, x_label: str, y_label: str,
    x_ticks: Sequence[Tuple[float, str]],
    y_ticks: Sequence[Tuple[float, str]],
    x_range: Tuple[float, float],
    y_range: Tuple[float, float],
    curves: Sequence[Tuple[str, Sequence[Tuple[float, float]], RGBColor, str]],
    log_x: bool = False, log_y: bool = False, invert_x: bool = False,
    hlines: Sequence[Tuple[float, str, RGBColor]] = (),
    callout: Optional[Tuple[float, float, str, RGBColor]] = None,
    base_delay: int = 0,
) -> List[AnimAction]:
    """Draws a crisp 100% vector multi-curve line chart (linear or log-log!) and
    returns AnimActions where each curve wipes smoothly left-to-right (`wipe_right`)
    while its data markers pop in sequentially along the trajectory!"""
    acts: List[AnimAction] = []
    card = add_rect(slide, x, y, w, h, fill=C_WHITE, border=C_BORDER, border_pt=1.1, radius=0.03)
    acts.append(AnimAction(card.shape_id, "fade", base_delay, 320, False))
    add_textbox(slide, x + 0.14, y + 0.08, w - 0.28, 0.30, [(title, 12.0, C_INK, True)], align=PP_ALIGN.CENTER)

    # Legend grid (up to 2 rows x 3 cols)
    n_c = len(curves)
    ncols = min(3, n_c) if w > 6.5 else min(2, n_c)
    nrows = math.ceil(n_c / ncols)
    leg_h = 0.21 * nrows
    col_w = (w - 0.44) / ncols
    for i, (cname, _, ccol, _) in enumerate(curves):
        r_i, c_i = divmod(i, ncols)
        lx = x + 0.24 + c_i * col_w
        ly = y + 0.37 + r_i * 0.21
        add_rect(slide, lx, ly + 0.06, 0.18, 0.04, fill=ccol, border=None, radius=0)
        add_shape(slide, MSO_SHAPE.OVAL, lx + 0.055, ly + 0.035, 0.07, 0.07, fill=ccol, border=None)
        add_textbox(slide, lx + 0.20, ly, col_w - 0.21, 0.20, [(cname, 8.0, C_INK, True)])

    px0, py0 = x + 0.68, y + 0.64 + leg_h
    pw, ph = w - 0.90, h - (1.24 + leg_h)
    by_base = py0 + ph

    def tx(xv: float) -> float:
        v = math.log10(xv) if log_x else xv
        a = math.log10(x_range[0]) if log_x else x_range[0]
        b = math.log10(x_range[1]) if log_x else x_range[1]
        u = (v - a) / (b - a)
        if invert_x:
            u = 1.0 - u
        return px0 + max(0.0, min(1.0, u)) * pw

    def ty(yv: float) -> float:
        v = math.log10(max(yv, 1e-9)) if log_y else yv
        a = math.log10(y_range[0]) if log_y else y_range[0]
        b = math.log10(y_range[1]) if log_y else y_range[1]
        u = (v - a) / (b - a)
        return by_base - max(0.0, min(1.0, u)) * ph

    for yv, ylbl in y_ticks:
        gy = ty(yv)
        add_line(slide, px0, gy, px0 + pw, gy, color=C_GRID, width_pt=0.7)
        add_textbox(slide, x + 0.10, gy - 0.11, 0.54, 0.22, [(ylbl, 8.4, C_SLATE, False)], align=PP_ALIGN.RIGHT)
    for xv, xlbl in x_ticks:
        gx = tx(xv)
        add_line(slide, gx, py0, gx, by_base, color=C_GRID, width_pt=0.6)
        add_textbox(slide, gx - 0.38, by_base + 0.04, 0.76, 0.36, [(xlbl, 8.0, C_INK, False)], align=PP_ALIGN.CENTER, line_spacing=1.08)

    add_line(slide, px0, py0, px0, by_base, color=C_INK, width_pt=1.1)
    add_line(slide, px0, by_base, px0 + pw, by_base, color=C_INK, width_pt=1.1)
    add_textbox(slide, px0, by_base + 0.36, pw, 0.22, [(x_label, 8.6, C_SLATE, True)], align=PP_ALIGN.CENTER)
    add_textbox(slide, x + 0.06, py0 - 0.22, 2.15, 0.20, [(y_label, 8.3, C_SLATE, True)])

    cur_delay = base_delay + 180
    for hval, hlbl, hcol in hlines:
        hy = ty(hval)
        hl = add_line(slide, px0, hy, px0 + pw, hy, color=hcol, width_pt=1.5)
        htb = add_textbox(slide, px0 + 0.06, hy - 0.21, pw * 0.56, 0.20, [(hlbl, 8.0, hcol, True)], align=PP_ALIGN.LEFT)
        acts.append(AnimAction(hl.shape_id, "wipe_right", cur_delay, 380, False))
        acts.append(AnimAction(htb.shape_id, "fade", cur_delay + 160, 240))
        cur_delay += 120

    for _, pts_data, ccol, mshape in curves:
        s_pts = [(tx(xv), ty(yv)) for xv, yv in pts_data]
        poly = add_polyline(slide, s_pts, color=ccol, width_pt=2.3)
        acts.append(AnimAction(poly.shape_id, "wipe_right", cur_delay, 480, False))
        st = MSO_SHAPE.DIAMOND if mshape == "diamond" else (MSO_SHAPE.RECTANGLE if mshape == "square" else MSO_SHAPE.OVAL)
        ms = 0.095
        for p_i, (sx, sy) in enumerate(s_pts):
            mk = add_shape(slide, st, sx - ms / 2, sy - ms / 2, ms, ms, fill=ccol, border=C_WHITE, border_pt=0.7)
            acts.append(AnimAction(mk.shape_id, "pop_in", cur_delay + 70 * p_i, 220, False))
        cur_delay += 220

    if callout:
        cx_rel, cy_rel, ctxt, ccol = callout
        cbx = px0 + cx_rel * pw
        cby = py0 + cy_rel * ph
        cbox = add_rect(slide, cbx, cby, min(2.55, pw * 0.50), 0.48, fill=C_WHITE, border=ccol, border_pt=1.2, radius=0.08)
        ctf = cbox.text_frame
        ctf.word_wrap = True
        ctf.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = ctf.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        p.line_spacing = 1.15
        r = p.add_run()
        r.text = ctxt
        set_run_font(r, 7.9, ccol, bold=True)
        acts.append(AnimAction(cbox.shape_id, "pop_in", cur_delay + 80, 300))
        acts.append(AnimAction(cbox.shape_id, "pulse", cur_delay + 400, 280))
    return acts


# ==============================================================================
# Build All 16 Slides
# ==============================================================================
def build_presentation() -> Presentation:
    bm = json.loads((CAHSR_DIR / "cahsr_master_benchmark.json").read_text(encoding="utf-8"))
    rw = json.loads((CAHSR_DIR / "cahsr_rework_experiments.json").read_text(encoding="utf-8"))

    prs = Presentation()
    prs.slide_width = Inches(SLIDE_W)
    prs.slide_height = Inches(SLIDE_H)
    blank = prs.slide_layouts[6]
    total = 16

    # --------------------------------------------------------------------------
    # SLIDE 1: Hero Cover with Moving Radar & Rotating Engine Icons
    # --------------------------------------------------------------------------
    s1 = prs.slides.add_slide(blank)
    set_slide_bg(s1, C_DARK_BG)
    add_rect(s1, 0.0, 0.0, SLIDE_W, 0.08, fill=C_CYAN, border=None, radius=0)
    add_rect(s1, 0.0, 7.42, SLIDE_W, 0.08, fill=C_GOLD, border=None, radius=0)

    tag1 = add_rect(s1, 0.62, 0.66, 4.45, 0.38, fill=C_DARK_CARD, border=C_CYAN, border_pt=1.1, radius=0.25)
    tf = tag1.text_frame
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = "铁路工程测量 × 三维地形建模与土方算量 技术汇报"
    set_run_font(r, 11.2, C_CYAN, bold=True)

    ic1_a = add_moving_icon(s1, "radar", 5.45, 0.85, size=0.42, accent=C_CYAN, base_delay=120, dark=True)
    ic1_b = add_moving_icon(s1, "gear", 6.02, 0.85, size=0.42, accent=C_GOLD, base_delay=220, dark=True)

    title1 = add_textbox(
        s1, 0.60, 1.24, 6.20, 2.35,
        [
            ("高铁两期土方约束 TIN", 34.0, C_WHITE, True),
            ("软件应用与精度分析", 34.0, C_GOLD, True),
            ("双端共享 C++20 约束三角网软件 tin-earthwork 研制\n基于美国加州高铁 CP1 实测两期 1 m DEM（65.72 万像元）全同源验证", 13.0, RGBColor(0xCB, 0xD5, 0xE1), False),
        ],
        line_spacing=1.22, space_after_pt=8.0,
    )

    k1 = add_kpi_card(s1, 0.62, 3.98, 1.95, 1.32, number="0.1~0.2 ms", label="桌面端构网耗时", sub="60 万点仅 132.7 ms", accent=C_CYAN, fill=C_DARK_CARD, border=C_DARK_BORDER, num_size=17.5, dark=True)
    k2 = add_kpi_card(s1, 2.70, 3.98, 1.95, 1.32, number="1.30%", label="800 点特征加密 TIN", sub="较均匀点省 50% 外业量", accent=C_GOLD, fill=C_DARK_CARD, border=C_DARK_BORDER, num_size=21.0, dark=True)
    k3 = add_kpi_card(s1, 4.78, 3.98, 1.95, 1.32, number="−80.86 mm", label="29.6 万像元基准配准", sub="避免 +6 880 m³ 偏差", accent=C_EMERALD, fill=C_DARK_CARD, border=C_DARK_BORDER, num_size=18.0, dark=True)

    auth1 = add_rect(s1, 0.62, 5.64, 6.12, 1.16, fill=C_DARK_CARD, border=C_DARK_BORDER, border_pt=1.0, radius=0.05)
    atf = auth1.text_frame
    atf.vertical_anchor = MSO_ANCHOR.MIDDLE
    atf.margin_left = Inches(0.20)
    p0 = atf.paragraphs[0]
    p0.space_after = Pt(4)
    r0 = p0.add_run()
    r0.text = "申报与研发单位：安徽铁建工程有限公司"
    set_run_font(r0, 13.5, C_WHITE, bold=True)
    p1 = atf.add_paragraph()
    r1 = p1.add_run()
    r1.text = "作者：蒋志伟（[职称待确认]）、李邵岩（[职称待确认]）"
    set_run_font(r1, 12.2, C_GOLD, bold=False)

    hero_pic, hero_frame = add_pic_contained(s1, ASSET_DIR / "hero_cover_map.png", 6.95, 0.85, 5.82, 5.96, frame_fill=C_DARK_CARD, frame_border=C_DARK_BORDER, pad=0.10)

    an1 = SlideAnimator(s1)
    an1.set_transition("fade", 700)
    an1.add_beat(
        [AnimAction(tag1.shape_id, "float_right", 0, 380), AnimAction(title1.shape_id, "float_up", 100, 480)]
        + ic1_a + ic1_b
        + [
            AnimAction(hero_frame.shape_id, "fade", 200, 420, False),
            AnimAction(hero_pic.shape_id, "fade", 240, 500, False),
            AnimAction(k1.shape_id, "float_up", 360, 420),
            AnimAction(k2.shape_id, "float_up", 460, 420),
            AnimAction(k3.shape_id, "float_up", 560, 420),
            AnimAction(auth1.shape_id, "float_up", 680, 440),
        ],
        auto_on_enter=True,
    )
    an1.commit()

    # --------------------------------------------------------------------------
    # SLIDE 2: Four Engineering Error Causes (Morph Source -> Slide 3!)
    # --------------------------------------------------------------------------
    s2 = prs.slides.add_slide(blank)
    ch_acts2 = add_slide_chrome(
        s2, 2, total, "01 工程背景与成因",
        "复杂高铁工点两期土方算量分歧的四类误差成因",
        "变宽桥头引道、狭长排水边沟与高填深挖转换区为何不同软件与方法常出现较大算量差异",
        header_icon="target",
    )

    c2_1, a2_1 = add_card(
        s2, 0.48, 1.18, 6.02, 2.25, badge="成因 01", title="非凸收方边界跨接与正交网格锯齿",
        bullets=[
            "• 跨线立交既有铁路通道（46 m 宽凹口）与楔形变宽坡脚呈明显非凸边界；",
            "• 无约束凸包 TIN 产生 +35.74% 超额跨接面积（多计 30 402.8 m²）；",
            "• 未裁剪 5 m / 10 m 外接规则方格网使西引道计算面积多计 12.0% 与 22.7%。",
        ],
        accent=C_RED, icon_kind="target", icon_delay=0, name="!!morph_card_1",
    )
    c2_2, a2_2 = add_card(
        s2, 6.83, 1.18, 6.02, 2.25, badge="成因 02", title="跨零填挖均高抵消与 IDW 重采样平滑",
        bullets=[
            "• 挖填分离 max(±h, 0) 为凸函数，四角均高或单元均高在跨零带引起正负抵消；",
            "• 独立规则方格网须对离散测点执行 IDW 插值，易平滑坡肩与 3~6 m 宽窄排水沟；",
            "• 2~20 m 独立方格网在西引道窄边沟挖方相对误差达 14.39%~66.94%。",
        ],
        accent=C_AMBER, icon_kind="tin_zero", icon_delay=120, name="!!morph_card_2",
    )
    c2_3, a2_3 = add_card(
        s2, 0.48, 3.62, 6.02, 2.25, badge="成因 03", title="跨期垂向基准偏置与空间相关误差放大",
        bullets=[
            "• 区域地面沉降或期次起算水准差异 δ 按面积累积为 ΔV = A·δ 的系统净方偏差；",
            "• 本工点 −80.86 mm 未改正偏移可引入 +6 880 m³（+33.2%）净方系统偏差；",
            "• RTK 空间相关误差（Lc=100 m）使净方标准差较独立白噪声增大 18.8 倍。",
        ],
        accent=C_TEAL, icon_kind="datum_align", icon_delay=240, name="!!morph_card_3",
    )
    c2_4, a2_4 = add_card(
        s2, 6.83, 3.62, 6.02, 2.25, badge="成因 04", title="百万米大坐标浮点舍入与评测口径局限",
        bullets=[
            "• UTM / CGCS2000 百万米级坐标占据双精度逾 20 位尾数，全局鞋带式误判率达 78.6%；",
            "• 既有研究多采用单期地形叠加人工虚拟坡面，缺少真实两期施工变形数据；",
            "• “先构 TIN 再于其上采高算格网”口径掩盖了独立方格网重采样与跨零抵消偏差。",
        ],
        accent=C_BLUE, icon_kind="gear", icon_delay=360, name="!!morph_card_4",
    )

    bar2, ab2 = add_card(
        s2, 0.48, 6.06, 12.37, 0.92, badge="本文设计准则",
        title="全部试验统一基于加州高铁 CP1 同一工点两期 1 m 实测 DEM（65.72 万像元）同源开展，消除多数据集拼凑与同面采高偏差",
        bullets=[], accent=C_NAVY, fill=C_SOFT_BLUE, border=C_BLUE, title_size=12.6,
    )

    an2 = SlideAnimator(s2)
    an2.set_transition("fade", 650)
    an2.add_beat(ch_acts2, auto_on_enter=True)
    an2.add_beat(a2_1 + a2_2 + a2_3 + a2_4)
    an2.add_beat(ab2)
    an2.commit()

    # --------------------------------------------------------------------------
    # SLIDE 3: 4 Error Causes -> 3 Software Modules (MORPH TARGET!)
    # --------------------------------------------------------------------------
    s3 = prs.slides.add_slide(blank)
    add_slide_chrome(
        s3, 3, total, "01 架构映射设计",
        "两期土方四类误差成因与 tin-earthwork 三大模块对应关系",
        "左列四类误差成因平滑收敛 → 驱动共享 C++20 内核三大功能模块 → 输出四项现场收方成果",
        header_icon="gear",
    )

    add_textbox(s3, 0.48, 1.08, 3.10, 0.32, [("① 四类误差成因", 11.2, C_RED, True)], align=PP_ALIGN.CENTER)
    add_textbox(s3, 3.85, 1.08, 5.85, 0.32, [("② 共享 C++20 内核三大核心模块", 11.2, C_NAVY, True)], align=PP_ALIGN.CENTER)
    add_textbox(s3, 9.98, 1.08, 2.87, 0.32, [("③ 现场收方成果", 11.2, C_TEAL, True)], align=PP_ALIGN.CENTER)

    for i, (mn, mt, mb, mac, mfc) in enumerate([
        ("!!morph_card_1", "源 1：非凸边界失真", ["凸包越界 / 方格斜边锯齿"], C_RED, C_SOFT_RED),
        ("!!morph_card_2", "源 2：跨零与重采样偏差", ["四角均高抵消 / IDW 平滑窄沟"], C_AMBER, C_SOFT_AMBER),
        ("!!morph_card_3", "源 3：跨期基准与相关误差", ["A·δ 系统偏置 / 相关噪声放大"], C_TEAL, C_SOFT_TEAL),
        ("!!morph_card_4", "源 4：大坐标浮点舍入", ["百万米坐标 >20 位尾数受占"], C_BLUE, C_SOFT_BLUE),
    ]):
        add_card(s3, 0.48, 1.46 + i * 1.40, 3.10, 1.24, title=mt, bullets=mb, accent=mac, fill=mfc, border=mac, title_size=12.5, body_size=10.5, name=mn)

    _, ach1 = add_card(
        s3, 3.85, 1.46, 5.85, 1.74, badge="模块 1", title="稳健构网与零填挖线解析算量",
        bullets=[
            "• 包围盒归一化 + BRIO & Hilbert 构网（60 万实测点 132.7 ms，快 44.6×）",
            "• 快滤 → 106-bit 双双精度 FMA → 定长数组 Shewchuk 展开（1.2 万组无误判）",
            "• 凸耳严格内点奇偶射线凹边界裁剪 + 跨零单元沿边截距解析剖分",
        ],
        accent=C_NAVY, border=C_NAVY, title_size=12.8, body_size=10.1, icon_kind="tin_zero", icon_delay=80,
    )
    _, ach2 = add_card(
        s3, 3.85, 3.34, 5.85, 1.74, badge="模块 2", title="两期稳定地物基准配准与误差传递评估",
        bullets=[
            "• 外围稳定地物中位数基准配准（检出并改正 −80.86 mm 偏置，抑制 A·δ 偏差）",
            "• 指数核空间相关 RTK 协方差蒙特卡洛传递分析（量化 Lc=20~100 m 标准差）",
            "• 同图内置 2~20 m 方格网与横断面交叉复核接口，支持分地貌区差异定位",
        ],
        accent=C_TEAL, border=C_TEAL, title_size=12.8, body_size=10.1, icon_kind="datum_align", icon_delay=220,
    )
    _, ach3 = add_card(
        s3, 3.85, 5.22, 5.85, 1.74, badge="模块 3", title="坡肩沟底特征加密与机载点云容差抽稀",
        bullets=[
            "• 坡肩沟底高残差优先布点引导：800 内点达 1.30% 精度（省约 50% 外业测点）",
            "• 分批贪心容差抽稀：20 万点保留 3.2%~15.5%，最大残差 ≤ τ（低 18~50×）",
            "• 双端共享静态库（Metal/D3D11 桌面工作站 + CLI 批处理），双端差 ≤3.1×10⁻⁷ m³",
        ],
        accent=C_RED, border=C_RED, title_size=12.8, body_size=10.1, icon_kind="lidar", icon_delay=360,
    )

    d_acts = []
    for i, (dt, db, dac) in enumerate([
        ("两期土方收方计算书", ["挖 V+ / 填 V− / 净方 S", "面积差 <10⁻¹⁰ m² & 明细表"], C_NAVY),
        ("基准配准与误差报告", ["稳定区偏置 δ_datum 诊断", "空间相关标准差评定"], C_TEAL),
        ("特征加密补测坐标表", ["坡肩沟底优先点 (E, N, 估Z)", "减少约半数外业采点"], C_RED),
        ("CAD / BIM 标准成果", ["R12 DXF 三角网与零线图", "南方 CASS DAT / LandXML"], C_BLUE),
    ]):
        _, da = add_card(s3, 9.98, 1.46 + i * 1.40, 2.87, 1.24, title=dt, bullets=db, accent=dac, title_size=12.2, body_size=10.2, icon_delay=i * 100)
        d_acts.extend(da)

    an3 = SlideAnimator(s3)
    an3.set_transition("morph", 900)
    an3.add_beat(ach1 + ach2 + ach3, auto_on_enter=True)
    an3.add_beat(d_acts)
    an3.commit()

    # --------------------------------------------------------------------------
    # SLIDE 4: Dual-End C++20 Software Architecture
    # --------------------------------------------------------------------------
    s4 = prs.slides.add_slide(blank)
    ch_acts4 = add_slide_chrome(
        s4, 4, total, "02 软件总体架构",
        "tin-earthwork 跨平台 C++20 双端共享内核架构",
        "共享零重依赖 C++20 静态库 + 南方 CASS 风格硬件加速桌面工作站 + 大体量点云命令行端",
        header_icon="gear",
    )

    _, ain = add_card(
        s4, 0.48, 1.20, 2.75, 4.46, badge="输入层", title="多源测绘数据直读",
        bullets=[
            "• RTK 手簿 CSV / Excel",
            "• 南方 CASS 标准 DAT 点表",
            "• 无人机/机载 LAS 裸地点云",
            "• AutoCAD R12/2000 DXF 边界",
            "• .tinproj.json 工程快照",
            "• 自动排查重号点、界外点与多边形边界自交",
        ],
        accent=C_BLUE, icon_kind="radar", icon_delay=0,
    )
    _, acore = add_card(
        s4, 3.48, 1.20, 5.15, 4.46, badge="核心层", title="共享 C++20 内核（libtin_earthwork_core）",
        bullets=[
            "1. 高速构网：包围盒归一化 + Hilbert 空间填充曲线分桶 + BRIO 偏置随机插入，提高缓存命中率；",
            "2. 三级精确谓词：orient2d 与四次 incircle 自适应升级，避免百万米级大坐标浮点舍入误判；",
            "3. 凹边界裁剪：简单多边形凸耳严格内点构造 + 奇偶射线裁剪 + 刚性特征线嵌入；",
            "4. 两期对比与归约：compare 两期配准模式 + Neumaier 补偿分块多线程确定性求和。",
        ],
        accent=C_NAVY, fill=C_SOFT_BLUE, border=C_NAVY, icon_kind="gear", icon_delay=140,
    )
    _, agui = add_card(
        s4, 8.88, 1.20, 3.97, 2.13, badge="桌面端", title="tin_earthwork_cass 工作站",
        bullets=[
            "• macOS (Metal) & Windows (D3D11) 硬件渲染",
            "• 四步作业导航 + CAD 命令行（F5 / LIGHT / 3D / GRID / PROFILE / UNCERT）",
            "• 八级深度直方图与逐三角形点击定位",
        ],
        accent=C_TEAL, body_size=10.5, icon_kind="tin_zero", icon_delay=280,
    )
    _, acli = add_card(
        s4, 8.88, 3.53, 3.97, 2.13, badge="批处理端", title="tin_earthwork_cli 命令行端",
        bullets=[
            "• 链接同一 C++20 静态库，结果与桌面端一致",
            "• 60 万实测激光雷达点 0.13 s 构网，支撑自动化精度复核与蒙特卡洛误差分析",
            "• 批量导出 DXF / LandXML / JSON 报告",
        ],
        accent=C_RED, body_size=10.5, icon_kind="lidar", icon_delay=400,
    )
    ver_bar = add_kpi_card(
        s4, 0.48, 5.86, 12.37, 1.10,
        number="C++20 内核 vs Python 双精度参考实现：挖填方量差值 ≤ 3.1×10⁻⁷ m³（相对差异 < 2.6×10⁻⁹%）",
        label="加州高铁 CP1 双工况核验：计算面积与多边形边界理论面积差值 < 4.4×10⁻¹¹ m²，60 万点 4 线程并行归约仅 28.05 ms",
        accent=C_TEAL, fill=C_SOFT_TEAL, border=C_TEAL, num_size=16.5,
    )

    an4 = SlideAnimator(s4)
    an4.set_transition("fade", 650)
    an4.add_beat(ch_acts4, auto_on_enter=True)
    an4.add_beat(ain + acore + agui + acli)
    an4.add_beat([AnimAction(ver_bar.shape_id, "float_up", 0, 440), AnimAction(ver_bar.shape_id, "pulse", 480, 280)])
    an4.commit()

    # --------------------------------------------------------------------------
    # SLIDE 5: Core Math I — 3-Stage Adaptive Exact Predicates (with Rotating Gears!)
    # --------------------------------------------------------------------------
    s5 = prs.slides.add_slide(blank)
    ch_acts5 = add_slide_chrome(
        s5, 5, total, "03 核心计算模型（一）",
        "百万米大坐标三级自适应精确几何谓词与非凸边界裁剪",
        "式(1)：抑制 UTM 11N / CGCS2000 大坐标下 IEEE-754 双精度尾数受占引起的定向与外接圆判号误判",
        header_icon="gear",
    )

    _, awhy5 = add_card(
        s5, 0.48, 1.18, 12.37, 1.18, badge="大坐标字长受限",
        title="加州高铁工点 UTM 11N 坐标：E ≈ 2.542×10⁵ m，N ≈ 4.061×10⁶ m（双精度 53 bit 尾数被整数占去逾 20 bit）",
        bullets=[
            "直接计算有向面积行列式 D(a,b,c) = (bx−ax)(cy−ay) − (by−ay)(cx−ax) 或四次空外接圆行列式 incircle(a,b,c,d)，在近共线坡脚点与规则格点处易出现有效位相消。",
        ],
        accent=C_RED, fill=C_SOFT_RED, border=C_RED, icon_kind="alert", icon_delay=0,
    )
    _, ast1 = add_card(
        s5, 0.48, 2.56, 3.92, 2.92, badge="Stage 1", title="包围盒归一化 + 快滤",
        bullets=[
            "• 先按测区包围盒尺度平移缩放至局部无量纲区间 [0, 1]²；",
            "• 计算硬件双精度行列式 D(a,b,c) 并对比动态半静态舍入误差界；",
            "• 处理 >99.9% 常规点集，单次调用平均 1.76~2.03 ns。",
        ],
        accent=C_BLUE, icon_kind="gear", icon_delay=0,
    )
    _, ast2 = add_card(
        s5, 4.70, 2.56, 3.92, 2.92, badge="Stage 2", title="106-bit 双双精度 FMA",
        bullets=[
            "• 当 |D| 落入双精度不确定带时，升级至 Dekker 双双精度（hi + lo）；",
            "• 利用硬件乘加指令 std::fma(a, b, -p) 无损提取乘法舍入尾项；",
            "• 覆盖 orient2d 与四次 incircle_ccw 临界判号。",
        ],
        accent=C_AMBER, icon_kind="gear", icon_delay=160,
    )
    _, ast3 = add_card(
        s5, 8.93, 2.56, 3.92, 2.92, badge="Stage 3", title="定长数组 Shewchuk 展开",
        bullets=[
            "• 针对 < 2⁻¹⁰⁶ 近共线/共圆退化格点，转入冷路径 TIN_NOINLINE_COLD；",
            "• 栈上定长数组执行零消除精确浮点展开与 2ᵏ 防溢缩放；",
            "• 无动态堆内存分配，在 12 000 组测试三元组中误判 0 组。",
        ],
        accent=C_TEAL, fill=C_SOFT_TEAL, border=C_TEAL, icon_kind="target", icon_delay=320,
    )
    _, aclip5 = add_card(
        s5, 0.48, 5.68, 12.37, 1.26, badge="凹多边形裁剪",
        title="凸耳内对角线严格内点构造 + 奇偶射线边界裁剪（有效面积残差 < 10⁻¹⁰ m²）",
        bullets=[
            "依据简单多边形凸耳定理构造必在界内的种子点（避免 C/U 形凹多边形质心落入界外），结合精确谓词守护的射线奇偶法则剔除 46 m 既有铁路跨线通道等凹口外侧的跨接三角形。",
        ],
        accent=C_NAVY, border=C_NAVY, icon_kind="tin_zero", icon_delay=0,
    )

    an5 = SlideAnimator(s5)
    an5.set_transition("fade", 650)
    an5.add_beat(ch_acts5 + awhy5, auto_on_enter=True)
    an5.add_beat(ast1 + ast2 + ast3)
    an5.add_beat(aclip5)
    an5.commit()

    # --------------------------------------------------------------------------
    # SLIDE 6: Core Math II — 100% LIVE VECTOR GEOMETRY THEATER!
    # (Mixed Triangle physically splits along sweeping h=0 zero-line vs 3x3 Snapping Grid!)
    # --------------------------------------------------------------------------
    s6 = prs.slides.add_slide(blank)
    ch_acts6 = add_slide_chrome(
        s6, 6, total, "03 核心计算模型（二）",
        "跨零混合三角形解析剖分与独立规则方格网离散误差对比",
        "式(2)~式(5)：左侧跨零三角形沿 h=0 零线动态分割挖填锥楔体；右侧正交方格网展现跨零均高与斜边锯齿",
        header_icon="tin_zero",
    )

    # Left Vector Stage: Exact Zero-Line Triangle Split!
    stg_l = add_rect(s6, 0.48, 1.16, 3.68, 4.22, fill=C_WHITE, border=C_NAVY, border_pt=1.2, radius=0.03)
    add_textbox(s6, 0.56, 1.22, 3.52, 0.30, [("约束零线 TIN：混合单元动态解析分割", 11.2, C_NAVY, True)], align=PP_ALIGN.CENTER)

    vA = (1.02, 2.02)   # +p (cut > 0)
    vB = (3.72, 2.34)   # -q (fill < 0)
    vC = (1.92, 4.66)   # -r (fill < 0)
    t_ab, t_ac = 3.2 / (3.2 + 2.4), 3.2 / (3.2 + 4.0)
    pAB = (vA[0] + t_ab * (vB[0] - vA[0]), vA[1] + t_ab * (vB[1] - vA[1]))
    pAC = (vA[0] + t_ac * (vC[0] - vA[0]), vA[1] + t_ac * (vC[1] - vA[1]))

    cut_cone = add_polyline(s6, [vA, pAB, pAC], color=C_NAVY, width_pt=1.8, close=True, fill=RGBColor(0xDB, 0xEA, 0xFE))
    fill_wedge = add_polyline(s6, [pAB, vB, vC, pAC], color=C_NAVY, width_pt=1.8, close=True, fill=RGBColor(0xFE, 0xE2, 0xE2))
    zero_seg = add_line(s6, pAC[0] - 0.08, pAC[1] + 0.05, pAB[0] + 0.08, pAB[1] - 0.05, color=C_RED, width_pt=3.2)

    ndA = add_shape(s6, MSO_SHAPE.OVAL, vA[0] - 0.07, vA[1] - 0.07, 0.14, 0.14, fill=C_BLUE, border=C_WHITE, border_pt=1.0)
    ndB = add_shape(s6, MSO_SHAPE.OVAL, vB[0] - 0.07, vB[1] - 0.07, 0.14, 0.14, fill=C_RED, border=C_WHITE, border_pt=1.0)
    ndC = add_shape(s6, MSO_SHAPE.OVAL, vC[0] - 0.07, vC[1] - 0.07, 0.14, 0.14, fill=C_RED, border=C_WHITE, border_pt=1.0)

    lbA = add_textbox(s6, 0.62, 1.62, 1.35, 0.30, [("v₁ (+p>0 挖)", 9.2, C_BLUE, True)])
    lbB = add_textbox(s6, 2.86, 1.92, 1.22, 0.30, [("v₂ (−q<0 填)", 9.2, C_RED, True)])
    lbC = add_textbox(s6, 1.45, 4.74, 1.35, 0.30, [("v₃ (−r<0 填)", 9.2, C_RED, True)])
    lb_cut = add_textbox(s6, 1.38, 2.22, 0.96, 0.32, [("V+ 挖方锥体", 8.8, C_NAVY, True)], align=PP_ALIGN.CENTER)
    lb_fill = add_textbox(s6, 1.88, 3.04, 1.06, 0.42, [("V− 填方楔体\n(V+ − S)", 8.8, C_RED, True)], align=PP_ALIGN.CENTER)
    lb_z = add_rect(s6, 0.64, 4.98, 3.36, 0.32, fill=C_SOFT_RED, border=C_RED, border_pt=0.9, radius=0.15)
    ztf = lb_z.text_frame
    ztf.vertical_anchor = MSO_ANCHOR.MIDDLE
    pz = ztf.paragraphs[0]
    pz.alignment = PP_ALIGN.CENTER
    rz = pz.add_run()
    rz.text = "零填挖截距线 h = 0：t₁=p/(p+q)，t₂=p/(p+r)"
    set_run_font(rz, 8.6, C_RED, bold=True)

    # Center Vector Stage: 3x3 Snapping Independent Regular Grid!
    stg_m = add_rect(s6, 4.34, 1.16, 3.52, 4.22, fill=C_WHITE, border=C_RED, border_pt=1.2, radius=0.03)
    add_textbox(s6, 4.42, 1.22, 3.36, 0.30, [("独立规则方格网：跨零均高与边界锯齿", 11.2, C_RED, True)], align=PP_ALIGN.CENTER)

    g_cells = []
    stair_cells = []
    gx0, gy0, cs = 4.78, 1.82, 0.86
    for gi in range(3):
        for gj in range(3):
            cx_i, cy_j = gx0 + gi * cs, gy0 + gj * cs
            if (gi == 2 and gj in (0, 1)) or (gi == 1 and gj == 0):
                fc, ec, bw = RGBColor(0xFE, 0xD7, 0xAA), C_AMBER, 1.5
                is_stair = True
            elif gi + gj == 2:
                fc, ec, bw = C_SOFT_AMBER, C_AMBER, 1.2
                is_stair = True
            elif gi == 0 and gj >= 1:
                fc, ec, bw = RGBColor(0xDB, 0xEA, 0xFE), C_SLATE, 0.9
                is_stair = False
            else:
                fc, ec, bw = RGBColor(0xFE, 0xE2, 0xE2), C_SLATE, 0.9
                is_stair = False
            c_shp = add_rect(s6, cx_i, cy_j, cs, cs, fill=fc, border=ec, border_pt=bw, radius=0.0)
            g_cells.append(c_shp)
            if is_stair:
                stair_cells.append(c_shp)

    ob_bnd = add_polyline(s6, [(4.66, 1.92), (7.42, 2.58), (7.12, 4.46)], color=C_INK, width_pt=2.2)
    ob_zero = add_line(s6, 4.70, 2.60, 7.36, 4.10, color=C_RED, width_pt=2.4)
    g_note = add_rect(s6, 4.48, 4.54, 3.24, 0.74, fill=C_SOFT_AMBER, border=C_AMBER, border_pt=0.9, radius=0.08)
    gtf = g_note.text_frame
    gtf.word_wrap = True
    gtf.vertical_anchor = MSO_ANCHOR.MIDDLE
    gp = gtf.paragraphs[0]
    gp.alignment = PP_ALIGN.CENTER
    gp.line_spacing = 1.16
    gr = gp.add_run()
    gr.text = "橙格：斜边界正交锯齿外溢/漏算\n黄格：四角均高 h̄_c 正负高差抵消"
    set_run_font(gr, 8.6, RGBColor(0x92, 0x40, 0x0E), bold=True)

    # Right Formula Cards
    _, aeq1 = add_card(
        s6, 8.04, 1.16, 4.81, 2.02, badge="式(2)~(4)", title="跨零混合三角形闭式体积",
        bullets=[
            "• 线性插值净方守恒：S = V+ − V− = (A/3)(d₁+d₂+d₃)",
            "• Jensen 不等式：max(S/A, 0)·A ≤ ∬ max(h, 0) dA = V+",
            "• 一正两负（+p, −q, −r）：V+ = A·p³/[3(p+q)(p+r)]，V− = V+ − S",
            "• 顶点 d_k=0 自动退化为子三角形，Neumaier 补偿汇总。",
        ],
        accent=C_NAVY, fill=C_SOFT_BLUE, border=C_NAVY, title_size=12.8, body_size=10.1, icon_delay=0,
    )
    _, aeq2 = add_card(
        s6, 8.04, 3.30, 4.81, 2.08, badge="式(5)", title="独立规则方格网（四角 IDW）三项偏差",
        bullets=[
            "• 算子：h̄_c = (1/4)∑ ĥ_IDW(q_{c,r})，V+ = Δs²∑ max(h̄_c, 0)",
            "• 平缓主体区：细步长方格网与 TIN 计算结果接近；",
            "• 窄沟与陡坎区：4 邻近 IDW 重采样平滑沟底与坡肩；",
            "• 零线与凹口带：四角均高正负抵消叠加正交锯齿误差下限。",
        ],
        accent=C_RED, fill=C_SOFT_RED, border=C_RED, title_size=12.8, body_size=10.1, icon_delay=140,
    )
    _, akey6 = add_card(
        s6, 0.48, 5.54, 12.37, 1.40, badge="口径辨析", title="独立插值方格网 vs “借 TIN 面采高”校核口径",
        bullets=[
            "表 2 末行实测验证：先构建约束 TIN 再按 0.5 m 方格于同一 TIN 面采高求和，所得误差（2.04%/1.45%）与约束 TIN 本体（2.03%/1.45%）几乎重合，证明评测工程规则方格网须采用由离散测点独立插值的真实口径。",
        ],
        accent=C_TEAL, border=C_TEAL, title_size=13.0, body_size=10.8, icon_kind="target", icon_delay=0,
    )

    an6 = SlideAnimator(s6)
    an6.set_transition("fade", 650)
    an6.add_beat(
        ch_acts6 + [
            AnimAction(stg_l.shape_id, "fade", 120, 300, False),
            AnimAction(cut_cone.shape_id, "fade", 180, 320, False),
            AnimAction(fill_wedge.shape_id, "fade", 180, 320, False),
            AnimAction(ndA.shape_id, "pop_in", 260, 220, False),
            AnimAction(ndB.shape_id, "pop_in", 320, 220, False),
            AnimAction(ndC.shape_id, "pop_in", 380, 220, False),
            AnimAction(lbA.shape_id, "fade", 380, 220),
            AnimAction(lbB.shape_id, "fade", 420, 220),
            AnimAction(lbC.shape_id, "fade", 460, 220),
            AnimAction(zero_seg.shape_id, "wipe_right", 520, 420, False),
            AnimAction(cut_cone.shape_id, "split_up_left", 960, 420, False),
            AnimAction(fill_wedge.shape_id, "split_down_right", 960, 420, False),
            AnimAction(lb_cut.shape_id, "fade", 980, 260),
            AnimAction(lb_fill.shape_id, "fade", 1040, 260),
            AnimAction(lb_z.shape_id, "float_up", 1100, 320),
        ],
        auto_on_enter=True,
    )
    grid_beat = [AnimAction(stg_m.shape_id, "fade", 0, 260, False)]
    for idx_g, gc in enumerate(g_cells):
        grid_beat.append(AnimAction(gc.shape_id, "pop_in", 60 + idx_g * 45, 200, False))
    grid_beat.extend([
        AnimAction(ob_bnd.shape_id, "wipe_right", 500, 380, False),
        AnimAction(ob_zero.shape_id, "wipe_right", 620, 380, False),
        AnimAction(g_note.shape_id, "float_up", 760, 320),
    ])
    for sc in stair_cells[:4]:
        grid_beat.append(AnimAction(sc.shape_id, "pulse", 920, 280, False))
    an6.add_beat(grid_beat + aeq1 + aeq2)
    an6.add_beat(akey6)
    an6.commit()

    # --------------------------------------------------------------------------
    # SLIDE 7: Core Math III — Datum Alignment, Spatial Correlation & Thinning
    # --------------------------------------------------------------------------
    s7 = prs.slides.add_slide(blank)
    ch_acts7 = add_slide_chrome(
        s7, 7, total, "03 核心计算模型（三）",
        "跨期稳定地物基准配准、空间相关误差传递与点云容差抽稀",
        "式(6)~式(8)：先行改正跨期区域沉降系统偏置，量化 RTK 相关误差传递，受控容差压缩机载激光雷达点云",
        header_icon="datum_align",
    )

    _, am7_1 = add_card(
        s7, 0.48, 1.20, 3.92, 4.25, badge="式(6) 基准配准", title="外围稳定像元中位数配准",
        bullets=[
            "• 跨年度两期测量中，未改正高程基准偏置引发 ΔV_net = A·δ_datum 系统偏差；",
            "• 提取施工扰动区外围稳定道路与未扰动地表集合 Ω_stable：",
            "   δ_datum = median[z₂(x) − z₁(x)]",
            "   h(x) = z₁(x) − [z₂(x) − δ_datum]",
            "• 同步计算 NMAD = 1.4826×MAD 评估两期基底配准一致性。",
        ],
        accent=C_TEAL, icon_kind="datum_align", icon_delay=0,
    )
    _, am7_2 = add_card(
        s7, 4.70, 1.20, 3.92, 4.25, badge="式(7) 误差传递", title="空间相关 RTK 协方差传播",
        bullets=[
            "• 对流层残余延迟与基站起算波动使相邻测点高程误差呈空间正相关；",
            "• 采用指数核协方差建模：",
            "   C_ij = σ_z² exp(−r_ij / L_c)",
            "• 三角形 T 内任一点插值方差按重心坐标传递：σ_T²(x) = λ(x)ᵀ Σ_T λ(x)，经 Cholesky 分解开展蒙特卡洛方量不确定度评定。",
        ],
        accent=C_BLUE, icon_kind="radar", icon_delay=150,
    )
    _, am7_3 = add_card(
        s7, 8.93, 1.20, 3.92, 4.25, badge="式(8) 容差抽稀", title="分批贪心自适应 TIN 点云抽稀",
        bullets=[
            "• 面向数十万点级无人机与机载激光雷达裸地点云导入需求；",
            "• 从点云平面凸包起步构建初始 TIN，每轮在超差三角形内补入残差最大点并局部更新网格，严格满足：",
            "   R(K) = max_{i∈P} |z_i − I_K z(x_i)| ≤ τ",
            "• 自动在坡肩、沟底与陡坎密集留点，在平坦顶面与坑底大幅减点。",
        ],
        accent=C_NAVY, icon_kind="lidar", icon_delay=300,
    )
    _, abar7 = add_card(
        s7, 0.48, 5.64, 12.37, 1.30, badge="全同源闭环设计",
        title="式(1)~式(8) 全部围绕加州高铁 CP1 实测两期收方主线构建，无外接异地数据集或人工合成地形拼凑",
        bullets=[
            "下文第 8~15 页全部试验数据（双工况算量、三类地貌分区拆解、坡肩沟底特征加密收敛、1.2 万组大坐标谓词、60 万点构网耗时、跨期 −80.86 mm 基准偏置及 20 万点抽稀）均在同一工点实测 DEM 上生成。",
        ],
        accent=C_NAVY, fill=C_SOFT_BLUE, border=C_NAVY, icon_kind="gear", icon_delay=0,
    )

    an7 = SlideAnimator(s7)
    an7.set_transition("fade", 650)
    an7.add_beat(ch_acts7, auto_on_enter=True)
    an7.add_beat(am7_1 + am7_2 + am7_3)
    an7.add_beat(abar7)
    an7.commit()

    # --------------------------------------------------------------------------
    # SLIDE 8: Live Desktop Workstation Application (CAHSR Case 1A & 1B)
    # --------------------------------------------------------------------------
    s8 = prs.slides.add_slide(blank)
    ch_acts8 = add_slide_chrome(
        s8, 8, total, "04 软件实机作业",
        "桌面工作站（tin_earthwork_cass）加州高铁两期实机应用",
        "四步作业流程：① 两期测点与凹边界检核 → ② F5 快速构网剖分 → ③ 方格/断面/3D 同图复核 → ④ DXF/DAT 计算书导出",
        header_icon="tin_zero",
    )

    ui_a, frm_a = add_pic_contained(s8, CAHSR_DIR / "ui_cahsr_1a.png", 0.48, 1.14, 6.04, 4.00, frame_fill=C_DARK_BG, frame_border=C_NAVY, pad=0.05)
    ui_b, frm_b = add_pic_contained(s8, CAHSR_DIR / "ui_cahsr_2d.png", 6.81, 1.14, 6.04, 4.00, frame_fill=C_DARK_BG, frame_border=C_NAVY, pad=0.05)

    _, acap_a = add_card(
        s8, 0.48, 5.28, 6.04, 1.68, badge="工况 1A 实机解算 | 耗时 0.1 ms", title="西引道狭长变宽路堤 + 南北排水边沟",
        bullets=[
            "• 规模：1 109 测点、32 边界顶点 → 1 707 个有效三角形（191 个跨零混合单元）",
            "• 成果：挖方 5 199.12 m³ | 填方 57 042.29 m³ | 净方 −51 843.17 m³（面积差 <10⁻¹⁰ m²）",
        ],
        accent=C_AMBER, border=C_AMBER, title_size=12.8, body_size=10.2, icon_kind="tin_zero", icon_delay=260,
    )
    _, acap_b = add_card(
        s8, 6.81, 5.28, 6.04, 1.68, badge="工况 1B 实机解算 | 耗时 0.2 ms", title="全线跨线立交 + 北侧取土滞洪坑联合区",
        bullets=[
            "• 规模：2 363 测点、66 边界顶点 → 3 563 个有效三角形（510 个跨零混合单元）",
            "• 成果：挖方 143 282.65 m³ | 填方 123 729.54 m³ | 净方 +19 553.11 m³（85 074.94 m²）",
        ],
        accent=C_BLUE, border=C_BLUE, title_size=12.8, body_size=10.2, icon_kind="gear", icon_delay=140,
    )

    an8 = SlideAnimator(s8)
    an8.set_transition("fade", 650)
    an8.add_beat(ch_acts8 + [AnimAction(frm_a.shape_id, "fade", 140, 380, False), AnimAction(ui_a.shape_id, "fade", 180, 440, False)] + acap_a, auto_on_enter=True)
    an8.add_beat([AnimAction(frm_b.shape_id, "fade", 0, 380, False), AnimAction(ui_b.shape_id, "fade", 40, 440, False)] + acap_b)
    an8.commit()

    # --------------------------------------------------------------------------
    # SLIDE 9: CAHSR Real Two-Epoch Dataset + Sweeping Profile Line (Morph -> 10!)
    # --------------------------------------------------------------------------
    s9 = prs.slides.add_slide(blank)
    ch_acts9 = add_slide_chrome(
        s9, 9, total, "05 两期实测基准数据",
        "加州高铁 CP1 美利坚大道立交 2019—2021 两期实测 1 m DEM",
        "USGS 3DEP 公开激光雷达裸地 DEM（图幅 x25y407，UTM 11N，DOI: 10.5066/P13LJKFS）——真实施工前后地形",
        header_icon="radar",
    )

    dem_pic, dem_frm = add_pic_contained(s9, ASSET_DIR / "cahsr_dem_overview.png", 0.48, 1.16, 6.75, 4.18, frame_fill=C_WHITE, frame_border=C_BORDER, pad=0.06)
    # Animated sweeping scan line over Profile A-A' + glowing Morph zoom rectangle!
    scan_line = add_rect(s9, 4.38, 2.15, 0.045, 1.75, fill=C_TEAL, border=None, radius=0)
    morph_zoom9 = add_rect(s9, 3.37, 2.38, 2.18, 1.42, fill=None, border=C_RED, border_pt=2.4, radius=0.02, name="!!morph_zoom_stage")

    prof_pic, prof_frm = add_pic_contained(s9, ASSET_DIR / "cahsr_profile_aa.png", 7.42, 1.16, 5.43, 4.18, frame_fill=C_WHITE, frame_border=C_BORDER, pad=0.06)

    _, ainfo9 = add_card(
        s9, 0.48, 5.50, 12.37, 1.46, badge="两期配准与参照值",
        title="657 200 个 1 m 有效像元 | 外围 295 857 稳定像元检出 δ_datum = −80.86 mm（NMAD = 39.48 mm）",
        bullets=[
            "• 工况 1A（西引道变宽路堤+窄边沟，25 192.25 m²，凸包超额 +20.15%）：0.10 m 高斯求积参照 挖 5 796.54 / 填 58 126.68 / 净 −52 330.14 m³；",
            "• 工况 1B（全线跨线立交+北侧取土深坑，85 074.94 m²，凸包超额 +35.74%）：0.10 m 高斯求积参照 挖 146 257.80 / 填 125 550.35 / 净 +20 707.45 m³（步长差 < 0.008 m³）。",
        ],
        accent=C_NAVY, border=C_NAVY, title_size=12.8, body_size=10.5, icon_kind="datum_align", icon_delay=0,
    )

    an9 = SlideAnimator(s9)
    an9.set_transition("fade", 650)
    an9.add_beat(ch_acts9 + [AnimAction(dem_frm.shape_id, "fade", 140, 360, False), AnimAction(dem_pic.shape_id, "fade", 180, 440, False)], auto_on_enter=True)
    an9.add_beat([
        AnimAction(scan_line.shape_id, "fade", 0, 200, False),
        AnimAction(scan_line.shape_id, "sweep_x", 100, 520, False),
        AnimAction(prof_frm.shape_id, "fade", 180, 340, False),
        AnimAction(prof_pic.shape_id, "wipe_right", 220, 520, False),
    ])
    an9.add_beat(ainfo9 + [AnimAction(morph_zoom9.shape_id, "pop_in", 220, 320, False), AnimAction(morph_zoom9.shape_id, "pulse_2x", 540, 320, False)])
    an9.commit()

    # --------------------------------------------------------------------------
    # SLIDE 10: Microscopic Discretization Anatomy (MORPH TARGET from Slide 9!)
    # --------------------------------------------------------------------------
    s10 = prs.slides.add_slide(blank)
    add_slide_chrome(
        s10, 10, total, "05 局部网格叠置解剖",
        "几何离散对比：约束零线 TIN vs 10 m 独立规则方格网",
        "既有铁路 46 m 跨线通道凹口与东引道高路堤（+10.6 m）—零填挖线—取土深坑（−8.1 m）过渡带放大",
        header_icon="tin_zero",
    )

    add_rect(s10, 0.48, 1.14, 9.15, 5.82, fill=C_WHITE, border=C_NAVY, border_pt=1.5, radius=0.03, name="!!morph_zoom_stage")
    zoom_pic, _ = add_pic_contained(s10, ASSET_DIR / "cahsr_zoom_anatomy.png", 0.54, 1.20, 9.03, 5.70, frame_fill=None, frame_border=None, pad=0.02)

    _, aa10_1 = add_card(s10, 9.82, 1.14, 3.03, 1.82, badge="特点 1", title="实测点直接构网", bullets=["实测点直接作三角网顶点，无需二次网格重采样；贴合 46 m 跨线通道凹口边界，剔除界外跨接单元。"], accent=C_NAVY, title_size=12.8, body_size=10.5, icon_kind="target", icon_delay=260)
    _, aa10_2 = add_card(s10, 9.82, 3.14, 3.03, 1.82, badge="特点 2", title="连续零线线性剖分", bullets=["黄色跨零混合单元（全区 510 个）沿异号边按线性截距分割出红色连续 h=0 零线，避免正负抵消。"], accent=C_RED, fill=C_SOFT_RED, border=C_RED, title_size=12.8, body_size=10.5, icon_kind="tin_zero", icon_delay=400)
    _, aa10_3 = add_card(s10, 9.82, 5.14, 3.03, 1.82, badge="方格特征", title="10 m 格网锯齿与均高", bullets=["斜向坡脚与深坑折角处出现橙色斜线整格外溢与浅橙漏算格，跨零方格四角均高平滑了填挖过渡带。"], accent=C_AMBER, fill=C_SOFT_AMBER, border=C_AMBER, title_size=12.8, body_size=10.5, icon_kind="alert", icon_delay=540)

    an10 = SlideAnimator(s10)
    an10.set_transition("morph", 950)
    an10.add_beat([AnimAction(zoom_pic.shape_id, "fade", 120, 460, False)] + aa10_1 + aa10_2 + aa10_3, auto_on_enter=True)
    an10.commit()

    # --------------------------------------------------------------------------
    # SLIDE 11: LIVE VECTOR BAR CHART 1 — Static Accuracy Comparison (Morph -> 12!)
    # --------------------------------------------------------------------------
    s11 = prs.slides.add_slide(blank)
    ch_acts11 = add_slide_chrome(
        s11, 11, total, "06 规则方格网精度对比",
        "同源测点静态精度对比：约束 TIN vs 独立方格网（2~20 m）",
        "相同实测点输入（工况 1A 1 109 点；工况 1B 2 363 点）下各方法相对 0.10 m 连续参照值的误差动态柱状图",
        header_icon="tin_zero",
    )

    mk11_1 = add_kpi_card(s11, 0.48, 1.12, 4.00, 1.04, number="2.03% / 1.45% / 0.42%", label="约束零线 TIN 工况 1B 挖/填/净误差", accent=C_NAVY, fill=C_SOFT_BLUE, border=C_NAVY, num_size=18.5, name="!!morph_kpi_1")
    mk11_2 = add_kpi_card(s11, 4.66, 1.12, 4.00, 1.04, number="14.39% → 66.94%", label="独立 2~20 m 方格网 1A 窄边沟挖方误差", accent=C_RED, fill=C_SOFT_RED, border=C_RED, num_size=18.5, name="!!morph_kpi_2")
    mk11_3 = add_kpi_card(s11, 8.85, 1.12, 4.00, 1.04, number="10.0 倍", label="20 m 方格网 1B 净方误差（4.22%）对比 TIN", accent=C_AMBER, fill=C_SOFT_AMBER, border=C_AMBER, num_size=20.0, name="!!morph_kpi_3")

    sA, sB = bm["static_shared"]["A"], bm["static_shared"]["B"]
    m_keys = ["split", "unsplit", "indep_grid_2m", "indep_grid_5m", "indep_grid_10m", "indep_grid_20m", "section25"]
    m_lbls = ["约束零线\nTIN", "未剖分\n均高TIN", "独立方格\n2.0 m", "独立方格\n5.0 m", "独立方格\n10.0 m", "独立方格\n20.0 m", "横断面\n25 m"]
    ser11 = [
        ("工况 1A 窄边沟挖方误差 (%)", [sA[k]["error_pct"][0] for k in m_keys], C_RED),
        ("工况 1B 全线挖填均差 (%)", [0.5 * (sB[k]["error_pct"][0] + sB[k]["error_pct"][1]) for k in m_keys], C_NAVY),
    ]
    chart11_acts = draw_animated_bar_chart(
        s11, 0.48, 2.30, 7.35, 4.68,
        title="同源测点静态相对误差对比（矢量柱体逐根动态生长）",
        y_label="相对误差 / %", categories=m_lbls, series=ser11,
        y_max=75.0, y_ticks=[0, 15, 30, 45, 60, 75], base_delay=0,
    )

    _, af11_1 = add_card(s11, 8.02, 2.30, 4.83, 1.46, badge="对比 1", title="零线剖分抑制跨零单元抵消", bullets=["未剖分均高 TIN 在 191 个（1A）与 510 个（1B）混合三角形内发生抵消，使 1A 边沟挖方误差由 10.31% 增至 12.21%，1B 挖/填增至 2.29%/1.75%。"], accent=C_NAVY, title_size=12.5, body_size=10.2, icon_delay=0)
    _, af11_2 = add_card(s11, 8.02, 3.91, 4.83, 1.46, badge="对比 2", title="窄边沟与外接整格对格距高度敏感", bullets=["宽 3~6 m 排水沟在 5~20 m 方格下挖方误差达 18.54%~66.94%；未裁剪 5 m/10 m 外接方格使 1A 面积多计 12.0% 与 22.7%。"], accent=C_RED, title_size=12.5, body_size=10.2, icon_delay=120)
    _, af11_3 = add_card(s11, 8.02, 5.52, 4.83, 1.46, badge="对比 3", title="纯内点实操与同面采高校核", bullets=["仅输入 1 200 内点时约束 TIN 挖/填误差为 0.70%/1.15%（20 m 格网 8.24%/5.38%）；借 TIN 面 0.5 m 校核（2.04%/1.45%）验证了评测口径差异。"], accent=C_TEAL, title_size=12.5, body_size=10.2, icon_delay=240)

    an11 = SlideAnimator(s11)
    an11.set_transition("fade", 650)
    an11.add_beat(ch_acts11 + [AnimAction(mk11_1.shape_id, "float_up", 140, 380), AnimAction(mk11_2.shape_id, "float_up", 240, 380), AnimAction(mk11_3.shape_id, "float_up", 340, 380)], auto_on_enter=True)
    an11.add_beat(chart11_acts)
    an11.add_beat(af11_1 + af11_2 + af11_3)
    an11.commit()

    # --------------------------------------------------------------------------
    # SLIDE 12: LIVE VECTOR BAR CHART 2 — Geomorphic Sub-Zone Breakdown (MORPH!)
    # --------------------------------------------------------------------------
    s12 = prs.slides.add_slide(blank)
    add_slide_chrome(
        s12, 12, total, "06 地貌分区误差拆解",
        "为什么会有差距？工况 1B 三类地貌分区体积误差定量拆解",
        "平缓路堤主体区细方格网与 TIN 精度接近，误差集中爆发于零线过渡带、窄边沟与非凸凹口边界",
        header_icon="target",
    )

    zones = rw["geomorphic_zones"]["case_1B_zones"]
    add_kpi_card(s12, 0.48, 1.12, 4.00, 1.04, number="1.82% vs 2.21%~3.11%", label="平缓主体区（占方量50.3%）：TIN 与 2~5m 格网接近", accent=C_TEAL, fill=C_SOFT_TEAL, border=C_TEAL, num_size=17.5, name="!!morph_kpi_1")
    add_kpi_card(s12, 4.66, 1.12, 4.00, 1.04, number="1.94% vs 3.66%~11.46%", label="高路堤陡坡深坑区（占方量42.5%）：坡肩平滑分化", accent=C_BLUE, fill=C_SOFT_BLUE, border=C_BLUE, num_size=17.2, name="!!morph_kpi_2")
    add_kpi_card(s12, 8.85, 1.12, 4.00, 1.04, number="7.50% vs 17.1%~73.6%", label="零线与凹边界带（占面积39.9%）：跨零抵消与锯齿", accent=C_RED, fill=C_SOFT_RED, border=C_RED, num_size=17.2, name="!!morph_kpi_3")

    z_cats = [
        "平缓路堤顶与坑底\n(方量占 50.3%)",
        "高路堤陡坡与台阶\n(方量占 42.5%)",
        "零线过渡与凹边界\n(面积占 39.9%)",
        "工况1A 狭长排水沟\n(沟宽 3~6 m)",
    ]
    ser12 = [
        ("约束零线 TIN", [zones[0]["tin"]["err_pct"], zones[1]["tin"]["err_pct"], zones[2]["tin"]["err_pct"], sA["split"]["error_pct"][0]], C_NAVY),
        ("独立方格 2 m", [zones[0]["grids"]["grid_2m"]["err_pct"], zones[1]["grids"]["grid_2m"]["err_pct"], zones[2]["grids"]["grid_2m"]["err_pct"], sA["indep_grid_2m"]["error_pct"][0]], C_TEAL),
        ("独立方格 5 m", [zones[0]["grids"]["grid_5m"]["err_pct"], zones[1]["grids"]["grid_5m"]["err_pct"], zones[2]["grids"]["grid_5m"]["err_pct"], sA["indep_grid_5m"]["error_pct"][0]], C_BLUE),
        ("独立方格 10 m", [zones[0]["grids"]["grid_10m"]["err_pct"], zones[1]["grids"]["grid_10m"]["err_pct"], zones[2]["grids"]["grid_10m"]["err_pct"], sA["indep_grid_10m"]["error_pct"][0]], C_AMBER),
    ]
    chart12_acts = draw_animated_bar_chart(
        s12, 0.48, 2.30, 7.35, 4.68,
        title="不同地貌分区体积相对误差拆解（20 m 粗格在后两区达 73.6% 与 66.9%）",
        y_label="分区体积误差 / %", categories=z_cats, series=ser12,
        y_max=34.0, y_ticks=[0, 8, 16, 24, 32], base_delay=60,
    )

    _, az1 = add_card(
        s12, 8.02, 2.30, 4.83, 2.22, badge="客观适用边界", title="平缓大厚度填挖区：细步长方格网同样适用",
        bullets=[
            "• 在 |h| ≥ 1.0 m 且坡度平缓的路堤顶与坑底主体区（136 799 m³，占总方量一半以上），2 m 与 5 m 方格网误差仅 2.21% 与 3.11%，接近约束 TIN（1.82%）；",
            "• 说明区间等宽平缓路基采用常规细方格网具有合理性。",
        ],
        accent=C_TEAL, icon_kind="datum_align", icon_delay=0,
    )
    _, az2 = add_card(
        s12, 8.02, 4.72, 4.83, 2.26, badge="核心优势场景", title="复杂边界、窄边沟与填挖转换带：约束 TIN 优势明显",
        bullets=[
            "• 零线与凹边界带虽仅占少量浅层方量（19 413 m³），却占全工点 39.9% 面积；2~10 m 方格网在该区误差达 17.06%~19.44%（20 m 达 73.55%），为约束零线 TIN（7.50%）的 2.3~9.8 倍。",
        ],
        accent=C_RED, fill=C_SOFT_RED, border=C_RED, icon_kind="tin_zero", icon_delay=150,
    )

    an12 = SlideAnimator(s12)
    an12.set_transition("morph", 900)
    an12.add_beat(chart12_acts, auto_on_enter=True)
    an12.add_beat(az1 + az2)
    an12.commit()

    # --------------------------------------------------------------------------
    # SLIDE 13: LIVE VECTOR LINE CHART — Breakline Survey Efficiency & Grid Floor
    # --------------------------------------------------------------------------
    s13 = prs.slides.add_slide(blank)
    ch_acts13 = add_slide_chrome(
        s13, 13, total, "06 外业布点与收敛阶",
        "特征布点效率对比：800 点特征加密 TIN 优于 3 200 点方格网",
        "工况 1B（85 074.94 m²）内点数 N = 200 → 3 200（5 组随机种子均值），每条收敛曲线从左向右动态绘制",
        header_icon="radar",
    )

    fc_rows = rw["feature_guided_convergence"]
    curves13 = [
        ("特征加密+约束TIN (省50%点)", [(r["h"], r["breakline_tin_err_pct"]) for r in fc_rows], C_TEAL, "diamond"),
        ("均匀分层+约束TIN (α=1.69)", [(r["h"], r["uniform_tin_err_pct"]) for r in fc_rows], C_NAVY, "circle"),
        ("独立方格网 5 m (停滞1.90%)", [(r["h"], r["grid_5m_err_pct"]) for r in fc_rows], C_BLUE, "square"),
        ("独立方格网 10 m (停滞3.10%)", [(r["h"], r["grid_10m_err_pct"]) for r in fc_rows], C_AMBER, "diamond"),
        ("独立方格网 20 m (停滞7.80%)", [(r["h"], r["grid_20m_err_pct"]) for r in fc_rows], C_RED, "square"),
    ]
    chart13_acts = draw_animated_line_chart(
        s13, 0.48, 1.16, 7.35, 5.80,
        title="工况 1B 多密度收敛曲线（双对数坐标，向右加密测点）",
        x_label="名义测点间距 h = √(A/N) / m（内点数 N = 200 → 3 200）",
        y_label="挖填平均相对误差 / %",
        x_ticks=[(r["h"], f"{r['h']:.1f}m\n(N={r['n']})") for r in fc_rows],
        y_ticks=[(0.2, "0.2"), (0.5, "0.5"), (1.0, "1.0"), (2.0, "2.0"), (5.0, "5.0"), (10.0, "10.0"), (20.0, "20.0")],
        x_range=(4.8, 22.0), y_range=(0.18, 22.0),
        curves=curves13, log_x=True, log_y=True, invert_x=True,
        callout=(0.03, 0.77, "特征加密 + 约束 TIN：\n800 点达 1.30% | 3 200 点降至 0.24%", C_TEAL),
        base_delay=0,
    )

    _, ac13_1 = add_card(
        s13, 8.02, 1.16, 4.83, 2.75, badge="外业减点增效", title="坡肩沟底特征采点节省约 50% 外业工作量",
        bullets=[
            "• 均匀分层布点下，约束零线 TIN 由 6.56% 单调收敛至 0.68%（幂律收敛阶 α = 1.69，R² = 0.990）；",
            "• 按“55% 基础均匀控面 + 45% 坡肩沟底特征加密”布点后，仅需 800 个内点误差即降至 1.30%（与 1 600 个均匀内点 1.21% 相当），3 200 点时降至 0.24%。",
        ],
        accent=C_TEAL, fill=C_SOFT_TEAL, border=C_TEAL, icon_kind="radar", icon_delay=0,
    )
    _, ac13_2 = add_card(
        s13, 8.02, 4.14, 4.83, 2.82, badge="网格离散下限", title="固定粗步长方格网无法靠加密测点突破下限",
        bullets=[
            "• 独立 5 m、10 m、20 m 方格网拟合收敛阶退化至 1.43、1.11 与 0.59，在 3 200 点高密度下分别停滞于 1.90%、3.10% 与 7.80%（均劣于 800 点特征加密 TIN）；",
            "• 25 m 横断面法在 1 600 → 3 200 点时由 1.53% 回弹至 1.65%。",
        ],
        accent=C_RED, icon_kind="alert", icon_delay=160,
    )

    an13 = SlideAnimator(s13)
    an13.set_transition("fade", 650)
    an13.add_beat(ch_acts13 + chart13_acts, auto_on_enter=True)
    an13.add_beat(ac13_1 + ac13_2)
    an13.commit()

    # --------------------------------------------------------------------------
    # SLIDE 14: TWO LIVE VECTOR LINE CHARTS — CAHSR UTM 11N Predicates & 600k Scaling
    # --------------------------------------------------------------------------
    s14 = prs.slides.add_slide(blank)
    ch_acts14 = add_slide_chrome(
        s14, 14, total, "07 同源数值与性能测试",
        "加州高铁工点大坐标谓词判号测试与 60 万实测点 C++20 构网性能",
        "直接基于加州高铁 CP1 工点 UTM 11N 坐标与 2021 年 65.72 万裸地激光雷达像元测试（Apple M4, Clang 21 -O3）",
        header_icon="gear",
    )

    preds = rw["cahsr_predicates"]
    curves14_l = [
        ("未平移全局鞋带式 (78.6%)", [(r["epsilon"], r["methods"]["expanded"]["pct"]) for r in preds], C_RED, "square"),
        ("常规差向量行列式 (24.9%)", [(r["epsilon"], r["methods"]["naive"]["pct"]) for r in preds], C_AMBER, "diamond"),
        ("质心平移双精度 (5.7%)", [(r["epsilon"], r["methods"]["centroid"]["pct"]) for r in preds], C_BLUE, "diamond"),
        ("三级自适应谓词 (0/12000)", [(r["epsilon"], r["methods"]["robust"]["pct"]) for r in preds], C_TEAL, "circle"),
    ]
    c14_l_acts = draw_animated_line_chart(
        s14, 0.48, 1.16, 6.02, 4.24,
        title="加州高铁 UTM 11N 坐标近共线判号误判率",
        x_label="近共线法向扰动尺度 ε / m", y_label="符号误判率 / %",
        x_ticks=[(1e-3, "10⁻³"), (1e-5, "10⁻⁵"), (1e-7, "10⁻⁷"), (1e-9, "10⁻⁹"), (1e-11, "10⁻¹¹"), (1e-13, "10⁻¹³")],
        y_ticks=[(0, "0"), (25, "25"), (50, "50"), (75, "75"), (100, "100")],
        x_range=(5e-14, 2e-3), y_range=(-3, 105),
        curves=curves14_l, log_x=True, log_y=False, invert_x=True,
        callout=(0.03, 0.06, "12 000 组测试误判 0 组\n单次耗时 1.76~3.03 ns", C_TEAL),
        base_delay=0,
    )

    tri_rows = rw["cahsr_scaling"]["triangulation"]
    curves14_r = [
        ("SciPy / Qhull 构网耗时", [(r["n"], r["qhull_median_ms"]) for r in tri_rows], C_RED, "square"),
        ("自研 C++20 内核耗时 (快44.6×)", [(r["n"], r["cpp_median_ms"]) for r in tri_rows], C_NAVY, "circle"),
    ]
    c14_r_acts = draw_animated_line_chart(
        s14, 6.83, 1.16, 6.02, 4.24,
        title="加州高铁 1 000 ~ 600 000 实测点构网中位耗时",
        x_label="加州高铁 2021 裸地点云抽样规模 N / 个", y_label="构网中位耗时 / ms",
        x_ticks=[(1e3, "10³"), (1e4, "10⁴"), (1e5, "10⁵"), (6e5, "6×10⁵")],
        y_ticks=[(0.2, "0.2"), (1.0, "1"), (10.0, "10"), (100.0, "100"), (1000.0, "1000"), (6000.0, "6000")],
        x_range=(800, 720000), y_range=(0.15, 7500),
        curves=curves14_r, log_x=True, log_y=True, invert_x=False,
        callout=(0.45, 0.78, "60 万实测点：C++20 仅 132.7 ms (70.3 MB)\n较 Qhull 快 44.6×、省内存 16.2×", C_NAVY),
        base_delay=0,
    )

    _, ab14_l = add_card(s14, 0.48, 5.54, 6.02, 1.42, badge="判号稳定性", title="6 档共 12 000 组测试三元组误判 0 组", bullets=["在 E≈254.2 km、N≈4 061.2 km 实测坐标下，未平移鞋带式误判率达 78.55%，差向量与质心平移在 10⁻¹¹~10⁻¹³ m 出现 24.85% 与 5.70% 误判。"], accent=C_TEAL, fill=C_SOFT_TEAL, border=C_TEAL, title_size=12.6, body_size=10.3, icon_kind="target", icon_delay=400)
    _, ab14_r = add_card(s14, 6.83, 5.54, 6.02, 1.42, badge="60 万点性能", title="60 万实测点 132.69 ms 构网 + 28.05 ms 并行归约", bullets=["生成 119.98 万个三角形峰值内存仅 70.3 MB（Qhull 为 1 135.8 MB）；4 线程分块确定性 Neumaier 并行方量归约与单线程结果一致。"], accent=C_NAVY, fill=C_SOFT_BLUE, border=C_NAVY, title_size=12.6, body_size=10.3, icon_kind="gear", icon_delay=260)

    an14 = SlideAnimator(s14)
    an14.set_transition("fade", 650)
    an14.add_beat(ch_acts14 + c14_l_acts + ab14_l, auto_on_enter=True)
    an14.add_beat(c14_r_acts + ab14_r)
    an14.commit()

    # --------------------------------------------------------------------------
    # SLIDE 15: TWO LIVE VECTOR CHARTS — Datum Drift / Correlation & 200k Thinning
    # --------------------------------------------------------------------------
    s15 = prs.slides.add_slide(blank)
    ch_acts15 = add_slide_chrome(
        s15, 15, total, "08 基准误差与点云抽稀",
        "跨期基准偏置、空间相关误差传递与 20 万点机载点云容差抽稀",
        "加州高铁工况 1B 300 次蒙特卡洛仿真 + 20 万点实测裸地激光雷达等点数抽稀动态矢量图表",
        header_icon="lidar",
    )

    regs = {(r["kind"], r["mm"], r.get("length", 0)): r for r in bm["rtk_case_1B"]["regimes"]}
    lcs = [0.0, 20.0, 50.0, 100.0]
    pts_sd10 = [(L, regs[("iid", 10, 0)]["sd"][2] if L == 0 else regs[("correlated", 10, int(L))]["sd"][2]) for L in lcs]
    pts_sd4 = [(L, regs[("iid", 4, 0)]["sd"][2] if L == 0 else regs[("correlated", 4, int(L))]["sd"][2]) for L in lcs]
    base_net = regs[("iid", 4, 0)]["mean"][2]
    d2 = abs(regs[("datum", 2, 0)]["mean"][2] - base_net)
    d5 = abs(regs[("datum", 5, 0)]["mean"][2] - base_net)

    c15_l_acts = draw_animated_line_chart(
        s15, 0.48, 1.16, 6.02, 4.24,
        title="工况 1B 空间相关误差传递与基准偏置对比",
        x_label="RTK 误差空间相关长度 Lc / m", y_label="净方标准差或偏置 / m³",
        x_ticks=[(0, "0 (独立)"), (20, "20"), (50, "50"), (100, "100")],
        y_ticks=[(0, "0"), (160, "160"), (320, "320"), (480, "480"), (640, "640")],
        x_range=(-3, 105), y_range=(0, 640),
        curves=[
            ("σz=10 mm 净方 SD (放大18.8×)", pts_sd10, C_RED, "square"),
            ("σz=4 mm 净方 SD (放大18.0×)", pts_sd4, C_BLUE, "circle"),
        ],
        hlines=[(d2, f"基准 +2 mm: +{d2:.0f} m³", C_TEAL), (d5, f"基准 +5 mm: +{d5:.0f} m³", C_AMBER)],
        callout=(0.03, 0.03, "未改正 −80.86 mm 沉降偏置：\n净方多计 +6 880 m³ (+33.2%)", C_RED),
        base_delay=0,
    )

    thin_trials = bm["thinning_cahsr_200k"]["trials"]
    tols = [0.08, 0.15, 0.30]
    ad_res, gr_res, ret_p = [], [], []
    for tol in tols:
        sub = [r for r in thin_trials if abs(r["tolerance"] - tol) < 1e-6]
        ad_res.append(sum(r["adaptive"]["max_residual_m"] for r in sub) / len(sub))
        gr_res.append(sum(r["grid"]["max_residual_m"] for r in sub) / len(sub))
        ret_p.append(sum(r["adaptive"]["retention_pct"] for r in sub) / len(sub))

    c15_r_acts = draw_animated_bar_chart(
        s15, 6.83, 1.16, 6.02, 4.24,
        title="加州高铁 20 万实测点等点数抽稀最大高程残差",
        y_label="全点云最大残差 / m",
        categories=[f"容差 τ={t:.2f} m\n(保留 {rp:.1f}%)" for t, rp in zip(tols, ret_p)],
        series=[
            ("自适应贪心 TIN (m)", ad_res, C_NAVY),
            ("等点数规则格网 (m)", gr_res, C_AMBER),
        ],
        y_max=6.5, y_ticks=[0, 1.5, 3.0, 4.5, 6.0], val_fmt="auto_res", base_delay=0,
    )

    _, ac15_l = add_card(s15, 0.48, 5.54, 6.02, 1.42, badge="跨期基准与相关误差", title="未改正 −80.86 mm 偏置达 10 mm 白噪声 SD 的 287 倍", bullets=["外围 295 857 稳定像元检出 −80.86 mm 沉降偏置（NMAD 39.48 mm）；若不改正净方将由 19 558 增至 26 438 m³；Lc=100 m 相关噪声使 SD 升至 450.81 m³。"], accent=C_RED, fill=C_SOFT_RED, border=C_RED, title_size=12.4, body_size=10.2, icon_kind="datum_align", icon_delay=420)
    _, ac15_r = add_card(s15, 6.83, 5.54, 6.02, 1.42, badge="20 万点保形抽稀", title="保留 3.18%~15.50% 测点，最大残差较格网低 17.7~49.6 倍", bullets=["自适应贪心 TIN 将 20 万点全云最大残差控制在 0.087 / 0.150 / 0.300 m（方量差 ≤0.54%），等点数规则格网因丢弃坡肩陡坎达 4.32~5.30 m。"], accent=C_NAVY, fill=C_SOFT_BLUE, border=C_NAVY, title_size=12.4, body_size=10.2, icon_kind="lidar", icon_delay=260)

    an15 = SlideAnimator(s15)
    an15.set_transition("fade", 650)
    an15.add_beat(ch_acts15 + c15_l_acts + ac15_l, auto_on_enter=True)
    an15.add_beat(c15_r_acts + ac15_r)
    an15.commit()

    # --------------------------------------------------------------------------
    # SLIDE 16: Conclusions & 3-Step Field Railway Surveying SOP (Dark Closing)
    # --------------------------------------------------------------------------
    s16 = prs.slides.add_slide(blank)
    ch_acts16 = add_slide_chrome(
        s16, 16, total, "09 结论与现场规程",
        "主要研究结论与铁路施工班组两期收方三步作业规程",
        "基于加州高铁 CP1 实测两期 1 m 激光雷达 DEM 全同源试验总结",
        dark=True, header_icon="gear",
    )

    fin_acts = []
    for i, (bdg, ttl, blts, acc, ik) in enumerate([
        ("结论 01", "双端共享 C++20 约束 TIN 软件", [
            "研制 tin-earthwork 并在加州高铁双工况实机验证：0.1~0.2 ms 完成构网与零线剖分，边界计算面积残差 <10⁻¹⁰ m²，双精度参考核验差值 ≤3.1×10⁻⁷ m³。",
        ], C_CYAN, "gear"),
        ("结论 02", "地貌分区差异与特征布点减点效益", [
            "平缓主体区 2~5 m 方格网（2.21%~3.11%）与 TIN（1.82%）接近，窄边沟与零线凹边界带方格网误差达 14.4%~73.6%；坡肩沟底特征加密 TIN 用 800 点达 1.30%（省约 50% 测点）。",
        ], C_GOLD, "tin_zero"),
        ("结论 03", "工点大坐标稳定性与 60 万点速度", [
            "实测 UTM 11N 坐标下三级自适应谓词经 12 000 组测试误判 0 组（1.76~3.03 ns）；60 万实测点构网 132.69 ms（快 44.6×、省内存 16.2×），4 线程归约 28.05 ms。",
        ], C_SKY, "target"),
        ("结论 04", "跨期基准配准先行与点云容差抽稀", [
            "改正外围 29.6 万稳定像元 −80.86 mm 偏置可避免 +6 880 m³（+33.2%）系统偏差；20 万点自适应贪心 TIN 保留 3.2%~15.5% 测点，最大残差较格网低 17.7~49.6 倍。",
        ], C_EMERALD, "lidar"),
    ]):
        _, fa = add_card(
            s16, 0.48 + (i % 2) * 6.35, 1.18 + (i // 2) * 1.98, 6.02, 1.80,
            badge=bdg, title=ttl, bullets=blts, accent=acc, fill=C_DARK_CARD, border=C_DARK_BORDER,
            title_size=13.5, body_size=10.5, title_color=C_WHITE, body_color=RGBColor(0xCB, 0xD5, 0xE1),
            icon_kind=ik, icon_delay=i * 120, dark=True,
        )
        fin_acts.extend(fa)

    sop16, asop = add_card(
        s16, 0.48, 5.20, 12.37, 1.24, badge="现场测量班组三步作业规程",
        title="① 外围稳定水准点/未扰动地表两期配准先行  →  ② 基础均匀控面 + 坡肩/坡脚/沟底/凹口特征线采点与零线剖分  →  ③ 机载点云受控容差抽稀交付",
        bullets=["兼顾外业减点增效与复杂立交、变宽路基及狭长边沟的两期精细收方复核。"],
        accent=C_GOLD, fill=RGBColor(0x17, 0x2E, 0x4D), border=C_GOLD,
        title_size=12.0, body_size=10.5, title_color=C_GOLD, body_color=C_WHITE,
        icon_kind="datum_align", icon_delay=0, dark=True,
    )
    thx16 = add_textbox(s16, 0.48, 6.56, 12.37, 0.46, [("汇报完毕  ·  敬请各位专家批评指正   （安徽铁建工程有限公司  蒋志伟、李邵岩）", 14.2, C_WHITE, True)], align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)

    an16 = SlideAnimator(s16)
    an16.set_transition("fade", 750)
    an16.add_beat(ch_acts16, auto_on_enter=True)
    an16.add_beat(fin_acts)
    an16.add_beat(asop + [AnimAction(thx16.shape_id, "fade", 260, 420), AnimAction(sop16.shape_id, "pulse", 520, 280)])
    an16.commit()

    return prs


# ==============================================================================
# Strict OOXML & Active-Motion Validator
# ==============================================================================
def validate_pptx(pptx_path: Path) -> None:
    assert pptx_path.exists() and pptx_path.stat().st_size > 400_000
    order_map = {"cSld": 0, "clrMapOvr": 1, "transition": 2, "AlternateContent": 2, "timing": 3, "extLst": 4}
    morph_slides = []
    tot_targets = 0
    tot_rots = 0
    tot_scales = 0
    tot_motions = 0

    with zipfile.ZipFile(pptx_path, "r") as zf:
        assert zf.testzip() is None
        slide_files = sorted(
            [n for n in zf.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml")],
            key=lambda s: int(s.replace("ppt/slides/slide", "").replace(".xml", "")),
        )
        assert len(slide_files) == 16
        slide_morph_names: Dict[int, set] = {}

        for idx, sf in enumerate(slide_files, start=1):
            root = etree.fromstring(zf.read(sf))
            ranks = [order_map[etree.QName(ch).localname] for ch in root if etree.QName(ch).localname in order_map]
            assert ranks == sorted(ranks), f"Slide {idx} invalid CT_Slide child order: {ranks}"

            cNvPrs = root.xpath(".//*[local-name()='cNvPr']")
            spids = {el.get("id") for el in cNvPrs if el.get("id")}
            slide_morph_names[idx] = {el.get("name") for el in cNvPrs if (el.get("name") or "").startswith("!!morph_")}

            if root.xpath(".//*[local-name()='morph']"):
                morph_slides.append(idx)

            tm = root.xpath("./*[local-name()='timing']")[0]
            ctns = tm.xpath(".//*[local-name()='cTn']")
            ctn_ids = [int(el.get("id")) for el in ctns]
            assert ctn_ids == list(range(1, len(ctn_ids) + 1)), f"Slide {idx} non-monotonic cTn IDs"

            sp_tgts = tm.xpath(".//*[local-name()='spTgt']")
            for tgt in sp_tgts:
                assert tgt.get("spid") in spids, f"Slide {idx} missing spid={tgt.get('spid')}"
            tot_targets += len(sp_tgts)
            tot_rots += len(tm.xpath(".//*[local-name()='animRot']"))
            tot_scales += len(tm.xpath(".//*[local-name()='animScale']"))
            tot_motions += len(tm.xpath(".//*[local-name()='anim']"))

            slide_txt = "".join(root.xpath(".//*[local-name()='t']/text()"))
            banned = [
                "0.00%", "0.000", "0.00 m", "5.00%", "100.0%",
                "第一性", "剥离", "不可约", "对决", "隐形杀手", "破局思路", "救不了",
                "飙升", "跃升", "巨额", "零翻转", "零闭合差", "零失误", "！",
            ]
            bad_hits = [w for w in banned if w in slide_txt]
            assert not bad_hits, f"Slide {idx} contains banned tokens {bad_hits}"

        assert morph_slides == [3, 10, 12]
        for ms in morph_slides:
            assert len(slide_morph_names[ms - 1] & slide_morph_names[ms]) >= 1

    print(
        f"LIVE VECTOR PPTX VALIDATION PASSED: 16 slides, 3 Morph pairs, "
        f"{tot_targets} OOXML animation targets (incl. {tot_rots} vector rotations <p:animRot>, "
        f"{tot_scales} scale/pulse animations <p:animScale>, {tot_motions} coordinate motion paths <p:anim>), "
        f"size = {pptx_path.stat().st_size / 1024 / 1024:.2f} MB"
    )


def main() -> None:
    OUT_PPTX.parent.mkdir(parents=True, exist_ok=True)
    prs = build_presentation()
    tmp = OUT_PPTX.with_suffix(".tmp.pptx")
    prs.save(str(tmp))
    validate_pptx(tmp)
    tmp.replace(OUT_PPTX)
    print(f"Saved Live Vector Animated PPTX -> {OUT_PPTX}")


if __name__ == "__main__":
    main()
