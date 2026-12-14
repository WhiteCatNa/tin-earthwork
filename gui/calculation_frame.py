"""
计算设置与结果页面
"""
import math
import os
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from typing import Any, List, Callable, Optional, Dict, Tuple
from core.breaklines import Breakline
from core.balance import SoilFactors, balance_elevation, balance_plane, best_fit_plane, soil_balance
from core.calculator import COMPARE_DESIGN, SurveyPoint, CalculationResult, TINEarthworkCalculator, format_id_list
from core.contours import trace_contours
from core.sections import run_sections
from core.layers import LAYER_DEPTH, LAYER_ELEVATION, LAYER_MODES, parse_layer_values, run_layers
from core.grid_check import run_grid_check, suggest_spacing
from core.surface import PlaneDesign
from utils.view3d import surface_faces
from gui.view3d_window import View3DWindow, cancel_idle_draw
from gui.grade_window import GradeWindow
from gui.haul_window import HaulWindow
from gui.uncertainty_window import UncertaintyWindow
from core.uncertainty import evaluate_uncertainty
from gui.slope_window import SlopeWindow
from core.slope import Platform
from utils.plotter import EarthworkPlotter, create_standalone_figure, draw_section
from matplotlib.figure import Figure
from utils.data_handler import ISSUE_NAMES, DataExporter, DataImporter, DataValidator, report_labels
from utils.web_report import export_interactive_3d_html
from gui.theme import COLORS, style_text_widget
from gui.widgets import ScrollableFrame, WrappingButtonRow
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import threading
import time
import queue

DEFAULT_PROJECT_NAME = "TIN土方计算项目"
# 比较面：统一高程 / 斜面 / 两期对比 / 设计三角网（导入设计点、设计等高线）
MODE_LABELS = (("flat", "统一高程"), ("plane", "斜面"), ("compare", "两期对比"), ("design_tin", "设计三角网"))
PLANE_FIELDS = (("x0", "基准点 X0"), ("y0", "Y0"), ("h0", "基准高程 H0"), ("slope_x", "X向坡度%"), ("slope_y", "Y向坡度%"))
NET_TITLE = "净方量（挖 − 填）"


def _clone_points(points: List[SurveyPoint]) -> List[SurveyPoint]:
    """深拷贝测点列表，隔离后台计算/导出线程与主线程的可变 SurveyPoint 状态。"""
    return [
        SurveyPoint(p.id, p.x, p.y, p.z, p.design_z, p.delta_z, p.has_design_z)
        for p in points
    ]


def _clone_breaklines(lines: List[Breakline]) -> List[Breakline]:
    """复制特征线列表，避免后台计算期间主线程修改影响。"""
    return [Breakline(list(line.vertices), name=line.name) for line in lines]


