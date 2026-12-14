"""
通用界面部件与弹窗公共辅助工具。
"""
import math
import tkinter as tk
from tkinter import ttk
from typing import Optional, Tuple
import weakref

from gui.theme import COLORS

_SCROLLABLE_FRAMES: weakref.WeakSet = weakref.WeakSet()


def parse_finite_float(
    raw: Optional[str],
    label: str,
    *,
    positive: bool = False,
    non_negative: bool = False,
) -> float:
    """解析数值输入并拦截空值、非数字、NaN/Inf 与非法范围，返回友好中文错误提示。"""
    text = "" if raw is None else str(raw).strip()
    if not text:
        raise ValueError(f"请输入{label}")
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"{label}必须是数字") from None
    if not math.isfinite(value):
        if positive:
            raise ValueError(f"{label}必须是大于 0 的有效数字")
        if non_negative:
            raise ValueError(f"{label}不能为负数且须为有效数字")
        raise ValueError(f"{label}必须是有效数字")
    if positive and value <= 0:
        raise ValueError(f"{label}必须是大于 0 的数字")
    if non_negative and value < 0:
        raise ValueError(f"{label}不能为负数")
    return value


def fit_window_geometry(
    window: tk.Toplevel,
    width: int,
    height: int,
    min_width: int = 480,
    min_height: int = 300,
) -> Tuple[int, int]:
    """按屏幕尺寸自适应弹窗初始宽高与最小尺寸，避免在小屏或高 DPI 下超出屏幕。"""
    target_w, target_h = int(width), int(height)
    try:
        screen_w = int(window.winfo_screenwidth())
        screen_h = int(window.winfo_screenheight())
        if screen_w >= 320:
            max_w = max(240, screen_w - 40)
            target_w = min(target_w, max_w)
        if screen_h >= 240:
            max_h = max(200, screen_h - 80)
            target_h = min(target_h, max_h)
        window.geometry(f"{target_w}x{target_h}")
        window.minsize(min(int(min_width), target_w), min(int(min_height), target_h))
    except tk.TclError:
        pass
    return target_w, target_h


def bind_dynamic_wraplength(
    container: tk.Misc,
    label: ttk.Label,
    padding: int = 20,
    minimum: int = 180,
) -> None:
    """随容器宽度自动调整 Label 的 wraplength，避免窄屏截断且防止 Configure 抖动。"""
    last_width = [0]

    def _on_configure(event):
        if event.widget is not container:
            return
        avail = getattr(event, "width", 0) - padding
        if avail <= 0:
            return
        target = max(minimum, int(avail))
        if abs(target - last_width[0]) < 4:
            return
        try:
            if not label.winfo_exists():
                return
            label.configure(wraplength=target)
            last_width[0] = target
        except tk.TclError:
            pass

    try:
        container.bind("<Configure>", _on_configure, add="+")
    except tk.TclError:
        pass


def fixed_request_box(parent, width: int, height: int) -> ttk.Frame:
    """放表格的容器：请求尺寸固定为 width×height，内部表格照样随可用空间伸缩。

    Treeview 的列被拉伸铺满后，拉伸后的列宽会成为它新的请求宽度，外层面板据此变宽、
    越撑越宽，最终把并排的另一个面板挤没。容器不向外传递表格的尺寸，就不会出现这种情况。
    """
    box = ttk.Frame(parent, width=width, height=height)
    box.grid_propagate(False)
    box.pack_propagate(False)
    return box


