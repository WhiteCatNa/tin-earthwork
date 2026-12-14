"""
TIN 土方自动算量系统 - 主程序入口
"""
import multiprocessing

if __name__ == "__main__":
    # 打包程序（PyInstaller）里多进程计算的子进程会重新启动本程序，须最先处理，
    # 避免子进程导入界面库、再开一个窗口
    multiprocessing.freeze_support()

import gc
import os
import sys
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import matplotlib

_HEADLESS_BACKENDS = frozenset({"agg", "cairo", "pdf", "pgf", "ps", "svg", "template"})


def _ensure_tkagg_backend() -> None:
    """仅在未预设无头后端（如 MPLBACKEND=Agg）且真实启动 GUI 窗口时切换到 TkAgg。"""
    if os.environ.get("MPLBACKEND", "").strip().lower() in _HEADLESS_BACKENDS:
        return
    try:
        current = matplotlib.get_backend().lower()
    except Exception:
        current = ""
    if current != "tkagg":
        try:
            matplotlib.use("TkAgg")
        except Exception:
            pass


if __name__ == "__main__":
    _ensure_tkagg_backend()

# 添加项目根目录到路径
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gui.data_import_frame import DataImportFrame
from gui.boundary_frame import BoundaryFrame
from gui.calculation_frame import DEFAULT_PROJECT_NAME, CalculationFrame
from gui.theme import COLORS, apply_theme, font
from core import parallel
from core.calculator import SurveyPoint
from utils.data_handler import load_project, save_project
from utils.recent_projects import forget_recent, load_recent, remember_recent
from version import APP_NAME, COMPANY, __version__

PROJECT_SUFFIXES = (".tinproj.json", ".json")
SHORTCUT_MODIFIER = "Command" if sys.platform == "darwin" else "Control"
SHORTCUT_LABEL = "⌘" if sys.platform == "darwin" else "Ctrl"
# 工程文件中属于计算页的设置，与 CalculationFrame.apply_design_settings 的参数一一对应
DESIGN_SETTING_KEYS = (
    "design_elevation", "use_partition", "partition", "design_mode", "design_plane",
    "compare_points", "compare_source", "grid_enabled", "grid_spacing",
    "max_edge_length", "soil_factors", "contours_enabled", "contour_interval",
    "sections_enabled", "section_spacing", "section_angle", "design_points", "design_source",
    "layers", "slope_design", "uncertainty",
    "compare_breaklines",
)
DEFAULT_WINDOW_SIZE = (1400, 900)
MIN_WINDOW_SIZE = (1200, 800)


def window_size_for_screen(screen_width: int, screen_height: int) -> tuple[int, int]:
    """默认窗口尺寸，留出标题栏和任务栏的位置后不超过屏幕。"""
    return (
        min(DEFAULT_WINDOW_SIZE[0], max(320, screen_width - 40)),
        min(DEFAULT_WINDOW_SIZE[1], max(240, screen_height - 100)),
    )


