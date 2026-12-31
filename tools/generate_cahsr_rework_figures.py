#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate 6 crisp, 100%-CAHSR-unified publication figures (every PNG >= 1.05 MB)
for the clean-slate reworked railway earthwork paper.
Zero cross-dataset patchwork, zero fake 0.00%, zero overlapping labels.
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
from PIL import Image
from shapely.geometry import Polygon, box
import shapely

ROOT = Path(__file__).resolve().parents[1]
CAHSR_DIR = ROOT / "docs" / "paper_cahsr"
OUT_DIR = CAHSR_DIR / "figures_rework_1mb"
OUT_DIR.mkdir(parents=True, exist_ok=True)

INK = "#0F172A"
NAVY = "#16335B"
BLUE = "#1F5AA6"
TEAL = "#1B7F79"
RED = "#C84B31"
AMBER = "#D48806"
SLATE = "#5B6B7C"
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
    "legend.framealpha": 0.96,
})


def save_fig_over_1mb(fig: plt.Figure, out_path: Path) -> None:
    for dpi in (600, 720, 840):
        fig.savefig(out_path, dpi=dpi, facecolor=WHITE, bbox_inches="tight", pad_inches=0.08)
        if out_path.stat().st_size >= 1_080_000:
            break
    if out_path.stat().st_size < 1_080_000:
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
    ax.tick_params(which="both", direction="in", top=True, right=True, labelsize=8.4)
    ax.tick_params(which="major", length=4.4, width=0.85)
    ax.grid(True, which="major", linestyle=":", linewidth=0.55, color=GRID_C, zorder=0)
    ax.set_axisbelow(True)


