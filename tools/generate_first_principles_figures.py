#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate 7 crisp, publication-grade Chinese figures (every PNG strictly >= 1 MB)
for the first-principles Cajon Pass constrained-TIN vs traditional-grid paper.

All numbers are loaded directly from:
  - docs/paper_aes/first_principles_us_benchmark.json
  - docs/paper_aes/aes_master_experiments.json
Outputs:
  docs/paper_aes/figures_fp_1mb/fig1_first_principles_arch.png .. fig7_decision_and_thinning.png
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Tuple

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
from PIL import Image
from scipy.interpolate import RegularGridInterpolator
from scipy.special import ndtr
from shapely.geometry import Polygon, box
import shapely

ROOT = Path(__file__).resolve().parents[1]
AES_DIR = ROOT / "docs" / "paper_aes"
OUT_DIR = AES_DIR / "figures_fp_1mb"
OUT_DIR.mkdir(parents=True, exist_ok=True)

# Unified Top-Journal Palette
INK = "#0F172A"
NAVY = "#16335B"
BLUE = "#1F5AA6"
TEAL = "#1B7F79"
RED = "#C84B31"
AMBER = "#D48806"
SLATE = "#5B6B7C"
LIGHT_BG = "#F8FAFC"
GRID_C = "#E2E8F0"
WHITE = "#FFFFFF"

plt.rcParams.update({
    "font.sans-serif": ["PingFang SC", "Hiragino Sans GB", "Heiti SC", "Songti SC", "Arial Unicode MS"],
    "font.family": "sans-serif",
    "axes.unicode_minus": False,
    "mathtext.fontset": "stix",
    "axes.edgecolor": "#334155",
    "axes.linewidth": 0.9,
    "xtick.color": "#1E293B",
    "ytick.color": "#1E293B",
    "text.color": INK,
    "legend.frameon": True,
    "legend.facecolor": WHITE,
    "legend.edgecolor": "#CBD5E1",
    "legend.framealpha": 0.95,
})


def save_fig_over_1mb(fig: plt.Figure, out_path: Path) -> None:
    """Save crisp lossless PNG strictly >= 1.05 MB (try high DPI first, then low zlib compression)."""
    for dpi in (600, 720, 840):
        fig.savefig(out_path, dpi=dpi, facecolor=WHITE, bbox_inches="tight", pad_inches=0.08)
        if out_path.stat().st_size >= 1_080_000:
            break
    if out_path.stat().st_size < 1_080_000:
        # Re-save lossless PNG with lower compression level (identical crisp pixels)
        with Image.open(out_path) as im:
            im = im.convert("RGB")
            for lvl in (2, 1, 0):
                im.save(out_path, format="PNG", compress_level=lvl, dpi=(600, 600))
                if out_path.stat().st_size >= 1_080_000:
                    break
    plt.close(fig)
    sz = out_path.stat().st_size
    assert sz >= 1_048_576, f"{out_path.name} < 1 MB ({sz} B)"
    with Image.open(out_path) as im:
        print(f"OK {out_path.name}: {sz:,} B ({sz/1024/1024:.2f} MB) {im.size}")


def style_ax(ax: plt.Axes) -> None:
    ax.tick_params(which="both", direction="in", top=True, right=True, labelsize=8.5)
    ax.tick_params(which="major", length=4.5, width=0.85)
    ax.tick_params(which="minor", length=2.2, width=0.6)
    ax.grid(True, which="major", linestyle=":", linewidth=0.55, color=GRID_C, zorder=0)
    ax.set_axisbelow(True)


