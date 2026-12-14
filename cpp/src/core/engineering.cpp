#include "core/engineering.hpp"
#include "core/geometry.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <functional>
#include <iomanip>
#include <limits>
#include <map>
#include <memory>
#include <queue>
#include <set>
#include <sstream>
#include <stdexcept>
#include <unordered_map>
#include <utility>

namespace tin {

namespace {

constexpr double kPi = 3.14159265358979323846;

inline double finite_or(double v, double fallback) {
    return std::isfinite(v) ? v : fallback;
}

inline double clamp_finite(double v, double lo, double hi, double fallback) {
    double fv = std::isfinite(v) ? v : fallback;
    return std::clamp(fv, lo, hi);
}

inline int safe_clamp_ceil_int(double v, int lo, int hi) {
    if (!std::isfinite(v)) return (v > 0.0) ? hi : lo;
    double c = std::ceil(v);
    if (!std::isfinite(c)) return (v > 0.0) ? hi : lo;
    if (c <= static_cast<double>(lo)) return lo;
    if (c >= static_cast<double>(hi)) return hi;
    return static_cast<int>(c);
}

inline int safe_clamp_floor_int(double v, int lo, int hi) {
    if (!std::isfinite(v)) return (v > 0.0) ? hi : lo;
    double f = std::floor(v);
    if (!std::isfinite(f)) return (v > 0.0) ? hi : lo;
    if (f <= static_cast<double>(lo)) return lo;
    if (f >= static_cast<double>(hi)) return hi;
    return static_cast<int>(f);
}

struct EngAABB2D {
    double xmin = std::numeric_limits<double>::infinity();
    double ymin = std::numeric_limits<double>::infinity();
    double xmax = -std::numeric_limits<double>::infinity();
    double ymax = -std::numeric_limits<double>::infinity();

    bool overlaps_segment(const XY& a, const XY& b, double tol = 0.0) const noexcept {
        return std::max(a.x, b.x) >= xmin - tol && std::min(a.x, b.x) <= xmax + tol &&
               std::max(a.y, b.y) >= ymin - tol && std::min(a.y, b.y) <= ymax + tol;
    }
};

EngAABB2D eng_ring_aabb(const std::vector<XY>& ring) {
    EngAABB2D box;
    for (const auto& p : ring) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
        box.xmin = std::min(box.xmin, p.x);
        box.xmax = std::max(box.xmax, p.x);
        box.ymin = std::min(box.ymin, p.y);
        box.ymax = std::max(box.ymax, p.y);
    }
    return box;
}

void eval_plane_on_poly_into(
    const std::vector<XY>& poly,
    const XY& p0, const XY& p1, const XY& p2,
    double v0, double v1, double v2,
    std::vector<double>& vals) {
    vals.resize(poly.size());
    if (poly.empty()) return;
    if (!std::isfinite(v0) || !std::isfinite(v1) || !std::isfinite(v2)) {
        std::fill(vals.begin(), vals.end(), 0.0);
        return;
    }
    if (!std::isfinite(p0.x) || !std::isfinite(p0.y) ||
        !std::isfinite(p1.x) || !std::isfinite(p1.y) ||
        !std::isfinite(p2.x) || !std::isfinite(p2.y)) {
        double avg = (v0 + v1 + v2) / 3.0;
        std::fill(vals.begin(), vals.end(), avg);
        return;
    }
    // 锚定于 p0 局部坐标求解线性平面，消除 CGCS2000 8 位大坐标截距相消误差
    auto pl = linear_plane(
        {0.0, 0.0},
        {p1.x - p0.x, p1.y - p0.y},
        {p2.x - p0.x, p2.y - p0.y},
        v0, v1, v2, 1e-18);
    if (!pl.has_value()) {
        double avg = (v0 + v1 + v2) / 3.0;
        std::fill(vals.begin(), vals.end(), avg);
        return;
    }
    auto [a, b, c] = *pl;
    if (!std::isfinite(a) || !std::isfinite(b) || !std::isfinite(c)) {
        double avg = (v0 + v1 + v2) / 3.0;
        std::fill(vals.begin(), vals.end(), avg);
        return;
    }
    for (size_t i = 0; i < poly.size(); ++i) {
        double val = a * (poly[i].x - p0.x) + b * (poly[i].y - p0.y) + c;
        vals[i] = std::isfinite(val) ? val : c;
    }
}

double integrate_above(const std::vector<XY>& poly, const std::vector<double>& vals, double threshold) {
    if (poly.size() < 3 || vals.size() != poly.size() || !std::isfinite(threshold)) return 0.0;
    bool any_pos = false;
    bool all_ge = true;
    for (size_t i = 0; i < vals.size(); ++i) {
        double v = std::isfinite(vals[i]) ? vals[i] : 0.0;
        double s = v - threshold;
        if (s > 0.0) any_pos = true;
        if (s < 0.0) all_ge = false;
    }
    if (!any_pos) return 0.0;
    if (all_ge) {
        auto [area, vol] = polygon_integral(poly, vals);
        double res = vol - area * threshold;
        return std::isfinite(res) ? std::max(0.0, res) : 0.0;
    }
    std::vector<double> shifted(vals.size());
    for (size_t i = 0; i < vals.size(); ++i) {
        shifted[i] = (std::isfinite(vals[i]) ? vals[i] : 0.0) - threshold;
    }
    auto [clipped, cvals] = clip_by_sign(poly, shifted, true);
    if (clipped.size() < 3) return 0.0;
    auto [area, vol] = polygon_integral(clipped, cvals);
    (void)area;
    return std::isfinite(vol) ? std::max(0.0, vol) : 0.0;
}

XY polygon_centroid(const std::vector<XY>& poly) {
    if (poly.empty()) return {0.0, 0.0};
    double sx = 0.0, sy = 0.0;
    size_t cnt = 0;
    for (const auto& p : poly) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
        sx += p.x;
        sy += p.y;
        ++cnt;
    }
    if (cnt == 0) return {0.0, 0.0};
    double inv = 1.0 / static_cast<double>(cnt);
    return {sx * inv, sy * inv};
}

std::string fmt1(double v) {
    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1) << v;
    return oss.str();
}

// 将逆时针闭合多边形按法向外扩 offset_m（采用角平分线 miter 交点精确偏移）
std::vector<XY> offset_ccw_ring(const std::vector<XY>& ccw_ring, double offset_m) {
    if (ccw_ring.size() < 3 || !std::isfinite(offset_m) || std::abs(offset_m) <= 1e-12) return ccw_ring;
    const size_t n = ccw_ring.size();
    std::vector<XY> out;
    out.reserve(n);
    for (size_t i = 0; i < n; ++i) {
        const XY& prev = ccw_ring[(i + n - 1) % n];
        const XY& cur = ccw_ring[i];
        const XY& next = ccw_ring[(i + 1) % n];

        double e1x = cur.x - prev.x, e1y = cur.y - prev.y;
        double e2x = next.x - cur.x, e2y = next.y - cur.y;
        double l1 = std::hypot(e1x, e1y);
        double l2 = std::hypot(e2x, e2y);
        if (l1 <= 1e-9 && l2 <= 1e-9) {
            out.push_back(cur);
            continue;
        }
        // CCW 多边形外法向 = (dy, -dx)
        if (l1 <= 1e-9) {
            XY n2{e2y / l2, -e2x / l2};
            out.push_back({cur.x + n2.x * offset_m, cur.y + n2.y * offset_m});
            continue;
        }
        if (l2 <= 1e-9) {
            XY n1{e1y / l1, -e1x / l1};
            out.push_back({cur.x + n1.x * offset_m, cur.y + n1.y * offset_m});
            continue;
        }
        XY n1{e1y / l1, -e1x / l1};
        XY n2{e2y / l2, -e2x / l2};
        double bx = n1.x + n2.x, by = n1.y + n2.y;
        double bl = std::hypot(bx, by);
        if (bl < 1e-6) {
            out.push_back({cur.x + n1.x * offset_m, cur.y + n1.y * offset_m});
        } else {
            bx /= bl;
            by /= bl;
            double cos_half = std::max(0.35, bx * n1.x + by * n1.y);
            double miter = offset_m / cos_half;
            out.push_back({cur.x + bx * miter, cur.y + by * miter});
        }
    }
    return out;
}

} // namespace

StrataResult compute_strata_volumes(
    const CalculationResult& tin_result,
    StrataMode mode,
    const std::vector<double>& boundaries_in,
    const std::vector<std::string>& layer_names) {

    std::vector<double> bnds;
    bnds.reserve(boundaries_in.size());
    for (double b : boundaries_in) {
        if (!std::isfinite(b)) continue;
        if (mode == StrataMode::ByDepth && b <= 1e-9) continue;
        bnds.push_back(b);
    }
    std::sort(bnds.begin(), bnds.end());
    bnds.erase(std::unique(bnds.begin(), bnds.end(), [](double a, double b) {
        return std::abs(a - b) < 1e-9;
    }), bnds.end());

    const size_t n_layers = bnds.size() + 1;
    const double inf = std::numeric_limits<double>::infinity();

    StrataResult out;
    out.mode = mode;
    out.boundaries = bnds;
    out.total_cut = std::max(0.0, finite_or(tin_result.total_cut, 0.0));
    out.total_fill = std::max(0.0, finite_or(tin_result.total_fill, 0.0));
    out.layers.resize(n_layers);

    for (size_t i = 0; i < n_layers; ++i) {
        auto& lr = out.layers[i];
        if (mode == StrataMode::ByDepth) {
            lr.lower_bound = (i == 0) ? 0.0 : bnds[i - 1];
            lr.upper_bound = (i + 1 == n_layers) ? inf : bnds[i];
            if (i < layer_names.size() && !layer_names[i].empty()) {
                lr.name = layer_names[i];
            } else if (i + 1 == n_layers) {
                lr.name = "深层 > " + fmt1(lr.lower_bound) + " m";
            } else {
                lr.name = "深度 " + fmt1(lr.lower_bound) + " ~ " + fmt1(lr.upper_bound) + " m";
            }
        } else {
            lr.lower_bound = (i == 0) ? -inf : bnds[i - 1];
            lr.upper_bound = (i + 1 == n_layers) ? inf : bnds[i];
            if (i < layer_names.size() && !layer_names[i].empty()) {
                lr.name = layer_names[i];
            } else if (n_layers == 1) {
                lr.name = "全部标高";
            } else if (i == 0) {
                lr.name = "标高 < " + fmt1(lr.upper_bound) + " m";
            } else if (i + 1 == n_layers) {
                lr.name = "标高 >= " + fmt1(lr.lower_bound) + " m";
            } else {
                lr.name = "标高 " + fmt1(lr.lower_bound) + " ~ " + fmt1(lr.upper_bound) + " m";
            }
        }
    }

    std::vector<XY> full_tri(3);
    std::vector<double> z_nat;
    std::vector<double> z_des;
    std::vector<double> layer_vols(n_layers, 0.0);
    std::vector<double> depth;
    std::vector<double> above(bnds.size() + 1, 0.0);
    std::vector<double> diff_total;
    std::vector<double> above_b(bnds.size(), 0.0);

    for (const auto& t : tin_result.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 0.0) continue;
        const bool has_cut = std::isfinite(t.cut_volume) && t.cut_volume > 1e-12;
        const bool has_fill = std::isfinite(t.fill_volume) && t.fill_volume > 1e-12;
        if (!has_cut && !has_fill) continue;

        XY p0{t.p0.x, t.p0.y};
        XY p1{t.p1.x, t.p1.y};
        XY p2{t.p2.x, t.p2.y};
        full_tri[0] = p0;
        full_tri[1] = p1;
        full_tri[2] = p2;

        auto accumulate_part = [&](const std::vector<XY>& poly, double target_vol, bool is_cut) {
            if (target_vol <= 1e-12 || poly.size() < 3) return;
            eval_plane_on_poly_into(poly, p0, p1, p2, t.p0.z, t.p1.z, t.p2.z, z_nat);
            eval_plane_on_poly_into(poly, p0, p1, p2, t.p0.design_z, t.p1.design_z, t.p2.design_z, z_des);

            std::fill(layer_vols.begin(), layer_vols.end(), 0.0);
            if (mode == StrataMode::ByDepth) {
                depth.resize(poly.size());
                for (size_t k = 0; k < poly.size(); ++k) {
                    depth[k] = std::max(0.0, is_cut ? (z_nat[k] - z_des[k]) : (z_des[k] - z_nat[k]));
                }
                double prev_above = integrate_above(poly, depth, 0.0);
                above[0] = prev_above;
                for (size_t b = 0; b < bnds.size(); ++b) {
                    double cur = integrate_above(poly, depth, bnds[b]);
                    prev_above = std::clamp(cur, 0.0, prev_above);
                    above[b + 1] = prev_above;
                }
                for (size_t i = 0; i < n_layers; ++i) {
                    double hi_v = (i + 1 < above.size()) ? above[i + 1] : 0.0;
                    layer_vols[i] = std::max(0.0, above[i] - hi_v);
                }
            } else {
                // 精确伸缩恒等式：在挖方多边形(z_nat >= z_des)上，每高程带体积 = ∫(F(z_nat) - F(z_des)) dA
                const auto& z_hi_surf = is_cut ? z_nat : z_des;
                const auto& z_lo_surf = is_cut ? z_des : z_nat;
                diff_total.resize(poly.size());
                for (size_t k = 0; k < poly.size(); ++k) {
                    diff_total[k] = std::max(0.0, z_hi_surf[k] - z_lo_surf[k]);
                }
                double v_tot = integrate_above(poly, diff_total, 0.0);
                double prev_above = v_tot;
                for (size_t b = 0; b < bnds.size(); ++b) {
                    double a_hi = integrate_above(poly, z_hi_surf, bnds[b]);
                    double a_lo = integrate_above(poly, z_lo_surf, bnds[b]);
                    prev_above = std::clamp(a_hi - a_lo, 0.0, prev_above);
                    above_b[b] = prev_above;
                }
                for (size_t i = 0; i < n_layers; ++i) {
                    double v_ge_lo = (i == 0) ? v_tot : above_b[i - 1];
                    double v_ge_hi = (i + 1 == n_layers) ? 0.0 : above_b[i];
                    layer_vols[i] = std::max(0.0, v_ge_lo - v_ge_hi);
                }
            }

            double sum_lv = 0.0;
            for (double v : layer_vols) sum_lv += v;
            if (std::isfinite(sum_lv) && sum_lv > 1e-12) {
                double scale = target_vol / sum_lv;
                for (size_t i = 0; i < n_layers; ++i) {
                    if (is_cut) out.layers[i].cut_volume += layer_vols[i] * scale;
                    else out.layers[i].fill_volume += layer_vols[i] * scale;
                }
            } else {
                // 极薄/退化多边形保守归入均值所在分层，确保严格质量守恒
                size_t fallback_idx = 0;
                if (mode == StrataMode::ByDepth) {
                    double d_avg = 0.0;
                    for (double d : depth) d_avg += d;
                    d_avg /= static_cast<double>(std::max<size_t>(1, depth.size()));
                    fallback_idx = static_cast<size_t>(
                        std::upper_bound(bnds.begin(), bnds.end(), d_avg) - bnds.begin());
                } else {
                    double z_mid = 0.0;
                    for (size_t k = 0; k < poly.size(); ++k) {
                        z_mid += 0.5 * (z_nat[k] + z_des[k]);
                    }
                    z_mid /= static_cast<double>(std::max<size_t>(1, poly.size()));
                    fallback_idx = static_cast<size_t>(
                        std::upper_bound(bnds.begin(), bnds.end(), z_mid) - bnds.begin());
                }
                if (fallback_idx >= n_layers) fallback_idx = n_layers - 1;
                if (is_cut) out.layers[fallback_idx].cut_volume += target_vol;
                else out.layers[fallback_idx].fill_volume += target_vol;
            }
        };

        if (has_cut) {
            const auto& cpoly = !t.cut_polygon.empty() ? t.cut_polygon : full_tri;
            accumulate_part(cpoly, t.cut_volume, true);
        }
        if (has_fill) {
            const auto& fpoly = !t.fill_polygon.empty() ? t.fill_polygon : full_tri;
            accumulate_part(fpoly, t.fill_volume, false);
        }
    }

    for (auto& lr : out.layers) {
        lr.cut_ratio = (out.total_cut > 1e-9) ? (lr.cut_volume / out.total_cut) : 0.0;
        lr.fill_ratio = (out.total_fill > 1e-9) ? (lr.fill_volume / out.total_fill) : 0.0;
    }
    return out;
}

