"""Wave 1 (#95 + #96) GUI 核心与子窗口/对话框全栈对抗测试（纯合成确定性数据）。"""
from __future__ import annotations

import math
import threading
import time

import numpy as np
import pytest

from core.balance import SoilFactors
from core.calculator import SurveyPoint
from core.uncertainty import Recommendation, UncertaintyResult
from gui.terrain_dialog import DxfTerrainDialog, LasDialog
from gui.uncertainty_window import export_recommendations_csv, export_recommendations_dxf
from gui.widgets import parse_finite_float
from tests.test_gui_v21 import BOUNDARY, _calculate, _load, _sloped, _wait, app  # noqa: F401
from utils.terrain_import import KIND_CONTOUR, KIND_POINT, LasCloud, TerrainSource


# ---------------------------------------------------------------------------
# 1. 非 GUI 公共辅助校验（gui/widgets.py parse_finite_float）
# ---------------------------------------------------------------------------

def test_parse_finite_float_adversarial_matrix():
    assert parse_finite_float(" 12.5 ", "高程") == 12.5
    assert parse_finite_float("0", "允许零", non_negative=True) == 0.0
    for bad in (None, "", "   ", "abc", "NaN", "nan", "inf", "-inf", "Infinity"):
        with pytest.raises(ValueError):
            parse_finite_float(bad, "参数")
    for bad_pos in ("0", "-0.0", "-1", "NaN", "inf", ""):
        with pytest.raises(ValueError):
            parse_finite_float(bad_pos, "间距", positive=True)
    with pytest.raises(ValueError):
        parse_finite_float("-0.01", "单价", non_negative=True)


def test_uncertainty_export_rejects_nan_recommendations(tmp_path):
    u = UncertaintyResult(
        tin=(100.0, 0.0, 100.0),
        bias=(0.0, 0.0, 0.0),
        estimate=(100.0, 0.0, 100.0),
        interp_sigma=(1.0, 0.0, 1.0),
        measure_sigma=(0.5, 0.0, 0.5),
        sigma=(1.2, 0.0, 1.2),
        sigma_measure=0.01,
        repeats=4,
        recommendations=[Recommendation(x=float("nan"), y=10.0, reduction=1.0, remaining=0.5)],
    )
    with pytest.raises(ValueError):
        export_recommendations_csv(u, str(tmp_path / "bad.csv"))
    with pytest.raises(ValueError):
        export_recommendations_dxf(u, str(tmp_path / "bad.dxf"))


# ---------------------------------------------------------------------------
# 2. #95: CalculationFrame 过期代数/慢计算打断/关闭收敛 & BoundaryFrame 撤销脏位/隔离/退化拦截
# ---------------------------------------------------------------------------

@pytest.mark.gui
def test_calc_frame_midflight_invalidation_and_new_project_recovery(app, monkeypatch):
    cf = _load(app, draw_hole=False)
    cf.design_elevation_var.set(10.5)

    # 模拟首轮慢计算在途时触发 update_inputs / 模式切换：旧结果绝不能覆盖且可立即启动新计算
    started = threading.Event()
    release = threading.Event()
    orig_run = cf.calculator.run_full_calculation

    def _slow_once(self, *args, **kwargs):
        started.set()
        release.wait(timeout=3.0)
        return orig_run(*args, **kwargs)

    from core.calculator import TINEarthworkCalculator

    monkeypatch.setattr(TINEarthworkCalculator, "run_full_calculation", _slow_once)
    cf._run_calculation()
    assert started.wait(timeout=3.0)

    # 在途切入新输入并解除慢计算模拟
    monkeypatch.undo()
    cf.update_inputs(_sloped(), list(BOUNDARY), [])
    gen_after = cf._calc_generation
    release.set()

    # 往当前队列注入过期代数结果也不得覆盖
    cf._worker_events.put(("gen", gen_after - 1, ("balanced", 999.0)))
    cf._worker_events.put(("gen", gen_after - 1, ("done", object())))
    app.update()
    assert cf.result is None
    assert float(cf.design_elevation_var.get()) != pytest.approx(999.0)

    # 立即发起新计算能够顺利完成
    cf.design_elevation_var.set(11.0)
    res = _calculate(app, cf)
    assert res is not None and res.computed_area == pytest.approx(400.0, rel=1e-6)


