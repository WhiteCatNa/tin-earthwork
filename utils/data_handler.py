"""
数据处理模块：导入、检查、导出
"""
import csv
import json
import math
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple, Union

import numpy as np
import openpyxl
import pandas as pd
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from core import parallel
from core.breaklines import Breakline
from core.calculator import CalculationResult, SurveyPoint, chain_segments, extract_zero_contour_segments
from utils.fileio import (
    atomic_open_binary,
    atomic_open_text,
    atomic_write_text,
    detect_text_encodings,
    read_first_nonempty_line,
    read_text_with_encodings,
)
from version import __version__

def report_labels(result: CalculationResult) -> Dict[str, str]:
    """报告用语：与设计面比较，或两期对比。"""
    labels = _base_labels(result)
    if result.has_breaklines:
        method = labels["method"]
        if "Delaunay剖分" in method:
            labels["method"] = method.replace("Delaunay剖分", "约束Delaunay剖分，按特征线构网")
        else:
            labels["method"] = method.replace("（", "（按特征线构网，", 1)
    return labels


def _base_labels(result: CalculationResult) -> Dict[str, str]:
    """报告用语：与设计面比较、与设计三角网比较，或两期对比。"""
    if result.is_design_tin:
        return {
            "natural": "实测高程",
            "design": "设计高程",
            "design_item": "设计面",
            "cut": "实测高于设计面部分",
            "fill": "实测低于设计面部分",
            "method": "设计三角网叠加（实测、设计两个三角网精确求交，边界精确裁剪）",
            "covered": "实测与设计三角网共同覆盖",
        }
    if result.is_compare:
        return {
            "natural": "前期高程",
            "design": "后期高程",
            "design_item": "比较面",
            "cut": "前期高于后期部分（挖除）",
            "fill": "后期高于前期部分（填筑）",
            "method": "两期TIN叠加（前期、后期三角网精确求交，边界精确裁剪）",
            "covered": "两期测量共同覆盖",
        }
    return {
        "natural": "实测高程",
        "design": "设计高程",
        "design_item": "设计高程",
        "cut": "实测高程高于设计高程部分",
        "fill": "实测高程低于设计高程部分",
        "method": "TIN三角网法（Delaunay剖分，边界精确裁剪）",
        "covered": "有测点覆盖",
    }


def breakline_note(result: CalculationResult) -> str:
    """特征线的一句话说明（汇总表、文本报告共用）。"""
    if result.is_compare:
        text = f"前期 {len(result.breaklines)} 条、后期 {len(result.compare_breaklines)} 条特征线"
    else:
        text = f"{len(result.breaklines)} 条特征线"
    return text + "参与构网，三角形的边不跨越特征线"


def _percent(value: Optional[float]) -> str:
    return "—" if value is None else f"{value:+.2f}%"


def _half_percent(value: Optional[float]) -> str:
    return "—" if value is None else f"± {value:.2f}%"


ISSUE_NAMES = {
    'missing_values': '缺失值',
    'duplicate_coords': '重复坐标',
    'duplicate_ids': '重复点号',
    'coord_outliers': '坐标异常',
    'elevation_outliers': '高程异常',
    'format_errors': '格式错误',
}


def _is_missing(value) -> bool:
    """判断单元格是否为空白或缺失值（热点路径避免逐行调用 pd.isna）。"""
    if value is None:
        return True
    if isinstance(value, float):
        return math.isnan(value)
    if isinstance(value, str):
        return value.strip() == ""
    if isinstance(value, (int, bool)):
        return False
    if isinstance(value, np.floating):
        return math.isnan(float(value))
    if isinstance(value, (np.integer, np.bool_)):
        return False
    return bool(pd.isna(value))


_UNIT_SUFFIX_RE = re.compile(r"[\s_\-]*(?:[\(（\[【][^\)）\]】]{1,8}[\)）\]】])+$")
_EXCEL_ILLEGAL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_SURVEY_DELIMITER_RE = re.compile(r"[,，;；\t]")


def _finite(value) -> float:
    """转为有限浮点数；空值、布尔、NaN、inf 及含下划线的非标准数字文本视为无法解析。"""
    if value is None or isinstance(value, (bool, np.bool_)):
        raise ValueError("非数值")
    if isinstance(value, str):
        text = value.strip()
        if not text or "_" in text:
            raise ValueError("非数值")
        value = text
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("非数值") from exc
    if not math.isfinite(number):
        raise ValueError("非有限数值")
    return number


def _finite_or_none(value) -> Optional[float]:
    if value is None or isinstance(value, (bool, np.bool_)):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str):
        text = value.strip()
        if not text or "_" in text:
            return None
        value = text
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _safe_mean_std(arr: np.ndarray) -> Tuple[float, float, float]:
    """计算数组均值与标准差；对超大坐标自动按最大幅值缩放，避免平方溢出为 inf。"""
    max_abs = float(np.max(np.abs(arr)))
    if max_abs == 0.0:
        return 0.0, 0.0, 1.0
    if max_abs < 1e150:
        ref = float(arr[0])
        shifted = arr - ref
        mean_shift = float(shifted.mean())
        diff = shifted - mean_shift
        std = float(np.sqrt(np.mean(diff * diff)))
        mean = ref + mean_shift
        if math.isfinite(mean) and math.isfinite(std) and math.isfinite(3.0 * std):
            return mean, std, 1.0
    scaled = arr / max_abs
    mean_scaled = float(scaled.mean())
    diff_scaled = scaled - mean_scaled
    std_scaled = float(np.sqrt(np.mean(diff_scaled * diff_scaled)))
    return mean_scaled, std_scaled, max_abs


def _is_sigma_outlier(val: float, mean: float, std: float, scale: float) -> bool:
    if std <= 0.0:
        return False
    if scale == 1.0:
        return abs(val - mean) > 3.0 * std
    return abs((val / scale) - mean) > 3.0 * std


def _excel_safe(value: Any) -> Any:
    """清理 Excel XML 非法控制字符与非有限浮点数，防止导出崩溃或生成损坏工作簿。"""
    if isinstance(value, str):
        return _EXCEL_ILLEGAL_CHARS_RE.sub("", value) if _EXCEL_ILLEGAL_CHARS_RE.search(value) else value
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    if isinstance(value, np.floating) and not math.isfinite(float(value)):
        return ""
    return value


def _excel_row(values: Sequence[Any]) -> List[Any]:
    return [_excel_safe(v) for v in values]


class DataValidator:
    """数据验证器"""
    
    @staticmethod
    def validate_points(points: List[SurveyPoint]) -> Dict[str, Any]:
        """验证测量点数据"""
        issues = {
            'missing_values': [],
            'duplicate_coords': [],
            'duplicate_ids': [],
            'coord_outliers': [],
            'elevation_outliers': [],
            'format_errors': []
        }
        
        if not points:
            issues['format_errors'].append("没有数据")
            return issues
            
        coords_seen = {}
        ids_seen = {}
        valid_xs: List[float] = []
        valid_ys: List[float] = []
        valid_zs: List[float] = []
        parsed: List[Optional[Tuple[float, float, float]]] = []

        for pt in points:
            x = _finite_or_none(pt.x)
            y = _finite_or_none(pt.y)
            z = _finite_or_none(pt.z)
            if x is None or y is None or z is None:
                parsed.append(None)
            else:
                parsed.append((x, y, z))
                valid_xs.append(x)
                valid_ys.append(y)
                valid_zs.append(z)

        # 仅用有限值计算统计量，且对超大坐标防平方溢出，避免 NaN/Inf/1e200 导致异常值检测失效
        if valid_xs:
            x_mean, x_std, x_scale = _safe_mean_std(np.asarray(valid_xs, dtype=np.float64))
            y_mean, y_std, y_scale = _safe_mean_std(np.asarray(valid_ys, dtype=np.float64))
            elev_mean, elev_std, elev_scale = _safe_mean_std(np.asarray(valid_zs, dtype=np.float64))
        else:
            x_mean = x_std = y_mean = y_std = elev_mean = elev_std = 0.0
            x_scale = y_scale = elev_scale = 1.0

        for i, (pt, coords) in enumerate(zip(points, parsed)):
            # 重复点号检查
            if pt.id in ids_seen:
                issues['duplicate_ids'].append(f"第{i+1}行点号重复: {pt.id}")
            else:
                ids_seen[pt.id] = i

            # 缺失值或非有限值检查
            if coords is None:
                issues['missing_values'].append(f"第{i+1}行: 坐标或高程缺失")
                continue

            x, y, z = coords

            # 重复坐标检查
            coord_key = (round(x, 3), round(y, 3))
            if coord_key in coords_seen:
                issues['duplicate_coords'].append(
                    f"第{i+1}行与第{coords_seen[coord_key]+1}行坐标重复: ({x}, {y})"
                )
            else:
                coords_seen[coord_key] = i
                
            # 坐标异常值检查 (3σ原则)
            if _is_sigma_outlier(x, x_mean, x_std, x_scale):
                issues['coord_outliers'].append(f"第{i+1}行 X坐标异常: {x}")
            if _is_sigma_outlier(y, y_mean, y_std, y_scale):
                issues['coord_outliers'].append(f"第{i+1}行 Y坐标异常: {y}")
                
            # 高程异常值检查
            if _is_sigma_outlier(z, elev_mean, elev_std, elev_scale):
                issues['elevation_outliers'].append(f"第{i+1}行 高程异常: {z}")
                
        return issues
    
    @staticmethod
    def auto_detect_columns(df: pd.DataFrame) -> Dict[str, str]:
        """自动识别列映射（支持常见单位后缀如 X(m)、高程（m），精确匹配优先）。"""
        exact_cols: Dict[str, Any] = {}
        stripped_cols: Dict[str, Any] = {}
        for col in df.columns:
            if _is_missing(col):
                continue
            key = str(col).lstrip("\ufeff").strip().lower()
            if not key:
                continue
            exact_cols.setdefault(key, col)
            base_key = _UNIT_SUFFIX_RE.sub("", key).strip()
            if base_key and base_key != key:
                stripped_cols.setdefault(base_key, col)

        mapping: Dict[str, Any] = {}
        used_cols = set()

        def _pick(keys: Sequence[str]) -> Optional[Any]:
            for lookup in (exact_cols, stripped_cols):
                for key in keys:
                    if key in lookup and lookup[key] not in used_cols:
                        return lookup[key]
            return None

        candidates = (
            ("id", ('点号', '点名', 'id', 'pid', 'point', '编号', 'name')),
            ("x", ('x', 'x坐标', '横坐标', '东向', 'easting', '经度', 'lon', 'longitude')),
            ("y", ('y', 'y坐标', '纵坐标', '北向', 'northing', '纬度', 'lat', 'latitude')),
            ("z", ('z', '实测高程', '高程', 'elevation', 'alt', 'altitude', 'h')),
            ("design_z", ('设计高程', '设计标高', 'design_z', 'designz', 'designelev', 'design_elev')),
        )
        for field, keys in candidates:
            matched = _pick(keys)
            if matched is not None:
                mapping[field] = matched
                used_cols.add(matched)
        return mapping


