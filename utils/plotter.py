"""
可视化模块：matplotlib 绘图（支持无头 Agg 渲染与 Tkinter 嵌入）
"""
from __future__ import annotations

import glob
import logging
import math
import os
import platform
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, List, Optional, Sequence, Tuple

import matplotlib
import matplotlib.font_manager as fm
from matplotlib.backend_bases import MouseButton, cursors
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.collections import LineCollection, PolyCollection
from matplotlib.colors import Normalize
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Patch, Polygon
from matplotlib.path import Path
from matplotlib.ticker import Formatter
import numpy as np

from core.breaklines import Breakline
from core.calculator import CalculationResult, SurveyPoint, Triangle, extract_zero_contour_segments
from core.geometry import signed_area

try:
    from gui.theme import COLORS, PLOT_COLORS
except ImportError:
    # 无头或未安装 tkinter 环境下的主题配色回退（与 gui.theme 统一现代铁路工程设计体系一致）
    COLORS = {
        "sheet": "#FFFFFF",
        "ink": "#0F172A",
        "dim": "#475569",
        "rule": "#E2E8F0",
        "accent": "#1D4ED8",
        "cut": "#DC2626",
        "fill": "#0284C7",
        "zero": "#D97706",
        "white": "#FFFFFF",
        "tin": "#CBD5E1",
    }
    PLOT_COLORS = {
        "cut": COLORS["cut"],
        "fill": COLORS["fill"],
        "zero": COLORS["zero"],
        "boundary": COLORS["accent"],
        "tin": COLORS["tin"],
        "breakline": "#6B3FA0",
        "points": COLORS["ink"],
        "selected": COLORS["cut"],
        "text_bg": COLORS["sheet"],
        "contour": "#8A5A2B",
    }

if TYPE_CHECKING:
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg


class _ExpectedAspectAdjustment(logging.Filter):
    """边界页缩放后视野是固定的，窗口大小一变，matplotlib 会微调显示范围来保持 1:1 比例，
    并为此记一条日志。这正是想要的行为，不必每次都打印。"""

    def filter(self, record: logging.LogRecord) -> bool:
        return "to fulfill fixed data aspect" not in record.getMessage()


logging.getLogger("matplotlib.axes._base").addFilter(_ExpectedAspectAdjustment())

_CACHED_FONT_CHAIN: Optional[List[str]] = None
_CJK_FONT_KEYWORDS = (
    'cjk', 'source han', 'noto sans sc', 'noto serif sc',
    'wenquanyi', 'wqy', 'pingfang', 'hiragino sans gb', 'yahei',
    'simhei', 'simsun', 'heiti', 'songti', 'kaiti', 'fangsong',
    'ar pl ', 'droid sans fallback', 'sarasa', 'lxgw', 'fandol',
)


_SYSTEM_CJK_FONT_GLOBS = {
    'Darwin': (
        '/System/Library/Fonts/PingFang.ttc',
        '/System/Library/Fonts/STHeiti Light.ttc',
        '/System/Library/Fonts/Hiragino Sans GB.ttc',
    ),
    'Windows': (
        r'C:\Windows\Fonts\msyh.ttc',
        r'C:\Windows\Fonts\msyh.ttf',
        r'C:\Windows\Fonts\simhei.ttf',
        r'C:\Windows\Fonts\simsun.ttc',
    ),
    'Linux': (
        '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
        '/usr/share/fonts/opentype/noto/NotoSansCJK*.ttc',
        '/usr/share/fonts/truetype/noto/NotoSansCJK*.ttc',
        '/usr/share/fonts/noto-cjk/NotoSansCJK*.ttc',
        '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc',
        '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
        '/usr/share/fonts/wenquanyi/wqy-microhei/wqy-microhei.ttc',
        '/usr/share/fonts/wenquanyi/wqy-zenhei/wqy-zenhei.ttc',
        '/usr/share/fonts/truetype/arphic/uming.ttc',
        '/usr/share/fonts/truetype/arphic/ukai.ttc',
        '/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf',
        '/usr/share/fonts/truetype/droid/DroidSansFallback.ttf',
        '/usr/local/share/fonts/*[Cc][Jj][Kk]*',
        '/usr/local/share/fonts/*wqy*',
    ),
}


def _register_system_cjk_fonts(system: str) -> bool:
    """当 matplotlib 字体缓存过期未索引系统 CJK 字体（尤其是 Linux .ttc）时，直接注册已安装字体文件。"""
    patterns = _SYSTEM_CJK_FONT_GLOBS.get(system, _SYSTEM_CJK_FONT_GLOBS['Linux'])
    registered = {os.path.realpath(font.fname) for font in fm.fontManager.ttflist if getattr(font, 'fname', None)}
    added = False
    for pattern in patterns:
        matches = glob.glob(pattern) if any(ch in pattern for ch in '*?[') else ([pattern] if os.path.isfile(pattern) else [])
        for path in sorted(matches):
            if not os.path.isfile(path) or not path.lower().endswith(('.ttf', '.ttc', '.otf')):
                continue
            real = os.path.realpath(path)
            if real in registered:
                continue
            try:
                fm.fontManager.addfont(path)
                registered.add(real)
                added = True
            except Exception:
                continue
    return added


def _match_cjk_fonts(preferred: List[str], available: set) -> List[str]:
    chosen = [name for name in preferred if name in available]
    if not chosen:
        for name in sorted(available):
            lower = name.lower()
            if any(kw in lower for kw in _CJK_FONT_KEYWORDS):
                chosen.append(name)
                if len(chosen) >= 3:
                    break
    return chosen


def setup_chinese_font(force_refresh: bool = False) -> List[str]:
    """配置中文 UI 字体，并保留拉丁/符号字体以渲染 m²/m³ 上标与数学符号。

    仅修改 matplotlib.rcParams，不导入 pyplot 也不切换后端，在无头模式 (MPLBACKEND=Agg) 下安全。
    """
    global _CACHED_FONT_CHAIN
    matplotlib.rcParams['axes.unicode_minus'] = False

    if _CACHED_FONT_CHAIN is None or force_refresh:
        system = platform.system()
        if system == 'Darwin':
            preferred = [
                'PingFang SC', 'Hiragino Sans GB', 'STHeiti', 'Heiti SC', 'Songti SC',
                'Noto Sans CJK SC', 'Noto Sans CJK JP',
            ]
        elif system == 'Windows':
            preferred = [
                'Microsoft YaHei', 'Microsoft YaHei UI', 'SimHei', 'SimSun', 'KaiTi',
                'Noto Sans CJK SC', 'Noto Sans CJK JP',
            ]
        else:
            preferred = [
                'Noto Sans CJK SC', 'Noto Sans CJK JP', 'Noto Sans CJK TC',
                'Noto Serif CJK SC', 'Noto Serif CJK JP',
                'Source Han Sans SC', 'Source Han Sans CN',
                'WenQuanYi Micro Hei', 'WenQuanYi Zen Hei',
                'AR PL UMing CN', 'AR PL UKai CN',
                'Droid Sans Fallback',
                'SimHei', 'Microsoft YaHei', 'PingFang SC',
            ]

        available = {font.name for font in fm.fontManager.ttflist}
        chosen = _match_cjk_fonts(preferred, available)
        if not chosen and _register_system_cjk_fonts(system):
            available = {font.name for font in fm.fontManager.ttflist}
            chosen = _match_cjk_fonts(preferred, available)
        # 保留拉丁/数学符号字体（如 DejaVu Sans）以无告警渲染 m²/m³/Δ/−
        for latin in ('Arial Unicode MS', 'DejaVu Sans', 'Arial'):
            if latin in available and latin not in chosen:
                chosen.append(latin)
        _CACHED_FONT_CHAIN = chosen

    if _CACHED_FONT_CHAIN:
        matplotlib.rcParams['font.family'] = list(_CACHED_FONT_CHAIN)
        existing_sans = list(matplotlib.rcParams.get('font.sans-serif', []))
        merged_sans = list(_CACHED_FONT_CHAIN) + [f for f in existing_sans if f not in _CACHED_FONT_CHAIN]
        matplotlib.rcParams['font.sans-serif'] = merged_sans
    return list(_CACHED_FONT_CHAIN)


def close_figure(fig: Optional[Figure]) -> None:
    """安全释放 Figure 及其关联的渲染缓存与 pyplot 管理器引用（若存在）。"""
    if fig is None:
        return
    try:
        from matplotlib import _pylab_helpers
        for manager in list(_pylab_helpers.Gcf.get_all_fig_managers()):
            if getattr(manager.canvas, "figure", None) is fig:
                _pylab_helpers.Gcf.destroy(manager)
    except Exception:
        pass
    try:
        fig.clear()
    except Exception:
        pass


def _safe_color_norm(values) -> Normalize:
    """安全创建颜色映射归一化器，防止单值范围 (vmin == vmax) 除零或非有限值崩溃。"""
    arr = np.asarray(values, dtype=float)
    finite = arr[np.isfinite(arr)]
    if finite.size == 0:
        return Normalize(vmin=0.0, vmax=1.0)
    vmin = float(finite.min())
    vmax = float(finite.max())
    if vmax <= vmin or np.isclose(vmax, vmin, rtol=1e-12, atol=1e-12):
        pad = max(abs(vmin) * 1e-6, 0.5)
        return Normalize(vmin=vmin - pad, vmax=vmax + pad)
    return Normalize(vmin=vmin, vmax=vmax)


