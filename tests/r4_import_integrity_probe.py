"""R4-v2 无头 Xvfb 数据导入完整性云端探针与对照截图采集脚本（全用纯合成数据）。

注意：文件名不以 ``test_`` 开头，避免被非 GUI pytest 误收集；
由监督者在 Colab Xvfb 环境中运行：

    xvfb-run -a -s "-screen 0 1440x900x24 -dpi 96" \\
        python3 tests/r4_import_integrity_probe.py --out-dir docs/r4_integrity_evidence
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from r3_first_click_probe import _capture_window_png, _create_app, _destroy_app


def _write_synthetic_grid_csv(path: Path, nx: int = 5, ny: int = 5, *, step: float = 10.0, z_base: float = 50.0) -> Path:
    rows = ["点号,X坐标,Y坐标,实测高程"]
    idx = 1
    for iy in range(ny):
        for ix in range(nx):
            z = z_base + 0.05 * ix - 0.03 * iy
            rows.append(f"A{idx:03d},{ix * step:.3f},{iy * step:.3f},{z:.3f}")
            idx += 1
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


def _wait_until(window, predicate, timeout: float = 20.0) -> None:
    deadline = time.perf_counter() + timeout
    while not predicate():
        if time.perf_counter() > deadline:
            raise TimeoutError("等待异步操作超时")
        window.update()
        time.sleep(0.01)
    window.update_idletasks()
    window.update()


def _import_csv_sync(window, csv_path: Path) -> None:
    frame = window.import_frame
    frame.file_var.set(str(csv_path))
    frame._import_file()
    _wait_until(window, lambda: not frame._importing)


def _issue_rows(frame) -> List[List[str]]:
    return [list(frame.tree_issues.item(iid, "values")) for iid in frame.tree_issues.get_children()]


def _point_tuples(points) -> List[tuple]:
    return [(p.id, round(p.x, 6), round(p.y, 6), round(p.z, 6)) for p in points]


def run_probe(out_dir: Path, out_json: Path) -> Dict[str, Any]:
    import tkinter.filedialog as fd
    import tkinter.messagebox as mb
    from core.breaklines import Breakline
    from core.calculator import SurveyPoint
    from utils.data_handler import DataImporter, load_project

    out_dir.mkdir(parents=True, exist_ok=True)
    checks: List[Dict[str, Any]] = []
    screenshots: Dict[str, Any] = {}

    def record(name: str, passed: bool, detail: Dict[str, Any]) -> None:
        checks.append({"name": name, "pass": bool(passed), **detail})

    # =========================================================================
    # 路径 1：A → B 失败（保全旧工程与未保存编辑 + 阻断误算 + 恢复原数据 + 截图 1）
    # =========================================================================
    with tempfile.TemporaryDirectory(prefix="tin_r4_p1_") as td:
        td_path = Path(td)
        window, dialogs, originals = _create_app(td_path, geometry="1360x840+20+20")
        try:
            window.project_name = "纯合成站场A_完整性验证"
            frame = window.import_frame

            site_a = _write_synthetic_grid_csv(td_path / "synthetic_site_A.csv", 5, 5, step=10.0, z_base=50.0)
            _import_csv_sync(window, site_a)
            frame.update_survey_point_at(0, z=55.555)
            frame._confirm_points()
            window.boundary_frame._create_auto_boundary()
            window.boundary_frame._confirm_boundary()
            saved_boundary = list(window.boundary)

            window._goto_step(0)
            window.update_idletasks()
            window.update()

            # 1a. 空文件失败
            site_b_empty = td_path / "synthetic_site_B_empty.csv"
            site_b_empty.write_text("", encoding="utf-8")
            dialogs.clear()
            _import_csv_sync(window, site_b_empty)
            frame._confirm_points()
            window._on_points_loaded(frame.points)
            edit_blocked = False
            try:
                frame.update_survey_point_at(0, z=99.0)
            except RuntimeError:
                edit_blocked = True
            record(
                "path1_ab_empty_fail_preserved",
                (
                    frame._import_state == "error"
                    and str(frame.confirm_btn.cget("state")) == "disabled"
                    and bool(frame.error_banner.winfo_manager())
                    and bool(frame.restore_btn.winfo_manager())
                    and frame.loaded_source == str(site_a)
                    and len(frame.points) == 25
                    and abs(frame.points[0].z - 55.555) < 1e-9
                    and window.boundary == saved_boundary
                    and window.notebook.index("current") == 0
                    and edit_blocked
                ),
                {
                    "import_state": frame._import_state,
                    "confirm_btn_state": str(frame.confirm_btn.cget("state")),
                    "loaded_source": Path(frame.loaded_source or "").name,
                    "points_count": len(frame.points),
                    "unsaved_edit_z0": frame.points[0].z,
                    "boundary_preserved": window.boundary == saved_boundary,
                    "tab_index": window.notebook.index("current"),
                    "edit_blocked": edit_blocked,
                },
            )

            # 1b. 缺列 0 有效点文件失败 + 采集对照截图 r4_ab_fail_preserved.png
            site_b_missing = td_path / "synthetic_site_B_missing_cols.csv"
            site_b_missing.write_text("点名,备注\nK1,缺坐标列\nK2,纯文本行\n", encoding="utf-8")
            dialogs.clear()
            _import_csv_sync(window, site_b_missing)
            frame.set_mapping_expanded(True)
            frame._confirm_points()
            window.update_idletasks()
            window.update()

            shot1 = _capture_window_png(window, out_dir / "r4_ab_fail_preserved.png")
            screenshots["ab_fail_preserved"] = shot1

            record(
                "path1_ab_missing_cols_fail_preserved",
                (
                    frame._import_state == "error"
                    and str(frame.confirm_btn.cget("state")) == "disabled"
                    and bool(frame.restore_btn.winfo_manager())
                    and frame.loaded_source == str(site_a)
                    and len(frame.points) == 25
                    and abs(frame.points[0].z - 55.555) < 1e-9
                    and window.notebook.index("current") == 0
                    and "synthetic_site_A.csv" in frame.stats_var.get()
                    and "synthetic_site_B_missing_cols.csv" in frame.stats_var.get()
                ),
                {
                    "import_state": frame._import_state,
                    "stats_text": frame.stats_var.get(),
                    "banner_title": frame.error_banner_title_var.get(),
                    "restore_btn_visible": bool(frame.restore_btn.winfo_manager()),
                },
            )

            # 1c. 点击“恢复原数据”显式切回 A 并正常进入下一步
            restored = frame.restore_previous_data()
            frame._confirm_points()
            record(
                "path1_restore_previous_data",
                (
                    restored is True
                    and frame._import_state == "loaded"
                    and frame.file_var.get() == str(site_a)
                    and str(frame.confirm_btn.cget("state")) == "normal"
                    and not frame.error_banner.winfo_manager()
                    and window.notebook.index("current") == 1
                    and abs(window.points[0].z - 55.555) < 1e-9
                ),
                {
                    "restored": restored,
                    "file_var": Path(frame.file_var.get()).name,
                    "import_state": frame._import_state,
                    "tab_index": window.notebook.index("current"),
                },
            )
        finally:
            _destroy_app(window, originals)

    # =========================================================================
    # 路径 2：01:46 #2 闭环（导入中禁浏览 + 强改路径重置 + 过期回调 + 手改路径 + 打开工程同步）
    # =========================================================================
    with tempfile.TemporaryDirectory(prefix="tin_r4_p2_") as td:
        td_path = Path(td)
        window, dialogs, originals = _create_app(td_path, geometry="1360x840+20+20")
        orig_import_desc = DataImporter.__dict__["import_file"]
        orig_askopen = fd.askopenfilename
        real_import = DataImporter.import_file
        entered = threading.Event()
        release = threading.Event()
        try:
            frame = window.import_frame
            site_a = _write_synthetic_grid_csv(td_path / "synthetic_A.csv", 4, 4, step=10.0, z_base=40.0)
            site_b = _write_synthetic_grid_csv(td_path / "synthetic_B_slow.csv", 3, 3, step=5.0, z_base=80.0)
            site_c = _write_synthetic_grid_csv(td_path / "synthetic_C.csv", 3, 3, step=8.0, z_base=90.0)
            _import_csv_sync(window, site_a)
            frame._confirm_points()
            window._goto_step(0)

            def gated_import(filepath: str):
                if Path(filepath).name == "synthetic_B_slow.csv":
                    entered.set()
                    release.wait(timeout=10.0)
                return real_import(filepath)

            DataImporter.import_file = staticmethod(gated_import)
            browse_hits: List[bool] = []
            fd.askopenfilename = lambda *a, **k: browse_hits.append(True) or str(site_c)

            frame.file_var.set(str(site_b))
            frame._import_file()
            got_gate = entered.wait(timeout=5.0)
            stale_gen = frame._import_generation

            dialogs.clear()
            browse_state = str(frame.browse_btn.cget("state"))
            entry_state = str(frame.file_entry.cget("state"))
            frame._browse_file()
            frame._confirm_points()
            window._on_points_loaded(frame.points)
            frame._apply_mapping()
            loading_edit_blocked = False
            try:
                frame.add_survey_point(SurveyPoint("X1", 1.0, 2.0, 3.0))
            except RuntimeError:
                loading_edit_blocked = True

            record(
                "path2_loading_locks_browse_entry_confirm_map_edit",
                (
                    got_gate
                    and frame._importing is True
                    and frame._import_state == "loading"
                    and browse_state == "disabled"
                    and entry_state == "readonly"
                    and browse_hits == []
                    and str(frame.confirm_btn.cget("state")) == "disabled"
                    and str(frame.apply_map_btn.cget("state")) == "disabled"
                    and window.notebook.index("current") == 0
                    and loading_edit_blocked
                ),
                {
                    "entered_gate": got_gate,
                    "browse_btn_state": browse_state,
                    "file_entry_state": entry_state,
                    "browse_dialog_opened": bool(browse_hits),
                    "loading_edit_blocked": loading_edit_blocked,
                },
            )

            # 强行在途篡改路径框为 C，放行 B 后验证自动重置回 B 真实路径
            frame.file_var.set(str(site_c))
            release.set()
            _wait_until(window, lambda: not frame._importing)
            record(
                "path2_in_flight_path_tamper_reset_to_real_source",
                (
                    frame.file_var.get() == str(site_b)
                    and frame.loaded_source == str(site_b)
                    and str(frame.browse_btn.cget("state")) == "normal"
                    and str(frame.file_entry.cget("state")) == "normal"
                ),
                {
                    "file_var_after_complete": Path(frame.file_var.get()).name,
                    "loaded_source": Path(frame.loaded_source or "").name,
                },
            )

            # 注入过期错误回调必须静默丢弃
            frame._on_import_error("过期错误不应覆盖B", gen=stale_gen - 1, source_path=str(site_a))
            stale_dropped = frame._import_state == "loaded" and frame.loaded_source == str(site_b)

            # 确认 B 并保存工程，随后手改路径框为 C 不点导入 -> 全程阻断但导入按钮可用
            frame._confirm_points()
            pts_b_snap = _point_tuples(window.points)
            proj_b = td_path / "synthetic_proj_B.tinproj.json"
            window.save_project_to(str(proj_b))

            window._goto_step(0)
            frame.file_var.set(str(site_c))
            mismatch_detected = frame.has_unimported_path_change()
            confirm_disabled = str(frame.confirm_btn.cget("state")) == "disabled"
            import_still_normal = str(frame.import_btn.cget("state")) == "normal"
            frame._confirm_points()
            window._on_points_loaded(frame.points)
            mismatch_blocked_nav = window.notebook.index("current") == 0

            # 打开工程清除残留旧 CSV 路径
            window.load_project_from(str(proj_b))
            open_cleared_path = (
                frame.file_var.get() == str(proj_b)
                and not frame.has_unimported_path_change()
                and _point_tuples(window.points) == pts_b_snap
            )
            record(
                "path2_unimported_path_mismatch_and_project_open_sync",
                (
                    stale_dropped
                    and mismatch_detected
                    and confirm_disabled
                    and import_still_normal
                    and mismatch_blocked_nav
                    and open_cleared_path
                ),
                {
                    "stale_dropped": stale_dropped,
                    "mismatch_detected": mismatch_detected,
                    "confirm_disabled": confirm_disabled,
                    "import_still_normal": import_still_normal,
                    "mismatch_blocked_nav": mismatch_blocked_nav,
                    "open_cleared_path": open_cleared_path,
                },
            )
        finally:
            DataImporter.import_file = orig_import_desc
            fd.askopenfilename = orig_askopen
            release.set()
            time.sleep(0.05)
            _destroy_app(window, originals)

    # =========================================================================
    # 路径 3：01:46 #1 闭环 + 跳行后编辑留存提示 + 真实工程保存重读零污染 + 截图 2
    # =========================================================================
    with tempfile.TemporaryDirectory(prefix="tin_r4_p3_") as td:
        td_path = Path(td)
        window, dialogs, originals = _create_app(td_path, geometry="1360x840+20+20")
        try:
            window.project_name = "纯合成跳行与隔离验证"
            frame = window.import_frame

            # 3a. 先建立已确认工程 A（边界 + 挖空区 + 特征线 + 算量结果 + 未保存编辑）
            site_a = _write_synthetic_grid_csv(td_path / "committed_A.csv", 5, 5, step=10.0, z_base=50.0)
            _import_csv_sync(window, site_a)
            frame._confirm_points()
            window._goto_step(0)
            frame.update_survey_point_at(0, z=55.555)
            window._goto_step(1)
            boundary_a = [(0.0, 0.0), (40.0, 0.0), (40.0, 40.0), (0.0, 40.0)]
            holes_a = [[(15.0, 15.0), (25.0, 15.0), (25.0, 25.0), (15.0, 25.0)]]
            breaklines_a = [Breakline([(0.0, 10.0, None), (40.0, 10.0, None)], name="BL_A")]
            window.boundary_frame.set_boundary(boundary_a)
            window.boundary_frame.set_holes(holes_a)
            window.boundary_frame.set_breaklines(breaklines_a)
            window.boundary_frame._confirm_boundary()
            cf = window.calc_frame
            cf.design_elevation_var.set(50.05)
            cf.start_calculation()
            _wait_until(window, lambda: cf.result is not None, timeout=30.0)

            snap_pts_a = _point_tuples(window.points)
            snap_area_a = float(cf.result.computed_area)
            snap_cut_a = float(cf.result.total_cut)
            snap_fill_a = float(cf.result.total_fill)

            # 3b. 回到步骤 1 导入含 2 条跳行的候选 B，并对候选 B 改点/增点/平移/互换
            window._goto_step(0)
            skip_csv = td_path / "synthetic_skipped_rows.csv"
            skip_csv.write_text(
                "\n".join([
                    "点号,X坐标,Y坐标,实测高程",
                    "S1,0.000,0.000,70.100",
                    "S_BAD1,10.000,NaN,70.200",
                    "S2,20.000,0.000,70.300",
                    "S_BAD2,BAD_X,10.000,70.400",
                    "S3,0.000,10.000,70.500",
                    "S4,10.000,10.000,70.600",
                    "S5,20.000,10.000,70.700",
                    "S6,0.000,20.000,70.800",
                    "S7,10.000,20.000,70.900",
                    "S8,20.000,20.000,71.000",
                    "S9,15.000,15.000,70.500",
                ]) + "\n",
                encoding="utf-8",
            )
            _import_csv_sync(window, skip_csv)
            frame.set_mapping_expanded(True)

            frame.update_survey_point_at(0, z=77.770)
            frame.add_survey_point(SurveyPoint("S_EDIT_ADD", 5.0, 5.0, 70.450))
            frame.apply_coordinate_offset(100.0, 200.0, 5.0)
            frame.swap_xy()
            window.update_idletasks()
            window.update()

            shot2 = _capture_window_png(window, out_dir / "r4_skip_persists_after_edit.png")
            screenshots["skip_persists_after_edit"] = shot2

            rows_after_edit = _issue_rows(frame)
            fmt_count = sum(1 for r in rows_after_edit if r and r[0] == "格式错误")
            record(
                "path3_skipped_rows_persist_after_edits",
                (
                    len(frame.points) == 10
                    and fmt_count == 2
                    and len(frame._skipped_row_messages()) == 2
                    and bool(frame.error_banner.winfo_manager())
                    and bool(frame.restore_btn.winfo_manager())
                ),
                {
                    "points_count": len(frame.points),
                    "format_error_rows_in_tree": fmt_count,
                    "banner_visible": bool(frame.error_banner.winfo_manager()),
                    "restore_btn_visible": bool(frame.restore_btn.winfo_manager()),
                },
            )

            # 3c. 对跳行确认点“否” -> 保存工程重读校验 100% 为 A（零污染）
            prompts: List[Dict[str, str]] = []
            mb.askyesno = lambda title="", message="", **kw: (
                prompts.append({"title": str(title), "message": str(message)}) or False
            )
            frame._confirm_points()
            saved_a = td_path / "disk_check_A.tinproj.json"
            window.save_project_to(str(saved_a))
            reloaded_a = load_project(str(saved_a))
            a_unpolluted = (
                window.notebook.index("current") == 0
                and _point_tuples(window.points) == snap_pts_a
                and window.boundary == boundary_a
                and window.holes == holes_a
                and len(window.boundary_frame.breaklines) == 1
                and cf.result is not None
                and abs(cf.result.computed_area - snap_area_a) < 1e-9
                and abs(cf.result.total_cut - snap_cut_a) < 1e-9
                and abs(cf.result.total_fill - snap_fill_a) < 1e-9
                and _point_tuples(reloaded_a["points"]) == snap_pts_a
                and reloaded_a["boundary"] == boundary_a
                and reloaded_a["holes"] == holes_a
            )
            record(
                "path3_candidate_edits_zero_pollution_and_disk_reload_a",
                a_unpolluted,
                {
                    "disk_points_match_a": _point_tuples(reloaded_a["points"]) == snap_pts_a,
                    "disk_boundary_match_a": reloaded_a["boundary"] == boundary_a,
                    "disk_holes_match_a": reloaded_a["holes"] == holes_a,
                    "calc_area_preserved": round(float(cf.result.computed_area), 3) if cf.result else None,
                    "prompt_listed_2_skipped": bool(prompts and "2 条" in prompts[0]["message"]),
                },
            )

            # 3d. 点“是”后才真正切换为编辑后的 B 并落盘验证
            expected_b = _point_tuples(frame.points)
            mb.askyesno = lambda title="", message="", **kw: True
            frame._confirm_points()
            saved_b = td_path / "disk_check_B.tinproj.json"
            window.save_project_to(str(saved_b))
            reloaded_b = load_project(str(saved_b))
            record(
                "path3_explicit_yes_switches_to_edited_b_on_disk",
                (
                    window.notebook.index("current") == 1
                    and _point_tuples(window.points) == expected_b
                    and _point_tuples(reloaded_b["points"]) == expected_b
                    and cf.result is None
                ),
                {
                    "switched_points_match_b": _point_tuples(window.points) == expected_b,
                    "disk_points_match_b": _point_tuples(reloaded_b["points"]) == expected_b,
                    "old_calc_invalidated": cf.result is None,
                },
            )
        finally:
            _destroy_app(window, originals)

    # =========================================================================
    # 路径 4：一般离群值不误锁 + 正常合成算量回归
    # =========================================================================
    with tempfile.TemporaryDirectory(prefix="tin_r4_p4_") as td:
        td_path = Path(td)
        window, dialogs, originals = _create_app(td_path, geometry="1360x840+20+20")
        try:
            frame = window.import_frame
            outlier_rows = ["点号,X坐标,Y坐标,实测高程"]
            for i in range(12):
                outlier_rows.append(f"O{i+1},{i * 5.0},{(i % 3) * 5.0},50.0")
            outlier_rows.append("O1,0.0,0.0,50.0")
            outlier_rows.append("O99,60.0,10.0,250.0")
            outlier_csv = td_path / "synthetic_outliers.csv"
            outlier_csv.write_text("\n".join(outlier_rows) + "\n", encoding="utf-8")
            _import_csv_sync(window, outlier_csv)

            ask_hits: List[bool] = []
            mb.askyesno = lambda *a, **k: ask_hits.append(True) or False
            frame._confirm_points()
            record(
                "path4_outliers_and_duplicates_do_not_block",
                ask_hits == [] and window.notebook.index("current") == 1,
                {"askyesno_called": bool(ask_hits), "tab_index": window.notebook.index("current")},
            )

            window._goto_step(0)
            clean_csv = _write_synthetic_grid_csv(td_path / "synthetic_clean_calc.csv", 5, 5, step=10.0, z_base=50.0)
            _import_csv_sync(window, clean_csv)
            frame._confirm_points()
            window.boundary_frame._create_auto_boundary()
            window.boundary_frame._confirm_boundary()
            cf = window.calc_frame
            cf.design_elevation_var.set(50.05)
            cf.start_calculation()
            _wait_until(window, lambda: cf.result is not None, timeout=30.0)
            record(
                "path4_normal_import_to_calc_regression",
                (
                    cf.result is not None
                    and abs(cf.result.computed_area - 1600.0) < 1e-3
                    and cf.result.total_cut > 0.0
                    and cf.result.total_fill > 0.0
                ),
                {
                    "computed_area_m2": round(float(cf.result.computed_area), 3),
                    "total_cut_m3": round(float(cf.result.total_cut), 3),
                    "total_fill_m3": round(float(cf.result.total_fill), 3),
                },
            )
        finally:
            _destroy_app(window, originals)

    report = {
        "summary": {
            "total_checks": len(checks),
            "passed_checks": sum(1 for c in checks if c["pass"]),
            "all_passed": all(c["pass"] for c in checks),
            "screenshots_count": len(screenshots),
        },
        "checks": checks,
        "screenshots": screenshots,
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="R4-v2 数据导入完整性云端探针与对照截图采集")
    parser.add_argument("--out-dir", type=Path, required=True, help="输出目录（保存 2 张截图与 JSON 报告）")
    parser.add_argument("--out-json", type=Path, default=None, help="可选自定义 JSON 输出路径")
    args = parser.parse_args(argv)
    out_json = args.out_json or (args.out_dir / "r4_import_integrity_matrix.json")
    report = run_probe(args.out_dir, out_json)
    print(json.dumps(report["summary"], ensure_ascii=False))
    return 0 if report["summary"]["all_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
