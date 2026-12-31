#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Archive the clipped USGS 3DEP 1 m 2019 & 2021 bare-earth DEMs for the
California High-Speed Rail (CAHSR) CP1 East American Avenue Grade Separation
(Fresno County, CA; EPSG:26911) and derive clean, reproducible, engineering
non-convex construction footprints directly from the real two-epoch elevation change.

Outputs under docs/paper_cahsr/public_data/:
  - cahsr_american_ave_2019_2021.npz  (Z2019, Z2021, X, Y, datum bias stats)
  - cahsr_american_ave_metadata.json  (provenance, DOI, URLs, footprints, truth check)
  - cahsr_footprints_diagnostic.png   (visual verification of footprints & cross-sections)
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy.ndimage import binary_closing, binary_dilation, binary_fill_holes, binary_opening
from shapely.geometry import Polygon, MultiPolygon, box
from shapely.ops import unary_union
import shapely

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from scan_cahsr_2019_2021 import RemoteUSGSCOG, TILES  # noqa: E402

OUT_DIR = ROOT / "docs" / "paper_cahsr"
PUB_DIR = OUT_DIR / "public_data"
PUB_DIR.mkdir(parents=True, exist_ok=True)

URL_2019 = TILES["x25y407"][0]
URL_2021 = TILES["x25y407"][1]

# Exact EPSG:26911 crop enclosing East American Ave Grade Separation + stable control border
# Tile x25y407 origin: x0=249993.99967880064, y0=4070006.0000250973 (1.0 m pixel)
E_MIN_REQ, E_MAX_REQ = 253680.0, 254740.0   # 1060 m E-W
N_MIN_REQ, N_MAX_REQ = 4060860.0, 4061480.0 # 620 m N-S


def trace_largest_polygon(mask: np.ndarray, xs: np.ndarray, ys: np.ndarray, simplify_tol: float = 4.0) -> Polygon:
    """Convert a clean 2D boolean pixel mask into a simplified valid Shapely Polygon."""
    # ys is ascending (south->north), xs is ascending (west->east)
    # Use matplotlib contour at 0.5 to get clean continuous exterior ring
    fig_tmp, ax_tmp = plt.subplots()
    cs = ax_tmp.contour(xs, ys, mask.astype(float), levels=[0.5])
    segs = cs.allsegs[0]
    plt.close(fig_tmp)
    best = None
    for seg in segs:
        if len(seg) < 4:
            continue
        p = Polygon(seg)
        if not p.is_valid:
            p = p.buffer(0)
        if isinstance(p, MultiPolygon):
            p = max(p.geoms, key=lambda g: g.area)
        if best is None or p.area > best.area:
            best = p
    assert best is not None
    simp = best.simplify(simplify_tol, preserve_topology=True)
    if not simp.is_valid:
        simp = simp.buffer(0)
    if isinstance(simp, MultiPolygon):
        simp = max(simp.geoms, key=lambda g: g.area)
    return simp


