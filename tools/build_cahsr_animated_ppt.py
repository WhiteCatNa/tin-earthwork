#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build an exquisitely animated 16-slide 16:9 widescreen PowerPoint presentation
(`高铁两期土方约束TIN软件研发与精度分析_汇报演示.pptx`) aligned 100% with the audited
first-principles CAHSR CP1 two-epoch paper and live C++20 software (`tin-earthwork`).

Animation & Transition Engineering Highlights:
  1. Genuine PowerPoint 2019+/365/WPS Morph (`p159:morph option="byObject"` inside
     `mc:AlternateContent` with `<p:fade>` fallback and `!!morph_*` object-matching
     names) across 3 deliberate visual-continuity slide pairs:
       - Slide 2 -> Slide 3 (4 Pain-Point Cards morph into 4 Irreducible Error Sources
         driving the 3-Channel C++20 Software Architecture)
       - Slide 9 -> Slide 10 (Zoom window on CAHSR Overview Map smoothly expands into
         the full-widescreen Microscopic Discretization Anatomy)
       - Slide 11 -> Slide 12 (Static Accuracy KPI Strip morphs into Multi-Density
         Asymptotic Convergence & Fixed-Grid Error Floor laws)
  2. Native ECMA-376 PresentationML `<p:timing>` multi-beat choreography on EVERY slide:
       - Beat 0 auto-plays smoothly upon slide entry (`withEffect`, staggered 90-140 ms)
         so slide titles & primary visual anchors appear gracefully without dead clicks;
       - Subsequent logical beats advance on presenter click (`clickEffect` + staggered
         `withEffect` cascades using smooth Float-Up+Fade, Float-Right+Fade, Wipe, and
         `<p:animScale autoRev="1">` emphasis pulses on hero numbers).
  3. Full automated OOXML structural & animation validator verifying ZIP integrity,
     `CT_Slide` child ordering, unique monotonic `cTn` IDs, and 100% valid `spid` targets.