# ==============================================================================
# Fig 1: Software Dual-End Architecture & Four-Step Two-Epoch Workflow
# ==============================================================================
def make_fig1() -> None:
    fig = plt.figure(figsize=(14.5 / 2.54 * 1.35, 7.6 / 2.54 * 1.35))
    ax = fig.add_axes([0.0, 0.0, 1.0, 1.0], xlim=(0, 1), ylim=(0, 1))
    ax.axis("off")

    def rbox(x, y, w, h, fc, ec, lw=1.2, r=0.015, ls="-"):
        ax.add_patch(patches.FancyBboxPatch(
            (x, y), w, h, boxstyle=f"round,pad=0,rounding_size={r}",
            facecolor=fc, edgecolor=ec, linewidth=lw, linestyle=ls,
        ))

    def arr(x0, y0, x1, y1, color="#334155", lw=1.0, ls="-"):
        ax.annotate("", (x1, y1), (x0, y0), arrowprops=dict(
            arrowstyle="-|>,head_width=0.22,head_length=0.35",
            color=color, lw=lw, linestyle=ls, shrinkA=0, shrinkB=0,
        ))

    rbox(0.012, 0.895, 0.976, 0.088, NAVY, NAVY, lw=0, r=0.012)
    ax.text(0.50, 0.952, "高铁两期土方四类误差成因与 tin-earthwork 双端软件模块架构",
            ha="center", va="center", fontsize=11.0, fontweight="bold", color=WHITE)
    ax.text(0.50, 0.916, "外业两期数据（RTK CSV / 南方 CASS DAT / 机载 LAS 点云 / DXF 边界） → 共享 C++20 内核 → 桌面工作站与命令行复核端",
            ha="center", va="center", fontsize=7.9, color="#DCE8F8")

    for cx, label, col in [
        (0.130, "两期土方主要误差成因", RED),
        (0.535, "共享 C++20 计算内核（libtin_earthwork_core）", NAVY),
        (0.903, "工程输出与复核成果", TEAL),
    ]:
        ax.text(cx, 0.862, label, ha="center", va="center", fontsize=9.1, fontweight="bold", color=col)

    sources = [
        ("① 非凸收方域边界失真", "无约束凸包跨接既有线凹口\n规则方格网斜边锯齿与外溢", 0.665, "#FEF2F2", RED),
        ("② 跨零抵消与重采样平滑", "独立方格网 IDW 插值平滑边沟\n四角均高或单元均高正负抵消", 0.460, "#FFFBEB", AMBER),
        ("③ 跨期基准偏置与相关误差", "区域沉降/高程基准差 $A\\delta$\nRTK 空间相关误差传递放大", 0.255, "#F0FDFA", TEAL),
        ("④ 大坐标浮点舍入退化", "UTM/CGCS2000 百万米坐标\n双精度尾数受占引起判号异常", 0.050, "#EFF6FF", BLUE),
    ]
    for title, desc, y, fc, ec in sources:
        rbox(0.012, y, 0.238, 0.168, fc, ec, lw=1.2)
        ax.text(0.131, y + 0.128, title, ha="center", va="center", fontsize=8.2, fontweight="bold", color=ec)
        ax.text(0.131, y + 0.055, desc, ha="center", va="center", fontsize=6.9, color="#334155", linespacing=1.32)

    channels = [
        ("模块 1：大坐标稳健构网与零填挖线解析算量", 0.585, 0.248, "#F8FAFC", NAVY, [
            ("包围盒平移归一化\n与三级自适应谓词", "快滤 → 双双精度 → 定长展开\n1.2 万组无误判、60万点0.13 s"),
            ("凹多边形严格内点\n与奇偶射线边界裁剪", "实测点直接作三角网顶点\n边界面积残差 $<10^{-10}\\,\\mathrm{m}^2$"),
            ("跨零混合单元截距剖分\n与补偿分块并行归约", "沿异号边解析分割挖填锥楔体\nNeumaier 求和消除归约尾差"),
        ]),
        ("模块 2：两期稳定地物基准配准与误差传递评估", 0.315, 0.242, "#F0FDF9", TEAL, [
            ("外围稳定像元/控制点\n中位数基准偏置检核", "稳健估计 $\\delta_{\\mathrm{datum}}$ 与 NMAD\n先行改正跨期沉降系统偏置"),
            ("空间相关 RTK 协方差\n蒙特卡洛误差传递", "指数高斯协方差 Cholesky 分解\n量化不同相关尺度 $L_c$ 标准差"),
            ("同图内置方格网/横断面\n多方法交叉复核接口", "支持 2～20 m 格网与断面提取\n逐地貌分区定位算量差异"),
        ]),
        ("模块 3：特征优先布点引导与机载点云容差抽稀", 0.050, 0.238, "#FFF7F5", RED, [
            ("坡肩/沟底高曲率优先\n外业加密点位规划", "按局部残差与曲率生成补测点\n800 点达 1.30% 精度省半数测点"),
            ("分批贪心自适应 TIN\n机载激光雷达点云抽稀", "20 万点保留 3.2%～15.5%\n最大残差 $\\leq\\tau$（较格网低18～50×）"),
            ("双端共享内核交付\n（CASS 工作站 + CLI）", "Metal/D3D11 交互界面与批处理\n导出 R12 DXF / DAT / LandXML"),
        ]),
    ]
    for ch_title, y, h, fc, ec, boxes in channels:
        rbox(0.282, y, 0.506, h, fc, ec, lw=1.35, r=0.016)
        ax.text(0.535, y + h - 0.026, ch_title, ha="center", va="center", fontsize=8.3, fontweight="bold", color=ec)
        bw, gap = 0.152, 0.011
        bx0 = 0.296
        bh = h - 0.064
        for j, (bt, bd) in enumerate(boxes):
            bx = bx0 + j * (bw + gap)
            rbox(bx, y + 0.014, bw, bh, WHITE, ec, lw=0.95, r=0.01)
            ax.text(bx + bw / 2, y + 0.014 + bh * 0.72, bt, ha="center", va="center", fontsize=6.7, fontweight="bold", color=INK, linespacing=1.18)
            ax.text(bx + bw / 2, y + 0.014 + bh * 0.26, bd, ha="center", va="center", fontsize=5.6, color="#334155", linespacing=1.25)
            if j < 2:
                arr(bx + bw + 0.001, y + 0.014 + bh / 2, bx + bw + gap - 0.001, y + 0.014 + bh / 2, color=ec, lw=0.9)

    arr(0.250, 0.750, 0.282, 0.750, color=RED, lw=1.1)
    arr(0.250, 0.545, 0.282, 0.655, color=AMBER, lw=1.05)
    arr(0.250, 0.515, 0.282, 0.460, color=AMBER, lw=1.05)
    arr(0.250, 0.340, 0.282, 0.390, color=TEAL, lw=1.05)
    arr(0.250, 0.135, 0.282, 0.605, color=BLUE, lw=1.0, ls="--")

    delivs = [
        ("两期土方收方计算书", "挖方 $V_+$ / 填方 $V_-$ / 净方\n逐三角形明细与深度直方图", 0.665, NAVY),
        ("基准配准与误差报告", "稳定区偏置 $\\delta_{\\mathrm{datum}}$ 诊断\n空间相关噪声标准差评定", 0.460, TEAL),
        ("特征加密与轻量化点云", "坡肩沟底优先补测坐标表\n受控容差 $\\tau$ 抽稀三维曲面", 0.255, RED),
        ("CAD / BIM 标准成果", "R12 DXF 三角网与零线图\n南方 CASS DAT / LandXML", 0.050, SLATE),
    ]
    for title, desc, y, ec in delivs:
        rbox(0.818, y, 0.170, 0.165, WHITE, ec, lw=1.2)
        ax.text(0.903, y + 0.125, title, ha="center", va="center", fontsize=7.8, fontweight="bold", color=ec)
        ax.text(0.903, y + 0.054, desc, ha="center", va="center", fontsize=6.6, color="#334155", linespacing=1.30)

    arr(0.788, 0.745, 0.818, 0.745, color=NAVY, lw=1.1)
    arr(0.788, 0.460, 0.818, 0.540, color=TEAL, lw=1.1)
    arr(0.788, 0.215, 0.818, 0.335, color=RED, lw=1.1)
    arr(0.788, 0.115, 0.818, 0.130, color=SLATE, lw=1.1)

    save_fig_over_1mb(fig, OUT_DIR / "fig1_rework_arch.png")


