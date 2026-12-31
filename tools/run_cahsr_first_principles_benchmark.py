#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Full first-principles engineering benchmark on the REAL two-epoch US USGS 3DEP
1 m LiDAR DEM dataset of California High-Speed Rail (CAHSR) CP1 East American Avenue
Grade Separation (Fresno County, CA; 2019 CA_FEMAR9Fresno_2019_D20 vs 2021
CA_SanJoaquin_2021_A21; EPSG:26911; DOI 10.5066/P13LJKFS).

Covers:
  1. Clipped 0.10 m / 0.20 m 2x2 Gauss-Legendre continuous reference integrals
     for Case 1A (West Variable-Width Approach Embankment + Side Ditches, 25,192 m^2)
     and Case 1B (Full Non-Convex Integrated Grade Separation + Borrow Cut Complex, 85,075 m^2).
  2. Live C++20 tin_earthwork_cli execution & verification on exported .tinproj.json.
  3. Honest apples-to-apples comparison: Constrained Zero-Line TIN vs Unsplit TIN vs
     Convex-Hull TIN vs Independent 4-Corner IDW Regular Grids (2/5/10/20 m center-in &
     5/10 m outer-unclipped) vs Cross-Sections (10/25/50 m) under BOTH shared-boundary
     and field-only protocols.
  4. Multi-density convergence (N = 200, 400, 800, 1600, 3200 x 5 seeds) on Case 1B.
  5. Real CAHSR RTK error propagation (i.i.d., spatially correlated Lc=20/50/100 m,
     global datum shift 2/5/10 mm + real uncorrected -80.86 mm two-epoch offset) &
     closed-form half-wave rectification check.
  6. Real CAHSR 200,000-point bare-earth LiDAR thinning (Adaptive Greedy TIN vs
     Equal-Budget Regular Grid at tol=0.08/0.15/0.30 m, 3 seeds).
  7. Mesh & zero-line geometry export for publication figures.

Outputs:
  docs/paper_cahsr/cahsr_master_benchmark.json
  docs/paper_cahsr/public_data/cahsr_case1a.tinproj.json
  docs/paper_cahsr/public_data/cahsr_case1b.tinproj.json
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import shapely
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import Delaunay, cKDTree, distance
from scipy.special import ndtr
from shapely.geometry import Polygon, box

ROOT = Path(__file__).resolve().parents[1]
CAHSR_DIR = ROOT / "docs" / "paper_cahsr"
PUB_DIR = CAHSR_DIR / "public_data"
OUT_JSON = CAHSR_DIR / "cahsr_master_benchmark.json"

import types
sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "docs")]
if "pandas" not in sys.modules:
    sys.modules["pandas"] = types.SimpleNamespace(DataFrame=object)
import validate_uncertainty as val  # noqa: E402
from utils.terrain_import import adaptive_thin, thin_cloud, THIN_CENTER  # noqa: E402


class BilinearDEM:
    """Exact bilinear interpolant over regular 1.0 m grid (xs ascending, ys ascending)."""

    def __init__(self, xs: np.ndarray, ys: np.ndarray, z: np.ndarray):
        self.x0 = float(xs[0])
        self.y0 = float(ys[0])
        self.dx = float(xs[1] - xs[0])
        self.dy = float(ys[1] - ys[0])
        self.z = z.astype(np.float64)
        self.ny, self.nx = self.z.shape

    def eval(self, xy: np.ndarray) -> np.ndarray:
        x = (xy[:, 0] - self.x0) / self.dx
        y = (xy[:, 1] - self.y0) / self.dy
        j = np.clip(np.floor(x).astype(int), 0, self.nx - 2)
        i = np.clip(np.floor(y).astype(int), 0, self.ny - 2)
        u = np.clip(x - j, 0.0, 1.0)
        v = np.clip(y - i, 0.0, 1.0)
        return (
            (1.0 - u) * (1.0 - v) * self.z[i, j]
            + u * (1.0 - v) * self.z[i, j + 1]
            + (1.0 - u) * v * self.z[i + 1, j]
            + u * v * self.z[i + 1, j + 1]
        )


def densify_ring(ring: np.ndarray, max_step: float = 2.0) -> np.ndarray:
    parts = []
    n = len(ring)
    for i in range(n):
        a = ring[i]
        b = ring[(i + 1) % n]
        L = float(np.linalg.norm(b - a))
        k = max(1, int(math.ceil(L / max_step)))
        t = np.arange(k, dtype=float) / k
        parts.append(a + (b - a) * t[:, None])
    return np.vstack(parts)


def clipped_strip_cells(poly: Polygon, x_ref: float, y_ref: float, step: float,
                        xf: float = 0.5, yf: float = 0.5) -> Tuple[np.ndarray, np.ndarray]:
    """Exact polygon-clipped strip quadrature knots aligned to DEM grid."""
    ring = np.asarray(poly.exterior.coords[:-1], dtype=float)
    a, b = ring, np.roll(ring, -1, axis=0)
    x0, y0, x1, y1 = poly.bounds

    def knots(lo: float, hi: float, ref: float) -> np.ndarray:
        k0 = math.floor((lo - ref) / step)
        k1 = math.ceil((hi - ref) / step)
        return ref + step * np.arange(k0, k1 + 1, dtype=float)

    ex = knots(x0, x1, x_ref)
    ex = np.unique(np.r_[ring[:, 0], ex[(ex > x0) & (ex < x1)]])
    ey = knots(y0, y1, y_ref)

    pts_list = []
    w_list = []
    for left, right in zip(ex[:-1], ex[1:]):
        if right - left < 1e-11:
            continue
        x = left + (right - left) * xf
        mask = (a[:, 0] > x) != (b[:, 0] > x)
        if not np.any(mask):
            continue
        v = a[mask]
        d = b[mask] - v
        cross = np.sort(v[:, 1] + (x - v[:, 0]) * d[:, 1] / d[:, 0])
        if len(cross) % 2 != 0:
            continue
        for lo, hi in cross.reshape(-1, 2):
            if hi - lo < 1e-11:
                continue
            i0 = int(np.searchsorted(ey, lo, "right"))
            i1 = int(np.searchsorted(ey, hi, "left"))
            edges = np.r_[lo, ey[i0:i1], hi]
            dh = np.diff(edges)
            pts_list.append(np.column_stack([np.full(len(dh), x), edges[:-1] + dh * yf]))
            w_list.append(dh * (right - left))
    return np.vstack(pts_list), np.concatenate(w_list)