class WrappingButtonRow(ttk.Frame):
    """一排按钮：放得下时排成一行（左对齐或右对齐），宽度不够时自动折成多行等宽排列。

    用 pack 排一行按钮时，窗口一窄最后几个按钮会被挤成 0 宽、直接消失。
    """

    def __init__(self, parent, align: str = "left", gap: int = 6, **kwargs):
        super().__init__(parent, **kwargs)
        self.align = align
        self.gap = gap
        self.buttons = []
        self._layout = None
        self.bind("<Configure>", self._relayout)

    def add(self, text: str, command, widget=ttk.Button, **kwargs) -> ttk.Widget:
        """加一个按钮；widget 可换成 ttk.Checkbutton 等同样带 text/command 的控件。"""
        button = widget(self, text=text, command=command, **kwargs)
        self.buttons.append(button)
        self._layout = None
        self._relayout()
        return button

    def _alive_buttons(self):
        alive = []
        for button in self.buttons:
            try:
                if button.winfo_exists():
                    alive.append(button)
            except tk.TclError:
                pass
        if len(alive) != len(self.buttons):
            self.buttons = alive
        return alive

    def _natural_width(self, buttons=None) -> int:
        items = self._alive_buttons() if buttons is None else buttons
        return sum(b.winfo_reqwidth() for b in items) + self.gap * max(len(items) - 1, 0)

    def relayout(self):
        """主动重置缓存并重排按钮（按钮文本变化后可调用）。"""
        self._layout = None
        self._relayout()

    def _relayout(self, _event=None):
        if not self.buttons:
            return
        if _event is not None and getattr(_event, "widget", self) is not self:
            return
        try:
            if not self.winfo_exists():
                return
            buttons = self._alive_buttons()
            if not buttons:
                return
            event_width = getattr(_event, "width", 0) if _event is not None else 0
            width = event_width if event_width > 1 else self.winfo_width()
            if width <= 1 or width >= self._natural_width(buttons):
                layout = ("row", len(buttons))
            else:
                cell = max(b.winfo_reqwidth() for b in buttons) + self.gap
                layout = ("grid", max(1, min(len(buttons), (width + self.gap) // max(cell, 1))), len(buttons))
        except tk.TclError:
            return
        if layout == self._layout:
            return
        self._layout = layout
        try:
            for column in range(len(buttons) + 1):
                self.grid_columnconfigure(column, weight=0, uniform="")
            if layout[0] == "row":
                # 空白列放在对齐方向的另一侧
                offset = 1 if self.align == "right" else 0
                self.grid_columnconfigure(0 if self.align == "right" else len(buttons), weight=1)
                for index, button in enumerate(buttons):
                    button.grid(row=0, column=index + offset, sticky="ew",
                                padx=(0 if index == 0 else self.gap, 0), pady=0)
                return
            columns = layout[1]
            for column in range(columns):
                self.grid_columnconfigure(column, weight=1, uniform="buttons")
            order = buttons[::-1] if self.align == "right" else buttons
            for index, button in enumerate(order):
                row, column = divmod(index, columns)
                if self.align == "right":
                    column = columns - 1 - column
                button.grid(row=row, column=column, sticky="ew",
                            padx=(0 if column == 0 else self.gap, 0), pady=(0 if row == 0 else self.gap, 0))
        except tk.TclError:
            self._layout = None


class ScrollableFrame(ttk.Frame):
    """竖向可滚动的容器，内容放在 .body 里。

    空间足够时与普通 Frame 一样、不显示滚动条；窗口偏矮时出现滚动条，
    鼠标在区域内时滚轮可滚动。宽度默认跟随内容，传入 follow_canvas_width=True
    时跟随可视画布宽度（便于内部自适应换行/折行）。
    """

    def __init__(
        self,
        parent,
        *,
        max_height: Optional[int] = None,
        max_width: Optional[int] = None,
        initial_width: Optional[int] = None,
        follow_canvas_width: bool = False,
        **kwargs,
    ):
        super().__init__(parent, **kwargs)
        self._max_height = max_height
        self._max_width = max_width
        self._follow_canvas_width = follow_canvas_width
        canvas_kwargs = {"highlightthickness": 0, "borderwidth": 0, "background": COLORS["bg"]}
        if initial_width is not None:
            canvas_kwargs["width"] = int(initial_width)
        self.canvas = tk.Canvas(self, **canvas_kwargs)
        self.scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.body = ttk.Frame(self.canvas)
        self._window = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.body.bind("<Configure>", self._on_body_configure)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        _SCROLLABLE_FRAMES.add(self)
        self._ensure_wheel_dispatcher()

    def _ensure_wheel_dispatcher(self):
        root = self._root()
        if getattr(root, "_scrollable_wheel_bound", False):
            return

        def dispatch(event):
            candidates = []
            for frame in list(_SCROLLABLE_FRAMES):
                try:
                    if frame.winfo_exists() and frame._root() is root and frame._contains_pointer(event):
                        candidates.append(frame)
                except tk.TclError:
                    pass
            if not candidates:
                return
            # 嵌套滚动容器时优先滚动最内层（路径最长）且当前可滚动的容器
            candidates.sort(key=lambda f: len(str(f)), reverse=True)
            for frame in candidates:
                try:
                    if frame.scrollable:
                        frame._on_wheel(event, pointer_verified=True)
                        return
                except tk.TclError:
                    pass

        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            root.bind_all(sequence, dispatch, add="+")
        root._scrollable_wheel_bound = True

    @property
    def scrollable(self) -> bool:
        try:
            if not self.winfo_exists():
                return False
            return self.body.winfo_reqheight() > self.canvas.winfo_height() + 1
        except tk.TclError:
            return False

    def _on_body_configure(self, _event=None):
        try:
            if not self.winfo_exists():
                return
            width, height = self.body.winfo_reqwidth(), self.body.winfo_reqheight()
            canvas_height = min(height, self._max_height) if self._max_height is not None else height
            if self._max_width is not None:
                self.canvas.configure(
                    scrollregion=(0, 0, width, height),
                    width=min(width, self._max_width),
                    height=canvas_height,
                )
            elif self._follow_canvas_width:
                self.canvas.configure(scrollregion=(0, 0, width, height), height=canvas_height)
            else:
                self.canvas.configure(scrollregion=(0, 0, width, height), width=width, height=canvas_height)
            self._update_scrollbar()
        except tk.TclError:
            pass

    def _on_canvas_configure(self, event):
        try:
            if not self.winfo_exists():
                return
            if self._follow_canvas_width and event.width > 1:
                self.canvas.itemconfigure(self._window, width=event.width)
            else:
                self.canvas.itemconfigure(self._window, width=max(event.width, self.body.winfo_reqwidth()))
            self._update_scrollbar()
        except tk.TclError:
            pass

    def _update_scrollbar(self):
        try:
            if not self.winfo_exists():
                return
            if self.scrollable:
                if not self.scrollbar.winfo_ismapped():
                    self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y, before=self.canvas)
            elif self.scrollbar.winfo_ismapped():
                self.scrollbar.pack_forget()
                self.canvas.yview_moveto(0)
        except tk.TclError:
            pass

    def _contains_pointer(self, event) -> bool:
        x_root = getattr(event, "x_root", None)
        y_root = getattr(event, "y_root", None)
        if x_root is None or y_root is None:
            return False
        try:
            widget = self.winfo_containing(x_root, y_root)
        except (KeyError, tk.TclError):
            return False
        while widget is not None:
            if widget is self:
                return True
            widget = getattr(widget, "master", None)
        return False

    def _on_wheel(self, event, *, pointer_verified: bool = False):
        try:
            if not self.winfo_exists() or not self.scrollable:
                return
        except tk.TclError:
            return
        if not pointer_verified and not self._contains_pointer(event):
            return
        num = getattr(event, "num", 0)
        delta = getattr(event, "delta", 0)
        if num == 4:
            step = -1
        elif num == 5:
            step = 1
        elif delta:
            step = -1 if delta > 0 else 1
        else:
            return
        try:
            self.canvas.yview_scroll(step, "units")
        except tk.TclError:
            pass

    def destroy(self):
        _SCROLLABLE_FRAMES.discard(self)
        try:
            if self.winfo_exists():
                super().destroy()
        except tk.TclError:
            pass