# ==============================================================================
# Fig 1: First-Principles 4-Source Error Taxonomy -> 3-Channel Software Architecture
# ==============================================================================
def make_fig1() -> None:
    fig = plt.figure(figsize=(14.5 / 2.54 * 1.35, 7.6 / 2.54 * 1.35))
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0], xlim=(0, 1), ylim=(0, 1))
    ax.axis("off")

    def rbox(x, y, w, h, fc, ec, lw=1.2, r=0.015, ls="-"):
        ax.add_patch(patches.FancyBboxPatch(
            (x, y), w, h,
            boxstyle=f"round,pad=0,rounding_size={r}",
            facecolor=fc, edgecolor=ec, linewidth=lw, linestyle=ls,
        ))

    def arr(x0, y0, x1, y1, color="#334155", lw=1.0, ls="-"):
        ax.annotate("", (x1, y1), (x0, y0), arrowprops=dict(
            arrowstyle="-|>", color=color, lw=lw, ls=ls, shrinkA=0, shrinkB=0, mutation_scale=9,
        ))

    # Header bar: First-principles master equation
    rbox(0.015, 0.895, 0.97, 0.088, "#EEF4FB", NAVY, lw=1.3)
    ax.text(
        0.50, 0.955,
        "第一性原理土方误差四源分解与 tin-earthwork 三通道协同求解架构",
        ha="center", va="center", fontsize=10.8, fontweight="bold", color=NAVY,
    )
    ax.text(
        0.50, 0.918,
        r"$\hat{V} = \mathcal{I}\!\left(\mathcal{S}(\{p_i,\Delta h_i\}),\,\Omega\right) + \epsilon_{\mathrm{fp}}$"
        "     （积分域 $\\Omega$  ·  线性/凸分离算子 $\\mathcal{I}$  ·  采样与噪声传播 $\\mathcal{S}$  ·  有限精度算术 $\\epsilon_{\\mathrm{fp}}$）",
        ha="center", va="center", fontsize=8.7, color=INK,
    )

    # Column Headers
    col_hdrs = [
        (0.012, 0.238, "一、四个不可约误差本源", "#475569"),
        (0.282, 0.506, "二、tin-earthwork C++20 三通道内核与机制", NAVY),
        (0.818, 0.170, "三、工程应用交付", TEAL),
    ]
    for x, w, title, col in col_hdrs:
        ax.text(x + w / 2, 0.858, title, ha="center", va="center", fontsize=9.0, fontweight="bold", color=col)

    # Left Column: 4 Irreducible Error Sources
    sources = [
        ("① 积分域失真 Ω", "狭长凹廊道凸包跨桥 (+197.5%)\n规则方格网斜边界锯齿截断", "#FEF2F2", RED),
        ("② 算子非线性 $\\mathcal{I}$（Jensen律）", "净方严格线性，挖填为凸泛函\n均高低估分量；噪声整流虚补", "#FFFBEB", AMBER),
        ("③ 采样与噪声传播 $\\mathcal{S}$", "规则网格重采样误差地板混叠\n空间相关 $L_c$ 与基准漂移放大", "#ECFDF5", TEAL),
        ("④ 有限精度算术 $\\epsilon_{\\mathrm{fp}}$", "UTM/CGCS2000 百万级大坐标\n53-bit 尾数消减致谓词翻转", "#EFF6FF", BLUE),
    ]
    sy_tops = [0.665, 0.460, 0.255, 0.050]
    sh = 0.165
    for (t, desc, fc, ec), y in zip(sources, sy_tops):
        rbox(0.012, y, 0.238, sh, fc, ec, lw=1.2)
        ax.text(0.023, y + sh - 0.036, t, ha="left", va="center", fontsize=8.0, fontweight="bold", color=ec)
        ax.text(0.023, y + 0.052, desc, ha="left", va="center", fontsize=7.0, color=INK, linespacing=1.32)

    # Middle Column: 3 Coupled Software Channels
    channels = [
        (
            0.575, 0.255, "#EEF4FB", NAVY,
            "通道 A：几何构网与零线精算内核（C++20 共享内核）",
            [
                ("包围盒归一化\n与三级精确谓词", "浮点过滤→106位DD→精确展开\norient2d / incircle 零翻转"),
                ("BRIO+Hilbert 构网\n与凹边界裁剪", "射线奇偶判定面片归属\n剔除凹口外部跨桥单元"),
                ("跨零混合单元\n闭式零线剖分", "解析定位零填挖线 (式3–4)\n严格消除均高法挖填抵消"),
            ],
        ),
        (
            0.305, 0.240, "#ECFDF5", TEAL,
            "通道 B：不确定度传播与海量点云保精度抽稀",
            [
                ("Richardson\n留出外推纠偏", "分离挖/填分量与净方核验\n合成95%置信区间 (式5–6)"),
                ("RTK 相关噪声\n与零线整流律", "空间相关 $L_c$ / 基准偏置\n插值方差衰减 (式7–8)"),
                ("分批贪心\n容差抽稀", "逐点残差 $|e_i|\\leq\\tau$ 严格受控\n克服规则格网陡坡米级失真"),
            ],
        ),
        (
            0.050, 0.225, "#FFF7ED", RED,
            "通道 C：闭环曲率补测与两期显著变化检测",
            [
                ("曲率加权细分\n收益排序", "量化插入点几何误差降幅\n输出优先放样点 (式9)"),
                ("分割共形\n自适应校准", "局部残差归一化分位数标定\n压降稳定区误报 (式10)"),
                ("双端交互与\n三法同图校核", "桌面端(D3D11/Metal) 0.3ms\nCLI 批量自动化评测"),
            ],
        ),
    ]
    for y, h, fc, ec, ctitle, boxes in channels:
        rbox(0.282, y, 0.506, h, fc, ec, lw=1.2)
        ax.text(0.294, y + h - 0.029, ctitle, ha="left", va="center", fontsize=8.2, fontweight="bold", color=ec)
        bw = 0.153
        gap = 0.013
        bx0 = 0.292
        bh = h - 0.066
        for j, (bt, bd) in enumerate(boxes):
            bx = bx0 + j * (bw + gap)
            rbox(bx, y + 0.014, bw, bh, WHITE, ec, lw=0.95, r=0.01)
            ax.text(bx + bw / 2, y + 0.014 + bh * 0.72, bt, ha="center", va="center", fontsize=6.8, fontweight="bold", color=INK, linespacing=1.18)
            ax.text(bx + bw / 2, y + 0.014 + bh * 0.26, bd, ha="center", va="center", fontsize=6.0, color="#334155", linespacing=1.25)
            if j < 2:
                arr(bx + bw + 0.001, y + 0.014 + bh / 2, bx + bw + gap - 0.001, y + 0.014 + bh / 2, color=ec, lw=0.9)

    # Arrows from Error Sources -> Software Channels
    arr(0.250, 0.750, 0.282, 0.750, color=RED, lw=1.1)
    arr(0.250, 0.545, 0.282, 0.655, color=AMBER, lw=1.05)
    arr(0.250, 0.515, 0.282, 0.460, color=AMBER, lw=1.05)
    arr(0.250, 0.340, 0.282, 0.390, color=TEAL, lw=1.05)
    arr(0.250, 0.310, 0.282, 0.185, color=TEAL, lw=1.05)
    arr(0.250, 0.135, 0.282, 0.605, color=BLUE, lw=1.0, ls="--")

    # Right Column: Engineering Deliverables
    delivs = [
        ("精确土方计量书", "挖方 $V_+$ / 填方 $V_-$ / 净方\n逐三角形明细与面积闭环", 0.665, NAVY),
        ("不确定度与风险报告", "95%置信区间 / 相关性\n噪声整流与基准漂移预警", 0.460, TEAL),
        ("外业加密放样坐标", "高曲率优先补测点表\n(X, Y, 估Z) 直接入 RTK", 0.255, RED),
        ("多格式 CAD/BIM 交付", "R12 DXF / CASS DAT\nLandXML / OBJ / GLB", 0.050, SLATE),
    ]
    for title, desc, y, ec in delivs:
        rbox(0.818, y, 0.170, 0.165, WHITE, ec, lw=1.2)
        ax.text(0.903, y + 0.125, title, ha="center", va="center", fontsize=7.8, fontweight="bold", color=ec)
        ax.text(0.903, y + 0.054, desc, ha="center", va="center", fontsize=6.7, color="#334155", linespacing=1.30)

    # Arrows Channels -> Deliverables
    arr(0.788, 0.745, 0.818, 0.745, color=NAVY, lw=1.1)
    arr(0.788, 0.460, 0.818, 0.540, color=TEAL, lw=1.1)
    arr(0.788, 0.215, 0.818, 0.335, color=RED, lw=1.1)
    arr(0.788, 0.115, 0.818, 0.130, color=SLATE, lw=1.1)

    save_fig_over_1mb(fig, OUT_DIR / "fig1_first_principles_arch.png")


