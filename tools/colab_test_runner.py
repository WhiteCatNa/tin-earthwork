#!/usr/bin/env python3
"""Google Colab 云端测试编排脚本（tin-earthwork 专用隔离工作流）。

安全红线（硬编码保护）：
1. 严禁在本地 Mac 执行任何编译、pytest 或 GUI 测试；本地仅做轻量源码打包与调用 Colab CLI。
2. 所有 colab 命令强制使用隔离配置 `--config /tmp/tin_colab_opt.json` 与固定会话名 `tin-opt-test`。
3. 严禁调用 `colab stop --all`，严禁触碰用户已有会话（如 rl-gpu-1 / rl-gpu-2 / [?] 会话）。
4. 源码打包严格白名单，绝不访问 `cpp/build/`（含 iCloud SF_DATALESS 文件）或 `.git/`、`dist/`、`docs/`、`tools/`。
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import time
from pathlib import Path
from typing import Iterable, Sequence

# ---------- 固定安全常量 ----------
COLAB_BIN = "/Users/jiangzhiwei/.local/bin/colab"
COLAB_CONFIG = "/tmp/tin_colab_opt.json"
SESSION_NAME = "tin-opt-test"

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCAL_BUNDLE_PATH = Path("/tmp/tin_src_bundle.tar.gz")
MAX_BUNDLE_BYTES = 5 * 1024 * 1024  # 5 MB 硬上限

REMOTE_BUNDLE_PATH = "/content/tin_src_bundle.tar.gz"
REMOTE_REPO_DIR = "/content/tin-earthwork"
REMOTE_CPP_BUILD = "/content/cpp_build"
REMOTE_CLI_SMOKE_OUT = "/content/cli_smoke_out"
REMOTE_E2E_OUT = "/content/e2e_out"

STATUS_SENTINEL = "__COLAB_RUNNER_STATUS__=OK"
SF_DATALESS_FLAG = 0x40000000  # macOS iCloud dataless file flag

# 最小源码与测试集白名单（严禁包含 cpp/build、.git、dist、docs、tools）
BUNDLE_WHITELIST: tuple[str, ...] = (
    "core",
    "utils",
    "gui",
    "cpp/CMakeLists.txt",
    "cpp/src",
    "cpp/tests",
    "cpp/third_party",
    "tests",
    "main.py",
    "run_full_test.py",
    "version.py",
    "pytest.ini",
    "requirements.txt",
    "requirements-dev.txt",
    "test_data_1000.xlsx",
)

EXCLUDED_DIR_NAMES: frozenset[str] = frozenset({
    ".git",
    "build",
    "dist",
    "docs",
    "tools",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
})

EXCLUDED_FILE_SUFFIXES: tuple[str, ...] = (".pyc", ".pyo")

# 11 个纯 GUI 测试文件（与 docs/verification_report_20261212.md §4.2 一致）
PURE_GUI_TEST_FILES: tuple[str, ...] = (
    "tests/gui_stress_test.py",
    "tests/test_boundary_editor.py",
    "tests/test_calculation_frame.py",
    "tests/test_gui_breaklines.py",
    "tests/test_gui_flow.py",
    "tests/test_gui_v20.py",
    "tests/test_gui_v21.py",
    "tests/test_gui_v22.py",
    "tests/test_layout.py",
    "tests/test_theme.py",
    "tests/test_window_fixture.py",
)

# 除 gui_stress_test.py（独立压力脚本）外的 10 个常规 GUI pytest 文件
HEADLESS_GUI_PYTEST_FILES: tuple[str, ...] = tuple(
    p for p in PURE_GUI_TEST_FILES if not p.endswith("gui_stress_test.py")
)


def _log(msg: str) -> None:
    print(f"[colab-runner] {msg}", flush=True)


def _assert_safe_colab_args(args: Sequence[str]) -> None:
    """运行前静态防御：确保永不触发危险命令或污染其他会话。"""
    if not args:
        raise ValueError("colab 子命令不能为空")
    subcmd = args[0]
    if subcmd == "stop":
        if "--all" in args:
            raise RuntimeError("安全红线拦截：严禁执行 `colab stop --all`！")
        if "-s" not in args and "--session" not in args:
            raise RuntimeError("安全红线拦截：`colab stop` 必须显式指定 `-s tin-opt-test`！")
        idx = args.index("-s") if "-s" in args else args.index("--session")
        if idx + 1 >= len(args) or args[idx + 1] != SESSION_NAME:
            raise RuntimeError(f"安全红线拦截：只允许停止专用会话 `{SESSION_NAME}`！")
    if subcmd in {"new", "exec", "upload", "download", "ls", "rm", "status", "restart-kernel"}:
        if "-s" in args:
            target = args[args.index("-s") + 1]
            if target != SESSION_NAME:
                raise RuntimeError(f"安全红线拦截：禁止操作非专用会话 `{target}`！")
        elif "--session" in args:
            target = args[args.index("--session") + 1]
            if target != SESSION_NAME:
                raise RuntimeError(f"安全红线拦截：禁止操作非专用会话 `{target}`！")


def run_colab_cli(
    args: Sequence[str],
    *,
    check: bool = True,
    stream: bool = True,
    timeout: int | None = None,
) -> tuple[int, str]:
    """统一调用带隔离 `--config /tmp/tin_colab_opt.json` 的 Colab CLI。"""
    _assert_safe_colab_args(args)
    if not Path(COLAB_BIN).is_file():
        raise FileNotFoundError(f"未找到 Colab CLI：{COLAB_BIN}")

    cmd = [COLAB_BIN, "--config", COLAB_CONFIG, *args]
    if stream:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        lines: list[str] = []
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                sys.stdout.write(line)
                sys.stdout.flush()
                lines.append(line)
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise RuntimeError(f"Colab CLI 执行超时 ({timeout}s): {' '.join(cmd)}")
        output = "".join(lines)
    else:
        cp = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
        rc = cp.returncode
        output = cp.stdout or ""

    if check and rc != 0:
        raise RuntimeError(
            f"Colab CLI 命令失败 (exit={rc}): {' '.join(cmd)}\n--- output ---\n{output[-2000:]}"
        )
    return rc, output


def exec_remote_python(
    script_body: str,
    *,
    label: str,
    exec_timeout: int = 600,
    stream: bool = True,
) -> str:
    """将 Python 脚本通过 `colab exec -s tin-opt-test -f <file>` 在远端执行并严格校验退出状态。"""
    wrapped = (
        textwrap.dedent(script_body).strip()
        + f"\n\nprint({STATUS_SENTINEL!r}, flush=True)\n"
    )
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix=f"tin_colab_{label}_",
            suffix=".py",
            dir="/tmp",
            delete=False,
        ) as fh:
            fh.write(wrapped)
            tmp_path = Path(fh.name)

        rc, output = run_colab_cli(
            [
                "exec",
                "-s",
                SESSION_NAME,
                "--timeout",
                str(exec_timeout),
                "-f",
                str(tmp_path),
            ],
            check=False,
            stream=stream,
            timeout=exec_timeout + 120 if exec_timeout > 0 else None,
        )
        if rc != 0:
            raise RuntimeError(f"远端脚本 [{label}] 返回非零退出码 (exit={rc})")
        if STATUS_SENTINEL not in output:
            raise RuntimeError(
                f"远端脚本 [{label}] 未输出完成哨兵 `{STATUS_SENTINEL}`，判定远端执行异常！"
            )
        return output
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _is_dataless(path: Path) -> bool:
    st = os.lstat(path)
    return bool(getattr(st, "st_flags", 0) & SF_DATALESS_FLAG)


def _iter_whitelisted_files(repo_root: Path) -> Iterable[tuple[Path, str]]:
    """按严格白名单遍历待打包文件，永不进入 cpp/build 等禁区。"""
    for rel_str in BUNDLE_WHITELIST:
        src = repo_root / rel_str
        if not src.exists():
            raise FileNotFoundError(f"白名单文件/目录缺失：{src}")
        if _is_dataless(src):
            raise RuntimeError(f"安全红线拦截：检测到 iCloud SF_DATALESS 文件：{src}")

        if src.is_file():
            yield src, rel_str
            continue

        for root, dirs, files in os.walk(src, topdown=True, followlinks=False):
            root_path = Path(root)
            # 原地裁剪目录，避免 os.walk 进入禁区
            dirs[:] = sorted(
                d for d in dirs
                if d not in EXCLUDED_DIR_NAMES and not d.startswith("build")
            )
            for fname in sorted(files):
                if fname == ".DS_Store" or fname.startswith("._"):
                    continue
                if fname.endswith(EXCLUDED_FILE_SUFFIXES):
                    continue
                fpath = root_path / fname
                if _is_dataless(fpath):
                    raise RuntimeError(
                        f"安全红线拦截：检测到 iCloud SF_DATALESS 文件：{fpath}"
                    )
                st = os.lstat(fpath)
                if not stat.S_ISREG(st.st_mode):
                    continue
                arcname = fpath.relative_to(repo_root).as_posix()
                yield fpath, arcname


def build_source_bundle(bundle_path: Path = LOCAL_BUNDLE_PATH) -> tuple[int, int]:
    """将最小源码与测试集打包为 tar.gz（严格 < 5 MB）。"""
    t0 = time.monotonic()
    file_count = 0
    tmp_bundle = bundle_path.with_suffix(".gz.tmp")
    with tarfile.open(tmp_bundle, "w:gz", compresslevel=6) as tf:
        for fpath, arcname in _iter_whitelisted_files(REPO_ROOT):
            # 再次兜底校验路径中绝无 cpp/build 或 .git
            parts = Path(arcname).parts
            if ".git" in parts or (len(parts) >= 2 and parts[0] == "cpp" and parts[1].startswith("build")):
                raise RuntimeError(f"安全红线拦截：非法打包路径 {arcname}")
            tf.add(fpath, arcname=arcname, recursive=False)
            file_count += 1
    tmp_bundle.replace(bundle_path)
    size_bytes = bundle_path.stat().st_size
    elapsed = time.monotonic() - t0
    size_mb = size_bytes / (1024 * 1024)
    _log(
        f"源码打包完成: {bundle_path} ({file_count} 文件, {size_mb:.2f} MB / {size_bytes:,} B, {elapsed:.2f}s)"
    )
    if size_bytes >= MAX_BUNDLE_BYTES:
        raise RuntimeError(
            f"源码压缩包体积 {size_mb:.2f} MB 超过 5 MB 上限，请检查是否误含大文件！"
        )
    return file_count, size_bytes


def _config_has_session() -> bool:
    cfg = Path(COLAB_CONFIG)
    if not cfg.is_file():
        return False
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
    except Exception:
        return False
    if isinstance(data, dict):
        if SESSION_NAME in data:
            return True
        sessions = data.get("sessions")
        if isinstance(sessions, dict) and SESSION_NAME in sessions:
            return True
    return False


def _probe_session_alive() -> bool:
    if not _config_has_session():
        return False
    try:
        out = exec_remote_python(
            'print("TIN_COLAB_PING_OK", flush=True)',
            label="ping",
            exec_timeout=30,
            stream=False,
        )
        return "TIN_COLAB_PING_OK" in out
    except Exception:
        return False


def _ensure_session() -> bool:
    """复用存活中的 `tin-opt-test`，否则新建纯 CPU 会话。返回 True 表示复用，False 表示新建。"""
    if _probe_session_alive():
        _log(f"复用现有健康 Colab 会话：{SESSION_NAME}（配置：{COLAB_CONFIG}）")
        return True

    if _config_has_session():
        _log(f"检测到 `{SESSION_NAME}` 在 {COLAB_CONFIG} 中已失效，先清理该单会话后重建...")
        run_colab_cli(["stop", "-s", SESSION_NAME], check=False, stream=True, timeout=60)

    _log(f"创建全新纯 CPU Colab 会话：{SESSION_NAME}（隔离配置：{COLAB_CONFIG}）...")
    run_colab_cli(["new", "-s", SESSION_NAME], check=True, stream=True, timeout=180)
    return False


def action_provision(exec_timeout: int = 600) -> None:
    """预热/复用 tin-opt-test VM 并安装 C++20/Python/Xvfb 工具链。"""
    reused = _ensure_session()
    _log("上传 requirements.txt 与 requirements-dev.txt 至 Colab /content/...")
    run_colab_cli(
        ["upload", "-s", SESSION_NAME, str(REPO_ROOT / "requirements.txt"), "/content/requirements.txt"],
        check=True,
        stream=True,
        timeout=120,
    )
    run_colab_cli(
        ["upload", "-s", SESSION_NAME, str(REPO_ROOT / "requirements-dev.txt"), "/content/requirements-dev.txt"],
        check=True,
        stream=True,
        timeout=120,
    )

    remote_script = r"""
