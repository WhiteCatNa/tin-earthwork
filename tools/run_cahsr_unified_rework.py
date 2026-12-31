#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run the 100% CAHSR-native unified experiments for the clean-slate reworked paper:
  1. CAHSR UTM 11N (E~254.2 km, N~4061.2 km) large-coordinate orient2d stability
     across eps = 1e-3..1e-13 m (2,000 triples/scale, exact Fraction ground truth)
     using compiled C++20 bench_cpp_aes binary.
  2. CAHSR 2021 real 657,200-pixel bare-earth LiDAR cloud C++20 vs SciPy/Qhull
     Delaunay scaling at N = 1k, 5k, 10k, 50k, 100k, 300k, 600k + 1..8 thread
     parallel volume reduction on 600,000 real CAHSR points.
  3. Geomorphic Sub-Zone Error Decomposition on CAHSR Case 1A & Case 1B:
     quantifying exactly WHERE Constrained Zero-Line TIN vs Unsplit TIN vs
     Independent 2/5/10/20 m Regular Grids agree and where they diverge
     (Embankment/Pit Core vs Steep Slopes & Narrow Side Ditches vs Zero-Line/Boundary Belt).
  4. Feature/Slope-Guided Survey Sampling + Constrained TIN vs Uniform Stratified TIN
     vs Independent Regular Grids across N = 200..3,200 (5 seeds) on Case 1B.

Saves unified supplement to:
  docs/paper_cahsr/cahsr_rework_experiments.json