namespace {

HaulPlanResult compute_haul_plan_impl(
    const CalculationResult& tin_result,
    int grid_cols,
    int grid_rows,
    const HaulCostParams& cost_params,
    const HaulRoutingOptions* routing) {

    grid_cols = std::clamp(grid_cols, 1, 12);
    grid_rows = std::clamp(grid_rows, 1, 12);

    HaulPlanResult out;
    out.grid_cols = grid_cols;
    out.grid_rows = grid_rows;
    out.total_cut = std::max(0.0, finite_or(tin_result.total_cut, 0.0));
    out.total_fill = std::max(0.0, finite_or(tin_result.total_fill, 0.0));

    double xmin = std::numeric_limits<double>::max();
    double xmax = std::numeric_limits<double>::lowest();
    double ymin = std::numeric_limits<double>::max();
    double ymax = std::numeric_limits<double>::lowest();
    bool any_tri = false;
    for (const auto& t : tin_result.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 0.0) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y)) continue;
        any_tri = true;
        for (const auto* p : {&t.p0, &t.p1, &t.p2}) {
            xmin = std::min(xmin, p->x);
            xmax = std::max(xmax, p->x);
            ymin = std::min(ymin, p->y);
            ymax = std::max(ymax, p->y);
        }
    }
    if (!any_tri) return out;

    double dx = std::max(xmax - xmin, 1e-6);
    double dy = std::max(ymax - ymin, 1e-6);
    double compact = std::max(finite_or(tin_result.soil_balance.factors.compact, 1.0), 1e-6);

    struct ZoneAcc {
        double cut = 0.0, fill = 0.0;
        double cx = 0.0, cy = 0.0, cz = 0.0;
        double fx = 0.0, fy = 0.0, fz = 0.0;
    };
    std::vector<ZoneAcc> acc(static_cast<size_t>(grid_rows * grid_cols));

    auto locate_zone = [&](const XY& pt) -> size_t {
        if (!std::isfinite(pt.x) || !std::isfinite(pt.y)) return 0;
        int c = safe_clamp_floor_int((pt.x - xmin) / dx * grid_cols, 0, grid_cols - 1);
        int r = safe_clamp_floor_int((pt.y - ymin) / dy * grid_rows, 0, grid_rows - 1);
        return static_cast<size_t>(r * grid_cols + c);
    };

    for (const auto& t : tin_result.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 0.0) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y)) continue;
        XY tri_c{(t.p0.x + t.p1.x + t.p2.x) / 3.0, (t.p0.y + t.p1.y + t.p2.y) / 3.0};
        double tri_z = finite_or((t.p0.z + t.p1.z + t.p2.z) / 3.0, 0.0);
        if (std::isfinite(t.cut_volume) && t.cut_volume > 1e-12) {
            XY c = !t.cut_polygon.empty() ? polygon_centroid(t.cut_polygon) : tri_c;
            if (!std::isfinite(c.x) || !std::isfinite(c.y)) c = tri_c;
            size_t idx = locate_zone(c);
            acc[idx].cut += t.cut_volume;
            acc[idx].cx += t.cut_volume * c.x;
            acc[idx].cy += t.cut_volume * c.y;
            acc[idx].cz += t.cut_volume * tri_z;
        }
        if (std::isfinite(t.fill_volume) && t.fill_volume > 1e-12) {
            XY c = !t.fill_polygon.empty() ? polygon_centroid(t.fill_polygon) : tri_c;
            if (!std::isfinite(c.x) || !std::isfinite(c.y)) c = tri_c;
            size_t idx = locate_zone(c);
            acc[idx].fill += t.fill_volume;
            acc[idx].fx += t.fill_volume * c.x;
            acc[idx].fy += t.fill_volume * c.y;
            acc[idx].fz += t.fill_volume * tri_z;
        }
    }

    const size_t max_zones = static_cast<size_t>(grid_rows * grid_cols);
    out.zones.reserve(max_zones);
    std::vector<double> zone_cut_z, zone_fill_z;
    zone_cut_z.reserve(max_zones);
    zone_fill_z.reserve(max_zones);
    for (int r = 0; r < grid_rows; ++r) {
        for (int c = 0; c < grid_cols; ++c) {
            const size_t idx = static_cast<size_t>(r * grid_cols + c);
            const auto& a = acc[idx];
            if (a.cut <= 1e-9 && a.fill <= 1e-9) continue;
            HaulZone z;
            z.id = static_cast<int>(out.zones.size());
            z.row = r + 1;
            z.col = c + 1;
            z.name = "Z" + std::to_string(r + 1) + "-" + std::to_string(c + 1);
            z.cut_volume = a.cut;
            z.fill_volume = a.fill;
            double fill_nat = a.fill / compact;
            z.internal_balance = std::min(a.cut, fill_nat);
            z.net_surplus = a.cut - fill_nat;
            z.cut_centroid = (a.cut > 1e-9) ? XY{a.cx / a.cut, a.cy / a.cut}
                                            : XY{xmin + (c + 0.5) * dx / grid_cols, ymin + (r + 0.5) * dy / grid_rows};
            z.fill_centroid = (a.fill > 1e-9) ? XY{a.fx / a.fill, a.fy / a.fill}
                                              : XY{xmin + (c + 0.5) * dx / grid_cols, ymin + (r + 0.5) * dy / grid_rows};
            zone_cut_z.push_back((a.cut > 1e-9) ? (a.cz / a.cut) : 0.0);
            zone_fill_z.push_back((a.fill > 1e-9) ? (a.fz / a.fill) : 0.0);
            out.internal_balanced += z.internal_balance;
            out.zones.push_back(std::move(z));
        }
    }

    // 供需分区列表（自然方）
    std::vector<int> sup_ids, dem_ids;
    std::vector<double> sup_rem, dem_rem;
    sup_ids.reserve(out.zones.size());
    dem_ids.reserve(out.zones.size());
    sup_rem.reserve(out.zones.size());
    dem_rem.reserve(out.zones.size());
    double total_sup_vol = 0.0;
    for (const auto& z : out.zones) {
        if (z.net_surplus > 1e-9) {
            sup_ids.push_back(z.id);
            sup_rem.push_back(z.net_surplus);
            total_sup_vol += z.net_surplus;
        } else if (z.net_surplus < -1e-9) {
            dem_ids.push_back(z.id);
            dem_rem.push_back(-z.net_surplus);
        }
    }

    const size_t ns = sup_ids.size();
    const size_t nd = dem_ids.size();
    std::vector<std::vector<double>> dist(ns, std::vector<double>(nd, 0.0));
    std::vector<std::vector<double>> edge_cost(ns, std::vector<double>(nd, 0.0));
    std::vector<std::vector<double>> alloc(ns, std::vector<double>(nd, 0.0));
    std::vector<std::vector<std::vector<XY>>> routed_paths;
    const double uphill_pen = routing ? std::max(0.0, finite_or(routing->uphill_penalty_per_pct, 0.0)) : 0.0;

    if (routing && routing->respect_holes && !tin_result.holes.empty() && ns > 0 && nd > 0) {
        routed_paths.assign(ns, std::vector<std::vector<XY>>(nd));
        std::vector<std::vector<XY>> holes_ccw;
        std::vector<EngAABB2D> hole_boxes;
        holes_ccw.reserve(tin_result.holes.size());
        hole_boxes.reserve(tin_result.holes.size());
        for (const auto& h : tin_result.holes) {
            auto r = normalize_ring(h);
            if (r.size() >= 3) {
                hole_boxes.push_back(eng_ring_aabb(r));
                holes_ccw.push_back(std::move(r));
            }
        }

        auto in_any_hole = [&](const XY& p) -> bool {
            for (size_t hi = 0; hi < holes_ccw.size(); ++hi) {
                const auto& hb = hole_boxes[hi];
                if (p.x < hb.xmin || p.x > hb.xmax || p.y < hb.ymin || p.y > hb.ymax) continue;
                if (point_in_ring(p, holes_ccw[hi])) return true;
            }
            return false;
        };
        auto seg_blocked = [&](const XY& a, const XY& b) -> bool {
            for (size_t hi = 0; hi < holes_ccw.size(); ++hi) {
                if (!hole_boxes[hi].overlaps_segment(a, b, 1e-6)) continue;
                auto inside_segs = clip_segment_to_ring(a, b, holes_ccw[hi], true);
                for (const auto& s : inside_segs) {
                    if (std::hypot(s.second.x - s.first.x, s.second.y - s.first.y) > 1e-6) {
                        return true;
                    }
                }
            }
            return false;
        };

        const int R = std::clamp(routing->nav_grid_res, 16, 48);
        const size_t n_cells = static_cast<size_t>(R * R);
        const double pad = 0.06 * std::max(dx, dy);
        const double rx0 = xmin - pad, ry0 = ymin - pad;
        const double cw = (dx + 2.0 * pad) / R;
        const double ch = (dy + 2.0 * pad) / R;
        std::vector<uint8_t> blocked(n_cells, 0);
        bool any_free = false;
        for (int r = 0; r < R; ++r) {
            for (int c = 0; c < R; ++c) {
                double cx = rx0 + (c + 0.5) * cw;
                double cy = ry0 + (r + 0.5) * ch;
                if (in_any_hole({cx, cy}) ||
                    in_any_hole({cx - 0.28 * cw, cy - 0.28 * ch}) ||
                    in_any_hole({cx + 0.28 * cw, cy + 0.28 * ch}) ||
                    in_any_hole({cx - 0.28 * cw, cy + 0.28 * ch}) ||
                    in_any_hole({cx + 0.28 * cw, cy - 0.28 * ch})) {
                    blocked[static_cast<size_t>(r * R + c)] = 1;
                } else {
                    any_free = true;
                }
            }
        }

        auto cell_center = [&](int idx) -> XY {
            int r = idx / R, c = idx % R;
            return {rx0 + (c + 0.5) * cw, ry0 + (r + 0.5) * ch};
        };
        auto nearest_free = [&](const XY& p) -> int {
            int c0 = safe_clamp_floor_int((p.x - rx0) / cw, 0, R - 1);
            int r0 = safe_clamp_floor_int((p.y - ry0) / ch, 0, R - 1);
            if (!blocked[static_cast<size_t>(r0 * R + c0)]) return r0 * R + c0;
            int best = r0 * R + c0;
            double best_d = 1e30;
            for (int r = 0; r < R; ++r) {
                for (int c = 0; c < R; ++c) {
                    if (blocked[static_cast<size_t>(r * R + c)]) continue;
                    double d2 = static_cast<double>((r - r0) * (r - r0) + (c - c0) * (c - c0));
                    if (d2 < best_d) { best_d = d2; best = r * R + c; }
                }
            }
            return best;
        };

        std::vector<double> gscore(n_cells, 1e30);
        std::vector<int> parent(n_cells, -1);

        auto run_astar = [&](const XY& a, const XY& b, std::vector<XY>& out_poly) -> double {
            if (!seg_blocked(a, b)) {
                out_poly = {a, b};
                return std::hypot(b.x - a.x, b.y - a.y);
            }
            if (!any_free) {
                out_poly = {a, b};
                return std::hypot(b.x - a.x, b.y - a.y) * 1.8;
            }
            int s_idx = nearest_free(a), g_idx = nearest_free(b);
            std::fill(gscore.begin(), gscore.end(), 1e30);
            std::fill(parent.begin(), parent.end(), -1);
            struct QItem {
                double f;
                int u;
                bool operator>(const QItem& o) const { return f > o.f; }
            };
            std::priority_queue<QItem, std::vector<QItem>, std::greater<QItem>> pq;
            XY gc = cell_center(g_idx);
            auto heur = [&](int idx) {
                XY p = cell_center(idx);
                return std::hypot(gc.x - p.x, gc.y - p.y);
            };
            gscore[static_cast<size_t>(s_idx)] = 0.0;
            pq.push({heur(s_idx), s_idx});

            static const int dr[8] = {-1, -1, -1, 0, 0, 1, 1, 1};
            static const int dc[8] = {-1, 0, 1, -1, 1, -1, 0, 1};
            bool found = false;
            while (!pq.empty()) {
                auto top = pq.top();
                pq.pop();
                if (top.u == g_idx) { found = true; break; }
                int r = top.u / R, c = top.u % R;
                if (top.f - heur(top.u) > gscore[static_cast<size_t>(top.u)] + 1e-6) continue;
                for (int k = 0; k < 8; ++k) {
                    int nr = r + dr[k], nc = c + dc[k];
                    if (nr < 0 || nr >= R || nc < 0 || nc >= R) continue;
                    int nv = nr * R + nc;
                    if (blocked[static_cast<size_t>(nv)]) continue;
                    if (dr[k] != 0 && dc[k] != 0 &&
                        (blocked[static_cast<size_t>((r + dr[k]) * R + c)] ||
                         blocked[static_cast<size_t>(r * R + (c + dc[k]))])) {
                        continue; // 避免对角切角穿过挖空障碍角点
                    }
                    double step_d = std::hypot(dr[k] * ch, dc[k] * cw);
                    double ng = gscore[static_cast<size_t>(top.u)] + step_d;
                    if (ng + 1e-9 < gscore[static_cast<size_t>(nv)]) {
                        gscore[static_cast<size_t>(nv)] = ng;
                        parent[static_cast<size_t>(nv)] = top.u;
                        pq.push({ng + heur(nv), nv});
                    }
                }
            }
            if (!found) {
                out_poly = {a, b};
                return std::hypot(b.x - a.x, b.y - a.y) * 1.8;
            }
            std::vector<XY> raw;
            raw.reserve(static_cast<size_t>(R) * 2 + 2);
            raw.push_back(b);
            for (int cur = g_idx; cur >= 0 && raw.size() <= n_cells + 1; cur = parent[static_cast<size_t>(cur)]) {
                raw.push_back(cell_center(cur));
            }
            raw.push_back(a);
            std::reverse(raw.begin(), raw.end());

            // 贪心拉直路径（同时确保任意两节点间线段不触及障碍孔）
            out_poly.clear();
            out_poly.push_back(raw.front());
            size_t i = 0;
            while (i + 1 < raw.size()) {
                size_t jump = i + 1;
                for (size_t j = raw.size() - 1; j > i + 1; --j) {
                    if (!seg_blocked(raw[i], raw[j])) {
                        jump = j;
                        break;
                    }
                }
                out_poly.push_back(raw[jump]);
                i = jump;
            }
            double len = 0.0;
            for (size_t k = 1; k < out_poly.size(); ++k) {
                len += std::hypot(out_poly[k].x - out_poly[k - 1].x, out_poly[k].y - out_poly[k - 1].y);
            }
            return len;
        };

        for (size_t s = 0; s < ns; ++s) {
            const auto& zs = out.zones[static_cast<size_t>(sup_ids[s])];
            for (size_t d = 0; d < nd; ++d) {
                const auto& zd = out.zones[static_cast<size_t>(dem_ids[d])];
                double plen = run_astar(zs.cut_centroid, zd.fill_centroid, routed_paths[s][d]);
                dist[s][d] = plen;
                double dz_up = std::max(0.0, zone_fill_z[static_cast<size_t>(dem_ids[d])] -
                                             zone_cut_z[static_cast<size_t>(sup_ids[s])]);
                double g_pct = (plen > 1e-3) ? (dz_up / plen * 100.0) : 0.0;
                edge_cost[s][d] = plen * (1.0 + uphill_pen * g_pct);
            }
        }
    } else {
        for (size_t s = 0; s < ns; ++s) {
            const auto& zs = out.zones[static_cast<size_t>(sup_ids[s])];
            for (size_t d = 0; d < nd; ++d) {
                const auto& zd = out.zones[static_cast<size_t>(dem_ids[d])];
                double d_eu = std::hypot(zs.cut_centroid.x - zd.fill_centroid.x,
                                         zs.cut_centroid.y - zd.fill_centroid.y);
                dist[s][d] = d_eu;
                if (routing) {
                    double dz_up = std::max(0.0, zone_fill_z[static_cast<size_t>(dem_ids[d])] -
                                                 zone_cut_z[static_cast<size_t>(sup_ids[s])]);
                    double g_pct = (d_eu > 1e-3) ? (dz_up / d_eu * 100.0) : 0.0;
                    edge_cost[s][d] = d_eu * (1.0 + uphill_pen * g_pct);
                } else {
                    edge_cost[s][d] = d_eu;
                }
            }
        }
    }

    // 精确最小费用最大流（Successive Shortest Path + SPFA），保证全局 LP 最优且零负权增广圈
    if (ns > 0 && nd > 0) {
        const int SRC = static_cast<int>(ns + nd);
        const int SNK = SRC + 1;
        const int V = SNK + 1;
        constexpr double FLOW_EPS = 1e-10;
        constexpr double COST_EPS = 1e-10;
        const double INF_CAP = std::max(1e30, total_sup_vol * 2.0);

        struct FlowEdge {
            int to = 0;
            int rev = 0;
            double cap = 0.0;
            double cost = 0.0;
        };
        std::vector<std::vector<FlowEdge>> graph(static_cast<size_t>(V));
        auto add_edge = [&](int u, int v, double cap, double cost) {
            int ru = static_cast<int>(graph[static_cast<size_t>(v)].size());
            int rv = static_cast<int>(graph[static_cast<size_t>(u)].size());
            graph[static_cast<size_t>(u)].push_back({v, ru, cap, cost});
            graph[static_cast<size_t>(v)].push_back({u, rv, 0.0, -cost});
        };

        for (size_t s = 0; s < ns; ++s) {
            add_edge(SRC, static_cast<int>(s), sup_rem[s], 0.0);
        }
        std::vector<std::vector<int>> pair_edge_idx(ns, std::vector<int>(nd, -1));
        for (size_t s = 0; s < ns; ++s) {
            for (size_t d = 0; d < nd; ++d) {
                pair_edge_idx[s][d] = static_cast<int>(graph[s].size());
                double ec = std::isfinite(edge_cost[s][d]) ? std::max(0.0, edge_cost[s][d]) : 0.0;
                add_edge(static_cast<int>(s), static_cast<int>(ns + d), INF_CAP, ec);
            }
        }
        for (size_t d = 0; d < nd; ++d) {
            add_edge(static_cast<int>(ns + d), SNK, dem_rem[d], 0.0);
        }

        std::vector<double> dvec(static_cast<size_t>(V));
        std::vector<int> prev_v(static_cast<size_t>(V)), prev_e(static_cast<size_t>(V));
        std::vector<int> relax_cnt(static_cast<size_t>(V));
        std::vector<uint8_t> in_q(static_cast<size_t>(V));
        std::queue<int> q;
        const int max_aug = static_cast<int>((ns + nd + 4) * (ns + nd + 4)) + 64;

        for (int aug = 0; aug < max_aug; ++aug) {
            std::fill(dvec.begin(), dvec.end(), std::numeric_limits<double>::infinity());
            std::fill(prev_v.begin(), prev_v.end(), -1);
            std::fill(relax_cnt.begin(), relax_cnt.end(), 0);
            std::fill(in_q.begin(), in_q.end(), 0);
            while (!q.empty()) q.pop();

            dvec[static_cast<size_t>(SRC)] = 0.0;
            q.push(SRC);
            in_q[static_cast<size_t>(SRC)] = 1;

            bool neg_cycle = false;
            while (!q.empty()) {
                int u = q.front();
                q.pop();
                in_q[static_cast<size_t>(u)] = 0;
                const auto& adj = graph[static_cast<size_t>(u)];
                for (int ei = 0; ei < static_cast<int>(adj.size()); ++ei) {
                    const auto& e = adj[static_cast<size_t>(ei)];
                    if (e.cap <= FLOW_EPS) continue;
                    double ndist = dvec[static_cast<size_t>(u)] + e.cost;
                    double eps_c = std::max(COST_EPS, 1e-11 * (std::abs(dvec[static_cast<size_t>(u)]) + std::abs(e.cost) + 1.0));
                    if (ndist + eps_c < dvec[static_cast<size_t>(e.to)]) {
                        dvec[static_cast<size_t>(e.to)] = ndist;
                        prev_v[static_cast<size_t>(e.to)] = u;
                        prev_e[static_cast<size_t>(e.to)] = ei;
                        if (++relax_cnt[static_cast<size_t>(e.to)] > V) {
                            neg_cycle = true;
                            break;
                        }
                        if (!in_q[static_cast<size_t>(e.to)]) {
                            q.push(e.to);
                            in_q[static_cast<size_t>(e.to)] = 1;
                        }
                    }
                }
                if (neg_cycle) break;
            }

            if (neg_cycle || !std::isfinite(dvec[static_cast<size_t>(SNK)]) || prev_v[static_cast<size_t>(SNK)] == -1) break;

            double push = INF_CAP;
            int path_steps = 0;
            for (int v = SNK; v != SRC; v = prev_v[static_cast<size_t>(v)]) {
                int pv = prev_v[static_cast<size_t>(v)];
                if (pv < 0 || ++path_steps > V) { push = 0.0; break; }
                const auto& e = graph[static_cast<size_t>(pv)][static_cast<size_t>(prev_e[static_cast<size_t>(v)])];
                push = std::min(push, e.cap);
            }
            if (push <= FLOW_EPS) break;

            for (int v = SNK; v != SRC; v = prev_v[static_cast<size_t>(v)]) {
                int pv = prev_v[static_cast<size_t>(v)];
                auto& e = graph[static_cast<size_t>(pv)][static_cast<size_t>(prev_e[static_cast<size_t>(v)])];
                e.cap -= push;
                graph[static_cast<size_t>(v)][static_cast<size_t>(e.rev)].cap += push;
            }
        }

        for (size_t s = 0; s < ns; ++s) {
            for (size_t d = 0; d < nd; ++d) {
                const auto& fwd = graph[s][static_cast<size_t>(pair_edge_idx[s][d])];
                double sent = graph[ns + d][static_cast<size_t>(fwd.rev)].cap;
                if (sent > 1e-9) {
                    alloc[s][d] = sent;
                    sup_rem[s] = std::max(0.0, sup_rem[s] - sent);
                    dem_rem[d] = std::max(0.0, dem_rem[d] - sent);
                }
            }
        }
    }

    for (size_t s = 0; s < ns; ++s) {
        out.export_surplus += sup_rem[s];
        const auto& zs = out.zones[static_cast<size_t>(sup_ids[s])];
        for (size_t d = 0; d < nd; ++d) {
            if (alloc[s][d] <= 1e-9) continue;
            const auto& zd = out.zones[static_cast<size_t>(dem_ids[d])];
            HaulFlow fl;
            fl.from_zone_id = zs.id;
            fl.to_zone_id = zd.id;
            fl.from_name = zs.name;
            fl.to_name = zd.name;
            fl.from_xy = zs.cut_centroid;
            fl.to_xy = zd.fill_centroid;
            fl.volume = alloc[s][d];
            fl.distance = dist[s][d];
            if (!routed_paths.empty() && !routed_paths[s][d].empty()) {
                fl.path = std::move(routed_paths[s][d]);
            } else {
                fl.path = {fl.from_xy, fl.to_xy};
            }
            out.cross_zone_hauled += fl.volume;
            out.total_work_m3_m += fl.volume * fl.distance;
            out.flows.push_back(std::move(fl));
        }
    }
    for (size_t d = 0; d < nd; ++d) {
        out.borrow_deficit += dem_rem[d];
    }

    std::sort(out.flows.begin(), out.flows.end(), [](const HaulFlow& a, const HaulFlow& b) {
        return a.volume > b.volume;
    });

    if (out.cross_zone_hauled > 1e-9) {
        out.avg_haul_distance = out.total_work_m3_m / out.cross_zone_hauled;
    }

    double loose = std::max(0.0, finite_or(tin_result.soil_balance.factors.loose, 1.0));
    out.estimated_cost =
        out.total_cut * std::max(0.0, finite_or(cost_params.cut_unit_cost, 18.0)) +
        out.total_fill * std::max(0.0, finite_or(cost_params.fill_unit_cost, 14.0)) +
        (out.total_work_m3_m / 100.0) * std::max(0.0, finite_or(cost_params.haul_per_m3_100m, 3.5)) +
        (out.export_surplus * loose) * std::max(0.0, finite_or(cost_params.export_unit_cost, 35.0)) +
        out.borrow_deficit * std::max(0.0, finite_or(cost_params.borrow_unit_cost, 42.0));

    return out;
}

} // namespace

HaulPlanResult compute_haul_plan(
    const CalculationResult& tin_result,
    int grid_cols,
    int grid_rows,
    const HaulCostParams& cost_params) {
    return compute_haul_plan_impl(tin_result, grid_cols, grid_rows, cost_params, nullptr);
}

HaulPlanResult compute_haul_plan_routed(
    const CalculationResult& tin_result,
    int grid_cols,
    int grid_rows,
    const HaulCostParams& cost_params,
    const HaulRoutingOptions& routing) {
    return compute_haul_plan_impl(tin_result, grid_cols, grid_rows, cost_params, &routing);
}

SlopeGradingResult compute_slope_grading(
    const TINEarthworkCalculator& calculator,
    double cut_ratio,
    double fill_ratio,
    double sample_step) {

    if (!std::isfinite(cut_ratio) || !std::isfinite(fill_ratio) || cut_ratio <= 0.0 || fill_ratio <= 0.0) {
        throw std::runtime_error("挖方/填方放坡坡比必须大于 0");
    }
    if (!calculator.has_tin()) {
        throw std::runtime_error("请先构建 TIN 三角网再执行放坡设计");
    }
    sample_step = std::max(0.5, finite_or(sample_step, 4.0));

    std::vector<XY> ring = calculator.boundary().size() >= 3
                               ? normalize_ring(calculator.boundary())
                               : normalize_ring(calculator.coverage_polygon());
    if (ring.size() < 3 || std::abs(signed_area(ring)) <= 1e-9) {
        throw std::runtime_error("缺少有效平台边界，无法进行周边放坡");
    }
    if (ring_self_intersects(ring)) {
        throw std::runtime_error("平台边界自相交，无法进行周边放坡");
    }
    // 确保逆时针方向（内部在左侧，外法向量为 (dy, -dx)）
    if (signed_area(ring) < 0.0) {
        std::reverse(ring.begin(), ring.end());
    }
    calculator.prepare_surface_index();

    SlopeGradingResult out;
    out.cut_ratio = cut_ratio;
    out.fill_ratio = fill_ratio;
    out.platform_ring = ring;

    struct EdgeSample {
        XY base;
        XY daylight;
        double width = 0.0;
        double height = 0.0; // >0 挖方边坡, <0 填方边坡
    };

    const size_t n = ring.size();
    int tick_counter = 0;
    std::vector<EdgeSample> samples;

    for (size_t i = 0; i < n; ++i) {
        XY a = ring[i];
        XY b = ring[(i + 1) % n];
        double ex = b.x - a.x;
        double ey = b.y - a.y;
        double elen = std::hypot(ex, ey);
        if (!std::isfinite(elen) || elen <= 1e-6) continue;
        out.perimeter += elen;

        XY normal{ey / elen, -ex / elen}; // 指向平台外侧
        int segs = safe_clamp_ceil_int(elen / sample_step, 1, 20000);
        samples.resize(static_cast<size_t>(segs + 1));

        for (int k = 0; k <= segs; ++k) {
            double t = static_cast<double>(k) / static_cast<double>(segs);
            XY p{a.x + t * ex, a.y + t * ey};
            auto [zn0, zd0, _ok0] = calculator.sample_surface(p.x, p.y, true);
            (void)_ok0;
            if (!std::isfinite(zn0) || !std::isfinite(zd0)) {
                samples[static_cast<size_t>(k)] = {p, p, 0.0, 0.0};
                continue;
            }
            double h0 = zn0 - zd0;
            bool is_cut = (h0 >= 0.0);
            double m = is_cut ? cut_ratio : fill_ratio;
            double w = std::clamp(std::abs(h0) * m, 0.0, 200.0);
            double h_eff = h0;

            // 沿外法向迭代求解坡面与自然地面的交线（最多 6 次阻尼不动点迭代）
            for (int it = 0; it < 6 && w > 1e-4; ++it) {
                XY q{p.x + normal.x * w, p.y + normal.y * w};
                auto [zn_q, _zd_q, _ok_q] = calculator.sample_surface(q.x, q.y, true);
                (void)_zd_q;
                (void)_ok_q;
                if (!std::isfinite(zn_q)) break;
                double dh = is_cut ? (zn_q - zd0) : (zd0 - zn_q);
                double w_next = std::clamp(std::max(0.0, dh) * m, 0.0, 200.0);
                double w_upd = 0.5 * w + 0.5 * w_next;
                h_eff = is_cut ? std::max(0.0, dh) : -std::max(0.0, dh);
                bool conv = std::abs(w_next - w) <= 1e-4;
                w = w_upd;
                if (conv) break;
            }

            XY dl{p.x + normal.x * w, p.y + normal.y * w};
            samples[static_cast<size_t>(k)] = {p, dl, w, h_eff};
            out.max_slope_width = std::max(out.max_slope_width, w);
        }

        out.daylight_ring.reserve(out.daylight_ring.size() + static_cast<size_t>(segs));
        for (int k = 0; k < segs; ++k) {
            const auto& s0 = samples[static_cast<size_t>(k)];
            const auto& s1 = samples[static_cast<size_t>(k + 1)];
            double ds = elen / static_cast<double>(segs);
            out.slope_footprint_area += 0.5 * (s0.width + s1.width) * ds;

            double a0 = 0.5 * s0.width * std::abs(s0.height);
            double a1 = 0.5 * s1.width * std::abs(s1.height);
            if ((s0.height >= 0.0 && s1.height >= 0.0) || (s0.height <= 0.0 && s1.height <= 0.0)) {
                double seg_vol = 0.5 * (a0 + a1) * ds;
                if (s0.height + s1.height >= 0.0) out.slope_cut_volume += seg_vol;
                else out.slope_fill_volume += seg_vol;
            } else {
                // 跨零挖填过渡段：按零点精确拆分挖方与填方楔形体积（线性高差下截面积呈二次变化 -> 1/3 因子）
                double denom = std::abs(s0.height) + std::abs(s1.height);
                double frac = (denom > 1e-12) ? std::clamp(std::abs(s0.height) / denom, 0.0, 1.0) : 0.5;
                double v0 = (a0 / 3.0) * (ds * frac);
                double v1 = (a1 / 3.0) * (ds * (1.0 - frac));
                if (s0.height > 0.0) {
                    out.slope_cut_volume += v0;
                    out.slope_fill_volume += v1;
                } else {
                    out.slope_fill_volume += v0;
                    out.slope_cut_volume += v1;
                }
            }

            out.daylight_ring.push_back(s0.daylight);
            if (s0.width > 0.2) {
                // 经典 CASS 示坡线：长短交替垂直短线
                double ratio = (tick_counter % 2 == 0) ? 0.92 : 0.48;
                XY tip{s0.base.x + (s0.daylight.x - s0.base.x) * ratio,
                       s0.base.y + (s0.daylight.y - s0.base.y) * ratio};
                out.slope_ticks.push_back({s0.base, tip});
                ++tick_counter;
            }
        }
    }

    return out;
}