class CalculationFrame(ttk.Frame):
    """计算设置与结果页面"""
    
    def __init__(self, parent, points: List[SurveyPoint], boundary: List[Tuple[float, float]],
                 project_name_getter: Optional[Callable[[], str]] = None,
                 notify: Optional[Callable[[str], None]] = None,
                 on_settings_changed: Optional[Callable[[], None]] = None,
                 breaklines_getter: Optional[Callable[[], List[Breakline]]] = None,
                 holes: Optional[List[List[Tuple[float, float]]]] = None):
        super().__init__(parent)
        self.project_name_getter = project_name_getter
        self.notify = notify or (lambda message: messagebox.showinfo("提示", message))
        self.on_settings_changed = on_settings_changed or (lambda: None)
        # 前期（或唯一一期）的特征线在边界页绘制、导入，计算时读取
        self.breaklines_getter = breaklines_getter or (lambda: [])
        self.compare_breaklines: List[Breakline] = []
        self.points = points
        self.boundary = boundary
        self.holes = list(holes or [])
        self.calculator = TINEarthworkCalculator()
        self.calculator.add_points(points)
        self.calculator.set_boundary(boundary)
        self.calculator.set_holes(self.holes)
        self.result: Optional[CalculationResult] = None
        self.design_elevation_var = tk.DoubleVar(value=self.calculator.design_elevation)
        imported_design = [point for point in points if point.has_design_z]
        unique_design = {round(point.design_z, 6) for point in imported_design}
        self.use_partition_var = tk.BooleanVar(value=len(unique_design) > 1)
        self.partition_data: Dict[str, float] = (
            {point.id: point.design_z for point in imported_design} if len(unique_design) > 1 else {}
        )
        self.design_mode_var = tk.StringVar(value="flat")
        self.plane_vars = {key: tk.StringVar(value="0") for key, _ in PLANE_FIELDS}
        self.compare_points: List[SurveyPoint] = []
        self.compare_source = ""
        self.design_tin_points: List[SurveyPoint] = []
        self.design_tin_source = ""
        self.grid_enabled_var = tk.BooleanVar(value=False)
        self.grid_spacing_var = tk.StringVar(value=f"{self._suggested_spacing():g}")
        self.trim_enabled_var = tk.BooleanVar(value=False)
        self.max_edge_var = tk.StringVar(value=f"{self._suggested_max_edge():g}")
        self.contours_enabled_var = tk.BooleanVar(value=True)
        self.contour_interval_var = tk.StringVar(value="")   # 空为自动
        self.sections_enabled_var = tk.BooleanVar(value=False)
        self.section_spacing_var = tk.StringVar(value=f"{self._suggested_spacing():g}")
        self.section_angle_var = tk.StringVar(value="0")
        self.layers_enabled_var = tk.BooleanVar(value=False)
        self.layer_mode_var = tk.StringVar(value=LAYER_ELEVATION)
        self.layer_values_var = tk.StringVar(value="")
        self.uncertainty_enabled_var = tk.BooleanVar(value=False)
        self.sigma_measure_var = tk.StringVar(value="0.02")
        self.recommend_var = tk.StringVar(value="20")
        self.loose_var = tk.StringVar(value="1.0")
        self.compact_var = tk.StringVar(value="1.0")
        self._balance_thread = None
        self._balance_events = queue.Queue()
        self._balance_poll_after_id = None
        self._detail_rows = []
        self._detail_load_after_id = None
        self._detail_batch_size = 200
        self._detail_load_token = 0
        self._calc_generation = 0
        self._input_generation = 0
        self._export_generation = 0
        self._retired_threads: List[threading.Thread] = []
        self._active_mode: Optional[str] = None
        self._applying_settings = False
        self._internal_var_update = False
        self._worker_events = queue.Queue()
        self._worker_thread = None
        self._worker_poll_after_id = None
        self._export_events = queue.Queue()
        self._export_thread = None
        self._export_poll_after_id = None
        self._export_buttons: List[ttk.Button] = []
        self._export_3d_button: Optional[ttk.Button] = None
        self.balance_plane_button: Optional[ttk.Button] = None
        self.best_fit_plane_button: Optional[ttk.Button] = None
        self.grade_button: Optional[ttk.Button] = None
        self._partition_dialog = None
        self._closing = False
        self._pending_export_path = ""
        self._balanced_level: Optional[float] = None
        self.view3d = None
        self.haul_window = None
        self.grade_window = None
        self.slope_window = None
        self.uncertainty_window = None
        self._uncertainty_thread = None
        self._uncertainty_after_id = None
        self.slope_platforms: List[Platform] = []
        self.slope_spacing: Optional[float] = None

        self._create_widgets()
        # 控件建好后再挂监听：初始化时的赋值不算“用户改了设置”
        for variable in (self.design_elevation_var, self.use_partition_var, self.design_mode_var,
                         self.grid_enabled_var, self.grid_spacing_var, *self.plane_vars.values(),
                         self.trim_enabled_var, self.max_edge_var, self.loose_var, self.compact_var,
                         self.contours_enabled_var, self.contour_interval_var, self.sections_enabled_var,
                         self.section_spacing_var, self.section_angle_var, self.layers_enabled_var,
                         self.layer_mode_var, self.layer_values_var, self.uncertainty_enabled_var,
                         self.sigma_measure_var, self.recommend_var):
            variable.trace_add("write", lambda *_: None if self._closing else self.on_settings_changed())
        self.design_mode_var.trace_add("write", self._on_design_mode_var_written)

    def _project_name(self) -> str:
        name = self.project_name_getter() if self.project_name_getter else ""
        return (name or "").strip() or DEFAULT_PROJECT_NAME

    def design_elevation_value(self) -> float:
        """读取统一设计高程；输入框不是数字时给出明确提示。"""
        try:
            value = float(self.design_elevation_var.get())
        except (tk.TclError, ValueError):
            raise ValueError("统一设计高程必须是数字") from None
        if not math.isfinite(value):
            raise ValueError("统一设计高程必须是有限数字")
        return value

    def _has_active_calc_worker(self) -> bool:
        return (
            getattr(self, "_worker_thread", None) is not None
            or getattr(self, "_balance_thread", None) is not None
            or getattr(self, "_uncertainty_thread", None) is not None
        )

    def _retire_thread(self, thread: Optional[threading.Thread]) -> None:
        retired = getattr(self, "_retired_threads", None)
        if retired is None:
            retired = []
            self._retired_threads = retired
        retired[:] = [t for t in retired if t is not None and t.is_alive()]
        if thread is not None and thread.is_alive() and thread not in retired:
            retired.append(thread)

    def _cancel_after_attr(self, attr_name: str) -> None:
        after_id = getattr(self, attr_name, None)
        if after_id is not None:
            try:
                self.after_cancel(after_id)
            except tk.TclError:
                pass
            setattr(self, attr_name, None)

    def _set_compute_controls_enabled(self, enabled: bool) -> None:
        if self._closing:
            return
        state = tk.NORMAL if enabled else tk.DISABLED
        for attr in ("calculate_button", "balance_button", "balance_plane_button",
                     "best_fit_plane_button", "grade_button"):
            btn = getattr(self, attr, None)
            if btn is not None:
                try:
                    btn.config(state=state)
                except tk.TclError:
                    pass

    def _set_export_buttons_enabled(self, enabled: bool) -> None:
        if self._closing:
            return
        if enabled and (getattr(self, "_export_thread", None) is not None or self._has_active_calc_worker()):
            return
        state = tk.NORMAL if enabled else tk.DISABLED
        for button in list(getattr(self, "_export_buttons", ())):
            if button is not None:
                try:
                    button.config(state=state)
                except tk.TclError:
                    pass
        btn_3d = getattr(self, "_export_3d_button", None)
        if btn_3d is not None:
            try:
                btn_3d.config(state=state)
            except tk.TclError:
                pass

    def _set_status_safe(self, text: str) -> None:
        if self._closing:
            return
        var = getattr(self, "status_var", None)
        if var is not None:
            try:
                var.set(text)
            except tk.TclError:
                pass

    def _set_progress_safe(self, value: float) -> None:
        if self._closing:
            return
        var = getattr(self, "progress_var", None)
        if var is not None:
            try:
                var.set(value)
            except tk.TclError:
                pass

    def _cancel_active_computations(self) -> None:
        """递增代数令牌并安全收敛当前在途计算/平衡/不确定度任务，杜绝过期旧结果覆写新状态。"""
        was_active = self._has_active_calc_worker()
        self._calc_generation = getattr(self, "_calc_generation", 0) + 1
        for attr_name in ("_worker_poll_after_id", "_balance_poll_after_id", "_uncertainty_after_id"):
            self._cancel_after_attr(attr_name)
        for thread_attr in ("_worker_thread", "_balance_thread", "_uncertainty_thread"):
            thread = getattr(self, thread_attr, None)
            if thread is not None:
                self._retire_thread(thread)
                setattr(self, thread_attr, None)
        self._worker_events = queue.Queue()
        self._balance_events = queue.Queue()
        self._balanced_level = None
        if not self._closing and was_active:
            self._set_compute_controls_enabled(True)
            self._set_export_buttons_enabled(True)
            self._set_progress_safe(0)
            self._set_status_safe("就绪")

    def cancel_pending_work(self) -> None:
        """供主窗口在打开新工程或切换项目前调用，立即作废在途后台计算。"""
        self._cancel_active_computations()

    def _on_design_mode_var_written(self, *_args) -> None:
        if self._closing or self._applying_settings or self._internal_var_update:
            return
        if self._has_active_calc_worker():
            self._cancel_active_computations()

    def _make_calculator_snapshot(
        self,
        *,
        compare_points: Optional[List[SurveyPoint]] = None,
        compare_kind: Optional[str] = None,
        breaklines: Optional[List[Breakline]] = None,
        compare_breaklines: Optional[List[Breakline]] = None,
        max_edge: Optional[float] = None,
    ) -> TINEarthworkCalculator:
        """构建独立计算器快照，使后台线程与主线程的 self.calculator / self.points 完全零共享。"""
        calc = TINEarthworkCalculator()
        calc.add_points(_clone_points(self.points))
        calc.set_boundary([(float(x), float(y)) for x, y in self.boundary])
        calc.set_holes([[(float(x), float(y)) for x, y in ring] for ring in self.holes])
        if compare_points is not None:
            if compare_kind is not None:
                calc.set_compare_points(_clone_points(compare_points), kind=compare_kind)
            else:
                calc.set_compare_points(_clone_points(compare_points) if compare_points else None)
        if breaklines is not None or compare_breaklines is not None:
            calc.set_breaklines(
                _clone_breaklines(breaklines or []),
                _clone_breaklines(compare_breaklines or []),
            )
        if max_edge is not None:
            calc.set_max_edge_length(max_edge)
        return calc

    def _commit_worker_calculator(self, worker_calc: TINEarthworkCalculator) -> None:
        """主线程签收匹配代数的计算结果时，将设计高程与高差同步回主线程测点并接管计算器。"""
        if len(worker_calc.points) == len(self.points):
            for pt, wpt in zip(self.points, worker_calc.points):
                pt.design_z = wpt.design_z
                pt.delta_z = wpt.delta_z
            worker_calc.points = self.points
        self.calculator = worker_calc

    def _close_result_windows(self) -> None:
        """输入测点或边界变化时关闭绑定旧地形/旧结果的子窗口，防跨工程写回。"""
        for name in ("view3d", "haul_window", "uncertainty_window", "grade_window"):
            window = getattr(self, name, None)
            if window is not None:
                try:
                    if hasattr(window, "shutdown"):
                        window.shutdown()
                except Exception:
                    pass
                try:
                    if window.winfo_exists():
                        window.destroy()
                except tk.TclError:
                    pass
                setattr(self, name, None)

    def _clear_result_views(self) -> None:
        """清空汇总表、明细表、断面图和三角形详情，避免作废结果继续残留在选项卡中。"""
        if self._closing:
            return
        if hasattr(self, "tree_summary"):
            try:
                self.tree_summary.delete(*self.tree_summary.get_children())
            except tk.TclError:
                pass
        if hasattr(self, "summary_warnings_var"):
            try:
                self.summary_warnings_var.set("")
            except tk.TclError:
                pass
        if hasattr(self, "tree_detail"):
            try:
                self.tree_detail.delete(*self.tree_detail.get_children())
            except tk.TclError:
                pass
        self._detail_rows = []
        if hasattr(self, "section_combo"):
            try:
                self._update_section_view()
            except tk.TclError:
                pass
        if hasattr(self, "info_text"):
            try:
                self.info_text.config(state=tk.NORMAL)
                self.info_text.delete('1.0', 'end')
                self.info_text.insert('1.0', '点击左侧图形中的三角形查看详细信息...')
                self.info_text.config(state=tk.DISABLED)
            except tk.TclError:
                pass

    def update_inputs(self, points: List[SurveyPoint], boundary: List[Tuple[float, float]],
                      holes: Optional[List[List[Tuple[float, float]]]] = None):
        """测点、边界或挖空区变化后调用：重建隔离计算器、作废在途计算与旧结果。"""
        self._input_generation += 1
        self._cancel_active_computations()
        self._close_result_windows()
        self.points = list(points)
        self.boundary = list(boundary)
        self.holes = [list(ring) for ring in (holes or [])]
        # 重建全新 TINEarthworkCalculator，避免与任何正在退出的后台线程并发修改同一实例
        calc = TINEarthworkCalculator()
        calc.add_points(self.points)
        calc.set_boundary(list(self.boundary))
        calc.set_holes(self.holes)
        self.calculator = calc
        self._invalidate_result(cancel_workers=False)

    def _invalidate_result(self, *, cancel_workers: bool = True):
        """输入或设计面变了，旧结果作废：递增代数作废在途计算、清旧表/卡并重画测点图。"""
        if cancel_workers:
            self._cancel_active_computations()
        had_result = self.result is not None
        self.result = None
        self._detail_load_token += 1
        self._cancel_after_attr("_detail_load_after_id")
        self._clear_result_views()
        self._show_result_cards(None, stale=had_result)
        self._refresh_plot()

    def apply_design_settings(self, design_elevation: float, use_partition: bool, partition: Dict[str, float],
                              design_mode: str = "flat", design_plane: Optional[Dict[str, float]] = None,
                              compare_points: Optional[List[SurveyPoint]] = None, compare_source: str = "",
                              design_points: Optional[List[SurveyPoint]] = None, design_source: str = "",
                              grid_enabled: bool = False, grid_spacing: Optional[float] = None,
                              max_edge_length: Optional[float] = None,
                              soil_factors: Optional[Dict[str, float]] = None,
                              contours_enabled: bool = True, contour_interval: Optional[float] = None,
                              sections_enabled: bool = False, section_spacing: Optional[float] = None,
                              section_angle: float = 0.0, layers: Optional[Dict[str, Any]] = None,
                              slope_design: Optional[Dict[str, Any]] = None,
                              uncertainty: Optional[Dict[str, Any]] = None,
                              compare_breaklines: Optional[List[Breakline]] = None):
        """恢复工程文件中的比较面、分区、后期测点、方格网、三角网清理和可松性系数设置。"""
        self._cancel_active_computations()
        self._applying_settings = True
        try:
            self.design_elevation_var.set(design_elevation)
            self.use_partition_var.set(bool(use_partition))
            self.partition_data = dict(partition or {})
            self._toggle_partition()
            if design_plane:
                plane = PlaneDesign.from_dict(design_plane)
                for key, _ in PLANE_FIELDS:
                    self.plane_vars[key].set(f"{getattr(plane, key):g}")
            else:
                for key, _ in PLANE_FIELDS:
                    self.plane_vars[key].set("0")
            self.set_compare_points(list(compare_points or []), compare_source)
            self.set_compare_breaklines(list(compare_breaklines or []))
            self.set_design_tin_points(list(design_points or []), design_source)
            self.grid_enabled_var.set(bool(grid_enabled))
            self.grid_spacing_var.set(f"{grid_spacing:g}" if grid_spacing else f"{self._suggested_spacing():g}")
            self.trim_enabled_var.set(bool(max_edge_length))
            self.max_edge_var.set(f"{max_edge_length:g}" if max_edge_length else f"{self._suggested_max_edge():g}")
            self.contours_enabled_var.set(bool(contours_enabled))
            self.contour_interval_var.set(f"{contour_interval:g}" if contour_interval else "")
            self.sections_enabled_var.set(bool(sections_enabled))
            self.section_spacing_var.set(f"{section_spacing:g}" if section_spacing else f"{self._suggested_spacing():g}")
            self.section_angle_var.set(f"{section_angle or 0:g}")
            slope_design = slope_design or {}
            self.slope_platforms = [Platform.from_dict(item) for item in slope_design.get("platforms") or []]
            self.slope_spacing = slope_design.get("spacing") or None
            layers = layers or {}
            self.layers_enabled_var.set(bool(layers.get("enabled")))
            self.layer_mode_var.set(layers.get("mode") if layers.get("mode") in LAYER_MODES else LAYER_ELEVATION)
            self.layer_values_var.set(str(layers.get("values") or ""))
            uncertainty = uncertainty or {}
            self.uncertainty_enabled_var.set(bool(uncertainty.get("enabled")))
            sigma_val = uncertainty.get("sigma_measure")
            recommend_val = uncertainty.get("recommend")
            self.sigma_measure_var.set(f"{0.02 if sigma_val is None else sigma_val:g}")
            self.recommend_var.set(str(int(20 if recommend_val is None else recommend_val)))
            factors = SoilFactors.from_dict(soil_factors)
            self.loose_var.set(f"{factors.loose:g}")
            self.compact_var.set(f"{factors.compact:g}")
            self.design_mode_var.set(design_mode if design_mode in dict(MODE_LABELS) else "flat")
            self._on_mode_change()
            if self.design_mode_var.get() == "plane" and not design_plane:
                self._fill_plane_defaults()
            overrides = self.partition_data if self.use_partition_var.get() else {}
            if self.partition_data and self.use_partition_var.get():
                self.partition_label.config(
                    text=f"已设置 {len(self.partition_data)} 个分区高程", foreground=COLORS["ink"]
                )
            else:
                self.partition_label.config(text="未设置", foreground=COLORS["dim"])
            if self.design_mode_var.get() == "plane" and design_plane:
                self.calculator.set_design_plane(PlaneDesign.from_dict(design_plane), overrides)
            elif overrides:
                self.calculator.set_design_elevations(overrides, default=design_elevation)
            else:
                self.calculator.set_design_elevation(design_elevation)
        finally:
            self._applying_settings = False
        self._invalidate_result(cancel_workers=False)

    def design_settings(self) -> Dict[str, Any]:
        """当前的比较面与方格网设置，供保存工程。输入框不是数字时抛出 ValueError。"""
        mode = self.design_mode_var.get()
        use_partition = bool(self.use_partition_var.get())
        try:
            design_elevation = self.design_elevation_value()
        except ValueError:
            if mode == "flat" or use_partition:
                raise
            fallback = float(getattr(self.calculator, "design_elevation", 0.0) or 0.0)
            design_elevation = fallback if math.isfinite(fallback) else 0.0
        plane = None
        try:
            plane = self.plane_value().to_dict()
        except ValueError:
            if mode == "plane":
                raise
        spacing = None
        try:
            spacing = self.grid_spacing_value()
        except ValueError:
            if self.grid_enabled_var.get():
                raise
        max_edge = self.max_edge_value() if self.trim_enabled_var.get() else None
        factors = self.soil_factors_value()
        contours_enabled = bool(self.contours_enabled_var.get())
        contour_interval = None
        try:
            contour_interval = self.contour_interval_value()
        except ValueError:
            if contours_enabled:
                raise
        return {
            "design_mode": mode,
            "design_elevation": design_elevation,
            "design_plane": plane,
            "use_partition": use_partition,
            "partition": dict(self.partition_data),
            "compare_points": list(self.compare_points),
            "compare_source": self.compare_source,
            "compare_breaklines": list(self.compare_breaklines),
            "design_points": list(self.design_tin_points),
            "design_source": self.design_tin_source,
            "grid_enabled": bool(self.grid_enabled_var.get()),
            "grid_spacing": spacing,
            "max_edge_length": max_edge,
            "soil_factors": None if factors.is_default else factors.to_dict(),
            "contours_enabled": contours_enabled,
            "contour_interval": contour_interval,
            **self._section_settings(),
            **self._layer_settings(),
            **self._uncertainty_settings(),
            "slope_design": ({"platforms": [p.to_dict() for p in self.slope_platforms], "spacing": self.slope_spacing}
                             if self.slope_platforms else None),
        }

    def plane_value(self) -> PlaneDesign:
        values = {}
        for key, label in PLANE_FIELDS:
            try:
                values[key] = float(self.plane_vars[key].get())
            except ValueError:
                raise ValueError(f"斜面参数“{label}”必须是数字") from None
            if not math.isfinite(values[key]):
                raise ValueError(f"斜面参数“{label}”必须是有限数字")
        return PlaneDesign(**values)

    def grid_spacing_value(self) -> float:
        try:
            spacing = float(self.grid_spacing_var.get())
        except ValueError:
            raise ValueError("方格边长必须是数字") from None
        if not math.isfinite(spacing) or spacing <= 0:
            raise ValueError("方格边长必须大于 0")
        return spacing

    def max_edge_value(self) -> float:
        try:
            length = float(self.max_edge_var.get())
        except ValueError:
            raise ValueError("最大边长必须是数字") from None
        if not math.isfinite(length) or length <= 0:
            raise ValueError("最大边长必须大于 0")
        return length

    def section_values(self) -> Tuple[float, float]:
        """(断面间距, 推进方向角)。"""
        try:
            spacing = float(self.section_spacing_var.get())
            angle = float(self.section_angle_var.get() or 0)
        except ValueError:
            raise ValueError("断面间距和方向角必须是数字") from None
        if not math.isfinite(spacing) or spacing <= 0:
            raise ValueError("断面间距必须大于 0")
        if not math.isfinite(angle):
            raise ValueError("断面方向角必须是数字")
        return spacing, angle

    def _section_settings(self) -> Dict[str, Any]:
        enabled = bool(self.sections_enabled_var.get())
        try:
            spacing, angle = self.section_values()
        except ValueError:
            if enabled:
                raise
            spacing, angle = None, 0.0
        return {"sections_enabled": enabled, "section_spacing": spacing, "section_angle": angle}

    def layer_values(self) -> Tuple[str, List[float]]:
        """(分层方式, 分界值)。"""
        mode = self.layer_mode_var.get()
        return mode, parse_layer_values(self.layer_values_var.get(), mode)

    def _layer_settings(self) -> Dict[str, Any]:
        enabled = bool(self.layers_enabled_var.get())
        text = self.layer_values_var.get().strip()
        if enabled:
            self.layer_values()
        if not enabled and not text:
            return {"layers": None}
        return {"layers": {"enabled": enabled, "mode": self.layer_mode_var.get(), "values": text}}

    def uncertainty_values(self) -> Tuple[float, int]:
        """(测量中误差 m, 推荐补测点数)。"""
        try:
            sigma = float(self.sigma_measure_var.get())
        except ValueError:
            raise ValueError("测量中误差必须是数字") from None
        if not math.isfinite(sigma) or sigma < 0 or sigma > 1:
            raise ValueError("测量中误差应在 0~1 m 之间")
        try:
            count = int(self.recommend_var.get().strip() or 0)
        except ValueError:
            raise ValueError("推荐补测点数必须是整数") from None
        if count < 0 or count > 1000:
            raise ValueError("推荐补测点数应在 0~1000 之间")
        return sigma, count

    def _uncertainty_settings(self) -> Dict[str, Any]:
        enabled = bool(self.uncertainty_enabled_var.get())
        if not enabled:
            return {"uncertainty": None}
        sigma, count = self.uncertainty_values()
        return {"uncertainty": {"enabled": True, "sigma_measure": sigma, "recommend": count}}

    def contour_interval_value(self) -> Optional[float]:
        """等高距；空为自动。"""
        text = self.contour_interval_var.get().strip()
        if not text:
            return None
        try:
            interval = float(text)
        except ValueError:
            raise ValueError("等高距必须是数字，留空为自动") from None
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError("等高距必须大于 0")
        return interval

    def soil_factors_value(self) -> SoilFactors:
        values = []
        for var, name in ((self.loose_var, "最初可松性系数 Ks"), (self.compact_var, "最终可松性系数 Ks'")):
            try:
                value = float(var.get())
            except ValueError:
                raise ValueError(f"{name}必须是数字") from None
            if not math.isfinite(value):
                raise ValueError(f"{name}必须是有限数字")
            values.append(value)
        return SoilFactors(*values).validate()

    def _suggested_max_edge(self) -> float:
        """建议的最大边长：测点平均间距的 5 倍，取整到 5 m。"""
        extent = self._site_extent()
        if extent is None or len(self.points) < 3:
            return 50.0
        xmin, ymin, xmax, ymax = extent
        spacing = math.sqrt(max((xmax - xmin) * (ymax - ymin), 1e-9) / len(self.points))
        return max(5.0, round(spacing * 5 / 5) * 5)

    def _site_extent(self) -> Optional[Tuple[float, float, float, float]]:
        coords = list(self.boundary) or [(p.x, p.y) for p in self.points]
        if not coords:
            return None
        xs = [float(x) for x, _ in coords]
        ys = [float(y) for _, y in coords]
        return min(xs), min(ys), max(xs), max(ys)

    def _suggested_spacing(self) -> float:
        extent = self._site_extent()
        if extent is None:
            return 10.0
        xmin, ymin, xmax, ymax = extent
        return suggest_spacing(xmax - xmin, ymax - ymin)

    def _fill_plane_defaults(self, include_height: bool = True):
        """基准点取场地中心；include_height 时基准高程取测点高程中位数。坡度保持不变。"""
        extent = self._site_extent()
        if extent is None:
            return
        xmin, ymin, xmax, ymax = extent
        self.plane_vars["x0"].set(f"{(xmin + xmax) / 2:.3f}")
        self.plane_vars["y0"].set(f"{(ymin + ymax) / 2:.3f}")
        if include_height and self.points:
            zs = sorted(p.z for p in self.points)
            middle = len(zs) // 2
            median = zs[middle] if len(zs) % 2 else (zs[middle - 1] + zs[middle]) / 2
            self.plane_vars["h0"].set(f"{median:.3f}")

    def set_compare_points(self, points: List[SurveyPoint], source: str = ""):
        """设置两期对比的后期测点（导入文件或恢复工程时调用）。"""
        self.compare_points = list(points)
        self.compare_source = source
        if not self._applying_settings:
            self._invalidate_result()
        self.on_settings_changed()
        if hasattr(self, "compare_label"):
            if self.compare_points:
                name = os.path.basename(source) if source else "工程文件"
                self.compare_label.config(text=f"已导入 {len(self.compare_points)} 个后期测点（{name}）",
                                          foreground=COLORS["ink"])
            else:
                self.compare_label.config(text="未导入后期测量数据", foreground=COLORS["dim"])

    def set_design_tin_points(self, points: List[SurveyPoint], source: str = ""):
        """设置设计三角网的设计点（导入文件或恢复工程时调用）。"""
        self.design_tin_points = list(points)
        self.design_tin_source = source
        if not self._applying_settings:
            self._invalidate_result()
        self.on_settings_changed()
        if hasattr(self, "design_tin_label"):
            if self.design_tin_points:
                name = os.path.basename(source) if source else "工程文件"
                self.design_tin_label.config(text=f"已导入 {len(self.design_tin_points)} 个设计点（{name}）",
                                             foreground=COLORS["ink"])
            else:
                self.design_tin_label.config(text="未导入设计点", foreground=COLORS["dim"])

    def _import_design_tin(self):
        filepath = filedialog.askopenfilename(
            title="导入设计面数据",
            filetypes=[("设计面数据", "*.dxf *.xlsx *.xls *.csv *.txt *.dat"), ("所有文件", "*.*")],
        )
        if filepath:
            self.load_design_tin_file(filepath)

    def load_design_tin_file(self, filepath: str) -> bool:
        """导入设计点：DXF 取高程点、3DFACE、设计等高线等；表格/文本按测点格式读取。"""
        try:
            if filepath.lower().endswith(".dxf"):
                from utils.design_import import import_design_points_from_dxf
                points = import_design_points_from_dxf(filepath)
            else:
                points, _, _ = DataImporter.import_file(filepath)
        except Exception as error:
            messagebox.showerror("导入失败", str(error))
            return False
        if len(points) < 3:
            messagebox.showerror("导入失败", "设计面至少需要 3 个设计点")
            return False
        zs = [p.z for p in points]
        if not messagebox.askokcancel(
            "确认设计面数据",
            f"识别到 {len(points)} 个设计点，设计高程 {min(zs):.3f} ~ {max(zs):.3f} m。\n\n使用这批点构建设计三角网？",
        ):
            return False
        self.set_design_tin_points(points, filepath)
        return True

    def _create_widgets(self):
        # 左侧：设置面板。“开始计算”和进度固定在底部；设置项放在可滚动区域，窗口偏矮时滚动查看
        left_frame = ttk.LabelFrame(self, text="计算设置", padding=12)
        left_frame.pack(side=tk.LEFT, fill=tk.Y, padx=(10, 6), pady=10)

        bottom = ttk.Frame(left_frame)
        bottom.pack(side=tk.BOTTOM, fill=tk.X)
        ttk.Separator(bottom, orient='horizontal').pack(fill=tk.X, pady=(4, 8))
        self.calculate_button = ttk.Button(
            bottom,
            text="开始计算（F5）",
            command=self.start_calculation,
            style='Accent.TButton'
        )
        self.calculate_button.pack(fill=tk.X, ipady=5)
        self.progress_var = tk.DoubleVar()
        self.progress = ttk.Progressbar(bottom, variable=self.progress_var, maximum=100)
        self.progress.pack(fill=tk.X, pady=8)
        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(bottom, textvariable=self.status_var, style="Muted.TLabel").pack(anchor=tk.W)

        self.settings = ScrollableFrame(left_frame)
        self.settings.pack(fill=tk.BOTH, expand=True)
        body = self.settings.body

        # 比较面：统一高程 / 斜面 / 两期对比
        ttk.Label(body, text="比较面", style="Title.TLabel").pack(anchor=tk.W, pady=(0, 4))
        mode_row = ttk.Frame(body)
        mode_row.pack(fill=tk.X)
        for value, label in MODE_LABELS:
            ttk.Radiobutton(mode_row, text=label, value=value, variable=self.design_mode_var,
                            command=self._on_mode_change).pack(side=tk.LEFT, padx=(0, 10))

        self.mode_container = ttk.Frame(body)
        self.mode_container.pack(fill=tk.X, pady=(6, 0))

        self.flat_frame = ttk.Frame(self.mode_container)
        flat_row = ttk.Frame(self.flat_frame)
        flat_row.pack(fill=tk.X)
        ttk.Label(flat_row, text="设计高程 (m)").pack(side=tk.LEFT)
        elevation_entry = ttk.Entry(flat_row, textvariable=self.design_elevation_var, width=10)
        elevation_entry.pack(side=tk.LEFT, padx=6)
        elevation_entry.bind("<Return>", lambda _event: self.start_calculation())
        ttk.Button(flat_row, text="从数据估算", command=self._estimate_elevation).pack(side=tk.LEFT)
        balance_row = ttk.Frame(self.flat_frame)
        balance_row.pack(fill=tk.X, pady=(6, 0))
        self.balance_button = ttk.Button(balance_row, text="挖填平衡", command=self._balance_elevation)
        self.balance_button.pack(side=tk.LEFT)
        ttk.Label(balance_row, text="求挖方 = 填方的设计高程并计算", style="Muted.TLabel").pack(
            side=tk.LEFT, padx=6)

        self.plane_frame = ttk.Frame(self.mode_container)
        positions = {"x0": (0, 0), "y0": (0, 1), "h0": (1, 0), "slope_x": (2, 0), "slope_y": (2, 1)}
        for key, label in PLANE_FIELDS:
            row, column = positions[key]
            ttk.Label(self.plane_frame, text=label).grid(row=row, column=column * 2, sticky="w", pady=2)
            ttk.Entry(self.plane_frame, textvariable=self.plane_vars[key], width=10).grid(
                row=row, column=column * 2 + 1, sticky="w", padx=(4, 8), pady=2)
        ttk.Button(self.plane_frame, text="基准点取场地中心",
                   command=lambda: self._fill_plane_defaults(include_height=False)).grid(
            row=1, column=2, columnspan=2, sticky="ew", pady=2)
        ttk.Label(self.plane_frame, text="坡度沿 +X / +Y 方向升高为正", style="Muted.TLabel").grid(
            row=3, column=0, columnspan=4, sticky="w")
        self.balance_plane_button = ttk.Button(self.plane_frame, text="按坡度求平衡 H0", command=self._balance_plane)
        self.balance_plane_button.grid(
            row=4, column=0, columnspan=2, sticky="ew", pady=(4, 0), padx=(0, 4))
        self.best_fit_plane_button = ttk.Button(self.plane_frame, text="最小二乘最优斜面", command=self._best_fit_plane)
        self.best_fit_plane_button.grid(
            row=4, column=2, columnspan=2, sticky="ew", pady=(4, 0))
        self.grade_button = ttk.Button(self.plane_frame, text="按费用优化设计面（含调配运距）…", command=self._open_grade)
        self.grade_button.grid(
            row=5, column=0, columnspan=4, sticky="ew", pady=(4, 0))

        self.compare_frame = ttk.Frame(self.mode_container)
        compare_buttons = ttk.Frame(self.compare_frame)
        compare_buttons.pack(fill=tk.X)
        ttk.Button(compare_buttons, text="导入后期测量数据…", command=self._import_compare_points).pack(side=tk.LEFT)
        ttk.Button(compare_buttons, text="后期 X/Y 互换", command=self._swap_compare_xy).pack(side=tk.LEFT, padx=6)
        self.compare_label = ttk.Label(self.compare_frame, style="Muted.TLabel", text="未导入后期测量数据")
        self.compare_label.pack(anchor=tk.W, pady=(4, 0))
        ttk.Label(self.compare_frame, text="前期 = 数据导入页的测点；高差 = 前期 − 后期",
                  style="Muted.TLabel").pack(anchor=tk.W)
        line_buttons = ttk.Frame(self.compare_frame)
        line_buttons.pack(fill=tk.X, pady=(4, 0))
        ttk.Button(line_buttons, text="后期特征线（DXF）…",
                   command=self.import_compare_breaklines_dxf).pack(side=tk.LEFT)
        ttk.Button(line_buttons, text="清除", command=lambda: self.set_compare_breaklines([])).pack(
            side=tk.LEFT, padx=6)
        self.compare_breakline_label = ttk.Label(self.compare_frame, style="Muted.TLabel",
                                                 text="后期未设特征线（前期特征线在边界页设置）")
        self.compare_breakline_label.pack(anchor=tk.W)

        self.design_tin_frame = ttk.Frame(self.mode_container)
        ttk.Button(self.design_tin_frame, text="导入设计点 / 设计等高线…", command=self._import_design_tin).pack(anchor=tk.W)
        self.design_tin_label = ttk.Label(self.design_tin_frame, style="Muted.TLabel", text="未导入设计点")
        self.design_tin_label.pack(anchor=tk.W, pady=(4, 0))
        ttk.Label(self.design_tin_frame, text="DXF 读高程点、3DFACE、带标高的等高线\n高差 = 实测 − 设计",
                  style="Muted.TLabel").pack(anchor=tk.W)

        # 分区设计高程（统一高程、斜面时可用）
        self.partition_check = ttk.Checkbutton(body, text="分区设计高程（个别点单独指定）",
                                               variable=self.use_partition_var, command=self._toggle_partition)
        self.partition_check.pack(anchor=tk.W, pady=(8, 0))

        self.partition_frame = ttk.Frame(body)
        self.partition_frame.pack(fill=tk.X, pady=6)
        ttk.Button(self.partition_frame, text="编辑分区高程", command=self._edit_partition).pack(fill=tk.X)
        self.partition_label = ttk.Label(self.partition_frame, text="未设置", style="Muted.TLabel")
        self.partition_label.pack(anchor=tk.W, pady=6)
        self._toggle_partition()
        if self.partition_data:
            self.partition_label.config(
                text=f"已从文件导入 {len(self.partition_data)} 个分区高程",
                foreground=COLORS["ink"],
            )
        self.update_idletasks()
        widest = max(frame.winfo_reqwidth() for frame in (self.flat_frame, self.plane_frame, self.compare_frame,
                                                          self.design_tin_frame))
        ttk.Frame(self.mode_container, width=widest, height=1).pack(side=tk.BOTTOM)
        self._on_mode_change()

        # 土方平衡：可松性系数
        ttk.Separator(body, orient='horizontal').pack(fill=tk.X, pady=8)
        ttk.Label(body, text="土方平衡", style="Title.TLabel").pack(anchor=tk.W, pady=(0, 4))
        factor_row = ttk.Frame(body)
        factor_row.pack(fill=tk.X)
        ttk.Label(factor_row, text="Ks").pack(side=tk.LEFT)
        ttk.Entry(factor_row, textvariable=self.loose_var, width=6).pack(side=tk.LEFT, padx=(4, 12))
        ttk.Label(factor_row, text="Ks'").pack(side=tk.LEFT)
        ttk.Entry(factor_row, textvariable=self.compact_var, width=6).pack(side=tk.LEFT, padx=4)
        ttk.Label(body, text="Ks = 松方/自然方，Ks' = 压实方/自然方\n都填 1 表示不换算",
                  style="Muted.TLabel").pack(anchor=tk.W)

        # 等高线
        ttk.Separator(body, orient='horizontal').pack(fill=tk.X, pady=8)
        contour_row = ttk.Frame(body)
        contour_row.pack(fill=tk.X)
        ttk.Checkbutton(contour_row, text="等高线", variable=self.contours_enabled_var).pack(side=tk.LEFT)
        ttk.Label(contour_row, text="等高距 (m)").pack(side=tk.LEFT, padx=(10, 4))
        ttk.Entry(contour_row, textvariable=self.contour_interval_var, width=6).pack(side=tk.LEFT)
        ttk.Label(contour_row, text="空为自动", style="Muted.TLabel").pack(side=tk.LEFT, padx=4)

        # 断面法
        ttk.Separator(body, orient='horizontal').pack(fill=tk.X, pady=8)
        section_row = ttk.Frame(body)
        section_row.pack(fill=tk.X)
        ttk.Checkbutton(section_row, text="断面法校核", variable=self.sections_enabled_var).pack(side=tk.LEFT)
        ttk.Label(section_row, text="间距 (m)").pack(side=tk.LEFT, padx=(10, 4))
        ttk.Entry(section_row, textvariable=self.section_spacing_var, width=6).pack(side=tk.LEFT)
        angle_row = ttk.Frame(body)
        angle_row.pack(fill=tk.X, pady=(2, 0))
        ttk.Label(angle_row, text="推进方向 (°)").pack(side=tk.LEFT)
        ttk.Entry(angle_row, textvariable=self.section_angle_var, width=6).pack(side=tk.LEFT, padx=4)
        ttk.Label(angle_row, text="0 沿 X，90 沿 Y", style="Muted.TLabel").pack(side=tk.LEFT)

        # 分层土方
        ttk.Separator(body, orient='horizontal').pack(fill=tk.X, pady=8)
        layer_row = ttk.Frame(body)
        layer_row.pack(fill=tk.X)
        ttk.Checkbutton(layer_row, text="分层土方", variable=self.layers_enabled_var).pack(side=tk.LEFT)
        for value, text in ((LAYER_ELEVATION, "按高程"), (LAYER_DEPTH, "按深度")):
            ttk.Radiobutton(layer_row, text=text, value=value, variable=self.layer_mode_var).pack(
                side=tk.LEFT, padx=(8, 0))
        layer_values = ttk.Frame(body)
        layer_values.pack(fill=tk.X, pady=(2, 0))
        ttk.Label(layer_values, text="分界").pack(side=tk.LEFT)
        ttk.Entry(layer_values, textvariable=self.layer_values_var, width=16).pack(side=tk.LEFT, padx=4)
        ttk.Label(layer_values, text="高程或深度 (m)，逗号分隔", style="Muted.TLabel").pack(side=tk.LEFT)

        # 不确定度评定
        ttk.Separator(body, orient='horizontal').pack(fill=tk.X, pady=8)
        ttk.Checkbutton(body, text="不确定度评定与补测点推荐", variable=self.uncertainty_enabled_var).pack(anchor=tk.W)
        uncertainty_row = ttk.Frame(body)
        uncertainty_row.pack(fill=tk.X, pady=(2, 0))
        ttk.Label(uncertainty_row, text="测量中误差 (m)").pack(side=tk.LEFT)
        ttk.Entry(uncertainty_row, textvariable=self.sigma_measure_var, width=6).pack(side=tk.LEFT, padx=4)
        ttk.Label(uncertainty_row, text="补测点数").pack(side=tk.LEFT, padx=(6, 4))
        ttk.Entry(uncertainty_row, textvariable=self.recommend_var, width=5).pack(side=tk.LEFT)

        # 三角网清理
        ttk.Separator(body, orient='horizontal').pack(fill=tk.X, pady=8)
        trim_row = ttk.Frame(body)
        trim_row.pack(fill=tk.X)
        ttk.Checkbutton(trim_row, text="剔除长边三角形", variable=self.trim_enabled_var).pack(side=tk.LEFT)
        ttk.Label(trim_row, text="边长 > (m)").pack(side=tk.LEFT, padx=(10, 4))
        ttk.Entry(trim_row, textvariable=self.max_edge_var, width=6).pack(side=tk.LEFT)

        # 方格网校核
        ttk.Separator(body, orient='horizontal').pack(fill=tk.X, pady=8)
        grid_row = ttk.Frame(body)
        grid_row.pack(fill=tk.X)
        ttk.Checkbutton(grid_row, text="方格网法校核", variable=self.grid_enabled_var).pack(side=tk.LEFT)
        ttk.Label(grid_row, text="边长 (m)").pack(side=tk.LEFT, padx=(10, 4))
        ttk.Entry(grid_row, textvariable=self.grid_spacing_var, width=6).pack(side=tk.LEFT)

        self.show_tin_var = tk.BooleanVar(value=True)
        self.show_contour_var = tk.BooleanVar(value=True)
        self.show_points_var = tk.BooleanVar(value=True)
        self.show_boundary_var = tk.BooleanVar(value=True)
        self.show_breaklines_var = tk.BooleanVar(value=True)
        self.show_levels_var = tk.BooleanVar(value=True)

        # 右侧：结果显示
        right_frame = ttk.Frame(self)
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=(6, 10), pady=10)

        # 底部导出按钮：先于结果选项卡 pack（side=BOTTOM），窗口偏矮时由图形区收缩，按钮不被挤掉
        # 窗口较窄（如 1024×768 屏幕）时自动折成两行，按钮不会被挤掉
        export_frame = WrappingButtonRow(right_frame)
        export_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=(8, 0))
        for text, command in (
            ("导出 Excel 报告", self._export_excel),
            ("导出 CSV 明细", self._export_csv),
            ("导出 DXF", self._export_dxf),
            ("导出 PDF 计算书", self._export_pdf),
            ("导出高清图片", self._export_image),
            ("生成文本报告", self._export_text),
        ):
            self._export_buttons.append(export_frame.add(text, command))

        # 结果卡片：计算完成后直接显示主要数字，不必每次看弹窗。
        # 横排放在结果选项卡上方，左栏留给计算设置（小屏上左栏高度紧张）
        cards = ttk.Frame(right_frame)
        cards.pack(side=tk.TOP, fill=tk.X, pady=(0, 6))
        self._cards = {}
        for column, (key, title, kind, unit) in enumerate((
            ("cut", "总挖方", "Cut", "m³"),
            ("fill", "总填方", "Fill", "m³"),
            ("net", NET_TITLE, "Net", "m³"),
            ("area", "计算面积", "Net", "m²"),
        )):
            cards.grid_columnconfigure(column, weight=1, uniform="cards")
            card = ttk.Frame(cards, style=f"{kind}Card.TFrame", padding=(10, 6, 10, 4))
            card.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 6, 0))
            title_label = ttk.Label(card, text=title, style=f"{kind}CardTitle.TLabel")
            title_label.pack(anchor=tk.W)
            value_label = ttk.Label(card, text="—", style=f"{kind}CardValue.TLabel")
            value_label.pack(anchor=tk.W)
            self._cards[key] = (title_label, value_label, title, unit)

        # 结果选项卡
        self.notebook = ttk.Notebook(right_frame)
        self.notebook.pack(fill=tk.BOTH, expand=True)
        
        # 选项卡1：图形显示（显示开关放在图上方，左栏留给计算设置）
        self.plot_frame = ttk.Frame(self.notebook)
        self.notebook.add(self.plot_frame, text="计算结果图")
        # 小屏上一行放不下六个开关，自动折行，避免最后几个被挤窄
        toggles = WrappingButtonRow(self.plot_frame, gap=10)
        toggles.pack(fill=tk.X, padx=4, pady=(4, 0))
        for text, variable in (("TIN网格", self.show_tin_var), ("零填挖线", self.show_contour_var),
                               ("等高线", self.show_levels_var), ("测量点", self.show_points_var),
                               ("计算边界", self.show_boundary_var), ("特征线", self.show_breaklines_var)):
            toggles.add(text, self._refresh_plot, widget=ttk.Checkbutton, variable=variable)

        self.plotter = EarthworkPlotter(figsize=(10, 7))
        tools = WrappingButtonRow(self.plot_frame, gap=4)
        tools.pack(fill=tk.X, padx=4, pady=4)
        for label, action in (("三维视图…", self._open_3d_view), ("3D报告", self._export_3d_html),
                              ("土方调配…", self._open_haul), ("场地放坡…", self._open_slope),
                              ("不确定度…", self._open_uncertainty)):
            btn = tools.add(label, action)
            if label == "3D报告":
                self._export_3d_button = btn
        self.canvas = FigureCanvasTkAgg(self.plotter.fig, master=self.plot_frame)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        self.plotter.bind_canvas(self.canvas, enable_navigation=True)
        # 图上滚轮缩放、拖动平移、双击复位；显示开关一栏在小屏已排满，复位按钮浮在图的左下角
        reset_button = ttk.Button(self.canvas.get_tk_widget(), text="重置视图", command=self._reset_plot_view)
        reset_button.place(relx=0, rely=1, x=6, y=-6, anchor=tk.SW)
        # 图例在图下方靠右；窗口窄时图例自动换行，给按钮让出位置（按钮宽度随系统字体不同）
        self.plotter.legend_left_reserve = reset_button.winfo_reqwidth() + 6
        self.plotter.on_triangle_click = self._on_triangle_selected
        
        # 选项卡2：汇总表
        self.summary_frame = ttk.Frame(self.notebook)
        self.notebook.add(self.summary_frame, text="汇总表")
        self._create_summary_table()
        
        # 选项卡3：明细表
        self.detail_frame = ttk.Frame(self.notebook)
        self.notebook.add(self.detail_frame, text="计算明细")
        self._create_detail_table()
        
        # 选项卡：断面图（启用断面法后可选断面查看）
        self.section_frame = ttk.Frame(self.notebook)
        self.notebook.add(self.section_frame, text="断面图")
        self._create_section_view()

        # 选项卡4：三角形信息 (点击三角形后显示)
        self.info_frame = ttk.Frame(self.notebook)
        self.notebook.add(self.info_frame, text="三角形详情")
        self._create_triangle_info()

    def _create_summary_table(self):
        """创建汇总表"""
        columns = ('项目', '数值', '单位', '说明')
        self.tree_summary = ttk.Treeview(self.summary_frame, columns=columns, show='headings', height=10)
        # 比较面说明、提示等文字较长：数值列放宽，说明列靠左并随窗口伸展
        for col, width, anchor, stretch in (('项目', 130, 'center', False), ('数值', 220, 'center', False),
                                            ('单位', 50, 'center', False), ('说明', 360, 'w', True)):
            self.tree_summary.heading(col, text=col)
            self.tree_summary.column(col, width=width, anchor=anchor, stretch=stretch)
        # 提示往往是长句，放在表下方自动换行显示，不在表格里被截断
        self.summary_warnings_var = tk.StringVar(value="")
        self.summary_warnings = ttk.Label(
            self.summary_frame, textvariable=self.summary_warnings_var, foreground=COLORS["cut"],
            justify=tk.LEFT, wraplength=600,
        )
        self.summary_warnings.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=(0, 10))
        self.summary_warnings.bind(
            "<Configure>", lambda event: self.summary_warnings.config(wraplength=max(event.width - 10, 200))
        )
        self.tree_summary.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        
    def _create_detail_table(self):
        """创建明细表"""
        columns = ('三角形', '顶点1', '顶点2', '顶点3', '边界内面积(m²)', '平均高差(m)',
                  '挖方量(m³)', '填方量(m³)', '净体积(m³)', '类型')
        self.tree_detail = ttk.Treeview(self.detail_frame, columns=columns, show='headings', height=20)
        for col in columns:
            self.tree_detail.heading(col, text=col)
            self.tree_detail.column(col, width=100, anchor='center')
            
        vsb = ttk.Scrollbar(self.detail_frame, orient="vertical", command=self.tree_detail.yview)
        hsb = ttk.Scrollbar(self.detail_frame, orient="horizontal", command=self.tree_detail.xview)
        self.tree_detail.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree_detail.grid(row=0, column=0, sticky='nsew')
        vsb.grid(row=0, column=1, sticky='ns')
        hsb.grid(row=1, column=0, sticky='ew')
        self.detail_frame.grid_rowconfigure(0, weight=1)
        self.detail_frame.grid_columnconfigure(0, weight=1)
        
    def _create_section_view(self):
        top = ttk.Frame(self.section_frame)
        top.pack(fill=tk.X, padx=8, pady=(6, 0))
        ttk.Label(top, text="断面：").pack(side=tk.LEFT)
        self.section_choice_var = tk.StringVar()
        self.section_combo = ttk.Combobox(top, textvariable=self.section_choice_var, state="readonly", width=36)
        self.section_combo.pack(side=tk.LEFT)
        self.section_combo.bind("<<ComboboxSelected>>", lambda _event: self._draw_selected_section())
        for text, step in (("上一个", -1), ("下一个", 1)):
            ttk.Button(top, text=text, command=lambda step=step: self._step_section(step)).pack(side=tk.LEFT, padx=(6, 0))
        self.section_figure = Figure(figsize=(8, 4), dpi=100, constrained_layout=True)
        self.section_axes = self.section_figure.add_subplot(111)
        self.section_canvas = FigureCanvasTkAgg(self.section_figure, master=self.section_frame)
        self.section_canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        self._update_section_view()

    def _update_section_view(self):
        sections = self.result.sections.sections if self.result is not None and self.result.sections else []
        self.section_combo["values"] = [
            f"断面 {s.index}  里程 {s.station:.3f} m  挖 {s.cut_area:.2f} m²  填 {s.fill_area:.2f} m²" for s in sections
        ]
        if sections:
            middle = len(sections) // 2
            self.section_combo.current(middle)
        else:
            self.section_choice_var.set("")
        self._draw_selected_section()

    def _step_section(self, step: int):
        count = len(self.section_combo["values"])
        if not count:
            return
        index = min(max(self.section_combo.current() + step, 0), count - 1)
        self.section_combo.current(index)
        self._draw_selected_section()

    def _draw_selected_section(self):
        if self._closing:
            return
        self.section_axes.clear()
        index = self.section_combo.current()
        sections = self.result.sections.sections if (self.result is not None and self.result.sections is not None) else []
        if not sections or index < 0 or index >= len(sections):
            self.section_axes.text(0.5, 0.5, "勾选“断面法校核”并计算后，在这里查看断面图",
                                   ha="center", va="center", transform=self.section_axes.transAxes)
            self.section_axes.set_axis_off()
        else:
            self.section_axes.set_axis_on()
            draw_section(self.section_axes, sections[index], self.result)
        self.section_canvas.draw_idle()

    def _create_triangle_info(self):
        """创建三角形详情面板"""
        self.info_text = tk.Text(self.info_frame, wrap=tk.WORD)
        style_text_widget(self.info_text)
        self.info_text.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        self.info_text.insert('1.0', '点击左侧图形中的三角形查看详细信息...')
        self.info_text.config(state=tk.DISABLED)
        
    def _estimate_elevation(self):
        """从数据估算设计高程 (中位数)"""
        if not self.points:
            messagebox.showwarning("提示", "没有可估算的测量点")
            return
        import numpy as np
        zs = [p.z for p in self.points]
        median_z = float(np.median(zs))
        self.design_elevation_var.set(round(median_z, 3))
        self.notify(f"设计高程已设为实测高程中位数 {median_z:.3f} m")
        
    def _on_mode_change(self):
        """切换比较面：只显示对应的输入；两期对比时分区高程不适用。"""
        mode = self.design_mode_var.get()
        prev_mode = getattr(self, "_active_mode", None)
        self._active_mode = mode
        for frame, value in ((self.flat_frame, "flat"), (self.plane_frame, "plane"), (self.compare_frame, "compare"),
                             (self.design_tin_frame, "design_tin")):
            if value == mode:
                frame.pack(fill=tk.X)
            else:
                frame.pack_forget()
        if (
            not self._applying_settings
            and mode == "plane"
            and all(var.get() in ("", "0") for key, var in self.plane_vars.items() if key in ("x0", "y0", "h0"))
        ):
            self._fill_plane_defaults()
        compare = mode in ("compare", "design_tin")
        self.partition_check.config(state=tk.DISABLED if compare else tk.NORMAL)
        if compare:
            self.partition_frame.pack_forget()
        else:
            self._toggle_partition()
        if (
            prev_mode is not None
            and prev_mode != mode
            and not self._closing
            and not self._applying_settings
            and hasattr(self, "plotter")
        ):
            self._invalidate_result()

    def _import_compare_points(self):
        filepath = filedialog.askopenfilename(
            title="导入后期测量数据",
            filetypes=[("测量数据", "*.xlsx *.xls *.csv *.txt *.dat"), ("所有文件", "*.*")],
        )
        if filepath:
            self.load_compare_file(filepath)

    def load_compare_file(self, filepath: str) -> bool:
        """导入后期测点：自动识别列，显示识别结果与数据检查，确认后生效。"""
        try:
            points, issues, df = DataImporter.import_file(filepath)
        except Exception as error:
            messagebox.showerror("导入失败", str(error))
            return False
        if len(points) < 3:
            messagebox.showerror("导入失败", "后期测量至少需要 3 个有效测点")
            return False
        mapping = DataImporter.complete_column_mapping(df, DataValidator.auto_detect_columns(df))
        names = {"id": "点号", "x": "X", "y": "Y", "z": "高程"}
        mapping_text = "，".join(f"{names[key]}={mapping[key]}" for key in names if key in mapping)
        problems = [f"{ISSUE_NAMES[key]} {len(items)} 条" for key, items in issues.items() if items]
        message = f"识别到 {len(points)} 个后期测点。\n列映射：{mapping_text}"
        if problems:
            message += "\n\n数据检查：" + "；".join(problems) + "\n（坐标重复且高程不同的点会在计算时报错）"
        if not messagebox.askokcancel("确认后期测量数据", message + "\n\n使用这批数据作为后期测量？"):
            return False
        self.set_compare_points(points, filepath)
        return True

    def _swap_compare_xy(self):
        if not self.compare_points:
            messagebox.showinfo("提示", "请先导入后期测量数据")
            return
        swapped = [SurveyPoint(p.id, p.y, p.x, p.z) for p in self.compare_points]
        self.set_compare_points(swapped, self.compare_source)
        if self.compare_breaklines:
            self.set_compare_breaklines([
                Breakline([(y, x, z) for x, y, z in line.vertices], name=line.name)
                for line in self.compare_breaklines
            ])
        self.compare_label.config(text=self.compare_label.cget("text") + "，已互换 X/Y")

    def set_compare_breaklines(self, lines: List[Breakline]):
        """设置两期对比时后期测量的特征线。"""
        self.compare_breaklines = list(lines)
        if not self._applying_settings:
            self._invalidate_result()
        self.on_settings_changed()
        if hasattr(self, "compare_breakline_label"):
            if self.compare_breaklines:
                self.compare_breakline_label.config(text=f"后期特征线 {len(self.compare_breaklines)} 条",
                                                    foreground=COLORS["ink"])
            else:
                self.compare_breakline_label.config(text="后期未设特征线（前期特征线在边界页设置）",
                                                    foreground=COLORS["dim"])

    def import_compare_breaklines_dxf(self, filepath: Optional[str] = None,
                                      layers: Optional[List[str]] = None) -> bool:
        """从 DXF 导入后期测量的特征线。"""
        from gui.boundary_frame import ask_layers
        from utils.dxf_io import import_breaklines_from_dxf, list_dxf_layers
        if filepath is None:
            filepath = filedialog.askopenfilename(title="导入后期特征线（DXF）",
                                                  filetypes=[("DXF图形", "*.dxf"), ("所有文件", "*.*")])
            if not filepath:
                return False
        try:
            if layers is None:
                available = list_dxf_layers(filepath)
                if not available:
                    messagebox.showwarning("提示", "DXF 中没有多段线或直线")
                    return False
                layers = list(available) if len(available) == 1 else ask_layers(self, available)
                if not layers:
                    return False
            lines = import_breaklines_from_dxf(filepath, layers)
        except Exception as error:
            messagebox.showerror("错误", f"导入特征线失败: {error}")
            return False
        self.set_compare_breaklines(self.compare_breaklines + lines)
        messagebox.showinfo("成功", f"导入后期特征线 {len(lines)} 条（图层：{'、'.join(layers)}）")
        return True
    # ------------------------------------------------------------------
    # 挖填平衡的设计标高、最优斜面（后台计算，完成后填入输入框）
    # ------------------------------------------------------------------

    def _balance_inputs(self):
        """读取平衡计算需要的设置并构建隔离计算器快照；输入有误时提示并返回 None。"""
        if self._closing:
            return None
        if not self.points:
            messagebox.showwarning("提示", "没有可计算的测量点")
            return None
        if self._has_active_calc_worker():
            messagebox.showinfo("提示", "上一次计算还在进行，请稍候")
            return None
        try:
            factors = self.soil_factors_value()
            max_edge = self.max_edge_value() if self.trim_enabled_var.get() else None
        except ValueError as error:
            messagebox.showerror("输入错误", str(error))
            return None
        snapshot = self._make_calculator_snapshot(
            compare_points=[],
            breaklines=list(self.breaklines_getter()),
            compare_breaklines=[],
            max_edge=max_edge,
        )
        return factors, snapshot

    def _run_balance(self, label: str, work: Callable[[], Any], on_done: Callable[[Any], None]):
        if self._closing:
            return
        self._calc_generation += 1
        gen = self._calc_generation
        self._set_compute_controls_enabled(False)
        self._set_export_buttons_enabled(False)
        self._set_status_safe(f"正在{label}...")
        events = queue.Queue()
        self._balance_events = events

        def worker():
            # 后台线程严禁直接调用任何 Tk API，仅向闭包局部队列投递带代数令牌的纯 Python 事件
            try:
                events.put(("done", gen, work()))
            except Exception as error:
                events.put(("error", gen, error))

        self._balance_thread = threading.Thread(target=worker, daemon=True)
        self._balance_thread.start()

        def poll():
            self._balance_poll_after_id = None
            if self._closing or gen != self._calc_generation:
                return
            try:
                kind, ev_gen, value = events.get_nowait()
            except queue.Empty:
                try:
                    self._balance_poll_after_id = self.after(30, poll)
                except tk.TclError:
                    self._balance_poll_after_id = None
                return
            if ev_gen != self._calc_generation:
                return
            self._balance_thread = None
            self._set_compute_controls_enabled(True)
            self._set_export_buttons_enabled(True)
            if kind == "error":
                self._set_status_safe(f"{label}失败")
                messagebox.showerror(f"{label}失败", str(value))
                return
            self._set_status_safe(f"{label}完成，可点“开始计算”")
            on_done(value)

        try:
            self._balance_poll_after_id = self.after(30, poll)
        except tk.TclError:
            self._balance_poll_after_id = None

    @staticmethod
    def _balance_message(design) -> str:
        balance = design.balance
        text = f"挖方 {design.cut:.2f} m³，填方 {design.fill:.2f} m³"
        if not balance.factors.is_default:
            text += f"\n按 {balance.factors.describe()}，填方需自然方 {balance.fill_natural:.2f} m³，挖填平衡"
        return text

    def _balance_flat(self):
        prepared = self._balance_inputs()
        if prepared is None:
            return
        factors, calculator = prepared

        def done(design):
            self.design_elevation_var.set(round(design.elevation, 4))
            self._invalidate_result(cancel_workers=False)
            messagebox.showinfo("挖填平衡", f"挖填平衡的设计高程：{design.elevation:.4f} m\n"
                                            f"{self._balance_message(design)}\n\n已填入设计高程。")

        self._run_balance("求平衡标高", lambda: balance_elevation(calculator, factors), done)

    def _set_plane(self, plane: PlaneDesign):
        for key, _ in PLANE_FIELDS:
            value = getattr(plane, key)
            self.plane_vars[key].set(f"{value:.4f}" if key in ("h0", "slope_x", "slope_y") else f"{value:.3f}")
        self._invalidate_result(cancel_workers=False)

    def _balance_plane(self):
        try:
            plane = self.plane_value()
        except ValueError as error:
            messagebox.showerror("输入错误", str(error))
            return
        prepared = self._balance_inputs()
        if prepared is None:
            return
        factors, calculator = prepared

        def done(design):
            self._set_plane(design.plane)
            messagebox.showinfo("挖填平衡", f"保持坡度不变，挖填平衡的基准高程 H0 = {design.plane.h0:.4f} m\n"
                                            f"{self._balance_message(design)}")

        self._run_balance("求平衡 H0", lambda: balance_plane(calculator, plane, factors), done)

    def _best_fit_plane(self):
        prepared = self._balance_inputs()
        if prepared is None:
            return
        factors, calculator = prepared

        def done(design):
            self._set_plane(design.plane)
            messagebox.showinfo(
                "最小二乘最优斜面",
                f"与地面最贴合（挖填总量最小）且挖填平衡的斜面：\n"
                f"X 向坡度 {design.plane.slope_x:+.4f}%，Y 向坡度 {design.plane.slope_y:+.4f}%\n"
                f"基准点取计算范围形心 ({design.plane.x0:.3f}, {design.plane.y0:.3f})，H0 = {design.plane.h0:.4f} m\n"
                f"{self._balance_message(design)}\n\n排水需要特定坡度时，可改坡度后点“按坡度求平衡 H0”。",
            )

        self._run_balance("求最优斜面", lambda: best_fit_plane(calculator, factors), done)

    def _open_grade(self):
        """设计面费用优化窗口：挖填、运距、外运、借土单价一起考虑，求总费用最小的斜面。"""
        prepared = self._balance_inputs()
        if prepared is None:
            return
        factors, snapshot = prepared
        if self.grade_window is not None and self.grade_window.winfo_exists():
            self.grade_window.destroy()
        input_gen = self._input_generation

        def apply(plane):
            if self._closing or self._input_generation != input_gen:
                return
            self.design_mode_var.set("plane")
            self._on_mode_change()
            self._set_plane(plane)

        self.grade_window = GradeWindow(self, snapshot, factors, apply, self._project_name())

    def _toggle_partition(self):
        """切换分区高程编辑状态"""
        if self.use_partition_var.get():
            # after= 保证重新显示时仍紧跟在复选框下面，而不是排到面板最底部
            self.partition_frame.pack(fill=tk.X, pady=5, after=self.partition_check)
        else:
            self.partition_frame.pack_forget()
            
    def _edit_partition(self):
        """编辑分区设计高程对话框"""
        if self._closing:
            return
        if self._has_active_calc_worker():
            messagebox.showinfo("提示", "当前计算还在进行，请等待计算完成后再编辑分区高程")
            return
        if self._partition_dialog is not None:
            try:
                if self._partition_dialog.winfo_exists():
                    self._partition_dialog.lift()
                    return
            except tk.TclError:
                pass
            self._partition_dialog = None
        dialog = tk.Toplevel(self)
        self._partition_dialog = dialog
        dialog.title("分区设计高程设置")
        dialog.geometry("500x400")
        dialog.configure(bg=COLORS["bg"])
        dialog.transient(self)
        dialog.grab_set()

        def close_dialog():
            if self._partition_dialog is dialog:
                self._partition_dialog = None
            try:
                dialog.destroy()
            except tk.TclError:
                pass

        dialog.protocol("WM_DELETE_WINDOW", close_dialog)
        
        ttk.Label(dialog, text="为选定点号设置不同的设计高程 (点号,高程 每行一条):").pack(anchor=tk.W, padx=12, pady=8)
        
        text_frame = ttk.Frame(dialog)
        text_frame.pack(fill=tk.BOTH, expand=True, padx=12, pady=4)
        
        text = tk.Text(text_frame)
        style_text_widget(text)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb = ttk.Scrollbar(text_frame, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=vsb.set)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        
        # 加载现有数据
        for pid, elev in self.partition_data.items():
            text.insert('end', f"{pid},{elev}\n")
            
        def save():
            if self._closing:
                close_dialog()
                return
            data, bad_lines = parse_partition_text(text.get('1.0', 'end-1c'))
            known_ids = {point.id for point in self.points}
            unknown = [pid for pid in data if pid not in known_ids]
            problems = []
            if bad_lines:
                problems.append("以下行格式不对（应为 点号,高程），将被忽略：\n" + "\n".join(bad_lines[:10]))
            if unknown:
                problems.append("以下点号在测点表中不存在：" + "、".join(unknown[:10])
                                + (f" 等共 {len(unknown)} 个" if len(unknown) > 10 else ""))
            if problems and not messagebox.askokcancel(
                "请核对分区高程", "\n\n".join(problems) + "\n\n仍要保存吗？", parent=dialog
            ):
                return
            changed = data != self.partition_data
            self.partition_data = data
            if self.partition_data:
                self.partition_label.config(text=f"已设置 {len(self.partition_data)} 个分区高程", foreground=COLORS["ink"])
            else:
                self.partition_label.config(text="未设置", foreground=COLORS["dim"])
            if changed:
                self.on_settings_changed()
                self._invalidate_result()
            close_dialog()
            
        ttk.Button(dialog, text="保存", command=save, style="Accent.TButton").pack(pady=10)
        
    def start_calculation(self):
        """开始计算（按钮、回车和 F5 共用）；计算进行中时忽略。"""
        if self._closing:
            return
        if self._worker_thread is None:
            self._run_calculation()

    def _balance_elevation(self):
        """求挖填平衡的统一设计高程，填入输入框并按它计算。只适用于统一高程、未启用分区。"""
        if self._closing:
            return
        if self.design_mode_var.get() != "flat":
            messagebox.showwarning("提示", "挖填平衡只适用于统一设计高程，请先把比较面切换到“统一高程”")
            return
        if self.use_partition_var.get() and self.partition_data:
            messagebox.showwarning("提示", "挖填平衡只适用于统一设计高程，请先取消“分区设计高程”")
            return
        if self._worker_thread is None:
            self._run_calculation(balance=True)

    def _run_calculation(self, balance: bool = False):
        """运行计算 (在后台线程)；balance=True 时先求挖填平衡高程再按它计算。"""
        if self._closing:
            return
        if self._has_active_calc_worker():
            messagebox.showinfo("提示", "当前后台计算还在进行，请稍候")
            return
        if not self.points:
            messagebox.showwarning("提示", "没有可计算的测量点")
            return

        # Tkinter 控件只能由主线程访问；在线程启动前完整读取配置并深拷贝计算输入快照。
        mode = "flat" if balance else self.design_mode_var.get()
        use_partition = self.use_partition_var.get() and mode not in ("compare", "design_tin") and not balance
        partition_data = self.partition_data.copy() if use_partition else {}
        compare_points = _clone_points(self.compare_points)
        design_tin_points = _clone_points(self.design_tin_points)
        breaklines = _clone_breaklines(list(self.breaklines_getter()))
        compare_breaklines = _clone_breaklines(list(self.compare_breaklines)) if mode == "compare" else []
        try:
            try:
                design_elevation = self.design_elevation_value()
            except ValueError:
                if not balance:
                    raise
                design_elevation = 0.0  # 求平衡高程与起始值无关
            plane = self.plane_value() if mode == "plane" else None
            grid_spacing = self.grid_spacing_value() if self.grid_enabled_var.get() else None
            max_edge = self.max_edge_value() if self.trim_enabled_var.get() else None
            factors = self.soil_factors_value()
            contour_interval = self.contour_interval_value()
            section = self.section_values() if self.sections_enabled_var.get() else None
            layer_spec = self.layer_values() if self.layers_enabled_var.get() else None
            uncertainty_spec = self.uncertainty_values() if self.uncertainty_enabled_var.get() else None
        except ValueError as error:
            messagebox.showerror("输入错误", str(error))
            return
        contours_enabled = self.contours_enabled_var.get()
        if mode == "design_tin" and not design_tin_points:
            messagebox.showwarning("提示", "设计三角网需要先导入设计点")
            return
        if mode == "compare" and not compare_points:
            messagebox.showwarning("提示", "两期对比需要先导入后期测量数据")
            return

        # 递增代数令牌并构造独立计算器快照，防止后台线程与主线程并发修改 self.calculator 或覆写新工程。
        self._calc_generation += 1
        gen = self._calc_generation
        worker_calc = self._make_calculator_snapshot(
            compare_points=design_tin_points if mode == "design_tin" else (compare_points if mode == "compare" else []),
            compare_kind=COMPARE_DESIGN if mode == "design_tin" else None,
            breaklines=breaklines,
            compare_breaklines=compare_breaklines,
            max_edge=max_edge,
        )
        events = queue.Queue()
        self._worker_events = events

        self._set_status_safe("正在计算...")
        self._set_progress_safe(0)
        self._balanced_level = None
        self._set_compute_controls_enabled(False)
        self._set_export_buttons_enabled(False)
        try:
            self.update_idletasks()
        except tk.TclError:
            pass

        def is_stale() -> bool:
            return self._closing or self._calc_generation != gen

        def emit(payload) -> None:
            events.put(("gen", gen, payload))

        def calc_thread():
            # 后台线程严禁调用任何 Tk API，也不读写 self.calculator/self.points；仅向闭包局部队列投递事件。
            try:
                if is_stale():
                    return
                if balance:
                    emit(("progress", 20, "求挖填平衡高程..."))
                    level = round(balance_elevation(worker_calc, factors).elevation, 3)
                    if is_stale():
                        return
                    emit(("balanced", level))
                    worker_calc.set_design_elevation(level)
                elif plane is not None:
                    worker_calc.set_design_plane(plane, partition_data)
                elif partition_data:
                    # 未列入分区的点使用界面上的统一设计高程
                    worker_calc.set_design_elevations(partition_data, default=design_elevation)
                else:
                    worker_calc.set_design_elevation(design_elevation)

                if is_stale():
                    return
                stage = "叠加前期、后期三角网..." if mode == "compare" else "构建 TIN 三角网..."
                emit(("progress", 30, stage))
                result = worker_calc.run_full_calculation()
                if is_stale():
                    return
                result.soil_balance = soil_balance(result.total_cut, result.total_fill, factors)
                if partition_data:
                    unlisted = [str(p.id) for p in worker_calc.points if p.id not in partition_data]
                    if unlisted:
                        base = "斜面" if plane is not None else f"统一设计高程 {design_elevation:.3f} m"
                        result.warnings.insert(0, (
                            f"有 {len(unlisted)} 个测点不在分区高程表中，按{base} 计算：{format_id_list(unlisted)}"
                        ))
                if result.has_breaklines:
                    if is_stale():
                        return
                    emit(("progress", 60, "计算不加特征线时的方量（对比）..."))
                    result.without_breaklines = worker_calc.volumes_without_breaklines()
                if contours_enabled:
                    if is_stale():
                        return
                    emit(("progress", 60, "追踪等高线..."))
                    try:
                        result.contours = trace_contours(worker_calc, contour_interval)
                    except ValueError as error:
                        result.warnings.append(f"等高线未生成：{error}")
                if section is not None:
                    if is_stale():
                        return
                    emit(("progress", 70, "断面法..."))
                    try:
                        result.sections = run_sections(worker_calc, result, *section)
                    except ValueError as error:
                        result.warnings.append(f"断面法未完成：{error}")
                if layer_spec is not None:
                    if is_stale():
                        return
                    emit(("progress", 72, "分层土方..."))
                    try:
                        result.layers = run_layers(worker_calc, *layer_spec)
                    except ValueError as error:
                        result.warnings.append(f"分层土方未完成：{error}")
                if grid_spacing is not None:
                    if is_stale():
                        return
                    emit(("progress", 75, "方格网校核..."))
                    try:
                        result.grid_check = run_grid_check(worker_calc, result, grid_spacing)
                    except ValueError as error:
                        result.warnings.append(f"方格网校核未完成：{error}")
                if uncertainty_spec is not None:
                    if is_stale():
                        return
                    emit(("progress", 76, "不确定度评定（抽稀重算）..."))
                    try:
                        result.uncertainty = evaluate_uncertainty(
                            worker_calc, result, uncertainty_spec[0], recommend=uncertainty_spec[1],
                            progress=lambda fraction, text: None if is_stale() else emit(
                                ("progress", 76 + 13 * fraction, f"不确定度评定：{text}")))
                    except ValueError as error:
                        result.warnings.append(f"不确定度评定未完成：{error}")
                if is_stale():
                    return
                emit(("progress", 90, "更新显示..."))
                emit(("done", result, worker_calc))
            except Exception as error:
                if not is_stale():
                    emit(("error", error))

        self._worker_thread = threading.Thread(target=calc_thread, daemon=True)
        self._worker_thread.start()
        self._schedule_worker_poll()

    def _schedule_worker_poll(self):
        """在 Tk 主线程轮询后台计算事件。"""
        if self._closing or self._worker_poll_after_id is not None:
            return
        try:
            self._worker_poll_after_id = self.after(20, self._poll_worker_events)
        except tk.TclError:
            self._worker_poll_after_id = None

    def _poll_worker_events(self):
        """处理后台线程生成的纯 Python 事件；丢弃过期代数的乱序事件。"""
        self._worker_poll_after_id = None
        if self._closing:
            return

        terminal_event = False
        while True:
            try:
                event = self._worker_events.get_nowait()
            except queue.Empty:
                break

            if event[0] == "gen":
                _, ev_gen, payload = event
                if ev_gen != getattr(self, "_calc_generation", 0):
                    continue
            else:
                payload = event

            kind = payload[0]
            if kind == "progress":
                self._update_calculation_progress(payload[1], payload[2])
            elif kind == "balanced":
                self._internal_var_update = True
                try:
                    self.use_partition_var.set(False)
                    self._toggle_partition()
                    self.design_elevation_var.set(payload[1])
                    self._balanced_level = payload[1]
                finally:
                    self._internal_var_update = False
            elif kind == "done":
                self._worker_thread = None
                result = payload[1]
                worker_calc = payload[2] if len(payload) > 2 else None
                if worker_calc is not None:
                    self._commit_worker_calculator(worker_calc)
                self.result = result
                self._on_calculation_done()
                terminal_event = True
            elif kind == "error":
                self._worker_thread = None
                self._on_calculation_error(payload[1])
                terminal_event = True

        if not terminal_event and self._worker_thread is not None and not self._closing:
            self._schedule_worker_poll()

    def _update_calculation_progress(self, progress: float, status: str):
        """在主线程更新计算进度。"""
        self.progress_var.set(progress)
        self.status_var.set(status)
        
    def _on_calculation_done(self):
        if self._closing or self.result is None:
            return
        self._set_progress_safe(100)
        self._set_status_safe("计算完成")
        self._set_compute_controls_enabled(True)
        self._set_export_buttons_enabled(True)
        self._refresh_plot()
        self._update_summary_table()
        self._update_section_view()
        self._start_detail_table_load()
        self._show_result_cards(self.result)
        summary = (
            f"总挖方量: {self.result.total_cut:.2f} m³\n"
            f"总填方量: {self.result.total_fill:.2f} m³\n"
            f"挖填差值: {self.result.net_volume:.2f} m³\n"
            f"计算面积: {self.result.computed_area:.2f} m²\n"
            f"三角形数: {self.result.triangle_count}\n"
            f"混合三角形: {self.result.mixed_triangle_count}"
        )
        if self.result.without_breaklines is not None:
            cut, fill = self.result.without_breaklines
            summary += (
                f"\n\n特征线 {len(self.result.breaklines) + len(self.result.compare_breaklines)} 条参与构网；"
                f"不加特征线时挖方 {cut:.2f} m³、填方 {fill:.2f} m³"
                f"（相差 {self.result.total_cut - cut:+.2f}、{self.result.total_fill - fill:+.2f}）"
            )
        balance = self.result.soil_balance
        if balance is not None:
            if balance.surplus >= 0:
                summary += f"\n余土 {balance.surplus:.2f} m³（自然方），外运松方 {balance.export_loose:.2f} m³"
            else:
                summary += f"\n缺土 {balance.borrow_natural:.2f} m³（自然方），需外借"
        warnings = list(self.result.warnings)
        sections = self.result.sections
        if sections is not None:
            summary += f"\n\n断面法（间距 {sections.spacing:g} m，{len(sections.sections)} 个断面）:"
            for label, _, value, diff, relative in sections.comparison(self.result)[:2]:
                percent = "" if relative is None else f"，{relative:+.2f}%"
                summary += f"\n  {label} {value:.2f} m³（与 TIN 法相差 {diff:+.2f}{percent}）"
            warnings += sections.warnings
        layers = self.result.layers
        if layers is not None:
            summary += f"\n\n分层土方（{'按高程' if layers.mode == LAYER_ELEVATION else '按深度'}）:"
            for row in layers.rows:
                summary += f"\n  {row.label(layers.mode)}: 挖 {row.cut:.2f}，填 {row.fill:.2f} m³"
        uncertainty = self.result.uncertainty
        if uncertainty is not None:
            summary += "\n\n不确定度评定（修正后估计 ± 95% 区间半宽）:"
            for label, _, estimate, half, _ in uncertainty.rows():
                summary += f"\n  {label} {estimate:.2f} ± {half:.2f} m³"
            if uncertainty.recommendations:
                summary += f"\n  推荐补测 {len(uncertainty.recommendations)} 点，见“不确定度…”"
            warnings += uncertainty.warnings
        grid = self.result.grid_check
        if grid is not None:
            summary += f"\n\n方格网校核（边长 {grid.spacing:g} m）:"
            for label, _, grid_value, diff, relative in grid.comparison(self.result)[:3]:
                percent = "" if relative is None else f"，{relative:+.2f}%"
                summary += f"\n  {label} {grid_value:.2f} m³（与 TIN 法相差 {diff:+.2f}{percent}）"
            warnings += grid.warnings
        if warnings:
            self.status_var.set("计算完成（有提示，请查看）")
            messagebox.showwarning(
                "计算完成，请注意",
                summary + "\n\n" + "\n\n".join(f"· {item}" for item in warnings),
            )
            return
        # 没有需要注意的提示：结果已在卡片和汇总表里，状态栏给一句反馈即可，不再弹窗
        brief = (
            f"挖方 {self.result.total_cut:,.2f} m³，填方 {self.result.total_fill:,.2f} m³，"
            f"净方量 {self.result.net_volume:+,.2f} m³"
        )
        if grid is not None:
            brief += "；方格网校核结果见汇总表"
        if self._balanced_level is not None:
            self.notify(f"挖填平衡设计高程 {self._balanced_level:.3f} m（取整到 mm）：{brief}")
        else:
            self.notify(f"计算完成：{brief}")

    def _show_result_cards(self, result: Optional[CalculationResult], stale: bool = False):
        """刷新结果卡片；result 为 None 时显示占位（stale 表示旧结果已作废）。"""
        if not hasattr(self, "_cards"):
            return
        if result is None:
            for title_label, value_label, title, _unit in self._cards.values():
                title_label.config(text=title)
                value_label.config(text="需重新计算" if stale else "—")
            return
        net = result.net_volume
        values = {
            "cut": result.total_cut,
            "fill": result.total_fill,
            "net": net,
            "area": result.computed_area,
        }
        for key, (title_label, value_label, title, unit) in self._cards.items():
            number = f"{values[key]:+,.2f}" if key == "net" else f"{values[key]:,.2f}"
            value_label.config(text=f"{number} {unit}")
            title_label.config(text=title)
        net_title = self._cards["net"][0]
        # 设计高程取到 mm，平衡时净方量最多剩 0.0005 m × 计算面积
        if abs(net) <= 0.0005 * result.computed_area + 0.005:
            net_title.config(text=f"{NET_TITLE}· 基本平衡")
        else:
            net_title.config(text=f"{NET_TITLE}· {'余方外运' if net > 0 else '缺方借土'}")

    def _on_calculation_error(self, error):
        if self._closing:
            return
        self._set_status_safe("计算失败")
        self._set_progress_safe(0)
        self._set_compute_controls_enabled(True)
        self._set_export_buttons_enabled(True)
        messagebox.showerror("计算错误", str(error))
        
    def _refresh_plot(self):
        if self._closing:
            return
        if self.result:
            self.plotter.plot_result(
                self.result, self.points,
                show_tin=self.show_tin_var.get(),
                show_contour=self.show_contour_var.get(),
                show_points=self.show_points_var.get(),
                show_boundary=self.show_boundary_var.get(),
                show_breaklines=self.show_breaklines_var.get(),
                show_levels=self.show_levels_var.get(),
            )
        else:
            self.plotter.plot_points_only(self.points)

    def _open_3d_view(self):
        """三维视图窗口：地面与设计面（后期面），可旋转、调高程夸张。"""
        if self._closing:
            return
        if self._has_active_calc_worker():
            messagebox.showinfo("提示", "当前计算还在进行，请稍候")
            return
        if self.result is None:
            messagebox.showinfo("三维视图", "请先完成计算")
            return
        try:
            natural, design = surface_faces(self.calculator)
        except Exception as error:
            messagebox.showerror("三维视图", f"无法生成三维面：{error}")
            return
        if self.view3d is not None and self.view3d.winfo_exists():
            self.view3d.destroy()
        self.view3d = View3DWindow(self, self.result, natural, design, self.calculator.origin,
                                   self._project_name())

    def _open_haul(self):
        """土方调配窗口：在当前计算结果上分区调配。"""
        if self._closing:
            return
        if self._has_active_calc_worker():
            messagebox.showinfo("提示", "当前计算还在进行，请稍候")
            return
        if self.result is None:
            messagebox.showinfo("土方调配", "请先完成计算")
            return
        try:
            compact = self.soil_factors_value().compact
        except ValueError as error:
            messagebox.showerror("输入错误", str(error))
            return
        if self.haul_window is not None and self.haul_window.winfo_exists():
            self.haul_window.destroy()
        self.haul_window = HaulWindow(self, self.calculator, compact, self._project_name())

    def _open_uncertainty(self):
        """不确定度窗口：内插误差分布与推荐补测点。没评定过时用当前设置在后台补算一次。"""
        if self._closing:
            return
        if self._uncertainty_thread is not None:
            return
        if self._worker_thread is not None or self._balance_thread is not None:
            messagebox.showinfo("提示", "当前计算还在进行，请稍候")
            return
        if self.result is None:
            messagebox.showinfo("不确定度", "请先完成计算")
            return
        if self.result.uncertainty is not None:
            self._show_uncertainty_window()
            return
        try:
            sigma, count = self.uncertainty_values()
        except ValueError as error:
            messagebox.showerror("不确定度", str(error))
            return
        result, calculator = self.result, self.calculator
        gen = self._calc_generation
        events = queue.Queue()

        def is_stale() -> bool:
            return self._closing or self._calc_generation != gen or self.result is not result

        def work():
            try:
                if is_stale():
                    return
                res = evaluate_uncertainty(
                    calculator, result, sigma, recommend=count,
                    progress=lambda fraction, text: None if is_stale() else events.put(("progress", gen, fraction, text)))
                if not is_stale():
                    events.put(("done", gen, res))
            except Exception as error:      # noqa: BLE001  后台线程的异常交给主线程提示
                if not is_stale():
                    events.put(("error", gen, error))

        def poll():
            self._uncertainty_after_id = None
            if is_stale():
                return
            while True:
                try:
                    event = events.get_nowait()
                except queue.Empty:
                    break
                if event[1] != self._calc_generation:
                    continue
                if event[0] == "progress":
                    self._set_status_safe(f"不确定度评定：{event[3]}")
                    continue
                self._uncertainty_thread = None
                self._set_compute_controls_enabled(True)
                self._set_export_buttons_enabled(True)
                if event[0] == "error":
                    self._set_status_safe("不确定度评定失败")
                    messagebox.showerror("不确定度", str(event[2]))
                    return
                if self.result is result:
                    result.uncertainty = event[2]
                    self._set_status_safe("不确定度评定完成")
                    self.plotter._current_result = None       # 结果图重画，加上推荐补测点
                    self._refresh_plot()
                    self._update_summary_table()
                    self._show_uncertainty_window()
                return
            try:
                self._uncertainty_after_id = self.after(50, poll)
            except tk.TclError:
                self._uncertainty_after_id = None

        self._set_status_safe("不确定度评定：抽稀重算...")
        self._set_compute_controls_enabled(False)      # 评定期间不改动计算器
        self._set_export_buttons_enabled(False)
        self._uncertainty_thread = threading.Thread(target=work, daemon=True)
        self._uncertainty_thread.start()
        try:
            self._uncertainty_after_id = self.after(50, poll)
        except tk.TclError:
            self._uncertainty_after_id = None

    def _show_uncertainty_window(self):
        if self.uncertainty_window is not None and self.uncertainty_window.winfo_exists():
            self.uncertainty_window.destroy()
        self.uncertainty_window = UncertaintyWindow(self, self.result, self._project_name(), self.calculator)

    def _open_slope(self):
        """场地放坡窗口：平台 + 自动放坡，不依赖当前计算结果。"""
        if self._closing:
            return
        if not self.points:
            messagebox.showwarning("场地放坡", "没有可计算的测量点")
            return
        try:
            compact = self.soil_factors_value().compact
        except ValueError as error:
            messagebox.showerror("输入错误", str(error))
            return
        if self.slope_window is not None and self.slope_window.winfo_exists():
            self.slope_window.destroy()
        input_gen = self._input_generation

        def remember(platforms, spacing):
            if self._closing or self._input_generation != input_gen:
                return
            self.slope_platforms = platforms
            self.slope_spacing = spacing
            self.on_settings_changed()

        self.slope_window = SlopeWindow(self, _clone_points(self.points), list(self.boundary),
                                        self.slope_platforms, self.slope_spacing,
                                        compact, remember, self._project_name())

    def _reset_plot_view(self):
        self.plotter.reset_view()

    def _update_summary_table(self):
        """立即更新体积汇总；大明细表由后台事件循环分批填充。"""
        if not self.result:
            return

        self.tree_summary.delete(*self.tree_summary.get_children())
        for row in DataExporter.summary_rows(self.result):
            self.tree_summary.insert('', 'end', values=row)
        grid_warnings = self.result.grid_check.warnings if self.result.grid_check is not None else []
        self.summary_warnings_var.set(
            "\n\n".join(f"提示：{item}" for item in list(self.result.warnings) + list(grid_warnings))
        )

    def _start_detail_table_load(self):
        """分批写入明细，避免大量 Treeview 行阻塞主界面。"""
        self._detail_load_token += 1
        self._cancel_after_attr("_detail_load_after_id")
        try:
            self.tree_detail.delete(*self.tree_detail.get_children())
        except tk.TclError:
            return
        if not self.result:
            self._detail_rows = []
            return
        self._detail_rows = [tri for tri in self.result.triangles if not tri.is_boundary]
        self._load_detail_batch(0, self._detail_load_token)

    def _load_detail_batch(self, start: int, token: int):
        """写入一批明细行，并把其余工作让回 Tk 事件循环。"""
        if self._closing or token != self._detail_load_token:
            return
        end = min(start + self._detail_batch_size, len(self._detail_rows))
        try:
            for tri in self._detail_rows[start:end]:
                p0, p1, p2 = tri.vertex_points
                tri_type = "混合" if tri.is_mixed else ("挖方" if tri.volume > 0 else "填方")
                if tri.is_clipped:
                    tri_type += "（边界裁剪）"
                self.tree_detail.insert('', 'end', values=(
                    tri.id,
                    f"{p0.id}({p0.delta_z:+.3f})",
                    f"{p1.id}({p1.delta_z:+.3f})",
                    f"{p2.id}({p2.delta_z:+.3f})",
                    f"{tri.area:.2f}",
                    f"{tri.avg_delta_z:.3f}" if not tri.is_mixed else "分割计算",
                    f"{tri.cut_volume:.3f}",
                    f"{tri.fill_volume:.3f}",
                    f"{tri.volume:.3f}",
                    tri_type
                ))
            if end < len(self._detail_rows):
                self._detail_load_after_id = self.after(1, self._load_detail_batch, end, token)
            else:
                self._detail_load_after_id = None
        except tk.TclError:
            self._detail_load_after_id = None

    def _on_triangle_selected(self, tri):
        """三角形被点击时显示详情"""
        if self._closing or tri is None:
            return
        self.notebook.select(self.info_frame)
        self.info_text.config(state=tk.NORMAL)
        self.info_text.delete('1.0', 'end')
        
        labels = report_labels(self.result) if self.result is not None else report_labels(CalculationResult())
        natural, design = labels["natural"][:2], labels["design"][:2]
        vertex_lines = "\n".join(
            f"  顶点{index}: {p.id}  X={p.x:.3f}  Y={p.y:.3f}  {natural}={p.z:.3f}  {design}={p.design_z:.3f}"
            f"  高差={p.delta_z:+.3f}"
            for index, p in enumerate(tri.vertex_points, 1)
        )
        info = f"""三角形详细信息
{'='*50}
三角形编号: {tri.id}
是否被边界裁剪: {'是（只计边界内部分）' if tri.is_clipped else '否'}
是否混合挖填: {'是' if tri.is_mixed else '否'}
边界内水平面积: {tri.area:.3f} m²

顶点信息:
{vertex_lines}

计算结果:
  平均高差: {tri.avg_delta_z:.3f} m
  挖方量: {tri.cut_volume:.3f} m³
  填方量: {tri.fill_volume:.3f} m³
  净体积: {tri.volume:.3f} m³
"""
        if tri.is_mixed:
            info += (
                "\n按零填挖线分割:\n"
                f"  挖方部分: 面积={tri.cut_area:.3f} m²  体积={tri.cut_volume:.3f} m³\n"
                f"  填方部分: 面积={tri.fill_area:.3f} m²  体积={tri.fill_volume:.3f} m³\n"
            )

        self.info_text.insert('1.0', info)
        self.info_text.config(state=tk.DISABLED)
        
    def shutdown(self):
        """停止 Tk 回调、递增代数令牌、等待全部后台线程收敛并释放嵌入式绘图资源。"""
        if self._closing:
            return
        self._closing = True
        self._calc_generation = getattr(self, "_calc_generation", 0) + 1
        self._export_generation = getattr(self, "_export_generation", 0) + 1
        self._detail_load_token += 1

        for attr_name in ("_worker_poll_after_id", "_detail_load_after_id", "_export_poll_after_id",
                          "_balance_poll_after_id", "_uncertainty_after_id"):
            self._cancel_after_attr(attr_name)

        # 优先等待正在写文件的导出线程，再收敛全部在途及退出的计算/平衡/不确定度线程（总等待有界）
        threads_to_join: List[threading.Thread] = []
        for thread_attr in ("_export_thread", "_worker_thread", "_balance_thread", "_uncertainty_thread"):
            thread = getattr(self, thread_attr, None)
            if thread is not None:
                threads_to_join.append(thread)
                setattr(self, thread_attr, None)
        for thread in getattr(self, "_retired_threads", []):
            if thread is not None and thread not in threads_to_join:
                threads_to_join.append(thread)
        self._retired_threads = []

        deadline = time.monotonic() + 2.0
        current = threading.current_thread()
        for thread in threads_to_join:
            if thread is current or not thread.is_alive():
                continue
            remaining = max(0.05, deadline - time.monotonic())
            thread.join(timeout=remaining)

        self._worker_events = queue.Queue()
        self._balance_events = queue.Queue()
        self._export_events = queue.Queue()

        for name in ("_partition_dialog", "view3d", "haul_window", "slope_window", "uncertainty_window", "grade_window"):
            window = getattr(self, name, None)
            if window is not None:
                try:
                    if hasattr(window, "shutdown"):
                        window.shutdown()
                except Exception:
                    pass
                try:
                    window.destroy()
                except tk.TclError:
                    pass
                setattr(self, name, None)
        if hasattr(self, "plotter"):
            try:
                self.plotter.close()
            except Exception:
                pass
        if hasattr(self, "section_figure"):
            try:
                self.section_figure.clear()
            except Exception:
                pass
        for name in ("canvas", "section_canvas"):
            if hasattr(self, name):
                try:
                    cancel_idle_draw(getattr(self, name))
                except Exception:
                    pass
        # 解除与主窗口之间的回调引用环，确保销毁后在主线程即时释放全部 Tk 变量
        self.project_name_getter = None
        self.notify = lambda _message: None
        self.on_settings_changed = lambda: None
        self.breaklines_getter = lambda: []

    # ------------------------------------------------------------------
    # 导出（后台线程执行，避免大数据量时界面无响应）
    # ------------------------------------------------------------------

    def _ask_export_path(self, title: str, extension: str, filetypes) -> Optional[str]:
        if self._closing:
            return None
        if self._has_active_calc_worker():
            messagebox.showinfo("提示", "当前计算还在进行，请等待计算完成后再导出")
            return None
        if not self.result:
            messagebox.showwarning("提示", "请先进行计算")
            return None
        if self._export_thread is not None:
            messagebox.showinfo("提示", "上一个导出任务还在进行，请稍候")
            return None
        expected_result = self.result
        expected_gen = self._calc_generation
        path = filedialog.asksaveasfilename(
            title=title, defaultextension=extension, filetypes=filetypes,
            initialfile=f"{self._project_name()}{extension}",
        ) or None
        if self._closing or not path:
            self._pending_export_path = ""
            return None
        # 防止文件保存框模态打开期间发生输入更新/新计算/重复导出导致结果作废或越界访问 None
        if (
            self._export_thread is not None
            or self._has_active_calc_worker()
            or self._calc_generation != expected_gen
            or self.result is not expected_result
        ):
            self._pending_export_path = ""
            messagebox.showwarning("提示", "计算状态已变化，请等待当前计算完成后重新导出")
            return None
        self._pending_export_path = path
        return path

    def _run_export(self, label: str, work: Callable[[], None], success: str, target_path: str = ""):
        """在后台线程执行导出，完成后在主线程提示结果。"""
        if self._closing:
            return
        self._set_export_buttons_enabled(False)
        self._set_status_safe(f"正在{label}...")
        events = queue.Queue()
        self._export_events = events
        self._export_generation = getattr(self, "_export_generation", 0) + 1
        export_gen = self._export_generation
        resolved_path = target_path or self._pending_export_path
        self._pending_export_path = ""
        if resolved_path:
            success = f"{success}：{resolved_path}"

        def worker():
            try:
                work()
                events.put(("done", export_gen, success))
            except Exception as error:  # 把具体原因带回界面
                hint = "\n文件可能正被 Excel 等程序打开，请关闭后重试。" if isinstance(error, PermissionError) else ""
                events.put(("error", export_gen, f"{label}失败: {error}{hint}"))

        self._export_thread = threading.Thread(target=worker, daemon=True)
        self._export_thread.start()
        self._schedule_export_poll()

    def _schedule_export_poll(self):
        if self._closing or self._export_poll_after_id is not None:
            return
        try:
            self._export_poll_after_id = self.after(50, self._poll_export_events)
        except tk.TclError:
            self._export_poll_after_id = None

    def _poll_export_events(self):
        self._export_poll_after_id = None
        if self._closing:
            return
        while True:
            try:
                event = self._export_events.get_nowait()
            except queue.Empty:
                if self._export_thread is not None:
                    self._schedule_export_poll()
                return
            if len(event) == 3:
                kind, ev_gen, message = event
                if ev_gen != getattr(self, "_export_generation", 0):
                    continue
            else:
                kind, message = event
            self._export_thread = None
            self._set_export_buttons_enabled(True)
            if kind == "done":
                self._set_status_safe("导出完成")
                self.notify(message)
            else:
                self._set_status_safe("导出失败")
                messagebox.showerror("错误", message)
            return

    def _export_excel(self):
        filepath = self._ask_export_path("导出 Excel 报告", ".xlsx", [("Excel文件", "*.xlsx")])
        if not filepath:
            return
        exporter = DataExporter(self._project_name())
        result, points = self.result, _clone_points(self.points)
        self._run_export(
            "导出 Excel 报告",
            lambda: exporter.export_summary_excel(result, filepath, points),
            "Excel 报告导出成功",
            target_path=filepath,
        )

    def _export_csv(self):
        filepath = self._ask_export_path("导出 CSV 明细", ".csv", [("CSV文件", "*.csv")])
        if not filepath:
            return
        exporter = DataExporter(self._project_name())
        result = self.result
        self._run_export(
            "导出 CSV 明细",
            lambda: exporter.export_triangles_csv(result, filepath),
            "CSV 明细导出成功",
            target_path=filepath,
        )

    def _export_dxf(self):
        filepath = self._ask_export_path("导出 DXF", ".dxf", [("DXF图形", "*.dxf")])
        if not filepath:
            return
        exporter = DataExporter(self._project_name())
        result, points = self.result, _clone_points(self.points)
        self._run_export(
            "导出 DXF",
            lambda: exporter.export_boundary_dxf(result, filepath, points),
            "DXF 已导出（BOUNDARY 边界 / BOUNDARY_POINT 边界点号 / ZERO_CONTOUR 零填挖线）",
            target_path=filepath,
        )

    def _export_pdf(self):
        filepath = self._ask_export_path("导出 PDF 计算书", ".pdf", [("PDF文件", "*.pdf")])
        if not filepath:
            return
        exporter = DataExporter(self._project_name())
        result, points = self.result, _clone_points(self.points)
        self._run_export(
            "导出 PDF 计算书",
            lambda: exporter.export_pdf_report(result, len(points), points, result.boundary_points, filepath),
            "PDF 计算书已导出（汇总页 + 边界坐标表 + 成果图）",
            target_path=filepath,
        )

    def _export_image(self):
        filepath = self._ask_export_path(
            "导出高清图片", ".png",
            [("PNG图片", "*.png"), ("PDF文件", "*.pdf"), ("SVG矢量图", "*.svg")],
        )
        if not filepath:
            return
        result, points, name = self.result, _clone_points(self.points), self._project_name()

        def work():
            figure = create_standalone_figure(result, points, result.boundary_points, name)
            try:
                figure.savefig(filepath, dpi=300, bbox_inches='tight')
            finally:
                figure.clear()

        self._run_export("导出高清图片", work, "高清图片导出成功", target_path=filepath)

    def _export_text(self):
        filepath = self._ask_export_path("生成文本报告", ".txt", [("文本文件", "*.txt")])
        if not filepath:
            return
        exporter = DataExporter(self._project_name())
        result, point_count = self.result, len(self.points)

        def work():
            report = exporter.generate_report_text(result, point_count)
            with open(filepath, 'w', encoding='utf-8') as handle:
                handle.write(report)

        self._run_export("生成文本报告", work, "文本报告生成成功", target_path=filepath)

    def _build_3d_html_methods(self, result: CalculationResult) -> List[Dict[str, Any]]:
        """汇总方格网/断面法校核数据，供离线三维交互报告展示三法对比。"""
        grid = getattr(result, "grid_check", None)
        sections = getattr(result, "sections", None)
        if grid is None and sections is None:
            return []
        base_net = float(result.net_volume)
        rows: List[Dict[str, Any]] = [{
            "name": "约束零线 TIN（基准）",
            "area": float(result.computed_area),
            "net": base_net,
            "dev_pct": 0.0,
            "dev_str": "基准",
            "note": f"{result.triangle_count} 个三角形，{result.mixed_triangle_count} 个跨零混合",
        }]
        if grid is not None:
            g_net = float(grid.total_cut - grid.total_fill)
            dev = ((g_net - base_net) / abs(base_net) * 100.0) if abs(base_net) > 1e-6 else 0.0
            dev_str = "一致" if abs(dev) < 0.005 else f"{dev:+.2f}%".replace("-", "−")
            rows.append({
                "name": f"{grid.spacing:g} m 方格网校核",
                "area": float(grid.computed_area),
                "net": g_net,
                "dev_pct": round(dev, 3),
                "dev_str": dev_str,
                "note": f"有效方格 {len(grid.cells)} 格",
            })
        if sections is not None:
            s_net = float(sections.net_volume)
            dev = ((s_net - base_net) / abs(base_net) * 100.0) if abs(base_net) > 1e-6 else 0.0
            dev_str = "一致" if abs(dev) < 0.005 else f"{dev:+.2f}%".replace("-", "−")
            rows.append({
                "name": f"{sections.spacing:g} m 横断面校核",
                "area": float(result.computed_area),
                "net": s_net,
                "dev_pct": round(dev, 3),
                "dev_str": dev_str,
                "note": f"共 {len(sections.sections)} 个断面",
            })
        return rows

    def export_3d_html_report(self, filepath: Optional[str] = None, *, background: bool = False) -> Optional[Path]:
        """导出零外链离线三维交互 HTML 数字孪生报告。

        - filepath 为 None 时弹出文件保存框并在后台线程执行；
        - 显式传入 filepath 且 background=False 时同步写入并返回 Path，方便脚本或测试直接调用。
        """
        if filepath is None:
            chosen = self._ask_export_path(
                "导出三维交互 HTML 报告",
                ".html",
                [("HTML 网页报告", "*.html"), ("所有文件", "*.*")],
            )
            if not chosen:
                return None
            target = chosen
            run_in_bg = True
        else:
            if not self.result:
                raise ValueError("请先完成计算再导出三维交互 HTML 报告")
            target = str(filepath)
            run_in_bg = bool(background)

        result = self.result
        points = _clone_points(self.points)
        boundary = list(result.boundary_points or self.boundary)
        holes = [list(ring) for ring in (result.holes or self.holes)]
        project_name = self._project_name()
        methods = self._build_3d_html_methods(result)

        def work() -> Path:
            return export_interactive_3d_html(
                result,
                target,
                title=f"{project_name} - 约束 TIN 三维交互数字孪生报告",
                points=points,
                boundary=boundary,
                holes=holes,
                method_comparison=methods or None,
            )

        if run_in_bg:
            self._run_export(
                "导出三维交互 HTML 报告",
                lambda: work(),
                "三维交互 HTML 数字孪生报告导出成功",
                target_path=target,
            )
            return Path(target)
        return work()

    def _export_3d_html(self):
        self.export_3d_html_report(None, background=True)


def parse_partition_text(content: str) -> Tuple[Dict[str, float], List[str]]:
    """解析“点号,高程”文本（逗号、中文逗号、制表符或空格分隔），返回 (数据, 无法解析的行)。"""
    data: Dict[str, float] = {}
    bad_lines: List[str] = []
    for raw in content.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = [part for part in line.replace("，", ",").replace("\t", ",").replace(" ", ",").split(",") if part]
        try:
            if len(parts) != 2:
                raise ValueError
            value = float(parts[1])
            if not math.isfinite(value):
                raise ValueError
            data[parts[0].strip()] = value
        except ValueError:
            bad_lines.append(line)
    return data, bad_lines
