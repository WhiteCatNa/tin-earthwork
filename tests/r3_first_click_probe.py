"""R3 无头 Xvfb 真实 Tk 坐标探针与桌面 UI 截图采集工具（供云端 Colab 复测使用）。

注意：文件名不以 ``test_`` 开头，避免被常规非 GUI pytest 误收集；
由监督者在 Colab Xvfb 环境中分别以不同 DPI（96 / 100 / 120 / 144）执行：

1. 首次点击 & 缩放平移精度探针：
   xvfb-run -a -s "-screen 0 1440x900x24 -dpi 120" \\
       python3 tests/r3_first_click_probe.py --mode probe --label 1.25x_120dpi --out-json out.json

2. 三张真实桌面 UI 截图采集（主界面 / 导入异常 / 结果展示）：
   xvfb-run -a -s "-screen 0 1440x900x24 -dpi 96" \\
       python3 tests/r3_first_click_probe.py --mode screenshots --out-dir docs/r3_ui_evidence
"""
from __future__ import annotations

import argparse
import ctypes
import gc
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


# ---------------------------------------------------------------------------
# 确定性样例数据（与监督者、自动化测试共用）
# ---------------------------------------------------------------------------

def build_deterministic_grid_11x11() -> List[Any]:
    """与 tests/test_boundary_editor.py 完全一致的 11×11 [0, 100]×[0, 100] 格网（121 点）。"""
    from core.calculator import SurveyPoint

    pts = []
    idx = 1
    for iy in range(11):
        for ix in range(11):
            pts.append(SurveyPoint(id=str(idx), x=ix * 10.0, y=iy * 10.0, z=10.0))
            idx += 1
    return pts


def load_deterministic_1000_dataset() -> Tuple[List[Any], Dict[str, Any]]:
    """优先加载仓库根目录 test_data_1000.xlsx；若孤立包未带该文件则用同源生成器。"""
    from run_full_test import generate_test_data
    from utils.data_handler import DataImporter

    xlsx_path = REPO_ROOT / "test_data_1000.xlsx"
    if xlsx_path.is_file():
        sha = hashlib.sha256(xlsx_path.read_bytes()).hexdigest()[:16]
        points, issues, _raw_df = DataImporter.import_file(str(xlsx_path))
        return points, {
            "source": "test_data_1000.xlsx",
            "path": str(xlsx_path),
            "sha256_16": sha,
            "count": len(points),
            "issue_count": sum(len(v) for v in issues.values()),
        }
    points = generate_test_data()
    return points, {
        "source": "run_full_test.generate_test_data",
        "path": None,
        "sha256_16": None,
        "count": len(points),
        "issue_count": 0,
    }


# ---------------------------------------------------------------------------
# Tk 窗口生命周期与真实事件工具
# ---------------------------------------------------------------------------

def _create_app(tmp_dir: Path, geometry: str = "1360x840+20+20"):
    import tkinter.messagebox as mb
    import main as app_main
    from utils.plotter import setup_chinese_font

    os.environ["TIN_EARTHWORK_RECENT"] = str(tmp_dir / "recent.json")
    setup_chinese_font(force_refresh=True)

    captured_dialogs: List[Dict[str, str]] = []
    originals = {}
    for name in ("showinfo", "showwarning", "showerror", "askokcancel", "askyesno"):
        originals[name] = getattr(mb, name)

        def _make_stub(kind: str):
            def _stub(title="", message="", **_kw):
                captured_dialogs.append({"kind": kind, "title": str(title), "message": str(message)})
                return True if kind.startswith("ask") else "ok"
            return _stub

        setattr(mb, name, _make_stub(name))

    window = app_main.MainApplication()
    req_w, req_h = 1360, 840
    if "x" in geometry:
        size_part = geometry.split("+")[0]
        rw, rh = size_part.split("x")
        req_w, req_h = int(rw), int(rh)
    sw = max(640, int(window.winfo_screenwidth()))
    sh = max(480, int(window.winfo_screenheight()))
    w = min(req_w, max(640, sw - 20))
    h = min(req_h, max(480, sh - 20))
    window.geometry(f"{w}x{h}+10+10")
    window.deiconify()
    window.lift()
    window.update_idletasks()
    window.update()
    return window, captured_dialogs, originals