class DataImporter:
    """数据导入器"""

    @staticmethod
    def _column_profile(df: pd.DataFrame, col: Any, sample_size: int = 64) -> Tuple[bool, bool]:
        """抽样检查列内容：返回 (是否有非空值, 非空值是否主要为有限数字)。"""
        series = df[col]
        if isinstance(series, pd.DataFrame):
            series = series.iloc[:, 0]
        non_empty = 0
        numeric = 0
        for value in series.iloc[: max(sample_size * 4, sample_size)]:
            if _is_missing(value):
                continue
            non_empty += 1
            if _finite_or_none(value) is not None:
                numeric += 1
            if non_empty >= sample_size:
                break
        if non_empty == 0:
            return False, False
        return True, (numeric >= 0.5 * non_empty)

    @staticmethod
    def _column_values(df: pd.DataFrame, col: Any) -> Optional[List[Any]]:
        """取出指定列的 Python 列表；重名列统一取第一列，避免 iterrows 返回 Series 崩溃。"""
        if col is None or col not in df.columns:
            return None
        series = df[col]
        if isinstance(series, pd.DataFrame):
            series = series.iloc[:, 0]
        return series.tolist()

    @staticmethod
    def complete_column_mapping(df: pd.DataFrame, mapping: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        """补齐缺失的 id/x/y/z 映射：按内容优先将数值列分配给 X/Y/Z，跳过纯空尾列与备注列。

        列数不够时优先保证 X/Y/Z，点号缺失会在解析时自动编号。
        """
        completed = dict(mapping or {})
        used = set(completed.values())
        unused = list(dict.fromkeys(column for column in df.columns if column not in used))
        required = [key for key in ("x", "y", "z") if key not in completed]
        if not required and "id" in completed:
            return completed

        profiles = {col: DataImporter._column_profile(df, col) for col in unused}
        non_empty = [col for col in unused if profiles[col][0]]
        pool = non_empty if non_empty else list(unused)
        numeric_cols = [col for col in pool if profiles[col][1]]
        text_cols = [col for col in pool if not profiles[col][1]]

        if not required:
            if "id" not in completed and pool:
                completed["id"] = text_cols[0] if text_cols else pool[0]
            return completed

        if len(numeric_cols) >= len(required):
            if "id" not in completed and len(pool) > len(required):
                if text_cols:
                    first_num_idx = pool.index(numeric_cols[0])
                    leading_text = [col for col in text_cols if pool.index(col) < first_num_idx]
                    if leading_text:
                        completed["id"] = leading_text[0]
                    elif len(numeric_cols) > len(required):
                        completed["id"] = numeric_cols.pop(0)
                else:
                    completed["id"] = numeric_cols.pop(0)
            for key in required:
                completed[key] = numeric_cols.pop(0)
            return completed

        remaining = list(pool)
        if "id" not in completed and len(remaining) > len(required):
            completed["id"] = remaining.pop(0)
        for key in required:
            if remaining:
                completed[key] = remaining.pop(0)
        return completed

    @staticmethod
    def points_from_dataframe(
        df: pd.DataFrame, mapping: Dict[str, str]
    ) -> Tuple[List[SurveyPoint], List[str]]:
        """按列映射解析测点；无法解析的行记入 format_errors，不静默丢弃。"""
        points: List[SurveyPoint] = []
        format_errors: List[str] = []
        id_column = mapping.get("id")
        x_column = mapping.get("x")
        y_column = mapping.get("y")
        z_column = mapping.get("z")
        design_column = mapping.get("design_z")

        id_values = DataImporter._column_values(df, id_column)
        x_values = DataImporter._column_values(df, x_column)
        y_values = DataImporter._column_values(df, y_column)
        z_values = DataImporter._column_values(df, z_column)
        design_values = DataImporter._column_values(df, design_column)

        if x_values is None or y_values is None or z_values is None:
            format_errors = [
                f"第{row_number}行: 缺少 X/Y/Z 列映射，已跳过"
                for row_number in range(1, len(df) + 1)
            ]
            return points, format_errors

        for idx in range(len(x_values)):
            row_number = idx + 1
            try:
                raw_id = id_values[idx] if id_values is not None else None
                if _is_missing(raw_id):
                    point_id = f"P{row_number}"
                elif isinstance(raw_id, (float, np.floating)) and math.isfinite(raw_id) and float(raw_id).is_integer():
                    point_id = str(int(raw_id))   # 列里有空点号时整列是浮点
                else:
                    point_id = str(raw_id).strip()
                design_z = 0.0
                has_design_z = False
                if design_values is not None:
                    raw_design = design_values[idx]
                    if not _is_missing(raw_design):
                        design_z = _finite(raw_design)
                        has_design_z = True
                z_value = _finite(z_values[idx])
                delta_z = (z_value - design_z) if has_design_z else 0.0
                if not math.isfinite(delta_z):
                    raise ValueError("高差超出有限范围")
                pt = SurveyPoint(
                    id=point_id,
                    x=_finite(x_values[idx]),
                    y=_finite(y_values[idx]),
                    z=z_value,
                    design_z=design_z,
                    delta_z=delta_z,
                    has_design_z=has_design_z,
                )
                points.append(pt)
            except (ValueError, TypeError):
                if all(_is_missing(v) for v in df.iloc[idx]):
                    continue
                format_errors.append(f"第{row_number}行: 坐标或高程为空或无法解析，已跳过")
        return points, format_errors
    
    @staticmethod
    @parallel.gc_paused()
    def import_file(filepath: Union[str, bytes, os.PathLike]) -> Tuple[List[SurveyPoint], Dict[str, Any], pd.DataFrame]:
        """导入文件，返回(点列表, 验证结果, 原始DataFrame)"""
        path = Path(os.fsdecode(filepath))
        suffix = path.suffix.lower()
        
        # 没有表头、带注释头或非标准逗号分隔的 CSV 按测绘文本读；交给 pandas 会丢掉首点或合并成单列
        as_text = suffix in ['.txt', '.dat'] or (
            suffix == '.csv' and DataImporter._csv_should_use_text_parser(path)
        )

        try:
            if suffix in ['.xlsx', '.xls']:
                df = pd.read_excel(path)
            elif suffix == '.csv' and not as_text:
                # 按 BOM 与常见中文编码依次尝试（优先 utf-8-sig 剥离 Excel UTF-8 BOM）
                for enc in detect_text_encodings(path):
                    try:
                        df = pd.read_csv(path, encoding=enc)
                        break
                    except UnicodeError:
                        continue
                    except pd.errors.EmptyDataError:
                        raise ValueError("文件为空") from None
                else:
                    raise ValueError("无法识别CSV编码（已尝试 UTF-8-SIG/GB18030/GBK/UTF-16）")
            elif suffix in ['.dxf', '.las']:
                # 地形图（高程点、注记、等高线）或点云：按默认选项取点，界面上可先选图层、抽稀方式
                from utils import terrain_import
                if suffix == '.dxf':
                    sources = terrain_import.scan_dxf_terrain(str(path))
                    if not sources:
                        raise ValueError("DXF 中没有找到高程点、高程注记或带标高的等高线")
                    points = terrain_import.build_terrain_points(
                        sources, terrain_import.default_selection(sources)).points
                else:
                    cloud = terrain_import.read_las(str(path))
                    points = terrain_import.cloud_points(cloud, terrain_import.suggest_cell(cloud.xyz))
                return points, DataValidator.validate_points(points), terrain_import.points_frame(points)
            elif as_text:
                points, format_errors, df = DataImporter.import_survey_text(
                    path, cass=(suffix == '.dat')
                )
                issues = DataValidator.validate_points(points)
                issues["format_errors"].extend(format_errors)
                return points, issues, df
            else:
                raise ValueError(f"不支持的文件格式: {suffix}")
                
        except Exception as e:
            raise ValueError(f"文件读取失败: {e}")
            
        if df.empty:
            raise ValueError("文件为空")
            
        mapping = DataImporter.complete_column_mapping(
            df, DataValidator.auto_detect_columns(df)
        )
        points, format_errors = DataImporter.points_from_dataframe(df, mapping)
        issues = DataValidator.validate_points(points)
        issues["format_errors"].extend(format_errors)
        return points, issues, df

    @staticmethod
    def _csv_should_use_text_parser(filepath: Union[str, bytes, os.PathLike]) -> bool:
        """判断 CSV 是否应走通用文本解析（无表头、注释开头或非逗号分隔）。"""
        try:
            line = read_first_nonempty_line(filepath)
        except OSError:
            return False
        if not line:
            return False
        if line.startswith(("#", "*", "//")) or line.upper() in {"BEGIN", "END"}:
            return True
        if "," not in line:
            return True
        return not DataImporter._is_survey_header(DataImporter._split_survey_fields(line))

    @staticmethod
    def _csv_has_header(filepath: Union[str, bytes, os.PathLike]) -> bool:
        """CSV 的第一行是不是表头（而不是第一个测点）。读不了的文件当作有表头，由后面的读取报错。"""
        try:
            line = read_first_nonempty_line(filepath)
        except OSError:
            return True
        if not line:
            return True
        return DataImporter._is_survey_header(DataImporter._split_survey_fields(line))

    @staticmethod
    def _split_survey_fields(line: str) -> List[str]:
        if "," in line:
            if '"' in line:
                try:
                    return [part.strip() for part in next(csv.reader([line]))]
                except csv.Error:
                    pass
            return [part.strip() for part in line.split(",")]
        if any(sep in line for sep in ("，", ";", "；", "\t")):
            return [part.strip() for part in _SURVEY_DELIMITER_RE.split(line)]
        return line.split()

    @staticmethod
    def _is_number_token(text: str) -> bool:
        token = text.strip()
        if not token or "_" in token:
            return False
        try:
            float(token)
            return True
        except ValueError:
            return False

    @staticmethod
    def _is_survey_header(fields: List[str]) -> bool:
        joined = "".join(fields).lstrip("\ufeff").lower()
        if any(keyword in joined for keyword in ("点号", "点名", "编号", "实测", "高程", "坐标", "northing", "easting")):
            return True
        trimmed = list(fields)
        while trimmed and trimmed[-1] == "":
            trimmed.pop()
        is_num = DataImporter._is_number_token
        if len(trimmed) >= 5:
            if (is_num(trimmed[2]) and is_num(trimmed[3]) and is_num(trimmed[4])) or (
                is_num(trimmed[1]) and is_num(trimmed[2]) and is_num(trimmed[3])
            ):
                return False
            return True
        if len(trimmed) == 4:
            if is_num(trimmed[1]) and is_num(trimmed[2]) and is_num(trimmed[3]):
                return False
            return True
        if len(trimmed) == 3:
            if is_num(trimmed[0]) and is_num(trimmed[1]) and is_num(trimmed[2]):
                return False
            return True
        return False

    @staticmethod
    def _looks_like_cass(fields: List[str]) -> bool:
        if len(fields) < 5:
            return False
        if (
            _finite_or_none(fields[2]) is None
            or _finite_or_none(fields[3]) is None
            or _finite_or_none(fields[4]) is None
        ):
            return False
        return _finite_or_none(fields[1]) is None

    @staticmethod
    def _points_to_dataframe(points: List[SurveyPoint]) -> pd.DataFrame:
        rows = {
            "点号": [point.id for point in points],
            "X坐标": [point.x for point in points],
            "Y坐标": [point.y for point in points],
            "实测高程": [point.z for point in points],
        }
        if any(point.has_design_z for point in points):
            rows["设计高程"] = [point.design_z for point in points]
        return pd.DataFrame(rows)

    @staticmethod
    @parallel.gc_paused()
    def import_survey_text(
        filepath: Union[str, bytes, os.PathLike], cass: bool = False
    ) -> Tuple[List[SurveyPoint], List[str], pd.DataFrame]:
        """导入 CASS .dat 或点号/X/Y/Z 的空格、逗号分隔文本。"""
        text = read_text_with_encodings(filepath).lstrip("\ufeff")
        lines = []
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith(("#", "*", "//")):
                continue
            if line.upper() in {"BEGIN", "END"}:
                continue
            lines.append(line)
        if not lines:
            raise ValueError("文件为空")

        first_fields = DataImporter._split_survey_fields(lines[0])
        header = DataImporter._is_survey_header(first_fields)
        body = lines[1:] if header else lines
        if not body:
            raise ValueError("文件为空")
        sample_rows = [DataImporter._split_survey_fields(line) for line in body[:20]]
        detected_header = (
            DataValidator.auto_detect_columns(pd.DataFrame(columns=first_fields))
            if header and not cass else {}
        )
        header_has_xyz = {"x", "y", "z"}.issubset(detected_header)
        use_cass = cass or (not header_has_xyz and any(DataImporter._looks_like_cass(row) for row in sample_rows))

        if header and not use_cass:
            rows = [DataImporter._split_survey_fields(line) for line in body]
            width = max(len(first_fields), max((len(row) for row in rows), default=0))
            columns = list(first_fields) + [f"col{i}" for i in range(len(first_fields), width)]
            for row in rows:
                if len(row) < width:
                    row.extend([""] * (width - len(row)))
            df = pd.DataFrame(rows, columns=columns[:width])
            mapping = DataImporter.complete_column_mapping(df, DataValidator.auto_detect_columns(df))
            points, format_errors = DataImporter.points_from_dataframe(df, mapping)
            return points, format_errors, df

        points: List[SurveyPoint] = []
        format_errors: List[str] = []
        for row_number, line in enumerate(body, start=1):
            fields = DataImporter._split_survey_fields(line)
            try:
                if use_cass:
                    if len(fields) >= 5:
                        point_id, easting, northing, height = fields[0], fields[2], fields[3], fields[4]
                    elif len(fields) == 4:
                        point_id, easting, northing, height = fields[0], fields[1], fields[2], fields[3]
                    elif len(fields) == 3:
                        point_id, easting, northing, height = f"P{row_number}", fields[0], fields[1], fields[2]
                    else:
                        raise ValueError("字段不足")
                    point = SurveyPoint(
                        id=str(point_id).strip() or f"P{row_number}",
                        x=_finite(easting),
                        y=_finite(northing),
                        z=_finite(height),
                    )
                else:
                    if len(fields) >= 4:
                        point = SurveyPoint(
                            id=str(fields[0]).strip() or f"P{row_number}",
                            x=_finite(fields[1]),
                            y=_finite(fields[2]),
                            z=_finite(fields[3]),
                        )
                    elif len(fields) == 3:
                        point = SurveyPoint(
                            id=f"P{row_number}",
                            x=_finite(fields[0]),
                            y=_finite(fields[1]),
                            z=_finite(fields[2]),
                        )
                    else:
                        raise ValueError("字段不足")
                points.append(point)
            except (ValueError, TypeError):
                format_errors.append(f"第{row_number}行: 坐标或高程为空或无法解析，已跳过")
        if not points:
            raise ValueError("没有可解析的测量点")
        return points, format_errors, DataImporter._points_to_dataframe(points)


class DataExporter:
    """数据导出器。

    导出失败时直接抛出异常，由界面把原因展示给用户。
    """

    DETAIL_HEADERS = [
        '三角形编号', '顶点1点号', '顶点1X', '顶点1Y', '顶点1实测高程', '顶点1设计高程', '顶点1高差',
        '顶点2点号', '顶点2X', '顶点2Y', '顶点2实测高程', '顶点2设计高程', '顶点2高差',
        '顶点3点号', '顶点3X', '顶点3Y', '顶点3实测高程', '顶点3设计高程', '顶点3高差',
        '边界内面积(m²)', '平均高差(m)', '挖方量(m³)', '填方量(m³)', '净体积(m³)', '是否混合', '是否被边界裁剪',
    ]
    GRID_CORNER_HEADERS = ['角点(行-列)', '行', '列', 'X', 'Y', '{natural}', '{design}', '施工高度(m)', '备注']
    GRID_CELL_HEADERS = ['方格(行-列)', '左下角点', '右下角点', '右上角点', '左上角点',
                         '计算面积(m²)', '挖方量(m³)', '填方量(m³)', '净方量(m³)', '是否被边界裁剪']

    def __init__(self, project_name: str = "土方计算项目"):
        self.project_name = project_name
        self.calc_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    @classmethod
    def detail_headers(cls, result: CalculationResult) -> List[str]:
        labels = report_labels(result)
        return [
            header.replace("实测高程", labels["natural"]).replace("设计高程", labels["design"])
            for header in cls.DETAIL_HEADERS
        ]

    @staticmethod
    def _iter_grid_corner_rows(result: CalculationResult) -> Iterator[List[Any]]:
        grid = result.grid_check
        if grid is None:
            return
        for corner in grid.corners:
            if not corner.valid:
                yield [corner.name, corner.row, corner.col, corner.x, corner.y, '', '', '', '无法取值']
                continue
            note = '测区外，按相邻三角形外推，仅用于方格内插值' if corner.extrapolated else ''
            yield [corner.name, corner.row, corner.col, corner.x, corner.y,
                   round(corner.natural, 3), round(corner.design, 3), round(corner.height, 3), note]

    @classmethod
    def grid_corner_rows(cls, result: CalculationResult) -> List[List[Any]]:
        return list(cls._iter_grid_corner_rows(result))

    @staticmethod
    def _iter_grid_cell_rows(result: CalculationResult) -> Iterator[List[Any]]:
        grid = result.grid_check
        if grid is None:
            return
        for cell in grid.cells:
            yield [cell.name, *cell.corners, round(cell.area, 3), round(cell.cut, 3), round(cell.fill, 3),
                   round(cell.net, 3), '是' if cell.clipped else '否']

    @classmethod
    def grid_cell_rows(cls, result: CalculationResult) -> List[List[Any]]:
        return list(cls._iter_grid_cell_rows(result))

    @staticmethod
    def _detail_rows(result: CalculationResult):
        for tri in result.triangles:
            if tri.is_boundary:
                continue
            verts = tri.vertex_points
            avg_dz = '' if tri.is_mixed else round(tri.avg_delta_z, 3)
            mixed = '是' if tri.is_mixed else '否'
            clipped = '是' if tri.is_clipped else '否'
            if len(verts) == 3:
                p0, p1, p2 = verts
                yield [
                    tri.id,
                    p0.id, p0.x, p0.y, p0.z, p0.design_z, round(p0.delta_z, 4),
                    p1.id, p1.x, p1.y, p1.z, p1.design_z, round(p1.delta_z, 4),
                    p2.id, p2.x, p2.y, p2.z, p2.design_z, round(p2.delta_z, 4),
                    round(tri.area, 3), avg_dz,
                    round(tri.cut_volume, 3), round(tri.fill_volume, 3), round(tri.volume, 3),
                    mixed, clipped,
                ]
            else:
                row = [tri.id]
                for point in verts:
                    row.extend((point.id, point.x, point.y, point.z, point.design_z, round(point.delta_z, 4)))
                row.extend((
                    round(tri.area, 3), avg_dz,
                    round(tri.cut_volume, 3), round(tri.fill_volume, 3), round(tri.volume, 3),
                    mixed, clipped,
                ))
                yield row

    @staticmethod
    def summary_rows(result: CalculationResult) -> List[List[Any]]:
        """汇总表各行：项目、数值、单位、说明。界面汇总页与报告共用。"""
        labels = report_labels(result)
        rows = [
            ['总挖方量', round(result.total_cut, 3), 'm³', labels["cut"]],
            ['总填方量', round(result.total_fill, 3), 'm³', labels["fill"]],
            ['挖填差值', round(result.net_volume, 3), 'm³', '正值为挖方大（需外运），负值为填方大（需借方）'],
            ['计算面积', round(result.computed_area, 3), 'm²', f'计算边界内且{labels["covered"]}的水平面积'],
        ]
        if result.boundary_area > 0:
            rows.append(['计算边界面积', round(result.boundary_area, 3), 'm²',
                         '已扣除挖空区' if result.holes else ''])
            rows.append(['测点覆盖率', round(result.coverage_ratio * 100, 2), '%', '低于 99.5% 时请核对边界'])
        if result.holes:
            rows.append(['挖空区', len(result.holes), '个', f'面积 {result.hole_area:.3f} m²，不计方量'])
        if result.contours is not None:
            rows.append(['等高线', f'等高距 {result.contours.interval:g} m', '',
                         f'地面 {len(result.contours.natural)} 条、'
                         f'{"后期" if result.is_compare and not result.is_design_tin else "设计面"} '
                         f'{len(result.contours.design)} 条，见 DXF'])
        if result.trimmed_triangles:
            rows.append(['剔除长边三角形', len(result.trimmed_triangles), '个',
                         f'边长超过 {result.max_edge_length:g} m，不计方量'])
        if result.design_description:
            # 斜面、两期对比的说明较长：数值列写类型，完整说明放在说明列
            short = result.design_description.split("：", 1)[0]
            rows.append([labels["design_item"], short, '', result.design_description])
        else:
            rows.append([labels["design_item"], result.design_text, '', ''])
        if result.is_compare:
            rows.append(['设计点数' if result.is_design_tin else '后期测点数', result.compare_point_count, '个', ''])
        rows += [
            ['三角形数', result.triangle_count, '个',
             '两期三角网叠加后的计算单元' if result.is_compare else '参与计算的三角形'],
            ['混合三角形', result.mixed_triangle_count, '个', '跨越零填挖线，已按零线分割'],
            ['边界裁剪三角形', result.clipped_triangle_count, '个', '跨越计算边界，只计边界内部分'],
        ]
        if result.soil_balance is not None:
            rows += result.soil_balance.rows()
        sections = result.sections
        if sections is not None:
            comparison = {label: (diff, relative) for label, _, _, diff, relative in sections.comparison(result)}
            rows += [
                ['断面法', f'间距 {sections.spacing:g} m', '',
                 f'{len(sections.sections)} 个断面，推进方向 {sections.angle:g}°，平均断面法'],
                ['断面法挖方', round(sections.total_cut, 3), 'm³', f'与 TIN 法相差 {_percent(comparison["挖方"][1])}'],
                ['断面法填方', round(sections.total_fill, 3), 'm³', f'与 TIN 法相差 {_percent(comparison["填方"][1])}'],
            ]
        layers = result.layers
        if layers is not None:
            rows.append(['分层土方', layers.title, '', f'{len(layers.rows)} 层'])
            for row in layers.rows:
                rows.append([f'  {row.label(layers.mode)}', f'挖 {row.cut:.3f} / 填 {row.fill:.3f}', 'm³', ''])
        uncertainty = result.uncertainty
        if uncertainty is not None:
            rows.append(['不确定度评定', f'测量中误差 {uncertainty.sigma_measure:g} m', '',
                         f'抽稀外推 {uncertainty.repeats} 次；修正后估计 ± 95% 区间半宽'])
            for label, _, estimate, half, pct in uncertainty.rows():
                rows.append([f'  {label}', f'{estimate:.3f} ± {half:.3f}', 'm³', _half_percent(pct)])
            if uncertainty.recommendations:
                rows.append(['  推荐补测点', len(uncertainty.recommendations), '个',
                             f'内插误差指标可降至 {uncertainty.recommendations[-1].remaining:.0%}'])
            significance = getattr(uncertainty, "significance", None)
            if significance is not None:
                rows.append(['变化显著性', f'{significance.confidence:.0%} 检测限', '', '检测限随地面起伏与点距逐处变化'])
                for label, value, unit, note in significance.rows():
                    rows.append([f'  {label}', round(value, 3), unit, note])
        grid = result.grid_check
        if grid is not None:
            comparison = {label: (diff, relative) for label, _, _, diff, relative in grid.comparison(result)}
            rows += [
                ['方格网校核', f'边长 {grid.spacing:g} m', '', f'计入方格 {len(grid.cells)} 个，三角棱柱体法'],
                ['方格网法挖方', round(grid.total_cut, 3), 'm³', f'与 TIN 法相差 {_percent(comparison["挖方"][1])}'],
                ['方格网法填方', round(grid.total_fill, 3), 'm³', f'与 TIN 法相差 {_percent(comparison["填方"][1])}'],
                ['方格网法挖填差值', round(grid.net_volume, 3), 'm³',
                 f'与 TIN 法相差 {comparison["挖填差值"][0]:+.3f} m³'],
            ]
        if result.has_breaklines:
            rows.append(['特征线', len(result.breaklines) + len(result.compare_breaklines), '条',
                         breakline_note(result)])
        if result.without_breaklines is not None:
            cut, fill = result.without_breaklines
            rows += [
                ['不加特征线挖方', round(cut, 3), 'm³', f'加特征线后相差 {result.total_cut - cut:+.3f} m³'],
                ['不加特征线填方', round(fill, 3), 'm³', f'加特征线后相差 {result.total_fill - fill:+.3f} m³'],
            ]
        return rows

    @staticmethod
    def _iter_breakline_rows(result: CalculationResult) -> Iterator[List[Any]]:
        """流式生成特征线顶点行。"""
        groups = [("前期" if result.is_compare else "", result.breaklines)]
        if result.is_compare:
            groups.append(("后期", result.compare_breaklines))
        number = 0
        for period, lines in groups:
            for line in lines:
                number += 1
                for index, (x, y, z) in enumerate(line.vertices, 1):
                    yield [number, line.name, period, index, round(x, 3), round(y, 3),
                           "取测点高程" if z is None else round(z, 3)]

    @classmethod
    def breakline_rows(cls, result: CalculationResult) -> List[List[Any]]:
        """特征线页：每个顶点一行。"""
        return list(cls._iter_breakline_rows(result))

    @staticmethod
    def check_rows(points: Optional[List[SurveyPoint]], result: CalculationResult, limit: int = 30) -> List[List[Any]]:
        """异常数据检查页：导入检查结果 + 计算过程中的提示。"""
        rows: List[List[Any]] = []
        if points is not None:
            issues = DataValidator.validate_points(points)
            for key, name in ISSUE_NAMES.items():
                items = issues.get(key, [])
                detail = "；".join(items[:limit]) + (f"；……共 {len(items)} 条" if len(items) > limit else "")
                rows.append([name, len(items), detail or "未发现"])
        rows.append(["计算提示", len(result.warnings), "\n".join(result.warnings) or "无"])
        if result.grid_check is not None:
            grid_warnings = result.grid_check.warnings
            rows.append(["方格网校核提示", len(grid_warnings), "\n".join(grid_warnings) or "无"])
        return rows

    def export_summary_excel(
        self,
        result: CalculationResult,
        filepath: Union[str, bytes, os.PathLike],
        points: Optional[List[SurveyPoint]] = None,
    ) -> bool:
        """导出汇总表、三角形明细和异常数据检查。

        使用只写模式流式写入同目录临时文件再刷盘原子替换，避免大表在内存中复制整份工作簿。
        """
        with atomic_open_binary(filepath, mode="w+b", create_parents=False) as handle:
            wb = openpyxl.Workbook(write_only=True)
            try:
                header_font = Font(bold=True, size=11, color="FFFFFF")
                header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
                center = Alignment(horizontal='center', vertical='center')

                def header(ws, values):
                    cells = []
                    for value in values:
                        cell = WriteOnlyCell(ws, value=_excel_safe(value))
                        cell.font, cell.fill, cell.alignment = header_font, header_fill, center
                        cells.append(cell)
                    ws.append(cells)

                def bold(ws, value, size=11):
                    cell = WriteOnlyCell(ws, value=_excel_safe(value))
                    cell.font = Font(bold=True, size=size)
                    return cell

                labels = report_labels(result)
                ws1 = wb.create_sheet("土方量汇总表")
                for column, width in zip("ABCDEF", (18, 26, 10, 44, 18, 18)):
                    ws1.column_dimensions[column].width = width
                ws1.append([bold(ws1, self.project_name, 14)])
                ws1.append([bold(ws1, "土方量计算汇总表")])
                ws1.append([])
                ws1.append(_excel_row(["计算日期", self.calc_date, "", "计算方法", labels["method"]]))
                ws1.append(_excel_row([labels["design_item"], result.design_text, "", "计算边界顶点数", len(result.boundary_points or [])]))
                ws1.append([])
                header(ws1, ['项目', '数值', '单位', '说明'])
                for row in self.summary_rows(result):
                    ws1.append(_excel_row(row))

                if result.boundary_points:
                    self._write_boundary_sheet(wb.create_sheet("计算边界"), result, points or [], header, bold)

                ws2 = wb.create_sheet("三角形计算明细")
                ws2.freeze_panes = "B2"
                detail_headers = self.detail_headers(result)
                for index in range(len(detail_headers)):
                    ws2.column_dimensions[get_column_letter(index + 1)].width = 14
                header(ws2, detail_headers)
                for row in self._detail_rows(result):
                    ws2.append(_excel_row(row))

                ws3 = wb.create_sheet("异常数据检查")
                ws3.column_dimensions["A"].width = 14
                ws3.column_dimensions["B"].width = 10
                ws3.column_dimensions["C"].width = 100
                header(ws3, ["检查项目", "发现数量", "详细信息"])
                for row in self.check_rows(points, result):
                    ws3.append(_excel_row(row))

                grid = result.grid_check
                if grid is not None:
                    ws4 = wb.create_sheet("方格网校核")
                    for column, width in zip("ABCDEF", (16, 16, 16, 16, 12, 30)):
                        ws4.column_dimensions[column].width = width
                    ws4.append([bold(ws4, f"方格网法校核（边长 {grid.spacing:g} m，三角棱柱体法）", 12)])
                    ws4.append(_excel_row(["方格网原点", f"({grid.origin[0]:.3f}, {grid.origin[1]:.3f})", "行 × 列",
                                           f"{grid.rows} × {grid.cols}", "计入方格", len(grid.cells)]))
                    ws4.append([])
                    header(ws4, ["项目", "TIN 法", "方格网法", "差值", "相对差"])
                    for label, tin_value, grid_value, diff, relative in grid.comparison(result):
                        ws4.append(_excel_row([label, round(tin_value, 3), round(grid_value, 3), round(diff, 3), _percent(relative)]))
                    ws4.append([])
                    ws4.append(["说明", "角点高程由三角网线性插值，每个方格沿左下—右上对角线分成两个三角形，"
                                "按边界精确裁剪、按零线分割。与 TIN 法的差异反映方格取样密度的影响。"])
                    for warning in grid.warnings:
                        ws4.append(_excel_row(["提示", warning]))

                    ws5 = wb.create_sheet("方格网角点")
                    ws5.freeze_panes = "A2"
                    header(ws5, [h.format(natural=labels["natural"], design=labels["design"]) for h in self.GRID_CORNER_HEADERS])
                    for row in self._iter_grid_corner_rows(result):
                        ws5.append(_excel_row(row))

                    ws6 = wb.create_sheet("方格网方格")
                    ws6.freeze_panes = "A2"
                    header(ws6, self.GRID_CELL_HEADERS)
                    for row in self._iter_grid_cell_rows(result):
                        ws6.append(_excel_row(row))

                if result.has_breaklines:
                    ws_break = wb.create_sheet("特征线")
                    ws_break.freeze_panes = "A2"
                    for column, width in zip("ABCDEFG", (8, 18, 8, 10, 16, 16, 14)):
                        ws_break.column_dimensions[column].width = width
                    header(ws_break, ["序号", "名称", "期次", "顶点", "X", "Y", "高程"])
                    for row in self._iter_breakline_rows(result):
                        ws_break.append(_excel_row(row))
                sections = result.sections
                if sections is not None:
                    ws7 = wb.create_sheet("断面法")
                    for column, width in zip("ABCDEFGH", (10, 14, 16, 16, 14, 16, 16, 30)):
                        ws7.column_dimensions[column].width = width
                    ws7.append([bold(ws7, f"断面法（间距 {sections.spacing:g} m，推进方向 {sections.angle:g}°，平均断面法）", 12)])
                    ws7.append([])
                    header(ws7, ["项目", "TIN 法", "断面法", "差值", "相对差"])
                    for label, tin_value, value, diff, relative in sections.comparison(result):
                        ws7.append(_excel_row([label, round(tin_value, 3), round(value, 3), round(diff, 3), _percent(relative)]))
                    ws7.append([])
                    header(ws7, ["断面", "里程(m)", "挖方面积(m²)", "填方面积(m²)", "至下一断面(m)",
                                 "区间挖方(m³)", "区间填方(m³)", "断面起点 X, Y"])
                    for k, section in enumerate(sections.sections):
                        interval = sections.volumes[k] if k < len(sections.volumes) else ("", "", "")
                        ws7.append(_excel_row([section.index, round(section.station, 3), round(section.cut_area, 3),
                                               round(section.fill_area, 3),
                                               *[round(value, 3) if value != "" else "" for value in interval],
                                               f"{section.start[0]:.3f}, {section.start[1]:.3f}"]))
                    for warning in sections.warnings:
                        ws7.append(_excel_row(["提示", warning]))

                layers = result.layers
                if layers is not None:
                    ws8 = wb.create_sheet("分层土方")
                    for column, width in zip("ABC", (28, 16, 16)):
                        ws8.column_dimensions[column].width = width
                    ws8.append([bold(ws8, f"分层土方（{layers.title}）", 12)])
                    ws8.append([])
                    header(ws8, ["分层", "挖方(m³)", "填方(m³)"])
                    for row in layers.rows:
                        ws8.append(_excel_row([row.label(layers.mode), round(row.cut, 3), round(row.fill, 3)]))
                    ws8.append(_excel_row(["合计", round(layers.total_cut, 3), round(layers.total_fill, 3)]))

                uncertainty = result.uncertainty
                if uncertainty is not None:
                    ws9 = wb.create_sheet("不确定度评定")
                    for column, width in zip("ABCDEF", (16, 16, 16, 18, 14, 40)):
                        ws9.column_dimensions[column].width = width
                    ws9.append([bold(ws9, "土方量不确定度评定", 12)])
                    ws9.append(_excel_row([f"测量中误差 {uncertainty.sigma_measure:g} m，系统误差 {uncertainty.sigma_bias:g} m，"
                                           f"抽稀外推 {uncertainty.repeats} 次"]))
                    ws9.append([])
                    header(ws9, ["项目", "TIN 法(m³)", "修正后估计(m³)", "95% 区间半宽(m³)", "半宽占比", "其中内插 / 测量 1σ(m³)"])
                    for (label, tin, estimate, half, pct), interp, measure in zip(
                            uncertainty.rows(), uncertainty.interp_sigma, uncertainty.measure_sigma):
                        ws9.append(_excel_row([label, round(tin, 3), round(estimate, 3), round(half, 3), _half_percent(pct),
                                               f"{interp:.3f} / {measure:.3f}"]))
                    if uncertainty.recommendations:
                        ws9.append([])
                        ws9.append([bold(ws9, "推荐补测点（按收益从大到小）", 11)])
                        header(ws9, ["序号", "X", "Y", "误差指标减少(m³)", "补到此点后剩余"])
                        for k, item in enumerate(uncertainty.recommendations, 1):
                            ws9.append(_excel_row([f"R{k}", round(item.x, 3), round(item.y, 3), round(item.reduction, 3),
                                                   f"{item.remaining:.0%}"]))
                    significance = getattr(uncertainty, "significance", None)
                    if significance is not None:
                        ws9.append([])
                        ws9.append([bold(ws9, f"变化显著性（{significance.confidence:.0%} 检测限，格网 {significance.cell:g} m）", 11)])
                        header(ws9, ["项目", "数值", "单位", "说明"])
                        for label, value, unit, note in significance.rows():
                            ws9.append(_excel_row([label, round(value, 3), unit, note]))
                        ws9.append(_excel_row(["对照", round(significance.fixed_lod, 3), "m",
                                               f"只计测量误差的常数检测限，判为显著的面积 {significance.fixed_significant_area:,.0f} m²"]))
                    for warning in uncertainty.warnings:
                        ws9.append(_excel_row(["提示", warning]))

                wb.save(handle)
            finally:
                try:
                    wb.close()
                except Exception:
                    pass
        return True

    @staticmethod
    def _write_boundary_sheet(ws, result: CalculationResult, points: List[SurveyPoint], header, bold) -> None:
        """计算边界坐标表：顶点坐标、对应测点点号、边长，末尾写周长和面积。"""
        from core.boundary_check import edge_lengths
        from utils.boundary_io import BOUNDARY_TABLE_HEADERS, boundary_table

        ring = result.boundary_points
        for column, width in zip("ABCDE", (8, 14, 18, 18, 18)):
            ws.column_dimensions[column].width = width
        ws.append([bold(ws, "计算边界坐标表", 12)])
        ws.append([f"共 {len(ring)} 个顶点，按连线顺序排列；“点号”为与该顶点重合的测点，空白表示不是测点"])
        ws.append([])
        header(ws, BOUNDARY_TABLE_HEADERS)
        for row in boundary_table(ring, points):
            ws.append(_excel_row(row))
        ws.append([])
        ws.append(_excel_row(["周长", "", "", "", round(sum(edge_lengths(ring)), 3)]))
        ws.append(_excel_row(["面积", "", "", "", round(result.boundary_area, 3)]))

    def export_triangles_csv(self, result: CalculationResult, filepath: Union[str, bytes, os.PathLike]) -> bool:
        """流式导出三角形明细 CSV（避免大三角网整表转 DataFrame 占内存）。"""
        with atomic_open_text(filepath, encoding="utf-8-sig", newline="", create_parents=False) as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(self.detail_headers(result))
            writer.writerows(self._detail_rows(result))
        return True

    def export_boundary_dxf(
        self,
        result: CalculationResult,
        filepath: Union[str, bytes, os.PathLike],
        points: Optional[List[SurveyPoint]] = None,
    ) -> bool:
        """流式导出计算边界（闭合多段线，顶点标点号）、挖空区、零填挖线与三角网到 DXF。

        采用 R12 格式的 POLYLINE，AutoCAD、CASS 等都能直接打开。
        """
        with atomic_open_text(filepath, encoding="utf-8", create_parents=False) as handle:
            write = handle.write
            write("0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n0\nENDSEC\n")
            write("0\nSECTION\n2\nENTITIES\n")
            if result.boundary_points:
                write(self._dxf_polyline("BOUNDARY", result.boundary_points, closed=True))
                handle.writelines(self._dxf_boundary_labels(result.boundary_points, points or []))
            for hole in result.holes:
                if hole:
                    write(self._dxf_polyline("HOLE", hole, closed=True))
            for polyline in chain_segments(extract_zero_contour_segments(result)):
                if len(polyline) >= 2:
                    write(self._dxf_polyline("ZERO_CONTOUR", polyline, closed=False))
            if result.grid_check is not None:
                handle.writelines(self._iter_dxf_grid(result.grid_check))
            for line in list(result.breaklines) + list(result.compare_breaklines):
                if len(line.vertices) >= 2:
                    write(self._dxf_polyline("BREAKLINE", [(x, y) for x, y, _ in line.vertices], closed=False))
            handle.writelines(self._iter_dxf_tin(result))
            if result.contours is not None:
                handle.writelines(self._iter_dxf_contours(result))
            if result.sections is not None:
                size = max(result.sections.spacing * 0.15, 0.3)
                for section in result.sections.sections:
                    write(self._dxf_polyline("SECTION", [section.start, section.end], closed=False))
                    write(self._dxf_text("SECTION", section.start[0], section.start[1], size, f"{section.index}"))
            write("0\nENDSEC\n0\nEOF\n")
        return True

    def export_boundary_only_dxf(
        self,
        ring: Sequence[Tuple[float, float]],
        filepath: Union[str, bytes, os.PathLike],
        points: Optional[List[SurveyPoint]] = None,
    ) -> bool:
        """只导出计算边界（边界页“导出边界”用），本程序“导入边界文件”可原样读回。"""
        with atomic_open_text(filepath, encoding="utf-8", create_parents=False) as handle:
            write = handle.write
            write("0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n0\nENDSEC\n")
            write("0\nSECTION\n2\nENTITIES\n")
            if ring:
                write(self._dxf_polyline("BOUNDARY", ring, closed=True))
                handle.writelines(self._dxf_boundary_labels(ring, points or []))
            write("0\nENDSEC\n0\nEOF\n")
        return True

    # 顶点多于这个数（如圆弧折线化后的边界）时不标注，免得图上糊成一片
    BOUNDARY_LABEL_LIMIT = 500

    @classmethod
    def _dxf_boundary_labels(cls, ring, points: List[SurveyPoint]) -> List[str]:
        """BOUNDARY_POINT 图层：每个边界顶点标对应的测点点号，不是测点的标序号。

        R12 的文字按图纸代码页解释，含中文的点号改标序号，避免乱码。
        """
        if not ring or len(ring) > cls.BOUNDARY_LABEL_LIMIT:
            return []
        from utils.boundary_io import vertex_ids

        xs = [float(x) for x, _ in ring]
        ys = [float(y) for _, y in ring]
        size = max(max(xs) - min(xs), max(ys) - min(ys)) * 0.012 or 0.5
        labels = []
        for index, ((x, y), point_id) in enumerate(zip(ring, vertex_ids(ring, points)), 1):
            text = point_id if point_id and point_id.isascii() else str(index)
            labels.append(cls._dxf_text("BOUNDARY_POINT", float(x) + size * 0.4, float(y) + size * 0.4, size, text))
        return labels

    @staticmethod
    def _dxf_sanitize_text(text: Any) -> str:
        return str(text).replace("\r", " ").replace("\n", " ")

    @classmethod
    def _dxf_polyline(cls, layer: str, points, closed: bool, elevation: float = 0.0) -> str:
        clean_layer = cls._dxf_sanitize_text(layer)
        z = repr(float(elevation))
        lines = [f"0\nPOLYLINE\n8\n{clean_layer}\n66\n1\n10\n0.0\n20\n0.0\n30\n{z}\n70\n{1 if closed else 0}\n"]
        for x, y in points:
            lines.append(f"0\nVERTEX\n8\n{clean_layer}\n10\n{float(x)!r}\n20\n{float(y)!r}\n30\n{z}\n")
        lines.append(f"0\nSEQEND\n8\n{clean_layer}\n")
        return "".join(lines)

    @staticmethod
    def _iter_dxf_tin(result: CalculationResult) -> Iterator[str]:
        """流式生成 TIN 图层的 3DFACE，避免大三角网导出时在内存中堆积巨量字符串。"""
        for tri in result.triangles:
            if tri.is_boundary:
                continue
            corners = list(tri.vertex_points) + [tri.vertex_points[-1]]
            codes = "".join(
                f"1{k}\n{float(p.x)!r}\n2{k}\n{float(p.y)!r}\n3{k}\n{float(p.z)!r}\n"
                for k, p in enumerate(corners)
            )
            yield f"0\n3DFACE\n8\nTIN\n{codes}"

    @classmethod
    def _dxf_tin(cls, result: CalculationResult) -> List[str]:
        """参与计算的三角形，TIN 图层的 3DFACE（顶点带实测/前期高程），便于在 CAD 中与其他软件的三角网核对。"""
        return list(cls._iter_dxf_tin(result))

    @classmethod
    def _dxf_text(cls, layer: str, x: float, y: float, height: float, text: str) -> str:
        clean_layer = cls._dxf_sanitize_text(layer)
        clean_text = cls._dxf_sanitize_text(text)
        return (
            f"0\nTEXT\n8\n{clean_layer}\n10\n{float(x)!r}\n20\n{float(y)!r}\n"
            f"30\n0.0\n40\n{float(height)!r}\n1\n{clean_text}\n"
        )

    @classmethod
    def _iter_dxf_grid(cls, grid) -> Iterator[str]:
        """流式生成方格网图元。"""
        a = grid.spacing
        x0, y0 = grid.origin
        x1, y1 = x0 + grid.cols * a, y0 + grid.rows * a
        for i in range(grid.cols + 1):
            yield cls._dxf_polyline("GRID", [(x0 + i * a, y0), (x0 + i * a, y1)], closed=False)
        for j in range(grid.rows + 1):
            yield cls._dxf_polyline("GRID", [(x0, y0 + j * a), (x1, y0 + j * a)], closed=False)
        size = a * 0.08
        for corner in grid.corners:
            # 测区外外推的角点不是实测值，图上不标注
            if not corner.valid or corner.extrapolated:
                continue
            yield cls._dxf_text("GRID_HEIGHT", corner.x + size * 0.5, corner.y + size * 0.5, size,
                                f"{corner.height:+.2f}")
            yield cls._dxf_text("GRID_ELEV", corner.x + size * 0.5, corner.y - size * 1.5, size * 0.8,
                                f"{corner.natural:.2f}/{corner.design:.2f}")
        for cell in grid.cells:
            cx = x0 + (cell.col - 0.5) * a
            cy = y0 + (cell.row - 0.5) * a
            if cell.cut > 0 and cell.fill > 0:
                text = f"+{cell.cut:.1f}/-{cell.fill:.1f}"
            else:
                text = f"{cell.net:+.1f}"
            yield cls._dxf_text("GRID_VOLUME", cx - a * 0.3, cy, size, text)

    @classmethod
    def _dxf_grid(cls, grid) -> List[str]:
        """方格网图：GRID 方格线、GRID_HEIGHT 角点施工高度、GRID_ELEV 角点 地面/设计 高程、GRID_VOLUME 方格方量。

        方格线铺满计算范围的外接矩形；方量只计计算范围以内的部分。

        文字只含数字和符号，R12 下无需处理中文编码。
        """
        return list(cls._iter_dxf_grid(grid))

    @classmethod
    def _iter_dxf_contours(cls, result: CalculationResult) -> Iterator[str]:
        contours = result.contours
        size = max(contours.interval * 0.5, 0.2)
        for prefix, items in (("", contours.natural), ("DESIGN_", contours.design)):
            for contour in items:
                if len(contour.polyline) < 2:
                    continue
                layer = f"{prefix}CONTOUR_MAJOR" if contour.major else f"{prefix}CONTOUR"
                yield cls._dxf_polyline(layer, contour.polyline, closed=False, elevation=contour.level)
                if contour.major:
                    x, y = contour.polyline[len(contour.polyline) // 2]
                    yield cls._dxf_text(f"{prefix}CONTOUR_LABEL", x, y, size, f"{contour.level:g}")

    @classmethod
    def _dxf_contours(cls, result: CalculationResult) -> List[str]:
        """等高线：多段线标高即等高线高程，可直接在 CAD/CASS 中当作等高线使用。

        地面等高线在 CONTOUR（首曲线）/ CONTOUR_MAJOR（计曲线），设计面（两期对比时为后期地面）
        在 DESIGN_CONTOUR / DESIGN_CONTOUR_MAJOR；计曲线中部标注高程（CONTOUR_LABEL）。
        """
        return list(cls._iter_dxf_contours(result))

    def generate_report_text(self, result: CalculationResult, point_count: int) -> str:
        """生成文本报告"""
        labels = report_labels(result)
        if result.net_volume > 0:
            balance = "(挖方大于填方，需外运)"
        elif result.net_volume < 0:
            balance = "(填方大于挖方，需借方)"
        else:
            balance = "(挖填平衡)"
        area_lines = f"计算面积: {result.computed_area:.3f} m²"
        if result.boundary_area > 0:
            area_lines += (
                f"\n计算边界面积: {result.boundary_area:.3f} m²"
                f"（{'已扣除挖空区，' if result.holes else ''}测点覆盖率 {result.coverage_ratio * 100:.2f}%）"
            )
        if result.holes:
            area_lines += f"\n挖空区: {len(result.holes)} 个，面积 {result.hole_area:.3f} m²，不计方量"
        if result.trimmed_triangles:
            area_lines += (
                f"\n三角网清理: 剔除边长超过 {result.max_edge_length:g} m 的三角形 "
                f"{len(result.trimmed_triangles)} 个，不计方量"
            )
        warnings = "\n".join(f"- {item}" for item in result.warnings) or "无"
        point_lines = f"测量点数: {point_count}"
        if result.is_design_tin:
            point_lines = f"实测点数: {point_count}\n设计点数: {result.compare_point_count}"
            notes = (
                "1. 实测点、设计点分别构建TIN三角网，两网精确叠加后，每个计算单元内实测地面和设计面均为平面。\n"
                "2. 高差 = 实测高程 − 设计高程；正为挖方，负为填方。\n"
                "3. 跨越计算边界的单元按边界精确裁剪；只计算实测与设计三角网都覆盖的部分。\n"
                "4. 混合挖填单元已按零填挖线分割计算，避免正负高差抵消。\n"
                "5. 计算结果仅供工程参考，正式计量请以复核成果为准。"
            )
        elif result.is_compare:
            point_lines = f"前期测点数: {point_count}\n后期测点数: {result.compare_point_count}"
            notes = (
                "1. 前期、后期测点分别构建TIN三角网，两网精确叠加后，每个计算单元内两期地面均为平面。\n"
                "2. 高差 = 前期高程 − 后期高程；正为挖除，负为填筑。\n"
                "3. 跨越计算边界的单元按边界精确裁剪；只计算两期都有测点覆盖的部分。\n"
                "4. 混合挖填单元已按零填挖线分割计算，避免正负高差抵消。\n"
                "5. 计算结果仅供工程参考，正式计量请以复核成果为准。"
            )
        else:
            notes = (
                "1. 本成果基于实测点构建TIN三角网，按水平投影面积×平均高差法计算。\n"
                "2. 跨越计算边界的三角形按边界精确裁剪，只计边界以内部分。\n"
                "3. 混合挖填三角形已按零填挖线分割计算，避免正负高差抵消。\n"
                "4. 所有三角形均保留面积、顶点高程、高差及分项体积，可逐项复核。\n"
                "5. 计算结果仅供工程参考，正式计量请以复核成果为准。"
            )
        if result.has_breaklines:
            notes += f"\n6. {breakline_note(result)}。"
            if result.without_breaklines is not None:
                cut, fill = result.without_breaklines
                notes += (f"不加特征线时挖方 {cut:.3f} m³、填方 {fill:.3f} m³，"
                          f"加特征线后分别相差 {result.total_cut - cut:+.3f}、{result.total_fill - fill:+.3f} m³。")
        section_text = ""
        if result.sections is not None:
            lines = [f"断面间距 {result.sections.spacing:g} m，推进方向 {result.sections.angle:g}°，"
                     f"共 {len(result.sections.sections)} 个断面，平均断面法"]
            for label, tin_value, value, diff, relative in result.sections.comparison(result):
                lines.append(f"{label}: 断面法 {value:.3f} m³，TIN 法 {tin_value:.3f} m³，"
                             f"相差 {diff:+.3f} m³（{_percent(relative)}）")
            lines += [f"- {item}" for item in result.sections.warnings]
            section_text = "\n【断面法校核】\n" + "\n".join(lines) + "\n"
        if result.layers is not None:
            section_text += "\n【分层土方】\n" + result.layers.title + "\n" + "\n".join(
                f"{row.label(result.layers.mode)}: 挖方 {row.cut:.3f} m³，填方 {row.fill:.3f} m³"
                for row in result.layers.rows) + "\n"
        if result.uncertainty is not None:
            uncertainty = result.uncertainty
            lines = [f"测量中误差 {uncertainty.sigma_measure:g} m，抽稀外推 {uncertainty.repeats} 次（修正后估计 ± 95% 区间半宽）"]
            lines += [f"{label}: TIN 法 {tin:.3f} m³，修正后 {estimate:.3f} ± {half:.3f} m³（{_half_percent(pct)}）"
                      for label, tin, estimate, half, pct in uncertainty.rows()]
            lines += [f"推荐补测点 R{k}: X={item.x:.3f}, Y={item.y:.3f}"
                      for k, item in enumerate(uncertainty.recommendations, 1)]
            significance = getattr(uncertainty, "significance", None)
            if significance is not None:
                lines.append(f"变化显著性（{significance.confidence:.0%} 检测限）：{significance.summary_text()}")
            lines += [f"- {item}" for item in uncertainty.warnings]
            section_text += "\n【不确定度评定】\n" + "\n".join(lines) + "\n"
        balance_section = ""
        if result.soil_balance is not None:
            balance_section = "\n【土方平衡】\n" + "\n".join(
                f"{label}: {value}{' ' + unit if unit else ''}" + (f"（{note}）" if note else "")
                for label, value, unit, note in result.soil_balance.rows()
            ) + "\n"
        grid_section = ""
        grid = result.grid_check
        if grid is not None:
            lines = [
                f"方格边长: {grid.spacing:g} m，方格网 {grid.rows} 行 × {grid.cols} 列，计入方格 {len(grid.cells)} 个",
                "计算方法: 角点高程由三角网插值，每格沿对角线分为两个三角形（三角棱柱体法）",
            ]
            for label, tin_value, grid_value, diff, relative in grid.comparison(result):
                unit = "m²" if label == "计算面积" else "m³"
                lines.append(
                    f"{label}: 方格网法 {grid_value:.3f} {unit}，TIN 法 {tin_value:.3f} {unit}，"
                    f"相差 {diff:+.3f} {unit}（{_percent(relative)}）"
                )
            lines += [f"- {item}" for item in grid.warnings]
            grid_section = "\n【方格网校核】\n" + "\n".join(lines) + "\n"
        return f"""
============================================================
              {self.project_name} - 土方计算报告
============================================================

【项目基本信息】
计算日期: {self.calc_date}
计算方法: {labels["method"]}
{point_lines}
三角形总数: {result.triangle_count}
混合挖填三角形: {result.mixed_triangle_count}
边界裁剪三角形: {result.clipped_triangle_count}
计算边界顶点数: {len(result.boundary_points) if result.boundary_points else 0}
{labels["design_item"]}: {result.design_text}
{area_lines}

【计算结果汇总】
总挖方量: {result.total_cut:.3f} m³
总填方量: {result.total_fill:.3f} m³
挖填差值: {result.net_volume:.3f} m³
{balance}
{balance_section}{section_text}{grid_section}
【计算提示】
{warnings}

【说明】
{notes}

============================================================
"""

    def export_pdf_report(
        self,
        result: CalculationResult,
        point_count: int,
        points: List[SurveyPoint],
        boundary: List[Tuple[float, float]],
        filepath: Union[str, bytes, os.PathLike],
    ) -> bool:
        """导出含挖填汇总与成果图的 PDF 计算书。"""
        from matplotlib.backends.backend_pdf import PdfPages
        from matplotlib.figure import Figure
        from utils.plotter import create_standalone_figure, setup_chinese_font

        setup_chinese_font()
        target = Path(os.fsdecode(filepath))
        fd, temp_path = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".pdf.tmp", dir=target.parent)
        os.close(fd)
        try:
            with PdfPages(temp_path) as pdf:
                summary = Figure(figsize=(8.27, 11.69))
                axis = summary.add_subplot(111)
                axis.axis("off")
                axis.text(
                    0.06,
                    0.97,
                    self.generate_report_text(result, point_count).strip(),
                    va="top",
                    ha="left",
                    fontsize=9,
                    wrap=True,
                    transform=axis.transAxes,
                )
                pdf.savefig(summary)
                summary.clear()

                for page in self._boundary_pages(boundary or result.boundary_points, points, result):
                    pdf.savefig(page)
                    page.clear()

                figure = create_standalone_figure(result, points, boundary, self.project_name)
                pdf.savefig(figure)
                figure.clear()
                if result.sections is not None:
                    from utils.plotter import create_section_pages
                    for page in create_section_pages(result, self.project_name):
                        pdf.savefig(page)
                        page.clear()
            try:
                with open(temp_path, "r+b") as sync_handle:
                    os.fsync(sync_handle.fileno())
            except OSError:
                pass
            os.replace(temp_path, target)
        except BaseException:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
            raise
        return True

    # 计算书里的边界坐标表：每页行数、最多列出的顶点数（更多时指向 Excel 报告）
    PDF_BOUNDARY_ROWS_PER_PAGE = 40
    PDF_BOUNDARY_ROW_LIMIT = 120

    def _boundary_pages(self, ring, points: List[SurveyPoint], result: CalculationResult):
        """计算书的“计算边界坐标表”页。"""
        from matplotlib.figure import Figure
        from core.boundary_check import edge_lengths
        from utils.boundary_io import BOUNDARY_TABLE_HEADERS, boundary_table

        if not ring:
            return []
        summary = (f"共 {len(ring)} 个顶点，周长 {sum(edge_lengths(ring)):.3f} m，"
                   f"面积 {abs(result.boundary_area):.3f} m²")
        rows = boundary_table(ring, points)
        if len(rows) > self.PDF_BOUNDARY_ROW_LIMIT:
            page = Figure(figsize=(8.27, 11.69))
            axis = page.add_subplot(111)
            axis.axis("off")
            axis.text(0.06, 0.97, f"计算边界坐标表\n\n{summary}\n顶点较多（多为圆弧折线化），"
                      f"坐标见 Excel 报告的“计算边界”表。", va="top", ha="left", fontsize=10,
                      transform=axis.transAxes)
            return [page]
        pages = []
        per_page = self.PDF_BOUNDARY_ROWS_PER_PAGE
        for start in range(0, len(rows), per_page):
            page = Figure(figsize=(8.27, 11.69))
            axis = page.add_subplot(111)
            axis.axis("off")
            title = "计算边界坐标表" + (f"（续 {start // per_page + 1}）" if start else "")
            axis.set_title(f"{self.project_name}  {title}\n{summary}", fontsize=10, loc="left")
            chunk = rows[start:start + per_page]
            cells = [[str(n), point_id or "", f"{x:.3f}", f"{y:.3f}", f"{length:.3f}"]
                     for n, point_id, x, y, length in chunk]
            table = axis.table(cellText=cells, colLabels=BOUNDARY_TABLE_HEADERS, loc="upper center",
                               colWidths=[0.08, 0.16, 0.24, 0.24, 0.2], cellLoc="center")
            table.auto_set_font_size(False)
            table.set_fontsize(8)
            table.scale(1, 1.25)
            pages.append(page)
        return pages


PROJECT_FORMAT_VERSION = 3
# 仅含 2.0 设置的工程保留旧格式；新计算设置须让旧程序明确拒绝，避免静默漏算。
PROJECT_FORMAT_VERSION_LEGACY = 2
DESIGN_MODES = ("flat", "plane", "compare", "design_tin")   # design_tin：设计点在 design_points 中


def _reject_json_constant(token: str) -> None:
    raise ValueError(f"工程文件包含非法数值常量（{token}）")


def _validate_finite_tree(value: Any, label: str) -> None:
    """递归校验嵌套结构中不得出现 NaN / Inf。"""
    if isinstance(value, (float, np.floating)):
        if not math.isfinite(float(value)):
            raise ValueError(f"{label} 包含非有限数值（NaN/Inf）")
    elif isinstance(value, dict):
        for key, item in value.items():
            _validate_finite_tree(item, f"{label}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value, 1):
            _validate_finite_tree(item, f"{label}[{index}]")


def _parse_optional_float(
    value: Any,
    label: str,
    *,
    zero_is_none: bool = False,
    positive: bool = False,
) -> Optional[float]:
    if value is None:
        return None
    try:
        number = _finite(value)
    except ValueError as exc:
        raise ValueError(f"{label} 数值无效: {exc}") from exc
    if zero_is_none and number == 0.0:
        return None
    if positive and number <= 0.0:
        raise ValueError(f"{label} 必须大于 0")
    return number


def _validate_float_dict(
    raw: Any,
    label: str,
    *,
    positive: bool = False,
) -> Optional[Dict[str, float]]:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"{label} 格式无效，应为字典对象")
    if not raw:
        return None
    cleaned: Dict[str, float] = {}
    for key, value in raw.items():
        try:
            number = _finite(value)
        except ValueError as exc:
            raise ValueError(f"{label}.{key} 数值无效: {exc}") from exc
        if positive and number <= 0.0:
            raise ValueError(f"{label}.{key} 必须大于 0")
        cleaned[str(key)] = number
    return cleaned


def _validate_mapping(raw: Any, label: str) -> Dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{label} 格式无效，应为字典对象")
    _validate_finite_tree(raw, label)
    return raw


def _validate_optional_dict(raw: Any, label: str) -> Optional[Dict[str, Any]]:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"{label} 格式无效，应为字典对象")
    _validate_finite_tree(raw, label)
    return raw or None


