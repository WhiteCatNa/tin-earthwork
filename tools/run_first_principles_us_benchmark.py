#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Run and archive an honest, apples-to-apples first-principles benchmark comparing
tin-earthwork Constrained Zero-Line TIN against real independent traditional regular
grid earthwork methods (2/5/10/20 m 4-corner IDW average + unclipped outer grid) and
TIN-borrowed grid control on the public US USGS 3DEP 1 m Cajon Pass LiDAR DEM.

Outputs: docs/paper_aes/first_principles_us_benchmark.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import shapely
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import Delaunay, cKDTree
from shapely.geometry import box

ROOT = Path(__file__).resolve().parents[1]
AES_DIR = ROOT / "docs" / "paper_aes"
OUT_JSON = AES_DIR / "first_principles_us_benchmark.json"

sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "docs")]
from aes_usgs import Corridor, ORIGIN  # noqa: E402
import validate_uncertainty as val  # noqa: E402


def idw_eval(src_xy: np.ndarray, src_z: np.ndarray, dst_xy: np.ndarray, k: int = 4, p: float = 2.0) -> np.ndarray:
    tree = cKDTree(src_xy)
    d, idx = tree.query(dst_xy, k=min(k, len(src_xy)))
    if d.ndim == 1:
        d = d[:, None]
        idx = idx[:, None]
    w = 1.0 / (d**p + 1e-12)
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


def eval_indep_grid(
    yard: Corridor,
    src_xy: np.ndarray,
    src_h: np.ndarray,
    step: float,
    mode: str = "center_in",
    k: int = 4,
    p: float = 2.0,
) -> Tuple[float, np.ndarray]:
    """Independent traditional engineering grid earthwork (4-corner IDW + 4-corner mean height)."""
    x0, y0, x1, y1 = yard.polygon.bounds
    gx = np.arange(np.floor(x0 / step) * step, x1 + step + 1e-9, step)
    gy = np.arange(np.floor(y0 / step) * step, y1 + step + 1e-9, step)
    XX, YY = np.meshgrid(gx, gy)
    pts = np.column_stack([XX.ravel(), YY.ravel()])
    H = idw_eval(src_xy, src_h, pts, k=k, p=p).reshape(XX.shape)
    hbar = 0.25 * (H[:-1, :-1] + H[:-1, 1:] + H[1:, :-1] + H[1:, 1:])
    cx = 0.5 * (XX[:-1, :-1] + XX[:-1, 1:])
    cy = 0.5 * (YY[:-1, :-1] + YY[1:, :-1])

    if mode == "center_in":
        mask = shapely.contains_xy(yard.polygon, cx, cy)
        area = float(mask.sum()) * step * step
        vals = hbar[mask]
        cut = float(np.maximum(vals, 0.0).sum()) * step * step
        fill = float(np.maximum(-vals, 0.0).sum()) * step * step
        return area, np.array([cut, fill, cut - fill])

    # mode == "outer_unclipped": any grid cell intersecting the corridor polygon
    area, cut, fill = 0.0, 0.0, 0.0
    ny, nx = hbar.shape
    for i in range(ny):
        for j in range(nx):
            if yard.polygon.intersects(box(gx[j], gy[i], gx[j + 1], gy[i + 1])):
                area += step * step
                v = float(hbar[i, j])
                if v >= 0.0:
                    cut += v * step * step
                else:
                    fill += (-v) * step * step
    return area, np.array([cut, fill, cut - fill])


def eval_tin_and_unsplit(yard: Corridor, coords: np.ndarray, h: np.ndarray) -> Tuple[float, np.ndarray, np.ndarray]:
    calc = val.TINEarthworkCalculator(0)
    calc.add_points([val.SurveyPoint(str(i), float(pt[0]), float(pt[1]), float(v)) for i, (pt, v) in enumerate(zip(coords, h))])
    calc.set_boundary(yard.ring.tolist())
    res = calc.run_full_calculation()
    net = np.array([t.cut_volume - t.fill_volume for t in res.triangles if not t.is_boundary])
    v_split = np.array([res.total_cut, res.total_fill, res.total_cut - res.total_fill])
    v_unsplit = np.array([float(np.maximum(net, 0.0).sum()), float(np.maximum(-net, 0.0).sum()), float(net.sum())])
    return float(res.computed_area), v_split, v_unsplit


