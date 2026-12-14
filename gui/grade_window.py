"""设计面费用优化窗口：输入单价和坡度范围，后台求总费用最小的斜面，与挖填平衡水平面、最小二乘斜面对照，
可把选中的方案填回计算设置。"""
import math
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable, Optional

from core.balance import SoilFactors
from core.calculator import TINEarthworkCalculator
import core.grade_opt as _grade_opt
from core.grade_opt import HEADERS, CostRates, GradeResult, optimize_grade, summary_text
from core.haul import suggest_zone_size
from core.surface import PlaneDesign
from gui.theme import COLORS
from gui.widgets import (
    WrappingButtonRow,
    bind_dynamic_wraplength,
    fit_window_geometry,
    parse_finite_float,
)

RATE_FIELDS = [("cut", "挖方 元/m³"), ("fill", "填方 元/m³"), ("haul", "运输 元/(m³·km)"),
               ("waste", "余土外运 元/m³"), ("borrow", "借土 元/m³")]
_SLOPE_LABELS = {"x_low": "X 坡度下限", "x_high": "X 坡度上限", "y_low": "Y 坡度下限", "y_high": "Y 坡度上限"}


class _OptimizationCancelled(Exception):
    """窗口关闭时通过进度回调协作中止耗时优化。"""


def _parse_finite_float(raw: str, label: str) -> float:
    return parse_finite_float(raw, label)


def _safe_default_zone(calculator: Optional[TINEarthworkCalculator]) -> float:
    if calculator is None:
        return 10.0
    try:
        value = float(suggest_zone_size(calculator))
        if math.isfinite(value) and value > 0:
            return value
    except Exception:
        pass
    return 10.0


