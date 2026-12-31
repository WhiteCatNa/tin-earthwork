#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate 13 dedicated widescreen, large-font, high-DPI visual panels for the
animated PowerPoint presentation on tin-earthwork & CAHSR CP1 two-epoch benchmark.

Unlike A4 print multi-panel figures, every panel here is individually composed at
320 DPI with 11-15 pt Chinese typography so each visual element can be animated
independently (Fade / Wipe / Morph) on 16:9 widescreen slides with crystal clarity.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import tempfile
from pathlib import Path

_cache = tempfile.TemporaryDirectory()
if "MPLCONFIGDIR" not in os.environ:
    for cf in (Path.home() / ".matplotlib").glob("fontlist-*.json"):
        shutil.copy2(cf, Path(_cache.name) / cf.name)
    os.environ["MPLCONFIGDIR"] = _cache.name

import matplotlib as mpl
mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import patches, ticker
from matplotlib.collections import LineCollection, PolyCollection
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm
import numpy as np
from shapely.geometry import Polygon, box
import shapely

ROOT = Path(__file__).resolve().parents[1]
CAHSR_DIR = ROOT / "docs" / "paper_cahsr"
AES_DIR = ROOT / "docs" / "paper_aes"
ASSET_DIR = CAHSR_DIR / "ppt_assets"
ASSET_DIR.mkdir(parents=True, exist_ok=True)

# Presentation Palette (matches PPTX design system)
DARK_BG = "#0B192C"
NAVY = "#16335B"
BLUE = "#1F5AA6"
CYAN = "#0EA5E9"
TEAL = "#0F766E"
RED = "#C84B31"
AMBER = "#D97706"
INK = "#0F172A"
SLATE = "#475569"
GRID_C = "#CBD5E1"
CARD_BG = "#FFFFFF"

plt.rcParams.update({
    "font.sans-serif": ["PingFang SC", "Hiragino Sans GB", "Heiti SC", "Microsoft YaHei", "Arial Unicode MS"],
    "font.family": "sans-serif",
    "axes.unicode_minus": False,
    "mathtext.fontset": "stix",
    "axes.edgecolor": "#334155",
    "axes.linewidth": 1.1,
    "xtick.color": INK,
    "ytick.color": INK,
    "text.color": INK,
    "legend.frameon": True,
    "legend.facecolor": CARD_BG,
    "legend.edgecolor": "#CBD5E1",
    "legend.framealpha": 0.97,
})


def save_panel(fig: plt.Figure, name: str, facecolor: str = CARD_BG, transparent: bool = False) -> None:
    out = ASSET_DIR / name
    fig.savefig(out, dpi=320, facecolor=facecolor, transparent=transparent, bbox_inches="tight", pad_inches=0.06)
    plt.close(fig)
    print(f"PPT asset OK: {name} ({out.stat().st_size / 1024:.1f} KB)")


def style_ppt_ax(ax: plt.Axes) -> None:
    ax.tick_params(which="both", direction="in", top=True, right=True, labelsize=10.5)
    ax.tick_params(which="major", length=5.0, width=1.0)
    ax.grid(True, which="major", linestyle=":", linewidth=0.7, color=GRID_C, zorder=0)
    ax.set_axisbelow(True)


def hillshade(z: np.ndarray) -> np.ndarray:
    gy, gx = np.gradient(z)
    az, alt = math.radians(315), math.radians(45)
    slope = np.pi / 2 - np.arctan(np.hypot(gx, gy) * 2.2)
    aspect = np.arctan2(-gx, gy)
    return np.sin(alt) * np.sin(slope) + np.cos(alt) * np.cos(slope) * np.cos(az - aspect)


def make_hero_cover(bm: dict, npz: dict) -> None:
    """Dark-navy glowing hero terrain + constrained TIN mesh + red zero-line for Slide 1."""
    xs, ys = npz["xs"].astype(float), npz["ys"].astype(float)
    z21_al = npz["z2021_aligned"].astype(float)
    h_cut = npz["h_cut_pos"].astype(float)
    origin = np.asarray(bm["metadata"]["origin_en"], dtype=float)
    ring_b = np.asarray(bm["references"]["B"]["ring_en"], dtype=float) - origin
    poly_b = Polygon(ring_b)

    fig = plt.figure(figsize=(6.4, 4.7), facecolor=DARK_BG)
    ax = fig.add_axes([0.02, 0.02, 0.96, 0.96], facecolor=DARK_BG)
    ext = [xs[0] - origin[0], xs[-1] - origin[0], ys[0] - origin[1], ys[-1] - origin[1]]
    ax.imshow(hillshade(z21_al), cmap="bone", origin="lower", extent=ext, alpha=0.35, zorder=1)
    cmap = LinearSegmentedColormap.from_list("hero_ew", ["#F97316", "#0B192C", "#38BDF8"])
    norm = TwoSlopeNorm(0.0, vmin=-9.5, vmax=8.0)
    ax.imshow(h_cut, cmap=cmap, norm=norm, origin="lower", extent=ext, alpha=0.72, zorder=2)

    mg = bm["case_1b_mesh_geom"]
    coords_l = np.asarray(mg["coords_local"], dtype=float)
    tris = np.asarray(mg["valid_tris"], dtype=float).astype(int)
    zsegs = np.asarray(mg["zero_segs"], dtype=float)
    pc = PolyCollection(coords_l[tris], facecolors="none", edgecolors="#93C5FD", linewidths=0.32, alpha=0.48, zorder=3)
    ax.add_collection(pc)
    segs = [[(x0, y0), (x1, y1)] for x0, y0, x1, y1 in zsegs]
    ax.add_collection(LineCollection(segs, colors="#FACC15", linewidths=1.55, zorder=5))
    ax.plot(*poly_b.exterior.xy, color="#38BDF8", lw=2.0, zorder=6)

    ax.text(385, 252, "USGS 3DEP 加州高铁 CP1 实测两期 1 m LiDAR DEM (2019 → 2021)",
            ha="center", va="center", fontsize=10.2, fontweight="bold", color="#E2E8F0",
            bbox=dict(boxstyle="round,pad=0.28", fc="#112240", ec="#38BDF8", lw=0.9, alpha=0.92), zorder=8)
    ax.text(385, -70, "青线：非凸收方域 Ω (85 074.9 m²)   |   细网：3 563 个约束三角形   |   金线：精确零填挖线 (h=0)",
            ha="center", va="center", fontsize=8.5, color="#CBD5E1",
            bbox=dict(boxstyle="round,pad=0.24", fc="#0F172A", ec="#334155", lw=0.8, alpha=0.88), zorder=8)

    ax.set_xlim(-20, 790)
    ax.set_ylim(-92, 280)
    ax.set_aspect("equal")
    ax.axis("off")
    save_panel(fig, "hero_cover_map.png", facecolor=DARK_BG)