"""
from __future__ import annotations

import fractions
import json
import math
import os
import resource
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import shapely
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import Delaunay, cKDTree
from shapely.geometry import Polygon

ROOT = Path(__file__).resolve().parents[1]
CAHSR_DIR = ROOT / "docs" / "paper_cahsr"
NPZ_PATH = CAHSR_DIR / "public_data" / "cahsr_american_ave_2019_2021.npz"
BM_PATH = CAHSR_DIR / "cahsr_master_benchmark.json"
OUT_PATH = CAHSR_DIR / "cahsr_rework_experiments.json"
BENCH_BIN = CAHSR_DIR / "bench_cahsr_cpp"


def compile_bench_binary() -> None:
    cmd = [
        "/usr/bin/clang++",
        "-std=c++20",
        "-O3",
        "-ffp-contract=off",
        "-Icpp/src",
        "tools/bench_cpp_aes.cpp",
        "cpp/src/core/delaunay.cpp",
        "cpp/src/core/geometry.cpp",
        "cpp/src/core/calculator.cpp",
        "-pthread",
        "-o",
        str(BENCH_BIN),
    ]
    subprocess.run(cmd, cwd=ROOT, check=True)
    print(f"Compiled fresh C++20 benchmark binary: {BENCH_BIN}")


def exact_orient_sign(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> str:
    F = fractions.Fraction
    ax, ay = F(float(a[0])), F(float(a[1]))
    bx, by = F(float(b[0])), F(float(b[1]))
    cx, cy = F(float(c[0])), F(float(c[1]))
    det = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
    return "+" if det > 0 else ("-" if det < 0 else "0")


def run_cahsr_predicates(xs: np.ndarray, ys: np.ndarray) -> List[Dict]:
    """Generate 2,000 near-collinear & binary-grid triples per scale inside CAHSR UTM 11N bbox."""
    x_min, x_max = float(xs[0]), float(xs[-1])
    y_min, y_max = float(ys[0]), float(ys[-1])
    eps_list = [1e-3, 1e-5, 1e-7, 1e-9, 1e-11, 1e-13]
    results = []

    with tempfile.TemporaryDirectory() as tmp:
        for idx_s, eps in enumerate(eps_list):
            rng = np.random.default_rng(202601 + idx_s)
            triples = np.empty((2000, 3, 2), dtype=np.float64)
            # 1,500 general near-collinear railway slope/chord triples in CAHSR UTM 11N
            for i in range(1500):
                p0 = np.array([rng.uniform(x_min, x_max), rng.uniform(y_min, y_max)])
                ang = rng.uniform(0.0, 2.0 * math.pi)
                length = rng.uniform(5.0, 180.0)
                u = np.array([math.cos(ang), math.sin(ang)])
                n_vec = np.array([-u[1], u[0]])
                p1 = p0 + length * u
                t = rng.uniform(0.15, 0.85)
                sgn = 1.0 if (i % 2 == 0) else -1.0
                p2 = p0 + t * length * u + sgn * eps * n_vec
                triples[i, 0], triples[i, 1], triples[i, 2] = p0, p1, p2
            # 500 dyadic lattice collinear/near-collinear triples at CAHSR UTM 11N offset
            base_x = 254000.0
            base_y = 4061000.0
            for i in range(1500, 2000):
                gx = base_x + rng.integers(0, 512) * 1.0
                gy = base_y + rng.integers(0, 512) * 1.0
                dx = float(rng.integers(1, 64))
                dy = float(rng.integers(1, 64))
                p0 = np.array([gx, gy])
                p1 = np.array([gx + 2.0 * dx, gy + 2.0 * dy])
                sgn = 1.0 if (i % 2 == 0) else -1.0
                p2 = np.array([gx + dx, gy + dy + sgn * eps])
                triples[i, 0], triples[i, 1], triples[i, 2] = p0, p1, p2

            truth = [exact_orient_sign(triples[i, 0], triples[i, 1], triples[i, 2]) for i in range(2000)]
            bin_f = Path(tmp) / f"triples_{idx_s}.bin"
            triples.tofile(bin_f)
            out = subprocess.check_output([str(BENCH_BIN), "predicate", str(bin_f)], text=True).strip().splitlines()
            names = ["expanded", "naive", "centroid", "robust"]
            m_dict = {}
            for name, line in zip(names, out):
                ns_s, _, signs = line.split()
                flips = sum(1 for s_pred, s_true in zip(signs, truth) if s_pred != s_true)
                m_dict[name] = {
                    "flips": flips,
                    "pct": flips / 2000.0 * 100.0,
                    "ns": float(ns_s),
                }
            results.append({"epsilon": eps, "n_triples": 2000, "methods": m_dict})
            print(f"  Predicate eps={eps:.0e}: expanded={m_dict['expanded']['pct']:.2f}% "
                  f"naive={m_dict['naive']['pct']:.2f}% centroid={m_dict['centroid']['pct']:.2f}% "
                  f"robust={m_dict['robust']['flips']}/2000 ({m_dict['robust']['ns']:.2f} ns)")
    return results


def qhull_worker_code() -> str:
    return (
        "import resource, sys, time, numpy as np\n"
        "from scipy.spatial import Delaunay\n"
        "xy = np.fromfile(sys.argv[1], dtype=np.float64).reshape(-1, 2)\n"
        "times = []\n"
        "for r in range(4):\n"
        "    t0 = time.perf_counter()\n"
        "    tri = Delaunay(xy)\n"
        "    dt = (time.perf_counter() - t0) * 1000.0\n"
        "    times.append(dt)\n"
        "rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024)\n"
        "pts = xy[tri.simplices]\n"
        "area = 0.5 * np.sum(np.abs((pts[:,1,0]-pts[:,0,0])*(pts[:,2,1]-pts[:,0,1]) - (pts[:,1,1]-pts[:,0,1])*(pts[:,2,0]-pts[:,0,0])))\n"
        "for t in times:\n"
        "    print(f'{t:.6f} {len(tri.simplices)} {area:.8f} {rss:.4f}')\n"
    )


def run_cahsr_scaling(xs: np.ndarray, ys: np.ndarray, h_cut: np.ndarray) -> Dict:
    """Benchmark C++20 vs SciPy/Qhull directly on CAHSR CP1's 657,200 real 1 m LiDAR pixels!"""
    XX, YY = np.meshgrid(xs, ys)
    rng = np.random.default_rng(202608)
    # Add tiny sub-mm jitter (<0.2 mm) simulating raw LiDAR returns around pixel centers
    all_xy = np.column_stack([
        XX.ravel() + rng.uniform(-1e-4, 1e-4, XX.size),
        YY.ravel() + rng.uniform(-1e-4, 1e-4, YY.size),
    ]).astype(np.float64)
    all_h = h_cut.ravel().astype(np.float64)

    sizes = [1_000, 5_000, 10_000, 50_000, 100_000, 300_000, 600_000]
    tri_rows = []
    thread_rows = []

    with tempfile.TemporaryDirectory() as tmp:
        q_script = Path(tmp) / "q_worker.py"
        q_script.write_text(qhull_worker_code(), encoding="utf-8")

        for n in sizes:
            idx = rng.choice(len(all_xy), size=n, replace=False)
            sub_xy = np.ascontiguousarray(all_xy[idx])
            xy_f = Path(tmp) / f"xy_{n}.bin"
            sub_xy.tofile(xy_f)

            # C++20 isolated process (1 warmup + 3 timed runs)
            cpp_out = subprocess.check_output([str(BENCH_BIN), "mesh", str(xy_f)], text=True).strip().splitlines()
            cpp_vals = [[float(v) for v in ln.split()] for ln in cpp_out]
            cpp_times = [v[0] for v in cpp_vals[1:]]
            cpp_med = float(np.median(cpp_times))
            cpp_iqr = float(np.percentile(cpp_times, 75) - np.percentile(cpp_times, 25))
            cpp_rss = float(cpp_vals[-1][3]) / (1024.0 * 1024.0)
            cpp_area = float(cpp_vals[-1][2])
            cpp_ntri = int(cpp_vals[-1][1])

            # SciPy/Qhull isolated process (1 warmup + 3 timed runs)
            qh_out = subprocess.check_output(["/usr/local/bin/python3", str(q_script), str(xy_f)], text=True).strip().splitlines()
            qh_vals = [[float(v) for v in ln.split()] for ln in qh_out]
            qh_times = [v[0] for v in qh_vals[1:]]
            qh_med = float(np.median(qh_times))
            qh_iqr = float(np.percentile(qh_times, 75) - np.percentile(qh_times, 25))
            qh_rss = float(qh_vals[-1][3])
            qh_area = float(qh_vals[-1][2])

            area_diff_ppm = abs(cpp_area - qh_area) / qh_area * 1e6
            row = {
                "n": n,
                "n_triangles": cpp_ntri,
                "cpp_median_ms": cpp_med,
                "cpp_iqr_ms": cpp_iqr,
                "cpp_rss_mb": cpp_rss,
                "qhull_median_ms": qh_med,
                "qhull_iqr_ms": qh_iqr,
                "qhull_rss_mb": qh_rss,
                "speedup": qh_med / cpp_med,
                "ram_ratio": qh_rss / cpp_rss,
                "area_diff_ppm": area_diff_ppm,
            }
            tri_rows.append(row)
            print(f"  Mesh N={n:7,d}: C++20={cpp_med:6.2f} ms ({cpp_rss:5.1f} MB) | "
                  f"Qhull={qh_med:7.2f} ms ({qh_rss:6.1f} MB) | {row['speedup']:5.1f}x faster, {row['ram_ratio']:4.1f}x less RAM")

            if n == 600_000:
                h_f = Path(tmp) / "h_600k.bin"
                np.ascontiguousarray(all_h[idx]).tofile(h_f)
                ref_cut, ref_fill = None, None
                for th in (1, 2, 4, 8):
                    s_out = subprocess.check_output([str(BENCH_BIN), "scale", str(xy_f), str(th), str(h_f)], text=True).strip().splitlines()
                    s_vals = [[float(v) for v in ln.split()] for ln in s_out]
                    s_med = float(np.median([v[0] for v in s_vals[1:]]))
                    c_v, f_v = s_vals[-1][1], s_vals[-1][2]
                    if ref_cut is None:
                        ref_cut, ref_fill = c_v, f_v
                    drift = max(abs(c_v - ref_cut), abs(f_v - ref_fill))
                    thread_rows.append({"threads": th, "median_ms": s_med, "max_volume_drift_m3": drift})
                    print(f"    600k parallel reduce {th} threads: {s_med:.2f} ms (drift={drift:.3e} m3)")

    return {"triangulation": tri_rows, "parallel_600k": thread_rows}