"""
from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parents[1]
CAHSR_DIR = ROOT / "docs" / "paper_cahsr"
ASSET_DIR = CAHSR_DIR / "ppt_assets"
OUT_PPTX = ROOT / "docs" / "paper" / "高铁两期土方约束TIN软件研发与精度分析_汇报演示.pptx"

# Widescreen 16:9 Dimensions
SLIDE_W = 13.333
SLIDE_H = 7.500

# Unified Design System Palette
C_DARK_BG = RGBColor(0x0B, 0x19, 0x2C)      # Deep Navy Hero Background
C_DARK_CARD = RGBColor(0x13, 0x27, 0x43)    # Dark Navy Card Surface
C_DARK_BORDER = RGBColor(0x28, 0x4B, 0x7A)  # Dark Card Border
C_LIGHT_BG = RGBColor(0xF4, 0xF7, 0xFB)     # Crisp Slate-Ivory Content Background
C_WHITE = RGBColor(0xFF, 0xFF, 0xFF)
C_INK = RGBColor(0x0F, 0x17, 0x2A)          # Primary Dark Ink
C_SLATE = RGBColor(0x47, 0x55, 0x69)        # Secondary Body Slate
C_MUTED = RGBColor(0x64, 0x74, 0x8B)        # Muted Caption
C_BORDER = RGBColor(0xCB, 0xD5, 0xE1)       # Subtle Card Border

C_NAVY = RGBColor(0x16, 0x33, 0x5B)         # Brand Railway Navy
C_BLUE = RGBColor(0x1F, 0x5A, 0xA6)         # Primary Engineering Blue
C_CYAN = RGBColor(0x0E, 0xA5, 0xE9)         # Luminous Cyan Accent
C_TEAL = RGBColor(0x0F, 0x76, 0x6E)         # Precision Teal
C_RED = RGBColor(0xC8, 0x4B, 0x31)          # Cut/Alert Terracotta Red
C_AMBER = RGBColor(0xD9, 0x77, 0x06)        # Warning / Mixed Zero-Line Amber
C_GOLD = RGBColor(0xFA, 0xCC, 0x15)         # Hero Highlight Gold

C_SOFT_BLUE = RGBColor(0xEF, 0xF6, 0xFF)
C_SOFT_TEAL = RGBColor(0xF0, 0xFD, 0xFA)
C_SOFT_RED = RGBColor(0xFE, 0xF2, 0xF2)
C_SOFT_AMBER = RGBColor(0xFF, 0xFB, 0xEB)
C_SOFT_SLATE = RGBColor(0xF8, 0xFA, 0xFC)

FONT_CN = "PingFang SC"

P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
P14_NS = "http://schemas.microsoft.com/office/powerpoint/2010/main"
P159_NS = "http://schemas.microsoft.com/office/powerpoint/2015/09/main"


# ==============================================================================
# Native OOXML Animation & Morph Transition Engine
# ==============================================================================
@dataclass
class AnimAction:
    spid: int
    effect: str = "float_up"  # fade | float_up | float_right | wipe_right | pulse
    delay_ms: int = 0
    dur_ms: int = 460
    is_shape_text: bool = True


@dataclass
class AnimBeat:
    auto_on_enter: bool = False
    actions: List[AnimAction] = field(default_factory=list)


class SlideAnimator:
    """Builds 100% schema-valid PresentationML <p:timing> + <p:transition> XML."""

    def __init__(self, slide) -> None:
        self.slide = slide
        self.beats: List[AnimBeat] = []

    def add_beat(self, actions: Sequence[AnimAction], *, auto_on_enter: bool = False) -> None:
        clean = [a for a in actions if a is not None]
        if clean:
            self.beats.append(AnimBeat(auto_on_enter=auto_on_enter, actions=list(clean)))

    def set_transition(self, kind: str = "fade", dur_ms: int = 700) -> None:
        sld = self.slide._element
        # Remove any existing transition / AlternateContent transition
        for child in list(sld):
            ln = etree.QName(child).localname
            if ln in ("transition", "AlternateContent"):
                sld.remove(child)

        if kind == "morph":
            xml_str = (
                f'<mc:AlternateContent xmlns:mc="{MC_NS}" xmlns:p="{P_NS}" '
                f'xmlns:p14="{P14_NS}" xmlns:p159="{P159_NS}">'
                f'<mc:Choice Requires="p159">'
                f'<p:transition spd="med" p14:dur="{dur_ms}">'
                f'<p159:morph option="byObject"/>'
                f'</p:transition>'
                f'</mc:Choice>'
                f'<mc:Fallback>'
                f'<p:transition spd="med"><p:fade thruBlk="0"/></p:transition>'
                f'</mc:Fallback>'
                f'</mc:AlternateContent>'
            )
        elif kind == "push_left":
            xml_str = (
                f'<p:transition xmlns:p="{P_NS}" xmlns:p14="{P14_NS}" spd="med" p14:dur="{dur_ms}">'
                f'<p:push dir="l"/>'
                f'</p:transition>'
            )
        else:
            xml_str = (
                f'<p:transition xmlns:p="{P_NS}" xmlns:p14="{P14_NS}" spd="med" p14:dur="{dur_ms}">'
                f'<p:fade thruBlk="0"/>'
                f'</p:transition>'
            )
        trans_el = etree.fromstring(xml_str)
        self._insert_in_sld(trans_el, slot="transition")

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
                if beat.auto_on_enter:
                    node_type = "withEffect"
                else:
                    node_type = "clickEffect" if idx == 0 else "withEffect"

                beh_xml, p_class, p_id, p_sub = self._build_behaviors(act, alloc_id)
                if p_class == "entr" and act.is_shape_text and act.spid not in entr_spids:
                    entr_spids.append(act.spid)

                action_pars.append(
                    f'<p:par>'
                    f'<p:cTn id="{wrap_id}" fill="hold">'
                    f'<p:stCondLst><p:cond delay="{act.delay_ms}"/></p:stCondLst>'
                    f'<p:childTnLst>'
                    f'<p:par>'
                    f'<p:cTn id="{eff_id}" presetID="{p_id}" presetClass="{p_class}" '
                    f'presetSubtype="{p_sub}" fill="hold" grpId="0" nodeType="{node_type}">'
                    f'<p:stCondLst><p:cond delay="0"/></p:stCondLst>'
                    f'<p:childTnLst>{beh_xml}</p:childTnLst>'
                    f'</p:cTn>'
                    f'</p:par>'
                    f'</p:childTnLst>'
                    f'</p:cTn>'
                    f'</p:par>'
                )

            beat_xmls.append(
                f'<p:par>'
                f'<p:cTn id="{outer_id}" fill="hold">'
                f'<p:stCondLst>{outer_cond}</p:stCondLst>'
                f'<p:childTnLst>{"".join(action_pars)}</p:childTnLst>'
                f'</p:cTn>'
                f'</p:par>'
            )

        bld_xml = ""
        if entr_spids:
            blds = "".join(f'<p:bldP spid="{sid}" grpId="0"/>' for sid in entr_spids)
            bld_xml = f"<p:bldLst>{blds}</p:bldLst>"

        timing_str = (
            f'<p:timing xmlns:p="{P_NS}">'
            f'<p:tnLst>'
            f'<p:par>'
            f'<p:cTn id="1" dur="indefinite" restart="never" nodeType="tmRoot">'
            f'<p:childTnLst>'
            f'<p:seq concurrent="1" nextAc="seek">'
            f'<p:cTn id="2" dur="indefinite" nodeType="mainSeq">'
            f'<p:childTnLst>{"".join(beat_xmls)}</p:childTnLst>'
            f'</p:cTn>'
            f'<p:prevCondLst><p:cond evt="onPrev" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:prevCondLst>'
            f'<p:nextCondLst><p:cond evt="onNext" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:nextCondLst>'
            f'</p:seq>'
            f'</p:childTnLst>'
            f'</p:cTn>'
            f'</p:par>'
            f'</p:tnLst>'
            f'{bld_xml}'
            f'</p:timing>'
        )
        timing_el = etree.fromstring(timing_str)
        self._insert_in_sld(timing_el, slot="timing")

    def _build_behaviors(self, act: AnimAction, alloc_id) -> Tuple[str, str, int, int]:
        spid = act.spid
        dur = act.dur_ms
        if act.effect == "pulse":
            bid = alloc_id()
            xml = (
                f'<p:animScale>'
                f'<p:cBhvr>'
                f'<p:cTn id="{bid}" dur="{min(dur, 320)}" autoRev="1"/>'
                f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
                f'</p:cBhvr>'
                f'<p:by x="105000" y="105000"/>'
                f'</p:animScale>'
            )
            return xml, "emph", 26, 0

        set_id = alloc_id()
        set_xml = (
            f'<p:set>'
            f'<p:cBhvr>'
            f'<p:cTn id="{set_id}" dur="1" fill="hold">'
            f'<p:stCondLst><p:cond delay="0"/></p:stCondLst>'
            f'</p:cTn>'
            f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
            f'<p:attrNameLst><p:attrName>style.visibility</p:attrName></p:attrNameLst>'
            f'</p:cBhvr>'
            f'<p:to><p:strVal val="visible"/></p:to>'
            f'</p:set>'
        )

        if act.effect == "fade":
            fid = alloc_id()
            fx = (
                f'<p:animEffect transition="in" filter="fade">'
                f'<p:cBhvr><p:cTn id="{fid}" dur="{dur}"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr>'
                f'</p:animEffect>'
            )
            return set_xml + fx, "entr", 10, 0

        if act.effect == "wipe_right":
            wid = alloc_id()
            fx = (
                f'<p:animEffect transition="in" filter="wipe(left)">'
                f'<p:cBhvr><p:cTn id="{wid}" dur="{dur}"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr>'
                f'</p:animEffect>'
            )
            return set_xml + fx, "entr", 22, 8

        if act.effect == "float_right":
            fid = alloc_id()
            mid = alloc_id()
            fx = (
                f'<p:animEffect transition="in" filter="fade">'
                f'<p:cBhvr><p:cTn id="{fid}" dur="{dur}"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr>'
                f'</p:animEffect>'
                f'<p:anim calcmode="lin" valueType="num">'
                f'<p:cBhvr additive="base">'
                f'<p:cTn id="{mid}" dur="{dur}" fill="hold"/>'
                f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
                f'<p:attrNameLst><p:attrName>ppt_x</p:attrName></p:attrNameLst>'
                f'</p:cBhvr>'
                f'<p:tavLst>'
                f'<p:tav tm="0"><p:val><p:strVal val="#ppt_x-0.022"/></p:val></p:tav>'
                f'<p:tav tm="100000"><p:val><p:strVal val="#ppt_x"/></p:val></p:tav>'
                f'</p:tavLst>'
                f'</p:anim>'
            )
            return set_xml + fx, "entr", 42, 8

        # Default: smooth Keynote-style float_up + fade
        fid = alloc_id()
        mid = alloc_id()
        fx = (
            f'<p:animEffect transition="in" filter="fade">'
            f'<p:cBhvr><p:cTn id="{fid}" dur="{dur}"/><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr>'
            f'</p:animEffect>'
            f'<p:anim calcmode="lin" valueType="num">'
            f'<p:cBhvr additive="base">'
            f'<p:cTn id="{mid}" dur="{dur}" fill="hold"/>'
            f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'
            f'<p:attrNameLst><p:attrName>ppt_y</p:attrName></p:attrNameLst>'
            f'</p:cBhvr>'
            f'<p:tavLst>'
            f'<p:tav tm="0"><p:val><p:strVal val="#ppt_y+0.028"/></p:val></p:tav>'
            f'<p:tav tm="100000"><p:val><p:strVal val="#ppt_y"/></p:val></p:tav>'
            f'</p:tavLst>'
            f'</p:anim>'
        )
        return set_xml + fx, "entr", 42, 4

    def _insert_in_sld(self, el, slot: str) -> None:
        """Maintain strict ECMA-376 CT_Slide order: cSld, clrMapOvr?, transition?, timing?, extLst?"""
        sld = self.slide._element
        order = {"cSld": 0, "clrMapOvr": 1, "transition": 2, "AlternateContent": 2, "timing": 3, "extLst": 4}
        target_rank = 2 if slot == "transition" else 3
        for idx, child in enumerate(list(sld)):
            ln = etree.QName(child).localname
            if order.get(ln, 99) > target_rank:
                sld.insert(idx, el)
                return
        sld.append(el)


# ==============================================================================
# High-Craft Visual Component Helpers
# ==============================================================================
def set_slide_bg(slide, color: RGBColor) -> None:
    bg = slide.background
    fill = bg.fill
    fill.solid()
    fill.fore_color.rgb = color


def set_run_font(run, size_pt: float, color: RGBColor = C_INK, bold: bool = False, italic: bool = False, font_name: str = FONT_CN) -> None:
    run.font.size = Pt(size_pt)
    run.font.color.rgb = color
    run.font.bold = bold
    run.font.italic = italic
    run.font.name = font_name
    # Also set East Asian typeface explicitly on <a:ea> so Chinese glyphs render in PingFang SC everywhere
    rPr = run._r.get_or_add_rPr()
    for tag in ("latin", "ea", "cs"):
        qtag = f"{{{A_NS}}}{tag}"
        existing = rPr.find(qtag)
        if existing is not None:
            rPr.remove(existing)
        el = etree.SubElement(rPr, qtag)
        el.set("typeface", font_name)


def add_rect(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    fill: Optional[RGBColor] = C_WHITE,
    border: Optional[RGBColor] = C_BORDER,
    border_pt: float = 1.0,
    radius: float = 0.04,
    name: Optional[str] = None,
):
    shp_type = MSO_SHAPE.ROUNDED_RECTANGLE if radius > 0 else MSO_SHAPE.RECTANGLE
    shp = slide.shapes.add_shape(shp_type, Inches(x), Inches(y), Inches(w), Inches(h))
    if radius > 0 and len(shp.adjustments) > 0:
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


def add_textbox(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    lines: Sequence[Tuple[str, float, RGBColor, bool]],
    *,
    align: PP_ALIGN = PP_ALIGN.LEFT,
    anchor: MSO_ANCHOR = MSO_ANCHOR.TOP,
    line_spacing: float = 1.24,
    space_after_pt: float = 3.0,
    name: Optional[str] = None,
):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = Inches(0.04)
    tf.margin_right = Inches(0.04)
    tf.margin_top = Inches(0.03)
    tf.margin_bottom = Inches(0.03)
    for i, (txt, sz, col, bld) in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = line_spacing
        p.space_after = Pt(space_after_pt if i < len(lines) - 1 else 0)
        r = p.add_run()
        r.text = txt
        set_run_font(r, sz, col, bold=bld)
    return tb


def add_card(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    title: str,
    bullets: Sequence[str],
    accent: RGBColor = C_BLUE,
    fill: RGBColor = C_WHITE,
    border: RGBColor = C_BORDER,
    title_size: float = 14.0,
    body_size: float = 11.5,
    title_color: Optional[RGBColor] = None,
    body_color: RGBColor = C_SLATE,
    badge: Optional[str] = None,
    left_stripe: bool = True,
    name: Optional[str] = None,
):
    """Single-shape richly formatted card (so Morph and `<p:timing>` animate it as one clean atomic unit!)."""
    card = add_rect(slide, x, y, w, h, fill=fill, border=border, border_pt=1.15, radius=0.045, name=name)
    tf = card.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.TOP
    tf.margin_left = Inches(0.18 if left_stripe else 0.15)
    tf.margin_right = Inches(0.14)
    tf.margin_top = Inches(0.12)
    tf.margin_bottom = Inches(0.10)

    p0 = tf.paragraphs[0]
    p0.alignment = PP_ALIGN.LEFT
    p0.line_spacing = 1.18
    p0.space_after = Pt(5.0 if bullets else 0.0)
    if badge:
        rb = p0.add_run()
        rb.text = f"【{badge}】 "
        set_run_font(rb, title_size - 0.5, accent, bold=True)
    rt = p0.add_run()
    rt.text = title
    set_run_font(rt, title_size, title_color or C_INK, bold=True)

    for idx, btxt in enumerate(bullets):
        p = tf.add_paragraph()
        p.alignment = PP_ALIGN.LEFT
        p.line_spacing = 1.24
        p.space_after = Pt(3.2 if idx < len(bullets) - 1 else 0.0)
        r = p.add_run()
        r.text = btxt
        set_run_font(r, body_size, body_color, bold=False)

    if left_stripe:
        add_rect(slide, x + 0.01, y + 0.10, 0.055, max(0.22, h - 0.20), fill=accent, border=None, radius=0.3)
    return card


def add_kpi_card(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    number: str,
    label: str,
    sub: str = "",
    accent: RGBColor = C_BLUE,
    fill: RGBColor = C_WHITE,
    border: Optional[RGBColor] = None,
    num_size: float = 24.0,
    dark: bool = False,
    name: Optional[str] = None,
):
    card = add_rect(
        slide, x, y, w, h,
        fill=fill,
        border=border or accent,
        border_pt=1.25,
        radius=0.055,
        name=name,
    )
    tf = card.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = Inches(0.12)
    tf.margin_right = Inches(0.12)
    tf.margin_top = Inches(0.06)
    tf.margin_bottom = Inches(0.06)

    p0 = tf.paragraphs[0]
    p0.alignment = PP_ALIGN.CENTER
    p0.line_spacing = 1.08
    p0.space_after = Pt(2.5)
    r0 = p0.add_run()
    r0.text = number
    set_run_font(r0, num_size, accent, bold=True)

    p1 = tf.paragraphs[1] if len(tf.paragraphs) > 1 else tf.add_paragraph()
    p1.alignment = PP_ALIGN.CENTER
    p1.line_spacing = 1.15
    p1.space_after = Pt(1.5 if sub else 0)
    r1 = p1.add_run()
    r1.text = label
    set_run_font(r1, 11.5, C_WHITE if dark else C_INK, bold=True)

    if sub:
        p2 = tf.add_paragraph()
        p2.alignment = PP_ALIGN.CENTER
        p2.line_spacing = 1.15
        r2 = p2.add_run()
        r2.text = sub
        set_run_font(r2, 9.8, RGBColor(0xCB, 0xD5, 0xE1) if dark else C_SLATE, bold=False)
    return card


def add_pic_contained(
    slide,
    img_path: Path,
    x: float,
    y: float,
    max_w: float,
    max_h: float,
    *,
    frame_fill: Optional[RGBColor] = C_WHITE,
    frame_border: Optional[RGBColor] = C_BORDER,
    pad: float = 0.08,
    name: Optional[str] = None,
):
    from PIL import Image
    with Image.open(img_path) as im:
        pw, ph = im.size
    frame = None
    if frame_fill is not None or frame_border is not None:
        frame = add_rect(slide, x, y, max_w, max_h, fill=frame_fill, border=frame_border, border_pt=1.0, radius=0.03)
    avail_w = max_w - 2 * pad
    avail_h = max_h - 2 * pad
    aspect = pw / ph
    if avail_w / avail_h > aspect:
        h = avail_h
        w = h * aspect
    else:
        w = avail_w
        h = w / aspect
    px = x + (max_w - w) / 2
    py = y + (max_h - h) / 2
    pic = slide.shapes.add_picture(str(img_path), Inches(px), Inches(py), width=Inches(w), height=Inches(h))
    if name:
        pic.name = name
    return pic, frame


def add_slide_chrome(
    slide,
    slide_no: int,
    total_slides: int,
    section_tag: str,
    title: str,
    subtitle: str = "",
    *,
    dark: bool = False,
) -> Tuple[int, int]:
    """Consistent header + bottom progress chrome; returns (tag_spid, title_spid)."""
    set_slide_bg(slide, C_DARK_BG if dark else C_LIGHT_BG)

    # Top accent bar
    add_rect(slide, 0.0, 0.0, SLIDE_W, 0.055, fill=C_CYAN if dark else C_NAVY, border=None, radius=0)

    # Section tag pill
    pill = add_rect(
        slide, 0.48, 0.20, 2.35, 0.30,
        fill=RGBColor(0x17, 0x36, 0x5D) if dark else C_NAVY,
        border=C_CYAN if dark else None,
        border_pt=0.8 if dark else 0,
        radius=0.25,
    )
    ptf = pill.text_frame
    ptf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = ptf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = section_tag
    set_run_font(r, 10.5, C_GOLD if dark else C_WHITE, bold=True)

    # Title + optional subtitle (sized cleanly so single-line titles never wrap onto cards)
    t_sz = 20.0 if len(title) >= 26 else 21.2
    t_lines = [(title, t_sz, C_WHITE if dark else C_INK, True)]
    if subtitle:
        s_sz = 10.4 if len(subtitle) >= 48 else 11.0
        t_lines.append((subtitle, s_sz, RGBColor(0x94, 0xA3, 0xB8) if dark else C_SLATE, False))
    tb = add_textbox(slide, 2.96, 0.15 if subtitle else 0.19, 9.92, 0.78, t_lines, line_spacing=1.14, space_after_pt=1.8)

    # Header divider line
    add_rect(
        slide, 0.48, 0.98, 12.37, 0.015,
        fill=C_DARK_BORDER if dark else C_BORDER, border=None, radius=0,
    )

    # Bottom progress bar + footer
    prog_y = 7.18
    add_rect(slide, 0.48, prog_y, 12.37, 0.04, fill=C_DARK_CARD if dark else RGBColor(0xE2, 0xE8, 0xF0), border=None, radius=0)
    add_rect(slide, 0.48, prog_y, 12.37 * (slide_no / total_slides), 0.04, fill=C_CYAN if dark else C_BLUE, border=None, radius=0)

    foot_col = RGBColor(0x94, 0xA3, 0xB8) if dark else C_MUTED
    add_textbox(
        slide, 0.48, 7.23, 8.5, 0.24,
        [("安徽铁建工程有限公司  |  高铁两期土方约束 TIN 软件应用与精度分析  |  蒋志伟、李邵岩", 9.2, foot_col, False)],
    )
    add_textbox(
        slide, 11.45, 7.23, 1.40, 0.24,
        [(f"{slide_no:02d} / {total_slides:02d}", 9.8, C_GOLD if dark else C_NAVY, True)],
        align=PP_ALIGN.RIGHT,
    )
    return pill.shape_id, tb.shape_id


# ==============================================================================
# Build All 16 Slides with Choreography
# ==============================================================================
def build_presentation() -> Presentation:
    prs = Presentation()
    prs.slide_width = Inches(SLIDE_W)
    prs.slide_height = Inches(SLIDE_H)
    blank = prs.slide_layouts[6]
    total = 16

    # --------------------------------------------------------------------------
    # SLIDE 1: Hero Cover (Dark Flagship Theme)
    # --------------------------------------------------------------------------
    s1 = prs.slides.add_slide(blank)
    set_slide_bg(s1, C_DARK_BG)
    add_rect(s1, 0.0, 0.0, SLIDE_W, 0.08, fill=C_CYAN, border=None, radius=0)
    add_rect(s1, 0.0, 7.42, SLIDE_W, 0.08, fill=C_GOLD, border=None, radius=0)

    tag1 = add_rect(s1, 0.62, 0.68, 4.35, 0.38, fill=C_DARK_CARD, border=C_CYAN, border_pt=1.1, radius=0.25)
    tf = tag1.text_frame
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = "铁路工程测量 × 三维地形建模与土方计算 技术汇报"
    set_run_font(r, 11.5, C_CYAN, bold=True)

    title1 = add_textbox(
        s1, 0.60, 1.28, 6.25, 2.35,
        [
            ("高铁两期土方约束 TIN", 34.0, C_WHITE, True),
            ("软件应用与精度分析", 34.0, C_GOLD, True),
            ("跨平台 C++20 约束三角网算量软件研制\n及美国加州高铁（CAHSR）两期 1 m 激光雷达 DEM 对比试验", 13.5, RGBColor(0xCB, 0xD5, 0xE1), False),
        ],
        line_spacing=1.22,
        space_after_pt=8.0,
    )

    k1 = add_kpi_card(s1, 0.62, 3.98, 1.95, 1.32, number="0.1~0.2 ms", label="桌面端构网耗时", sub="面积差 <10⁻¹⁰ m²", accent=C_CYAN, fill=C_DARK_CARD, border=C_DARK_BORDER, num_size=17.5, dark=True)
    k2 = add_kpi_card(s1, 2.70, 3.98, 1.95, 1.32, number="0.68%", label="约束 TIN 收敛误差", sub="α=1.69 vs 格网 7.8% 下限", accent=C_GOLD, fill=C_DARK_CARD, border=C_DARK_BORDER, num_size=22.0, dark=True)
    k3 = add_kpi_card(s1, 4.78, 3.98, 1.95, 1.32, number="29.6 万", label="稳定像元基准配准", sub="改正 −80.86 mm 沉降差", accent=RGBColor(0x34, 0xD3, 0x99), fill=C_DARK_CARD, border=C_DARK_BORDER, num_size=21.0, dark=True)

    auth1 = add_rect(s1, 0.62, 5.66, 6.12, 1.15, fill=C_DARK_CARD, border=C_DARK_BORDER, border_pt=1.0, radius=0.05)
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

    hero_pic, hero_frame = add_pic_contained(
        s1, ASSET_DIR / "hero_cover_map.png", 6.95, 0.85, 5.82, 5.96,
        frame_fill=C_DARK_CARD, frame_border=C_DARK_BORDER, pad=0.10,
    )

    an1 = SlideAnimator(s1)
    an1.set_transition("fade", 700)
    an1.add_beat([
        AnimAction(tag1.shape_id, "float_right", 0, 420),
        AnimAction(title1.shape_id, "float_up", 120, 500),
        AnimAction(hero_frame.shape_id, "fade", 200, 450, is_shape_text=False),
        AnimAction(hero_pic.shape_id, "fade", 240, 520, is_shape_text=False),
        AnimAction(k1.shape_id, "float_up", 360, 440),
        AnimAction(k2.shape_id, "float_up", 470, 440),
        AnimAction(k3.shape_id, "float_up", 580, 440),
        AnimAction(auth1.shape_id, "float_up", 700, 450),
    ], auto_on_enter=True)
    an1.commit()

    # --------------------------------------------------------------------------
    # SLIDE 2: Engineering Pain Points (Morph Source -> Slide 3!)
    # --------------------------------------------------------------------------
    s2 = prs.slides.add_slide(blank)
    p_sp, t_sp = add_slide_chrome(
        s2, 2, total, "01 工程背景与问题",
        "复杂高铁工点两期土方收方的四类主要误差问题",
        "跨线立交引道、狭长排水边沟与高填深挖转换地段传统方格网与横断面法产生偏差的原因",
    )

    c2_1 = add_card(
        s2, 0.48, 1.18, 6.02, 2.25,
        badge="问题 01", title="非凸边界跨接越界与正交方格锯齿",
        bullets=[
            "• 跨线立交既有铁路通道（46 m 宽凹口）与楔形变宽坡脚呈明显非凸形态；",
            "• 无约束凸包 TIN 产生 +35.74% 超额跨接面积（多计 30 402.8 m²）；",
            "• 未裁剪 5 m / 10 m 外接规则方格网使西引道计算面积多出 12.0% 与 22.7%。",
        ],
        accent=C_RED, fill=C_WHITE, name="!!morph_card_1",
    )
    c2_2 = add_card(
        s2, 6.83, 1.18, 6.02, 2.25,
        badge="问题 02", title="跨零填挖正负抵消与 IDW 重采样平滑",
        bullets=[
            "• 挖填分离 max(±h, 0) 为凸函数，四角均高或单元均高在跨零带引起正负抵消；",
            "• 独立规则方格网需对离散测点做 IDW 插值，平滑陡坎与狭长排水沟底；",
            "• 2~20 m 独立方格网在西引道边沟挖方相对误差达 14.39%~66.94%。",
        ],
        accent=C_AMBER, fill=C_WHITE, name="!!morph_card_2",
    )
    c2_3 = add_card(
        s2, 0.48, 3.62, 6.02, 2.25,
        badge="问题 03", title="跨期高程基准偏置与空间相关误差传播",
        bullets=[
            "• 区域地面沉降或期次水准差异 δ 按面积累积为 ΔV = A·δ 的系统净方偏差；",
            "• 本工点 −80.86 mm 未改正偏移可引入 +6 880 m³（+33.2%）净方系统偏差；",
            "• RTK 空间相关误差（Lc=100 m）使净方标准差较独立白噪声增大 18.8 倍。",
        ],
        accent=C_TEAL, fill=C_WHITE, name="!!morph_card_3",
    )
    c2_4 = add_card(
        s2, 6.83, 3.62, 6.02, 2.25,
        badge="问题 04", title="百万米大坐标浮点舍入退化与评测口径局限",
        bullets=[
            "• UTM / CGCS2000 百万米级坐标占据双精度逾 20 位尾数，全局鞋带式误判率达 78%；",
            "• 既有研究多采用“单期地形 + 人工设定设计面”，缺少真实两期施工地形验证；",
            "• 部分文献“先构 TIN 再于其上采高算格网”，掩盖了独立方格网重采样偏差。",
        ],
        accent=C_BLUE, fill=C_WHITE, name="!!morph_card_4",
    )

    bar2 = add_card(
        s2, 0.48, 6.06, 12.37, 0.92,
        badge="技术路线", title="针对边界裁剪、跨零剖分、基准配准与大坐标几何判号四个环节，构建 C++20 约束 TIN 计算与误差评估软件",
        bullets=[],
        accent=C_NAVY, fill=C_SOFT_BLUE, border=C_BLUE, title_size=13.2, left_stripe=True,
    )

    an2 = SlideAnimator(s2)
    an2.set_transition("fade", 650)
    an2.add_beat([AnimAction(p_sp, "fade", 0, 350), AnimAction(t_sp, "float_right", 80, 420)], auto_on_enter=True)
    an2.add_beat([
        AnimAction(c2_1.shape_id, "float_up", 0, 440),
        AnimAction(c2_2.shape_id, "float_up", 130, 440),
        AnimAction(c2_3.shape_id, "float_up", 260, 440),
        AnimAction(c2_4.shape_id, "float_up", 390, 440),
    ])
    an2.add_beat([AnimAction(bar2.shape_id, "float_up", 0, 450)])
    an2.commit()

    # --------------------------------------------------------------------------
    # SLIDE 3: First-Principles 4-Source -> 3-Channel Mapping (MORPH TARGET!)
    # --------------------------------------------------------------------------
    s3 = prs.slides.add_slide(blank)
    add_slide_chrome(
        s3, 3, total, "01 误差来源与模块设计",
        "两期土方四类误差来源与 tin-earthwork 三大模块对应关系",
        "体积积分 V± = ∬Ω max(0, ±h) dA 的四个计算环节 → 三大 C++20 功能模块 → 四项工程输出成果",
    )

    # Column headers
    add_textbox(s3, 0.48, 1.08, 3.10, 0.34, [("① 四类计算误差来源", 11.5, C_RED, True)], align=PP_ALIGN.CENTER)
    add_textbox(s3, 3.85, 1.08, 5.85, 0.34, [("② 自研 C++20 软件三大核心模块", 11.5, C_NAVY, True)], align=PP_ALIGN.CENTER)
    add_textbox(s3, 9.98, 1.08, 2.87, 0.34, [("③ 现场交付成果", 11.5, C_TEAL, True)], align=PP_ALIGN.CENTER)

    # Morphed Left Column
    m_specs = [
        ("!!morph_card_1", "源 1：计算域边界失真 Ω", ["凸包跨接越界 / 方格斜边锯齿"], C_RED, C_SOFT_RED),
        ("!!morph_card_2", "源 2：跨零与重采样偏差", ["均高正负抵消 / IDW 平滑削峰"], C_AMBER, C_SOFT_AMBER),
        ("!!morph_card_3", "源 3：基准偏置与相关误差", ["A·δ 系统偏置 / 半波整流正偏"], C_TEAL, C_SOFT_TEAL),
        ("!!morph_card_4", "源 4：大坐标浮点舍入", ["百万米坐标 >20 位尾数占用"], C_BLUE, C_SOFT_BLUE),
    ]
    for i, (mname, mt, mb, mac, mfc) in enumerate(m_specs):
        add_card(
            s3, 0.48, 1.48 + i * 1.40, 3.10, 1.24,
            title=mt, bullets=mb, accent=mac, fill=mfc, border=mac,
            title_size=12.8, body_size=10.8, name=mname,
        )

    # Center Column: 3 Software Modules
    ch1 = add_card(
        s3, 3.85, 1.46, 5.85, 1.74,
        badge="模块 1", title="C++20 约束 TIN 几何构网与算量引擎",
        bullets=[
            "• 包围盒归一化 + BRIO & Hilbert 局部性构网（提速 23.4~41.1×）",
            "• 快滤 → 106-bit 双双精度 FMA → 定长数组 Shewchuk 展开（1.2 万组无误判）",
            "• 奇偶射线凹边界裁剪 + 跨零混合三角形沿边截距解析剖分",
        ],
        accent=C_NAVY, fill=C_WHITE, border=C_NAVY, title_size=13.0, body_size=10.2,
    )
    ch2 = add_card(
        s3, 3.85, 3.34, 5.85, 1.74,
        badge="模块 2", title="两期基准配准与不确定度评定模块",
        bullets=[
            "• 外围稳定地物中位数配准（改正 −80.86 mm 偏置，抑制 A·δ 系统偏差）",
            "• 留出子集 Richardson 外推纠偏（挖填 RMSE 降 43%~71%，95% 置信区间）",
            "• 空间相关 RTK 误差传播与零线半波整流解析计算（差值 <5.3×10⁻⁴%）",
        ],
        accent=C_TEAL, fill=C_WHITE, border=C_TEAL, title_size=13.0, body_size=10.2,
    )
    ch3 = add_card(
        s3, 3.85, 5.22, 5.85, 1.74,
        badge="模块 3", title="外业靶向补测与机载点云保精度抽稀",
        bullets=[
            "• 曲率加权细分收益 g_T：生成优先补测坐标（测试算例平均 2.4~3.8 轮达标）",
            "• 分割共形变化显著性检验：样本外不变像元误报率由 31.21% 降至 4.91%",
            "• 分批贪心容差抽稀：20 万点保留 3.2%~15.5%，最大残差 ≤ τ（低 18~50×）",
        ],
        accent=C_RED, fill=C_WHITE, border=C_RED, title_size=13.0, body_size=10.2,
    )

    # Right Column: 4 Engineering Deliverables
    delivs = [
        ("两期土方计算明细书", ["挖 V+ / 填 V− / 净方 S", "边界面积残差 <10⁻¹⁰ m²"], C_NAVY),
        ("基准配准与误差报告", ["沉降偏置诊断 / 95% CI", "显著变化区方量统计"], C_TEAL),
        ("外业加密补测坐标表", ["高曲率优先补测 (E, N, 估Z)", "导入手簿复测"], C_RED),
        ("多格式 CAD/BIM 成果", ["R12 DXF / 南方 CASS DAT", "LandXML 1.2 / OBJ / GLB"], C_BLUE),
    ]
    d_cards = []
    for i, (dt, db, dac) in enumerate(delivs):
        dc = add_card(
            s3, 9.98, 1.48 + i * 1.40, 2.87, 1.24,
            title=dt, bullets=db, accent=dac, fill=C_WHITE, border=C_BORDER,
            title_size=12.5, body_size=10.5,
        )
        d_cards.append(dc)

    an3 = SlideAnimator(s3)
    an3.set_transition("morph", 900)
    an3.add_beat([
        AnimAction(ch1.shape_id, "float_right", 100, 460),
        AnimAction(ch2.shape_id, "float_right", 240, 460),
        AnimAction(ch3.shape_id, "float_right", 380, 460),
    ], auto_on_enter=True)
    an3.add_beat([
        AnimAction(d_cards[0].shape_id, "float_right", 0, 400),
        AnimAction(d_cards[1].shape_id, "float_right", 110, 400),
        AnimAction(d_cards[2].shape_id, "float_right", 220, 400),
        AnimAction(d_cards[3].shape_id, "float_right", 330, 400),
    ])
    an3.commit()

    # --------------------------------------------------------------------------
    # SLIDE 4: Software Architecture & Dual-End Engineering Ecosystem
    # --------------------------------------------------------------------------
    s4 = prs.slides.add_slide(blank)
    p4, t4 = add_slide_chrome(
        s4, 4, total, "02 软件工程架构",
        "tin-earthwork 跨平台 C++20 双端一体软件架构",
        "共享零第三方重依赖 C++20 数值内核 + 南方 CASS 风格硬件加速桌面工作站 + 批处理命令行端",
    )

    in_box = add_card(
        s4, 0.48, 1.22, 2.75, 4.45,
        badge="输入层", title="多源铁路测绘数据直读",
        bullets=[
            "• RTK 外业手簿 CSV / Excel",
            "• 南方 CASS 标准 DAT 点表",
            "• 无人机/机载 LAS 裸地点云",
            "• AutoCAD R12/2000 DXF 边界",
            "• .tinproj.json 工程快照",
            "• 自动重号剔除、界外点拦截与简单多边形自交拓扑检核",
        ],
        accent=C_BLUE, fill=C_WHITE, title_size=13.5, body_size=11.2,
    )

    core_box = add_card(
        s4, 3.48, 1.22, 5.15, 4.45,
        badge="核心层", title="共享 C++20 数值内核（libtin_earthwork_core）",
        bullets=[
            "1. 空间索引与高速构网：包围盒归一化 + Hilbert 曲线分桶 + BRIO 偏置随机插入，L1/L2 缓存高命中；",
            "2. 三级精确几何谓词：orient2d & 四次齐次 incircle 自适应升级，根除百万米坐标退化死循环；",
            "3. 非凸裁剪与特征约束：凸耳内对角线严格内点定位 + 奇偶射线裁剪 + 刚性特征线强制嵌入；",
            "4. 精确归约与两期对比：compare 两期配准差值模式 + Neumaier 补偿求和 + 多线程确定性分块归约。",
        ],
        accent=C_NAVY, fill=C_SOFT_BLUE, border=C_NAVY, title_size=14.0, body_size=11.2,
    )

    gui_box = add_card(
        s4, 8.88, 1.22, 3.97, 2.12,
        badge="桌面端", title="tin_earthwork_cass 工作站",
        bullets=[
            "• macOS (Metal) & Windows (D3D11) 60 FPS 渲染",
            "• 四步工程流程导航 + CAD 命令行（F5 / LIGHT / 3D / GRID / PROFILE / UNCERT）",
            "• 八级深度直方图与逐三角形点击定位溯源",
        ],
        accent=C_TEAL, fill=C_WHITE, title_size=13.5, body_size=10.8,
    )
    cli_box = add_card(
        s4, 8.88, 3.55, 3.97, 2.12,
        badge="批处理端", title="tin_earthwork_cli 自动化引擎",
        bullets=[
            "• 共享同一 C++20 静态库，结果逐位一致",
            "• 支撑 50 万级机载激光雷达点云亚秒级构网、蒙特卡洛仿真与 CI 回归核验",
            "• 一键批量导出 DXF / LandXML / JSON 审计包",
        ],
        accent=C_RED, fill=C_WHITE, title_size=13.5, body_size=10.8,
    )

    ver_bar = add_kpi_card(
        s4, 0.48, 5.88, 12.37, 1.08,
        number="C++20 内核 vs Python 双精度参考实现：挖填方量差值 ≤ 3.1×10⁻⁷ m³",
        label="加州高铁 CP1 双工况核验：计算面积与多边形边界差值 < 4.4×10⁻¹¹ m²，8 线程并行归约尾差 ≤ 3.15×10⁻⁵ m³",
        accent=C_TEAL, fill=C_SOFT_TEAL, border=C_TEAL, num_size=17.2,
    )

    an4 = SlideAnimator(s4)
    an4.set_transition("fade", 650)
    an4.add_beat([AnimAction(p4, "fade", 0, 350), AnimAction(t4, "float_right", 80, 420)], auto_on_enter=True)
    an4.add_beat([
        AnimAction(in_box.shape_id, "float_right", 0, 440),
        AnimAction(core_box.shape_id, "float_right", 160, 460),
        AnimAction(gui_box.shape_id, "float_right", 320, 440),
        AnimAction(cli_box.shape_id, "float_right", 440, 440),
    ])
    an4.add_beat([
        AnimAction(ver_bar.shape_id, "float_up", 0, 450),
        AnimAction(ver_bar.shape_id, "pulse", 500, 280),
    ])
    an4.commit()

    # --------------------------------------------------------------------------
    # SLIDE 5: Core Math I — 3-Stage Adaptive Exact Geometric Predicates
    # --------------------------------------------------------------------------
    s5 = prs.slides.add_slide(blank)
    p5, t5 = add_slide_chrome(
        s5, 5, total, "03 核心数学模型（一）",
        "百万米大坐标三级自适应精确几何谓词与非凸边界裁剪",
        "抑制 UTM 11N / CGCS2000 大坐标下 IEEE-754 双精度尾数消减引发的构网判号误判与翻边异常",
    )

    why5 = add_card(
        s5, 0.48, 1.18, 12.37, 1.18,
        badge="浮点舍入机理", title="大坐标有效位占用：E ≈ 2.54×10⁵ m，N ≈ 4.06×10⁶ m（双精度 53 bit 尾数被整数占去逾 20 bit）",
        bullets=[
            "直接计算二次定向行列式 D(a,b,c) = (bx−ax)(cy−ay) − (by−ay)(cx−ax) 或四次齐次空外接圆行列式 incircle(a,b,c,d)，在近共线坡脚点与规则格点处易出现有效位相消，引起局部拓扑异常。",
        ],
        accent=C_RED, fill=C_SOFT_RED, border=C_RED, title_size=13.5, body_size=11.0,
    )

    st1 = add_card(
        s5, 0.48, 2.58, 3.92, 2.90,
        badge="Stage 1", title="包围盒归一化 + 快滤",
        bullets=[
            "• 先按测区包围盒尺度平移缩放至局部无量纲区间 [0, 1]²；",
            "• 执行硬件双精度行列式 D(a,b,c) 并对比动态半静态舍入误差界 ε_bound；",
            "• 处理 >99.9% 常规点集，单次调用平均 1.54 ns。",
        ],
        accent=C_BLUE, fill=C_WHITE, title_size=14.0, body_size=11.2,
    )
    st2 = add_card(
        s5, 4.70, 2.58, 3.92, 2.90,
        badge="Stage 2", title="106-bit 双双精度 FMA",
        bullets=[
            "• 当 |D| 落入双精度不确定带时，升级至 Dekker 双双精度（Double-Double, hi+lo）；",
            "• 利用硬件乘加指令 std::fma(a, b, -p) 保留乘法舍入尾项；",
            "• 覆盖 orient2d 与四次 incircle_ccw 临界判号。",
        ],
        accent=C_AMBER, fill=C_WHITE, title_size=14.0, body_size=11.2,
    )
    st3 = add_card(
        s5, 8.93, 2.58, 3.92, 2.90,
        badge="Stage 3", title="定长数组 Shewchuk 展开",
        bullets=[
            "• 针对 < 2⁻¹⁰⁶ 近共线/共圆退化格点，转入冷路径 TIN_NOINLINE_COLD；",
            "• 栈上定长数组执行零消除精确浮点展开（zero-eliminating expansion）与 2ᵏ 防溢缩放；",
            "• 无堆内存动态分配，保证退化格点判号符号准确。",
        ],
        accent=C_TEAL, fill=C_SOFT_TEAL, border=C_TEAL, title_size=14.0, body_size=11.2,
    )

    clip5 = add_card(
        s5, 0.48, 5.70, 12.37, 1.25,
        badge="非凸边界裁剪", title="C / U / W 形凹多边形收方域边界裁剪（计算面积残差 < 10⁻¹⁰ m²）",
        bullets=[
            "依据简单多边形凸耳/内对角线定理构造严格内点（避免凹多边形质心落入界外），结合精确谓词守护的射线奇偶法则与边界交点细分，剔除既有铁路跨线通道等凹口外侧的跨接三角形。",
        ],
        accent=C_NAVY, fill=C_WHITE, border=C_NAVY, title_size=13.5, body_size=11.0,
    )

    an5 = SlideAnimator(s5)
    an5.set_transition("fade", 650)
    an5.add_beat([
        AnimAction(p5, "fade", 0, 350),
        AnimAction(t5, "float_right", 80, 420),
        AnimAction(why5.shape_id, "float_up", 180, 440),
    ], auto_on_enter=True)
    an5.add_beat([
        AnimAction(st1.shape_id, "float_right", 0, 440),
        AnimAction(st2.shape_id, "float_right", 160, 440),
        AnimAction(st3.shape_id, "float_right", 320, 440),
    ])
    an5.add_beat([AnimAction(clip5.shape_id, "float_up", 0, 440)])
    an5.commit()

    # --------------------------------------------------------------------------
    # SLIDE 6: Core Math II — Exact Zero-Line Split vs 4-Corner IDW Grid
    # --------------------------------------------------------------------------
    s6 = prs.slides.add_slide(blank)
    p6, t6 = add_slide_chrome(
        s6, 6, total, "03 核心数学模型（二）",
        "跨零填挖线闭式解析剖分 vs 独立规则方格网三重误差机理",
        "从凸泛函 Jensen 不等式严格证明：为什么未剖分单元与四角均高方格网必然低估真实挖填分量？",
    )

    pic6, frm6 = add_pic_contained(
        s6, ASSET_DIR / "zero_line_math_diagram.png", 0.48, 1.18, 7.35, 4.15,
        frame_fill=C_WHITE, frame_border=C_BORDER, pad=0.08,
    )

    eq6_1 = add_card(
        s6, 8.02, 1.16, 4.83, 2.02,
        badge="定理与式(2)~(4)", title="跨零混合三角形闭式解析体积",
        bullets=[
            "• 线性形函数净方守恒：S = V+ − V− = (A/3)(d₁+d₂+d₃)",
            "• Jensen 不等式：max(S/A, 0)·A ≤ ∬ max(h, 0) dA = V+",
            "• 一正两负（+p, −q, −r）：V+ = A·p³/[3(p+q)(p+r)]，V− = V+ − S",
            "• 一负两正对称；顶点 d_k=0 自然退化闭合，零迭代误差。",
        ],
        accent=C_NAVY, fill=C_SOFT_BLUE, border=C_NAVY, title_size=13.0, body_size=10.2,
    )
    eq6_2 = add_card(
        s6, 8.02, 3.30, 4.83, 2.08,
        badge="对比式(5)", title="独立方格网（IDW 四角均高）三重失真",
        bullets=[
            "• 独立方格算子：h̄_c = (1/4)∑ ĥ_IDW(q_{c,r})，V+ = Δs²∑ max(h̄_c, 0)",
            "• 误差 1：二次 IDW（k=4, p=2）重采样削平陡坎与排水沟底；",
            "• 误差 2：跨零方格内四角正负高差先取平均，挖填直接相消；",
            "• 误差 3：正交网格切割斜向凹边界产生固有锯齿误差地板。",
        ],
        accent=C_RED, fill=C_SOFT_RED, border=C_RED, title_size=13.0, body_size=10.2,
    )

    key6 = add_card(
        s6, 0.48, 5.54, 12.37, 1.40,
        badge="评测口径说明", title="“独立插值方格网”与“借 TIN 面采高方格网”的区别",
        bullets=[
            "部分文献先构建约束 TIN，再将方格中心落于同一 TIN 平面采高求和——该做法仅反映同一分片线性曲面的数值积分步长差异（实测 0.5 m 借 TIN 校核误差 2.04%/1.45% 与 TIN 本体 2.03%/1.45% 基本一致），评测工程方格网应基于同源离散测点独立插值。",
        ],
        accent=C_TEAL, fill=C_WHITE, border=C_TEAL, title_size=13.5, body_size=11.0,
    )

    an6 = SlideAnimator(s6)
    an6.set_transition("fade", 650)
    an6.add_beat([
        AnimAction(p6, "fade", 0, 350),
        AnimAction(t6, "float_right", 80, 420),
        AnimAction(frm6.shape_id, "fade", 160, 400, is_shape_text=False),
        AnimAction(pic6.shape_id, "fade", 200, 460, is_shape_text=False),
    ], auto_on_enter=True)
    an6.add_beat([
        AnimAction(eq6_1.shape_id, "float_right", 0, 440),
        AnimAction(eq6_2.shape_id, "float_right", 180, 440),
    ])
    an6.add_beat([AnimAction(key6.shape_id, "float_up", 0, 450)])
    an6.commit()

    # --------------------------------------------------------------------------
    # SLIDE 7: Core Math III — Co-Registration, Uncertainty & Adaptive Thinning
    # --------------------------------------------------------------------------
    s7 = prs.slides.add_slide(blank)
    p7, t7 = add_slide_chrome(
        s7, 7, total, "03 核心数学模型（三）",
        "两期基准配准、不确定度传播、共形显著性检验与保精度抽稀",
        "构建“先配准、再精算、评区间、筛真变、轻量化”的完整测绘统计闭环（式(6)~式(12)）",
    )

    m7_a = add_card(
        s7, 0.48, 1.20, 6.02, 2.75,
        badge="模型 A | 基准配准", title="外围不变地物稳健中位数基准对齐",
        bullets=[
            "• 跨期未配准系统偏置导致确定性漂移：ΔV_net = A · δ_datum",
            "• 提取施工区外围不变硬质地表像元集 Ω_stable：",
            "   δ_datum = median_{x∈Ω_stable}[z₂(x) − z₁(x)]，  NMAD = 1.4826 × MAD",
            "• 对齐后高差 h(x,y) = z₁ − (z₂ − δ_datum)，从源头阻断厘米级区域沉降引发的数千立方米虚假净土方。",
        ],
        accent=C_BLUE, fill=C_WHITE, title_size=14.0, body_size=11.2,
    )
    m7_b = add_card(
        s7, 6.83, 1.20, 6.02, 2.75,
        badge="模型 B | 式(6)~(9)", title="留出 Richardson 纠偏与零线半波整流",
        bullets=[
            "• J 组比例 f 留出子集外推纠偏：B_j = (V_{fN,j}−V_N)/(f⁻¹−1)，V̂_R = V_N − B̄",
            "• 合成总不确定度：s_tot² = s_meas² + (1 + 1/J)s_B² + d_B²（仅纠偏挖/填，净方严格守恒）",
            "• 浅层跨零区高斯噪声半波整流正偏解析积分：",
            "   E[V−] = ∬Ω [σ·φ(μ/σ) − μ·Φ(−μ/σ)] dA，面内方差按重心坐标 λᵀΣλ 缩减。",
        ],
        accent=C_TEAL, fill=C_WHITE, title_size=14.0, body_size=11.2,
    )
    m7_c = add_card(
        s7, 0.48, 4.16, 6.02, 2.75,
        badge="模型 C | 式(11)", title="无分布分割共形（Split-Conformal）变化检验",
        bullets=[
            "• 传统固定高斯阈值 1.96√2 σ_m 忽略局部地形插值残差，在稀疏坡面与植被微扰区产生 >30% 虚假土方误报；",
            "• 合成前/后两期（t∈{1,2}）局部不确定度尺度 u_t(x) = √(σ_m² + e_t(x)²)，由独立校准集分位数 q_t 生成自适应阈值 L(x) = √(∑ q_t² u_t(x)²)，实现有限样本无分布误报率严格受控。",
        ],
        accent=C_RED, fill=C_WHITE, title_size=14.0, body_size=11.2,
    )
    m7_d = add_card(
        s7, 6.83, 4.16, 6.02, 2.75,
        badge="模型 D | 式(10)(12)", title="曲率引导靶向补测与分批贪心容差抽稀",
        bullets=[
            "• 曲率加权细分收益：G(T) = (A_T/12)∑ l_e²，g_T = κ_T[G(T) − ∑ G(T_j)]，自动锁定陡坎与边沟欠采样盲区生成放样坐标；",
            "• 海量激光雷达点云保形抽稀：从凸包起步逐批在超差三角形内插入最大残差顶点，数学保证全点云逐点误差 R(K) = max |z_i − I_K z(x_i)| ≤ τ。",
        ],
        accent=C_NAVY, fill=C_WHITE, title_size=14.0, body_size=11.2,
    )

    an7 = SlideAnimator(s7)
    an7.set_transition("fade", 650)
    an7.add_beat([AnimAction(p7, "fade", 0, 350), AnimAction(t7, "float_right", 80, 420)], auto_on_enter=True)
    an7.add_beat([
        AnimAction(m7_a.shape_id, "float_up", 0, 440),
        AnimAction(m7_b.shape_id, "float_up", 160, 440),
    ])
    an7.add_beat([
        AnimAction(m7_c.shape_id, "float_up", 0, 440),
        AnimAction(m7_d.shape_id, "float_up", 160, 440),
    ])
    an7.commit()

    # --------------------------------------------------------------------------
    # SLIDE 8: Live Desktop Workstation Application (CAHSR Case 1A & 1B)
    # --------------------------------------------------------------------------
    s8 = prs.slides.add_slide(blank)
    p8, t8 = add_slide_chrome(
        s8, 8, total, "04 软件实机应用",
        "桌面工作站（tin_earthwork_cass）加州高铁两期实机应用",
        "四步流程导航：① 两期测点与凹边界检核 → ② F5 亚毫秒构网剖分 → ③ 方格/断面/3D 校核 → ④ DXF/DAT 计算书交付",
    )

    ui_a, frm_a = add_pic_contained(
        s8, CAHSR_DIR / "ui_cahsr_1a.png", 0.48, 1.14, 6.04, 4.00,
        frame_fill=C_DARK_BG, frame_border=C_NAVY, pad=0.05,
    )
    ui_b, frm_b = add_pic_contained(
        s8, CAHSR_DIR / "ui_cahsr_2d.png", 6.81, 1.14, 6.04, 4.00,
        frame_fill=C_DARK_BG, frame_border=C_NAVY, pad=0.05,
    )

    cap_a = add_card(
        s8, 0.48, 5.28, 6.04, 1.68,
        badge="工况 1A 实机解算 | 耗时 0.1 ms", title="西引道狭长变宽路堤 + 南北排水边沟",
        bullets=[
            "• 规模：1 109 测点、32 边界顶点 → 1 707 个约束三角形（191 个混合零线单元）",
            "• 成果：挖方 5 199.12 m³ | 填方 57 042.29 m³ | 净方 −51 843.17 m³（面积差 <10⁻¹⁰ m²）",
        ],
        accent=C_AMBER, fill=C_WHITE, border=C_AMBER, title_size=13.0, body_size=10.3,
    )
    cap_b = add_card(
        s8, 6.81, 5.28, 6.04, 1.68,
        badge="工况 1B 实机解算 | 耗时 0.2 ms", title="全线跨线立交 + 紧邻取土滞洪深坑联合区",
        bullets=[
            "• 规模：2 363 测点、66 边界顶点 → 3 563 个约束三角形（510 个混合零线单元）",
            "• 成果：挖方 143 282.65 m³ | 填方 123 729.54 m³ | 净方 +19 553.11 m³（85 074.94 m²）",
        ],
        accent=C_BLUE, fill=C_WHITE, border=C_BLUE, title_size=13.0, body_size=10.3,
    )

    an8 = SlideAnimator(s8)
    an8.set_transition("fade", 650)
    an8.add_beat([
        AnimAction(p8, "fade", 0, 350),
        AnimAction(t8, "float_right", 80, 420),
        AnimAction(frm_a.shape_id, "fade", 160, 420, is_shape_text=False),
        AnimAction(ui_a.shape_id, "fade", 200, 460, is_shape_text=False),
        AnimAction(cap_a.shape_id, "float_up", 300, 440),
    ], auto_on_enter=True)
    an8.add_beat([
        AnimAction(frm_b.shape_id, "fade", 0, 420, is_shape_text=False),
        AnimAction(ui_b.shape_id, "fade", 40, 460, is_shape_text=False),
        AnimAction(cap_b.shape_id, "float_up", 160, 440),
    ])
    an8.commit()

    # --------------------------------------------------------------------------
    # SLIDE 9: Real Two-Epoch CAHSR Dataset & Reference Truth (Morph Source -> 10!)
    # --------------------------------------------------------------------------
    s9 = prs.slides.add_slide(blank)
    p9, t9 = add_slide_chrome(
        s9, 9, total, "05 真实两期基准数据",
        "加州高铁 CP1 美利坚大道立交 2019—2021 两期实测 1 m DEM",
        "USGS 3DEP 公开激光雷达裸地 DEM（图幅 x25y407，UTM 11N，DOI: 10.5066/P13LJKFS）——真实工程填挖演变",
    )

    dem_pic, dem_frm = add_pic_contained(
        s9, ASSET_DIR / "cahsr_dem_overview.png", 0.48, 1.16, 6.75, 4.18,
        frame_fill=C_WHITE, frame_border=C_BORDER, pad=0.06,
    )
    # Glowing Morph Focus Frame aligned right onto the East Approach dashed zoom window on `dem_pic`!
    morph_zoom9 = add_rect(
        s9, 3.37, 2.38, 2.18, 1.42,
        fill=None, border=C_RED, border_pt=2.4, radius=0.02, name="!!morph_zoom_stage",
    )

    prof_pic, prof_frm = add_pic_contained(
        s9, ASSET_DIR / "cahsr_profile_aa.png", 7.42, 1.16, 5.43, 4.18,
        frame_fill=C_WHITE, frame_border=C_BORDER, pad=0.06,
    )

    info9 = add_card(
        s9, 0.48, 5.50, 12.37, 1.46,
        badge="两期配准与参照基准", title="657 200 个 1 m 有效像元 | 外围 295 857 稳定像元检出 δ_datum = −80.86 mm（NMAD = 39.48 mm）",
        bullets=[
            "• 工况 1A（西引道变宽路堤+边沟，25 192.25 m²，凸包超额面积 +20.15%）：0.10 m 高斯求积参照 挖 5 796.54 / 填 58 126.68 / 净 −52 330.14 m³；",
            "• 工况 1B（全线跨线立交+取土深坑，85 074.94 m²，凸包超额面积 +35.74%）：0.10 m 高斯求积参照 挖 146 257.80 / 填 125 550.35 / 净 +20 707.45 m³（0.10 与 0.20 m 步长差 < 0.008 m³）。",
        ],
        accent=C_NAVY, fill=C_WHITE, border=C_NAVY, title_size=13.0, body_size=10.6,
    )

    an9 = SlideAnimator(s9)
    an9.set_transition("fade", 650)
    an9.add_beat([
        AnimAction(p9, "fade", 0, 350),
        AnimAction(t9, "float_right", 80, 420),
        AnimAction(dem_frm.shape_id, "fade", 160, 400, is_shape_text=False),
        AnimAction(dem_pic.shape_id, "fade", 200, 460, is_shape_text=False),
    ], auto_on_enter=True)
    an9.add_beat([
        AnimAction(prof_frm.shape_id, "fade", 0, 380, is_shape_text=False),
        AnimAction(prof_pic.shape_id, "wipe_right", 40, 520, is_shape_text=False),
    ])
    an9.add_beat([
        AnimAction(info9.shape_id, "float_up", 0, 440),
        AnimAction(morph_zoom9.shape_id, "fade", 200, 380, is_shape_text=False),
    ])
    an9.commit()

    # --------------------------------------------------------------------------
    # SLIDE 10: Microscopic Discretization Anatomy (MORPH TARGET from Slide 9!)
    # --------------------------------------------------------------------------
    s10 = prs.slides.add_slide(blank)
    add_slide_chrome(
        s10, 10, total, "05 离散机理显微解剖",
        "几何离散机理显微放大：约束零线 TIN vs 10 m 独立规则方格网",
        "既有铁路跨线颈部凹口与东引道高路堤（+10.6 m）—零填挖线—取土滞洪深坑（−8.1 m）过渡带同图叠置解剖",
    )

    # Morphed stage frame (`!!morph_zoom_stage` smoothly expands from Slide 9's red focus box to full stage!)
    morph_stage10 = add_rect(
        s10, 0.48, 1.14, 9.15, 5.82,
        fill=C_WHITE, border=C_NAVY, border_pt=1.5, radius=0.03, name="!!morph_zoom_stage",
    )
    zoom_pic, _ = add_pic_contained(
        s10, ASSET_DIR / "cahsr_zoom_anatomy.png", 0.54, 1.20, 9.03, 5.70,
        frame_fill=None, frame_border=None, pad=0.02,
    )

    a10_1 = add_card(
        s10, 9.82, 1.14, 3.03, 1.82,
        badge="特点 1", title="实测节点直接构网",
        bullets=[
            "实测点直接作为三角网顶点，无需二次网格重采样；贴合 46 m 跨线通道凹口边界，剔除界外跨接单元。",
        ],
        accent=C_NAVY, fill=C_WHITE, title_size=13.2, body_size=10.8,
    )
    a10_2 = add_card(
        s10, 9.82, 3.14, 3.03, 1.82,
        badge="特点 2", title="连续零线线性剖分",
        bullets=[
            "黄色跨零混合单元（全区 510 个）沿异号边按线性截距分割出红色连续 h=0 零线，避免单元内正负高差抵消。",
        ],
        accent=C_RED, fill=C_SOFT_RED, border=C_RED, title_size=13.2, body_size=10.8,
    )
    a10_3 = add_card(
        s10, 9.82, 5.14, 3.03, 1.82,
        badge="方格网特征", title="10 m 格网锯齿与均高",
        bullets=[
            "斜向坡脚与深坑折角处出现橙色斜线整格外溢与浅橙漏算格，跨零方格内四角均高平滑了路堤与边沟高差。",
        ],
        accent=C_AMBER, fill=C_SOFT_AMBER, border=C_AMBER, title_size=13.2, body_size=10.8,
    )

    an10 = SlideAnimator(s10)
    an10.set_transition("morph", 950)
    an10.add_beat([
        AnimAction(zoom_pic.shape_id, "fade", 120, 480, is_shape_text=False),
        AnimAction(a10_1.shape_id, "float_right", 280, 420),
        AnimAction(a10_2.shape_id, "float_right", 420, 420),
        AnimAction(a10_3.shape_id, "float_right", 560, 420),
    ], auto_on_enter=True)
    an10.commit()

    # --------------------------------------------------------------------------
    # SLIDE 11: Static Accuracy Showdown (Morph Source -> Slide 12!)
    # --------------------------------------------------------------------------
    s11 = prs.slides.add_slide(blank)
    p11, t11 = add_slide_chrome(
        s11, 11, total, "06 规则方格网精度对比",
        "同源测点静态精度对比：约束 TIN vs 独立方格网（2~20 m）",
        "相同实测点输入（1A 为 1 109 点；1B 为 2 363 点），独立四角 IDW 方格网与横断面法的相对误差统计",
    )

    # Top Morph KPI strip (`!!morph_kpi_1..3`)
    mk11_1 = add_kpi_card(
        s11, 0.48, 1.14, 4.00, 1.08,
        number="2.03% / 1.45% / 0.42%", label="约束零线 TIN 工况 1B 挖/填/净误差",
        accent=C_NAVY, fill=C_SOFT_BLUE, border=C_NAVY, num_size=19.5, name="!!morph_kpi_1",
    )
    mk11_2 = add_kpi_card(
        s11, 4.66, 1.14, 4.00, 1.08,
        number="14.39% → 66.94%", label="独立 2~20 m 方格网工况 1A 边沟挖方误差",
        accent=C_RED, fill=C_SOFT_RED, border=C_RED, num_size=19.5, name="!!morph_kpi_2",
    )
    mk11_3 = add_kpi_card(
        s11, 8.85, 1.14, 4.00, 1.08,
        number="10.0 倍", label="20 m 方格网净方误差（4.22%）为约束 TIN 的倍数",
        accent=C_AMBER, fill=C_SOFT_AMBER, border=C_AMBER, num_size=21.0, name="!!morph_kpi_3",
    )

    bar_pic, bar_frm = add_pic_contained(
        s11, ASSET_DIR / "static_accuracy_bars.png", 0.48, 2.38, 7.25, 4.58,
        frame_fill=C_WHITE, frame_border=C_BORDER, pad=0.06,
    )

    f11_1 = add_card(
        s11, 7.92, 2.38, 4.93, 1.42,
        badge="发现 1", title="零线剖分显著消除混合单元抵消",
        bullets=[
            "未剖分均高 TIN 在 191 个（1A）与 510 个（1B）跨零单元发生抵消，使 1A 边沟挖方误差由 10.31% 恶化至 12.21%，1B 挖/填增至 2.29%/1.75%。",
        ],
        accent=C_NAVY, fill=C_WHITE, title_size=12.8, body_size=10.4,
    )
    f11_2 = add_card(
        s11, 7.92, 3.95, 4.93, 1.42,
        badge="对比 2", title="独立方格网在 2~20 m 步长下误差随格距增大",
        bullets=[
            "2 m 独立方格网在 1B 挖/填/净误差（4.28%/1.96%/1.39%）高于约束 TIN（净方误差约为 3.3 倍）；20 m 步长下 1A 窄边沟挖方误差达 66.94%。",
        ],
        accent=C_RED, fill=C_WHITE, title_size=12.8, body_size=10.4,
    )
    f11_3 = add_card(
        s11, 7.92, 5.52, 4.93, 1.44,
        badge="对比 3", title="纯内点输入条件与借 TIN 面采高校核对照",
        bullets=[
            "仅输入 1 200 个内点时约束 TIN 挖/填误差为 0.70%/1.15%（20 m 格网为 8.24%/5.38%）；借 TIN 面 0.5 m 校核（2.04%/1.45%）说明同面采高不反映独立格网偏差。",
        ],
        accent=C_TEAL, fill=C_WHITE, title_size=12.8, body_size=10.4,
    )

    an11 = SlideAnimator(s11)
    an11.set_transition("fade", 650)
    an11.add_beat([
        AnimAction(p11, "fade", 0, 350),
        AnimAction(t11, "float_right", 80, 420),
        AnimAction(mk11_1.shape_id, "float_up", 160, 400),
        AnimAction(mk11_2.shape_id, "float_up", 270, 400),
        AnimAction(mk11_3.shape_id, "float_up", 380, 400),
    ], auto_on_enter=True)
    an11.add_beat([
        AnimAction(bar_frm.shape_id, "fade", 0, 380, is_shape_text=False),
        AnimAction(bar_pic.shape_id, "float_up", 40, 460, is_shape_text=False),
    ])
    an11.add_beat([
        AnimAction(f11_1.shape_id, "float_right", 0, 420),
        AnimAction(f11_2.shape_id, "float_right", 140, 420),
        AnimAction(f11_3.shape_id, "float_right", 280, 420),
    ])
    an11.commit()

    # --------------------------------------------------------------------------
    # SLIDE 12: Multi-Density Convergence & Fixed-Grid Error Floor (MORPH TARGET!)
    # --------------------------------------------------------------------------
    s12 = prs.slides.add_slide(blank)
    add_slide_chrome(
        s12, 12, total, "06 加密收敛与误差下限",
        "多密度收敛特性对比：测点加密下的收敛阶与固定格网误差下限",
        "工况 1B（85 074.94 m²）内部测点 N = 200 → 3 200（间距 h = 20.62 → 5.16 m，5 组随机种子均值）",
    )

    # Morphed top KPI pills (`!!morph_kpi_1..3` stay visible at t=0 for smooth Morph from Slide 11!)
    mk12_1 = add_kpi_card(
        s12, 0.48, 1.14, 4.00, 1.08,
        number="6.56% → 0.68% (α=1.69)", label="约束零线 TIN 严格单调逼近 O(h²) 二阶极限",
        accent=C_NAVY, fill=C_SOFT_BLUE, border=C_NAVY, num_size=18.5, name="!!morph_kpi_1",
    )
    mk12_2 = add_kpi_card(
        s12, 4.66, 1.14, 4.00, 1.08,
        number="1.90% / 3.10% / 7.80%", label="5 / 10 / 20 m 独立方格网在 3 200 点停滞地板",
        accent=C_RED, fill=C_SOFT_RED, border=C_RED, num_size=19.0, name="!!morph_kpi_2",
    )
    mk12_3 = add_kpi_card(
        s12, 8.85, 1.14, 4.00, 1.08,
        number="1.39% → 1.65% 回弹", label="25 m / 50 m 传统横断面高密区非单调相位盲区",
        accent=C_AMBER, fill=C_SOFT_AMBER, border=C_AMBER, num_size=19.0, name="!!morph_kpi_3",
    )

    conv_pic, conv_frm = add_pic_contained(
        s12, ASSET_DIR / "convergence_loglog.png", 0.48, 2.38, 7.25, 4.58,
        frame_fill=C_WHITE, frame_border=C_BORDER, pad=0.06,
    )

    c12_1 = add_card(
        s12, 7.92, 2.38, 4.93, 2.18,
        badge="收敛特性 1", title="约束零线 TIN 随布点加密单调收敛",
        bullets=[
            "• 拟合幂律收敛阶 α = 1.69（R² = 0.990），在测试密度范围内保持单调下降；",
            "• 对比 2 m 独立方格网（3 200 点时 1.24%），约束 TIN（0.68%）在相同测点数下误差更低。",
        ],
        accent=C_NAVY, fill=C_WHITE, title_size=13.2, body_size=10.8,
    )
    c12_2 = add_card(
        s12, 7.92, 4.76, 4.93, 2.20,
        badge="收敛特性 2", title="固定粗步长方格网受限于网格离散下限",
        bullets=[
            "• 5 m、10 m、20 m 方格网拟合收敛阶分别降至 1.43、1.11 与 0.59；",
            "• 当测点间距 h 小于方格步长 Δs 后，斜边界锯齿与四角均高成为主要误差源，误差停留在约束 TIN 的 2.8 倍、4.6 倍与 11.5 倍。",
        ],
        accent=C_RED, fill=C_SOFT_RED, border=C_RED, title_size=13.2, body_size=10.8,
    )

    an12 = SlideAnimator(s12)
    an12.set_transition("morph", 900)
    an12.add_beat([
        AnimAction(conv_frm.shape_id, "fade", 80, 380, is_shape_text=False),
        AnimAction(conv_pic.shape_id, "wipe_right", 120, 520, is_shape_text=False),
    ], auto_on_enter=True)
    an12.add_beat([
        AnimAction(c12_1.shape_id, "float_right", 0, 440),
        AnimAction(c12_2.shape_id, "float_right", 160, 440),
        AnimAction(mk12_1.shape_id, "pulse", 450, 280),
    ])
    an12.commit()

    # --------------------------------------------------------------------------
    # SLIDE 13: Large-Coordinate Zero-Flip & 500k-Point C++20 Scaling
    # --------------------------------------------------------------------------
    s13 = prs.slides.add_slide(blank)
    p13, t13 = add_slide_chrome(
        s13, 13, total, "07 数值稳定性与内核性能",
        "百万米大坐标谓词判号测试与 50 万点 C++20 构网性能对比",
        "6 档共 12 000 组近共线与退化格点有理数基准校核 + Apple M4 (Clang 21 -O3) 同源点云耗时内存测试",
    )

    pred_pic, pred_frm = add_pic_contained(
        s13, ASSET_DIR / "predicates_flip_curve.png", 0.48, 1.16, 6.02, 4.20,
        frame_fill=C_WHITE, frame_border=C_BORDER, pad=0.06,
    )
    perf_pic, perf_frm = add_pic_contained(
        s13, ASSET_DIR / "cpp_qhull_scaling.png", 6.83, 1.16, 6.02, 4.20,
        frame_fill=C_WHITE, frame_border=C_BORDER, pad=0.06,
    )

    b13_l = add_card(
        s13, 0.48, 5.50, 6.02, 1.46,
        badge="几何谓词测试", title="12 000 组测试三元组误判 0 组（1.54~6.11 ns）",
        bullets=[
            "未平移全局鞋带式在 ε = 10⁻⁷ m 出现 65.2% 误判（最高 78.0%），差向量与质心平移在 10⁻¹¹~10⁻¹³ m 仍出现 24.9% 与 5.9% 误判；三级自适应谓词在 6 个档位均未见误判。",
        ],
        accent=C_TEAL, fill=C_SOFT_TEAL, border=C_TEAL, title_size=12.8, body_size=10.4,
    )
    b13_r = add_card(
        s13, 6.83, 5.50, 6.02, 1.46,
        badge="构网与并行归约", title="10 万点 26.9 ms（41.1×）| 50 万点 189.8 ms",
        bullets=[
            "50 万真实点峰值 RSS 仅 73.74 MB（较 SciPy/Qhull 1 057.70 MB 降低 14.3×）；8 线程并行方量归约耗时 20.48 ms，跨线程浮点归约尾差 ≤ 3.15×10⁻⁵ m³。",
        ],
        accent=C_NAVY, fill=C_SOFT_BLUE, border=C_NAVY, title_size=12.8, body_size=10.4,
    )

    an13 = SlideAnimator(s13)
    an13.set_transition("fade", 650)
    an13.add_beat([
        AnimAction(p13, "fade", 0, 350),
        AnimAction(t13, "float_right", 80, 420),
        AnimAction(pred_frm.shape_id, "fade", 160, 380, is_shape_text=False),
        AnimAction(pred_pic.shape_id, "float_up", 200, 450, is_shape_text=False),
        AnimAction(b13_l.shape_id, "float_up", 320, 420),
    ], auto_on_enter=True)
    an13.add_beat([
        AnimAction(perf_frm.shape_id, "fade", 0, 380, is_shape_text=False),
        AnimAction(perf_pic.shape_id, "float_up", 40, 450, is_shape_text=False),
        AnimAction(b13_r.shape_id, "float_up", 180, 420),
    ])
    an13.commit()

    # --------------------------------------------------------------------------
    # SLIDE 14: Two-Epoch Datum Drift (#1 Killer Risk) & RTK Spatial Correlation
    # --------------------------------------------------------------------------
    s14 = prs.slides.add_slide(blank)
    p14, t14 = add_slide_chrome(
        s14, 14, total, "08 两期误差传递规律",
        "跨期垂向基准偏移与 RTK 空间相关噪声对土方精度的影响",
        "加州高铁工况 1B（85 074.94 m²）300 次蒙特卡洛误差传递仿真 + 外围 295 857 个稳定像元配准分析",
    )

    dat_pic, dat_frm = add_pic_contained(
        s14, ASSET_DIR / "datum_and_correlation.png", 0.48, 1.18, 6.02, 4.18,
        frame_fill=C_WHITE, frame_border=C_BORDER, pad=0.06,
    )
    hst_pic, hst_frm = add_pic_contained(
        s14, ASSET_DIR / "stable_pixels_hist.png", 6.83, 1.18, 6.02, 4.18,
        frame_fill=C_WHITE, frame_border=C_BORDER, pad=0.06,
    )

    alert14 = add_card(
        s14, 0.48, 5.52, 8.20, 1.44,
        badge="跨期基准偏置影响", title="未改正 −80.86 mm 实测沉降/基准偏置 → 净方由 19 558 m³ 增至 26 438 m³（+6 880 m³ / +33.2%）",
        bullets=[
            "• +2 / +5 / +10 mm 全局基准偏移分别引入 +171 / +426 / +851 m³ 确定性净方偏差；实测未改正偏置约为 10 mm 独立 RTK 随机噪声标准差（23.96 m³）的 287 倍，说明跨期收方须先利用稳定控制点配准。",
        ],
        accent=C_RED, fill=C_SOFT_RED, border=C_RED, title_size=12.6, body_size=10.4,
    )
    corr14 = add_card(
        s14, 8.85, 5.52, 4.00, 1.44,
        badge="相关误差 & 半波整流", title="Lc=100 m 标准差增大 18.8× 至 450.8 m³",
        bullets=[
            "• 对流层/基站空间相关误差明显大于独立白噪声；",
            "• 半波整流解析值与蒙特卡洛均值差异 < 5.3×10⁻⁴%。",
        ],
        accent=C_BLUE, fill=C_WHITE, border=C_BLUE, title_size=12.6, body_size=10.4,
    )

    an14 = SlideAnimator(s14)
    an14.set_transition("fade", 650)
    an14.add_beat([
        AnimAction(p14, "fade", 0, 350),
        AnimAction(t14, "float_right", 80, 420),
        AnimAction(dat_frm.shape_id, "fade", 160, 380, is_shape_text=False),
        AnimAction(dat_pic.shape_id, "wipe_right", 200, 480, is_shape_text=False),
    ], auto_on_enter=True)
    an14.add_beat([
        AnimAction(hst_frm.shape_id, "fade", 0, 380, is_shape_text=False),
        AnimAction(hst_pic.shape_id, "float_up", 40, 460, is_shape_text=False),
    ])
    an14.add_beat([
        AnimAction(alert14.shape_id, "float_up", 0, 440),
        AnimAction(corr14.shape_id, "float_up", 150, 440),
        AnimAction(alert14.shape_id, "pulse", 480, 280),
    ])
    an14.commit()

    # --------------------------------------------------------------------------
    # SLIDE 15: Split-Conformal Audit & 200k-Point Bare-Earth LiDAR Thinning
    # --------------------------------------------------------------------------
    s15 = prs.slides.add_slide(blank)
    p15, t15 = add_slide_chrome(
        s15, 15, total, "08 显著性检验与点云抽稀",
        "无分布共形变化显著性审计与 20 万点机载激光雷达保精度抽稀",
        "剔除不变区植被/扫描微扰虚假土方 + 高路堤深坑点云压缩 85%~97% 仍严守逐点高程容差",
    )

    cf_pic, cf_frm = add_pic_contained(
        s15, ASSET_DIR / "conformal_fp_bars.png", 0.48, 1.18, 6.02, 4.22,
        frame_fill=C_WHITE, frame_border=C_BORDER, pad=0.06,
    )
    th_pic, th_frm = add_pic_contained(
        s15, ASSET_DIR / "lidar_200k_thinning.png", 6.83, 1.18, 6.02, 4.22,
        frame_fill=C_WHITE, frame_border=C_BORDER, pad=0.06,
    )

    c15_l = add_card(
        s15, 0.48, 5.56, 6.02, 1.40,
        badge="加州高铁 15.4 万样本外测试像元", title="不变区误报率由 31.21% 降至 4.91%（检出率 88.74%）",
        bullets=[
            "外围 30.86 万非施工像元按 1∶1 独立校准与测试：固定 55.4 mm 高斯阈值误报 31.21%，分割共形阈值（184.6 mm）样本外误报 4.91%；15 组受控地形中需补测算例平均 2.4~3.8 轮收敛达标。",
        ],
        accent=C_TEAL, fill=C_SOFT_TEAL, border=C_TEAL, title_size=12.6, body_size=10.3,
    )
    c15_r = add_card(
        s15, 6.83, 5.56, 6.02, 1.40,
        badge="20 万点裸地 LiDAR 抽稀对比", title="全点云最大高程残差较等点数格网低 17.7 ~ 49.6 倍",
        bullets=[
            "保留 15.50% / 7.36% / 3.18% 测点时，自适应贪心 TIN 将 20 万点最大高程残差控制在 0.087 / 0.150 / 0.300 m（方量差 ≤0.54%），等点数规则格网最大残差为 4.32~5.30 m。",
        ],
        accent=C_NAVY, fill=C_SOFT_BLUE, border=C_NAVY, title_size=12.6, body_size=10.3,
    )

    an15 = SlideAnimator(s15)
    an15.set_transition("fade", 650)
    an15.add_beat([
        AnimAction(p15, "fade", 0, 350),
        AnimAction(t15, "float_right", 80, 420),
        AnimAction(cf_frm.shape_id, "fade", 160, 380, is_shape_text=False),
        AnimAction(cf_pic.shape_id, "float_up", 200, 450, is_shape_text=False),
        AnimAction(c15_l.shape_id, "float_up", 320, 420),
    ], auto_on_enter=True)
    an15.add_beat([
        AnimAction(th_frm.shape_id, "fade", 0, 380, is_shape_text=False),
        AnimAction(th_pic.shape_id, "float_up", 40, 450, is_shape_text=False),
        AnimAction(c15_r.shape_id, "float_up", 180, 420),
        AnimAction(c15_r.shape_id, "pulse", 480, 280),
    ])
    an15.commit()

    # --------------------------------------------------------------------------
    # SLIDE 16: Conclusions & Railway Engineering SOP (Dark Flagship Closing)
    # --------------------------------------------------------------------------
    s16 = prs.slides.add_slide(blank)
    p16, t16 = add_slide_chrome(
        s16, 16, total, "09 结论与工程建议",
        "主要研究结论与铁路两期土方收方作业建议",
        "软件研制、规则方格网同源精度对比、大坐标数值稳定性与跨期基准配准总结",
        dark=True,
    )

    fin_specs = [
        ("结论 01", "跨平台 C++20 约束 TIN 软件", [
            "建成双端共享内核软件 tin-earthwork；加州高铁双工况桌面端 0.1~0.2 ms 完成构网与零线剖分，边界计算面积残差 <10⁻¹⁰ m²，双精度参考核验差值 ≤3.1×10⁻⁷ m³。",
        ], C_CYAN),
        ("结论 02", "与独立规则方格网同源对比", [
            "工况 1B 挖/填/净误差为 2.03%/1.45%/0.42% 并单调收敛至 0.68%（α=1.69）；独立 2~20 m 方格网在窄边沟误差达 14.4%~66.9%，20 m 格距停滞于 7.80%。",
        ], C_GOLD),
        ("结论 03", "大坐标判号稳定性与计算效率", [
            "三级自适应精确谓词在百万米坐标下经 12 000 组近共线与退化格点测试未见误判；50 万真实点构网 189.83 ms（提速 23.4×、内存降低 14.3×），8 线程归约 20.48 ms。",
        ], RGBColor(0x38, 0xBD, 0xF8)),
        ("结论 04", "跨期基准配准与点云抽稀", [
            "改正 −80.86 mm 沉降与基准偏置可避免 +6 880 m³（+33.2%）净方系统偏差；分割共形检验使样本外误报率由 31.2% 降至 4.9%；20 万点抽稀最大残差较格网低 17.7~49.6 倍。",
        ], RGBColor(0x34, 0xD3, 0x99)),
    ]
    fin_cards = []
    for i, (bdg, ttl, blts, acc) in enumerate(fin_specs):
        col = i % 2
        row = i // 2
        fc = add_card(
            s16, 0.48 + col * 6.35, 1.18 + row * 1.98, 6.02, 1.80,
            badge=bdg, title=ttl, bullets=blts,
            accent=acc, fill=C_DARK_CARD, border=C_DARK_BORDER,
            title_size=14.0, body_size=11.0, title_color=C_WHITE, body_color=RGBColor(0xCB, 0xD5, 0xE1),
        )
        fin_cards.append(fc)

    sop16 = add_card(
        s16, 0.48, 5.20, 12.37, 1.24,
        badge="现场测量收方三步作业建议",
        title="① 外围稳定控制点两期配准先行   →   ② 坡肩/坡脚/挡砟墙/桥台凹口特征线约束与零线剖分   →   ③ 曲率引导加密补测与机载点云容差抽稀",
        bullets=[
            "协同控制“跨期基准系统偏置 A·δ”、“凹边界跨接越界”、“跨零均高抵消”与“粗步长方格网重采样平滑”四类主要误差源。",
        ],
        accent=C_GOLD, fill=RGBColor(0x17, 0x2E, 0x4D), border=C_GOLD,
        title_size=12.6, body_size=10.8, title_color=C_GOLD, body_color=C_WHITE,
    )

    thx16 = add_textbox(
        s16, 0.48, 6.56, 12.37, 0.46,
        [("汇报完毕  ·  敬请各位专家批评指正   （安徽铁建工程有限公司  蒋志伟、李邵岩）", 14.5, C_WHITE, True)],
        align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE,
    )

    an16 = SlideAnimator(s16)
    an16.set_transition("fade", 750)
    an16.add_beat([AnimAction(p16, "fade", 0, 350), AnimAction(t16, "float_right", 80, 420)], auto_on_enter=True)
    an16.add_beat([
        AnimAction(fin_cards[0].shape_id, "float_up", 0, 420),
        AnimAction(fin_cards[1].shape_id, "float_up", 130, 420),
        AnimAction(fin_cards[2].shape_id, "float_up", 260, 420),
        AnimAction(fin_cards[3].shape_id, "float_up", 390, 420),
    ])
    an16.add_beat([
        AnimAction(sop16.shape_id, "float_up", 0, 460),
        AnimAction(thx16.shape_id, "fade", 260, 450),
        AnimAction(sop16.shape_id, "pulse", 520, 300),
    ])
    an16.commit()

    return prs


# ==============================================================================
# Rigorous OOXML Structural, Morph & Animation Validator
# ==============================================================================
def validate_pptx(pptx_path: Path) -> None:
    assert pptx_path.exists() and pptx_path.stat().st_size > 500_000, "PPTX missing or too small"
    order_map = {"cSld": 0, "clrMapOvr": 1, "transition": 2, "AlternateContent": 2, "timing": 3, "extLst": 4}

    morph_slides = []
    total_anim_actions = 0

    with zipfile.ZipFile(pptx_path, "r") as zf:
        assert zf.testzip() is None, "Corrupt ZIP archive in PPTX"
        slide_files = sorted(
            [n for n in zf.namelist() if n.startswith("ppt/slides/slide") and n.endswith(".xml")],
            key=lambda s: int(s.replace("ppt/slides/slide", "").replace(".xml", "")),
        )
        assert len(slide_files) == 16, f"Expected 16 slides, got {len(slide_files)}"

        slide_morph_names = {}
        for idx, sf in enumerate(slide_files, start=1):
            root = etree.fromstring(zf.read(sf))
            # 1. Verify CT_Slide child element sequence
            ranks = [order_map[etree.QName(ch).localname] for ch in root if etree.QName(ch).localname in order_map]
            assert ranks == sorted(ranks), f"Slide {idx} invalid CT_Slide child order: {ranks}"

            # 2. Collect all real shape IDs & !!morph_* names on this slide
            cNvPrs = root.xpath(".//*[local-name()='cNvPr']")
            spids = {el.get("id") for el in cNvPrs if el.get("id")}
            mnames = {el.get("name") for el in cNvPrs if (el.get("name") or "").startswith("!!morph_")}
            slide_morph_names[idx] = mnames

            # 3. Check transition / Morph
            has_morph = bool(root.xpath(".//*[local-name()='morph']"))
            has_trans = bool(root.xpath(".//*[local-name()='transition']"))
            assert has_trans, f"Slide {idx} missing <p:transition>"
            if has_morph:
                morph_slides.append(idx)

            # 4. Check <p:timing> tree integrity
            timings = root.xpath("./*[local-name()='timing']")
            assert len(timings) == 1, f"Slide {idx} missing <p:timing>"
            tm = timings[0]
            ctns = tm.xpath(".//*[local-name()='cTn']")
            ctn_ids = [int(el.get("id")) for el in ctns]
            assert ctn_ids == list(range(1, len(ctn_ids) + 1)), f"Slide {idx} non-monotonic cTn ids: {ctn_ids}"
            main_seqs = tm.xpath(".//*[local-name()='cTn' and @nodeType='mainSeq']")
            assert len(main_seqs) == 1, f"Slide {idx} missing mainSeq"

            # Every targeted spid MUST exist on the slide!
            sp_tgts = tm.xpath(".//*[local-name()='spTgt']")
            assert len(sp_tgts) > 0, f"Slide {idx} has zero animated shape targets"
            for tgt in sp_tgts:
                tid = tgt.get("spid")
                assert tid in spids, f"Slide {idx} animation references non-existent spid={tid} (available: {sorted(spids)})"
            total_anim_actions += len(sp_tgts)

            # 6. Zero-tolerance audit against fake 0.00% & AI hype buzzwords on every slide!
            slide_txt = "".join(root.xpath(".//*[local-name()='t']/text()"))
            banned = [
                "0.00%", "0.000", "0.00 m", "5.00%", "100.0%",
                "第一性", "剥离", "不可约", "对决", "隐形杀手", "破局思路", "救不了",
                "飙升", "跃升", "巨额", "零翻转", "零闭合差", "零失误", "！",
            ]
            bad_hits = [w for w in banned if w in slide_txt]
            assert not bad_hits, f"Slide {idx} contains banned hype/0.00% tokens {bad_hits} in text: {slide_txt}"

        # 5. Verify every Morph target slide shares matching `!!morph_*` object names with the preceding slide!
        assert morph_slides == [3, 10, 12], f"Expected Morph on slides [3, 10, 12], got {morph_slides}"
        for ms in morph_slides:
            shared = slide_morph_names[ms - 1] & slide_morph_names[ms]
            assert len(shared) >= 1, f"Morph pair Slide {ms-1}->{ms} has no matching !!morph_* shapes!"
            print(f"Verified Morph Pair Slide {ms-1:02d} -> Slide {ms:02d}: matched objects = {sorted(shared)}")

    print(
        f"PPTX VALIDATION PASSED: 16 slides, 3 Morph pairs, {total_anim_actions} verified OOXML shape animation bindings, "
        f"size = {pptx_path.stat().st_size / 1024 / 1024:.2f} MB -> {pptx_path}"
    )


def main() -> None:
    OUT_PPTX.parent.mkdir(parents=True, exist_ok=True)
    prs = build_presentation()
    tmp = OUT_PPTX.with_suffix(".tmp.pptx")
    prs.save(str(tmp))
    validate_pptx(tmp)
    tmp.replace(OUT_PPTX)
    print(f"Saved animated PPTX successfully: {OUT_PPTX}")


if __name__ == "__main__":
    main()