CorridorResult compute_corridor_earthwork(
    const TINEarthworkCalculator& calculator,
    const std::vector<XY>& alignment,
    const CorridorParams& params) {
    auto t0 = std::chrono::steady_clock::now();
    if (!calculator.has_tin()) {
        throw std::runtime_error("请先构建 TIN 三角网再执行线性廊道算量");
    }
    if (alignment.size() < 2) {
        throw std::runtime_error("线性廊道中线至少需要 2 个折点");
    }

    double step = std::max(1.0, finite_or(params.station_step, 10.0));
    double W = std::max(1.0, finite_or(params.road_width, 8.0));
    double mc = std::max(0.05, finite_or(params.cut_slope, 1.0));
    double mf = std::max(0.05, finite_or(params.fill_slope, 1.5));
    double max_g = std::max(0.0, std::abs(finite_or(params.max_grade_pct, 6.0)));
    double compact = std::max(0.5, finite_or(calculator.soil_factors().compact, 1.0));

    // 过滤非有限顶点与连续重合折点，避免零长线段导致零法向
    std::vector<XY> clean_align;
    clean_align.reserve(alignment.size());
    for (const auto& pt : alignment) {
        if (!std::isfinite(pt.x) || !std::isfinite(pt.y)) continue;
        if (!clean_align.empty() &&
            std::hypot(pt.x - clean_align.back().x, pt.y - clean_align.back().y) <= 1e-9) {
            continue;
        }
        clean_align.push_back(pt);
    }
    if (clean_align.size() < 2) {
        throw std::runtime_error("廊道中线总长度过短，无法生成断面");
    }

    struct BaseSample {
        double s = 0.0;
        XY center;
        XY normal;
        double ground_z = 0.0;
    };

    // 沿多段线中线等桩号采样原地面高程（兼顾横坡左右路肩平均高程）
    double total_len = 0.0;
    std::vector<double> cum_s(clean_align.size(), 0.0);
    for (size_t i = 1; i < clean_align.size(); ++i) {
        total_len += std::hypot(clean_align[i].x - clean_align[i - 1].x,
                                clean_align[i].y - clean_align[i - 1].y);
        cum_s[i] = total_len;
    }
    if (!std::isfinite(total_len) || total_len <= 1e-6) {
        throw std::runtime_error("廊道中线总长度过短，无法生成断面");
    }
    step = std::max(step, total_len / 50000.0);
    calculator.prepare_surface_index();

    const int n_steps_est = safe_clamp_ceil_int(total_len / step, 1, 50000);
    std::vector<BaseSample> base_samples;
    base_samples.reserve(static_cast<size_t>(n_steps_est) + 2);

    auto sample_along = [&](double s_target, XY& out_c, XY& out_n) {
        s_target = std::clamp(s_target, 0.0, total_len);
        auto it = std::lower_bound(cum_s.begin() + 1, cum_s.end(), s_target);
        size_t i = (it == cum_s.end()) ? (clean_align.size() - 1)
                                       : static_cast<size_t>(it - cum_s.begin());
        double seg_len = std::max(1e-9, cum_s[i] - cum_s[i - 1]);
        double u = std::clamp((s_target - cum_s[i - 1]) / seg_len, 0.0, 1.0);
        double dx = (clean_align[i].x - clean_align[i - 1].x) / seg_len;
        double dy = (clean_align[i].y - clean_align[i - 1].y) / seg_len;
        out_c = {clean_align[i - 1].x + u * (clean_align[i].x - clean_align[i - 1].x),
                 clean_align[i - 1].y + u * (clean_align[i].y - clean_align[i - 1].y)};
        out_n = {-dy, dx};
    };

    for (int k = 0; k <= n_steps_est; ++k) {
        double s = static_cast<double>(k) * step;
        if (s >= total_len - 1e-6) break;
        XY c{}, n{};
        sample_along(s, c, n);
        auto [zc, _dc, _okc] = calculator.sample_surface(c.x, c.y, true);
        (void)_dc; (void)_okc;
        if (!std::isfinite(zc)) continue;
        double hw = 0.5 * W;
        auto [zl, _dl, _okl] = calculator.sample_surface(c.x + n.x * hw, c.y + n.y * hw, true);
        auto [zr, _dr, _okr] = calculator.sample_surface(c.x - n.x * hw, c.y - n.y * hw, true);
        (void)_dl; (void)_okl; (void)_dr; (void)_okr;
        double gz = zc;
        if (std::isfinite(zl) && std::isfinite(zr)) {
            gz = 0.5 * zc + 0.25 * zl + 0.25 * zr;
        }
        base_samples.push_back({s, c, n, gz});
    }
    {
        XY c{}, n{};
        sample_along(total_len, c, n);
        auto [zc, _dc, _okc] = calculator.sample_surface(c.x, c.y, true);
        (void)_dc; (void)_okc;
        if (std::isfinite(zc)) {
            double hw = 0.5 * W;
            auto [zl, _dl, _okl] = calculator.sample_surface(c.x + n.x * hw, c.y + n.y * hw, true);
            auto [zr, _dr, _okr] = calculator.sample_surface(c.x - n.x * hw, c.y - n.y * hw, true);
            (void)_dl; (void)_okl; (void)_dr; (void)_okr;
            double gz = (std::isfinite(zl) && std::isfinite(zr)) ? (0.5 * zc + 0.25 * zl + 0.25 * zr) : zc;
            base_samples.push_back({total_len, c, n, gz});
        }
    }
    if (base_samples.size() < 2) {
        throw std::runtime_error("有效廊道采样断面不足 2 个");
    }

    auto eval_line = [&](double h0, double g_pct, CorridorResult* fill_out) -> double {
        double g_slope = g_pct / 100.0;
        double tot_cut = 0.0, tot_fill = 0.0, cum = 0.0;
        double max_m = 0.0, min_m = 0.0;
        double prev_ca = 0.0, prev_fa = 0.0, prev_s = base_samples[0].s, prev_cum = 0.0;

        if (fill_out) {
            fill_out->stations.clear();
            fill_out->stations.reserve(base_samples.size());
            fill_out->balance_chainages.clear();
        }

        for (size_t i = 0; i < base_samples.size(); ++i) {
            const auto& bs = base_samples[i];
            double dz = h0 + g_slope * bs.s;
            double h = bs.ground_z - dz;
            double ca = 0.0, fa = 0.0, hw = 0.5 * W;
            if (h >= 0.0) {
                ca = h * (W + mc * h);
                hw = 0.5 * W + mc * h;
            } else {
                double hf = -h;
                fa = hf * (W + mf * hf);
                hw = 0.5 * W + mf * hf;
            }
            double sc = 0.0, sf = 0.0;
            if (i > 0) {
                double ds = bs.s - prev_s;
                sc = 0.5 * (prev_ca + ca) * ds;
                sf = 0.5 * (prev_fa + fa) * ds;
                tot_cut += sc;
                tot_fill += sf;
                cum += sc - sf / compact;
                max_m = std::max(max_m, cum);
                min_m = std::min(min_m, cum);
                if (fill_out && ((prev_cum < -1e-6 && cum >= 0.0) || (prev_cum > 1e-6 && cum <= 0.0))) {
                    double den = cum - prev_cum;
                    double frac = (std::abs(den) > 1e-12) ? (-prev_cum / den) : 0.5;
                    fill_out->balance_chainages.push_back(prev_s + std::clamp(frac, 0.0, 1.0) * ds);
                }
            }
            if (fill_out) {
                long long total_tenths = std::max(0LL, static_cast<long long>(std::llround(std::clamp(bs.s, 0.0, 1e14) * 10.0)));
                long long km = total_tenths / 10000LL;
                long long rem_tenths = total_tenths % 10000LL;
                long long rem_m = rem_tenths / 10LL;
                long long rem_d = rem_tenths % 10LL;
                char sname[72];
                std::snprintf(sname, sizeof(sname), "K%lld+%03lld.%lld", km, rem_m, rem_d);
                CorridorStation st;
                st.name = sname;
                st.chainage = bs.s;
                st.center = bs.center;
                st.left_daylight = {bs.center.x + bs.normal.x * hw, bs.center.y + bs.normal.y * hw};
                st.right_daylight = {bs.center.x - bs.normal.x * hw, bs.center.y - bs.normal.y * hw};
                st.ground_z = bs.ground_z;
                st.design_z = dz;
                st.cut_area = ca;
                st.fill_area = fa;
                st.seg_cut_vol = sc;
                st.seg_fill_vol = sf;
                st.cum_mass = cum;
                fill_out->stations.push_back(std::move(st));
            }
            prev_ca = ca;
            prev_fa = fa;
            prev_s = bs.s;
            prev_cum = cum;
        }
        if (fill_out) {
            fill_out->total_length = total_len;
            fill_out->start_elevation = h0;
            fill_out->grade_pct = g_pct;
            fill_out->total_cut = tot_cut;
            fill_out->total_fill = tot_fill;
            fill_out->net_volume = tot_cut - tot_fill / compact;
            fill_out->max_mass_haul = max_m;
            fill_out->min_mass_haul = min_m;
        }
        double bal_pen = 0.35 * std::abs(tot_cut - tot_fill / compact);
        return (tot_cut + tot_fill) + bal_pen;
    };

    // 计算原地面均值及中心化线性回归纵坡（避免大里程平方相减消去）
    double sum_s = 0.0, sum_z = 0.0;
    for (const auto& bs : base_samples) {
        sum_s += bs.s;
        sum_z += bs.ground_z;
    }
    double nb = static_cast<double>(base_samples.size());
    double s_mean = sum_s / nb;
    double z_mean = sum_z / nb;
    double s_var = 0.0, sz_cov = 0.0;
    for (const auto& bs : base_samples) {
        double ds = bs.s - s_mean;
        s_var += ds * ds;
        sz_cov += ds * (bs.ground_z - z_mean);
    }
    double g_ls_pct = (s_var > 1e-9 && max_g > 1e-9)
                          ? std::clamp((sz_cov / s_var) * 100.0, -max_g, max_g)
                          : 0.0;
    double h_ls = z_mean - (g_ls_pct / 100.0) * s_mean;

    CorridorResult flat_res;
    eval_line(z_mean, 0.0, &flat_res);
    double base_flat_vol = flat_res.total_cut + flat_res.total_fill;

    double opt_h0 = finite_or(params.start_elevation, z_mean);
    double opt_g = clamp_finite(params.grade_pct, -max_g, max_g, 0.0);
    if (params.auto_optimize_grade) {
        opt_h0 = h_ls;
        opt_g = g_ls_pct;
        double best_obj = eval_line(opt_h0, opt_g, nullptr);
        double flat_obj = eval_line(z_mean, 0.0, nullptr);
        if (flat_obj < best_obj) {
            best_obj = flat_obj;
            opt_h0 = z_mean;
            opt_g = 0.0;
        }
        double step_h = std::max(0.25, 0.08 * std::max(1.0, flat_res.total_length * 0.02));
        double step_g = (max_g > 1e-9) ? std::max(0.2, 0.25 * max_g) : 0.0;
        for (int round = 0; round < 16; ++round) {
            if (step_h < 1e-4 && step_g < 1e-4) break;
            bool imp = false;
            const std::array<std::pair<double, double>, 4> dirs = {{
                {step_h, 0.0}, {-step_h, 0.0}, {0.0, step_g}, {0.0, -step_g}
            }};
            for (const auto& [dh, dg] : dirs) {
                if (dh == 0.0 && dg == 0.0) continue;
                double nh = opt_h0 + dh;
                double ng = std::clamp(opt_g + dg, -max_g, max_g);
                if (dh == 0.0 && std::abs(ng - opt_g) <= 1e-12) continue;
                double o = eval_line(nh, ng, nullptr);
                if (o + 1e-6 < best_obj) {
                    best_obj = o;
                    opt_h0 = nh;
                    opt_g = ng;
                    imp = true;
                }
            }
            if (!imp) {
                step_h *= 0.45;
                step_g *= 0.45;
            }
        }
    }

    CorridorResult out;
    eval_line(opt_h0, opt_g, &out);
    out.baseline_flat_volume = base_flat_vol;
    double cur_vol = out.total_cut + out.total_fill;
    out.savings_pct_vs_flat = (base_flat_vol > 1e-6)
                                  ? ((base_flat_vol - cur_vol) / base_flat_vol * 100.0)
                                  : 0.0;
    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "廊道全长 " << out.total_length << "m（纵坡 " << std::setprecision(2) << out.grade_pct
        << "%，起高 " << out.start_elevation << "m）：挖方 "
        << std::setprecision(1) << out.total_cut << " m³ / 填方 " << out.total_fill
        << " m³（较平坡降方 " << out.savings_pct_vs_flat << "%，耗时 "
        << std::setprecision(2) << out.elapsed_ms << " ms）";
    out.summary = oss.str();
    return out;
}

PitResult compute_excavation_pit(
    const TINEarthworkCalculator& calculator,
    const std::vector<XY>& footprint_ring,
    const PitParams& params) {
    if (!calculator.has_tin()) {
        throw std::runtime_error("请先构建 TIN 三角网再执行基坑算量");
    }
    auto ring = normalize_ring(footprint_ring);
    if (ring.size() < 3 || std::abs(signed_area(ring)) <= 1e-9) {
        throw std::runtime_error("基坑基底轮廓无效（至少需要 3 个不共线顶点）");
    }
    if (ring_self_intersects(ring)) {
        throw std::runtime_error("基坑基底轮廓自相交，请修正后再计算");
    }
    if (signed_area(ring) < 0.0) {
        std::reverse(ring.begin(), ring.end());
    }
    calculator.prepare_surface_index();

    double bot_z = finite_or(params.bottom_elevation, 0.0);
    double ws = std::max(0.0, finite_or(params.work_space_m, 0.8));
    double slope = std::max(0.0, finite_or(params.slope_ratio, 0.5));
    double bh = std::max(0.5, finite_or(params.bench_height_m, 4.0));
    double bw = std::max(0.0, finite_or(params.bench_width_m, 1.5));

    std::vector<XY> bot_ring = offset_ccw_ring(ring, ws);
    XY cen = polygon_centroid(bot_ring);
    double z_sum = 0.0, z_max = std::numeric_limits<double>::lowest();
    int z_cnt = 0;
    auto sample_z = [&](const XY& p) {
        auto [zn, _zd, _ok] = calculator.sample_surface(p.x, p.y, true);
        (void)_zd; (void)_ok;
        if (std::isfinite(zn)) {
            z_sum += zn;
            z_max = std::max(z_max, zn);
            ++z_cnt;
        }
    };
    sample_z(cen);
    for (const auto& p : bot_ring) {
        sample_z(p);
        sample_z({0.5 * (p.x + cen.x), 0.5 * (p.y + cen.y)});
    }
    double avg_gz = (z_cnt > 0) ? (z_sum / z_cnt) : bot_z;
    double max_gz = (z_cnt > 0) ? z_max : bot_z;

    double H = std::max(0.0, avg_gz - bot_z);
    PitResult out;
    out.bottom_ring = bot_ring;
    out.top_ring = bot_ring;
    out.bottom_area = std::abs(signed_area(bot_ring));
    out.top_area = out.bottom_area;
    out.avg_depth = H;
    out.max_depth = std::max(0.0, max_gz - bot_z);

    if (z_cnt == 0) {
        out.summary = "无法从地形 TIN 采样有效原地面高程，无法计算基坑开挖";
        return out;
    }
    if (H <= 1e-6) {
        out.summary = "基坑基底标高高于原地面，无需开挖";
        return out;
    }

    int stages = (std::isfinite(params.bench_height_m) && params.bench_height_m > 1e-3)
                     ? safe_clamp_ceil_int(H / bh - 1e-9, 1, 100)
                     : 1;
    out.stage_count = stages;
    double h_stage = H / static_cast<double>(stages);
    double cur_offset = ws;
    std::vector<XY> cur_ring = std::move(bot_ring);

    for (int st = 0; st < stages; ++st) {
        double run = h_stage * slope;
        double next_offset = cur_offset + run;
        std::vector<XY> next_ring = offset_ccw_ring(ring, next_offset);
        double a0 = std::abs(signed_area(cur_ring));
        double a1 = std::abs(signed_area(next_ring));
        out.excavation_volume += (h_stage / 3.0) * (a0 + a1 + std::sqrt(std::max(0.0, a0 * a1)));
        out.top_ring = std::move(next_ring);
        out.top_area = a1;
        cur_offset = next_offset;
        if (st + 1 < stages) {
            cur_offset += bw;
            cur_ring = offset_ccw_ring(ring, cur_offset);
        }
    }

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << stages << " 级放坡基坑（1:" << std::setprecision(2) << slope
        << "，平均挖深 " << out.avg_depth << "m，基底 " << std::setprecision(1) << out.bottom_area
        << " m² → 开口 " << out.top_area << " m²）：总开挖土方 " << out.excavation_volume << " m³";
    out.summary = oss.str();
    return out;
}

namespace {

double clip_poly_area(const std::vector<XY>& poly) {
    // 复用相对坐标有向面积计算，彻底消除 CGCS2000 8 位大坐标鞋带公式抵消误差
    return std::abs(signed_area(poly));
}

std::vector<XY> clip_poly_rect(std::vector<XY> poly, double xmin, double ymin, double xmax, double ymax) {
    auto clip_edge = [](const std::vector<XY>& in, auto inside, auto intersect) {
        std::vector<XY> out;
        if (in.empty()) return out;
        out.reserve(in.size() + 2);
        XY s = in.back();
        bool s_in = inside(s);
        for (const XY& e : in) {
            bool e_in = inside(e);
            if (e_in) {
                if (!s_in) out.push_back(intersect(s, e));
                out.push_back(e);
            } else if (s_in) {
                out.push_back(intersect(s, e));
            }
            s = e;
            s_in = e_in;
        }
        return out;
    };

    poly = clip_edge(
        poly,
        [&](const XY& p) { return p.x >= xmin; },
        [&](const XY& a, const XY& b) {
            double denom = b.x - a.x;
            double t = (std::abs(denom) > 1e-18) ? std::clamp((xmin - a.x) / denom, 0.0, 1.0) : 0.0;
            return XY{xmin, a.y + t * (b.y - a.y)};
        });
    poly = clip_edge(
        poly,
        [&](const XY& p) { return p.x <= xmax; },
        [&](const XY& a, const XY& b) {
            double denom = b.x - a.x;
            double t = (std::abs(denom) > 1e-18) ? std::clamp((xmax - a.x) / denom, 0.0, 1.0) : 0.0;
            return XY{xmax, a.y + t * (b.y - a.y)};
        });
    poly = clip_edge(
        poly,
        [&](const XY& p) { return p.y >= ymin; },
        [&](const XY& a, const XY& b) {
            double denom = b.y - a.y;
            double t = (std::abs(denom) > 1e-18) ? std::clamp((ymin - a.y) / denom, 0.0, 1.0) : 0.0;
            return XY{a.x + t * (b.x - a.x), ymin};
        });
    poly = clip_edge(
        poly,
        [&](const XY& p) { return p.y <= ymax; },
        [&](const XY& a, const XY& b) {
            double denom = b.y - a.y;
            double t = (std::abs(denom) > 1e-18) ? std::clamp((ymax - a.y) / denom, 0.0, 1.0) : 0.0;
            return XY{a.x + t * (b.x - a.x), ymax};
        });
    return poly;
}

} // namespace

DepthHistogramResult compute_depth_histogram(const CalculationResult& result) {
    DepthHistogramResult out;
    const struct BandSpec { const char* label; bool is_cut; } specs[8] = {
        {"深挖 (>3.0m)", true},
        {"中挖 (1.0~3.0m)", true},
        {"浅挖 (0.3~1.0m)", true},
        {"微挖 (0~0.3m)", true},
        {"微填 (0~0.3m)", false},
        {"浅填 (0.3~1.0m)", false},
        {"中填 (1.0~3.0m)", false},
        {"深填 (>3.0m)", false},
    };
    out.bands.resize(8);
    for (int i = 0; i < 8; ++i) {
        out.bands[i].label = specs[i].label;
        out.bands[i].is_cut = specs[i].is_cut;
    }

    for (const auto& t : result.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-12) continue;
        double d0 = t.p0.z - t.p0.design_z;
        double d1 = t.p1.z - t.p1.design_z;
        double d2 = t.p2.z - t.p2.design_z;
        if (!std::isfinite(d0) || !std::isfinite(d1) || !std::isfinite(d2)) continue;
        for (double d : {d0, d1, d2}) {
            if (d > 0.0) out.max_cut_depth = std::max(out.max_cut_depth, d);
            else out.max_fill_depth = std::max(out.max_fill_depth, -d);
        }
        double cv = std::isfinite(t.cut_volume) ? std::max(0.0, t.cut_volume) : 0.0;
        double fv = std::isfinite(t.fill_volume) ? std::max(0.0, t.fill_volume) : 0.0;
        double avg_dz = (d0 + d1 + d2) / 3.0;
        size_t idx = 3;
        if (avg_dz > 3.0) idx = 0;
        else if (avg_dz > 1.0) idx = 1;
        else if (avg_dz > 0.3) idx = 2;
        else if (avg_dz > 1e-5) idx = 3;
        else if (avg_dz < -3.0) idx = 7;
        else if (avg_dz < -1.0) idx = 6;
        else if (avg_dz < -0.3) idx = 5;
        else if (avg_dz < -1e-5) idx = 4;
        else idx = (cv >= fv) ? 3 : 4;

        double vol = cv + fv;
        out.bands[idx].tri_count += 1;
        out.bands[idx].area += t.area;
        out.bands[idx].volume += vol;
        out.total_area += t.area;
    }

    if (out.total_area > 0.0) {
        for (auto& b : out.bands) {
            b.area_pct = (b.area / out.total_area) * 100.0;
        }
    }

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(2)
        << "最大挖深 " << out.max_cut_depth << " m | 最大填高 " << out.max_fill_depth << " m";
    out.summary = oss.str();
    return out;
}

RegionQueryResult compute_region_earthwork(
    const CalculationResult& result,
    double x0, double y0, double x1, double y1) {
    RegionQueryResult out;
    if (!std::isfinite(x0) || !std::isfinite(y0) || !std::isfinite(x1) || !std::isfinite(y1)) {
        return out;
    }
    out.x0 = std::min(x0, x1);
    out.y0 = std::min(y0, y1);
    out.x1 = std::max(x0, x1);
    out.y1 = std::max(y0, y1);
    if (out.x1 - out.x0 <= 1e-9 || out.y1 - out.y0 <= 1e-9) {
        return out;
    }

    double z_weighted = 0.0;
    bool has_z = false;
    std::vector<double> nat_vals;
    std::vector<double> des_vals;
    std::vector<double> dz_vals;
    nat_vals.reserve(16);
    des_vals.reserve(16);
    dz_vals.reserve(16);

    for (const auto& t : result.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-12) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) || !std::isfinite(t.p0.z) || !std::isfinite(t.p0.design_z) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) || !std::isfinite(t.p1.z) || !std::isfinite(t.p1.design_z) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y) || !std::isfinite(t.p2.z) || !std::isfinite(t.p2.design_z)) {
            continue;
        }
        double xmin_t = std::min({t.p0.x, t.p1.x, t.p2.x});
        double xmax_t = std::max({t.p0.x, t.p1.x, t.p2.x});
        double ymin_t = std::min({t.p0.y, t.p1.y, t.p2.y});
        double ymax_t = std::max({t.p0.y, t.p1.y, t.p2.y});
        if (xmax_t < out.x0 || xmin_t > out.x1 || ymax_t < out.y0 || ymin_t > out.y1) {
            continue;
        }

        const XY p0{t.p0.x, t.p0.y};
        const XY p1{t.p1.x, t.p1.y};
        const XY p2{t.p2.x, t.p2.y};
        const double t_cut = std::isfinite(t.cut_volume) ? std::max(0.0, t.cut_volume) : 0.0;
        const double t_fill = std::isfinite(t.fill_volume) ? std::max(0.0, t.fill_volume) : 0.0;
        const double t_cut_a = std::isfinite(t.cut_area) ? std::max(0.0, t.cut_area) : 0.0;
        const double t_fill_a = std::isfinite(t.fill_area) ? std::max(0.0, t.fill_area) : 0.0;
        bool tri_hit = false;

        auto process_poly = [&](const std::vector<XY>& src_poly,
                                double target_area,
                                double target_cut,
                                double target_fill) {
            if (src_poly.size() < 3) return;
            double src_area = clip_poly_area(src_poly);
            if (!std::isfinite(src_area) || src_area <= 1e-12) return;

            auto clipped = clip_poly_rect(src_poly, out.x0, out.y0, out.x1, out.y1);
            double carea = clip_poly_area(clipped);
            if (clipped.size() < 3 || !std::isfinite(carea) || carea <= 1e-12) return;

            tri_hit = true;
            double area_scale = (target_area > 0.0) ? std::clamp(target_area / src_area, 0.0, 1.0) : 0.0;
            double eff_area = carea * area_scale;
            out.area += eff_area;

            eval_plane_on_poly_into(clipped, p0, p1, p2, t.p0.z, t.p1.z, t.p2.z, nat_vals);
            eval_plane_on_poly_into(clipped, p0, p1, p2, t.p0.design_z, t.p1.design_z, t.p2.design_z, des_vals);
            dz_vals.resize(clipped.size());
            for (size_t i = 0; i < clipped.size(); ++i) {
                double nz = nat_vals[i];
                double dz_v = des_vals[i];
                dz_vals[i] = nz - dz_v;
                if (!std::isfinite(nz) || !std::isfinite(dz_v)) continue;
                if (!has_z) {
                    out.min_nat_z = nz;
                    out.max_nat_z = nz;
                    has_z = true;
                } else {
                    out.min_nat_z = std::min(out.min_nat_z, nz);
                    out.max_nat_z = std::max(out.max_nat_z, nz);
                }
                double dh = nz - dz_v;
                if (dh > 0.0) out.max_cut_depth = std::max(out.max_cut_depth, dh);
                else out.max_fill_depth = std::max(out.max_fill_depth, -dh);
            }

            auto [na, nz_int] = polygon_integral(clipped, nat_vals);
            (void)na;
            if (std::isfinite(nz_int)) {
                z_weighted += nz_int * area_scale;
            }

            if (target_cut > 0.0 || target_fill > 0.0) {
                auto [da, sub_vol] = polygon_integral(clipped, dz_vals);
                (void)da;
                eval_plane_on_poly_into(src_poly, p0, p1, p2, t.p0.z - t.p0.design_z,
                                        t.p1.z - t.p1.design_z, t.p2.z - t.p2.design_z, dz_vals);
                auto [sa_full, full_vol] = polygon_integral(src_poly, dz_vals);
                (void)sa_full;
                double a_frac = std::clamp(carea / src_area, 0.0, 1.0);
                if (target_cut > 0.0) {
                    double v_frac = (std::isfinite(full_vol) && full_vol > 1e-12 && std::isfinite(sub_vol))
                                        ? std::clamp(sub_vol / full_vol, 0.0, 1.0)
                                        : a_frac;
                    out.cut_volume += target_cut * v_frac;
                }
                if (target_fill > 0.0) {
                    double v_frac = (std::isfinite(full_vol) && full_vol < -1e-12 && std::isfinite(sub_vol))
                                        ? std::clamp((-sub_vol) / (-full_vol), 0.0, 1.0)
                                        : a_frac;
                    out.fill_volume += target_fill * v_frac;
                }
            }
        };

        const bool has_cut_poly = (t.cut_polygon.size() >= 3);
        const bool has_fill_poly = (t.fill_polygon.size() >= 3);
        if (has_cut_poly && has_fill_poly) {
            process_poly(t.cut_polygon, t_cut_a, t_cut, 0.0);
            process_poly(t.fill_polygon, t_fill_a, 0.0, t_fill);
        } else if (has_cut_poly) {
            process_poly(t.cut_polygon, t.area, t_cut, t_fill);
        } else if (has_fill_poly) {
            process_poly(t.fill_polygon, t.area, t_cut, t_fill);
        } else {
            std::vector<XY> tri_poly = {p0, p1, p2};
            process_poly(tri_poly, t.area, t_cut, t_fill);
        }

        if (tri_hit) {
            out.tri_count += 1;
        }
    }

    out.net_volume = out.cut_volume - out.fill_volume;
    if (out.area > 1e-9) {
        out.avg_nat_z = z_weighted / out.area;
    }
    return out;
}