def _validate_optional_str(raw: Any, label: str, default: str = "") -> str:
    if raw is None:
        return default
    if not isinstance(raw, str):
        raise ValueError(f"{label} 格式无效，应为字符串")
    return raw or default


def _validate_xy_ring(
    raw: Any,
    label: str,
    *,
    allow_empty: bool,
) -> List[Tuple[float, float]]:
    if raw is None:
        if allow_empty:
            return []
        raise ValueError(f"{label} 至少需要 3 个顶点")
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{label} 格式无效，应为坐标列表")
    if not raw:
        if allow_empty:
            return []
        raise ValueError(f"{label} 至少需要 3 个顶点")
    ring: List[Tuple[float, float]] = []
    for index, vertex in enumerate(raw, 1):
        if not isinstance(vertex, (list, tuple)) or len(vertex) != 2:
            raise ValueError(f"{label} 第 {index} 个顶点格式无效，应为 [x, y]")
        try:
            x = _finite(vertex[0])
            y = _finite(vertex[1])
        except ValueError as exc:
            raise ValueError(f"{label} 第 {index} 个顶点坐标无效: {exc}") from exc
        ring.append((x, y))
    if len(ring) < 3:
        raise ValueError(f"{label} 至少需要 3 个顶点，当前仅有 {len(ring)} 个")
    return ring


