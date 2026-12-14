"""
并行计算支持。

两期三角网叠加、跨边界三角形裁剪、逐三角形方量计算这类纯 Python 循环，按连续区段分块交给
进程池（multiprocessing，spawn 方式），结果按原顺序拼回，与串行计算逐位一致。

未使用 dask：实测它的 processes 调度器每次计算都新建进程池、threads 调度器受 GIL 限制，
在这些循环上都不比串行快；方格网取样（find_simplex）按网格顺序查询本身只需几十毫秒。

数据量小于阈值时直接串行，避免进程启动和数据传输的开销反而更慢。
进程池出现基础设施故障（打包环境受限、权限、子进程崩溃）时自动退回串行，不影响计算结果；
任务函数自身抛出的业务异常会保留远端堆栈原样透传，不会误禁用进程池。

环境变量 TIN_EARTHWORK_WORKERS：并行进程数；设为 1 关闭多进程。
打包程序须在入口调用 multiprocessing.freeze_support()（见 main.py）。
"""
import atexit
import contextlib
import gc
import logging
import multiprocessing
import os
import pickle
import threading
from concurrent.futures import (
    BrokenExecutor,
    CancelledError,
    FIRST_EXCEPTION,
    Future,
    ProcessPoolExecutor,
    wait as _wait_futures,
)
from concurrent.futures import process as _cf_process
from typing import Callable, List, Optional, Sequence, TypeVar

T = TypeVar("T")
R = TypeVar("R")

logger = logging.getLogger(__name__)

WORKERS_ENV = "TIN_EARTHWORK_WORKERS"
# 进程数上限：再多受内存带宽和数据传输限制，收益很小
MAX_WORKERS = 8
# Windows ProcessPoolExecutor 上限为 61，其它平台亦设安全上限防止环境变量误配耗尽资源
_MAX_PLATFORM_WORKERS = (
    getattr(_cf_process, "_MAX_WINDOWS_WORKERS", 61)
    if os.name == "nt"
    else 64
)
# 每个进程分到的块数；略多于 1 便于负载均衡
CHUNKS_PER_WORKER = 2
# 三角形数低于该值时串行（进程间传输与调度开销大于收益）
MIN_PARALLEL_TRIANGLES = 20_000
# 跨边界、需要裁剪的三角形数低于该值时串行
MIN_PARALLEL_CLIPS = 2_000

_POOL_DISABLE_ERRORS = (
    BrokenExecutor,
    OSError,
    EOFError,
    RuntimeError,
)
_SERIALIZATION_ERRORS = (
    pickle.PickleError,
    AttributeError,
    TypeError,
)

_executor: Optional[ProcessPoolExecutor] = None
_executor_workers = 0
_active_calls = 0
_shutdown_epoch = 0
_retired_executors: List[ProcessPoolExecutor] = []
_executor_lock = threading.Lock()
_process_disabled = False
# 等待并行任务时的轮询间隔（秒）：任务正常完成或抛错时立即返回，仅在长耗时计算时周期性检查取消/关闭信号
_WAIT_POLL_INTERVAL = 0.05


_gc_lock = threading.Lock()
_gc_depth = 0
_gc_was_enabled = False


@contextlib.contextmanager
def gc_paused():
    """批量创建大量对象（三角形、测点、多边形）时暂停循环垃圾回收。

    这些对象不构成引用环，暂停期间内存照常按引用计数释放；数十万个对象时
    反复触发的全代回收能占到一半以上的时间。可嵌套、可多线程同时使用。
    """
    global _gc_depth, _gc_was_enabled
    with _gc_lock:
        if _gc_depth == 0:
            _gc_was_enabled = gc.isenabled()
            if _gc_was_enabled:
                gc.disable()
        _gc_depth += 1
    try:
        yield
    finally:
        with _gc_lock:
            _gc_depth = max(0, _gc_depth - 1)
            if _gc_depth == 0:
                should_enable = _gc_was_enabled
                _gc_was_enabled = False
                if should_enable:
                    gc.enable()


def _available_cpu_count() -> int:
    """检测当前进程实际可用的 CPU 核心数（Linux 优先遵循 CPU 亲和性约束）。"""
    getaffinity = getattr(os, "sched_getaffinity", None)
    if callable(getaffinity):
        try:
            count = len(getaffinity(0))
            if count > 0:
                return count
        except OSError:
            pass
    return os.cpu_count() or 1


def _in_worker_process() -> bool:
    """守护子进程（如进程池 worker）不允许继续派生子进程，直接走串行。"""
    return bool(getattr(multiprocessing.current_process(), "daemon", False))


def _is_remote_task_error(error: BaseException) -> bool:
    """判断异常是否源自子进程内业务函数 func(task) 本身，而非进程池故障。"""
    remote_tb_type = getattr(_cf_process, "_RemoteTraceback", None)
    return remote_tb_type is not None and isinstance(error.__cause__, remote_tb_type)


def _executor_manager_alive(executor: ProcessPoolExecutor) -> bool:
    thread = getattr(executor, "_executor_manager_thread", None)
    return thread is not None and bool(getattr(thread, "is_alive", lambda: False)())