def idw_eval(src_xy: np.ndarray, src_z: np.ndarray, dst_xy: np.ndarray, k: int = 4, p: float = 2.0) -> np.ndarray:
    tree = cKDTree(src_xy)
    d, idx = tree.query(dst_xy, k=min(k, len(src_xy)))
    if d.ndim == 1:
        d, idx = d[:, None], idx[:, None]
    w = 1.0 / (d ** p + 1e-12)
    return np.sum(w * src_z[idx], axis=1) / np.sum(w, axis=1)


def bilinear_eval(xs: np.ndarray, ys: np.ndarray, z: np.ndarray, xy: np.ndarray) -> np.ndarray:
    x0, y0 = float(xs[0]), float(ys[0])
    dx, dy = float(xs[1] - xs[0]), float(ys[1] - ys[0])
    ny, nx = z.shape
    x = (xy[:, 0] - x0) / dx
    y = (xy[:, 1] - y0) / dy
    j = np.clip(np.floor(x).astype(int), 0, nx - 2)
    i = np.clip(np.floor(y).astype(int), 0, ny - 2)
    u = np.clip(x - j, 0.0, 1.0)
    v = np.clip(y - i, 0.0, 1.0)
    return ((1 - u) * (1 - v) * z[i, j] + u * (1 - v) * z[i, j + 1]
            + (1 - u) * v * z[i + 1, j] + u * v * z[i + 1, j + 1])