def _validate_holes(raw: Any, label: str = "工程文件挖空区") -> List[List[Tuple[float, float]]]:
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{label} 格式无效，应为多边形列表")
    return [
        _validate_xy_ring(hole, f"{label}第 {index} 个", allow_empty=False)
        for index, hole in enumerate(raw, 1)
    ]


def _validate_breaklines(raw: Any, label: str) -> List[Breakline]:
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{label} 格式无效，应为特征线列表")
    lines: List[Breakline] = []
    for index, item in enumerate(raw, 1):
        if isinstance(item, Breakline):
            raw_name = item.name
            raw_vertices = item.vertices
        elif isinstance(item, dict):
            raw_name = item.get("name")
            if raw_name is not None and not isinstance(raw_name, str):
                raise ValueError(f"{label} 第 {index} 条名称格式无效")
            raw_vertices = item.get("vertices")
        else:
            raise ValueError(f"{label} 第 {index} 条格式无效，应为字典对象")
        if raw_vertices is None or not isinstance(raw_vertices, (list, tuple)):
            raise ValueError(f"{label} 第 {index} 条顶点格式无效，应为顶点列表")
        cleaned_vertices = []
        for v_index, vertex in enumerate(raw_vertices, 1):
            if not isinstance(vertex, (list, tuple)) or len(vertex) not in (2, 3):
                raise ValueError(f"{label} 第 {index} 条第 {v_index} 个顶点格式无效")
            try:
                vx = _finite(vertex[0])
                vy = _finite(vertex[1])
                vz = None if (len(vertex) < 3 or vertex[2] is None) else _finite(vertex[2])
            except ValueError as exc:
                raise ValueError(f"{label} 第 {index} 条第 {v_index} 个顶点坐标无效: {exc}") from exc
            cleaned_vertices.append((vx, vy, vz))
        if len(cleaned_vertices) < 2:
            raise ValueError(f"{label} 第 {index} 条至少需要 2 个顶点")
        lines.append(Breakline(vertices=cleaned_vertices, name="" if raw_name is None else raw_name))
    return lines


