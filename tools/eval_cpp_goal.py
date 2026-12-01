#!/usr/bin/env python3
"""
Automated C++20 Southern CASS Workstation Goal Evaluator (100-Point Rubric).
Configures/builds cpp/build, counts compiler warnings in project sources,
runs ctest, executes tin_earthwork_benchmark --json, and prints a 5-dimension scorecard.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CPP_DIR = ROOT / "cpp"
BUILD_DIR = CPP_DIR / "build"
XLSX = ROOT / "test_data_1000.xlsx"
ITER_LOG = ROOT / "docs" / "cpp_iteration_log.md"


def run(cmd, cwd=ROOT):
    proc = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return proc.returncode, proc.stdout


def count_project_warnings(build_output: str) -> int:
    # Count compiler warnings originating from cpp/src or cpp/tests (exclude third_party)
    count = 0
    for line in build_output.splitlines():
        if "warning:" in line and ("/cpp/src/" in line or "/cpp/tests/" in line or "\\cpp\\src\\" in line or "\\cpp\\tests\\" in line):
            count += 1
    return count


def compute_scores(m: dict, ctest_ok: bool, warnings: int) -> dict:
    # 1. Optimality & Accuracy (30 pts)
    s_parity = 8.0 if (m.get("parity_ok") and ctest_ok) else 0.0
    haul_ratio = m.get("haul_optimal_cases", 0) / max(1, m.get("haul_total_cases", 1))
    s_haul = round(10.0 * haul_ratio, 2)
    if m.get("has_grade_optimizer"):
        sav = float(m.get("grade_savings_pct", 0.0))
        beats_bf = bool(m.get("grade_beats_best_fit", False))
        # Up to 12 pts: 4 for feasible & <= best_fit, 8 scaled by >=20% savings vs flat balance
        s_grade = (4.0 if beats_bf else 2.0) + min(8.0, 8.0 * max(0.0, sav) / 20.0)
    else:
        s_grade = 0.0
    dim1 = round(s_parity + s_haul + s_grade, 2)

    # 2. AI Engineering Intelligence (25 pts)
    s_uncert = 7.0 if (m.get("has_uncertainty") and m.get("uncertainty_coverage_ok")) else (3.0 if m.get("has_uncertainty") else 0.0)
    rec_ratio = float(m.get("survey_rec_ratio", 0.0))
    s_rec = min(6.0, round(6.0 * rec_ratio / 1.5, 2)) if m.get("has_uncertainty") else 0.0
    if m.get("has_anomaly_detector"):
        rec = float(m.get("anomaly_recall", 0.0))
        prec = float(m.get("anomaly_precision", 0.0))
        s_anom = round(3.0 * min(1.0, rec / 0.90) + 3.0 * min(1.0, prec / 0.85), 2)
    else:
        s_anom = 0.0
    if m.get("has_ai_assistant"):
        acc = float(m.get("nl_intent_acc", 0.0))
        s_nl = round(6.0 * min(1.0, acc / 0.95), 2)
    else:
        s_nl = 0.0
    dim2 = round(s_uncert + s_rec + s_anom + s_nl, 2)

    # 3. Performance & Robustness (15 pts)
    s_perf = 0.0
    if m.get("tin_ms", 999.0) <= 3.0:
        s_perf += 3.0
    elif m.get("tin_ms", 999.0) <= 6.0:
        s_perf += 1.5
    if m.get("haul_ms", 999.0) <= 2.0:
        s_perf += 2.0
    elif m.get("haul_ms", 999.0) <= 5.0:
        s_perf += 1.0
    if m.get("has_grade_optimizer") and m.get("grade_ms", 999.0) <= 150.0:
        s_perf += 2.0
    if m.get("has_uncertainty") and m.get("uncertainty_ms", 999.0) <= 250.0:
        s_perf += 2.0
    rob_ratio = m.get("robust_passed", 0) / max(1, m.get("robust_total", 1))
    s_rob = round(6.0 * rob_ratio, 2)
    dim3 = round(s_perf + s_rob, 2)

    # 4. Southern CASS UI/UX (20 pts)
    s_ui_render = 0.0
    if m.get("ui_ok"):
        s_ui_render += 5.0
        if m.get("ui_has_ai_tab") and m.get("ui_tabs", 0) >= 7:
            s_ui_render += 3.0
        if m.get("ui_has_measure_tool"):
            s_ui_render += 2.0
    s_ui_audit = 0.0
    if float(m.get("ui_contrast", 0.0)) >= 4.5:
        s_ui_audit += 4.0
    if m.get("ui_has_tab_completion"):
        s_ui_audit += 3.0
    if m.get("has_ai_assistant") and m.get("ui_has_ai_tab"):
        s_ui_audit += 3.0
    dim4 = round(s_ui_render + s_ui_audit, 2)

    # 5. Engineering & Recursive Iteration Proof (10 pts)
    s_warn = 4.0 if warnings == 0 else max(0.0, 4.0 - 0.5 * warnings)
    s_cross = 3.0 if ((CPP_DIR / "build_windows.ps1").exists() and (CPP_DIR / "CMakeLists.txt").exists()) else 0.0
    iter_rounds = 0
    if ITER_LOG.exists():
        txt = ITER_LOG.read_text(encoding="utf-8", errors="ignore")
        iter_rounds = len(re.findall(r"^## Iteration \d+", txt, flags=re.M))
    s_log = min(3.0, float(iter_rounds))
    dim5 = round(s_warn + s_cross + s_log, 2)

    total = round(dim1 + dim2 + dim3 + dim4 + dim5, 2)
    return {
        "optimality_accuracy": dim1,
        "ai_intelligence": dim2,
        "performance_robustness": dim3,
        "ui_ux": dim4,
        "engineering_iteration": dim5,
        "total": total,
        "warnings": warnings,
        "iter_rounds_logged": iter_rounds,
    }


def compute_scores_v4(m: dict, ctest_ok: bool, warnings: int) -> dict:
    # 1. Core Accuracy & High-Scale Performance (25 pts)
    s_parity = 6.0 if (m.get("parity_ok") and ctest_ok) else 0.0
    haul_ratio = m.get("haul_optimal_cases", 0) / max(1, m.get("haul_total_cases", 1))
    s_haul = round(5.0 * haul_ratio, 2)
    tin_1k = float(m.get("tin_ms", 999.0))
    s_1k = 4.0 if tin_1k <= 1.5 else (2.5 if tin_1k <= 3.0 else 0.0)
    tin_10k = float(m.get("tin_10k_ms", 999.0))
    if tin_10k <= 25.0:
        s_10k = 10.0
    elif tin_10k <= 100.0:
        s_10k = round(10.0 * (25.0 / tin_10k), 2)
    else:
        s_10k = round(max(0.0, 2.5 * (25.0 / tin_10k)), 2)
    dim1 = round(s_parity + s_haul + s_1k + s_10k, 2)

    # 2. Constrained Multi-Objective Grade AI (25 pts)
    sav = float(m.get("grade_savings_pct", 0.0))
    s_grade = 7.0 if (m.get("has_grade_optimizer") and m.get("grade_beats_best_fit") and sav >= 20.0) else 0.0
    s_drain = 6.0 if (m.get("has_constrained_grade") and m.get("constrained_drain_ok")) else 0.0
    s_ctrl = 6.0 if (m.get("has_constrained_grade") and m.get("constrained_ctrl_ok")) else 0.0
    p_cnt = int(m.get("pareto_count", 0))
    s_pareto = 6.0 if p_cnt >= 3 else round(2.0 * max(0, p_cnt), 2)
    dim2 = round(s_grade + s_drain + s_ctrl + s_pareto, 2)

    # 3. Oriented Multi-Bench DP Terracing & Field AI (20 pts)
    s_anom = 4.0 if (m.get("has_anomaly_detector") and float(m.get("anomaly_recall", 0.0)) >= 0.90 and float(m.get("anomaly_precision", 0.0)) >= 0.85) else 0.0
    s_unc = 3.0 if (m.get("has_uncertainty") and m.get("uncertainty_coverage_ok")) else 0.0
    s_rec = 3.0 if float(m.get("survey_rec_ratio", 0.0)) >= 1.5 else 0.0
    s_bench = 0.0
    if m.get("has_multi_bench_dp"):
        vs_flat = float(m.get("multi_bench_vs_flat_pct", 0.0))
        vs_2ax = float(m.get("multi_bench_vs_2axis_pct", 0.0))
        mb_ms = float(m.get("multi_bench_ms", 999.0))
        if vs_flat >= 40.0:
            s_bench += 4.0
        if vs_2ax >= 10.0:
            s_bench += 4.0
        if mb_ms <= 25.0:
            s_bench += 2.0
    dim3 = round(s_anom + s_unc + s_rec + s_bench, 2)

    # 4. Southern CASS CAD & 3D UI/UX (20 pts)
    s_ui_v3 = 10.0 if (m.get("ui_ok") and m.get("ui_has_ai_tab") and m.get("ui_tabs", 0) >= 7 and m.get("ui_has_measure_tool") and m.get("ui_has_tab_completion") and float(m.get("ui_contrast", 0.0)) >= 4.5) else 0.0
    s_ui_v4 = 10.0 if m.get("ui_has_v4_features") else 0.0
    dim4 = round(s_ui_v3 + s_ui_v4, 2)

    # 5. Engineering & v4 Recursive Iteration Proof (10 pts)
    s_warn = 4.0 if warnings == 0 else max(0.0, 4.0 - 0.5 * warnings)
    s_cross = 3.0 if ((CPP_DIR / "build_windows.ps1").exists() and (CPP_DIR / "CMakeLists.txt").exists() and (CPP_DIR / "ITERATION_GOAL_V4.md").exists()) else 0.0
    iter_rounds = 0
    if ITER_LOG.exists():
        txt = ITER_LOG.read_text(encoding="utf-8", errors="ignore")
        v4_rounds = len(re.findall(r"v4\.\d+\.\d+", txt))
        iter_rounds = min(3, v4_rounds)
    s_log = float(iter_rounds)
    dim5 = round(s_warn + s_cross + s_log, 2)

    total = round(dim1 + dim2 + dim3 + dim4 + dim5, 2)
    return {
        "core_scale_perf": dim1,
        "constrained_multiobj_ai": dim2,
        "multi_bench_field_ai": dim3,
        "cad_3d_ux": dim4,
        "engineering_iteration": dim5,
        "total": total,
    }


def compute_scores_v5(m: dict, ctest_ok: bool, warnings: int) -> dict:
    # 1. Linear Corridor Earthwork & Longitudinal Grade AI (25 pts)
    s_cor = 0.0
    if m.get("has_corridor_ai"):
        s_cor += 10.0
        sav = float(m.get("corridor_savings_pct", 0.0))
        cms = float(m.get("corridor_ms", 999.0))
        if sav >= 20.0:
            s_cor += 10.0
        else:
            s_cor += round(10.0 * max(0.0, sav) / 20.0, 2)
        if cms <= 30.0:
            s_cor += 5.0
    dim1 = round(s_cor, 2)

    # 2. Obstacle-Aware Haul & Multi-Stage Foundation Pit (25 pts)
    s_obs = 0.0
    if m.get("has_obstacle_haul"):
        s_obs += 5.0
        if m.get("obstacle_haul_ok"):
            s_obs += 10.0
    s_pit = 0.0
    if m.get("has_pit_calc"):
        s_pit += 4.0
        if m.get("pit_accuracy_ok"):
            s_pit += 6.0
    dim2 = round(s_obs + s_pit, 2)

    # 3. Batch CLI, Native LAS Point Cloud & GeoJSON I/O (20 pts)
    s_cli = 8.0 if (m.get("has_cli_bin") and (BUILD_DIR / "tin_earthwork_cli").exists()) else 0.0
    s_las = 6.0 if m.get("has_las_io") else 0.0
    s_geo = 6.0 if m.get("has_geojson_io") else 0.0
    dim3 = round(s_cli + s_las + s_geo, 2)

    # 4. Southern CASS v5 CAD/UI Integration (20 pts)
    s_ui4 = 8.0 if (m.get("ui_ok") and m.get("ui_has_v4_features") and ctest_ok) else 0.0
    s_ui5 = 12.0 if m.get("ui_has_v5_features") else 0.0
    dim4 = round(s_ui4 + s_ui5, 2)

    # 5. Engineering & v5 Recursive Iteration Proof (10 pts)
    s_warn = 4.0 if warnings == 0 else max(0.0, 4.0 - 0.5 * warnings)
    s_cross = 3.0 if ((CPP_DIR / "ITERATION_GOAL_V5.md").exists() and (CPP_DIR / "CMakeLists.txt").exists()) else 0.0
    iter_rounds = 0
    if ITER_LOG.exists():
        txt = ITER_LOG.read_text(encoding="utf-8", errors="ignore")
        iter_rounds = min(3, len(re.findall(r"v5\.\d+\.\d+", txt)))
    dim5 = round(s_warn + s_cross + float(iter_rounds), 2)

    total = round(dim1 + dim2 + dim3 + dim4 + dim5, 2)
    return {
        "corridor_ai": dim1,
        "obstacle_haul_pit": dim2,
        "cli_las_gis": dim3,
        "cad_v5_ux": dim4,
        "engineering_iteration": dim5,
        "total": total,
    }


def compute_scores_v6(m: dict, ctest_ok: bool, warnings: int) -> dict:
    # 1. Subgrade Geological Strata & Bishop Slope Stability (25 pts)
    s_geo = 0.0
    if m.get("has_geo_strata"):
        s_geo += 5.0
        if m.get("geo_strata_ok"):
            s_geo += 7.0
    s_bishop = 0.0
    if m.get("has_bishop_stability"):
        s_bishop += 5.0
        if m.get("bishop_ok"):
            s_bishop += 5.0
        bms = float(m.get("bishop_ms", 999.0))
        if bms <= 20.0:
            s_bishop += 3.0
        elif bms <= 50.0:
            s_bishop += round(3.0 * (50.0 - bms) / 30.0, 2)
    dim1 = round(s_geo + s_bishop, 2)

    # 2. BIM / 3D Mesh Interchange & 3D Viewport Hover (25 pts)
    s_xml = 8.0 if m.get("has_landxml_io") else 0.0
    s_mesh = 8.0 if m.get("has_3d_mesh_io") else 0.0
    s_3dh = 9.0 if m.get("has_3d_hover") else 0.0
    dim2 = round(s_xml + s_mesh + s_3dh, 2)

    # 3. O(1) Spatial Index & 50k-Point Throughput (20 pts)
    s_idx = 0.0
    if m.get("has_spatial_index"):
        s_idx += 4.0
        spd = float(m.get("spatial_speedup", 0.0))
        s_idx += 6.0 if spd >= 10.0 else round(6.0 * max(0.0, spd) / 10.0, 2)
    s_50k = 0.0
    t50 = float(m.get("tin_50k_ms", 999.0))
    if t50 <= 80.0:
        s_50k = 10.0
    elif t50 <= 200.0:
        s_50k = round(10.0 * (200.0 - t50) / 120.0, 2)
    dim3 = round(s_idx + s_50k, 2)

    # 4. Workstation v6 UI Integration (20 pts)
    s_ui5 = 8.0 if (m.get("ui_ok") and m.get("ui_has_v5_features") and ctest_ok) else 0.0
    s_ui6 = 12.0 if m.get("ui_has_v6_features") else 0.0
    dim4 = round(s_ui5 + s_ui6, 2)

    # 5. Engineering & v6 Recursive Iteration Proof (10 pts)
    s_warn = 4.0 if warnings == 0 else max(0.0, 4.0 - 0.5 * warnings)
    s_cross = 3.0 if ((CPP_DIR / "ITERATION_GOAL_V6.md").exists() and (CPP_DIR / "CMakeLists.txt").exists()) else 0.0
    iter_rounds = 0
    if ITER_LOG.exists():
        txt = ITER_LOG.read_text(encoding="utf-8", errors="ignore")
        iter_rounds = min(3, len(re.findall(r"v6\.[1-9]\d*\.\d+", txt)))
    dim5 = round(s_warn + s_cross + float(iter_rounds), 2)

    total = round(dim1 + dim2 + dim3 + dim4 + dim5, 2)
    return {
        "subgrade_geology_3d": dim1,
        "bim_cad_3d_interchange": dim2,
        "spatial_perf_scale": dim3,
        "workstation_v6_ux": dim4,
        "engineering_audit_v6": dim5,
        "total": total,
    }


def compute_scores_v7(m: dict, ctest_ok: bool, warnings: int) -> dict:
    # 1. BIM & GIS Bidirectional Interchange + glTF 2.0 Export (25 pts)
    s_xml = 9.0 if m.get("has_landxml_roundtrip") else 0.0
    s_asc = 8.0 if m.get("has_dem_asc_roundtrip") else 0.0
    s_glb = 8.0 if m.get("has_glb_export") else 0.0
    dim1 = round(s_xml + s_asc + s_glb, 2)

    # 2. TIN Watershed Stormwater Hydraulics & Carbon/Borrow Accounting (25 pts)
    s_sw = 0.0
    if m.get("has_stormwater"):
        s_sw += 5.0
        if m.get("stormwater_ok"):
            s_sw += 5.0
        sw_ms = float(m.get("stormwater_ms", 999.0))
        if sw_ms <= 20.0:
            s_sw += 3.0
        elif sw_ms <= 50.0:
            s_sw += round(3.0 * (50.0 - sw_ms) / 30.0, 2)
    s_cb = 0.0
    if m.get("has_carbon_balance"):
        s_cb += 5.0
        if m.get("carbon_ok"):
            s_cb += 7.0
    dim2 = round(s_sw + s_cb, 2)

    # 3. O(1) PointSpatialIndex OSNAP & 100k-Point True End-to-End Throughput (20 pts)
    s_pidx = 0.0
    if m.get("has_point_spatial_index"):
        s_pidx += 4.0
        spd = float(m.get("point_index_speedup", 0.0))
        s_pidx += 6.0 if spd >= 20.0 else round(6.0 * max(0.0, spd) / 20.0, 2)
    s_100k = 0.0
    t100 = float(m.get("tin_100k_total_ms", 9999.0))
    if t100 <= 200.0:
        s_100k = 10.0
    elif t100 <= 400.0:
        s_100k = round(10.0 * (400.0 - t100) / 200.0, 2)
    dim3 = round(s_pidx + s_100k, 2)

    # 4. Workstation v7 Digital Twin UI/UX & CLI (20 pts)
    s_ui6 = 8.0 if (m.get("ui_ok") and m.get("ui_has_v6_features") and ctest_ok) else 0.0
    s_ui7 = 12.0 if m.get("ui_has_v7_features") else 0.0
    dim4 = round(s_ui6 + s_ui7, 2)

    # 5. Engineering Audit & v7 Recursive Iteration Proof (10 pts)
    s_warn = 4.0 if warnings == 0 else max(0.0, 4.0 - 0.5 * warnings)
    s_cross = 3.0 if ((CPP_DIR / "ITERATION_GOAL_V7.md").exists() and (CPP_DIR / "CMakeLists.txt").exists()) else 0.0
    iter_rounds = 0
    if ITER_LOG.exists():
        txt = ITER_LOG.read_text(encoding="utf-8", errors="ignore")
        iter_rounds = min(3, len(re.findall(r"v7\.[1-9]\d*\.\d+", txt)))
    dim5 = round(s_warn + s_cross + float(iter_rounds), 2)

    total = round(dim1 + dim2 + dim3 + dim4 + dim5, 2)
    return {
        "bim_gis_bidirectional": dim1,
        "hydrology_carbon_eng": dim2,
        "mega_scale_perf": dim3,
        "workstation_v7_ux": dim4,
        "engineering_audit_v7": dim5,
        "total": total,
    }


def compute_scores_v8(m: dict, ctest_ok: bool, warnings: int) -> dict:
    # 1. Detention Pond Storage Curve & Building Pad Grading Optimizer (25 pts)
    s_st = 0.0
    if m.get("has_storage_curve"):
        s_st += 5.0
        if m.get("storage_ok"):
            s_st += 5.0
        st_ms = float(m.get("storage_ms", 999.0))
        if st_ms <= 15.0:
            s_st += 2.0
        elif st_ms <= 40.0:
            s_st += round(2.0 * (40.0 - st_ms) / 25.0, 2)
    s_pad = 0.0
    if m.get("has_pad_grading"):
        s_pad += 5.0
        if m.get("pad_ok"):
            s_pad += 5.0
        pms = float(m.get("pad_ms", 999.0))
        if pms <= 20.0:
            s_pad += 3.0
        elif pms <= 50.0:
            s_pad += round(3.0 * (50.0 - pms) / 30.0, 2)
    dim1 = round(s_st + s_pad, 2)

    # 2. Geodetic Helmert 4-Parameter & Field Stakeout Sheet Export (25 pts)
    s_hm = (5.0 if m.get("has_helmert") else 0.0) + (7.0 if m.get("helmert_ok") else 0.0)
    s_sk = (5.0 if m.get("has_stakeout") else 0.0) + (8.0 if m.get("stakeout_ok") else 0.0)
    dim2 = round(s_hm + s_sk, 2)

    # 3. Multithreaded 250k-Pt Parallel Engine & 3D Cross-Section/Hillshade (20 pts)
    t250 = float(m.get("tin_250k_total_ms", 9999.0))
    if t250 <= 260.0:
        s_250k = 12.0
    elif t250 <= 520.0:
        s_250k = round(12.0 * (520.0 - t250) / 260.0, 2)
    else:
        s_250k = 0.0
    s_3d = 8.0 if m.get("has_3d_clip_and_hillshade") else 0.0
    dim3 = round(s_250k + s_3d, 2)

    # 4. Workstation v8 UI/UX & CLI Integration (20 pts)
    s_ui7 = 8.0 if (m.get("ui_ok") and m.get("ui_has_v7_features") and ctest_ok) else 0.0
    s_ui8 = 12.0 if m.get("ui_has_v8_features") else 0.0
    dim4 = round(s_ui7 + s_ui8, 2)

    # 5. Engineering Audit & v8 Recursive Iteration Proof (10 pts)
    s_warn = 4.0 if warnings == 0 else max(0.0, 4.0 - 0.5 * warnings)
    s_cross = 3.0 if ((CPP_DIR / "ITERATION_GOAL_V8.md").exists() and (CPP_DIR / "CMakeLists.txt").exists()) else 0.0
    iter_rounds = 0
    if ITER_LOG.exists():
        txt = ITER_LOG.read_text(encoding="utf-8", errors="ignore")
        iter_rounds = min(3, len(re.findall(r"v8\.[1-9]\d*\.\d+", txt)))
    dim5 = round(s_warn + s_cross + float(iter_rounds), 2)

    total = round(dim1 + dim2 + dim3 + dim4 + dim5, 2)
    return {
        "civil_site_storage_eng": dim1,
        "survey_geodesy_stakeout": dim2,
        "ultra_scale_parallel": dim3,
        "workstation_v8_ux": dim4,
        "engineering_audit_v8": dim5,
        "total": total,
    }


def compute_scores_v9(m: dict, ctest_ok: bool, warnings: int) -> dict:
    # 1. Pipe Trench Earthwork & Two-Stage Progress Audit (25 pts)
    s_tr = 0.0
    if m.get("has_trench"):
        s_tr += 5.0
        if m.get("trench_ok"):
            s_tr += 5.0
        tms = float(m.get("trench_ms", 999.0))
        if tms <= 10.0:
            s_tr += 2.0
        elif tms <= 30.0:
            s_tr += round(2.0 * (30.0 - tms) / 20.0, 2)
    s_pr = 0.0
    if m.get("has_progress_audit"):
        s_pr += 5.0
        if m.get("progress_ok"):
            s_pr += 5.0
        pms = float(m.get("progress_ms", 999.0))
        if pms <= 25.0:
            s_pr += 3.0
        elif pms <= 60.0:
            s_pr += round(3.0 * (60.0 - pms) / 35.0, 2)
    dim1 = round(s_tr + s_pr, 2)

    # 2. Stockpile Volume & 360 Viewshed / Solar Suitability (25 pts)
    s_sp = 0.0
    if m.get("has_stockpile"):
        s_sp += 5.0
        if m.get("stockpile_ok"):
            s_sp += 5.0
        sp_ms = float(m.get("stockpile_ms", 999.0))
        if sp_ms <= 15.0:
            s_sp += 2.0
        elif sp_ms <= 40.0:
            s_sp += round(2.0 * (40.0 - sp_ms) / 25.0, 2)
    s_vs = 0.0
    if m.get("has_viewshed_solar"):
        s_vs += 5.0
        if m.get("viewshed_solar_ok"):
            s_vs += 5.0
        vs_ms = float(m.get("viewshed_solar_ms", 999.0))
        if vs_ms <= 20.0:
            s_vs += 3.0
        elif vs_ms <= 50.0:
            s_vs += round(3.0 * (50.0 - vs_ms) / 30.0, 2)
    dim2 = round(s_sp + s_vs, 2)

    # 3. 2D Solar Suitability / v9 Overlays, 20-Sec HTML & Trench CSV / CLI v9 (20 pts)
    s_io9 = 10.0 if m.get("has_trench_csv_and_html20") else 0.0
    s_cad9 = 10.0 if m.get("has_v9_2d_overlays") else 0.0
    dim3 = round(s_io9 + s_cad9, 2)

    # 4. Workstation v9 UI/UX & Interactive Polar/Profile Charts (20 pts)
    s_ui8 = 8.0 if (m.get("ui_ok") and m.get("ui_has_v8_features") and ctest_ok) else 0.0
    s_ui9 = 12.0 if m.get("ui_has_v9_features") else 0.0
    dim4 = round(s_ui8 + s_ui9, 2)

    # 5. Engineering Audit & v9 Recursive Iteration Proof (10 pts)
    s_warn = 4.0 if warnings == 0 else max(0.0, 4.0 - 0.5 * warnings)
    s_cross = 3.0 if ((CPP_DIR / "ITERATION_GOAL_V9.md").exists() and (CPP_DIR / "CMakeLists.txt").exists()) else 0.0
    iter_rounds = 0
    if ITER_LOG.exists():
        txt = ITER_LOG.read_text(encoding="utf-8", errors="ignore")
        iter_rounds = min(3, len(re.findall(r"v9\.[1-9]\d*\.\d+", txt)))
    dim5 = round(s_warn + s_cross + float(iter_rounds), 2)

    total = round(dim1 + dim2 + dim3 + dim4 + dim5, 2)
    return {
        "trench_progress_eng": dim1,
        "stockpile_viewshed_solar": dim2,
        "cad_v9_overlays_io": dim3,
        "workstation_v9_ux": dim4,
        "engineering_audit_v9": dim5,
        "total": total,
    }


def compute_scores_v10(m: dict, ctest_ok: bool, warnings: int) -> dict:
    # 1. Half-Million-Point Parallel Engine & O(N log N) Concave Outline (25 pts)
    t500 = float(m.get("tin_500k_total_ms", 9999.0))
    if t500 <= 420.0:
        s_500k = 13.0
    elif t500 <= 840.0:
        s_500k = round(13.0 * (840.0 - t500) / 420.0, 2)
    else:
        s_500k = 0.0

    s_out = 0.0
    if m.get("outline_20k_ok"):
        s_out += 6.0
        oms = float(m.get("outline_20k_ms", 999.0))
        if oms <= 35.0:
            s_out += 6.0
        elif oms <= 85.0:
            s_out += round(6.0 * (85.0 - oms) / 50.0, 2)
    dim1 = round(s_500k + s_out, 2)

    # 2. Flood Inundation, Phased S-Curve & Borehole 3D IDW Bedrock (25 pts)
    s_fl = 0.0
    if m.get("has_flood"):
        s_fl += 3.0
        if m.get("flood_ok"):
            s_fl += 3.0
        fms = float(m.get("flood_ms", 999.0))
        if fms <= 10.0:
            s_fl += 2.0
    s_ph = 0.0
    if m.get("has_phasing"):
        s_ph += 3.0
        if m.get("phasing_ok"):
            s_ph += 3.0
        pms = float(m.get("phasing_ms", 999.0))
        if pms <= 10.0:
            s_ph += 2.0
    s_bh = 0.0
    if m.get("has_borehole"):
        s_bh += 3.0
        if m.get("borehole_ok"):
            s_bh += 4.0
        bms = float(m.get("borehole_ms", 999.0))
        if bms <= 15.0:
            s_bh += 2.0
    dim2 = round(s_fl + s_ph + s_bh, 2)

    # 3. 3D Translucent Flood Surface + 2D Overlay & Phasing CSV / HTML23 / CLI v10 (20 pts)
    s_3d10 = 10.0 if m.get("has_v10_3d_flood_and_2d") else 0.0
    s_io10 = 10.0 if m.get("has_phasing_csv_and_html23") else 0.0
    dim3 = round(s_3d10 + s_io10, 2)

    # 4. Workstation v10 UI/UX & Interactive Charts (20 pts)
    s_ui9 = 8.0 if (m.get("ui_ok") and m.get("ui_has_v9_features") and ctest_ok) else 0.0
    s_ui10 = 12.0 if m.get("ui_has_v10_features") else 0.0
    dim4 = round(s_ui9 + s_ui10, 2)

    # 5. Engineering Audit & v10 Recursive Iteration Proof (10 pts)
    s_warn = 4.0 if warnings == 0 else max(0.0, 4.0 - 0.5 * warnings)
    s_cross = 3.0 if ((CPP_DIR / "ITERATION_GOAL_V10.md").exists() and (CPP_DIR / "CMakeLists.txt").exists()) else 0.0
    iter_rounds = 0
    if ITER_LOG.exists():
        txt = ITER_LOG.read_text(encoding="utf-8", errors="ignore")
        iter_rounds = min(3, len(re.findall(r"v10\.[1-9]\d*\.\d+", txt)))
    dim5 = round(s_warn + s_cross + float(iter_rounds), 2)

    total = round(dim1 + dim2 + dim3 + dim4 + dim5, 2)
    return {
        "apex_perf_engine": dim1,
        "flood_phasing_borehole": dim2,
        "apex_3d_2d_io": dim3,
        "workstation_v10_ux": dim4,
        "engineering_audit_v10": dim5,
        "total": total,
    }


def compute_scores_v11(m: dict, ctest_ok: bool, warnings: int) -> dict:
    # 1. Adaptive FMA Double-Double Predicates & Thread Scaling Parity (25 pts)
    dim1 = 25.0 if m.get("has_robust_predicates") else 0.0

    # 2. Publication-Grade Vector SVG 1.1 & Paper Benchmark CLI (25 pts)
    s_svg = 15.0 if m.get("has_publication_svg") else 0.0
    s_cli = 10.0 if m.get("has_cli_bin") else 0.0
    dim2 = round(s_svg + s_cli, 2)

    # 3. Reproducible Paper Experiments, Fig 1-6 SVGs, LaTeX Tables & Report (20 pts)
    s_art = 10.0 if (m.get("has_paper_artifacts") and (ROOT / "tools" / "run_paper_experiments.py").exists()) else 0.0
    s_rpt = 10.0 if (ROOT / "docs" / "paper_technical_report.md").exists() else 0.0
    dim3 = round(s_art + s_rpt, 2)

    # 4. Finished Product Polish, 7 Scenarios, EXP_SVG & macOS Bundle Script (20 pts)
    s_ui10 = 8.0 if (m.get("ui_ok") and m.get("ui_has_v10_features") and ctest_ok) else 0.0
    s_ui11 = 12.0 if (m.get("ui_has_v11_features") and (CPP_DIR / "build_macos_app.sh").exists()) else 0.0
    dim4 = round(s_ui10 + s_ui11, 2)

    # 5. Engineering Audit & v11 Recursive Iteration Proof (10 pts)
    s_warn = 4.0 if warnings == 0 else max(0.0, 4.0 - 0.5 * warnings)
    s_cross = 3.0 if ((CPP_DIR / "ITERATION_GOAL_V11.md").exists() and
                      (CPP_DIR / "build_macos_app.sh").exists() and
                      (CPP_DIR / "CMakeLists.txt").exists()) else 0.0
    iter_rounds = 0.0
    if ITER_LOG.exists():
        txt = ITER_LOG.read_text(encoding="utf-8", errors="ignore")
        cnt = len(re.findall(r"v11\.[1-9]\d*\.\d+", txt))
        iter_rounds = min(2, cnt) * 1.5
    dim5 = round(s_warn + s_cross + iter_rounds, 2)

    total = round(dim1 + dim2 + dim3 + dim4 + dim5, 2)
    return {
        "robust_predicates_threads": dim1,
        "publication_svg_cli": dim2,
        "paper_experiments_artifacts": dim3,
        "product_polish_ux": dim4,
        "engineering_audit_v11": dim5,
        "total": total,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--json-out", type=str, default="")
    args = parser.parse_args()

    warnings = 0
    if not args.skip_build:
        rc, out = run(["cmake", "-S", str(CPP_DIR), "-B", str(BUILD_DIR), "-DCMAKE_BUILD_TYPE=Release"])
        if rc != 0:
            print(out)
            sys.exit(1)
        rc, out = run(["cmake", "--build", str(BUILD_DIR), "--clean-first", "-j"])
        warnings = count_project_warnings(out)
        if rc != 0:
            print(out)
            sys.exit(1)

    rc_ctest, out_ctest = run(["ctest", "--test-dir", str(BUILD_DIR), "--output-on-failure"])
    ctest_ok = (rc_ctest == 0)
    if not ctest_ok:
        print(out_ctest)

    bench_bin = BUILD_DIR / "tin_earthwork_benchmark"
    rc_b, out_b = run([str(bench_bin), str(XLSX), "--json"])
    if rc_b != 0:
        print(out_b)
        sys.exit(1)
    metrics = json.loads(out_b)
    scores = compute_scores(metrics, ctest_ok, warnings)
    scores_v4 = compute_scores_v4(metrics, ctest_ok, warnings)
    scores_v5 = compute_scores_v5(metrics, ctest_ok, warnings)
    scores_v6 = compute_scores_v6(metrics, ctest_ok, warnings)
    scores_v7 = compute_scores_v7(metrics, ctest_ok, warnings)
    scores_v8 = compute_scores_v8(metrics, ctest_ok, warnings)
    scores_v9 = compute_scores_v9(metrics, ctest_ok, warnings)
    scores_v10 = compute_scores_v10(metrics, ctest_ok, warnings)
    scores_v11 = compute_scores_v11(metrics, ctest_ok, warnings)

    print("=" * 68)
    print("TIN-CASS-AI-UI v3.0 — Regression Guard Scorecard")
    print("=" * 68)
    print(f"1. Optimality & Accuracy    : {scores['optimality_accuracy']:5.2f} / 30.00  (target >= 29.0)")
    print(f"2. AI Engineering Intel     : {scores['ai_intelligence']:5.2f} / 25.00  (target >= 24.0)")
    print(f"3. Performance & Robustness : {scores['performance_robustness']:5.2f} / 15.00  (target >= 14.0)")
    print(f"4. Southern CASS UI/UX      : {scores['ui_ux']:5.2f} / 20.00  (target >= 19.0)")
    print(f"5. Engineering & Iteration  : {scores['engineering_iteration']:5.2f} / 10.00  (target >=  9.0)")
    print("-" * 68)
    print(f"TOTAL SCORE (v3.0)          : {scores['total']:5.2f} / 100.00 (TARGET >= 95.00)")
    print("=" * 68)
    print("TIN-CASS-AI-UI v4.0 — Regression Guard Scorecard")
    print("=" * 68)
    print(f"1. Core & 10k-Pt Perf       : {scores_v4['core_scale_perf']:5.2f} / 25.00  (target >= 24.0)")
    print(f"2. Constrained Pareto AI    : {scores_v4['constrained_multiobj_ai']:5.2f} / 25.00  (target >= 24.0)")
    print(f"3. Multi-Bench DP & Field   : {scores_v4['multi_bench_field_ai']:5.2f} / 20.00  (target >= 19.0)")
    print(f"4. CAD/3D HUD & UX          : {scores_v4['cad_3d_ux']:5.2f} / 20.00  (target >= 19.0)")
    print(f"5. Engineering & Iteration  : {scores_v4['engineering_iteration']:5.2f} / 10.00  (target >=  9.0)")
    print("-" * 68)
    print(f"TOTAL SCORE (v4.0)          : {scores_v4['total']:5.2f} / 100.00 (TARGET >= 96.00)")
    print("=" * 68)
    print("TIN-CASS-AI-UI v5.0 — All-Terrain Engineering Scorecard")
    print("=" * 68)
    print(f"1. Corridor & Grade AI      : {scores_v5['corridor_ai']:5.2f} / 25.00  (target >= 24.0)")
    print(f"2. Obstacle Haul & Pit Eng  : {scores_v5['obstacle_haul_pit']:5.2f} / 25.00  (target >= 24.0)")
    print(f"3. Batch CLI, LAS & GeoJSON : {scores_v5['cli_las_gis']:5.2f} / 20.00  (target >= 19.0)")
    print(f"4. Southern CASS v5 CAD/UI  : {scores_v5['cad_v5_ux']:5.2f} / 20.00  (target >= 19.0)")
    print(f"5. Engineering & Iteration  : {scores_v5['engineering_iteration']:5.2f} / 10.00  (target >=  9.0)")
    print("-" * 68)
    print(f"TOTAL SCORE (v5.0)          : {scores_v5['total']:5.2f} / 100.00 (TARGET >= 96.00)")
    print("=" * 68)
    print("TIN-CASS-ENG v6.0 — Industrial Workstation Scorecard")
    print("=" * 68)
    print(f"1. Geo-Strata & Bishop Stab : {scores_v6['subgrade_geology_3d']:5.2f} / 25.00  (target >= 24.0)")
    print(f"2. BIM/LandXML/OBJ/STL/3D   : {scores_v6['bim_cad_3d_interchange']:5.2f} / 25.00  (target >= 24.0)")
    print(f"3. O(1) Index & 50k-Pt Perf : {scores_v6['spatial_perf_scale']:5.2f} / 20.00  (target >= 19.0)")
    print(f"4. Industrial CASS v6 UI/UX : {scores_v6['workstation_v6_ux']:5.2f} / 20.00  (target >= 19.0)")
    print(f"5. Engineering & Iteration  : {scores_v6['engineering_audit_v6']:5.2f} / 10.00  (target >=  9.0)")
    print("-" * 68)
    print(f"TOTAL SCORE (v6.0)          : {scores_v6['total']:5.2f} / 100.00 (TARGET >= 96.00)")
    print("=" * 68)
    print("TIN-CASS-BIM v7.0 — Digital Twin & Green Engineering Scorecard")
    print("=" * 68)
    print(f"1. BIM/GIS & glTF 2.0 I/O   : {scores_v7['bim_gis_bidirectional']:5.2f} / 25.00  (target >= 24.0)")
    print(f"2. Stormwater & Carbon ESG  : {scores_v7['hydrology_carbon_eng']:5.2f} / 25.00  (target >= 24.0)")
    print(f"3. PointIndex & 100k Perf   : {scores_v7['mega_scale_perf']:5.2f} / 20.00  (target >= 19.0)")
    print(f"4. Digital Twin CASS v7 UX  : {scores_v7['workstation_v7_ux']:5.2f} / 20.00  (target >= 19.0)")
    print(f"5. Engineering & Iteration  : {scores_v7['engineering_audit_v7']:5.2f} / 10.00  (target >=  9.0)")
    print("-" * 68)
    print(f"TOTAL SCORE (v7.0)          : {scores_v7['total']:5.2f} / 100.00 (TARGET >= 96.00)")
    print("=" * 68)
    print("TIN-CASS-ULTRA v8.0 — Ultra-Scale Civil & Geodesy Scorecard")
    print("=" * 68)
    print(f"1. Storage & Building Pad   : {scores_v8['civil_site_storage_eng']:5.2f} / 25.00  (target >= 24.0)")
    print(f"2. Helmert 4P & Stakeout    : {scores_v8['survey_geodesy_stakeout']:5.2f} / 25.00  (target >= 24.0)")
    print(f"3. Parallel 250k & 3D Clip  : {scores_v8['ultra_scale_parallel']:5.2f} / 20.00  (target >= 19.0)")
    print(f"4. Ultra CASS v8.0 UI/UX    : {scores_v8['workstation_v8_ux']:5.2f} / 20.00  (target >= 19.0)")
    print(f"5. Engineering & Iteration  : {scores_v8['engineering_audit_v8']:5.2f} / 10.00  (target >=  9.0)")
    print("-" * 68)
    print(f"TOTAL SCORE (v8.0)          : {scores_v8['total']:5.2f} / 100.00 (TARGET >= 96.00)")
    print("=" * 68)
    print("TIN-CASS-PRO v9.0 — Municipal, Progress & Geospatial Scorecard")
    print("=" * 68)
    print(f"1. Pipe Trench & Progress   : {scores_v9['trench_progress_eng']:5.2f} / 25.00  (target >= 24.0)")
    print(f"2. Stockpile, LOS & Solar   : {scores_v9['stockpile_viewshed_solar']:5.2f} / 25.00  (target >= 24.0)")
    print(f"3. 2D Overlays & HTML20/CLI : {scores_v9['cad_v9_overlays_io']:5.2f} / 20.00  (target >= 19.0)")
    print(f"4. Pro CASS v9.0 UI/UX      : {scores_v9['workstation_v9_ux']:5.2f} / 20.00  (target >= 19.0)")
    print(f"5. Engineering & Iteration  : {scores_v9['engineering_audit_v9']:5.2f} / 10.00  (target >=  9.0)")
    print("-" * 68)
    print(f"TOTAL SCORE (v9.0)          : {scores_v9['total']:5.2f} / 100.00 (TARGET >= 96.00)")
    print("=" * 68)
    print("TIN-CASS-APEX v10.0 — Million-Tri Engine, Flood & Borehole Scorecard")
    print("=" * 68)
    print(f"1. 500k TIN & O(NlogN) Hull : {scores_v10['apex_perf_engine']:5.2f} / 25.00  (target >= 24.0)")
    print(f"2. Flood, Phasing & Bedrock : {scores_v10['flood_phasing_borehole']:5.2f} / 25.00  (target >= 24.0)")
    print(f"3. 3D/2D Flood & HTML23/CLI : {scores_v10['apex_3d_2d_io']:5.2f} / 20.00  (target >= 19.0)")
    print(f"4. Apex CASS v10.0 UI/UX    : {scores_v10['workstation_v10_ux']:5.2f} / 20.00  (target >= 19.0)")
    print(f"5. Engineering & Iteration  : {scores_v10['engineering_audit_v10']:5.2f} / 10.00  (target >=  9.0)")
    print("-" * 68)
    print(f"TOTAL SCORE (v10.0)         : {scores_v10['total']:5.2f} / 100.00 (TARGET >= 96.00)")
    print("=" * 68)
    print("TIN-CASS-SCHOLAR v11.0 — Finished Product & Paper Rigor Scorecard")
    print("=" * 68)
    print(f"1. Double-Double & Threads  : {scores_v11['robust_predicates_threads']:5.2f} / 25.00  (target >= 24.0)")
    print(f"2. Publication SVG & CLI    : {scores_v11['publication_svg_cli']:5.2f} / 25.00  (target >= 24.0)")
    print(f"3. Paper SVGs/LaTeX/Report  : {scores_v11['paper_experiments_artifacts']:5.2f} / 20.00  (target >= 19.0)")
    print(f"4. Product UX & macOS .app  : {scores_v11['product_polish_ux']:5.2f} / 20.00  (target >= 19.0)")
    print(f"5. Engineering & Iteration  : {scores_v11['engineering_audit_v11']:5.2f} / 10.00  (target >=  9.0)")
    print("-" * 68)
    print(f"TOTAL SCORE (v11.0)         : {scores_v11['total']:5.2f} / 100.00 (TARGET >= 96.00)")
    print(f"Warnings (project src/tests): {warnings} | CTest: {'PASS' if ctest_ok else 'FAIL'}")
    print("Raw metrics:", json.dumps(metrics, ensure_ascii=False))
    print("=" * 68)

    if args.json_out:
        Path(args.json_out).write_text(json.dumps({"metrics": metrics, "scores_v3": scores, "scores_v4": scores_v4, "scores_v5": scores_v5, "scores_v6": scores_v6, "scores_v7": scores_v7, "scores_v8": scores_v8, "scores_v9": scores_v9, "scores_v10": scores_v10, "scores_v11": scores_v11}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