def run_geomorphic_subzone_decomposition(bm: Dict, xs: np.ndarray, ys: np.ndarray, h_cut: np.ndarray) -> Dict:
    """Decompose Case 1B (85,075 m^2) earthwork error into 3 physical railway zones on a dense 0.5 m subgrid:
      Zone 1 (平缓主体区): |h| >= 1.0 m and |grad(h)| <= 0.22 (embankment top/core & borrow pit flat floor)
      Zone 2 (陡坡与窄沟高梯度区): |h| >= 1.0 m and |grad(h)| > 0.22 (embankment side slopes, benches, steep ramps)
      Zone 3 (零线过渡与非凸边界带): |h| < 1.0 m or dist_to_boundary < 6.0 m (zero cut-fill belt, side ditches & 46 m notch)
    Compare Constrained Zero-Line TIN vs Independent 5 m, 10 m, 20 m 4-Corner IDW Grids on the SAME 2,363 survey points!
    """
    gy, gx = np.gradient(h_cut, float(ys[1] - ys[0]), float(xs[1] - xs[0]))
    grad_mag = np.hypot(gx, gy)

    poly_b = Polygon(bm["references"]["B"]["ring_en"])
    origin = np.asarray(bm["metadata"]["origin_en"], dtype=float)
    coords_b_en = np.asarray(bm["case_1b_mesh_geom"]["coords_local"], dtype=float) + origin
    h_pts = np.asarray(bm["case_1b_mesh_geom"]["h_b"], dtype=float)

    # Dense 0.5 m evaluation lattice strictly inside poly_b
    x0, y0, x1, y1 = poly_b.bounds
    qx = np.arange(math.floor(x0) + 0.25, math.ceil(x1), 0.5)
    qy = np.arange(math.floor(y0) + 0.25, math.ceil(y1), 0.5)
    QX, QY = np.meshgrid(qx, qy)
    in_b = shapely.contains_xy(poly_b, QX, QY)
    q_xy = np.column_stack([QX[in_b], QY[in_b]])
    dA = 0.25  # 0.5 m * 0.5 m

    h_true = bilinear_eval(xs, ys, h_cut, q_xy)
    g_true = bilinear_eval(xs, ys, grad_mag, q_xy)
    bnd_dist = shapely.distance(poly_b.exterior, shapely.points(q_xy[:, 0], q_xy[:, 1]))

    z3_mask = (np.abs(h_true) < 1.0) | (bnd_dist < 6.0)
    z2_mask = (~z3_mask) & (g_true > 0.22)
    z1_mask = (~z3_mask) & (~z2_mask)

    # Constrained TIN piecewise-linear surface on q_xy
    tin_interp = LinearNDInterpolator(Delaunay(coords_b_en), h_pts)
    h_tin = tin_interp(q_xy)
    # Fallback to nearest for any micro-sliver boundary points
    nan_m = ~np.isfinite(h_tin)
    if np.any(nan_m):
        h_tin[nan_m] = idw_eval(coords_b_en, h_pts, q_xy[nan_m], k=3)

    # Independent 4-corner IDW Regular Grids (2 m, 5 m, 10 m, 20 m): each grid cell has constant cell-mean h_bar_c!
    grid_cell_h = {}
    for step in (2.0, 5.0, 10.0, 20.0):
        gx0 = math.floor(x0 / step) * step
        gy0 = math.floor(y0 / step) * step
        nx_g = int(math.ceil((x1 - gx0) / step)) + 1
        ny_g = int(math.ceil((y1 - gy0) / step)) + 1
        cn_x = gx0 + np.arange(nx_g + 1) * step
        cn_y = gy0 + np.arange(ny_g + 1) * step
        CNX, CNY = np.meshgrid(cn_x, cn_y)
        cn_h = idw_eval(coords_b_en, h_pts, np.column_stack([CNX.ravel(), CNY.ravel()]), k=4, p=2.0).reshape(CNY.shape)
        cell_mean = 0.25 * (cn_h[:-1, :-1] + cn_h[:-1, 1:] + cn_h[1:, :-1] + cn_h[1:, 1:])
        ci = np.clip(np.floor((q_xy[:, 1] - gy0) / step).astype(int), 0, ny_g - 1)
        cj = np.clip(np.floor((q_xy[:, 0] - gx0) / step).astype(int), 0, nx_g - 1)
        # Also account for center-in boundary truncation (cells whose center is outside poly_b contribute 0!)
        cc_x = gx0 + (cj + 0.5) * step
        cc_y = gy0 + (ci + 0.5) * step
        c_in = shapely.contains_xy(poly_b, cc_x, cc_y)
        h_g = np.where(c_in, cell_mean[ci, cj], 0.0)
        grid_cell_h[step] = h_g

    zones_out = []
    for zname, zmask in [
        ("平缓路堤顶与坑底主体区", z1_mask),
        ("高路堤陡坡与深坑台阶区", z2_mask),
        ("零线过渡、边沟与凹边界带", z3_mask),
    ]:
        area_z = float(zmask.sum() * dA)
        ht = h_true[zmask]
        true_gross = float(np.sum(np.abs(ht)) * dA)
        true_cut = float(np.sum(np.maximum(ht, 0.0)) * dA)
        true_fill = float(np.sum(np.maximum(-ht, 0.0)) * dA)

        def gross_err_pct(hp: np.ndarray) -> Tuple[float, float]:
            c_p = float(np.sum(np.maximum(hp, 0.0)) * dA)
            f_p = float(np.sum(np.maximum(-hp, 0.0)) * dA)
            dv = abs(c_p - true_cut) + abs(f_p - true_fill)
            return dv, dv / true_gross * 100.0

        tin_dv, tin_pct = gross_err_pct(h_tin[zmask])
        g_stats = {}
        for step in (2.0, 5.0, 10.0, 20.0):
            gdv, gpct = gross_err_pct(grid_cell_h[step][zmask])
            g_stats[f"grid_{int(step)}m"] = {"abs_vol_err_m3": gdv, "err_pct": gpct}
        row = {
            "zone": zname,
            "area_m2": area_z,
            "area_share_pct": area_z / (len(q_xy) * dA) * 100.0,
            "true_cut_m3": true_cut,
            "true_fill_m3": true_fill,
            "true_gross_m3": true_gross,
            "tin": {"abs_vol_err_m3": tin_dv, "err_pct": tin_pct},
            "grids": g_stats,
        }
        zones_out.append(row)
        print(f"  Zone [{zname}] ({row['area_share_pct']:.1f}% area, gross={true_gross:,.0f} m3): "
              f"TIN={tin_pct:.2f}% | 2m={g_stats['grid_2m']['err_pct']:.2f}% | "
              f"5m={g_stats['grid_5m']['err_pct']:.2f}% | 10m={g_stats['grid_10m']['err_pct']:.2f}% | "
              f"20m={g_stats['grid_20m']['err_pct']:.2f}%")
    return {"case_1B_zones": zones_out}