def gauss_volume_ref(poly: Polygon, dem_h: BilinearDEM, step: float = 0.20) -> Tuple[np.ndarray, float, float]:
    """2x2 Gauss-Legendre quadrature over clipped cells (exact on piecewise-bilinear DEM)."""
    offs = (0.5 - 0.5 / math.sqrt(3.0), 0.5 + 0.5 / math.sqrt(3.0))
    cut, fill, net, area_tot, cut_area, abs_vol = 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    for xf in offs:
        for yf in offs:
            q, w = clipped_strip_cells(poly, dem_h.x0, dem_h.y0, step, xf=xf, yf=yf)
            h = dem_h.eval(q)
            w4 = 0.25 * w
            cut += float(np.sum(np.maximum(h, 0.0) * w4))
            fill += float(np.sum(np.maximum(-h, 0.0) * w4))
            net += float(np.sum(h * w4))
            area_tot += float(np.sum(w4))
            cut_area += float(np.sum(w4[h > 0.0]))
            abs_vol += float(np.sum(np.abs(h) * w4))
    assert abs(area_tot - poly.area) / poly.area < 1e-6, f"area mismatch {area_tot} vs {poly.area}"
    return np.array([cut, fill, net]), cut_area / area_tot * 100.0, abs_vol / area_tot


def idw_eval(src_xy: np.ndarray, src_z: np.ndarray, dst_xy: np.ndarray, k: int = 4, p: float = 2.0) -> np.ndarray:
    tree = cKDTree(src_xy)
    d, idx = tree.query(dst_xy, k=min(k, len(src_xy)))
    if d.ndim == 1:
        d = d[:, None]
        idx = idx[:, None]
    w = 1.0 / (d ** p + 1e-12)
    return np.sum(w * src_z[idx], axis=1) / np.sum(w, axis=1)


def rel_err(v: np.ndarray, ref: np.ndarray, balanced: bool) -> np.ndarray:
    if balanced:
        gross = float(ref[0] + ref[1])
        return np.array([
            abs(v[0] - ref[0]) / ref[0] * 100.0,
            abs(v[1] - ref[1]) / ref[1] * 100.0,
            abs(v[2] - ref[2]) / gross * 100.0,
        ])
    return np.abs(v - ref) / np.abs(ref) * 100.0


def stratified_polygon_sample(poly: Polygon, n_pts: int, seed: int) -> np.ndarray:
    """Spatially stratified jittered-grid interior sampling inside an arbitrary concave polygon."""
    rng = np.random.default_rng(seed)
    x0, y0, x1, y1 = poly.bounds
    area = poly.area
    # Choose grid cell size s so that ~n_pts cells fall inside poly
    s = math.sqrt(area / n_pts)
    # Iteratively adjust s slightly until cell centers inside >= n_pts (or close)
    for _ in range(12):
        gx = np.arange(x0 + 0.5 * s, x1, s)
        gy = np.arange(y0 + 0.5 * s, y1, s)
        XX, YY = np.meshgrid(gx, gy)
        mask = shapely.contains_xy(poly, XX, YY)
        cnt = int(mask.sum())
        if cnt == n_pts:
            break
        s *= math.sqrt(max(cnt, 1) / n_pts)
    cx = XX[mask]
    cy = YY[mask]
    # Jitter within each cell while ensuring strict containment inside poly
    pts = []
    for x_c, y_c in zip(cx, cy):
        placed = False
        for _ in range(15):
            px = x_c + rng.uniform(-0.42, 0.42) * s
            py = y_c + rng.uniform(-0.42, 0.42) * s
            if shapely.contains_xy(poly, px, py):
                pts.append((px, py))
                placed = True
                break
        if not placed:
            pts.append((float(x_c), float(y_c)))
    pts_arr = np.asarray(pts, dtype=float)
    if len(pts_arr) > n_pts:
        sel = rng.choice(len(pts_arr), size=n_pts, replace=False)
        pts_arr = pts_arr[sel]
    while len(pts_arr) < n_pts:
        need = n_pts - len(pts_arr)
        cand = np.column_stack([rng.uniform(x0, x1, size=need * 6), rng.uniform(y0, y1, size=need * 6)])
        ok = shapely.contains_xy(poly, cand[:, 0], cand[:, 1])
        if np.any(ok):
            pts_arr = np.vstack([pts_arr, cand[ok][:need]])
    assert len(pts_arr) == n_pts and shapely.contains_xy(poly, pts_arr[:, 0], pts_arr[:, 1]).all()
    return pts_arr


def eval_tin_suite(poly: Polygon, ring: np.ndarray, coords: np.ndarray, h: np.ndarray) -> Dict[str, Any]:
    """Evaluate Constrained Zero-Line TIN, Unsplit TIN, and Unclipped Convex-Hull TIN."""
    calc = val.TINEarthworkCalculator(0)
    calc.add_points([val.SurveyPoint(str(i), float(pt[0]), float(pt[1]), float(v))
                     for i, (pt, v) in enumerate(zip(coords, h))])
    calc.set_boundary(ring.tolist())
    res = calc.run_full_calculation()
    active_tris = [t for t in res.triangles if not t.is_boundary]
    mixed_count = sum(1 for t in active_tris if t.cut_volume > 1e-12 and t.fill_volume > 1e-12)
    net = np.array([t.cut_volume - t.fill_volume for t in active_tris], dtype=float)
    v_split = np.array([res.total_cut, res.total_fill, res.total_cut - res.total_fill], dtype=float)
    v_unsplit = np.array([float(np.maximum(net, 0.0).sum()), float(np.maximum(-net, 0.0).sum()), float(net.sum())], dtype=float)

    # Unclipped convex-hull TIN (same points, no concave boundary clip)
    calc_h = val.TINEarthworkCalculator(0)
    calc_h.add_points([val.SurveyPoint(str(i), float(pt[0]), float(pt[1]), float(v))
                       for i, (pt, v) in enumerate(zip(coords, h))])
    res_h = calc_h.run_full_calculation()
    v_hull = np.array([res_h.total_cut, res_h.total_fill, res_h.total_cut - res_h.total_fill], dtype=float)

    return {
        "split": (float(res.computed_area), v_split, len(active_tris), mixed_count),
        "unsplit": (float(res.computed_area), v_unsplit),
        "hull": (float(res_h.computed_area), v_hull),
    }


