"""土方调配窗口：设定调配区边长，求最小运输量的调配方案，图表显示并导出 Excel。"""
import math
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Optional

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle

from core.calculator import TINEarthworkCalculator
from core.haul import (MOVE_HEADERS, ZONE_HEADERS, HaulResult, export_haul_excel, haul_rows, moves_between_zones,
                       run_haul, suggest_zone_size, summary_text)
from gui.theme import COLORS, PLOT_COLORS
from gui.view3d_window import cancel_idle_draw
from gui.widgets import (
    WrappingButtonRow,
    bind_dynamic_wraplength,
    fit_window_geometry,
    parse_finite_float,
)
import utils.plotter  # noqa: F401  导入时配置中文字体


def _safe_default_size(calculator: Optional[TINEarthworkCalculator]) -> float:
    if calculator is None:
        return 10.0
    try:
        value = float(suggest_zone_size(calculator))
        if math.isfinite(value) and value > 0:
            return value
    except Exception:
        pass
    return 10.0


def _valid_positive_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


class HaulWindow(tk.Toplevel):
    def __init__(self, parent, calculator: TINEarthworkCalculator, compact: float = 1.0, project_name: str = ""):
        super().__init__(parent)
        self._closing = False
        self._destroyed = False
        self._generation = 0
        self.calculator = calculator
        self.compact = compact
        self.project_name = project_name
        self.result: Optional[HaulResult] = None
        self._thread: Optional[threading.Thread] = None
        self._events: "queue.Queue" = queue.Queue()
        self._poll_id = None
        self.title(f"土方调配 - {project_name}" if project_name else "土方调配")
        fit_window_geometry(self, 1000, 700, min_width=600, min_height=420)
        self.configure(bg=COLORS["bg"])
        try:
            self.transient(parent.winfo_toplevel())
        except tk.TclError:
            pass
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        top = ttk.Frame(self, padding=(8, 6))
        top.pack(fill=tk.X)
        controls = ttk.Frame(top)
        controls.pack(fill=tk.X)
        ttk.Label(controls, text="调配区边长 (m)").pack(side=tk.LEFT)
        default_size = _safe_default_size(calculator)
        self.size_var = tk.StringVar(master=self, value=f"{default_size:g}")
        entry = ttk.Entry(controls, textvariable=self.size_var, width=8)
        entry.pack(side=tk.LEFT, padx=4)
        entry.bind("<Return>", lambda _e: self.compute())
        compact_text = f"{compact:g}" if _valid_positive_number(compact) else str(compact)
        ttk.Label(controls, text=f"Ks' = {compact_text}（在计算设置中修改）", style="Muted.TLabel").pack(
            side=tk.LEFT, padx=8
        )

        actions = WrappingButtonRow(top, align="left", gap=6)
        actions.pack(fill=tk.X, pady=(6, 0))
        self.compute_button = actions.add("计算调配方案", self.compute, style="Accent.TButton")
        self.export_button = actions.add("导出 Excel…", self._export, state=tk.DISABLED)

        self.summary_var = tk.StringVar(
            master=self,
            value="按方格划分调配区，区内先平衡，余缺部分按运输量（方量×运距）最小调配",
        )
        summary_label = ttk.Label(self, textvariable=self.summary_var, wraplength=960,
                                  justify=tk.LEFT, padding=(8, 0, 8, 6))
        summary_label.pack(fill=tk.X)
        bind_dynamic_wraplength(self, summary_label, padding=20)

        pane = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))
        self.figure = Figure(figsize=(6, 5), dpi=100, constrained_layout=True)
        self.ax = self.figure.add_subplot(111)
        plot = ttk.Frame(pane)
        self.canvas = FigureCanvasTkAgg(self.figure, master=plot)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        pane.add(plot, weight=3)
        tabs = ttk.Notebook(pane)
        pane.add(tabs, weight=2)
        self.move_tree = self._tree(tabs, MOVE_HEADERS, "调配方案")
        self.zone_tree = self._tree(tabs, ZONE_HEADERS, "调配区")
        self.compute()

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

    def _tree(self, tabs, headers, title):
        frame = ttk.Frame(tabs)
        tabs.add(frame, text=title)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        tree = ttk.Treeview(frame, columns=list(range(len(headers))), show="headings")
        for index, text in enumerate(headers):
            tree.heading(index, text=text)
            tree.column(index, width=90, anchor=tk.CENTER)
        vscroll = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=tree.yview)
        hscroll = ttk.Scrollbar(frame, orient=tk.HORIZONTAL, command=tree.xview)
        tree.configure(yscrollcommand=vscroll.set, xscrollcommand=hscroll.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vscroll.grid(row=0, column=1, sticky="ns")
        hscroll.grid(row=1, column=0, sticky="ew")
        return tree

    def compute(self):
        """在后台求调配方案（测点多时线性规划和切分要几秒），完成后刷新表格和图。"""
        if not self._widget_alive() or self._thread is not None:
            return
        try:
            size = parse_finite_float(self.size_var.get(), "调配区边长", positive=True)
        except ValueError as error:
            messagebox.showerror("土方调配", str(error), parent=self)
            return
        if not _valid_positive_number(self.compact):
            messagebox.showerror("土方调配", "最终可松性系数 Ks' 必须大于 0", parent=self)
            return
        if self.calculator is None or not getattr(self.calculator, "triangles", None):
            self.summary_var.set(summary_text(self.result) + "（均为自然方）" if self.result else "调配方案未算出")
            messagebox.showerror("土方调配", "计算范围内没有三角形，无法调配", parent=self)
            return
        self._generation += 1
        gen = self._generation
        self.summary_var.set("正在计算调配方案…")
        self.compute_button.config(state=tk.DISABLED)
        events: "queue.Queue" = queue.Queue()
        self._events = events
        calculator, compact = self.calculator, float(self.compact)

        def worker():
            try:
                events.put(("done", gen, run_haul(calculator, size, compact)))
            except Exception as error:      # noqa: BLE001  交给主线程提示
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
                ev_kind, ev_gen, ev_payload = self._events.get_nowait()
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
                    except tk.TclError:
                        pass
                return
            if ev_gen != self._generation:
                continue
            kind, payload = ev_kind, ev_payload
            break
        self._thread = None
        try:
            self.compute_button.config(state=tk.NORMAL)
        except tk.TclError:
            return
        if kind == "error":
            self.summary_var.set(summary_text(self.result) + "（均为自然方）" if self.result else "调配方案未算出")
            if self._widget_alive():
                messagebox.showerror("土方调配", str(payload) or "调配失败", parent=self)
            return
        self.result = payload
        self.summary_var.set(summary_text(self.result) + "（均为自然方）")
        zones, moves = haul_rows(self.result)
        for tree, rows in ((self.move_tree, moves), (self.zone_tree, zones)):
            tree.delete(*tree.get_children())
            for row in rows:
                tree.insert("", tk.END, values=row)
        self.export_button.config(state=tk.NORMAL)
        self._draw()

    def _draw(self):
        if not self._widget_alive():
            return
        ax = self.ax
        ax.clear()
        result = self.result
        if result is None or not result.zones:
            ax.text(0.5, 0.5, "无挖填方，无需调配" if result is not None else "暂无调配结果",
                    transform=ax.transAxes, ha="center", va="center", color=COLORS["dim"])
            ax.set_axis_off()
            try:
                self.canvas.draw_idle()
            except tk.TclError:
                pass
            return
        ax.set_axis_on()
        compact = result.compact if _valid_positive_number(result.compact) else 1.0
        drawn_zones = 0
        for zone in result.zones:
            x0, y0, x1, y1 = zone.bounds
            if not all(math.isfinite(v) for v in (x0, y0, x1, y1, zone.cut, zone.fill)):
                continue
            net = zone.cut - zone.fill / compact
            if not math.isfinite(net):
                continue
            color = PLOT_COLORS["cut"] if net > 0 else PLOT_COLORS["fill"]
            ax.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, facecolor=color, alpha=0.25,
                                   edgecolor=PLOT_COLORS["tin"], linewidth=0.6))
            ax.text((x0 + x1) / 2, (y0 + y1) / 2, f"{zone.name}\n{net:+.0f}", ha="center", va="center", fontsize=7)
            drawn_zones += 1
        if drawn_zones == 0:
            ax.text(0.5, 0.5, "暂无可显示的调配区数据", transform=ax.transAxes,
                    ha="center", va="center", color=COLORS["dim"])
            ax.set_axis_off()
            try:
                self.canvas.draw_idle()
            except tk.TclError:
                pass
            return
        arrows = moves_between_zones(result)
        largest = max((volume for _, _, volume in arrows if math.isfinite(volume)), default=0.0)
        scale = largest if largest > 0 else 1.0
        for start, end, volume in arrows:
            if start is None or end is None or not math.isfinite(volume):
                continue
            if not (all(math.isfinite(v) for v in start) and all(math.isfinite(v) for v in end)):
                continue
            ax.annotate("", xy=end, xytext=start,
                        arrowprops=dict(arrowstyle="-|>", color=PLOT_COLORS["zero"],
                                        linewidth=0.8 + 3.2 * volume / scale, alpha=0.85))
        ax.autoscale_view()
        ax.set_aspect("equal", adjustable="datalim")
        ax.set_title("调配区净方量（+ 余、− 缺，自然方 m³）与调运方向", fontsize=10)
        ax.ticklabel_format(useOffset=False, style="plain")
        try:
            self.canvas.draw_idle()
        except tk.TclError:
            pass

    def _export(self):
        if not self._widget_alive() or self.result is None:
            return
        initialfile = f"{self.project_name}_土方调配.xlsx" if self.project_name else "土方调配.xlsx"
        path = filedialog.asksaveasfilename(parent=self, title="导出土方调配", defaultextension=".xlsx",
                                            filetypes=[("Excel 文件", "*.xlsx")], initialfile=initialfile)
        if not path or not self._widget_alive():
            return
        try:
            export_haul_excel(self.result, path, self.project_name)
        except Exception as error:
            if self._widget_alive():
                messagebox.showerror("导出失败", str(error), parent=self)
            return
        if self._widget_alive():
            messagebox.showinfo("导出完成", f"已保存：{path}", parent=self)

    def shutdown(self):
        if self._closing:
            return
        self._closing = True
        self._generation += 1
        self._cancel_poll()
        thread = self._thread
        self._thread = None
        if thread is not None and thread is not threading.current_thread() and thread.is_alive():
            thread.join(timeout=1.5)
        self._events = queue.Queue()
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