@pytest.mark.gui
def test_boundary_frame_undo_dirty_breakline_hole_and_degenerate_guards(app, tmp_path, monkeypatch):
    warns = []
    monkeypatch.setattr("tkinter.messagebox.showwarning", lambda t, m, **k: warns.append(m))

    cf = _load(app, draw_hole=False)
    cf.design_elevation_var.set(10.5)
    res = _calculate(app, cf)

    # 1) 空挖空区点“清空挖空区”不标脏、不作废计算结果
    proj_path = tmp_path / "clean.tinproj.json"
    app.save_project_to(str(proj_path))
    assert not app._dirty
    bf = app.boundary_frame
    bf._clear_holes()
    assert not app._dirty
    assert cf.result is res

    # 2) 边界撤销/重做必须标脏且标题含 *
    bf.set_boundary([(0.0, 0.0), (20.0, 0.0), (20.0, 20.0), (0.0, 20.0)])
    bf._apply_boundary([(0.0, 0.0), (15.0, 0.0), (15.0, 20.0), (0.0, 20.0)])
    app.save_project_to(str(proj_path))
    assert not app._dirty
    bf._undo_last_point()
    assert app._dirty and "*" in app.title()
    app.save_project_to(str(proj_path))
    assert not app._dirty
    bf._redo_last()
    assert app._dirty and "*" in app.title()

    # 3) 特征线绘制模式撤销/重做仅操作 drawing，绝不误改 boundary
    saved_boundary = list(bf.boundary)
    bf.target_var.set("breakline")
    bf._on_target_change()
    bf.drawing = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)]
    bf._undo_last_point()
    assert len(bf.drawing) == 2 and bf.boundary == saved_boundary
    bf._redo_last()
    assert len(bf.drawing) == 3 and bf.boundary == saved_boundary

    # 4) 挖空区无历史直接设 3 点，连续撤销 3 次严格归零（无 3↔2 震荡）
    bf.target_var.set("hole")
    bf._on_target_change()
    bf._hole_history.clear()
    bf._hole_redo.clear()
    bf.drawing_hole = [(5.0, 5.0), (10.0, 5.0), (10.0, 10.0)]
    bf._undo_last_point()
    assert len(bf.drawing_hole) == 2
    bf._undo_last_point()
    assert len(bf.drawing_hole) == 1
    bf._undo_last_point()
    assert len(bf.drawing_hole) == 0

    # 5) 3 点共线（含 CGCS2000 大坐标）与 NaN 坐标边界拦截
    bf.target_var.set("boundary")
    bf._on_target_change()
    ox, oy = 38_451_350.0, 3_504_500.0
    bf.boundary = [(ox, oy), (ox + 10.0, oy), (ox + 20.0, oy)]
    assert bf._boundary_is_valid() is False
    warns.clear()
    bf._confirm_boundary()
    assert warns, "共线零面积边界应弹出拦截提示"

    bf.boundary = [(0.0, 0.0), (float("nan"), 0.0), (10.0, 10.0)]
    assert bf._boundary_is_valid() is False


# ---------------------------------------------------------------------------
# 3. #96: 子窗口过期代数/关闭收敛、输入防呆矩阵与窄屏/40图层按钮不挤掉
# ---------------------------------------------------------------------------

