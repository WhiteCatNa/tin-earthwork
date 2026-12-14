"""三维视图窗口：拖动旋转，可切换地面/设计面、调整高程夸张、另存图片。"""
import math
import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import List, Tuple

import numpy as np
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

from core.calculator import CalculationResult
from gui.theme import COLORS
from gui.widgets import WrappingButtonRow, bind_dynamic_wraplength, fit_window_geometry
from utils.view3d import MAX_FACES, draw_3d, exaggeration_value, face_count
import utils.plotter  # noqa: F401  导入时配置中文字体
import mpl_toolkits.mplot3d  # noqa: F401  注册 3d 投影（打包时确保收入）


def cancel_idle_draw(canvas: FigureCanvasTkAgg):
    """取消画布尚未执行的 draw_idle、释放 PhotoImage 并销毁画布控件，避免关闭后报 TclError/析构告警。"""
    if canvas is None:
        return
    figure = getattr(canvas, "figure", None)
    if figure is not None:
        figure.stale_callback = None
    try:
        widget = canvas.get_tk_widget()
    except (tk.TclError, AttributeError):
        widget = None
    idle = getattr(canvas, "_idle_draw_id", None)
    if idle:
        if widget is not None:
            try:
                widget.after_cancel(idle)
            except tk.TclError:
                pass
        canvas._idle_draw_id = None
    callbacks = getattr(canvas, "callbacks", None)
    if callbacks is not None and hasattr(callbacks, "callbacks"):
        callbacks.callbacks.clear()
    if widget is not None:
        try:
            if widget.winfo_exists():
                widget.destroy()
        except tk.TclError:
            pass
    if hasattr(canvas, "_tkphoto"):
        try:
            canvas._tkphoto = None
        except Exception:
            pass


def _safe_origin(origin) -> Tuple[float, float]:
    try:
        ox, oy = float(origin[0]), float(origin[1])
        if math.isfinite(ox) and math.isfinite(oy):
            return (ox, oy)
    except (TypeError, ValueError, IndexError):
        pass
    return (0.0, 0.0)


