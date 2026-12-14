import queue
from unittest.mock import Mock

from gui.calculation_frame import CalculationFrame


def test_worker_events_are_dispatched_on_poll():
    frame = object.__new__(CalculationFrame)
    result = object()
    frame._closing = False
    frame._worker_poll_after_id = "poll-id"
    frame._worker_events = queue.Queue()
    frame._worker_events.put(("done", result))
    frame._worker_thread = Mock()
    frame._on_calculation_done = Mock()
    frame._on_calculation_error = Mock()
    frame._update_calculation_progress = Mock()
    frame._schedule_worker_poll = Mock()

    frame._poll_worker_events()

    assert frame.result is result
    assert frame._worker_thread is None
    frame._on_calculation_done.assert_called_once_with()
    frame._schedule_worker_poll.assert_not_called()


def test_worker_events_are_ignored_while_closing():
    frame = object.__new__(CalculationFrame)
    frame._closing = True
    frame._worker_poll_after_id = "poll-id"
    frame._worker_events = queue.Queue()
    frame._worker_events.put(("done", object()))
    frame._on_calculation_done = Mock()

    frame._poll_worker_events()

    assert frame._worker_poll_after_id is None
    assert frame._worker_events.qsize() == 1
    frame._on_calculation_done.assert_not_called()


def test_parse_partition_text_reports_bad_lines():
    from gui.calculation_frame import parse_partition_text

    data, bad = parse_partition_text("A,15.3\nB，14.8\nC\t15\n\nD,abc\nE,1,2\n")
    assert data == {"A": 15.3, "B": 14.8, "C": 15.0}
    assert bad == ["D,abc", "E,1,2"]


def test_export_3d_html_report_sync_writes_valid_offline_html(tmp_path):
    import json
    import re
    from core.calculator import SurveyPoint, TINEarthworkCalculator

    pts = [
        SurveyPoint("P1", 0.0, 0.0, 50.2),
        SurveyPoint("P2", 20.0, 0.0, 50.4),
        SurveyPoint("P3", 20.0, 20.0, 50.1),
        SurveyPoint("P4", 0.0, 20.0, 49.9),
        SurveyPoint("P5", 10.0, 10.0, 50.3),
    ]
    boundary = [(0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (0.0, 20.0)]
    hole = [(6.0, 6.0), (12.0, 6.0), (12.0, 12.0), (6.0, 12.0)]
    calc = TINEarthworkCalculator(50.0)
    calc.add_points(pts)
    calc.set_boundary(boundary)
    calc.set_holes([hole])
    result = calc.run_full_calculation()

    frame = object.__new__(CalculationFrame)
    frame.result = result
    frame.points = pts
    frame.boundary = boundary
    frame.holes = [hole]
    frame.project_name_getter = lambda: "铁路站场示范工程"

    out_path = tmp_path / "gui_twin.html"
    written = frame.export_3d_html_report(str(out_path))
    assert written == out_path
    html = out_path.read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>")
    assert "http://" not in html and "https://" not in html
    assert "<canvas" in html
    assert "铁路站场示范工程" in html
    assert "安徽铁建工程有限公司" in html and "蒋志伟" in html
    m = re.search(r'<script id="tin-data" type="application/json">(.*?)</script>', html, re.S)
    assert m is not None
    payload = json.loads(m.group(1))
    assert payload["summary"]["triangles"] == result.triangle_count
    assert len(payload["holes"]) == 1


def test_export_3d_html_report_requires_result_for_direct_path(tmp_path):
    import pytest

    frame = object.__new__(CalculationFrame)
    frame.result = None
    frame.points = []
    frame.boundary = []
    frame.holes = []
    frame.project_name_getter = lambda: "空工程"

    with pytest.raises(ValueError, match="请先完成计算"):
        frame.export_3d_html_report(str(tmp_path / "missing.html"))


def test_worker_events_ignore_stale_generation_tokens():
    """Wave 1 (#95): 旧代数事件（balanced / done）严禁覆写新工程状态。"""
    frame = object.__new__(CalculationFrame)
    stale_res = object()
    fresh_res = object()
    frame._closing = False
    frame._calc_generation = 2
    frame._worker_poll_after_id = "poll-id"
    frame._worker_events = queue.Queue()
    frame._worker_events.put(("gen", 1, ("balanced", 99.0)))
    frame._worker_events.put(("gen", 1, ("done", stale_res)))
    frame._worker_thread = Mock()
    frame.result = None
    frame._balanced_level = None
    frame._internal_var_update = False
    frame.use_partition_var = Mock()
    frame.design_elevation_var = Mock()
    frame._toggle_partition = Mock()
    frame._on_calculation_done = Mock()
    frame._on_calculation_error = Mock()
    frame._update_calculation_progress = Mock()
    frame._schedule_worker_poll = Mock()

    frame._poll_worker_events()

    assert frame.result is None
    assert frame._balanced_level is None
    frame.design_elevation_var.set.assert_not_called()
    frame._on_calculation_done.assert_not_called()
    frame._schedule_worker_poll.assert_called_once_with()

    # 匹配当前代数 2 的事件正常落地
    frame._worker_events.put(("gen", 2, ("done", fresh_res)))
    frame._poll_worker_events()
    assert frame.result is fresh_res
    assert frame._worker_thread is None
    frame._on_calculation_done.assert_called_once_with()


def test_ask_export_path_blocks_active_worker_and_mid_dialog_invalidation(monkeypatch):
    """Wave 1 (#95): 计算在途与模态文件框期间代数变更必须阻断导出并防 None 崩溃。"""
    infos = []
    warns = []
    monkeypatch.setattr("gui.calculation_frame.messagebox.showinfo", lambda t, m, **k: infos.append(m))
    monkeypatch.setattr("gui.calculation_frame.messagebox.showwarning", lambda t, m, **k: warns.append(m))

    frame = object.__new__(CalculationFrame)
    frame._closing = False
    frame.result = object()
    frame._export_thread = None
    frame._calc_generation = 3
    frame._pending_export_path = ""
    frame._project_name = lambda: "demo"

    # 1) 在途计算拦截
    frame._has_active_calc_worker = lambda: True
    assert frame._ask_export_path("导出", ".xlsx", []) is None
    assert infos and "等待计算完成" in infos[-1]

    # 2) 模态保存框打开期间发生输入更新/代数递增 -> 拦截且不放行路径
    frame._has_active_calc_worker = lambda: False

    def _mutating_dialog(**kwargs):
        frame._calc_generation += 1
        frame.result = None
        return "/tmp/should_not_export.xlsx"

    monkeypatch.setattr("gui.calculation_frame.filedialog.asksaveasfilename", _mutating_dialog)
    assert frame._ask_export_path("导出", ".xlsx", []) is None
    assert frame._pending_export_path == ""
    assert warns and "计算状态已变化" in warns[-1]