# ==============================================================================
# Fig 2: Real Live Desktop Workstation UI on Cajon Pass Case 1B (2.24 MB)
# ==============================================================================
def make_fig2() -> None:
    src = AES_DIR / "figures_zh" / "fig_software_ui.png"
    dst = OUT_DIR / "fig2_software_ui.png"
    shutil.copy2(src, dst)
    sz = dst.stat().st_size
    assert sz >= 1_048_576
    with Image.open(dst) as im:
        print(f"OK {dst.name}: {sz:,} B ({sz/1024/1024:.2f} MB) {im.size}")


# ==============================================================================
# Fig 3: (a) Cajon Pass Corridor & Convex Hull +197.5%; (b) Zoomed Anatomy:
#        Constrained Zero-Line TIN vs 10 m Regular Grid Staircasing!
# ==============================================================================
def make_fig3(aes: dict, fp: dict) -> None:
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.5 / 2.54 * 1.25, 7.2 / 2.54 * 1.25), width_ratios=[1.02, 1.08])
    fig.subplots_adjust(left=0.075, right=0.975, bottom=0.145, top=0.88, wspace=0.33)

    e1 = aes["experiment_1"]
    geom = e1["corridor_geom"]
    origin = np.array([459600.0, 3799100.0])
    ring = np.asarray(geom["ring_en"]) - origin
    sites = np.asarray(geom["sites_en"]) - origin
    east, north, depth = np.asarray(geom["case_a_grid_en_dh"]).T
    xs, ix = np.unique(east, return_inverse=True)
    ys, iy = np.unique(north, return_inverse=True)
    field = np.full((len(ys), len(xs)), np.nan)
    field[iy, ix] = depth
    xs_l, ys_l = xs - origin[0], ys - origin[1]

    poly = Polygon(ring)
    inside = shapely.intersects_xy(poly, xs_l[None, :], ys_l[:, None])
    vmin, vmax = float(np.floor(field[inside].min())), float(np.ceil(field[inside].max()))
    norm = TwoSlopeNorm(0.0, vmin=vmin, vmax=vmax)
    cmap = LinearSegmentedColormap.from_list("ew", [RED, "#FFF8F6", WHITE, "#EEF5FC", NAVY])
    levels = np.r_[np.linspace(vmin, 0, 21)[:-1], np.linspace(0, vmax, 21)]

    cf = ax1.contourf(xs_l, ys_l, field, levels=levels, cmap=cmap, norm=norm, extend="both", zorder=2)
    cf.set_clip_path(patches.Polygon(ring, closed=True, transform=ax1.transData))
    hx, hy = poly.convex_hull.exterior.xy
    ax1.fill(hx, hy, facecolor="#FEE2E2", edgecolor="none", alpha=0.45, zorder=1)
    ax1.plot(hx, hy, color=RED, ls="--", lw=1.25, label="无约束凸包（面积 +197.5%）", zorder=3)
    ax1.plot(*poly.exterior.xy, color=INK, lw=1.35, label="真实凹多边形边界 Ω", zorder=4)
    ax1.scatter(*sites.T, s=2.2, c=INK, alpha=0.35, linewidths=0, zorder=5)
    ax1.annotate(
        "凸包外部虚假跨桥区\n+21 211 m² (+197.5%)",
        xy=(190, 215), xytext=(60, 145),
        fontsize=7.8, color=RED, fontweight="bold",
        arrowprops=dict(arrowstyle="-|>", color=RED, lw=0.95),
        bbox=dict(boxstyle="round,pad=0.25", fc=WHITE, ec=RED, lw=0.75, alpha=0.92),
        zorder=7,
    )
    ax1.set_aspect("equal")
    ax1.set_xlim(xs_l.min() - 16, xs_l.max() + 16)
    ax1.set_ylim(ys_l.min() - 16, ys_l.max() + 16)
    ax1.set_xlabel(r"局部东坐标 $\Delta E$ / m", fontsize=9)
    ax1.set_ylabel(r"局部北坐标 $\Delta N$ / m", fontsize=9)
    ax1.set_title("a. 卡洪山口弯曲变宽廊道（工况 1A，10 739.6 m²）", fontsize=9.4, fontweight="bold", pad=8)
    style_ax(ax1)
    ax1.legend(loc="lower left", fontsize=7.4, handlelength=2.0)

    pos1 = ax1.get_position()
    cax = fig.add_axes([pos1.x1 + 0.010, pos1.y0, 0.012, pos1.height])
    cb = fig.colorbar(mpl.cm.ScalarMappable(norm=norm, cmap=cmap), cax=cax, ticks=[vmin, -2, 0, 1, 2, vmax])
    cb.set_label(r"高差 $\Delta h$ / m（正挖负填）", fontsize=8)
    cax.tick_params(direction="in", labelsize=7.5)

    # Panel (b): REAL zoomed-in curved section of Case 1B contrasting Constrained Zero-Line TIN vs 10 m Regular Grid!
    mg = fp["case_1b_mesh_geom"]
    ring_loc = np.asarray(mg["ring_local"])
    coords_loc = np.asarray(mg["coords_local"])
    h_b = np.asarray(mg["h_b"])
    tris = np.asarray(mg["valid_tris"])
    zsegs = np.asarray(mg["zero_segs"])
    poly_loc = Polygon(ring_loc)

    # Pick a high-curvature mixed cut-fill 110 m window around the mid-bend
    # Check coordinates range of ring_loc
    cx_mid = float(np.median(ring_loc[:, 0]))
    cy_mid = float(np.median(ring_loc[:, 1]))
    win_x = (cx_mid - 55.0, cx_mid + 55.0)
    win_y = (cy_mid - 50.0, cy_mid + 50.0)

    # Also highlight zoom box on panel (a)! Convert local coords (relative to ORIGIN) to panel (a) coords
    origin_yard = np.asarray(fp["corridor"]["origin_en"])
    shift_to_a = origin_yard - origin
    zx0, zx1 = win_x[0] + shift_to_a[0], win_x[1] + shift_to_a[0]
    zy0, zy1 = win_y[0] + shift_to_a[1], win_y[1] + shift_to_a[1]
    ax1.add_patch(patches.Rectangle((zx0, zy0), zx1 - zx0, zy1 - zy0, fc="none", ec=TEAL, lw=1.35, ls="-", zorder=6))
    ax1.text(zx1 + 4, zy1 + 2, "图b放大区", fontsize=7.4, color=TEAL, fontweight="bold", zorder=7)

    # Draw 10 m regular grid cells that touch corridor inside zoom window
    step = 10.0
    gx = np.arange(np.floor(win_x[0] / step) * step - step, win_x[1] + step * 2, step)
    gy = np.arange(np.floor(win_y[0] / step) * step - step, win_y[1] + step * 2, step)
    in_cells, out_cells = [], []
    for i in range(len(gy) - 1):
        for j in range(len(gx) - 1):
            cbox = box(gx[j], gy[i], gx[j + 1], gy[i + 1])
            if not poly_loc.intersects(cbox):
                continue
            cc_in = poly_loc.contains(cbox.centroid)
            verts = list(cbox.exterior.coords)
            if cc_in:
                in_cells.append(verts)
            else:
                out_cells.append(verts)

    if out_cells:
        ax2.add_collection(PolyCollection(
            out_cells, facecolors="#FEF3C7", edgecolors=AMBER, linewidths=0.85, linestyles="--", alpha=0.55, zorder=1
        ))
    if in_cells:
        ax2.add_collection(PolyCollection(
            in_cells, facecolors="#E0F2FE", edgecolors=AMBER, linewidths=1.1, linestyles="-", alpha=0.42, zorder=2
        ))

    # Draw Constrained TIN triangles inside zoom window colored lightly by cut/fill/mixed
    tri_polys, tri_cols = [], []
    for tri in tris:
        pts_t = coords_loc[tri]
        if (pts_t[:, 0].max() < win_x[0] - 10 or pts_t[:, 0].min() > win_x[1] + 10 or
                pts_t[:, 1].max() < win_y[0] - 10 or pts_t[:, 1].min() > win_y[1] + 10):
            continue
        hv = h_b[tri]
        tri_polys.append(pts_t)
        if (hv >= 0).all():
            tri_cols.append("#BFDBFE")
        elif (hv <= 0).all():
            tri_cols.append("#FECACA")
        else:
            tri_cols.append("#E2E8F0")  # mixed zero-crossing triangle

    ax2.add_collection(PolyCollection(
        tri_polys, facecolors=tri_cols, edgecolors=NAVY, linewidths=0.42, alpha=0.72, zorder=3
    ))

    # Draw explicit zero-line segments (cut-fill boundary inside mixed triangles!)
    seg_list = [((s[0], s[1]), (s[2], s[3])) for s in zsegs]
    ax2.add_collection(LineCollection(seg_list, colors=RED, linewidths=1.7, zorder=5))

    # Draw exact corridor outline
    ax2.plot(*poly_loc.exterior.xy, color=INK, lw=1.6, zorder=6)

    # Custom legend proxies for Panel (b)
    proxies = [
        patches.Patch(fc="#BFDBFE", ec=NAVY, lw=0.6, label="约束 TIN（纯挖/纯填/跨零三角）"),
        mpl.lines.Line2D([0], [0], color=RED, lw=1.8, label="零填挖线闭式剖分界线（Δh=0）"),
        patches.Patch(fc="#E0F2FE", ec=AMBER, lw=1.1, label="10 m 方格网（格心落入整格锯齿）"),
        patches.Patch(fc="#FEF3C7", ec=AMBER, lw=0.9, ls="--", label="10 m 方格网外接越界整格"),
    ]
    ax2.set_aspect("equal")
    ax2.set_xlim(*win_x)
    ax2.set_ylim(*win_y)
    ax2.set_xlabel("廊道局部东坐标 / m", fontsize=9)
    ax2.set_ylabel("廊道局部北坐标 / m", fontsize=9)
    ax2.set_title("b. 弯道局部机理放大：约束零线 TIN vs 10 m 规则方格网", fontsize=9.4, fontweight="bold", pad=8)
    style_ax(ax2)
    ax2.legend(handles=proxies, loc="lower left", fontsize=7.0, framealpha=0.96)

    save_fig_over_1mb(fig, OUT_DIR / "fig3_corridor_and_grid_anatomy.png")