def make_dem_and_profile(bm: dict, npz: dict) -> None:
    xs, ys = npz["xs"].astype(float), npz["ys"].astype(float)
    z19 = npz["z2019"].astype(float)
    z21_al = npz["z2021_aligned"].astype(float)
    h_cut = npz["h_cut_pos"].astype(float)
    origin = np.asarray(bm["metadata"]["origin_en"], dtype=float)
    ring_a = np.asarray(bm["references"]["A"]["ring_en"], dtype=float) - origin
    ring_b = np.asarray(bm["references"]["B"]["ring_en"], dtype=float) - origin
    poly_a, poly_b = Polygon(ring_a), Polygon(ring_b)

    # 1. Overview DEM panel
    fig, ax1 = plt.subplots(figsize=(6.8, 4.35))
    ext = [xs[0] - origin[0], xs[-1] - origin[0], ys[0] - origin[1], ys[-1] - origin[1]]
    ax1.imshow(hillshade(z21_al), cmap="gray", origin="lower", extent=ext, alpha=0.52, zorder=1)
    norm = TwoSlopeNorm(0.0, vmin=-10.0, vmax=8.0)
    cmap = LinearSegmentedColormap.from_list("ew", [RED, "#FFF6F4", CARD_BG, "#EEF5FC", NAVY])
    im = ax1.imshow(h_cut, cmap=cmap, norm=norm, origin="lower", extent=ext, alpha=0.80, zorder=2)

    hx, hy = poly_b.convex_hull.exterior.xy
    ax1.plot(hx, hy, color="#B91C1C", ls="--", lw=1.6, label="未裁剪凸包（虚增 +35.7%）", zorder=4)
    ax1.plot(*poly_b.exterior.xy, color=INK, lw=1.9, label="工况 1B 联合区 $\\Omega_{1B}$", zorder=5)
    ax1.plot(*poly_a.exterior.xy, color=AMBER, lw=1.9, ls="-.", label="工况 1A 西引道 $\\Omega_{1A}$", zorder=6)
    ax1.plot([520, 520], [5, 255], color=TEAL, lw=2.2, ls=":", zorder=7)
    ax1.text(526, 240, "A", fontsize=10.5, fontweight="bold", color=TEAL,
             bbox=dict(boxstyle="round,pad=0.14", fc=CARD_BG, ec=TEAL, lw=0.9))
    ax1.text(526, 10, "A'", fontsize=10.5, fontweight="bold", color=TEAL,
             bbox=dict(boxstyle="round,pad=0.14", fc=CARD_BG, ec=TEAL, lw=0.9))

    zx0, zx1, zy0, zy1 = 365, 745, 5, 225
    ax1.add_patch(patches.Rectangle((zx0, zy0), zx1 - zx0, zy1 - zy0,
                                    fill=False, edgecolor=INK, lw=1.4, ls="--", zorder=7))
    ax1.text(zx1 - 5, zy1 - 8, "下页显微放大区", ha="right", va="top", fontsize=8.8, color=INK, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.18", fc=CARD_BG, ec="#475569", lw=0.8, alpha=0.95))
    ax1.annotate("既有 BNSF/高铁\n46 m 跨线凹口", xy=(368, 130), xytext=(178, 242),
                 fontsize=9.0, color="#B91C1C", fontweight="bold", ha="center",
                 arrowprops=dict(arrowstyle="-|>", color="#B91C1C", lw=1.1),
                 bbox=dict(boxstyle="round,pad=0.22", fc=CARD_BG, ec="#B91C1C", lw=0.9, alpha=0.96), zorder=8)

    ax1.set_xlim(-25, 800)
    ax1.set_ylim(-102, 315)
    ax1.set_aspect("equal")
    ax1.set_xlabel(r"局部东坐标 $\Delta E = E - 253\,800$ / m", fontsize=10.5, fontweight="bold")
    ax1.set_ylabel(r"局部北坐标 $\Delta N$ / m", fontsize=10.5, fontweight="bold")
    style_ppt_ax(ax1)
    ax1.legend(loc="lower left", fontsize=8.4, ncol=3, columnspacing=0.8)
    cb = fig.colorbar(im, ax=ax1, fraction=0.032, pad=0.02, ticks=[-10, -5, 0, 4, 8])
    cb.set_label("高差 $h$ / m（正挖负填）", fontsize=9.5)
    save_panel(fig, "cahsr_dem_overview.png")

    # 2. Profile A-A' panel
    fig, ax2 = plt.subplots(figsize=(5.5, 4.1))
    j_sec = int(np.argmin(np.abs(xs - 254320.0)))
    y_loc = ys - origin[1]
    sel = (y_loc >= 0) & (y_loc <= 265)
    yl = y_loc[sel]
    z19_p, z21_p = z19[sel, j_sec], z21_al[sel, j_sec]
    ax2.plot(yl, z19_p, color=SLATE, ls="--", lw=1.8, label="2019 施工前原地面 DEM")
    ax2.plot(yl, z21_p, color=NAVY, lw=2.3, label="2021 竣工配准后 DEM")
    ax2.fill_between(yl, z19_p, z21_p, where=z21_p >= z19_p, color=RED, alpha=0.32, label="路堤填方（最高 +7.3 m）")
    ax2.fill_between(yl, z19_p, z21_p, where=z21_p < z19_p, color=BLUE, alpha=0.32, label="边沟/深坑挖方（最深 −7.7 m）")
    ax2.annotate("跨线引道高路堤填筑", xy=(82, 96.3), xytext=(6, 102.0),
                 fontsize=9.2, color=RED, fontweight="bold",
                 arrowprops=dict(arrowstyle="-|>", color=RED, lw=1.1),
                 bbox=dict(boxstyle="round,pad=0.18", fc=CARD_BG, ec=RED, lw=0.8, alpha=0.96))
    ax2.annotate("南/北排水边沟", xy=(40, 87.9), xytext=(6, 82.8),
                 fontsize=9.0, color=BLUE, fontweight="bold",
                 arrowprops=dict(arrowstyle="-|>", color=BLUE, lw=1.1),
                 bbox=dict(boxstyle="round,pad=0.18", fc=CARD_BG, ec=BLUE, lw=0.8, alpha=0.96))
    ax2.annotate("取土滞洪深坑", xy=(174, 81.1), xytext=(78, 81.0),
                 fontsize=9.2, color=NAVY, fontweight="bold",
                 arrowprops=dict(arrowstyle="-|>", color=NAVY, lw=1.1),
                 bbox=dict(boxstyle="round,pad=0.18", fc=CARD_BG, ec=NAVY, lw=0.8, alpha=0.96))
    ax2.set_xlim(0, 260)
    ax2.set_ylim(79.5, 107.8)
    ax2.set_xlabel(r"剖面 A—A' 局部北坐标 $\Delta N$ / m（$E=254\,320$ m）", fontsize=10.2, fontweight="bold")
    ax2.set_ylabel("NAVD88 高程 / m", fontsize=10.2, fontweight="bold")
    style_ppt_ax(ax2)
    ax2.legend(loc="upper right", fontsize=8.4)
    save_panel(fig, "cahsr_profile_aa.png")

    # 3. Full-widescreen Zoomed Microscopic Anatomy
    fig, ax3 = plt.subplots(figsize=(11.2, 4.9))
    mg = bm["case_1b_mesh_geom"]
    coords_l = np.asarray(mg["coords_local"], dtype=float)
    h_b = np.asarray(mg["h_b"], dtype=float)
    tris = np.asarray(mg["valid_tris"], dtype=float).astype(int)
    zsegs = np.asarray(mg["zero_segs"], dtype=float)
    tri_cent = coords_l[tris].mean(axis=1)
    in_w = (tri_cent[:, 0] >= zx0 - 20) & (tri_cent[:, 0] <= zx1 + 20) & (tri_cent[:, 1] >= zy0 - 20) & (tri_cent[:, 1] <= zy1 + 20)
    polys_t, cols_t = [], []
    for t_idx in tris[in_w]:
        hv = h_b[t_idx]
        polys_t.append(coords_l[t_idx])
        cols_t.append("#DBEAFE" if (hv > 0).all() else ("#FEE2E2" if (hv < 0).all() else "#FEF3C7"))
    ax3.add_collection(PolyCollection(polys_t, facecolors=cols_t, edgecolors="#64748B", linewidths=0.48, alpha=0.90, zorder=2))

    step = 10.0
    gx = np.arange(math.floor(zx0 / step) * step, zx1 + step, step)
    gy = np.arange(math.floor(zy0 / step) * step, zy1 + step, step)
    for x0g in gx[:-1]:
        for y0g in gy[:-1]:
            cell = box(x0g, y0g, x0g + step, y0g + step)
            if not poly_b.intersects(cell):
                continue
            cin = shapely.contains_xy(poly_b, x0g + 0.5 * step, y0g + 0.5 * step)
            straddle = not poly_b.contains(cell)
            if straddle and cin:
                ax3.add_patch(patches.Rectangle((x0g, y0g), step, step, facecolor="none",
                                                edgecolor="#EA580C", lw=1.0, hatch="///", alpha=0.80, zorder=4))
            elif straddle and not cin:
                ax3.add_patch(patches.Rectangle((x0g, y0g), step, step, facecolor="#FED7AA",
                                                edgecolor="#C2410C", lw=0.85, ls=":", alpha=0.42, zorder=3))
            else:
                ax3.add_patch(patches.Rectangle((x0g, y0g), step, step, facecolor="none",
                                                edgecolor=BLUE, lw=0.65, ls="--", alpha=0.55, zorder=3))

    segs_w = [[(x0s, y0s), (x1s, y1s)] for x0s, y0s, x1s, y1s in zsegs
              if (zx0 - 15 <= x0s <= zx1 + 15) and (zy0 - 15 <= y0s <= zy1 + 15)]
    if segs_w:
        ax3.add_collection(LineCollection(segs_w, colors=RED, linewidths=2.2, zorder=6))
    ax3.plot(*poly_b.exterior.xy, color=INK, lw=2.0, zorder=7)

    ax3.annotate("零填挖线连续穿过混合三角形\n• 约束 TIN：沿异号边线性截距剖分\n• 10 m 方格网：四角均高正负抵消",
                 xy=(525, 118), xytext=(371, 162),
                 fontsize=9.2, color=RED, fontweight="bold",
                 arrowprops=dict(arrowstyle="-|>", color=RED, lw=1.3),
                 bbox=dict(boxstyle="round,pad=0.28", fc=CARD_BG, ec=RED, lw=1.0, alpha=0.97), zorder=9)
    ax3.annotate("10 m 正交方格网斜边界锯齿失真\n（橙色斜线整格外溢 / 浅橙点格漏算）",
                 xy=(675, 116), xytext=(612, 20),
                 fontsize=9.2, color="#C2410C", fontweight="bold",
                 arrowprops=dict(arrowstyle="-|>", color="#C2410C", lw=1.3),
                 bbox=dict(boxstyle="round,pad=0.28", fc=CARD_BG, ec="#EA580C", lw=1.0, alpha=0.97), zorder=9)

    legend_handles = [
        patches.Patch(facecolor="#DBEAFE", edgecolor="#64748B", label="约束 TIN 纯挖方单元"),
        patches.Patch(facecolor="#FEE2E2", edgecolor="#64748B", label="约束 TIN 纯填方单元"),
        patches.Patch(facecolor="#FEF3C7", edgecolor="#64748B", label="跨零混合单元（零线剖分）"),
        mpl.lines.Line2D([0], [0], color=RED, lw=2.2, label="精确零填挖线（$h=0$）"),
        patches.Patch(facecolor="none", edgecolor=BLUE, ls="--", lw=1.1, label="10 m 方格网内部像元"),
        patches.Patch(facecolor="#FED7AA", edgecolor="#EA580C", hatch="///", alpha=0.75, label="10 m 方格网边界锯齿像元"),
    ]
    ax3.legend(handles=legend_handles, loc="lower center", bbox_to_anchor=(0.5, 1.01),
               fontsize=8.8, ncol=3, framealpha=0.98)
    ax3.set_xlim(zx0, zx1)
    ax3.set_ylim(zy0, zy1)
    ax3.set_aspect("equal")
    ax3.set_xlabel(r"局部东坐标 $\Delta E$ / m（既有铁路跨线凹口与东引道高路堤—零填挖线—取土深坑过渡带）", fontsize=10.5, fontweight="bold")
    ax3.set_ylabel(r"局部北坐标 $\Delta N$ / m", fontsize=10.5, fontweight="bold")
    style_ppt_ax(ax3)
    save_panel(fig, "cahsr_zoom_anatomy.png")


def make_zero_line_diagram() -> None:
    """Crisp side-by-side geometric illustration of exact zero-line split vs 4-corner IDW grid."""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.2, 3.8))
    fig.subplots_adjust(wspace=0.18)

    # Left: Exact zero-line triangle subdivision (1 pos +p, 2 neg -q, -r)
    ax1.axis("off")
    ax1.set_xlim(-0.15, 1.18)
    ax1.set_ylim(-0.16, 1.08)
    A = np.array([0.08, 0.86])   # +p (cut > 0)
    B = np.array([0.98, 0.76])   # -q (fill < 0)
    C = np.array([0.38, 0.06])   # -r (fill < 0)
    p, q, r = 3.2, 2.4, 4.0
    P_ab = A + (p / (p + q)) * (B - A)
    P_ac = A + (p / (p + r)) * (C - A)
    ax1.add_patch(patches.Polygon([A, P_ab, P_ac], facecolor="#DBEAFE", edgecolor=NAVY, lw=1.8))
    ax1.add_patch(patches.Polygon([P_ab, B, C, P_ac], facecolor="#FEE2E2", edgecolor=NAVY, lw=1.8))
    ax1.plot([P_ab[0], P_ac[0]], [P_ab[1], P_ac[1]], color=RED, lw=3.0)
    for pt, lbl, col, off in [
        (A, "$v_1 (+p > 0)$\n实测挖方节点", BLUE, (-0.02, 0.08)),
        (B, "$v_2 (-q < 0)$\n实测填方节点", RED, (0.0, 0.09)),
        (C, "$v_3 (-r < 0)$\n实测填方节点", RED, (0.18, -0.05)),
    ]:
        ax1.scatter([pt[0]], [pt[1]], s=65, color=col, edgecolor=INK, zorder=6)
        ax1.text(pt[0] + off[0], pt[1] + off[1], lbl, ha="center", va="center", fontsize=9.2, fontweight="bold", color=col)
    ax1.scatter([P_ab[0], P_ac[0]], [P_ab[1], P_ac[1]], s=48, color=RED, edgecolor=CARD_BG, lw=1.2, zorder=7)
    ax1.text(0.27, 0.69, "$V_+$ 锥体\n精确解析", ha="center", va="center", fontsize=9.5, fontweight="bold", color=NAVY)
    ax1.text(0.56, 0.56, "$V_-$ 楔体\n$V_+ - S$", ha="center", va="center", fontsize=9.5, fontweight="bold", color="#991B1B")
    ax1.annotate("零填挖截距线 $h=0$\n$t_1=\\frac{p}{p+q},\\; t_2=\\frac{p}{p+r}$",
                 xy=(0.24 * P_ab[0] + 0.76 * P_ac[0], 0.24 * P_ab[1] + 0.76 * P_ac[1]), xytext=(0.76, 0.13),
                 ha="center", fontsize=8.8, fontweight="bold", color=RED,
                 arrowprops=dict(arrowstyle="-|>", color=RED, lw=1.2),
                 bbox=dict(boxstyle="round,pad=0.22", fc="#FFF5F5", ec=RED, lw=0.9))
    ax1.set_title("自研约束零线 TIN：实测点直构 + 跨零闭式剖分", fontsize=11.0, fontweight="bold", color=NAVY, pad=6)

    # Right: Independent 4-corner IDW Regular Grid failure mechanism
    ax2.axis("off")
    ax2.set_xlim(-0.12, 1.15)
    ax2.set_ylim(-0.16, 1.08)
    # Draw 3x3 orthogonal grid straddling an oblique boundary & narrow ditch
    for i in range(3):
        for j in range(3):
            x0, y0 = 0.08 + i * 0.28, 0.08 + j * 0.28
            if i == 2 and j == 2:
                fc, ec, hatch = "#FED7AA", "#EA580C", "///"
            elif (i + j) == 2:
                fc, ec, hatch = "#FEF3C7", AMBER, ""
            elif (i + j) < 2:
                fc, ec, hatch = "#FEE2E2", "#94A3B8", ""
            else:
                fc, ec, hatch = "#DBEAFE", "#94A3B8", ""
            ax2.add_patch(patches.Rectangle((x0, y0), 0.28, 0.28, facecolor=fc, edgecolor=ec, lw=1.3, hatch=hatch))
    # Oblique true boundary & true zero line
    ax2.plot([0.04, 0.96], [0.76, 0.22], color=RED, lw=2.6, ls="-")
    ax2.plot([0.16, 0.95, 0.72], [0.94, 0.80, 0.05], color=INK, lw=2.2, ls="--")
    ax2.text(0.50, 0.50, "跨零格四角均高\n$\\bar{h}_c = \\frac{1}{4}\\sum \\hat{h}_{\\mathrm{IDW}}$\n正负高差相互抵消",
             ha="center", va="center", fontsize=8.8, fontweight="bold", color="#92400E",
             bbox=dict(boxstyle="round,pad=0.2", fc=CARD_BG, ec=AMBER, lw=0.9, alpha=0.95))
    ax2.annotate("斜边界正交锯齿\n外溢 / 漏算残差", xy=(0.82, 0.78), xytext=(0.85, 0.97),
                 ha="center", fontsize=8.8, fontweight="bold", color="#C2410C",
                 arrowprops=dict(arrowstyle="-|>", color="#C2410C", lw=1.1))
    ax2.text(0.50, -0.07, "IDW 重采样平滑边沟底 + 四角均高抵消 + 斜边界锯齿",
             ha="center", va="center", fontsize=8.9, fontweight="bold", color=RED)
    ax2.set_title("独立规则方格网：三项离散误差来源示意", fontsize=11.0, fontweight="bold", color=RED, pad=6)

    save_panel(fig, "zero_line_math_diagram.png")


