"""
主窗口和数据导入页面
"""
import math
import os
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import pandas as pd
from typing import List, Optional, Callable, Union
from core.calculator import SurveyPoint
from gui.theme import COLORS, font
from gui.widgets import WrappingButtonRow, fixed_request_box
from gui.terrain_dialog import ask_dxf_options, ask_las_options
from utils import terrain_import
from utils.data_handler import ISSUE_NAMES, DataImporter, DataValidator
from utils.survey_edit import (
    add_survey_point as append_survey_point,
    delete_survey_point_at as remove_survey_point_at,
    offset_survey_data,
    swap_survey_xy,
    update_survey_point as mutate_survey_point,
)

PREVIEW_LIMIT = 2000
# 列映射的目标字段及显示名称
MAPPING_TARGETS = [
    ("id", "点号（可不选，自动编号）"),
    ("x", "X 坐标"),
    ("y", "Y 坐标"),
    ("z", "实测高程"),
    ("design_z", "设计高程（可不选）"),
]
NOT_USED = "（不使用）"
# 短文字按钮的最小宽度（字符）：ttk 默认约 11 个字符，两三个字的按钮也占很宽，窄窗口下会把右栏挤没
COMPACT_BUTTON = -8


_VIRTUAL_SOURCES = frozenset({"工程测点", "手工录入", "表格数据", "导入数据"})


def _normalize_source(source: Optional[Union[str, os.PathLike]]) -> Optional[str]:
    if source is None:
        return None
    if isinstance(source, (str, bytes, os.PathLike)):
        return os.fsdecode(source)
    return str(source)


def _empty_issues() -> dict:
    return {
        "missing_values": [],
        "duplicate_coords": [],
        "duplicate_ids": [],
        "coord_outliers": [],
        "elevation_outliers": [],
        "format_errors": [],
    }


def _clone_issues(issues: Optional[dict]) -> dict:
    base = _empty_issues()
    if not issues:
        return base
    for key in base:
        base[key] = list(issues.get(key) or [])
    for key, val in issues.items():
        if key not in base and isinstance(val, list):
            base[key] = list(val)
    return base


def _clone_points(points: List[SurveyPoint]) -> List[SurveyPoint]:
    return [
        SurveyPoint(p.id, p.x, p.y, p.z, p.design_z, p.delta_z, p.has_design_z)
        for p in points
    ]