def stratified_sample(yard: Corridor, n_pts: int, seed: int) -> np.ndarray:
    """Reproduce exact equal-area longitudinal stratified interior sampling on the Cajon Pass corridor."""
    rng = np.random.default_rng(seed)
    n_bands = 10
    s_edges = np.linspace(0.0, yard.length, n_bands + 1)
    # Allocate proportional to band area
    band_areas = []
    for b in range(n_bands):
        s_sub = np.linspace(s_edges[b], s_edges[b + 1], 40)
        w_sub = np.interp(s_sub, yard.s, yard.width)
        band_areas.append(float(np.trapezoid(w_sub, s_sub)))
    band_areas = np.array(band_areas)
    counts = np.floor(n_pts * band_areas / band_areas.sum()).astype(int)
    rem = n_pts - int(counts.sum())
    order = np.argsort(-(n_pts * band_areas / band_areas.sum() - counts))
    counts[order[:rem]] += 1

    pts_list: List[np.ndarray] = []
    for b in range(n_bands):
        need = int(counts[b])
        collected: List[np.ndarray] = []
        s0, s1 = float(s_edges[b]), float(s_edges[b + 1])
        while len(collected) < need:
            ss = rng.uniform(s0, s1, size=max(need * 3, 20))
            ww = np.interp(ss, yard.s, yard.width)
            tt = rng.uniform(-0.48, 0.48, size=len(ss)) * ww
            c_xy = yard.curve(ss)
            # Local tangent -> unit normal
            ds = 0.05
            t_vec = yard.curve(np.clip(ss + ds, 0.0, yard.length)) - yard.curve(np.clip(ss - ds, 0.0, yard.length))
            t_norm = np.linalg.norm(t_vec, axis=1, keepdims=True)
            n_vec = np.column_stack([-t_vec[:, 1], t_vec[:, 0]]) / np.maximum(t_norm, 1e-12)
            cand = c_xy + n_vec * tt[:, None]
            ok = shapely.contains_xy(yard.polygon, cand[:, 0], cand[:, 1])
            for p in cand[ok]:
                collected.append(p)
                if len(collected) >= need:
                    break
        pts_list.append(np.asarray(collected))
    return np.vstack(pts_list)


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


