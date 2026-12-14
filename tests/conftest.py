"""测试公共夹具。"""
from __future__ import annotations

import gc
import importlib.machinery
import os
import sys
import time
import types
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    import tkinter as tk

# Windows 上同一进程反复创建 Tk 根窗口时，Tcl 偶尔会报找不到 init.tcl / tk.tcl
# （文件其实存在），重试即可。只对这一种错误重试，别的 TclError 照常抛出。
TCL_INIT_FLAKE = "Can't find a usable"


def _ensure_local_tests_package() -> None:
    """确保 `from tests.xxx import ...` 指向本仓库 tests/ 目录。

    部分云端环境（如 Colab）的 dist-packages 中可能预装带 `__init__.py` 的第三方 `tests` 包，
    按 PEP 420 规则会遮蔽本仓库无 `__init__.py` 的 `tests/` 命名空间包；
    此处以合法命名空间 ModuleSpec 绑定本地 tests/ 目录，同时保留 `import conftest` 兼容。
    """
    tests_dir = os.path.realpath(os.path.dirname(os.path.abspath(__file__)))
    existing = sys.modules.get("tests")
    if existing is not None:
        existing_paths = getattr(existing, "__path__", None)
        if existing_paths is not None and any(
            os.path.realpath(os.fspath(p)) == tests_dir
            for p in existing_paths
            if isinstance(p, (str, os.PathLike))
        ):
            return

    spec = importlib.machinery.ModuleSpec("tests", None, is_package=True)
    spec.submodule_search_locations = [tests_dir]
    pkg = types.ModuleType("tests")
    pkg.__path__ = [tests_dir]
    pkg.__package__ = "tests"
    pkg.__loader__ = None
    pkg.__spec__ = spec
    sys.modules["tests"] = pkg


_ensure_local_tests_package()


def pytest_configure(config: pytest.Config) -> None:
    """注册自定义 pytest 标记，支持无头环境下通过 -m 'not gui' 过滤界面用例。"""
    _ensure_local_tests_package()
    config.addinivalue_line(
        "markers",
        "gui: 依赖 Tkinter/GUI 主窗口的测试用例，无头环境可通过 -m 'not gui' 跳过",
    )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """兜底为所有请求 main_window 夹具的用例补打 gui 标记，防止新增隐藏 GUI 用例漏标。"""
    gui_marker = pytest.mark.gui
    for item in items:
        if "main_window" in getattr(item, "fixturenames", ()):
            if item.get_closest_marker("gui") is None:
                item.add_marker(gui_marker)


def _load_app_main() -> Any:
    """延迟导入主程序模块，避免无头非 GUI 测试加载 conftest 时提前触发 TkAgg 后端。"""
    module = globals().get("app_main")
    if module is None:
        import main as module

        globals()["app_main"] = module
    return module


def __getattr__(name: str) -> Any:
    """向后兼容通过 conftest.app_main 注入 mock 的既有测试（如 test_window_fixture.py）。"""
    if name == "app_main":
        return _load_app_main()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def hide_window(window: tk.Tk) -> None:
    """让测试窗口不出现在屏幕上。

    macOS 的 Tk 有个问题：在被 withdraw 的、非第一个根窗口里创建 Canvas 内嵌控件
    （计算页的可滚动设置栏就是这样实现的），事件循环会停不下来。所以 macOS 上不用
    withdraw，而是把窗口设为全透明并移到屏幕外——窗口仍处于“已显示”状态。
    """
    if sys.platform == "darwin":
        window.attributes("-alpha", 0.0)
        window.geometry("+30000+30000")
    else:
        window.withdraw()


def create_main_window(attempts: int = 4, delay: float = 0.5, hidden: bool = True):
    """创建主窗口（默认不可见），遇到 Tcl 初始化的偶发错误时重试。

    排版测试需要窗口按真实尺寸显示才能量控件大小，传 hidden=False。
    """
    import tkinter as tk

    app_main = _load_app_main()
    for attempt in range(1, attempts + 1):
        try:
            window = app_main.MainApplication()
        except tk.TclError as error:
            if TCL_INIT_FLAKE not in str(error) or attempt == attempts:
                raise
            time.sleep(delay)
            continue
        if hidden:
            hide_window(window)
        return window


def destroy_main_window(window: Any) -> None:
    """在主线程排空事件、释放主题图像并销毁窗口，避免跨线程 GC 触发 Tk/PhotoImage 析构告警。"""
    import tkinter as tk

    if window is None:
        return
    try:
        window.update_idletasks()
        window.update()
    except tk.TclError:
        pass
    try:
        theme_images = getattr(window, "_theme_images", None)
        if isinstance(theme_images, list):
            theme_images.clear()
    except Exception:
        pass
    try:
        window.destroy()
    except tk.TclError:
        pass


@pytest.fixture
def main_window(tmp_path, monkeypatch):
    """不可见的主窗口；最近工程列表写到临时目录，不碰用户的真实记录。"""
    import main as app_main

    globals()["app_main"] = app_main
    monkeypatch.setenv("TIN_EARTHWORK_RECENT", str(tmp_path / "recent.json"))
    window = create_main_window()
    try:
        yield window
    finally:
        destroy_main_window(window)
        window = None
        gc.collect()