class MainApplication(tk.Tk):
    """主应用程序窗口"""
    
    def __init__(self):
        _ensure_tkagg_backend()
        super().__init__()
        
        self._fit_to_screen()

        apply_theme(self)
        
        # 数据状态
        self.points: list[SurveyPoint] = []
        self.boundary: list[tuple[float, float]] = []
        self.holes: list[list[tuple[float, float]]] = []   # 挖空区
        self.project_name_var = tk.StringVar(value=DEFAULT_PROJECT_NAME)
        self.project_path = None
        self._pending_design_settings = None  # 打开工程时读到、等计算页创建后再应用的设置
        self._closing = False
        self._dirty = False
        self._flash_after_id = None
        self._shortcut_sequences: list[str] = []
        
        # 创建界面
        self._create_widgets()
        
        # 绑定关闭事件
        self.protocol("WM_DELETE_WINDOW", self._on_closing)
        
    def _create_widgets(self):
        # 页头一行：顶部 3px 铁路蓝语义色带 + 左侧名称与单位 + 右侧工程操作
        header = tk.Frame(self, bg=COLORS["header_bg"])
        header.pack(fill=tk.X)
        tk.Frame(header, bg=COLORS["accent"], height=3).pack(fill=tk.X)
        row = tk.Frame(header, bg=COLORS["header_bg"])
        row.pack(fill=tk.X, padx=16, pady=9)
        logo = tk.Canvas(row, width=34, height=34, bg=COLORS["header_bg"], highlightthickness=0)
        logo.pack(side=tk.LEFT, padx=(0, 10))
        # 图标：一小片三角网
        logo.create_rectangle(1, 1, 33, 33, fill=COLORS["accent"], outline="")
        mesh = ((7, 25), (14, 9), (27, 12), (26, 26), (17, 19))
        for a, b in ((0, 1), (1, 2), (2, 3), (3, 0), (4, 0), (4, 1), (4, 2), (4, 3)):
            logo.create_line(*mesh[a], *mesh[b], fill=COLORS["on_accent"], width=1.5)
        titles = tk.Frame(row, bg=COLORS["header_bg"])
        titles.pack(side=tk.LEFT)
        tk.Label(
            titles,
            text=APP_NAME,
            bg=COLORS["header_bg"],
            fg=COLORS["header_fg"],
            font=font(14, "bold"),
            anchor=tk.W,
        ).pack(fill=tk.X)
        tk.Label(
            titles,
            text=COMPANY,
            bg=COLORS["header_bg"],
            fg=COLORS["header_sub"],
            font=font(9),
            anchor=tk.W,
        ).pack(fill=tk.X)
        actions = tk.Frame(row, bg=COLORS["header_bg"])
        actions.pack(side=tk.RIGHT)
        tk.Label(
            actions, text="项目名称", bg=COLORS["header_bg"], fg=COLORS["header_sub"], font=font(10)
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Entry(actions, textvariable=self.project_name_var, width=22, style="Header.TEntry").pack(side=tk.LEFT, padx=(0, 16))
        ttk.Button(actions, text="打开工程", style="Header.TButton", command=self._open_project).pack(side=tk.LEFT)
        ttk.Button(actions, text="保存工程", style="Header.TButton", command=self._save_project).pack(
            side=tk.LEFT, padx=6)
        self.recent_btn = ttk.Menubutton(actions, text="最近工程", style="Header.TMenubutton")
        self.recent_menu = tk.Menu(self.recent_btn, tearoff=0)
        self.recent_btn["menu"] = self.recent_menu
        self.recent_btn.pack(side=tk.LEFT)
        self._rebuild_recent_menu()
        tk.Frame(self, bg=COLORS["rule"], height=1).pack(fill=tk.X)

        # 步骤导航：同时也是切换页面的入口（主 Notebook 不显示页签）
        stepper = tk.Frame(self, bg=COLORS["nav_bg"])
        stepper.pack(fill=tk.X)
        inner = tk.Frame(stepper, bg=COLORS["nav_bg"])
        inner.pack(fill=tk.X, padx=12, pady=6)

        self.progress_steps = []
        self._step_reached = 0
        self._step_names = step_names = ["数据导入与检查", "计算边界设置", "计算设置与结果"]
        for i, name in enumerate(step_names):
            lbl = tk.Label(
                inner,
                text=name,
                bg=COLORS["nav_bg"],
                fg=COLORS["dim"],
                font=font(11),
                padx=12,
                pady=4,
                highlightthickness=1,
                highlightbackground=COLORS["nav_bg"],
                cursor="hand2",
            )
            lbl.pack(side=tk.LEFT)
            lbl.bind("<Button-1>", lambda _e, index=i: self._goto_step(index))
            self.progress_steps.append(lbl)
            if i < len(step_names) - 1:
                tk.Label(
                    inner,
                    text="›",
                    bg=COLORS["nav_bg"],
                    fg=COLORS["disabled"],
                    font=font(12),
                ).pack(side=tk.LEFT, padx=2)

        self.project_label_var = tk.StringVar(value="项目: 未加载")
        self.project_name_var.trace_add("write", lambda *_: self._on_project_name_changed())
        tk.Label(
            inner,
            textvariable=self.project_label_var,
            bg=COLORS["nav_bg"],
            fg=COLORS["dim"],
            font=font(9),
        ).pack(side=tk.RIGHT)
        self.step_var = tk.StringVar(value="步骤 1/3: 数据导入")
        tk.Label(
            inner,
            textvariable=self.step_var,
            bg=COLORS["nav_bg"],
            fg=COLORS["accent"],
            font=font(10),
        ).pack(side=tk.RIGHT, padx=16)

        tk.Frame(self, bg=COLORS["rule"], height=1).pack(fill=tk.X)

        # 底部状态栏：先于主内容区 pack，窗口偏矮时由主内容区收缩，状态栏不被挤掉
        self.status_var = tk.StringVar(value=f"就绪 - 请导入测量数据文件（{SHORTCUT_LABEL}+O 打开工程）")
        status = self.status_bar = tk.Frame(self, bg=COLORS["status_bg"])
        status.pack(fill=tk.X, side=tk.BOTTOM)
        tk.Frame(status, bg=COLORS["rule"], height=1).pack(fill=tk.X)
        tk.Frame(status, bg=COLORS["accent"], width=4).pack(side=tk.LEFT, fill=tk.Y)
        # width=1：反馈文字再长也不会把状态栏（进而整个窗口的布局）撑宽，放不下时截断
        self.status_label = tk.Label(
            status,
            textvariable=self.status_var,
            bg=COLORS["status_bg"],
            fg=COLORS["dim"],
            font=font(10),
            anchor=tk.W,
            width=1,
            padx=16,
            pady=6,
        )
        self.status_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # 主内容区 - 使用 Notebook 作为向导式界面
        self.notebook = ttk.Notebook(self, style="Main.TNotebook")
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=16, pady=(14, 12))
        self.notebook.bind("<<NotebookTabChanged>>", lambda _e: self._refresh_steps())
        
        # 页面 1: 数据导入
        self.import_frame = DataImportFrame(
            self.notebook, self._on_points_loaded, on_points_mutated=self._on_points_mutated, notify=self.notify
        )
        self.notebook.add(self.import_frame, text="  ① 数据导入与检查  ")
        
        # 页面 2: 边界设置
        self.boundary_frame = BoundaryFrame(
            self.notebook, [], self._on_boundary_set, notify=self.notify,
            on_breaklines_changed=self._on_breaklines_changed,
            on_holes_changed=self._on_holes_changed,
            on_boundary_changed=self.mark_dirty,
        )
        self.notebook.add(self.boundary_frame, text="  ② 计算边界设置  ")
        self.notebook.tab(1, state='disabled')  # 初始禁用
        
        # 页面 3: 计算结果
        self.calc_frame = None  # 延迟创建
        self._refresh_steps()

        self._bind_shortcuts()
        self._update_title()

    def _bind_shortcuts(self):
        self._shortcut_sequences = []
        for key, handler in (("o", self._open_project), ("s", self._save_project)):
            for sequence in (f"<{SHORTCUT_MODIFIER}-{key}>", f"<{SHORTCUT_MODIFIER}-{key.upper()}>"):
                self.bind_all(sequence, lambda _event, handler=handler: handler())
                self._shortcut_sequences.append(sequence)
        self.bind_all("<F5>", lambda _event: self._calculate_shortcut())
        self._shortcut_sequences.append("<F5>")

    def _calculate_shortcut(self):
        if self._closing or self.calc_frame is None:
            return
        try:
            if str(self.notebook.select()) == str(self.calc_frame):
                self.calc_frame.start_calculation()
        except tk.TclError:
            pass

    def notify(self, message: str) -> None:
        """操作成功的反馈显示在状态栏（短暂高亮），不再弹窗打断操作。"""
        if self._closing:
            return
        try:
            self.status_var.set(message)
            if self._flash_after_id is not None:
                self.after_cancel(self._flash_after_id)
                self._flash_after_id = None
            self.status_label.config(bg=COLORS["flash"], fg=COLORS["ink"])
        except tk.TclError:
            return

        def restore():
            self._flash_after_id = None
            if self._closing:
                return
            try:
                if self.status_label.winfo_exists():
                    self.status_label.config(bg=COLORS["status_bg"], fg=COLORS["dim"])
            except tk.TclError:
                pass

        try:
            self._flash_after_id = self.after(1800, restore)
        except tk.TclError:
            self._flash_after_id = None

    def mark_dirty(self, *_args) -> None:
        if self.points and not self._dirty:
            self._dirty = True
            self._update_title()

    def _mark_clean(self) -> None:
        self._dirty = False
        self._update_title()

    def _update_title(self):
        if self._closing:
            return
        prefix = "* " if self._dirty else ""
        name = f"{self.project_name} - " if self.points else ""
        try:
            self.title(f"{prefix}{name}{APP_NAME} v{__version__} - {COMPANY}")
        except tk.TclError:
            pass

    def _on_project_name_changed(self):
        if self._closing:
            return
        self._update_project_label()
        self.mark_dirty()
        self._update_title()

    def _fit_to_screen(self):
        """默认 1400x900；屏幕放不下时（如 1366x768 笔记本）缩到屏幕以内，避免按钮落在屏幕外。"""
        screen_w, screen_h = self.winfo_screenwidth(), self.winfo_screenheight()
        width, height = window_size_for_screen(screen_w, screen_h)
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2 - 30)
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.minsize(min(MIN_WINDOW_SIZE[0], width), min(MIN_WINDOW_SIZE[1], height))

    @property
    def project_name(self) -> str:
        return self.project_name_var.get().strip() or DEFAULT_PROJECT_NAME

    @project_name.setter
    def project_name(self, value: str) -> None:
        self.project_name_var.set(value or DEFAULT_PROJECT_NAME)

    def _update_project_label(self):
        if self.points:
            self.project_label_var.set(f"项目: {self.project_name}")
        else:
            self.project_label_var.set("项目: 未加载")

    def _update_step_indicator(self, current_step: int):
        """记下已走到的步骤并刷新步骤导航"""
        self._step_reached = current_step
        self._refresh_steps()

    def _goto_step(self, index: int):
        if self._closing:
            return
        try:
            tabs = self.notebook.tabs()
            if index < len(tabs) and self.notebook.tab(index, "state") != "disabled":
                self.notebook.select(index)
                self._refresh_steps()
        except tk.TclError:
            pass

    def _refresh_steps(self):
        if self._closing:
            return
        try:
            selected = self.notebook.index("current")
        except (AttributeError, tk.TclError):
            selected = 0
        try:
            tab_count = len(self.notebook.tabs()) if hasattr(self, "notebook") else 1
        except tk.TclError:
            return
        for i, lbl in enumerate(self.progress_steps):
            try:
                enabled = i < tab_count and (i == 0 or self.notebook.tab(i, "state") != "disabled")
                done = i < self._step_reached
                text = ("✓ " if done else f"{'①②③'[i]} ") + self._step_names[i]
                if i == selected and enabled:
                    lbl.config(
                        text=text,
                        bg=COLORS["accent_soft"],
                        fg=COLORS["accent"],
                        font=font(11, "bold"),
                        highlightbackground=COLORS["accent"],
                    )
                elif enabled:
                    lbl.config(
                        text=text,
                        bg=COLORS["nav_bg"],
                        fg=COLORS["fill"] if done else COLORS["ink"],
                        font=font(11),
                        highlightbackground=COLORS["rule"] if done else COLORS["nav_bg"],
                    )
                else:
                    lbl.config(
                        text=text,
                        bg=COLORS["nav_bg"],
                        fg=COLORS["disabled"],
                        font=font(11),
                        highlightbackground=COLORS["nav_bg"],
                    )
                lbl.config(cursor="hand2" if enabled else "")
            except tk.TclError:
                return

    def _on_points_loaded(self, points: list[SurveyPoint]):
        """数据导入完成回调（含导入状态与未导入路径失配纵深防御，避免加载中/失败态覆盖旧工程）"""
        import_frame = getattr(self, "import_frame", None)
        if import_frame is not None and (
            getattr(import_frame, "_importing", False)
            or getattr(import_frame, "_import_state", "idle") in ("loading", "error")
            or (
                hasattr(import_frame, "has_unimported_path_change")
                and import_frame.has_unimported_path_change()
            )
        ):
            messagebox.showwarning(
                "提示",
                "当前新文件正在导入、最近一次导入失败或路径尚未导入，已阻止进入下一步并保留原工程不变。",
            )
            return
        if not points:
            messagebox.showwarning("提示", "没有有效数据")
            return
        # 深拷贝 SurveyPoint 切断引用共享，防止导入页后续候选预览/编辑原地污染已确认工程
        self.points = [
            SurveyPoint(p.id, p.x, p.y, p.z, p.design_z, p.delta_z, p.has_design_z)
            for p in points
        ]
        self.notify(f"已导入 {len(self.points)} 个测量点 - 请设置计算边界")
        self.step_var.set("步骤 2/3：边界设置")
        self._update_step_indicator(1)

        self.boundary_frame.set_points(self.points)
        self._update_project_label()
        self.mark_dirty()
        if self.calc_frame is not None:
            # 测点变了，旧结果作废；须重新确认边界后才能计算和导出
            try:
                self.calc_frame.update_inputs(self.points, self.boundary, self.holes)
            except tk.TclError:
                pass
            self.notebook.tab(2, state='disabled')

        if import_frame is not None and hasattr(import_frame, "mark_committed"):
            import_frame.mark_committed()

        # 启用边界页面
        self.notebook.tab(1, state='normal')
        self.notebook.select(1)

    def _on_points_mutated(self, kind: str = "edit", dx: float = 0.0, dy: float = 0.0, dz: float = 0.0):
        """导入表改点、坐标平移或 X/Y 互换后，同步边界页与计算页（仅对已确认工程生效）。"""
        import_frame = getattr(self, "import_frame", None)
        if import_frame is not None and (
            getattr(import_frame, "_importing", False)
            or getattr(import_frame, "_import_state", "idle") in ("loading", "error")
            or getattr(import_frame, "_candidate_unconfirmed", False)
            or (
                hasattr(import_frame, "has_unimported_path_change")
                and import_frame.has_unimported_path_change()
            )
        ):
            return
        self.points = [
            SurveyPoint(p.id, p.x, p.y, p.z, p.design_z, p.delta_z, p.has_design_z)
            for p in self.import_frame.points
        ]
        transform = None
        if kind == "offset" and (dx or dy):
            transform = lambda x, y: (x + dx, y + dy)
        elif kind == "swap" and (
            self.boundary or self.boundary_frame.boundary or self.boundary_frame.breaklines
            or self.holes or self.boundary_frame.holes
        ) and messagebox.askyesno(
            "X/Y 互换",
            "已设置的计算边界和特征线是否也交换 X/Y？\n\n"
            "是在本程序里对着测点画的，选“是”；\n"
            "是从 CAD 图纸导入的（已是图纸方向），选“否”。",
        ):
            transform = lambda x, y: (y, x)
        if transform is not None:
            self.boundary = [transform(x, y) for x, y in self.boundary]
            self.holes = [[transform(x, y) for x, y in hole] for hole in self.holes]
            self.boundary_frame.transform_boundary(transform)
        self.boundary_frame.set_points(self.points)
        if self.calc_frame is not None:
            try:
                self.calc_frame.update_inputs(self.points, self.boundary, self.holes)
            except tk.TclError:
                pass
        self._update_project_label()
        self._update_title()
        self.notify(f"测点已更新，共 {len(self.points)} 个")
        self.mark_dirty()

    def _on_breaklines_changed(self, *_args):
        self.mark_dirty()
        if self.calc_frame is not None:
            try:
                self.calc_frame.update_inputs(self.points, self.boundary, self.holes)
            except tk.TclError:
                pass

    def _on_holes_changed(self, *_args):
        self.holes = [list(hole) for hole in self.boundary_frame.holes]
        self.mark_dirty()
        if self.calc_frame is not None:
            try:
                self.calc_frame.update_inputs(self.points, self.boundary, self.holes)
            except tk.TclError:
                pass

    def _on_boundary_set(self, boundary: list[tuple[float, float]], holes=None):
        """边界设置完成回调"""
        self.boundary = list(boundary)
        self.holes = [list(hole) for hole in holes or []]
        self.notify(f"边界已设置（{len(boundary)} 个点）- 请选择比较面后计算（F5）")
        self.step_var.set("步骤 3/3：计算结果")
        self._update_step_indicator(2)
        self.mark_dirty()

        # 创建或更新计算页面
        if self.calc_frame is None:
            self.calc_frame = CalculationFrame(
                self.notebook, self.points, self.boundary,
                project_name_getter=lambda: self.project_name,
                notify=self.notify,
                on_settings_changed=self.mark_dirty,
                breaklines_getter=lambda: list(self.boundary_frame.breaklines),
                holes=self.holes,
            )
            self.notebook.add(self.calc_frame, text="  ③ 计算设置与结果  ")
        else:
            self.calc_frame.update_inputs(self.points, self.boundary, self.holes)
        if self._pending_design_settings is not None:
            settings, self._pending_design_settings = self._pending_design_settings, None
            self.calc_frame.apply_design_settings(**settings)
            
        # 启用计算页面
        self.notebook.tab(2, state='normal')
        self.notebook.select(2)

    def _collect_design_settings(self) -> dict:
        """计算页的比较面与方格网设置；打开工程后尚未应用到计算页时，沿用工程里读到的设置。"""
        if self._pending_design_settings is not None:
            return dict(self._pending_design_settings)
        if self.calc_frame is not None:
            return self.calc_frame.design_settings()
        settings = {"design_elevation": 0.0, "use_partition": False, "partition": {}}
        if any(point.has_design_z for point in self.points):
            designs = [point.design_z for point in self.points if point.has_design_z]
            unique = {round(value, 6) for value in designs}
            if len(unique) == 1:
                settings["design_elevation"] = designs[0]
            else:
                settings["use_partition"] = True
                settings["partition"] = {point.id: point.design_z for point in self.points if point.has_design_z}
        return settings

    def _collect_project_state(self) -> dict:
        return {
            "points": self.points,
            "boundary": list(self.boundary) or list(self.boundary_frame.boundary),
            "breaklines": list(self.boundary_frame.breaklines),
            "holes": list(self.holes) or list(self.boundary_frame.holes),
            "project_name": self.project_name,
            **self._collect_design_settings(),
        }

    def save_project_to(self, filepath: str | os.PathLike) -> None:
        if not self.points:
            raise ValueError("没有可保存的测量点")
        path_str = os.fsdecode(filepath)
        state = self._collect_project_state()
        save_project(path_str, state.pop("points"), state.pop("boundary"), **state)
        self.project_path = path_str
        self._update_project_label()
        self._mark_clean()
        try:
            remember_recent(path_str)
        except OSError:
            pass
        self._rebuild_recent_menu()

    def apply_project(self, data: dict, source: str | os.PathLike | None = None) -> None:
        if not isinstance(data, dict):
            raise ValueError("工程文件格式无效")
        points = data.get("points") or []
        if not points:
            raise ValueError("工程文件中没有测量点")
        if self.calc_frame is not None and hasattr(self.calc_frame, "cancel_pending_work"):
            self.calc_frame.cancel_pending_work()
        norm_source = os.fsdecode(source) if source is not None else None
        holes = [list(hole) for hole in (data.get("holes") or [])]
        self.project_name = data.get("project_name") or DEFAULT_PROJECT_NAME
        self.boundary = []
        self.holes = holes
        self.boundary_frame.set_boundary([])
        self.boundary_frame.set_breaklines(data.get("breaklines") or [])
        self.boundary_frame.set_holes(holes)
        self.import_frame.load_points(points, source=norm_source or "工程测点")
        self._on_points_loaded(points)
        settings = {key: data[key] for key in DESIGN_SETTING_KEYS if key in data}
        settings.setdefault("design_elevation", 0.0)
        settings["design_elevation"] = settings["design_elevation"] or 0.0
        # 计算页在确认边界后才创建；先记下设置，创建时再应用
        self._pending_design_settings = settings
        boundary = data.get("boundary") or []
        if boundary:
            self.boundary_frame.set_boundary(boundary)
            self._on_boundary_set(list(boundary), holes)
        self._update_project_label()

    def load_project_from(self, filepath: str | os.PathLike) -> None:
        path_str = os.fsdecode(filepath)
        data = load_project(path_str)
        self.apply_project(data, source=path_str)
        self.project_path = path_str
        self._mark_clean()
        try:
            remember_recent(path_str)
        except OSError:
            pass
        self._rebuild_recent_menu()

    def _rebuild_recent_menu(self):
        if not hasattr(self, "recent_menu"):
            return
        try:
            self.recent_menu.delete(0, tk.END)
            items = load_recent()
        except (tk.TclError, OSError):
            return
        if not items:
            self.recent_menu.add_command(label="（无最近工程）", state=tk.DISABLED)
            return
        for path in items:
            self.recent_menu.add_command(
                label=path,
                command=lambda recent=path: self._open_recent_clicked(recent),
            )

    def _open_recent_clicked(self, filepath: str):
        if self._closing:
            return
        if not self._confirm_discard_changes():
            return
        try:
            self.open_recent_project(filepath)
            self.notify(f"已打开工程 {os.path.basename(filepath)}，共 {len(self.points)} 个测量点")
        except Exception as error:
            messagebox.showerror("错误", f"打开失败: {error}")

    def open_recent_project(self, filepath: str | os.PathLike) -> None:
        path_str = os.fsdecode(filepath)
        if not os.path.exists(path_str):
            forget_recent(path_str)
            self._rebuild_recent_menu()
            raise FileNotFoundError(f"最近工程不存在: {path_str}")
        self.load_project_from(path_str)

    def _save_project(self) -> bool:
        """保存工程；返回是否已保存（取消或失败为 False）。"""
        if self._closing:
            return False
        if not self.points:
            messagebox.showwarning("提示", "请先导入测量点再保存工程")
            return False
        filepath = filedialog.asksaveasfilename(
            title="保存工程",
            defaultextension=".tinproj.json",
            filetypes=[("TIN工程", "*.tinproj.json"), ("JSON", "*.json")],
            initialdir=os.path.dirname(self.project_path) if self.project_path else None,
            initialfile=os.path.basename(self.project_path) if self.project_path else f"{self.project_name}.tinproj.json",
        )
        if not filepath:
            return False
        renamed_from_default = False
        if self.project_name == DEFAULT_PROJECT_NAME:
            # 未起名时用文件名作为项目名，报告抬头才有意义
            self.project_name = project_name_from_path(filepath)
            renamed_from_default = True
        try:
            self.save_project_to(filepath)
        except Exception as error:
            if renamed_from_default:
                self.project_name = DEFAULT_PROJECT_NAME
            messagebox.showerror("错误", f"保存失败: {error}")
            return False
        self.notify(f"工程已保存：{filepath}")
        return True

    def _confirm_discard_changes(self) -> bool:
        """有未保存的修改时询问是否先保存；返回 False 表示用户取消了当前操作。"""
        if not self._dirty:
            return True
        answer = messagebox.askyesnocancel("未保存的修改", "当前工程有未保存的修改，是否先保存？")
        if answer is None:
            return False
        if answer:
            return self._save_project()
        return True

    def _open_project(self):
        if self._closing:
            return
        if not self._confirm_discard_changes():
            return
        filepath = filedialog.askopenfilename(
            title="打开工程",
            filetypes=[("TIN工程", "*.tinproj.json *.json"), ("JSON", "*.json"), ("所有文件", "*.*")],
        )
        if self._closing or not filepath:
            return
        try:
            self.load_project_from(filepath)
            self.notify(f"已打开工程 {os.path.basename(filepath)}，共 {len(self.points)} 个测量点")
        except Exception as error:
            messagebox.showerror("错误", f"打开失败: {error}")

    def _cleanup_resources(self) -> None:
        """取消挂起定时器、解绑全局快捷键并释放各页面绘图、后台线程与主题图像，打破引用环防跨线程回收告警。"""
        for sequence in getattr(self, "_shortcut_sequences", []):
            try:
                self.unbind_all(sequence)
            except tk.TclError:
                pass
        self._shortcut_sequences = []
        flash_after_id = getattr(self, "_flash_after_id", None)
        if flash_after_id is not None:
            try:
                self.after_cancel(flash_after_id)
            except tk.TclError:
                pass
            self._flash_after_id = None
        for attr in ("calc_frame", "boundary_frame", "import_frame"):
            frame = getattr(self, attr, None)
            if frame is not None and hasattr(frame, "shutdown"):
                try:
                    frame.shutdown()
                except Exception:
                    pass
            setattr(self, attr, None)
        self.progress_steps = []
        theme_images = getattr(self, "_theme_images", None)
        if isinstance(theme_images, list):
            theme_images.clear()

    def destroy(self):
        self._closing = True
        self._cleanup_resources()
        try:
            super().destroy()
        finally:
            gc.collect()

    def _on_closing(self):
        """窗口关闭事件"""
        if self._closing:
            return
        if self._dirty:
            proceed = self._confirm_discard_changes()
        else:
            proceed = messagebox.askokcancel("退出", "确定要退出程序吗？")
        if proceed and not self._closing:
            self._closing = True
            self._cleanup_resources()
            parallel.shutdown()
            try:
                super().destroy()
            finally:
                gc.collect()


def project_name_from_path(filepath: str) -> str:
    name = os.path.basename(filepath)
    for suffix in PROJECT_SUFFIXES:
        if name.lower().endswith(suffix):
            return name[: -len(suffix)] or DEFAULT_PROJECT_NAME
    return os.path.splitext(name)[0] or DEFAULT_PROJECT_NAME


def main():
    """主函数"""
    _ensure_tkagg_backend()
    # 高 DPI 支持 (Windows)
    try:
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
    except (ImportError, AttributeError, OSError):
        pass
    
    app = MainApplication()
    app.mainloop()


if __name__ == "__main__":
    main()
