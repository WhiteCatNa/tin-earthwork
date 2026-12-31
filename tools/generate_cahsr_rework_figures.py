#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成论文 6 幅插图（每幅 PNG ≥ 1 MB，按版心 14.6 cm 实际尺寸出图，最小字号 6.5 pt）。

配色规则：约束 TIN 一律青色；方格网按格距由浅到深用灰阶；线型区分布点方式；
挖方红、填方蓝只用于地形和网格图。
依赖 prepare_cahsr_dataset.py 生成的 npz 与 cpp/tools/ui_snapshot.cpp 输出的界面截图。
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import shapely
from matplotlib import patches, ticker
from matplotlib.collections import LineCollection, PolyCollection
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm
from PIL import Image
from shapely.geometry import Polygon, box

ROOT = Path(__file__).resolve().parents[1]
CAHSR = ROOT / "docs" / "paper_cahsr"
OUT_DIR = CAHSR / "figures_rework_1mb"
OUT_DIR.mkdir(parents=True, exist_ok=True)

INK, MUTED, GRID_C = "#17262A", "#5C6B70", "#E3E8EA"
TIN, ORANGE = "#00897B", "#D9730D"
CUT, FILL = "#C8553D", "#2F6FA3"
GRID_RAMP = {"2m": "#C9D1D4", "5m": "#9AA7AC", "10m": "#66757B", "20m": "#36454B"}
CM = 1 / 2.54
WIDTH = 14.6 * CM

plt.rcParams.update({
    "font.family": ["Noto Sans CJK SC", "PingFang SC", "Microsoft YaHei", "WenQuanYi Zen Hei"],
    "axes.unicode_minus": False, "mathtext.fontset": "stix", "font.size": 7.5,
    "axes.edgecolor": "#8A979B", "axes.linewidth": 0.6, "text.color": INK, "axes.labelcolor": INK,
    "xtick.color": INK, "ytick.color": INK, "xtick.labelsize": 7, "ytick.labelsize": 7,
    "axes.labelsize": 7.5, "axes.titlesize": 8.2, "axes.titleweight": "bold", "axes.titlelocation": "left",
    "legend.fontsize": 6.8, "legend.frameon": False, "hatch.linewidth": 0.5,
})


def load(name: str) -> dict:
    return json.loads((CAHSR / name).read_text(encoding="utf-8"))


def save(fig: plt.Figure, name: str) -> None:
    """按论文格式要求保证每幅图片大于 1 MB：线条图逐级提高分辨率"""
    p = OUT_DIR / name
    for dpi in (600, 900, 1200, 1500):
        fig.savefig(p, dpi=dpi, facecolor="white", pil_kwargs={"compress_level": 3})
        if p.stat().st_size >= 1_080_000:
            break
    plt.close(fig)
    assert p.stat().st_size >= 1_048_576, name
    print(f"{name}: {p.stat().st_size / 1048576:.2f} MB, {dpi} dpi")


def clean(ax: plt.Axes, axis: str = "y") -> None:
    ax.spines[["top", "right"]].set_visible(False)
    ax.tick_params(length=2.5, width=0.6)
    ax.grid(True, axis=axis, lw=0.5, color=GRID_C)
    ax.set_axisbelow(True)