RunoffAnalysisResult compute_surface_runoff(const CalculationResult& result) {
    RunoffAnalysisResult out;
    if (result.triangles.empty()) {
        out.summary = "无有效三角网，无法执行地表径流分析";
        return out;
    }

    double xmin = std::numeric_limits<double>::max();
    double xmax = std::numeric_limits<double>::lowest();
    double ymin = std::numeric_limits<double>::max();
    double ymax = std::numeric_limits<double>::lowest();
    double slope_sum = 0.0;
    int valid_cnt = 0;
    int slope_cnt = 0;
    for (const auto& t : result.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-12) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) || !std::isfinite(t.p0.z) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) || !std::isfinite(t.p1.z) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y) || !std::isfinite(t.p2.z)) continue;
        for (const auto* p : {&t.p0, &t.p1, &t.p2}) {
            xmin = std::min(xmin, p->x); xmax = std::max(xmax, p->x);
            ymin = std::min(ymin, p->y); ymax = std::max(ymax, p->y);
        }
        ++valid_cnt;
    }
    if (valid_cnt == 0) {
        out.summary = "无有效三角网，无法执行地表径流分析";
        return out;
    }

    double span = std::max(xmax - xmin, ymax - ymin);
    double cell_sz = std::max(span / 14.0, 1.0);
    double arrow_len = std::max(span * 0.032, 1.5);
    std::unordered_map<unsigned long long, bool> used_cells;
    used_cells.reserve(256);
    out.arrows.reserve(256);

    struct VNode {
        double x = 0.0, y = 0.0, z = 0.0;
        int tri_cnt = 0;
        std::vector<int> neighbors;
    };
    using VKey = std::pair<long long, long long>;
    struct VKeyHash {
        size_t operator()(const VKey& k) const noexcept {
            uint64_t a = static_cast<uint64_t>(k.first);
            uint64_t b = static_cast<uint64_t>(k.second);
            a = (a ^ (a >> 30)) * 0xbf58476d1ce4e5b9ULL;
            b = (b ^ (b >> 30)) * 0x94d049bb133111ebULL;
            return static_cast<size_t>(a ^ (b + 0x9e3779b97f4a7c15ULL + (a << 6) + (a >> 2)));
        }
    };
    std::unordered_map<VKey, int, VKeyHash> vmap;
    vmap.reserve(static_cast<size_t>(valid_cnt));
    std::vector<VNode> vnodes;
    vnodes.reserve(static_cast<size_t>(valid_cnt));
    const double vq_scale = (span > 1e12) ? (1e15 / span) : 1000.0;
    auto vkey = [xmin, ymin, vq_scale](double x, double y) -> VKey {
        long long kx = static_cast<long long>(std::llround(std::clamp((x - xmin) * vq_scale, -4.5e18, 4.5e18)));
        long long ky = static_cast<long long>(std::llround(std::clamp((y - ymin) * vq_scale, -4.5e18, 4.5e18)));
        return {kx, ky};
    };
    auto get_v = [&](const SurveyPoint& vp) -> int {
        VKey k = vkey(vp.x, vp.y);
        auto [it, inserted] = vmap.emplace(k, static_cast<int>(vnodes.size()));
        if (inserted) {
            vnodes.push_back(VNode{vp.x, vp.y, vp.z, 0, {}});
        }
        return it->second;
    };

    for (const auto& t : result.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-12) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) || !std::isfinite(t.p0.z) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) || !std::isfinite(t.p1.z) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y) || !std::isfinite(t.p2.z)) continue;

        double dx1 = t.p1.x - t.p0.x, dy1 = t.p1.y - t.p0.y, dz1 = t.p1.z - t.p0.z;
        double dx2 = t.p2.x - t.p0.x, dy2 = t.p2.y - t.p0.y, dz2 = t.p2.z - t.p0.z;
        double denom = dx1 * dy2 - dx2 * dy1;
        if (std::abs(denom) <= 1e-18) continue;
        double gx = (dz1 * dy2 - dz2 * dy1) / denom;
        double gy = (dx1 * dz2 - dx2 * dz1) / denom;
        double gmag = std::hypot(gx, gy);
        if (!std::isfinite(gmag)) continue;
        double spct = gmag * 100.0;
        slope_sum += spct;
        ++slope_cnt;
        out.max_slope_pct = std::max(out.max_slope_pct, spct);

        if (spct > 0.15 && gmag > 1e-12) {
            double cx = (t.p0.x + t.p1.x + t.p2.x) / 3.0;
            double cy = (t.p0.y + t.p1.y + t.p2.y) / 3.0;
            long long gx_i = static_cast<long long>(std::floor((cx - xmin) / cell_sz));
            long long gy_i = static_cast<long long>(std::floor((cy - ymin) / cell_sz));
            unsigned long long ck = (static_cast<unsigned long long>(gx_i) << 32) ^
                                    static_cast<unsigned long long>(static_cast<uint32_t>(gy_i));
            if (used_cells.find(ck) == used_cells.end()) {
                used_cells[ck] = true;
                double ux = -gx / gmag;
                double uy = -gy / gmag;
                out.arrows.push_back(RunoffArrow{
                    XY{cx - ux * arrow_len * 0.35, cy - uy * arrow_len * 0.35},
                    XY{cx + ux * arrow_len * 0.65, cy + uy * arrow_len * 0.65},
                    spct,
                });
            }
        }

        int i0 = get_v(t.p0);
        int i1 = get_v(t.p1);
        int i2 = get_v(t.p2);
        vnodes[static_cast<size_t>(i0)].tri_cnt++;
        vnodes[static_cast<size_t>(i1)].tri_cnt++;
        vnodes[static_cast<size_t>(i2)].tri_cnt++;
        vnodes[static_cast<size_t>(i0)].neighbors.push_back(i1);
        vnodes[static_cast<size_t>(i0)].neighbors.push_back(i2);
        vnodes[static_cast<size_t>(i1)].neighbors.push_back(i0);
        vnodes[static_cast<size_t>(i1)].neighbors.push_back(i2);
        vnodes[static_cast<size_t>(i2)].neighbors.push_back(i0);
        vnodes[static_cast<size_t>(i2)].neighbors.push_back(i1);
    }

    out.avg_slope_pct = (slope_cnt > 0) ? (slope_sum / static_cast<double>(slope_cnt)) : 0.0;

    for (size_t i = 0; i < vnodes.size(); ++i) {
        const auto& vn = vnodes[i];
        if (vn.tri_cnt < 4 || vn.neighbors.empty()) continue;
        double min_nz = 1e30;
        for (int nb : vn.neighbors) {
            min_nz = std::min(min_nz, vnodes[nb].z);
        }
        if (vn.z < min_nz - 0.02) {
            out.sinks.push_back(RunoffSink{vn.x, vn.y, vn.z, min_nz - vn.z, vn.tri_cnt});
        }
    }
    std::sort(out.sinks.begin(), out.sinks.end(), [](const RunoffSink& a, const RunoffSink& b) {
        return a.depression_depth > b.depression_depth;
    });
    if (out.sinks.size() > 24) out.sinks.resize(24);

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "汇水径流分析：平均自然坡度 " << out.avg_slope_pct << "%（最大 " << out.max_slope_pct
        << "%），识别天然低洼积水汇点 " << out.sinks.size() << " 处，生成流向箭矢 "
        << out.arrows.size() << " 条";
    out.summary = oss.str();
    return out;
}

WallCompareResult compute_retaining_wall_comparison(const WallCompareParams& params) {
    WallCompareResult out;
    double H = std::max(0.5, finite_or(params.height_m, 4.0));
    double L = std::max(1.0, finite_or(params.length_m, 50.0));
    double slope_r = std::max(0.25, finite_or(params.slope_ratio, 1.25));
    double phi = clamp_finite(params.soil_phi_deg, 10.0, 45.0, 30.0);
    double concrete_cost = std::max(0.0, finite_or(params.concrete_cost_per_m3, 580.0));
    double land_cost = std::max(0.0, finite_or(params.land_cost_per_m2, 950.0));
    double protect_cost = std::max(0.0, finite_or(params.slope_protect_per_m2, 95.0));
    double earth_cost = std::max(0.0, finite_or(params.earth_unit_cost, 24.0));

    double rad = (45.0 - 0.5 * phi) * (kPi / 180.0);
    double t = std::tan(rad);
    out.ka = t * t;
    out.top_width_m = std::max(0.5, 0.12 * H);
    out.base_width_m = std::max(0.45 * H, out.top_width_m + H * std::sqrt(std::max(0.0, out.ka)) * 0.55);
    out.wall_volume_m3 = 0.5 * (out.top_width_m + out.base_width_m) * H * L;
    out.wall_total_cost = out.wall_volume_m3 * concrete_cost;

    out.slope_land_width_m = H * slope_r;
    out.slope_land_area_m2 = L * out.slope_land_width_m;
    double slope_face_area = L * H * std::sqrt(1.0 + slope_r * slope_r);
    double slope_extra_earth = 0.5 * L * H * out.slope_land_width_m;
    out.slope_total_cost = out.slope_land_area_m2 * land_cost +
                           slope_face_area * protect_cost +
                           slope_extra_earth * earth_cost;
    out.cost_diff = out.slope_total_cost - out.wall_total_cost;
    out.recommend_wall = (out.wall_total_cost <= out.slope_total_cost);

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "挡墙比选（长" << L << "m×高" << H << "m，Ka=" << std::setprecision(3) << out.ka
        << "）：重力式挡墙（顶" << std::setprecision(2) << out.top_width_m << "m/底" << out.base_width_m
        << "m，混凝土 " << std::setprecision(1) << out.wall_volume_m3 << "m³）总造价 "
        << std::setprecision(2) << (out.wall_total_cost / 10000.0) << " 万元；自然放坡（1:"
        << slope_r << "，多占地 " << std::setprecision(1) << out.slope_land_area_m2 << "m²）综合成本 "
        << std::setprecision(2) << (out.slope_total_cost / 10000.0) << " 万元 → "
        << (out.recommend_wall ? "推荐重力式挡墙" : "推荐自然放坡护坡");
    out.summary = oss.str();
    return out;
}

namespace {

double tri_cap_volume(double area, double h0, double h1, double h2, double depth_cap) {
    if (!std::isfinite(area) || area <= 1e-12 || !std::isfinite(depth_cap) || depth_cap <= 0.0) return 0.0;
    double d[3] = {
        std::max(0.0, finite_or(h0, 0.0)),
        std::max(0.0, finite_or(h1, 0.0)),
        std::max(0.0, finite_or(h2, 0.0))
    };
    std::sort(d, d + 3);
    const double a = d[0], b = d[1], c = d[2];
    if (c <= 1e-12) return 0.0;
    const double v_total = area * (a + b + c) / 3.0;
    if (depth_cap >= c) return v_total;
    if (depth_cap <= a) return area * depth_cap;
    if (depth_cap <= b) {
        double tb = (b - a > 1e-12) ? ((depth_cap - a) / (b - a)) : 1.0;
        double tc = (c - a > 1e-12) ? ((depth_cap - a) / (c - a)) : 1.0;
        double a_sub = area * tb * tc;
        return std::max(0.0, area * depth_cap - a_sub * (depth_cap - a) / 3.0);
    }
    double ta = (c - a > 1e-12) ? ((c - depth_cap) / (c - a)) : 0.0;
    double tb = (c - b > 1e-12) ? ((c - depth_cap) / (c - b)) : 0.0;
    double a_top = area * ta * tb;
    return std::max(0.0, v_total - a_top * (c - depth_cap) / 3.0);
}

} // namespace

GeoStrataResult compute_geological_strata_volumes(
    const CalculationResult& result,
    const std::vector<GeoStratumDef>& defs_in) {
    auto t0 = std::chrono::steady_clock::now();

    std::vector<GeoStratumDef> defs = defs_in;
    if (defs.empty()) {
        defs = {
            {"表土剥离 (0~0.5m)", 0.5, 14.0, 1.15, "推土机剥离"},
            {"一般土方/黏土 (0.5~2.5m)", 2.5, 20.0, 1.22, "挖掘机开挖"},
            {"强风化软岩 (2.5~5.0m)", 5.0, 48.0, 1.35, "液压破碎锤"},
            {"中风化硬岩 (>5.0m)", 1e9, 92.0, 1.48, "控制爆破"},
        };
    }
    for (auto& d : defs) {
        if (!std::isfinite(d.max_depth_m)) d.max_depth_m = 1e9;
        else d.max_depth_m = std::max(1e-6, d.max_depth_m);
        d.unit_cost_per_m3 = std::max(0.0, finite_or(d.unit_cost_per_m3, 0.0));
        d.swell_factor = std::max(1.0, finite_or(d.swell_factor, 1.0));
    }
    std::sort(defs.begin(), defs.end(), [](const GeoStratumDef& x, const GeoStratumDef& y) {
        return x.max_depth_m < y.max_depth_m;
    });
    defs.back().max_depth_m = std::max(1e9, defs.back().max_depth_m);

    GeoStrataResult out;
    out.strata.resize(defs.size());
    double prev_d = 0.0;
    for (size_t i = 0; i < defs.size(); ++i) {
        out.strata[i].name = defs[i].name;
        out.strata[i].method = defs[i].method;
        out.strata[i].depth_from_m = prev_d;
        out.strata[i].depth_to_m = defs[i].max_depth_m;
        out.strata[i].unit_cost_per_m3 = defs[i].unit_cost_per_m3;
        prev_d = defs[i].max_depth_m;
    }

    std::vector<double> layer_vols(defs.size(), 0.0);
    for (const auto& tri : result.triangles) {
        if (tri.is_boundary || !std::isfinite(tri.cut_volume) || tri.cut_volume <= 1e-12 ||
            !std::isfinite(tri.area) || tri.area <= 1e-12) continue;
        if (!std::isfinite(tri.p0.x) || !std::isfinite(tri.p0.y) ||
            !std::isfinite(tri.p1.x) || !std::isfinite(tri.p1.y) ||
            !std::isfinite(tri.p2.x) || !std::isfinite(tri.p2.y)) continue;

        double denom = (tri.p1.y - tri.p2.y) * (tri.p0.x - tri.p2.x) +
                       (tri.p2.x - tri.p1.x) * (tri.p0.y - tri.p2.y);
        auto depth_at = [&](double x, double y) -> double {
            if (std::abs(denom) <= 1e-18) return std::max(0.0, finite_or(tri.p0.z - tri.p0.design_z, 0.0));
            double u = ((tri.p1.y - tri.p2.y) * (x - tri.p2.x) + (tri.p2.x - tri.p1.x) * (y - tri.p2.y)) / denom;
            double v = ((tri.p2.y - tri.p0.y) * (x - tri.p2.x) + (tri.p0.x - tri.p2.x) * (y - tri.p2.y)) / denom;
            double w = 1.0 - u - v;
            double nat_z = u * tri.p0.z + v * tri.p1.z + w * tri.p2.z;
            double des_z = u * tri.p0.design_z + v * tri.p1.design_z + w * tri.p2.design_z;
            return std::max(0.0, finite_or(nat_z - des_z, 0.0));
        };

        std::fill(layer_vols.begin(), layer_vols.end(), 0.0);
        auto accum_subtri = [&](double signed_sub_area, double d0, double d1, double d2) {
            double abs_a = std::abs(signed_sub_area);
            if (!std::isfinite(abs_a) || abs_a <= 1e-12) return;
            double sgn = (signed_sub_area >= 0.0) ? 1.0 : -1.0;
            double prev_cap = 0.0;
            for (size_t s = 0; s < defs.size(); ++s) {
                double cap = tri_cap_volume(abs_a, d0, d1, d2, defs[s].max_depth_m);
                layer_vols[s] += sgn * std::max(0.0, cap - prev_cap);
                prev_cap = cap;
            }
        };

        if (tri.cut_polygon.size() >= 3) {
            double poly_sarea = signed_area(tri.cut_polygon);
            double orient_sgn = (poly_sarea < 0.0) ? -1.0 : 1.0;
            const auto& q0 = tri.cut_polygon[0];
            double dq0 = depth_at(q0.x, q0.y);
            for (size_t k = 1; k + 1 < tri.cut_polygon.size(); ++k) {
                const auto& q1 = tri.cut_polygon[k];
                const auto& q2 = tri.cut_polygon[k + 1];
                double sa = 0.5 * ((q1.x - q0.x) * (q2.y - q0.y) - (q2.x - q0.x) * (q1.y - q0.y));
                accum_subtri(orient_sgn * sa, dq0, depth_at(q1.x, q1.y), depth_at(q2.x, q2.y));
            }
            for (double& lv : layer_vols) lv = std::max(0.0, lv);
        } else {
            double h0 = std::max(0.0, finite_or(tri.p0.z - tri.p0.design_z, 0.0));
            double h1 = std::max(0.0, finite_or(tri.p1.z - tri.p1.design_z, 0.0));
            double h2 = std::max(0.0, finite_or(tri.p2.z - tri.p2.design_z, 0.0));
            accum_subtri(tri.area, h0, h1, h2);
        }

        double raw_sum = 0.0;
        for (double lv : layer_vols) raw_sum += lv;
        if (raw_sum > 1e-12) {
            double scale = tri.cut_volume / raw_sum;
            for (size_t s = 0; s < defs.size(); ++s) {
                out.strata[s].natural_volume_m3 += layer_vols[s] * scale;
            }
        } else {
            out.strata[0].natural_volume_m3 += tri.cut_volume;
        }
    }

    for (size_t s = 0; s < defs.size(); ++s) {
        auto& st = out.strata[s];
        st.loose_volume_m3 = st.natural_volume_m3 * std::max(1.0, defs[s].swell_factor);
        st.subtotal_cost = st.natural_volume_m3 * st.unit_cost_per_m3;
        out.total_cut_m3 += st.natural_volume_m3;
        out.total_loose_m3 += st.loose_volume_m3;
        out.total_cost += st.subtotal_cost;
        if (st.unit_cost_per_m3 >= 40.0 || st.depth_from_m >= 2.5 - 1e-6) {
            out.rock_volume_m3 += st.natural_volume_m3;
        }
    }
    if (out.total_cut_m3 > 1e-9) {
        for (auto& st : out.strata) {
            st.volume_pct = (st.natural_volume_m3 / out.total_cut_m3) * 100.0;
        }
        out.rock_ratio_pct = (out.rock_volume_m3 / out.total_cut_m3) * 100.0;
    }

    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "岩土分层挖方合计 " << out.total_cut_m3 << " m³（松散 " << out.total_loose_m3
        << " m³，风化岩占比 " << out.rock_ratio_pct << "%），估算开挖综合造价 ¥"
        << std::setprecision(2) << (out.total_cost / 10000.0) << " 万元";
    out.summary = oss.str();
    return out;
}

BishopStabilityResult compute_slope_stability_bishop(const BishopSlopeParams& params) {
    auto t0 = std::chrono::steady_clock::now();

    const double H = std::max(0.5, finite_or(params.height_m, 8.0));
    const double m = std::max(0.2, finite_or(params.slope_ratio, 1.25));
    const double Ls = H * m;
    const double c = std::max(0.0, finite_or(params.cohesion_kpa, 18.0));
    const double phi_deg = clamp_finite(params.friction_deg, 1.0, 50.0, 24.0);
    const double phi_rad = phi_deg * (kPi / 180.0);
    const double tan_phi = std::tan(phi_rad);
    const double gamma = std::max(5.0, finite_or(params.unit_weight_kn_m3, 19.5));
    const double ru = clamp_finite(params.pore_pressure_ru, 0.0, 0.65, 0.0);
    const double surcharge = std::max(0.0, finite_or(params.surcharge_kpa, 0.0));
    const int n_slices = std::clamp(params.num_slices, 8, 60);
    constexpr int kMaxBishopIter = 64;

    auto ground_y = [&](double x) -> double {
        if (x <= 0.0) return 0.0;
        if (x >= Ls) return H;
        return x / m;
    };

    BishopStabilityResult best;
    best.fs_min = std::numeric_limits<double>::infinity();

    std::vector<BishopSlipSlice> cur_slices;
    cur_slices.reserve(static_cast<size_t>(n_slices));
    std::vector<double> sin_vals;
    std::vector<double> cos_vals;
    std::vector<double> resist_terms;
    sin_vals.reserve(static_cast<size_t>(n_slices));
    cos_vals.reserve(static_cast<size_t>(n_slices));
    resist_terms.reserve(static_cast<size_t>(n_slices));

    // 搜寻圆心网格 (xc, yc) 及圆弧半径 R（覆盖坡面圆与深层圆）
    for (int ixc = 0; ixc < 13; ++ixc) {
        double xc = -0.35 * Ls + (static_cast<double>(ixc) / 12.0) * (1.25 * Ls);
        for (int iyc = 0; iyc < 13; ++iyc) {
            double yc = 0.95 * H + (static_cast<double>(iyc) / 12.0) * (1.85 * H);
            double r_toe = std::hypot(xc, yc);
            double r_min = std::max(yc * 0.88, r_toe * 0.92);
            double r_max = std::max(r_toe + 0.45 * H, yc + 0.35 * H);
            for (int ir = 0; ir < 11; ++ir) {
                double R = r_min + (static_cast<double>(ir) / 10.0) * (r_max - r_min);
                if (R <= 1e-6 || R <= std::abs(H - yc) + 1e-4) continue;

                // 坡顶出口（在 y = H 平段或坡肩上）
                double dx_exit = std::sqrt(std::max(0.0, R * R - (H - yc) * (H - yc)));
                double exit_x = xc + dx_exit;
                if (exit_x <= 0.25 * Ls) continue;

                // 坡脚/底面入口
                double entry_x = 0.0;
                if (R > yc) {
                    entry_x = xc - std::sqrt(std::max(0.0, R * R - yc * yc));
                } else {
                    // 求解圆与斜坡线 y = x / m 交点
                    double k = 1.0 / m;
                    double qa = 1.0 + k * k;
                    double qb = -2.0 * (xc + k * yc);
                    double qc = xc * xc + yc * yc - R * R;
                    double disc = qb * qb - 4.0 * qa * qc;
                    if (disc <= 1e-8) continue;
                    entry_x = (-qb - std::sqrt(disc)) / (2.0 * qa);
                    if (entry_x < 0.0 || entry_x > exit_x - 0.15 * H) continue;
                }

                if (exit_x - entry_x < 0.35 * H) continue;

                double b = (exit_x - entry_x) / static_cast<double>(n_slices);
                cur_slices.clear();
                sin_vals.clear();
                cos_vals.clear();
                resist_terms.clear();
                double driving_sum = 0.0;
                bool valid_arc = true;

                for (int s = 0; s < n_slices; ++s) {
                    double xm = entry_x + (static_cast<double>(s) + 0.5) * b;
                    double under = R * R - (xm - xc) * (xm - xc);
                    if (under <= 1e-9) {
                        valid_arc = false;
                        break;
                    }
                    double yc_arc = yc - std::sqrt(under);
                    double gy = ground_y(xm);
                    double hi = gy - yc_arc;
                    if (hi < -1e-4) {
                        valid_arc = false;
                        break;
                    }
                    hi = std::max(0.0, hi);
                    double sin_a = std::clamp((xm - xc) / R, -0.92, 0.92);
                    double alpha = std::asin(sin_a);
                    double cos_a = std::sqrt(std::max(0.0, 1.0 - sin_a * sin_a));
                    double w_i = gamma * hi * b + ((xm >= Ls) ? surcharge * b : 0.0);
                    cur_slices.push_back(BishopSlipSlice{xm, b, hi, alpha, w_i});
                    sin_vals.push_back(sin_a);
                    cos_vals.push_back(cos_a);
                    resist_terms.push_back(c * b + std::max(0.0, w_i * (1.0 - ru)) * tan_phi);
                    driving_sum += w_i * sin_a;
                }
                if (!valid_arc || !std::isfinite(driving_sum) || driving_sum <= 1e-6) continue;

                // Bishop 简化法阻尼不动点迭代收敛 Fs（显式收敛上限与除零/发散防护）
                double fs = 1.5;
                bool converged = false;
                double last_diff = std::numeric_limits<double>::infinity();
                for (int it = 0; it < kMaxBishopIter; ++it) {
                    const double fs_denom = std::max(fs, 0.15);
                    double num = 0.0;
                    for (size_t s = 0; s < cur_slices.size(); ++s) {
                        double m_alpha = cos_vals[s] + (sin_vals[s] * tan_phi) / fs_denom;
                        if (m_alpha < 0.20) m_alpha = 0.20;
                        num += resist_terms[s] / m_alpha;
                    }
                    double next_fs = num / driving_sum;
                    if (!std::isfinite(next_fs) || next_fs <= 1e-4 || next_fs > 1e6) {
                        converged = false;
                        last_diff = std::numeric_limits<double>::infinity();
                        break;
                    }
                    last_diff = std::abs(next_fs - fs);
                    if (last_diff < 1e-4) {
                        fs = next_fs;
                        converged = true;
                        break;
                    }
                    fs = 0.5 * (fs + next_fs);
                }
                if (!converged && std::isfinite(fs) && fs > 1e-4 && fs <= 1e6 &&
                    last_diff <= 1e-3 * std::max(1.0, fs)) {
                    converged = true;
                }
                if (converged && fs < best.fs_min) {
                    best.fs_min = fs;
                    best.crit_cx = xc;
                    best.crit_cy = yc;
                    best.crit_radius = R;
                    best.entry_x = entry_x;
                    best.exit_x = exit_x;
                    best.slices = cur_slices;
                }
            }
        }
    }

    if (!std::isfinite(best.fs_min) || best.slices.empty()) {
        best.fs_min = 0.0;
    }
    best.is_safe = (best.fs_min >= 1.35);
    if (best.fs_min >= 1.35) {
        best.grade = "安全 (满足永久边坡 Fs>=1.35 规范)";
    } else if (best.fs_min >= 1.15) {
        best.grade = "临界 (建议仅作临时边坡或加强排水/支护)";
    } else {
        best.grade = "失稳风险 (必须放缓坡率或设重力式挡墙)";
    }

    auto t1 = std::chrono::steady_clock::now();
    best.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(3)
        << "Bishop 边坡稳定分析（H=" << std::setprecision(1) << H << "m, 1:" << std::setprecision(2) << m
        << ", c=" << std::setprecision(1) << c << "kPa, φ=" << phi_deg << "°, ru="
        << std::setprecision(2) << ru << "）：最小安全系数 Fs=" << std::setprecision(3) << best.fs_min
        << " → " << best.grade;
    best.summary = oss.str();
    return best;
}