def _destroy_app(window, originals: Dict[str, Any]) -> None:
    import tkinter as tk
    import tkinter.messagebox as mb

    try:
        if window is not None:
            try:
                window.update_idletasks()
                window.update()
            except tk.TclError:
                pass
            theme_images = getattr(window, "_theme_images", None)
            if isinstance(theme_images, list):
                theme_images.clear()
            try:
                window.destroy()
            except tk.TclError:
                pass
    finally:
        for name, fn in originals.items():
            setattr(mb, name, fn)
        window = None
        gc.collect()


def _sync_boundary_window(window, frame) -> Dict[str, Any]:
    """将窗口映射并用生产代码 sync_canvas_geometry 对齐 FigureCanvasTk 尺寸。"""
    widget = frame.canvas.get_tk_widget()
    if not widget.winfo_ismapped():
        window.deiconify()
        window.update()
    prev_state = None
    for _ in range(12):
        window.update_idletasks()
        window.update()
        frame.plotter.sync_canvas_geometry(redraw=True)
        window.update_idletasks()
        window.update()
        w, h = int(widget.winfo_width()), int(widget.winfo_height())
        cw = float(frame.plotter.fig.bbox.width)
        ch = float(frame.plotter.fig.bbox.height)
        cur_state = (w, h, round(cw), round(ch))
        if (
            cur_state == prev_state
            and w > 1
            and h > 1
            and abs(cw - w) <= 1.0
            and abs(ch - h) <= 1.0
        ):
            break
        prev_state = cur_state

    return {
        "tk_dpi": round(float(window.winfo_fpixels("1i")), 4),
        "tk_scaling": round(float(window.tk.call("tk", "scaling")), 6),
        "device_pixel_ratio": round(float(getattr(frame.canvas, "device_pixel_ratio", 1.0) or 1.0), 6),
        "figure_dpi": round(float(frame.plotter.fig.dpi), 4),
        "widget_size": [int(widget.winfo_width()), int(widget.winfo_height())],
        "figure_bbox": [round(float(frame.plotter.fig.bbox.width), 3), round(float(frame.plotter.fig.bbox.height), 3)],
        "canvas_physical": list(frame.canvas.get_width_height(physical=True)),
    }


def _tk_position(frame, x: float, y: float) -> Tuple[int, int]:
    """FigureCanvasTk._event_mpl_coords 的精确逆变换（不除以 DPR）。"""
    frame.canvas.draw()
    px, py = frame.plotter.ax.transData.transform((x, y))
    height = float(frame.plotter.fig.bbox.height)
    return int(round(px)), int(round(height - py))


def _dispatch_real_click(
    window,
    frame,
    x_target: float,
    y_target: float,
    *,
    dataset: str,
    phase: str,
    snapped: bool,
) -> Dict[str, Any]:
    """向 Tk 画布发送真实 <ButtonPress-1>/<ButtonRelease-1> 并量化目标/实测偏差。"""
    frame.snap_var.set(snapped)
    mpl_events: List[Dict[str, Any]] = []

    def _capture(ev):
        mpl_events.append({
            "mpl_x": None if ev.x is None else float(ev.x),
            "mpl_y": None if ev.y is None else float(ev.y),
            "xdata": None if ev.xdata is None else float(ev.xdata),
            "ydata": None if ev.ydata is None else float(ev.ydata),
            "inaxes": ev.inaxes is frame.plotter.ax,
        })

    cid = frame.canvas.mpl_connect("button_press_event", _capture)
    try:
        tx, ty = _tk_position(frame, x_target, y_target)
        dpp = float(frame.plotter.data_per_pixel())
        before_len = len(frame.boundary)
        widget = frame.canvas.get_tk_widget()
        widget.event_generate("<ButtonPress-1>", x=tx, y=ty)
        window.update()
        widget.event_generate("<ButtonRelease-1>", x=tx, y=ty)
        window.update()
    finally:
        frame.canvas.mpl_disconnect(cid)

    if len(frame.boundary) > before_len:
        x_meas, y_meas = float(frame.boundary[-1][0]), float(frame.boundary[-1][1])
        added_to_boundary = True
    elif mpl_events and mpl_events[-1]["xdata"] is not None:
        x_meas, y_meas = float(mpl_events[-1]["xdata"]), float(mpl_events[-1]["ydata"])
        added_to_boundary = False
    else:
        x_meas, y_meas = float("nan"), float("nan")
        added_to_boundary = False

    dx = x_meas - x_target
    dy = y_meas - y_target
    dr = math.hypot(dx, dy) if (math.isfinite(dx) and math.isfinite(dy)) else float("inf")
    dr_px = (dr / dpp) if (dpp > 0 and math.isfinite(dr)) else float("inf")
    # 严格不放宽容差：
    # - 开启吸附时要求与目标测点完全重合（dr == 0.0）
    # - 关闭吸附时 Tk 整数像素取整的理论量化上限为 √2/2 ≈ 0.7071 px，严格门限 ≤ 1.0 px
    passed = (
        added_to_boundary
        and math.isfinite(dr)
        and ((dr == 0.0) if snapped else (dr_px <= 1.0))
    )

    return {
        "dataset": dataset,
        "phase": phase,
        "snapped": snapped,
        "x_target": round(x_target, 6),
        "y_target": round(y_target, 6),
        "x_meas": round(x_meas, 6) if math.isfinite(x_meas) else None,
        "y_meas": round(y_meas, 6) if math.isfinite(y_meas) else None,
        "dx": round(dx, 6) if math.isfinite(dx) else None,
        "dy": round(dy, 6) if math.isfinite(dy) else None,
        "dr": round(dr, 6) if math.isfinite(dr) else None,
        "dr_px": round(dr_px, 4) if math.isfinite(dr_px) else None,
        "data_per_pixel": round(dpp, 6),
        "tk_x": tx,
        "tk_y": ty,
        "added_to_boundary": added_to_boundary,
        "mpl_event": mpl_events[-1] if mpl_events else None,
        "pass": passed,
    }