class GradeWindow(tk.Toplevel):
    def __init__(self, parent, calculator: TINEarthworkCalculator, factors: SoilFactors,
                 on_apply: Callable[[PlaneDesign], None], project_name: str = ""):
        super().__init__(parent)
        self._closing = False
        self._destroyed = False
        self._generation = 0
        self._cancel_event = threading.Event()
        self.calculator = calculator
        self.factors = factors
        self.on_apply = on_apply
        self.result: Optional[GradeResult] = None
        self._thread: Optional[threading.Thread] = None
        self._events: "queue.Queue" = queue.Queue()
        self._poll_id = None
        self.title(f"设计面费用优化 - {project_name}" if project_name else "设计面费用优化")
        fit_window_geometry(self, 980, 440, min_width=560, min_height=340)
        self.configure(bg=COLORS["bg"])
        try:
            self.transient(parent.winfo_toplevel())
        except tk.TclError:
            pass
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        form = ttk.Frame(self, padding=(8, 8))
        form.pack(fill=tk.X)
        defaults = CostRates().to_dict()
        self.rate_vars = {}
        # 分行排布单价与坡度输入（每行最多 3 组），避免窄屏或 150% DPI 下右侧控件被挤出窗口
        for index, (key, label) in enumerate(RATE_FIELDS):
            row_idx, col_idx = divmod(index, 3)
            ttk.Label(form, text=label).grid(row=row_idx, column=col_idx * 2, sticky="w", pady=2)
            self.rate_vars[key] = tk.StringVar(master=self, value=f"{defaults[key]:g}")
            ttk.Entry(form, textvariable=self.rate_vars[key], width=8).grid(
                row=row_idx, column=col_idx * 2 + 1, sticky="w", padx=(4, 12), pady=2
            )

        ttk.Label(form, text="调配区边长 m").grid(row=1, column=4, sticky="w", pady=2)
        default_zone = _safe_default_zone(calculator)
        self.zone_var = tk.StringVar(master=self, value=f"{default_zone:g}")
        ttk.Entry(form, textvariable=self.zone_var, width=8).grid(
            row=1, column=5, sticky="w", padx=(4, 12), pady=2
        )

        self.range_vars = {}
        slope_row = ttk.Frame(self, padding=(8, 0, 8, 6))
        slope_row.pack(fill=tk.X)
        for index, (key, label, value) in enumerate((
            ("x_low", "X 坡度 % 从", "-2"), ("x_high", "到", "2"),
            ("y_low", "Y 坡度 % 从", "-2"), ("y_high", "到", "2"),
        )):
            ttk.Label(slope_row, text=label).grid(row=0, column=index * 2, sticky="w", pady=2)
            self.range_vars[key] = tk.StringVar(master=self, value=value)
            ttk.Entry(slope_row, textvariable=self.range_vars[key], width=7).grid(
                row=0, column=index * 2 + 1, sticky="w", padx=(4, 10), pady=2
            )

        bar = WrappingButtonRow(self, align="left", gap=6)
        bar.pack(fill=tk.X, padx=8, pady=(0, 6))
        self.compute_button = bar.add("求费用最小斜面", self.compute, style="Accent.TButton")
        self.apply_button = bar.add("采用选中方案", self.apply, state=tk.DISABLED)

        self.summary_var = tk.StringVar(
            master=self,
            value="费用 = 挖、填单价 × 方量 + 运输单价 × 场内调配运输量 + 余土外运 + 借土；"
                  "设计面的高低和坡向同时影响方量、运距和余缺",
        )
        summary_label = ttk.Label(self, textvariable=self.summary_var, wraplength=940,
                                  justify=tk.LEFT, padding=(8, 0, 8, 6))
        summary_label.pack(fill=tk.X)
        bind_dynamic_wraplength(self, summary_label, padding=20)

        frame = ttk.Frame(self, padding=(8, 0, 8, 8))
        frame.pack(fill=tk.BOTH, expand=True)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(frame, columns=list(range(len(HEADERS))), show="headings", height=4,
                                 selectmode="browse")
        for index, text in enumerate(HEADERS):
            self.tree.heading(index, text=text)
            self.tree.column(index, width=170 if index == 0 else 84, anchor=tk.W if index == 0 else tk.CENTER)
        vscroll = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=self.tree.yview)
        hscroll = ttk.Scrollbar(frame, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=vscroll.set, xscrollcommand=hscroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vscroll.grid(row=0, column=1, sticky="ns")
        hscroll.grid(row=1, column=0, sticky="ew")
        self.tree.bind("<Double-1>", lambda _e: self.apply())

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

    def _cancel_poll(self) -> None:
        if self._poll_id is not None:
            try:
                self.after_cancel(self._poll_id)
            except tk.TclError:
                pass
            self._poll_id = None

    def _schedule_poll(self) -> None:
        if not self._widget_alive() or self._poll_id is not None:
            return
        try:
            self._poll_id = self.after(20, self._poll)
        except tk.TclError:
            self._poll_id = None

    def _inputs(self):
        rate_labels = {key: label.split()[0] + "单价" for key, label in RATE_FIELDS}
        rates = CostRates(**{
            key: parse_finite_float(var.get(), rate_labels[key], non_negative=True)
            for key, var in self.rate_vars.items()
        }).validate()
        r = {key: parse_finite_float(var.get(), _SLOPE_LABELS[key]) for key, var in self.range_vars.items()}
        for name, low, high in (("X 坡度", r["x_low"], r["x_high"]), ("Y 坡度", r["y_low"], r["y_high"])):
            if low > high:
                raise ValueError(f"{name}范围无效：下限应不大于上限")
            if max(abs(low), abs(high)) > 50:
                raise ValueError(f"{name}范围超过 ±50%，请核对")
        zone = parse_finite_float(self.zone_var.get(), "调配区边长", positive=True)
        if self.factors is not None:
            self.factors.validate()
        return rates, (r["x_low"], r["x_high"]), (r["y_low"], r["y_high"]), zone

    def compute(self):
        if not self._widget_alive() or self._thread is not None:
            return
        if self.calculator is None or len(getattr(self.calculator, "points", ())) < 3:
            messagebox.showerror("设计面费用优化", "测点不足 3 个，无法优化设计面", parent=self)
            return
        try:
            rates, slope_x, slope_y, zone = self._inputs()
        except ValueError as error:
            messagebox.showerror("设计面费用优化", str(error) or "请输入有效数字", parent=self)
            return
        self._generation += 1
        gen = self._generation
        cancel_event = threading.Event()
        self._cancel_event = cancel_event
        self.compute_button.config(state=tk.DISABLED)
        self.apply_button.config(state=tk.DISABLED)
        self.summary_var.set("正在搜索（每试一个设计面都要重算方量和调配，约需十几秒到一分钟）…")
        events: "queue.Queue" = queue.Queue()
        self._events = events
        calculator, factors = self.calculator, self.factors
        total = max(int(_grade_opt.MAX_EVALUATIONS) + 3, 1)

        def on_progress(k: int) -> None:
            if cancel_event.is_set():
                raise _OptimizationCancelled()
            events.put(("progress", gen, min(k, total) * 100 // total))

        def worker():
            try:
                res = optimize_grade(
                    calculator, rates, slope_x, slope_y, zone, factors,
                    progress=on_progress,
                )
                if not cancel_event.is_set():
                    events.put(("done", gen, res))
            except _OptimizationCancelled:
                return
            except Exception as error:      # noqa: BLE001  交给主线程提示
                if not cancel_event.is_set():
                    events.put(("error", gen, error))

        self._thread = threading.Thread(target=worker, daemon=True)
        self._thread.start()
        self._schedule_poll()

    @property
    def busy(self) -> bool:
        return self._thread is not None

    def _poll(self):
        self._poll_id = None
        if not self._widget_alive():
            return
        kind = None
        payload = None
        while True:
            try:
                item = self._events.get_nowait()
            except queue.Empty:
                if self._thread is not None and self._thread.is_alive():
                    self._schedule_poll()
                    return
                if not self._events.empty():
                    continue
                if self._thread is not None:
                    self._thread = None
                    try:
                        self.compute_button.config(state=tk.NORMAL)
                        if self.result is not None and self.tree.selection():
                            self.apply_button.config(state=tk.NORMAL)
                    except tk.TclError:
                        pass
                return
            ev_kind, ev_gen, ev_payload = item
            if ev_gen != self._generation:
                continue
            if ev_kind == "progress":
                try:
                    self.summary_var.set(f"正在搜索费用最小的设计面… {ev_payload}%")
                except tk.TclError:
                    return
                continue
            kind, payload = ev_kind, ev_payload
            break
        self._thread = None
        try:
            self.compute_button.config(state=tk.NORMAL)
        except tk.TclError:
            return
        if kind == "error":
            self.summary_var.set("优化未完成")
            if self.result is not None and self.tree.selection():
                self.apply_button.config(state=tk.NORMAL)
            if self._widget_alive():
                messagebox.showerror("设计面费用优化", str(payload) or "优化失败", parent=self)
            return
        self.result = payload
        self.summary_var.set(summary_text(payload) + f"。共试算 {payload.evaluations} 个设计面")
        self.tree.delete(*self.tree.get_children())
        rows = payload.rows()
        for index, row in enumerate(rows):
            self.tree.insert("", tk.END, iid=str(index), values=row)
        if rows:
            self.tree.selection_set("0")
            self.apply_button.config(state=tk.NORMAL)

    def apply(self):
        if not self._widget_alive() or self.result is None or not self.tree.selection():
            return
        options = [self.result.best] + list(self.result.baselines)
        try:
            index = int(self.tree.selection()[0])
        except (ValueError, IndexError):
            return
        if not (0 <= index < len(options)):
            return
        if self.on_apply is not None:
            self.on_apply(options[index].plane)
        if self._widget_alive():
            self.summary_var.set(self.summary_var.get().split("。已填入")[0] + "。已填入计算设置（斜面），可点“开始计算”")

    def shutdown(self):
        if self._closing:
            return
        self._closing = True
        self._generation += 1
        self._cancel_event.set()
        self._cancel_poll()
        thread = self._thread
        self._thread = None
        if thread is not None and thread is not threading.current_thread() and thread.is_alive():
            thread.join(timeout=1.5)
        self._events = queue.Queue()
        self.on_apply = None
        self.calculator = None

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