def _prune_retired_locked() -> None:
    if _retired_executors:
        _retired_executors[:] = [ex for ex in _retired_executors if _executor_manager_alive(ex)]


def _close_executor(
    executor: ProcessPoolExecutor, wait: bool, *, cancel_futures: bool = True
) -> None:
    try:
        executor.shutdown(wait=wait, cancel_futures=cancel_futures)
    except TypeError:
        executor.shutdown(wait=wait)
    except Exception:  # noqa: BLE001 —— 关闭清理阶段避免二次异常干扰主流程
        logger.debug("关闭进程池时出现可忽略异常", exc_info=True)


def worker_count() -> int:
    """可用的并行进程数；环境变量可覆盖，非法值按 1 处理。"""
    value = os.environ.get(WORKERS_ENV, "").strip()
    if value:
        try:
            requested = int(value)
        except ValueError:
            return 1
        return max(1, min(requested, _MAX_PLATFORM_WORKERS))
    return max(1, min(_available_cpu_count(), MAX_WORKERS, _MAX_PLATFORM_WORKERS))


def chunk_bounds(count: int, chunks: int) -> List[range]:
    """把 [0, count) 分成至多 chunks 个连续、均匀的非空区段。"""
    if count <= 0:
        return []
    chunks = max(1, min(int(chunks), count))
    base, extra = divmod(count, chunks)
    bounds: List[range] = []
    start = 0
    for i in range(chunks):
        stop = start + base + (1 if i < extra else 0)
        bounds.append(range(start, stop))
        start = stop
    return bounds


def _get_executor(workers: int) -> ProcessPoolExecutor:
    global _executor, _executor_workers
    old_executor: Optional[ProcessPoolExecutor] = None
    old_broken = False
    with _executor_lock:
        _prune_retired_locked()
        if _executor is not None:
            old_broken = bool(
                getattr(_executor, "_broken", False)
                or getattr(_executor, "_shutdown_thread", False)
            )
            if _executor_workers != workers or old_broken:
                old_executor = _executor
                _executor = None
                _executor_workers = 0
                # 记录退役进程池，供后续 shutdown(wait=True) 或退出时统一回收，避免残留管理线程
                _retired_executors.append(old_executor)
        if _executor is None:
            # 统一用 spawn：GUI 在后台线程中计算，fork 带线程的进程不安全；Windows/macOS 也默认 spawn
            context = multiprocessing.get_context("spawn")
            _executor = ProcessPoolExecutor(max_workers=workers, mp_context=context)
            _executor_workers = workers
        executor = _executor
    if old_executor is not None:
        # 仅因并发度变化替换健康进程池时，不强行取消其它线程在途的 future
        _close_executor(old_executor, wait=False, cancel_futures=old_broken)
    return executor


def shutdown(wait: Optional[bool] = None, *, reset_disabled: bool = False) -> None:
    """关闭进程池（程序退出或任务切换时调用；之后需要时会重新创建）。

    wait 为 None 时自动判定：无在途并行任务时等待子进程与历史退役进程池全部回收，
    防止僵尸进程、残留管理线程与信号量泄漏；仍有后台任务运行时立即返回并取消排队任务，
    避免阻塞界面关闭或死锁。reset_disabled=True 时同时清除禁用标记以允许重启。
    """
    global _executor, _executor_workers, _shutdown_epoch, _process_disabled
    retired: List[ProcessPoolExecutor] = []
    with _executor_lock:
        _shutdown_epoch += 1
        executor, _executor = _executor, None
        _executor_workers = 0
        if reset_disabled:
            _process_disabled = False
        should_wait = (_active_calls == 0) if wait is None else bool(wait)
        _prune_retired_locked()
        if should_wait:
            retired = list(_retired_executors)
            _retired_executors.clear()
        elif executor is not None:
            _retired_executors.append(executor)
    if executor is not None:
        _close_executor(executor, wait=should_wait, cancel_futures=True)
    if should_wait:
        for old in retired:
            if old is not executor:
                _close_executor(old, wait=True, cancel_futures=True)


def _atexit_shutdown() -> None:
    shutdown(wait=None)


atexit.register(_atexit_shutdown)


def _is_shutdown_since(epoch: int) -> bool:
    with _executor_lock:
        return _shutdown_epoch != epoch


def _disable_pool_on_failure(failed_executor: Optional[ProcessPoolExecutor]) -> None:
    """基础设施故障导致多进程不可用时，仅退役故障实例并置禁用标志。"""
    global _executor, _executor_workers, _process_disabled
    to_close: Optional[ProcessPoolExecutor] = None
    with _executor_lock:
        _process_disabled = True
        if failed_executor is None or _executor is failed_executor:
            to_close, _executor = _executor, None
            _executor_workers = 0
            if to_close is not None:
                _retired_executors.append(to_close)
    if to_close is not None:
        _close_executor(to_close, wait=False, cancel_futures=True)


def _run_serial(
    func: Callable[[T], R], tasks: Sequence[T], cancel_event: Optional[threading.Event]
) -> List[R]:
    if cancel_event is None:
        return [func(task) for task in tasks]
    results: List[R] = []
    for task in tasks:
        if cancel_event.is_set():
            raise CancelledError("并行计算已取消")
        results.append(func(task))
    return results