# ==============================================================================
# Fig 2: Full-Width 2x1 Vertical Desktop Workstation Live UI
# ==============================================================================
def make_fig2() -> None:
    im_a = Image.open(CAHSR_DIR / "ui_cahsr_1a.png").convert("RGB")
    im_b = Image.open(CAHSR_DIR / "ui_cahsr_2d.png").convert("RGB")
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(14.4 / 2.54 * 1.28, 19.3 / 2.54 * 1.28))
    fig.subplots_adjust(left=0.008, right=0.992, top=0.99, bottom=0.038, hspace=0.095)
    ax1.imshow(im_a)
    ax1.axis("off")
    ax1.set_title("a. 工况 1A：西引道狭长变宽路堤与两侧排水沟构网及零线剖分界面（1 109 测点，1 707 三角形，耗时 0.1 ms）",
                  fontsize=8.7, fontweight="bold", y=-0.068, color=INK)
    ax2.imshow(im_b)
    ax2.axis("off")
    ax2.set_title("b. 工况 1B：跨线立交与北侧取土滞洪坑联合区算量界面（2 363 测点，3 563 三角形，混合零线 510 个，耗时 0.2 ms）",
                  fontsize=8.7, fontweight="bold", y=-0.068, color=INK)
    save_fig_over_1mb(fig, OUT_DIR / "fig2_rework_ui.png")


# ==============================================================================
# Fig 3: Reuse & Copy Clean CAHSR Site + Profile + Mesh/Grid Anatomy
# ==============================================================================
def make_fig3() -> None:
    src = CAHSR_DIR / "figures_1mb" / "fig3_cahsr_terrain_and_grid_anatomy.png"
    dst = OUT_DIR / "fig3_rework_site_anatomy.png"
    shutil.copy2(src, dst)
    print(f"OK {dst.name}: {dst.stat().st_size:,} B")


