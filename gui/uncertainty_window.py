"""不确定度窗口：内插误差分布图 / 变化显著性图、推荐补测点、按精度目标规划补测、评定结果表，
可导出补测点（CSV / DXF）。"""
import csv
import math
from types import SimpleNamespace
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.collections import PolyCollection
from matplotlib.colors import ListedColormap
from matplotlib.figure import Figure
from matplotlib.patches import Patch

from core.calculator import CalculationResult, TINEarthworkCalculator
from core.survey_plan import SurveyPlan, plan_survey
from core.uncertainty import UncertaintyResult, extend_recommendations
from gui.theme import COLORS, PLOT_COLORS
from gui.view3d_window import cancel_idle_draw
from gui.widgets import (
    WrappingButtonRow,
    bind_dynamic_wraplength,
    fit_window_geometry,
    parse_finite_float,
)
import utils.plotter  # noqa: F401  导入时配置中文字体

RESULT_HEADERS = ("项目", "TIN 法 (m³)", "修正后估计 (m³)", "95% 半宽 (m³)", "半宽占比")
POINT_HEADERS = ("序号", "X", "Y", "误差指标减少 (m³)", "剩余")


def _validated_recommendations(uncertainty: UncertaintyResult):
    items = list(getattr(uncertainty, "recommendations", None) or [])
    for item in items:
        if not (math.isfinite(item.x) and math.isfinite(item.y)):
            raise ValueError("补测点坐标包含无效数字（NaN 或 Inf），无法导出")
    return items


def export_recommendations_csv(uncertainty: UncertaintyResult, path: str) -> None:
    items = _validated_recommendations(uncertainty)
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["点号", "X", "Y"])
        for k, item in enumerate(items, 1):
            writer.writerow([f"R{k}", f"{item.x:.3f}", f"{item.y:.3f}"])


def export_recommendations_dxf(uncertainty: UncertaintyResult, path: str) -> None:
    """补测点写成 POINT（图层 RECOMMEND）并标注点号，可直接导入全站仪/RTK 放样软件或 CAD。"""
    items = _validated_recommendations(uncertainty)
    lines = ["0", "SECTION", "2", "ENTITIES"]
    for k, item in enumerate(items, 1):
        lines += ["0", "POINT", "8", "RECOMMEND", "10", f"{item.x:.4f}", "20", f"{item.y:.4f}", "30", "0.0"]
        lines += ["0", "TEXT", "8", "RECOMMEND_ID", "10", f"{item.x:.4f}", "20", f"{item.y:.4f}", "30", "0.0",
                  "40", "1.0", "1", f"R{k}"]
    lines += ["0", "ENDSEC", "0", "EOF"]
    with open(path, "w", encoding="ascii") as handle:
        handle.write("\n".join(lines) + "\n")


def _fmt_number(value: float, digits: int = 2, comma: bool = True) -> str:
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        return "—"
    return f"{value:,.{digits}f}" if comma else f"{value:.{digits}f}"


def _fmt_ratio(value: float) -> str:
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        return "—"
    return f"{value:.0%}"