def make_accuracy_and_convergence(bm: dict) -> None:
    # 1. Static accuracy bar chart
    fig, ax1 = plt.subplots(figsize=(7.6, 4.4))
    sA, sB = bm["static_shared"]["A"], bm["static_shared"]["B"]
    items = [
        ("split", "约束零线\nTIN (自研)"),
        ("unsplit", "未剖分\n均高 TIN"),
        ("indep_grid_2m", "独立方格\n2.0 m"),
        ("indep_grid_5m", "独立方格\n5.0 m"),
        ("indep_grid_10m", "独立方格\n10.0 m"),
        ("indep_grid_20m", "独立方格\n20.0 m"),
        ("section25", "横断面\n25 m"),
        ("section50", "横断面\n50 m"),
    ]
    x = np.arange(len(items))
    w = 0.26
    eA_cut = [sA[k]["error_pct"][0] for k, _ in items]
    eA_fill = [sA[k]["error_pct"][1] for k, _ in items]
    eB_mean = [0.5 * (sB[k]["error_pct"][0] + sB[k]["error_pct"][1]) for k, _ in items]

    b1 = ax1.bar(x - w, eA_cut, w, color=RED, edgecolor=INK, lw=0.7, label="工况 1A 狭长边沟挖方误差 (%)", zorder=3)
    b2 = ax1.bar(x, eA_fill, w, color=AMBER, edgecolor=INK, lw=0.7, label="工况 1A 变宽路堤填方误差 (%)", zorder=3)
    b3 = ax1.bar(x + w, eB_mean, w, color=NAVY, edgecolor=INK, lw=0.7, label="工况 1B 全线挖填平均误差 (%)", zorder=3)
    for bars in (b1, b2, b3):
        for bar in bars:
            hv = bar.get_height()
            ax1.text(bar.get_x() + bar.get_width() / 2, hv + 1.0, f"{hv:.1f}",
                     ha="center", va="bottom", fontsize=8.0, fontweight="bold", color=INK, rotation=90)
    ax1.axvspan(-0.48, 0.48, color="#EFF6FF", zorder=1)
    ax1.set_xticks(x)
    ax1.set_xticklabels([lbl for _, lbl in items], fontsize=9.4, fontweight="bold")
    ax1.set_ylim(0, 79)
    ax1.set_ylabel("相对 0.10 m 连续高斯真值绝对误差 / %", fontsize=10.6, fontweight="bold")
    style_ppt_ax(ax1)
    ax1.legend(loc="upper left", fontsize=9.2)
    save_panel(fig, "static_accuracy_bars.png")

    # 2. Multi-density convergence log-log plot
    fig, ax2 = plt.subplots(figsize=(7.6, 4.4))
    conv = bm["convergence_case_1B"]
    fits = bm["convergence_fits"]
    hs = [r["h"] for r in conv]
    ns = [r["n"] for r in conv]
    curves = [
        ("split", "约束零线 TIN（$\\alpha=%.2f$，单调收敛）", NAVY, "o", "-", 2.6),
        ("unsplit", "未剖分均高 TIN（$\\alpha=%.2f$）", TEAL, "s", "--", 1.7),
        ("indep_grid_2m", "独立方格网 2 m（$\\alpha=%.2f$）", BLUE, "^", "-.", 1.7),
        ("indep_grid_5m", "独立方格网 5 m（$\\alpha=%.2f$，1.90%% 地板）", "#0284C7", "D", "-.", 1.7),
        ("indep_grid_10m", "独立方格网 10 m（$\\alpha=%.2f$，3.10%% 地板）", AMBER, "v", ":", 2.1),
        ("indep_grid_20m", "独立方格网 20 m（$\\alpha=%.2f$，7.80%% 地板）", RED, "P", ":", 2.2),
        ("section25", "传统横断面 25 m（高密非单调回弹）", "#7C3AED", "x", "--", 1.7),
    ]
    for mk, lbl_fmt, col, mkr, ls, lw in curves:
        ys_c = [r["mean_cut_fill_error_pct"][mk] for r in conv]
        lbl = lbl_fmt % fits[mk]["alpha"] if "%.2f" in lbl_fmt else lbl_fmt
        ax2.loglog(hs, ys_c, color=col, marker=mkr, ls=ls, lw=lw, ms=6.5, label=lbl, zorder=4)
    h_ref = np.array([5.5, 19.0])
    ax2.loglog(h_ref, 0.72 * (h_ref / 5.5) ** 2, color="#94A3B8", ls=":", lw=1.4, label="理论二阶 $O(h^2)$ 参考斜率")
    ax2.invert_xaxis()
    ax2.set_xticks(hs)
    ax2.xaxis.set_major_formatter(ticker.ScalarFormatter())
    ax2.xaxis.set_minor_formatter(ticker.NullFormatter())
    ax2.set_xticklabels([f"{h:.1f} m\n(N={n})" for h, n in zip(hs, ns)], fontsize=9.2, fontweight="bold")
    ax2.yaxis.set_major_formatter(ticker.FormatStrFormatter("%.1f"))
    ax2.set_ylim(0.45, 25.5)
    ax2.set_xlabel(r"名义测点间距 $h = \sqrt{A/N}$ / m（向右测点逐步加密）", fontsize=10.6, fontweight="bold")
    ax2.set_ylabel("工况 1B 挖填平均相对误差 / %", fontsize=10.6, fontweight="bold")
    style_ppt_ax(ax2)
    ax2.legend(loc="lower left", fontsize=7.9, ncol=1)
    ax2.annotate("20 m 方格网停滞于 7.80% 误差地板", xy=(5.16, 7.80), xytext=(11.5, 16.5),
                 fontsize=9.0, color=RED, fontweight="bold",
                 arrowprops=dict(arrowstyle="-|>", color=RED, lw=1.2),
                 bbox=dict(boxstyle="round,pad=0.22", fc=CARD_BG, ec=RED, lw=0.9))
    ax2.annotate("约束 TIN 单调降至 0.68%", xy=(5.16, 0.68), xytext=(8.8, 0.53),
                 fontsize=9.0, color=NAVY, fontweight="bold",
                 arrowprops=dict(arrowstyle="-|>", color=NAVY, lw=1.2),
                 bbox=dict(boxstyle="round,pad=0.22", fc="#EFF6FF", ec=NAVY, lw=0.9), zorder=8)
    save_panel(fig, "convergence_loglog.png")