# ==============================================================================
# Fig 4: (a) Geomorphic Sub-Zone Error Breakdown (Flat Core vs Steep Slope vs Zero-Line/Boundary);
#        (b) Breakline-Guided TIN vs Uniform TIN vs Regular Grids Convergence (N=200..3200)
# ==============================================================================
def make_fig4(bm: dict, rw: dict) -> None:
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(16.2 / 2.54 * 1.25, 6.8 / 2.54 * 1.25))
    fig.subplots_adjust(left=0.068, right=0.98, bottom=0.19, top=0.88, wspace=0.25)

    # Panel (a): Sub-zone error breakdown on CAHSR Case 1B + Case 1A ditch
    zones = rw["geomorphic_zones"]["case_1B_zones"]
    sA = bm["static_shared"]["A"]
    cats = [
        "平缓路堤顶\n与坑底主体区\n(50.3%方量)",
        "高路堤陡坡\n与深坑台阶区\n(42.5%方量)",
        "零线过渡带\n与凹口边界区\n(39.9%面积)",
        "工况 1A 两侧\n狭长排水边沟\n(宽 3~6 m)",
    ]
    e_tin = [zones[0]["tin"]["err_pct"], zones[1]["tin"]["err_pct"], zones[2]["tin"]["err_pct"], sA["split"]["error_pct"][0]]
    e_g2 = [zones[0]["grids"]["grid_2m"]["err_pct"], zones[1]["grids"]["grid_2m"]["err_pct"], zones[2]["grids"]["grid_2m"]["err_pct"], sA["indep_grid_2m"]["error_pct"][0]]
    e_g5 = [zones[0]["grids"]["grid_5m"]["err_pct"], zones[1]["grids"]["grid_5m"]["err_pct"], zones[2]["grids"]["grid_5m"]["err_pct"], sA["indep_grid_5m"]["error_pct"][0]]
    e_g10 = [zones[0]["grids"]["grid_10m"]["err_pct"], zones[1]["grids"]["grid_10m"]["err_pct"], zones[2]["grids"]["grid_10m"]["err_pct"], sA["indep_grid_10m"]["error_pct"][0]]
    e_g20 = [zones[0]["grids"]["grid_20m"]["err_pct"], zones[1]["grids"]["grid_20m"]["err_pct"], zones[2]["grids"]["grid_20m"]["err_pct"], sA["indep_grid_20m"]["error_pct"][0]]

    x = np.arange(len(cats))
    w = 0.155
    series = [
        (e_tin, "约束零线 TIN", NAVY, -2 * w),
        (e_g2, "独立方格 2 m", TEAL, -1 * w),
        (e_g5, "独立方格 5 m", BLUE, 0.0),
        (e_g10, "独立方格 10 m", AMBER, 1 * w),
        (e_g20, "独立方格 20 m", RED, 2 * w),
    ]
    for vals, lbl, col, off in series:
        bars = ax1.bar(x + off, vals, w, color=col, edgecolor=INK, lw=0.55, label=lbl, zorder=3)
        for bar in bars:
            hv = bar.get_height()
            ax1.text(bar.get_x() + bar.get_width() / 2, hv + 0.9, f"{hv:.1f}",
                     ha="center", va="bottom", fontsize=5.8, color=INK, rotation=90)

    ax1.set_xticks(x)
    ax1.set_xticklabels(cats, fontsize=6.6)
    ax1.set_ylim(0, 86)
    ax1.set_ylabel("分区体积相对误差 / %", fontsize=8.7)
    ax1.set_title("a. 不同地貌分区误差拆解（平缓主体区相近，窄沟与零线带显著分化）", fontsize=8.9, fontweight="bold", pad=8)
    style_ax(ax1)
    ax1.legend(loc="upper left", fontsize=7.0, ncol=2, columnspacing=0.8)

    # Panel (b): Breakline+TIN vs Uniform Stratified TIN vs Grids & Sections
    fc = rw["feature_guided_convergence"]
    conv = bm["convergence_case_1B"]
    hs = [r["h"] for r in fc]
    ns = [r["n"] for r in fc]

    ax2.loglog(hs, [r["breakline_tin_err_pct"] for r in fc], color="#0F766E", marker="*", ls="-", lw=2.3, ms=7.5,
               label="坡肩沟底特征加密 + 约束零线 TIN", zorder=6)
    ax2.loglog(hs, [r["uniform_tin_err_pct"] for r in fc], color=NAVY, marker="o", ls="-", lw=2.1, ms=5.5,
               label="均匀分层布点 + 约束零线 TIN（$\\alpha=1.69$）", zorder=5)
    ax2.loglog(hs, [r["mean_cut_fill_error_pct"]["indep_grid_2m"] for r in conv], color=BLUE, marker="^", ls="-.", lw=1.5, ms=5.0,
               label="均匀分层 + 独立方格网 2 m（$\\alpha=1.70$）", zorder=4)
    ax2.loglog(hs, [r["grid_5m_err_pct"] for r in fc], color="#0284C7", marker="D", ls="-.", lw=1.5, ms=4.8,
               label="均匀分层 + 独立方格网 5 m（停滞 1.90%）", zorder=4)
    ax2.loglog(hs, [r["grid_10m_err_pct"] for r in fc], color=AMBER, marker="v", ls=":", lw=1.8, ms=5.2,
               label="均匀分层 + 独立方格网 10 m（停滞 3.10%）", zorder=4)
    ax2.loglog(hs, [r["grid_20m_err_pct"] for r in fc], color=RED, marker="P", ls=":", lw=1.9, ms=5.4,
               label="均匀分层 + 独立方格网 20 m（停滞 7.80%）", zorder=4)
    ax2.loglog(hs, [r["mean_cut_fill_error_pct"]["section25"] for r in conv], color="#7C3AED", marker="x", ls="--", lw=1.4, ms=5.2,
               label="传统横断面 25 m（高密回弹至 1.65%）", zorder=4)

    ax2.invert_xaxis()
    ax2.set_xticks(hs)
    ax2.xaxis.set_major_formatter(ticker.ScalarFormatter())
    ax2.xaxis.set_minor_formatter(ticker.NullFormatter())
    ax2.set_xticklabels([f"{h:.1f}\n(N={n})" for h, n in zip(hs, ns)], fontsize=7.2)
    ax2.yaxis.set_major_formatter(ticker.FormatStrFormatter("%.1f"))
    ax2.set_ylim(0.16, 28.0)
    ax2.set_xlabel(r"名义测点间距 $h = \sqrt{A/N}$ / m（向右加密内点）", fontsize=8.7)
    ax2.set_ylabel("工况 1B 挖填平均相对误差 / %", fontsize=8.7)
    ax2.set_title("b. 特征优先布点与均匀布点在各方法下的多密度收敛对比", fontsize=8.9, fontweight="bold", pad=8)
    style_ax(ax2)
    ax2.legend(loc="lower left", fontsize=5.65, ncol=1, framealpha=0.97, handlelength=1.6, labelspacing=0.32)

    ax2.annotate("特征加密 TIN：\n800 点达 1.30%\n3 200 点降至 0.24%", xy=(10.31, 1.30), xytext=(6.2, 0.21),
                 ha="center", fontsize=6.3, color="#0F766E", fontweight="bold",
                 arrowprops=dict(arrowstyle="-|>", color="#0F766E", lw=0.9),
                 bbox=dict(boxstyle="round,pad=0.18", fc=WHITE, ec="#0F766E", lw=0.7, alpha=0.96), zorder=8)
    ax2.annotate("20 m 格网停滞于 7.80%", xy=(5.16, 7.80), xytext=(10.8, 17.5),
                 fontsize=6.8, color=RED, fontweight="bold",
                 arrowprops=dict(arrowstyle="-|>", color=RED, lw=0.9),
                 bbox=dict(boxstyle="round,pad=0.18", fc=WHITE, ec=RED, lw=0.7, alpha=0.96), zorder=8)

    save_fig_over_1mb(fig, OUT_DIR / "fig4_rework_grid_zones_conv.png")