def _point_rows(points: Sequence[SurveyPoint], label: str = "测点") -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for index, point in enumerate(points, 1):
        if point.id is None or isinstance(point.id, (bool, np.bool_, dict, list)) or not str(point.id).strip():
            raise ValueError(f"{label} 第 {index} 个点号无效")
        has_design_z = bool(point.has_design_z)
        try:
            x_val = _finite(point.x)
            y_val = _finite(point.y)
            z_val = _finite(point.z)
            if has_design_z:
                design_z = _finite(point.design_z)
            else:
                design_z = 0.0 if point.design_z is None else _finite(point.design_z)
        except ValueError as exc:
            raise ValueError(f"{label} 第 {index} 个坐标或高程无效: {exc}") from exc
        rows.append(
            {
                "id": str(point.id),
                "x": x_val,
                "y": y_val,
                "z": z_val,
                "design_z": design_z,
                "has_design_z": has_design_z,
            }
        )
    return rows


def _points_from_rows(rows: Any, label: str = "测点") -> List[SurveyPoint]:
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise ValueError(f"工程文件 {label} 格式无效，应为测点列表")
    points: List[SurveyPoint] = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"工程文件 {label} 第 {index} 项格式无效，应为字典对象")
        for required_key in ("id", "x", "y", "z"):
            if required_key not in row:
                raise ValueError(f"工程文件 {label} 第 {index} 个测点缺少必要字段: {required_key}")
        raw_id = row["id"]
        if raw_id is None or isinstance(raw_id, (bool, dict, list)) or not str(raw_id).strip():
            raise ValueError(f"工程文件 {label} 第 {index} 个测点点号无效")
        raw_has_design = row.get("has_design_z")
        if raw_has_design is None:
            has_design_z = ("design_z" in row and row["design_z"] is not None)
        elif isinstance(raw_has_design, bool):
            has_design_z = raw_has_design
        else:
            raise ValueError(f"工程文件 {label} 第 {index} 个测点 has_design_z 字段无效")
        try:
            x_value = _finite(row["x"])
            y_value = _finite(row["y"])
            z_value = _finite(row["z"])
            if has_design_z:
                design_z = _finite(row.get("design_z"))
            else:
                raw_design_z = row.get("design_z")
                design_z = 0.0 if raw_design_z is None else _finite(raw_design_z)
        except ValueError as exc:
            raise ValueError(f"工程文件 {label} 第 {index} 个测点坐标或高程无效: {exc}") from exc
        delta_z = z_value - design_z if has_design_z else 0.0
        if not math.isfinite(delta_z):
            raise ValueError(f"工程文件 {label} 第 {index} 个测点高差超出有效范围")
        points.append(
            SurveyPoint(
                id=str(raw_id),
                x=x_value,
                y=y_value,
                z=z_value,
                design_z=design_z,
                delta_z=delta_z,
                has_design_z=has_design_z,
            )
        )
    return points