def main() -> None:
    aes = json.loads((AES_DIR / "aes_master_experiments.json").read_text(encoding="utf-8"))
    yard = Corridor()
    ref_a = np.array(aes["experiment_1"]["A"]["reference"], dtype=float)
    ref_b = np.array(aes["experiment_1"]["B"]["reference"], dtype=float)
    yard.design["B"][0] = float(aes["experiment_1"]["design_coefficients"]["B"][0])

    out: Dict[str, Any] = {
        "corridor": {
            "area_m2": float(yard.area),
            "length_m": float(yard.length),
            "width_min_m": float(min(yard.width)),
            "width_max_m": float(max(yard.width)),
            "hull_excess_pct": float(aes["experiment_1"]["hull_excess_pct"]),
            "origin_en": [float(ORIGIN[0]), float(ORIGIN[1])],
        },
        "protocol": {
            "static_1293": "Same 1,293 measured stations (600 interior + 693 2-m perimeter) fed identically to Constrained Zero-Line TIN, Unsplit TIN, Independent 4-Corner IDW Regular Grids (k=4, p=2), and TIN-borrowed control grid.",
            "static_600_field_only": "Field-only 600 interior survey points (no DEM perimeter truth): Software auto-densifies 2-m concave boundary via IDW (k=12, p=2); Independent Regular Grids evaluate 4-corner IDW (k=4, p=2) directly from the same 600 points.",
            "convergence_case_1B": "5 stratified random seeds x 5 interior densities N={150,300,600,1200,2400} on balanced Case 1B; independent 4-corner IDW grids (2/5/10/20 m) evaluated directly from the exact same survey points.",
        },
        "static_1293": {},
        "static_600_field_only": {},
    }

    # 1. Static comparisons on Case 1A and Case 1B (exact same 1,293 points & field-only 600 points)
    for cname, ref, bal in (("A", ref_a, False), ("B", ref_b, True)):
        z_in = yard.depth(cname, yard.xy)
        z_bd = yard.depth(cname, yard.boundary)
        coords, idx = np.unique(np.vstack([yard.xy, yard.boundary]), axis=0, return_index=True)
        h = np.r_[z_in, z_bd][idx]

        # Re-use exact archived TIN/unsplit/hull/grid0.5/section25/section50 for 1293 pts + add honest independent IDW grids
        e1_case = aes["experiment_1"][cname]
        rows_1293: Dict[str, Any] = {
            "reference": {"area": float(yard.area), "volume": ref.tolist(), "error_pct": [0.0, 0.0, 0.0]},
        }
        for key in ("split", "unsplit", "hull", "grid0.5", "grid2", "grid5", "section25", "section50"):
            vol = np.array(e1_case["methods"][key]["volume"], dtype=float)
            err = np.array(e1_case["methods"][key]["error_pct"], dtype=float)
            area_val = float(yard.polygon.convex_hull.area) if key == "hull" else float(yard.area)
            if key in ("grid0.5", "grid2", "grid5"):
                step = float(key.replace("grid", ""))
                x0, y0, x1, y1 = yard.polygon.bounds
                xc = np.arange(np.floor(x0 / step) * step + step / 2, x1, step)
                yc = np.arange(np.floor(y0 / step) * step + step / 2, y1, step)
                Xc, Yc = np.meshgrid(xc, yc)
                area_val = float(shapely.contains_xy(yard.polygon, Xc, Yc).sum()) * step * step
            rows_1293[key] = {"area": area_val, "volume": vol.tolist(), "error_pct": np.abs(err).tolist()}

        # Independent 4-corner IDW grids (k=4, p=2): center_in (2, 5, 10, 20 m) and outer_unclipped (5, 10 m)
        for step in (2.0, 5.0, 10.0, 20.0):
            area_g, vol_g = eval_indep_grid(yard, coords, h, step=step, mode="center_in", k=4, p=2.0)
            rows_1293[f"indep_grid_{int(step)}m"] = {
                "area": area_g,
                "volume": vol_g.tolist(),
                "error_pct": rel_err(vol_g, ref, bal).tolist(),
            }
        for step in (5.0, 10.0):
            area_o, vol_o = eval_indep_grid(yard, coords, h, step=step, mode="outer_unclipped", k=4, p=2.0)
            rows_1293[f"outer_grid_{int(step)}m"] = {
                "area": area_o,
                "volume": vol_o.tolist(),
                "error_pct": rel_err(vol_o, ref, bal).tolist(),
            }
        out["static_1293"][cname] = rows_1293

        # Field-only 600 interior points (no DEM boundary truth)
        bz_idw = idw_eval(yard.xy, z_in, yard.boundary, k=12, p=2.0)
        coords_f, idx_f = np.unique(np.vstack([yard.xy, yard.boundary]), axis=0, return_index=True)
        h_f = np.r_[z_in, bz_idw][idx_f]
        area_f, v_split_f, v_unsplit_f = eval_tin_and_unsplit(yard, coords_f, h_f)
        rows_600: Dict[str, Any] = {
            "split_idw_edge": {
                "area": area_f,
                "volume": v_split_f.tolist(),
                "error_pct": rel_err(v_split_f, ref, bal).tolist(),
            },
            "unsplit_idw_edge": {
                "area": area_f,
                "volume": v_unsplit_f.tolist(),
                "error_pct": rel_err(v_unsplit_f, ref, bal).tolist(),
            },
        }
        for step in (2.0, 5.0, 10.0, 20.0):
            area_g, vol_g = eval_indep_grid(yard, yard.xy, z_in, step=step, mode="center_in", k=4, p=2.0)
            rows_600[f"indep_grid_{int(step)}m"] = {
                "area": area_g,
                "volume": vol_g.tolist(),
                "error_pct": rel_err(vol_g, ref, bal).tolist(),
            }
        out["static_600_field_only"][cname] = rows_600

    # 2. Multi-density convergence on Case 1B: reuse archived TIN/unsplit/sections + compute REAL independent IDW grids!
    conv_rows: List[Dict[str, Any]] = []
    indep_keys = ["indep_grid_2m", "indep_grid_5m", "indep_grid_10m", "indep_grid_20m"]
    z_bd_b = yard.depth("B", yard.boundary)
    for row in aes["experiment_1"]["convergence"]:
        n_int = int(row["n"])
        h_nom = float(row["h"])
        per_seed = {k: [] for k in indep_keys}
        for seed in range(5):
            xy_s = stratified_sample(yard, n_int, seed=100 + seed)
            z_s = yard.depth("B", xy_s)
            coords_s, idx_s = np.unique(np.vstack([xy_s, yard.boundary]), axis=0, return_index=True)
            h_s = np.r_[z_s, z_bd_b][idx_s]
            for step, key in ((2.0, "indep_grid_2m"), (5.0, "indep_grid_5m"), (10.0, "indep_grid_10m"), (20.0, "indep_grid_20m")):
                _, vg = eval_indep_grid(yard, coords_s, h_s, step=step, mode="center_in", k=4, p=2.0)
                eg = rel_err(vg, ref_b, balanced=True)
                per_seed[key].append(0.5 * (eg[0] + eg[1]))
        merged_err = dict(row["mean_cut_fill_error_pct"])
        for k in indep_keys:
            merged_err[k] = float(np.mean(per_seed[k]))
        conv_rows.append({"n": n_int, "h": h_nom, "mean_cut_fill_error_pct": merged_err})

    out["convergence_case_1B"] = conv_rows
    hs = [r["h"] for r in conv_rows]
    fits = dict(aes["experiment_1"]["fits"])
    for k in indep_keys:
        fits[k] = fit_power_law(hs, [r["mean_cut_fill_error_pct"][k] for r in conv_rows])
    out["convergence_fits"] = fits

    # 3. Export zoomed geometry snippet for Figure 3b (real TIN triangles + zero-line vs 10 m grid cells!)
    z_in_b = yard.depth("B", yard.xy)
    z_bd_b = yard.depth("B", yard.boundary)
    coords_b, idx_b = np.unique(np.vstack([yard.xy, yard.boundary]), axis=0, return_index=True)
    h_b = np.r_[z_in_b, z_bd_b][idx_b]
    mesh_b = Delaunay(coords_b)
    # Keep triangles whose centroids lie inside the concave corridor
    tris_b = mesh_b.simplices
    cent_b = coords_b[tris_b].mean(axis=1)
    keep_tri = shapely.contains_xy(yard.polygon, cent_b[:, 0], cent_b[:, 1])
    valid_tris = tris_b[keep_tri]

    # Compute zero-line segments inside mixed triangles
    zero_segs: List[List[float]] = []
    for tri in valid_tris:
        pts_t = coords_b[tri]
        hv = h_b[tri]
        if (hv > 0).all() or (hv < 0).all():
            continue
        cross_pts = []
        for a_i, b_i in ((0, 1), (1, 2), (2, 0)):
            ha, hb = float(hv[a_i]), float(hv[b_i])
            if (ha < 0.0 < hb) or (hb < 0.0 < ha):
                t = abs(ha) / (abs(ha) + abs(hb))
                cross_pts.append(pts_t[a_i] + t * (pts_t[b_i] - pts_t[a_i]))
        if len(cross_pts) == 2:
            zero_segs.append([float(cross_pts[0][0]), float(cross_pts[0][1]), float(cross_pts[1][0]), float(cross_pts[1][1])])

    out["case_1b_mesh_geom"] = {
        "ring_local": yard.ring.tolist(),
        "coords_local": coords_b.tolist(),
        "h_b": h_b.tolist(),
        "valid_tris": valid_tris.tolist(),
        "zero_segs": zero_segs,
    }

    OUT_JSON.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {OUT_JSON} ({OUT_JSON.stat().st_size // 1024} KB)")
    print("\n--- SUMMARY: CASE 1A & 1B STATIC (1,293 PTS) ---")
    for cname in ("A", "B"):
        print(f"Case 1{cname}:")
        for k, v in out["static_1293"][cname].items():
            e = v["error_pct"]
            print(f"  {k:16s} | A={v['area']:8.1f} | Err={e[0]:6.2f} / {e[1]:6.2f} / {e[2]:6.2f}%")
    print("\n--- SUMMARY: CASE 1B MULTI-DENSITY CONVERGENCE ---")
    for r in conv_rows:
        m = r["mean_cut_fill_error_pct"]
        print(f"  N={r['n']:4d} (h={r['h']:.2f}m) | TIN={m['split']:5.2f} | Unsplit={m['unsplit']:5.2f} | Indep2m={m['indep_grid_2m']:5.2f} | Indep5m={m['indep_grid_5m']:5.2f} | Indep10m={m['indep_grid_10m']:5.2f} | Indep20m={m['indep_grid_20m']:5.2f}")
    print("\n--- FITS ---")
    for k in ("split", "unsplit", "grid0.5", "indep_grid_2m", "indep_grid_5m", "indep_grid_10m", "indep_grid_20m", "section25", "section50"):
        f = fits[k]
        print(f"  {k:16s}: alpha={f['alpha']:+.3f}, R2={f['r_squared']:.3f}, mono={f['monotonic']}")


if __name__ == "__main__":
    main()
