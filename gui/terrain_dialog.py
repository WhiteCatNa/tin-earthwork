"""地形图 DXF、LAS 点云导入前的选项对话框。"""
import math
import tkinter as tk
from tkinter import messagebox, ttk
from typing import List, Optional, Sequence, Tuple

from gui.theme import COLORS
from gui.widgets import (
    ScrollableFrame,
    WrappingButtonRow,
    bind_dynamic_wraplength,
    parse_finite_float,
)
from utils.terrain_import import (DEFAULT_TOLERANCE, THIN_ADAPTIVE, THIN_CENTER, THIN_LOWEST, LasCloud, TerrainSource,
                                  default_selection, suggest_cell)

_VALID_THIN_METHODS = (THIN_LOWEST, THIN_CENTER, THIN_ADAPTIVE)


def _valid_positive_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


def _parse_positive_float(raw: str) -> Optional[float]:
    try:
        return parse_finite_float(raw, "数值", positive=True)
    except ValueError:
        return None


def _safe_suggested_cell(cloud: Optional[LasCloud]) -> float:
    if cloud is None or cloud.xyz is None or len(cloud.xyz) == 0:
        return 1.0
    try:
        value = float(suggest_cell(cloud.xyz))
        if math.isfinite(value) and value > 0:
            return value
    except Exception:
        pass
    return 1.0


class _OptionsDialog(tk.Toplevel):
    def __init__(self, parent, title: str):
        super().__init__(parent)
        self._closing = False
        self.title(title)
        self.configure(bg=COLORS["bg"])
        self.resizable(True, True)
        try:
            self.minsize(360, 220)
            self.transient(parent.winfo_toplevel())
        except tk.TclError:
            pass
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.result = None
        self.body = ttk.Frame(self, padding=12)
        self.body.pack(fill=tk.BOTH, expand=True)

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

    def _buttons(self):
        # 按钮栏先于 body 占底边，避免多图层 DXF 或高 DPI 下“导入/取消”按钮被挤出屏幕
        row = WrappingButtonRow(self, align="right", gap=6)
        row.pack(side=tk.BOTTOM, fill=tk.X, before=self.body, padx=12, pady=(0, 12))
        row.add("导入", self.ok, style="Accent.TButton")
        row.add("取消", self.destroy)
        self.bind("<Return>", lambda _e: self.ok() if self._widget_alive() else None)
        self.bind("<Escape>", lambda _e: self.destroy() if self._widget_alive() else None)

    def show(self):
        try:
            self.update_idletasks()
            self.grab_set()
        except tk.TclError:
            pass
        try:
            self.wait_window()
        except tk.TclError:
            pass
        return self.result

    def destroy(self):
        if self._closing:
            return
        self._closing = True
        try:
            self.grab_release()
        except tk.TclError:
            pass
        try:
            if self.winfo_exists():
                super().destroy()
        except tk.TclError:
            pass


class DxfTerrainDialog(_OptionsDialog):
    """按图层选择高程点、高程注记、等高线，设定等高线取点间距。"""

    def __init__(self, parent, sources: Sequence[TerrainSource], spacing: float = 5.0):
        super().__init__(parent, "从地形图取点")
        self.sources = list(sources or [])
        ttk.Label(self.body, text="选择参与构网的数据（按图层分组）：").pack(anchor=tk.W)
        self.vars: List[tk.BooleanVar] = []
        if not self.sources:
            ttk.Label(self.body, text="（未找到可用的地形数据）", style="Muted.TLabel").pack(anchor=tk.W, pady=(4, 0))
        else:
            layer_scroll = ScrollableFrame(self.body, max_height=280, max_width=560, follow_canvas_width=True)
            layer_scroll.pack(fill=tk.BOTH, expand=True, pady=(4, 0))
            for source, selected in zip(self.sources, default_selection(self.sources)):
                var = tk.BooleanVar(master=self, value=selected)
                self.vars.append(var)
                ttk.Checkbutton(
                    layer_scroll.body, variable=var,
                    text=f"[{source.kind}] 图层 {source.layer}：{source.description}",
                ).pack(anchor=tk.W, pady=1)
        row = ttk.Frame(self.body)
        row.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(row, text="等高线取点间距 (m)").pack(side=tk.LEFT)
        default_spacing = float(spacing) if _valid_positive_number(spacing) else 5.0
        self.spacing_var = tk.StringVar(master=self, value=f"{default_spacing:g}")
        ttk.Entry(row, textvariable=self.spacing_var, width=8).pack(side=tk.LEFT, padx=6)
        hint_label = ttk.Label(
            self.body, style="Muted.TLabel", wraplength=440, justify=tk.LEFT,
            text="高程注记常与高程点重复，有高程点时默认不选。等高线顶点全部保留，长于间距的线段加密插点。",
        )
        hint_label.pack(fill=tk.X, pady=(8, 0))
        bind_dynamic_wraplength(self.body, hint_label, padding=8, minimum=220)
        self._buttons()

    def ok(self):
        if not self._widget_alive():
            return
        selected = [var.get() for var in self.vars]
        if not any(selected):
            messagebox.showwarning("提示", "请至少选择一组数据", parent=self)
            return
        try:
            spacing = parse_finite_float(self.spacing_var.get(), "等高线取点间距", positive=True)
        except ValueError as error:
            messagebox.showwarning("提示", str(error), parent=self)
            return
        self.result = (selected, spacing)
        self.destroy()


