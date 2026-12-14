"""场地放坡窗口：设置平台与坡比，计算平台 + 边坡土方，显示坡顶线、坡脚线，求平台平衡高程，导出 DXF。"""
import math
import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable, List, Optional, Sequence, Tuple

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.collections import LineCollection, PolyCollection
from matplotlib.figure import Figure

from core.calculator import SurveyPoint
from core.slope import Platform, balance_platforms, export_slope_dxf, run_slope, suggest_spacing
from gui.theme import COLORS, PLOT_COLORS
from gui.view3d_window import cancel_idle_draw
from gui.widgets import (
    ScrollableFrame,
    WrappingButtonRow,
    bind_dynamic_wraplength,
    fit_window_geometry,
    parse_finite_float,
)
from utils.dxf_io import import_holes_from_dxf
import utils.plotter  # noqa: F401  导入时配置中文字体

XY = Tuple[float, float]


def _valid_positive_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


def _safe_default_spacing(points: Sequence[SurveyPoint], spacing: Optional[float]) -> float:
    if _valid_positive_number(spacing):
        return float(spacing)
    if points:
        try:
            suggested = float(suggest_spacing(points))
            if math.isfinite(suggested) and suggested > 0:
                return suggested
        except Exception:
            pass
    return 1.0


def _clone_platforms(platforms: Sequence[Platform]) -> List[Platform]:
    return [Platform(p.name, list(p.ring), p.elevation, p.cut_ratio, p.fill_ratio) for p in platforms]