StormwaterDesignResult compute_watershed_stormwater(
    const CalculationResult& result,
    const StormwaterParams& params) {

    auto t0 = std::chrono::steady_clock::now();
    StormwaterDesignResult out;

    const int nt = static_cast<int>(result.triangles.size());
    std::vector<int> valid_tris;
    valid_tris.reserve(static_cast<size_t>(nt));

    std::vector<double> cx(static_cast<size_t>(nt), 0.0);
    std::vector<double> cy(static_cast<size_t>(nt), 0.0);
    std::vector<double> cz(static_cast<size_t>(nt), 0.0);

    double total_area = 0.0;
    double slope_area_sum = 0.0;

    for (int i = 0; i < nt; ++i) {
        const auto& t = result.triangles[static_cast<size_t>(i)];
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-12) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) || !std::isfinite(t.p0.z) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) || !std::isfinite(t.p1.z) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y) || !std::isfinite(t.p2.z)) continue;
        valid_tris.push_back(i);

        cx[static_cast<size_t>(i)] = (t.p0.x + t.p1.x + t.p2.x) / 3.0;
        cy[static_cast<size_t>(i)] = (t.p0.y + t.p1.y + t.p2.y) / 3.0;
        cz[static_cast<size_t>(i)] = (t.p0.z + t.p1.z + t.p2.z) / 3.0;
        total_area += t.area;

        double x1 = t.p1.x - t.p0.x, y1 = t.p1.y - t.p0.y, z1 = t.p1.z - t.p0.z;
        double x2 = t.p2.x - t.p0.x, y2 = t.p2.y - t.p0.y, z2 = t.p2.z - t.p0.z;
        double det = x1 * y2 - x2 * y1;
        if (std::abs(det) > 1e-12) {
            double gx = (z1 * y2 - z2 * y1) / det;
            double gy = (z2 * x1 - z1 * x2) / det;
            double gmag = std::hypot(gx, gy);
            if (std::isfinite(gmag)) slope_area_sum += gmag * t.area;
        }
    }

    if (valid_tris.empty() || total_area <= 1e-9) {
        out.summary = "无有效构网三角面，无法计算流域排洪水力设计";
        return out;
    }

    const int nv = static_cast<int>(valid_tris.size());
    double w_xmin = std::numeric_limits<double>::infinity();
    double w_ymin = std::numeric_limits<double>::infinity();
    double w_xmax = -std::numeric_limits<double>::infinity();
    double w_ymax = -std::numeric_limits<double>::infinity();
    for (int vid = 0; vid < nv; ++vid) {
        const auto& t = result.triangles[static_cast<size_t>(valid_tris[static_cast<size_t>(vid)])];
        w_xmin = std::min({w_xmin, t.p0.x, t.p1.x, t.p2.x});
        w_xmax = std::max({w_xmax, t.p0.x, t.p1.x, t.p2.x});
        w_ymin = std::min({w_ymin, t.p0.y, t.p1.y, t.p2.y});
        w_ymax = std::max({w_ymax, t.p0.y, t.p1.y, t.p2.y});
    }
    const double w_span = std::max({w_xmax - w_xmin, w_ymax - w_ymin, 1.0});
    const double w_qscale = (w_span > 1e11) ? (1e15 / w_span) : 1000.0;

    using WKey = std::pair<long long, long long>;
    struct WKeyHash {
        size_t operator()(const WKey& k) const noexcept {
            uint64_t a = static_cast<uint64_t>(k.first);
            uint64_t b = static_cast<uint64_t>(k.second);
            a = (a ^ (a >> 30)) * 0xbf58476d1ce4e5b9ULL;
            b = (b ^ (b >> 30)) * 0x94d049bb133111ebULL;
            return static_cast<size_t>(a ^ (b + 0x9e3779b97f4a7c15ULL + (a << 6) + (a >> 2)));
        }
    };
    std::unordered_map<WKey, int, WKeyHash> pt_ids;
    pt_ids.reserve(static_cast<size_t>(nv));
    auto get_pt_id = [&](const SurveyPoint& p) -> int {
        WKey k{
            static_cast<long long>(std::llround(std::clamp((p.x - w_xmin) * w_qscale, -4.5e18, 4.5e18))),
            static_cast<long long>(std::llround(std::clamp((p.y - w_ymin) * w_qscale, -4.5e18, 4.5e18)))
        };
        auto [it, inserted] = pt_ids.emplace(k, static_cast<int>(pt_ids.size()));
        (void)inserted;
        return it->second;
    };

    struct EdgeRef {
        int u;
        int v;
        int vid;
    };
    std::vector<EdgeRef> edges;
    edges.reserve(static_cast<size_t>(nv) * 3);
    auto push_edge = [&](int a, int b, int vid) {
        if (a == b) return;
        if (a > b) std::swap(a, b);
        edges.push_back({a, b, vid});
    };

    for (int vid = 0; vid < nv; ++vid) {
        const auto& t = result.triangles[static_cast<size_t>(valid_tris[static_cast<size_t>(vid)])];
        int k0 = get_pt_id(t.p0);
        int k1 = get_pt_id(t.p1);
        int k2 = get_pt_id(t.p2);
        push_edge(k0, k1, vid);
        push_edge(k1, k2, vid);
        push_edge(k2, k0, vid);
    }
    std::sort(edges.begin(), edges.end(), [](const EdgeRef& a, const EdgeRef& b) {
        if (a.u != b.u) return a.u < b.u;
        if (a.v != b.v) return a.v < b.v;
        return a.vid < b.vid;
    });

    std::vector<int> downhill(static_cast<size_t>(nv), -1);
    std::vector<double> best_drop(static_cast<size_t>(nv), 0.0);
    std::vector<double> step_dist(static_cast<size_t>(nv), 0.0);

    auto consider_pair = [&](int va, int vb) {
        int ta = valid_tris[static_cast<size_t>(va)];
        int tb = valid_tris[static_cast<size_t>(vb)];
        double dxy = std::hypot(cx[static_cast<size_t>(ta)] - cx[static_cast<size_t>(tb)],
                                cy[static_cast<size_t>(ta)] - cy[static_cast<size_t>(tb)]);
        double dist = std::max(dxy, 1e-3);
        double dz_ab = cz[static_cast<size_t>(ta)] - cz[static_cast<size_t>(tb)];
        if (dz_ab > 1e-6) {
            double grad = dz_ab / dist;
            if (grad > best_drop[static_cast<size_t>(va)]) {
                best_drop[static_cast<size_t>(va)] = grad;
                downhill[static_cast<size_t>(va)] = vb;
                step_dist[static_cast<size_t>(va)] = dist;
            }
        } else if (dz_ab < -1e-6) {
            double grad = (-dz_ab) / dist;
            if (grad > best_drop[static_cast<size_t>(vb)]) {
                best_drop[static_cast<size_t>(vb)] = grad;
                downhill[static_cast<size_t>(vb)] = va;
                step_dist[static_cast<size_t>(vb)] = dist;
            }
        }
    };

    for (size_t i = 0; i + 1 < edges.size(); ++i) {
        if (edges[i].u == edges[i + 1].u && edges[i].v == edges[i + 1].v && edges[i].vid != edges[i + 1].vid) {
            consider_pair(edges[i].vid, edges[i + 1].vid);
        }
    }

    // 路径压缩追踪汇水出水口与最长汇流路径
    std::vector<int> sink(static_cast<size_t>(nv), -1);
    std::vector<double> flow_len(static_cast<size_t>(nv), 0.0);
    std::vector<int> stamp(static_cast<size_t>(nv), 0);
    std::vector<int> chain;
    chain.reserve(64);
    int cur_stamp = 0;

    for (int vid = 0; vid < nv; ++vid) {
        if (sink[static_cast<size_t>(vid)] >= 0) continue;
        ++cur_stamp;
        chain.clear();
        int cur = vid;
        int resolved_sink = -1;
        double base_len = 0.0;
        while (cur >= 0) {
            if (sink[static_cast<size_t>(cur)] >= 0) {
                resolved_sink = sink[static_cast<size_t>(cur)];
                base_len = flow_len[static_cast<size_t>(cur)];
                break;
            }
            if (stamp[static_cast<size_t>(cur)] == cur_stamp) {
                resolved_sink = cur;
                break;
            }
            stamp[static_cast<size_t>(cur)] = cur_stamp;
            chain.push_back(cur);
            int nxt = downhill[static_cast<size_t>(cur)];
            if (nxt < 0) {
                resolved_sink = cur;
                break;
            }
            cur = nxt;
        }
        if (resolved_sink < 0 && !chain.empty()) resolved_sink = chain.back();
        double acc = base_len;
        for (int k = static_cast<int>(chain.size()) - 1; k >= 0; --k) {
            int u = chain[static_cast<size_t>(k)];
            sink[static_cast<size_t>(u)] = resolved_sink;
            if (u != resolved_sink && downhill[static_cast<size_t>(u)] >= 0) {
                acc += step_dist[static_cast<size_t>(u)];
            }
            flow_len[static_cast<size_t>(u)] = acc;
        }
    }

    std::vector<double> basin_area(static_cast<size_t>(nv), 0.0);
    std::vector<int> basin_tris(static_cast<size_t>(nv), 0);
    double max_flow_len = 0.0;
    for (int vid = 0; vid < nv; ++vid) {
        int sk = sink[static_cast<size_t>(vid)];
        if (sk < 0 || sk >= nv) continue;
        int tid = valid_tris[static_cast<size_t>(vid)];
        basin_area[static_cast<size_t>(sk)] += result.triangles[static_cast<size_t>(tid)].area;
        basin_tris[static_cast<size_t>(sk)] += 1;
        max_flow_len = std::max(max_flow_len, flow_len[static_cast<size_t>(vid)]);
    }

    std::vector<WatershedOutlet> all_outlets;
    all_outlets.reserve(static_cast<size_t>(std::min(nv, 64)));
    for (int vid = 0; vid < nv; ++vid) {
        if (basin_tris[static_cast<size_t>(vid)] > 0 && basin_area[static_cast<size_t>(vid)] > 1e-6) {
            int tid = valid_tris[static_cast<size_t>(vid)];
            all_outlets.push_back(WatershedOutlet{
                XY{cx[static_cast<size_t>(tid)], cy[static_cast<size_t>(tid)]},
                cz[static_cast<size_t>(tid)],
                basin_area[static_cast<size_t>(vid)],
                basin_tris[static_cast<size_t>(vid)]
            });
        }
    }
    std::sort(all_outlets.begin(), all_outlets.end(), [](const WatershedOutlet& a, const WatershedOutlet& b) {
        return a.catchment_area_m2 > b.catchment_area_m2;
    });
    out.basin_count = static_cast<int>(all_outlets.size());
    if (all_outlets.size() > 5) all_outlets.resize(5);
    out.outlets = std::move(all_outlets);

    const double min_slope = std::max(1e-4, finite_or(params.min_ditch_slope, 0.005));
    out.total_catchment_ha = total_area / 10000.0;
    double mean_slope = slope_area_sum / std::max(total_area, 1e-9);
    out.avg_slope = std::max(min_slope, mean_slope);
    out.longest_flow_path_m = std::max({max_flow_len, std::sqrt(std::max(0.0, total_area)) * 0.5, 1.0});
    out.tc_min = std::clamp(
        0.0195 * std::pow(out.longest_flow_path_m, 0.77) * std::pow(out.avg_slope, -0.385),
        5.0, 180.0);

    double psi = clamp_finite(params.runoff_coeff, 0.05, 1.0, 0.65);
    double rain_q = std::max(1.0, finite_or(params.rainfall_intensity_mm_hr, 85.0));
    out.peak_discharge_m3s = (psi * rain_q * out.total_catchment_ha) / 360.0;

    // Manning 梯形明沟断面求解: Q = (1/n) * A * R^(2/3) * S^(1/2)
    double n_man = std::max(0.008, finite_or(params.manning_n, 0.015));
    double m_side = std::max(0.0, finite_or(params.ditch_side_slope, 1.5));
    double ditch_slope = std::max(min_slope, out.avg_slope * 0.5);
    double sqrt_s = std::sqrt(ditch_slope);

    auto ditch_flow = [&](double h, double& out_b, double& out_v) -> double {
        out_b = std::max(0.40, 0.80 * h);
        double area = (out_b + m_side * h) * h;
        double wet_p = out_b + 2.0 * h * std::sqrt(1.0 + m_side * m_side);
        double rad = area / std::max(wet_p, 1e-9);
        out_v = (1.0 / n_man) * std::pow(rad, 2.0 / 3.0) * sqrt_s;
        return area * out_v;
    };

    double lo = 0.15, hi = 4.5, best_h = 0.40, best_b = 0.40, best_v = 1.0;
    {
        double tb = 0.4, tv = 0.0;
        while (hi < 20.0 && ditch_flow(hi, tb, tv) < out.peak_discharge_m3s) {
            hi = std::min(20.0, hi * 2.0);
        }
    }
    for (int it = 0; it < 36; ++it) {
        double mid = 0.5 * (lo + hi);
        double b_cur = 0.4, v_cur = 0.0;
        double q_cur = ditch_flow(mid, b_cur, v_cur);
        best_h = mid;
        best_b = b_cur;
        best_v = v_cur;
        if (q_cur >= out.peak_discharge_m3s) {
            hi = mid;
        } else {
            lo = mid;
        }
    }
    out.ditch_bottom_width_m = best_b;
    out.ditch_depth_m = best_h + 0.20; // 加 0.20 m 超高安全裕度
    out.ditch_velocity_ms = best_v;

    // 圆管涵洞标准管径 DN (mm) 选型（85% 充满度近似最佳水力断面）
    static constexpr int kStandardDn[] = {400, 500, 600, 800, 1000, 1200, 1500, 1800, 2000};
    out.culvert_dn_mm = 2000;
    for (int dn : kStandardDn) {
        double d_m = static_cast<double>(dn) * 0.001;
        double aw = 0.905 * 0.25 * kPi * d_m * d_m;
        double r_hyd = 0.304 * d_m;
        double q_cap = (1.0 / n_man) * aw * std::pow(r_hyd, 2.0 / 3.0) * sqrt_s;
        out.culvert_capacity_m3s = q_cap;
        if (q_cap >= out.peak_discharge_m3s) {
            out.culvert_dn_mm = dn;
            break;
        }
    }

    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(3)
        << "流域汇水排洪设计（F=" << std::setprecision(2) << out.total_catchment_ha
        << " ha, q=" << std::setprecision(1) << rain_q << " mm/h, Ψ=" << std::setprecision(2) << psi
        << ", " << std::max(1, params.return_period_yr) << "年一遇）：洪峰流量 Qp=" << std::setprecision(3)
        << out.peak_discharge_m3s << " m³/s，梯形边沟 b×H=" << std::setprecision(2)
        << out.ditch_bottom_width_m << "×" << out.ditch_depth_m << "m（v=" << out.ditch_velocity_ms
        << " m/s），推荐圆管涵 DN" << out.culvert_dn_mm << "（过流能力 "
        << std::setprecision(2) << out.culvert_capacity_m3s << " m³/s，汇水盆地 "
        << out.basin_count << " 处）";
    out.summary = oss.str();
    return out;
}

CarbonBalanceResult compute_carbon_and_borrow_balance(
    const CalculationResult& result,
    const HaulPlanResult* haul,
    const CarbonAccountingParams& params) {

    auto t0 = std::chrono::steady_clock::now();
    CarbonBalanceResult out;

    const double total_cut = std::max(0.0, finite_or(result.total_cut, 0.0));
    const double total_fill = std::max(0.0, finite_or(result.total_fill, 0.0));
    const double k_compact = std::max(0.1, finite_or(result.soil_balance.factors.compact, 1.0));
    const double avail_fill = total_cut * k_compact;
    out.internal_reuse_m3 = std::min(avail_fill, total_fill);
    out.external_borrow_m3 = std::max(0.0, total_fill - avail_fill);
    out.external_spoil_m3 = std::max(0.0, total_cut - out.internal_reuse_m3 / k_compact);
    out.reuse_ratio_pct = (total_cut > 1e-9)
                              ? std::clamp((out.internal_reuse_m3 / k_compact) / total_cut * 100.0, 0.0, 100.0)
                              : (total_fill <= 1e-9 ? 100.0 : 0.0);

    if (haul && std::isfinite(haul->avg_haul_distance) && haul->avg_haul_distance > 1e-6) {
        out.internal_haul_dist_m = haul->avg_haul_distance;
    } else {
        double area_safe = std::max(finite_or(result.computed_area, 1.0), 1.0);
        double diag = std::sqrt(area_safe * 2.0);
        out.internal_haul_dist_m = (diag > 1.0) ? (diag * 0.35) : 65.0;
    }

    const double borrow_dist = std::max(0.0, finite_or(params.borrow_dist_km, 5.0));
    const double spoil_dist = std::max(0.0, finite_or(params.spoil_dist_km, 4.5));
    const double grade_pct = std::abs(finite_or(params.avg_haul_grade_pct, 3.0));
    const double exc_diesel = std::max(0.0, finite_or(params.exc_diesel_l_per_m3, 0.42));
    const double compact_diesel = std::max(0.0, finite_or(params.compact_diesel_l_per_m3, 0.18));
    const double truck_diesel = std::max(0.0, finite_or(params.truck_diesel_l_per_m3_km, 0.16));
    const double kg_co2 = std::max(0.0, finite_or(params.kg_co2_per_liter, 2.68));
    const double carbon_price = std::max(0.0, finite_or(params.carbon_price_per_ton, 90.0));

    double grade_mult = 1.0 + 0.06 * grade_pct;
    out.diesel_excavation_l = total_cut * exc_diesel;
    out.diesel_internal_haul_l = (out.internal_reuse_m3 / k_compact) *
                                 (out.internal_haul_dist_m / 1000.0) *
                                 truck_diesel * grade_mult;
    out.diesel_external_l = (out.external_borrow_m3 * borrow_dist +
                             out.external_spoil_m3 * spoil_dist) *
                            truck_diesel * grade_mult;
    out.diesel_compaction_l = total_fill * compact_diesel;

    out.total_diesel_l = out.diesel_excavation_l + out.diesel_internal_haul_l +
                         out.diesel_external_l + out.diesel_compaction_l;

    const double l_to_t = kg_co2 / 1000.0;
    out.co2e_excavation_t = out.diesel_excavation_l * l_to_t;
    out.co2e_internal_haul_t = out.diesel_internal_haul_l * l_to_t;
    out.co2e_external_t = out.diesel_external_l * l_to_t;
    out.co2e_compaction_t = out.diesel_compaction_l * l_to_t;
    out.total_co2e_ton = out.total_diesel_l * l_to_t;
    out.carbon_cost = out.total_co2e_ton * carbon_price;

    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "借弃土平衡与绿色碳核算：场内压实回用 " << out.internal_reuse_m3
        << " m³（回用率 " << out.reuse_ratio_pct << "%），借方 " << out.external_borrow_m3
        << " m³，弃方 " << out.external_spoil_m3 << " m³；总油耗 "
        << out.total_diesel_l << " L，碳排放 " << std::setprecision(2) << out.total_co2e_ton
        << " tCO2e（碳成本 ¥" << std::setprecision(0) << out.carbon_cost << "）";
    out.summary = oss.str();
    return out;
}

StorageCurveResult compute_storage_curve(
    const CalculationResult& result,
    int levels,
    double target_volume_m3) {

    auto t0 = std::chrono::steady_clock::now();
    StorageCurveResult out;
    const double clean_target = std::max(0.0, finite_or(target_volume_m3, 0.0));
    out.target_volume_m3 = clean_target;

    struct TriZ {
        double z0, z1, z2;
        double area;
    };
    std::vector<TriZ> tris;
    tris.reserve(result.triangles.size());

    double zmin = std::numeric_limits<double>::max();
    double zmax = std::numeric_limits<double>::lowest();
    for (const auto& t : result.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-12) continue;
        double a = t.p0.z, b = t.p1.z, c = t.p2.z;
        if (!std::isfinite(a) || !std::isfinite(b) || !std::isfinite(c)) continue;
        if (a > b) std::swap(a, b);
        if (b > c) std::swap(b, c);
        if (a > b) std::swap(a, b);
        tris.push_back(TriZ{a, b, c, t.area});
        zmin = std::min(zmin, a);
        zmax = std::max(zmax, c);
    }

    if (tris.empty() || zmax <= zmin + 1e-6) {
        out.summary = "无有效起伏地形三角面，无法计算调蓄库容曲线";
        return out;
    }

    out.z_min = zmin;
    out.z_max = zmax;

    auto eval_flood = [&](double wl, double& area_sum, double& vol_sum) {
        area_sum = 0.0;
        vol_sum = 0.0;
        for (const auto& tr : tris) {
            if (wl <= tr.z0) continue;
            if (wl >= tr.z2) {
                area_sum += tr.area;
                vol_sum += tr.area * std::max(0.0, wl - (tr.z0 + tr.z1 + tr.z2) / 3.0);
                continue;
            }
            if (wl <= tr.z1) {
                double d1 = tr.z1 - tr.z0;
                double d2 = tr.z2 - tr.z0;
                double f1 = (d1 > 0.0) ? std::clamp((wl - tr.z0) / d1, 0.0, 1.0) : 1.0;
                double f2 = (d2 > 0.0) ? std::clamp((wl - tr.z0) / d2, 0.0, 1.0) : 1.0;
                double wet_a = tr.area * f1 * f2;
                area_sum += wet_a;
                vol_sum += wet_a * (wl - tr.z0) / 3.0;
            } else {
                double d0 = tr.z2 - tr.z0;
                double d1 = tr.z2 - tr.z1;
                double f0 = (d0 > 0.0) ? std::clamp((tr.z2 - wl) / d0, 0.0, 1.0) : 0.0;
                double f1 = (d1 > 0.0) ? std::clamp((tr.z2 - wl) / d1, 0.0, 1.0) : 0.0;
                double dry_a = tr.area * f0 * f1;
                double dry_vol = dry_a * (tr.z2 - wl) / 3.0;
                double full_diff = tr.area * (wl - (tr.z0 + tr.z1 + tr.z2) / 3.0);
                area_sum += std::max(0.0, tr.area - dry_a);
                vol_sum += std::max(0.0, full_diff + dry_vol);
            }
        }
    };

    int n_lv = std::clamp(levels, 5, 101);
    out.points.reserve(static_cast<size_t>(n_lv));
    for (int i = 0; i < n_lv; ++i) {
        double frac = static_cast<double>(i) / static_cast<double>(n_lv - 1);
        double wl = zmin + frac * (zmax - zmin);
        double a = 0.0, v = 0.0;
        eval_flood(wl, a, v);
        out.points.push_back(StorageCurvePoint{wl, a, v});
    }
    out.max_flooded_area_m2 = out.points.back().flooded_area_m2;
    out.max_storage_m3 = out.points.back().storage_volume_m3;

    double target_v = (clean_target > 1e-6) ? clean_target : (0.35 * out.max_storage_m3);
    out.target_volume_m3 = target_v;
    if (target_v <= out.max_storage_m3 + 1e-6) {
        out.target_reached = true;
        // 利用已采样的水位-库容曲线直接定位紧缩区间再二分，既提速又提升收敛精度
        double lo = zmin, hi = zmax;
        for (size_t i = 1; i < out.points.size(); ++i) {
            if (out.points[i].storage_volume_m3 >= target_v) {
                lo = out.points[i - 1].elevation;
                hi = out.points[i].elevation;
                break;
            }
        }
        for (int it = 0; it < 28 && (hi - lo) > 1e-9 * std::max(1.0, std::abs(hi)); ++it) {
            double mid = 0.5 * (lo + hi);
            double a = 0.0, v = 0.0;
            eval_flood(mid, a, v);
            if (v >= target_v) hi = mid;
            else lo = mid;
        }
        out.target_water_level = 0.5 * (lo + hi);
    } else {
        out.target_reached = false;
        out.target_water_level = zmax;
    }

    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(2)
        << "调蓄池库容-面积曲线（高程 " << zmin << "~" << zmax << " m）：最大库容 "
        << std::setprecision(1) << out.max_storage_m3 << " m³（淹没面 "
        << out.max_flooded_area_m2 << " m²）；目标库容 " << out.target_volume_m3
        << " m³ 对应设计水位 " << std::setprecision(3) << out.target_water_level << " m";
    out.summary = oss.str();
    return out;
}