class LasDialog(_OptionsDialog):
    """点云抽稀：地面点筛选、格网边长、每格取点方式。"""

    def __init__(self, parent, cloud: LasCloud):
        super().__init__(parent, "点云抽稀")
        self.cloud = cloud
        count = int(getattr(cloud, "count", 0)) if cloud is not None else 0
        cls = getattr(cloud, "classification", None) if cloud is not None else None
        has_cls = cls is not None and len(cls) == count and count > 0
        ground = int((cls == 2).sum()) if has_cls else 0
        version = getattr(cloud, "version", "?") if cloud is not None else "?"
        point_format = getattr(cloud, "point_format", "?") if cloud is not None else "?"
        info = f"LAS {version}，点格式 {point_format}，共 {count:,} 个点"
        if ground:
            info += f"，其中地面点（分类 2）{ground:,} 个"
        info_label = ttk.Label(self.body, text=info, wraplength=460, justify=tk.LEFT)
        info_label.pack(fill=tk.X)
        bind_dynamic_wraplength(self.body, info_label, padding=8, minimum=220)
        self.ground_var = tk.BooleanVar(master=self, value=bool(ground))
        check = ttk.Checkbutton(self.body, text="只用地面点（分类 2）", variable=self.ground_var)
        check.pack(anchor=tk.W, pady=(8, 0))
        if not ground:
            check.state(["disabled"])
        row = ttk.Frame(self.body)
        row.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(row, text="抽稀格网边长 (m)").pack(side=tk.LEFT)
        suggested_cell = _safe_suggested_cell(cloud)
        self.cell_var = tk.StringVar(master=self, value=f"{suggested_cell:g}")
        ttk.Entry(row, textvariable=self.cell_var, width=8).pack(side=tk.LEFT, padx=6)
        self.method_var = tk.StringVar(master=self, value=THIN_LOWEST)
        for value, text in ((THIN_LOWEST, "每格取最低点（去掉植被、建筑等高出地面的点）"),
                            (THIN_CENTER, "每格取最接近格网中心的点"),
                            (THIN_ADAPTIVE, "保精度抽稀：平坦处少留点、起伏处多留点")):
            ttk.Radiobutton(self.body, text=text, value=value, variable=self.method_var).pack(anchor=tk.W, pady=1)
        tolerance = ttk.Frame(self.body)
        tolerance.pack(fill=tk.X, padx=(22, 0), pady=(4, 0))
        ttk.Label(tolerance, text="高程容差 (m)").pack(side=tk.LEFT)
        self.tolerance_var = tk.StringVar(master=self, value=f"{DEFAULT_TOLERANCE:g}")
        ttk.Entry(tolerance, textvariable=self.tolerance_var, width=8).pack(side=tk.LEFT, padx=6)
        tol_hint = ttk.Label(
            self.body,
            text="每个原始点到抽稀后三角网的高差不超过此值；宜大于点云噪声的 3 倍",
            style="Muted.TLabel", wraplength=440, justify=tk.LEFT,
        )
        tol_hint.pack(fill=tk.X, padx=(22, 0), pady=(4, 0))
        bind_dynamic_wraplength(self.body, tol_hint, padding=30, minimum=220)
        self._buttons()

    def ok(self):
        if not self._widget_alive():
            return
        if self.cloud is None or getattr(self.cloud, "count", 0) == 0:
            messagebox.showwarning("提示", "点云中没有点", parent=self)
            return
        try:
            cell = parse_finite_float(self.cell_var.get(), "抽稀格网边长", positive=True)
        except ValueError as error:
            messagebox.showwarning("提示", str(error), parent=self)
            return
        method = self.method_var.get()
        if method not in _VALID_THIN_METHODS:
            messagebox.showwarning("提示", "请选择有效的抽稀方式", parent=self)
            return
        try:
            tolerance = parse_finite_float(self.tolerance_var.get(), "高程容差", positive=True)
        except ValueError as error:
            messagebox.showwarning("提示", str(error), parent=self)
            return
        self.result = (cell, method, bool(self.ground_var.get()), tolerance)
        self.destroy()


def ask_dxf_options(parent, sources) -> Optional[Tuple[List[bool], float]]:
    return DxfTerrainDialog(parent, sources).show()


def ask_las_options(parent, cloud) -> Optional[Tuple[float, str, bool, float]]:
    return LasDialog(parent, cloud).show()
