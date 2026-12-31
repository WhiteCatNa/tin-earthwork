#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工况 1B 布点策略公平对照试验（可复现）。

同一批测点同时交给约束零线 TIN 与独立方格网，区分"布点带来的收益"和"算法带来的收益"：
  uniform    均匀分层布点（与 run_cahsr_first_principles_benchmark.py 第 3 节相同种子）
  breakline  55% 均匀 + 45% 坡折线点。坡折线仅由竣工面 z2021 的平滑拉普拉斯提取，
             按最远点法沿线近等距取点，不使用两期高差真值，对应外业沿坡肩坡脚走线
  residual   55% 均匀 + 45% 残差补点。4 轮按当前 TIN 相对 1 m DEM 的高差残差补点，
             需要事先掌握稠密地形，只代表补测收益的理想上限

输出 docs/paper_cahsr/cahsr_sampling_fairness.json
"""
from __future__ import annotations

import json
import sys
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import shapely
from scipy.interpolate import LinearNDInterpolator
from scipy.ndimage import gaussian_filter, laplace
from scipy.spatial import Delaunay, cKDTree
from shapely.geometry import Polygon

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import run_cahsr_first_principles_benchmark as F  # noqa: E402

CAHSR = ROOT / "docs" / "paper_cahsr"
OUT = CAHSR / "cahsr_sampling_fairness.json"
SIZES = (200, 400, 800, 1600, 3200)
SEEDS = 5
FRAC_BASE = 0.55
FEATURE_PCT = 85.0
SMOOTH_SIGMA_M = 1.0
RESID_ROUNDS = 4
RESID_SEP_M = 3.0
ORIGIN = np.array([253800.0, 4060980.0])
METHODS = ("tin", "grid_2m", "grid_5m", "grid_10m", "grid_20m")

npz = np.load(CAHSR / "public_data" / "cahsr_american_ave_2019_2021.npz")
xs, ys, h, z21 = (npz[k].astype(float) for k in ("xs", "ys", "h_cut_pos", "z2021_aligned"))
bm = json.loads((CAHSR / "cahsr_master_benchmark.json").read_text(encoding="utf-8"))
ring = np.asarray(bm["references"]["B"]["ring_en"], dtype=float)
ref = np.asarray(bm["references"]["B"]["reference_010"], dtype=float)
poly, poly_loc = Polygon(ring), Polygon(ring - ORIGIN)
dem = F.BilinearDEM(xs, ys, h)
bd = F.densify_ring(ring, 2.0)
h_bd = dem.eval(bd)
XX, YY = np.meshgrid(xs, ys)
inside = shapely.contains_xy(poly, XX, YY)
cand, cand_h = np.column_stack([XX[inside], YY[inside]]), h[inside]
brk = np.abs(laplace(gaussian_filter(z21, SMOOTH_SIGMA_M)))[inside]
feat = cand[brk >= np.percentile(brk, FEATURE_PCT)]


def farthest_points(pool: np.ndarray, m: int, seed: int) -> np.ndarray:
    idx = [int(np.random.default_rng(seed).integers(len(pool)))]
    d = np.hypot(*(pool - pool[idx[0]]).T)
    while len(idx) < m:
        j = int(np.argmax(d))
        idx.append(j)
        d = np.minimum(d, np.hypot(*(pool - pool[j]).T))
    return pool[idx]


def residual_points(xy: np.ndarray, m: int) -> np.ndarray:
    for r in range(RESID_ROUNDS):
        q = m // RESID_ROUNDS + (1 if r < m % RESID_ROUNDS else 0)
        f = LinearNDInterpolator(Delaunay(np.vstack([xy, bd]) - ORIGIN), np.r_[dem.eval(xy), h_bd])
        res = np.nan_to_num(np.abs(cand_h - f(cand - ORIGIN)))
        order = np.argsort(-res)
        tree, blocked, sel = cKDTree(cand), np.zeros(len(cand), bool), []
        for j in order:
            if blocked[j]:
                continue
            sel.append(j)
            blocked[tree.query_ball_point(cand[j], RESID_SEP_M)] = True
            if len(sel) == q:
                break
        xy = np.vstack([xy, cand[sel]])
    return xy


def sample(strategy: str, n: int, s: int) -> np.ndarray:
    if strategy == "uniform":
        return F.stratified_polygon_sample(poly, n, 200 + s)
    base = F.stratified_polygon_sample(poly, round(n * FRAC_BASE), 200 + s)
    m = n - len(base)
    return np.vstack([base, farthest_points(feat, m, s)]) if strategy == "breakline" else residual_points(base, m)


def job(a: tuple[str, int, int]) -> tuple[str, int, int, list[float]]:
    strategy, n, s = a
    xy = sample(strategy, n, s)
    pts, i = np.unique(np.vstack([xy, bd]) - ORIGIN, axis=0, return_index=True)
    hv = np.r_[dem.eval(xy), h_bd][i]
    vols = [F.eval_tin_suite(poly_loc, ring - ORIGIN, pts, hv)["split"][1]]
    vols += [F.eval_indep_grid(poly_loc, pts, hv, step)[1] for step in (2.0, 5.0, 10.0, 20.0)]
    return strategy, n, s, [float(F.rel_err(v, ref, True)[:2].mean()) for v in vols]


def main() -> None:
    strategies = ("uniform", "breakline", "residual")
    with Pool(4) as p:
        raw = p.map(job, [(k, n, s) for n in SIZES[::-1] for k in strategies for s in range(SEEDS)], chunksize=1)
    out = {"case": "1B", "metric": "mean(|cut err|, |fill err|) / %", "seeds": SEEDS,
           "base_fraction": FRAC_BASE, "feature_percentile": FEATURE_PCT, "smooth_sigma_m": SMOOTH_SIGMA_M,
           "residual_rounds": RESID_ROUNDS, "residual_min_sep_m": RESID_SEP_M, "strategies": {}}
    for k in strategies:
        rows = []
        for n in SIZES:
            a = np.array([r[3] for r in raw if r[0] == k and r[1] == n])
            rows.append({"n": n, "h": float((poly.area / n) ** 0.5),
                         "mean": dict(zip(METHODS, a.mean(0).tolist())), "sd": dict(zip(METHODS, a.std(0, ddof=1).tolist()))})
            print(k, n, np.round(a.mean(0), 2), "sd", np.round(a.std(0, ddof=1), 2))
        out["strategies"][k] = rows
    OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