class UncertaintyWindow(tk.Toplevel):
    def __init__(self, parent, result: CalculationResult, project_name: str = "",
                 calculator: Optional[TINEarthworkCalculator] = None):
        if result is None or result.uncertainty is None:
            raise ValueError("缺少不确定度评定结果")
        super().__init__(parent)
        self._closing = False
        self._destroyed = False
        self._planning = False
        self.result = result
        self.calculator = calculator
        self.uncertainty: UncertaintyResult = result.uncertainty
        self.project_name = project_name
        self.plan: Optional[SurveyPlan] = None
        self.title(f"不确定度与补测点 - {project_name}" if project_name else "不确定度与补测点")
        fit_window_geometry(self, 1050, 700, min_width=640, min_height=460)
        self.configure(bg=COLORS["bg"])
        try:
            self.transient(parent.winfo_toplevel())
        except tk.TclError:
            pass
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        self.summary_var = tk.StringVar(master=self, value=self.uncertainty.summary_text())
        summary_label = ttk.Label(self, textvariable=self.summary_var, wraplength=1000,
                                  justify=tk.LEFT, padding=(8, 6, 8, 4))
        summary_label.pack(fill=tk.X)
        bind_dynamic_wraplength(self, summary_label, padding=20)

        options = ttk.Frame(self, padding=(8, 0, 8, 4))
        options.pack(fill=tk.X)
        self.view_var = tk.StringVar(master=self, value="error")
        ttk.Radiobutton(options, text="内插误差分布", value="error", variable=self.view_var,
                        command=self._draw).pack(side=tk.LEFT)
        significance = ttk.Radiobutton(options, text="变化显著性", value="significance", variable=self.view_var,
                                       command=self._draw)
        significance.pack(side=tk.LEFT, padx=(8, 0))
        if self.uncertainty.significance is None:
            significance.state(["disabled"])
        ttk.Separator(options, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=12)
        ttk.Label(options, text="精度目标：挖方、填方 95% 区间 ±").pack(side=tk.LEFT)
        self.target_var = tk.StringVar(master=self, value="2")
        target_entry = ttk.Entry(options, textvariable=self.target_var, width=5)
        target_entry.pack(side=tk.LEFT)
        target_entry.bind("<Return>", lambda _e: self.make_plan())
        ttk.Label(options, text="%").pack(side=tk.LEFT)

        action_bar = WrappingButtonRow(self, align="left", gap=6)
        action_bar.pack(fill=tk.X, padx=8, pady=(2, 4))
        self.plan_button = action_bar.add("规划补测", self.make_plan, style="Accent.TButton")
        if calculator is None:
            self.plan_button.state(["disabled"])
        state = tk.NORMAL if self.uncertainty.recommendations else tk.DISABLED
        csv_button = action_bar.add("补测点 CSV…", self._export_csv, state=state)
        dxf_button = action_bar.add("补测点 DXF…", self._export_dxf, state=state)
        self.export_buttons = [dxf_button, csv_button]

        self.plan_var = tk.StringVar(master=self, value="")
        plan_label = ttk.Label(self, textvariable=self.plan_var, wraplength=1000,
                               justify=tk.LEFT, padding=(8, 0, 8, 6))
        plan_label.pack(fill=tk.X)
        bind_dynamic_wraplength(self, plan_label, padding=20)

        pane = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        self.figure = Figure(figsize=(6, 5), dpi=100, constrained_layout=True)
        self.ax = self.figure.add_subplot(111)
        plot = ttk.Frame(pane)
        self.canvas = FigureCanvasTkAgg(self.figure, master=plot)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        pane.add(plot, weight=3)
        side = ttk.Frame(pane)
        pane.add(side, weight=2)
        self.result_tree = self._tree(side, RESULT_HEADERS, height=3)
        self.result_tree.master.pack(fill=tk.X)
        for label, tin, estimate, half, pct in self.uncertainty.rows():
            pct_text = "—" if (pct is None or not math.isfinite(pct)) else f"{pct:.1f}%"
            self.result_tree.insert(
                "", tk.END,
                values=(label, _fmt_number(tin), _fmt_number(estimate), _fmt_number(half), pct_text),
            )
        notes = list(self.uncertainty.warnings) or ["修正后估计 = TIN 法方量 − 抽稀外推估计的内插偏差"]
        if self.uncertainty.significance is not None:
            notes.append(self.uncertainty.significance.summary_text())
        notes_label = ttk.Label(side, text="\n".join(f"· {item}" for item in notes), wraplength=380,
                                style="Muted.TLabel", justify=tk.LEFT, padding=(0, 6))
        notes_label.pack(fill=tk.X)
        bind_dynamic_wraplength(side, notes_label, padding=12, minimum=160)
        ttk.Label(side, text="推荐补测点（按收益从大到小，图中编号 R1、R2…）").pack(anchor=tk.W)
        self.point_tree = self._tree(side, POINT_HEADERS)
        self.point_tree.master.pack(fill=tk.BOTH, expand=True)
        self._fill_points()
        self._draw()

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

    @property
    def points_to_export(self):
        return self.plan.batch if self.plan is not None and self.plan.batch else self.uncertainty.recommendations

    def _fill_points(self):
        if not self._widget_alive():
            return
        self.point_tree.delete(*self.point_tree.get_children())
        for k, item in enumerate(self.points_to_export, 1):
            self.point_tree.insert(
                "", tk.END,
                values=(f"R{k}", _fmt_number(item.x, 3, comma=False), _fmt_number(item.y, 3, comma=False),
                        _fmt_number(item.reduction, 2, comma=False), _fmt_ratio(item.remaining)),
            )
        state = tk.NORMAL if self.points_to_export else tk.DISABLED
        for button in self.export_buttons:
            button.config(state=state)

    def _active_point_count(self) -> int:
        if self.calculator is None:
            return 0
        period = bool(getattr(self.result, "is_compare", False)) and not bool(getattr(self.result, "is_design_tin", False))
        if period:
            compare_pts = getattr(self.calculator, "compare_points", None) or ()
            if compare_pts:
                return len(compare_pts)
        return len(getattr(self.calculator, "points", None) or ())

    def make_plan(self):
        """按精度目标规划：推荐点补到 1000 个（不足时），估计还需补测多少点，列出第一批。"""
        if not self._widget_alive() or self._planning or self.calculator is None or self.uncertainty is None:
            return
        try:
            raw_target = parse_finite_float(self.target_var.get(), "精度目标", positive=True)
        except ValueError as error:
            messagebox.showerror("规划补测", str(error), parent=self)
            return
        target = raw_target / 100.0
        if not math.isfinite(target) or not (0.0 < target < 1.0):
            messagebox.showerror("规划补测", "精度目标应在 0~100% 之间（不含 0 和 100）", parent=self)
            return
        point_count = self._active_point_count()
        if point_count < 3:
            messagebox.showerror("规划补测", "测点不足 3 个", parent=self)
            return
        self._planning = True
        try:
            try:
                self.plan_button.config(state=tk.DISABLED)
                self.config(cursor="watch")
                self.update_idletasks()
            except tk.TclError:
                return
            if not self._widget_alive():
                return
            extend_recommendations(self.calculator, self.result, self.uncertainty,
                                   min(1000, max(point_count, 50)))
            self.plan = plan_survey(self.uncertainty, point_count, target)
        except Exception as error:      # noqa: BLE001  拦截数值/几何异常并给出友好提示
            if self._widget_alive():
                messagebox.showerror("规划补测", str(error) or "规划补测失败", parent=self)
            return
        finally:
            self._planning = False
            if self._widget_alive():
                try:
                    self.config(cursor="")
                    if self.calculator is not None:
                        self.plan_button.config(state=tk.NORMAL)
                except tk.TclError:
                    pass
        if not self._widget_alive():
            return
        text = self.plan.summary_text()
        if self.plan.warnings:
            text += "。" + "；".join(self.plan.warnings)
        self.plan_var.set(text)
        self._fill_points()
        self._draw()

    def _tree(self, parent, headers, height=10):
        frame = ttk.Frame(parent)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        tree = ttk.Treeview(frame, columns=list(range(len(headers))), show="headings", height=height)
        for index, text in enumerate(headers):
            tree.heading(index, text=text)
            tree.column(index, width=80, anchor=tk.CENTER)
        vscroll = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=tree.yview)
        hscroll = ttk.Scrollbar(frame, orient=tk.HORIZONTAL, command=tree.xview)
        tree.configure(yscrollcommand=vscroll.set, xscrollcommand=hscroll.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vscroll.grid(row=0, column=1, sticky="ns")
        hscroll.grid(row=1, column=0, sticky="ew")
        return tree

    def _draw(self):
        if not self._widget_alive():
            return
        self.figure.clear()
        self.ax = ax = self.figure.add_subplot(111)
        uncertainty = self.uncertainty
        has_content = False
        if self.view_var.get() == "significance" and uncertainty.significance is not None:
            sig = uncertainty.significance
            origin_ok = (
                sig.origin is not None
                and len(sig.origin) >= 2
                and math.isfinite(sig.origin[0])
                and math.isfinite(sig.origin[1])
            )
            if (sig.classes is not None and sig.classes.size > 0
                    and math.isfinite(sig.cell) and sig.cell > 0 and origin_ok):
                ny, nx = sig.classes.shape
                x0, y0 = sig.origin[0], sig.origin[1]
                extent = (x0, x0 + nx * sig.cell, y0, y0 + ny * sig.cell)
                cmap = ListedColormap([PLOT_COLORS["fill"], "#D9D9D9", PLOT_COLORS["cut"]])
                ax.imshow(sig.classes, origin="lower", extent=extent, cmap=cmap, vmin=-1.5, vmax=1.5,
                          interpolation="nearest")
                ax.legend(handles=[Patch(color=PLOT_COLORS["cut"], label=f"显著挖方 {sig.significant_cut:,.0f} m³"),
                                   Patch(color=PLOT_COLORS["fill"], label=f"显著填方 {sig.significant_fill:,.0f} m³"),
                                   Patch(color="#D9D9D9", label=f"不显著 {sig.uncertain_ratio:.0%}")],
                          loc="upper right", fontsize=8, framealpha=0.9)
                has_content = True
            title = f"变化显著性（{sig.confidence:.0%} 检测限随地面起伏与点距变化）"
        else:
            valid = [
                (vertices, value * 100) for vertices, value in uncertainty.triangle_sigma
                if len(vertices) >= 3 and math.isfinite(value)
                and all(math.isfinite(pt[0]) and math.isfinite(pt[1]) for pt in vertices)
            ]
            if valid:
                polygons = [vertices for vertices, _ in valid]
                values = [value for _, value in valid]   # cm
                collection = PolyCollection(polygons, array=values, cmap="YlOrRd", edgecolor="none")
                ax.add_collection(collection)
                self.figure.colorbar(collection, ax=ax, shrink=0.8, label="三角形平均内插误差尺度 (cm)")
                has_content = True
            title = "内插误差分布与推荐补测点（★）"
        boundary = [
            (pt[0], pt[1]) for pt in (self.result.boundary_points or ())
            if len(pt) >= 2 and math.isfinite(pt[0]) and math.isfinite(pt[1])
        ]
        if len(boundary) >= 2:
            xs, ys = zip(*(boundary + [boundary[0]]))
            ax.plot(xs, ys, color=PLOT_COLORS["boundary"], linewidth=1.2)
            has_content = True
        points = self.points_to_export
        for k, item in enumerate(points, 1):
            if not (math.isfinite(item.x) and math.isfinite(item.y)):
                continue
            ax.plot(item.x, item.y, marker="*", markersize=11, color=PLOT_COLORS["zero"],
                    markeredgecolor="white", markeredgewidth=0.6, linestyle="none")
            if k <= 50:
                ax.annotate(f"R{k}", (item.x, item.y), xytext=(4, 3), textcoords="offset points", fontsize=7)
            has_content = True
        if self.plan is not None and self.plan.batch:
            title += f"；★ 为第一批补测 {len(self.plan.batch)} 点"
        if not has_content:
            ax.text(0.5, 0.5, "暂无可显示的分布数据", transform=ax.transAxes,
                    ha="center", va="center", color=COLORS["dim"])
            ax.set_axis_off()
        else:
            ax.autoscale_view()
            ax.set_aspect("equal", adjustable="datalim")
            ax.ticklabel_format(useOffset=False, style="plain")
        ax.set_title(title, fontsize=10)
        try:
            self.canvas.draw_idle()
        except tk.TclError:
            pass

    def _save(self, title, extension, label, writer):
        if not self._widget_alive() or not self.points_to_export:
            return
        initialfile = f"{self.project_name}_补测点{extension}" if self.project_name else f"补测点{extension}"
        path = filedialog.asksaveasfilename(parent=self, title=title, defaultextension=extension,
                                            filetypes=[(label, f"*{extension}")], initialfile=initialfile)
        if not path or not self._widget_alive():
            return
        try:
            writer(SimpleNamespace(recommendations=self.points_to_export), path)
        except Exception as error:
            if self._widget_alive():
                messagebox.showerror("导出失败", str(error), parent=self)
            return
        if self._widget_alive():
            messagebox.showinfo("导出完成", f"已保存：{path}", parent=self)

    def _export_csv(self):
        self._save("导出补测点", ".csv", "CSV 文件", export_recommendations_csv)

    def _export_dxf(self):
        self._save("导出补测点", ".dxf", "DXF 文件", export_recommendations_dxf)

    def shutdown(self):
        if self._closing:
            return
        self._closing = True
        self._planning = False
        self.calculator = None
        figure = getattr(self, "figure", None)
        if figure is not None:
            figure.stale_callback = None
            figure.clear()
        cancel_idle_draw(getattr(self, "canvas", None))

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