BuildingPadResult compute_building_pad_grading(
    const TINEarthworkCalculator& calc,
    const std::vector<XY>& pad_ring,
    const BuildingPadParams& params) {

    auto t0 = std::chrono::steady_clock::now();
    if (!calc.has_tin()) {
        throw std::runtime_error("请先构建 TIN 三角网再执行建筑场坪放坡设计");
    }
    if (pad_ring.size() < 3) {
        throw std::runtime_error("建筑场坪多边形至少需要 3 个顶点");
    }
    for (const auto& p : pad_ring) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) {
            throw std::runtime_error("建筑场坪多边形包含无效非有限坐标");
        }
    }
    std::vector<XY> norm_pad = normalize_ring(pad_ring);
    if (norm_pad.size() < 3) {
        throw std::runtime_error("建筑场坪多边形至少需要 3 个不重复顶点");
    }
    double s_area = signed_area(norm_pad);
    if (!std::isfinite(s_area) || std::abs(s_area) <= 1e-9) {
        throw std::runtime_error("建筑场坪多边形面积无效（顶点可能共线或重合）");
    }
    if (ring_self_intersects(norm_pad)) {
        throw std::runtime_error("建筑场坪多边形自相交，请修正后再计算");
    }
    const double ccw_sign = 1.0; // normalize_ring 已保证逆时针方向
    calc.prepare_surface_index();

    BuildingPadResult out;
    out.pad_ring = norm_pad;
    out.pad_area_m2 = std::abs(s_area);

    double xmin = std::numeric_limits<double>::max();
    double ymin = std::numeric_limits<double>::max();
    double xmax = std::numeric_limits<double>::lowest();
    double ymax = std::numeric_limits<double>::lowest();
    for (const auto& p : norm_pad) {
        xmin = std::min(xmin, p.x); xmax = std::max(xmax, p.x);
        ymin = std::min(ymin, p.y); ymax = std::max(ymax, p.y);
    }

    const int n_grid = 28;
    double dx = (xmax - xmin) / static_cast<double>(n_grid);
    double dy = (ymax - ymin) / static_cast<double>(n_grid);
    if (!std::isfinite(dx) || !std::isfinite(dy) || dx <= 0.0 || dy <= 0.0) {
        throw std::runtime_error("建筑场坪多边形尺寸退化，无法采样高程");
    }
    double cell_a = dx * dy;

    struct PadCell { double gz; };
    std::vector<PadCell> cells;
    cells.reserve(static_cast<size_t>(n_grid * n_grid));

    double gz_min = std::numeric_limits<double>::max();
    double gz_max = std::numeric_limits<double>::lowest();
    for (int r = 0; r < n_grid; ++r) {
        double y = ymin + (r + 0.5) * dy;
        for (int c = 0; c < n_grid; ++c) {
            double x = xmin + (c + 0.5) * dx;
            if (!point_in_ring(XY{x, y}, norm_pad)) continue;
            auto [nat, des, ext] = calc.sample_surface(x, y, true);
            (void)des;
            (void)ext;
            if (!std::isfinite(nat)) continue;
            cells.push_back(PadCell{nat});
            gz_min = std::min(gz_min, nat);
            gz_max = std::max(gz_max, nat);
        }
    }
    if (cells.empty()) {
        throw std::runtime_error("场坪内部无法采样到有效原地面高程");
    }
    double cell_scale = out.pad_area_m2 / std::max(1e-12, static_cast<double>(cells.size()) * cell_a);
    double eff_cell_a = cell_a * cell_scale;

    struct EdgeSample {
        double mx, my, nx, ny, seg_len, gz;
    };
    std::vector<EdgeSample> edges;
    edges.reserve(norm_pad.size() * 8);
    for (size_t i = 0; i < norm_pad.size(); ++i) {
        XY p0 = norm_pad[i];
        XY p1 = norm_pad[(i + 1) % norm_pad.size()];
        double ex = p1.x - p0.x, ey = p1.y - p0.y;
        double elen = std::hypot(ex, ey);
        if (!std::isfinite(elen) || elen < 1e-6) continue;
        // CCW 多边形的外法向为 (+ey, -ex) / elen
        double nx = ccw_sign * (ey / elen);
        double ny = ccw_sign * (-ex / elen);
        int sub = safe_clamp_ceil_int(elen / 2.5, 2, 24);
        double slen = elen / static_cast<double>(sub);
        for (int s = 0; s < sub; ++s) {
            double f = (static_cast<double>(s) + 0.5) / static_cast<double>(sub);
            double mx = p0.x + ex * f;
            double my = p0.y + ey * f;
            auto [nat, des, ext] = calc.sample_surface(mx, my, true);
            (void)des; (void)ext;
            if (std::isfinite(nat)) {
                edges.push_back(EdgeSample{mx, my, nx, ny, slen, nat});
            }
        }
    }

    double m_cut = std::max(0.1, finite_or(params.cut_slope_ratio, 1.0));
    double m_fill = std::max(0.1, finite_or(params.fill_slope_ratio, 1.5));

    auto eval_ffe = [&](double ffe, double& pad_c, double& pad_f, double& slp_c, double& slp_f) {
        pad_c = pad_f = slp_c = slp_f = 0.0;
        for (const auto& cell : cells) {
            double dz = cell.gz - ffe;
            if (dz > 0.0) pad_c += dz * eff_cell_a;
            else pad_f += (-dz) * eff_cell_a;
        }
        for (const auto& ed : edges) {
            double dz = ed.gz - ffe;
            double m = (dz >= 0.0) ? m_cut : m_fill;
            double w = std::abs(dz) * m;
            // 沿外法向在坡脚中点处采样校核平均高差
            auto [gz_out, d2, ext2] = calc.sample_surface(ed.mx + ed.nx * w * 0.5, ed.my + ed.ny * w * 0.5, true);
            (void)d2; (void)ext2;
            double h_eff = std::isfinite(gz_out) ? (0.5 * (std::abs(dz) + std::abs(gz_out - ffe))) : std::abs(dz);
            double vol = 0.5 * h_eff * w * ed.seg_len;
            if (dz >= 0.0) slp_c += vol;
            else slp_f += vol;
        }
    };

    double chosen_ffe = finite_or(params.ffe_elevation, 0.5 * (gz_min + gz_max));
    if (params.auto_balance_ffe) {
        auto eval_net = [&](double ffe) -> double {
            double pc = 0.0, pf = 0.0, sc = 0.0, sf = 0.0;
            eval_ffe(ffe, pc, pf, sc, sf);
            return (pc + sc) - (pf + sf);
        };
        double span_z = std::max(4.0, gz_max - gz_min);
        double lo = gz_min - span_z, hi = gz_max + span_z;
        for (int exp_it = 0; exp_it < 8 && eval_net(lo) < 0.0; ++exp_it) {
            span_z *= 2.0;
            lo -= span_z;
        }
        span_z = std::max(4.0, gz_max - gz_min);
        for (int exp_it = 0; exp_it < 8 && eval_net(hi) > 0.0; ++exp_it) {
            span_z *= 2.0;
            hi += span_z;
        }
        for (int it = 0; it < 32 && (hi - lo) > 1e-6; ++it) {
            double mid = 0.5 * (lo + hi);
            double net = eval_net(mid);
            if (!std::isfinite(net)) break;
            if (net > 0.0) lo = mid;
            else hi = mid;
        }
        chosen_ffe = 0.5 * (lo + hi);
    }

    eval_ffe(chosen_ffe, out.pad_cut_m3, out.pad_fill_m3, out.slope_cut_m3, out.slope_fill_m3);
    out.ffe_elevation = chosen_ffe;
    out.total_cut_m3 = out.pad_cut_m3 + out.slope_cut_m3;
    out.total_fill_m3 = out.pad_fill_m3 + out.slope_fill_m3;
    out.net_volume_m3 = out.total_cut_m3 - out.total_fill_m3;

    // 构建外放坡坡脚环线 daylight_ring
    out.daylight_ring.reserve(edges.size());
    for (const auto& ed : edges) {
        double dz = ed.gz - chosen_ffe;
        double m = (dz >= 0.0) ? m_cut : m_fill;
        double w = std::abs(dz) * m;
        out.daylight_ring.push_back(XY{ed.mx + ed.nx * w, ed.my + ed.ny * w});
    }
    out.disturbed_area_m2 = std::max(out.pad_area_m2, std::abs(signed_area(out.daylight_ring)));

    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(2)
        << "建筑场坪放坡设计（FFE=" << std::setprecision(3) << out.ffe_elevation
        << " m，场坪 " << std::setprecision(1) << out.pad_area_m2 << " m² / 扰动 "
        << out.disturbed_area_m2 << " m²）：总挖方 " << out.total_cut_m3
        << " m³（坡面 " << out.slope_cut_m3 << "），总填方 " << out.total_fill_m3
        << " m³（坡面 " << out.slope_fill_m3 << "），净余缺 " << out.net_volume_m3 << " m³";
    out.summary = oss.str();
    return out;
}

HelmertTransformResult fit_helmert_4param(const std::vector<HelmertControlPair>& pairs) {
    if (pairs.size() < 2) {
        throw std::runtime_error("Helmert 四参数拟合至少需要 2 组同名控制点");
    }

    HelmertTransformResult out;
    const double n = static_cast<double>(pairs.size());
    double msx = 0.0, msy = 0.0, mdx = 0.0, mdy = 0.0;
    for (const auto& cp : pairs) {
        if (!std::isfinite(cp.src_x) || !std::isfinite(cp.src_y) ||
            !std::isfinite(cp.dst_x) || !std::isfinite(cp.dst_y)) {
            throw std::runtime_error("Helmert 控制点包含无效非有限坐标 (NaN/Inf)");
        }
        msx += cp.src_x; msy += cp.src_y;
        mdx += cp.dst_x; mdy += cp.dst_y;
    }
    msx /= n; msy /= n;
    mdx /= n; mdy /= n;

    double num_a = 0.0, num_b = 0.0, den = 0.0;
    for (const auto& cp : pairs) {
        double xs = cp.src_x - msx;
        double ys = cp.src_y - msy;
        double xd = cp.dst_x - mdx;
        double yd = cp.dst_y - mdy;
        num_a += xs * xd + ys * yd;
        num_b += xs * yd - ys * xd;
        den += xs * xs + ys * ys;
    }
    if (!std::isfinite(den) || den <= 1e-12) {
        throw std::runtime_error("Helmert 控制点重合或基线过短，无法拟合四参数");
    }

    out.a = num_a / den;
    out.b = num_b / den;
    out.dx = mdx - (out.a * msx - out.b * msy);
    out.dy = mdy - (out.b * msx + out.a * msy);
    out.scale = std::hypot(out.a, out.b);
    out.scale_ppm = (out.scale - 1.0) * 1e6;
    out.rotation_deg = std::atan2(out.b, out.a) * (180.0 / kPi);

    double sq_sum = 0.0;
    out.res_x.reserve(pairs.size());
    out.res_y.reserve(pairs.size());
    for (const auto& cp : pairs) {
        double px = out.dx + out.a * cp.src_x - out.b * cp.src_y;
        double py = out.dy + out.b * cp.src_x + out.a * cp.src_y;
        double rx = cp.dst_x - px;
        double ry = cp.dst_y - py;
        out.res_x.push_back(rx);
        out.res_y.push_back(ry);
        double rr = std::hypot(rx, ry);
        out.max_residual = std::max(out.max_residual, rr);
        sq_sum += rx * rx + ry * ry;
    }
    out.rmse = std::sqrt(std::max(0.0, sq_sum / n));
    out.valid = std::isfinite(out.scale) && std::isfinite(out.dx) && std::isfinite(out.dy) && out.scale > 1e-6;

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(4)
        << "Helmert 四参数配准（" << pairs.size() << " 控制点）：ΔX="
        << std::setprecision(3) << out.dx << " m, ΔY=" << out.dy
        << " m, 旋转=" << std::setprecision(4) << out.rotation_deg
        << "°, 尺度=" << std::setprecision(2) << out.scale_ppm
        << " ppm, RMSE=" << std::setprecision(4) << out.rmse << " m";
    out.summary = oss.str();
    return out;
}

XY apply_helmert_point(const HelmertTransformResult& tf, const XY& pt) {
    return XY{
        tf.dx + tf.a * pt.x - tf.b * pt.y,
        tf.dy + tf.b * pt.x + tf.a * pt.y
    };
}

void apply_helmert_to_project(ProjectData& project, const HelmertTransformResult& tf) {
    if (!tf.valid) return;
    for (auto& p : project.points) {
        XY t = apply_helmert_point(tf, XY{p.x, p.y});
        p.x = t.x; p.y = t.y;
    }
    for (auto& p : project.compare_points) {
        XY t = apply_helmert_point(tf, XY{p.x, p.y});
        p.x = t.x; p.y = t.y;
    }
    for (auto& b : project.boundary) {
        b = apply_helmert_point(tf, b);
    }
    for (auto& h : project.holes) {
        for (auto& p : h) p = apply_helmert_point(tf, p);
    }
    for (auto& bl : project.breaklines) {
        for (auto& p : bl.points) {
            XY t = apply_helmert_point(tf, XY{p.x, p.y});
            p.x = t.x; p.y = t.y;
        }
    }
    if (project.settings.design_mode == DesignMode::Plane) {
        auto& dp = project.settings.design_plane;
        XY anchor = apply_helmert_point(tf, XY{dp.x0, dp.y0});
        dp.x0 = anchor.x;
        dp.y0 = anchor.y;
        double s2 = tf.a * tf.a + tf.b * tf.b;
        if (std::isfinite(s2) && s2 > 1e-18) {
            double gx = dp.slope_x;
            double gy = dp.slope_y;
            dp.slope_x = (tf.a * gx - tf.b * gy) / s2;
            dp.slope_y = (tf.b * gx + tf.a * gy) / s2;
        }
    }
}

StakeoutTableResult generate_stakeout_table(
    const CalculationResult& result,
    const std::vector<XY>& boundary,
    double grid_spacing) {

    auto t0 = std::chrono::steady_clock::now();
    StakeoutTableResult out;

    double xmin = std::numeric_limits<double>::max();
    double ymin = std::numeric_limits<double>::max();
    double xmax = std::numeric_limits<double>::lowest();
    double ymax = std::numeric_limits<double>::lowest();
    size_t valid_tris = 0;
    for (const auto& t : result.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-12) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y)) continue;
        ++valid_tris;
        xmin = std::min({xmin, t.p0.x, t.p1.x, t.p2.x});
        xmax = std::max({xmax, t.p0.x, t.p1.x, t.p2.x});
        ymin = std::min({ymin, t.p0.y, t.p1.y, t.p2.y});
        ymax = std::max({ymax, t.p0.y, t.p1.y, t.p2.y});
    }
    if (valid_tris == 0 || xmax <= xmin || ymax <= ymin) {
        out.summary = "无有效构网三角面，无法生成施工放样清单";
        return out;
    }

    TriangleSpatialIndex idx;
    idx.build(result);

    auto make_instr = [](double dz) -> std::string {
        std::ostringstream oss;
        oss << std::fixed << std::setprecision(2);
        if (dz > 0.02) oss << "下挖 " << dz << " m";
        else if (dz < -0.02) oss << "回填 " << (-dz) << " m";
        else oss << "零填挖标高";
        return oss.str();
    };

    const std::vector<XY>& bnd = boundary.empty() ? result.boundary_points : boundary;
    out.points.reserve(bnd.size() + 260);
    for (size_t i = 0; i < bnd.size(); ++i) {
        if (!std::isfinite(bnd[i].x) || !std::isfinite(bnd[i].y)) continue;
        if (auto hit = idx.locate(bnd[i].x, bnd[i].y)) {
            if (!std::isfinite(hit->nat_z) || !std::isfinite(hit->des_z)) continue;
            double dz = hit->nat_z - hit->des_z;
            out.points.push_back(StakeoutPoint{
                "BND_" + std::to_string(i + 1), "红线拐点",
                bnd[i].x, bnd[i].y, hit->nat_z, hit->des_z, dz, make_instr(dz)
            });
            ++out.boundary_count;
        }
    }

    // 零填挖边界中点采样（局部原点锚定去重，控制密度 <= 60 点）
    std::set<std::pair<long long, long long>> zl_seen;
    for (const auto& tri : result.triangles) {
        if (tri.is_boundary || tri.zero_segments.empty()) continue;
        for (const auto& seg : tri.zero_segments) {
            double mx = 0.5 * (seg.first.x + seg.second.x);
            double my = 0.5 * (seg.first.y + seg.second.y);
            if (!std::isfinite(mx) || !std::isfinite(my)) continue;
            std::pair<long long, long long> key{
                static_cast<long long>(std::llround(std::clamp((mx - xmin) * 0.2, -4.5e18, 4.5e18))),
                static_cast<long long>(std::llround(std::clamp((my - ymin) * 0.2, -4.5e18, 4.5e18)))
            };
            if (!zl_seen.insert(key).second) continue;
            if (auto hit = idx.locate(mx, my)) {
                if (!std::isfinite(hit->nat_z) || !std::isfinite(hit->des_z)) continue;
                double dz = hit->nat_z - hit->des_z;
                ++out.zero_line_count;
                out.points.push_back(StakeoutPoint{
                    "ZL_" + std::to_string(out.zero_line_count), "零填挖分界",
                    mx, my, hit->nat_z, hit->des_z, dz, make_instr(dz)
                });
                if (out.zero_line_count >= 60) break;
            }
        }
        if (out.zero_line_count >= 60) break;
    }

    double clean_spacing = std::max(0.5, finite_or(grid_spacing, 20.0));
    double step = std::max({clean_spacing, std::max(xmax - xmin, ymax - ymin) / 14.0, 1e-3});
    int ny_max = safe_clamp_ceil_int((ymax - ymin) / step, 1, 100);
    int nx_max = safe_clamp_ceil_int((xmax - xmin) / step, 1, 100);
    for (int iy = 0; iy < ny_max; ++iy) {
        double y = ymin + (static_cast<double>(iy) + 0.5) * step;
        if (y > ymax - step * 0.25) break;
        for (int ix = 0; ix < nx_max; ++ix) {
            double x = xmin + (static_cast<double>(ix) + 0.5) * step;
            if (x > xmax - step * 0.25) break;
            if (auto hit = idx.locate(x, y)) {
                if (!std::isfinite(hit->nat_z) || !std::isfinite(hit->des_z)) continue;
                double dz = hit->nat_z - hit->des_z;
                ++out.grid_count;
                out.points.push_back(StakeoutPoint{
                    "STK_" + std::to_string(out.grid_count), "场内网格控制",
                    x, y, hit->nat_z, hit->des_z, dz, make_instr(dz)
                });
            }
        }
    }

    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(2)
        << "施工放样清单（共 " << out.points.size() << " 桩点）：红线拐点 "
        << out.boundary_count << " 处，零填挖交界 " << out.zero_line_count
        << " 处，网格控制桩 " << out.grid_count << " 处";
    out.summary = oss.str();
    return out;
}

PipeTrenchResult compute_pipe_trench(
    const TINEarthworkCalculator& calc,
    const std::vector<XY>& alignment,
    const PipeTrenchParams& params) {
    auto t0 = std::chrono::steady_clock::now();
    PipeTrenchResult out;
    out.min_cover_m = 1e9;
    out.cover_ok = true;

    if (!calc.has_tin() || calc.points().size() < 3) {
        out.summary = "请先导入地形测点并构建 TIN 曲面，再计算市政管沟土方";
        out.min_cover_m = 0.0;
        return out;
    }

    std::vector<XY> line;
    line.reserve(alignment.size());
    for (const auto& pt : alignment) {
        if (std::isfinite(pt.x) && std::isfinite(pt.y)) line.push_back(pt);
    }
    if (line.size() < 2) {
        double xmin = std::numeric_limits<double>::max();
        double xmax = std::numeric_limits<double>::lowest();
        double ymin = std::numeric_limits<double>::max();
        double ymax = std::numeric_limits<double>::lowest();
        for (const auto& pt : calc.points()) {
            if (!std::isfinite(pt.x) || !std::isfinite(pt.y)) continue;
            xmin = std::min(xmin, pt.x);
            xmax = std::max(xmax, pt.x);
            ymin = std::min(ymin, pt.y);
            ymax = std::max(ymax, pt.y);
        }
        if (xmax < xmin || ymax < ymin) {
            out.summary = "无有效地形坐标，无法计算市政管沟土方";
            out.min_cover_m = 0.0;
            return out;
        }
        double ym = 0.5 * (ymin + ymax);
        double dx = std::max(1.0, xmax - xmin);
        line = {{xmin + 0.2 * dx, ym}, {xmin + 0.8 * dx, ym}};
    }
    out.alignment = line;

    const double step = clamp_finite(params.sample_step_m, 1.0, 50.0, 5.0);
    const double d = std::max(0.1, finite_or(params.pipe_diameter_m, 0.6));
    const double work_w = std::max(0.1, finite_or(params.work_width_each_side_m, 0.4));
    const double bedding = std::max(0.0, finite_or(params.bedding_thickness_m, 0.2));
    const double side_slope = std::max(0.0, finite_or(params.side_slope_ratio, 0.5));
    const double shoring_thresh = std::max(0.0, finite_or(params.shoring_depth_threshold_m, 3.0));
    const double min_cover_req = std::max(0.0, finite_or(params.min_cover_m, 1.0));
    const double pipe_slope_pct = finite_or(params.pipe_slope_pct, 0.5);
    const double bw = d + 2.0 * work_w;
    const double pipe_area = kPi * 0.25 * d * d;

    double total_poly_len = 0.0;
    for (size_t i = 0; i + 1 < line.size(); ++i) {
        double sl = std::hypot(line[i + 1].x - line[i].x, line[i + 1].y - line[i].y);
        if (std::isfinite(sl) && sl > 1e-9) total_poly_len += sl;
    }
    if (!std::isfinite(total_poly_len) || total_poly_len <= 1e-9) {
        out.summary = "管线平面中心线过短，无法计算管沟土方";
        out.min_cover_m = 0.0;
        return out;
    }
    const double eff_step = std::max(step, total_poly_len / 50000.0);
    calc.prepare_surface_index();

    struct RawPt {
        double chainage = 0.0;
        double x = 0.0;
        double y = 0.0;
    };
    std::vector<RawPt> raw_samples;
    raw_samples.reserve(static_cast<size_t>(safe_clamp_ceil_int(total_poly_len / eff_step, 2, 50000)) + line.size());
    double cum_s = 0.0;
    raw_samples.push_back({0.0, line.front().x, line.front().y});
    for (size_t i = 0; i + 1 < line.size(); ++i) {
        double dx = line[i + 1].x - line[i].x;
        double dy = line[i + 1].y - line[i].y;
        double seg_len = std::hypot(dx, dy);
        if (!std::isfinite(seg_len) || seg_len <= 1e-9) continue;
        int nsub = safe_clamp_ceil_int(seg_len / eff_step, 1, 20000);
        for (int k = 1; k <= nsub; ++k) {
            double u = static_cast<double>(k) / static_cast<double>(nsub);
            raw_samples.push_back({cum_s + u * seg_len, line[i].x + u * dx, line[i].y + u * dy});
        }
        cum_s += seg_len;
    }
    out.total_length_m = cum_s;
    if (raw_samples.size() < 2 || cum_s <= 1e-9) {
        out.summary = "管线平面中心线过短，无法计算管沟土方";
        out.min_cover_m = 0.0;
        return out;
    }

    double fallback_z = 0.0;
    {
        double z_acc = 0.0;
        size_t z_n = 0;
        for (const auto& pt : calc.points()) {
            if (std::isfinite(pt.z)) { z_acc += pt.z; ++z_n; }
        }
        if (z_n > 0) fallback_z = z_acc / static_cast<double>(z_n);
    }
    double first_nat_z = finite_or(
        std::get<0>(calc.sample_surface(raw_samples.front().x, raw_samples.front().y, true)),
        fallback_z);
    double start_inv = params.auto_invert_from_cover
                           ? (first_nat_z - min_cover_req - d)
                           : finite_or(params.start_invert_z, first_nat_z - min_cover_req - d);

    out.stations.reserve(raw_samples.size());
    double depth_sum = 0.0;
    double prev_nat_z = first_nat_z;
    for (const auto& rs : raw_samples) {
        PipeTrenchStation st;
        st.chainage = rs.chainage;
        st.x = rs.x;
        st.y = rs.y;
        double sampled_z = std::get<0>(calc.sample_surface(rs.x, rs.y, true));
        st.natural_z = std::isfinite(sampled_z) ? sampled_z : prev_nat_z;
        prev_nat_z = st.natural_z;
        st.invert_z = start_inv - rs.chainage * (pipe_slope_pct / 100.0);
        st.trench_bottom_z = st.invert_z - bedding;
        st.depth_m = std::max(0.0, st.natural_z - st.trench_bottom_z);
        st.cover_m = st.natural_z - (st.invert_z + d);
        st.shored = (st.depth_m > shoring_thresh);
        st.bottom_width_m = bw;
        st.top_width_m = st.shored ? bw : (bw + 2.0 * side_slope * st.depth_m);
        st.excavation_area_m2 = 0.5 * (st.bottom_width_m + st.top_width_m) * st.depth_m;
        double bed_area = bw * std::min(bedding, st.depth_m);
        double eff_pipe_area = (st.depth_m >= bedding + d) ? pipe_area : 0.0;
        st.backfill_area_m2 = std::max(0.0, st.excavation_area_m2 - bed_area - eff_pipe_area);

        out.max_depth_m = std::max(out.max_depth_m, st.depth_m);
        out.min_cover_m = std::min(out.min_cover_m, st.cover_m);
        if (st.cover_m + 1e-6 < min_cover_req) out.cover_ok = false;
        depth_sum += st.depth_m;
        out.stations.push_back(st);
    }
    if (!out.stations.empty()) {
        out.avg_depth_m = depth_sum / static_cast<double>(out.stations.size());
    }

    for (size_t i = 1; i < out.stations.size(); ++i) {
        const auto& a = out.stations[i - 1];
        const auto& b = out.stations[i];
        double ds = b.chainage - a.chainage;
        if (ds <= 1e-9) continue;
        out.excavation_m3 += 0.5 * (a.excavation_area_m2 + b.excavation_area_m2) * ds;
        out.backfill_m3 += 0.5 * (a.backfill_area_m2 + b.backfill_area_m2) * ds;
        double bed_a = bw * std::min(bedding, a.depth_m);
        double bed_b = bw * std::min(bedding, b.depth_m);
        out.bedding_m3 += 0.5 * (bed_a + bed_b) * ds;
        double pa = (a.depth_m >= bedding + d) ? pipe_area : 0.0;
        double pb = (b.depth_m >= bedding + d) ? pipe_area : 0.0;
        out.pipe_displacement_m3 += 0.5 * (pa + pb) * ds;
        if (a.shored || b.shored) {
            out.shoring_area_m2 += 2.0 * 0.5 * (a.depth_m + b.depth_m) * ds;
        }
    }
    out.spoil_m3 = std::max(0.0, out.excavation_m3 - out.backfill_m3);

    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(2)
        << "市政管沟（长 " << out.total_length_m << "m, DN"
        << static_cast<long long>(std::llround(std::min(d, 1e9) * 1000.0))
        << "）：开挖 " << out.excavation_m3 << " m³，回填 " << out.backfill_m3
        << " m³，弃土 " << out.spoil_m3 << " m³，双侧支护 " << out.shoring_area_m2
        << " m²（最大挖深 " << out.max_depth_m << " m，最小覆土 " << out.min_cover_m << " m）";
    out.summary = oss.str();
    return out;
}