def save_project(
    filepath: Union[str, bytes, os.PathLike],
    points: List[SurveyPoint],
    boundary: List[Tuple[float, float]],
    design_elevation: float = 0.0,
    use_partition: bool = False,
    partition: Optional[Dict[str, float]] = None,
    project_name: str = "TIN土方计算项目",
    design_mode: str = "flat",
    design_plane: Optional[Dict[str, float]] = None,
    compare_points: Optional[List[SurveyPoint]] = None,
    compare_source: str = "",
    grid_enabled: bool = False,
    grid_spacing: Optional[float] = None,
    breaklines: Optional[List[Breakline]] = None,
    compare_breaklines: Optional[List[Breakline]] = None,
    *,
    design_points: Optional[List[SurveyPoint]] = None,
    design_source: str = "",
    holes: Optional[List[List[Tuple[float, float]]]] = None,
    max_edge_length: Optional[float] = None,
    soil_factors: Optional[Dict[str, float]] = None,
    contours_enabled: bool = True,
    contour_interval: Optional[float] = None,
    sections_enabled: bool = False,
    section_spacing: Optional[float] = None,
    section_angle: float = 0.0,
    layers: Optional[Dict[str, Any]] = None,
    slope_design: Optional[Dict[str, Any]] = None,
    uncertainty: Optional[Dict[str, Any]] = None,
) -> None:
    """原子保存工程（先校验全部有限值并禁用 NaN/Inf JSON，再写入同目录临时文件并刷盘替换）。"""
    if not isinstance(design_mode, str) or design_mode not in DESIGN_MODES:
        raise ValueError(f"未知的设计面类型: {design_mode}")
    cleaned_elevation = _finite(design_elevation)
    cleaned_plane = _validate_float_dict(design_plane, "设计斜面")
    cleaned_partition = _validate_float_dict(partition, "分区设计高程") or {}
    cleaned_grid_spacing = _parse_optional_float(grid_spacing, "方格网边长", positive=True)
    cleaned_boundary = _validate_xy_ring(boundary, "计算边界", allow_empty=True)
    cleaned_holes = _validate_holes(holes, "挖空区")
    cleaned_max_edge = _parse_optional_float(max_edge_length, "最大边长", zero_is_none=True, positive=True)
    cleaned_soil = _validate_float_dict(soil_factors, "可松性系数", positive=True)
    cleaned_contour_interval = _parse_optional_float(contour_interval, "等高距", zero_is_none=True, positive=True)
    cleaned_section_spacing = _parse_optional_float(section_spacing, "断面间距", zero_is_none=True, positive=True)
    cleaned_section_angle = 0.0 if section_angle is None else _finite(section_angle)
    cleaned_layers = _validate_optional_dict(layers, "分层设置")
    cleaned_slope_design = _validate_optional_dict(slope_design, "放坡设计")
    cleaned_uncertainty = _validate_optional_dict(uncertainty, "不确定度设置")
    cleaned_breaklines = _validate_breaklines(breaklines, "特征线")
    cleaned_compare_breaklines = _validate_breaklines(compare_breaklines, "后期特征线")

    requires_v3 = bool(
        cleaned_breaklines or cleaned_compare_breaklines or cleaned_holes or cleaned_max_edge
        or any((cleaned_soil or {}).get(key, 1.0) != 1.0 for key in ("loose", "compact"))
        or design_mode == "design_tin" or sections_enabled or (cleaned_layers or {}).get("enabled")
        or (cleaned_slope_design or {}).get("platforms")
        or (cleaned_uncertainty or {}).get("enabled")
    )
    payload = {
        "format": "tin-earthwork-project",
        "format_version": PROJECT_FORMAT_VERSION if requires_v3 else PROJECT_FORMAT_VERSION_LEGACY,
        "app_version": __version__,
        "project_name": _validate_optional_str(project_name, "project_name", "TIN土方计算项目"),
        "design_mode": design_mode,
        "design_elevation": cleaned_elevation,
        "design_plane": cleaned_plane,
        "use_partition": bool(use_partition),
        "partition": cleaned_partition,
        "grid_check": {"enabled": bool(grid_enabled), "spacing": cleaned_grid_spacing},
        "compare_source": _validate_optional_str(compare_source, "compare_source", ""),
        "boundary": [[x, y] for x, y in cleaned_boundary],
        "holes": [[[x, y] for x, y in hole] for hole in cleaned_holes],
        "max_edge_length": cleaned_max_edge,
        "soil_factors": cleaned_soil,
        "contours": {"enabled": bool(contours_enabled), "interval": cleaned_contour_interval},
        "design_points": _point_rows(design_points or [], label="设计点"),
        "design_source": _validate_optional_str(design_source, "design_source", ""),
        "sections": {
            "enabled": bool(sections_enabled),
            "spacing": cleaned_section_spacing,
            "angle": cleaned_section_angle,
        },
        "layers": cleaned_layers,
        "slope_design": cleaned_slope_design,
        "uncertainty": cleaned_uncertainty,
        "points": _point_rows(points, label="测点"),
        "compare_points": _point_rows(compare_points or [], label="后期测点"),
    }
    if cleaned_breaklines or cleaned_compare_breaklines:
        payload["breaklines"] = [line.to_dict() for line in cleaned_breaklines]
        payload["compare_breaklines"] = [line.to_dict() for line in cleaned_compare_breaklines]
    try:
        serialized = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    except ValueError as exc:
        raise ValueError(f"工程数据包含非有限数值（NaN/Inf），无法保存: {exc}") from exc
    atomic_write_text(filepath, serialized)


