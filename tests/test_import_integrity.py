"""R4-v2 数据导入完整性与防误算回归测试（全部采用纯合成样例，以真实数据与落盘重读验收）。

覆盖 5 类高影响路径 + 防误伤回归：
1. A→B 导入失败（空文件/缺列 0 有效点）：保全原工程 A、未保存编辑与旧边界，锁定“进入下一步”，
   提供“恢复原数据”显式切回 A；
2. A→B 导入中异步竞态 & 乱序过期异步回调：加载中锁定浏览/路径/确认/映射/编辑，
   线程安全 queue.Queue + 递增代数令牌彻底屏蔽过期回调；
3. 读取时跳行/格式错误：编辑/增删/平移/互换其他有效点后跳行提示持续留存，确认进入下一步时明确弹窗
   列出跳行明细由用户知情抉择，改对列映射或重导干净文件后自然消除；
4. 【01:46 #1 旁路】候选预览态编辑与列重映射严格隔离：在已确认工程 A（含自定义边界/挖空区/特征线/
   已完成算量结果/未保存编辑）上预览含跳行的 B 并对 B 改点/增点/平移/互换后点“否”，
   真实数据与 save_project_to → load_project 落盘重读均为零污染 A；显式点“是”后才切换为 B；
   点“恢复原数据”可一键放弃候选预览回到 A 并继续正常编辑同步；
5. 【01:46 #2 旁路】路径栏与真实点集强一致：导入中禁浏览与只读路径、完成后强制同步真实路径、
   手改路径未导入全程阻断确认/映射/编辑但保持导入按钮可用、打开工程自动清掉残留旧路径。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import List

import pytest

from core.breaklines import Breakline
from core.calculator import SurveyPoint
from utils.data_handler import DataImporter, load_project

pytestmark = pytest.mark.gui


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


def _wait_until(window, predicate, timeout: float = 15.0) -> None:
    deadline = time.perf_counter() + timeout
    while not predicate():
        if time.perf_counter() > deadline:
            raise TimeoutError("等待异步导入/计算完成超时")
        window.update()
        time.sleep(0.01)
    window.update_idletasks()
    window.update()


def _import_csv_sync(window, csv_path: Path) -> None:
    frame = window.import_frame
    frame.file_var.set(str(csv_path))
    frame._import_file()
    _wait_until(window, lambda: not frame._importing)


def _issue_rows(frame) -> List[tuple]:
    return [tuple(frame.tree_issues.item(iid, "values")) for iid in frame.tree_issues.get_children()]


def _point_tuples(points: List[SurveyPoint]) -> List[tuple]:
    return [(p.id, round(p.x, 6), round(p.y, 6), round(p.z, 6)) for p in points]


def test_ab_import_failure_preserves_old_project_and_blocks_confirm(main_window, tmp_path, monkeypatch):
    app = main_window
    frame = app.import_frame
    dialogs = []
    for kind in ("showinfo", "showwarning", "showerror"):
        monkeypatch.setattr(
            f"tkinter.messagebox.{kind}",
            lambda title="", msg="", _k=kind, **kw: dialogs.append((_k, str(title), str(msg))) or "ok",
        )

    # 1. 导入合成 A，做未保存编辑并建立边界与计算页（模拟已有工程/未保存工作）
    site_a = _write_synthetic_grid_csv(tmp_path / "site_A.csv", 5, 5, step=10.0, z_base=50.0)
    _import_csv_sync(app, site_a)
    assert frame._import_state == "loaded"
    assert frame.loaded_source == str(site_a)
    assert len(frame.points) == 25
    assert "site_A.csv" in frame.stats_var.get()

    frame.update_survey_point_at(0, z=55.555)
    frame._confirm_points()
    assert app.notebook.index("current") == 1
    app.boundary_frame._create_auto_boundary()
    app.boundary_frame._confirm_boundary()
    assert app.notebook.index("current") == 2
    saved_boundary = list(app.boundary)
    assert len(saved_boundary) == 4
    assert app.calc_frame is not None

    # 回到步骤 1，尝试导入 2 类损坏 B（空文件 + 缺列 0 有效点文件）
    app._goto_step(0)
    assert app.notebook.index("current") == 0

    site_b_empty = tmp_path / "site_B_empty.csv"
    site_b_empty.write_text("", encoding="utf-8")
    site_b_missing = tmp_path / "site_B_missing_cols.csv"
    site_b_missing.write_text("点名,备注\nK1,缺坐标\nK2,空记录\n", encoding="utf-8")

    for bad_file in (site_b_empty, site_b_missing):
        dialogs.clear()
        _import_csv_sync(app, bad_file)

        # 断言：进入 error 态、按钮禁用、原数据 A 与未保存编辑与旧边界毫发无损
        assert frame._import_state == "error"
        assert str(frame.confirm_btn.cget("state")) == "disabled"
        assert str(frame.apply_map_btn.cget("state")) == "disabled"
        assert str(frame.auto_map_btn.cget("state")) == "disabled"
        assert frame.error_banner.winfo_manager()
        assert frame.restore_btn.winfo_manager()
        assert frame.loaded_source == str(site_a)
        assert len(frame.points) == 25
        assert frame.points[0].z == pytest.approx(55.555)
        assert app.boundary == saved_boundary
        assert bad_file.name in frame.stats_var.get()
        assert "site_A.csv" in frame.stats_var.get()

        # 断言：无法把 A 以 B 名义送入下一步（含 main.py 入口纵深防御）
        frame._confirm_points()
        assert app.notebook.index("current") == 0
        assert any(k == "showwarning" and "阻止" in title for k, title, _ in dialogs)

        app._on_points_loaded(frame.points)
        assert app.notebook.index("current") == 0
        assert app.boundary == saved_boundary

        # 失败态下禁止程序化误改原测点
        with pytest.raises(RuntimeError):
            frame.update_survey_point_at(0, z=99.0)
        assert frame.points[0].z == pytest.approx(55.555)

    # 2. 点击“恢复原数据”显式切回 A，路径/状态/检查表/确认按钮完全恢复
    assert frame.restore_previous_data() is True
    assert frame._import_state == "loaded"
    assert frame.file_var.get() == str(site_a)
    assert frame.loaded_source == str(site_a)
    assert str(frame.confirm_btn.cget("state")) == "normal"
    assert str(frame.apply_map_btn.cget("state")) == "normal"
    assert not frame.error_banner.winfo_manager()
    assert "site_A.csv" in frame.stats_var.get()

    # 恢复后可正常进入边界页，且保留了先前未保存的 55.555 编辑
    frame._confirm_points()
    assert app.notebook.index("current") == 1
    assert app.points[0].z == pytest.approx(55.555)


def test_ab_loading_blocks_actions_and_drops_stale_async_callbacks(main_window, tmp_path, monkeypatch):
    app = main_window
    frame = app.import_frame
    dialogs = []
    for kind in ("showinfo", "showwarning", "showerror"):
        monkeypatch.setattr(
            f"tkinter.messagebox.{kind}",
            lambda title="", msg="", _k=kind, **kw: dialogs.append((_k, str(title), str(msg))) or "ok",
        )

    site_a = _write_synthetic_grid_csv(tmp_path / "site_A.csv", 4, 4, step=10.0, z_base=40.0)
    site_b = _write_synthetic_grid_csv(tmp_path / "site_B_slow.csv", 3, 3, step=5.0, z_base=80.0)
    _import_csv_sync(app, site_a)
    assert len(frame.points) == 16

    entered = threading.Event()
    release = threading.Event()
    real_import = DataImporter.import_file

    def gated_import(filepath: str):
        if Path(filepath).name == "site_B_slow.csv":
            entered.set()
            release.wait(timeout=10.0)
        return real_import(filepath)

    monkeypatch.setattr(DataImporter, "import_file", staticmethod(gated_import))

    try:
        frame.file_var.set(str(site_b))
        frame._import_file()
        assert entered.wait(timeout=5.0), "异步导入线程未进入门控点"

        # 导入中状态校验：按钮/浏览/输入框锁定，确认/映射/编辑与 main.py 入口均被拦截
        assert frame._importing is True
        assert frame._import_state == "loading"
        assert str(frame.confirm_btn.cget("state")) == "disabled"
        assert str(frame.apply_map_btn.cget("state")) == "disabled"
        assert str(frame.browse_btn.cget("state")) == "disabled"
        assert str(frame.file_entry.cget("state")) == "readonly"
        stale_gen = frame._import_generation

        frame._confirm_points()
        assert app.notebook.index("current") == 0
        app._on_points_loaded(frame.points)
        assert app.notebook.index("current") == 0

        dialogs.clear()
        frame._apply_mapping()
        assert any(k == "showwarning" and "正在导入" in title for k, title, _ in dialogs)

        with pytest.raises(RuntimeError):
            frame.add_survey_point(SurveyPoint("X1", 1.0, 2.0, 3.0))
        with pytest.raises(RuntimeError):
            frame.update_survey_point_at(0, z=12.3)

        # 递增代数令牌载入新数据 C，随后放行旧 B 线程并额外注入过期错误回调：旧回调必须全部丢弃
        pts_c = [
            SurveyPoint("C1", 0.0, 0.0, 60.0),
            SurveyPoint("C2", 20.0, 0.0, 60.5),
            SurveyPoint("C3", 0.0, 20.0, 61.0),
            SurveyPoint("C4", 20.0, 20.0, 61.5),
        ]
        frame.load_points(pts_c, source="工程C_合成")
        assert frame._import_generation == stale_gen + 1
        assert frame._import_state == "loaded"
        assert frame.loaded_source == "工程C_合成"

        release.set()
        _wait_until(window=app, predicate=lambda: frame._import_thread is None or not frame._import_thread.is_alive())
        app.update_idletasks()
        app.update()
        # 显式注入过期错误回调也必须被静默丢弃
        frame._on_import_error("过期错误不应生效", gen=stale_gen, source_path=str(site_b))

        assert frame._import_state == "loaded"
        assert frame.loaded_source == "工程C_合成"
        assert [p.id for p in frame.points] == ["C1", "C2", "C3", "C4"]
        assert str(frame.confirm_btn.cget("state")) == "normal"
    finally:
        release.set()
        time.sleep(0.05)


def test_skipped_rows_persist_after_edits_require_explicit_confirm_and_clear_on_remap(main_window, tmp_path, monkeypatch):
    app = main_window
    frame = app.import_frame
    monkeypatch.setattr("tkinter.messagebox.showinfo", lambda *a, **k: "ok")
    monkeypatch.setattr("tkinter.messagebox.showwarning", lambda *a, **k: "ok")
    monkeypatch.setattr("tkinter.messagebox.showerror", lambda *a, **k: "ok")

    # 1. 导入含 2 条畸形跳行的纯合成 CSV（9 个有效点 + 第2行 NaN + 第4行非数字）
    skip_csv = tmp_path / "site_with_skipped.csv"
    skip_csv.write_text(
        "\n".join([
            "点号,X坐标,Y坐标,实测高程",
            "S1,0.0,0.0,50.1",
            "S_BAD1,10.0,NaN,50.2",
            "S2,20.0,0.0,50.3",
            "S_BAD2,BAD_X,10.0,50.4",
            "S3,0.0,10.0,50.5",
            "S4,10.0,10.0,50.6",
            "S5,20.0,10.0,50.7",
            "S6,0.0,20.0,50.8",
            "S7,10.0,20.0,50.9",
            "S8,20.0,20.0,51.0",
            "S9,15.0,15.0,50.5",
        ]) + "\n",
        encoding="utf-8",
    )
    _import_csv_sync(app, skip_csv)
    assert len(frame.points) == 9
    assert len(frame._import_skipped_issues["format_errors"]) == 2
    assert frame.error_banner.winfo_manager()

    # 2. 对其他有效点执行修改/新增/平移/互换后，跳行提示绝不能消失
    frame.update_survey_point_at(0, z=50.99)
    assert len(frame._skipped_row_messages()) == 2
    assert frame.error_banner.winfo_manager()
    assert sum(1 for k, _ in _issue_rows(frame) if k == "格式错误") == 2

    frame.add_survey_point(SurveyPoint("S_ADD", 5.0, 5.0, 50.4))
    assert len(frame._skipped_row_messages()) == 2
    assert frame.error_banner.winfo_manager()

    frame.apply_coordinate_offset(1.0, 2.0, 0.0)
    assert len(frame._skipped_row_messages()) == 2
    assert sum(1 for k, _ in _issue_rows(frame) if k == "格式错误") == 2

    monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **k: False)
    frame.swap_xy()
    assert len(frame._skipped_row_messages()) == 2
    assert frame.error_banner.winfo_manager()

    # 3. 确认进入下一步时必须弹窗列出跳行明细：选“否”拦回，选“是”明确知情放行
    prompts = []
    monkeypatch.setattr(
        "tkinter.messagebox.askyesno",
        lambda title="", msg="", **k: prompts.append((str(title), str(msg))) or False,
    )
    frame._confirm_points()
    assert app.notebook.index("current") == 0
    assert len(prompts) == 1
    assert "跳过" in prompts[0][0]
    assert "2 条" in prompts[0][1]
    assert "第2行" in prompts[0][1] and "第4行" in prompts[0][1]

    monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **k: True)
    frame._confirm_points()
    assert app.notebook.index("current") == 1

    # 4. 改对列映射后，原格式跳行提示自动清除且不再弹窗拦截
    app._goto_step(0)
    remap_csv = tmp_path / "site_remap.csv"
    remap_csv.write_text(
        "\n".join([
            "点号,X坐标,Y坐标,实测高程,备用高程",
            "M1,0.0,0.0,50.0,50.0",
            "M2,10.0,0.0,NaN,50.2",
            "M3,0.0,10.0,50.3,50.3",
            "M4,10.0,10.0,50.4,50.4",
        ]) + "\n",
        encoding="utf-8",
    )
    _import_csv_sync(app, remap_csv)
    assert len(frame.points) == 3
    assert len(frame._skipped_row_messages()) == 1

    frame.set_mapping_source("z", "备用高程")
    frame._apply_mapping()
    assert len(frame.points) == 4
    assert frame._skipped_row_messages() == []
    assert not frame.error_banner.winfo_manager()

    ask_called = []
    monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **k: ask_called.append(True) or False)
    frame._confirm_points()
    assert ask_called == []
    assert app.notebook.index("current") == 1


def test_candidate_preview_edits_never_pollute_committed_project_a(main_window, tmp_path, monkeypatch):
    """01:46 #1 闭环：已确认工程 A（边界/孔/特征线/算量结果/未保存编辑）下预览编辑跳行 B 并点“否”，
    真实内存状态与落盘重读必须 100% 为 A；点“是”后才切换为编辑后的 B；放弃预览恢复 A 后编辑正常同步。
    """
    app = main_window
    frame = app.import_frame
    monkeypatch.setattr("tkinter.messagebox.showinfo", lambda *a, **k: "ok")
    monkeypatch.setattr("tkinter.messagebox.showwarning", lambda *a, **k: "ok")
    monkeypatch.setattr("tkinter.messagebox.showerror", lambda *a, **k: "ok")

    # 1. 构造完整已确认工程 A：边界 + 挖空区 + 特征线 + 已完成算量结果 + 未保存编辑
    site_a = _write_synthetic_grid_csv(tmp_path / "committed_A.csv", 5, 5, step=10.0, z_base=50.0)
    _import_csv_sync(app, site_a)
    frame._confirm_points()
    assert frame._candidate_unconfirmed is False

    # 在已确认态下对 A 做一次未保存编辑（此时应同步到 app.points 且 _dirty=True）
    app._goto_step(0)
    frame.update_survey_point_at(0, z=55.555)
    assert app._dirty is True
    assert app.points[0].z == pytest.approx(55.555)

    # 设置边界、挖空区、特征线并跑完算量
    app._goto_step(1)
    boundary_a = [(0.0, 0.0), (40.0, 0.0), (40.0, 40.0), (0.0, 40.0)]
    holes_a = [[(15.0, 15.0), (25.0, 15.0), (25.0, 25.0), (15.0, 25.0)]]
    breaklines_a = [Breakline([(0.0, 10.0, None), (40.0, 10.0, None)], name="BL_A")]
    app.boundary_frame.set_boundary(boundary_a)
    app.boundary_frame.set_holes(holes_a)
    app.boundary_frame.set_breaklines(breaklines_a)
    app.boundary_frame._confirm_boundary()
    cf = app.calc_frame
    cf.design_elevation_var.set(50.05)
    cf.start_calculation()
    _wait_until(app, lambda: cf.result is not None, timeout=30.0)

    snap_pts_a = _point_tuples(app.points)
    snap_area_a = float(cf.result.computed_area)
    snap_cut_a = float(cf.result.total_cut)
    snap_fill_a = float(cf.result.total_fill)
    assert snap_area_a == pytest.approx(1500.0, rel=1e-4)  # 40*40 - 10*10

    # 2. 回到步骤 1 导入含 2 条跳行的候选 B，并对候选 B 依次执行改点 / 增点 / 平移 / 互换
    app._goto_step(0)
    site_b = tmp_path / "candidate_B_skip.csv"
    site_b.write_text(
        "\n".join([
            "点号,X坐标,Y坐标,实测高程",
            "B1,0.0,0.0,70.0",
            "B_BAD1,5.0,NaN,70.1",
            "B2,20.0,0.0,70.2",
            "B_BAD2,BAD_X,10.0,70.3",
            "B3,0.0,20.0,70.4",
            "B4,20.0,20.0,70.5",
            "B5,10.0,10.0,70.6",
        ]) + "\n",
        encoding="utf-8",
    )
    _import_csv_sync(app, site_b)
    assert frame._candidate_unconfirmed is True
    assert frame._committed_backup is not None
    assert "预览待确认" in frame.stats_var.get()
    assert frame.restore_btn.winfo_manager()

    swap_prompts = []
    monkeypatch.setattr("tkinter.messagebox.askyesno", lambda title="", msg="", **k: swap_prompts.append(title) or True)
    frame.update_survey_point_at(0, z=77.77)
    frame.add_survey_point(SurveyPoint("B_EXTRA", 12.0, 18.0, 71.0))
    frame.apply_coordinate_offset(100.0, 200.0, 5.0)
    frame.swap_xy()
    # 候选态下 X/Y 互换绝不应触发“是否交换原工程 A 边界”的询问弹窗
    assert swap_prompts == []

    # 对跳行确认点“否”
    monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **k: False)
    frame._confirm_points()
    assert app.notebook.index("current") == 0

    # 3. 真实内存数据逐项校验：A 的全部状态与计算结果零污染、零偏移
    assert _point_tuples(app.points) == snap_pts_a
    assert app.boundary == boundary_a
    assert app.holes == holes_a
    assert len(app.boundary_frame.breaklines) == 1
    assert app.boundary_frame.breaklines[0].name == "BL_A"
    assert _point_tuples(app.calc_frame.points) == snap_pts_a
    assert app.calc_frame.boundary == boundary_a
    assert app.calc_frame.holes == holes_a
    assert app.calc_frame.result is not None
    assert app.calc_frame.result.computed_area == pytest.approx(snap_area_a, rel=1e-12)
    assert app.calc_frame.result.total_cut == pytest.approx(snap_cut_a, rel=1e-12)
    assert app.calc_frame.result.total_fill == pytest.approx(snap_fill_a, rel=1e-12)

    # 4. 落盘重读校验：保存工程后从磁盘重读，全量是原工程 A（含未保存编辑 55.555），不含任何 B 点
    saved_a = tmp_path / "saved_project_A.tinproj.json"
    app.save_project_to(str(saved_a))
    reloaded_a = load_project(str(saved_a))
    assert _point_tuples(reloaded_a["points"]) == snap_pts_a
    assert reloaded_a["points"][0].z == pytest.approx(55.555)
    assert all(not p.id.startswith("B") for p in reloaded_a["points"])
    assert reloaded_a["boundary"] == boundary_a
    assert reloaded_a["holes"] == holes_a
    assert len(reloaded_a["breaklines"]) == 1

    # 5. 候选 B 编辑仍保留在导入页；显式点“是”后才真正切换工程为编辑后的 B
    expected_b_tuples = _point_tuples(frame.points)
    assert any(p.id == "B_EXTRA" for p in frame.points)
    assert frame.points[0].z == pytest.approx(82.77)  # 77.77 + 5.0
    assert frame.points[0].x == pytest.approx(200.0)  # (0 + 100, 0 + 200) -> swap -> (200, 100)
    assert frame.points[0].y == pytest.approx(100.0)

    monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **k: True)
    frame._confirm_points()
    assert frame._candidate_unconfirmed is False
    assert app.notebook.index("current") == 1
    assert _point_tuples(app.points) == expected_b_tuples
    assert app.calc_frame.result is None
    assert str(app.notebook.tab(2, "state")) == "disabled"

    saved_b = tmp_path / "saved_project_B.tinproj.json"
    app.save_project_to(str(saved_b))
    reloaded_b = load_project(str(saved_b))
    assert _point_tuples(reloaded_b["points"]) == expected_b_tuples

    # 6. 打开原工程 A，再预览编辑 B，随后点“恢复原数据”放弃候选 B，再编辑已确认 A 验证正常同步
    app.load_project_from(str(saved_a))
    assert frame.file_var.get() == str(saved_a)
    app._goto_step(0)
    _import_csv_sync(app, site_b)
    frame.update_survey_point_at(0, z=99.99)
    assert frame._candidate_unconfirmed is True

    assert frame.restore_previous_data() is True
    assert frame._candidate_unconfirmed is False
    assert frame.file_var.get() == str(saved_a)
    assert _point_tuples(frame.points) == snap_pts_a
    assert not frame.error_banner.winfo_manager()

    # 已确认工程 A 恢复后，编辑与平移正常同步到 app.points 和 app.boundary
    frame.update_survey_point_at(0, z=56.25)
    frame.apply_coordinate_offset(10.0, 20.0, 0.0)
    assert app.points[0].z == pytest.approx(56.25)
    assert app.points[0].x == pytest.approx(10.0)
    assert app.points[0].y == pytest.approx(20.0)
    assert app.boundary[0] == (10.0, 20.0)


def test_unimported_path_change_loading_browse_project_open_and_remap_isolation(main_window, tmp_path, monkeypatch):
    """01:46 #2 闭环 + 已确认工程列重映射隔离：
    导入中禁浏览与强行篡改路径自动重置；手改路径未导入全程阻断但导入按钮可用；
    打开工程清除残留旧 CSV 路径；已确认工程列重映射确认前不污染已确认工程。
    """
    app = main_window
    frame = app.import_frame
    dialogs = []
    for kind in ("showinfo", "showwarning", "showerror"):
        monkeypatch.setattr(
            f"tkinter.messagebox.{kind}",
            lambda title="", msg="", _k=kind, **kw: dialogs.append((_k, str(title), str(msg))) or "ok",
        )

    site_a = _write_synthetic_grid_csv(tmp_path / "path_A.csv", 4, 4, step=10.0, z_base=40.0)
    site_b = _write_synthetic_grid_csv(tmp_path / "path_B_slow.csv", 4, 4, step=10.0, z_base=60.0)
    site_c = _write_synthetic_grid_csv(tmp_path / "path_C.csv", 3, 3, step=5.0, z_base=90.0)

    _import_csv_sync(app, site_a)
    frame._confirm_points()
    app._goto_step(0)

    # 1. 导入 B 中：browse_btn disabled、file_entry readonly、_browse_file 拦截、强行改 file_var 为 C 后完成后重置为 B
    entered = threading.Event()
    release = threading.Event()
    real_import = DataImporter.import_file

    def gated_import(filepath: str):
        if Path(filepath).name == "path_B_slow.csv":
            entered.set()
            release.wait(timeout=10.0)
        return real_import(filepath)

    monkeypatch.setattr(DataImporter, "import_file", staticmethod(gated_import))
    browse_called = []
    monkeypatch.setattr("tkinter.filedialog.askopenfilename", lambda *a, **k: browse_called.append(True) or str(site_c))

    try:
        frame.file_var.set(str(site_b))
        frame._import_file()
        assert entered.wait(timeout=5.0)
        assert str(frame.browse_btn.cget("state")) == "disabled"
        assert str(frame.file_entry.cget("state")) == "readonly"
        frame._browse_file()
        assert browse_called == []
        assert frame.file_var.get() == str(site_b)

        # 模拟异常竞态强行篡改路径框为 C，放行 B 后必须强制重置回 B 真实路径
        frame.file_var.set(str(site_c))
        release.set()
        _wait_until(app, lambda: not frame._importing)
        assert frame.file_var.get() == str(site_b)
        assert frame.loaded_source == str(site_b)
        assert str(frame.browse_btn.cget("state")) == "normal"
        assert str(frame.file_entry.cget("state")) == "normal"
    finally:
        release.set()
        time.sleep(0.05)

    # 确认 B 并保存为工程文件
    frame._confirm_points()
    pts_b_snap = _point_tuples(app.points)
    proj_b = tmp_path / "proj_B.tinproj.json"
    app.save_project_to(str(proj_b))

    # 2. 手改路径输入框为 C 但不点导入：阻断确认/映射/编辑，但 import_btn 仍为 normal
    app._goto_step(0)
    dialogs.clear()
    frame.file_var.set(str(site_c))
    assert frame.has_unimported_path_change() is True
    assert str(frame.confirm_btn.cget("state")) == "disabled"
    assert str(frame.apply_map_btn.cget("state")) == "disabled"
    assert str(frame.auto_map_btn.cget("state")) == "disabled"
    assert str(frame.import_btn.cget("state")) == "normal"
    assert frame.error_banner.winfo_manager()
    assert frame.restore_btn.winfo_manager()

    frame._confirm_points()
    assert app.notebook.index("current") == 0
    app._on_points_loaded(frame.points)
    assert app.notebook.index("current") == 0
    frame._apply_mapping()
    assert _point_tuples(app.points) == pts_b_snap
    with pytest.raises(RuntimeError):
        frame.update_survey_point_at(0, z=123.4)

    # 点“恢复原数据”后还原路径回 B 且恢复可确认
    assert frame.restore_previous_data() is True
    assert frame.file_var.get() == str(site_b)
    assert frame.has_unimported_path_change() is False
    assert str(frame.confirm_btn.cget("state")) == "normal"
    assert not frame.error_banner.winfo_manager()

    # 3. 打开工程（直接传 pathlib.Path）清除先前残留 CSV 路径；再手改路径仍能检出失配且落盘工程毫发无损
    frame.file_var.set(str(site_c))
    assert frame.has_unimported_path_change() is True
    app.load_project_from(proj_b)
    assert frame.loaded_source == str(proj_b)
    assert frame.file_var.get() == str(proj_b)
    assert frame.has_unimported_path_change() is False
    assert str(frame.confirm_btn.cget("state")) == "normal"

    app._goto_step(0)
    frame.file_var.set(str(site_c))
    assert frame.has_unimported_path_change() is True
    frame._confirm_points()
    assert app.notebook.index("current") == 0
    proj_b_copy = tmp_path / "proj_B_copy.tinproj.json"
    app.save_project_to(str(proj_b_copy))
    assert _point_tuples(load_project(str(proj_b_copy))["points"]) == pts_b_snap

    # 4. 已确认工程上改列映射：未点确认前不污染已确认工程与落盘数据，确认后才生效
    two_z_csv = tmp_path / "two_z_remap.csv"
    two_z_csv.write_text(
        "\n".join([
            "点号,X坐标,Y坐标,实测高程,备选高程",
            "Z1,0.0,0.0,50.0,60.0",
            "Z2,10.0,0.0,50.0,60.0",
            "Z3,0.0,10.0,50.0,60.0",
            "Z4,10.0,10.0,50.0,60.0",
        ]) + "\n",
        encoding="utf-8",
    )
    _import_csv_sync(app, two_z_csv)
    frame._confirm_points()
    assert app.points[0].z == pytest.approx(50.0)

    app._goto_step(0)
    frame.set_mapping_source("z", "备选高程")
    frame._apply_mapping()
    assert frame._candidate_unconfirmed is True
    assert frame.points[0].z == pytest.approx(60.0)
    assert app.points[0].z == pytest.approx(50.0)
    saved_before_confirm = tmp_path / "remap_before_confirm.tinproj.json"
    app.save_project_to(str(saved_before_confirm))
    assert load_project(str(saved_before_confirm))["points"][0].z == pytest.approx(50.0)

    frame._confirm_points()
    assert frame._candidate_unconfirmed is False
    assert app.points[0].z == pytest.approx(60.0)


def test_general_outliers_manual_entry_terrain_cancel_and_normal_calc(main_window, tmp_path, monkeypatch):
    app = main_window
    frame = app.import_frame
    monkeypatch.setattr("tkinter.messagebox.showinfo", lambda *a, **k: "ok")
    monkeypatch.setattr("tkinter.messagebox.showwarning", lambda *a, **k: "ok")
    monkeypatch.setattr("tkinter.messagebox.showerror", lambda *a, **k: "ok")

    # 1. 空表手工录入：自动标记“手工录入”且可正常确认
    for pid, x, y, z in (("H1", 0.0, 0.0, 10.0), ("H2", 10.0, 0.0, 10.5), ("H3", 0.0, 10.0, 10.2)):
        frame.add_survey_point(SurveyPoint(pid, x, y, z))
    assert frame.loaded_source == "手工录入"
    assert "手工录入" in frame.stats_var.get()
    frame._confirm_points()
    assert app.notebook.index("current") == 1

    # 2. 一般离群值与重复点提示不触发 askyesno 锁死
    app._goto_step(0)
    outlier_rows = ["点号,X坐标,Y坐标,实测高程"]
    for i in range(12):
        outlier_rows.append(f"O{i+1},{i * 5.0},{(i % 3) * 5.0},50.0")
    outlier_rows.append("O1,0.0,0.0,50.0")        # 重复点号 + 重复坐标
    outlier_rows.append("O99,60.0,10.0,250.0")    # 离群高程（非格式错误）
    outlier_csv = tmp_path / "site_outliers.csv"
    outlier_csv.write_text("\n".join(outlier_rows) + "\n", encoding="utf-8")
    _import_csv_sync(app, outlier_csv)
    assert frame._skipped_row_messages() == []
    assert not frame.error_banner.winfo_manager()
    rows = _issue_rows(frame)
    assert any(k in ("重复点号", "重复坐标", "高程异常") for k, _ in rows)

    ask_called = []
    monkeypatch.setattr("tkinter.messagebox.askyesno", lambda *a, **k: ask_called.append(True) or False)
    frame._confirm_points()
    assert ask_called == []
    assert app.notebook.index("current") == 1

    # 3. DXF/LAS 正常取消保留原数据且不进入 error 态；异常则进入 error 态且可恢复
    app._goto_step(0)
    clean_csv = _write_synthetic_grid_csv(tmp_path / "site_clean.csv", 5, 5, step=10.0, z_base=50.0)
    _import_csv_sync(app, clean_csv)
    assert len(frame.points) == 25

    from tests.test_terrain_import import _write_las

    las_path = tmp_path / "sample.las"
    _write_las(las_path, [(100.0 + i, 200.0 + j, 5.0) for i in range(4) for j in range(4)], [2] * 16)
    frame.ask_las_options = lambda parent, cloud: None
    frame.file_var.set(str(las_path))
    frame._import_file()
    assert frame._import_state == "loaded"
    assert frame.file_var.get() == str(clean_csv)
    assert frame.has_unimported_path_change() is False
    assert len(frame.points) == 25
    assert str(frame.confirm_btn.cget("state")) == "normal"

    bad_dxf = tmp_path / "empty_bad.dxf"
    bad_dxf.write_text("0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n", encoding="utf-8")
    frame.file_var.set(str(bad_dxf))
    frame._import_file()
    assert frame._import_state == "error"
    assert len(frame.points) == 25
    assert frame.restore_previous_data() is True
    assert frame._import_state == "loaded"

    # 4. 正常导入 → 边界 → 算量结果闭环回归
    frame._confirm_points()
    assert app.notebook.index("current") == 1
    app.boundary_frame._create_auto_boundary()
    app.boundary_frame._confirm_boundary()
    assert app.notebook.index("current") == 2
    cf = app.calc_frame
    cf.design_elevation_var.set(50.05)
    cf.start_calculation()
    _wait_until(app, lambda: cf.result is not None, timeout=30.0)
    assert cf.result.computed_area == pytest.approx(1600.0, rel=1e-6)
    assert cf.result.total_cut > 0.0 and cf.result.total_fill > 0.0