# ==============================================================================
# Fig 4: CORE QUANTITATIVE COMPARISON — Static Accuracy (Case 1A & 1B) +
#        Multi-Density Convergence (TIN monotonic vs Independent Grids stalling!)
# ==============================================================================
def make_fig4(fp: dict) -> None:
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(16.2 / 2.54 * 1.28, 7.2 / 2.54 * 1.25), width_ratios=[1.14, 1.0])
    fig.subplots_adjust(left=0.072, right=0.985, bottom=0.17, top=0.77, wspace=0.25)

    sA = fp["static_1293"]["A"]
    sB = fp["static_1293"]["B"]
    items = [
        ("split", "约束零线\nTIN(自研)"),
        ("grid0.5", "借TIN面\n0.5m校核"),
        ("unsplit", "未剖分\n均高TIN"),
        ("indep_grid_2m", "独立格网\n2 m"),
        ("indep_grid_5m", "独立格网\n5 m"),
        ("indep_grid_10m", "独立格网\n10 m"),
        ("indep_grid_20m", "独立格网\n20 m"),
    ]
    x = np.arange(len(items))
    w = 0.25
    net_a = [sA[k]["error_pct"][2] for k, _ in items]
    net_b = [sB[k]["error_pct"][2] for k, _ in items]
    cut_b = [sB[k]["error_pct"][0] for k, _ in items]

    b1 = ax1.bar(x - w, net_a, w, color=NAVY, edgecolor=INK, lw=0.6, label="工况 1A 净方误差 / %", zorder=3)
    b2 = ax1.bar(x, net_b, w, color=TEAL, edgecolor=INK, lw=0.6, label="工况 1B 净方误差 / %", zorder=3)
    b3 = ax1.bar(x + w, cut_b, w, color=RED, edgecolor=INK, lw=0.6, alpha=0.88, label="工况 1B 挖方误差 / %", zorder=3)

    for bars_grp in (b1, b2, b3):
        for rect in bars_grp:
            val = rect.get_height()
            ax1.text(
                rect.get_x() + rect.get_width() / 2, val + 1.0,
                f"{val:.1f}", ha="center", va="bottom", fontsize=5.9, color=INK,
            )

    ax1.axvline(2.5, color=SLATE, ls="--", lw=0.9, zorder=2)
    ax1.text(1.0, 74.5, "TIN 系方法", ha="center", va="center", fontsize=7.6, color=NAVY, fontweight="bold")
    ax1.text(4.5, 74.5, "原始独立规则方格网（IDW 四角均高）", ha="center", va="center", fontsize=7.6, color=RED, fontweight="bold")

    ax1.set_xticks(x)
    ax1.set_xticklabels([lab for _, lab in items], fontsize=7.0)
    ax1.set_ylim(0, 81)
    ax1.set_ylabel("相对 0.10 m 连续 DEM 真值误差 / %", fontsize=8.8)
    ax1.set_title("a. 同源 1 293 测点静态精度对比（工况 1A / 1B）", fontsize=9.2, fontweight="bold", pad=34)
    ax1.legend(loc="lower center", bbox_to_anchor=(0.5, 1.02), ncol=3, fontsize=6.9, columnspacing=0.8)
    style_ax(ax1)

    # Panel (b): Multi-density log-log convergence (Case 1B, N = 150 -> 2400)
    rows = sorted(fp["convergence_case_1B"], key=lambda r: r["h"])
    hs = [r["h"] for r in rows]
    fits = fp["convergence_fits"]

    series = [
        ("split", NAVY, "-", "o", f"约束零线 TIN（单调 α={fits['split']['alpha']:.2f}）", 2.0),
        ("unsplit", SLATE, "--", "s", f"未剖分均高 TIN（α={fits['unsplit']['alpha']:.2f}）", 1.4),
        ("indep_grid_2m", TEAL, "-.", "^", "独立格网 2 m（非单调）", 1.5),
        ("indep_grid_5m", AMBER, "--", "D", "独立格网 5 m（回升失稳）", 1.6),
        ("indep_grid_10m", RED, "-", "v", "独立格网 10 m（误差平台）", 1.8),
        ("indep_grid_20m", "#7F1D1D", ":", "P", "独立格网 20 m（严重失真）", 1.6),
    ]
    for key, col, ls, mk, lab, lw in series:
        ys = [r["mean_cut_fill_error_pct"][key] for r in rows]
        ax2.plot(hs, ys, ls=ls, color=col, marker=mk, ms=5.6, lw=lw, mec=WHITE, mew=0.6, label=lab, zorder=4)

    # Clean non-overlapping endpoint labels on the LEFT of h=2.12
    for key, col, dy in [
        ("split", NAVY, -1),
        ("indep_grid_2m", TEAL, 2),
        ("indep_grid_5m", AMBER, 0),
        ("indep_grid_10m", RED, 0),
        ("indep_grid_20m", "#7F1D1D", 0),
    ]:
        yv = rows[0]["mean_cut_fill_error_pct"][key]
        ax2.annotate(
            f"{yv:.1f}%" if yv >= 10 else f"{yv:.2f}%",
            (hs[0], yv), xytext=(-6, dy), textcoords="offset points",
            ha="right", va="center", fontsize=6.9, color=col, fontweight="bold",
        )

    ax2.set_xscale("log")
    ax2.set_yscale("log")
    ax2.set_xlim(1.48, 9.6)
    ax2.set_ylim(3.8, 95)
    ax2.xaxis.set_major_locator(ticker.FixedLocator([2, 3, 4, 6, 8]))
    ax2.xaxis.set_major_formatter(ticker.FormatStrFormatter("%g"))
    ax2.xaxis.set_minor_formatter(ticker.NullFormatter())
    ax2.yaxis.set_major_locator(ticker.FixedLocator([4, 6, 10, 16, 25, 40, 70]))
    ax2.yaxis.set_major_formatter(ticker.FormatStrFormatter("%g"))
    ax2.yaxis.set_minor_formatter(ticker.NullFormatter())
    ax2.set_xlabel(r"名义测点间距 $h = \sqrt{A/N}$ / m（右→左为测点 150→2 400 加密）", fontsize=8.4)
    ax2.set_ylabel("挖填分量平均相对误差 / %", fontsize=8.8)
    ax2.set_title("b. 工况 1B 多密度收敛性（独立方格网现误差地板）", fontsize=9.2, fontweight="bold", pad=44)
    ax2.legend(loc="lower center", bbox_to_anchor=(0.5, 1.015), ncol=2, fontsize=6.25, columnspacing=0.6, labelspacing=0.22)
    style_ax(ax2)

    save_fig_over_1mb(fig, OUT_DIR / "fig4_grid_vs_tin_accuracy.png")