class SlopeWindow(tk.Toplevel):
    def __init__(self, parent, points: Sequence[SurveyPoint], boundary: Sequence[XY],
                 platforms: Optional[List[Platform]] = None, spacing: Optional[float] = None,
                 compact: float = 1.0, on_change: Optional[Callable[[List[Platform], float], None]] = None,
                 project_name: str = ""):
        super().__init__(parent)
        self._closing = False
        self._destroyed = False
        self._generation = 0
        self.points = list(points or [])
        self.boundary = list(boundary or [])
        self.platforms: List[Platform] = _clone_platforms(platforms or [])
        self.compact = compact
        self.on_change = on_change
        self.result = None
        self._done: Optional[Callable] = None
        self._events: "queue.Queue" = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._poll_id = None
        self.title(f"场地放坡 - {project_name}" if project_name else "场地放坡")
        fit_window_geometry(self, 1100, 720, min_width=640, min_height=460)
        self.configure(bg=COLORS["bg"])
        try:
            self.transient(parent.winfo_toplevel())
        except tk.TclError:
            pass
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        pane = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        pane.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        left_host = ttk.Frame(pane, width=380)
        pane.add(left_host, weight=1)

        # 底部操作区固定可见，上方表单/结果区在矮屏或高 DPI 下自动纵向滚动，避免按钮被挤掉
        bottom_bar = ttk.Frame(left_host, padding=(4, 8, 4, 2))
        bottom_bar.pack(side=tk.BOTTOM, fill=tk.X)
        actions = WrappingButtonRow(bottom_bar, align="left", gap=6)
        actions.pack(fill=tk.X)
        compact_text = f"{compact:g}" if _valid_positive_number(compact) else str(compact)
        self.run_button = actions.add("计算放坡土方", self.compute, style="Accent.TButton")
        self.balance_button = actions.add(f"求平衡高程（Ks'={compact_text}）", self.balance)
        self.export_button = ttk.Button(
            bottom_bar, text="导出 DXF（平台、坡顶线、坡脚线）…", command=self._export, state=tk.DISABLED
        )
        self.export_button.pack(fill=tk.X, pady=(6, 0))

        self._left_scroll = ScrollableFrame(left_host, initial_width=360, follow_canvas_width=True)
        self._left_scroll.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        left = ttk.Frame(self._left_scroll.body, padding=(4, 2, 6, 4))
        left.pack(fill=tk.BOTH, expand=True)

        ttk.Label(left, text="设计平台", style="Title.TLabel").pack(anchor=tk.W)
        tree_wrap = ttk.Frame(left)
        tree_wrap.pack(fill=tk.X, pady=(4, 0))
        self.tree = ttk.Treeview(tree_wrap, columns=("name", "h", "cut", "fill", "n"), show="headings", height=7)
        for key, text, width in (("name", "名称", 80), ("h", "高程 (m)", 80), ("cut", "挖坡 1:m", 68),
                                 ("fill", "填坡 1:n", 68), ("n", "顶点", 48)):
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor=tk.CENTER)
        tree_scroll = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)
        self.tree.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._load_selected())

        row = WrappingButtonRow(left, align="left", gap=6)
        row.pack(fill=tk.X, pady=(6, 0))
        self._import_button = row.add("导入 DXF 平台…", self._import_dxf)
        self._boundary_button = row.add("用计算边界", self._use_boundary)
        self._delete_button = row.add("删除", self._delete)

        edit = ttk.LabelFrame(left, text="选中平台", padding=8)
        edit.pack(fill=tk.X, pady=(10, 0))
        self.vars = {key: tk.StringVar(master=self) for key in ("name", "elevation", "cut_ratio", "fill_ratio")}
        for r, (key, label) in enumerate((("name", "名称"), ("elevation", "平台高程 (m)"),
                                          ("cut_ratio", "挖方坡比 1 :"), ("fill_ratio", "填方坡比 1 :"))):
            ttk.Label(edit, text=label).grid(row=r, column=0, sticky=tk.W, pady=2)
            ttk.Entry(edit, textvariable=self.vars[key], width=12).grid(row=r, column=1, sticky=tk.W, padx=6)
        self._apply_edit_button = ttk.Button(edit, text="应用", command=self._apply_edit)
        self._apply_edit_button.grid(row=4, column=1, sticky=tk.W, pady=(4, 0))

        settings = ttk.Frame(left)
        settings.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(settings, text="取样间距 (m)").pack(side=tk.LEFT)
        default_spacing = _safe_default_spacing(self.points, spacing)
        self.spacing_var = tk.StringVar(master=self, value=f"{default_spacing:g}")
        ttk.Entry(settings, textvariable=self.spacing_var, width=8).pack(side=tk.LEFT, padx=6)
        hint_label = ttk.Label(
            left, style="Muted.TLabel", wraplength=330, justify=tk.LEFT,
            text="平台外按最近平台放坡，直到与原地面相交。取样间距越小，转角处锥面越精确、计算越慢。",
        )
        hint_label.pack(fill=tk.X, pady=(4, 0))
        bind_dynamic_wraplength(left, hint_label, padding=16, minimum=200)

        self.status_var = tk.StringVar(master=self, value="")
        status_label = ttk.Label(left, textvariable=self.status_var, wraplength=330, justify=tk.LEFT)
        status_label.pack(fill=tk.X, pady=(10, 0))
        bind_dynamic_wraplength(left, status_label, padding=16, minimum=200)

        plot_host = ttk.Frame(pane)
        pane.add(plot_host, weight=3)
        self.figure = Figure(figsize=(7, 6), dpi=100, constrained_layout=True)
        self.ax = self.figure.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.figure, master=plot_host)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        self._refresh_tree()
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

    def _set_controls_state(self, state: str) -> None:
        for button in (
            self.run_button,
            self.balance_button,
            self._import_button,
            self._boundary_button,
            self._delete_button,
            self._apply_edit_button,
        ):
            try:
                button.config(state=state)
            except tk.TclError:
                pass

    @property
    def busy(self) -> bool:
        return self._thread is not None

    # ---------------------------------------------------------------- 平台列表
    def _refresh_tree(self, select: Optional[int] = None):
        if not self._widget_alive():
            return
        self.tree.delete(*self.tree.get_children())
        for index, p in enumerate(self.platforms):
            self.tree.insert("", tk.END, iid=str(index),
                             values=(p.name, f"{p.elevation:.3f}", f"{p.cut_ratio:g}", f"{p.fill_ratio:g}", len(p.ring)))
        if select is not None and 0 <= select < len(self.platforms):
            self.tree.selection_set(str(select))
            self._load_selected()
        else:
            for var in self.vars.values():
                var.set("")

    def _selected(self) -> Optional[int]:
        if not self._widget_alive():
            return None
        selection = self.tree.selection()
        if not selection:
            return None
        try:
            index = int(selection[0])
        except ValueError:
            return None
        return index if 0 <= index < len(self.platforms) else None

    def _load_selected(self):
        index = self._selected()
        if index is None:
            return
        p = self.platforms[index]
        for key in self.vars:
            value = getattr(p, key)
            self.vars[key].set(value if key == "name" else f"{value:g}")

    def _default_elevation(self) -> float:
        zs = sorted(p.z for p in self.points if math.isfinite(p.z))
        return round(zs[len(zs) // 2], 2) if zs else 0.0

    def add_platform(self, ring: Sequence[XY], name: Optional[str] = None) -> bool:
        if not self._widget_alive():
            return False
        if len(ring) < 3:
            messagebox.showwarning("提示", "平台多边形至少需要 3 个顶点", parent=self)
            return False
        platform = Platform(name or f"平台{len(self.platforms) + 1}", list(ring), self._default_elevation())
        try:
            platform.validate()
        except ValueError as error:
            messagebox.showwarning("提示", str(error), parent=self)
            return False
        self.platforms.append(platform)
        self._changed()
        self._refresh_tree(select=len(self.platforms) - 1)
        return True

    def _import_dxf(self):
        if not self._widget_alive() or self.busy:
            return
        path = filedialog.askopenfilename(parent=self, title="导入平台（闭合多段线）",
                                          filetypes=[("DXF 文件", "*.dxf")])
        if not path or not self._widget_alive():
            return
        try:
            rings = import_holes_from_dxf(path)
        except Exception as error:
            if self._widget_alive():
                messagebox.showerror("导入失败", str(error), parent=self)
            return
        if not rings:
            if self._widget_alive():
                messagebox.showinfo("提示", "DXF 文件中未找到闭合多段线", parent=self)
            return
        for ring in rings:
            if not self._widget_alive():
                return
            self.add_platform(ring)

    def _use_boundary(self):
        if not self._widget_alive() or self.busy:
            return
        if len(self.boundary) < 3:
            messagebox.showinfo("提示", "还没有计算边界", parent=self)
            return
        self.add_platform(self.boundary)

    def _delete(self):
        if not self._widget_alive() or self.busy:
            return
        index = self._selected()
        if index is None:
            return
        del self.platforms[index]
        self._changed()
        self._refresh_tree()

    def _apply_edit(self) -> bool:
        if not self._widget_alive() or self.busy:
            return False
        index = self._selected()
        if index is None:
            messagebox.showinfo("提示", "请先在列表中选中平台", parent=self)
            return False
        try:
            elevation = parse_finite_float(self.vars["elevation"].get(), "平台高程")
            cut_ratio = parse_finite_float(self.vars["cut_ratio"].get(), "挖方坡比", positive=True)
            fill_ratio = parse_finite_float(self.vars["fill_ratio"].get(), "填方坡比", positive=True)
        except ValueError as error:
            messagebox.showerror("输入错误", str(error), parent=self)
            return False
        candidate = Platform(
            self.vars["name"].get().strip() or f"平台{index + 1}",
            list(self.platforms[index].ring),
            elevation,
            cut_ratio,
            fill_ratio,
        )
        try:
            candidate.validate()
        except ValueError as error:
            messagebox.showerror("输入错误", str(error), parent=self)
            return False
        self.platforms[index] = candidate
        self._changed()
        self._refresh_tree(select=index)
        return True

    def _changed(self):
        if not self._widget_alive():
            return
        self._generation += 1
        self.result = None
        self.export_button.config(state=tk.DISABLED)
        if self.on_change is not None:
            self.on_change(_clone_platforms(self.platforms), self._spacing_or_none())
        self._draw()

    def _spacing_or_none(self) -> Optional[float]:
        try:
            return parse_finite_float(self.spacing_var.get(), "取样间距", positive=True)
        except (ValueError, tk.TclError):
            return None

    # ---------------------------------------------------------------- 计算
    def _start(self, label: str, work: Callable, done: Callable):
        if not self._widget_alive() or self._thread is not None:
            return
        if len(self.points) < 3:
            messagebox.showerror("场地放坡", "测点不足 3 个，无法计算放坡", parent=self)
            return
        if not self.platforms:
            messagebox.showerror("场地放坡", "请先添加设计平台", parent=self)
            return
        try:
            spacing = parse_finite_float(self.spacing_var.get(), "取样间距", positive=True)
        except ValueError as error:
            messagebox.showerror("输入错误", str(error), parent=self)
            return
        platforms = _clone_platforms(self.platforms)
        if self.on_change is not None:
            self.on_change(_clone_platforms(platforms), spacing)
        self._generation += 1
        gen = self._generation
        self.status_var.set(label)
        self._set_controls_state(tk.DISABLED)
        events: "queue.Queue" = queue.Queue()
        self._events = events

        def worker():
            try:
                events.put(("done", gen, work(platforms, spacing)))
            except Exception as error:      # noqa: BLE001  交给主线程提示
                events.put(("error", gen, error))

        self._done = done
        self._thread = threading.Thread(target=worker, daemon=True)
        self._thread.start()
        self._schedule_poll()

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
                    self._done = None
                    self._set_controls_state(tk.NORMAL)
                return
            if ev_gen != self._generation:
                continue
            kind, payload = ev_kind, ev_payload
            break
        done_cb = self._done
        self._done = None
        self._thread = None
        self._set_controls_state(tk.NORMAL)
        if kind == "error":
            self.status_var.set("计算失败")
            if self._widget_alive():
                messagebox.showerror("场地放坡", str(payload) or "计算失败", parent=self)
            return
        if done_cb is not None:
            done_cb(payload)

    def compute(self):
        if not self._widget_alive() or self._thread is not None:
            return
        # 快照测点，绝不在后台线程闭包中捕获 self（Tk 窗口与 StringVar）
        points = list(self.points)
        self._start(
            "正在计算放坡土方…",
            lambda platforms, spacing, _pts=points: run_slope(_pts, platforms, spacing),
            self._show_result,
        )

    def balance(self):
        if not self._widget_alive() or self._thread is not None:
            return
        if not _valid_positive_number(self.compact):
            messagebox.showerror("场地放坡", "最终可松性系数 Ks' 必须大于 0", parent=self)
            return
        points = list(self.points)
        compact = float(self.compact)

        def done(payload):
            if not self._widget_alive():
                return
            delta, result = payload
            self.platforms = [
                Platform(p.name, list(p.ring), round(p.elevation, 3), p.cut_ratio, p.fill_ratio)
                for p in result.platforms
            ]
            self._changed()
            self._refresh_tree(select=0 if self.platforms else None)
            self._show_result(result, note=f"各平台已升降 {delta:+.3f} m，放坡后挖填平衡。\n")

        self._start(
            "正在求平衡高程（需要反复计算，请稍候）…",
            lambda platforms, spacing, _pts=points, _c=compact: balance_platforms(_pts, platforms, _c, spacing),
            done,
        )

    def _show_result(self, result, note: str = ""):
        if not self._widget_alive():
            return
        self.result = result
        lines = [f"{label}：挖方 {cut:.2f} m³，填方 {fill:.2f} m³" for label, cut, fill in result.rows()]
        text = note + "\n".join(lines)
        if result.warnings:
            text += "\n\n" + "\n".join(f"· {w}" for w in result.warnings)
        self.status_var.set(text)
        self.export_button.config(state=tk.NORMAL)
        self._draw()

    def _draw(self):
        if not self._widget_alive():
            return
        ax = self.ax
        ax.clear()
        finite_points = [(p.x, p.y) for p in self.points if math.isfinite(p.x) and math.isfinite(p.y)]
        if not finite_points and not self.platforms:
            ax.text(0.5, 0.5, "暂无测点或设计平台", transform=ax.transAxes,
                    ha="center", va="center", color=COLORS["dim"])
            ax.set_axis_off()
            try:
                self.canvas.draw_idle()
            except tk.TclError:
                pass
            return
        ax.set_axis_on()
        if finite_points:
            xs, ys = zip(*finite_points)
            ax.scatter(xs, ys, s=2, color=PLOT_COLORS["tin"])
        if self.result is not None:
            for polygons, key in ((self.result.cut_polygons, "cut"), (self.result.fill_polygons, "fill")):
                if polygons:
                    ax.add_collection(PolyCollection(polygons, facecolor=PLOT_COLORS[key], alpha=0.45,
                                                     edgecolor="none"))
            for segments, color, label in ((self.result.cut_line, PLOT_COLORS["cut"], "坡顶线"),
                                           (self.result.fill_line, PLOT_COLORS["fill"], "坡脚线")):
                if segments:
                    ax.add_collection(LineCollection(segments, colors=color, linewidths=1.6, label=label))
        for p in self.platforms:
            ring_pts = [(x, y) for x, y in p.ring if math.isfinite(x) and math.isfinite(y)]
            if len(ring_pts) < 2:
                continue
            ring = ring_pts + [ring_pts[0]]
            ax.plot(*zip(*ring), color=PLOT_COLORS["boundary"], linewidth=1.8)
            cx = sum(x for x, _ in ring_pts) / len(ring_pts)
            cy = sum(y for _, y in ring_pts) / len(ring_pts)
            elev_text = f"{p.elevation:.2f}" if math.isfinite(p.elevation) else "—"
            ax.text(cx, cy, f"{p.name}\n{elev_text}", ha="center", va="center", fontsize=8)
        if self.result is not None and (self.result.cut_line or self.result.fill_line):
            ax.legend(loc="upper right", fontsize=8)
        ax.set_aspect("equal", adjustable="datalim")
        ax.autoscale_view()
        ax.ticklabel_format(useOffset=False, style="plain")
        ax.set_title("平台、放坡范围（红挖蓝填）与开口线", fontsize=10)
        try:
            self.canvas.draw_idle()
        except tk.TclError:
            pass

    def _export(self):
        if not self._widget_alive() or self.result is None:
            return
        path = filedialog.asksaveasfilename(parent=self, title="导出放坡 DXF", defaultextension=".dxf",
                                            filetypes=[("DXF 文件", "*.dxf")])
        if not path or not self._widget_alive():
            return
        try:
            export_slope_dxf(self.result, path)
        except Exception as error:
            if self._widget_alive():
                messagebox.showerror("导出失败", str(error), parent=self)
            return
        if self._widget_alive():
            messagebox.showinfo("导出完成", f"已保存：{os.path.basename(path)}", parent=self)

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
        self._done = None
        self._events = queue.Queue()
        self.on_change = None
        self.points = []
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