def _execute_futures(
    executor: ProcessPoolExecutor,
    func: Callable[[T], R],
    tasks: Sequence[T],
    epoch: int,
    cancel_event: Optional[threading.Event],
) -> List[R]:
    """用 submit + FIRST_EXCEPTION 执行任务：单块异常立即中止并取消剩余块，支持取消与并发关闭检测。"""
    futures: List[Future] = []
    try:
        for task in tasks:
            if cancel_event is not None and cancel_event.is_set():
                raise CancelledError("并行计算已取消")
            if _is_shutdown_since(epoch):
                raise CancelledError("进程池已关闭，取消当前并行任务")
            futures.append(executor.submit(func, task))

        pending = set(futures)
        while pending:
            if cancel_event is not None and cancel_event.is_set():
                raise CancelledError("并行计算已取消")
            if _is_shutdown_since(epoch):
                raise CancelledError("进程池已关闭，取消当前并行任务")
            done, pending = _wait_futures(
                pending, timeout=_WAIT_POLL_INTERVAL, return_when=FIRST_EXCEPTION
            )
            if done:
                # 若本轮出现异常或取消，按原始任务顺序优先抛出最靠前的错误
                failed = [f for f in futures if f in done and (f.cancelled() or f.exception() is not None)]
                if failed:
                    for fut in pending:
                        fut.cancel()
                    err_fut = failed[0]
                    if err_fut.cancelled():
                        raise CancelledError("并行任务已取消")
                    exc = err_fut.exception()
                    if exc is not None:
                        raise exc
        return [fut.result() for fut in futures]
    finally:
        for fut in futures:
            if not fut.done():
                fut.cancel()


def use_processes(items: int, threshold: Optional[int] = None) -> bool:
    effective_threshold = MIN_PARALLEL_TRIANGLES if threshold is None else threshold
    return (
        not _process_disabled
        and items >= effective_threshold
        and items >= 2
        and not _in_worker_process()
        and worker_count() > 1
    )


def process_map(
    func: Callable[[T], R],
    tasks: Sequence[T],
    *,
    cancel_event: Optional[threading.Event] = None,
) -> List[R]:
    """按原顺序返回 [func(task) ...]；进程池故障时退回串行，业务异常原样透传。

    func 须为模块级可序列化函数；空任务、单任务或单进程配置直接走串行快路径。
    若传入 cancel_event 或计算期间其它线程显式调用 shutdown()，立即取消排队任务并抛出
    CancelledError，不会误禁用进程池也不会在关闭期间静默回退到耗时串行计算。
    """
    global _active_calls
    if not isinstance(tasks, (list, tuple)):
        tasks = list(tasks)
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError("并行计算已取消")
    if not tasks:
        return []
    if len(tasks) == 1 or _process_disabled or _in_worker_process():
        return _run_serial(func, tasks, cancel_event)

    workers = worker_count()
    if workers <= 1:
        return _run_serial(func, tasks, cancel_event)

    with _executor_lock:
        epoch = _shutdown_epoch
        _active_calls += 1

    executor: Optional[ProcessPoolExecutor] = None
    try:
        try:
            executor = _get_executor(workers)
        except Exception as error:  # noqa: BLE001 —— 进程池初始化失败（受限环境/权限/打包限制）退回串行
            if _is_shutdown_since(epoch):
                raise CancelledError("进程池已关闭，取消当前并行任务") from error
            logger.warning("创建多进程池失败，改为串行：%s", error)
            _disable_pool_on_failure(None)
            return _run_serial(func, tasks, cancel_event)

        if callable(getattr(executor, "submit", None)):
            return _execute_futures(executor, func, tasks, epoch, cancel_event)

        # 兼容仅实现 map() 的外部/测试替身执行器
        results_iter = executor.map(func, tasks)
        try:
            return list(results_iter)
        finally:
            close = getattr(results_iter, "close", None)
            if callable(close):
                close()
    except CancelledError:
        raise
    except Exception as error:  # noqa: BLE001
        if _is_shutdown_since(epoch) and not _is_remote_task_error(error):
            raise CancelledError("进程池已关闭，取消当前并行任务") from error
        if isinstance(error, pickle.PickleError):
            logger.warning("多进程任务序列化失败，本次改为串行：%s", error)
            return _run_serial(func, tasks, cancel_event)
        if _is_remote_task_error(error):
            raise
        if isinstance(error, _POOL_DISABLE_ERRORS):
            logger.warning("多进程计算失败，改为串行：%s", error)
            _disable_pool_on_failure(executor)
            return _run_serial(func, tasks, cancel_event)
        if isinstance(error, _SERIALIZATION_ERRORS):
            logger.warning("多进程任务无法序列化，本次改为串行：%s", error)
            return _run_serial(func, tasks, cancel_event)
        raise
    finally:
        with _executor_lock:
            _active_calls = max(0, _active_calls - 1)


def process_chunks(count: int) -> List[range]:
    return chunk_bounds(count, worker_count() * CHUNKS_PER_WORKER)