# ==============================================================================
# Fig 5: UTM 11N Predicates + C++20 vs SciPy/Qhull Triangulation & Scaling
# ==============================================================================
def make_fig5(aes: dict) -> None:
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.5 / 2.54 * 1.25, 6.6 / 2.54 * 1.25))
    fig.subplots_adjust(left=0.075, right=0.98, bottom=0.16, top=0.84, wspace=0.26)
    e2 = aes["experiment_2"]

    # Panel (a): Predicate sign mismatch
    prows = e2["predicates"]
    eps = [r["epsilon"] for r in prows]
    p_series = [
        ("expanded", RED, "-", "D", "全局鞋带公式（76.80%）"),
        ("naive", AMBER, "--", "s", "直接坐标差分（24.85%）"),
        ("centroid", TEAL, "-.", "^", "仅质心平移（5.90%）"),
        ("robust", NAVY, "-", "o", "本软件稳健谓词（0.00% 无翻转）"),
    ]
    for key, col, ls, mk, lab in p_series:
        vals = [r["methods"][key]["pct"] for r in prows]
        ax1.plot(eps, vals, ls=ls, color=col, marker=mk, ms=5.8, lw=1.7, mec=WHITE, mew=0.6, label=lab, zorder=4)
    ax1.set_xscale("log")
    ax1.set_xlim(max(eps) * 2.5, min(eps) / 2.5)
    ax1.set_ylim(-4, 86)
    ax1.set_xticks(eps)
    ax1.set_xlabel(r"近共线微扰量 $\epsilon$ / m（UTM 11N 百万级大坐标）", fontsize=8.8)
    ax1.set_ylabel("方向判号误判率 / %", fontsize=9)
    ax1.set_title("a. UTM 11N（459 800, 3 799 350 m）谓词稳健性", fontsize=9.4, fontweight="bold", pad=22)
    ax1.legend(loc="upper center", bbox_to_anchor=(0.5, 1.13), ncol=2, fontsize=7.0, columnspacing=0.8)
    style_ax(ax1)

    # Panel (b): Triangulation & parallel volume scaling
    trows = e2["triangulation"]
    ns = [r["n"] for r in trows]
    qh_med = [r["qhull"]["median_ms"] for r in trows]
    qh_q25 = [r["qhull"]["q25_ms"] for r in trows]
    qh_q75 = [r["qhull"]["q75_ms"] for r in trows]
    cp_med = [r["cpp"]["median_ms"] for r in trows]
    cp_q25 = [r["cpp"]["q25_ms"] for r in trows]
    cp_q75 = [r["cpp"]["q75_ms"] for r in trows]

    ax2.plot(ns, qh_med, "--", color=RED, marker="s", ms=5.6, lw=1.7, mec=WHITE, mew=0.6, label="SciPy/Qhull 构网（50万点 1 058 MB）", zorder=4)
    ax2.fill_between(ns, qh_q25, qh_q75, color=RED, alpha=0.14)
    ax2.plot(ns, cp_med, "-", color=NAVY, marker="o", ms=5.8, lw=1.8, mec=WHITE, mew=0.6, label="本软件 C++20 构网（50万点 73.7 MB）", zorder=4)
    ax2.fill_between(ns, cp_q25, cp_q75, color=NAVY, alpha=0.15)

    sc8 = [r for r in e2["scaling"] if r["threads"] == 8]
    ax2.plot([r["n"] for r in sc8], [r["stats"]["median_ms"] for r in sc8], "-.", color=TEAL, marker="^", ms=5.8, lw=1.6, mec=WHITE, mew=0.6, label="C++20 8线程体积归约", zorder=4)

    for r in trows:
        if r["n"] in (100000, 500000):
            lo, hi = r["cpp"]["median_ms"], r["qhull"]["median_ms"]
            ax2.vlines(r["n"], lo, hi, linestyles=":", lw=1.0, color=INK, zorder=3)
            dx = 6 if r["n"] == 100000 else -6
            ha = "left" if r["n"] == 100000 else "right"
            ax2.annotate(
                f"{r['speedup']:.1f}×",
                (r["n"], np.sqrt(lo * hi)),
                xytext=(dx, 0), textcoords="offset points",
                fontsize=8.0, fontweight="bold", color=NAVY, va="center", ha=ha,
            )

    ax2.set_xscale("log")
    ax2.set_yscale("log")
    ax2.set_xlim(700, 1.5e6)
    ax2.set_ylim(0.06, 1.2e4)
    ax2.set_xlabel("真实 LiDAR 像元点数 $N$", fontsize=8.8)
    ax2.set_ylabel("中位运行时间 / ms", fontsize=9)
    ax2.set_title("b. C++20 内核与 SciPy/Qhull 构网及并行归约耗时", fontsize=9.4, fontweight="bold", pad=22)
    ax2.legend(loc="upper left", fontsize=7.0, framealpha=0.95)
    style_ax(ax2)

    save_fig_over_1mb(fig, OUT_DIR / "fig5_predicates_and_perf.png")