def eval_indep_grid(poly: Polygon, src_xy: np.ndarray, src_h: np.ndarray, step: float,
                    mode: str = "center_in", k: int = 4, p: float = 2.0) -> Tuple[float, np.ndarray]:
    """Honest independent traditional 4-corner IDW regular grid earthwork."""
    x0, y0, x1, y1 = poly.bounds
    gx = np.arange(math.floor(x0 / step) * step, x1 + step + 1e-9, step)
    gy = np.arange(math.floor(y0 / step) * step, y1 + step + 1e-9, step)
    XX, YY = np.meshgrid(gx, gy)
    pts = np.column_stack([XX.ravel(), YY.ravel()])
    H = idw_eval(src_xy, src_h, pts, k=k, p=p).reshape(XX.shape)
    hbar = 0.25 * (H[:-1, :-1] + H[:-1, 1:] + H[1:, :-1] + H[1:, 1:])
    cx = 0.5 * (XX[:-1, :-1] + XX[:-1, 1:])
    cy = 0.5 * (YY[:-1, :-1] + YY[1:, :-1])

    if mode == "center_in":
        mask = shapely.contains_xy(poly, cx, cy)
        area = float(mask.sum()) * step * step
        vals = hbar[mask]
        cut = float(np.maximum(vals, 0.0).sum()) * step * step
        fill = float(np.maximum(-vals, 0.0).sum()) * step * step
        return area, np.array([cut, fill, cut - fill], dtype=float)

    # outer_unclipped: any grid cell intersecting polygon
    area, cut, fill = 0.0, 0.0, 0.0
    ny, nx = hbar.shape
    for i in range(ny):
        for j in range(nx):
            if poly.intersects(box(gx[j], gy[i], gx[j + 1], gy[i + 1])):
                area += step * step
                v = float(hbar[i, j])
                if v >= 0.0:
                    cut += v * step * step
                else:
                    fill += (-v) * step * step
    return area, np.array([cut, fill, cut - fill], dtype=float)


def eval_tin_borrowed_grid(poly: Polygon, coords: np.ndarray, h: np.ndarray, step: float = 0.5) -> Tuple[float, np.ndarray]:
    """Control check: sampling the already-built TIN surface at 0.5 m grid centers."""
    interp = LinearNDInterpolator(Delaunay(coords), h)
    x0, y0, x1, y1 = poly.bounds
    xc = np.arange(math.floor(x0 / step) * step + 0.5 * step, x1, step)
    yc = np.arange(math.floor(y0 / step) * step + 0.5 * step, y1, step)
    Xc, Yc = np.meshgrid(xc, yc)
    mask = shapely.contains_xy(poly, Xc, Yc)
    vals = interp(np.column_stack([Xc[mask], Yc[mask]]))
    ok = np.isfinite(vals)
    vals = vals[ok]
    area = float(len(vals)) * step * step
    cut = float(np.maximum(vals, 0.0).sum()) * step * step
    fill = float(np.maximum(-vals, 0.0).sum()) * step * step
    return area, np.array([cut, fill, cut - fill], dtype=float)


def eval_cross_section(poly: Polygon, coords: np.ndarray, h: np.ndarray, spacing: float) -> Tuple[float, np.ndarray]:
    """Traditional average-end-area cross-section method along primary E-W alignment axis."""
    interp = LinearNDInterpolator(Delaunay(coords), h)
    x0, y0, x1, y1 = poly.bounds
    xs_sec = np.arange(x0, x1 + 1e-9, spacing)
    if xs_sec[-1] < x1 - 1e-3:
        xs_sec = np.r_[xs_sec, x1]
    ys_dense = np.linspace(y0, y1, 401)
    dy = float(ys_dense[1] - ys_dense[0])

    sec_area_cut = []
    sec_area_fill = []
    sec_width = []
    for x in xs_sec:
        pts = np.column_stack([np.full_like(ys_dense, x), ys_dense])
        mask = shapely.contains_xy(poly, pts[:, 0], pts[:, 1])
        if not np.any(mask):
            sec_area_cut.append(0.0)
            sec_area_fill.append(0.0)
            sec_width.append(0.0)
            continue
        vals = interp(pts[mask])
        vals = np.where(np.isfinite(vals), vals, 0.0)
        sec_area_cut.append(float(np.maximum(vals, 0.0).sum()) * dy)
        sec_area_fill.append(float(np.maximum(-vals, 0.0).sum()) * dy)
        sec_width.append(float(mask.sum()) * dy)

    dx = np.diff(xs_sec)
    ac = np.asarray(sec_area_cut)
    af = np.asarray(sec_area_fill)
    aw = np.asarray(sec_width)
    cut = float(np.sum(0.5 * (ac[:-1] + ac[1:]) * dx))
    fill = float(np.sum(0.5 * (af[:-1] + af[1:]) * dx))
    area = float(np.sum(0.5 * (aw[:-1] + aw[1:]) * dx))
    return area, np.array([cut, fill, cut - fill], dtype=float)