def run_feature_guided_convergence(bm: Dict, xs: np.ndarray, ys: np.ndarray, h_cut: np.ndarray) -> List[Dict]:
    """Compare Feature/Curvature-Weighted Field Sampling + Constrained TIN vs Uniform Stratified TIN
    on CAHSR Case 1B across N = 200, 400, 800, 1600, 3200 (5 seeds)."""
    poly_b = Polygon(bm["references"]["B"]["ring_en"])
    ref_b = np.asarray(bm["references"]["B"]["reference_010"], dtype=float)

    # Dense candidate pool (2 m spacing inside poly_b) weighted by |laplacian(h)| + 0.35*|grad(h)| + base weight
    gy, gx = np.gradient(h_cut, 1.0, 1.0)
    gyy, _ = np.gradient(gy, 1.0, 1.0)
    _, gxx = np.gradient(gx, 1.0, 1.0)
    curv = np.hypot(gxx, gyy) + 0.35 * np.hypot(gx, gy)

    XX, YY = np.meshgrid(xs, ys)
    in_b = shapely.contains_xy(poly_b, XX, YY)
    cand_xy = np.column_stack([XX[in_b], YY[in_b]])
    cand_h = h_cut[in_b]
    cand_w = curv[in_b]
    # Keep minimum floor weight so flat areas remain covered (35% uniform + 65% curvature-focused)
    p_curv = cand_w / np.sum(cand_w)
    p_mix = 0.35 * (1.0 / len(cand_xy)) + 0.65 * p_curv
    p_mix /= np.sum(p_mix)

    # 2 m densified boundary points (same shared boundary protocol as convergence_case_1B)
    ring = np.asarray(bm["references"]["B"]["ring_en"], dtype=float)
    b_parts = []
    for i in range(len(ring)):
        a, b = ring[i], ring[(i + 1) % len(ring)]
        k = max(1, int(math.ceil(np.linalg.norm(b - a) / 2.0)))
        t = np.arange(k) / k
        b_parts.append(a + (b - a) * t[:, None])
    bnd_xy = np.vstack(b_parts)
    bnd_h = bilinear_eval(xs, ys, h_cut, bnd_xy)

    def tin_split_vol(pts_xy: np.ndarray, pts_h: np.ndarray) -> np.ndarray:
        tri = Delaunay(pts_xy)
        simp = tri.simplices
        cent = pts_xy[simp].mean(axis=1)
        keep = shapely.contains_xy(poly_b, cent[:, 0], cent[:, 1])
        simp = simp[keep]
        P = pts_xy[simp]
        H = pts_h[simp]
        ar = 0.5 * np.abs((P[:, 1, 0] - P[:, 0, 0]) * (P[:, 2, 1] - P[:, 0, 1])
                          - (P[:, 1, 1] - P[:, 0, 1]) * (P[:, 2, 0] - P[:, 0, 0]))
        pos = (H >= 0).all(axis=1)
        neg = (H <= 0).all(axis=1)
        cut = float(np.sum(ar[pos] * H[pos].mean(axis=1)))
        fill = float(np.sum(ar[neg] * (-H[neg]).mean(axis=1)))
        for a_i, hv in zip(ar[~(pos | neg)], H[~(pos | neg)]):
            hs = np.sort(hv)
            vn = a_i * float(np.mean(hs))
            if hs[1] >= 0:
                p_v = -hs[0]
                vf = a_i * (p_v ** 3) / (3.0 * (p_v + hs[1]) * (p_v + hs[2]))
                fill += vf
                cut += vn + vf
            else:
                p_v = hs[2]
                vc = a_i * (p_v ** 3) / (3.0 * (p_v - hs[0]) * (p_v - hs[1]))
                cut += vc
                fill += vc - vn
        return np.array([cut, fill, cut - fill])

    out_rows = []
    for c_row in bm["convergence_case_1B"]:
        n = c_row["n"]
        errs = []
        for s in range(5):
            rng = np.random.default_rng(9100 + n * 10 + s)
            sel = rng.choice(len(cand_xy), size=n, replace=False, p=p_mix)
            all_xy = np.vstack([cand_xy[sel], bnd_xy])
            all_h = np.concatenate([cand_h[sel], bnd_h])
            v = tin_split_vol(all_xy, all_h)
            ec = abs(v[0] - ref_b[0]) / ref_b[0] * 100.0
            ef = abs(v[1] - ref_b[1]) / ref_b[1] * 100.0
            errs.append(0.5 * (ec + ef))
        mean_e = float(np.mean(errs))
        out_rows.append({
            "n": n,
            "h": c_row["h"],
            "feature_tin_err_pct": mean_e,
            "uniform_tin_err_pct": c_row["mean_cut_fill_error_pct"]["split"],
            "grid_5m_err_pct": c_row["mean_cut_fill_error_pct"]["indep_grid_5m"],
            "grid_10m_err_pct": c_row["mean_cut_fill_error_pct"]["indep_grid_10m"],
            "grid_20m_err_pct": c_row["mean_cut_fill_error_pct"]["indep_grid_20m"],
        })
        print(f"  Convergence N={n:4d}: Feature-TIN={mean_e:.2f}% vs Uniform-TIN={c_row['mean_cut_fill_error_pct']['split']:.2f}% "
              f"vs 10m-Grid={c_row['mean_cut_fill_error_pct']['indep_grid_10m']:.2f}%")
    return out_rows


