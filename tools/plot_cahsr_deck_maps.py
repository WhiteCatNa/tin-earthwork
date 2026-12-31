#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""汇报用平面图：在沙盘正射渲染底图上叠加真实的分区、测点、三角网和方格（输出到 ppt_assets/，不入库）。

先运行 tools/render_cahsr_model.py plan_gray。加 --thin 时先算抽稀后的两种地形面，供沙盘渲染使用。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import shapely
from matplotlib.collections import LineCollection, PolyCollection
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import Delaunay
from shapely.geometry import Polygon

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
CAHSR = ROOT / "docs" / "paper_cahsr"
A = CAHSR / "ppt_assets"
CUT, FILL, INK, MIX, HOT = "#B0432B", "#2F6796", "#1B1B1B", "#E8B63A", "#D9730D"
bm = json.loads((CAHSR / "cahsr_master_benchmark.json").read_text(encoding="utf-8"))
O = np.asarray(bm["metadata"]["origin_en"], float)
npz = np.load(CAHSR / "public_data" / "cahsr_american_ave_2019_2021.npz")
xs, ys = npz["xs"] - O[0], npz["ys"] - O[1]
OFF = np.array([-xs[0], -ys[0]])  # 工点局部坐标 → DEM 西南角坐标
EXT = np.array([508 - 420, 508 + 420, 288 - 236.25, 288 + 236.25]) - np.repeat(OFF, 2)  # 正射底图范围
ringB, ringA = (np.asarray(bm["references"][c]["ring_en"], float) - O for c in "BA")
PB = Polygon(ringB)


def canvas(x0, x1, y0, y1, w=8.0, base=True, dim=0.0):
    fig = plt.figure(figsize=(w, w * (y1 - y0) / (x1 - x0)), dpi=300)
    ax = fig.add_axes([0, 0, 1, 1])
    if base:
        im = plt.imread(A / "plan_gray.jpg")[..., :3] / 255.0
        ax.imshow(im * (1 - dim) + dim, extent=EXT, interpolation="lanczos")
    ax.set(xlim=(x0, x1), ylim=(y0, y1), aspect="equal")
    ax.axis("off")
    return fig, ax


def save(fig, name):
    fig.savefig(A / name)
    plt.close(fig)
    print(name)


def zones():
    h = npz["h_cut_pos"].astype(float)
    g = np.hypot(*np.gradient(h))
    from run_cahsr_unified_rework import bilinear_eval
    q = 0.5
    gx, gy = np.arange(0, 800, q) + q / 2, np.arange(-10, 260, q) + q / 2
    X, Y = np.meshgrid(gx, gy)
    P = np.c_[X.ravel(), Y.ravel()]
    ins = shapely.contains_xy(PB, P[:, 0], P[:, 1])
    ht, gt = bilinear_eval(xs, ys, h, P), bilinear_eval(xs, ys, g, P)
    bd = shapely.distance(PB.exterior, shapely.points(P[:, 0], P[:, 1]))
    z = np.where((np.abs(ht) < 1) | (bd < 6), 3, np.where(gt > 0.22, 2, 1)) * ins
    print("分区面积占比", [round(100 * (z == k).sum() / ins.sum(), 1) for k in (1, 2, 3)])
    col = {1: "#8FA3AD", 2: "#56707C", 3: HOT}
    rgba = np.zeros((*X.shape, 4))
    for k, c in col.items():
        rgba[(z == k).reshape(X.shape)] = matplotlib.colors.to_rgba(c, 0.86)
    fig, ax = canvas(-20, 800, 0, 262, 9, dim=0.35)
    ax.imshow(rgba, extent=[0, 800, -10, 260], origin="lower", interpolation="nearest")
    save(fig, "map_zones.png")


def points():
    import run_cahsr_sampling_fairness as SF
    for st in ("uniform", "breakline"):
        xy = SF.sample(st, 800, 0) - SF.ORIGIN
        bd = SF.bd - SF.ORIGIN
        P = np.unique(np.vstack([xy, bd]), axis=0)
        T = Delaunay(P).simplices
        T = T[shapely.contains_xy(PB, *P[T].mean(1).T)]
        E = np.unique(np.sort(np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), 1), axis=0)
        fig, ax = canvas(396, 790, 12, 248, 7, dim=0.35)
        ax.add_collection(LineCollection(P[E], colors="#3C4B52", linewidths=0.45, alpha=0.55))
        nb = round(800 * SF.FRAC_BASE) if st == "breakline" else len(xy)  # 前 55% 为均匀点，其余沿坡折线
        ax.scatter(*xy[:nb].T, s=15, color=INK, lw=0, zorder=3)
        ax.scatter(*xy[nb:].T, s=20, color="#C8321E", lw=0, zorder=4)
        ax.plot(*PB.exterior.xy, color=INK, lw=1.6)
        save(fig, f"map_pts_{st}.png")


def zero_detail():
    from run_cahsr_unified_rework import idw_eval
    mg = bm["case_1b_mesh_geom"]
    P, hv, T = np.asarray(mg["coords_local"], float), np.asarray(mg["h_b"], float), np.asarray(mg["valid_tris"], int)
    zs = np.asarray(mg["zero_segs"], float).reshape(-1, 2, 2)
    win = (418, 548, 84, 156)
    fig, ax = canvas(*win, 7, base=False)
    kind = [CUT if (hv[t] >= 0).all() else FILL if (hv[t] <= 0).all() else MIX for t in T]
    ax.add_collection(PolyCollection(P[T], facecolors=kind, edgecolors="white", linewidths=0.9))
    ax.add_collection(LineCollection(zs, colors=INK, linewidths=3.2, capstyle="round"))
    save(fig, "map_zero_tin.png")
    fig, ax = canvas(*win, 7, base=False)
    g = 10.0
    for x0 in np.arange(400, 560, g):
        for y0 in np.arange(70, 170, g):
            if not shapely.contains_xy(PB, x0 + 5, y0 + 5):
                continue
            v = idw_eval(P, hv, np.array([[x0, y0], [x0 + g, y0], [x0, y0 + g], [x0 + g, y0 + g]]))
            mix = v.min() < 0 < v.max()
            ax.add_patch(plt.Rectangle((x0, y0), g, g, fc=CUT if v.mean() > 0 else FILL, ec="white", lw=1.4))
            if mix:
                ax.add_patch(plt.Rectangle((x0, y0), g, g, fc="none", ec="white", lw=0, hatch="//", alpha=0.75))
    ax.add_collection(LineCollection(zs, colors=INK, linewidths=3.2, capstyle="round"))
    save(fig, "map_zero_grid.png")


