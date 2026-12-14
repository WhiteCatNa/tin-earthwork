#pragma once

#include "core/types.hpp"
#include <cstddef>
#include <optional>
#include <tuple>
#include <vector>

namespace tin {

// 平面多边形与几何裁剪工具（全面支持凹多边形、挖空区与精确线性积分）
double signed_area(const std::vector<XY>& ring);
std::vector<XY> normalize_ring(const std::vector<XY>& points);
bool segments_cross(const XY& a, const XY& b, const XY& c, const XY& d);
bool ring_self_intersects(const std::vector<XY>& ring);
bool point_in_ring(const XY& pt, const std::vector<XY>& ring);
std::vector<bool> points_in_ring(const std::vector<XY>& pts, const std::vector<XY>& ring);

std::vector<XY> clip_ring_halfplane(const std::vector<XY>& poly, double a, double b, double c);
std::vector<XY> clip_ring_to_triangle(const std::vector<XY>& ring, const XY& p0, const XY& p1, const XY& p2);
std::vector<XY> clip_convex_polygons(const std::vector<XY>& subject, const std::vector<XY>& clipper);

std::pair<std::vector<XY>, std::vector<double>> clip_by_sign(
    const std::vector<XY>& poly, const std::vector<double>& values, bool positive);

std::pair<double, double> polygon_integral(const std::vector<XY>& poly, const std::vector<double>& values);

std::optional<std::tuple<double, double, double>> linear_plane(
    const XY& p0, const XY& p1, const XY& p2, double v0, double v1, double v2, double eps);

std::vector<XY> zero_crossing_points(const std::vector<XY>& poly, const std::vector<double>& values);

std::vector<Segment> clip_segment_to_ring(const XY& start, const XY& end, const std::vector<XY>& ring, bool inside = true);

bool triangle_touches_ring(const XY& p0, const XY& p1, const XY& p2, const std::vector<XY>& ring, double eps);

// O(1) 均匀网格三角网空间定位索引（消除万面级画布悬停线性卡顿）
struct TriangleHit {
    int tri_index = -1;
    double u = 0.0;
    double v = 0.0;
    double w = 0.0;
    double nat_z = 0.0;
    double des_z = 0.0;
    double slope_pct = 0.0;
    double aspect_deg = 0.0;
};

class TriangleSpatialIndex {
public:
    void build(const CalculationResult& result, int target_grid_dim = 0);
    std::optional<TriangleHit> locate(double x, double y) const;
    bool empty() const { return valid_count_ == 0; }
    size_t triangle_count() const { return valid_count_; }

private:
    const CalculationResult* owner_ = nullptr;
    double xmin_ = 0.0, ymin_ = 0.0, xmax_ = 0.0, ymax_ = 0.0;
    double inv_dx_ = 1.0, inv_dy_ = 1.0;
    int nx_ = 1, ny_ = 1;
    size_t valid_count_ = 0;
    std::vector<int> cell_offsets_;
    std::vector<int> cell_items_;
};

// O(1) 紧凑 CSR 网格测点捕捉与最近邻查询索引（v7.0 十万点级 OSNAP 零卡顿）
class PointSpatialIndex {
public:
    void build(const std::vector<SurveyPoint>& pts, int target_grid_dim = 0);
    std::optional<int> nearest_within(double x, double y, double radius_m) const;
    bool empty() const { return count_ == 0; }
    size_t point_count() const { return count_; }

private:
    const std::vector<SurveyPoint>* owner_ = nullptr;
    double xmin_ = 0.0, ymin_ = 0.0, xmax_ = 0.0, ymax_ = 0.0;
    double inv_dx_ = 1.0, inv_dy_ = 1.0;
    int nx_ = 1, ny_ = 1;
    size_t count_ = 0;
    std::vector<int> cell_offsets_;
    std::vector<int> cell_items_;
};

} // namespace tin