ProgressAuditResult compute_progress_audit(
    const TINEarthworkCalculator& orig_calc,
    const CalculationResult& orig_res,
    const std::vector<SurveyPoint>& stage_pts,
    const ProgressAuditParams& params) {
    auto t0 = std::chrono::steady_clock::now();
    ProgressAuditResult out;

    if (orig_res.triangles.empty() || stage_pts.size() < 3) {
        out.summary = "缺少原期计算三角网或后期收方测点，无法执行两期进度结算审计";
        return out;
    }

    std::vector<SurveyPoint> clean_stage;
    clean_stage.reserve(stage_pts.size());
    for (const auto& sp : stage_pts) {
        if (std::isfinite(sp.x) && std::isfinite(sp.y) && std::isfinite(sp.z)) {
            clean_stage.push_back(sp);
        }
    }
    if (clean_stage.size() < 3) {
        out.summary = "后期收方有效测点不足 3 个，无法执行两期进度结算审计";
        return out;
    }

    TINEarthworkCalculator stage_calc(0.0);
    stage_calc.set_num_threads(orig_calc.num_threads());
    CalculationResult stage_res;
    try {
        stage_calc.add_points(clean_stage);
        stage_calc.build_tin();
        stage_res = stage_calc.calculate_volumes();
    } catch (const std::exception& e) {
        out.summary = std::string("后期收方测点构网失败，无法执行两期进度结算审计：") + e.what();
        return out;
    }
    if (stage_res.triangles.empty()) {
        out.summary = "后期收方测点无法构成有效 TIN，无法执行两期进度结算审计";
        return out;
    }
    stage_calc.prepare_surface_index();

    TriangleSpatialIndex stage_idx;
    stage_idx.build(stage_res);

    constexpr double kWeights[4][3] = {
        {0.5, 0.25, 0.25},
        {0.25, 0.5, 0.25},
        {0.25, 0.25, 0.5},
        {1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0}
    };

    for (const auto& tri : orig_res.triangles) {
        if (tri.is_boundary || !std::isfinite(tri.area) || tri.area <= 1e-12) continue;
        double w_area = tri.area * 0.25;
        out.evaluated_area_m2 += tri.area;

        for (int q = 0; q < 4; ++q) {
            double w0 = kWeights[q][0];
            double w1 = kWeights[q][1];
            double w2 = kWeights[q][2];

            double qx = w0 * tri.p0.x + w1 * tri.p1.x + w2 * tri.p2.x;
            double qy = w0 * tri.p0.y + w1 * tri.p1.y + w2 * tri.p2.y;
            double z_orig = w0 * tri.p0.z + w1 * tri.p1.z + w2 * tri.p2.z;
            double z_des = w0 * tri.p0.design_z + w1 * tri.p1.design_z + w2 * tri.p2.design_z;
            if (!std::isfinite(qx) || !std::isfinite(qy) || !std::isfinite(z_orig) || !std::isfinite(z_des)) {
                continue;
            }

            double z_curr = z_orig;
            if (auto hit = stage_idx.locate(qx, qy); hit && std::isfinite(hit->nat_z)) {
                z_curr = hit->nat_z;
            } else {
                // sample_surface 第三返回值表示 extrapolated（非 valid），只要高程有限均应采纳
                auto [nz, dz, ext] = stage_calc.sample_surface(qx, qy, true);
                (void)dz;
                (void)ext;
                if (std::isfinite(nz)) z_curr = nz;
            }
            if (!std::isfinite(z_curr)) z_curr = z_orig;

            if (z_orig >= z_des) {
                double plan_c = z_orig - z_des;
                out.planned_cut_m3 += plan_c * w_area;
                if (z_curr <= z_orig) {
                    double done_c = z_orig - z_curr;
                    out.done_cut_m3 += done_c * w_area;
                    if (z_curr < z_des) {
                        out.over_cut_m3 += (z_des - z_curr) * w_area;
                    } else {
                        out.remaining_cut_m3 += (z_curr - z_des) * w_area;
                    }
                } else {
                    out.over_fill_m3 += (z_curr - z_orig) * w_area;
                    out.remaining_cut_m3 += plan_c * w_area;
                }
            } else {
                double plan_f = z_des - z_orig;
                out.planned_fill_m3 += plan_f * w_area;
                if (z_curr >= z_orig) {
                    double done_f = z_curr - z_orig;
                    out.done_fill_m3 += done_f * w_area;
                    if (z_curr > z_des) {
                        out.over_fill_m3 += (z_curr - z_des) * w_area;
                    } else {
                        out.remaining_fill_m3 += (z_des - z_curr) * w_area;
                    }
                } else {
                    out.over_cut_m3 += (z_orig - z_curr) * w_area;
                    out.remaining_fill_m3 += plan_f * w_area;
                }
            }
        }
    }

    out.payable_cut_m3 = std::max(0.0, out.done_cut_m3 - out.over_cut_m3);
    out.payable_fill_m3 = std::max(0.0, out.done_fill_m3 - out.over_fill_m3);
    out.cut_completion_pct = out.planned_cut_m3 > 1e-6
                                 ? std::min(100.0, out.payable_cut_m3 / out.planned_cut_m3 * 100.0)
                                 : 100.0;
    out.fill_completion_pct = out.planned_fill_m3 > 1e-6
                                  ? std::min(100.0, out.payable_fill_m3 / out.planned_fill_m3 * 100.0)
                                  : 100.0;
    double plan_sum = out.planned_cut_m3 + out.planned_fill_m3;
    out.overall_completion_pct = plan_sum > 1e-6
                                     ? std::min(100.0, (out.payable_cut_m3 + out.payable_fill_m3) / plan_sum * 100.0)
                                     : 100.0;
    out.stage_payable_cost = out.payable_cut_m3 * std::max(0.0, finite_or(params.cut_unit_price, 28.0)) +
                             out.payable_fill_m3 * std::max(0.0, finite_or(params.fill_unit_price, 22.0));

    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "两期进度结算审计：总体完工率 " << out.overall_completion_pct
        << "%，应结算挖方 " << out.payable_cut_m3 << " m³ / 填方 " << out.payable_fill_m3
        << " m³（核减超挖 " << out.over_cut_m3 << " m³ / 超填 " << out.over_fill_m3
        << " m³），阶段应付工程款 ¥" << out.stage_payable_cost;
    out.summary = oss.str();
    return out;
}

StockpileResult compute_stockpile_volume(
    const TINEarthworkCalculator& calc,
    const std::vector<XY>& toe_polygon,
    const StockpileParams& params) {
    auto t0 = std::chrono::steady_clock::now();
    StockpileResult out;

    if (calc.points().size() < 3) {
        out.summary = "请先导入地形/料堆测点并构建 TIN，再执行料堆体体积测算";
        return out;
    }

    std::unique_ptr<TINEarthworkCalculator> fallback_calc;
    const TINEarthworkCalculator* active_calc = &calc;
    if (!calc.has_tin() || calc.triangles().empty()) {
        fallback_calc = std::make_unique<TINEarthworkCalculator>(0.0);
        fallback_calc->set_num_threads(calc.num_threads());
        try {
            fallback_calc->add_points(calc.points());
            fallback_calc->run_full_calculation();
        } catch (const std::exception& e) {
            out.summary = std::string("料堆测点构网失败，无法执行料堆体体积测算：") + e.what();
            return out;
        }
        active_calc = fallback_calc.get();
    }
    active_calc->prepare_surface_index();

    double xmin = std::numeric_limits<double>::max();
    double xmax = std::numeric_limits<double>::lowest();
    double ymin = std::numeric_limits<double>::max();
    double ymax = std::numeric_limits<double>::lowest();
    for (const auto& pt : active_calc->points()) {
        if (!std::isfinite(pt.x) || !std::isfinite(pt.y)) continue;
        xmin = std::min(xmin, pt.x);
        xmax = std::max(xmax, pt.x);
        ymin = std::min(ymin, pt.y);
        ymax = std::max(ymax, pt.y);
    }
    if (xmax < xmin || ymax < ymin) {
        out.summary = "无有效地形测点坐标，无法执行料堆体体积测算";
        return out;
    }

    std::vector<XY> ring = normalize_ring(toe_polygon);
    if (!toe_polygon.empty() &&
        (ring.size() < 3 || std::abs(signed_area(ring)) <= 1e-9 || ring_self_intersects(ring))) {
        out.summary = "料堆坡脚多边形退化或自相交，无法执行料堆体体积测算";
        return out;
    }
    if (ring.size() < 3) {
        double cx = 0.5 * (xmin + xmax);
        double cy = 0.5 * (ymin + ymax);
        double r = 0.32 * std::max(5.0, std::min(xmax - xmin, ymax - ymin));
        ring.clear();
        ring.reserve(8);
        for (int i = 0; i < 8; ++i) {
            double ang = 2.0 * kPi * static_cast<double>(i) / 8.0;
            ring.push_back({cx + r * std::cos(ang), cy + r * std::sin(ang)});
        }
    }
    out.toe_ring = ring;

    double rxmin = std::numeric_limits<double>::max();
    double rxmax = std::numeric_limits<double>::lowest();
    double rymin = std::numeric_limits<double>::max();
    double rymax = std::numeric_limits<double>::lowest();
    double cx0 = 0.0, cy0 = 0.0;
    for (size_t i = 0; i < ring.size(); ++i) {
        const XY& a = ring[i];
        const XY& b = ring[(i + 1) % ring.size()];
        out.perimeter_m += std::hypot(b.x - a.x, b.y - a.y);
        rxmin = std::min(rxmin, a.x);
        rxmax = std::max(rxmax, a.x);
        rymin = std::min(rymin, a.y);
        rymax = std::max(rymax, a.y);
        cx0 += a.x;
        cy0 += a.y;
    }
    cx0 /= static_cast<double>(ring.size());
    cy0 /= static_cast<double>(ring.size());

    // 沿坡脚线采点并用最小二乘拟合基底平面 z = a*(x - cx0) + b*(y - cy0) + c
    double mat[3][4] = {};
    double mean_z = 0.0;
    int z_cnt = 0;
    for (const auto& pt : ring) {
        double z = std::get<0>(active_calc->sample_surface(pt.x, pt.y, true));
        if (!std::isfinite(z)) continue;
        double dx = pt.x - cx0;
        double dy = pt.y - cy0;
        mean_z += z;
        ++z_cnt;
        double row[3] = {dx, dy, 1.0};
        for (int r = 0; r < 3; ++r) {
            for (int c = 0; c < 3; ++c) mat[r][c] += row[r] * row[c];
            mat[r][3] += row[r] * z;
        }
    }
    if (z_cnt > 0) mean_z /= static_cast<double>(z_cnt);

    double pa = 0.0, pb = 0.0, pc = mean_z;
    bool solved = (z_cnt >= 3);
    for (int col = 0; col < 3 && solved; ++col) {
        int piv = col;
        for (int r = col + 1; r < 3; ++r) {
            if (std::abs(mat[r][col]) > std::abs(mat[piv][col])) piv = r;
        }
        if (std::abs(mat[piv][col]) < 1e-12) {
            solved = false;
            break;
        }
        if (piv != col) {
            for (int j = col; j < 4; ++j) std::swap(mat[col][j], mat[piv][j]);
        }
        double inv = 1.0 / mat[col][col];
        for (int j = col; j < 4; ++j) mat[col][j] *= inv;
        for (int r = 0; r < 3; ++r) {
            if (r == col) continue;
            double f = mat[r][col];
            for (int j = col; j < 4; ++j) mat[r][j] -= f * mat[col][j];
        }
    }
    if (solved && std::isfinite(mat[0][3]) && std::isfinite(mat[1][3]) && std::isfinite(mat[2][3])) {
        pa = mat[0][3];
        pb = mat[1][3];
        pc = mat[2][3];
    }
    out.base_plane_a = pa;
    out.base_plane_b = pb;
    out.base_plane_c = pc;
    out.base_avg_z = pc;
    out.peak_z = std::numeric_limits<double>::lowest();
    bool has_peak = false;

    std::vector<double> z_nat;
    std::vector<double> h_vals;
    for (const auto& tri : active_calc->triangles()) {
        if (tri.is_boundary || !std::isfinite(tri.area) || tri.area <= 1e-12) continue;
        if (!std::isfinite(tri.p0.x) || !std::isfinite(tri.p0.y) || !std::isfinite(tri.p0.z) ||
            !std::isfinite(tri.p1.x) || !std::isfinite(tri.p1.y) || !std::isfinite(tri.p1.z) ||
            !std::isfinite(tri.p2.x) || !std::isfinite(tri.p2.y) || !std::isfinite(tri.p2.z)) continue;
        double txmin = std::min({tri.p0.x, tri.p1.x, tri.p2.x});
        double txmax = std::max({tri.p0.x, tri.p1.x, tri.p2.x});
        double tymin = std::min({tri.p0.y, tri.p1.y, tri.p2.y});
        double tymax = std::max({tri.p0.y, tri.p1.y, tri.p2.y});
        if (txmax < rxmin || txmin > rxmax || tymax < rymin || tymin > rymax) continue;

        XY p0{tri.p0.x, tri.p0.y}, p1{tri.p1.x, tri.p1.y}, p2{tri.p2.x, tri.p2.y};
        std::vector<XY> sub = clip_ring_to_triangle(ring, p0, p1, p2);
        if (sub.size() < 3) continue;

        eval_plane_on_poly_into(sub, p0, p1, p2, tri.p0.z, tri.p1.z, tri.p2.z, z_nat);
        h_vals.resize(sub.size());
        for (size_t k = 0; k < sub.size(); ++k) {
            double z_base = pa * (sub[k].x - cx0) + pb * (sub[k].y - cy0) + pc;
            h_vals[k] = z_nat[k] - z_base;
            if (std::isfinite(z_nat[k])) {
                out.peak_z = has_peak ? std::max(out.peak_z, z_nat[k]) : z_nat[k];
                has_peak = true;
            }
            if (std::isfinite(h_vals[k])) {
                out.max_height_m = std::max(out.max_height_m, h_vals[k]);
            }
        }

        auto [sub_area, net_dummy] = polygon_integral(sub, h_vals);
        (void)net_dummy;
        if (!std::isfinite(sub_area) || sub_area <= 0.0) continue;
        out.footprint_area_m2 += sub_area;

        auto [pos_poly, pos_vals] = clip_by_sign(sub, h_vals, true);
        if (pos_poly.size() >= 3) {
            auto [a_pos, v_pos] = polygon_integral(pos_poly, pos_vals);
            (void)a_pos;
            if (std::isfinite(v_pos)) out.volume_above_m3 += std::max(0.0, v_pos);
        }
        auto [neg_poly, neg_vals] = clip_by_sign(sub, h_vals, false);
        if (neg_poly.size() >= 3) {
            auto [a_neg, v_neg] = polygon_integral(neg_poly, neg_vals);
            (void)a_neg;
            if (std::isfinite(v_neg)) out.volume_below_m3 += std::abs(v_neg);
        }

        double ux = tri.p1.x - tri.p0.x, uy = tri.p1.y - tri.p0.y, uz = tri.p1.z - tri.p0.z;
        double vx = tri.p2.x - tri.p0.x, vy = tri.p2.y - tri.p0.y, vz = tri.p2.z - tri.p0.z;
        double cx_n = uy * vz - uz * vy;
        double cy_n = uz * vx - ux * vz;
        double cz_n = ux * vy - uy * vx;
        double area3d_full = 0.5 * std::sqrt(std::max(0.0, cx_n * cx_n + cy_n * cy_n + cz_n * cz_n));
        double area2d_full = 0.5 * std::abs(ux * vy - uy * vx);
        if (area2d_full > 1e-12 && std::isfinite(area3d_full)) {
            out.surface_area_3d_m2 += area3d_full * (sub_area / area2d_full);
        }
    }

    if (!has_peak) out.peak_z = out.base_avg_z;
    out.mean_height_m = out.footprint_area_m2 > 1e-6 ? (out.volume_above_m3 / out.footprint_area_m2) : 0.0;
    out.mass_ton = out.volume_above_m3 * std::max(0.0, finite_or(params.bulk_density_t_m3, 1.65));
    out.estimated_value = out.mass_ton * std::max(0.0, finite_or(params.unit_price_per_ton, 65.0));

    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(2)
        << params.material_name << "堆体测算：净堆体积 " << out.volume_above_m3
        << " m³（基底面积 " << out.footprint_area_m2 << " m²，最大堆高 " << out.max_height_m
        << " m），折合质量 " << out.mass_ton << " t，估值 ¥" << out.estimated_value;
    out.summary = oss.str();
    return out;
}

LineOfSightResult compute_line_of_sight(
    const TINEarthworkCalculator& calc,
    const XY& observer,
    const XY& target,
    double obs_h,
    double tgt_h,
    int samples) {
    LineOfSightResult out;
    if (!std::isfinite(observer.x) || !std::isfinite(observer.y) ||
        !std::isfinite(target.x) || !std::isfinite(target.y)) {
        out.visible = false;
        out.summary = "观测点或目标点坐标无效，无法分析视线通视";
        return out;
    }
    out.distance_m = std::hypot(target.x - observer.x, target.y - observer.y);
    out.min_clearance_m = 1e9;
    if (!calc.has_tin() || calc.points().size() < 3 || !std::isfinite(out.distance_m) || out.distance_m <= 1e-6) {
        out.min_clearance_m = 0.0;
        out.summary = "无有效地形 TIN 或观测两点重合，无法分析视线通视";
        return out;
    }

    calc.prepare_surface_index();
    double obs_gz = std::get<0>(calc.sample_surface(observer.x, observer.y, true));
    double tgt_gz = std::get<0>(calc.sample_surface(target.x, target.y, true));
    if (!std::isfinite(obs_gz) || !std::isfinite(tgt_gz)) {
        out.visible = false;
        out.min_clearance_m = 0.0;
        out.summary = "观测点或目标点高程采样无效，无法分析视线通视";
        return out;
    }
    double obs_z = obs_gz + finite_or(obs_h, 2.5);
    double tgt_z = tgt_gz + finite_or(tgt_h, 1.5);
    int n = std::clamp(samples, 16, 400);
    out.profile.reserve(static_cast<size_t>(n + 1));

    for (int i = 0; i <= n; ++i) {
        double u = static_cast<double>(i) / static_cast<double>(n);
        double px = observer.x + u * (target.x - observer.x);
        double py = observer.y + u * (target.y - observer.y);
        double gz = std::get<0>(calc.sample_surface(px, py, true));
        double rz = obs_z + u * (tgt_z - obs_z);
        if (!std::isfinite(gz)) gz = rz;
        bool vis = true;
        if (i > 0 && i < n) {
            double clr = rz - gz;
            if (clr < out.min_clearance_m) {
                out.min_clearance_m = clr;
                if (clr < 0.0) {
                    out.blocking_point = {px, py};
                }
            }
            if (clr < -1e-4) {
                vis = false;
                out.visible = false;
            }
        }
        out.profile.push_back(LosProfilePoint{u * out.distance_m, px, py, gz, rz, vis});
    }
    if (out.min_clearance_m > 1e8) out.min_clearance_m = 0.0;

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(2)
        << "视线通视（距 " << out.distance_m << " m）："
        << (out.visible ? "完全通视" : "受山体/堆体遮挡")
        << "（最小净空 " << out.min_clearance_m << " m）";
    out.summary = oss.str();
    return out;
}

ViewshedResult compute_viewshed_analysis(
    const TINEarthworkCalculator& calc,
    const XY& observer,
    const ViewshedParams& params) {
    auto t0 = std::chrono::steady_clock::now();
    ViewshedResult out;
    out.observer = observer;

    if (!calc.has_tin() || calc.points().size() < 3 ||
        !std::isfinite(observer.x) || !std::isfinite(observer.y)) {
        out.summary = "请先导入地形并构网，再执行 360° 视域分析";
        return out;
    }

    double xmin = std::numeric_limits<double>::max();
    double xmax = std::numeric_limits<double>::lowest();
    double ymin = std::numeric_limits<double>::max();
    double ymax = std::numeric_limits<double>::lowest();
    double z_acc = 0.0;
    size_t z_cnt = 0;
    for (const auto& pt : calc.points()) {
        if (!std::isfinite(pt.x) || !std::isfinite(pt.y)) continue;
        xmin = std::min(xmin, pt.x);
        xmax = std::max(xmax, pt.x);
        ymin = std::min(ymin, pt.y);
        ymax = std::max(ymax, pt.y);
        if (std::isfinite(pt.z)) {
            z_acc += pt.z;
            ++z_cnt;
        }
    }
    const double mean_z = (z_cnt > 0) ? (z_acc / static_cast<double>(z_cnt)) : 0.0;

    double radius = finite_or(params.max_radius_m, 0.0);
    if (radius <= 0.0) {
        double span = (xmax >= xmin && ymax >= ymin) ? std::min(xmax - xmin, ymax - ymin) : 10.0;
        radius = 0.45 * std::max(10.0, span);
    }
    out.max_radius_m = radius;

    // 直接复用 TinSurface 空间索引（零 triangles 深拷贝），大规模点云超边界采样回退至上一有效高程或均值避免 O(S*N) 扫描
    calc.prepare_surface_index();
    const bool allow_extrap = (calc.points().size() <= 8192);
    auto query_z = [&](double qx, double qy, double fallback_z) -> double {
        auto [nz, dz, ext] = calc.sample_surface(qx, qy, false);
        (void)dz;
        (void)ext;
        if (std::isfinite(nz)) return nz;
        if (allow_extrap) {
            auto [nx, dx_unused, ext2] = calc.sample_surface(qx, qy, true);
            (void)dx_unused;
            (void)ext2;
            if (std::isfinite(nx)) return nx;
        }
        return fallback_z;
    };

    const double obs_h = finite_or(params.observer_height_m, 2.5);
    const double tgt_h = finite_or(params.target_height_m, 1.5);
    out.observer_z = query_z(observer.x, observer.y, mean_z);
    double eye_z = out.observer_z + obs_h;

    int na = std::clamp(params.n_azimuths, 12, 360);
    int ns = std::clamp(params.n_steps, 8, 120);
    double dtheta = 2.0 * kPi / static_cast<double>(na);
    double dr = radius / static_cast<double>(ns);

    out.rays.reserve(static_cast<size_t>(na));
    for (int a = 0; a < na; ++a) {
        double az_deg = static_cast<double>(a) * 360.0 / static_cast<double>(na);
        double rad = az_deg * kPi / 180.0;
        double ux = std::sin(rad);
        double uy = std::cos(rad);

        double max_terrain_ang = -1e18;
        double last_gz = out.observer_z;
        double ray_vis_area = 0.0;
        double ray_tot_area = 0.0;
        double max_vis_dist = 0.0;
        int vis_cnt = 0;

        for (int s = 1; s <= ns; ++s) {
            double r0 = static_cast<double>(s - 1) * dr;
            double r1 = static_cast<double>(s) * dr;
            double r = 0.5 * (r0 + r1);
            double qx = observer.x + ux * r;
            double qy = observer.y + uy * r;
            double gz = query_z(qx, qy, last_gz);
            last_gz = gz;
            const double r_safe = std::max(1e-6, r);
            // 目标顶部仰角与前方地形最大遮挡仰角比较；仅地形本身更新遮挡地平线（避免 tgt_h > obs_h 时平地误判全遮挡）
            double ang_tgt = std::atan2(gz + tgt_h - eye_z, r_safe);
            double ang_gnd = std::atan2(gz - eye_z, r_safe);
            double dA = 0.5 * (r1 * r1 - r0 * r0) * dtheta;
            ray_tot_area += dA;

            if (ang_tgt >= max_terrain_ang - 1e-6) {
                ray_vis_area += dA;
                max_vis_dist = r1;
                ++vis_cnt;
            }
            if (ang_gnd > max_terrain_ang) {
                max_terrain_ang = ang_gnd;
            }
        }
        out.visible_area_m2 += ray_vis_area;
        out.total_area_m2 += ray_tot_area;
        out.rays.push_back(ViewshedRay{
            az_deg,
            XY{observer.x + ux * radius, observer.y + uy * radius},
            max_vis_dist,
            radius,
            vis_cnt
        });
    }

    out.visible_ratio_pct = out.total_area_m2 > 1e-6
                                ? (out.visible_area_m2 / out.total_area_m2 * 100.0)
                                : 0.0;

    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "360° 视域覆盖（半径 " << radius << " m）：可视率 " << out.visible_ratio_pct
        << "%，可视面积 " << out.visible_area_m2 << " / " << out.total_area_m2 << " m²";
    out.summary = oss.str();
    return out;
}