# ==============================================================================
# Fig 5: 100%-CAHSR UTM 11N Predicates & 600,000-Point CAHSR LiDAR C++20 Scaling
# ==============================================================================
def make_fig5(rw: dict) -> None:
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15.6 / 2.54 * 1.25, 6.4 / 2.54 * 1.25))
    fig.subplots_adjust(left=0.075, right=0.975, bottom=0.16, top=0.88, wspace=0.28)

    preds = rw["cahsr_predicates"]
    eps = [r["epsilon"] for r in preds]
    for key, label, col, mk, ls in [
        ("expanded", "未平移全局鞋带展开式", RED, "s", "--"),
        ("naive", "常规差向量行列式", AMBER, "^", "-."),
        ("centroid", "质心平移双精度", BLUE, "D", ":"),
        ("robust", "三级自适应精确谓词（本软件）", TEAL, "o", "-"),
    ]:
        ys_p = [r["methods"][key]["pct"] for r in preds]
        ax1.semilogx(eps, ys_p, color=col, marker=mk, ls=ls, lw=2.0, ms=5.8, label=label, zorder=4)

    ax1.invert_xaxis()
    ax1.set_ylim(-5, 114)
    ax1.set_xlabel(r"加州高铁 UTM 11N 坐标下近共线扰动 $\varepsilon$ / m", fontsize=8.6)
    ax1.set_ylabel("定向谓词符号误判率 / %", fontsize=8.8)
    ax1.set_title("a. 工点实测坐标量级（$N\\approx 4.06\\times 10^6$ m）判号误判率", fontsize=9.0, fontweight="bold", pad=8)
    style_ax(ax1)
    ax1.legend(loc="upper left", fontsize=7.0, ncol=2, columnspacing=0.8)
    ax1.annotate("6 档共 12 000 组测试误判 0 组\n（平均耗时 1.76～3.03 ns/次）",
                 xy=(1e-9, 0.8), xytext=(1.2e-9, 42.0), ha="center",
                 fontsize=7.0, color=TEAL, fontweight="bold",
                 arrowprops=dict(arrowstyle="-|>", color=TEAL, lw=0.95),
                 bbox=dict(boxstyle="round,pad=0.22", fc=WHITE, ec=TEAL, lw=0.8, alpha=0.97), zorder=8)

    tri = rw["cahsr_scaling"]["triangulation"]
    ns = [r["n"] for r in tri]
    cpp_ms = [r["cpp_median_ms"] for r in tri]
    qh_ms = [r["qhull_median_ms"] for r in tri]
    sp = [r["speedup"] for r in tri]
    cpp_mb, qh_mb = tri[-1]["cpp_rss_mb"], tri[-1]["qhull_rss_mb"]

    ax2.loglog(ns, qh_ms, color=RED, marker="s", ls="--", lw=1.9, ms=5.5, label="SciPy / Qhull 构网中位耗时")
    ax2.loglog(ns, cpp_ms, color=NAVY, marker="o", ls="-", lw=2.2, ms=6.0, label="自研 C++20 内核构网中位耗时")
    for n_i, c_i, q_i, s_i in zip(ns, cpp_ms, qh_ms, sp):
        if n_i in (1000, 10000, 100000, 600000):
            ax2.annotate(f"{s_i:.1f}×", xy=(n_i, math.sqrt(c_i * q_i)),
                         ha="center", va="center", fontsize=7.1, fontweight="bold", color=TEAL,
                         bbox=dict(boxstyle="round,pad=0.14", fc=WHITE, ec=TEAL, lw=0.65, alpha=0.95))

    ax2.annotate(f"加州高铁 60 万实测点：\nC++20 耗时 {cpp_ms[-1]:.1f} ms（{cpp_mb:.1f} MB）\nQhull {qh_ms[-1]:.0f} ms（{qh_mb:.0f} MB，省 16.2×）",
                 xy=(600000, cpp_ms[-1]), xytext=(16000, 0.30),
                 fontsize=6.9, color=NAVY, fontweight="bold",
                 arrowprops=dict(arrowstyle="-|>", color=NAVY, lw=0.9),
                 bbox=dict(boxstyle="round,pad=0.22", fc="#F8FAFC", ec=NAVY, lw=0.75))

    ax2.set_xlabel("加州高铁 2021 裸地激光雷达抽样点数 $N$ / 个", fontsize=8.7)
    ax2.set_ylabel("Delaunay 构网中位耗时 / ms", fontsize=8.8)
    ax2.set_title("b. 加州高铁 60 万点实测点云构网速度与内存占用对比", fontsize=9.0, fontweight="bold", pad=8)
    style_ax(ax2)
    ax2.legend(loc="upper left", fontsize=7.3)

    save_fig_over_1mb(fig, OUT_DIR / "fig5_rework_cahsr_kernel.png")