@pytest.mark.gui
def test_dialogs_stale_gen_cancel_close_and_input_validation_matrix(app, monkeypatch):
    cf = _load(app, draw_hole=False)
    cf.design_elevation_var.set(10.5)
    _calculate(app, cf)

    # 1) HaulWindow 过期代数忽略 + 非法输入 matrix + 提前 destroy 收敛
    cf._open_haul()
    hw = cf.haul_window
    _wait(app, lambda: not hw.busy)
    prev_res = hw.result
    hw._events.put(("done", hw._generation - 1, object()))
    hw._poll()
    assert hw.result is prev_res
    for bad in ("", "abc", "NaN", "inf", "-inf", "0", "-5"):
        hw.size_var.set(bad)
        hw.compute()
        assert hw.result is prev_res
    hw.size_var.set("10")
    hw.compute()
    hw.destroy()
    app.update()

    # 2) SlopeWindow 过期代数 + _changed 自增代数 + 非法输入 + destroy
    cf._open_slope()
    sw = cf.slope_window
    sw.add_platform([(5.0, 5.0), (15.0, 5.0), (15.0, 15.0), (5.0, 15.0)])
    gen0 = sw._generation
    sw._changed()
    assert sw._generation > gen0
    sw._events.put(("done", sw._generation - 1, object()))
    sw._poll()
    assert sw.result is None
    for bad in ("", "abc", "NaN", "inf", "0", "-1"):
        sw.spacing_var.set(bad)
        sw.compute()
        assert not sw.busy
    sw.spacing_var.set("2")
    sw.compute()
    sw.destroy()
    app.update()

    # 3) GradeWindow 协作取消事件 + destroy 收敛 + 非法单价/坡度拦截
    from gui.grade_window import GradeWindow

    gw = GradeWindow(app, cf.calculator, SoilFactors(), on_apply=lambda p: None)
    app.update()
    gw.compute()
    cancel_ev = gw._cancel_event
    gw.destroy()
    assert cancel_ev.is_set()
    app.update()

    # 4) View3DWindow 非法夸张倍数 + 销毁后 redraw 防 TclError
    cf._open_3d_view()
    vw = cf.view3d
    for bad in ("", "NaN", "inf", "0", "-2", "999"):
        vw.exaggeration_var.set(bad)
        vw.redraw()
    vw.destroy()
    vw.redraw()  # 销毁后触发 <FocusOut> 等不应抛 TclError
    app.update()

    # 5) DxfTerrainDialog & LasDialog 非法输入矩阵
    sources = [
        TerrainSource("GCD", KIND_POINT, points=[(0.0, 0.0, 1.0)]),
        TerrainSource("DGX", KIND_CONTOUR, lines=[[(0.0, 0.0, 2.0), (10.0, 0.0, 2.0)]]),
    ]
    dxf_dlg = DxfTerrainDialog(app, sources)
    for bad in ("", "abc", "NaN", "inf", "0", "-1"):
        dxf_dlg.spacing_var.set(bad)
        dxf_dlg.ok()
        assert dxf_dlg.result is None
    dxf_dlg.destroy()

    cloud = LasCloud(np.array([(0.0, 0.0, 1.0), (10.0, 10.0, 2.0)], dtype=float), np.array([2, 2]), "1.2", 1)
    las_dlg = LasDialog(app, cloud)
    for bad in ("", "abc", "NaN", "inf", "0", "-1"):
        las_dlg.cell_var.set(bad)
        las_dlg.ok()
        assert las_dlg.result is None
    las_dlg.cell_var.set("2")
    las_dlg.method_var.set("adaptive")
    for bad in ("", "NaN", "inf", "0", "-0.1"):
        las_dlg.tolerance_var.set(bad)
        las_dlg.ok()
        assert las_dlg.result is None
    las_dlg.destroy()


@pytest.mark.gui
def test_narrow_640x480_and_40_layer_dxf_keep_buttons_visible(app):
    """Wave 1 (#96): 40 图层 DxfTerrainDialog 与 640x480 窄窗口下主按钮可见且不被挤出窗外。"""
    # 1) 40 个图层的 DxfTerrainDialog 按钮置底可见
    many_sources = [
        TerrainSource(f"LAYER_{i:02d}", KIND_CONTOUR, lines=[[(0.0, 0.0, float(i)), (10.0, 0.0, float(i))]])
        for i in range(40)
    ]
    dlg = DxfTerrainDialog(app, many_sources)
    dlg.deiconify()
    dlg.geometry("560x420")
    dlg.update()
    win_h = dlg.winfo_height()
    # 校验底部按钮栏中的按钮可见且底部不超过窗口高度
    buttons = []

    def _collect_btns(widget):
        for child in widget.winfo_children():
            if child.winfo_class() in ("TButton", "Button"):
                buttons.append(child)
            _collect_btns(child)

    _collect_btns(dlg)
    assert len(buttons) >= 2
    for btn in buttons:
        assert btn.winfo_ismapped(), f"Button {btn.cget('text')} not mapped in 40-layer DxfTerrainDialog"
        assert btn.winfo_width() > 10 and btn.winfo_height() > 10
        rel_bottom = (btn.winfo_rooty() - dlg.winfo_rooty()) + btn.winfo_height()
        assert rel_bottom <= win_h + 4
    dlg.destroy()

    # 2) HaulWindow & View3DWindow 在 640x480 下主操作按钮可见
    cf = _load(app, draw_hole=False)
    cf.design_elevation_var.set(10.5)
    _calculate(app, cf)

    cf._open_haul()
    hw = cf.haul_window
    _wait(app, lambda: not hw.busy)
    hw.deiconify()
    hw.geometry("640x480")
    hw.update()
    assert hw.export_button.winfo_ismapped()
    assert hw.export_button.winfo_width() > 10 and hw.export_button.winfo_height() > 10
    hw.destroy()

    cf._open_3d_view()
    vw = cf.view3d
    vw.deiconify()
    vw.geometry("640x480")
    vw.update()
    vw_btns = []

    def _collect_v3(w):
        for c in w.winfo_children():
            if c.winfo_class() in ("TButton", "Button"):
                vw_btns.append(c)
            _collect_v3(c)

    _collect_v3(vw)
    assert vw_btns
    for btn in vw_btns:
        assert btn.winfo_ismapped() and btn.winfo_width() > 10
    vw.destroy()
