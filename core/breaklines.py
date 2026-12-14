"""
特征线（地性线 / 断裂线）：沟边、坎边、坡顶、坡脚等折线，构网时三角形的边不得穿过。

每个顶点可以带高程（3D 折线），也可以不带（2D 折线）：
- 不带高程的顶点必须落在某个测点上，取该测点的高程；
- 带高程的顶点落在测点上时须与测点高程一致，不在测点上时作为新增的构网顶点。
"""
from dataclasses import dataclass, field
import math
from typing import Any, Dict, List, Optional, Tuple

BreakVertex = Tuple[float, float, Optional[float]]


def _parse_finite_float(value: Any, label: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"特征线顶点{label}不能为布尔值：{value!r}")
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"特征线顶点{label}不是有效数字：{value!r}") from exc
    if not math.isfinite(num):
        raise ValueError(f"特征线顶点{label}必须为有限数字：{value!r}")
    return num


@dataclass
class Breakline:
    vertices: List[BreakVertex] = field(default_factory=list)
    name: str = ""

    def __post_init__(self):
        self.name = "" if self.name is None else str(self.name)
        raw_vertices = () if self.vertices is None else self.vertices
        if isinstance(raw_vertices, (str, bytes, dict)):
            raise ValueError(f"特征线顶点列表格式无效：{raw_vertices!r}")
        try:
            iterator = iter(raw_vertices)
        except TypeError as exc:
            raise ValueError(f"特征线顶点列表格式无效：{raw_vertices!r}") from exc
        cleaned: List[BreakVertex] = []
        for vertex in iterator:
            if isinstance(vertex, (str, bytes, dict)):
                raise ValueError(f"特征线顶点格式无效，应为 (x, y) 或 (x, y, z)，收到：{vertex!r}")
            try:
                coords = tuple(vertex)
            except TypeError as exc:
                raise ValueError(f"特征线顶点格式无效，应为 (x, y) 或 (x, y, z)，收到：{vertex!r}") from exc
            if len(coords) < 2:
                raise ValueError(f"特征线顶点至少需要 (x, y) 两个坐标，收到：{vertex!r}")
            x = _parse_finite_float(coords[0], "X")
            y = _parse_finite_float(coords[1], "Y")
            raw_z = coords[2] if len(coords) > 2 else None
            z = None if raw_z is None else _parse_finite_float(raw_z, "高程")
            cleaned.append((x, y, z))
        self.vertices = cleaned

    def label(self, index: int) -> str:
        """提示信息里的称呼：有名称用名称，否则按序号。"""
        return f"特征线“{self.name}”" if self.name else f"第 {index + 1} 条特征线"

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "vertices": [list(v) for v in self.vertices]}

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Breakline":
        if not isinstance(data, dict):
            raise ValueError("特征线数据格式无效，应为字典对象")
        raw_vertices = data.get("vertices")
        if raw_vertices is None:
            raw_vertices = []
        elif not isinstance(raw_vertices, (list, tuple)):
            raise ValueError("特征线顶点列表格式无效，应为列表")
        raw_name = data.get("name")
        parsed: List[Tuple[Any, ...]] = []
        for item in raw_vertices:
            if not isinstance(item, (list, tuple)):
                raise ValueError(f"特征线顶点格式无效，应为坐标列表，收到：{item!r}")
            parsed.append(tuple(item))
        return cls(vertices=parsed, name="" if raw_name is None else str(raw_name))