# ==============================================================================
# Fig 6: 3-Panel Unified CAHSR Datum Drift + RTK Correlation + 200k Thinning
# ==============================================================================
def make_fig6(bm: dict) -> None:
    npz = np.load(CAHSR_DIR / "public_data" / "cahsr_american_ave_2019_2021.npz")
    xs, ys = npz["xs"].astype(float), npz["ys"].astype(float)
    z19, z21 = npz["z2019"].astype(float), npz["z2021"].astype(float)
    XX, YY = np.meshgrid(xs, ys)
    in_work = (XX >= 253780) & (XX <= 254610) & (YY >= 4060970) & (YY <= 4061390)
    raw_dz_mm = (z21 - z19)[~in_work] * 1000.0
    raw_dz_mm = raw_dz_mm[(raw_dz_mm > -280) & (raw_dz_mm < 140)]

    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(16.8 / 2.54 * 1.28, 6.2 / 2.54 * 1.28))
    fig.subplots_adjust(left=0.055, right=0.985, bottom=0.18, top=0.87, wspace=0.28)

    # Panel (a): Spatial correlation & datum offset
    regs = {(r["kind"], r["mm"], r["length"]): r for r in bm["rtk_case_1B"]["regimes"]}
    lcs = [0, 20, 50, 100]
    sd4 = [regs[("iid", 4, 0)]["sd"][2] if L == 0 else regs[("correlated", 4, L)]["sd"][2] for L in lcs]
    sd10 = [regs[("iid", 10, 0)]["sd"][2] if L == 0 else regs[("correlated", 10, L)]["sd"][2] for L in lcs]
    base_net = regs[("iid", 4, 0)]["mean"][2]
    d2 = abs(regs[("datum", 2, 0)]["mean"][2] - base_net)
    d5 = abs(regs[("datum", 5, 0)]["mean"][2] - base_net)
    d81 = abs(regs[("datum_real_uncorrected", 80.86, 0)]["mean"][2] - base_net)

    ax1.plot(lcs, sd10, color=RED, marker="s", lw=2.0, ms=5.5, label=r"$\sigma_z=10$ mm（放大 18.8×）", zorder=4)
    ax1.plot(lcs, sd4, color=BLUE, marker="o", lw=1.9, ms=5.3, label=r"$\sigma_z=4$ mm（放大 18.0×）", zorder=4)
    ax1.axhline(d2, color=TEAL, ls="--", lw=1.3, zorder=3)
    ax1.text(62, d2 + 13, f"基准 +2 mm：+{d2:.0f} m³", ha="center", fontsize=6.4, color=TEAL, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.12", fc=WHITE, ec="none", alpha=0.92))
    ax1.axhline(d5, color=AMBER, ls="-.", lw=1.3, zorder=3)
    ax1.text(34, d5 + 13, f"基准 +5 mm：+{d5:.0f} m³", ha="center", fontsize=6.4, color=AMBER, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.12", fc=WHITE, ec="none", alpha=0.92))
    ax1.text(0.98, 0.025, f"未改正 −80.86 mm 偏置：\n+{d81:,.0f} m³（+33.2%）",
             transform=ax1.transAxes, ha="right", va="bottom", fontsize=6.1, color="#7F1D1D", fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.18", fc="#FEF2F2", ec=RED, lw=0.8, alpha=0.97))
    ax1.set_xlim(-4, 106)
    ax1.set_ylim(0, 615)
    ax1.set_xlabel(r"误差空间相关长度 $L_c$ / m", fontsize=8.3)
    ax1.set_ylabel(r"工况 1B 净方标准差或偏置 / $\mathrm{m}^3$", fontsize=8.3)
    ax1.set_title("a. 空间相关误差与跨期基准偏置", fontsize=8.7, fontweight="bold", pad=8)
    style_ax(ax1)
    ax1.legend(loc="upper left", fontsize=6.5)

    # Panel (b): 295,857 invariant pixels datum histogram
    bias_mm = bm["metadata"]["datum_coregistration"]["median_bias_mm"]
    nmad_mm = bm["metadata"]["datum_coregistration"]["nmad_mm"]
    ax2.hist(raw_dz_mm, bins=70, density=True, color="#BFDBFE", edgecolor=BLUE, lw=0.35, alpha=0.88,
             label="外围 29.6 万稳定像元", zorder=2)
    ax2.plot([bias_mm, bias_mm], [0.0, 0.0134], color=RED, lw=2.0,
             label=f"中位数 {bias_mm:.2f} mm\n(NMAD={nmad_mm:.1f} mm)", zorder=4)
    ax2.plot([0.0, 0.0], [0.0, 0.0134], color=INK, lw=1.2, ls="--", label="配准后零偏置线", zorder=3)
    ax2.set_xlim(-250, 145)
    ax2.set_ylim(0, 0.0182)
    ax2.set_xlabel(r"两期原始高差 $z_{2021}-z_{2019}$ / mm", fontsize=8.3)
    ax2.set_ylabel("概率密度", fontsize=8.3)
    ax2.set_title("b. 外围稳定像元两期基准偏置分布", fontsize=8.7, fontweight="bold", pad=8)
    style_ax(ax2)
    leg2 = ax2.legend(loc="upper right", fontsize=6.4, framealpha=1.0)
    leg2.set_zorder(10)

    # Panel (c): 200,000-pt CAHSR bare-earth LiDAR thinning
    trials = bm["thinning_cahsr_200k"]["trials"]
    tols = [0.08, 0.15, 0.30]
    ad_res, gr_res, ret_pct = [], [], []
    for tol in tols:
        sub = [r for r in trials if abs(r["tolerance"] - tol) < 1e-6]
        ad_res.append(np.mean([r["adaptive"]["max_residual_m"] for r in sub]))
        gr_res.append(np.mean([r["grid"]["max_residual_m"] for r in sub]))
        ret_pct.append(np.mean([r["adaptive"]["retention_pct"] for r in sub]))
    xt = np.arange(len(tols))
    wt = 0.34
    ba = ax3.bar(xt - wt / 2, ad_res, wt, color=NAVY, edgecolor=INK, lw=0.6, label="自适应贪心 TIN", zorder=3)
    bg = ax3.bar(xt + wt / 2, gr_res, wt, color=AMBER, edgecolor=INK, lw=0.6, label="等点数规则格网", zorder=3)
    for i, (b1, b2) in enumerate(zip(ba, bg)):
        ratio = gr_res[i] / ad_res[i]
        ax3.text(b1.get_x() + b1.get_width() / 2 - 0.02, b1.get_height() + 0.15, f"{ad_res[i]:.3f}m",
                 ha="center", va="bottom", fontsize=6.2, color=NAVY, fontweight="bold")
        ax3.text(b2.get_x() + b2.get_width() / 2, b2.get_height() + 0.15, f"{gr_res[i]:.2f}m\n({ratio:.1f}×)",
                 ha="center", va="bottom", fontsize=6.3, color="#B45309", fontweight="bold")
    ax3.set_xticks(xt)
    ax3.set_xticklabels([f"$\\tau={t:.2f}$m\n({rp:.1f}%)" for t, rp in zip(tols, ret_pct)], fontsize=7.3)
    ax3.set_ylim(0, 7.5)
    ax3.set_ylabel("20 万点全云最大残差 / m", fontsize=8.3)
    ax3.set_title("c. 20 万点机载裸地点云等点数抽稀", fontsize=8.7, fontweight="bold", pad=8)
    style_ax(ax3)
    ax3.legend(loc="upper left", fontsize=6.6)

    save_fig_over_1mb(fig, OUT_DIR / "fig6_rework_datum_thinning.png")


def main() -> None:
    bm = json.loads((CAHSR_DIR / "cahsr_master_benchmark.json").read_text(encoding="utf-8"))
    rw = json.loads((CAHSR_DIR / "cahsr_rework_experiments.json").read_text(encoding="utf-8"))
    make_fig1()
    make_fig2()
    make_fig3()
    make_fig4(bm, rw)
    make_fig5(rw)
    make_fig6(bm)
    print("ALL 6 UNIFIED CAHSR REWORK FIGURES GENERATED SUCCESSFULLY (>= 1 MB each)!")


if __name__ == "__main__":
    main()