def fig1() -> None:
    """误差成因 → 软件模块 → 现场成果"""
    fig = plt.figure(figsize=(WIDTH, 6.4 * CM))
    ax = fig.add_axes([0, 0, 1, 1], xlim=(0, 146), ylim=(0, 64))
    ax.axis("off")

    def card(x, y, w, h, title, body, fc="white", ec="#B8C3C6", tc=INK, bc=MUTED, ts=7.8, bs=6.7):
        ax.add_patch(patches.FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=1.3", fc=fc, ec=ec, lw=0.7))
        ax.text(x + 2.4, y + h - 2.0, title, va="top", fontsize=ts, fontweight="bold", color=tc)
        ax.text(x + 2.4, y + h - 6.5, body, va="top", fontsize=bs, color=bc, linespacing=1.5)

    for x, t in ((2, "误差成因"), (52, "软件模块（共享C++20内核）"), (106, "现场成果")):
        ax.text(x, 60.6, t, fontsize=8.6, fontweight="bold", va="center")
    causes = [("边界失真", "凸包越界；方格斜边锯齿"), ("跨零抵消与重采样平滑", "四角均高；IDW削平窄沟"),
              ("基准偏置与相关误差", "偏差按面积累积为 $A\\delta$"), ("大坐标浮点舍入", "近共线点定向符号误判")]
    cy = [44.1, 29.9, 15.7, 1.5]
    for (t, b), y in zip(causes, cy):
        card(2, y, 38, 12, t, b, fc="#FBF1EC", ec="#E3B9A6")
    mods = [("稳健构网与零线算量", "归一化坐标，三级自适应定向谓词\n凹边界裁剪，混合三角形沿零线剖分"),
            ("基准配准与误差传递", "稳定区中位数配准\n空间相关误差的蒙特卡洛传递"),
            ("特征布点与容差抽稀", "坡折线优先采点\n贪心插点至残差不超过容差 $\\tau$")]
    my = [39.3, 20.4, 1.5]
    for (t, b), y in zip(mods, my):
        card(52, y, 43, 16.8, t, b, fc=TIN, ec=TIN, tc="white", bc="#D8EEEB", ts=8.2, bs=6.7)
    outs = [("收方计算书", "挖、填、净方与逐三角形明细"), ("配准与误差报告", "基准偏置、方量标准差"),
            ("外业补测坐标表", "坡肩、坡脚与沟底点位"), ("CAD/BIM图件", "DXF、CASS DAT、LandXML")]
    for (t, b), y in zip(outs, cy):
        card(106, y, 38, 12, t, b)

    def link(x0, y0, x1, y1):
        ax.annotate("", (x1, y1), (x0, y0), arrowprops=dict(
            arrowstyle="-|>,head_width=0.14,head_length=0.26", color="#7C8A8F", lw=0.8, shrinkA=0, shrinkB=0,
            connectionstyle="arc3,rad=0"))
    c = [y + 6 for y in cy]
    m = [y + 8.4 for y in my]
    for a, b in ((c[0], m[0] + 5), (c[1], m[0] - 1), (c[2], m[1]), (c[3], m[0] - 6), (c[1], m[2] + 4)):
        link(40.4, a, 51.6, b)
    for a, b in ((m[0], c[0]), (m[1], c[1]), (m[2], c[2]), (m[0] - 5, c[3] + 3)):
        link(95.4, a, 105.6, b)
    save(fig, "fig1_rework_arch.png")


def fig2() -> None:
    """工作站实机界面"""
    full = Image.open(CAHSR / "ui_cahsr_2d.png").convert("RGB")
    a, b = (Image.open(CAHSR / n).convert("RGB") for n in ("ui_cahsr_1a.png", "ui_cahsr_3d.png"))
    k = full.width / 3200
    a = a.crop([int(v * k) for v in (372, 360, 2350, 1518)])
    b = b.crop([int(v * k) for v in (372, 430, 2350, 1518)])
    W, w = 12.25, 6.0  # 整幅宽、下排单幅宽（cm），居中排
    x0 = (14.6 - W) / 2
    H = W * full.height / full.width + 0.7 + w * a.height / a.width + 0.75
    fig = plt.figure(figsize=(WIDTH, H * CM))

    def put(im, x, y, w, cap):
        h = w * im.height / im.width
        ax = fig.add_axes([x / 14.6, y / H, w / 14.6, h / H])
        ax.imshow(im, interpolation="lanczos", aspect="auto")
        ax.set(xticks=[], yticks=[])
        for s in ax.spines.values():
            s.set(color="#B8C3C6", linewidth=0.6)
        fig.text((x + w / 2) / 14.6, (y - 0.33) / H, cap, ha="center", va="center", fontsize=7.8)
    hb = w * a.height / a.width
    put(full, x0, hb + 1.4, W, "(a) 工况1B二维算量界面")
    put(a, x0, 0.65, w, "(b) 工况1A挖填分区与零线")
    b = b.resize((a.width, int(b.height * a.width / b.width))).crop((0, 0, a.width, min(a.height, b.height)))
    pad = Image.new("RGB", a.size, b.getpixel((5, b.height - 5)))
    pad.paste(b, (0, 0))
    put(pad, x0 + W - w, 0.65, w, "(c) 工况1B三维挖填视图")
    save(fig, "fig2_rework_ui.png")


def hillshade(z: np.ndarray, exag: float = 2.0) -> np.ndarray:
    gy, gx = np.gradient(z * exag)
    az, alt = math.radians(315), math.radians(45)
    slope = np.pi / 2 - np.arctan(np.hypot(gx, gy))
    return np.sin(alt) * np.sin(slope) + np.cos(alt) * np.cos(slope) * np.cos(az - np.arctan2(-gx, gy))


def fig3(bm: dict) -> None:
    """工点高差、剖面与离散方式"""
    npz = np.load(CAHSR / "public_data" / "cahsr_american_ave_2019_2021.npz")
    xs, ys, z19, z21, h = (npz[k].astype(float) for k in ("xs", "ys", "z2019", "z2021_aligned", "h_cut_pos"))
    o = np.asarray(bm["metadata"]["origin_en"], float)
    ra, rb = (np.asarray(bm["references"][c]["ring_en"], float) - o for c in "AB")
    pa, pb = Polygon(ra), Polygon(rb)
    H = 14.4
    fig = plt.figure(figsize=(WIDTH, H * CM))

    def axes(x, y, w, hh):
        return fig.add_axes([x / 14.6, y / H, w / 14.6, hh / H])

    ax = axes(1.05, 9.15, 11.9, 4.76)
    ext = [xs[0] - o[0], xs[-1] - o[0], ys[0] - o[1], ys[-1] - o[1]]
    ax.imshow(hillshade(z21), cmap="gray", origin="lower", extent=ext, vmin=0.1, vmax=1.0)
    cmap = LinearSegmentedColormap.from_list("ew", ["#1D4E79", "#7FB0D3", "#F7F7F5", "#E39A86", "#9E3420"])
    im = ax.imshow(h, cmap=cmap, norm=TwoSlopeNorm(0, -10, 8), origin="lower", extent=ext, alpha=0.72)
    ax.plot(*pb.convex_hull.exterior.xy, color=INK, ls=(0, (4, 3)), lw=0.8, label="1B凸包")
    ax.plot(*pb.exterior.xy, color=INK, lw=1.2, label="工况1B边界")
    ax.plot(*pa.exterior.xy, color=ORANGE, lw=1.2, label="工况1A边界")
    ax.plot([520, 520], [0, 262], color=INK, lw=0.9, ls=":")
    for t, y in (("A", 274), ("A′", -12)):
        ax.text(520, y, t, ha="center", va="center", fontsize=8, fontweight="bold")
    ax.annotate("跨线通道凹口", (362, 112), (250, 250), ha="center", fontsize=7.2,
                arrowprops=dict(arrowstyle="-", lw=0.7, color=INK))
    ax.add_patch(patches.Rectangle((395, 76), 160, 72, fill=False, ec=INK, lw=0.8))
    ax.text(475, 156, "图(c)(d)", ha="center", va="bottom", fontsize=6.8,
            bbox=dict(fc="white", ec="none", pad=0.8, alpha=0.8))
    ax.set(xlim=(-25, 800), ylim=(-42, 288), aspect="equal", xlabel="Δ$E$ / m", ylabel="Δ$N$ / m")
    ax.set_title("(a) 2019—2021年高差与收方边界")
    ax.legend(loc="lower left", ncol=3, handlelength=1.6, columnspacing=1.2, frameon=True, framealpha=0.9, edgecolor="none")
    cax = axes(13.2, 9.35, 0.25, 4.1)
    cb = fig.colorbar(im, cax=cax, ticks=[-10, -5, 0, 4, 8])
    cb.outline.set_visible(False)
    cax.set_title("$h$ / m", fontsize=7, fontweight="normal", loc="center")
    cax.tick_params(length=2)

    ax = axes(1.05, 5.74, 13.3, 2.08)
    j = int(np.argmin(np.abs(xs - 254320)))
    y = ys - o[1]
    s = (y >= 0) & (y <= 262)
    a19, a21 = z19[s, j], z21[s, j]
    ax.fill_between(y[s], a19, a21, where=a21 >= a19, color=FILL, alpha=0.35, lw=0, interpolate=True)
    ax.fill_between(y[s], a19, a21, where=a21 < a19, color=CUT, alpha=0.35, lw=0, interpolate=True)
    ax.plot(y[s], a19, color=MUTED, lw=1, ls="--", label="2019年施工前")
    ax.plot(y[s], a21, color=INK, lw=1.4, label="2021年（基准改正后）")
    ax.text(72, 91.6, "路堤填方", ha="center", color="#1D4E79", fontsize=7.2)
    ax.text(170, 85.0, "取土坑挖方", ha="center", color="#9E3420", fontsize=7.2)
    ax.set(xlim=(0, 262), xlabel="A′→A，Δ$N$ / m", ylabel="高程 / m")
    ax.set_title("(b) 剖面A—A′（$E$ = 254 320 m）")
    clean(ax)
    ax.legend(loc="upper right", ncol=2)

    mg = bm["case_1b_mesh_geom"]
    P, hv, T = np.asarray(mg["coords_local"], float), np.asarray(mg["h_b"], float), np.asarray(mg["valid_tris"], int)
    zs = np.asarray(mg["zero_segs"], float)
    wx0, wx1, wy0, wy1 = 395, 555, 76, 148
    titles = ("(c) 约束TIN：沿零线剖分混合三角形", "(d) 10 m方格网：整格取四角均高")
    from run_cahsr_unified_rework import idw_eval
    for i, t in enumerate(titles):
        ax = axes(1.05 + i * 7.1, 1.44, 6.2, 6.2 * (wy1 - wy0) / (wx1 - wx0))
        if i == 0:
            col = [CUT if (hv[t3] >= 0).all() else FILL if (hv[t3] <= 0).all() else "#F2C14E" for t3 in T]
            ax.add_collection(PolyCollection(P[T], facecolors=col, edgecolors="white", linewidths=0.35, alpha=0.62))
            ax.add_collection(LineCollection(zs.reshape(-1, 2, 2), colors=INK, linewidths=1.3))
        else:
            g = 10.0
            gx, gy = np.arange(380, 580, g), np.arange(50, 160, g)
            for x0 in gx:
                for y0 in gy:
                    c = box(x0, y0, x0 + g, y0 + g)
                    if not pb.intersects(c) or not shapely.contains_xy(pb, x0 + 5, y0 + 5):
                        continue
                    q = np.array([[x0, y0], [x0 + g, y0], [x0, y0 + g], [x0 + g, y0 + g]])
                    v = idw_eval(P, hv, q)
                    mix = v.min() < 0 < v.max()
                    ax.add_patch(patches.Rectangle((x0, y0), g, g, fc=CUT if v.mean() > 0 else FILL, ec="white", lw=0.5, alpha=0.62))
                    if mix:
                        ax.add_patch(patches.Rectangle((x0, y0), g, g, fc="none", ec=INK, lw=0, hatch="////", alpha=0.55))
        ax.plot(*pb.exterior.xy, color=INK, lw=1.4)
        ax.set(xlim=(wx0, wx1), ylim=(wy0, wy1), aspect="equal", xlabel="Δ$E$ / m")
        ax.set_title(t, fontsize=7.8)
        ax.tick_params(length=2.5)
    H_ = [patches.Patch(fc=CUT, alpha=0.62, label="挖方"), patches.Patch(fc=FILL, alpha=0.62, label="填方"),
          patches.Patch(fc="#F2C14E", alpha=0.7, label="混合三角形"), mpl.lines.Line2D([], [], color=INK, lw=1.3, label="零填挖线"),
          patches.Patch(fc="white", ec=INK, hatch="////", lw=0, label="四角异号方格")]
    fig.legend(handles=H_, loc="lower center", ncol=5, bbox_to_anchor=(0.5, 0.0), columnspacing=1.4, handlelength=1.5)
    save(fig, "fig3_rework_site_anatomy.png")


def fig4(bm: dict, rw: dict, fair: dict) -> None:
    """分区误差与布点收敛"""
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(WIDTH, 10.8 * CM), height_ratios=[1, 1.4])
    fig.subplots_adjust(left=0.075, right=0.985, top=0.95, bottom=0.093, hspace=0.5)
    zs, A = rw["geomorphic_zones"]["case_1B_zones"], bm["static_shared"]["A"]
    names = ["平缓路堤顶与坑底\n（1B，方量占50.3%）", "陡坡与台阶\n（1B，方量占42.5%）",
             "零线与凹边界带\n（1B，方量占7.1%）", "窄排水边沟挖方\n（1A，沟宽3～6 m）"]
    ser = [("约束TIN", TIN, [z["tin"]["err_pct"] for z in zs] + [A["split"]["error_pct"][0]])]
    for g, c in GRID_RAMP.items():
        ser.append((f"{g[:-1]} m方格网", c, [z["grids"][f"grid_{g}"]["err_pct"] for z in zs] + [A[f"indep_grid_{g}"]["error_pct"][0]]))
    w = 0.16
    for i, (lb, c, v) in enumerate(ser):
        x = np.arange(4) + (i - 2) * w
        a1.bar(x, v, w - 0.02, color=c, label=lb)
        for xx, vv in zip(x, v):
            a1.text(xx, vv + 1, f"{vv:.1f}", ha="center", fontsize=6.5, color=INK)
    a1.set_xticks(range(4), names)
    a1.set(ylabel="体积相对误差 / %", ylim=(0, 106))
    a1.set_title("(a) 分区误差")
    clean(a1)
    a1.legend(ncol=5, loc="upper left", columnspacing=1.1, handlelength=1.0)

    st = fair["strategies"]
    n = [r["n"] for r in st["uniform"]]
    G = "#66757B"
    for k, m, c, ls, mk, lb in (
        ("uniform", "grid_5m", G, "--", "s", "5 m方格网，均匀布点"), ("breakline", "grid_5m", G, "-", "s", "5 m方格网，坡折线布点"),
        ("uniform", "tin", TIN, "--", "o", "约束TIN，均匀布点"), ("breakline", "tin", TIN, "-", "o", "约束TIN，坡折线布点"),
        ("residual", "tin", ORANGE, ":", "^", "约束TIN，残差补点（理想上限）")):
        y = [r["mean"][m] for r in st[k]]
        e = [r["sd"][m] for r in st[k]]
        a2.errorbar(n, y, yerr=e, color=c, ls=ls, marker=mk, ms=4, lw=1.5, mfc="white" if ls == "--" else c,
                    elinewidth=0.7, capsize=1.8, label=lb)
    a2.set(xscale="log", yscale="log", ylim=(0.15, 24), xlabel="内部测点数 $N$", ylabel="挖、填方平均相对误差 / %")
    a2.set_xticks(n, [str(v) for v in n])
    a2.xaxis.set_minor_formatter(ticker.NullFormatter())
    a2.xaxis.set_minor_locator(ticker.NullLocator())
    a2.set_yticks([0.2, 0.5, 1, 2, 5, 10, 20], ["0.2", "0.5", "1", "2", "5", "10", "20"])
    a2.yaxis.set_minor_formatter(ticker.NullFormatter())
    a2.set_title("(b) 同一批测点下的收敛（工况1B，5组随机种子，误差线为标准差）")
    clean(a2)
    a2.legend(loc="lower left", handlelength=2.6, labelspacing=0.45)
    save(fig, "fig4_rework_grid_zones_conv.png")