def make_predicates_and_scaling(aes: dict) -> None:
    # 1. Exact predicates flip rate
    fig, ax1 = plt.subplots(figsize=(5.8, 4.1))
    preds = aes["experiment_2"]["predicates"]
    eps = [r["epsilon"] for r in preds]
    for key, label, col, mk, ls in [
        ("expanded", "全局鞋带展开公式（最高 78.0% 误判）", RED, "s", "--"),
        ("naive", "常规差向量行列式（24.9% 误判）", AMBER, "^", "-."),
        ("centroid", "质心平移双精度（5.9% 误判）", BLUE, "D", ":"),
        ("robust", "三级自适应精确谓词（12 000 组测试无误判）", TEAL, "o", "-"),
    ]:
        ys_p = [r["methods"][key]["pct"] for r in preds]
        ax1.semilogx(eps, ys_p, color=col, marker=mk, ls=ls, lw=2.3, ms=6.5, label=label, zorder=4)
    ax1.invert_xaxis()
    ax1.set_ylim(-5, 116)
    ax1.set_xlabel(r"近共线扰动尺度 $\varepsilon$ / m（百万米级 UTM / CGCS2000）", fontsize=10.2, fontweight="bold")
    ax1.set_ylabel("方向谓词符号误判率 / %", fontsize=10.2, fontweight="bold")
    style_ppt_ax(ax1)
    ax1.legend(loc="upper left", fontsize=8.3)
    ax1.annotate("6 档共 12 000 组测试误判 0 组\n单次调用平均 1.54～6.11 ns",
                 xy=(1e-9, 0.8), xytext=(1.2e-9, 43.0), ha="center",
                 fontsize=9.0, color=TEAL, fontweight="bold",
                 arrowprops=dict(arrowstyle="-|>", color=TEAL, lw=1.2),
                 bbox=dict(boxstyle="round,pad=0.24", fc=CARD_BG, ec=TEAL, lw=0.95), zorder=8)
    save_panel(fig, "predicates_flip_curve.png")

    # 2. C++20 vs SciPy/Qhull scaling
    fig, ax2 = plt.subplots(figsize=(5.8, 4.1))
    tri = aes["experiment_2"]["triangulation"]
    ns = [r["n"] for r in tri]
    cpp_ms = [r["cpp"]["median_ms"] for r in tri]
    qh_ms = [r["qhull"]["median_ms"] for r in tri]
    sp = [r["speedup"] for r in tri]
    cpp_mb, qh_mb = tri[-1]["cpp"]["peak_process_rss_MB"], tri[-1]["qhull"]["peak_process_rss_MB"]
    ax2.loglog(ns, qh_ms, color=RED, marker="s", ls="--", lw=2.2, ms=6.2, label="SciPy / Qhull 构网中位耗时")
    ax2.loglog(ns, cpp_ms, color=NAVY, marker="o", ls="-", lw=2.6, ms=6.8, label="自研 C++20 核心引擎构网耗时")
    for n_i, c_i, q_i, s_i in zip(ns, cpp_ms, qh_ms, sp):
        if n_i in (1000, 10000, 100000, 500000):
            ax2.annotate(f"{s_i:.1f}×", xy=(n_i, math.sqrt(c_i * q_i)), ha="center", va="center",
                         fontsize=8.8, fontweight="bold", color=TEAL,
                         bbox=dict(boxstyle="round,pad=0.18", fc=CARD_BG, ec=TEAL, lw=0.85))
    ax2.annotate(f"50 万点峰值内存：\nC++20 仅 {cpp_mb:.1f} MB\nQhull {qh_mb:.0f} MB（省 14.3×）",
                 xy=(500000, cpp_ms[-1]), xytext=(26000, 0.35),
                 fontsize=8.8, color=NAVY, fontweight="bold",
                 arrowprops=dict(arrowstyle="-|>", color=NAVY, lw=1.1),
                 bbox=dict(boxstyle="round,pad=0.24", fc="#EFF6FF", ec=NAVY, lw=0.9))
    ax2.set_xlabel("实测点云规模 $N$ / 个（Apple M4, Clang 21 -O3）", fontsize=10.2, fontweight="bold")
    ax2.set_ylabel("Delaunay 构网中位耗时 / ms", fontsize=10.2, fontweight="bold")
    style_ppt_ax(ax2)
    ax2.legend(loc="upper left", fontsize=8.8)
    save_panel(fig, "cpp_qhull_scaling.png")