class DataImportFrame(ttk.Frame):
    """数据导入与检查页面"""
    
    def __init__(self, parent, on_points_loaded: Callable[[List[SurveyPoint]], None],
                 on_points_mutated: Optional[Callable] = None,
                 notify: Optional[Callable[[str], None]] = None):
        super().__init__(parent)
        self.on_points_loaded = on_points_loaded
        self.on_points_mutated = on_points_mutated
        self.notify = notify or (lambda message: messagebox.showinfo("提示", message))
        self.points: List[SurveyPoint] = []
        self.raw_df: Optional[pd.DataFrame] = None
        self.column_mapping = {}
        self.loaded_source: Optional[str] = None
        self._import_state: str = "idle"
        self._pending_source: Optional[str] = None
        self._last_error: Optional[str] = None
        self._import_generation: int = 0
        self._last_issues: dict = _empty_issues()
        self._import_skipped_issues: dict = {"format_errors": [], "missing_values": []}
        self._candidate_unconfirmed: bool = False
        self._committed_backup: Optional[dict] = None
        self._syncing_file_var: bool = False
        self._import_queue: queue.Queue = queue.Queue()
        self._import_poll_after_id: Optional[str] = None
        self._import_thread: Optional[threading.Thread] = None
        self._edit_entry = None
        self._mapping_editor = None
        self._closing = False
        self._importing = False
        self.ask_dxf_options = ask_dxf_options     # 可替换（测试中直接给出选项）
        self.ask_las_options = ask_las_options

        self._create_widgets()

    def _cancel_import_poll(self) -> None:
        if self._import_poll_after_id is not None:
            try:
                self.after_cancel(self._import_poll_after_id)
            except tk.TclError:
                pass
            self._import_poll_after_id = None

    def _schedule_import_poll(self) -> None:
        if self._closing or self._import_poll_after_id is not None:
            return
        try:
            self._import_poll_after_id = self.after(20, self._poll_import_queue)
        except tk.TclError:
            self._import_poll_after_id = None

    def _poll_import_queue(self) -> None:
        self._import_poll_after_id = None
        if self._closing:
            return
        while True:
            try:
                item = self._import_queue.get_nowait()
            except queue.Empty:
                break
            kind = item[0]
            if kind == "ok":
                _, gen, src, points, issues, raw_df = item
                self._on_import_complete(points, issues, raw_df, gen=gen, source_path=src)
            elif kind == "err":
                _, gen, src, message = item
                self._on_import_error(message, gen=gen, source_path=src)
        thread_alive = self._import_thread is not None and self._import_thread.is_alive()
        if not thread_alive:
            self._import_thread = None
        if not self._closing and (self._importing or thread_alive):
            self._schedule_import_poll()

    def shutdown(self) -> None:
        """停止导入状态、取消主线程轮询、等待后台线程收敛并清理内联编辑器。"""
        self._closing = True
        self._import_generation += 1
        self._importing = False
        self._cancel_import_poll()
        thread = self._import_thread
        if thread is not None and thread is not threading.current_thread() and thread.is_alive():
            thread.join(timeout=1.5)
        self._import_thread = None
        self._import_queue = queue.Queue()
        self._destroy_edit_entry()
        self._destroy_mapping_editor()
        if self.progress_bar is not None:
            try:
                self.progress_bar.stop()
            except tk.TclError:
                pass

    @staticmethod
    def _is_file_source(source: Optional[Union[str, os.PathLike]]) -> bool:
        norm = _normalize_source(source)
        return bool(norm) and norm not in _VIRTUAL_SOURCES

    @classmethod
    def _display_source(cls, source: Optional[Union[str, os.PathLike]]) -> str:
        norm = _normalize_source(source)
        if not norm:
            return ""
        if cls._is_file_source(norm) and (os.sep in norm or "/" in norm or "\\" in norm):
            return os.path.basename(norm) or norm
        return norm

    def _set_file_var(self, value: Optional[Union[str, os.PathLike]]) -> None:
        self._syncing_file_var = True
        try:
            self.file_var.set(_normalize_source(value) or "")
        finally:
            self._syncing_file_var = False

    def _snapshot_current_data(self) -> Optional[dict]:
        if not self.points:
            return None
        return {
            "points": _clone_points(self.points),
            "raw_df": self.raw_df.copy() if self.raw_df is not None else None,
            "column_mapping": dict(self.column_mapping),
            "loaded_source": _normalize_source(self.loaded_source),
            "last_issues": _clone_issues(self._last_issues),
            "skipped_issues": {
                "format_errors": list(self._import_skipped_issues.get("format_errors") or []),
                "missing_values": list(self._import_skipped_issues.get("missing_values") or []),
            },
        }

    def mark_committed(self) -> None:
        """将当前导入页数据标记为已确认提交，并刷新已确认工程快照。"""
        self._candidate_unconfirmed = False
        self._committed_backup = self._snapshot_current_data()
        self._sync_action_states()
        if not self._importing and self._import_state not in ("loading", "error") and not self.has_unimported_path_change():
            self._update_issues(self._last_issues)
            self._update_stats()

    def has_unimported_path_change(self) -> bool:
        """路径输入框被手工改为另一路径但尚未点“导入”时返回 True。"""
        if not self.points or self._importing or self._import_state in ("loading", "error"):
            return False
        typed = self.file_var.get().strip()
        if not typed:
            return False
        expected = _normalize_source(self.loaded_source) if self._is_file_source(self.loaded_source) else ""
        if not expected:
            return True
        return os.path.normpath(typed) != os.path.normpath(expected)

    def _on_file_var_changed(self, *_args) -> None:
        if self._closing or self._syncing_file_var:
            return
        if self._importing or self._import_state in ("loading", "error"):
            return
        self._sync_action_states()
        if self.has_unimported_path_change():
            typed_label = self._display_source(self.file_var.get().strip())
            loaded_label = self._display_source(self.loaded_source) or "原数据"
            self._show_error_banner(
                "文件路径已修改但尚未导入",
                f"输入框路径已改为「{typed_label}」，但尚未执行导入；当前表格仍为原数据"
                f"（真实来源：{loaded_label}，共 {len(self.points)} 点）。\n"
                "请点击“导入”载入新文件，或点击“恢复原数据”还原路径后再继续。",
                show_restore=True,
            )
        else:
            self._update_issues(self._last_issues)

    def _skipped_row_messages(self) -> List[str]:
        msgs: List[str] = []
        for key in ("format_errors", "missing_values"):
            for item in self._import_skipped_issues.get(key) or ():
                if item not in msgs:
                    msgs.append(item)
            for item in self._last_issues.get(key) or ():
                if item not in msgs:
                    msgs.append(item)
        return msgs

    def _sync_action_states(self) -> None:
        loading = self._importing or self._import_state == "loading"
        blocked = loading or self._import_state == "error" or self.has_unimported_path_change()
        btn_state = "disabled" if blocked else "normal"
        for btn_name in ("confirm_btn", "apply_map_btn", "auto_map_btn"):
            btn = getattr(self, btn_name, None)
            if btn is not None:
                try:
                    btn.config(state=btn_state)
                except tk.TclError:
                    pass
        browse_btn = getattr(self, "browse_btn", None)
        if browse_btn is not None:
            try:
                browse_btn.config(state="disabled" if loading else "normal")
            except tk.TclError:
                pass
        file_entry = getattr(self, "file_entry", None)
        if file_entry is not None:
            try:
                file_entry.config(state="readonly" if loading else "normal")
            except tk.TclError:
                pass

    def _guard_mutable(self, action: str = "修改测点") -> bool:
        if self._importing or self._import_state == "loading":
            messagebox.showwarning("正在导入", f"新文件正在导入中，暂不可{action}，请等待导入完成。")
            return False
        if self._import_state == "error":
            messagebox.showwarning(
                "导入失败状态",
                f"最近一次导入失败，请先重新导入有效文件或点击“恢复原数据”后再{action}。",
            )
            return False
        if self.has_unimported_path_change():
            typed_label = self._display_source(self.file_var.get().strip())
            loaded_label = self._display_source(self.loaded_source) or "原数据"
            messagebox.showwarning(
                "文件路径已修改但尚未导入",
                f"输入框路径已改为「{typed_label}」，但尚未执行导入（当前数据仍来自：{loaded_label}）。\n"
                f"请先点击“导入”或点击“恢复原数据”后再{action}。",
            )
            return False
        return True

    def _require_mutable_state(self, action: str = "修改测点") -> None:
        if self._importing or self._import_state == "loading":
            raise RuntimeError(f"正在导入新文件，暂不可{action}")
        if self._import_state == "error":
            raise RuntimeError(f"最近一次导入失败，请先重新导入有效文件或恢复原数据后再{action}")
        if self.has_unimported_path_change():
            raise RuntimeError(f"文件路径已修改但尚未导入，请先导入或恢复原数据后再{action}")
        
    def _create_widgets(self):
        # 左侧：文件操作和列映射
        left_frame = ttk.LabelFrame(self, text="数据导入", padding=12)
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(10, 6), pady=10)
        
        # 文件选择
        self.file_frame = ttk.Frame(left_frame)
        self.file_frame.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(self.file_frame, text="数据文件:").pack(side=tk.LEFT)
        self.file_var = tk.StringVar()
        self.file_var.trace_add("write", self._on_file_var_changed)
        self.file_entry = ttk.Entry(self.file_frame, textvariable=self.file_var, width=20)
        self.file_entry.pack(side=tk.LEFT, padx=8, fill=tk.X, expand=True)
        self.file_entry.bind("<Return>", lambda _event: self._import_file())
        self.browse_btn = ttk.Button(self.file_frame, text="浏览...", width=COMPACT_BUTTON, command=self._browse_file)
        self.browse_btn.pack(side=tk.LEFT)
        self.import_btn = ttk.Button(self.file_frame, text="导入", width=COMPACT_BUTTON, command=self._import_file,
                                     style="Accent.TButton")
        self.import_btn.pack(side=tk.LEFT, padx=(8, 0))
        # 进度条占位（不创建，仅在导入时动态添加）
        self.progress_bar: Optional[ttk.Progressbar] = None
        
        # 列映射只有 5 行，不参与伸缩；多出的高度留给下面的测点表。
        # 可收起为一行摘要：小屏上把高度让给测点表，识别不全时自动展开
        map_frame = ttk.LabelFrame(left_frame, text="列映射（自动识别；双击“源列名”可改选）", padding=8)
        map_frame.pack(fill=tk.X, pady=(0, 8))
        map_header = ttk.Frame(map_frame)
        map_header.pack(fill=tk.X)
        self.mapping_toggle = ttk.Button(map_header, text="收起", width=6, command=self._toggle_mapping)
        self.mapping_toggle.pack(side=tk.RIGHT)
        self.mapping_summary_var = tk.StringVar(value="尚未导入数据")
        ttk.Label(map_header, textvariable=self.mapping_summary_var, style="Muted.TLabel").pack(side=tk.LEFT)

        self.mapping_body = ttk.Frame(map_frame)
        # 映射编辑按钮放在表格右侧，省出一行高度
        map_btn_frame = ttk.Frame(self.mapping_body)
        map_btn_frame.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))
        self.apply_map_btn = ttk.Button(map_btn_frame, text="应用映射", command=self._apply_mapping)
        self.apply_map_btn.pack(fill=tk.X)
        self.auto_map_btn = ttk.Button(map_btn_frame, text="重置自动识别", command=self._auto_detect_mapping)
        self.auto_map_btn.pack(fill=tk.X, pady=(8, 0))

        # 表格放在固定请求尺寸的容器里：列宽被拉伸后不会反过来把左栏越撑越宽、挤没右栏
        map_box = fixed_request_box(self.mapping_body, width=320, height=1)
        map_box.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.tree_map = ttk.Treeview(map_box, columns=('target', 'source'), show='headings', height=5)
        self.tree_map.heading('target', text='目标字段')
        self.tree_map.heading('source', text='源列名')
        self.tree_map.column('target', width=170)
        self.tree_map.column('source', width=150)
        self.tree_map.pack(fill=tk.BOTH, expand=True)
        map_box.configure(height=self.tree_map.winfo_reqheight())
        self.tree_map.bind("<Double-1>", self._on_mapping_double_click)
        self.set_mapping_expanded(self.winfo_screenheight() >= 900)

        # 数据预览（可编辑）
        preview_frame = ttk.LabelFrame(left_frame, text="测点表（双击单元格修改）", padding=8)
        preview_frame.pack(fill=tk.BOTH, expand=True)
        
        tree_box = fixed_request_box(preview_frame, width=420, height=200)
        tree_box.grid(row=0, column=0, columnspan=2, sticky='nsew')
        self.tree_preview = ttk.Treeview(tree_box, show='headings', height=10)
        vsb = ttk.Scrollbar(tree_box, orient="vertical", command=self.tree_preview.yview)
        hsb = ttk.Scrollbar(tree_box, orient="horizontal", command=self.tree_preview.xview)
        self.tree_preview.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree_preview.grid(row=0, column=0, sticky='nsew')
        vsb.grid(row=0, column=1, sticky='ns')
        hsb.grid(row=1, column=0, sticky='ew')
        tree_box.grid_rowconfigure(0, weight=1)
        tree_box.grid_columnconfigure(0, weight=1)
        preview_frame.grid_rowconfigure(0, weight=1)
        preview_frame.grid_columnconfigure(0, weight=1)
        self.tree_preview.bind("<Double-1>", self._on_preview_double_click)

        edit_bar = ttk.Frame(preview_frame)
        edit_bar.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Button(edit_bar, text="添加测点", width=COMPACT_BUTTON, command=self._add_point_dialog).pack(side=tk.LEFT)
        ttk.Button(edit_bar, text="删除选中", width=COMPACT_BUTTON, command=self._delete_selected).pack(side=tk.LEFT, padx=6)
        ttk.Label(edit_bar, text="定位点号").pack(side=tk.LEFT, padx=(12, 4))
        self.find_id_var = tk.StringVar()
        find_entry = ttk.Entry(edit_bar, textvariable=self.find_id_var, width=10)
        find_entry.pack(side=tk.LEFT)
        find_entry.bind("<Return>", lambda _event: self._focus_point_id())
        ttk.Button(edit_bar, text="定位", width=COMPACT_BUTTON, command=self._focus_point_id).pack(side=tk.LEFT, padx=4)

        offset_bar = ttk.Frame(preview_frame)
        offset_bar.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        ttk.Label(offset_bar, text="坐标平移").pack(side=tk.LEFT)
        self.dx_var = tk.StringVar(value="0")
        self.dy_var = tk.StringVar(value="0")
        self.dz_var = tk.StringVar(value="0")
        ttk.Label(offset_bar, text="ΔX").pack(side=tk.LEFT, padx=(8, 2))
        ttk.Entry(offset_bar, textvariable=self.dx_var, width=6).pack(side=tk.LEFT)
        ttk.Label(offset_bar, text="ΔY").pack(side=tk.LEFT, padx=(8, 2))
        ttk.Entry(offset_bar, textvariable=self.dy_var, width=6).pack(side=tk.LEFT)
        ttk.Label(offset_bar, text="ΔZ").pack(side=tk.LEFT, padx=(8, 2))
        ttk.Entry(offset_bar, textvariable=self.dz_var, width=6).pack(side=tk.LEFT)
        ttk.Button(offset_bar, text="应用平移", width=COMPACT_BUTTON, command=self._apply_offset_clicked).pack(side=tk.LEFT, padx=8)
        ttk.Button(offset_bar, text="X/Y 互换", width=COMPACT_BUTTON, command=self._swap_xy_clicked).pack(side=tk.LEFT)
        
        # 右侧：数据检查结果
        right_frame = ttk.LabelFrame(self, text="数据质量检查", padding=12)
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=(6, 10), pady=10)

        # 内联错误/异常横幅：默认隐藏（0 px），导入失败或检出严重格式/缺失异常时即时展示，不阻塞界面
        self.error_banner = tk.Frame(
            right_frame,
            bg=COLORS["error_bg"],
            highlightthickness=1,
            highlightbackground=COLORS["error_border"],
            padx=10,
            pady=8,
        )
        self.error_banner_title_var = tk.StringVar(value="")
        self.error_banner_var = tk.StringVar(value="")
        banner_head = tk.Frame(self.error_banner, bg=COLORS["error_bg"])
        banner_head.pack(fill=tk.X)
        tk.Label(
            banner_head,
            textvariable=self.error_banner_title_var,
            bg=COLORS["error_bg"],
            fg=COLORS["error"],
            font=font(10, "bold"),
            anchor=tk.W,
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._banner_close_btn = tk.Button(
            banner_head,
            text="×",
            command=self._hide_error_banner,
            bg=COLORS["error_bg"],
            fg=COLORS["error"],
            activebackground=COLORS["cut_bg"],
            activeforeground=COLORS["error"],
            font=font(10, "bold"),
            borderwidth=0,
            highlightthickness=0,
            cursor="hand2",
            padx=4,
            pady=0,
        )
        self._banner_close_btn.pack(side=tk.RIGHT)
        self.restore_btn = tk.Button(
            banner_head,
            text="恢复原数据",
            command=self.restore_previous_data,
            bg=COLORS["surface"],
            fg=COLORS["accent"],
            activebackground=COLORS["accent_soft"],
            activeforeground=COLORS["accent"],
            font=font(9, "bold"),
            relief="solid",
            borderwidth=1,
            highlightthickness=0,
            cursor="hand2",
            padx=8,
            pady=1,
        )
        self.error_banner_label = tk.Label(
            self.error_banner,
            textvariable=self.error_banner_var,
            bg=COLORS["error_bg"],
            fg=COLORS["ink"],
            font=font(10),
            justify=tk.LEFT,
            anchor=tk.W,
            wraplength=360,
        )
        self.error_banner_label.pack(fill=tk.X, pady=(4, 0))
        self.error_banner.bind(
            "<Configure>",
            lambda event: self.error_banner_label.configure(wraplength=max(event.width - 24, 160)),
        )
        
        # 底部按钮和统计信息先 pack（side=BOTTOM），窗口偏矮时由检查列表收缩，按钮不被挤掉
        # 窗口较窄时两个按钮上下排列（主按钮在上），不会被挤掉
        btn_frame = WrappingButtonRow(right_frame, align="right", gap=8)
        btn_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=(4, 0))
        btn_frame.add("导出检查报告", self._export_issues)
        self.confirm_btn = btn_frame.add("确认无误，进入下一步", self._confirm_points, style="Accent.TButton")

        # 统计信息（大地坐标时一行放不下，按宽度自动换行）
        stats_frame = ttk.Frame(right_frame)
        stats_frame.pack(side=tk.BOTTOM, fill=tk.X, pady=8)
        self.stats_var = tk.StringVar(value="等待导入数据...")
        stats_label = ttk.Label(stats_frame, textvariable=self.stats_var, style="Title.TLabel", justify=tk.LEFT)
        stats_label.pack(anchor=tk.W, fill=tk.X)
        # 换行宽度要扣掉标签内边距，否则请求宽度总比实际宽几像素
        stats_label.bind("<Configure>", lambda event: stats_label.configure(wraplength=max(event.width - 6, 40)))

        # 检查结果列表
        self._issues_box = issues_box = fixed_request_box(right_frame, width=260, height=240)
        issues_box.pack(fill=tk.BOTH, expand=True)
        self.tree_issues = ttk.Treeview(issues_box, columns=('type', 'detail'), show='headings', height=20)
        self.tree_issues.heading('type', text='检查项')
        self.tree_issues.heading('detail', text='详情')
        self.tree_issues.column('type', width=120)
        self.tree_issues.column('detail', width=300)
        self.tree_issues.pack(fill=tk.BOTH, expand=True)

    def _browse_file(self):
        if self._closing or self._importing or self._import_state == "loading":
            messagebox.showwarning("正在导入", "当前文件正在导入中，请等待导入完成后再选择新文件。")
            return
        filepath = filedialog.askopenfilename(
            title="选择测量数据文件",
            filetypes=[("所有支持格式", "*.xlsx *.xls *.csv *.txt *.dat *.dxf *.las"),
                      ("Excel文件", "*.xlsx *.xls"),
                      ("CSV文件", "*.csv"),
                      ("文本文件", "*.txt *.dat"),
                      ("地形图（高程点、等高线）", "*.dxf"),
                      ("LAS 点云", "*.las")]
        )
        if filepath:
            self._set_file_var(filepath)
            self._import_file()  # 选好文件直接导入，省去再点一次“导入”

    def _import_file(self):
        if self._closing or self._importing:
            return
        filepath = self.file_var.get().strip()
        if not filepath:
            messagebox.showwarning("提示", "请先选择文件")
            return
        suffix = os.path.splitext(filepath)[1].lower()
        if suffix in (".dxf", ".las"):
            self._import_terrain(filepath, suffix)
            return

        # 递增代数令牌，屏蔽任何乱序过期异步回调；加载中锁定“进入下一步”与列映射按钮
        self._import_generation += 1
        gen = self._import_generation
        self._importing = True
        self._import_state = "loading"
        self._pending_source = filepath
        self._last_error = None
        self.import_btn.config(state='disabled', text="导入中...")
        self._sync_action_states()
        if self.progress_bar is None:
            self.progress_bar = ttk.Progressbar(self.file_frame, mode='indeterminate', length=120)
            self.progress_bar.pack(side=tk.LEFT, padx=5)
        self.progress_bar.start(10)

        import_queue = self._import_queue

        def import_worker():
            # 后台线程严禁直接调用任何 Tk API（避免 Python 3.13/Linux 下 main loop 异常丢回调），
            # 仅投递纯 Python 元组到线程安全队列，由主线程 _poll_import_queue 排空并分发。
            try:
                points, issues, raw_df = DataImporter.import_file(filepath)
                import_queue.put(("ok", gen, filepath, points, issues, raw_df))
            except Exception as error:
                import_queue.put(("err", gen, filepath, str(error)))

        self._import_thread = threading.Thread(target=import_worker, daemon=True)
        self._import_thread.start()
        self._schedule_import_poll()

    def _import_terrain(self, filepath: Union[str, os.PathLike], suffix: str):
        """地形图 DXF 或 LAS 点云：先读取、选择选项，再取点。"""
        filepath = _normalize_source(filepath) or ""
        self._import_generation += 1
        gen = self._import_generation
        prev_file = _normalize_source(self.loaded_source) if self._is_file_source(self.loaded_source) else ""
        try:
            if suffix == ".dxf":
                data = terrain_import.scan_dxf_terrain(filepath)
                if not data:
                    raise ValueError("DXF 中没有找到高程点、高程注记或带标高的等高线")
                options = self.ask_dxf_options(self, data)
            else:
                data = terrain_import.read_las(filepath)
                options = self.ask_las_options(self, data)
        except Exception as error:
            self._on_import_error(str(error), gen=gen, source_path=filepath)
            return
        if options is None:
            # 用户取消选项对话框：属正常取消，保留原数据且不进入 error 态
            self._set_file_var(prev_file)
            self._sync_action_states()
            self._update_issues(self._last_issues)
            self._update_stats()
            return
        try:
            if suffix == ".dxf":
                built = terrain_import.build_terrain_points(data, *options)
                points = built.points
            else:
                built = None
                self.config(cursor="watch")
                self.update_idletasks()
                points = terrain_import.cloud_points(data, *options)
        except Exception as error:
            self._on_import_error(str(error), gen=gen, source_path=filepath)
            return
        finally:
            try:
                self.config(cursor="")
            except tk.TclError:
                pass
        issues = DataValidator.validate_points(points)
        self._on_import_complete(
            points, issues, terrain_import.points_frame(points), quiet=True, gen=gen, source_path=filepath
        )
        if self._import_state == "error":
            return
        message = f"导入完成，共 {len(points)} 个测量点"
        if built is None and len(options) > 3 and options[1] == terrain_import.THIN_ADAPTIVE:
            message += (f"\n\n保精度抽稀：保留点云中 {len(points) / max(data.count, 1):.2%} 的点，"
                        f"每个原始点到三角网的高差不超过 {options[3]:g} m")
        if built is not None and built.conflicts:
            message += f"\n\n有 {built.conflicts} 处平面位置重合但高程不同的点，只保留了先读到的一个（高程点优先）。"
        if built is not None and built.flat_ratio > 0.05:
            message += (f"\n\n有 {built.flat_triangles} 个三角形（{built.flat_ratio:.0%}）三个顶点在同一条等高线上，"
                        "这些“平三角形”多出现在山顶、沟底，会低估起伏。建议同时选用高程点或高程注记。")
            messagebox.showwarning("导入完成，请注意", message)
        else:
            messagebox.showinfo("成功", message)

    def _on_import_complete(self, points, issues, raw_df, quiet: bool = False, *,
                            gen: Optional[int] = None,
                            source_path: Optional[Union[str, os.PathLike]] = None):
        """导入完成，回主线程更新 UI"""
        if gen is not None and gen != self._import_generation:
            return
        if self._closing:
            self._importing = False
            return
        resolved_source = (
            _normalize_source(source_path)
            or _normalize_source(self._pending_source)
            or self.file_var.get().strip()
            or _normalize_source(self.loaded_source)
            or "导入数据"
        )
        # 新文件解析出 0 个有效点时按导入失败处理：绝不清空已加载的旧工程/原数据
        if not points:
            fmt_errs = list((issues or {}).get("format_errors") or [])
            detail = "；".join(fmt_errs[:2]) if fmt_errs else "未解析出任何有效测点（请检查必需列 X / Y / 高程）"
            self._on_import_error(detail, gen=gen, source_path=resolved_source)
            return

        self._importing = False
        if self.progress_bar is not None:
            self.progress_bar.stop()
            self.progress_bar.pack_forget()
        self.import_btn.config(state='normal', text="导入")

        # 若当前是已确认工程，先完整克隆快照再进入候选未确认态，防止未确认预览编辑污染原工程
        if not self._candidate_unconfirmed and self.points:
            self._committed_backup = self._snapshot_current_data()

        self.points = points
        self.raw_df = raw_df
        self.loaded_source = resolved_source
        self._pending_source = None
        self._last_error = None
        self._import_state = "loaded"
        self._candidate_unconfirmed = True
        cloned = _clone_issues(issues)
        self._import_skipped_issues = {
            "format_errors": list(cloned["format_errors"]),
            "missing_values": list(cloned["missing_values"]),
        }
        self._last_issues = cloned
        # 强制将路径输入框同步为本次实际落地的来源路径，防止在途篡改残留不一致路径
        self._set_file_var(self.loaded_source if self._is_file_source(self.loaded_source) else "")
        self._sync_action_states()
        self._update_mapping_display()
        self._update_preview()
        self._update_issues(cloned)
        self._update_stats()
        if not quiet:
            src_name = self._display_source(self.loaded_source)
            self.notify(f"导入完成（{src_name}），共 {len(self.points)} 个测量点 - 核对检查结果后点“确认无误，进入下一步”")

    def _show_error_banner(self, title: str, detail: str, *, show_restore: bool = False) -> None:
        self.error_banner_title_var.set(f"⚠ {title}")
        self.error_banner_var.set(detail)
        if show_restore:
            if self._banner_close_btn.winfo_manager():
                self._banner_close_btn.pack_forget()
            if not self.restore_btn.winfo_manager():
                self.restore_btn.pack(side=tk.RIGHT, padx=(6, 0))
        else:
            if self.restore_btn.winfo_manager():
                self.restore_btn.pack_forget()
            if not self._banner_close_btn.winfo_manager():
                self._banner_close_btn.pack(side=tk.RIGHT)
        if not self.error_banner.winfo_manager():
            self.error_banner.pack(side=tk.TOP, fill=tk.X, pady=(0, 8), before=self._issues_box)

    def _hide_error_banner(self) -> None:
        if self.restore_btn.winfo_manager():
            self.restore_btn.pack_forget()
        if self.error_banner.winfo_manager():
            self.error_banner.pack_forget()
        self.error_banner_title_var.set("")
        self.error_banner_var.set("")

    def restore_previous_data(self) -> bool:
        """恢复原数据：
        1. 导入失败态或输入框路径已修改未导入时，还原路径并退出阻断态，切回当前有效数据；
        2. 处于未确认候选预览态且存在已确认工程备份时，放弃候选预览并完整恢复已确认原工程。
        """
        if self._importing or self._import_state == "loading":
            return False
        if self._import_state == "error" or self.has_unimported_path_change():
            if not self.points:
                return False
            self._set_file_var(self.loaded_source if self._is_file_source(self.loaded_source) else "")
            self._pending_source = None
            self._last_error = None
            self._import_state = "loaded"
            self._sync_action_states()
            self._update_issues(self._last_issues)
            self._update_stats()
            src_name = self._display_source(self.loaded_source) or "原数据"
            self.notify(f"已恢复原数据（来源：{src_name}，共 {len(self.points)} 个测量点）")
            return True

        if self._candidate_unconfirmed and self._committed_backup is not None:
            backup = self._committed_backup
            self.points = _clone_points(backup["points"])
            self.raw_df = backup["raw_df"].copy() if backup["raw_df"] is not None else None
            self.column_mapping = dict(backup["column_mapping"])
            self.loaded_source = backup["loaded_source"]
            self._last_issues = _clone_issues(backup["last_issues"])
            self._import_skipped_issues = {
                "format_errors": list(backup["skipped_issues"].get("format_errors") or []),
                "missing_values": list(backup["skipped_issues"].get("missing_values") or []),
            }
            self._pending_source = None
            self._last_error = None
            self._candidate_unconfirmed = False
            self._import_state = "loaded" if self.points else "idle"
            self._set_file_var(self.loaded_source if self._is_file_source(self.loaded_source) else "")
            self._sync_action_states()
            self._update_mapping_display(self.column_mapping if self.raw_df is not None else None)
            self._update_preview()
            self._update_issues(self._last_issues)
            self._update_stats()
            src_name = self._display_source(self.loaded_source) or "原工程数据"
            self.notify(f"已放弃未确认预览并恢复原工程数据（来源：{src_name}，共 {len(self.points)} 个测量点）")
            return True

        return False

    def _on_import_error(self, error_msg, *, gen: Optional[int] = None,
                         source_path: Optional[Union[str, os.PathLike]] = None):
        """导入失败，回主线程显示内联错误横幅、保全原数据并锁定进入下一步"""
        if gen is not None and gen != self._import_generation:
            return
        self._importing = False
        if self._closing:
            return
        if self.progress_bar is not None:
            self.progress_bar.stop()
            self.progress_bar.pack_forget()
        self.import_btn.config(state='normal', text="导入")

        failed_src = (
            _normalize_source(source_path)
            or _normalize_source(self._pending_source)
            or self.file_var.get().strip()
            or "目标文件"
        )
        failed_label = self._display_source(failed_src)
        self._pending_source = failed_src
        self._last_error = str(error_msg)
        self._import_state = "error"
        # 绝不清空 self.points / self.raw_df / self.column_mapping / self.loaded_source / self._last_issues
        self._sync_action_states()

        self.tree_issues.delete(*self.tree_issues.get_children())
        self.tree_issues.insert('', 'end', values=('导入错误', f"{failed_label}: {error_msg}"), tags=('err',))
        if self.points:
            loaded_label = self._display_source(self.loaded_source) or "原数据"
            self._show_error_banner(
                "导入失败 — 已保全原数据",
                f"文件「{failed_label}」导入失败：{error_msg}\n"
                f"已保全原数据（真实来源：{loaded_label}，共 {len(self.points)} 点），"
                f"已暂停进入下一步；请重新导入有效文件或点击“恢复原数据”。",
                show_restore=True,
            )
            self.tree_issues.insert(
                '', 'end',
                values=('原数据已保全', f"当前仍为 {loaded_label}（共 {len(self.points)} 点），点击“恢复原数据”可继续使用"),
                tags=('warn',),
            )
            self.stats_var.set(
                f"导入失败（{failed_label}）  |  已保全原数据（来源: {loaded_label}，{len(self.points)} 点）"
            )
        else:
            self._show_error_banner("数据导入失败", f"文件「{failed_label}」导入失败：{error_msg}", show_restore=False)
            self.stats_var.set("导入失败 — 请检查文件格式与必需列（X / Y / 高程）")
        self.tree_issues.tag_configure('err', foreground=COLORS['error'], background=COLORS['error_bg'])
        self.tree_issues.tag_configure('warn', foreground=COLORS['zero'])
        self.notify(f"导入失败（{failed_label}）：{error_msg}")
        messagebox.showerror("错误", f"导入失败: {error_msg}")
            
    def _update_mapping_display(self, mapping: Optional[dict] = None):
        """显示列映射；不传 mapping 时重新自动识别。"""
        self._destroy_mapping_editor()
        self.tree_map.delete(*self.tree_map.get_children())
        if self.raw_df is None:
            self.column_mapping = {}
            self.mapping_summary_var.set("已载入工程测点" if self.points else "尚未导入数据")
            return
        if mapping is None:
            mapping = DataImporter.complete_column_mapping(
                self.raw_df, DataValidator.auto_detect_columns(self.raw_df)
            )
        self.column_mapping = dict(mapping)
        for target, label in MAPPING_TARGETS:
            source = self.column_mapping.get(target)
            self.tree_map.insert('', 'end', iid=target, values=(label, NOT_USED if source is None else str(source)))
        names = {"id": "点号", "x": "X", "y": "Y", "z": "高程", "design_z": "设计高程"}
        parts = [f"{names[key]}←{self.column_mapping[key]}" for key in names if key in self.column_mapping]
        missing = [names[key] for key in ("x", "y", "z") if key not in self.column_mapping]
        summary = "，".join(parts)
        if missing:
            summary += f"（未识别：{'、'.join(missing)}）"
            self.set_mapping_expanded(True)
        self.mapping_summary_var.set(summary or "未识别到任何列")

    def set_mapping_expanded(self, expanded: bool) -> None:
        if expanded:
            self.mapping_body.pack(fill=tk.X, pady=(6, 0))
        else:
            self._destroy_mapping_editor()
            self.mapping_body.pack_forget()
        self.mapping_toggle.config(text="收起" if expanded else "展开")

    def _toggle_mapping(self):
        self.set_mapping_expanded(not self.mapping_body.winfo_manager())

    def _auto_detect_mapping(self):
        if not self._guard_mutable("重置列映射"):
            return
        self._update_mapping_display()

    def _destroy_mapping_editor(self):
        if self._mapping_editor is not None:
            try:
                self._mapping_editor.destroy()
            except tk.TclError:
                pass
            self._mapping_editor = None

    def _on_mapping_double_click(self, event):
        """双击“源列名”弹出下拉框，从原始表格的列中选择。"""
        if self.raw_df is None or not self._guard_mutable("修改列映射"):
            return
        target = self.tree_map.identify_row(event.y)
        if not target or self.tree_map.identify_column(event.x) != "#2":
            return
        bbox = self.tree_map.bbox(target, "source")
        if not bbox:
            return
        self._destroy_mapping_editor()
        columns = list(self.raw_df.columns)
        labels = [NOT_USED] + [str(column) for column in columns]
        editor = ttk.Combobox(self.tree_map, values=labels, state="readonly")
        x, y, width, height = bbox
        editor.place(x=x, y=y, width=width, height=height)
        current = self.column_mapping.get(target)
        editor.set(NOT_USED if current is None else str(current))
        editor.focus()
        self._mapping_editor = editor

        def commit(_event=None):
            if self._mapping_editor is not editor:
                return
            index = labels.index(editor.get()) if editor.get() in labels else 0
            self.set_mapping_source(target, None if index == 0 else columns[index - 1])

        editor.bind("<<ComboboxSelected>>", commit)
        editor.bind("<FocusOut>", lambda _event: self._destroy_mapping_editor())
        editor.bind("<Escape>", lambda _event: self._destroy_mapping_editor())

    def set_mapping_source(self, target: str, source) -> None:
        """设置某个目标字段对应的源列（None 表示不使用），随后需点“应用映射”。"""
        mapping = dict(self.column_mapping)
        if source is None:
            mapping.pop(target, None)
        else:
            mapping[target] = source
        self._update_mapping_display(mapping)

    def _apply_mapping(self):
        """应用当前映射重新解析数据"""
        if not self._guard_mutable("应用列映射"):
            return
        if self.raw_df is None:
            return
        mapping = dict(self.column_mapping)
        missing = [label for target, label in MAPPING_TARGETS if target in ("x", "y", "z") and target not in mapping]
        if missing:
            messagebox.showwarning("提示", "请先为以下字段选择源列：" + "、".join(missing))
            return
        chosen = [mapping[target] for target in ("x", "y", "z")]
        if len(set(chosen)) < 3:
            messagebox.showwarning("提示", "X、Y、实测高程不能选同一列")
            return

        try:
            new_points, format_errors = DataImporter.points_from_dataframe(self.raw_df, mapping)
        except Exception as error:
            messagebox.showerror("错误", f"应用映射失败: {error}")
            return
        # 若此前是已确认工程，先保存原快照再进入候选未确认态，未点确认前绝不覆盖已确认工程
        if not self._candidate_unconfirmed and self.points:
            self._committed_backup = self._snapshot_current_data()
        self.points = new_points
        issues = DataValidator.validate_points(self.points) if self.points else _empty_issues()
        issues["format_errors"].extend(format_errors)
        # 重读整张原始表后，按新解析结果刷新跳行记录（改对列映射后旧格式错误自然消除）
        cloned = _clone_issues(issues)
        self._import_skipped_issues = {
            "format_errors": list(format_errors),
            "missing_values": list(cloned["missing_values"]),
        }
        self._last_issues = cloned
        if self.loaded_source is None:
            self.loaded_source = self.file_var.get().strip() or "表格数据"
        self._import_state = "loaded" if self.points else "idle"
        self._candidate_unconfirmed = True
        self._sync_action_states()
        self._update_preview()
        self._update_issues(cloned)
        self._update_stats()
        self.notify(f"映射应用完成，共 {len(self.points)} 个有效点（待确认进入下一步）")

    def load_points(self, points: List[SurveyPoint],
                    source: Optional[Union[str, os.PathLike]] = None) -> None:
        """直接载入测点（打开工程或脚本加载时使用），递增代数令牌屏蔽在途旧异步导入并同步路径栏。"""
        self._import_generation += 1
        self._importing = False
        self._pending_source = None
        self._last_error = None
        if self.progress_bar is not None:
            try:
                self.progress_bar.stop()
                self.progress_bar.pack_forget()
            except tk.TclError:
                pass
        try:
            self.import_btn.config(state='normal', text="导入")
        except tk.TclError:
            pass

        self.points = _clone_points(points)
        self.raw_df = None
        norm_source = _normalize_source(source)
        self.loaded_source = norm_source if norm_source is not None else ("工程测点" if points else None)
        self._import_state = "loaded" if points else "idle"
        self._candidate_unconfirmed = False
        self._import_skipped_issues = {"format_errors": [], "missing_values": []}
        self._set_file_var(self.loaded_source if self._is_file_source(self.loaded_source) else "")
        self._update_mapping_display()
        self._update_preview()
        issues = DataValidator.validate_points(self.points) if self.points else _empty_issues()
        self._last_issues = _clone_issues(issues)
        self._committed_backup = self._snapshot_current_data()
        self._sync_action_states()
        self._update_issues(self._last_issues)
        self._update_stats()

    def _update_preview(self):
        """刷新测点表。"""
        self._destroy_edit_entry()
        self.tree_preview.delete(*self.tree_preview.get_children())
        if self.points:
            cols = ['点号', 'X坐标', 'Y坐标', '实测高程']
            if any(pt.has_design_z for pt in self.points):
                cols.append('设计高程')
            self.tree_preview['columns'] = cols
            for c in cols:
                self.tree_preview.heading(c, text=c)
                self.tree_preview.column(c, width=100, anchor='center')

            preview_count = min(PREVIEW_LIMIT, len(self.points))
            for index, pt in enumerate(self.points[:preview_count]):
                values = [pt.id, f"{pt.x:.3f}", f"{pt.y:.3f}", f"{pt.z:.3f}"]
                if '设计高程' in cols:
                    values.append(f"{pt.design_z:.3f}" if pt.has_design_z else "")
                self.tree_preview.insert('', 'end', iid=str(index), values=values)

            if len(self.points) > preview_count:
                placeholder = ['...', f'（共 {len(self.points)} 行，仅显示前 {preview_count} 行，可用定位点号）', '', '']
                if '设计高程' in cols:
                    placeholder.append('')
                self.tree_preview.insert('', 'end', iid="info", values=placeholder, tags=('info',))
                self.tree_preview.tag_configure('info', foreground=COLORS['dim'])

    def _refresh_after_edit(self, kind: str = "edit", dx: float = 0.0, dy: float = 0.0, dz: float = 0.0):
        if self.loaded_source is None and self.points:
            self.loaded_source = "手工录入"
        issues = DataValidator.validate_points(self.points) if self.points else _empty_issues()
        # 持久合并导入读取阶段跳过的格式/缺失异常：编辑其他有效点绝不掩盖原跳行提示
        for key in ("format_errors", "missing_values"):
            merged = list(self._import_skipped_issues.get(key) or [])
            for item in issues.get(key) or []:
                if item not in merged:
                    merged.append(item)
            issues[key] = merged
        self._last_issues = _clone_issues(issues)
        if not self._candidate_unconfirmed:
            self._committed_backup = self._snapshot_current_data()
        self._update_preview()
        self._update_issues(self._last_issues)
        self._update_stats()
        # 候选未确认态下的编辑严格隔离在导入页，绝不同步覆盖已确认工程的测点/边界/孔/算量结果
        if self.on_points_mutated and not self._candidate_unconfirmed:
            self.on_points_mutated(kind, dx, dy, dz)

    def add_survey_point(self, point: SurveyPoint) -> SurveyPoint:
        self._require_mutable_state("添加测点")
        append_survey_point(self.points, point)
        self._refresh_after_edit("edit")
        return point

    def delete_survey_point_at(self, index: int) -> SurveyPoint:
        self._require_mutable_state("删除测点")
        removed = remove_survey_point_at(self.points, index)
        self._refresh_after_edit("edit")
        return removed

    def update_survey_point_at(self, index: int, **changes) -> SurveyPoint:
        self._require_mutable_state("修改测点")
        updated = mutate_survey_point(self.points, index, **changes)
        self._refresh_after_edit("edit")
        return updated

    def apply_coordinate_offset(self, dx: float, dy: float, dz: float) -> None:
        self._require_mutable_state("平移坐标")
        if not self.points:
            raise ValueError("没有可平移的测量点")
        offset_survey_data(self.points, dx, dy, dz)
        self._refresh_after_edit("offset", dx, dy, dz)

    def _destroy_edit_entry(self):
        if self._edit_entry is not None:
            try:
                self._edit_entry.destroy()
            except tk.TclError:
                pass
            self._edit_entry = None

    def _on_preview_double_click(self, event):
        if not self._guard_mutable("编辑测点"):
            return
        if self.tree_preview.identify("region", event.x, event.y) != "cell":
            return
        item = self.tree_preview.identify_row(event.y)
        column = self.tree_preview.identify_column(event.x)
        if not item or item == "info" or "info" in self.tree_preview.item(item, "tags"):
            return
        bbox = self.tree_preview.bbox(item, column)
        if not bbox:
            return
        col_index = int(column.replace("#", "")) - 1
        columns = list(self.tree_preview["columns"])
        if col_index < 0 or col_index >= len(columns):
            return
        field = columns[col_index]
        self._destroy_edit_entry()
        x, y, width, height = bbox
        entry = ttk.Entry(self.tree_preview)
        entry.place(x=x, y=y, width=width, height=height)
        entry.insert(0, self.tree_preview.set(item, field))
        entry.select_range(0, tk.END)
        entry.focus()
        self._edit_entry = entry

        def commit(_event=None):
            if self._edit_entry is not entry:
                return
            text = entry.get().strip()
            self._destroy_edit_entry()
            try:
                self._commit_cell_edit(int(item), field, text)
            except (ValueError, IndexError, RuntimeError) as error:
                messagebox.showerror("错误", str(error))

        def cancel(_event=None):
            self._destroy_edit_entry()

        entry.bind("<Return>", commit)
        entry.bind("<FocusOut>", commit)
        entry.bind("<Escape>", cancel)

    @staticmethod
    def _parse_finite_float(text: str, label: str = "数值") -> float:
        value = float(text)
        if not math.isfinite(value):
            raise ValueError(f"{label}必须是有限数字")
        return value

    def _commit_cell_edit(self, index: int, field: str, text: str):
        if field == "点号":
            self.update_survey_point_at(index, point_id=text)
        elif field == "X坐标":
            self.update_survey_point_at(index, x=self._parse_finite_float(text, "X坐标"))
        elif field == "Y坐标":
            self.update_survey_point_at(index, y=self._parse_finite_float(text, "Y坐标"))
        elif field == "实测高程":
            self.update_survey_point_at(index, z=self._parse_finite_float(text, "实测高程"))
        elif field == "设计高程":
            if text == "":
                self.update_survey_point_at(index, clear_design_z=True)
            else:
                self.update_survey_point_at(index, design_z=self._parse_finite_float(text, "设计高程"))

    def _add_point_dialog(self):
        if not self._guard_mutable("添加测点"):
            return
        if self.points:
            last = self.points[-1]
            default = SurveyPoint(id=f"P{len(self.points) + 1}", x=last.x, y=last.y, z=last.z)
        else:
            default = SurveyPoint(id="P1", x=0.0, y=0.0, z=0.0)
        dialog = tk.Toplevel(self)
        dialog.title("添加测点")
        dialog.transient(self.winfo_toplevel())
        values = {
            "点号": tk.StringVar(value=default.id),
            "X": tk.StringVar(value=str(default.x)),
            "Y": tk.StringVar(value=str(default.y)),
            "Z": tk.StringVar(value=str(default.z)),
        }
        for row, (label, var) in enumerate(values.items()):
            ttk.Label(dialog, text=label).grid(row=row, column=0, padx=8, pady=4, sticky=tk.W)
            ttk.Entry(dialog, textvariable=var, width=16).grid(row=row, column=1, padx=8, pady=4)

        def save():
            try:
                self.add_survey_point(SurveyPoint(
                    id=values["点号"].get().strip(),
                    x=self._parse_finite_float(values["X"].get(), "X坐标"),
                    y=self._parse_finite_float(values["Y"].get(), "Y坐标"),
                    z=self._parse_finite_float(values["Z"].get(), "高程"),
                ))
                dialog.destroy()
            except (ValueError, RuntimeError) as error:
                messagebox.showerror("错误", f"无法添加测点: {error}")

        ttk.Button(dialog, text="确定", command=save, style="Accent.TButton").grid(
            row=len(values), column=0, columnspan=2, pady=8
        )

    def _delete_selected(self):
        if not self._guard_mutable("删除测点"):
            return
        selection = self.tree_preview.selection()
        if not selection:
            messagebox.showwarning("提示", "请先选中要删除的测点")
            return
        indexes = sorted(
            (int(item) for item in selection if item != "info" and item.isdigit()),
            reverse=True,
        )
        if not indexes:
            return
        if not messagebox.askokcancel("确认删除", f"确定删除选中的 {len(indexes)} 个测点吗？"):
            return
        for index in indexes:
            remove_survey_point_at(self.points, index)
        self._refresh_after_edit("edit")

    def _focus_point_id(self):
        target = self.find_id_var.get().strip()
        if not target:
            return
        for index, point in enumerate(self.points):
            if point.id == target:
                iid = str(index)
                if self.tree_preview.exists(iid):
                    self.tree_preview.see(iid)
                    self.tree_preview.selection_set(iid)
                    self.tree_preview.focus(iid)
                else:
                    messagebox.showinfo(
                        "提示",
                        f"已找到点 {target}（第 {index + 1} 行）。表格只显示前 {PREVIEW_LIMIT} 行，"
                        "这个点无法在表中直接修改，可在原始文件中修改后重新导入。",
                    )
                return
        messagebox.showwarning("提示", f"没有点号 {target}")

    def _apply_offset_clicked(self):
        if not self._guard_mutable("平移坐标"):
            return
        try:
            dx = self._parse_finite_float(self.dx_var.get().strip() or "0", "ΔX")
            dy = self._parse_finite_float(self.dy_var.get().strip() or "0", "ΔY")
            dz = self._parse_finite_float(self.dz_var.get().strip() or "0", "ΔZ")
        except ValueError:
            messagebox.showerror("错误", "平移量必须是有限数字")
            return
        if not self.points:
            messagebox.showwarning("提示", "请先导入测量点")
            return
        try:
            self.apply_coordinate_offset(dx, dy, dz)
        except (ValueError, RuntimeError) as error:
            messagebox.showerror("错误", str(error))
            return
        self.notify(f"已平移 ΔX={dx}  ΔY={dy}  ΔZ={dz}")

    def swap_xy(self) -> None:
        self._require_mutable_state("互换 X/Y 坐标")
        if not self.points:
            raise ValueError("没有可互换的测量点")
        swap_survey_xy(self.points)
        self._refresh_after_edit("swap")

    def _swap_xy_clicked(self):
        if not self._guard_mutable("互换 X/Y 坐标"):
            return
        if not self.points:
            messagebox.showwarning("提示", "请先导入测量点")
            return
        self.swap_xy()
        self.notify("已交换所有测点的 X、Y 坐标")
                
    def _update_issues(self, issues: dict):
        """更新检查结果"""
        self.tree_issues.delete(*self.tree_issues.get_children())
        total = 0
        critical = 0
        for key, items in issues.items():
            if items:
                tag = 'err' if key in ('format_errors', 'missing_values') else 'warn'
                for item in items:
                    self.tree_issues.insert('', 'end', values=(ISSUE_NAMES.get(key, key), item), tags=(tag,))
                total += len(items)
                if tag == 'err':
                    critical += len(items)

        if total == 0:
            self.tree_issues.insert('', 'end', values=('✓ 通过', '未发现异常数据'), tags=('ok',))
            self._hide_error_banner()
        elif critical > 0:
            can_restore = self._candidate_unconfirmed and self._committed_backup is not None
            suffix = (
                "（当前为预览待确认态，尚未覆盖原工程；可修正重导，或点击“恢复原数据”放弃本次预览。）"
                if can_restore
                else "请核对下方检查表、修正源文件或重设列映射后重新导入。"
            )
            self._show_error_banner(
                "读取时跳过了部分记录",
                f"共检出 {total} 条数据质量问题（其中跳过/格式缺失异常 {critical} 条），{suffix}",
                show_restore=can_restore,
            )
        else:
            self._hide_error_banner()
        self.tree_issues.tag_configure('ok', foreground=COLORS['fill'])
        self.tree_issues.tag_configure('err', foreground=COLORS['error'], background=COLORS['error_bg'])
        self.tree_issues.tag_configure('warn', foreground=COLORS['zero'])
        
    def _update_stats(self):
        if self.points:
            xs = [p.x for p in self.points]
            ys = [p.y for p in self.points]
            zs = [p.z for p in self.points]
            src_name = self._display_source(self.loaded_source)
            if self._candidate_unconfirmed and self._committed_backup is not None:
                cand_tag = "（预览待确认，未覆盖原工程）"
            elif self._candidate_unconfirmed:
                cand_tag = "（待确认）"
            else:
                cand_tag = ""
            src_prefix = f"来源: {src_name}{cand_tag}  |  " if src_name else ""
            self.stats_var.set(
                f"{src_prefix}"
                f"点数: {len(self.points)}  |  "
                f"X范围: {min(xs):.2f}~{max(xs):.2f}  |  "
                f"Y范围: {min(ys):.2f}~{max(ys):.2f}  |  "
                f"高程: {min(zs):.2f}~{max(zs):.2f}"
                + (
                    f"  |  设计高程: {min(designs):.2f}~{max(designs):.2f}"
                    if (designs := [p.design_z for p in self.points if p.has_design_z])
                    else ""
                )
            )
        else:
            self.stats_var.set("无数据")
            
    def _confirm_points(self):
        if self._importing or self._import_state == "loading":
            messagebox.showwarning("正在导入", "新文件正在导入中，请等待导入完成后再进入下一步。")
            return
        if self._import_state == "error":
            failed_name = self._display_source(self._pending_source or self.file_var.get().strip()) or "目标文件"
            loaded_name = self._display_source(self.loaded_source) or "原数据"
            if self.points:
                messagebox.showwarning(
                    "导入失败，已阻止进入下一步",
                    f"文件「{failed_name}」导入失败，当前仍保留原数据（来源：{loaded_name}，共 {len(self.points)} 点）。\n\n"
                    "请重新导入有效文件，或先点击“恢复原数据”明确切回原数据后再继续。",
                )
            else:
                messagebox.showwarning("导入失败", f"文件「{failed_name}」导入失败，请先导入有效的测量数据文件。")
            return
        if self.has_unimported_path_change():
            typed_name = self._display_source(self.file_var.get().strip())
            loaded_name = self._display_source(self.loaded_source) or "原数据"
            messagebox.showwarning(
                "文件路径已修改但尚未导入",
                f"路径输入框已改为「{typed_name}」但尚未执行导入；当前表格数据仍来自「{loaded_name}」（共 {len(self.points)} 点）。\n\n"
                "请先点击“导入”载入新文件，或点击“恢复原数据”还原路径后再进入下一步。",
            )
            return
        if not self.points:
            messagebox.showwarning("提示", "没有有效数据")
            return
        # 仅在导入/解析阶段发生跳过记录（format_errors / missing_values）时显式要求用户知情确认；
        # 一般离群值与重复提示不弹窗锁死，保持正常流程顺畅。
        skipped = self._skipped_row_messages()
        if skipped:
            src_name = self._display_source(self.loaded_source) or "当前数据"
            preview = "\n".join(f"• {msg}" for msg in skipped[:8])
            if len(skipped) > 8:
                preview += f"\n• ……等共 {len(skipped)} 条异常记录"
            proceed = messagebox.askyesno(
                "读取时跳过了部分记录",
                f"「{src_name}」在读取时跳过了 {len(skipped)} 条记录：\n\n"
                f"{preview}\n\n"
                f"当前保留有效测点 {len(self.points)} 个。选择“否”可返回修正源文件或列映射后重导；\n"
                "是否明确知情并沿用剩余有效测点进入下一步？",
            )
            if not proceed:
                self.notify("已返回检查页，请修正源文件或列映射后重新导入")
                return
        self.on_points_loaded(self.points)
        if not self._importing and self._import_state not in ("loading", "error") and not self.has_unimported_path_change():
            self.mark_committed()
        
    def _export_issues(self):
        children = self.tree_issues.get_children()
        if not children:
            messagebox.showwarning("提示", "暂无检查结果可导出")
            return
        filepath = filedialog.asksaveasfilename(
            title="导出检查报告",
            defaultextension=".txt",
            filetypes=[("文本文件", "*.txt"), ("CSV文件", "*.csv")]
        )
        if filepath:
            try:
                with open(filepath, 'w', encoding='utf-8') as f:
                    f.write("数据质量检查报告\n")
                    f.write("="*50 + "\n\n")
                    for item in children:
                        vals = self.tree_issues.item(item)['values']
                        if len(vals) >= 2:
                            f.write(f"[{vals[0]}] {vals[1]}\n")
                self.notify(f"检查报告已导出：{filepath}")
            except Exception as e:
                messagebox.showerror("错误", f"导出失败: {e}")