class View3DWindow(tk.Toplevel):
    def __init__(self, parent, result: CalculationResult, natural: List[np.ndarray], design: List[np.ndarray],
                 origin: Tuple[float, float], project_name: str = ""):
        super().__init__(parent)
        self._closing = False
        self._destroyed = False
        self.result = result
        self.natural = list(natural or [])
        self.design = list(design or [])
        self.origin = _safe_origin(origin)
        self.title(f"三维视图 - {project_name}" if project_name else "三维视图")
        fit_window_geometry(self, 900, 680, min_width=520, min_height=400)
        self.configure(bg=COLORS["bg"])
        try:
            self.transient(parent.winfo_toplevel())
        except tk.TclError:
            pass
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        is_compare = bool(getattr(result, "is_compare", False))
        is_design_tin = bool(getattr(result, "is_design_tin", False))
        second = "后期面" if is_compare and not is_design_tin else "设计面"
        first = "前期地面" if is_compare and not is_design_tin else "原地面"
        self.show_natural_var = tk.BooleanVar(master=self, value=True)
        self.show_design_var = tk.BooleanVar(master=self, value=True)
        self.exaggeration_var = tk.StringVar(master=self, value=f"{self._suggested_exaggeration():g}")

        bar = ttk.Frame(self, padding=(8, 6))
        bar.pack(fill=tk.X)
        controls = ttk.Frame(bar)
        controls.pack(fill=tk.X)
        ttk.Checkbutton(controls, text=first, variable=self.show_natural_var, command=self.redraw).pack(side=tk.LEFT)
        ttk.Checkbutton(controls, text=second, variable=self.show_design_var, command=self.redraw).pack(
            side=tk.LEFT, padx=(10, 0))
        ttk.Label(controls, text="高程夸张").pack(side=tk.LEFT, padx=(16, 4))
        spin = ttk.Spinbox(controls, from_=0.1, to=100, increment=0.5, width=6, textvariable=self.exaggeration_var,
                           command=self.redraw)
        spin.pack(side=tk.LEFT)
        spin.bind("<Return>", lambda _e: self.redraw())
        spin.bind("<FocusOut>", lambda _e: self.redraw())
        ttk.Label(controls, text="倍").pack(side=tk.LEFT, padx=(2, 0))

        actions = WrappingButtonRow(bar, align="left", gap=6)
        actions.pack(fill=tk.X, pady=(6, 0))
        actions.add("俯视", lambda: self._view(90, -90))
        actions.add("斜视", lambda: self._view(30, -60))
        actions.add("保存图片…", self._save)

        self.status_var = tk.StringVar(master=self)
        status_label = ttk.Label(self, textvariable=self.status_var, style="Muted.TLabel",
                                 wraplength=860, justify=tk.LEFT, padding=(8, 0, 8, 6))
        status_label.pack(side=tk.BOTTOM, fill=tk.X)
        bind_dynamic_wraplength(self, status_label, padding=20)

        self.figure = Figure(figsize=(9, 6.5), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.figure, master=self)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        self.ax = self.figure.add_axes([0.0, 0.02, 0.86, 0.96], projection="3d")   # 画布已建立，Axes3D 自动绑定鼠标旋转
        self.cax = self.figure.add_axes([0.88, 0.2, 0.02, 0.6])
        self.ax.view_init(30, -60)
        self.redraw()

    @property
    def _closed(self) -> bool:
        return self._closing

    @_closed.setter
    def _closed(self, value: bool) -> None:
        self._closing = bool(value)

    def _widget_alive(self) -> bool:
        try:
            return not self._closing and bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _suggested_exaggeration(self) -> float:
        """高差相对场地尺寸很小时自动夸张，使起伏看得出来。"""
        for group in (self.natural, self.design):
            valid = []
            for face in group:
                if face is None:
                    continue
                try:
                    arr = np.asarray(face, dtype=float)
                except (TypeError, ValueError):
                    continue
                if arr.ndim == 2 and arr.shape[0] >= 1 and arr.shape[1] >= 3:
                    pts = arr[:, :3]
                    pts = pts[np.isfinite(pts).all(axis=1)]
                    if len(pts):
                        valid.append(pts)
            if not valid:
                continue
            xyz = np.concatenate(valid, axis=0)
            span = float(np.ptp(xyz[:, :2], axis=0).max())
            relief = float(np.ptp(xyz[:, 2]))
            if not (math.isfinite(span) and math.isfinite(relief)) or relief <= 0 or span <= 0:
                return 1.0
            ratio = 0.25 * span / relief
            for nice in (1, 2, 5, 10, 20, 50, 100):
                if ratio <= nice:
                    return float(nice)
            return 100.0
        return 1.0

    def _view(self, elev: float, azim: float):
        if not self._widget_alive():
            return
        try:
            self.ax.view_init(elev, azim)
            self.canvas.draw_idle()
        except tk.TclError:
            pass

    def redraw(self):
        if not self._widget_alive():
            return
        try:
            raw = self.exaggeration_var.get().strip()
        except tk.TclError:
            return
        if not raw:
            self.status_var.set("请输入高程夸张倍数（0.1~100）")
            return
        value = exaggeration_value(raw)
        if value is None:
            self.status_var.set("高程夸张须为 0.1~100 的有效数字")
            return
        if not self.natural and not self.design:
            self.ax.clear()
            self.ax.set_axis_off()
            self.cax.clear()
            self.cax.set_visible(False)
            self.status_var.set("没有可显示的三维面数据")
            try:
                self.canvas.draw_idle()
            except tk.TclError:
                pass
            return
        try:
            show_natural = bool(self.show_natural_var.get())
            show_design = bool(self.show_design_var.get())
        except tk.TclError:
            return
        elev = 30 if self.ax.elev is None else self.ax.elev
        azim = -60 if self.ax.azim is None else self.ax.azim
        mappable = draw_3d(self.ax, self.natural, self.design, self.result, value,
                           show_natural, show_design, self.origin)
        self.ax.view_init(elev, azim)
        self.cax.clear()
        self.cax.set_visible(mappable is not None)
        if mappable is not None:
            self.figure.colorbar(mappable, cax=self.cax, label="地面高程 (m)")
        if not show_natural and not show_design:
            self.status_var.set("已隐藏全部曲面，勾选上方选项可重新显示")
        else:
            count = face_count(self.natural, self.design)
            note = "，面数较多，旋转可能较慢" if count > MAX_FACES else ""
            self.status_var.set(f"鼠标左键拖动旋转，右键拖动缩放。高程放大 {value:g} 倍显示，刻度为真实高程{note}")
        try:
            self.canvas.draw_idle()
        except tk.TclError:
            pass

    def _save(self):
        if not self._widget_alive():
            return
        path = filedialog.asksaveasfilename(parent=self, title="保存三维视图", defaultextension=".png",
                                            filetypes=[("PNG 图片", "*.png"), ("PDF", "*.pdf"), ("SVG", "*.svg")])
        if not path or not self._widget_alive():
            return
        try:
            self.figure.savefig(path, dpi=200, bbox_inches="tight")
        except Exception as error:
            if self._widget_alive():
                messagebox.showerror("保存失败", str(error), parent=self)
            return
        if self._widget_alive():
            self.status_var.set(f"已保存三维视图：{os.path.basename(path)}")

    def shutdown(self):
        if self._closing:
            return
        self._closing = True
        figure = getattr(self, "figure", None)
        if figure is not None:
            figure.stale_callback = None
            figure.clear()
        cancel_idle_draw(getattr(self, "canvas", None))
        self.natural = []
        self.design = []

    def destroy(self):
        self.shutdown()
        if self._destroyed:
            return
        self._destroyed = True
        try:
            if self.winfo_exists():
                super().destroy()
        except tk.TclError:
            pass