def fig5(rw: dict, ck: dict) -> None:
    """定向谓词与构网耗时"""
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(WIDTH, 6.9 * CM))
    fig.subplots_adjust(left=0.075, right=0.985, top=0.9, bottom=0.16, wspace=0.24)
    eps = [r["epsilon"] for r in ck["predicates"]]
    a1.plot(eps, [r["methods"]["expanded"]["pct"] for r in ck["predicates"]], color=GRID_RAMP["10m"], marker="s", ms=4, lw=1.6)
    a1.plot(eps, [r["methods"]["robust"]["pct"] for r in ck["predicates"]], color=TIN, marker="o", ms=4, lw=1.8)
    a1.text(2e-9, 90, "未平移鞋带展开式", ha="center", fontsize=7.2)
    a1.text(3e-10, 4, "三级自适应谓词，12 000组均为0", ha="center", fontsize=7.2)
    a1.set(xscale="log", ylim=(-3, 100), xlabel="近共线扰动 $\\varepsilon$ / m", ylabel="符号误判率 / %")
    a1.invert_xaxis()
    a1.set_title("(a) 定向谓词误判率")
    clean(a1)
    tri = rw["cahsr_scaling"]["triangulation"]
    n = [r["n"] for r in tri]
    q, c = [r["qhull_median_ms"] for r in tri], [r["cpp_median_ms"] for r in tri]
    a2.plot(n, q, color=GRID_RAMP["10m"], marker="s", ms=4, lw=1.6)
    a2.plot(n, c, color=TIN, marker="o", ms=4, lw=1.8)
    a2.text(5.2e4, 900, "SciPy/Qhull", ha="right", fontsize=7.2)
    a2.text(9e4, 6.5, "本文C++20内核", ha="left", fontsize=7.2)
    a2.annotate(f"{q[-1] / 1000:.1f} s", (n[-1], q[-1]), (0, 5), textcoords="offset points", ha="center", fontsize=7)
    a2.annotate(f"{c[-1]:.0f} ms", (n[-1], c[-1]), (0, 5), textcoords="offset points", ha="center", fontsize=7)
    a2.set(xscale="log", yscale="log", xlabel="测点数", ylabel="构网中位耗时 / ms", ylim=(0.1, 2e4), xlim=(700, 1.1e6))
    a2.set_title("(b) 构网耗时（Apple M4）")
    clean(a2)
    save(fig, "fig5_rework_cahsr_kernel.png")