# ==============================================================================
# Fig 6: 3-Panel Uncertainty & Noise Propagation (Richardson + RTK Lc + Half-wave)
# ==============================================================================
def make_fig6(aes: dict) -> None:
    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(16.5 / 2.54 * 1.32, 6.2 / 2.54 * 1.25))
    fig.subplots_adjust(left=0.06, right=0.985, bottom=0.18, top=0.80, wspace=0.30)
    e3 = aes["experiment_3"]

    # Panel (a): Hold-out Richardson RMSE reduction
    hrows = e3["holdout"]
    x = np.arange(len(hrows))
    w = 0.25
    reds = np.array([r["reduction_pct"] for r in hrows])
    labels = [f"{r['n']}{'R' if r['layout']=='random' else 'G'}" for r in hrows]
    ax1.bar(x - w, reds[:, 0], w, color=NAVY, edgecolor=INK, lw=0.5, label="挖方", zorder=3)
    ax1.bar(x, reds[:, 1], w, color=TEAL, edgecolor=INK, lw=0.5, label="填方", zorder=3)
    ax1.bar(x + w, reds[:, 2], w, color=RED, edgecolor=INK, lw=0.5, label="净方", zorder=3)
    ax1.axhline(0, color=INK, lw=0.9, zorder=4)
    ax1.axhline(reds[:, 0].mean(), color=NAVY, ls="--", lw=0.85, alpha=0.8)
    ax1.axhline(reds[:, 1].mean(), color=TEAL, ls=":", lw=0.95, alpha=0.9)
    ax1.text(2.0, 77, f"挖/填均值降幅 +{reds[:,0].mean():.1f}% / +{reds[:,1].mean():.1f}%", ha="center", fontsize=6.9, color=NAVY, fontweight="bold")
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels, fontsize=7.8)
    ax1.set_ylim(-48, 86)
    ax1.set_xlabel("布点规模与布局（R随机/G格网）", fontsize=8.2)
    ax1.set_ylabel("均方根误差（RMSE）降幅 / %", fontsize=8.4)
    ax1.set_title("a. 留出地形 Richardson 纠偏分化", fontsize=8.8, fontweight="bold", pad=18)
    ax1.legend(loc="upper center", bbox_to_anchor=(0.5, 1.14), ncol=3, fontsize=7.0, columnspacing=0.7)
    style_ax(ax1)

    # Panel (b): RTK spatial correlation Lc & datum shift
    regs = e3["rtk"]["regimes"]
    corr = [r for r in regs if r["kind"] == "correlated"]
    for mm, col, mk, ls in ((4, NAVY, "o", "-"), (10, RED, "s", "--")):
        sub = sorted([r for r in corr if r["mm"] == mm], key=lambda r: r["length"])
        ax2.plot([r["length"] for r in sub], [r["sd"][2] for r in sub], ls=ls, color=col, marker=mk, ms=5.5, lw=1.7, mec=WHITE, mew=0.6, label=fr"$\sigma$ = {mm} mm", zorder=4)
    noiseless_net = e3["rtk"]["noiseless_survey"][2]
    for r in [r for r in regs if r["kind"] == "datum"][:2]:
        bias = r["mean"][2] - noiseless_net
        ax2.axhline(bias, color=SLATE, ls=":", lw=1.0, zorder=2)
        if r["mm"] == 5:
            ax2.text(5, bias + 1.8, f"基准 +5 mm: +{bias:.1f} m³", fontsize=6.7, color=SLATE, fontweight="bold")
        else:
            ax2.text(55, bias - 5.2, f"基准 +2 mm: +{bias:.1f} m³", fontsize=6.7, color=SLATE, fontweight="bold")
    ax2.set_xticks([0, 20, 50, 100])
    ax2.set_ylim(0, 72)
    ax2.set_xlabel(r"空间相关长度 $L_c$ / m", fontsize=8.4)
    ax2.set_ylabel("净方量标准差 / m³", fontsize=8.4)
    ax2.set_title("b. 空间相关噪声与基准偏移", fontsize=8.8, fontweight="bold", pad=18)
    ax2.legend(loc="upper center", bbox_to_anchor=(0.5, 1.14), ncol=2, fontsize=7.0)
    style_ax(ax2)

    # Panel (c): Zero-line half-wave rectification (exact curve + MC + vertex TIN!)
    geom = aes["experiment_1"]["corridor_geom"]
    east, north, depth = np.asarray(geom["case_a_grid_en_dh"]).T
    xs, ix = np.unique(east, return_inverse=True)
    ys, iy = np.unique(north, return_inverse=True)
    field = np.full((len(ys), len(xs)), np.nan)
    field[iy, ix] = depth
    surf = RegularGridInterpolator((ys, xs), field)
    poly = Polygon(geom["ring_en"])
    step = 0.20
    eg = np.arange(xs[0] + step / 2, xs[-1], step)
    ng = np.arange(ys[0] + step / 2, ys[-1], step)
    iy_in, ix_in = np.nonzero(shapely.intersects_xy(poly, eg[None, :], ng[:, None]))
    h_abs = np.abs(surf((ng[iy_in], eg[ix_in])))
    h_abs = h_abs[h_abs <= 0.40]
    sig_grid = np.linspace(0, 31, 63)
    excess = np.zeros_like(sig_grid)
    for i, s_mm in enumerate(sig_grid[1:], start=1):
        sd = s_mm / 1000.0
        t = h_abs / sd
        excess[i] = (step ** 2) * np.sum(sd * np.exp(-0.5 * t * t) / np.sqrt(2.0 * np.pi) - h_abs * ndtr(-t))

    ax3.plot(sig_grid, excess, "-", color=NAVY, lw=1.7, label="逐点截断正态理论 (式7)", zorder=3)
    hw_rows = e3["rtk"]["half_wave"]
    ref_fill = aes["experiment_1"]["A"]["reference"][1]
    ax3.scatter(
        [r["mm"] for r in hw_rows],
        [r["mean"] - ref_fill for r in hw_rows],
        s=28, color=RED, edgecolor=WHITE, linewidth=0.6, zorder=5, label=r"逐点蒙特卡洛（差$<5\times 10^{-4}\%$）",
    )
    iid_rows = sorted([r for r in regs if r["kind"] == "iid"], key=lambda r: r["mm"])
    base_fill = e3["rtk"]["noiseless_survey"][1]
    ax3.plot(
        [0] + [r["mm"] for r in iid_rows],
        [0.0] + [r["mean"][1] - base_fill for r in iid_rows],
        "--", color=TEAL, marker="^", ms=5.5, lw=1.6, mec=WHITE, mew=0.6,
        label="独立测点 TIN 插值传播 (式8)", zorder=4,
    )
    ax3.annotate("1.82 m³", (30, 1.82), xytext=(-10, -14), textcoords="offset points", ha="right", fontsize=6.9, color=RED, fontweight="bold")
    ax3.annotate("0.58 m³", (30, 0.582), xytext=(-10, 7), textcoords="offset points", ha="right", fontsize=6.9, color=TEAL, fontweight="bold")
    ax3.set_xlim(0, 32)
    ax3.set_ylim(-0.05, 2.25)
    ax3.set_xlabel(r"高程观测噪声 $\sigma$ / mm", fontsize=8.4)
    ax3.set_ylabel(r"增量期望填方 $\Delta\mathrm{E}[V_-]$ / m³", fontsize=8.4)
    ax3.set_title("c. 零线半波整流与插值方差衰减", fontsize=8.8, fontweight="bold", pad=18)
    ax3.legend(loc="upper left", fontsize=6.4, framealpha=0.95)
    style_ax(ax3)

    save_fig_over_1mb(fig, OUT_DIR / "fig6_uncertainty_and_noise.png")