def run_first_click_probe(label: str, out_json: Path) -> Dict[str, Any]:
    """在当前 Xvfb 显示环境下对 11×11 格网和 test_data_1000 跑完整首击/边缘/中心/缩放平移探针。"""
    checks: List[Dict[str, Any]] = []
    env_info: Dict[str, Any] = {}
    dataset_meta: Dict[str, Any] = {}

    # 1) 11×11 [0, 100]×[0, 100] — 首次显示无吸附裸精度（严测真实像素换算）
    with tempfile.TemporaryDirectory(prefix="tin_r3_probe1_") as td:
        window, _dialogs, originals = _create_app(Path(td))
        try:
            grid_pts = build_deterministic_grid_11x11()
            window.import_frame.load_points(grid_pts)
            window.import_frame._confirm_points()
            window.notebook.select(1)
            frame = window.boundary_frame
            env_info = _sync_boundary_window(window, frame)

            # 首次点击（边缘角点 (0, 0)）+ 其余三角 + 中心 (50, 50)
            checks.append(_dispatch_real_click(
                window, frame, 0.0, 0.0, dataset="grid_11x11", phase="first_click_edge_0_0", snapped=False
            ))
            for phase, tx, ty in (
                ("edge_corner_100_0", 100.0, 0.0),
                ("edge_corner_100_100", 100.0, 100.0),
                ("edge_corner_0_100", 0.0, 100.0),
            ):
                checks.append(_dispatch_real_click(
                    window, frame, tx, ty, dataset="grid_11x11", phase=phase, snapped=False
                ))
            frame.set_boundary([])
            checks.append(_dispatch_real_click(
                window, frame, 50.0, 50.0, dataset="grid_11x11", phase="canvas_center_50_50", snapped=False
            ))

            # 放大 2× 并平移视口后，分别实测中心与视口边缘
            frame.set_boundary([])
            frame.plotter.zoom_view(50.0, 50.0, 2.0)
            (zx0, zx1), (zy0, zy1) = frame.plotter.get_view()
            frame.plotter.set_view((zx0 + 10.0, zx1 + 10.0), (zy0 - 8.0, zy1 - 8.0))
            frame._view = frame.plotter.get_view()
            frame.canvas.draw()
            window.update()
            (px0, px1), (py0, py1) = frame.plotter.get_view()
            cx = 0.5 * (px0 + px1)
            cy = 0.5 * (py0 + py1)
            ex_lo = px0 + 0.12 * (px1 - px0)
            ey_lo = py0 + 0.12 * (py1 - py0)
            ex_hi = px0 + 0.88 * (px1 - px0)
            ey_hi = py0 + 0.16 * (py1 - py0)
            checks.append(_dispatch_real_click(
                window, frame, cx, cy, dataset="grid_11x11", phase="zoom2x_pan_center", snapped=False
            ))
            checks.append(_dispatch_real_click(
                window, frame, ex_lo, ey_lo, dataset="grid_11x11", phase="zoom2x_pan_edge_sw", snapped=False
            ))
            checks.append(_dispatch_real_click(
                window, frame, ex_hi, ey_hi, dataset="grid_11x11", phase="zoom2x_pan_edge_se", snapped=False
            ))
        finally:
            _destroy_app(window, originals)

    # 2) 11×11 [0, 100]×[0, 100] — 真实用户开启吸附工作流（首次点击即命中精确顶点 dr == 0）
    with tempfile.TemporaryDirectory(prefix="tin_r3_probe2_") as td:
        window, _dialogs, originals = _create_app(Path(td))
        try:
            grid_pts = build_deterministic_grid_11x11()
            window.import_frame.load_points(grid_pts)
            window.import_frame._confirm_points()
            window.notebook.select(1)
            frame = window.boundary_frame
            _sync_boundary_window(window, frame)

            for phase, tx, ty in (
                ("snapped_first_click_0_0", 0.0, 0.0),
                ("snapped_edge_100_0", 100.0, 0.0),
                ("snapped_edge_100_100", 100.0, 100.0),
                ("snapped_edge_0_100", 0.0, 100.0),
            ):
                checks.append(_dispatch_real_click(
                    window, frame, tx, ty, dataset="grid_11x11", phase=phase, snapped=True
                ))
            frame.set_boundary([])
            checks.append(_dispatch_real_click(
                window, frame, 50.0, 50.0, dataset="grid_11x11", phase="snapped_center_50_50", snapped=True
            ))
            # 缩放 2× + 平移后吸附精确命中 (60, 40)
            frame.set_boundary([])
            frame.plotter.zoom_view(50.0, 50.0, 2.0)
            (zx0, zx1), (zy0, zy1) = frame.plotter.get_view()
            frame.plotter.set_view((zx0 + 10.0, zx1 + 10.0), (zy0 - 10.0, zy1 - 10.0))
            frame._view = frame.plotter.get_view()
            frame.canvas.draw()
            window.update()
            checks.append(_dispatch_real_click(
                window, frame, 60.0, 40.0, dataset="grid_11x11", phase="snapped_zoom2x_pan_60_40", snapped=True
            ))
        finally:
            _destroy_app(window, originals)

    # 3) test_data_1000.xlsx 实测样例（首次点击边缘 + 中心 + 缩放平移后中心与边缘）
    with tempfile.TemporaryDirectory(prefix="tin_r3_probe3_") as td:
        window, _dialogs, originals = _create_app(Path(td))
        try:
            pts1000, dataset_meta = load_deterministic_1000_dataset()
            window.import_frame.load_points(pts1000)
            window.import_frame._confirm_points()
            window.notebook.select(1)
            frame = window.boundary_frame
            _sync_boundary_window(window, frame)

            xs = [p.x for p in pts1000]
            ys = [p.y for p in pts1000]
            xmin, xmax = min(xs), max(xs)
            ymin, ymax = min(ys), max(ys)
            cx, cy = 0.5 * (xmin + xmax), 0.5 * (ymin + ymax)
            checks.append(_dispatch_real_click(
                window, frame, xmin, ymin, dataset="test_data_1000", phase="first_click_edge_sw", snapped=False
            ))
            checks.append(_dispatch_real_click(
                window, frame, xmax, ymax, dataset="test_data_1000", phase="edge_ne", snapped=False
            ))
            frame.set_boundary([])
            checks.append(_dispatch_real_click(
                window, frame, cx, cy, dataset="test_data_1000", phase="canvas_center", snapped=False
            ))
            frame.set_boundary([])
            frame.plotter.zoom_view(cx, cy, 2.0)
            (zx0, zx1), (zy0, zy1) = frame.plotter.get_view()
            dx_pan = 0.10 * (zx1 - zx0)
            dy_pan = -0.08 * (zy1 - zy0)
            frame.plotter.set_view((zx0 + dx_pan, zx1 + dx_pan), (zy0 + dy_pan, zy1 + dy_pan))
            frame._view = frame.plotter.get_view()
            frame.canvas.draw()
            window.update()
            (px0, px1), (py0, py1) = frame.plotter.get_view()
            checks.append(_dispatch_real_click(
                window, frame, 0.5 * (px0 + px1), 0.5 * (py0 + py1),
                dataset="test_data_1000", phase="zoom2x_pan_center", snapped=False
            ))
            checks.append(_dispatch_real_click(
                window, frame, px0 + 0.14 * (px1 - px0), py0 + 0.14 * (py1 - py0),
                dataset="test_data_1000", phase="zoom2x_pan_edge", snapped=False
            ))
        finally:
            _destroy_app(window, originals)

    unsnapped = [c for c in checks if not c["snapped"]]
    snapped_checks = [c for c in checks if c["snapped"]]
    report = {
        "label": label,
        "display": os.environ.get("DISPLAY", ""),
        "env": env_info,
        "dataset_1000": dataset_meta,
        "summary": {
            "total_checks": len(checks),
            "passed_checks": sum(1 for c in checks if c["pass"]),
            "all_passed": all(c["pass"] for c in checks),
            "max_unsnapped_dr_px": max((c["dr_px"] for c in unsnapped if c["dr_px"] is not None), default=0.0),
            "max_unsnapped_dr_data": max((c["dr"] for c in unsnapped if c["dr"] is not None), default=0.0),
            "max_snapped_dr": max((c["dr"] for c in snapped_checks if c["dr"] is not None), default=0.0),
        },
        "checks": checks,
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


# ---------------------------------------------------------------------------
# 真实 X11/Xvfb 窗口截图采集（多级兜底 + 非黑屏质量校验）
# ---------------------------------------------------------------------------

class _XWindowAttributes(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("border_width", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("visual", ctypes.c_void_p),
        ("root", ctypes.c_ulong),
        ("c_class", ctypes.c_int),
        ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int),
        ("colormap", ctypes.c_ulong),
        ("map_installed", ctypes.c_int),
        ("map_state", ctypes.c_int),
        ("all_event_masks", ctypes.c_long),
        ("your_event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int),
        ("screen", ctypes.c_void_p),
    ]


class _XImage(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("xoffset", ctypes.c_int),
        ("format", ctypes.c_int),
        ("data", ctypes.c_void_p),
        ("byte_order", ctypes.c_int),
        ("bitmap_unit", ctypes.c_int),
        ("bitmap_bit_order", ctypes.c_int),
        ("bitmap_pad", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("bytes_per_line", ctypes.c_int),
        ("bits_per_pixel", ctypes.c_int),
        ("red_mask", ctypes.c_ulong),
        ("green_mask", ctypes.c_ulong),
        ("blue_mask", ctypes.c_ulong),
    ]


def _mask_shift(mask: int) -> int:
    if mask <= 0:
        return 0
    shift = 0
    while (mask & 1) == 0:
        mask >>= 1
        shift += 1
    return shift


def _validate_screenshot(path: Path) -> Dict[str, Any]:
    import numpy as np
    from PIL import Image

    if not path.is_file() or path.stat().st_size < 5000:
        raise RuntimeError(f"截图文件缺失或过小: {path}")
    with Image.open(path) as img:
        rgb = img.convert("RGB")
        w, h = rgb.size
        arr = np.asarray(rgb, dtype=np.float32)
    mean_rgb = float(arr.mean())
    std_rgb = float(arr.std())
    if w < 600 or h < 400 or mean_rgb < 15.0 or std_rgb < 6.0:
        raise RuntimeError(
            f"截图校验未通过（疑似黑屏/白屏/裁切）: {path.name} size={w}x{h} mean={mean_rgb:.2f} std={std_rgb:.2f}"
        )
    return {
        "file": str(path),
        "bytes": path.stat().st_size,
        "width": w,
        "height": h,
        "mean_rgb": round(mean_rgb, 2),
        "std_rgb": round(std_rgb, 2),
    }


def _grab_via_libx11(window, out_path: Path) -> bool:
    import numpy as np
    from PIL import Image

    lib_path = None
    for cand in ("libX11.so.6", "libX11.so"):
        try:
            x11 = ctypes.CDLL(cand)
            lib_path = cand
            break
        except OSError:
            continue
    if lib_path is None:
        return False

    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XGetWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_XWindowAttributes)]
    x11.XGetWindowAttributes.restype = ctypes.c_int
    x11.XGetImage.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
        ctypes.c_uint, ctypes.c_uint, ctypes.c_ulong, ctypes.c_int,
    ]
    x11.XGetImage.restype = ctypes.POINTER(_XImage)
    x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    x11.XSync.restype = ctypes.c_int
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x11.XCloseDisplay.restype = ctypes.c_int
    destroy_fn = getattr(x11, "XDestroyImage", None)
    if destroy_fn is not None:
        destroy_fn.argtypes = [ctypes.POINTER(_XImage)]
        destroy_fn.restype = ctypes.c_int

    disp = x11.XOpenDisplay(None)
    if not disp:
        return False
    ximg_ptr = None
    try:
        x11.XSync(disp, 0)
        root_win = x11.XDefaultRootWindow(disp)
        root_attr = _XWindowAttributes()
        if not x11.XGetWindowAttributes(disp, root_win, ctypes.byref(root_attr)):
            return False

        rx = max(0, int(window.winfo_rootx()))
        ry = max(0, int(window.winfo_rooty()))
        w = min(int(window.winfo_width()), max(1, root_attr.width - rx))
        h = min(int(window.winfo_height()), max(1, root_attr.height - ry))
        if w <= 1 or h <= 1:
            return False

        # ZPixmap = 2, AllPlanes = (unsigned long)-1
        all_planes = ctypes.c_ulong(-1).value
        ximg_ptr = x11.XGetImage(disp, root_win, rx, ry, w, h, all_planes, 2)
        if not ximg_ptr:
            return False
        ximg = ximg_ptr.contents
        if not ximg.data or ximg.byte_order != 0 or ximg.bits_per_pixel not in (24, 32):
            return False

        raw = ctypes.string_at(ximg.data, ximg.bytes_per_line * ximg.height)
        bpp = ximg.bits_per_pixel // 8
        buf = np.frombuffer(raw, dtype=np.uint8).reshape((ximg.height, ximg.bytes_per_line))
        pix = buf[:, : ximg.width * bpp].reshape((ximg.height, ximg.width, bpp))

        if bpp == 4:
            packed = (
                pix[:, :, 0].astype(np.uint32)
                | (pix[:, :, 1].astype(np.uint32) << np.uint32(8))
                | (pix[:, :, 2].astype(np.uint32) << np.uint32(16))
                | (pix[:, :, 3].astype(np.uint32) << np.uint32(24))
            )
        else:
            packed = (
                pix[:, :, 0].astype(np.uint32)
                | (pix[:, :, 1].astype(np.uint32) << np.uint32(8))
                | (pix[:, :, 2].astype(np.uint32) << np.uint32(16))
            )
        rm = np.uint32(int(ximg.red_mask) & 0xFFFFFFFF)
        gm = np.uint32(int(ximg.green_mask) & 0xFFFFFFFF)
        bm = np.uint32(int(ximg.blue_mask) & 0xFFFFFFFF)
        r = ((packed & rm) >> np.uint32(_mask_shift(int(rm)))).astype(np.uint8)
        g = ((packed & gm) >> np.uint32(_mask_shift(int(gm)))).astype(np.uint8)
        b = ((packed & bm) >> np.uint32(_mask_shift(int(bm)))).astype(np.uint8)
        rgb = np.stack([r, g, b], axis=-1)
        Image.fromarray(rgb, mode="RGB").save(out_path, format="PNG")
        return True
    finally:
        if ximg_ptr and destroy_fn is not None:
            try:
                destroy_fn(ximg_ptr)
            except Exception:
                pass
        x11.XCloseDisplay(disp)