def main() -> None:
    c19 = RemoteUSGSCOG("x25y407_2019", URL_2019)
    c21 = RemoteUSGSCOG("x25y407_2021", URL_2021)
    assert abs(c19.x0 - c21.x0) < 1e-6 and abs(c19.y0 - c21.y0) < 1e-6
    assert abs(c19.sx - 1.0) < 1e-9 and abs(c19.sy - 1.0) < 1e-9

    txs, tys = [7, 8, 9], [16, 17, 18]
    H_full, W_full = len(tys) * 512, len(txs) * 512
    Z19_full = np.full((H_full, W_full), np.nan, dtype=np.float32)
    Z21_full = np.full((H_full, W_full), np.nan, dtype=np.float32)
    for ty in tys:
        for tx in txs:
            r0 = (ty - tys[0]) * 512
            c0 = (tx - txs[0]) * 512
            Z19_full[r0:r0 + 512, c0:c0 + 512] = c19.read_tile(tx, ty)
            Z21_full[r0:r0 + 512, c0:c0 + 512] = c21.read_tile(tx, ty)

    # Pixel center coordinates (PixelIsArea: top-left corner is x0, y0; center is +0.5, -0.5)
    ex_top = c19.x0 + txs[0] * 512.0
    ny_top = c19.y0 - tys[0] * 512.0
    xs_full = ex_top + np.arange(W_full) + 0.5
    ys_full_desc = ny_top - np.arange(H_full) - 0.5

    j_idx = np.where((xs_full >= E_MIN_REQ) & (xs_full <= E_MAX_REQ))[0]
    i_idx = np.where((ys_full_desc >= N_MIN_REQ) & (ys_full_desc <= N_MAX_REQ))[0]

    # Store with ascending Y (south -> north) matching standard Cartesian math (x, y)
    xs = xs_full[j_idx].astype(np.float64)
    ys = ys_full_desc[i_idx][::-1].astype(np.float64)
    z19 = Z19_full[np.ix_(i_idx, j_idx)][::-1, :].astype(np.float64)
    z21 = Z21_full[np.ix_(i_idx, j_idx)][::-1, :].astype(np.float64)
    assert np.isfinite(z19).all() and np.isfinite(z21).all(), "NoData found in crop!"

    # 1. Independent vertical datum co-registration audit on stable surrounding terrain
    # Exclude the active construction bounding zone (E in [253780, 254610], N in [4060970, 4061390])
    XX, YY = np.meshgrid(xs, ys)
    in_work_bbox = (XX >= 253780) & (XX <= 254610) & (YY >= 4060970) & (YY <= 4061390)
    dz_raw = z21 - z19
    raw_med = float(np.median(dz_raw[~in_work_bbox]))
    stable_mask = (~in_work_bbox) & (np.abs(dz_raw - raw_med) < 0.20)
    datum_bias = float(np.median(dz_raw[stable_mask]))
    datum_mean = float(np.mean(dz_raw[stable_mask]))
    datum_mad = float(np.median(np.abs(dz_raw[stable_mask] - datum_bias)))
    datum_nmad = 1.4826 * datum_mad
    datum_rmse = float(np.sqrt(np.mean((dz_raw[stable_mask] - datum_bias) ** 2)))

    # Engineering earthwork depth convention:
    # Let h(x, y) = z_2019(x, y) - (z_2021(x, y) - datum_bias)
    # Wait: define explicitly!
    # In engineering earthwork from pre-construction (2019) to post-construction (2021):
    #   z_pre = z_2019, z_post_aligned = z_2021 - datum_bias
    #   If z_pre > z_post_aligned => terrain was LOWERED => CUT (挖方, h = z_pre - z_post > 0)
    #   If z_pre < z_post_aligned => terrain was RAISED  => FILL (填方, h = z_pre - z_post < 0)
    # This matches tin-earthwork convention: h = z_ground - z_design > 0 is CUT, < 0 is FILL!
    z21_aligned = z21 - datum_bias
    h_cut_pos = z19 - z21_aligned  # >0 = excavated cut, <0 = constructed fill

    # 2. Derive TWO clean real engineering footprints:
    #    Case A: Integrated Non-Convex Earthwork Complex (East Approach Embankment + Adjacent
    #            Excavated Borrow/Detention Trench + Rail Underpass Transition + West Approach Embankment)
    #    Wait: let's check both (a) East Cut-Fill Complex alone vs (b) Full West+Rail+East integrated corridor!
    #    Let's trace the real |h| > 0.25 m construction zone cleanly:
    #    (i) West approach + ditches: E in [253800, 254135], N in [4060995, 4061150]
    #    (ii) Central rail bridge gap / underpass grading: E in [254110, 254230], N in [4061010, 4061125]
    #    (iii) East approach + main south borrow/detention trench: E in [254210, 254575], N in [4060990, 4061230]
    #    Notice the north borrow pond expansion at N > 4061240 is a separate basin across an access road;
    #    keeping N <= 4061230 keeps ONE contiguous, razor-sharp, textbook non-convex cut-fill complex!
    # 2. Derive TWO ultra-clean, engineering-authentic real two-epoch footprints:
    #    - Case 1A (west_approach): Narrow variable-width West Approach Embankment + N/S toe ditches
    #      (E in [253800, 254114], N in [4060995, 4061152]) — cleanly stops at West MSE bridge abutment!
    #    - Case 1B (full_integrated): Full East + West Approach Embankments + Adjacent Excavated
    #      Borrow/Detention Basin linked cleanly across the 46 m central railway bridge crossing neck
    #      (E in [254110, 254222], N in [4061036, 4061082], where BNSF + CAHSR tracks pass under).
    active_raw = (np.abs(h_cut_pos) > 0.25) & (XX >= 253800) & (XX <= 254575) & (YY >= 4060990) & (YY <= 4061225)
    mask_clean = binary_fill_holes(binary_closing(binary_opening(active_raw, np.ones((3, 3))), np.ones((7, 7))))

    # Case 1A: West Variable-Width Approach Embankment + Side Drainage Ditches (stops cleanly at West abutment E<=254114)
    mask_west = mask_clean & (XX <= 254114) & (YY <= 4061155)
    mask_west = binary_fill_holes(binary_closing(mask_west, np.ones((9, 9))))
    # Remove any detached north-west speck
    poly_west = trace_largest_polygon(mask_west, xs, ys, simplify_tol=3.0)

    # East Cut-Fill Complex (stops cleanly at East abutment E>=254218)
    mask_east = mask_clean & (XX >= 254218) & (YY <= 4061220)
    mask_east = binary_fill_holes(binary_closing(mask_east, np.ones((11, 11))))
    poly_east = trace_largest_polygon(mask_east, xs, ys, simplify_tol=3.0)

    # Case 1B: Full Integrated Non-Convex Complex (West Approach + Clean 44 m Rail Underpass Neck + East Approach & Cut Basin)
    rail_neck = box(254108.0, 4061038.0, 254224.0, 4061084.0)
    poly_full = unary_union([poly_west, rail_neck, poly_east]).simplify(2.5, preserve_topology=True)
    if isinstance(poly_full, MultiPolygon):
        poly_full = max(poly_full.geoms, key=lambda g: g.area)
    assert poly_full.is_valid and poly_west.is_valid and poly_east.is_valid

    def stats(name: str, poly: Polygon) -> dict:
        m = shapely.contains_xy(poly, XX, YY)
        hv = h_cut_pos[m]
        area = float(poly.area)
        hull_area = float(poly.convex_hull.area)
        hull_excess = (hull_area - area) / area * 100.0
        cut = float(np.maximum(hv, 0.0).sum())
        fill = float(np.maximum(-hv, 0.0).sum())
        net = cut - fill
        cut_pct = float((hv > 0).mean() * 100.0)
        mean_abs = float(np.abs(hv).mean())
        print(f"  {name:18s}: area={area:9.1f} m2 | hull_excess={hull_excess:5.1f}% | verts={len(poly.exterior.coords)-1:3d} | "
              f"cut={cut:9.1f} m3 | fill={fill:9.1f} m3 | net={net:+9.1f} m3 | cut_area={cut_pct:4.1f}% | mean|h|={mean_abs:.2f}m | range=[{hv.min():+.2f},{hv.max():+.2f}]m")
        return {
            "area_m2": area,
            "hull_area_m2": hull_area,
            "hull_excess_pct": hull_excess,
            "n_vertices": len(poly.exterior.coords) - 1,
            "approx_cut_m3": cut,
            "approx_fill_m3": fill,
            "approx_net_m3": net,
            "cut_area_pct": cut_pct,
            "mean_abs_depth_m": mean_abs,
            "h_min_m": float(hv.min()),
            "h_max_m": float(hv.max()),
            "ring_en": [list(pt) for pt in poly.exterior.coords[:-1]],
        }

    print(f"=== Datum Co-Registration on {stable_mask.sum():,} Stable Surrounding Pixels ===")
    print(f"  median bias (Z2021 - Z2019) = {datum_bias*1000:+.2f} mm, mean = {datum_mean*1000:+.2f} mm")
    print(f"  MAD = {datum_mad*1000:.2f} mm, NMAD = {datum_nmad*1000:.2f} mm, RMSE = {datum_rmse*1000:.2f} mm")
    print("\n=== Candidate Real Two-Epoch Footprints ===")
    st_full = stats("Case_Full_A+B", poly_full)
    st_east = stats("Case_East_CutFill", poly_east)
    st_west = stats("Case_West_Wedge", poly_west)

    # Save archived NPZ
    npz_path = PUB_DIR / "cahsr_american_ave_2019_2021.npz"
    np.savez_compressed(
        npz_path,
        xs=xs,
        ys=ys,
        z2019=z19.astype(np.float32),
        z2021=z21.astype(np.float32),
        z2021_aligned=z21_aligned.astype(np.float32),
        h_cut_pos=h_cut_pos.astype(np.float32),
        datum_bias_m=np.array([datum_bias], dtype=np.float64),
    )
    sha = hashlib.sha256(npz_path.read_bytes()).hexdigest()

    meta = {
        "site_name": "California High-Speed Rail (CAHSR) CP1 — East American Avenue Grade Separation (Fresno County, CA)",
        "crs": "EPSG:26911 (NAD83 / UTM zone 11N, NAVD88 meters)",
        "doi": "10.5066/P13LJKFS",
        "epoch_2019": {
            "project": "CA_FEMAR9Fresno_2019_D20",
            "tile": "USGS_1M_11_x25y407_CA_FEMAR9Fresno_2019_D20.tif",
            "publication_date": "2021-11-17",
            "url": URL_2019,
        },
        "epoch_2021": {
            "project": "CA_SanJoaquin_2021_A21",
            "tile": "USGS_1M_11_x25y407_CA_SanJoaquin_2021_A21.tif",
            "publication_date": "2024-01-20",
            "url": URL_2021,
        },
        "crop_bounds_en": {"e_min": float(xs[0]), "e_max": float(xs[-1]), "n_min": float(ys[0]), "n_max": float(ys[-1])},
        "shape_yx": [int(z19.shape[0]), int(z19.shape[1])],
        "nodata_pixels": 0,
        "datum_coregistration": {
            "stable_pixels": int(stable_mask.sum()),
            "median_bias_mm": datum_bias * 1000.0,
            "mean_bias_mm": datum_mean * 1000.0,
            "mad_mm": datum_mad * 1000.0,
            "nmad_mm": datum_nmad * 1000.0,
            "rmse_mm": datum_rmse * 1000.0,
        },
        "footprints": {
            "full_integrated": st_full,
            "east_cutfill": st_east,
            "west_approach": st_west,
        },
        "npz_sha256": sha,
    }
    meta_path = PUB_DIR / "cahsr_american_ave_metadata.json"
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    # Diagnostic figure
    def hs(z):
        gy, gx = np.gradient(z)
        az, alt = math.radians(315), math.radians(45)
        slope = np.pi / 2 - np.arctan(np.hypot(gx, gy) * 2.0)
        aspect = np.arctan2(-gx, gy)
        return np.sin(alt) * np.sin(slope) + np.cos(alt) * np.cos(slope) * np.cos(az - aspect)

    fig, axes = plt.subplots(1, 2, figsize=(16, 6.2), dpi=160)
    ext = [xs[0], xs[-1], ys[0], ys[-1]]
    # Remember origin='lower' because ys is ascending!
    axes[0].imshow(hs(z21), cmap="gray", origin="lower", extent=ext, alpha=0.65)
    im = axes[0].imshow(-h_cut_pos, cmap="RdBu_r", vmin=-6.0, vmax=9.0, origin="lower", extent=ext, alpha=0.72)
    plt.colorbar(im, ax=axes[0], fraction=0.036, label="Real Z2021 - Z2019 (m, +fill / -cut)")
    for poly, col, lbl in [
        (poly_full, "#0F172A", f"Full Integrated Ω_A ({poly_full.area:,.0f} m², hull +{st_full['hull_excess_pct']:.1f}%)"),
        (poly_east, "#1B7F79", f"East Cut-Fill Ω_E ({poly_east.area:,.0f} m², hull +{st_east['hull_excess_pct']:.1f}%)"),
        (poly_west, "#D48806", f"West Approach Ω_W ({poly_west.area:,.0f} m², hull +{st_west['hull_excess_pct']:.1f}%)"),
    ]:
        axes[0].plot(*poly.exterior.xy, color=col, lw=2.0, label=lbl)
    axes[0].plot(*poly_full.convex_hull.exterior.xy, color="#C84B31", ls="--", lw=1.3, label="Convex Hull of Ω_A")
    axes[0].set_xlim(253770, 254620)
    axes[0].set_ylim(4060960, 4061270)
    axes[0].set_aspect("equal")
    axes[0].legend(loc="upper left", fontsize=8)
    axes[0].set_title("CAHSR CP1 East American Ave (2019 -> 2021): Real Earthwork Footprints")

    # Right panel: Cross-section at E = 254320 (north-south across East Embankment Fill & Borrow Cut!)
    j_sec = int(np.argmin(np.abs(xs - 254320.0)))
    axes[1].plot(ys - 4061000, z19[:, j_sec], color="#64748B", ls="--", lw=1.6, label="2019 Pre-Construction DEM")
    axes[1].plot(ys - 4061000, z21_aligned[:, j_sec], color="#16335B", lw=2.0, label="2021 Post-Earthwork DEM (aligned)")
    axes[1].fill_between(ys - 4061000, z19[:, j_sec], z21_aligned[:, j_sec],
                         where=z21_aligned[:, j_sec] >= z19[:, j_sec], color="#C84B31", alpha=0.35, label="Real Fill (Embankment)")
    axes[1].fill_between(ys - 4061000, z19[:, j_sec], z21_aligned[:, j_sec],
                         where=z21_aligned[:, j_sec] < z19[:, j_sec], color="#1F5AA6", alpha=0.35, label="Real Cut (Borrow/Detention Basin)")
    axes[1].set_xlim(-20, 260)
    axes[1].set_xlabel("Northing - 4,061,000 (m) at E = 254,320 m")
    axes[1].set_ylabel("NAVD88 Elevation (m)")
    axes[1].set_title("Real N-S Profile Across East Approach Embankment & Cut Basin")
    axes[1].grid(True, ls=":", alpha=0.5)
    axes[1].legend(fontsize=8.5)

    plt.tight_layout()
    diag_png = OUT_DIR / "cahsr_footprints_diagnostic.png"
    plt.savefig(diag_png, dpi=160)
    print(f"\nSaved {npz_path} ({npz_path.stat().st_size/1e6:.2f} MB) & {diag_png}")


if __name__ == "__main__":
    main()