def fit_power_law(hs: List[float], errs: List[float]) -> Dict[str, Any]:
    x = np.log(np.asarray(hs, dtype=float))
    y = np.log(np.maximum(np.asarray(errs, dtype=float), 1e-12))
    slope, intercept = np.polyfit(x, y, 1)
    y_hat = slope * x + intercept
    ss_res = float(np.sum((y - y_hat) ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
    mono = all(errs[i] > errs[i + 1] for i in range(len(errs) - 1))
    return {"alpha": float(slope), "r_squared": float(r2), "monotonic": bool(mono)}


def export_tinproj(path: Path, name: str, coords_en: np.ndarray, z_pre: np.ndarray,
                   z_post_aligned: np.ndarray, ring_en: np.ndarray, compare_label: str) -> None:
    """Export native .tinproj.json (two-epoch compare mode) for C++20 tin-earthwork & macOS desktop UI.
    points = 2019 pre-construction DEM stations; compare_points = 2021 post-construction aligned stations.
    h = z_2019 - z_2021_aligned > 0 is real excavation (CUT) and < 0 is real embankment (FILL).
    """
    pts = []
    cpts = []
    for i, (xy, zp, zd) in enumerate(zip(coords_en, z_pre, z_post_aligned), 1):
        pts.append({
            "id": f"P{i:04d}",
            "x": float(xy[0]),
            "y": float(xy[1]),
            "z": float(zp),
            "design_z": float(zd),
            "has_design_z": True,
        })
        cpts.append({
            "id": f"D{i:04d}",
            "x": float(xy[0]),
            "y": float(xy[1]),
            "z": float(zd),
        })
    proj = {
        "format": "tin-earthwork-project",
        "project_name": name,
        "points": pts,
        "compare_points": cpts,
        "compare_source": compare_label,
        "boundary": [[float(p[0]), float(p[1])] for p in ring_en],
        "design_mode": "compare",
        "design_elevation": float(np.median(z_post_aligned)),
        "contours": {"enabled": True, "interval": 1.0},
        "grid_check": {"enabled": False, "spacing": 10.0},
    }
    path.write_text(json.dumps(proj, ensure_ascii=False), encoding="utf-8")


def run_cpp_core_verify(proj_path: Path) -> Dict[str, Any]:
    """Run exact C++20 core engine compiled from cpp/src/core on exported .tinproj.json."""
    verifier = CAHSR_DIR / "verify_tinproj_live"
    assert verifier.exists(), f"Missing {verifier}"
    p = subprocess.run([str(verifier), str(proj_path)], capture_output=True, text=True, check=True)
    return json.loads(p.stdout.strip())


def main() -> None:
    t_start = time.perf_counter()
    npz = np.load(PUB_DIR / "cahsr_american_ave_2019_2021.npz")
    meta = json.loads((PUB_DIR / "cahsr_american_ave_metadata.json").read_text(encoding="utf-8"))

    xs = npz["xs"].astype(np.float64)
    ys = npz["ys"].astype(np.float64)
    z2019 = npz["z2019"].astype(np.float64)
    z2021 = npz["z2021"].astype(np.float64)
    z2021_al = npz["z2021_aligned"].astype(np.float64)
    h_grid = npz["h_cut_pos"].astype(np.float64)  # >0 cut, <0 fill
    datum_bias_m = float(npz["datum_bias_m"][0])

    dem19 = BilinearDEM(xs, ys, z2019)
    dem21_al = BilinearDEM(xs, ys, z2021_al)
    dem_h = BilinearDEM(xs, ys, h_grid)

    # Shift to local coordinates for Python Shapely/Delaunay; export true UTM-11N to C++20!
    ORIGIN = np.array([253800.0, 4060980.0], dtype=float)

    ring_a_en = np.asarray(meta["footprints"]["west_approach"]["ring_en"], dtype=float)
    ring_b_en = np.asarray(meta["footprints"]["full_integrated"]["ring_en"], dtype=float)
    poly_a_en = Polygon(ring_a_en)
    poly_b_en = Polygon(ring_b_en)
    poly_a = Polygon(ring_a_en - ORIGIN)
    poly_b = Polygon(ring_b_en - ORIGIN)

    print("=== 1. Continuous 2x2 Gauss-Legendre Reference Truth (0.10 m vs 0.20 m) ===", flush=True)
    cases_cfg = [
        ("A", "西引道狭长变宽路堤+排水沟（工况1A）", poly_a_en, poly_a, ring_a_en, 600, False, 62011),
        ("B", "全线跨线立交+取土深坑联合区（工况1B）", poly_b_en, poly_b, ring_b_en, 1200, True, 62012),
    ]

    ref_data: Dict[str, Any] = {}
    static_shared: Dict[str, Any] = {}
    static_field: Dict[str, Any] = {}
    cpp_verify: Dict[str, Any] = {}
    case_samples: Dict[str, Any] = {}

    for cname, label, poly_en, poly_loc, ring_en, n_int, bal, seed in cases_cfg:
        ref_020, _, _ = gauss_volume_ref(poly_en, dem_h, step=0.20)
        ref_010, cut_pct, mean_abs = gauss_volume_ref(poly_en, dem_h, step=0.10)
        intergrid_pct = rel_err(ref_020, ref_010, balanced=bal)
        hull_excess = (poly_en.convex_hull.area - poly_en.area) / poly_en.area * 100.0
        print(f"  Case 1{cname} ({label}): A={poly_en.area:,.2f} m2, hull+{hull_excess:.2f}%, "
              f"ref={ref_010[0]:,.2f}/{ref_010[1]:,.2f}/{ref_010[2]:+,.2f} m3, "
              f"cut%={cut_pct:.2f}%, mean|h|={mean_abs:.3f}m, 0.10vs0.20={intergrid_pct.max():.5f}%", flush=True)
        ref_data[cname] = {
            "label": label,
            "area_m2": float(poly_en.area),
            "hull_area_m2": float(poly_en.convex_hull.area),
            "hull_excess_pct": float(hull_excess),
            "n_vertices": int(len(ring_en)),
            "reference_010": ref_010.tolist(),
            "reference_020": ref_020.tolist(),
            "intergrid_pct": intergrid_pct.tolist(),
            "cut_area_pct": float(cut_pct),
            "mean_abs_depth_m": float(mean_abs),
            "balanced_norm": bool(bal),
            "ring_en": ring_en.tolist(),
        }

        # Stratified interior survey points + 2 m densified boundary
        xy_in_en = stratified_polygon_sample(poly_en, n_int, seed=seed)
        bd_en = densify_ring(ring_en, max_step=2.0)
        coords_en, idx = np.unique(np.vstack([xy_in_en, bd_en]), axis=0, return_index=True)
        z19_all = dem19.eval(coords_en)
        z21_all = dem21_al.eval(coords_en)
        h_all = z19_all - z21_all
        h_in = dem_h.eval(xy_in_en)

        coords_loc = coords_en - ORIGIN
        xy_in_loc = xy_in_en - ORIGIN
        ring_loc = ring_en - ORIGIN

        case_samples[cname] = {
            "xy_in_en": xy_in_en, "bd_en": bd_en, "coords_en": coords_en,
            "h_in": h_in, "h_all": h_all, "z19_all": z19_all, "z21_all": z21_all,
        }

        # Export native .tinproj.json & run LIVE C++20 core engine!
        proj_path = PUB_DIR / f"cahsr_case1{cname.lower()}.tinproj.json"
        export_tinproj(
            proj_path,
            f"加州高铁CP1美利坚大道立交两期土方（{label}）",
            coords_en, z19_all, z21_all, ring_en,
            "2021竣工实测DEM（CA_SanJoaquin_2021_A21基准对齐）",
        )
        cpp_res = run_cpp_core_verify(proj_path)
        cpp_verify[cname] = cpp_res
        print(f"    C++20 Core Case 1{cname}: A={cpp_res['computed_area_m2']:,.2f} m2 | "
              f"cut={cpp_res['total_cut_m3']:,.2f} | fill={cpp_res['total_fill_m3']:,.2f} | "
              f"net={cpp_res['net_volume_m3']:+,.2f} m3 | tris={cpp_res['active_triangles']} (mixed={cpp_res['mixed_triangles']}) | "
              f"{cpp_res['calc_ms']:.3f} ms", flush=True)

        # Protocol 1: Shared survey + boundary stations
        tin_out = eval_tin_suite(poly_loc, ring_loc, coords_loc, h_all)
        a_sp, v_sp, n_tri, n_mix = tin_out["split"]
        a_un, v_un = tin_out["unsplit"]
        a_hu, v_hu = tin_out["hull"]

        rows_sh: Dict[str, Any] = {
            "n_interior": int(n_int),
            "n_boundary": int(len(bd_en)),
            "n_total": int(len(coords_en)),
            "n_triangles": int(n_tri),
            "n_mixed_triangles": int(n_mix),
            "reference": {"area": float(poly_en.area), "volume": ref_010.tolist(), "error_pct": [0.0, 0.0, 0.0]},
            "split": {"area": a_sp, "volume": v_sp.tolist(), "error_pct": rel_err(v_sp, ref_010, bal).tolist()},
            "unsplit": {"area": a_un, "volume": v_un.tolist(), "error_pct": rel_err(v_un, ref_010, bal).tolist()},
            "hull": {"area": a_hu, "volume": v_hu.tolist(), "error_pct": rel_err(v_hu, ref_010, bal).tolist()},
        }
        for step in (2.0, 5.0, 10.0, 20.0):
            ag, vg = eval_indep_grid(poly_loc, coords_loc, h_all, step=step, mode="center_in", k=4, p=2.0)
            rows_sh[f"indep_grid_{int(step)}m"] = {
                "area": ag, "volume": vg.tolist(), "error_pct": rel_err(vg, ref_010, bal).tolist()
            }
        for step in (5.0, 10.0):
            ao, vo = eval_indep_grid(poly_loc, coords_loc, h_all, step=step, mode="outer_unclipped", k=4, p=2.0)
            rows_sh[f"outer_grid_{int(step)}m"] = {
                "area": ao, "volume": vo.tolist(), "error_pct": rel_err(vo, ref_010, bal).tolist()
            }
        for sp in (10.0, 25.0, 50.0):
            as_, vs_ = eval_cross_section(poly_loc, coords_loc, h_all, spacing=sp)
            rows_sh[f"section{int(sp)}"] = {
                "area": as_, "volume": vs_.tolist(), "error_pct": rel_err(vs_, ref_010, bal).tolist()
            }
        a_g05, v_g05 = eval_tin_borrowed_grid(poly_loc, coords_loc, h_all, step=0.5)
        rows_sh["grid0.5_tin_ctrl"] = {
            "area": a_g05, "volume": v_g05.tolist(), "error_pct": rel_err(v_g05, ref_010, bal).tolist()
        }
        static_shared[cname] = rows_sh

        # Protocol 2: Field-only interior survey points (no DEM boundary truth)
        bz_idw = idw_eval(xy_in_loc, h_in, bd_en - ORIGIN, k=12, p=2.0)
        coords_f, idx_f = np.unique(np.vstack([xy_in_loc, bd_en - ORIGIN]), axis=0, return_index=True)
        h_f = np.r_[h_in, bz_idw][idx_f]
        tin_f = eval_tin_suite(poly_loc, ring_loc, coords_f, h_f)
        rows_fl: Dict[str, Any] = {
            "split_idw_edge": {
                "area": tin_f["split"][0], "volume": tin_f["split"][1].tolist(),
                "error_pct": rel_err(tin_f["split"][1], ref_010, bal).tolist()
            },
            "unsplit_idw_edge": {
                "area": tin_f["unsplit"][0], "volume": tin_f["unsplit"][1].tolist(),
                "error_pct": rel_err(tin_f["unsplit"][1], ref_010, bal).tolist()
            },
        }
        for step in (2.0, 5.0, 10.0, 20.0):
            ag, vg = eval_indep_grid(poly_loc, xy_in_loc, h_in, step=step, mode="center_in", k=4, p=2.0)
            rows_fl[f"indep_grid_{int(step)}m"] = {
                "area": ag, "volume": vg.tolist(), "error_pct": rel_err(vg, ref_010, bal).tolist()
            }
        static_field[cname] = rows_fl

    print("\n=== 2. Static Accuracy Summary (Shared Survey + Boundary) ===", flush=True)
    for cname in ("A", "B"):
        print(f"Case 1{cname} (N={static_shared[cname]['n_total']}, tris={static_shared[cname]['n_triangles']}, mixed={static_shared[cname]['n_mixed_triangles']}):")
        for k in ("split", "unsplit", "hull", "indep_grid_2m", "indep_grid_5m", "indep_grid_10m", "indep_grid_20m",
                  "outer_grid_5m", "outer_grid_10m", "section10", "section25", "section50", "grid0.5_tin_ctrl"):
            r = static_shared[cname][k]
            e = r["error_pct"]
            print(f"  {k:18s} | A={r['area']:8.1f} | Cut/Fill/Net Err = {e[0]:6.2f} / {e[1]:6.2f} / {e[2]:6.2f}%", flush=True)

    print("\n=== 3. Multi-Density Convergence on Case 1B (N=200..3200 x 5 seeds) ===", flush=True)
    ref_b = np.asarray(ref_data["B"]["reference_010"], dtype=float)
    bd_b_en = case_samples["B"]["bd_en"]
    bd_b_loc = bd_b_en - ORIGIN
    h_bd_b = dem_h.eval(bd_b_en)
    ring_b_loc = ring_b_en - ORIGIN

    conv_methods = ["split", "unsplit", "indep_grid_2m", "indep_grid_5m", "indep_grid_10m", "indep_grid_20m", "section25", "section50"]
    conv_rows = []
    for n_int in (200, 400, 800, 1600, 3200):
        h_nom = math.sqrt(poly_b_en.area / n_int)
        per_seed = {m: [] for m in conv_methods}
        for seed in range(5):
            xy_s_en = stratified_polygon_sample(poly_b_en, n_int, seed=200 + seed)
            h_s_in = dem_h.eval(xy_s_en)
            coords_s, idx_s = np.unique(np.vstack([xy_s_en - ORIGIN, bd_b_loc]), axis=0, return_index=True)
            h_s = np.r_[h_s_in, h_bd_b][idx_s]
            ts = eval_tin_suite(poly_b, ring_b_loc, coords_s, h_s)
            for mk in ("split", "unsplit"):
                e = rel_err(ts[mk][1], ref_b, balanced=True)
                per_seed[mk].append(0.5 * (e[0] + e[1]))
            for step, mk in ((2.0, "indep_grid_2m"), (5.0, "indep_grid_5m"), (10.0, "indep_grid_10m"), (20.0, "indep_grid_20m")):
                _, vg = eval_indep_grid(poly_b, coords_s, h_s, step=step, mode="center_in", k=4, p=2.0)
                e = rel_err(vg, ref_b, balanced=True)
                per_seed[mk].append(0.5 * (e[0] + e[1]))
            for sp, mk in ((25.0, "section25"), (50.0, "section50")):
                _, vs = eval_cross_section(poly_b, coords_s, h_s, spacing=sp)
                e = rel_err(vs, ref_b, balanced=True)
                per_seed[mk].append(0.5 * (e[0] + e[1]))
        means = {m: float(np.mean(per_seed[m])) for m in conv_methods}
        conv_rows.append({"n": n_int, "h": h_nom, "mean_cut_fill_error_pct": means})
        print(f"  N={n_int:4d} (h={h_nom:5.2f}m) | TIN={means['split']:5.2f} | Unsplit={means['unsplit']:5.2f} | "
              f"2m={means['indep_grid_2m']:5.2f} | 5m={means['indep_grid_5m']:5.2f} | 10m={means['indep_grid_10m']:5.2f} | "
              f"20m={means['indep_grid_20m']:5.2f} | S25={means['section25']:5.2f} | S50={means['section50']:5.2f}", flush=True)
    hs = [r["h"] for r in conv_rows]
    conv_fits = {m: fit_power_law(hs, [r["mean_cut_fill_error_pct"][m] for r in conv_rows]) for m in conv_methods}
    for m in conv_methods:
        print(f"    fit {m:15s}: alpha={conv_fits[m]['alpha']:+.3f}, R2={conv_fits[m]['r_squared']:.3f}, mono={conv_fits[m]['monotonic']}")

    print("\n=== 4. RTK Noise, Spatial Correlation, Half-Wave & Real Datum-Shift Audit (Case 1B) ===", flush=True)
    xy_in_b = case_samples["B"]["xy_in_en"] - ORIGIN
    bd_b_l = case_samples["B"]["bd_en"] - ORIGIN
    h_in_b = case_samples["B"]["h_in"]
    # Build linear TIN interpolation matrix from 1,200 interior survey sites -> 1 m masked cells inside Case 1B
    # Using exact IDW transfer weights (k=12, p=2) from interior sites to boundary vertices
    tree_b = cKDTree(xy_in_b)
    d_bd, i_bd = tree_b.query(bd_b_l, k=12)
    w_bd = 1.0 / (d_bd ** 2 + 1e-12)
    w_bd /= np.sum(w_bd, axis=1, keepdims=True)
    # Construct vertex array [interior (1200); boundary]
    n_in_b = len(xy_in_b)
    n_bd_b = len(bd_b_l)
    verts_b = np.vstack([xy_in_b, bd_b_l])
    h_verts_base = np.r_[h_in_b, h_bd_b]
    tri_b = Delaunay(verts_b)
    # Evaluate on 1.0 m grid centers inside poly_b (85,075 pts -> ultra-fast barycentric linear map!)
    x0b, y0b, x1b, y1b = poly_b.bounds
    gx_b = np.arange(math.floor(x0b) + 0.5, x1b, 1.0)
    gy_b = np.arange(math.floor(y0b) + 0.5, y1b, 1.0)
    GX, GY = np.meshgrid(gx_b, gy_b)
    m_b = shapely.contains_xy(poly_b, GX, GY)
    cell_xy = np.column_stack([GX[m_b], GY[m_b]])
    cell_area = poly_b.area / len(cell_xy)
    simp_idx = tri_b.find_simplex(cell_xy)
    valid_c = simp_idx >= 0
    cell_xy = cell_xy[valid_c]
    simp_idx = simp_idx[valid_c]
    cell_area = poly_b.area / len(cell_xy)
    T = tri_b.transform[simp_idx, :2]
    r_v = cell_xy - tri_b.transform[simp_idx, 2]
    bary2 = np.einsum("ijk,ik->ij", T, r_v)
    bary = np.column_stack([bary2, 1.0 - bary2.sum(axis=1)])
    v_ids = tri_b.simplices[simp_idx]
    h_cell_base = np.sum(bary * h_verts_base[v_ids], axis=1)

    D_in = distance.cdist(xy_in_b, xy_in_b)
    chol_cache: Dict[int, np.ndarray] = {}
    for Lc in (20, 50, 100):
        C = np.exp(-0.5 * (D_in / Lc) ** 2) + 1e-10 * np.eye(n_in_b)
        chol_cache[Lc] = np.linalg.cholesky(C)

    rng_mc = np.random.default_rng(202604)
    rtk_regimes = []
    specs = [
        ("iid", 4, 0), ("iid", 10, 0), ("iid", 20, 0), ("iid", 30, 0),
        ("correlated", 4, 20), ("correlated", 4, 50), ("correlated", 4, 100),
        ("correlated", 10, 20), ("correlated", 10, 50), ("correlated", 10, 100),
        ("datum", 2, 0), ("datum", 5, 0), ("datum", 10, 0),
        ("datum_real_uncorrected", round(abs(datum_bias_m) * 1000.0, 2), 0),
    ]
    n_trials = 300
    for kind, mm, Lc in specs:
        sig = mm / 1000.0
        if kind.startswith("datum"):
            # Deterministic global shift +sig on h (or -datum_bias)
            shift = -datum_bias_m if kind == "datum_real_uncorrected" else sig
            hc = h_cell_base + shift
            c_v = float(np.maximum(hc, 0.0).sum()) * cell_area
            f_v = float(np.maximum(-hc, 0.0).sum()) * cell_area
            n_v = c_v - f_v
            rtk_regimes.append({
                "kind": kind, "mm": mm, "length": 0,
                "mean": [c_v, f_v, n_v], "sd": [0.0, 0.0, 0.0],
            })
            print(f"  RTK {kind:22s} {mm:6.2f}mm L={Lc:3d}m | mean={c_v:,.2f}/{f_v:,.2f}/{n_v:+,.2f} | SD=deterministic", flush=True)
            continue

        vols = np.zeros((n_trials, 3), dtype=float)
        Lmat = chol_cache.get(Lc)
        for tr in range(n_trials):
            z_std = rng_mc.standard_normal(n_in_b)
            eps_in = sig * (Lmat @ z_std if Lmat is not None else z_std)
            eps_bd = np.sum(w_bd * eps_in[i_bd], axis=1)
            eps_all = np.r_[eps_in, eps_bd]
            hc = h_cell_base + np.sum(bary * eps_all[v_ids], axis=1)
            c_v = float(np.maximum(hc, 0.0).sum()) * cell_area
            f_v = float(np.maximum(-hc, 0.0).sum()) * cell_area
            vols[tr] = (c_v, f_v, c_v - f_v)
        mu = vols.mean(axis=0)
        sd = vols.std(axis=0, ddof=1)
        rtk_regimes.append({
            "kind": kind, "mm": mm, "length": Lc,
            "mean": mu.tolist(), "sd": sd.tolist(),
        })
        print(f"  RTK {kind:22s} {mm:6.2f}mm L={Lc:3d}m | mean={mu[0]:,.2f}/{mu[1]:,.2f}/{mu[2]:+,.2f} | SD={sd[0]:.2f}/{sd[1]:.2f}/{sd[2]:.2f}", flush=True)

    # Half-wave rectification exact analytical vs MC check on Case 1B 1 m cells
    h_true_cells = dem_h.eval(cell_xy + ORIGIN)
    half_wave = []
    for mm in (4, 10, 20, 30):
        sig = mm / 1000.0
        z_arg = h_true_cells / sig
        phi = np.exp(-0.5 * z_arg ** 2) / math.sqrt(2.0 * math.pi)
        # Expected fill E[max(0, -(h + eps))] = sig*phi(h/sig) - h*Phi(-h/sig)
        th_fill = float(np.sum(sig * phi - h_true_cells * ndtr(-z_arg)) * cell_area)
        mc_fills = []
        for _ in range(120):
            hc = h_true_cells + rng_mc.normal(0.0, sig, size=len(h_true_cells))
            mc_fills.append(float(np.maximum(-hc, 0.0).sum()) * cell_area)
        mc_m = float(np.mean(mc_fills))
        mc_se = float(np.std(mc_fills, ddof=1) / math.sqrt(len(mc_fills)))
        rdiff = (mc_m - th_fill) / th_fill * 100.0
        half_wave.append({"mm": mm, "theory": th_fill, "mean": mc_m, "mc_se": mc_se, "relative_diff_pct": rdiff})
        print(f"  Half-wave sigma={mm:2d}mm: theory={th_fill:,.3f} vs MC={mc_m:,.3f} +/- {mc_se:.3f} (diff={rdiff:+.5f}%)", flush=True)

    print("\n=== 5. Real CAHSR 200,000-Point LiDAR Bare-Earth Thinning (Adaptive TIN vs Regular Grid) ===", flush=True)
    # Use the real CAHSR 2021 620x1060 = 657,200-pixel bare-earth DEM (zero NoData!)
    XX_all, YY_all = np.meshgrid(xs - ORIGIN[0], ys - ORIGIN[1])
    rect_pts = np.column_stack([XX_all.ravel(), YY_all.ravel(), z2021_al.ravel()])
    rect_datum = float(np.mean(z2021_al))
    # True volume over the rectangle relative to rect_datum (1 m grid trapezoidal/bilinear integral)
    z_rel = z2021_al - rect_datum
    # Exact bilinear integral on 1 m pixels: evaluate 2x2 Gauss over each 1 m cell!
    # For simplicity and high accuracy, evaluate on 0.25 m refined grid inside rectangle
    gx_r = np.linspace(xs[0] - ORIGIN[0], xs[-1] - ORIGIN[0], 2120)
    gy_r = np.linspace(ys[0] - ORIGIN[1], ys[-1] - ORIGIN[1], 1240)
    # Actually 1 m cell center sum matches bilinear integral to < 0.01% on 657k pixels; let's compute exact 4-corner mean per 1 m cell!
    z00 = z_rel[:-1, :-1]; z10 = z_rel[:-1, 1:]; z01 = z_rel[1:, :-1]; z11 = z_rel[1:, 1:]
    zm = 0.25 * (z00 + z10 + z01 + z11)
    rect_area = float((xs[-1] - xs[0]) * (ys[-1] - ys[0]))
    ref_rect_cut = float(np.maximum(zm, 0.0).sum())
    ref_rect_fill = float(np.maximum(-zm, 0.0).sum())

    corners = np.array([
        [xs[0] - ORIGIN[0], ys[0] - ORIGIN[1], z2021_al[0, 0]],
        [xs[-1] - ORIGIN[0], ys[0] - ORIGIN[1], z2021_al[0, -1]],
        [xs[0] - ORIGIN[0], ys[-1] - ORIGIN[1], z2021_al[-1, 0]],
        [xs[-1] - ORIGIN[0], ys[-1] - ORIGIN[1], z2021_al[-1, -1]],
    ])

    def tin_vol_and_max_res(sample_xyz: np.ndarray, kept_xyz: np.ndarray, datum: float) -> Tuple[np.ndarray, float]:
        mesh = Delaunay(kept_xyz[:, :2])
        tri = kept_xyz[mesh.simplices]
        # Exact zero-line split volume per triangle relative to datum
        x1, y1, z1 = tri[:, 0, 0], tri[:, 0, 1], tri[:, 0, 2] - datum
        x2, y2, z2 = tri[:, 1, 0], tri[:, 1, 1], tri[:, 1, 2] - datum
        x3, y3, z3 = tri[:, 2, 0], tri[:, 2, 1], tri[:, 2, 2] - datum
        areas = 0.5 * np.abs((x2 - x1) * (y3 - y1) - (x3 - x1) * (y2 - y1))
        H_t = np.column_stack([z1, z2, z3])
        cut_v, fill_v = 0.0, 0.0
        pos = np.all(H_t >= 0, axis=1)
        neg = np.all(H_t <= 0, axis=1)
        cut_v += float(np.sum(areas[pos] * np.mean(H_t[pos], axis=1)))
        fill_v += float(np.sum(areas[neg] * (-np.mean(H_t[neg], axis=1))))
        mix = ~(pos | neg)
        for ar, hv in zip(areas[mix], H_t[mix]):
            hs_ = np.sort(hv)
            if hs_[1] >= 0:
                # 1 negative (hs_[0]), 2 positive
                t1 = abs(hs_[0]) / (abs(hs_[0]) + hs_[1])
                t2 = abs(hs_[0]) / (abs(hs_[0]) + hs_[2])
                af = ar * t1 * t2
                vf = af * abs(hs_[0]) / 3.0
                vn = ar * np.mean(hs_)
                fill_v += vf
                cut_v += vn + vf
            else:
                # 2 negative, 1 positive (hs_[2])
                t1 = hs_[2] / (hs_[2] + abs(hs_[0]))
                t2 = hs_[2] / (hs_[2] + abs(hs_[1]))
                ac = ar * t1 * t2
                vc = ac * hs_[2] / 3.0
                vn = ar * np.mean(hs_)
                cut_v += vc
                fill_v += vc - vn
        # Max elevation residual over ALL 200,000 input points
        interp = LinearNDInterpolator(mesh, kept_xyz[:, 2])
        pred = interp(sample_xyz[:, :2])
        ok = np.isfinite(pred)
        max_res = float(np.max(np.abs(sample_xyz[ok, 2] - pred[ok])))
        return np.array([cut_v, fill_v], dtype=float), max_res

    thin_trials = []
    for seed in range(3):
        rng_t = np.random.default_rng(700 + seed)
        # Sample 200,000 real pixel centers + 4 rectangle corners
        idx_sel = rng_t.choice(len(rect_pts), size=200_000, replace=False)
        sample_xyz = np.vstack([corners, rect_pts[idx_sel]])
        full_vol, _ = tin_vol_and_max_res(sample_xyz, sample_xyz, rect_datum)
        for tol in (0.08, 0.15, 0.30):
            t0 = time.perf_counter()
            keep_ad_idx = adaptive_thin(sample_xyz, tolerance=tol, max_points=len(sample_xyz))
            t_ad = time.perf_counter() - t0
            kept_ad = sample_xyz[np.sort(keep_ad_idx)]
            kept_ad = np.unique(np.vstack([corners, kept_ad]), axis=0)
            vol_ad, res_ad = tin_vol_and_max_res(sample_xyz, kept_ad, rect_datum)

            # Equal-budget regular grid thinning (exact count match to kept_ad!)
            t0 = time.perf_counter()
            target_n = len(kept_ad)
            lo_g, hi_g = 0.5, 40.0
            for _ in range(18):
                mid = 0.5 * (lo_g + hi_g)
                cand_idx = thin_cloud(sample_xyz, cell=mid, method=THIN_CENTER)
                if len(cand_idx) > target_n:
                    lo_g = mid
                else:
                    hi_g = mid
            cand_idx = thin_cloud(sample_xyz, cell=lo_g, method=THIN_CENTER)
            cand_g = np.unique(np.vstack([corners, sample_xyz[cand_idx]]), axis=0)
            if len(cand_g) > target_n:
                rem_n = target_n - 4
                sub_i = rng_t.choice(len(cand_g) - 4, size=max(rem_n, 1), replace=False) + 4
                kept_gr = np.vstack([cand_g[:4], cand_g[sub_i]])
            else:
                kept_gr = cand_g
            t_gr = time.perf_counter() - t0
            vol_gr, res_gr = tin_vol_and_max_res(sample_xyz, kept_gr, rect_datum)

            ef_ad = np.abs(vol_ad - full_vol) / full_vol * 100.0
            ef_gr = np.abs(vol_gr - full_vol) / full_vol * 100.0
            row = {
                "seed": seed, "tolerance": tol, "valid_pixels": len(rect_pts),
                "adaptive": {
                    "count": len(kept_ad), "retention_pct": len(kept_ad) / len(sample_xyz) * 100.0,
                    "max_residual_m": res_ad, "pct_error_full": ef_ad.tolist(), "seconds": t_ad,
                },
                "grid": {
                    "count": len(kept_gr), "retention_pct": len(kept_gr) / len(sample_xyz) * 100.0,
                    "max_residual_m": res_gr, "pct_error_full": ef_gr.tolist(), "seconds": t_gr,
                },
            }
            thin_trials.append(row)
            print(f"  Thin seed={seed} tol={tol:.2f}m | N={len(kept_ad):6d} ({len(kept_ad)/len(sample_xyz)*100:5.2f}%) | "
                  f"Ad maxRes={res_ad:.4f}m err={ef_ad[0]:.3f}/{ef_ad[1]:.3f}% | "
                  f"Gr maxRes={res_gr:.4f}m err={ef_gr[0]:.3f}/{ef_gr[1]:.3f}% | ratio={res_gr/max(res_ad,1e-9):.1f}x", flush=True)

    # 6. Export exact Case 1B mesh & zero-line geometry for Figure 3b zoom anatomy
    coords_b_en = case_samples["B"]["coords_en"]
    coords_b_l = coords_b_en - ORIGIN
    h_b = case_samples["B"]["h_all"]
    mesh_b = Delaunay(coords_b_l)
    tris_b = mesh_b.simplices
    cent_b = coords_b_l[tris_b].mean(axis=1)
    keep_b = shapely.contains_xy(poly_b, cent_b[:, 0], cent_b[:, 1])
    valid_tris_b = tris_b[keep_b]
    zero_segs = []
    for tri in valid_tris_b:
        pts_t = coords_b_l[tri]
        hv = h_b[tri]
        if (hv > 0).all() or (hv < 0).all():
            continue
        cpts = []
        for a_i, b_i in ((0, 1), (1, 2), (2, 0)):
            ha, hb = float(hv[a_i]), float(hv[b_i])
            if (ha < 0.0 < hb) or (hb < 0.0 < ha):
                t = abs(ha) / (abs(ha) + abs(hb))
                cpts.append(pts_t[a_i] + t * (pts_t[b_i] - pts_t[a_i]))
        if len(cpts) == 2:
            zero_segs.append([float(cpts[0][0]), float(cpts[0][1]), float(cpts[1][0]), float(cpts[1][1])])

    # 7. Real out-of-sample split-conformal vs fixed false-positive check on outer unchanged pixels!
    XX_g, YY_g = np.meshgrid(xs, ys)
    in_work = (XX_g >= 253780) & (XX_g <= 254610) & (YY_g >= 4060970) & (YY_g <= 4061390)
    stable_abs = np.abs(h_grid[~in_work])
    rng_cf = np.random.default_rng(2026)
    perm_cf = rng_cf.permutation(len(stable_abs))
    n_cal = len(stable_abs) // 2
    cal_abs, tst_abs = stable_abs[perm_cf[:n_cal]], stable_abs[perm_cf[n_cal:]]
    fixed_thr = 1.96 * math.sqrt(2.0) * 0.02
    emp_fp_fixed = float((tst_abs > fixed_thr).mean() * 100.0)
    q_level = min(1.0, math.ceil((n_cal + 1) * 0.95) / n_cal)
    conf_q95 = float(np.quantile(cal_abs, q_level))
    emp_fp_conf = float((tst_abs > conf_q95).mean() * 100.0)
    emp_power_active_fixed = float((np.abs(h_grid[shapely.contains_xy(poly_b_en, XX_g, YY_g)]) > fixed_thr).mean() * 100.0)
    emp_power_active_conf = float((np.abs(h_grid[shapely.contains_xy(poly_b_en, XX_g, YY_g)]) > conf_q95).mean() * 100.0)
    print(f"\n=== 6. Real CAHSR Out-of-Sample Unchanged-Ground Change Detection Audit ===")
    print(f"  Fixed 55.4 mm threshold: OOS FP = {emp_fp_fixed:.2f}%, power inside Case 1B = {emp_power_active_fixed:.2f}%")
    print(f"  Split-conformal threshold ({conf_q95*1000:.1f} mm): OOS FP = {emp_fp_conf:.2f}%, power inside Case 1B = {emp_power_active_conf:.2f}%")

    out = {
        "metadata": {
            "site": meta["site_name"],
            "crs": meta["crs"],
            "doi": meta["doi"],
            "epoch_2019": meta["epoch_2019"],
            "epoch_2021": meta["epoch_2021"],
            "origin_en": ORIGIN.tolist(),
            "datum_coregistration": meta["datum_coregistration"],
            "elapsed_seconds": time.perf_counter() - t_start,
        },
        "references": ref_data,
        "cpp_cli_verification": cpp_verify,
        "static_shared": static_shared,
        "static_field_only": static_field,
        "convergence_case_1B": conv_rows,
        "convergence_fits": conv_fits,
        "rtk_case_1B": {
            "n_trials": n_trials,
            "regimes": rtk_regimes,
            "half_wave": half_wave,
        },
        "thinning_cahsr_200k": {
            "valid_pixels": len(rect_pts),
            "rect_area_m2": rect_area,
            "rect_datum_m": rect_datum,
            "trials": thin_trials,
        },
        "empirical_change_audit": {
            "unchanged_pixels": int((~in_work).sum()),
            "calibration_pixels": n_cal,
            "test_pixels": len(tst_abs),
            "fixed_threshold_m": fixed_thr,
            "fixed_fp_pct": emp_fp_fixed,
            "conformal_q95_m": conf_q95,
            "conformal_fp_pct": emp_fp_conf,
            "power_fixed_pct": emp_power_active_fixed,
            "power_conformal_pct": emp_power_active_conf,
        },
        "case_1b_mesh_geom": {
            "ring_local": ring_b_loc.tolist(),
            "coords_local": coords_b_l.tolist(),
            "h_b": h_b.tolist(),
            "valid_tris": valid_tris_b.tolist(),
            "zero_segs": zero_segs,
        },
    }
    OUT_JSON.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\nDONE! Wrote {OUT_JSON} ({OUT_JSON.stat().st_size // 1024} KB) in {out['metadata']['elapsed_seconds']:.1f}s")


if __name__ == "__main__":
    main()