def make_uncertainty_and_thinning(bm: dict, aes: dict, npz: dict) -> None:
    # 1. Spatial correlation & datum drift
    fig, ax1 = plt.subplots(figsize=(5.8, 4.1))
    regs = {(r["kind"], r["mm"], r["length"]): r for r in bm["rtk_case_1B"]["regimes"]}
    lcs = [0, 20, 50, 100]
    sd4 = [regs[("iid", 4, 0)]["sd"][2] if L == 0 else regs[("correlated", 4, L)]["sd"][2] for L in lcs]
    sd10 = [regs[("iid", 10, 0)]["sd"][2] if L == 0 else regs[("correlated", 10, L)]["sd"][2] for L in lcs]
    ax1.plot(lcs, sd10, color=RED, marker="s", lw=2.4, ms=6.8, label=r"$\sigma_z = 10$ mm（净方 SD 放大 18.8× 至 450.8 m³）", zorder=4)
    ax1.plot(lcs, sd4, color=BLUE, marker="o", lw=2.3, ms=6.5, label=r"$\sigma_z = 4$ mm（净方 SD 放大 18.0× 至 186.7 m³）", zorder=4)
    base_net = regs[("iid", 4, 0)]["mean"][2]
    d2 = abs(regs[("datum", 2, 0)]["mean"][2] - base_net)
    d5 = abs(regs[("datum", 5, 0)]["mean"][2] - base_net)
    d10 = abs(regs[("datum", 10, 0)]["mean"][2] - base_net)
    d81 = abs(regs[("datum_real_uncorrected", 80.86, 0)]["mean"][2] - base_net)
    ax1.axhline(d2, color=TEAL, ls="--", lw=1.6, zorder=3)
    ax1.text(60, d2 + 14, f"全局基准偏移 +2 mm：+{d2:.0f} m³", ha="center", fontsize=8.6, color=TEAL, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.15", fc=CARD_BG, ec="none", alpha=0.93))
    ax1.axhline(d5, color=AMBER, ls="-.", lw=1.6, zorder=3)
    ax1.text(30, d5 + 14, f"全局基准偏移 +5 mm：+{d5:.0f} m³", ha="center", fontsize=8.6, color=AMBER, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.15", fc=CARD_BG, ec="none", alpha=0.93))
    ax1.text(0.985, 0.022,
             f"未改正基准偏置影响：+10 mm → +{d10:.0f} m³\n未改正 −80.86 mm → +{d81:,.0f} m³（+33.2%）",
             transform=ax1.transAxes, ha="right", va="bottom", fontsize=7.9, color="#7F1D1D", fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.22", fc="#FEF2F2", ec=RED, lw=1.0, alpha=0.97))
    ax1.set_xlim(-4, 106)
    ax1.set_ylim(0, 625)
    ax1.set_xlabel(r"RTK 高程误差空间相关长度 $L_c$ / m", fontsize=10.2, fontweight="bold")
    ax1.set_ylabel(r"工况 1B 净方标准差或偏置 / $\mathrm{m}^3$", fontsize=10.2, fontweight="bold")
    style_ppt_ax(ax1)
    ax1.legend(loc="upper left", fontsize=8.3)
    save_panel(fig, "datum_and_correlation.png")

    # 2. 295,857 invariant pixels histogram + half-wave inset
    xs, ys = npz["xs"].astype(float), npz["ys"].astype(float)
    z19, z21 = npz["z2019"].astype(float), npz["z2021"].astype(float)
    XX, YY = np.meshgrid(xs, ys)
    in_work = (XX >= 253780) & (XX <= 254610) & (YY >= 4060970) & (YY <= 4061390)
    raw_dz_mm = (z21 - z19)[~in_work] * 1000.0
    raw_dz_mm = raw_dz_mm[(raw_dz_mm > -280) & (raw_dz_mm < 140)]

    fig, ax2 = plt.subplots(figsize=(5.8, 4.1))
    bias_mm = bm["metadata"]["datum_coregistration"]["median_bias_mm"]
    nmad_mm = bm["metadata"]["datum_coregistration"]["nmad_mm"]
    ax2.hist(raw_dz_mm, bins=75, density=True, color="#BFDBFE", edgecolor=BLUE, lw=0.45, alpha=0.88,
             label="外围 295 857 个不变地物像元实测高差", zorder=2)
    ax2.plot([bias_mm, bias_mm], [0.0, 0.0133], color=RED, lw=2.3,
             label=f"中位数基准偏置 {bias_mm:.2f} mm (NMAD={nmad_mm:.1f} mm)", zorder=4)
    ax2.plot([0.0, 0.0], [0.0, 0.0133], color=INK, lw=1.4, ls="--",
             label="配准对齐零偏置基准线", zorder=3)
    hw = bm["rtk_case_1B"]["half_wave"]
    ins = ax2.inset_axes([0.59, 0.30, 0.38, 0.36], facecolor=CARD_BG)
    sigs = [r["mm"] for r in hw]
    rdiffs = [abs(r["relative_diff_pct"]) * 1e4 for r in hw]
    ix = np.arange(len(sigs))
    ins.bar(ix, rdiffs, color=TEAL, edgecolor=INK, lw=0.6, width=0.55)
    ins.set_xticks(ix)
    ins.set_xticklabels([str(s) for s in sigs], fontsize=7.5)
    ins.set_title("半波整流解析 vs 仿真偏差", fontsize=7.6, fontweight="bold", pad=3)
    ins.set_xlabel(r"$\sigma_z$ / mm", fontsize=7.4)
    ins.set_ylabel(r"$10^{-4}\%$", fontsize=7.4)
    ins.set_ylim(0, 7.9)
    ins.tick_params(labelsize=7.2, direction="in")
    for idx_i, val_i in enumerate(rdiffs):
        lbl_i = "<0.01" if val_i < 0.05 else f"{val_i:.1f}"
        ins.text(idx_i, val_i + 0.25, lbl_i, ha="center", va="bottom", fontsize=7.0, fontweight="bold", color=NAVY)
    ax2.set_xlim(-250, 178)
    ax2.set_ylim(0, 0.0180)
    ax2.set_xlabel(r"两期原始高差 $\Delta z_{\mathrm{raw}} = z_{2021}-z_{2019}$ / mm", fontsize=10.2, fontweight="bold")
    ax2.set_ylabel("概率密度", fontsize=10.2, fontweight="bold")
    style_ppt_ax(ax2)
    leg = ax2.legend(loc="upper left", fontsize=8.1, framealpha=1.0)
    leg.set_zorder(10)
    save_panel(fig, "stable_pixels_hist.png")

    # 3. Conformal change significance bars
    fig, ax3 = plt.subplots(figsize=(5.8, 4.1))
    s5 = aes["experiment_5"]["settings"]
    emp = bm["empirical_change_audit"]
    cats = ["400 随机\n(受控地形)", "400 规则\n(受控地形)", "1600 随机\n(受控地形)", "加州高铁实测\n样本外测试集"]
    fp_fixed = [s5[0]["mean"][1] * 100, s5[1]["mean"][1] * 100, s5[2]["mean"][1] * 100, emp["fixed_fp_pct"]]
    fp_conf = [s5[0]["mean"][0] * 100, s5[1]["mean"][0] * 100, s5[2]["mean"][0] * 100, emp["conformal_fp_pct"]]
    pw_conf = [s5[0]["mean"][2] * 100, s5[1]["mean"][2] * 100, s5[2]["mean"][2] * 100, emp["power_conformal_pct"]]
    xc = np.arange(len(cats))
    bw = 0.31
    b_f = ax3.bar(xc - 0.175, fp_fixed, bw, color=RED, edgecolor=INK, lw=0.7, label="传统固定高斯阈值误报率 (%)", zorder=3)
    b_c = ax3.bar(xc + 0.175, fp_conf, bw, color=TEAL, edgecolor=INK, lw=0.7, label="分割共形检验误报率 (%)", zorder=3)
    for b in b_f:
        ax3.text(b.get_x() + b.get_width() / 2, b.get_height() + 0.8, f"{b.get_height():.1f}%",
                 ha="center", va="bottom", fontsize=8.5, color=RED, fontweight="bold")
    for b, pw in zip(b_c, pw_conf):
        hv = b.get_height()
        hv_s = f"{hv:.2f}%" if (hv < 0.1 or abs(hv - emp["conformal_fp_pct"]) < 1e-6) else f"{hv:.1f}%"
        pw_s = f"{pw:.1f}%" if pw >= 99.5 else f"{pw:.0f}%"
        ax3.text(b.get_x() + b.get_width() / 2 + 0.06, hv + 0.85, f"{hv_s}\n检{pw_s}",
                 ha="center", va="bottom", fontsize=7.5, color=TEAL, fontweight="bold")
    ax3.set_xticks(xc)
    ax3.set_xticklabels(cats, fontsize=9.0, fontweight="bold")
    ax3.set_xlim(-0.55, 3.75)
    ax3.set_ylim(0, 44)
    ax3.set_ylabel("不变区域虚假土方误报面积率 / %", fontsize=10.2, fontweight="bold")
    style_ppt_ax(ax3)
    ax3.legend(loc="upper center", fontsize=8.5)
    save_panel(fig, "conformal_fp_bars.png")

    # 4. 200,000-pt bare-earth LiDAR thinning
    fig, ax4 = plt.subplots(figsize=(5.8, 4.1))
    trials = bm["thinning_cahsr_200k"]["trials"]
    tols = [0.08, 0.15, 0.30]
    ad_res, gr_res, ret_pct, ad_err = [], [], [], []
    for tol in tols:
        sub = [r for r in trials if abs(r["tolerance"] - tol) < 1e-6]
        ad_res.append(np.mean([r["adaptive"]["max_residual_m"] for r in sub]))
        gr_res.append(np.mean([r["grid"]["max_residual_m"] for r in sub]))
        ret_pct.append(np.mean([r["adaptive"]["retention_pct"] for r in sub]))
        ad_err.append(np.mean([0.5 * sum(r["adaptive"]["pct_error_full"]) for r in sub]))
    xt = np.arange(len(tols))
    wt = 0.33
    ba = ax4.bar(xt - wt / 2, ad_res, wt, color=NAVY, edgecolor=INK, lw=0.7, label="自适应贪心 TIN 最大高程残差 / m", zorder=3)
    bg = ax4.bar(xt + wt / 2, gr_res, wt, color=AMBER, edgecolor=INK, lw=0.7, label="等点数规则格网最大高程残差 / m", zorder=3)
    for i, (b1, b2) in enumerate(zip(ba, bg)):
        ratio = gr_res[i] / ad_res[i]
        ax4.text(b1.get_x() + b1.get_width() / 2 - 0.02, b1.get_height() + 0.15,
                 f"{ad_res[i]:.3f} m\n(方量差{ad_err[i]:.2f}%)",
                 ha="center", va="bottom", fontsize=7.8, color=NAVY, fontweight="bold")
        ax4.text(b2.get_x() + b2.get_width() / 2, b2.get_height() + 0.15,
                 f"{gr_res[i]:.2f} m\n({ratio:.1f}× 劣化)",
                 ha="center", va="bottom", fontsize=8.3, color="#B45309", fontweight="bold")
    ax4.set_xticks(xt)
    ax4.set_xticklabels([f"容差 $\\tau={t:.2f}$ m\n(仅保留 {rp:.1f}%)" for t, rp in zip(tols, ret_pct)], fontsize=9.2, fontweight="bold")
    ax4.set_ylim(0, 7.6)
    ax4.set_ylabel("全点云 (20 万点) 最大高程残差 / m", fontsize=10.2, fontweight="bold")
    style_ppt_ax(ax4)
    ax4.legend(loc="upper left", fontsize=8.5)
    save_panel(fig, "lidar_200k_thinning.png")


def main() -> None:
    bm = json.loads((CAHSR_DIR / "cahsr_master_benchmark.json").read_text(encoding="utf-8"))
    aes = json.loads((AES_DIR / "aes_master_experiments.json").read_text(encoding="utf-8"))
    npz = np.load(CAHSR_DIR / "public_data" / "cahsr_american_ave_2019_2021.npz")
    make_hero_cover(bm, npz)
    make_dem_and_profile(bm, npz)
    make_zero_line_diagram()
    make_accuracy_and_convergence(bm)
    make_predicates_and_scaling(aes)
    make_uncertainty_and_thinning(bm, aes, npz)
    print("ALL 13 PPT ASSETS GENERATED SUCCESSFULLY!")


if __name__ == "__main__":
    main()