def _capture_window_png(window, out_path: Path) -> Dict[str, Any]:
    """多级无头 Xvfb 窗口截图（libX11 XGetImage → ImageGrab → import → xwd/scrot）。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    window.lift()
    window.update_idletasks()
    window.update()
    time.sleep(0.18)
    window.update()

    rx, ry = max(0, int(window.winfo_rootx())), max(0, int(window.winfo_rooty()))
    w, h = int(window.winfo_width()), int(window.winfo_height())
    errors: List[str] = []

    # 1. 原生 libX11 XGetImage（零外部 CLI 依赖，Xvfb 100% 稳定）
    try:
        if _grab_via_libx11(window, out_path):
            meta = _validate_screenshot(out_path)
            meta["method"] = "libX11.XGetImage"
            return meta
    except Exception as exc:
        errors.append(f"libX11: {exc}")

    # 2. Pillow ImageGrab (xcb / xdisplay)
    try:
        from PIL import ImageGrab

        img = ImageGrab.grab(bbox=(rx, ry, rx + w, ry + h), xdisplay=os.environ.get("DISPLAY"))
        img.save(out_path, format="PNG")
        meta = _validate_screenshot(out_path)
        meta["method"] = "PIL.ImageGrab"
        return meta
    except Exception as exc:
        errors.append(f"ImageGrab: {exc}")

    # 3. ImageMagick import
    if shutil.which("import"):
        try:
            subprocess.run(
                ["import", "-window", "root", "-crop", f"{w}x{h}+{rx}+{ry}", "+repage", str(out_path)],
                check=True,
                timeout=15,
            )
            meta = _validate_screenshot(out_path)
            meta["method"] = "imagemagick.import"
            return meta
        except Exception as exc:
            errors.append(f"import: {exc}")

    # 4. scrot
    if shutil.which("scrot"):
        try:
            subprocess.run(["scrot", "-o", str(out_path)], check=True, timeout=15)
            meta = _validate_screenshot(out_path)
            meta["method"] = "scrot"
            return meta
        except Exception as exc:
            errors.append(f"scrot: {exc}")

    raise RuntimeError(f"无法捕获有效 Xvfb 截图 {out_path.name}: {'; '.join(errors)}")


def run_ui_screenshots(out_dir: Path) -> Dict[str, Any]:
    """在 Xvfb 下渲染并保存 3 张高清晰度真实窗口 PNG：主界面 / 导入异常 / 结果展示。"""
    from utils.data_handler import DataImporter

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: Dict[str, Any] = {
        "display": os.environ.get("DISPLAY", ""),
        "screenshots": {},
    }

    # --- 1) 主界面 r3_ui_main.png ---
    with tempfile.TemporaryDirectory(prefix="tin_r3_shot1_") as td:
        td_path = Path(td)
        window, _dialogs, originals = _create_app(td_path, geometry="1360x840+20+20")
        try:
            pts1000, ds_meta = load_deterministic_1000_dataset()
            xlsx_path = REPO_ROOT / "test_data_1000.xlsx"
            if xlsx_path.is_file():
                src_file = xlsx_path
            else:
                import pandas as pd

                src_file = td_path / "test_data_1000.csv"
                pd.DataFrame(
                    [(p.id, p.x, p.y, p.z) for p in pts1000],
                    columns=["点号", "X坐标", "Y坐标", "实测高程"],
                ).to_csv(src_file, index=False, encoding="utf-8-sig")

            points, issues, raw_df = DataImporter.import_file(str(src_file))
            window.import_frame.file_var.set(str(src_file))
            window.import_frame.set_mapping_expanded(True)
            window.import_frame._on_import_complete(points, issues, raw_df, quiet=False)
            window.project_name = "铁路站场土方算量样例"
            window.update_idletasks()
            window.update()
            meta = _capture_window_png(window, out_dir / "r3_ui_main.png")
            meta["dataset"] = ds_meta
            manifest["screenshots"]["main"] = meta
        finally:
            _destroy_app(window, originals)

    # --- 2) 导入异常 r3_ui_import_error.png ---
    with tempfile.TemporaryDirectory(prefix="tin_r3_shot2_") as td:
        td_path = Path(td)
        window, dialogs, originals = _create_app(td_path, geometry="1360x840+20+20")
        try:
            # 2a. 先验证空文件/不可解析文件硬报错路径（非阻塞弹窗 + 内联错误横幅 + 导入错误行）
            broken_csv = td_path / "empty_broken_input.csv"
            broken_csv.write_text("", encoding="utf-8")
            hard_err = None
            try:
                DataImporter.import_file(str(broken_csv))
            except Exception as exc:
                hard_err = str(exc)
            assert hard_err, "空文件应触发 DataImporter 异常"
            window.import_frame.file_var.set(str(broken_csv))
            window.import_frame._on_import_error(hard_err)
            window.update_idletasks()
            window.update()
            assert window.import_frame.error_banner.winfo_manager(), "缺列报错后内联错误横幅未显示"
            assert any(d["kind"] == "showerror" for d in dialogs), "缺列报错未触发 showerror 回调"

            # 2b. 再导入含 NaN / 非数字 / 空高程 / 重复点号 / 重复坐标 / 异常高程的畸形实测文件，
            #     在页面上清晰展示内联红色异常横幅 + 逐条标红/标黄数据质量检查表 + 原始测点表
            corrupt_csv = td_path / "malformed_survey_nan_and_outliers.csv"
            corrupt_csv.write_text(
                "\n".join([
                    "点号,X坐标,Y坐标,实测高程",
                    "P001,100.000,200.000,50.120",
                    "P002,110.000,NaN,50.340",
                    "P003,ERR_VAL,215.000,50.250",
                    "P004,100.000,200.000,50.120",
                    "P004,120.000,220.000,50.410",
                    "P005,130.000,230.000,",
                    "P006,140.000,240.000,50.580",
                    "P007,150.000,250.000,50.610",
                    "P008,160.000,260.000,50.550",
                    "P009,170.000,270.000,50.490",
                    "P010,180.000,280.000,999.900",
                ]) + "\n",
                encoding="utf-8",
            )
            points, issues, raw_df = DataImporter.import_file(str(corrupt_csv))
            window.import_frame.file_var.set(str(corrupt_csv))
            window.import_frame.set_mapping_expanded(True)
            window.import_frame._on_import_complete(points, issues, raw_df, quiet=True)
            window.notify("检测到畸形测点数据（NaN/格式错误/重复坐标/高程异常），请修正后继续")
            window.update_idletasks()
            window.update()
            assert window.import_frame.error_banner.winfo_manager(), "畸形文件校验异常横幅未显示"
            meta = _capture_window_png(window, out_dir / "r3_ui_import_error.png")
            meta["hard_error_verified"] = hard_err
            meta["issues_detected"] = {k: len(v) for k, v in issues.items() if v}
            manifest["screenshots"]["import_error"] = meta
        finally:
            _destroy_app(window, originals)

    # --- 3) 结果展示 r3_ui_results.png ---
    with tempfile.TemporaryDirectory(prefix="tin_r3_shot3_") as td:
        td_path = Path(td)
        window, _dialogs, originals = _create_app(td_path, geometry="1360x840+20+20")
        try:
            pts1000, ds_meta = load_deterministic_1000_dataset()
            window.project_name = "铁路站场土方算量样例"
            window.import_frame.load_points(pts1000)
            window.import_frame._confirm_points()
            window.boundary_frame._create_auto_boundary()
            window.boundary_frame._confirm_boundary()
            window.update_idletasks()
            window.update()

            cf = window.calc_frame
            cf.design_elevation_var.set(50.0)
            cf.start_calculation()
            deadline = time.perf_counter() + 60.0
            while cf.result is None and time.perf_counter() < deadline:
                window.update()
                time.sleep(0.01)
            if cf.result is None:
                raise RuntimeError("计算在 60 秒内未完成")
            window.update_idletasks()
            window.update()
            cf.canvas.draw()
            window.update()

            meta = _capture_window_png(window, out_dir / "r3_ui_results.png")
            meta["dataset"] = ds_meta
            meta["result_summary"] = {
                "total_cut_m3": round(float(cf.result.total_cut), 3),
                "total_fill_m3": round(float(cf.result.total_fill), 3),
                "net_volume_m3": round(float(cf.result.net_volume), 3),
                "computed_area_m2": round(float(cf.result.computed_area), 3),
                "triangle_count": int(cf.result.triangle_count),
                "mixed_triangle_count": int(cf.result.mixed_triangle_count),
            }
            manifest["screenshots"]["results"] = meta
        finally:
            _destroy_app(window, originals)

    manifest_path = out_dir / "r3_screenshots_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="R3 Xvfb 首击精度探针与真实桌面 UI 截图采集")
    parser.add_argument("--mode", choices=("probe", "screenshots"), required=True)
    parser.add_argument("--label", default="default", help="probe 模式下的缩放档位标签（如 1x_96dpi / 1.25x_120dpi）")
    parser.add_argument("--out-json", type=Path, help="probe 模式输出 JSON 路径")
    parser.add_argument("--out-dir", type=Path, help="screenshots 模式输出目录")
    args = parser.parse_args(argv)

    if args.mode == "probe":
        if args.out_json is None:
            parser.error("--mode probe 需要指定 --out-json")
        report = run_first_click_probe(args.label, args.out_json)
        print(json.dumps(report["summary"], ensure_ascii=False))
        return 0 if report["summary"]["all_passed"] else 1

    if args.out_dir is None:
        parser.error("--mode screenshots 需要指定 --out-dir")
    manifest = run_ui_screenshots(args.out_dir)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