class _SurveyCoordFormatter(Formatter):
    """测量坐标刻度格式化器。

    小坐标保持原样；CGCS2000 7~8 位大坐标自动采用整十/百/千基数偏移并关闭科学计数法，
    避免坐标轴出现 1e7/+3.84513e7 或 8 位数字重叠。
    """

    def __init__(self, large_threshold: float = 1e5, ratio_threshold: float = 10.0, zoom_ratio: float = 1e4):
        super().__init__()
        self._large_threshold = float(large_threshold)
        self._ratio_threshold = float(ratio_threshold)
        self._zoom_ratio = float(zoom_ratio)
        self.offset: float = 0.0
        self._decimals: int = 0

    def set_locs(self, locs):
        super().set_locs(locs)
        arr = np.asarray(locs, dtype=float).ravel()
        arr = arr[np.isfinite(arr)]
        if arr.size == 0:
            self.offset = 0.0
            self._decimals = 0
            return

        vmin = float(arr.min())
        vmax = float(arr.max())
        span = vmax - vmin
        max_abs = max(abs(vmin), abs(vmax))

        use_offset = (
            (max_abs >= self._large_threshold and (span <= 0.0 or max_abs / span >= self._ratio_threshold))
            or (span > 0.0 and max_abs / span >= self._zoom_ratio)
        )
        if use_offset and max_abs < 1e300:
            if span > 0.0:
                exp = max(-12, min(300, math.ceil(math.log10(span))))
                if (10.0 ** exp) >= max_abs:
                    exp = max(-12, min(300, math.floor(math.log10(span))))
                ref = vmin if vmin >= 0.0 else vmax
                if exp >= 0:
                    base = 10.0 ** exp
                    self.offset = math.trunc(ref / base) * base if base > 0.0 and math.isfinite(base) else 0.0
                else:
                    inv = 10.0 ** (-exp)
                    self.offset = math.trunc(ref * inv) / inv if inv > 0.0 and math.isfinite(inv) else 0.0
            else:
                self.offset = float(math.trunc(vmin))
        else:
            self.offset = 0.0

        deltas = arr - self.offset
        if arr.size >= 2:
            diffs = np.diff(np.sort(arr))
            diffs = diffs[diffs > 1e-12]
            step = float(diffs.min()) if diffs.size else 1.0
        else:
            step = 1.0
        tol = max(1e-9, step * 1e-6)
        decimals = 6
        for d in range(0, 9):
            if all(abs(float(v) - round(float(v), d)) <= tol for v in deltas):
                decimals = d
                break
        self._decimals = decimals

    def format_ticks(self, values):
        self.set_locs(values)
        return [self(value, i) for i, value in enumerate(values)]

    def __call__(self, x, pos=None) -> str:
        try:
            fx = float(x)
        except (TypeError, ValueError):
            return ""
        if not math.isfinite(fx):
            return ""
        val = fx - self.offset
        if abs(val) < 1e-12:
            val = 0.0
        if abs(val) >= 1e15:
            return f"{val:.6g}"
        text = f"{val:.{self._decimals}f}"
        if text.startswith("-0") and (text == "-0" or float(text) == 0.0):
            text = text[1:]
        return text

    def get_offset(self) -> str:
        if self.offset == 0.0 or not math.isfinite(self.offset):
            return ""
        if abs(self.offset) >= 1e15:
            return f"{self.offset:+.6g}"
        rounded = round(self.offset)
        if abs(self.offset - rounded) < 1e-9:
            return f"{int(rounded):+d}"
        text = f"{self.offset:+.6f}".rstrip("0").rstrip(".")
        return "" if text in ("+0", "-0", "") else text

    def format_data(self, value) -> str:
        try:
            fv = float(value)
        except (TypeError, ValueError):
            return ""
        if not math.isfinite(fv):
            return ""
        if abs(fv) >= 1e15:
            return f"{fv:.6g}"
        if abs(fv - round(fv)) < 1e-9:
            return f"{int(round(fv))}"
        return f"{fv:.3f}".rstrip("0").rstrip(".")

    def format_data_short(self, value) -> str:
        return self.format_data(value)


def _configure_coord_axes(ax) -> None:
    """为平面坐标轴装配 CGCS2000 友好刻度格式化器。"""
    ax.xaxis.set_major_formatter(_SurveyCoordFormatter())
    ax.yaxis.set_major_formatter(_SurveyCoordFormatter())


def _configure_colorbar_ticks(cbar) -> None:
    """避免高程色条在微高差（如 57.501~57.505 m）或全平场下出现科学计数法/异常偏移。"""
    if cbar is None:
        return
    try:
        # 必须赋值给 cbar.formatter 再 update_ticks()，否则 update_ticks() 会用旧 formatter 覆盖主轴格式化器
        cbar.formatter = _SurveyCoordFormatter(large_threshold=1e5, ratio_threshold=10.0, zoom_ratio=1e6)
        cbar.update_ticks()
    except Exception:
        pass


def _finite_xy_ring(ring: Optional[Sequence[Tuple[float, float]]]) -> List[Tuple[float, float]]:
    if ring is None or len(ring) == 0:
        return []
    cleaned: List[Tuple[float, float]] = []
    for pt in ring:
        if pt is None or len(pt) < 2:
            continue
        try:
            x, y = float(pt[0]), float(pt[1])
        except (TypeError, ValueError):
            continue
        if math.isfinite(x) and math.isfinite(y):
            cleaned.append((x, y))
    return cleaned


def _finite_xyz_points(points: Optional[Sequence[SurveyPoint]]) -> Tuple[List[SurveyPoint], List[float], List[float], List[float]]:
    if points is None or len(points) == 0:
        return [], [], [], []
    valid_pts: List[SurveyPoint] = []
    xs: List[float] = []
    ys: List[float] = []
    zs: List[float] = []
    for p in points:
        try:
            x, y, z = float(p.x), float(p.y), float(p.z)
        except (AttributeError, TypeError, ValueError):
            continue
        if math.isfinite(x) and math.isfinite(y) and math.isfinite(z):
            valid_pts.append(p)
            xs.append(x)
            ys.append(y)
            zs.append(z)
    return valid_pts, xs, ys, zs