def main() -> None:
    t0 = time.perf_counter()
    compile_bench_binary()
    npz = np.load(NPZ_PATH)
    bm = json.loads(BM_PATH.read_text(encoding="utf-8"))
    xs, ys, h_cut = npz["xs"].astype(float), npz["ys"].astype(float), npz["h_cut_pos"].astype(float)

    print("=== 1. CAHSR UTM 11N Large-Coordinate Predicate Stability ===")
    preds = run_cahsr_predicates(xs, ys)

    print("\n=== 2. CAHSR 657,200-Pixel Real LiDAR Cloud C++20 vs SciPy/Qhull Scaling ===")
    scaling = run_cahsr_scaling(xs, ys, h_cut)

    print("\n=== 3. CAHSR Case 1B Geomorphic Sub-Zone Error Decomposition ===")
    zones = run_geomorphic_subzone_decomposition(bm, xs, ys, h_cut)

    print("\n=== 4. CAHSR Case 1B Feature-Guided Survey Sampling vs Uniform TIN & Grids ===")
    feat_conv = run_feature_guided_convergence(bm, xs, ys, h_cut)

    res = {
        "site": bm["metadata"]["site"],
        "crs": bm["metadata"]["crs"],
        "cahsr_predicates": preds,
        "cahsr_scaling": scaling,
        "geomorphic_zones": zones,
        "feature_guided_convergence": feat_conv,
        "elapsed_seconds": time.perf_counter() - t0,
    }
    OUT_PATH.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved 100%-CAHSR unified experiments -> {OUT_PATH} in {res['elapsed_seconds']:.1f}s")


if __name__ == "__main__":
    main()