def error_map(g=10.0, q=0.5):
    """10 m 方块内挖、填方误差之和折算成厚度，对比约束 TIN 与 10 m 方格网（参照为 1 m 地形）。"""
    from run_cahsr_unified_rework import bilinear_eval, idw_eval
    mg = bm["case_1b_mesh_geom"]
    P, hv = np.asarray(mg["coords_local"], float), np.asarray(mg["h_b"], float)
    X, Y = np.meshgrid(np.arange(0, 800, q) + q / 2, np.arange(0, 260, q) + q / 2)
    Q = np.c_[X.ravel(), Y.ravel()]
    ins = shapely.contains_xy(PB, *Q.T).reshape(X.shape)
    ref = bilinear_eval(xs, ys, npz["h_cut_pos"].astype(float), Q).reshape(X.shape)
    tin = np.nan_to_num(LinearNDInterpolator(Delaunay(P), hv)(Q)).reshape(X.shape)
    cx, cy = np.floor(X / g) * g, np.floor(Y / g) * g
    H = np.mean([idw_eval(P, hv, np.c_[(cx + a).ravel(), (cy + b).ravel()]) for a in (0, g) for b in (0, g)], axis=0).reshape(X.shape)
    grid = H * shapely.contains_xy(PB, (cx + g / 2).ravel(), (cy + g / 2).ravel()).reshape(X.shape)
    n = int(g / q)
    blk = lambda f: f.reshape(X.shape[0] // n, n, -1, n).sum((1, 3)) * q * q
    out, stat = {}, {}
    for name, h in (("tin", tin * ins), ("grid", grid)):
        e = sum(np.abs(blk(np.maximum(s * h, 0)) - blk(np.maximum(s * ref * ins, 0))) for s in (1, -1))
        e = np.where(blk(ins * 1.0) + (blk((h != 0) * 1.0)) > 0, e, np.nan)
        out[name] = e / g ** 2
        stat[name] = [float(np.nansum(e)), int(np.nansum(e / g ** 2 > 0.3)), int(np.isfinite(e).sum())]
        print(name, "挖", round(np.maximum(h, 0).sum() * q * q), "填", round(np.maximum(-h, 0).sum() * q * q), "逐块误差合计", round(np.nansum(e)),
              "超过0.3 m的方块", int(np.nansum(e / g ** 2 > 0.3)), "/", int(np.isfinite(e).sum()))
    cmap = matplotlib.colors.LinearSegmentedColormap.from_list("e", ["#F3F1EC", "#F0C39A", "#D9730D", "#8E2F12", "#4A1408"])
    for name, e in out.items():
        fig, ax = canvas(-8, 786, 14, 240, 9, base=False)
        ax.imshow(e, extent=[0, 800, 0, 260], origin="lower", cmap=cmap, vmin=0, vmax=1.0, interpolation="nearest")
        ax.plot(*PB.exterior.xy, color=INK, lw=1.5)
        save(fig, f"map_err_{name}.png")
    (A / "map_err.json").write_text(json.dumps(stat), encoding="utf-8")


def thin(tol=0.30, seed=700):
    """与基准试验第 5 节同一批 20 万点、同样保留点数，输出 0.5 m 网格上的三种地形面。"""
    from utils.terrain_import import THIN_CENTER, adaptive_thin, thin_cloud
    X, Y = np.meshgrid(xs, ys)
    R = np.c_[X.ravel(), Y.ravel(), npz["z2021_aligned"].astype(float).ravel()]
    ny, nx = X.shape
    corners = R[[0, nx - 1, (ny - 1) * nx, ny * nx - 1]]
    S = np.vstack([corners, R[np.random.default_rng(seed).choice(len(R), 200_000, replace=False)]])
    ad = np.unique(np.vstack([corners, S[np.sort(adaptive_thin(S, tolerance=tol, max_points=len(S)))]]), axis=0)
    lo, hi = 0.5, 40.0
    for _ in range(18):
        mid = (lo + hi) / 2
        k = thin_cloud(S, cell=mid, method=THIN_CENTER)
        lo, hi = (mid, hi) if len(k) > len(ad) else (lo, mid)
    gr = np.unique(np.vstack([corners, S[k]]), axis=0)
    print("容差", tol, "保留", len(ad), len(gr), f"格距 {mid:.1f} m")
    gx, gy = np.arange(385, 520.1, 0.5), np.arange(40, 175.1, 0.5)
    G = np.meshgrid(gx, gy)
    f = lambda q: LinearNDInterpolator(Delaunay(q[:, :2]), q[:, 2])(*G)
    np.savez(A / "thin_surfaces.npz", full=f(S), adaptive=f(ad), grid=f(gr), n=[len(S), len(ad), len(gr)], cell=mid)


if __name__ == "__main__":
    if "--thin" in sys.argv:
        thin()
    else:
        zones(); points(); zero_detail(); error_map()