SolarSuitabilityResult compute_solar_suitability(
    const CalculationResult& result,
    const SolarSuitabilityParams& params) {
    auto t0 = std::chrono::steady_clock::now();
    SolarSuitabilityResult out;

    static const char* kSectorLabels[8] = {"N", "NE", "E", "SE", "S", "SW", "W", "NW"};
    out.sectors.resize(8);
    for (int i = 0; i < 8; ++i) {
        out.sectors[static_cast<size_t>(i)].label = kSectorLabels[i];
        out.sectors[static_cast<size_t>(i)].center_deg = static_cast<double>(i) * 45.0;
    }

    if (result.triangles.empty()) {
        out.dominant_aspect = "N/A";
        out.summary = "缺少构网三角面，无法评估光伏/开发坡向适建性";
        return out;
    }

    double lat_rad = clamp_finite(params.latitude_deg, 0.0, 66.5, 31.2) * kPi / 180.0;
    double sun_y = -std::sin(lat_rad);
    double sun_z = std::cos(lat_rad);

    double slope_area_sum = 0.0;
    double irrad_area_sum = 0.0;
    std::array<double, 8> sec_slope_area{};

    for (const auto& tri : result.triangles) {
        if (tri.is_boundary || !std::isfinite(tri.area) || tri.area <= 1e-12) continue;
        if (!std::isfinite(tri.p0.x) || !std::isfinite(tri.p0.y) || !std::isfinite(tri.p0.z) ||
            !std::isfinite(tri.p1.x) || !std::isfinite(tri.p1.y) || !std::isfinite(tri.p1.z) ||
            !std::isfinite(tri.p2.x) || !std::isfinite(tri.p2.y) || !std::isfinite(tri.p2.z)) continue;

        double ux = tri.p1.x - tri.p0.x, uy = tri.p1.y - tri.p0.y, uz = tri.p1.z - tri.p0.z;
        double vx = tri.p2.x - tri.p0.x, vy = tri.p2.y - tri.p0.y, vz = tri.p2.z - tri.p0.z;
        double nx = uy * vz - uz * vy;
        double ny = uz * vx - ux * vz;
        double nz = ux * vy - uy * vx;
        if (nz < 0.0) {
            nx = -nx;
            ny = -ny;
            nz = -nz;
        }
        double nlen = std::sqrt(std::max(0.0, nx * nx + ny * ny + nz * nz));
        if (!std::isfinite(nlen) || nlen <= 1e-12) continue;
        nx /= nlen;
        ny /= nlen;
        nz /= nlen;

        double slope_deg = std::acos(std::clamp(nz, -1.0, 1.0)) * 180.0 / kPi;
        double cos_inc = std::max(0.0, ny * sun_y + nz * sun_z);

        out.total_area_m2 += tri.area;
        slope_area_sum += tri.area * slope_deg;
        irrad_area_sum += tri.area * cos_inc;

        double az_deg = std::atan2(nx, ny) * 180.0 / kPi;
        if (az_deg < 0.0) az_deg += 360.0;
        int sidx = ((static_cast<int>(std::floor((az_deg + 22.5) / 45.0)) % 8) + 8) % 8;
        if (slope_deg < 0.5) sidx = 4; // 近似平地默认向南优等光照面
        out.sectors[static_cast<size_t>(sidx)].area_m2 += tri.area;
        sec_slope_area[static_cast<size_t>(sidx)] += tri.area * slope_deg;

        double south_align = -ny / std::max(1e-6, std::hypot(nx, ny));
        if (slope_deg <= 10.0 && (slope_deg <= 3.0 || south_align >= -0.35)) {
            out.grade_a_area_m2 += tri.area;
        } else if (slope_deg <= 15.0) {
            out.grade_b_area_m2 += tri.area;
        } else if (slope_deg <= 25.0) {
            out.grade_c_area_m2 += tri.area;
        } else {
            out.grade_d_area_m2 += tri.area;
        }
    }

    if (out.total_area_m2 > 1e-6) {
        out.avg_slope_deg = slope_area_sum / out.total_area_m2;
        out.avg_irradiance_factor = irrad_area_sum / out.total_area_m2;
        out.optimal_area_pct = (out.grade_a_area_m2 + out.grade_b_area_m2) / out.total_area_m2 * 100.0;

        int dom_i = 0;
        for (int i = 0; i < 8; ++i) {
            auto& sec = out.sectors[static_cast<size_t>(i)];
            sec.area_pct = sec.area_m2 / out.total_area_m2 * 100.0;
            sec.avg_slope_deg = sec.area_m2 > 1e-6 ? (sec_slope_area[static_cast<size_t>(i)] / sec.area_m2) : 0.0;
            if (sec.area_m2 > out.sectors[static_cast<size_t>(dom_i)].area_m2) dom_i = i;
        }
        out.dominant_aspect = out.sectors[static_cast<size_t>(dom_i)].label;
    } else {
        out.dominant_aspect = "N/A";
    }

    double eff_area_m2 = out.grade_a_area_m2 + 0.70 * out.grade_b_area_m2;
    out.installable_mwp = eff_area_m2 / std::max(4.0, finite_or(params.m2_per_kwp, 12.0)) / 1000.0;
    out.annual_mwh = out.installable_mwp * std::max(0.0, finite_or(params.peak_sun_hours_yr, 1350.0)) *
                     std::max(0.5, out.avg_irradiance_factor);

    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "光伏/开发坡向适建性：A+B优等区占 " << out.optimal_area_pct
        << "%，主导坡向 " << out.dominant_aspect
        << "（均坡度 " << out.avg_slope_deg << "°），估算装机 "
        << std::setprecision(2) << out.installable_mwp << " MWp / 年发电 "
        << std::setprecision(0) << out.annual_mwh << " MWh";
    out.summary = oss.str();
    return out;
}

FloodSimResult compute_flood_simulation(
    const CalculationResult& result,
    double water_level_m) {
    auto t0 = std::chrono::steady_clock::now();
    FloodSimResult out;

    double zmin = std::numeric_limits<double>::max();
    double zmax = std::numeric_limits<double>::lowest();
    int valid = 0;
    for (const auto& t : result.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-12) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) || !std::isfinite(t.p0.z) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) || !std::isfinite(t.p1.z) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y) || !std::isfinite(t.p2.z)) continue;
        ++valid;
        zmin = std::min({zmin, t.p0.z, t.p1.z, t.p2.z});
        zmax = std::max({zmax, t.p0.z, t.p1.z, t.p2.z});
        out.total_area_m2 += t.area;
    }
    out.risk_bands = {
        FloodRiskBand{"浅水 (<0.5m)", 0.0, 0.5, 0.0, 0.0, 0.0},
        FloodRiskBand{"中浅 (0.5-1.5m)", 0.5, 1.5, 0.0, 0.0, 0.0},
        FloodRiskBand{"较深 (1.5-3.0m)", 1.5, 3.0, 0.0, 0.0, 0.0},
        FloodRiskBand{"极深 (>3.0m)", 3.0, 1e9, 0.0, 0.0, 0.0}
    };
    if (valid == 0 || zmax < zmin) {
        out.summary = "无有效构网三角面，无法执行洪水淹没分析";
        return out;
    }
    out.z_min = zmin;
    out.z_max = zmax;
    double wl = std::isfinite(water_level_m) ? water_level_m : (zmin + 0.45 * (zmax - zmin));
    out.water_level_m = wl;

    std::vector<XY> poly(3);
    std::vector<double> vals(3);
    for (const auto& t : result.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-12) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) || !std::isfinite(t.p0.z) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) || !std::isfinite(t.p1.z) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y) || !std::isfinite(t.p2.z)) continue;
        double d0 = wl - t.p0.z;
        double d1 = wl - t.p1.z;
        double d2 = wl - t.p2.z;
        if (d0 <= 0.0 && d1 <= 0.0 && d2 <= 0.0) continue;

        poly[0] = {t.p0.x, t.p0.y};
        poly[1] = {t.p1.x, t.p1.y};
        poly[2] = {t.p2.x, t.p2.y};
        vals[0] = d0;
        vals[1] = d1;
        vals[2] = d2;
        auto [sub_p, sub_v] = clip_by_sign(poly, vals, true);
        if (sub_p.size() < 3) continue;

        auto [fa, fv] = polygon_integral(sub_p, sub_v);
        if (!std::isfinite(fa) || fa <= 1e-12) continue;
        fv = std::isfinite(fv) ? std::max(0.0, fv) : 0.0;
        // 裁剪/挖空三角形按有效面积占比折减，避免淹没面积与蓄洪量超过有效计算域
        double full_a = std::abs(signed_area(poly));
        if (t.is_clipped && std::isfinite(full_a) && full_a > t.area + 1e-9) {
            double clip_scale = std::clamp(t.area / full_a, 0.0, 1.0);
            fa *= clip_scale;
            fv *= clip_scale;
            if (fa <= 1e-12) continue;
        }
        out.flooded_area_m2 += fa;
        out.flood_volume_m3 += fv;
        for (double dv : sub_v) {
            if (std::isfinite(dv)) out.max_depth_m = std::max(out.max_depth_m, dv);
        }

        double mean_d = fv / fa;
        size_t bidx = 3;
        if (mean_d < 0.5) bidx = 0;
        else if (mean_d < 1.5) bidx = 1;
        else if (mean_d < 3.0) bidx = 2;
        out.risk_bands[bidx].area_m2 += fa;
        out.risk_bands[bidx].volume_m3 += fv;

        auto zpts = zero_crossing_points(poly, vals);
        if (zpts.size() >= 2 && (d0 < 0.0 || d1 < 0.0 || d2 < 0.0)) {
            out.shoreline_segments.emplace_back(zpts[0], zpts[1]);
        }
    }

    if (out.total_area_m2 > 1e-6) {
        out.flooded_ratio_pct = std::clamp(out.flooded_area_m2 / out.total_area_m2 * 100.0, 0.0, 100.0);
    }
    if (out.flooded_area_m2 > 1e-6) {
        out.mean_depth_m = out.flood_volume_m3 / out.flooded_area_m2;
        for (auto& rb : out.risk_bands) {
            rb.area_pct = rb.area_m2 / out.flooded_area_m2 * 100.0;
        }
    }

    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(2)
        << "洪水淹没演进（水位 " << out.water_level_m << " m）：淹没面积 " << out.flooded_area_m2
        << " m²（占 " << std::setprecision(1) << out.flooded_ratio_pct << "%），总蓄洪量 "
        << std::setprecision(1) << out.flood_volume_m3 << " m³（最大水深 "
        << std::setprecision(2) << out.max_depth_m << " m）";
    out.summary = oss.str();
    return out;
}

PhasingPlanResult compute_earthwork_phasing(
    const CalculationResult& result,
    const PhasingParams& params) {
    auto t0 = std::chrono::steady_clock::now();
    PhasingPlanResult out;

    struct TriProj {
        size_t idx = 0;
        double proj = 0.0;
    };
    std::vector<TriProj> items;
    items.reserve(result.triangles.size());

    double sum_a = 0.0, mx = 0.0, my = 0.0;
    for (size_t i = 0; i < result.triangles.size(); ++i) {
        const auto& t = result.triangles[i];
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-12) continue;
        double cx = (t.p0.x + t.p1.x + t.p2.x) / 3.0;
        double cy = (t.p0.y + t.p1.y + t.p2.y) / 3.0;
        if (!std::isfinite(cx) || !std::isfinite(cy)) continue;
        sum_a += t.area;
        mx += t.area * cx;
        my += t.area * cy;
        items.push_back(TriProj{i, 0.0});
    }
    if (items.empty() || sum_a <= 1e-12) {
        out.summary = "缺少有效构网三角面，无法编排施工分期计划";
        return out;
    }
    mx /= sum_a;
    my /= sum_a;

    double az_deg = finite_or(params.advance_azimuth_deg, 0.0);
    if (params.auto_principal_axis) {
        double cxx = 0.0, cxy = 0.0, cyy = 0.0;
        for (const auto& it : items) {
            const auto& t = result.triangles[it.idx];
            double dx = (t.p0.x + t.p1.x + t.p2.x) / 3.0 - mx;
            double dy = (t.p0.y + t.p1.y + t.p2.y) / 3.0 - my;
            cxx += t.area * dx * dx;
            cxy += t.area * dx * dy;
            cyy += t.area * dy * dy;
        }
        double ang = 0.5 * std::atan2(2.0 * cxy, cxx - cyy);
        az_deg = ang * 180.0 / kPi;
    }
    out.advance_azimuth_deg = az_deg;
    double rad = az_deg * kPi / 180.0;
    double ux = std::cos(rad), uy = std::sin(rad);

    double tot_moved = 0.0;
    for (auto& it : items) {
        const auto& t = result.triangles[it.idx];
        double cx = (t.p0.x + t.p1.x + t.p2.x) / 3.0;
        double cy = (t.p0.y + t.p1.y + t.p2.y) / 3.0;
        // 相对于场地面积形心投影，避免 CGCS2000 8 位大坐标内积相消
        it.proj = (cx - mx) * ux + (cy - my) * uy;
        double cv = std::isfinite(t.cut_volume) ? std::max(0.0, t.cut_volume) : 0.0;
        double fv = std::isfinite(t.fill_volume) ? std::max(0.0, t.fill_volume) : 0.0;
        tot_moved += cv + fv;
    }
    std::sort(items.begin(), items.end(), [](const TriProj& a, const TriProj& b) {
        return a.proj < b.proj;
    });

    int k = std::clamp(params.num_phases, 2, 8);
    k = std::min(k, static_cast<int>(items.size()));
    out.phases.reserve(static_cast<size_t>(k));

    const double daily_cap = std::max(100.0, finite_or(params.daily_capacity_m3, 2500.0));
    const double cut_cost = std::max(0.0, finite_or(params.cut_unit_cost, 28.0));
    const double fill_cost = std::max(0.0, finite_or(params.fill_unit_cost, 22.0));

    double cum_area = 0.0;
    double target_step = sum_a / static_cast<double>(k);
    size_t cursor = 0;
    double cum_moved = 0.0;
    double cum_cost = 0.0;

    for (int p = 0; p < k; ++p) {
        PhaseZoneItem zone;
        zone.phase_index = p + 1;
        zone.name = "第 " + std::to_string(p + 1) + " 期分区";
        double next_target = (p + 1 == k) ? (sum_a + 1e9) : (target_step * static_cast<double>(p + 1));
        const size_t remaining_phases = static_cast<size_t>(k - 1 - p);
        const size_t max_cursor = (p + 1 == k) ? items.size() : (items.size() - remaining_phases);
        zone.split_min_proj = items[cursor].proj;
        zone.split_max_proj = items[cursor].proj;

        while (cursor < max_cursor) {
            const auto& t = result.triangles[items[cursor].idx];
            zone.area_m2 += t.area;
            zone.cut_m3 += std::isfinite(t.cut_volume) ? std::max(0.0, t.cut_volume) : 0.0;
            zone.fill_m3 += std::isfinite(t.fill_volume) ? std::max(0.0, t.fill_volume) : 0.0;
            zone.split_max_proj = std::max(zone.split_max_proj, items[cursor].proj);
            cum_area += t.area;
            ++cursor;
            if (p + 1 < k && cum_area >= next_target) {
                break;
            }
        }
        zone.internal_reuse_m3 = std::min(zone.cut_m3, zone.fill_m3);
        zone.net_m3 = zone.cut_m3 - zone.fill_m3;
        double moved = zone.cut_m3 + zone.fill_m3;
        zone.duration_days = std::max(1.0, moved / daily_cap);
        zone.phase_cost = zone.cut_m3 * cut_cost + zone.fill_m3 * fill_cost;

        cum_moved += moved;
        cum_cost += zone.phase_cost;
        zone.cum_volume_pct = (tot_moved > 1e-6) ? std::min(100.0, cum_moved / tot_moved * 100.0) : (100.0 * (p + 1) / k);
        if (p + 1 == k) zone.cum_volume_pct = 100.0;
        zone.cum_cost = cum_cost;

        out.total_days += zone.duration_days;
        out.total_cost = cum_cost;
        out.peak_phase_volume_m3 = std::max(out.peak_phase_volume_m3, moved);
        out.phases.push_back(std::move(zone));
    }

    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "分期分区施工排产（共 " << out.phases.size() << " 期，推进轴 " << out.advance_azimuth_deg
        << "°）：总工期 " << out.total_days << " 天，峰值期工程量 "
        << out.peak_phase_volume_m3 << " m³，累计直接费 ¥" << out.total_cost;
    out.summary = oss.str();
    return out;
}

BoreholeBedrockResult compute_borehole_bedrock_volumes(
    const CalculationResult& result,
    const std::vector<BoreholeLog>& boreholes_in,
    const BoreholePricingParams& params) {
    auto t0 = std::chrono::steady_clock::now();
    BoreholeBedrockResult out;

    double xmin = std::numeric_limits<double>::max();
    double xmax = std::numeric_limits<double>::lowest();
    double ymin = std::numeric_limits<double>::max();
    double ymax = std::numeric_limits<double>::lowest();
    int valid = 0;
    for (const auto& t : result.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-12) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y)) continue;
        ++valid;
        xmin = std::min({xmin, t.p0.x, t.p1.x, t.p2.x});
        xmax = std::max({xmax, t.p0.x, t.p1.x, t.p2.x});
        ymin = std::min({ymin, t.p0.y, t.p1.y, t.p2.y});
        ymax = std::max({ymax, t.p0.y, t.p1.y, t.p2.y});
    }
    if (valid == 0 || xmax <= xmin || ymax <= ymin) {
        out.summary = "无有效构网三角面，无法执行地质钻孔基岩分层插值";
        return out;
    }

    std::vector<BoreholeLog> bhs;
    bhs.reserve(boreholes_in.size());
    for (const auto& b : boreholes_in) {
        if (!std::isfinite(b.x) || !std::isfinite(b.y)) continue;
        BoreholeLog clean = b;
        clean.soil_thickness_m = std::max(0.0, finite_or(b.soil_thickness_m, 1.5));
        clean.weathered_rock_thickness_m = std::max(0.0, finite_or(b.weathered_rock_thickness_m, 2.0));
        bhs.push_back(std::move(clean));
    }
    if (bhs.empty()) {
        double cx = 0.5 * (xmin + xmax), cy = 0.5 * (ymin + ymax);
        double dx = xmax - xmin, dy = ymax - ymin;
        bhs = {
            {"ZK1", xmin + 0.18 * dx, ymin + 0.18 * dy, 1.2, 1.8},
            {"ZK2", xmin + 0.82 * dx, ymin + 0.18 * dy, 0.7, 1.2},
            {"ZK3", xmin + 0.82 * dx, ymin + 0.82 * dy, 0.5, 0.9},
            {"ZK4", xmin + 0.18 * dx, ymin + 0.82 * dy, 1.8, 2.2},
            {"ZK5", cx, cy, 1.0, 1.5}
        };
    }
    out.boreholes = bhs;
    out.borehole_count = static_cast<int>(bhs.size());

    double soil_sum = 0.0, bedrock_sum = 0.0;
    for (const auto& b : bhs) {
        soil_sum += b.soil_thickness_m;
        bedrock_sum += b.soil_thickness_m + b.weathered_rock_thickness_m;
    }
    out.avg_soil_thickness_m = soil_sum / static_cast<double>(bhs.size());
    out.avg_bedrock_depth_m = bedrock_sum / static_cast<double>(bhs.size());

    const double pwr = clamp_finite(params.idw_power, 0.5, 8.0, 2.0);
    const double inv_scale = 1.0 / std::max({xmax - xmin, ymax - ymin, 1.0});
    auto idw_eval = [&](double qx, double qy) -> std::pair<double, double> {
        double wsum = 0.0, s_acc = 0.0, w_acc = 0.0;
        double exact_s = 0.0, exact_w = 0.0;
        int exact_n = 0;
        for (const auto& b : bhs) {
            double d = std::hypot(qx - b.x, qy - b.y);
            if (d < 1e-6) {
                exact_s += b.soil_thickness_m;
                exact_w += b.weathered_rock_thickness_m;
                ++exact_n;
                continue;
            }
            if (exact_n > 0) continue;
            // 尺度归一化距离避免高幂次 (pwr<=8) 下 d^pwr 溢出或下溢
            double dn = d * inv_scale;
            double w = 1.0 / std::pow(dn, pwr);
            if (!std::isfinite(w) || w <= 0.0) continue;
            wsum += w;
            s_acc += w * b.soil_thickness_m;
            w_acc += w * b.weathered_rock_thickness_m;
        }
        if (exact_n > 0) {
            double inv_n = 1.0 / static_cast<double>(exact_n);
            return {exact_s * inv_n, exact_w * inv_n};
        }
        if (wsum <= 1e-18) return {out.avg_soil_thickness_m, out.avg_bedrock_depth_m - out.avg_soil_thickness_m};
        return {s_acc / wsum, w_acc / wsum};
    };

    for (const auto& t : result.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-12 ||
            !std::isfinite(t.cut_volume) || t.cut_volume <= 1e-12) continue;
        double cx = (t.p0.x + t.p1.x + t.p2.x) / 3.0;
        double cy = (t.p0.y + t.p1.y + t.p2.y) / 3.0;
        if (!std::isfinite(cx) || !std::isfinite(cy)) continue;
        auto [t_soil, t_weath] = idw_eval(cx, cy);
        double carea = (std::isfinite(t.cut_area) && t.cut_area > 1e-9) ? t.cut_area : t.area;
        double h = t.cut_volume / std::max(1e-9, carea);
        out.total_cut_m3 += t.cut_volume;
        if (!std::isfinite(h) || h <= 1e-12) {
            if (t_soil > 0.0) out.soil_cut_m3 += t.cut_volume;
            else if (t_weath > 0.0) out.weathered_rock_cut_m3 += t.cut_volume;
            else out.hard_rock_cut_m3 += t.cut_volume;
            continue;
        }
        double hs = std::min(h, t_soil);
        double hw = std::min(std::max(0.0, h - t_soil), t_weath);
        double hh = std::max(0.0, h - t_soil - t_weath);
        double inv_h = 1.0 / h;
        out.soil_cut_m3 += t.cut_volume * (hs * inv_h);
        out.weathered_rock_cut_m3 += t.cut_volume * (hw * inv_h);
        out.hard_rock_cut_m3 += t.cut_volume * (hh * inv_h);
    }

    if (out.total_cut_m3 > 1e-6) {
        out.hard_rock_ratio_pct = out.hard_rock_cut_m3 / out.total_cut_m3 * 100.0;
    }
    const double blast_m = std::max(0.0, finite_or(params.blast_drill_m_per_m3, 0.42));
    const double soil_cost = std::max(0.0, finite_or(params.soil_unit_cost, 24.0));
    const double weath_cost = std::max(0.0, finite_or(params.weathered_unit_cost, 68.0));
    const double hard_cost = std::max(0.0, finite_or(params.hard_rock_unit_cost, 145.0));
    out.blast_drill_meters = (out.hard_rock_cut_m3 + 0.35 * out.weathered_rock_cut_m3) * blast_m;
    out.total_excavation_cost = out.soil_cut_m3 * soil_cost +
                                out.weathered_rock_cut_m3 * weath_cost +
                                out.hard_rock_cut_m3 * hard_cost;

    auto t1 = std::chrono::steady_clock::now();
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "地质钻孔 IDW（" << out.borehole_count << " 孔，均覆土 " << std::setprecision(2) << out.avg_soil_thickness_m
        << " m）：土方 " << std::setprecision(1) << out.soil_cut_m3 << " / 风化岩 "
        << out.weathered_rock_cut_m3 << " / 坚硬岩爆破 " << out.hard_rock_cut_m3 << " m³（硬岩占比 "
        << out.hard_rock_ratio_pct << "%），钻孔进尺 " << out.blast_drill_meters << " m";
    out.summary = oss.str();
    return out;
}

} // namespace tin