def fig6(bm: dict) -> None:
    """误差传递、基准配准、点云抽稀"""
    npz = np.load(CAHSR / "public_data" / "cahsr_american_ave_2019_2021.npz")
    X, Y = np.meshgrid(npz["xs"].astype(float), npz["ys"].astype(float))
    out = ~((X >= 253780) & (X <= 254610) & (Y >= 4060970) & (Y <= 4061390))
    dz = (npz["z2021"].astype(float) - npz["z2019"].astype(float))[out] * 1000
    med = np.median(dz)
    dz = dz[np.abs(dz - med) < 200]
    med = bm["metadata"]["datum_coregistration"]["median_bias_mm"]
    H = 10.0
    fig = plt.figure(figsize=(WIDTH, H * CM))
    a1 = fig.add_axes([0.235, 0.61, 0.745, 0.33])
    reg = {(r["kind"], r["mm"], r["length"]): r for r in bm["rtk_case_1B"]["regimes"]}
    base = reg[("iid", 4, 0)]["mean"][2]
    rows = [("10 mm独立噪声", reg[("iid", 10, 0)]["sd"][2], TIN)]
    rows += [(f"10 mm相关噪声，$L_c$={L} m", reg[("correlated", 10, L)]["sd"][2], TIN) for L in (20, 50, 100)]
    rows += [("+10 mm基准偏移", reg[("datum", 10, 0)]["mean"][2] - base, ORANGE),
             ("本工点80.86 mm偏置未改正", reg[("datum_real_uncorrected", 80.86, 0)]["mean"][2] - base, ORANGE)]
    for i, (lb, v, c) in enumerate(rows):
        a1.barh(-i, v, 0.62, color=c)
        a1.text(v + 70, -i, f"{v:.0f}", va="center", fontsize=7)
    a1.set_yticks([-i for i in range(len(rows))], [r[0] for r in rows])
    a1.set(xlabel="净方标准差（青）或系统偏差（橙）/ m³", xlim=(0, 7600))
    a1.set_title("(a) 高程误差对工况1B净方的影响")
    clean(a1, "x")
    a1.spines["left"].set_visible(False)
    a1.tick_params(axis="y", length=0)
    a2 = fig.add_axes([0.095, 0.115, 0.385, 0.315])
    a2.hist(dz, bins=80, color="#B9D8D5", density=True)
    a2.axvline(med, color=ORANGE, lw=1.5)
    a2.axvline(0, color=INK, lw=0.8, ls="--")
    a2.set_ylim(0, a2.get_ylim()[1] * 1.08)
    a2.text(med - 6, a2.get_ylim()[1] * 0.97, f"中位数 −{abs(med):.2f} mm", ha="right", va="top", fontsize=7)
    a2.set(xlabel="稳定区 $z_{2021}-z_{2019}$ / mm", ylabel="概率密度", xlim=(-285, 125))
    a2.set_title("(b) 稳定区高差分布")
    clean(a2)
    a3 = fig.add_axes([0.565, 0.115, 0.415, 0.315])
    tr, tol = bm["thinning_cahsr_200k"]["trials"], (0.08, 0.15, 0.30)
    for off, m, c, lb in ((-0.19, "adaptive", TIN, "容差抽稀"), (0.19, "grid", GRID_RAMP["10m"], "等点数规则抽稀")):
        v = [np.mean([t[m]["max_residual_m"] for t in tr if abs(t["tolerance"] - k) < 1e-6]) for k in tol]
        a3.bar(np.arange(3) + off, v, 0.34, color=c, label=lb)
        for i, x in enumerate(v):
            a3.text(i + off, x + 0.12, f"{x:.2f}", ha="center", fontsize=6.8)
    ret = [np.mean([t["adaptive"]["retention_pct"] for t in tr if abs(t["tolerance"] - k) < 1e-6]) for k in tol]
    a3.set_xticks(range(3), [f"$\\tau$={k:.2f} m\n保留{r:.1f}%" for k, r in zip(tol, ret)])
    a3.set(ylabel="最大高程残差 / m", ylim=(0, 7))
    a3.set_title("(c) 20万点抽稀后的最大残差")
    clean(a3)
    a3.legend(loc="upper left", ncol=2, handlelength=1, columnspacing=1)
    save(fig, "fig6_rework_datum_thinning.png")


if __name__ == "__main__":
    bm, rw = load("cahsr_master_benchmark.json"), load("cahsr_rework_experiments.json")
    fig1()
    fig2()
    fig3(bm)
    fig4(bm, rw, load("cahsr_sampling_fairness.json"))
    fig5(rw, load("cahsr_kernel_recheck.json"))
    fig6(bm)