def load_project(filepath: Union[str, bytes, os.PathLike]) -> Dict[str, Any]:
    """读取工程文件（兼容 1.x 的格式），严格校验字段与几何结构，返回测点对象和计算设置。"""
    path = Path(os.fsdecode(filepath))
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            payload = json.load(handle, parse_constant=_reject_json_constant)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"工程文件损坏或不是有效的 JSON 格式: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("不是 TIN 土方工程文件")
    fmt = payload.get("format")
    if fmt not in (None, "tin-earthwork-project"):
        raise ValueError("不是 TIN 土方工程文件")
    raw_version = payload.get("format_version")
    if raw_version is None:
        version = 1
    elif isinstance(raw_version, bool) or not isinstance(raw_version, int):
        raise ValueError(f"工程文件版本号格式无效: {raw_version!r}")
    else:
        version = raw_version
    if version < 1:
        raise ValueError(f"工程文件版本号无效: {version}")
    if version > PROJECT_FORMAT_VERSION:
        raise ValueError("工程文件由更新版本的程序保存，请升级后再打开")
    if "points" not in payload:
        if fmt is None:
            raise ValueError("不是 TIN 土方工程文件")
        raise ValueError("工程文件缺少必要字段: points")
    if not isinstance(payload["points"], list):
        raise ValueError("工程文件字段 points 格式无效，应为测点列表")

    points = _points_from_rows(payload.get("points"), label="测点")
    compare_points = _points_from_rows(payload.get("compare_points"), label="后期测点")
    design_points = _points_from_rows(payload.get("design_points"), label="设计点")
    boundary = _validate_xy_ring(payload.get("boundary"), "工程文件计算边界", allow_empty=True)
    holes = _validate_holes(payload.get("holes"), "工程文件挖空区")
    partition = _validate_float_dict(payload.get("partition"), "工程文件 partition") or {}
    design_plane = _validate_float_dict(payload.get("design_plane"), "工程文件 design_plane")

    raw_mode = payload.get("design_mode")
    if raw_mode is not None and not isinstance(raw_mode, str):
        raise ValueError("工程文件字段 design_mode 格式无效，应为字符串")
    design_mode = raw_mode or ("compare" if compare_points else "flat")
    if design_mode not in DESIGN_MODES:
        design_mode = "flat"

    raw_elev = payload.get("design_elevation")
    design_elevation = 0.0 if raw_elev is None else _parse_optional_float(raw_elev, "工程文件 design_elevation")
    assert design_elevation is not None

    grid = _validate_mapping(payload.get("grid_check"), "工程文件 grid_check")
    grid_spacing = _parse_optional_float(grid.get("spacing"), "工程文件 grid_check.spacing", positive=True)

    contours = _validate_mapping(payload.get("contours"), "工程文件 contours")
    contour_interval = _parse_optional_float(
        contours.get("interval"), "工程文件 contours.interval", zero_is_none=True, positive=True
    )

    sections = _validate_mapping(payload.get("sections"), "工程文件 sections")
    section_spacing = _parse_optional_float(
        sections.get("spacing"), "工程文件 sections.spacing", zero_is_none=True, positive=True
    )
    raw_angle = sections.get("angle")
    section_angle = 0.0 if raw_angle is None else _parse_optional_float(raw_angle, "工程文件 sections.angle")
    assert section_angle is not None

    return {
        "project_name": _validate_optional_str(payload.get("project_name"), "工程文件 project_name", "TIN土方计算项目"),
        "design_mode": design_mode,
        "design_elevation": design_elevation,
        "design_plane": design_plane,
        "use_partition": bool(payload.get("use_partition")),
        "partition": partition,
        "grid_enabled": bool(grid.get("enabled")),
        "grid_spacing": grid_spacing,
        "compare_source": _validate_optional_str(payload.get("compare_source"), "工程文件 compare_source", ""),
        "boundary": boundary,
        "holes": holes,
        "max_edge_length": _parse_optional_float(
            payload.get("max_edge_length"), "工程文件 max_edge_length", zero_is_none=True, positive=True
        ),
        "soil_factors": _validate_float_dict(payload.get("soil_factors"), "工程文件 soil_factors", positive=True),
        "contours_enabled": bool(contours.get("enabled", True)),
        "contour_interval": contour_interval,
        "design_points": design_points,
        "design_source": _validate_optional_str(payload.get("design_source"), "工程文件 design_source", ""),
        "sections_enabled": bool(sections.get("enabled")),
        "section_spacing": section_spacing,
        "section_angle": section_angle,
        "layers": _validate_optional_dict(payload.get("layers"), "工程文件 layers"),
        "slope_design": _validate_optional_dict(payload.get("slope_design"), "工程文件 slope_design"),
        "uncertainty": _validate_optional_dict(payload.get("uncertainty"), "工程文件 uncertainty"),
        "points": points,
        "compare_points": compare_points,
        "breaklines": _validate_breaklines(payload.get("breaklines"), "工程文件 breaklines"),
        "compare_breaklines": _validate_breaklines(payload.get("compare_breaklines"), "工程文件 compare_breaklines"),
    }