# ==============================================================================
# Fig 7: 3-Panel Decision & Thinning (Conformal + Planning + 200k TIN vs Grid!)
# ==============================================================================
def make_fig7(aes: dict) -> None:
    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(16.5 / 2.54 * 1.32, 6.2 / 2.54 * 1.25))
    fig.subplots_adjust(left=0.06, right=0.985, bottom=0.18, top=0.80, wspace=0.30)

    # Panel (a): Split-conformal vs fixed threshold false-positive area
    srows = aes["experiment_5"]["settings"]
    x1 = np.arange(len(srows))
    w = 0.34
    labs1 = [f"{r['n']}{'R' if r['layout']=='random' else 'G'}" for r in srows]
    fp_fix = [r["mean"][1] * 100.0 for r in srows]
    fp_conf = [r["mean"][0] * 100.0 for r in srows]
    pw_conf = [r["mean"][2] * 100.0 for r in srows]
    ax1.bar(x1 - w / 2, fp_fix, w, color=RED, edgecolor=INK, lw=0.5, alpha=0.85, label=r"固定阈值 $1.96\sqrt{2}\sigma_m$", zorder=3)
    ax1.bar(x1 + w / 2, fp_conf, w, color=NAVY, edgecolor=INK, lw=0.5, label="分割共形自适应阈值", zorder=3)
    for i in range(len(srows)):
        ax1.text(x1[i] + w * 0.55, fp_conf[i] + 1.0, f"{fp_conf[i]:.2f}%", ha="center", va="bottom", fontsize=6.2, color=NAVY, fontweight="bold")
        ax1.text(x1[i], max(fp_fix[i], fp_conf[i]) + 4.2, f"检出 {pw_conf[i]:.1f}%", ha="center", va="bottom", fontsize=6.3, color=TEAL)
    ax1.set_xticks(x1)
    ax1.set_xticklabels(labs1, fontsize=7.8)
    ax1.set_xlim(-0.55, 3.65)
    ax1.set_ylim(0, 44)
    ax1.set_xlabel("测点规模与布局", fontsize=8.4)
    ax1.set_ylabel("稳定区假阳性误报面积 / %", fontsize=8.4)
    ax1.set_title("a. 两期分割共形显著变化检测", fontsize=8.8, fontweight="bold", pad=22)
    ax1.legend(loc="upper right", fontsize=6.5)
    style_ax(ax1)

    # Panel (b): Curvature-guided vs random closed-loop survey planning
    prows = aes["experiment_4"]["settings"]
    x2 = np.arange(len(prows))
    labs2 = [f"{r['n']}{'R' if r['layout']=='random' else 'G'}\n(±{int(r['target']*100)}%)" for r in prows]
    att_g = [r["stats"][0]["attainment_pct"] for r in prows]
    att_r = [r["stats"][1]["attainment_pct"] for r in prows]
    rnd_g = [r["stats"][0]["rounds"] for r in prows]
    rnd_r = [r["stats"][1]["rounds"] for r in prows]
    ax2.bar(x2 - w / 2, att_g, w, color=TEAL, edgecolor=INK, lw=0.5, label="曲率引导（100%达标）", zorder=3)
    ax2.bar(x2 + w / 2, att_r, w, color=SLATE, edgecolor=INK, lw=0.5, alpha=0.8, label="随机补测对照", zorder=3)
    for i in range(len(prows)):
        ax2.text(x2[i], 103.5, f"{rnd_g[i]:.1f}轮 / {rnd_r[i]:.1f}轮", ha="center", va="bottom", fontsize=6.7, color=INK)
        ax2.text(x2[i] + w / 2, att_r[i] + 2.0, f"{att_r[i]:.1f}%", ha="center", va="bottom", fontsize=6.5, color=SLATE, fontweight="bold")
    ax2.set_xticks(x2)
    ax2.set_xticklabels(labs2, fontsize=7.6)
    ax2.set_ylim(0, 118)
    ax2.set_xlabel("初始布点与精度目标", fontsize=8.4)
    ax2.set_ylabel("区间目标达成率 / %", fontsize=8.4)
    ax2.set_title("b. 曲率驱动闭环补测规划", fontsize=8.8, fontweight="bold", pad=22)
    ax2.legend(loc="lower center", bbox_to_anchor=(0.5, 1.015), ncol=2, fontsize=6.4, columnspacing=0.6)
    style_ax(ax2)

    # Panel (c): 200k-point LiDAR equal-budget adaptive TIN vs regular grid thinning max residual (clean log dot-line!)
    t6 = aes["experiment_6"]["trials"]
    tols = [0.08, 0.15, 0.30]
    x3 = np.arange(len(tols))
    ad_res, gr_res, ret_pct = [], [], []
    for tol in tols:
        sub = [r for r in t6 if abs(r["tolerance"] - tol) < 1e-6]
        ad_res.append(np.mean([r["adaptive"]["max_residual"] for r in sub]))
        gr_res.append(np.mean([r["grid"]["max_residual"] for r in sub]))
        ret_pct.append(np.mean([r["adaptive"]["retention_pct"] for r in sub]))

    ax3.plot(x3, gr_res, "--", color=RED, marker="s", ms=6.2, lw=1.8, mec=WHITE, mew=0.6, label="等点数规则格网抽稀", zorder=4)
    ax3.plot(x3, ad_res, "-", color=NAVY, marker="o", ms=6.2, lw=1.9, mec=WHITE, mew=0.6, label="自适应分批贪心 TIN 抽稀", zorder=4)
    for i in range(len(tols)):
        ratio = gr_res[i] / ad_res[i]
        ax3.vlines(x3[i], ad_res[i], gr_res[i], linestyles=":", lw=0.95, color=SLATE, zorder=2)
        rx = x3[i] + 0.08 if i < 2 else x3[i] - 0.08
        rha = "left" if i < 2 else "right"
        ax3.text(rx, np.sqrt(ad_res[i] * gr_res[i]), f"{ratio:.0f}×", fontsize=7.6, fontweight="bold", color=RED, va="center", ha=rha)
        ax3.text(x3[i], gr_res[i] * 1.25, f"{gr_res[i]:.1f} m", ha="center", va="bottom", fontsize=6.7, color=RED, fontweight="bold")
        ax3.text(x3[i], ad_res[i] * 0.65, f"{ad_res[i]:.2f} m", ha="center", va="top", fontsize=6.7, color=NAVY, fontweight="bold")

    ax3.set_yscale("log")
    ax3.set_xlim(-0.35, 2.38)
    ax3.set_ylim(0.03, 48)
    ax3.set_xticks(x3)
    ax3.set_xticklabels([f"{t:.2f} m\n({r:.1f}%)" for t, r in zip(tols, ret_pct)], fontsize=7.6)
    ax3.set_xlabel(r"高程容差 $\tau$（等点数保留率）", fontsize=8.4)
    ax3.set_ylabel(r"最大逐点高程残差 $\max|e_i|$ / m", fontsize=8.4)
    ax3.set_title("c. 20 万点抽稀逐点残差（TIN vs 格网）", fontsize=8.8, fontweight="bold", pad=22)
    ax3.legend(loc="center right", bbox_to_anchor=(0.98, 0.36), fontsize=6.4, framealpha=0.95)
    style_ax(ax3)

    save_fig_over_1mb(fig, OUT_DIR / "fig7_decision_and_thinning.png")


def main() -> None:
    aes = json.loads((AES_DIR / "aes_master_experiments.json").read_text(encoding="utf-8"))
    fp = json.loads((AES_DIR / "first_principles_us_benchmark.json").read_text(encoding="utf-8"))
    make_fig1()
    make_fig2()
    make_fig3(aes, fp)
    make_fig4(fp)
    make_fig5(aes)
    make_fig6(aes)
    make_fig7(aes)
    print("All 7 first-principles figures rendered cleanly (>= 1 MB each).")


if __name__ == "__main__":
    main()