import os
import platform
import shutil
import subprocess
import sys


def run_cmd(cmd, *, check=True, env=None):
    print(f">>> $ {' '.join(cmd)}", flush=True)
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
    )
    out_lines = []
    assert proc.stdout is not None
    for line in proc.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        out_lines.append(line)
    rc = proc.wait()
    output = "".join(out_lines)
    if check and rc != 0:
        raise RuntimeError(f"Command failed (exit={rc}): {' '.join(cmd)}")
    return rc, output


def dpkg_installed(pkg):
    r = subprocess.run(
        ["dpkg-query", "-W", "-f=${Status}", pkg],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    return r.returncode == 0 and "install ok installed" in r.stdout


required_apt = ["cmake", "build-essential", "g++", "xvfb", "python3-tk"]
missing_apt = [p for p in required_apt if not dpkg_installed(p)]
optional_apt = ["fonts-wqy-zenhei"]
missing_opt = [p for p in optional_apt if not dpkg_installed(p)]

if missing_apt or missing_opt:
    apt_env = os.environ.copy()
    apt_env["DEBIAN_FRONTEND"] = "noninteractive"
    run_cmd(["apt-get", "update", "-qq"], check=True, env=apt_env)
    if missing_apt:
        run_cmd(
            ["apt-get", "install", "-y", "-qq", "--no-install-recommends", *missing_apt],
            check=True,
            env=apt_env,
        )
    if missing_opt:
        rc, _ = run_cmd(
            ["apt-get", "install", "-y", "-qq", "--no-install-recommends", *missing_opt],
            check=False,
            env=apt_env,
        )
        if rc != 0:
            print("[warn] optional font package fonts-wqy-zenhei not installed; continuing.", flush=True)
else:
    print("[provision] All required apt packages already installed.", flush=True)

# 安装 Python 测试依赖（仅在缺失或不满足最低版本时安装/升级，避免无谓重装 Colab 预装科学栈）
run_cmd(
    [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--upgrade-strategy",
        "only-if-needed",
        "-q",
        "-r",
        "/content/requirements-dev.txt",
    ],
    check=True,
)

# 硬件与工具链体检
cpu_model = "unknown"
try:
    with open("/proc/cpuinfo", "r", encoding="utf-8") as fh:
        for line in fh:
            if line.lower().startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
except OSError:
    pass

mem_total_gb = 0.0
try:
    with open("/proc/meminfo", "r", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("MemTotal:"):
                kb = int(line.split()[1])
                mem_total_gb = kb / (1024 * 1024)
                break
except OSError:
    pass

disk_usage = shutil.disk_usage("/content")
os_pretty = platform.platform()
try:
    with open("/etc/os-release", "r", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("PRETTY_NAME="):
                os_pretty = line.split("=", 1)[1].strip().strip('"')
                break
except OSError:
    pass

_, gxx_ver = run_cmd(["g++", "--version"], check=True)
_, cmake_ver = run_cmd(["cmake", "--version"], check=True)
gxx_line = gxx_ver.splitlines()[0] if gxx_ver.splitlines() else "unknown"
cmake_line = cmake_ver.splitlines()[0] if cmake_ver.splitlines() else "unknown"

# 验证关键 Python 包导入
pkg_versions = {}
for mod_name, label_name in [
    ("pytest", "pytest"),
    ("numpy", "numpy"),
    ("scipy", "scipy"),
    ("pandas", "pandas"),
    ("openpyxl", "openpyxl"),
    ("matplotlib", "matplotlib"),
    ("PIL", "Pillow"),
]:
    mod = __import__(mod_name)
    pkg_versions[label_name] = getattr(mod, "__version__", "installed")

# 冒烟验证 Linux Tk + Xvfb
xvfb_bin = shutil.which("xvfb-run")
tk_xvfb_status = "UNAVAILABLE"
if xvfb_bin:
    rc_tk, out_tk = run_cmd(
        [
            "xvfb-run",
            "-a",
            "-s",
            "-screen 0 1280x800x24",
            sys.executable,
            "-c",
            "import tkinter as tk; r = tk.Tk(); r.update(); r.destroy(); print('TK_XVFB_OK')",
        ],
        check=False,
    )
    tk_xvfb_status = "OK" if (rc_tk == 0 and "TK_XVFB_OK" in out_tk) else f"WARN(rc={rc_tk})"

print("\n========== COLAB VM PROVISION SUMMARY ==========", flush=True)
print(f"OS        : {os_pretty} (kernel {platform.release()})", flush=True)
print(f"CPU       : {cpu_model} ({os.cpu_count()} vCPUs)", flush=True)
print(f"Memory    : {mem_total_gb:.2f} GiB", flush=True)
print(f"Disk /cnt : {disk_usage.free / (1024**3):.1f} GiB free / {disk_usage.total / (1024**3):.1f} GiB total", flush=True)
print(f"GCC       : {gxx_line}", flush=True)
print(f"CMake     : {cmake_line}", flush=True)
print(f"Python    : {sys.version.split()[0]} ({sys.executable})", flush=True)
print(f"Packages  : " + ", ".join(f"{k}={v}" for k, v in pkg_versions.items()), flush=True)
print(f"Xvfb+Tk   : {tk_xvfb_status} (xvfb-run={xvfb_bin})", flush=True)
print("================================================", flush=True)
"""
    _log(f"在 Colab VM 中检查/安装工具链与依赖（session={'reused' if reused else 'new'}）...")
    exec_remote_python(remote_script, label="provision", exec_timeout=exec_timeout)
    _log("Colab VM 预热就绪！")


def action_sync(exec_timeout: int = 300) -> None:
    """打包最新源码上传至 Colab 并在 /content/tin-earthwork 干净解压。"""
    if not _probe_session_alive():
        _log(f"检测到 `{SESSION_NAME}` 未就绪或已过期，自动触发 `--provision` 重建并预热...")
        action_provision(exec_timeout=max(exec_timeout, 600))

    build_source_bundle(LOCAL_BUNDLE_PATH)
    _log(f"上传源码包至 {SESSION_NAME}:{REMOTE_BUNDLE_PATH}...")
    t0 = time.monotonic()
    run_colab_cli(
        ["upload", "-s", SESSION_NAME, str(LOCAL_BUNDLE_PATH), REMOTE_BUNDLE_PATH],
        check=True,
        stream=True,
        timeout=180,
    )
    _log(f"上传完成（{time.monotonic() - t0:.2f}s），正在远端干净解压...")

    remote_script = f"""
import os
import shutil
import tarfile
from pathlib import Path

bundle = Path({REMOTE_BUNDLE_PATH!r})
target = Path({REMOTE_REPO_DIR!r})

if not bundle.is_file():
    raise FileNotFoundError(f"Uploaded bundle missing: {{bundle}}")

if target.exists():
    shutil.rmtree(target)
target.mkdir(parents=True, exist_ok=True)

with tarfile.open(bundle, "r:gz") as tf:
    try:
        tf.extractall(path=target, filter="data")
    except TypeError:
        tf.extractall(path=target)

bundle.unlink(missing_ok=True)

required = [
    "cpp/CMakeLists.txt",
    "core/calculator.py",
    "run_full_test.py",
    "test_data_1000.xlsx",
    "tests/conftest.py",
    "pytest.ini",
]
missing = [p for p in required if not (target / p).is_file()]
if missing:
    raise RuntimeError(f"Synced repo missing required files: {{missing}}")

file_cnt = sum(1 for _ in target.rglob("*") if _.is_file())
print(f"[sync] Extracted cleanly to {{target}} ({{file_cnt}} files verified).", flush=True)
"""
    exec_remote_python(remote_script, label="sync", exec_timeout=exec_timeout)


def action_cpp(
    *,
    time_scale: float = 4.0,
    incremental: bool = False,
    exec_timeout: int = 600,
    save_logs_dir: Path | None = None,
) -> None:
    """在 Colab Linux VM 上编译并验证全部 C++20 目标与测试套件。"""
    if not _probe_session_alive():
        _log(f"检测到 `{SESSION_NAME}` 未就绪或已过期，自动触发 `--provision` 与 `--sync`...")
        action_provision(exec_timeout=exec_timeout)
        action_sync(exec_timeout=min(exec_timeout, 300))

    _log(
        f"开始 Colab C++20 全量编译与测试（TIN_PERF_TIME_SCALE={time_scale}, clean={not incremental}）..."
    )
    remote_script = f"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

repo_dir = Path({REMOTE_REPO_DIR!r})
cpp_src = repo_dir / "cpp"
build_dir = Path({REMOTE_CPP_BUILD!r})
smoke_dir = Path({REMOTE_CLI_SMOKE_OUT!r})
test_xlsx = repo_dir / "test_data_1000.xlsx"
time_scale = {str(time_scale)!r}
clean_build = {not incremental!r}

if not cpp_src.is_dir():
    raise FileNotFoundError(f"C++ source dir not found: {{cpp_src}}. Run --sync first.")


def run_step(title, cmd, *, env=None, capture_only=False):
    print(f"\\n--- [C++] {{title}} ---", flush=True)
    print(f">>> $ {{' '.join(str(c) for c in cmd)}}", flush=True)
    t0 = time.monotonic()
    if capture_only:
        cp = subprocess.run(
            [str(c) for c in cmd],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        elapsed = time.monotonic() - t0
        if cp.stderr:
            sys.stdout.write(cp.stderr)
            sys.stdout.flush()
        if cp.returncode != 0:
            if cp.stdout:
                sys.stdout.write(cp.stdout)
                sys.stdout.flush()
            raise RuntimeError(f"Step '{{title}}' failed (exit={{cp.returncode}})")
        print(f"[ok] {{title}} finished in {{elapsed:.2f}}s", flush=True)
        return cp.stdout, elapsed

    proc = subprocess.Popen(
        [str(c) for c in cmd],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
    )
    lines = []
    assert proc.stdout is not None
    for line in proc.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        lines.append(line)
    rc = proc.wait()
    elapsed = time.monotonic() - t0
    output = "".join(lines)
    if rc != 0:
        raise RuntimeError(f"Step '{{title}}' failed (exit={{rc}})")
    print(f"[ok] {{title}} finished in {{elapsed:.2f}}s", flush=True)
    return output, elapsed


if clean_build and build_dir.exists():
    shutil.rmtree(build_dir)

nproc = str(os.cpu_count() or 2)
run_step(
    "CMake Configure (Release)",
    ["cmake", "-S", cpp_src, "-B", build_dir, "-DCMAKE_BUILD_TYPE=Release"],
)
build_out, build_sec = run_step(
    f"CMake Build (-j{{nproc}})",
    ["cmake", "--build", build_dir, f"-j{{nproc}}"],
)

warn_pat = re.compile(r"(?:^|\\s)[^\\s:]+:\\d+(?::\\d+)?:\\s*warning:|\\bwarning:\\s")
warning_lines = [ln for ln in build_out.splitlines() if warn_pat.search(ln)]
print(f"\\n[build-audit] COMPILER_WARNINGS={{len(warning_lines)}} (build_sec={{build_sec:.2f}}s)", flush=True)
if warning_lines:
    print("[build-audit] Warning details:", flush=True)
    for w in warning_lines:
        print(f"  WARN: {{w}}", flush=True)

test_env = os.environ.copy()
test_env["TIN_PERF_TIME_SCALE"] = time_scale

ctest_out, ctest_sec = run_step(
    "CTest Suite (4/4)",
    ["ctest", "--test-dir", build_dir, "--output-on-failure"],
    env=test_env,
)
core_out, core_sec = run_step(
    "Core Unit Tests (tin_earthwork_tests)",
    [build_dir / "tin_earthwork_tests", test_xlsx],
    env=test_env,
)
ui_out, ui_sec = run_step(
    "Headless ImGui UI Tests (tin_earthwork_ui_tests)",
    [build_dir / "tin_earthwork_ui_tests", test_xlsx],
    env=test_env,
)
bench_out, bench_sec = run_step(
    "AI Benchmark (tin_earthwork_benchmark)",
    [build_dir / "tin_earthwork_benchmark", test_xlsx],
    env=test_env,
)

if smoke_dir.exists():
    shutil.rmtree(smoke_dir)
smoke_dir.mkdir(parents=True, exist_ok=True)

cli_stdout, cli_sec = run_step(
    "CLI Smoke (--balance --sigma-z 0.03 --corr-len 15 --sections 20 --azimuth 15 --prismoidal --svg --json)",
    [
        build_dir / "tin_earthwork_cli",
        "--input",
        test_xlsx,
        "--balance",
        "--sigma-z",
        "0.03",
        "--corr-len",
        "15",
        "--sections",
        "20",
        "--azimuth",
        "15",
        "--prismoidal",
        "--out-dir",
        smoke_dir,
        "--svg",
        "--json",
    ],
    env=test_env,
    capture_only=True,
)
print(cli_stdout, flush=True)

cli_data = json.loads(cli_stdout)
required_keys = ["version", "points", "total_cut", "total_fill", "predicate_stats", "jacobian_uncertainty", "sections"]
missing_keys = [k for k in required_keys if k not in cli_data]
if missing_keys:
    raise RuntimeError(f"CLI JSON missing required keys: {{missing_keys}}")
if not cli_data.get("svg_exported"):
    raise RuntimeError("CLI JSON reported svg_exported=False")

svg_path = smoke_dir / "site_plan.svg"
if not svg_path.is_file() or svg_path.stat().st_size == 0:
    raise RuntimeError(f"Expected non-empty SVG artifact missing: {{svg_path}}")
exported_files = sorted(f.name for f in smoke_dir.iterdir() if f.is_file() and f.stat().st_size > 0)

core_summary = next((ln.strip() for ln in reversed(core_out.splitlines()) if "PASSED" in ln), "PASS")
ui_summary = next((ln.strip() for ln in reversed(ui_out.splitlines()) if "PASS" in ln), "PASS")
bench_summary = next((ln.strip() for ln in reversed(bench_out.splitlines()) if "BENCH" in ln or "parity" in ln), "PASS")
ctest_summary = next((ln.strip() for ln in reversed(ctest_out.splitlines()) if "tests passed" in ln), "PASS")

print("\\n========== COLAB C++20 VERIFICATION SUMMARY ==========", flush=True)
print(f"Build        : SUCCESS ({{build_sec:.2f}}s), COMPILER_WARNINGS={{len(warning_lines)}}", flush=True)
print(f"CTest        : {{ctest_summary}} ({{ctest_sec:.2f}}s)", flush=True)
print(f"Core Tests   : {{core_summary}} ({{core_sec:.2f}}s)", flush=True)
print(f"UI Tests     : {{ui_summary}} ({{ui_sec:.2f}}s)", flush=True)
print(f"Benchmark    : {{bench_summary}} ({{bench_sec:.2f}}s)", flush=True)
print(
    f"CLI Smoke    : version={{cli_data['version']}}, pts={{cli_data['points']}}, "
    f"H0={{cli_data.get('design_elevation')}}, net_ci95={{cli_data['jacobian_uncertainty'].get('net_ci95_m3')}}, "
    f"sections={{cli_data['sections'].get('count')}} (prismoidal={{cli_data['sections'].get('used_prismoidal')}}), "
    f"svg={{svg_path.stat().st_size:,}} B, exports={{len(exported_files)}} files ({{cli_sec:.2f}}s)",
    flush=True,
)
print("======================================================", flush=True)
"""
    output = exec_remote_python(remote_script, label="cpp", exec_timeout=exec_timeout)
    if save_logs_dir is not None:
        save_logs_dir.mkdir(parents=True, exist_ok=True)
        (save_logs_dir / "r3_colab_cpp.log").write_text(output, encoding="utf-8")
        _log(f"已落盘 C++20 原始日志：{save_logs_dir / 'r3_colab_cpp.log'}")


def action_py(*, exec_timeout: int = 600, save_logs_dir: Path | None = None) -> None:
    """在 Colab Linux VM 上运行非 GUI pytest、xvfb 无头 GUI pytest 与 run_full_test.py。"""
    if not _probe_session_alive():
        _log(f"检测到 `{SESSION_NAME}` 未就绪或已过期，自动触发 `--provision` 与 `--sync`...")
        action_provision(exec_timeout=exec_timeout)
        action_sync(exec_timeout=min(exec_timeout, 300))

    _log("开始 Colab Python 全量测试（non-GUI pytest + xvfb-run GUI + run_full_test.py）...")
    remote_script = f"""
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

repo_dir = Path({REMOTE_REPO_DIR!r})
e2e_dir = Path({REMOTE_E2E_OUT!r})
pure_gui_files = {list(PURE_GUI_TEST_FILES)!r}
headless_gui_files = {list(HEADLESS_GUI_PYTEST_FILES)!r}

if not repo_dir.is_dir():
    raise FileNotFoundError(f"Repo dir not found: {{repo_dir}}. Run --sync first.")

os.chdir(repo_dir)


def run_step(title, cmd, *, env=None, check=True, timeout=None):
    print(f"\\n--- [Python] {{title}} ---", flush=True)
    print(f">>> $ {{' '.join(str(c) for c in cmd)}}", flush=True)
    t0 = time.monotonic()
    proc = subprocess.Popen(
        [str(c) for c in cmd],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
        cwd=str(repo_dir),
    )
    lines = []
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            lines.append(line)
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        elapsed = time.monotonic() - t0
        output = "".join(lines)
        msg = f"Step '{{title}}' timed out after {{elapsed:.1f}}s"
        if check:
            raise RuntimeError(msg)
        print(f"[warn] {{msg}}", flush=True)
        return 124, output, elapsed

    elapsed = time.monotonic() - t0
    output = "".join(lines)
    if check and rc != 0:
        raise RuntimeError(f"Step '{{title}}' failed (exit={{rc}})")
    status = "ok" if rc == 0 else f"exit={{rc}}"
    print(f"[{{status}}] {{title}} finished in {{elapsed:.2f}}s", flush=True)
    return rc, output, elapsed


def last_summary_line(text):
    for ln in reversed(text.splitlines()):
        s = ln.strip()
        if s and ("passed" in s or "failed" in s or "error" in s or "no tests" in s):
            return s
    return "(no summary line)"


# (a) 全量非 GUI pytest（忽略 11 个纯 GUI 文件，-m "not gui" 过滤标记的隐藏 GUI 用例，-rs 输出全部 skip 原因）
non_gui_env = os.environ.copy()
non_gui_env["MPLBACKEND"] = "Agg"
non_gui_env["PYTHONPATH"] = str(repo_dir)

non_gui_cmd = [sys.executable, "-m", "pytest", "-m", "not gui", "-q", "-rs"]
for f in pure_gui_files:
    if (repo_dir / f).exists():
        non_gui_cmd.append(f"--ignore={{f}}")

_, non_gui_out, non_gui_sec = run_step(
    "Non-GUI Full Pytest (-m 'not gui', ignoring 11 pure GUI files)",
    non_gui_cmd,
    env=non_gui_env,
    check=True,
)
non_gui_summary = last_summary_line(non_gui_out)

# (b) 云端无头 GUI 测试尝试（xvfb-run -a）
gui_env = os.environ.copy()
gui_env["PYTHONPATH"] = str(repo_dir)
gui_env.pop("MPLBACKEND", None)

xvfb_bin = shutil.which("xvfb-run")
gui_pure_summary = "SKIPPED (xvfb-run missing)"
gui_marked_summary = "SKIPPED (xvfb-run missing)"
gui_pure_rc = -1
gui_marked_rc = -1
gui_pure_out = ""
gui_marked_out = ""

if xvfb_bin:
    existing_gui_files = [f for f in headless_gui_files if (repo_dir / f).exists()]
    gui_pure_rc, gui_pure_out, _ = run_step(
        "Headless GUI Pytest via xvfb-run (10 pure GUI files)",
        [
            "xvfb-run",
            "-a",
            "-s",
            "-screen 0 1440x900x24",
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-rs",
            *existing_gui_files,
        ],
        env=gui_env,
        check=False,
        timeout=360,
    )
    gui_pure_summary = f"rc={{gui_pure_rc}} | {{last_summary_line(gui_pure_out)}}"

    gui_marked_cmd = [
        "xvfb-run",
        "-a",
        "-s",
        "-screen 0 1440x900x24",
        sys.executable,
        "-m",
        "pytest",
        "-m",
        "gui",
        "-q",
        "-rs",
    ]
    for f in pure_gui_files:
        if (repo_dir / f).exists():
            gui_marked_cmd.append(f"--ignore={{f}}")
    gui_marked_rc, gui_marked_out, _ = run_step(
        "Headless Marked GUI Pytest via xvfb-run (-m gui, non-pure-GUI files)",
        gui_marked_cmd,
        env=gui_env,
        check=False,
        timeout=180,
    )
    gui_marked_summary = f"rc={{gui_marked_rc}} | {{last_summary_line(gui_marked_out)}}"
else:
    print("[warn] xvfb-run not available; skipping headless GUI pytest.", flush=True)

# (c) 端到端全流程 run_full_test.py（13/13 + PDF 文件头/页数校验）
if e2e_dir.exists():
    shutil.rmtree(e2e_dir)
e2e_dir.mkdir(parents=True, exist_ok=True)

_, e2e_out, e2e_sec = run_step(
    "E2E Pipeline (run_full_test.py --output-dir /content/e2e_out)",
    [sys.executable, "run_full_test.py", "--output-dir", str(e2e_dir)],
    env=non_gui_env,
    check=True,
)
if "[13/13]" not in e2e_out:
    raise RuntimeError("run_full_test.py 未输出 [13/13] 完成标记！")

expected_e2e_files = [
    "test_data_1000.xlsx",
    "计算报告_自动化测试.xlsx",
    "计算明细_自动化测试.csv",
    "计算报告_自动化测试.txt",
    "两期对比_方格网校核.xlsx",
    "两期对比_方格网.dxf",
    "两期对比_计算书.pdf",
    "三维数字孪生报告_自动化测试.html",
]
for fname in expected_e2e_files:
    fpath = e2e_dir / fname
    if not fpath.is_file() or fpath.stat().st_size == 0:
        raise RuntimeError(f"E2E 缺失或空产物：{{fpath}}")

pdf_path = e2e_dir / "两期对比_计算书.pdf"
pdf_bytes = pdf_path.read_bytes()
if not pdf_bytes.startswith(b"%PDF"):
    raise RuntimeError("PDF 文件头校验失败：未以 %PDF 开头！")
if b"%%EOF" not in pdf_bytes[-1024:]:
    raise RuntimeError("PDF 文件尾校验失败：末尾缺少 %%EOF！")

pdf_header = pdf_bytes[:16].splitlines()[0].decode("ascii", errors="replace")
# 统计页面对象数量（排除 /Type /Pages）
pdf_pages = len(re.findall(rb"/Type\\s*/Page\\b(?!s)", pdf_bytes))
if pdf_pages <= 0:
    raise RuntimeError(f"PDF 页数异常：{{pdf_pages}}")

html_path = e2e_dir / "三维数字孪生报告_自动化测试.html"
html_text = html_path.read_text(encoding="utf-8")
if not html_text.startswith("<!DOCTYPE html>"):
    raise RuntimeError("三维数字孪生 HTML 报告文件头无效！")
if "http://" in html_text or "https://" in html_text:
    raise RuntimeError("三维数字孪生 HTML 报告检测到外链依赖！")
if "<canvas" not in html_text or "安徽铁建工程有限公司" not in html_text:
    raise RuntimeError("三维数字孪生 HTML 报告缺少 <canvas 或标准单位落款！")

remote_log_dir = Path("/content/r3_logs")
remote_log_dir.mkdir(parents=True, exist_ok=True)
(remote_log_dir / "r3_colab_py_nongui.log").write_text(
    f"$ {{' '.join(str(c) for c in non_gui_cmd)}}\\n" + non_gui_out, encoding="utf-8"
)
(remote_log_dir / "r3_colab_py_xvfb_gui.log").write_text(
    "=== Headless GUI Pytest via xvfb-run (10 pure GUI files, -rs) ===\\n"
    + gui_pure_out
    + "\\n=== Headless Marked GUI Pytest via xvfb-run (-m gui, -rs) ===\\n"
    + gui_marked_out,
    encoding="utf-8",
)
(remote_log_dir / "r3_colab_py_e2e.log").write_text(
    f"$ {{sys.executable}} run_full_test.py --output-dir {{e2e_dir}}\\n" + e2e_out, encoding="utf-8"
)

print("\\n========== COLAB PYTHON VERIFICATION SUMMARY ==========", flush=True)
print(f"Non-GUI Pytest : {{non_gui_summary}} ({{non_gui_sec:.2f}}s)", flush=True)
print(f"Xvfb GUI (10f) : {{gui_pure_summary}}", flush=True)
print(f"Xvfb GUI (-m)  : {{gui_marked_summary}}", flush=True)
print(
    f"E2E Pipeline   : 13/13 PASS ({{e2e_sec:.2f}}s), artifacts={{len(expected_e2e_files)}}/8, "
    f"PDF={{pdf_header}}, size={{len(pdf_bytes):,}} B, pages={{pdf_pages}}, EOF=OK, "
    f"HTML={{html_path.stat().st_size:,}} B (offline=OK)",
    flush=True,
)
print("=======================================================", flush=True)
"""
    exec_remote_python(remote_script, label="py", exec_timeout=exec_timeout)
    if save_logs_dir is not None:
        save_logs_dir.mkdir(parents=True, exist_ok=True)
        for fname in ("r3_colab_py_nongui.log", "r3_colab_py_xvfb_gui.log", "r3_colab_py_e2e.log"):
            dst = save_logs_dir / fname
            run_colab_cli(
                ["download", "-s", SESSION_NAME, f"/content/r3_logs/{fname}", str(dst)],
                check=True,
                stream=True,
                timeout=120,
            )
            _log(f"已落盘 Python 原始日志：{dst}")


def action_stop() -> None:
    """仅停止并释放专用会话 tin-opt-test，绝不触碰任何其他会话。"""
    _log(f"安全停止专用 Colab 会话：{SESSION_NAME}（隔离配置：{COLAB_CONFIG}，绝不使用 --all）...")
    rc, output = run_colab_cli(
        ["stop", "-s", SESSION_NAME],
        check=False,
        stream=True,
        timeout=120,
    )
    if rc != 0:
        if "not found" in output.lower() or not _config_has_session():
            _log(f"会话 `{SESSION_NAME}` 已不存在或已释放。")
            return
        raise RuntimeError(f"停止 `{SESSION_NAME}` 失败 (exit={rc})")
    _log(f"专用会话 `{SESSION_NAME}` 已安全停止并释放。")


def action_status() -> None:
    """检查隔离配置下 tin-opt-test 会话状态（只读，不触碰其他会话）。"""
    alive = _probe_session_alive()
    _log(
        f"config={COLAB_CONFIG} exists={Path(COLAB_CONFIG).is_file()}, "
        f"session={SESSION_NAME}, registered={_config_has_session()}, alive={alive}"
    )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Google Colab 云端测试编排脚本（tin-earthwork 专用，严格隔离 tin-opt-test）"
    )
    parser.add_argument(
        "--provision",
        action="store_true",
        help="创建或复用 tin-opt-test CPU 会话，并安装 cmake/g++/xvfb/python3-tk/requirements-dev.txt",
    )
    parser.add_argument(
        "--sync",
        action="store_true",
        help="打包最小源码集（<5 MB）并上传至 Colab /content/tin-earthwork 干净解压",
    )
    parser.add_argument(
        "--cpp",
        action="store_true",
        help="在 Colab 上编译全部 Linux C++20 目标并运行 ctest/unit/ui/benchmark/CLI 冒烟",
    )
    parser.add_argument(
        "--py",
        action="store_true",
        help="在 Colab 上运行非 GUI pytest、xvfb-run 无头 GUI 测试与 run_full_test.py",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="依次执行 --sync + --cpp + --py",
    )
    parser.add_argument(
        "--stop",
        action="store_true",
        help="仅停止并释放 tin-opt-test（严禁 stop --all）",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="检查 tin-opt-test 隔离会话状态",
    )
    parser.add_argument(
        "--time-scale",
        type=float,
        default=4.0,
        help="传给 C++ 性能测试的 TIN_PERF_TIME_SCALE（默认 4.0）",
    )
    parser.add_argument(
        "--incremental",
        action="store_true",
        help="C++ 编译时保留 /content/cpp_build 进行增量编译（默认清理重编以统计全量告警）",
    )
    parser.add_argument(
        "--exec-timeout",
        type=int,
        default=600,
        help="单次 colab exec 无输出超时时间（秒，默认 600）",
    )
    parser.add_argument(
        "--save-logs-dir",
        type=str,
        default=None,
        help="可选：将 C++/Python 各阶段原始日志落盘至指定本地目录（如 docs/r3_ui_evidence）",
    )
    args = parser.parse_args(argv)
    if not any([args.provision, args.sync, args.cpp, args.py, args.all, args.stop, args.status]):
        parser.error("请至少指定一个操作：--provision / --sync / --cpp / --py / --all / --stop / --status")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    do_sync = args.sync or args.all
    do_cpp = args.cpp or args.all
    do_py = args.py or args.all
    save_logs_dir = Path(args.save_logs_dir).expanduser().resolve() if args.save_logs_dir else None

    if args.status:
        action_status()
    if args.provision:
        action_provision(exec_timeout=args.exec_timeout)
    if do_sync:
        action_sync(exec_timeout=min(args.exec_timeout, 300))
    if do_cpp:
        action_cpp(
            time_scale=args.time_scale,
            incremental=args.incremental,
            exec_timeout=args.exec_timeout,
            save_logs_dir=save_logs_dir,
        )
    if do_py:
        action_py(exec_timeout=args.exec_timeout, save_logs_dir=save_logs_dir)
    if args.stop:
        action_stop()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        _log("收到中断信号，退出。")
        raise SystemExit(130)
    except Exception as exc:
        print(f"[colab-runner] ERROR: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1)
