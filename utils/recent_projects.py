"""最近打开的工程文件列表。"""
import json
import operator
import os
from pathlib import Path
from typing import List, Set, Union

from utils.fileio import atomic_write_text

MAX_RECENT = 10
_MAX_CONFIG_BYTES = 1_048_576  # 1 MB 上限，防止异常/损坏大文件拖垮启动


def recent_file() -> Path:
    override = (os.environ.get("TIN_EARTHWORK_RECENT") or "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".tin-earthwork" / "recent_projects.json"


def _decode_path(filepath: Union[str, bytes, os.PathLike]) -> str:
    if not isinstance(filepath, (str, bytes, os.PathLike)):
        return ""
    try:
        raw = os.fsdecode(filepath)
    except (TypeError, ValueError):
        return ""
    if not raw.strip() or "\x00" in raw:
        return ""
    return raw


def _path_candidates(filepath: Union[str, bytes, os.PathLike]) -> Set[str]:
    raw = _decode_path(filepath)
    if not raw:
        return set()
    path = Path(raw)
    expanded = path.expanduser()
    candidates = {raw, str(path), str(expanded)}
    try:
        candidates.add(str(expanded.resolve()))
    except (OSError, RuntimeError):
        pass
    return candidates


def _resolve_path(filepath: Union[str, bytes, os.PathLike]) -> str:
    raw = _decode_path(filepath)
    if not raw:
        raise ValueError("工程文件路径不能为空")
    expanded = Path(raw).expanduser()
    try:
        return str(expanded.resolve())
    except (OSError, RuntimeError):
        return str(expanded)


def _normalize_limit(limit: int) -> int:
    if isinstance(limit, bool) or type(limit).__name__ == "bool_":
        return 0
    try:
        return max(0, operator.index(limit))
    except TypeError:
        try:
            return max(0, int(limit))
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("最近工程数量上限必须是有效整数") from exc


def _save_recent(items: List[str]) -> None:
    # 先完成序列化再写入临时文件并原子替换，避免写入中途失败破坏原配置
    payload = json.dumps(items, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(recent_file(), payload)


def load_recent() -> List[str]:
    path = recent_file()
    try:
        if not path.is_file():
            return []
        if path.stat().st_size > _MAX_CONFIG_BYTES:
            return []
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return []
    if not isinstance(payload, list):
        return []
    result: List[str] = []
    seen: Set[str] = set()
    for item in payload:
        if isinstance(item, str) and item.strip() and "\x00" not in item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def remember_recent(filepath: Union[str, bytes, os.PathLike], limit: int = MAX_RECENT) -> List[str]:
    resolved = _resolve_path(filepath)
    cap = _normalize_limit(limit)
    candidates = _path_candidates(filepath)
    candidates.add(resolved)
    items = [path for path in load_recent() if candidates.isdisjoint(_path_candidates(path))]
    if cap > 0:
        items.insert(0, resolved)
        items = items[:cap]
    else:
        items = []
    _save_recent(items)
    return items


def forget_recent(filepath: Union[str, bytes, os.PathLike]) -> List[str]:
    candidates = _path_candidates(filepath)
    if not candidates:
        return load_recent()
    items = [path for path in load_recent() if candidates.isdisjoint(_path_candidates(path))]
    _save_recent(items)
    return items