def _safe_float(val, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _pad_degenerate_limits(ax) -> None:
    """单点或共线场景下扩展零跨度坐标范围，避免等比例变换产生奇异范围告警。"""
    try:
        x0, x1 = ax.get_xlim()
        y0, y1 = ax.get_ylim()
    except Exception:
        return
    if math.isfinite(x0) and math.isfinite(x1) and np.isclose(x0, x1, rtol=1e-12, atol=1e-12):
        pad = max(abs(x0) * 1e-6, 0.5)
        ax.set_xlim(x0 - pad, x1 + pad)
    if math.isfinite(y0) and math.isfinite(y1) and np.isclose(y0, y1, rtol=1e-12, atol=1e-12):
        pad = max(abs(y0) * 1e-6, 0.5)
        ax.set_ylim(y0 - pad, y1 + pad)


setup_chinese_font()

ZOOM_STEP = 1.2          # 滚轮每格的缩放倍数
DRAG_THRESHOLD_PX = 4    # 按下后移动超过该像素数才算拖动，否则算点击
LEGEND_GAP_PX = 8        # 结果图图例与左下角按钮之间至少留的空隙


class EarthworkPlotter:
    """土方计算结果可视化"""
    
    def __init__(self, figsize=(10, 8), dpi=100):
        # constrained_layout 替代每次手动调用 tight_layout()，性能更好
        self.fig = Figure(figsize=figsize, dpi=dpi, constrained_layout=True, facecolor=COLORS["sheet"])
        layout_engine = self.fig.get_layout_engine()
        if layout_engine is not None and hasattr(layout_engine, "set"):
            layout_engine.set(w_pad=2 / 72, h_pad=2 / 72, hspace=0.02, wspace=0.02)
        self.ax = self.fig.add_subplot(111)
        self.canvas = None
        self.toolbar = None
        self.selected_triangle = None
        self.on_triangle_click = None  # 回调函数
        self._boundary_preview_artists = None
        self._boundary_artists = None      # 边界线、闭合线、起点、选中标记、顶点序号
        self._point_label_artists: list = []
        self._backdrop_highlight = None
        self._colorbar = None
        self._connection_ids = []
        self._tk_widget = None
        self._tk_map_bind_id = None
        self._current_result = None
        self._home_view = None
        self._pan = None
        self._enable_hover = True

        # 结果图 artist 缓存：result 不变时只切换可见性，跳过全量重建
        self._cached_result_id: Optional[int] = None  # 兼容旧属性
        self._cached_points_id: Optional[int] = None  # 兼容旧属性
        self._cached_points: Optional[List[SurveyPoint]] = None
        self._cached_points_len: int = 0
        self._artist_cut: Optional[object] = None
        self._artist_fill: Optional[object] = None
        self._artist_tin: Optional[object] = None
        self._artist_contour_lines: list = []
        self._artist_scatter: Optional[object] = None
        self._artist_boundary: Optional[object] = None
        self._artist_breaklines: Optional[object] = None
        self._artist_levels: Optional[object] = None
        self._highlight_artists: list = []
        self._result_legend = None   # 结果图的图例（图级，放在坐标轴下方）
        self._legend_handles: list = []
        # 图左下角要给浮在图上的控件（计算页的“重置视图”按钮）让出的宽度，逻辑像素
        self.legend_left_reserve = 0
        self._pick_xy: Optional[np.ndarray] = None
        self._pick_bounds: Optional[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = None
        self._pick_tris: List[Triangle] = []

        # 颜色配置（与 GUI 主题共用挖填配色）
        self.colors = dict(PLOT_COLORS)
        self._style_axes()

    def __enter__(self) -> "EarthworkPlotter":
        return self

    def __exit__(self, _exc_type, _exc_val, _exc_tb) -> None:
        self.close()

    def _disconnect_canvas(self):
        if self.canvas is not None:
            for connection_id in self._connection_ids:
                try:
                    self.canvas.mpl_disconnect(connection_id)
                except Exception:
                    pass
        self._connection_ids.clear()
        if self._tk_widget is not None and self._tk_map_bind_id is not None:
            try:
                if self._tk_widget.winfo_exists():
                    self._tk_widget.unbind("<Map>", self._tk_map_bind_id)
            except Exception:
                pass
        self._tk_widget = None
        self._tk_map_bind_id = None

    def sync_canvas_geometry(self, redraw: bool = False) -> bool:
        """将 FigureCanvasTk 的 figure.bbox 与 Tk 控件像素尺寸严格对齐。

        Matplotlib 的 FigureCanvasTk._event_mpl_coords 与 resize() 在全平台均以 Tk 控件
        像素尺寸直接作为 figure.bbox（不乘 device_pixel_ratio）；在窗口首次显示或切换页签后，
        若异步 <Configure> 尚未落盘，此处显式同步避免首次点击坐标偏移。
        """
        if self.canvas is None or not hasattr(self.canvas, "get_tk_widget"):
            return False
        widget = self.canvas.get_tk_widget()
        try:
            if not widget.winfo_exists() or not widget.winfo_ismapped():
                return False
            w, h = int(widget.winfo_width()), int(widget.winfo_height())
        except Exception:
            return False
        if w <= 1 or h <= 1:
            return False
        cw = float(self.fig.bbox.width)
        ch = float(self.fig.bbox.height)
        resized = abs(cw - w) > 1.0 or abs(ch - h) > 1.0
        if resized and hasattr(self.canvas, "resize"):
            self.canvas.resize(SimpleNamespace(width=w, height=h))
            if redraw:
                self.canvas.draw()
            else:
                self.canvas.draw_idle()
        elif redraw:
            self.canvas.draw()
        return resized

    def bind_canvas(self, canvas: FigureCanvasTkAgg, toolbar_frame=None, enable_hover=True,
                    enable_navigation=False):
        """绑定画布和工具栏。

        enable_navigation=True 时开启滚轮缩放、左键/中键拖动平移、左键双击复位，
        此时左键松开且未拖动才算点击（选中三角形）。
        """
        self._disconnect_canvas()
        self.canvas = canvas
        self._last_hover_time: float = 0.0
        self._enable_hover = enable_hover
        self._pan = None
        if hasattr(canvas, "get_tk_widget"):
            widget = canvas.get_tk_widget()
            widget.configure(background=COLORS["sheet"], highlightthickness=0)
            self._tk_widget = widget
            try:
                self._tk_map_bind_id = widget.bind(
                    "<Map>", lambda _event: self.sync_canvas_geometry(redraw=False), add="+"
                )
            except Exception:
                self._tk_map_bind_id = None
        if toolbar_frame:
            from matplotlib.backends.backend_tkagg import NavigationToolbar2Tk
            self.toolbar = NavigationToolbar2Tk(canvas, toolbar_frame)
            self.toolbar.update()
        self._connection_ids.append(self.canvas.mpl_connect('resize_event', self._fit_result_legend))
        if enable_navigation:
            self._connection_ids += [
                self.canvas.mpl_connect('button_press_event', self._on_press),
                self.canvas.mpl_connect('button_release_event', self._on_release),
                self.canvas.mpl_connect('motion_notify_event', self._on_motion),
                self.canvas.mpl_connect('scroll_event', self._on_scroll),
            ]
            return
        self._connection_ids.append(self.canvas.mpl_connect('button_press_event', self._on_click))
        if enable_hover:
            self._connection_ids.append(self.canvas.mpl_connect('motion_notify_event', self._on_hover))

    def _set_result_legend_columns(self, ncols: int, fontsize: float = 9.0,
                                   columnspacing: float = 1.6, handletextpad: float = 0.6):
        """按给定列数与字号（重新）创建结果图图例；Legend 建好后改列数不会重新排版，只能重建。"""
        spec = (ncols, fontsize, columnspacing, handletextpad)
        visible = True
        if self._result_legend is not None:
            if getattr(self._result_legend, "_tin_spec", None) == spec:
                return
            visible = self._result_legend.get_visible()
            self._result_legend.remove()
        self._result_legend = self.fig.legend(
            handles=self._legend_handles, loc='outside lower right',
            ncol=ncols, fontsize=fontsize, columnspacing=columnspacing,
            handletextpad=handletextpad, frameon=False)
        self._result_legend._tin_spec = spec
        self._result_legend.set_visible(visible)

    def _fit_result_legend(self, _event=None):
        """图例一行放不下时减少列数（排成两行或多行），左侧让出 legend_left_reserve。

        窗口改变大小时也会调用：窄窗口里一行图例会伸到左下角的按钮底下；
        极矮窗口（如 1024×768）下按画布高度限制最大图例行数并优先微调字号间距，
        避免外置图例把坐标轴压至 0 高度。
        """
        if self._result_legend is None or not self._legend_handles:
            return
        try:
            renderer = self.fig.canvas.get_renderer()
        except AttributeError:
            return
        # FigureCanvasTk 直接用 Tk 控件像素作为 figure.bbox，此处以真实 bbox/Tk 像素比换算左侧按钮避让宽度，
        # 同时按 device_pixel_ratio 归一化垂直字号预算（figure.dpi 随 DPR 缩放）。
        ratio = float(getattr(self.fig.canvas, "device_pixel_ratio", 1.0) or 1.0)
        fig_w = float(self.fig.bbox.width)
        fig_h = float(self.fig.bbox.height)
        if fig_w <= 1.0 or fig_h <= 1.0:
            return
        px_per_tk = 1.0
        if hasattr(self.fig.canvas, "get_tk_widget"):
            try:
                tk_w = int(self.fig.canvas.get_tk_widget().winfo_width())
                if tk_w > 1:
                    px_per_tk = fig_w / tk_w
            except Exception:
                px_per_tk = 1.0
        available = fig_w - (self.legend_left_reserve + LEGEND_GAP_PX) * px_per_tk
        count = len(self._legend_handles)
        # 至少预留 115 逻辑像素给标题、主坐标轴和 X 轴标签；每行图例约占 22 逻辑像素
        avail_h = fig_h / ratio
        max_rows = max(1, min(count, int(max(avail_h - 115.0, 22.0) // 22.0)))
        min_ncols = max(1, (count + max_rows - 1) // max_rows)

        for fontsize, col_space, pad in (
            (9.0, 1.6, 0.6),
            (8.0, 1.0, 0.5),
            (7.0, 0.6, 0.4),
        ):
            for ncols in range(count, min_ncols - 1, -1):
                self._set_result_legend_columns(
                    ncols, fontsize=fontsize, columnspacing=col_space, handletextpad=pad
                )
                if self._result_legend.get_window_extent(renderer).width <= available:
                    return
        # 极窄且极矮画布兜底：用最小字号允许多折 1 行（最多 3 行），兼顾不压扁坐标轴与不遮挡左下角按钮
        fallback_rows = min(count, max(max_rows + 1, 2), 3)
        fallback_ncols = max(1, (count + fallback_rows - 1) // fallback_rows)
        for ncols in range(min_ncols - 1, fallback_ncols - 1, -1):
            self._set_result_legend_columns(ncols, fontsize=7.0, columnspacing=0.6, handletextpad=0.4)
            if self._result_legend.get_window_extent(renderer).width <= available:
                return

    def _on_click(self, event):
        """鼠标点击事件"""
        if event.inaxes != self.ax or event.button != 1:
            return
        x, y = event.xdata, event.ydata
        if x is None or y is None or self._current_result is None:
            return
        tri = self._find_triangle_at(x, y)
        if tri:
            self.selected_triangle = tri
            self.highlight_triangle(tri)
            if self.canvas:
                self.canvas.draw_idle()
            if self.on_triangle_click:
                self.on_triangle_click(tri)

    # ---------------- 缩放 / 平移 ----------------

    def _on_press(self, event):
        """左键或中键按下：记录起点，移动超过阈值后进入平移；左键双击复位视图。"""
        if event.inaxes != self.ax or event.button not in (MouseButton.LEFT, MouseButton.MIDDLE):
            return
        if event.dblclick and event.button == MouseButton.LEFT:
            self._pan = None
            self.reset_view()
            return
        self._pan = {
            "button": event.button, "x": event.x, "y": event.y, "moved": False,
            "xlim": self.ax.get_xlim(), "ylim": self.ax.get_ylim(),
        }

    def _on_motion(self, event):
        pan = self._pan
        if pan is None:
            if self._enable_hover:
                self._on_hover(event)
            return
        if event.x is None or event.y is None:
            return
        dx, dy = event.x - pan["x"], event.y - pan["y"]
        if not pan["moved"]:
            if np.hypot(dx, dy) < DRAG_THRESHOLD_PX:
                return
            pan["moved"] = True
            self._set_cursor(cursors.MOVE)
        bbox = self.ax.bbox
        if bbox.width <= 0 or bbox.height <= 0:
            return
        (x0, x1), (y0, y1) = pan["xlim"], pan["ylim"]
        sx = (x1 - x0) / bbox.width
        sy = (y1 - y0) / bbox.height
        self.ax.set_xlim(x0 - dx * sx, x1 - dx * sx)
        self.ax.set_ylim(y0 - dy * sy, y1 - dy * sy)
        if self.canvas:
            self.canvas.draw_idle()

    def _on_release(self, event):
        pan, self._pan = self._pan, None
        if pan is None or pan["button"] != event.button:
            return
        if pan["moved"]:
            self._set_cursor(cursors.POINTER)
            return
        self._on_click(event)

    def _on_scroll(self, event):
        """滚轮以鼠标位置为中心缩放：向上放大，向下缩小。"""
        if event.inaxes != self.ax or event.xdata is None or not event.step:
            return
        self.zoom_at(event.xdata, event.ydata, ZOOM_STEP ** -event.step)

    def zoom_at(self, x: float, y: float, scale: float):
        """以 (x, y) 为中心缩放视图，scale < 1 放大，> 1 缩小。"""
        if not (np.isfinite(x) and np.isfinite(y) and np.isfinite(scale) and scale > 0):
            return
        x0, x1 = self.ax.get_xlim()
        y0, y1 = self.ax.get_ylim()
        nx0, nx1 = x - (x - x0) * scale, x + (x1 - x) * scale
        ny0, ny1 = y - (y - y0) * scale, y + (y1 - y) * scale
        min_x = max(1e-9, max(abs(x0), abs(x1)) * 1e-12)
        min_y = max(1e-9, max(abs(y0), abs(y1)) * 1e-12)
        if not (np.isfinite(nx0) and np.isfinite(nx1) and np.isfinite(ny0) and np.isfinite(ny1)):
            return
        if abs(nx1 - nx0) < min_x or abs(ny1 - ny0) < min_y:
            return
        self.ax.set_xlim(nx0, nx1)
        self.ax.set_ylim(ny0, ny1)
        if self.canvas:
            self.canvas.draw_idle()

    def reset_view(self):
        """恢复到绘图完成时的完整视图。"""
        if self._home_view is None:
            return
        xlim, ylim = self._home_view
        self.ax.set_xlim(xlim)
        self.ax.set_ylim(ylim)
        if self.canvas:
            self.canvas.draw_idle()

    def _save_home_view(self):
        self._home_view = (self.ax.get_xlim(), self.ax.get_ylim())

    def _set_cursor(self, cursor):
        if self.canvas is not None:
            try:
                self.canvas.set_cursor(cursor)
            except Exception:
                pass

    def _on_hover(self, event):
        """鼠标悬停事件 - 显示坐标（限速：最多 30 fps，约 33 ms/帧）"""
        if event.inaxes != self.ax or event.xdata is None or event.ydata is None:
            return
        now = time.perf_counter()
        if now - self._last_hover_time < 0.033:   # 低于 33 ms 直接跳过
            return
        self._last_hover_time = now
        x, y = event.xdata, event.ydata
        self.ax.set_title(f"X: {x:.3f}, Y: {y:.3f}", fontsize=9, loc='right', color='gray')
        if self.canvas:
            self.canvas.draw_idle()

    def _find_triangle_at(self, x: float, y: float) -> Optional[Triangle]:
        """向量化查找包含点 (x, y) 的三角形（先用 AABB 粗筛再算重心坐标）。"""
        if self._pick_xy is None or not len(self._pick_xy):
            return None
        if not (np.isfinite(x) and np.isfinite(y)):
            return None
        if self._pick_bounds is not None and len(self._pick_bounds[0]) == len(self._pick_xy):
            xmin, xmax, ymin, ymax = self._pick_bounds
            eps = 1e-12
            cand = np.nonzero(
                (x >= xmin - eps) & (x <= xmax + eps) & (y >= ymin - eps) & (y <= ymax + eps)
            )[0]
            if not len(cand):
                return None
            sub = self._pick_xy[cand]
        else:
            cand = None
            sub = self._pick_xy
        p0, p1, p2 = sub[:, 0], sub[:, 1], sub[:, 2]
        denom = (p1[:, 1] - p2[:, 1]) * (p0[:, 0] - p2[:, 0]) + (p2[:, 0] - p1[:, 0]) * (p0[:, 1] - p2[:, 1])
        with np.errstate(divide="ignore", invalid="ignore"):
            a = ((p1[:, 1] - p2[:, 1]) * (x - p2[:, 0]) + (p2[:, 0] - p1[:, 0]) * (y - p2[:, 1])) / denom
            b = ((p2[:, 1] - p0[:, 1]) * (x - p2[:, 0]) + (p0[:, 0] - p2[:, 0]) * (y - p2[:, 1])) / denom
        c = 1 - a - b
        tol = -1e-9
        hits = np.nonzero((np.abs(denom) > 1e-12) & (a >= tol) & (b >= tol) & (c >= tol))[0]
        if not len(hits):
            return None
        idx = int(cand[hits[0]]) if cand is not None else int(hits[0])
        return self._pick_tris[idx]

    def _style_axes(self):
        """Apply survey-drawing paper colors after ax.clear()."""
        self.fig.patch.set_facecolor(COLORS["sheet"])
        self.ax.set_facecolor(COLORS["sheet"])
        self.ax.tick_params(colors=COLORS["ink"], labelsize=9)
        self.ax.xaxis.label.set_color(COLORS["ink"])
        self.ax.yaxis.label.set_color(COLORS["ink"])
        self.ax.title.set_color(COLORS["ink"])
        for spine in self.ax.spines.values():
            spine.set_edgecolor(COLORS["rule"])
        _configure_coord_axes(self.ax)
    
    def _remove_colorbar(self):
        """在重建坐标轴前移除旧颜色条，避免重复创建额外坐标轴。"""
        if getattr(self, '_colorbar', None) is not None:
            try:
                self._colorbar.remove()
            except Exception:
                pass
            self._colorbar = None

    def _invalidate_result_cache(self):
        """坐标轴被清空后，缓存的 artist 已失效，必须一并清除。

        否则 plot_result 的快速路径会去操作已经被 ax.clear() 销毁的 artist。
        """
        self._current_result = None
        self._cached_result_id = None
        self._cached_points_id = None
        self._cached_points = None
        self._cached_points_len = 0
        self._artist_cut = None
        self._artist_fill = None
        self._artist_tin = None
        self._artist_contour_lines = []
        self._artist_scatter = None
        self._artist_boundary = None
        self._artist_breaklines = None
        self._artist_levels = None
        self._highlight_artists = []
        self._pick_xy = None
        self._pick_bounds = None
        self._pick_tris = []
        self._home_view = None
        if self._result_legend is not None:
            try:
                self._result_legend.remove()
            except Exception:
                pass
            self._result_legend = None
        self._legend_handles = []

    def plot_result(self, result: CalculationResult,
                    points: List[SurveyPoint],
                    show_tin: bool = True,
                    show_contour: bool = True,
                    show_points: bool = True,
                    show_boundary: bool = True,
                    show_legend: bool = True,
                    show_breaklines: bool = True,
                    show_levels: bool = True):
        """绘制完整计算结果。

        result 未变时只切换 artist 可见性（毫秒级），跳过全量重建。
        result 变化时全量重建并缓存 artist 供后续复用。
        """
        if result is None:
            self._remove_colorbar()
            self.ax.clear()
            self._style_axes()
            self._invalidate_result_cache()
            self.selected_triangle = None
            self.ax.text(0.5, 0.5, '无计算结果', ha='center', va='center',
                         transform=self.ax.transAxes, color=COLORS["dim"])
            if self.canvas:
                self.canvas.draw_idle()
            return

        points_len = len(points) if points is not None else 0
        # 用直接对象身份 + 长度比较，避免 id() 在 GC 后复用或原列表就地修改造成的误判
        same_result = (
            self._current_result is result
            and self._cached_points is points
            and self._cached_points_len == points_len
        )

        if same_result:
            # -------- 快速路径：切换可见性 --------
            if self._artist_cut is not None:
                self._artist_cut.set_visible(True)
            if self._artist_fill is not None:
                self._artist_fill.set_visible(True)
            if self._artist_tin is not None:
                self._artist_tin.set_visible(show_tin)
            for line in self._artist_contour_lines:
                line.set_visible(show_contour)
            if self._artist_scatter is not None:
                self._artist_scatter.set_visible(show_points)
                if self._colorbar is not None:
                    self._colorbar.ax.set_visible(show_points)
            if self._artist_boundary is not None:
                self._artist_boundary.set_visible(show_boundary)
            if self._artist_breaklines is not None:
                self._artist_breaklines.set_visible(show_breaklines)
            if self._artist_levels is not None:
                self._artist_levels.set_visible(show_levels)
            # 图例同步（支持首次隐藏、后续切回显示）
            if show_legend and self._result_legend is None and self._legend_handles:
                self._set_result_legend_columns(len(self._legend_handles))
                self._fit_result_legend()
            if self._result_legend is not None:
                self._result_legend.set_visible(show_legend)
            if self.canvas:
                self.canvas.draw_idle()
            return

        # -------- 全量重建路径 --------
        self._remove_colorbar()
        self.ax.clear()
        self._style_axes()
        self._invalidate_result_cache()
        self._current_result = result
        self._cached_result_id = id(result)
        self._cached_points_id = id(points)
        self._cached_points = points
        self._cached_points_len = points_len

        artists = draw_result(self.ax, result, points, result.boundary_points, self.colors, fine=False)
        self._artist_cut = artists["cut"]
        self._artist_fill = artists["fill"]
        self._artist_tin = artists["tin"]
        self._artist_contour_lines = [artists["zero"]] if artists["zero"] is not None else []
        self._artist_scatter = artists["scatter"]
        self._artist_boundary = artists["boundary"]
        self._artist_breaklines = artists["breaklines"]
        self._artist_levels = artists["levels"]
        if self._artist_levels is not None:
            self._artist_levels.set_visible(show_levels)
        self._pick_tris = artists["pick_tris"]
        self._pick_xy = artists["pick_xy"]
        if self._pick_xy is not None and len(self._pick_xy):
            self._pick_bounds = (
                self._pick_xy[:, :, 0].min(axis=1),
                self._pick_xy[:, :, 0].max(axis=1),
                self._pick_xy[:, :, 1].min(axis=1),
                self._pick_xy[:, :, 1].max(axis=1),
            )

        if self._artist_tin is not None:
            self._artist_tin.set_visible(show_tin)
        for line in self._artist_contour_lines:
            line.set_visible(show_contour)
        if self._artist_scatter is not None:
            self._artist_scatter.set_visible(show_points)
            self._colorbar = self.fig.colorbar(self._artist_scatter, ax=self.ax, shrink=0.8,
                                               label=f'{natural_label(result)} (m)')
            _configure_colorbar_ticks(self._colorbar)
            self._colorbar.ax.set_visible(show_points)
        if self._artist_boundary is not None:
            self._artist_boundary.set_visible(show_boundary)
        if self._artist_breaklines is not None:
            self._artist_breaklines.set_visible(show_breaklines)

        if self.selected_triangle is not None and any(t is self.selected_triangle for t in self._pick_tris):
            self.highlight_triangle(self.selected_triangle)
        else:
            self.selected_triangle = None

        self._legend_handles = list(artists["legend"])
        if show_legend and self._legend_handles:
            # 图例放在坐标轴下方一行，不遮挡边界角上的挖填区域。用图级图例的 outside 位置，
            # 由约束布局给它留出高度；固定偏移在图较矮时会和 X 轴标题叠在一起。
            # 靠右对齐：左下角留给计算页浮在图上的“重置视图”按钮
            self._set_result_legend_columns(len(self._legend_handles))
            self._fit_result_legend()
        cut_v = _safe_float(getattr(result, "total_cut", 0.0))
        fill_v = _safe_float(getattr(result, "total_fill", 0.0))
        net_v = _safe_float(getattr(result, "net_volume", 0.0))
        self.ax.set_title(
            f'土方计算结果 - 挖方:{cut_v:.1f}m³  填方:{fill_v:.1f}m³  净:{net_v:.1f}m³',
            fontsize=11, pad=6)
        self._save_home_view()

        if self.canvas:
            self.canvas.draw_idle()

    def highlight_triangle(self, tri: Triangle):
        """高亮显示三角形（只保留一个高亮）"""
        for artist in self._highlight_artists:
            try:
                artist.remove()
            except (ValueError, NotImplementedError):
                pass
        self._highlight_artists = []
        if not tri or not tri.vertex_points or len(tri.vertex_points) < 3:
            return
        verts = np.array([[float(p.x), float(p.y)] for p in tri.vertex_points[:3]], dtype=float)
        if not np.isfinite(verts).all():
            return
        poly = Polygon(verts, closed=True, facecolor='none',
                       edgecolor=self.colors['selected'], linewidth=3, zorder=10)
        self.ax.add_patch(poly)

        cx = float(np.mean(verts[:, 0]))
        cy = float(np.mean(verts[:, 1]))
        area_v = _safe_float(getattr(tri, "area", 0.0))
        cut_v = _safe_float(getattr(tri, "cut_volume", 0.0))
        fill_v = _safe_float(getattr(tri, "fill_volume", 0.0))
        info = f"Δ{tri.id}\n面积:{area_v:.1f}m²\n挖:{cut_v:.1f} 填:{fill_v:.1f}"
        note = self.ax.annotate(info, (cx, cy), fontsize=8,
                                bbox=dict(boxstyle='round,pad=0.3', facecolor=COLORS["zero"],
                                          alpha=0.9, edgecolor=self.colors['selected']),
                                ha='center', va='center', zorder=11, color=COLORS["white"])
        self._highlight_artists = [poly, note]

    def plot_points_only(self, points: List[SurveyPoint]):
        """仅绘制测量点 (用于数据导入预览)"""
        self._remove_colorbar()
        self.ax.clear()
        self._style_axes()
        self._invalidate_result_cache()
        self.selected_triangle = None
        valid_pts, xs, ys, zs = _finite_xyz_points(points)
        if not valid_pts:
            self.ax.text(0.5, 0.5, '无数据' if not points else '无有效测量点数据', ha='center', va='center',
                         transform=self.ax.transAxes, color=COLORS["dim"])
            if self.canvas:
                self.canvas.draw_idle()
            return

        norm = _safe_color_norm(zs)
        large = len(valid_pts) > RASTERIZE_TRIANGLES
        scatter = self.ax.scatter(
            xs, ys, c=zs, cmap='terrain', norm=norm,
            s=12 if large else 30,
            edgecolors='none' if large else 'white',
            linewidth=0.0 if large else 0.5,
            rasterized=large,
        )
        self._colorbar = self.fig.colorbar(scatter, ax=self.ax, label='高程 (m)')
        _configure_colorbar_ticks(self._colorbar)

        # 标注点号
        for p in valid_pts[::max(1, len(valid_pts) // 50)]:  # 避免太多标注
            self.ax.annotate(p.id, (p.x, p.y), fontsize=7,
                             xytext=(2, 2), textcoords='offset points')

        self.ax.set_aspect('equal')
        self.ax.autoscale_view()
        _pad_degenerate_limits(self.ax)
        self.ax.set_xlabel('X 坐标 (m)')
        self.ax.set_ylabel('Y 坐标 (m)')
        self.ax.set_title(f'测量点分布 - 共 {len(valid_pts)} 个点')
        self.ax.grid(True, linestyle=':', alpha=0.3)
        self._save_home_view()
        if self.canvas:
            self.canvas.draw_idle()

    # 边界顶点多于这个数时（如圆弧折线化后的边界）缩小顶点标记、不再标序号
    BOUNDARY_MARKER_LIMIT = 80
    BOUNDARY_NUMBER_LIMIT = 40
    # 视野内的测点不超过这个数时才标点号，避免全图挤成一片
    MAX_POINT_LABELS = 150

    def plot_boundary_edit(self, points: List[SurveyPoint],
                           boundary: List[Tuple[float, float]],
                           current_point: Optional[Tuple[float, float]] = None,
                           view: Optional[Tuple[Tuple[float, float], Tuple[float, float]]] = None,
                           selected: Optional[int] = None,
                           backdrop=None,
                           crossings=(),
                           duplicates=(),
                           hull=None,
                           breaklines: Optional[List[Breakline]] = None,
                           drawing: Optional[List[Tuple[float, float]]] = None,
                           title: str = '边界编辑模式 - 左键添加点，右键结束',
                           holes: Optional[List[List[Tuple[float, float]]]] = None,
                           drawing_hole: Optional[List[Tuple[float, float]]] = None):
        """边界编辑模式绘制。

        view：(xlim, ylim) 时保持这个视野，否则显示测点和边界的全图。
        backdrop：CAD 底图的线（每条是点列），画在最底层，不参与“全图”的范围。
        crossings / duplicates：交叉的边、重合的顶点，标红提示。
        hull：测点覆盖范围（凸包）；给出时画虚线，并把边界伸出覆盖范围的部分打斜线。
        breaklines / drawing：已有特征线及当前绘制的特征线顶点。
        holes / drawing_hole：已完成及当前绘制的挖空区。
        """
        self._remove_colorbar()
        self.ax.clear()
        self._style_axes()
        self._invalidate_result_cache()
        self.selected_triangle = None
        self._boundary_preview_artists = None
        self._boundary_artists = None
        self._point_label_artists = []
        self._backdrop_highlight = None
        if backdrop:
            valid_backdrop = []
            for line in backdrop:
                if line is None or len(line) < 2:
                    continue
                arr = np.asarray(line, dtype=float)
                if arr.ndim == 2 and arr.shape[1] >= 2 and np.isfinite(arr[:, :2]).all():
                    valid_backdrop.append(arr[:, :2])
            if valid_backdrop:
                lines = LineCollection(valid_backdrop, colors=COLORS["dim"], linewidths=0.9, alpha=0.55, zorder=0.5)
                self.ax.add_collection(lines, autolim=False)
            self._backdrop_highlight, = self.ax.plot([], [], color=self.colors['selected'], linewidth=3,
                                                     alpha=0.8, zorder=5)
        if points:
            xs = []
            ys = []
            for p in points:
                try:
                    px, py = float(p.x), float(p.y)
                except (AttributeError, TypeError, ValueError):
                    continue
                if math.isfinite(px) and math.isfinite(py):
                    xs.append(px)
                    ys.append(py)
            if xs:
                self.ax.scatter(xs, ys, c=self.colors['points'], s=10, alpha=0.45,
                                rasterized=len(xs) > RASTERIZE_TRIANGLES)

        # 绘制边界
        if boundary:
            bx = [p[0] for p in boundary]
            by = [p[1] for p in boundary]
            line, = self.ax.plot(
                bx, by,
                color=self.colors['boundary'],
                marker='o',
                linewidth=2,
                markersize=6 if len(boundary) <= self.BOUNDARY_MARKER_LIMIT else 3,
                label='边界',
            )
            # 闭合预览线
            closing, = self.ax.plot(
                [], [],
                color=self.colors['boundary'],
                linestyle='--',
                linewidth=1,
                alpha=0.5,
            )
            # 起点用方形标出，便于看出连线方向
            start, = self.ax.plot(
                [], [],
                color=self.colors['boundary'],
                marker='s',
                markersize=9,
                linestyle='None',
            )
            chosen, = self.ax.plot(
                [], [],
                marker='o',
                markersize=13,
                markerfacecolor='none',
                markeredgecolor=self.colors['selected'],
                markeredgewidth=2,
                linestyle='None',
            )
            numbers = []
            if len(boundary) <= self.BOUNDARY_NUMBER_LIMIT:
                numbers = [
                    self.ax.annotate(
                        str(index), point, xytext=(6, 6), textcoords='offset points',
                        fontsize=8, color=self.colors['boundary'], fontweight='bold',
                    )
                    for index, point in enumerate(boundary, 1)
                ]
            self._boundary_artists = (line, closing, start, chosen, numbers)
            self.update_boundary_line(boundary, selected, redraw=False)
            self._draw_boundary_problems(boundary, crossings, duplicates, hull)

        lines = breakline_segments(breaklines or [])
        if lines:
            self.ax.add_collection(LineCollection(lines, colors=self.colors['breakline'], linewidths=1.8, zorder=4))
            self.ax.plot([], [], color=self.colors['breakline'], linewidth=1.8, label='特征线')
        if drawing:
            self.ax.plot([p[0] for p in drawing], [p[1] for p in drawing], color=self.colors['breakline'],
                         marker='o', markersize=5, linewidth=1.8, linestyle='--', zorder=6, label='正在绘制的特征线')

        if holes:
            valid_holes = [cleaned for h in holes if len(cleaned := _finite_xy_ring(h)) >= 3]
            if valid_holes:
                self.ax.add_collection(PolyCollection(
                    valid_holes, facecolor='none', edgecolor=self.colors['boundary'], hatch='//', linewidth=1.5,
                ))
                self.ax.plot([], [], color=self.colors['boundary'], linewidth=1.5, label=f'挖空区 {len(valid_holes)} 个')
        if drawing_hole:
            hx = [p[0] for p in drawing_hole]
            hy = [p[1] for p in drawing_hole]
            self.ax.plot(hx, hy, color=self.colors['cut'], marker='s', linewidth=2, markersize=5,
                         label='正在绘制的挖空区')
            if len(drawing_hole) >= 2:
                self.ax.plot([hx[-1], hx[0]], [hy[-1], hy[0]], color=self.colors['cut'],
                             linestyle='--', linewidth=1, alpha=0.5)

        # 当前正在添加的点由可复用 artist 绘制，避免鼠标移动时不断创建新对象。

        # datalim：坐标轴铺满绘图区，比例靠调整显示范围保持，缩放、平移时不留白边
        self.ax.set_aspect('equal', adjustable='datalim')
        self.ax.set_xlabel('X 坐标 (m)')
        self.ax.set_ylabel('Y 坐标 (m)')
        self.ax.set_title(title)
        handles, labels = self.ax.get_legend_handles_labels()
        if labels:
            self.ax.legend()
        self.ax.grid(True, linestyle=':', alpha=0.3)
        self._boundary_preview_artists = self._create_boundary_preview_artists()
        if view is not None:
            self.ax.set_xlim(view[0])
            self.ax.set_ylim(view[1])
        if current_point:
            self.update_boundary_preview(boundary, current_point)
        if self.canvas:
            self.canvas.draw_idle()

    def _draw_boundary_problems(self, boundary, crossings, duplicates, hull):
        """交叉的边、重合的点标红；边界伸出测点覆盖范围的部分打斜线。"""
        count = len(boundary)
        if crossings and count >= 2:
            segments = []
            for i, j in crossings:
                if 0 <= i < count and 0 <= j < count:
                    segments += [[boundary[i], boundary[(i + 1) % count]], [boundary[j], boundary[(j + 1) % count]]]
            if segments:
                self.ax.add_collection(LineCollection(segments, colors=self.colors['cut'], linewidths=3.5, zorder=4,
                                                      label='交叉的连线'))
        if duplicates and count:
            valid_dups = [i for i in duplicates if 0 <= i < count]
            if valid_dups:
                self.ax.plot([boundary[i][0] for i in valid_dups], [boundary[i][1] for i in valid_dups],
                             linestyle='None', marker='x', markersize=13, markeredgewidth=2.5,
                             color=self.colors['cut'], zorder=6, label='重合的点')
        if hull is not None and len(hull) >= 3 and count >= 3:
            clean_hull = _finite_xy_ring(hull)
            clean_boundary = _finite_xy_ring(boundary)
            if len(clean_hull) < 3 or len(clean_boundary) < 3:
                return
            ring = np.asarray(clean_hull + clean_hull[:1], dtype=float)
            self.ax.plot(ring[:, 0], ring[:, 1], color=COLORS["dim"], linestyle='--', linewidth=1.2,
                         zorder=2, label='测点覆盖范围')
            # 裁剪路径 = 大矩形挖去覆盖范围（反向的环是洞），斜线只画在覆盖范围以外
            both = np.vstack([np.asarray(clean_boundary, dtype=float), ring])
            (x0, y0), (x1, y1) = both.min(axis=0), both.max(axis=0)
            pad = max(x1 - x0, y1 - y0) + 1.0
            outer = [(x0 - pad, y0 - pad), (x1 + pad, y0 - pad), (x1 + pad, y1 + pad), (x0 - pad, y1 + pad), (x0 - pad, y0 - pad)]
            hole = [tuple(point) for point in ring[::-1]]
            if signed_area(np.asarray(clean_hull, dtype=float)) < 0:
                hole = [tuple(point) for point in ring]
            codes = [Path.MOVETO] + [Path.LINETO] * 3 + [Path.CLOSEPOLY] \
                + [Path.MOVETO] + [Path.LINETO] * (len(hole) - 2) + [Path.CLOSEPOLY]
            outside = Polygon(clean_boundary, closed=True, facecolor='none', edgecolor=self.colors['cut'],
                              hatch='////', linewidth=0, alpha=0.7, zorder=1.5, label='无测点区域（不计方量）')
            self.ax.add_patch(outside)
            outside.set_clip_path(Path(outer + hole, codes), transform=self.ax.transData)

    def highlight_backdrop(self, line):
        """选底图线时，把光标下的那条线高亮。"""
        if self._backdrop_highlight is None:
            return
        if line is None or len(line) == 0:
            self._backdrop_highlight.set_data([], [])
        else:
            data = np.asarray(line, dtype=float)
            if data.ndim != 2 or data.shape[1] < 2:
                self._backdrop_highlight.set_data([], [])
            else:
                self._backdrop_highlight.set_data(data[:, 0], data[:, 1])
        if self.canvas:
            self.canvas.draw_idle()

    def update_boundary_line(self, boundary, selected: Optional[int] = None, redraw: bool = True):
        """只更新边界线、起点、序号和选中标记（拖动顶点时用），不重绘测点。"""
        if not self._boundary_artists or not boundary:
            return
        line, closing, start, chosen, numbers = self._boundary_artists
        line.set_data([p[0] for p in boundary], [p[1] for p in boundary])
        if len(boundary) >= 2:
            closing.set_data([boundary[-1][0], boundary[0][0]], [boundary[-1][1], boundary[0][1]])
        else:
            closing.set_data([], [])
        start.set_data([boundary[0][0]], [boundary[0][1]])
        if selected is not None and 0 <= selected < len(boundary):
            chosen.set_data([boundary[selected][0]], [boundary[selected][1]])
        else:
            chosen.set_data([], [])
        for label, point in zip(numbers, boundary):
            label.xy = point
        if redraw and self.canvas:
            self.canvas.draw_idle()

    def update_point_labels(self, xy: np.ndarray, ids, enabled: bool = True):
        """视野内测点不多时标出点号（放大后才出现），供“按点号连线”对照。"""
        for artist in self._point_label_artists:
            try:
                artist.remove()
            except (ValueError, NotImplementedError):
                pass
        self._point_label_artists = []
        if enabled and xy is not None and len(xy):
            x0, x1 = sorted(self.ax.get_xlim())
            y0, y1 = sorted(self.ax.get_ylim())
            visible = np.nonzero((xy[:, 0] >= x0) & (xy[:, 0] <= x1) & (xy[:, 1] >= y0) & (xy[:, 1] <= y1))[0]
            if 0 < len(visible) <= self.MAX_POINT_LABELS:
                n_ids = len(ids)
                self._point_label_artists = [
                    self.ax.annotate(
                        str(ids[index]), (xy[index, 0], xy[index, 1]), xytext=(4, -9), textcoords='offset points',
                        fontsize=7, color=COLORS["dim"],
                    )
                    for index in visible if index < n_ids
                ]
        if self.canvas:
            self.canvas.draw_idle()

    def get_view(self) -> Tuple[Tuple[float, float], Tuple[float, float]]:
        return tuple(self.ax.get_xlim()), tuple(self.ax.get_ylim())

    def set_view(self, xlim, ylim):
        self.ax.set_xlim(xlim)
        self.ax.set_ylim(ylim)
        # adjustable='datalim' 下立即同步等比例视野，避免缩放/平移后在 draw_idle 前点击产生 transData 滞后
        if (
            self.ax.get_adjustable() == "datalim"
            and float(self.fig.bbox.width) > 1.0
            and float(self.fig.bbox.height) > 1.0
        ):
            try:
                self.ax.apply_aspect()
            except Exception:
                pass
        if self.canvas:
            self.canvas.draw_idle()

    def zoom_view(self, x: float, y: float, factor: float):
        """以 (x, y) 为中心缩放，factor > 1 为放大。"""
        if not (np.isfinite(x) and np.isfinite(y) and np.isfinite(factor) and factor > 0):
            return
        (x0, x1), (y0, y1) = self.get_view()
        nx0, nx1 = x - (x - x0) / factor, x + (x1 - x) / factor
        ny0, ny1 = y - (y - y0) / factor, y + (y1 - y) / factor
        min_x = max(1e-9, max(abs(x0), abs(x1)) * 1e-12)
        min_y = max(1e-9, max(abs(y0), abs(y1)) * 1e-12)
        if not (np.isfinite(nx0) and np.isfinite(nx1) and np.isfinite(ny0) and np.isfinite(ny1)):
            return
        if abs(nx1 - nx0) < min_x or abs(ny1 - ny0) < min_y:
            return
        self.set_view((nx0, nx1), (ny0, ny1))

    def data_per_pixel(self) -> float:
        """当前视野下一个屏幕像素对应的图上距离（米）；还没画出来时返回 0。"""
        try:
            inverse = self.ax.transData.inverted()
            (ax_, ay), (bx_, by) = inverse.transform([(0.0, 0.0), (1.0, 0.0)])
        except (ValueError, np.linalg.LinAlgError):
            return 0.0
        scale = float(np.hypot(bx_ - ax_, by - ay))
        return scale if np.isfinite(scale) else 0.0

    def _create_boundary_preview_artists(self):
        marker, = self.ax.plot(
            [], [],
            color=self.colors['cut'],
            marker='o',
            markersize=8,
            linestyle='None',
            visible=False,
        )
        guide, = self.ax.plot(
            [], [],
            color=self.colors['cut'],
            linestyle='--',
            linewidth=1,
            visible=False,
        )
        return marker, guide

    def update_boundary_preview(self, boundary, current_point, anchors=None):
        """只更新临时预览 artist，避免鼠标移动时重绘整张图。

        默认从最后一个边界点连到光标（接着往后加点）；anchors 给出两个点时，
        画成“前一点 → 光标 → 后一点”，表示在这条边上插入。
        """
        if not self._boundary_preview_artists:
            return
        marker, guide = self._boundary_preview_artists
        if current_point:
            marker.set_data([current_point[0]], [current_point[1]])
            marker.set_visible(True)
            if anchors:
                guide.set_data([anchors[0][0], current_point[0], anchors[1][0]],
                               [anchors[0][1], current_point[1], anchors[1][1]])
                guide.set_visible(True)
            elif boundary:
                guide.set_data([boundary[-1][0], current_point[0]], [boundary[-1][1], current_point[1]])
                guide.set_visible(True)
            else:
                guide.set_visible(False)
        else:
            marker.set_visible(False)
            guide.set_visible(False)
        if self.canvas:
            self.canvas.draw_idle()

    def close(self):
        """断开画布事件并彻底释放嵌入式 Figure 与缓存引用，防止内存泄漏。"""
        self._disconnect_canvas()
        self._remove_colorbar()
        self._invalidate_result_cache()
        self._boundary_preview_artists = None
        self._boundary_artists = None
        self._point_label_artists = []
        self._backdrop_highlight = None
        self._pan = None
        self.selected_triangle = None
        self.on_triangle_click = None
        close_figure(self.fig)
        self.canvas = None
        self.toolbar = None


RASTERIZE_TRIANGLES = 5000


def breakline_segments(lines: List[Breakline]) -> List[np.ndarray]:
    """特征线的平面折线，供 LineCollection 绘制。"""
    if not lines:
        return []
    result: List[np.ndarray] = []
    for line in lines:
        verts = getattr(line, "vertices", None)
        if not verts or len(verts) < 2:
            continue
        arr = np.array([(float(x), float(y)) for x, y, *_ in verts], dtype=float)
        if arr.ndim == 2 and arr.shape[0] >= 2 and np.isfinite(arr).all():
            result.append(arr)
    return result


def natural_label(result: CalculationResult) -> str:
    """测点散点的含义：与设计面比较时是实测高程，两期对比时是前期高程。"""
    return "前期高程" if getattr(result, "is_compare", False) and not getattr(result, "is_design_tin", False) else "实测高程"


def _unique_tin_segments(mesh_xy: np.ndarray) -> np.ndarray:
    """提取 TIN 唯一无向边，避免共享内边重复绘制（约减少一半线段数）。"""
    edges = np.concatenate([mesh_xy[:, [0, 1]], mesh_xy[:, [1, 2]], mesh_xy[:, [2, 0]]], axis=0)
    p0 = edges[:, 0]
    p1 = edges[:, 1]
    swap = (p0[:, 0] > p1[:, 0]) | ((p0[:, 0] == p1[:, 0]) & (p0[:, 1] > p1[:, 1]))
    ordered = np.empty_like(edges)
    ordered[~swap] = edges[~swap]
    ordered[swap, 0] = p1[swap]
    ordered[swap, 1] = p0[swap]
    # +0.0 统一消除 IEEE 754 中 -0.0 与 +0.0 的字节差异
    flat = np.ascontiguousarray(ordered.reshape(-1, 4) + 0.0)
    row_dtype = np.dtype((np.void, flat.dtype.itemsize * 4))
    _, unique_idx = np.unique(flat.view(row_dtype).ravel(), return_index=True)
    return ordered[unique_idx]


def _result_geometry(result: CalculationResult):
    """整理绘图用的几何数据：挖方/填方多边形、TIN 三角形、零填挖线。"""
    cut, fill, mesh, tris = [], [], [], []
    for tri in (getattr(result, "triangles", None) or ()):
        if getattr(tri, "is_boundary", False) or not getattr(tri, "vertex_points", None) or len(tri.vertex_points) < 3:
            continue
        try:
            verts = [(float(p.x), float(p.y)) for p in tri.vertex_points[:3]]
        except (AttributeError, TypeError, ValueError):
            continue
        if not all(math.isfinite(x) and math.isfinite(y) for x, y in verts):
            continue
        mesh.append(verts)
        tris.append(tri)
        cut_vol = _safe_float(getattr(tri, "cut_volume", 0.0))
        fill_vol = _safe_float(getattr(tri, "fill_volume", 0.0))
        vol = _safe_float(getattr(tri, "volume", 0.0))
        has_cut = cut_vol > 0.0 or vol > 0.0
        has_fill = fill_vol > 0.0 or vol < 0.0
        if tri.cut_polygon or tri.fill_polygon:
            if has_cut:
                cut_poly = _finite_xy_ring(tri.cut_polygon)
                if len(cut_poly) >= 3:
                    cut.append(cut_poly)
            if has_fill:
                fill_poly = _finite_xy_ring(tri.fill_polygon)
                if len(fill_poly) >= 3:
                    fill.append(fill_poly)
        elif has_cut:
            cut.append(verts)
        elif has_fill:
            fill.append(verts)
        # 零高差三角形（cut_volume == 0 且 fill_volume == 0 且 volume == 0）不误归入填方区
    mesh_xy = np.array(mesh, dtype=float).reshape(-1, 3, 2)
    zero_raw = extract_zero_contour_segments(result) if result is not None else []
    zero_clean = [
        seg for seg in zero_raw
        if len(seg) == 2
        and all(math.isfinite(float(pt[0])) and math.isfinite(float(pt[1])) for pt in seg)
    ]
    return cut, fill, mesh_xy, tris, zero_clean


def draw_result(ax, result: CalculationResult, points: List[SurveyPoint],
                boundary: List[Tuple[float, float]], colors: dict, fine: bool) -> dict:
    """在坐标轴上绘制计算结果；界面图与导出图共用。fine=True 为导出用的细线条样式。"""
    cut, fill, mesh_xy, tris, zero = _result_geometry(result)
    edge_width = 0.3 if fine else 0.5
    large_mesh = len(mesh_xy) > RASTERIZE_TRIANGLES
    # 导出 PDF/SVG 时，大量三角形按栅格嵌入，文字、边界和零线仍为矢量
    rasterize = fine and large_mesh
    artists = {"cut": None, "fill": None, "tin": None, "zero": None, "scatter": None,
               "boundary": None, "breaklines": None, "levels": None, "legend": [], "pick_tris": tris, "pick_xy": mesh_xy}

    clean_boundary = _finite_xy_ring(boundary)
    clip_patch = None
    if len(clean_boundary) >= 3:
        clip_patch = Polygon(np.asarray(clean_boundary, dtype=float), closed=True, transform=ax.transData)

    # 超大三角网关闭多边形逐边描边与抗锯齿（由去重后的 tin LineCollection 统一绘网线），显著加速并防灰糊
    poly_edge = 'none' if large_mesh else colors['tin']
    poly_lw = 0.0 if large_mesh else edge_width
    for key, polygons, label in (("cut", cut, "挖方区"), ("fill", fill, "填方区")):
        if not polygons:
            continue
        collection = PolyCollection(
            polygons, facecolor=colors[key], edgecolor=poly_edge,
            alpha=0.7, linewidth=poly_lw, antialiased=not large_mesh,
        )
        collection.set_rasterized(rasterize)
        ax.add_collection(collection)
        artists[key] = collection
        artists["legend"].append(Patch(facecolor=colors[key], edgecolor=colors['tin'], label=label))

    if len(mesh_xy):
        segments = _unique_tin_segments(mesh_xy)
        tin = LineCollection(
            segments, colors=colors['tin'], linewidths=0.2 if fine else 0.3,
            alpha=0.4 if fine else 0.5, antialiased=not large_mesh,
        )
        tin.set_rasterized(rasterize)
        ax.add_collection(tin)
        if clip_patch is not None:
            tin.set_clip_path(clip_patch)
        artists["tin"] = tin

    valid_holes = [cleaned for h in (getattr(result, "holes", None) or ()) if len(cleaned := _finite_xy_ring(h)) >= 3]
    if valid_holes:
        # 挖空区盖在挖填色块和三角网上，表示这里不计方量
        holes = PolyCollection(valid_holes, facecolor=COLORS["sheet"], edgecolor=colors['boundary'],
                               hatch='//', linewidth=1.2 if fine else 1.5, zorder=4)
        ax.add_collection(holes)
        artists["legend"].append(Patch(facecolor=COLORS["sheet"], edgecolor=colors['boundary'], hatch='//',
                                       label='挖空区（不计）'))

    if getattr(result, "contours", None) is not None and result.contours.natural:
        valid_contours = []
        for c in result.contours.natural:
            pts_c = _finite_xy_ring(getattr(c, "polyline", None))
            if len(pts_c) >= 2:
                valid_contours.append((pts_c, bool(getattr(c, "major", False))))
        if valid_contours:
            lines = [pts_c for pts_c, _ in valid_contours]
            widths = [(1.0 if fine else 1.2) if major else (0.4 if fine else 0.6)
                      for _, major in valid_contours]
            artists["levels"] = LineCollection(lines, colors=colors['contour'], linewidths=widths, zorder=4.5)
            ax.add_collection(artists["levels"])
            interval_v = _safe_float(getattr(result.contours, "interval", 0.0))
            artists["legend"].append(Line2D([], [], color=colors['contour'], linewidth=1,
                                            label=f'等高线（{interval_v:g} m）'))

    if getattr(result, "sections", None) is not None and result.sections.sections:
        valid_secs = [
            (s.start, s.end) for s in result.sections.sections
            if len(_finite_xy_ring((s.start, s.end))) == 2
        ]
        if valid_secs:
            section_lines = LineCollection(valid_secs,
                                           colors=colors['boundary'], linewidths=0.6, linestyles=':', zorder=4.6)
            if clip_patch is not None:
                section_lines.set_clip_path(clip_patch)
            ax.add_collection(section_lines)
            artists["sections"] = section_lines

    if zero:
        artists["zero"] = LineCollection(zero, colors=colors['zero'], linewidths=1.5 if fine else 2, zorder=6)
        ax.add_collection(artists["zero"])
        artists["legend"].append(Line2D([], [], color=colors['zero'], linewidth=2, label='零填挖线'))

    valid_pts, xs, ys, zs = _finite_xyz_points(points)
    if valid_pts:
        norm = _safe_color_norm(zs)
        large_pts = len(valid_pts) > RASTERIZE_TRIANGLES
        scatter_rasterize = rasterize or (fine and large_pts)
        artists["scatter"] = ax.scatter(
            xs, ys, c=zs, cmap='terrain', norm=norm,
            s=(10 if large_pts else (15 if fine else 20)),
            edgecolors='none' if large_pts else 'white',
            linewidth=0.0 if large_pts else (0.3 if fine else 0.5),
            zorder=5,
            rasterized=scatter_rasterize,
        )

    lines = breakline_segments(list(getattr(result, "breaklines", None) or ()) + list(getattr(result, "compare_breaklines", None) or ()))
    if lines:
        artists["breaklines"] = LineCollection(lines, colors=colors['breakline'], linewidths=1.2 if fine else 1.6,
                                               zorder=7)
        ax.add_collection(artists["breaklines"])
        artists["legend"].append(Line2D([], [], color=colors['breakline'], linewidth=1.6, label='特征线'))
    uncertainty = getattr(result, "uncertainty", None)
    if uncertainty is not None and uncertainty.recommendations:
        rec_xy = [
            (float(r.x), float(r.y)) for r in uncertainty.recommendations
            if math.isfinite(float(r.x)) and math.isfinite(float(r.y))
        ]
        if rec_xy:
            rx = [p[0] for p in rec_xy]
            ry = [p[1] for p in rec_xy]
            artists["recommend"], = ax.plot(rx, ry, linestyle='none', marker='*', markersize=10 if fine else 12,
                                            color=colors['zero'], markeredgecolor='white', markeredgewidth=0.6,
                                            label=f'推荐补测点 {len(rx)} 个', zorder=9)
            artists["legend"].append(artists["recommend"])

    if clean_boundary:
        bx = [p[0] for p in clean_boundary] + [clean_boundary[0][0]]
        by = [p[1] for p in clean_boundary] + [clean_boundary[0][1]]
        artists["boundary"], = ax.plot(bx, by, color=colors['boundary'], linewidth=3 if fine else 2.5,
                                       linestyle='--', label='计算边界', zorder=10)
        artists["legend"].append(artists["boundary"])

    _configure_coord_axes(ax)
    ax.set_aspect('equal')
    ax.autoscale_view()
    _pad_degenerate_limits(ax)
    ax.set_xlabel('X 坐标 (m)', fontsize=12 if fine else 10)
    ax.set_ylabel('Y 坐标 (m)', fontsize=12 if fine else 10)
    ax.grid(True, linestyle=':', alpha=0.3)
    return artists


def draw_section(ax, section, result: CalculationResult, colors: Optional[dict] = None, fine: bool = False):
    """画一个横断面：地面线、设计线（两期对比时为前期、后期地面），挖填部分着色。"""
    colors = colors or dict(PLOT_COLORS)
    is_compare = bool(getattr(result, "is_compare", False))
    is_design_tin = bool(getattr(result, "is_design_tin", False))
    labels = ("前期地面", "后期地面") if is_compare and not is_design_tin else ("地面线", "设计线")
    pieces = getattr(section, "pieces", None) or []
    has_data = False
    if pieces:
        # 合并连续段、用 NaN 断开挖空缺口，并将挖填色块合批为两个 PolyCollection 降低渲染开销
        xs: List[float] = []
        nat_ys: List[float] = []
        des_ys: List[float] = []
        cut_polys: List[List[Tuple[float, float]]] = []
        fill_polys: List[List[Tuple[float, float]]] = []
        prev: Optional[Tuple[float, float, float]] = None
        for piece in pieces:
            s0, s1 = float(piece.s0), float(piece.s1)
            n0, n1 = float(piece.natural0), float(piece.natural1)
            d0, d1 = float(piece.design0), float(piece.design1)
            if not (np.isfinite(s0) and np.isfinite(s1) and np.isfinite(n0)
                    and np.isfinite(n1) and np.isfinite(d0) and np.isfinite(d1)):
                continue
            if prev is not None and (
                abs(prev[0] - s0) <= 1e-9 and abs(prev[1] - n0) <= 1e-9 and abs(prev[2] - d0) <= 1e-9
            ):
                xs.append(s1)
                nat_ys.append(n1)
                des_ys.append(d1)
            else:
                if xs:
                    xs.append(np.nan)
                    nat_ys.append(np.nan)
                    des_ys.append(np.nan)
                xs.extend((s0, s1))
                nat_ys.extend((n0, n1))
                des_ys.extend((d0, d1))
            prev = (s1, n1, d1)

            diff0 = n0 - d0
            diff1 = n1 - d1
            if diff0 >= 0.0 and diff1 >= 0.0:
                if diff0 > 0.0 or diff1 > 0.0:
                    cut_polys.append([(s0, d0), (s0, n0), (s1, n1), (s1, d1)])
            elif diff0 <= 0.0 and diff1 <= 0.0:
                if diff0 < 0.0 or diff1 < 0.0:
                    fill_polys.append([(s0, n0), (s0, d0), (s1, d1), (s1, n1)])
            else:
                denom = diff0 - diff1
                if abs(denom) > 0.0:
                    t = diff0 / denom
                    sm = s0 + t * (s1 - s0)
                    zm = n0 + t * (n1 - n0)
                    if diff0 > 0.0:
                        cut_polys.append([(s0, d0), (s0, n0), (sm, zm)])
                        fill_polys.append([(sm, zm), (s1, n1), (s1, d1)])
                    else:
                        fill_polys.append([(s0, n0), (s0, d0), (sm, zm)])
                        cut_polys.append([(sm, zm), (s1, d1), (s1, n1)])

        if xs:
            has_data = True
            ax.plot(xs, nat_ys, color=colors['contour'], linewidth=1.2 if fine else 1.5, label=labels[0])
            ax.plot(xs, des_ys, color=colors['boundary'], linewidth=1.0 if fine else 1.2,
                    linestyle='--', label=labels[1])
            if cut_polys:
                ax.add_collection(PolyCollection(
                    cut_polys, facecolor=colors['cut'], edgecolor='none', alpha=0.35, linewidth=0,
                ))
            if fill_polys:
                ax.add_collection(PolyCollection(
                    fill_polys, facecolor=colors['fill'], edgecolor='none', alpha=0.35, linewidth=0,
                ))
    ax.set_title(f"断面 {section.index}  里程 {section.station:.3f} m  "
                 f"挖 {section.cut_area:.2f} m²  填 {section.fill_area:.2f} m²", fontsize=9 if fine else 10)
    ax.set_xlabel("偏距 (m)", fontsize=8 if fine else 9)
    ax.set_ylabel("高程 (m)", fontsize=8 if fine else 9)
    ax.tick_params(labelsize=7 if fine else 8)
    ax.grid(True, linestyle=':', alpha=0.4)
    if has_data:
        ax.legend(fontsize=7 if fine else 8, loc='best')
    else:
        ax.text(0.5, 0.5, "断面不在计算范围内", ha='center', va='center', transform=ax.transAxes)


def create_section_pages(result: CalculationResult, project_name: str, per_page: int = 6) -> List[Figure]:
    """断面图页（A4 竖排，每页若干个断面），供 PDF 计算书使用。"""
    setup_chinese_font()
    if result is None or result.sections is None or not result.sections.sections:
        return []
    per_page = max(1, int(per_page))
    sections = [s for s in result.sections.sections if s.pieces]
    pages: List[Figure] = []
    try:
        for start in range(0, len(sections), per_page):
            fig = Figure(figsize=(8.27, 11.69), dpi=100)
            pages.append(fig)
            FigureCanvasAgg(fig)
            chunk = sections[start:start + per_page]
            for offset, section in enumerate(chunk):
                ax = fig.add_subplot(per_page, 1, offset + 1)
                draw_section(ax, section, result, fine=True)
            fig.suptitle(f"{project_name} 断面图（第 {start // per_page + 1} 页）", fontsize=11)
            fig.tight_layout(rect=(0, 0, 1, 0.97))
        return pages
    except Exception:
        for fig in pages:
            close_figure(fig)
        raise


def create_standalone_figure(result: CalculationResult,
                             points: List[SurveyPoint],
                             boundary: List[Tuple[float, float]],
                             project_name: str) -> Figure:
    """创建独立图形用于导出（不经过 pyplot，可在后台线程与无头模式安全使用）。

    导出保存完成后应调用 ``close_figure(fig)`` 释放渲染缓存。
    """
    setup_chinese_font()
    fig = Figure(figsize=(12, 10), dpi=150, facecolor=COLORS["sheet"])
    try:
        FigureCanvasAgg(fig)
        ax = fig.add_subplot(111)
        ax.set_facecolor(COLORS["sheet"])
        artists = draw_result(ax, result, points, boundary, dict(PLOT_COLORS), fine=True)
        if artists["scatter"] is not None:
            cbar = fig.colorbar(artists["scatter"], ax=ax, shrink=0.8, label=f'{natural_label(result)} (m)')
            _configure_colorbar_ticks(cbar)
        cut_v = _safe_float(getattr(result, "total_cut", 0.0))
        fill_v = _safe_float(getattr(result, "total_fill", 0.0))
        net_v = _safe_float(getattr(result, "net_volume", 0.0))
        ax.set_title(
            f'{project_name}\n挖方:{cut_v:.1f}m³  填方:{fill_v:.1f}m³  '
            f'净:{net_v:.1f}m³\n{"比较面" if result.is_compare else "设计高程"}: {result.design_text}',
            fontsize=13, pad=15)
        if artists["legend"]:
            ax.legend(handles=artists["legend"], loc='upper right', fontsize=11, framealpha=0.95)
        fig.tight_layout()
        return fig
    except Exception:
        close_figure(fig)
        raise


def export_standalone_figure(result: CalculationResult,
                             points: List[SurveyPoint],
                             boundary: List[Tuple[float, float]],
                             project_name: str,
                             filepath,
                             dpi: int = 300,
                             bbox_inches: str = 'tight',
                             **savefig_kwargs) -> None:
    """创建独立成果图、保存到指定路径并确保在 finally 中关闭释放 Figure。"""
    fig = create_standalone_figure(result, points, boundary, project_name)
    try:
        fig.savefig(filepath, dpi=dpi, bbox_inches=bbox_inches, **savefig_kwargs)
    finally:
        close_figure(fig)
