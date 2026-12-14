"""文件读写工具：原子写入、BOM 感知文本编码探测与安全资源释放。"""
import codecs
from contextlib import contextmanager
import os
import tempfile
from pathlib import Path
from typing import Iterator, Optional, Tuple

_DEFAULT_TEXT_ENCODINGS: Tuple[str, ...] = ("utf-8-sig", "gb18030", "gbk", "gb2312")
_ENCODING_PROBE_BYTES = 256


def _as_path(filepath) -> Path:
    """统一转换 str / bytes / os.PathLike 为 Path。"""
    return Path(os.fsdecode(filepath))


def _encodings_for_head(head: bytes) -> Tuple[str, ...]:
    """按文件头 BOM 与结构化 NUL 分布排列候选编码。

    无 BOM 且不含 NUL 字节时不再盲试 utf-16，避免非 UTF-8/GB18030 的偶数字节文件被错解为 UTF-16 乱码。
    """
    if head.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return ("utf-32",) + _DEFAULT_TEXT_ENCODINGS
    if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return ("utf-16",) + _DEFAULT_TEXT_ENCODINGS
    if head.startswith(codecs.BOM_UTF8):
        return _DEFAULT_TEXT_ENCODINGS
    if len(head) >= 4 and b"\x00" in head:
        even = head[0::2]
        odd = head[1::2]
        even_nuls = even.count(0)
        odd_nuls = odd.count(0)
        if odd_nuls >= max(2, len(odd) // 4) and even_nuls == 0:
            return ("utf-16-le",) + _DEFAULT_TEXT_ENCODINGS
        if even_nuls >= max(2, len(even) // 4) and odd_nuls == 0:
            return ("utf-16-be",) + _DEFAULT_TEXT_ENCODINGS
    return _DEFAULT_TEXT_ENCODINGS


def detect_text_encodings(filepath) -> Tuple[str, ...]:
    """读取文件前若干字节判断 BOM/UTF-16 特征，返回按优先级排序的编码列表。"""
    with open(_as_path(filepath), "rb") as handle:
        head = handle.read(_ENCODING_PROBE_BYTES)
    return _encodings_for_head(head)


def read_text_with_encodings(filepath) -> str:
    """按 BOM 与常见中文/测绘编码自动读取文本（UTF-8-SIG/UTF-16/GB18030/GBK）。"""
    data = _as_path(filepath).read_bytes()
    for encoding in _encodings_for_head(data[:_ENCODING_PROBE_BYTES]):
        try:
            return data.decode(encoding)
        except UnicodeError:
            continue
    return data.decode("latin-1")


def read_first_nonempty_line(filepath) -> Optional[str]:
    """只读到首个非空行即返回，大 CSV/TXT 文件无需整文件载入内存。"""
    path = _as_path(filepath)
    encodings = detect_text_encodings(path) + ("latin-1",)
    for encoding in encodings:
        try:
            with open(path, "r", encoding=encoding) as handle:
                for raw in handle:
                    line = raw.lstrip("\ufeff").strip()
                    if line:
                        return line
                return None
        except UnicodeError:
            continue
    return None


def _flush_and_fsync(handle) -> None:
    """先冲刷用户态缓冲再尽量落盘，降低原子替换后因异常断电留下 0 字节文件的风险。"""
    if handle.closed:
        return
    handle.flush()
    try:
        os.fsync(handle.fileno())
    except (OSError, ValueError):
        pass


@contextmanager
def atomic_open_text(
    filepath,
    encoding: str = "utf-8",
    *,
    newline: Optional[str] = None,
    create_parents: bool = True,
) -> Iterator:
    """以同目录临时文件流式写入文本，正常退出时刷盘并原子替换目标文件，异常时清理句柄与临时文件。"""
    target = _as_path(filepath)
    if create_parents:
        target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        try:
            handle = os.fdopen(fd, "w", encoding=encoding, newline=newline)
        except BaseException:
            os.close(fd)
            raise
        with handle:
            yield handle
            _flush_and_fsync(handle)
        os.replace(temp_path, target)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


@contextmanager
def atomic_open_binary(
    filepath,
    *,
    mode: str = "wb",
    create_parents: bool = True,
) -> Iterator:
    """以同目录临时文件流式写入二进制，正常退出时刷盘并原子替换目标文件，异常时清理句柄与临时文件。"""
    target = _as_path(filepath)
    if create_parents:
        target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        try:
            handle = os.fdopen(fd, mode)
        except BaseException:
            os.close(fd)
            raise
        with handle:
            yield handle
            _flush_and_fsync(handle)
        os.replace(temp_path, target)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def atomic_write_bytes(filepath, data, *, create_parents: bool = True) -> None:
    """先写同目录临时文件再替换，避免写到一半崩溃时损坏原文件。"""
    with atomic_open_binary(filepath, create_parents=create_parents) as handle:
        handle.write(data)


def atomic_write_text(
    filepath,
    text: str,
    encoding: str = "utf-8",
    *,
    create_parents: bool = True,
) -> None:
    """先写同目录临时文件再替换，避免写到一半崩溃时损坏原文件。"""
    with atomic_open_text(filepath, encoding=encoding, create_parents=create_parents) as handle:
        handle.write(text)
