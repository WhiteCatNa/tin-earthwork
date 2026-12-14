#include "core/ai_optimizer.hpp"
#include "core/analysis.hpp"
#include "core/geometry.hpp"
#include "core/parallel.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <iomanip>
#include <limits>
#include <numeric>
#include <queue>
#include <random>
#include <sstream>
#include <stdexcept>
#include <unordered_map>
#include <utility>

namespace tin {

namespace {

inline double tri_area_2d(const XY& a, const XY& b, const XY& c) {
    return std::abs(((b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y)) * 0.5);
}

inline HaulCostParams sanitize_haul_costs(const HaulCostParams& raw) noexcept {
    auto clean = [](double v, double fallback) noexcept {
        return std::isfinite(v) ? std::max(0.0, v) : fallback;
    };
    HaulCostParams c;
    c.cut_unit_cost = clean(raw.cut_unit_cost, 18.0);
    c.fill_unit_cost = clean(raw.fill_unit_cost, 14.0);
    c.haul_per_m3_100m = clean(raw.haul_per_m3_100m, 3.5);
    c.export_unit_cost = clean(raw.export_unit_cost, 35.0);
    c.borrow_unit_cost = clean(raw.borrow_unit_cost, 42.0);
    return c;
}

inline int clamp_to_int(double v, int lo, int hi) noexcept {
    if (std::isnan(v)) return lo;
    if (v <= static_cast<double>(lo)) return lo;
    if (v >= static_cast<double>(hi)) return hi;
    return static_cast<int>(v);
}

struct PairLLHash {
    size_t operator()(const std::pair<long long, long long>& k) const noexcept {
        std::uint64_t a = static_cast<std::uint64_t>(k.first);
        std::uint64_t b = static_cast<std::uint64_t>(k.second);
        a = (a ^ (a >> 30)) * 0xBF58476D1CE4E5B9ULL;
        b = (b ^ (b >> 30)) * 0x94D049BB133111EBULL;
        return static_cast<size_t>(a ^ (b + 0x9E3779B97F4A7C15ULL + (a << 6) + (a >> 2)));
    }
};

inline double exp_corr_kernel(double dist, double corr_length_m, double inv_L) noexcept {
    if (dist <= 0.0) return 1.0;
    if (!std::isfinite(dist)) return 0.0;
    const double ratio = std::isfinite(inv_L) ? (dist * inv_L) : (dist / corr_length_m);
    if (!std::isfinite(ratio) || ratio >= 745.0) return 0.0;
    return std::exp(-ratio);
}

// 零堆分配栈上单三角形按符号裁剪并积分（与 clip_by_sign + polygon_integral 数值完全等价）
double clip_tri_by_sign_and_integrate(
    const XY p[3],
    const double v[3],
    bool positive,
    std::vector<XY>* out_poly = nullptr) {
    if (!std::isfinite(v[0]) || !std::isfinite(v[1]) || !std::isfinite(v[2]) ||
        !std::isfinite(p[0].x) || !std::isfinite(p[0].y) ||
        !std::isfinite(p[1].x) || !std::isfinite(p[1].y) ||
        !std::isfinite(p[2].x) || !std::isfinite(p[2].y)) {
        if (out_poly) out_poly->clear();
        return 0.0;
    }
    XY pts[6];
    double vals[6];
    int cnt = 0;

    for (int i = 0; i < 3; ++i) {
        int j = (i + 1 == 3) ? 0 : (i + 1);
        double vi = v[i];
        double vj = v[j];
        bool in_i = positive ? (vi >= 0.0) : (vi <= 0.0);
        bool in_j = positive ? (vj >= 0.0) : (vj <= 0.0);
        if (in_i) {
            pts[cnt] = p[i];
            vals[cnt] = vi;
            ++cnt;
        }
        if (in_i != in_j && vi != 0.0 && vj != 0.0) {
            double ai = std::abs(vi);
            double aj = std::abs(vj);
            double denom = ai + aj;
            double t = 0.5;
            double s = 0.5;
            if (std::isfinite(denom) && denom > 0.0) {
                t = std::clamp(ai / denom, 0.0, 1.0);
                s = std::clamp(aj / denom, 0.0, 1.0);
            } else {
                double hsum = 0.5 * ai + 0.5 * aj;
                if (hsum > 0.0) {
                    t = std::clamp((0.5 * ai) / hsum, 0.0, 1.0);
                    s = std::clamp((0.5 * aj) / hsum, 0.0, 1.0);
                }
            }
            if (t <= 0.5) {
                pts[cnt] = {
                    p[i].x + t * (p[j].x - p[i].x),
                    p[i].y + t * (p[j].y - p[i].y)
                };
            } else {
                pts[cnt] = {
                    p[j].x + s * (p[i].x - p[j].x),
                    p[j].y + s * (p[i].y - p[j].y)
                };
            }
            vals[cnt] = 0.0;
            ++cnt;
        }
    }

    if (out_poly) {
        out_poly->assign(pts, pts + cnt);
    }
    if (cnt < 3) return 0.0;

    const double x0 = pts[0].x;
    const double y0 = pts[0].y;
    const double v0 = vals[0];
    double area = 0.0;
    double integral = 0.0;
    for (int i = 1; i + 1 < cnt; ++i) {
        double part = ((pts[i].x - x0) * (pts[i + 1].y - y0) -
                       (pts[i + 1].x - x0) * (pts[i].y - y0)) * 0.5;
        area += part;
        integral += part * (v0 + vals[i] + vals[i + 1]) / 3.0;
    }
    if (area < 0.0) integral = -integral;
    return std::isfinite(integral) ? integral : 0.0;
}

inline std::uint64_t quantize_xy_key(double x, double y, const XY& origin) {
    auto safe_q = [](double d) noexcept -> std::uint64_t {
        if (!std::isfinite(d)) return 0x8000000000000000ULL;
        const double scaled = std::clamp(d * 1000.0, -4.5e15, 4.5e15);
        return static_cast<std::uint64_t>(static_cast<std::int64_t>(std::llround(scaled)));
    };
    const std::uint64_t qx = safe_q(x - origin.x);
    const std::uint64_t qy = safe_q(y - origin.y);
    std::uint64_t h = (qx * 0x9E3779B97F4A7C15ULL) ^ ((qy + 0xBF58476D1CE4E5B9ULL) * 0x94D049BB133111EBULL);
    h ^= (h >> 30);
    h *= 0xBF58476D1CE4E5B9ULL;
    h ^= (h >> 27);
    h *= 0x94D049BB133111EBULL;
    return h ^ (h >> 31);
}

GradePlanSummary evaluate_plane_plan(
    TINEarthworkCalculator& work_calc,
    const PlaneDesign& plane,
    const HaulCostParams& costs,
    int haul_cols,
    int haul_rows,
    const std::string& label) {
    work_calc.set_design_plane(plane);
    CalculationResult res = work_calc.calculate_volumes();
    HaulPlanResult haul = compute_haul_plan(res, haul_cols, haul_rows, costs);

    GradePlanSummary out;
    out.label = label;
    out.plane = plane;
    out.cut_volume = res.total_cut;
    out.fill_volume = res.total_fill;
    out.haul_work_m3_m = haul.total_work_m3_m;
    out.export_surplus = haul.export_surplus;
    out.borrow_deficit = haul.borrow_deficit;
    out.total_cost = haul.estimated_cost;
    return out;
}

class FastPlaneCostEvaluator {
public:
    FastPlaneCostEvaluator(
        TINEarthworkCalculator& calc,
        const HaulCostParams& costs,
        int haul_cols,
        int haul_rows)
        : calc_(calc), costs_(sanitize_haul_costs(costs)), cols_(haul_cols), rows_(haul_rows) {
        if (!calc_.clipped_regions().empty() || !calc_.clipped_hole_regions().empty() || calc_.is_compare()) {
            has_clipped_ = true;
        }
        const auto& tris = calc_.triangles();
        items_.reserve(tris.size());
        for (const auto& t : tris) {
            if (t.is_boundary || !std::isfinite(t.area) || t.area <= 0.0) continue;
            if (t.is_clipped) has_clipped_ = true;
            Item it;
            it.p0 = t.p0;
            it.p1 = t.p1;
            it.p2 = t.p2;
            it.area = t.area;
            items_.push_back(it);
        }
        if (!has_clipped_ && !items_.empty()) {
            fast_res_.soil_balance.factors = calc_.soil_factors();
            fast_res_.triangles.resize(items_.size());
            for (size_t i = 0; i < items_.size(); ++i) {
                auto& tri = fast_res_.triangles[i];
                tri.p0 = items_[i].p0;
                tri.p1 = items_[i].p1;
                tri.p2 = items_[i].p2;
                tri.area = items_[i].area;
                tri.is_boundary = false;
            }
        }
    }

    double eval(const PlaneDesign& pl) {
        if (!std::isfinite(pl.x0) || !std::isfinite(pl.y0) ||
            !std::isfinite(pl.h0) || !std::isfinite(pl.slope_x) || !std::isfinite(pl.slope_y)) {
            return std::numeric_limits<double>::infinity();
        }
        if (has_clipped_) {
            calc_.set_design_plane(pl);
            CalculationResult r = calc_.calculate_volumes();
            double c = compute_haul_plan(r, cols_, rows_, costs_).estimated_cost;
            return std::isfinite(c) ? c : std::numeric_limits<double>::infinity();
        }
        if (items_.empty()) return 0.0;

        double total_cut = 0.0, total_fill = 0.0;

        for (size_t i = 0; i < items_.size(); ++i) {
            const auto& it = items_[i];
            double dz0 = it.p0.z - pl.elevation(it.p0.x, it.p0.y);
            double dz1 = it.p1.z - pl.elevation(it.p1.x, it.p1.y);
            double dz2 = it.p2.z - pl.elevation(it.p2.x, it.p2.y);
            if (!std::isfinite(dz0) || !std::isfinite(dz1) || !std::isfinite(dz2)) {
                return std::numeric_limits<double>::infinity();
            }

            auto& tri = fast_res_.triangles[i];
            tri.cut_volume = 0.0;
            tri.fill_volume = 0.0;

            const bool pos = (dz0 > 0.0 || dz1 > 0.0 || dz2 > 0.0);
            const bool neg = (dz0 < 0.0 || dz1 < 0.0 || dz2 < 0.0);
            if (!(pos && neg)) {
                tri.cut_polygon.clear();
                tri.fill_polygon.clear();
                double vol = it.area * (dz0 + dz1 + dz2) / 3.0;
                if (vol >= 0.0) {
                    tri.cut_volume = vol;
                    total_cut += vol;
                } else {
                    tri.fill_volume = -vol;
                    total_fill += -vol;
                }
            } else {
                const XY p[3] = {{it.p0.x, it.p0.y}, {it.p1.x, it.p1.y}, {it.p2.x, it.p2.y}};
                const double vals[3] = {dz0, dz1, dz2};
                double cvol = clip_tri_by_sign_and_integrate(p, vals, true, &tri.cut_polygon);
                double fvol = clip_tri_by_sign_and_integrate(p, vals, false, &tri.fill_polygon);
                tri.cut_volume = std::max(0.0, cvol);
                tri.fill_volume = std::max(0.0, -fvol);
                total_cut += tri.cut_volume;
                total_fill += tri.fill_volume;
            }
        }
        if (!std::isfinite(total_cut) || !std::isfinite(total_fill)) {
            return std::numeric_limits<double>::infinity();
        }
        fast_res_.total_cut = total_cut;
        fast_res_.total_fill = total_fill;
        fast_res_.net_volume = total_cut - total_fill;
        fast_res_.soil_balance = SoilBalance{total_cut, total_fill, calc_.soil_factors()};
        double c = compute_haul_plan(fast_res_, cols_, rows_, costs_).estimated_cost;
        return std::isfinite(c) ? c : std::numeric_limits<double>::infinity();
    }

private:
    struct Item {
        SurveyPoint p0, p1, p2;
        double area = 0.0;
    };
    TINEarthworkCalculator& calc_;
    HaulCostParams costs_;
    int cols_, rows_;
    std::vector<Item> items_;
    CalculationResult fast_res_;
    bool has_clipped_ = false;
};

double median_inplace(double* v, size_t n) {
    if (n == 0) return 0.0;
    size_t mid = n / 2;
    std::nth_element(v, v + mid, v + n);
    double m = v[mid];
    if (n % 2 == 0) {
        double max_lo = *std::max_element(v, v + mid);
        m = 0.5 * (m + max_lo);
    }
    return m;
}

double median_of(std::vector<double> v) {
    v.erase(std::remove_if(v.begin(), v.end(), [](double x) { return !std::isfinite(x); }), v.end());
    if (v.empty()) return 0.0;
    return median_inplace(v.data(), v.size());
}

double mad_sigma(const std::vector<double>& v, double med) {
    if (v.empty() || !std::isfinite(med)) return 0.0;
    std::vector<double> dev;
    dev.reserve(v.size());
    for (double x : v) {
        if (std::isfinite(x)) dev.push_back(std::abs(x - med));
    }
    if (dev.empty()) return 0.0;
    return 1.4826 * median_inplace(dev.data(), dev.size());
}

// 解 3x3 对称线性方程组 A*x = b（高斯全主元消去）
bool solve_3x3(double A[3][3], double b[3], double x[3]) {
    for (int col = 0; col < 3; ++col) {
        int piv = col;
        double best = std::abs(A[col][col]);
        for (int r = col + 1; r < 3; ++r) {
            if (std::abs(A[r][col]) > best) {
                best = std::abs(A[r][col]);
                piv = r;
            }
        }
        if (best < 1e-12) return false;
        if (piv != col) {
            for (int c = col; c < 3; ++c) std::swap(A[col][c], A[piv][c]);
            std::swap(b[col], b[piv]);
        }
        for (int r = col + 1; r < 3; ++r) {
            double f = A[r][col] / A[col][col];
            for (int c = col; c < 3; ++c) A[r][c] -= f * A[col][c];
            b[r] -= f * b[col];
        }
    }
    for (int r = 2; r >= 0; --r) {
        double s = b[r];
        for (int c = r + 1; c < 3; ++c) s -= A[r][c] * x[c];
        x[r] = s / A[r][r];
    }
    return std::isfinite(x[0]) && std::isfinite(x[1]) && std::isfinite(x[2]);
}

// 鲁棒局部平面预测（2-pass IRLS 抗粗差裁剪，栈上零堆分配，消除斜坡与边界偏差并防止邻域粗差污染）
double predict_local_elevation_robust(
    const std::vector<SurveyPoint>& pts,
    size_t target_idx,
    const std::vector<std::pair<double, size_t>>& knn) {
    const double fallback_z = std::isfinite(pts[target_idx].z) ? pts[target_idx].z : 0.0;
    if (knn.empty()) return fallback_z;
    const double x0 = pts[target_idx].x;
    const double y0 = pts[target_idx].y;
    if (!std::isfinite(x0) || !std::isfinite(y0)) return fallback_z;

    constexpr size_t kMaxLocalK = 16;
    std::array<std::pair<double, size_t>, kMaxLocalK> fknn{};
    std::array<double, kMaxLocalK> nz{};
    size_t nf = 0;
    for (const auto& kv : knn) {
        if (nf >= kMaxLocalK) break;
        const auto& q = pts[kv.second];
        if (!std::isfinite(q.x) || !std::isfinite(q.y) || !std::isfinite(q.z) || !std::isfinite(kv.first)) {
            continue;
        }
        fknn[nf] = kv;
        nz[nf] = q.z;
        ++nf;
    }
    if (nf == 0) return fallback_z;

    std::array<double, kMaxLocalK> tmp{};
    std::copy_n(nz.begin(), nf, tmp.begin());
    double med_z = median_inplace(tmp.data(), nf);
    for (size_t k = 0; k < nf; ++k) tmp[k] = std::abs(nz[k] - med_z);
    double sig_z = std::max(1.4826 * median_inplace(tmp.data(), nf), 0.25);

    std::array<std::pair<double, size_t>, kMaxLocalK> clean_knn{};
    size_t nc = 0;
    for (size_t k = 0; k < nf; ++k) {
        if (std::abs(nz[k] - med_z) <= 3.5 * sig_z) {
            clean_knn[nc++] = fknn[k];
        }
    }
    if (nc < 3) {
        std::copy_n(fknn.begin(), nf, clean_knn.begin());
        nc = nf;
    }

    // 邻域截尾 IDW 回退值（归一化距离尺度防大坐标下溢/溢出，并以 med_z 兜底防止 NaN 目标落回 0）
    double max_d = 0.0;
    for (size_t k = 0; k < nc; ++k) {
        const auto& q = pts[clean_knn[k].second];
        max_d = std::max(max_d, std::hypot(q.x - x0, q.y - y0));
    }
    const double scale = (std::isfinite(max_d) && max_d > 1.0) ? max_d : 1.0;
    const double inv_scale = 1.0 / scale;
    double w_sum = 0.0, wz_sum = 0.0;
    for (size_t k = 0; k < nc; ++k) {
        const auto& q = pts[clean_knn[k].second];
        double ndx = (q.x - x0) * inv_scale;
        double ndy = (q.y - y0) * inv_scale;
        double nd2 = ndx * ndx + ndy * ndy + 1e-4;
        if (!std::isfinite(nd2)) continue;
        double w = 1.0 / nd2;
        w_sum += w;
        wz_sum += w * (q.z - med_z);
    }
    double idw_z = (w_sum > 0.0 && std::isfinite(wz_sum / w_sum)) ? (med_z + wz_sum / w_sum) : med_z;
    if (nc < 4) return idw_z;

    auto fit_plane = [&](const std::array<double, kMaxLocalK>& extra_w, double out_sol[3]) -> bool {
        double M[3][3]{};
        double rhs[3]{};
        for (size_t k = 0; k < nc; ++k) {
            if (extra_w[k] <= 0.0) continue;
            const auto& kv = clean_knn[k];
            const auto& q = pts[kv.second];
            double dx = (q.x - x0) * inv_scale;
            double dy = (q.y - y0) * inv_scale;
            double nd2 = dx * dx + dy * dy;
            if (!std::isfinite(nd2)) continue;
            double w = extra_w[k] / (nd2 + 0.05);
            double dz_rel = q.z - med_z;
            double basis[3] = {1.0, dx, dy};
            for (int r = 0; r < 3; ++r) {
                rhs[r] += w * basis[r] * dz_rel;
                for (int c = 0; c < 3; ++c) {
                    M[r][c] += w * basis[r] * basis[c];
                }
            }
        }
        M[1][1] += 1e-4;
        M[2][2] += 1e-4;
        return solve_3x3(M, rhs, out_sol);
    };

    std::array<double, kMaxLocalK> w1{};
    w1.fill(1.0);
    double sol1[3]{};
    if (!fit_plane(w1, sol1)) return idw_z;

    // 第二轮 IRLS：按第一轮平面残差剔除污染邻域的隐蔽粗差点
    std::array<double, kMaxLocalK> e1{};
    for (size_t k = 0; k < nc; ++k) {
        const auto& q = pts[clean_knn[k].second];
        double pred = med_z + sol1[0] + sol1[1] * ((q.x - x0) * inv_scale) + sol1[2] * ((q.y - y0) * inv_scale);
        e1[k] = q.z - pred;
    }
    std::copy_n(e1.begin(), nc, tmp.begin());
    double med_e = median_inplace(tmp.data(), nc);
    for (size_t k = 0; k < nc; ++k) tmp[k] = std::abs(e1[k] - med_e);
    double mad_e = std::max(1.4826 * median_inplace(tmp.data(), nc), 0.12);
    std::array<double, kMaxLocalK> w2{};
    w2.fill(1.0);
    int kept = 0;
    for (size_t k = 0; k < nc; ++k) {
        if (std::abs(e1[k] - med_e) > 3.0 * mad_e) {
            w2[k] = 0.0;
        } else {
            ++kept;
        }
    }
    double sol[3]{sol1[0], sol1[1], sol1[2]};
    if (kept >= 4) {
        double sol2[3]{};
        if (fit_plane(w2, sol2)) {
            sol[0] = sol2[0];
        }
    }

    double min_nz = std::numeric_limits<double>::infinity();
    double max_nz = -std::numeric_limits<double>::infinity();
    for (size_t k = 0; k < nc; ++k) {
        if (w2[k] <= 0.0 && kept >= 3) continue;
        double qz = pts[clean_knn[k].second].z;
        min_nz = std::min(min_nz, qz);
        max_nz = std::max(max_nz, qz);
    }
    if (!std::isfinite(min_nz) || !std::isfinite(max_nz)) {
        return idw_z;
    }
    double est_z = med_z + sol[0];
    double margin = std::max(1.0, 0.75 * (max_nz - min_nz));
    if (!std::isfinite(est_z) || est_z < min_nz - margin || est_z > max_nz + margin) {
        return idw_z;
    }
    return est_z;
}

// Andrew 单调链二维凸包索引（逆时针，自动去重同坐标顶点）
std::vector<int> convex_hull_indices(const std::vector<SurveyPoint>& pts, bool require_finite_z = false) {
    std::vector<int> order;
    order.reserve(pts.size());
    for (size_t i = 0; i < pts.size(); ++i) {
        if (std::isfinite(pts[i].x) && std::isfinite(pts[i].y) &&
            (!require_finite_z || std::isfinite(pts[i].z))) {
            order.push_back(static_cast<int>(i));
        }
    }
    if (order.size() <= 1) return order;

    std::sort(order.begin(), order.end(), [&](int a, int b) {
        if (pts[a].x != pts[b].x) return pts[a].x < pts[b].x;
        if (pts[a].y != pts[b].y) return pts[a].y < pts[b].y;
        return a < b;
    });
    order.erase(std::unique(order.begin(), order.end(), [&](int a, int b) {
        return pts[a].x == pts[b].x && pts[a].y == pts[b].y;
    }), order.end());

    const size_t n = order.size();
    if (n <= 2) return order;

    auto cross = [&](int o, int a, int b) {
        return (pts[a].x - pts[o].x) * (pts[b].y - pts[o].y) -
               (pts[a].y - pts[o].y) * (pts[b].x - pts[o].x);
    };

    std::vector<int> hull;
    hull.reserve(n);
    for (int i : order) {
        while (hull.size() >= 2 && cross(hull[hull.size() - 2], hull.back(), i) <= 0.0) {
            hull.pop_back();
        }
        hull.push_back(i);
    }
    size_t lower_sz = hull.size();
    for (size_t k = n - 1; k-- > 0;) {
        int i = order[k];
        while (hull.size() > lower_sz && cross(hull[hull.size() - 2], hull.back(), i) <= 0.0) {
            hull.pop_back();
        }
        hull.push_back(i);
    }
    if (!hull.empty()) hull.pop_back();
    return hull;
}

// 二维均匀空间网格加速索引（分位数抗飞点坍缩 + 溢出防护，保持 k-NN 精确且均摊 O(N)）
class SpatialGrid2D {
public:
    explicit SpatialGrid2D(const std::vector<SurveyPoint>& pts) : pts_(pts) {
        const size_t n = pts.size();
        if (n == 0) return;
        std::vector<double> xs, ys;
        xs.reserve(n);
        ys.reserve(n);
        for (const auto& p : pts) {
            if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
            xs.push_back(p.x);
            ys.push_back(p.y);
        }
        const size_t finite_cnt = xs.size();
        if (finite_cnt == 0) return;

        auto robust_bounds = [](std::vector<double>& vals, double& out_lo, double& out_hi) {
            const size_t m = vals.size();
            if (m >= 20) {
                const size_t i_lo = m / 20;
                const size_t i_hi = m - 1 - m / 20;
                std::nth_element(vals.begin(), vals.begin() + static_cast<ptrdiff_t>(i_lo), vals.end());
                const double q_lo = vals[i_lo];
                std::nth_element(vals.begin() + static_cast<ptrdiff_t>(i_lo),
                                 vals.begin() + static_cast<ptrdiff_t>(i_hi), vals.end());
                const double q_hi = vals[i_hi];
                if (std::isfinite(q_lo) && std::isfinite(q_hi) && std::isfinite(q_hi - q_lo) && (q_hi - q_lo) > 1e-6) {
                    out_lo = q_lo;
                    out_hi = q_hi;
                    return;
                }
            }
            auto [mn, mx] = std::minmax_element(vals.begin(), vals.end());
            out_lo = *mn;
            out_hi = *mx;
        };

        robust_bounds(xs, xmin_, xmax_);
        robust_bounds(ys, ymin_, ymax_);

        int dim = static_cast<int>(std::clamp(std::sqrt(static_cast<double>(finite_cnt) / 4.0), 4.0, 96.0));
        gx_ = dim;
        gy_ = dim;
        double raw_span_x = xmax_ - xmin_;
        double raw_span_y = ymax_ - ymin_;
        if (!std::isfinite(raw_span_x)) {
            xmin_ = -1e150;
            xmax_ = 1e150;
            raw_span_x = 2e150;
        }
        if (!std::isfinite(raw_span_y)) {
            ymin_ = -1e150;
            ymax_ = 1e150;
            raw_span_y = 2e150;
        }
        double span_x = std::max(raw_span_x, 1.0);
        double span_y = std::max(raw_span_y, 1.0);
        cw_ = span_x / static_cast<double>(gx_);
        ch_ = span_y / static_cast<double>(gy_);
        min_cell_ = std::min(cw_, ch_);
        cells_.resize(static_cast<size_t>(gx_ * gy_));
        for (size_t i = 0; i < n; ++i) {
            if (!std::isfinite(pts[i].x) || !std::isfinite(pts[i].y)) continue;
            int cx = cell_index(pts[i].x, xmin_, cw_, gx_);
            int cy = cell_index(pts[i].y, ymin_, ch_, gy_);
            cells_[static_cast<size_t>(cy * gx_ + cx)].push_back(i);
        }
    }

    void query_knn(
        size_t target_idx,
        size_t k,
        std::vector<std::pair<double, size_t>>& out_knn,
        double& out_nn_dist,
        bool* out_dup_conflict = nullptr,
        double* out_dup_ref_z = nullptr) const {
        out_knn.clear();
        out_nn_dist = 0.0;
        if (out_dup_conflict) *out_dup_conflict = false;
        if (cells_.empty() || target_idx >= pts_.size() || k == 0) return;
        const auto& pi = pts_[target_idx];
        if (!std::isfinite(pi.x) || !std::isfinite(pi.y)) return;
        double min_nonzero_dist = std::numeric_limits<double>::infinity();
        size_t dup_best_j = std::numeric_limits<size_t>::max();

        int cx0 = cell_index(pi.x, xmin_, cw_, gx_);
        int cy0 = cell_index(pi.y, ymin_, ch_, gy_);
        int max_r = std::max({cx0, gx_ - 1 - cx0, cy0, gy_ - 1 - cy0});

        auto cmp_pair = [](const std::pair<double, size_t>& a, const std::pair<double, size_t>& b) {
            if (a.first != b.first) return a.first < b.first;
            return a.second < b.second;
        };

        auto scan_cell = [&](int cx, int cy) {
            for (size_t j : cells_[static_cast<size_t>(cy * gx_ + cx)]) {
                if (j == target_idx) continue;
                double dx = pts_[j].x - pi.x;
                double dy = pts_[j].y - pi.y;
                double d2 = dx * dx + dy * dy;
                double dist = 0.0;
                if (std::isfinite(d2)) {
                    if (d2 < 1e-6) {
                        if (out_dup_conflict && out_dup_ref_z &&
                            std::isfinite(pts_[j].z) && std::isfinite(pi.z) &&
                            std::abs(pts_[j].z - pi.z) > 0.05 && j < target_idx && j < dup_best_j) {
                            *out_dup_conflict = true;
                            *out_dup_ref_z = pts_[j].z;
                            dup_best_j = j;
                        }
                        continue;
                    }
                    dist = std::sqrt(d2);
                } else {
                    dist = std::hypot(dx, dy);
                    if (!std::isfinite(dist)) dist = std::numeric_limits<double>::max();
                    d2 = std::numeric_limits<double>::max();
                }
                min_nonzero_dist = std::min(min_nonzero_dist, dist);
                out_knn.push_back({d2, j});
            }
        };

        for (int r = 0; r <= max_r; ++r) {
            if (r == 0) {
                scan_cell(cx0, cy0);
            } else {
                int x_lo = std::max(0, cx0 - r);
                int x_hi = std::min(gx_ - 1, cx0 + r);
                int y_lo = std::max(0, cy0 - r);
                int y_hi = std::min(gy_ - 1, cy0 + r);
                for (int cx = x_lo; cx <= x_hi; ++cx) {
                    if (cy0 - r >= 0) scan_cell(cx, cy0 - r);
                    if (cy0 + r <= gy_ - 1) scan_cell(cx, cy0 + r);
                }
                for (int cy = y_lo + 1; cy <= y_hi - 1; ++cy) {
                    if (cx0 - r >= 0) scan_cell(cx0 - r, cy);
                    if (cx0 + r <= gx_ - 1) scan_cell(cx0 + r, cy);
                }
            }
            if (r >= 1 && out_knn.size() >= k && std::isfinite(min_nonzero_dist)) {
                std::nth_element(out_knn.begin(),
                                 out_knn.begin() + static_cast<ptrdiff_t>(k - 1),
                                 out_knn.end(),
                                 cmp_pair);
                double kth_d2 = out_knn[k - 1].first;
                double next_min_d = static_cast<double>(r) * min_cell_;
                if (kth_d2 < std::numeric_limits<double>::max() &&
                    std::isfinite(next_min_d) &&
                    next_min_d > std::sqrt(std::max(0.0, kth_d2)) + 1e-9) {
                    break;
                }
            }
        }

        out_nn_dist = std::isfinite(min_nonzero_dist) ? min_nonzero_dist : 0.0;
        if (out_knn.size() > k) {
            std::partial_sort(out_knn.begin(), out_knn.begin() + static_cast<ptrdiff_t>(k), out_knn.end(), cmp_pair);
            out_knn.resize(k);
        } else {
            std::sort(out_knn.begin(), out_knn.end(), cmp_pair);
        }
    }

private:
    static int cell_index(double coord, double cmin, double step, int dim) noexcept {
        if (coord <= cmin) return 0;
        double rel = (coord - cmin) / step;
        if (!std::isfinite(rel)) return dim - 1;
        if (rel >= static_cast<double>(dim - 1)) return dim - 1;
        return std::clamp(static_cast<int>(rel), 0, dim - 1);
    }

    const std::vector<SurveyPoint>& pts_;
    double xmin_ = 0.0, xmax_ = 0.0, ymin_ = 0.0, ymax_ = 0.0;
    double cw_ = 1.0, ch_ = 1.0, min_cell_ = 1.0;
    int gx_ = 1, gy_ = 1;
    std::vector<std::vector<size_t>> cells_;
};

} // namespace

GradeOptimizationResult optimize_grade_cost(
    const TINEarthworkCalculator& base_calc,
    const HaulCostParams& costs,
    const GradeOptConstraints& constraints) {
    auto t0 = std::chrono::steady_clock::now();

    if (base_calc.points().size() < 3) {
        throw std::runtime_error("至少需要 3 个测量点才能执行设计面费用优化");
    }

    TINEarthworkCalculator work_calc = base_calc;
    if (!work_calc.has_tin()) {
        work_calc.build_tin();
    }

    const HaulCostParams clean_costs = sanitize_haul_costs(costs);
    const double max_sx = std::isfinite(constraints.max_slope_x)
                              ? std::max(0.0, std::abs(constraints.max_slope_x))
                              : 5.0;
    const double max_sy = std::isfinite(constraints.max_slope_y)
                              ? std::max(0.0, std::abs(constraints.max_slope_y))
                              : 5.0;
    const double max_diag = std::hypot(max_sx, max_sy);
    const double min_drain = (std::isfinite(constraints.min_drain_slope_pct) && constraints.min_drain_slope_pct > 1e-6)
                                 ? std::min(std::abs(constraints.min_drain_slope_pct), max_diag)
                                 : 0.0;
    std::vector<ControlPointConstraint> valid_cps;
    valid_cps.reserve(constraints.control_points.size());
    for (const auto& cp : constraints.control_points) {
        if (!std::isfinite(cp.x) || !std::isfinite(cp.y) || !std::isfinite(cp.target_z)) continue;
        ControlPointConstraint clean = cp;
        clean.max_dev_m = std::isfinite(cp.max_dev_m) ? std::max(0.0, cp.max_dev_m) : 0.10;
        clean.weight = std::isfinite(cp.weight) ? std::max(0.0, cp.weight) : 80000.0;
        valid_cps.push_back(std::move(clean));
    }
    const bool has_hard_constraints = (min_drain > 1e-6) || !valid_cps.empty();
    const int cols = std::clamp(constraints.haul_cols, 1, 8);
    const int rows = std::clamp(constraints.haul_rows, 1, 8);
    const int budget = std::clamp(constraints.max_evals, 24, 5000);

    BalanceResult bal = solve_balance_elevation(work_calc, work_calc.soil_factors());
    const auto& wpts = work_calc.points();
    const double ox0 = wpts[0].x;
    const double oy0 = wpts[0].y;
    double cx_off = 0.0, cy_off = 0.0;
    for (const auto& p : wpts) {
        cx_off += (p.x - ox0);
        cy_off += (p.y - oy0);
    }
    double cx = ox0 + cx_off / static_cast<double>(wpts.size());
    double cy = oy0 + cy_off / static_cast<double>(wpts.size());

    PlaneDesign flat_plane{cx, cy, bal.elevation, 0.0, 0.0};
    GradePlanSummary flat_summary = evaluate_plane_plan(
        work_calc, flat_plane, clean_costs, cols, rows, "平场平衡水平面");

    PlaneBalanceResult bf_raw = solve_best_fit_plane(work_calc, work_calc.soil_factors());
    double bf_sx = std::isfinite(bf_raw.plane.slope_x) ? std::clamp(bf_raw.plane.slope_x, -max_sx, max_sx) : 0.0;
    double bf_sy = std::isfinite(bf_raw.plane.slope_y) ? std::clamp(bf_raw.plane.slope_y, -max_sy, max_sy) : 0.0;
    PlaneBalanceResult bf_clamped = solve_balance_plane(
        work_calc, bf_raw.plane.x0, bf_raw.plane.y0, bf_sx, bf_sy, work_calc.soil_factors());
    GradePlanSummary bf_summary = evaluate_plane_plan(
        work_calc, bf_clamped.plane, clean_costs, cols, rows, "最小二乘最优斜面");

    const double x0 = bf_clamped.plane.x0;
    const double y0 = bf_clamped.plane.y0;
    double z_min = std::min({bal.natural_min, bal.elevation, bf_clamped.plane.h0});
    double z_max = std::max({bal.natural_max, bal.elevation, bf_clamped.plane.h0});
    double h_span = std::max(1.0, z_max - z_min);
    double h_lo = z_min - 0.5 * h_span;
    double h_hi = z_max + 0.5 * h_span;
    for (const auto& cp : valid_cps) {
        double max_slope_shift = (max_sx / 100.0) * std::abs(cp.x - x0) +
                                 (max_sy / 100.0) * std::abs(cp.y - y0);
        if (std::isfinite(max_slope_shift)) {
            h_lo = std::min(h_lo, cp.target_z - max_slope_shift - 0.5 * h_span);
            h_hi = std::max(h_hi, cp.target_z + max_slope_shift + 0.5 * h_span);
        }
    }

    struct Vec3Param {
        double h0, sx, sy;
    };

    auto clamp_param = [&](Vec3Param v) -> Vec3Param {
        if (!std::isfinite(v.h0)) v.h0 = bal.elevation;
        if (!std::isfinite(v.sx)) v.sx = 0.0;
        if (!std::isfinite(v.sy)) v.sy = 0.0;
        v.h0 = std::clamp(v.h0, h_lo, h_hi);
        v.sx = std::clamp(v.sx, -max_sx, max_sx);
        v.sy = std::clamp(v.sy, -max_sy, max_sy);
        return v;
    };

    auto same_param = [](const Vec3Param& a, const Vec3Param& b) -> bool {
        return std::abs(a.h0 - b.h0) < 1e-12 &&
               std::abs(a.sx - b.sx) < 1e-12 &&
               std::abs(a.sy - b.sy) < 1e-12;
    };

    auto constraint_penalty = [&](const PlaneDesign& pl) -> double {
        double pen = 0.0;
        if (min_drain > 1e-6) {
            double sp = std::hypot(pl.slope_x, pl.slope_y);
            if (sp < min_drain) {
                double def = min_drain - sp;
                pen += 1e7 * def * def + 2e5 * def;
            }
        }
        for (const auto& cp : valid_cps) {
            double err = std::abs(pl.elevation(cp.x, cp.y) - cp.target_z);
            double tol = cp.max_dev_m;
            if (err > tol) {
                double ex = err - tol;
                double eff_w = std::max({cp.weight, 5e5, std::isfinite(flat_summary.total_cost) ? flat_summary.total_cost * 2.0 : 0.0});
                pen += eff_w * (20.0 * ex * ex + 2.0 * ex);
            }
        }
        return pen;
    };

    int evals = 0;
    GradePlanSummary best_summary = (bf_summary.total_cost <= flat_summary.total_cost)
                                      ? bf_summary
                                      : flat_summary;
    best_summary.label = "AI 联合费用最优斜面";

    FastPlaneCostEvaluator fast_eval(work_calc, clean_costs, cols, rows);
    Vec3Param best_vec{best_summary.plane.h0, best_summary.plane.slope_x, best_summary.plane.slope_y};
    double best_fast_cost = has_hard_constraints ? std::numeric_limits<double>::infinity() : best_summary.total_cost;

    auto eval_vec = [&](const Vec3Param& raw_v) -> double {
        Vec3Param v = clamp_param(raw_v);
        PlaneDesign pl{x0, y0, v.h0, v.sx, v.sy};
        double c = fast_eval.eval(pl) + constraint_penalty(pl);
        ++evals;
        if (!std::isfinite(c)) {
            return std::numeric_limits<double>::infinity();
        }
        if (c < best_fast_cost) {
            best_fast_cost = c;
            best_vec = v;
        }
        return c;
    };

    std::vector<Vec3Param> starts = {
        {bf_clamped.plane.h0, bf_sx, bf_sy},
        {bf_raw.plane.h0, bf_sx, bf_sy},
        {bal.elevation, 0.0, 0.0},
        {bf_clamped.plane.h0 + 0.08 * h_span, bf_sx, bf_sy},
        {bf_clamped.plane.h0 - 0.08 * h_span, bf_sx, bf_sy},
    };
    if (min_drain > 1e-6) {
        double h_ref = bf_clamped.plane.h0;
        if (max_sx >= min_drain) {
            starts.push_back({h_ref, min_drain, 0.0});
            starts.push_back({h_ref, -min_drain, 0.0});
        }
        if (max_sy >= min_drain) {
            starts.push_back({h_ref, 0.0, min_drain});
            starts.push_back({h_ref, 0.0, -min_drain});
        }
        double bf_norm = std::hypot(bf_sx, bf_sy);
        if (bf_norm > 1e-6) {
            double sc = min_drain / bf_norm;
            starts.push_back({h_ref, bf_sx * sc, bf_sy * sc});
        } else if (max_sx > 1e-6 || max_sy > 1e-6) {
            double diag = min_drain / std::sqrt(2.0);
            starts.push_back({h_ref, std::min(diag, max_sx), std::min(diag, max_sy)});
        }
    }
    if (!valid_cps.empty()) {
        const auto& cp0 = valid_cps.front();
        double h_cp_bf = cp0.target_z - (bf_sx / 100.0) * (cp0.x - x0) - (bf_sy / 100.0) * (cp0.y - y0);
        starts.push_back({h_cp_bf, bf_sx, bf_sy});
        starts.push_back({cp0.target_z, 0.0, 0.0});
        if (min_drain > 1e-6 && max_sx >= min_drain) {
            double h_cp_dx = cp0.target_z - (min_drain / 100.0) * (cp0.x - x0);
            starts.push_back({h_cp_dx, min_drain, 0.0});
        }
        if (min_drain > 1e-6 && max_sy >= min_drain) {
            double h_cp_dy = cp0.target_z - (min_drain / 100.0) * (cp0.y - y0);
            starts.push_back({h_cp_dy, 0.0, min_drain});
        }
        if (valid_cps.size() >= 2) {
            double cp_z_avg = 0.0;
            for (const auto& cp : valid_cps) cp_z_avg += cp.target_z;
            cp_z_avg /= static_cast<double>(valid_cps.size());
            starts.push_back({cp_z_avg, bf_sx, bf_sy});
            const auto& cp1 = valid_cps[1];
            double dx_cp = cp1.x - cp0.x;
            double dy_cp = cp1.y - cp0.y;
            double d2_cp = dx_cp * dx_cp + dy_cp * dy_cp;
            if (d2_cp > 1e-6) {
                double dz_cp = cp1.target_z - cp0.target_z;
                double sx_cp = std::clamp((dz_cp * dx_cp / d2_cp) * 100.0, -max_sx, max_sx);
                double sy_cp = std::clamp((dz_cp * dy_cp / d2_cp) * 100.0, -max_sy, max_sy);
                double h_cp_fit = cp0.target_z - (sx_cp / 100.0) * (cp0.x - x0) - (sy_cp / 100.0) * (cp0.y - y0);
                starts.push_back({h_cp_fit, sx_cp, sy_cp});
            }
        }
    }

    Vec3Param cur{best_vec.h0, best_vec.sx, best_vec.sy};
    double cur_cost = std::numeric_limits<double>::infinity();
    for (const auto& st : starts) {
        if (evals >= budget) break;
        double c = eval_vec(st);
        if (c < cur_cost) {
            cur_cost = c;
            cur = clamp_param(st);
        }
    }

    double step_h = std::max(0.15, 0.15 * h_span);
    double step_s = std::max(0.10, 0.25 * std::max(max_sx, max_sy));
    if (max_sx <= 1e-6 && max_sy <= 1e-6) step_s = 0.0;

    for (int round = 0; round < 6 && evals + 2 <= budget; ++round) {
        bool improved = false;
        const std::array<Vec3Param, 6> dirs = {{
            {step_h, 0.0, 0.0},
            {-step_h, 0.0, 0.0},
            {0.0, (max_sx > 1e-6) ? step_s : 0.0, 0.0},
            {0.0, (max_sx > 1e-6) ? -step_s : 0.0, 0.0},
            {0.0, 0.0, (max_sy > 1e-6) ? step_s : 0.0},
            {0.0, 0.0, (max_sy > 1e-6) ? -step_s : 0.0},
        }};
        for (const auto& d : dirs) {
            if (d.sx == 0.0 && d.sy == 0.0 && d.h0 == 0.0) continue;
            if (evals >= budget) break;
            Vec3Param cand = clamp_param({cur.h0 + d.h0, cur.sx + d.sx, cur.sy + d.sy});
            if (same_param(cand, cur)) continue;
            double c = eval_vec(cand);
            if (c + 1e-6 < cur_cost) {
                cur = cand;
                cur_cost = c;
                improved = true;
            }
        }
        if (!improved) {
            step_h *= 0.45;
            step_s *= 0.45;
            if (step_h < 0.01 && step_s < 0.01) break;
        }
    }

    if (max_sx <= 1e-9 && max_sy <= 1e-9) {
        // 零坡度约束下的 1D 黄金分割精炼（避免退化 3D 单纯形浪费求值）
        double a = std::max(h_lo, cur.h0 - std::max(0.05, step_h));
        double b = std::min(h_hi, cur.h0 + std::max(0.05, step_h));
        constexpr double kInvPhi = 0.6180339887498949;
        double c1 = b - kInvPhi * (b - a);
        double c2 = a + kInvPhi * (b - a);
        if (evals + 2 <= budget && b - a > 1e-4) {
            double f1 = eval_vec({c1, 0.0, 0.0});
            double f2 = eval_vec({c2, 0.0, 0.0});
            while (evals < budget && (b - a) > 1e-4) {
                if (f1 < f2) {
                    b = c2;
                    c2 = c1;
                    f2 = f1;
                    c1 = b - kInvPhi * (b - a);
                    f1 = eval_vec({c1, 0.0, 0.0});
                } else {
                    a = c1;
                    c1 = c2;
                    f1 = f2;
                    c2 = a + kInvPhi * (b - a);
                    f2 = eval_vec({c2, 0.0, 0.0});
                }
            }
        }
    } else if (((max_sx <= 1e-9) != (max_sy <= 1e-9)) && evals + 8 <= budget) {
        // 单向坡度约束下的满秩 2D 单纯形精炼（避免退化 3D 单纯形重复顶点停滞）
        const bool active_x = (max_sx > 1e-9);
        const double active_max = active_x ? max_sx : max_sy;
        struct Vertex2 {
            Vec3Param p;
            double f;
        };
        auto make_p = [&](double h0, double s) -> Vec3Param {
            return clamp_param({h0, active_x ? s : 0.0, active_x ? 0.0 : s});
        };
        double cur_s = active_x ? cur.sx : cur.sy;
        double dh = std::max(0.05, step_h);
        double ds = std::max(0.03, std::min(step_s, active_max * 0.25));
        Vec3Param p1 = make_p(cur.h0 + dh, cur_s);
        if (std::abs(p1.h0 - cur.h0) < 1e-6) p1 = make_p(cur.h0 - dh, cur_s);
        Vec3Param p2 = make_p(cur.h0, cur_s + ds);
        double p2_s = active_x ? p2.sx : p2.sy;
        if (std::abs(p2_s - cur_s) < 1e-6) p2 = make_p(cur.h0, cur_s - ds);

        std::array<Vertex2, 3> simp = {{
            {cur, cur_cost},
            {p1, same_param(p1, cur) ? cur_cost : eval_vec(p1)},
            {p2, same_param(p2, cur) ? cur_cost : eval_vec(p2)},
        }};

        while (evals + 3 <= budget) {
            std::sort(simp.begin(), simp.end(), [](const Vertex2& a, const Vertex2& b) {
                return a.f < b.f;
            });
            if (!std::isfinite(simp[0].f)) break;
            if (std::isfinite(simp[2].f) && simp[2].f - simp[0].f < 1e-2) break;
            double max_param_diff = 0.0;
            for (int i = 1; i < 3; ++i) {
                max_param_diff = std::max({
                    max_param_diff,
                    std::abs(simp[i].p.h0 - simp[0].p.h0),
                    std::abs(simp[i].p.sx - simp[0].p.sx),
                    std::abs(simp[i].p.sy - simp[0].p.sy)
                });
            }
            if (max_param_diff < 1e-5) break;

            Vec3Param cen{
                0.5 * (simp[0].p.h0 + simp[1].p.h0),
                0.5 * (simp[0].p.sx + simp[1].p.sx),
                0.5 * (simp[0].p.sy + simp[1].p.sy),
            };
            Vec3Param xr = clamp_param({
                2.0 * cen.h0 - simp[2].p.h0,
                2.0 * cen.sx - simp[2].p.sx,
                2.0 * cen.sy - simp[2].p.sy,
            });
            double fr = eval_vec(xr);
            if (fr < simp[0].f) {
                Vec3Param xe = clamp_param({
                    cen.h0 + 2.0 * (xr.h0 - cen.h0),
                    cen.sx + 2.0 * (xr.sx - cen.sx),
                    cen.sy + 2.0 * (xr.sy - cen.sy),
                });
                double fe = eval_vec(xe);
                simp[2] = (fe < fr) ? Vertex2{xe, fe} : Vertex2{xr, fr};
            } else if (fr < simp[1].f) {
                simp[2] = {xr, fr};
            } else {
                Vec3Param xc = (fr < simp[2].f)
                    ? clamp_param({
                          cen.h0 + 0.5 * (xr.h0 - cen.h0),
                          cen.sx + 0.5 * (xr.sx - cen.sx),
                          cen.sy + 0.5 * (xr.sy - cen.sy),
                      })
                    : clamp_param({
                          cen.h0 + 0.5 * (simp[2].p.h0 - cen.h0),
                          cen.sx + 0.5 * (simp[2].p.sx - cen.sx),
                          cen.sy + 0.5 * (simp[2].p.sy - cen.sy),
                      });
                double fc = eval_vec(xc);
                if (fc < std::min(fr, simp[2].f)) {
                    simp[2] = {xc, fc};
                } else {
                    for (int i = 1; i < 3 && evals < budget; ++i) {
                        simp[i].p = clamp_param({
                            0.5 * (simp[0].p.h0 + simp[i].p.h0),
                            0.5 * (simp[0].p.sx + simp[i].p.sx),
                            0.5 * (simp[0].p.sy + simp[i].p.sy),
                        });
                        simp[i].f = eval_vec(simp[i].p);
                    }
                }
            }
        }
    } else if (evals + 12 <= budget) {
        struct Vertex {
            Vec3Param p;
            double f;
        };
        std::array<Vertex, 4> simp;
        simp[0] = {cur, cur_cost};
        double dh = std::max(0.05, step_h);
        double dsx = (max_sx > 1e-6) ? std::max(0.03, std::min(step_s, max_sx * 0.25)) : 0.0;
        double dsy = (max_sy > 1e-6) ? std::max(0.03, std::min(step_s, max_sy * 0.25)) : 0.0;

        Vec3Param p1 = clamp_param({cur.h0 + dh, cur.sx, cur.sy});
        if (std::abs(p1.h0 - cur.h0) < 1e-6) p1 = clamp_param({cur.h0 - dh, cur.sx, cur.sy});
        Vec3Param p2 = clamp_param({cur.h0, cur.sx + dsx, cur.sy});
        if (dsx > 0.0 && std::abs(p2.sx - cur.sx) < 1e-6) p2 = clamp_param({cur.h0, cur.sx - dsx, cur.sy});
        Vec3Param p3 = clamp_param({cur.h0, cur.sx, cur.sy + dsy});
        if (dsy > 0.0 && std::abs(p3.sy - cur.sy) < 1e-6) p3 = clamp_param({cur.h0, cur.sx, cur.sy - dsy});

        simp[1] = {p1, same_param(p1, cur) ? cur_cost : eval_vec(p1)};
        simp[2] = {p2, same_param(p2, cur) ? cur_cost : eval_vec(p2)};
        simp[3] = {p3, same_param(p3, cur) ? cur_cost : eval_vec(p3)};

        while (evals + 4 <= budget) {
            std::sort(simp.begin(), simp.end(), [](const Vertex& a, const Vertex& b) {
                return a.f < b.f;
            });
            if (!std::isfinite(simp[0].f)) break;
            if (std::isfinite(simp[3].f) && simp[3].f - simp[0].f < 1e-2) break;
            double max_param_diff = 0.0;
            for (int i = 1; i < 4; ++i) {
                max_param_diff = std::max({
                    max_param_diff,
                    std::abs(simp[i].p.h0 - simp[0].p.h0),
                    std::abs(simp[i].p.sx - simp[0].p.sx),
                    std::abs(simp[i].p.sy - simp[0].p.sy)
                });
            }
            if (max_param_diff < 1e-5) break;

            Vec3Param cen{
                (simp[0].p.h0 + simp[1].p.h0 + simp[2].p.h0) / 3.0,
                (simp[0].p.sx + simp[1].p.sx + simp[2].p.sx) / 3.0,
                (simp[0].p.sy + simp[1].p.sy + simp[2].p.sy) / 3.0,
            };
            Vec3Param xr = clamp_param({
                2.0 * cen.h0 - simp[3].p.h0,
                2.0 * cen.sx - simp[3].p.sx,
                2.0 * cen.sy - simp[3].p.sy,
            });
            double fr = eval_vec(xr);
            if (fr < simp[0].f) {
                Vec3Param xe = clamp_param({
                    cen.h0 + 2.0 * (xr.h0 - cen.h0),
                    cen.sx + 2.0 * (xr.sx - cen.sx),
                    cen.sy + 2.0 * (xr.sy - cen.sy),
                });
                double fe = eval_vec(xe);
                simp[3] = (fe < fr) ? Vertex{xe, fe} : Vertex{xr, fr};
            } else if (fr < simp[2].f) {
                simp[3] = {xr, fr};
            } else {
                Vec3Param xc = (fr < simp[3].f)
                    ? clamp_param({
                          cen.h0 + 0.5 * (xr.h0 - cen.h0),
                          cen.sx + 0.5 * (xr.sx - cen.sx),
                          cen.sy + 0.5 * (xr.sy - cen.sy),
                      })
                    : clamp_param({
                          cen.h0 + 0.5 * (simp[3].p.h0 - cen.h0),
                          cen.sx + 0.5 * (simp[3].p.sx - cen.sx),
                          cen.sy + 0.5 * (simp[3].p.sy - cen.sy),
                      });
                double fc = eval_vec(xc);
                if (fc < std::min(fr, simp[3].f)) {
                    simp[3] = {xc, fc};
                } else {
                    for (int i = 1; i < 4 && evals < budget; ++i) {
                        simp[i].p = clamp_param({
                            0.5 * (simp[0].p.h0 + simp[i].p.h0),
                            0.5 * (simp[0].p.sx + simp[i].p.sx),
                            0.5 * (simp[0].p.sy + simp[i].p.sy),
                        });
                        simp[i].f = eval_vec(simp[i].p);
                    }
                }
            }
        }
    }

    if (min_drain > 1e-6 && std::hypot(best_vec.sx, best_vec.sy) < min_drain) {
        double sp = std::hypot(best_vec.sx, best_vec.sy);
        double target = std::min(max_diag, min_drain + 1e-4);
        if (sp > 1e-6) {
            double sc = target / sp;
            best_vec = clamp_param({best_vec.h0, best_vec.sx * sc, best_vec.sy * sc});
        } else if (max_sx >= min_drain) {
            best_vec.sx = std::min(max_sx, target);
        } else if (max_sy >= min_drain) {
            best_vec.sy = std::min(max_sy, target);
        } else {
            best_vec.sx = max_sx;
            best_vec.sy = max_sy;
        }
        if (std::hypot(best_vec.sx, best_vec.sy) + 1e-9 < min_drain) {
            double sx_sign = (best_vec.sx < 0.0) ? -1.0 : 1.0;
            double sy_sign = (best_vec.sy < 0.0) ? -1.0 : 1.0;
            if (max_sx >= max_sy) {
                double ax = std::min(max_sx, std::max(std::abs(best_vec.sx), target));
                double rem = std::sqrt(std::max(0.0, target * target - ax * ax));
                double ay = std::min(max_sy, std::max(std::abs(best_vec.sy), rem));
                best_vec.sx = sx_sign * ax;
                best_vec.sy = sy_sign * ay;
            } else {
                double ay = std::min(max_sy, std::max(std::abs(best_vec.sy), target));
                double rem = std::sqrt(std::max(0.0, target * target - ay * ay));
                double ax = std::min(max_sx, std::max(std::abs(best_vec.sx), rem));
                best_vec.sx = sx_sign * ax;
                best_vec.sy = sy_sign * ay;
            }
            best_vec = clamp_param(best_vec);
        }
    }
    if (valid_cps.size() == 1) {
        const auto& cp0 = valid_cps.front();
        PlaneDesign tmp{x0, y0, best_vec.h0, best_vec.sx, best_vec.sy};
        double diff = tmp.elevation(cp0.x, cp0.y) - cp0.target_z;
        double tol = cp0.max_dev_m;
        if (std::abs(diff) > tol) {
            double shift = std::copysign(std::abs(diff) - tol * 0.95, diff);
            best_vec = clamp_param({best_vec.h0 - shift, best_vec.sx, best_vec.sy});
        }
    }

    GradePlanSummary final_opt = evaluate_plane_plan(
        work_calc,
        PlaneDesign{x0, y0, best_vec.h0, best_vec.sx, best_vec.sy},
        clean_costs, cols, rows, "AI 联合费用最优斜面");
    if (std::isfinite(final_opt.total_cost) &&
        (has_hard_constraints || final_opt.total_cost <= best_summary.total_cost)) {
        best_summary = final_opt;
    }

    auto t1 = std::chrono::steady_clock::now();

    GradeOptimizationResult out;
    out.flat_balance = flat_summary;
    out.best_fit = bf_summary;
    out.optimized = best_summary;
    out.savings_vs_flat = flat_summary.total_cost - best_summary.total_cost;
    out.savings_pct_vs_flat = (flat_summary.total_cost > 1e-6)
                                ? (out.savings_vs_flat / flat_summary.total_cost * 100.0)
                                : 0.0;
    out.savings_vs_best_fit = bf_summary.total_cost - best_summary.total_cost;
    out.savings_pct_vs_best_fit = (bf_summary.total_cost > 1e-6)
                                    ? (out.savings_vs_best_fit / bf_summary.total_cost * 100.0)
                                    : 0.0;
    out.evaluations = evals;
    out.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
    out.converged = std::isfinite(best_summary.total_cost);
    return out;
}

SiteHealthReport detect_survey_anomalies(const std::vector<SurveyPoint>& points) {
    SiteHealthReport rep;
    const size_t n = points.size();
    rep.total_points = static_cast<int>(n);
    if (n == 0) {
        rep.health_score = 100;
        rep.summary = "当前暂无测点数据";
        return rep;
    }

    double zmin = std::numeric_limits<double>::infinity();
    double zmax = -std::numeric_limits<double>::infinity();
    double zsum = 0.0;
    size_t finite_z_cnt = 0;
    for (const auto& p : points) {
        if (!std::isfinite(p.z)) continue;
        zmin = std::min(zmin, p.z);
        zmax = std::max(zmax, p.z);
        zsum += p.z;
        ++finite_z_cnt;
    }
    double zmean = (finite_z_cnt > 0) ? (zsum / static_cast<double>(finite_z_cnt)) : 0.0;
    double zvar = 0.0;
    for (const auto& p : points) {
        if (!std::isfinite(p.z)) continue;
        double d = p.z - zmean;
        zvar += d * d;
    }
    rep.z_min = (finite_z_cnt > 0) ? zmin : 0.0;
    rep.z_max = (finite_z_cnt > 0) ? zmax : 0.0;
    rep.z_std = (finite_z_cnt > 0) ? std::sqrt(zvar / static_cast<double>(finite_z_cnt)) : 0.0;

    if (n < 5) {
        for (size_t i = 0; i < n; ++i) {
            const auto& p = points[i];
            if (!std::isfinite(p.x) || !std::isfinite(p.y)) {
                PointAnomaly a;
                a.point_index = static_cast<int>(i);
                a.point_id = p.id;
                a.x = 0.0;
                a.y = 0.0;
                a.z = std::isfinite(p.z) ? p.z : zmean;
                a.expected_z = zmean;
                a.residual = 0.0;
                a.z_score = 999.0;
                a.type = AnomalyType::CoordOutlier;
                a.severity = 2;
                a.reason = "非法非有限平面坐标 (NaN/Inf)";
                rep.anomalies.push_back(std::move(a));
            } else if (!std::isfinite(p.z)) {
                PointAnomaly a;
                a.point_index = static_cast<int>(i);
                a.point_id = p.id;
                a.x = p.x;
                a.y = p.y;
                a.z = zmean;
                a.expected_z = zmean;
                a.residual = 0.0;
                a.z_score = 999.0;
                a.type = AnomalyType::ElevationSpike;
                a.severity = 2;
                a.reason = "非法非有限高程值 (NaN/Inf)";
                rep.anomalies.push_back(std::move(a));
            }
        }
        if (rep.anomalies.empty()) {
            rep.summary = "测点数少于 5 个，跳过局部邻域异常诊断";
        } else {
            double ratio_pen = 120.0 * (static_cast<double>(rep.anomalies.size()) / static_cast<double>(n));
            int penalty = static_cast<int>(rep.anomalies.size()) * 6;
            rep.health_score = std::clamp(
                100 - std::min(75, std::max(penalty / 2, static_cast<int>(std::lround(ratio_pen)))),
                10, 100);
            std::ostringstream sum;
            sum << "检出 " << rep.anomalies.size() << " 个非法非有限测点（健康分 " << rep.health_score << "/100）";
            rep.summary = sum.str();
        }
        return rep;
    }

    const size_t K = std::min<size_t>(8, n - 1);
    std::vector<double> nn_dist(n, 0.0);
    std::vector<double> expected_z(n, 0.0);
    std::vector<double> residuals(n, 0.0);
    std::vector<bool> dup_conflict(n, false);
    std::vector<double> dup_ref_z(n, 0.0);
    std::vector<bool> non_finite_xy(n, false);
    std::vector<bool> non_finite_z(n, false);
    std::vector<double> valid_nn_dist;
    std::vector<double> valid_residuals;
    valid_nn_dist.reserve(n);
    valid_residuals.reserve(n);

    SpatialGrid2D grid(points);
    std::vector<std::pair<double, size_t>> buf;
    buf.reserve(32);

    for (size_t i = 0; i < n; ++i) {
        const auto& pi = points[i];
        if (!std::isfinite(pi.x) || !std::isfinite(pi.y)) {
            non_finite_xy[i] = true;
            expected_z[i] = zmean;
            residuals[i] = 0.0;
            continue;
        }
        bool dc = false;
        double dref = 0.0;
        grid.query_knn(i, K, buf, nn_dist[i], &dc, &dref);
        if (std::isfinite(nn_dist[i]) && nn_dist[i] > 0.0) {
            valid_nn_dist.push_back(nn_dist[i]);
        }
        if (dc) {
            dup_conflict[i] = true;
            dup_ref_z[i] = dref;
        }
        if (!std::isfinite(pi.z)) {
            non_finite_z[i] = true;
            expected_z[i] = buf.empty() ? zmean : predict_local_elevation_robust(points, i, buf);
            residuals[i] = 0.0;
            continue;
        }
        if (buf.empty()) {
            expected_z[i] = pi.z;
            residuals[i] = 0.0;
            continue;
        }
        expected_z[i] = predict_local_elevation_robust(points, i, buf);
        residuals[i] = pi.z - expected_z[i];
        if (!dc && std::isfinite(residuals[i])) {
            valid_residuals.push_back(residuals[i]);
        }
    }

    rep.median_spacing = valid_nn_dist.empty() ? 0.0 : median_of(valid_nn_dist);
    double nn_mad = valid_nn_dist.empty()
                        ? 0.0
                        : std::max(mad_sigma(valid_nn_dist, rep.median_spacing), 0.1 * rep.median_spacing);

    double med_res = valid_residuals.empty() ? 0.0 : median_of(valid_residuals);
    double res_mad = valid_residuals.empty() ? 0.04 : std::max(mad_sigma(valid_residuals, med_res), 0.04);

    // 结合整体高差尺度计算合理的物理显著门槛，避免极平坦或光滑波形地形把局部曲率误判成粗差
    double abs_thresh = std::max({0.45, 4.5 * res_mad});

    for (size_t i = 0; i < n; ++i) {
        const auto& p = points[i];
        if (non_finite_xy[i]) {
            PointAnomaly a;
            a.point_index = static_cast<int>(i);
            a.point_id = p.id;
            a.x = 0.0;
            a.y = 0.0;
            a.z = std::isfinite(p.z) ? p.z : zmean;
            a.expected_z = zmean;
            a.residual = 0.0;
            a.z_score = 999.0;
            a.type = AnomalyType::CoordOutlier;
            a.severity = 2;
            a.reason = "非法非有限平面坐标 (NaN/Inf)";
            rep.anomalies.push_back(std::move(a));
            continue;
        }
        if (non_finite_z[i]) {
            PointAnomaly a;
            a.point_index = static_cast<int>(i);
            a.point_id = p.id;
            a.x = p.x;
            a.y = p.y;
            a.z = expected_z[i];
            a.expected_z = expected_z[i];
            a.residual = 0.0;
            a.z_score = 999.0;
            a.type = AnomalyType::ElevationSpike;
            a.severity = 2;
            a.reason = "非法非有限高程值 (NaN/Inf)";
            rep.anomalies.push_back(std::move(a));
            continue;
        }
        if (dup_conflict[i]) {
            PointAnomaly a;
            a.point_index = static_cast<int>(i);
            a.point_id = p.id;
            a.x = p.x;
            a.y = p.y;
            a.z = p.z;
            a.expected_z = dup_ref_z[i];
            a.residual = p.z - dup_ref_z[i];
            double raw_zs = std::abs(a.residual) / res_mad;
            a.z_score = std::isfinite(raw_zs) ? raw_zs : 999.0;
            a.type = AnomalyType::NearDuplicate;
            a.severity = 2;
            std::ostringstream oss;
            oss << "同坐标重合点高程冲突（差值 " << std::fixed << std::setprecision(2)
                << a.residual << " m）";
            a.reason = oss.str();
            rep.anomalies.push_back(std::move(a));
            continue;
        }

        if (rep.median_spacing > 1e-6 &&
            nn_dist[i] > std::max(6.0 * rep.median_spacing, rep.median_spacing + 10.0 * nn_mad)) {
            PointAnomaly a;
            a.point_index = static_cast<int>(i);
            a.point_id = p.id;
            a.x = p.x;
            a.y = p.y;
            a.z = p.z;
            a.expected_z = expected_z[i];
            a.residual = residuals[i];
            double raw_zs = (nn_dist[i] - rep.median_spacing) / std::max(nn_mad, 1e-6);
            a.z_score = std::isfinite(raw_zs) ? raw_zs : 999.0;
            a.type = AnomalyType::CoordOutlier;
            a.severity = 2;
            std::ostringstream oss;
            oss << "孤立飞点：最近邻距 " << std::fixed << std::setprecision(1) << nn_dist[i]
                << " m（中位间距 " << rep.median_spacing << " m）";
            a.reason = oss.str();
            rep.anomalies.push_back(std::move(a));
            continue;
        }

        double dev = residuals[i] - med_res;
        double zs = std::abs(dev) / res_mad;
        if (!std::isfinite(zs)) zs = 999.0;
        if (zs > 5.0 && std::abs(residuals[i]) > abs_thresh) {
            PointAnomaly a;
            a.point_index = static_cast<int>(i);
            a.point_id = p.id;
            a.x = p.x;
            a.y = p.y;
            a.z = p.z;
            a.expected_z = expected_z[i];
            a.residual = residuals[i];
            a.z_score = zs;
            a.type = (residuals[i] > 0.0) ? AnomalyType::ElevationSpike : AnomalyType::ElevationPit;
            a.severity = (zs > 8.0) ? 2 : 1;
            std::ostringstream oss;
            oss << ((residuals[i] > 0.0) ? "高程突刺 +" : "高程深坑 ")
                << std::fixed << std::setprecision(2) << residuals[i]
                << " m（邻域预测 " << expected_z[i] << " m，Z=" << std::setprecision(1) << zs << "）";
            a.reason = oss.str();
            rep.anomalies.push_back(std::move(a));
        }
    }

    std::sort(rep.anomalies.begin(), rep.anomalies.end(), [](const PointAnomaly& a, const PointAnomaly& b) {
        if (a.z_score != b.z_score) return a.z_score > b.z_score;
        return a.point_index < b.point_index;
    });

    long long penalty = 0;
    for (const auto& a : rep.anomalies) {
        penalty += (a.severity >= 2) ? 6LL : 3LL;
    }
    int pen_half = static_cast<int>(std::min<long long>(75LL, penalty / 2LL));
    double ratio_pen = 120.0 * (static_cast<double>(rep.anomalies.size()) / static_cast<double>(n));
    rep.health_score = std::clamp(100 - std::min(75, std::max(pen_half, static_cast<int>(std::lround(ratio_pen)))), 10, 100);

    std::ostringstream sum;
    if (rep.anomalies.empty()) {
        sum << "测点质量优良（健康分 " << rep.health_score << "/100），未发现高程粗差或坐标飞点。";
    } else {
        sum << "检出 " << rep.anomalies.size() << " 个疑似异常测点（健康分 " << rep.health_score
            << "/100），建议在画布核查或一键局部插值修复。";
    }
    rep.summary = sum.str();
    return rep;
}

CleanPointsResult clean_survey_anomalies(
    const std::vector<SurveyPoint>& points,
    const SiteHealthReport& report,
    bool interpolate_z) {
    CleanPointsResult out;
    out.points = points;
    if (report.anomalies.empty()) return out;

    std::vector<int> action(points.size(), 0); // 0=keep, 1=repair_z, 2=drop
    std::vector<double> new_z(points.size(), 0.0);
    for (const auto& a : report.anomalies) {
        if (a.point_index < 0 || a.point_index >= static_cast<int>(points.size())) continue;
        const size_t idx = static_cast<size_t>(a.point_index);
        if (a.type == AnomalyType::CoordOutlier || a.type == AnomalyType::NearDuplicate ||
            !interpolate_z || !std::isfinite(a.expected_z)) {
            action[idx] = 2;
        } else if (action[idx] != 2) {
            action[idx] = 1;
            new_z[idx] = a.expected_z;
        }
    }

    std::vector<SurveyPoint> filtered;
    filtered.reserve(points.size());
    for (size_t i = 0; i < points.size(); ++i) {
        if (action[i] == 2) {
            ++out.removed_count;
            continue;
        }
        SurveyPoint p = points[i];
        if (action[i] == 1) {
            p.z = new_z[i];
            p.delta_z = std::isfinite(p.design_z) ? (p.z - p.design_z) : 0.0;
            ++out.repaired_count;
        }
        filtered.push_back(std::move(p));
    }
    out.points = std::move(filtered);
    return out;
}

namespace {

bool is_idw_boundary_id_pattern(const std::string& id) {
    if (id.empty()) return false;
    if ((id[0] == 'B' || id[0] == 'b') && id.size() >= 2) {
        bool all_digits = true;
        for (size_t i = 1; i < id.size(); ++i) {
            if (id[i] < '0' || id[i] > '9') {
                all_digits = false;
                break;
            }
        }
        if (all_digits) return true;
    }
    auto starts_ci = [&](const char* pref) {
        size_t m = 0;
        while (pref[m] != '\0') ++m;
        if (id.size() < m) return false;
        for (size_t i = 0; i < m; ++i) {
            char a = id[i], b = pref[i];
            if (a >= 'a' && a <= 'z') a = static_cast<char>(a - 'a' + 'A');
            if (b >= 'a' && b <= 'z') b = static_cast<char>(b - 'a' + 'A');
            if (a != b) return false;
        }
        return true;
    };
    if (starts_ci("EDGE") || starts_ci("BND") || starts_ci("BOUND")) return true;
    if (id.rfind("边口", 0) == 0 || id.rfind("边界", 0) == 0) return true;
    return false;
}

std::array<double, 3> integrate_barycentric_polygon(
    const std::vector<XY>& poly,
    const XY& p0,
    double e1x, double e1y,
    double e2x, double e2y,
    double inv_det) {
    std::array<double, 3> acc{0.0, 0.0, 0.0};
    if (poly.size() < 3) return acc;

    auto bary = [&](const XY& q) -> std::array<double, 3> {
        double rx = q.x - p0.x;
        double ry = q.y - p0.y;
        double l1 = (rx * e2y - ry * e2x) * inv_det;
        double l2 = (e1x * ry - e1y * rx) * inv_det;
        return {1.0 - l1 - l2, l1, l2};
    };

    const XY& q0 = poly[0];
    const auto b0 = bary(q0);
    double total_area = 0.0;
    for (size_t i = 1; i + 1 < poly.size(); ++i) {
        const XY& q1 = poly[i];
        const XY& q2 = poly[i + 1];
        double part = ((q1.x - q0.x) * (q2.y - q0.y) - (q2.x - q0.x) * (q1.y - q0.y)) * 0.5;
        total_area += part;
        const auto b1 = bary(q1);
        const auto b2 = bary(q2);
        double w = part / 3.0;
        acc[0] += w * (b0[0] + b1[0] + b2[0]);
        acc[1] += w * (b0[1] + b1[1] + b2[1]);
        acc[2] += w * (b0[2] + b1[2] + b2[2]);
    }
    if (total_area < 0.0) {
        acc[0] = -acc[0];
        acc[1] = -acc[1];
        acc[2] = -acc[2];
    }
    return acc;
}

std::array<double, 3> compute_correlated_quad_forms_3(
    const std::vector<SurveyPoint>& pts,
    const std::vector<int>& active_indices,
    const std::vector<double>& w_net,
    const std::vector<double>& w_cut,
    const std::vector<double>& w_fill,
    double corr_length_m,
    unsigned req_threads) {
    const size_t m = active_indices.size();
    double sum_net2 = 0.0, sum_cut2 = 0.0, sum_fill2 = 0.0;
    for (size_t i = 0; i < m; ++i) {
        sum_net2 += w_net[i] * w_net[i];
        sum_cut2 += w_cut[i] * w_cut[i];
        sum_fill2 += w_fill[i] * w_fill[i];
    }
    if (corr_length_m <= 0.0 || m <= 1) {
        return {sum_net2, sum_cut2, sum_fill2};
    }

    const double inv_L = 1.0 / corr_length_m;
    std::vector<double> ax(m), ay(m);
    for (size_t i = 0; i < m; ++i) {
        const auto& p = pts[static_cast<size_t>(active_indices[i])];
        ax[i] = p.x;
        ay[i] = p.y;
    }

    std::vector<double> row_net(m, 0.0);
    std::vector<double> row_cut(m, 0.0);
    std::vector<double> row_fill(m, 0.0);

    if (m <= 4000) {
        // 单遍融合三通道 (net/cut/fill) + 跨步均衡多线程，每对仅求一次 exp(-d/L) 且结果按行严格顺序归约（位级一致）
        const unsigned nt = detail::resolve_thread_count(req_threads, m, 64);
        detail::parallel_for_workers(nt, [&](unsigned tid, unsigned nthreads) {
            for (size_t i = tid; i < m; i += nthreads) {
                const double wn_i = w_net[i];
                const double wc_i = w_cut[i];
                const double wf_i = w_fill[i];
                if (wn_i == 0.0 && wc_i == 0.0 && wf_i == 0.0) continue;
                const double xi = ax[i];
                const double yi = ay[i];
                double rn = 0.0, rc = 0.0, rf = 0.0;
                for (size_t j = i + 1; j < m; ++j) {
                    const double wn_j = w_net[j];
                    const double wc_j = w_cut[j];
                    const double wf_j = w_fill[j];
                    if (wn_j == 0.0 && wc_j == 0.0 && wf_j == 0.0) continue;
                    const double dx = ax[j] - xi;
                    const double dy = ay[j] - yi;
                    const double d2 = dx * dx + dy * dy;
                    const double dist = std::isfinite(d2) ? std::sqrt(d2) : std::hypot(dx, dy);
                    const double k = exp_corr_kernel(dist, corr_length_m, inv_L);
                    rn += wn_j * k;
                    rc += wc_j * k;
                    rf += wf_j * k;
                }
                row_net[i] = 2.0 * wn_i * rn;
                row_cut[i] = 2.0 * wc_i * rc;
                row_fill[i] = 2.0 * wf_i * rf;
            }
        });
    } else {
        // 超大规模测点：基于相关截断半径 R = 8L 的空间哈希网格局部求积（截断误差 < 3.4e-4），三通道融合并行
        const double ref_x = ax[0];
        const double ref_y = ay[0];
        double max_abs_coord = 0.0;
        for (size_t i = 0; i < m; ++i) {
            max_abs_coord = std::max({max_abs_coord, std::abs(ax[i] - ref_x), std::abs(ay[i] - ref_y)});
        }
        const double cell_size = std::max({corr_length_m, max_abs_coord * 1e-6, 1e-12});
        const double inv_cell = 1.0 / cell_size;
        const double ratio_cells = (cell_size > corr_length_m) ? (8.0 * (corr_length_m / cell_size)) : 8.0;
        const long long search_r = std::clamp(static_cast<long long>(std::ceil(ratio_cells)), 1LL, 8LL);
        const bool use_cutoff2 = (corr_length_m <= 1e150);
        const double cutoff2 = use_cutoff2 ? (64.0 * corr_length_m * corr_length_m) : std::numeric_limits<double>::infinity();

        using CellKey = std::pair<long long, long long>;
        auto make_cell = [&](double x, double y) noexcept -> CellKey {
            double rx = (x - ref_x) * inv_cell;
            double ry = (y - ref_y) * inv_cell;
            long long cx = std::isfinite(rx) ? static_cast<long long>(std::floor(std::clamp(rx, -4.5e15, 4.5e15))) : 0LL;
            long long cy = std::isfinite(ry) ? static_cast<long long>(std::floor(std::clamp(ry, -4.5e15, 4.5e15))) : 0LL;
            return {cx, cy};
        };
        std::unordered_map<CellKey, std::vector<size_t>, PairLLHash> grid;
        grid.reserve(m * 2);
        for (size_t i = 0; i < m; ++i) {
            grid[make_cell(ax[i], ay[i])].push_back(i);
        }

        const unsigned nt = detail::resolve_thread_count(req_threads, m, 256);
        detail::parallel_for_workers(nt, [&](unsigned tid, unsigned nthreads) {
            for (size_t i = tid; i < m; i += nthreads) {
                const double wn_i = w_net[i];
                const double wc_i = w_cut[i];
                const double wf_i = w_fill[i];
                if (wn_i == 0.0 && wc_i == 0.0 && wf_i == 0.0) continue;
                const double xi = ax[i];
                const double yi = ay[i];
                const auto [cx, cy] = make_cell(xi, yi);
                double rn = 0.0, rc = 0.0, rf = 0.0;
                for (long long dy = -search_r; dy <= search_r; ++dy) {
                    for (long long dx = -search_r; dx <= search_r; ++dx) {
                        auto it = grid.find(CellKey{cx + dx, cy + dy});
                        if (it == grid.end()) continue;
                        for (size_t j : it->second) {
                            if (j <= i) continue;
                            const double wn_j = w_net[j];
                            const double wc_j = w_cut[j];
                            const double wf_j = w_fill[j];
                            if (wn_j == 0.0 && wc_j == 0.0 && wf_j == 0.0) continue;
                            double ddx = ax[j] - xi, ddy = ay[j] - yi;
                            double d2 = ddx * ddx + ddy * ddy;
                            if (!use_cutoff2 || d2 <= cutoff2) {
                                const double dist = std::isfinite(d2) ? std::sqrt(d2) : std::hypot(ddx, ddy);
                                const double k = exp_corr_kernel(dist, corr_length_m, inv_L);
                                rn += wn_j * k;
                                rc += wc_j * k;
                                rf += wf_j * k;
                            }
                        }
                    }
                }
                row_net[i] = 2.0 * wn_i * rn;
                row_cut[i] = 2.0 * wc_i * rc;
                row_fill[i] = 2.0 * wf_i * rf;
            }
        });
    }

    double q_net = sum_net2, q_cut = sum_cut2, q_fill = sum_fill2;
    for (size_t i = 0; i < m; ++i) {
        q_net += row_net[i];
        q_cut += row_cut[i];
        q_fill += row_fill[i];
    }
    return {
        std::isfinite(q_net) ? std::max(0.0, q_net) : 0.0,
        std::isfinite(q_cut) ? std::max(0.0, q_cut) : 0.0,
        std::isfinite(q_fill) ? std::max(0.0, q_fill) : 0.0
    };
}

struct DunavantPt {
    double l0;
    double l1;
    double l2;
    double w;
};

// 5 阶对称 7 点 Dunavant 三角形求积节点与权重（Dunavant 1985，全正权重、53-bit 闭式精度）
inline const std::array<DunavantPt, 7>& dunavant7_rule() noexcept {
    static const std::array<DunavantPt, 7> kRule = []() {
        const double s15 = std::sqrt(15.0);
        const double w0 = 9.0 / 40.0;
        const double w1 = (155.0 + s15) / 1200.0;
        const double a1 = (9.0 - 2.0 * s15) / 21.0;
        const double b1 = (6.0 + s15) / 21.0;
        const double w2 = (155.0 - s15) / 1200.0;
        const double a2 = (9.0 + 2.0 * s15) / 21.0;
        const double b2 = (6.0 - s15) / 21.0;
        constexpr double kThird = 1.0 / 3.0;
        return std::array<DunavantPt, 7>{{
            {kThird, kThird, kThird, w0},
            {a1, b1, b1, w1},
            {b1, a1, b1, w1},
            {b1, b1, a1, w1},
            {a2, b2, b2, w2},
            {b2, a2, b2, w2},
            {b2, b2, a2, w2}
        }};
    }();
    return kRule;
}

// 截断正态零线半波整流偏置 g(|μ|, σ) = E[max(0, -(μ+ε))] - max(0, -μ) = σ φ(|μ|/σ) - |μ| Φ(-|μ|/σ)
// 大信噪比区采用 Laplace Mills 比连分式，杜绝相消误差并严格保证非负
inline double half_wave_rect_excess(double abs_mu, double sigma) noexcept {
    if (!std::isfinite(abs_mu) || !std::isfinite(sigma) || sigma <= 1e-15) return 0.0;
    const double a = std::max(0.0, abs_mu);
    const double t = a / sigma;
    if (!std::isfinite(t) || t > 38.0) return 0.0;
    constexpr double kInvSqrt2Pi = 0.39894228040143267794;
    constexpr double kInvSqrt2 = 0.70710678118654752440;
    const double phi = kInvSqrt2Pi * std::exp(-0.5 * t * t);
    if (t <= 6.0) {
        const double tail = 0.5 * std::erfc(t * kInvSqrt2);
        return std::max(0.0, sigma * phi - a * tail);
    }
    double cf = 0.0;
    for (int k = 12; k >= 2; --k) {
        cf = static_cast<double>(k) / (t + cf);
    }
    const double u = 1.0 / (t + cf);
    return sigma * phi * (u / (t + u));
}

struct TriRectIntegral {
    double false_fill = 0.0;
    double local_sigma_area = 0.0;
};

inline TriRectIntegral integrate_rectification_subtri(
    const std::array<double, 3>& b0,
    const std::array<double, 3>& b1,
    const std::array<double, 3>& b2,
    double area,
    const double dz[3],
    const double cov[6],
    double meas_sigma,
    double datum_sigma) noexcept {
    const auto& rule = dunavant7_rule();
    double ff_sum = 0.0;
    double sig_sum = 0.0;
    for (const auto& q : rule) {
        const double l0 = q.l0 * b0[0] + q.l1 * b1[0] + q.l2 * b2[0];
        const double l1 = q.l0 * b0[1] + q.l1 * b1[1] + q.l2 * b2[1];
        const double l2 = 1.0 - l0 - l1;
        const double mu = l0 * dz[0] + l1 * dz[1] + l2 * dz[2];
        const double qvar = l0 * l0 * cov[0] + l1 * l1 * cov[1] + l2 * l2 * cov[2]
                          + 2.0 * (l0 * l1 * cov[3] + l0 * l2 * cov[4] + l1 * l2 * cov[5]);
        const double sig_loc = std::hypot(meas_sigma * std::sqrt(std::max(0.0, qvar)), datum_sigma);
        ff_sum += q.w * half_wave_rect_excess(std::abs(mu), sig_loc);
        sig_sum += q.w * sig_loc;
    }
    return {area * ff_sum, area * sig_sum};
}

TriRectIntegral integrate_rectification_polygon(
    const std::vector<XY>& poly,
    const XY& p0,
    double e1x, double e1y,
    double e2x, double e2y,
    double inv_det,
    const double dz[3],
    const double cov[6],
    double meas_sigma,
    double datum_sigma) noexcept {
    if (poly.size() < 3) return {};
    auto bary = [&](const XY& q) -> std::array<double, 3> {
        const double rx = q.x - p0.x;
        const double ry = q.y - p0.y;
        const double l1 = (rx * e2y - ry * e2x) * inv_det;
        const double l2 = (e1x * ry - e1y * rx) * inv_det;
        return {1.0 - l1 - l2, l1, l2};
    };
    const XY& q0 = poly[0];
    const auto b0 = bary(q0);
    double total_area = 0.0;
    double ff_acc = 0.0;
    double sig_acc = 0.0;
    for (size_t i = 1; i + 1 < poly.size(); ++i) {
        const XY& q1 = poly[i];
        const XY& q2 = poly[i + 1];
        const double part = ((q1.x - q0.x) * (q2.y - q0.y) - (q2.x - q0.x) * (q1.y - q0.y)) * 0.5;
        total_area += part;
        const auto b1 = bary(q1);
        const auto b2 = bary(q2);
        const auto sub = integrate_rectification_subtri(b0, b1, b2, part, dz, cov, meas_sigma, datum_sigma);
        ff_acc += sub.false_fill;
        sig_acc += sub.local_sigma_area;
    }
    if (total_area < 0.0) {
        ff_acc = -ff_acc;
        sig_acc = -sig_acc;
    }
    return {std::max(0.0, ff_acc), std::max(0.0, sig_acc)};
}

} // namespace

JacobianUncertaintyReport analyze_jacobian_uncertainty(
    const TINEarthworkCalculator& base_calc,
    const JacobianUncertaintyOptions& opts) {
    auto t0 = std::chrono::steady_clock::now();

    if (base_calc.points().size() < 3) {
        throw std::runtime_error("至少需要 3 个测点才能计算解析雅可比不确定度");
    }
    if (!std::isfinite(opts.measure_sigma_m) || opts.measure_sigma_m < 0.0 ||
        !std::isfinite(opts.datum_sigma_m) || opts.datum_sigma_m < 0.0 ||
        !std::isfinite(opts.corr_length_m) || opts.corr_length_m < 0.0 ||
        !std::isfinite(opts.idw_power) || !std::isfinite(opts.idw_reg_delta)) {
        throw std::runtime_error("不确定度参数包含非法或非有限数值");
    }

    TINEarthworkCalculator full_calc = base_calc;
    CalculationResult res = full_calc.has_tin()
                                ? full_calc.calculate_volumes()
                                : full_calc.run_full_calculation();

    const auto& pts = full_calc.points();
    const size_t n = pts.size();
    const auto& v2in = full_calc.vertex_to_input_index();
    const auto& outer_regions = full_calc.clipped_regions();
    const auto& hole_regions = full_calc.clipped_hole_regions();
    const XY origin = full_calc.local_origin();

    JacobianUncertaintyReport rep;
    rep.measure_sigma_m = opts.measure_sigma_m;
    rep.datum_sigma_m = opts.datum_sigma_m;
    rep.corr_length_m = opts.corr_length_m;
    rep.total_points = static_cast<int>(n);
    rep.raw_d_net_dz.assign(n, 0.0);
    rep.raw_d_cut_dz.assign(n, 0.0);
    rep.raw_d_fill_dz.assign(n, 0.0);

    auto map_vertex = [&](int v) -> int {
        if (v < 0) return -1;
        if (!v2in.empty()) {
            if (static_cast<size_t>(v) >= v2in.size()) return -1;
            int idx = v2in[static_cast<size_t>(v)];
            return (idx >= 0 && static_cast<size_t>(idx) < n) ? idx : -1;
        }
        return (static_cast<size_t>(v) < n) ? v : -1;
    };

    // 1. 解析体敏度 ∂V/∂z_i：基于 2D Leibniz 积分法则（零线上 h=0，动边界项恒为零）
    for (const auto& tri : res.triangles) {
        if (tri.is_boundary || tri.area <= 0.0) continue;

        const int idx[3] = {map_vertex(tri.v0), map_vertex(tri.v1), map_vertex(tri.v2)};
        const XY p0{tri.p0.x, tri.p0.y};
        const XY p1{tri.p1.x, tri.p1.y};
        const XY p2{tri.p2.x, tri.p2.y};
        const double e1x = p1.x - p0.x, e1y = p1.y - p0.y;
        const double e2x = p2.x - p0.x, e2y = p2.y - p0.y;
        const double det = e1x * e2y - e1y * e2x;
        if (std::abs(det) <= 1e-18) continue;
        const double inv_det = 1.0 / det;
        const double full_area = std::abs(det) * 0.5;
        const double dz[3] = {tri.p0.delta_z, tri.p1.delta_z, tri.p2.delta_z};

        const bool has_outer_clip = (outer_regions.find(tri.id) != outer_regions.end());
        std::array<double, 3> g_cut{0.0, 0.0, 0.0};
        std::array<double, 3> g_fill{0.0, 0.0, 0.0};
        std::array<double, 3> g_net{0.0, 0.0, 0.0};

        if (!has_outer_clip && !tri.is_mixed) {
            const double w = full_area / 3.0;
            g_net = {w, w, w};
            if (dz[0] > 0.0 || dz[1] > 0.0 || dz[2] > 0.0) {
                g_cut = {w, w, w};
            } else if (dz[0] < 0.0 || dz[1] < 0.0 || dz[2] < 0.0) {
                g_fill = {-w, -w, -w};
            }
        } else {
            if (!tri.cut_polygon.empty()) {
                auto ic = integrate_barycentric_polygon(tri.cut_polygon, p0, e1x, e1y, e2x, e2y, inv_det);
                for (int k = 0; k < 3; ++k) {
                    g_net[k] += ic[k];
                    if (tri.cut_volume > 0.0 || dz[0] > 0.0 || dz[1] > 0.0 || dz[2] > 0.0) {
                        g_cut[k] += ic[k];
                    }
                }
            }
            if (!tri.fill_polygon.empty()) {
                auto ifl = integrate_barycentric_polygon(tri.fill_polygon, p0, e1x, e1y, e2x, e2y, inv_det);
                for (int k = 0; k < 3; ++k) {
                    g_net[k] += ifl[k];
                    if (tri.fill_volume > 0.0 || dz[0] < 0.0 || dz[1] < 0.0 || dz[2] < 0.0) {
                        g_fill[k] -= ifl[k];
                    }
                }
            }
        }

        // 若该单元存在挖空扣除，直接在局部坐标系精确扣除挖空多边形（消除 CGCS2000 往返平移精度损失）
        auto hit = hole_regions.find(tri.id);
        if (hit != hole_regions.end()) {
            const XY lp0{p0.x - origin.x, p0.y - origin.y};
            std::vector<double> vals;
            for (const auto& hp_local : hit->second) {
                if (hp_local.size() < 3) continue;
                vals.clear();
                vals.reserve(hp_local.size());
                for (const auto& lp : hp_local) {
                    double rx = lp.x - lp0.x, ry = lp.y - lp0.y;
                    double l1 = (rx * e2y - ry * e2x) * inv_det;
                    double l2 = (e1x * ry - e1y * rx) * inv_det;
                    double l0 = 1.0 - l1 - l2;
                    vals.push_back(l0 * dz[0] + l1 * dz[1] + l2 * dz[2]);
                }
                auto h_all = integrate_barycentric_polygon(hp_local, lp0, e1x, e1y, e2x, e2y, inv_det);
                for (int k = 0; k < 3; ++k) g_net[k] -= h_all[k];

                auto [hcut_p, hcut_v] = clip_by_sign(hp_local, vals, true);
                if (hcut_p.size() >= 3) {
                    bool any_pos = false;
                    for (double v : hcut_v) if (v > 0.0) { any_pos = true; break; }
                    if (any_pos) {
                        auto ihc = integrate_barycentric_polygon(hcut_p, lp0, e1x, e1y, e2x, e2y, inv_det);
                        for (int k = 0; k < 3; ++k) g_cut[k] -= ihc[k];
                    }
                }
                auto [hfill_p, hfill_v] = clip_by_sign(hp_local, vals, false);
                if (hfill_p.size() >= 3) {
                    bool any_neg = false;
                    for (double v : hfill_v) if (v < 0.0) { any_neg = true; break; }
                    if (any_neg) {
                        auto ihf = integrate_barycentric_polygon(hfill_p, lp0, e1x, e1y, e2x, e2y, inv_det);
                        for (int k = 0; k < 3; ++k) g_fill[k] += ihf[k];
                    }
                }
            }
        }

        for (int k = 0; k < 3; ++k) {
            if (idx[k] >= 0) {
                if (std::isfinite(g_net[k])) rep.raw_d_net_dz[static_cast<size_t>(idx[k])] += g_net[k];
                if (std::isfinite(g_cut[k])) rep.raw_d_cut_dz[static_cast<size_t>(idx[k])] += g_cut[k];
                if (std::isfinite(g_fill[k])) rep.raw_d_fill_dz[static_cast<size_t>(idx[k])] += g_fill[k];
            }
        }
    }

    // 2. 识别或应用 IDW 边口加密点掩码，构建链式法则耦合雅可比 α_i = g_i + Σ_b B_{b,i} g_b
    std::vector<bool> is_bnd(n, false);
    if (opts.is_interpolated_boundary.size() == n) {
        is_bnd = opts.is_interpolated_boundary;
    } else if (opts.auto_detect_idw_boundary && full_calc.boundary().size() >= 3 && n >= 16) {
        constexpr double kBndCell = 1e2; // 10 mm cell for 5 mm tolerance lookup
        using BndKey = std::pair<long long, long long>;
        auto make_bkey = [&](double x, double y, BndKey& out_k) noexcept -> bool {
            double sx = (x - origin.x) * kBndCell;
            double sy = (y - origin.y) * kBndCell;
            if (!std::isfinite(sx) || !std::isfinite(sy) || std::abs(sx) > 4.5e15 || std::abs(sy) > 4.5e15) {
                return false;
            }
            out_k = {static_cast<long long>(std::llround(sx)), static_cast<long long>(std::llround(sy))};
            return true;
        };
        std::unordered_map<BndKey, std::vector<XY>, PairLLHash> bgrid;
        bgrid.reserve(full_calc.boundary().size() * 2);
        for (const auto& bp : full_calc.boundary()) {
            BndKey bk;
            if (make_bkey(bp.x, bp.y, bk)) {
                bgrid[bk].push_back(bp);
            }
        }
        int detected = 0;
        for (size_t i = 0; i < n; ++i) {
            if (!is_idw_boundary_id_pattern(pts[i].id)) continue;
            BndKey bk;
            if (!make_bkey(pts[i].x, pts[i].y, bk)) continue;
            bool on_bnd = false;
            for (long long dy = -1; dy <= 1 && !on_bnd; ++dy) {
                for (long long dx = -1; dx <= 1; ++dx) {
                    auto it = bgrid.find(BndKey{bk.first + dx, bk.second + dy});
                    if (it == bgrid.end()) continue;
                    for (const auto& bp : it->second) {
                        double ex = pts[i].x - bp.x, ey = pts[i].y - bp.y;
                        if (ex * ex + ey * ey <= 2.5e-5) { // <= 5 mm
                            on_bnd = true;
                            break;
                        }
                    }
                    if (on_bnd) break;
                }
            }
            if (on_bnd) {
                is_bnd[i] = true;
                ++detected;
            }
        }
        if (detected == 0 || static_cast<int>(n) - detected < 4) {
            std::fill(is_bnd.begin(), is_bnd.end(), false);
        }
    }

    std::vector<int> meas_indices;
    std::vector<int> bnd_indices;
    std::vector<int> point_to_bnd_row(n, -1);
    meas_indices.reserve(n);
    for (size_t i = 0; i < n; ++i) {
        if (is_bnd[i]) {
            point_to_bnd_row[i] = static_cast<int>(bnd_indices.size());
            bnd_indices.push_back(static_cast<int>(i));
        } else {
            meas_indices.push_back(static_cast<int>(i));
        }
    }
    if (meas_indices.empty()) {
        bnd_indices.clear();
        std::fill(point_to_bnd_row.begin(), point_to_bnd_row.end(), -1);
        meas_indices.resize(n);
        for (size_t i = 0; i < n; ++i) meas_indices[i] = static_cast<int>(i);
    }

    rep.measured_points = static_cast<int>(meas_indices.size());
    rep.idw_boundary_points = static_cast<int>(bnd_indices.size());
    rep.coupled_d_net_dz = rep.raw_d_net_dz;
    rep.coupled_d_cut_dz = rep.raw_d_cut_dz;
    rep.coupled_d_fill_dz = rep.raw_d_fill_dz;

    struct IdwEntry { int meas_idx; double frac; };
    std::vector<std::vector<IdwEntry>> idw_rows(bnd_indices.size());

    if (!bnd_indices.empty()) {
        const size_t nm = meas_indices.size();
        const size_t nb = bnd_indices.size();
        const int k_idw = std::clamp(opts.idw_k, 1, static_cast<int>(nm));
        const double p_pow = std::clamp(opts.idw_power, 0.5, 16.0);
        const double delta = std::max(1e-18, opts.idw_reg_delta);
        const bool pow_is_two = (std::abs(p_pow - 2.0) < 1e-12);

        const unsigned idw_threads = detail::resolve_thread_count(full_calc.num_threads(), nb, 32);

        detail::parallel_for_chunks(nb, idw_threads, [&](unsigned /*tid*/, size_t begin, size_t end) {
            std::vector<std::pair<double, int>> dists(nm);
            std::vector<double> bw(static_cast<size_t>(k_idw), 0.0);
            for (size_t b = begin; b < end; ++b) {
                const int bi = bnd_indices[b];
                if (rep.raw_d_net_dz[static_cast<size_t>(bi)] == 0.0 &&
                    rep.raw_d_cut_dz[static_cast<size_t>(bi)] == 0.0 &&
                    rep.raw_d_fill_dz[static_cast<size_t>(bi)] == 0.0) {
                    continue;
                }
                const auto& qb = pts[static_cast<size_t>(bi)];
                for (size_t j = 0; j < nm; ++j) {
                    const auto& pj = pts[static_cast<size_t>(meas_indices[j])];
                    double dx = qb.x - pj.x, dy = qb.y - pj.y;
                    double d2 = dx * dx + dy * dy;
                    dists[j] = {std::isfinite(d2) ? d2 : std::numeric_limits<double>::max(), meas_indices[j]};
                }
                if (static_cast<size_t>(k_idw) < nm) {
                    std::nth_element(dists.begin(), dists.begin() + k_idw, dists.end());
                    std::sort(dists.begin(), dists.begin() + k_idw);
                } else {
                    std::sort(dists.begin(), dists.end());
                }
                double wsum = 0.0;
                for (int r = 0; r < k_idw; ++r) {
                    double d2 = std::max(0.0, dists[static_cast<size_t>(r)].first);
                    double dp = pow_is_two ? d2 : std::pow(std::sqrt(d2), p_pow);
                    double w = std::isfinite(dp) ? (1.0 / (dp + delta)) : 0.0;
                    if (!std::isfinite(w)) w = 0.0;
                    bw[static_cast<size_t>(r)] = w;
                    wsum += w;
                }
                auto& row = idw_rows[b];
                if (std::isfinite(wsum) && wsum > 0.0) {
                    double inv_w = 1.0 / wsum;
                    row.reserve(static_cast<size_t>(k_idw));
                    for (int r = 0; r < k_idw; ++r) {
                        row.push_back({dists[static_cast<size_t>(r)].second, bw[static_cast<size_t>(r)] * inv_w});
                    }
                } else if (!dists.empty()) {
                    // 极端大距/高幂次下权重全下溢时回退到最近实测点，保持 Σfrac=1 与面积守恒
                    row.push_back({dists[0].second, 1.0});
                }
            }
        });

        for (size_t b = 0; b < nb; ++b) {
            const int bi = bnd_indices[b];
            const double gn = rep.raw_d_net_dz[static_cast<size_t>(bi)];
            const double gc = rep.raw_d_cut_dz[static_cast<size_t>(bi)];
            const double gf = rep.raw_d_fill_dz[static_cast<size_t>(bi)];
            rep.coupled_d_net_dz[static_cast<size_t>(bi)] = 0.0;
            rep.coupled_d_cut_dz[static_cast<size_t>(bi)] = 0.0;
            rep.coupled_d_fill_dz[static_cast<size_t>(bi)] = 0.0;
            for (const auto& e : idw_rows[b]) {
                const size_t mi = static_cast<size_t>(e.meas_idx);
                rep.coupled_d_net_dz[mi] += e.frac * gn;
                rep.coupled_d_cut_dz[mi] += e.frac * gc;
                rep.coupled_d_fill_dz[mi] += e.frac * gf;
            }
        }
    }

    // 3. 计算独立与耦合方差（含可选指数核空间相关与基准系统漂移）
    double raw_net_sq = 0.0;
    for (double v : rep.raw_d_net_dz) raw_net_sq += v * v;
    rep.raw_net_norm_m2 = std::sqrt(std::max(0.0, raw_net_sq));

    const size_t nm = meas_indices.size();
    std::vector<double> alpha_net(nm), alpha_cut(nm), alpha_fill(nm);
    double sum_net = 0.0, sum_cut = 0.0, sum_fill = 0.0;
    double coupled_net_sq = 0.0;
    for (size_t j = 0; j < nm; ++j) {
        size_t mi = static_cast<size_t>(meas_indices[j]);
        alpha_net[j] = std::isfinite(rep.coupled_d_net_dz[mi]) ? rep.coupled_d_net_dz[mi] : 0.0;
        alpha_cut[j] = std::isfinite(rep.coupled_d_cut_dz[mi]) ? rep.coupled_d_cut_dz[mi] : 0.0;
        alpha_fill[j] = std::isfinite(rep.coupled_d_fill_dz[mi]) ? rep.coupled_d_fill_dz[mi] : 0.0;
        coupled_net_sq += alpha_net[j] * alpha_net[j];
        sum_net += alpha_net[j];
        sum_cut += alpha_cut[j];
        sum_fill += alpha_fill[j];
    }
    rep.coupled_net_norm_m2 = std::sqrt(std::max(0.0, coupled_net_sq));
    rep.idw_amplification = (rep.raw_net_norm_m2 > 1e-12)
                                ? (rep.coupled_net_norm_m2 / rep.raw_net_norm_m2)
                                : 1.0;

    const auto [q_net, q_cut, q_fill] = compute_correlated_quad_forms_3(
        pts, meas_indices, alpha_net, alpha_cut, alpha_fill, opts.corr_length_m, full_calc.num_threads());

    constexpr double Z95 = 1.959964;

    rep.net_sigma_iid_m3 = opts.measure_sigma_m * rep.raw_net_norm_m2;
    rep.net_sigma_m3 = std::hypot(opts.measure_sigma_m * std::sqrt(std::max(0.0, q_net)),
                                  opts.datum_sigma_m * std::abs(sum_net));
    rep.cut_sigma_m3 = std::hypot(opts.measure_sigma_m * std::sqrt(std::max(0.0, q_cut)),
                                  opts.datum_sigma_m * std::abs(sum_cut));
    rep.fill_sigma_m3 = std::hypot(opts.measure_sigma_m * std::sqrt(std::max(0.0, q_fill)),
                                   opts.datum_sigma_m * std::abs(sum_fill));

    rep.net_ci95_iid_m3 = Z95 * rep.net_sigma_iid_m3;
    rep.net_ci95_m3 = Z95 * rep.net_sigma_m3;
    rep.cut_ci95_m3 = Z95 * rep.cut_sigma_m3;
    rep.fill_ci95_m3 = Z95 * rep.fill_sigma_m3;

    // 3b. 薄层零线半波整流截断正态解析期望（Fubini 定理 + 5 阶 7 点 Dunavant 求积）
    {
        const double mean_abs_depth_m = (res.computed_area > 1e-12)
                                            ? ((res.total_cut + res.total_fill) / res.computed_area)
                                            : 0.0;
        const double eff_sigma = std::hypot(opts.measure_sigma_m, opts.datum_sigma_m);
        rep.thin_layer_mean_depth_m = mean_abs_depth_m;
        rep.thin_layer_eta = (eff_sigma > 1e-12) ? (mean_abs_depth_m / eff_sigma) : 0.0;
        rep.thin_layer_safe = (eff_sigma <= 0.25 * mean_abs_depth_m + 1e-15);

        if (eff_sigma > 1e-15 && res.computed_area > 1e-12 && !res.triangles.empty()) {
            const bool has_corr = (opts.corr_length_m > 0.0);
            const double inv_L = has_corr ? (1.0 / opts.corr_length_m) : 0.0;
            const size_t nb = idw_rows.size();
            std::vector<double> bnd_self_var(nb, 1.0);
            for (size_t b = 0; b < nb; ++b) {
                const auto& row = idw_rows[b];
                if (row.empty()) continue;
                double v = 0.0;
                if (!has_corr) {
                    for (const auto& e : row) v += e.frac * e.frac;
                } else {
                    for (size_t i = 0; i < row.size(); ++i) {
                        v += row[i].frac * row[i].frac;
                        const auto& pi = pts[static_cast<size_t>(row[i].meas_idx)];
                        for (size_t j = i + 1; j < row.size(); ++j) {
                            const auto& pj = pts[static_cast<size_t>(row[j].meas_idx)];
                            const double k = exp_corr_kernel(
                                std::hypot(pi.x - pj.x, pi.y - pj.y), opts.corr_length_m, inv_L);
                            v += 2.0 * row[i].frac * row[j].frac * k;
                        }
                    }
                }
                bnd_self_var[b] = v;
            }

            auto bnd_row_of = [&](int vi) noexcept -> int {
                if (vi < 0 || static_cast<size_t>(vi) >= point_to_bnd_row.size()) return -1;
                const int r = point_to_bnd_row[static_cast<size_t>(vi)];
                return (r >= 0 && !idw_rows[static_cast<size_t>(r)].empty()) ? r : -1;
            };

            auto pair_cov = [&](int va, int vb, int ra, int rb, const XY& pa, const XY& pb) noexcept -> double {
                if (!has_corr) {
                    if (ra < 0 && rb < 0) {
                        return (va >= 0 && va == vb) ? 1.0 : 0.0;
                    }
                    if (ra >= 0 && rb < 0) {
                        if (vb < 0) return 0.0;
                        for (const auto& e : idw_rows[static_cast<size_t>(ra)]) {
                            if (e.meas_idx == vb) return e.frac;
                        }
                        return 0.0;
                    }
                    if (ra < 0 && rb >= 0) {
                        if (va < 0) return 0.0;
                        for (const auto& e : idw_rows[static_cast<size_t>(rb)]) {
                            if (e.meas_idx == va) return e.frac;
                        }
                        return 0.0;
                    }
                    double sum = 0.0;
                    const auto& row_a = idw_rows[static_cast<size_t>(ra)];
                    const auto& row_b = idw_rows[static_cast<size_t>(rb)];
                    for (const auto& ea : row_a) {
                        for (const auto& eb : row_b) {
                            if (ea.meas_idx == eb.meas_idx) {
                                sum += ea.frac * eb.frac;
                            }
                        }
                    }
                    return sum;
                }
                if (ra < 0 && rb < 0) {
                    return exp_corr_kernel(std::hypot(pa.x - pb.x, pa.y - pb.y), opts.corr_length_m, inv_L);
                }
                if (ra >= 0 && rb < 0) {
                    double sum = 0.0;
                    for (const auto& ea : idw_rows[static_cast<size_t>(ra)]) {
                        const auto& p_m = pts[static_cast<size_t>(ea.meas_idx)];
                        sum += ea.frac * exp_corr_kernel(
                                             std::hypot(p_m.x - pb.x, p_m.y - pb.y), opts.corr_length_m, inv_L);
                    }
                    return sum;
                }
                if (ra < 0 && rb >= 0) {
                    double sum = 0.0;
                    for (const auto& eb : idw_rows[static_cast<size_t>(rb)]) {
                        const auto& p_m = pts[static_cast<size_t>(eb.meas_idx)];
                        sum += eb.frac * exp_corr_kernel(
                                             std::hypot(pa.x - p_m.x, pa.y - p_m.y), opts.corr_length_m, inv_L);
                    }
                    return sum;
                }
                double sum = 0.0;
                const auto& row_a = idw_rows[static_cast<size_t>(ra)];
                const auto& row_b = idw_rows[static_cast<size_t>(rb)];
                for (const auto& ea : row_a) {
                    const auto& p_ma = pts[static_cast<size_t>(ea.meas_idx)];
                    for (const auto& eb : row_b) {
                        const auto& p_mb = pts[static_cast<size_t>(eb.meas_idx)];
                        sum += ea.frac * eb.frac *
                               exp_corr_kernel(std::hypot(p_ma.x - p_mb.x, p_ma.y - p_mb.y), opts.corr_length_m, inv_L);
                    }
                }
                return sum;
            };

            constexpr size_t kRectBlock = 1024;
            const size_t ntris = res.triangles.size();
            const size_t nblocks = (ntris + kRectBlock - 1) / kRectBlock;
            struct alignas(64) RectBlockAcc {
                double false_fill = 0.0;
                double local_sigma_area = 0.0;
            };
            std::vector<RectBlockAcc> rblocks(nblocks);
            const unsigned rthreads = detail::resolve_thread_count(full_calc.num_threads(), nblocks, 4);

            constexpr std::array<double, 3> kB0{1.0, 0.0, 0.0};
            constexpr std::array<double, 3> kB1{0.0, 1.0, 0.0};
            constexpr std::array<double, 3> kB2{0.0, 0.0, 1.0};

            detail::parallel_for_chunks(nblocks, rthreads, [&](unsigned /*tid*/, size_t b_beg, size_t b_end) {
                std::vector<double> hvals;
                for (size_t blk = b_beg; blk < b_end; ++blk) {
                    const size_t t_beg = blk * kRectBlock;
                    const size_t t_end = std::min(ntris, t_beg + kRectBlock);
                    double blk_ff = 0.0;
                    double blk_sig = 0.0;
                    for (size_t ti = t_beg; ti < t_end; ++ti) {
                        const auto& tri = res.triangles[ti];
                        if (tri.is_boundary || tri.area <= 0.0) continue;

                        const XY p0{tri.p0.x, tri.p0.y};
                        const XY p1{tri.p1.x, tri.p1.y};
                        const XY p2{tri.p2.x, tri.p2.y};
                        const double e1x = p1.x - p0.x, e1y = p1.y - p0.y;
                        const double e2x = p2.x - p0.x, e2y = p2.y - p0.y;
                        const double det = e1x * e2y - e1y * e2x;
                        if (std::abs(det) <= 1e-18) continue;
                        const double inv_det = 1.0 / det;
                        const double full_area = std::abs(det) * 0.5;
                        const double dz[3] = {tri.p0.delta_z, tri.p1.delta_z, tri.p2.delta_z};

                        const int idx[3] = {map_vertex(tri.v0), map_vertex(tri.v1), map_vertex(tri.v2)};
                        const int r0 = bnd_row_of(idx[0]);
                        const int r1 = bnd_row_of(idx[1]);
                        const int r2 = bnd_row_of(idx[2]);

                        double cov[6];
                        if (!has_corr && r0 < 0 && r1 < 0 && r2 < 0 &&
                            (idx[0] < 0 || (idx[0] != idx[1] && idx[0] != idx[2])) &&
                            (idx[1] < 0 || idx[1] != idx[2])) {
                            cov[0] = 1.0; cov[1] = 1.0; cov[2] = 1.0;
                            cov[3] = 0.0; cov[4] = 0.0; cov[5] = 0.0;
                        } else {
                            cov[0] = (r0 >= 0) ? bnd_self_var[static_cast<size_t>(r0)] : 1.0;
                            cov[1] = (r1 >= 0) ? bnd_self_var[static_cast<size_t>(r1)] : 1.0;
                            cov[2] = (r2 >= 0) ? bnd_self_var[static_cast<size_t>(r2)] : 1.0;
                            cov[3] = pair_cov(idx[0], idx[1], r0, r1, p0, p1);
                            cov[4] = pair_cov(idx[0], idx[2], r0, r2, p0, p2);
                            cov[5] = pair_cov(idx[1], idx[2], r1, r2, p1, p2);
                        }

                        const bool has_outer_clip = (!outer_regions.empty() && outer_regions.find(tri.id) != outer_regions.end());
                        double tri_ff = 0.0;
                        double tri_sig = 0.0;
                        if (!has_outer_clip && !tri.is_mixed) {
                            const auto sub = integrate_rectification_subtri(
                                kB0, kB1, kB2, full_area, dz, cov, opts.measure_sigma_m, opts.datum_sigma_m);
                            tri_ff = sub.false_fill;
                            tri_sig = sub.local_sigma_area;
                        } else {
                            if (tri.cut_polygon.size() >= 3) {
                                const auto sc = integrate_rectification_polygon(
                                    tri.cut_polygon, p0, e1x, e1y, e2x, e2y, inv_det, dz, cov,
                                    opts.measure_sigma_m, opts.datum_sigma_m);
                                tri_ff += sc.false_fill;
                                tri_sig += sc.local_sigma_area;
                            }
                            if (tri.fill_polygon.size() >= 3) {
                                const auto sf = integrate_rectification_polygon(
                                    tri.fill_polygon, p0, e1x, e1y, e2x, e2y, inv_det, dz, cov,
                                    opts.measure_sigma_m, opts.datum_sigma_m);
                                tri_ff += sf.false_fill;
                                tri_sig += sf.local_sigma_area;
                            }
                        }

                        if (!hole_regions.empty()) {
                            auto hit = hole_regions.find(tri.id);
                            if (hit != hole_regions.end()) {
                                const XY lp0{p0.x - origin.x, p0.y - origin.y};
                                for (const auto& hp_local : hit->second) {
                                    if (hp_local.size() < 3) continue;
                                    hvals.clear();
                                    hvals.reserve(hp_local.size());
                                    bool any_pos = false, any_neg = false;
                                    for (const auto& lp : hp_local) {
                                        const double rx = lp.x - lp0.x, ry = lp.y - lp0.y;
                                        const double l1 = (rx * e2y - ry * e2x) * inv_det;
                                        const double l2 = (e1x * ry - e1y * rx) * inv_det;
                                        const double l0 = 1.0 - l1 - l2;
                                        const double hv = l0 * dz[0] + l1 * dz[1] + l2 * dz[2];
                                        if (hv > 0.0) any_pos = true;
                                        if (hv < 0.0) any_neg = true;
                                        hvals.push_back(hv);
                                    }
                                    if (any_pos && any_neg) {
                                        auto [hcut_p, hcut_v] = clip_by_sign(hp_local, hvals, true);
                                        (void)hcut_v;
                                        if (hcut_p.size() >= 3) {
                                            const auto shc = integrate_rectification_polygon(
                                                hcut_p, lp0, e1x, e1y, e2x, e2y, inv_det, dz, cov,
                                                opts.measure_sigma_m, opts.datum_sigma_m);
                                            tri_ff -= shc.false_fill;
                                            tri_sig -= shc.local_sigma_area;
                                        }
                                        auto [hfill_p, hfill_v] = clip_by_sign(hp_local, hvals, false);
                                        (void)hfill_v;
                                        if (hfill_p.size() >= 3) {
                                            const auto shf = integrate_rectification_polygon(
                                                hfill_p, lp0, e1x, e1y, e2x, e2y, inv_det, dz, cov,
                                                opts.measure_sigma_m, opts.datum_sigma_m);
                                            tri_ff -= shf.false_fill;
                                            tri_sig -= shf.local_sigma_area;
                                        }
                                    } else {
                                        const auto sh = integrate_rectification_polygon(
                                            hp_local, lp0, e1x, e1y, e2x, e2y, inv_det, dz, cov,
                                            opts.measure_sigma_m, opts.datum_sigma_m);
                                        tri_ff -= sh.false_fill;
                                        tri_sig -= sh.local_sigma_area;
                                    }
                                }
                            }
                        }

                        blk_ff += std::max(0.0, tri_ff);
                        blk_sig += std::max(0.0, tri_sig);
                    }
                    rblocks[blk] = {blk_ff, blk_sig};
                }
            });

            double total_ff = 0.0;
            double total_sig_area = 0.0;
            for (const auto& rb : rblocks) {
                total_ff += rb.false_fill;
                total_sig_area += rb.local_sigma_area;
            }
            const double denom_sig = res.computed_area * eff_sigma;
            rep.analytical_false_fill_m3 = std::isfinite(total_ff) ? std::max(0.0, total_ff) : 0.0;
            rep.analytical_expected_fill_m3 = res.total_fill + rep.analytical_false_fill_m3;
            rep.thin_layer_local_sigma_ratio =
                (denom_sig > 1e-30 && std::isfinite(total_sig_area)) ? std::max(0.0, total_sig_area / denom_sig) : 0.0;
        } else {
            rep.analytical_false_fill_m3 = 0.0;
            rep.analytical_expected_fill_m3 = std::isfinite(res.total_fill) ? res.total_fill : 0.0;
            rep.thin_layer_local_sigma_ratio = 0.0;
        }
        if (!std::isfinite(rep.thin_layer_mean_depth_m)) rep.thin_layer_mean_depth_m = 0.0;
        if (!std::isfinite(rep.thin_layer_eta)) rep.thin_layer_eta = 0.0;
        if (!std::isfinite(rep.analytical_expected_fill_m3)) rep.analytical_expected_fill_m3 = 0.0;
        if (!std::isfinite(rep.thin_layer_local_sigma_ratio)) rep.thin_layer_local_sigma_ratio = 0.0;
    }

    // 4. 排序提取 Top-K 高敏测点
    const int top_k = std::clamp(opts.top_k_sensitive, 0, static_cast<int>(nm));
    if (top_k > 0) {
        std::vector<size_t> order(nm);
        for (size_t j = 0; j < nm; ++j) order[j] = j;
        auto cmp = [&](size_t a, size_t b) {
            double aa = std::abs(alpha_net[a]);
            double ab = std::abs(alpha_net[b]);
            if (aa != ab) return aa > ab;
            return meas_indices[a] < meas_indices[b];
        };
        if (static_cast<size_t>(top_k) < nm) {
            std::partial_sort(order.begin(), order.begin() + top_k, order.end(), cmp);
        } else {
            std::sort(order.begin(), order.end(), cmp);
        }
        rep.top_sensitive.reserve(static_cast<size_t>(top_k));
        for (int r = 0; r < top_k; ++r) {
            size_t j = order[static_cast<size_t>(r)];
            int mi = meas_indices[j];
            const auto& p = pts[static_cast<size_t>(mi)];
            double share = (coupled_net_sq > 1e-18)
                               ? (alpha_net[j] * alpha_net[j] / coupled_net_sq * 100.0)
                               : 0.0;
            rep.top_sensitive.push_back(PointSensitivity{
                mi, p.id, p.x, p.y,
                alpha_net[j], alpha_cut[j], alpha_fill[j], share
            });
        }
    }

    auto t1 = std::chrono::steady_clock::now();
    rep.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(2)
        << "解析雅可比净方 95% 区间 ±" << rep.net_ci95_m3 << " m³ (‖α‖₂="
        << rep.coupled_net_norm_m2 << " m²";
    if (rep.idw_boundary_points > 0) {
        oss << ", IDW耦合放大 " << std::setprecision(3) << rep.idw_amplification << "×";
    }
    if (opts.corr_length_m > 0.0) {
        oss << ", L=" << std::setprecision(1) << opts.corr_length_m << "m";
    }
    oss << ")";
    rep.summary = oss.str();
    return rep;
}

UncertaintyReport analyze_uncertainty_and_recommend(
    const TINEarthworkCalculator& base_calc,
    double measure_sigma,
    int recommend_count,
    int subsample_runs) {
    auto t0 = std::chrono::steady_clock::now();

    if (base_calc.points().size() < 4) {
        throw std::runtime_error("至少需要 4 个测点才能评定不确定度与推荐补测点");
    }

    TINEarthworkCalculator full_calc = base_calc;
    CalculationResult base_res = full_calc.has_tin()
                                     ? full_calc.calculate_volumes()
                                     : full_calc.run_full_calculation();

    UncertaintyReport rep;
    rep.cut_raw = base_res.total_cut;
    rep.fill_raw = base_res.total_fill;
    rep.net_raw = base_res.net_volume;
    rep.measure_sigma = std::isfinite(measure_sigma) ? std::max(0.0, measure_sigma) : 0.03;

    const auto& pts = full_calc.points();
    const size_t n = pts.size();
    const XY origin = full_calc.local_origin();

    // 1. 识别凸包顶点（抽稀时必须保留以保持计算覆盖范围不变）
    std::vector<int> hull = convex_hull_indices(pts);
    std::vector<bool> is_hull(n, false);
    for (int idx : hull) {
        if (idx >= 0 && idx < static_cast<int>(n)) is_hull[idx] = true;
    }
    std::vector<int> interior;
    interior.reserve(n);
    for (size_t i = 0; i < n; ++i) {
        if (!is_hull[i]) interior.push_back(static_cast<int>(i));
    }

    // 2. Richardson 抽稀外推估计 TIN 线性内插系统偏差与随机离散
    int K = std::clamp(subsample_runs, 4, 16);
    if (interior.size() < 4) K = 0;
    rep.subsample_runs = K;

    std::vector<double> d_cut, d_fill, d_net;
    d_cut.reserve(static_cast<size_t>(K));
    d_fill.reserve(static_cast<size_t>(K));
    d_net.reserve(static_cast<size_t>(K));

    // 构造与 base_calc 相同配置的模板（清空测点与构网缓存，避免在并行抽稀循环中重复拷贝全量点云）
    TINEarthworkCalculator sub_tmpl = full_calc;
    sub_tmpl.set_breaklines({}); // 抽稀点子集时忽略非点特征线，避免缺顶点失败
    sub_tmpl.add_points({});
    sub_tmpl.set_num_threads(1u);

    struct SubSlot {
        bool ok = false;
        double dc = 0.0;
        double df = 0.0;
        double dn = 0.0;
    };
    std::vector<SubSlot> slots(static_cast<size_t>(K));
    const unsigned sub_threads = detail::resolve_thread_count(
        full_calc.num_threads(), static_cast<size_t>(K), 1);

    detail::parallel_for_chunks(static_cast<size_t>(K), sub_threads, [&](unsigned /*tid*/, size_t k_begin, size_t k_end) {
        std::vector<int> perm;
        std::vector<SurveyPoint> sub_pts;
        for (size_t k = k_begin; k < k_end; ++k) {
            std::mt19937_64 rng(20261128ULL + static_cast<unsigned long long>(k) * 1013ULL);
            perm = interior;
            std::shuffle(perm.begin(), perm.end(), rng);
            size_t keep_int = std::max<size_t>(1, perm.size() / 2);

            sub_pts.clear();
            sub_pts.reserve(hull.size() + keep_int);
            for (int idx : hull) sub_pts.push_back(pts[static_cast<size_t>(idx)]);
            for (size_t j = 0; j < keep_int; ++j) sub_pts.push_back(pts[static_cast<size_t>(perm[j])]);

            try {
                TINEarthworkCalculator sc = sub_tmpl;
                sc.add_points(sub_pts);
                CalculationResult sr = sc.run_full_calculation();
                if (!std::isfinite(sr.total_cut) || !std::isfinite(sr.total_fill) || !std::isfinite(sr.net_volume)) {
                    continue;
                }
                // 内部点保留比例 f_int ≈ keep_int / interior = 0.5（凸包点全保留仅用于维持计算边界）
                // 线性内插偏差与 h^2 成正比，B = (Vk - V) / (1 / f_int - 1)
                double f_int = static_cast<double>(keep_int) / static_cast<double>(interior.size());
                double denom = std::max(0.5, (1.0 / std::clamp(f_int, 0.25, 0.75)) - 1.0);
                slots[k] = SubSlot{
                    true,
                    (sr.total_cut - rep.cut_raw) / denom,
                    (sr.total_fill - rep.fill_raw) / denom,
                    (sr.net_volume - rep.net_raw) / denom
                };
            } catch (...) {
                // 若极少数随机子集退化则跳过
            }
        }
    });

    for (const auto& sl : slots) {
        if (!sl.ok) continue;
        d_cut.push_back(sl.dc);
        d_fill.push_back(sl.df);
        d_net.push_back(sl.dn);
    }

    auto mean_sd = [](const std::vector<double>& v) -> std::pair<double, double> {
        if (v.empty()) return {0.0, 0.0};
        double m = 0.0;
        for (double x : v) m += x;
        m /= static_cast<double>(v.size());
        if (v.size() == 1) return {m, 0.0};
        double s2 = 0.0;
        for (double x : v) {
            double d = x - m;
            s2 += d * d;
        }
        return {m, std::sqrt(s2 / static_cast<double>(v.size() - 1))};
    };

    auto [b_cut, sd_cut] = mean_sd(d_cut);
    auto [b_fill, sd_fill] = mean_sd(d_fill);
    auto [b_net, sd_net] = mean_sd(d_net);

    // 测量随机误差按顶点分担面积权重传播：Var_meas = sigma_m^2 * sum(w_i^2)
    std::unordered_map<std::uint64_t, double> area_share;
    area_share.reserve(n * 2);
    auto pt_key = [&](double x, double y) -> std::uint64_t {
        return quantize_xy_key(x, y, origin);
    };
    std::vector<double> nn_d(n, 0.0);
    double total_area = 0.0, cut_area = 0.0, fill_area = 0.0;
    for (const auto& t : base_res.triangles) {
        if (t.is_boundary || t.area <= 0.0) continue;
        total_area += t.area;
        cut_area += std::max(0.0, t.cut_area);
        fill_area += std::max(0.0, t.fill_area);
        double third = t.area / 3.0;
        area_share[pt_key(t.p0.x, t.p0.y)] += third;
        area_share[pt_key(t.p1.x, t.p1.y)] += third;
        area_share[pt_key(t.p2.x, t.p2.y)] += third;
    }
    double sum_w2 = 0.0;
    for (const auto& kv : area_share) {
        sum_w2 += kv.second * kv.second;
    }
    double var_meas = rep.measure_sigma * rep.measure_sigma * sum_w2;
    double cut_share = (total_area > 1e-12) ? std::clamp(cut_area / total_area, 0.0, 1.0) : 0.0;
    double fill_share = (total_area > 1e-12) ? std::clamp(fill_area / total_area, 0.0, 1.0) : 0.0;

    // 规则布点 vs 不规则布点偏差不确定度因子 c，并复用 O(N) 空间网格估计局部曲率 κ
    SpatialGrid2D grid(pts);
    std::unordered_map<std::uint64_t, double> vertex_kappa;
    vertex_kappa.reserve(n * 2);
    std::vector<std::pair<double, size_t>> knn_buf;
    knn_buf.reserve(16);

    for (size_t i = 0; i < n; ++i) {
        grid.query_knn(i, 6, knn_buf, nn_d[i]);
        if (knn_buf.empty() || !std::isfinite(pts[i].z)) {
            vertex_kappa[pt_key(pts[i].x, pts[i].y)] = 1e-4;
            continue;
        }
        double pred = predict_local_elevation_robust(pts, i, knn_buf);
        double mean_l2 = 0.0;
        size_t cnt_l2 = 0;
        for (const auto& kv : knn_buf) {
            if (std::isfinite(kv.first) && kv.first < std::numeric_limits<double>::max()) {
                mean_l2 += kv.first;
                ++cnt_l2;
            }
        }
        mean_l2 = (cnt_l2 > 0) ? (mean_l2 / static_cast<double>(cnt_l2)) : 1.0;
        double kappa = std::isfinite(pred) ? (std::abs(pts[i].z - pred) / std::max(mean_l2, 1.0)) : 1e-4;
        if (!std::isfinite(kappa)) kappa = 1e-4;
        vertex_kappa[pt_key(pts[i].x, pts[i].y)] = std::max(kappa, 1e-5);
    }
    auto [nn_mean, nn_sd] = mean_sd(nn_d);
    double nn_cv = (nn_mean > 1e-9) ? (nn_sd / nn_mean) : 1.0;
    double c_bias = (nn_cv < 0.3) ? 1.0 : 0.5;
    double k_eff = std::max(1.0, static_cast<double>(d_cut.size()));

    double var_cut = sd_cut * sd_cut * (1.0 + 1.0 / k_eff) + (c_bias * b_cut) * (c_bias * b_cut) + var_meas * cut_share;
    double var_fill = sd_fill * sd_fill * (1.0 + 1.0 / k_eff) + (c_bias * b_fill) * (c_bias * b_fill) + var_meas * fill_share;
    double var_net = sd_net * sd_net * (1.0 + 1.0 / k_eff) +
                     c_bias * c_bias * (b_cut * b_cut + b_fill * b_fill) + var_meas;

    constexpr double Z95 = 1.959964;
    rep.cut_corrected = std::max(0.0, rep.cut_raw - b_cut);
    rep.fill_corrected = std::max(0.0, rep.fill_raw - b_fill);
    rep.net_corrected = rep.net_raw - b_net;
    rep.cut_ci95 = Z95 * std::sqrt(std::max(0.0, var_cut));
    rep.fill_ci95 = Z95 * std::sqrt(std::max(0.0, var_fill));
    rep.net_ci95 = Z95 * std::sqrt(std::max(0.0, var_net));

    rep.cut_rel_ci95_pct = (rep.cut_corrected > 1e-6) ? (rep.cut_ci95 / rep.cut_corrected * 100.0) : 0.0;
    rep.fill_rel_ci95_pct = (rep.fill_corrected > 1e-6) ? (rep.fill_ci95 / rep.fill_corrected * 100.0) : 0.0;

    struct CandTri {
        double score;
        XY a, b, c;
        double za, zb, zc;
        double kappa;
        bool operator<(const CandTri& o) const {
            if (score != o.score) return score < o.score;
            if (a.x != o.a.x) return a.x > o.a.x;
            if (a.y != o.a.y) return a.y > o.a.y;
            if (b.x != o.b.x) return b.x > o.b.x;
            if (b.y != o.b.y) return b.y > o.b.y;
            if (c.x != o.c.x) return c.x > o.c.x;
            return c.y > o.c.y;
        }
    };
    auto make_cand = [](const XY& a, const XY& b, const XY& c,
                        double za, double zb, double zc, double kappa) -> CandTri {
        double area = tri_area_2d(a, b, c);
        double l2_sum =
            (b.x - a.x) * (b.x - a.x) + (b.y - a.y) * (b.y - a.y) +
            (c.x - b.x) * (c.x - b.x) + (c.y - b.y) * (c.y - b.y) +
            (a.x - c.x) * (a.x - c.x) + (a.y - c.y) * (a.y - c.y);
        double score = kappa * area * (l2_sum / 12.0);
        if (!std::isfinite(score) || score < 0.0) score = 0.0;
        return CandTri{score, a, b, c, za, zb, zc, kappa};
    };

    auto lookup_kappa = [&](double x, double y) -> double {
        auto it = vertex_kappa.find(pt_key(x, y));
        return (it != vertex_kappa.end()) ? it->second : 1e-5;
    };

    std::priority_queue<CandTri> pq;
    for (const auto& t : base_res.triangles) {
        if (t.is_boundary || t.area <= 1e-6) continue;
        double k0 = lookup_kappa(t.p0.x, t.p0.y);
        double k1 = lookup_kappa(t.p1.x, t.p1.y);
        double k2 = lookup_kappa(t.p2.x, t.p2.y);
        double kt = std::max({k0, k1, k2, 1e-5});
        pq.push(make_cand(
            {t.p0.x, t.p0.y}, {t.p1.x, t.p1.y}, {t.p2.x, t.p2.y},
            t.p0.z, t.p1.z, t.p2.z, kt));
    }

    const int n_rec = std::clamp(recommend_count, 0, 200);
    for (int r = 1; r <= n_rec && !pq.empty(); ++r) {
        CandTri top = pq.top();
        pq.pop();
        if (!std::isfinite(top.score)) break;

        XY cen{(top.a.x + top.b.x + top.c.x) / 3.0, (top.a.y + top.b.y + top.c.y) / 3.0};
        double cz = (top.za + top.zb + top.zc) / 3.0;

        CandTri c1 = make_cand(top.a, top.b, cen, top.za, top.zb, cz, top.kappa);
        CandTri c2 = make_cand(top.b, top.c, cen, top.zb, top.zc, cz, top.kappa);
        CandTri c3 = make_cand(top.c, top.a, cen, top.zc, top.za, cz, top.kappa);
        double drop = std::max(0.0, top.score - (c1.score + c2.score + c3.score));

        SurveyRecommendation rec;
        rec.rank = r;
        rec.x = cen.x;
        rec.y = cen.y;
        rec.estimated_z = cz;
        rec.error_scale = top.score;
        rec.expected_error_drop = drop;
        std::ostringstream rs;
        rs << "高曲率/大跨度三角区形心（预计削减局部误差尺度 "
           << std::fixed << std::setprecision(2) << drop << " m³）";
        rec.reason = rs.str();
        rep.recommendations.push_back(std::move(rec));

        pq.push(c1);
        pq.push(c2);
        pq.push(c3);
    }

    auto t1 = std::chrono::steady_clock::now();
    rep.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    // 同步计算解析雅可比方差传播（含自动 IDW 边口耦合识别与 Top-K 高敏测点定位）
    try {
        JacobianUncertaintyOptions jopts;
        jopts.measure_sigma_m = rep.measure_sigma;
        jopts.auto_detect_idw_boundary = true;
        jopts.top_k_sensitive = 8;
        auto jrep = analyze_jacobian_uncertainty(full_calc, jopts);
        rep.jacobian_net_sigma_m3 = jrep.net_sigma_m3;
        rep.jacobian_net_ci95_m3 = jrep.net_ci95_m3;
        rep.jacobian_cut_ci95_m3 = jrep.cut_ci95_m3;
        rep.jacobian_fill_ci95_m3 = jrep.fill_ci95_m3;
        rep.jacobian_alpha_norm_m2 = jrep.coupled_net_norm_m2;
        rep.jacobian_idw_amplification = jrep.idw_amplification;
        rep.jacobian_idw_boundary_points = jrep.idw_boundary_points;
        rep.jacobian_corr_length_m = jrep.corr_length_m;
        rep.top_sensitive_points = std::move(jrep.top_sensitive);
        rep.analytical_false_fill_m3 = jrep.analytical_false_fill_m3;
        rep.analytical_expected_fill_m3 = jrep.analytical_expected_fill_m3;
        rep.thin_layer_mean_depth_m = jrep.thin_layer_mean_depth_m;
        rep.thin_layer_local_sigma_ratio = jrep.thin_layer_local_sigma_ratio;
        rep.thin_layer_eta = jrep.thin_layer_eta;
        rep.thin_layer_safe = jrep.thin_layer_safe;
    } catch (...) {
    }

    std::ostringstream sum;
    sum << std::fixed << std::setprecision(1)
        << "挖方修正 " << rep.cut_corrected << "±" << rep.cut_ci95 << " m³ (" << rep.cut_rel_ci95_pct << "%) | ";
    if (rep.fill_corrected >= 1.0 && rep.fill_rel_ci95_pct <= 200.0) {
        sum << "填方修正 " << rep.fill_corrected << "±" << rep.fill_ci95 << " m³ (" << rep.fill_rel_ci95_pct << "%)";
    } else {
        sum << "净方区间 " << rep.net_corrected << "±" << rep.net_ci95 << " m³ (微填 "
            << std::setprecision(2) << rep.fill_raw << " m³)";
    }
    rep.summary = sum.str();
    return rep;
}

SignificanceReport analyze_change_significance(
    const TINEarthworkCalculator& base_calc,
    double measure_sigma) {
    if (base_calc.points().size() < 4) {
        throw std::runtime_error("至少需要 4 个测点才能执行变化显著性分析");
    }

    TINEarthworkCalculator full_calc = base_calc;
    CalculationResult res = full_calc.has_tin()
                                ? full_calc.calculate_volumes()
                                : full_calc.run_full_calculation();

    const double sigma_m = std::isfinite(measure_sigma) ? std::max(0.0, measure_sigma) : 0.03;
    const auto& pts = full_calc.points();
    const size_t n = pts.size();
    const XY origin = full_calc.local_origin();
    std::vector<int> hull = convex_hull_indices(pts);
    std::vector<bool> is_hull(n, false);
    for (int idx : hull) {
        if (idx >= 0 && idx < static_cast<int>(n)) is_hull[idx] = true;
    }
    std::vector<int> interior;
    for (size_t i = 0; i < n; ++i) {
        if (!is_hull[i]) interior.push_back(static_cast<int>(i));
    }

    // 1. 分裂共形预测（3 次 10% 内部点留出交叉检验）标定检测限倍数 q
    std::vector<double> norm_res;
    TINEarthworkCalculator tmpl = full_calc;
    tmpl.set_breaklines({});
    tmpl.add_points({});
    for (int rep_i = 0; rep_i < 3 && interior.size() >= 10; ++rep_i) {
        std::mt19937_64 rng(9911ULL + static_cast<unsigned long long>(rep_i) * 313ULL);
        std::vector<int> perm = interior;
        std::shuffle(perm.begin(), perm.end(), rng);
        size_t hold = std::max<size_t>(1, perm.size() / 10);

        std::vector<SurveyPoint> train;
        train.reserve(hull.size() + perm.size() - hold);
        for (int idx : hull) train.push_back(pts[static_cast<size_t>(idx)]);
        for (size_t j = hold; j < perm.size(); ++j) train.push_back(pts[static_cast<size_t>(perm[j])]);

        try {
            TINEarthworkCalculator tc = tmpl;
            tc.add_points(train);
            tc.build_tin();
            tc.prepare_surface_index();
            for (size_t j = 0; j < hold; ++j) {
                const auto& hp = pts[static_cast<size_t>(perm[j])];
                if (!std::isfinite(hp.z)) continue;
                auto [zn, _zd, _ok] = tc.sample_surface(hp.x, hp.y, false);
                (void)_zd;
                (void)_ok;
                if (std::isfinite(zn)) {
                    double scale = std::max(0.02, sigma_m);
                    double nr = std::abs(hp.z - zn) / scale;
                    if (std::isfinite(nr)) norm_res.push_back(nr);
                }
            }
        } catch (...) {}
    }

    double q = 1.959964;
    if (norm_res.size() >= 20) {
        std::sort(norm_res.begin(), norm_res.end());
        size_t idx95 = static_cast<size_t>(std::ceil(0.95 * static_cast<double>(norm_res.size()))) - 1;
        idx95 = std::clamp<size_t>(idx95, 0, norm_res.size() - 1);
        q = std::clamp(norm_res[idx95], 1.959964, 6.0);
    }

    SignificanceReport out;
    out.conformal_q = q;

    // 2. 复用 O(N) 空间网格估计局部弯曲度用于空间变化检测限 LoD
    std::unordered_map<std::uint64_t, double> v_kappa;
    v_kappa.reserve(n * 2);
    auto pt_key = [&](double x, double y) -> std::uint64_t {
        return quantize_xy_key(x, y, origin);
    };
    SpatialGrid2D grid(pts);
    std::vector<std::pair<double, size_t>> knn;
    knn.reserve(16);
    double dummy_nn = 0.0;
    for (size_t i = 0; i < n; ++i) {
        grid.query_knn(i, 6, knn, dummy_nn);
        if (knn.empty() || !std::isfinite(pts[i].z)) continue;
        double pred = predict_local_elevation_robust(pts, i, knn);
        if (!std::isfinite(pred)) continue;
        double ml2 = 0.0;
        size_t cnt_l2 = 0;
        for (const auto& kv : knn) {
            if (std::isfinite(kv.first) && kv.first < std::numeric_limits<double>::max()) {
                ml2 += kv.first;
                ++cnt_l2;
            }
        }
        ml2 = (cnt_l2 > 0) ? (ml2 / static_cast<double>(cnt_l2)) : 1.0;
        double vk = std::abs(pts[i].z - pred) / std::max(ml2, 1.0);
        if (std::isfinite(vk)) v_kappa[pt_key(pts[i].x, pts[i].y)] = vk;
    }

    auto lookup_vk = [&](double x, double y) -> double {
        auto it = v_kappa.find(pt_key(x, y));
        return (it != v_kappa.end()) ? it->second : 0.0;
    };

    for (const auto& t : res.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 0.0) continue;
        if (!std::isfinite(t.avg_delta_z) || !std::isfinite(t.cut_volume) || !std::isfinite(t.fill_volume)) continue;
        out.total_area += t.area;
        double l2 =
            (t.p1.x - t.p0.x) * (t.p1.x - t.p0.x) + (t.p1.y - t.p0.y) * (t.p1.y - t.p0.y) +
            (t.p2.x - t.p1.x) * (t.p2.x - t.p1.x) + (t.p2.y - t.p1.y) * (t.p2.y - t.p1.y) +
            (t.p0.x - t.p2.x) * (t.p0.x - t.p2.x) + (t.p0.y - t.p2.y) * (t.p0.y - t.p2.y);
        if (!std::isfinite(l2)) l2 = 0.0;
        double kmax = std::max({
            lookup_vk(t.p0.x, t.p0.y),
            lookup_vk(t.p1.x, t.p1.y),
            lookup_vk(t.p2.x, t.p2.y),
        });
        double interp_s = kmax * (l2 / 12.0);
        double s_tot = std::hypot(sigma_m, interp_s);
        double lod = q * s_tot;

        if (std::abs(t.avg_delta_z) > lod) {
            out.significant_cut += t.cut_volume;
            out.significant_fill += t.fill_volume;
        } else {
            out.uncertain_cut += t.cut_volume;
            out.uncertain_fill += t.fill_volume;
            out.uncertain_area += t.area;
        }
    }
    out.uncertain_ratio = (out.total_area > 1e-9) ? (out.uncertain_area / out.total_area) : 0.0;

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "显著挖方 " << out.significant_cut << " m³ / 显著填方 " << out.significant_fill
        << " m³（" << (out.uncertain_ratio * 100.0) << "% 面积高差处于检测限 LoD 内，q="
        << std::setprecision(2) << out.conformal_q << "）";
    out.summary = oss.str();
    return out;
}

ThinningResult thin_points_preserve_accuracy(
    const std::vector<SurveyPoint>& points,
    double tolerance_m) {
    ThinningResult out;
    out.original_count = static_cast<int>(points.size());
    out.tolerance_m = std::isfinite(tolerance_m) ? std::max(1e-4, tolerance_m) : 0.15;
    if (points.size() <= 4) {
        out.points = points;
        out.retained_count = static_cast<int>(points.size());
        out.summary = "测点数 <= 4，全部保留";
        return out;
    }

    // 凸包顶点作为初始骨架（仅纳入有限 XYZ 测点，防止 NaN 高程凸包点导致骨架坍缩）
    std::vector<int> hull = convex_hull_indices(points, true);
    std::vector<bool> kept(points.size(), false);
    for (int idx : hull) {
        if (idx >= 0 && idx < static_cast<int>(points.size())) kept[static_cast<size_t>(idx)] = true;
    }

    auto build_kept_vec = [&]() {
        std::vector<SurveyPoint> v;
        v.reserve(points.size());
        for (size_t i = 0; i < points.size(); ++i) {
            if (kept[i] && std::isfinite(points[i].x) && std::isfinite(points[i].y) && std::isfinite(points[i].z)) {
                v.push_back(points[i]);
            }
        }
        return v;
    };

    struct TriAccel {
        double p0x = 0.0, p0y = 0.0, e1x = 0.0, e1y = 0.0, e2x = 0.0, e2y = 0.0;
        double inv_det = 0.0;
        double z0 = 0.0, z1 = 0.0, z2 = 0.0;
        double xmin = 0.0, xmax = 0.0, ymin = 0.0, ymax = 0.0;
        bool valid = false;
    };
    std::vector<TriAccel> tri_accel;
    std::vector<int> cell_counts;
    std::vector<int> cell_offsets;
    std::vector<int> cell_cursor;
    std::vector<int> cell_items;

    double worst_err = 0.0;
    for (int pass = 0; pass < 32; ++pass) {
        auto cur_pts = build_kept_vec();
        if (cur_pts.size() >= points.size() || cur_pts.size() < 3) {
            worst_err = 0.0;
            break;
        }
        TINEarthworkCalculator calc(0.0);
        try {
            calc.add_points(cur_pts);
            calc.build_tin();
            calc.prepare_surface_index();
        } catch (...) {
            // 退化共线或非法点集无法构网时安全保留全部有限点
            for (size_t i = 0; i < points.size(); ++i) {
                if (std::isfinite(points[i].x) && std::isfinite(points[i].y) && std::isfinite(points[i].z)) {
                    kept[i] = true;
                }
            }
            break;
        }

        // 构建 O(1) 紧凑 CSR 三角形网格索引（消除 O(N * T) 全表扫描瓶颈，并采用尺度不变重心坐标）
        const auto& tris = calc.triangles();
        const size_t ntris = tris.size();
        tri_accel.resize(ntris);
        double g_xmin = std::numeric_limits<double>::infinity();
        double g_xmax = -std::numeric_limits<double>::infinity();
        double g_ymin = std::numeric_limits<double>::infinity();
        double g_ymax = -std::numeric_limits<double>::infinity();
        size_t valid_tris = 0;
        for (size_t ti = 0; ti < ntris; ++ti) {
            const auto& t = tris[ti];
            TriAccel ta;
            if (!t.is_boundary) {
                ta.p0x = t.p0.x;
                ta.p0y = t.p0.y;
                ta.e1x = t.p1.x - t.p0.x;
                ta.e1y = t.p1.y - t.p0.y;
                ta.e2x = t.p2.x - t.p0.x;
                ta.e2y = t.p2.y - t.p0.y;
                const double det = ta.e1x * ta.e2y - ta.e1y * ta.e2x;
                if (std::isfinite(det) && std::abs(det) > 1e-18) {
                    ta.inv_det = 1.0 / det;
                    ta.z0 = t.p0.z;
                    ta.z1 = t.p1.z;
                    ta.z2 = t.p2.z;
                    ta.xmin = std::min({t.p0.x, t.p1.x, t.p2.x});
                    ta.xmax = std::max({t.p0.x, t.p1.x, t.p2.x});
                    ta.ymin = std::min({t.p0.y, t.p1.y, t.p2.y});
                    ta.ymax = std::max({t.p0.y, t.p1.y, t.p2.y});
                    ta.valid = true;
                    g_xmin = std::min(g_xmin, ta.xmin);
                    g_xmax = std::max(g_xmax, ta.xmax);
                    g_ymin = std::min(g_ymin, ta.ymin);
                    g_ymax = std::max(g_ymax, ta.ymax);
                    ++valid_tris;
                }
            }
            tri_accel[ti] = ta;
        }
        if (valid_tris == 0) break;

        const int gdim = std::clamp(static_cast<int>(std::sqrt(static_cast<double>(valid_tris))), 4, 96);
        const double inv_dx = static_cast<double>(gdim) / std::max(g_xmax - g_xmin, 1e-6);
        const double inv_dy = static_cast<double>(gdim) / std::max(g_ymax - g_ymin, 1e-6);
        const size_t ncells = static_cast<size_t>(gdim) * static_cast<size_t>(gdim);
        auto cx_of = [&](double x) noexcept -> int {
            double r = (x - g_xmin) * inv_dx;
            if (!std::isfinite(r) || r <= 0.0) return 0;
            if (r >= static_cast<double>(gdim - 1)) return gdim - 1;
            return static_cast<int>(r);
        };
        auto cy_of = [&](double y) noexcept -> int {
            double r = (y - g_ymin) * inv_dy;
            if (!std::isfinite(r) || r <= 0.0) return 0;
            if (r >= static_cast<double>(gdim - 1)) return gdim - 1;
            return static_cast<int>(r);
        };

        cell_counts.assign(ncells, 0);
        for (size_t ti = 0; ti < ntris; ++ti) {
            const auto& ta = tri_accel[ti];
            if (!ta.valid) continue;
            int x0 = cx_of(ta.xmin), x1 = cx_of(ta.xmax);
            int y0 = cy_of(ta.ymin), y1 = cy_of(ta.ymax);
            for (int cy = y0; cy <= y1; ++cy) {
                for (int cx = x0; cx <= x1; ++cx) {
                    ++cell_counts[static_cast<size_t>(cy * gdim + cx)];
                }
            }
        }
        cell_offsets.resize(ncells + 1);
        cell_offsets[0] = 0;
        for (size_t c = 0; c < ncells; ++c) cell_offsets[c + 1] = cell_offsets[c] + cell_counts[c];
        cell_items.resize(static_cast<size_t>(cell_offsets[ncells]));
        cell_cursor.assign(cell_offsets.begin(), cell_offsets.begin() + static_cast<ptrdiff_t>(ncells));
        for (size_t ti = 0; ti < ntris; ++ti) {
            const auto& ta = tri_accel[ti];
            if (!ta.valid) continue;
            int x0 = cx_of(ta.xmin), x1 = cx_of(ta.xmax);
            int y0 = cy_of(ta.ymin), y1 = cy_of(ta.ymax);
            for (int cy = y0; cy <= y1; ++cy) {
                for (int cx = x0; cx <= x1; ++cx) {
                    size_t cell_id = static_cast<size_t>(cy * gdim + cx);
                    cell_items[static_cast<size_t>(cell_cursor[cell_id]++)] = static_cast<int>(ti);
                }
            }
        }

        std::vector<int> best_pt_for_tri(ntris, -1);
        std::vector<double> best_err_for_tri(ntris, out.tolerance_m);

        worst_err = 0.0;
        int global_worst_idx = -1;
        double global_worst_err = 0.0;

        for (size_t i = 0; i < points.size(); ++i) {
            if (kept[i]) continue;
            const double px = points[i].x;
            const double py = points[i].y;
            const double pz = points[i].z;
            if (!std::isfinite(px) || !std::isfinite(py) || !std::isfinite(pz)) continue;

            int hit_ti = -1;
            double zn = std::numeric_limits<double>::quiet_NaN();
            const size_t cid = static_cast<size_t>(cy_of(py) * gdim + cx_of(px));
            const int beg = cell_offsets[cid];
            const int end = cell_offsets[cid + 1];
            for (int k = beg; k < end; ++k) {
                const int ti = cell_items[static_cast<size_t>(k)];
                const auto& ta = tri_accel[static_cast<size_t>(ti)];
                const double rx = px - ta.p0x;
                const double ry = py - ta.p0y;
                const double l1 = (rx * ta.e2y - ry * ta.e2x) * ta.inv_det;
                const double l2 = (ta.e1x * ry - ta.e1y * rx) * ta.inv_det;
                const double l0 = 1.0 - l1 - l2;
                if (l0 >= -1e-7 && l1 >= -1e-7 && l2 >= -1e-7) {
                    hit_ti = ti;
                    zn = l0 * ta.z0 + l1 * ta.z1 + l2 * ta.z2;
                    break;
                }
            }
            if (!std::isfinite(zn)) {
                auto [zs, _zd, _ok] = calc.sample_surface(px, py, true);
                (void)_zd;
                (void)_ok;
                zn = zs;
            }
            if (!std::isfinite(zn)) continue;
            double err = std::abs(pz - zn);
            worst_err = std::max(worst_err, err);
            if (err > global_worst_err) {
                global_worst_err = err;
                global_worst_idx = static_cast<int>(i);
            }
            if (err > out.tolerance_m && hit_ti >= 0) {
                if (err > best_err_for_tri[static_cast<size_t>(hit_ti)]) {
                    best_err_for_tri[static_cast<size_t>(hit_ti)] = err;
                    best_pt_for_tri[static_cast<size_t>(hit_ti)] = static_cast<int>(i);
                }
            }
        }

        if (worst_err <= out.tolerance_m) break;

        int added = 0;
        for (int idx : best_pt_for_tri) {
            if (idx >= 0 && !kept[static_cast<size_t>(idx)]) {
                kept[static_cast<size_t>(idx)] = true;
                ++added;
            }
        }
        if (added == 0 && global_worst_idx >= 0) {
            kept[static_cast<size_t>(global_worst_idx)] = true;
            ++added;
        }
        if (added == 0) break;
    }

    out.points = build_kept_vec();
    out.retained_count = static_cast<int>(out.points.size());
    out.reduction_pct = (out.original_count > 0)
        ? (100.0 * static_cast<double>(out.original_count - out.retained_count) / static_cast<double>(out.original_count))
        : 0.0;

    // 最终实测最大残差校验
    if (out.retained_count < out.original_count && out.retained_count >= 3) {
        try {
            TINEarthworkCalculator fc(0.0);
            fc.add_points(out.points);
            fc.build_tin();
            fc.prepare_surface_index();
            double final_max = 0.0;
            for (size_t i = 0; i < points.size(); ++i) {
                if (kept[i]) continue;
                if (!std::isfinite(points[i].x) || !std::isfinite(points[i].y) || !std::isfinite(points[i].z)) continue;
                auto [zn, _zd, _ok] = fc.sample_surface(points[i].x, points[i].y, true);
                (void)_zd;
                (void)_ok;
                if (std::isfinite(zn)) {
                    final_max = std::max(final_max, std::abs(points[i].z - zn));
                }
            }
            out.max_error_m = final_max;
        } catch (...) {
            out.max_error_m = worst_err;
        }
    } else {
        out.max_error_m = 0.0;
    }

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "保精度抽稀完成（容差 " << std::setprecision(3) << out.tolerance_m
        << " m）：保留 " << out.retained_count << "/" << out.original_count
        << " 点（压缩 " << std::setprecision(1) << out.reduction_pct
        << "%），实测最大高程误差 " << std::setprecision(3) << out.max_error_m << " m";
    out.summary = oss.str();
    return out;
}

DrainageReport analyze_drainage_and_ponding(
    const CalculationResult& result,
    double min_slope_pct,
    bool use_design_surface) {
    DrainageReport out;
    out.min_required_slope_pct = std::isfinite(min_slope_pct) ? std::max(0.0, min_slope_pct) : 0.3;
    out.min_slope_pct = std::numeric_limits<double>::infinity();

    double weighted_slope_sum = 0.0;
    double runoff_x = 0.0, runoff_y = 0.0;

    for (const auto& t : result.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-9) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y)) continue;
        double z0 = use_design_surface ? t.p0.design_z : t.p0.z;
        double z1 = use_design_surface ? t.p1.design_z : t.p1.z;
        double z2 = use_design_surface ? t.p2.design_z : t.p2.z;
        if (!std::isfinite(z0) || !std::isfinite(z1) || !std::isfinite(z2)) continue;
        // 锚定首顶点消除 CGCS2000 大坐标截距溢出，避免陡狭长三角形被误判为 0% 积水区
        auto pl = linear_plane(
            {0.0, 0.0},
            {t.p1.x - t.p0.x, t.p1.y - t.p0.y},
            {t.p2.x - t.p0.x, t.p2.y - t.p0.y},
            z0, z1, z2, 1e-18);
        if (!pl.has_value()) continue;
        double gx = std::get<0>(*pl);
        double gy = std::get<1>(*pl);
        if (!std::isfinite(gx) || !std::isfinite(gy)) continue;
        double slope_pct = std::hypot(gx, gy) * 100.0;
        if (!std::isfinite(slope_pct)) continue;
        out.total_area += t.area;
        weighted_slope_sum += slope_pct * t.area;
        out.min_slope_pct = std::min(out.min_slope_pct, slope_pct);
        out.max_slope_pct = std::max(out.max_slope_pct, slope_pct);

        // 下坡汇流方向为负梯度方向 (-gx, -gy)
        runoff_x += (-gx) * t.area;
        runoff_y += (-gy) * t.area;

        if (slope_pct + 1e-9 < out.min_required_slope_pct) {
            out.ponding_area += t.area;
            out.ponding_triangle_ids.push_back(t.id);
        }
    }

    if (out.total_area > 1e-9) {
        out.mean_slope_pct = weighted_slope_sum / out.total_area;
        out.ponding_ratio_pct = out.ponding_area / out.total_area * 100.0;
        if (std::hypot(runoff_x, runoff_y) > 1e-12) {
            // 测量方位角：正北(Y+)为 0°，顺时针正东(X+)为 90°
            double az = std::atan2(runoff_x, runoff_y) * 180.0 / 3.14159265358979323846;
            if (az < 0.0) az += 360.0;
            if (az >= 360.0) az = 0.0;
            out.dominant_runoff_azimuth_deg = az;
        }
    } else {
        out.min_slope_pct = 0.0;
    }

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(2)
        << "平均坡度 " << out.mean_slope_pct << "%，主排水方向 "
        << std::setprecision(1) << out.dominant_runoff_azimuth_deg
        << "°；低于 " << std::setprecision(2) << out.min_required_slope_pct
        << "% 积水风险区占比 " << std::setprecision(1) << out.ponding_ratio_pct
        << "%（" << out.ponding_triangle_ids.size() << " 个三角形）";
    out.summary = oss.str();
    return out;
}

SensitivityCurveResult run_elevation_sensitivity_curve(
    const TINEarthworkCalculator& base_calc,
    const HaulCostParams& costs,
    int steps,
    double half_span_m) {
    if (base_calc.points().size() < 3) {
        throw std::runtime_error("至少需要 3 个测量点才能生成标高敏感性曲线");
    }

    TINEarthworkCalculator work = base_calc;
    if (!work.has_tin()) work.build_tin();

    const HaulCostParams clean_costs = sanitize_haul_costs(costs);
    BalanceResult bal = solve_balance_elevation(work, work.soil_factors());
    double z_span = std::max(1.0, bal.natural_max - bal.natural_min);
    double span = (std::isfinite(half_span_m) && half_span_m > 1e-6)
                      ? std::min(half_span_m, 1e6)
                      : std::max(1.0, 0.55 * z_span);
    int n_steps = std::clamp(steps, 5, 41);

    SensitivityCurveResult out;
    out.center_elevation = bal.elevation;
    out.best_cost_elevation = bal.elevation;
    out.min_total_cost = std::numeric_limits<double>::infinity();
    out.points.reserve(static_cast<size_t>(n_steps));

    for (int i = 0; i < n_steps; ++i) {
        double frac = static_cast<double>(i) / static_cast<double>(n_steps - 1);
        double h = (bal.elevation - span) + frac * (2.0 * span);
        work.set_design_elevation(h);
        CalculationResult res = work.calculate_volumes();
        HaulPlanResult haul = compute_haul_plan(res, 4, 3, clean_costs);

        SensitivityPoint pt{h, res.total_cut, res.total_fill, res.net_volume, haul.estimated_cost};
        if (std::isfinite(pt.total_cost) && pt.total_cost < out.min_total_cost) {
            out.min_total_cost = pt.total_cost;
            out.best_cost_elevation = h;
        }
        out.points.push_back(pt);
    }
    if (!std::isfinite(out.min_total_cost)) {
        out.min_total_cost = 0.0;
    }

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(2)
        << "平场经济最优标高 " << out.best_cost_elevation << " m（综合成本 ¥"
        << std::setprecision(0) << out.min_total_cost << "，平衡标高 H0="
        << std::setprecision(2) << out.center_elevation << " m）";
    out.summary = oss.str();
    return out;
}

SteppedPlatformResult optimize_stepped_platform(
    const TINEarthworkCalculator& base_calc,
    const HaulCostParams& costs,
    double wall_cost_per_m2) {
    if (base_calc.points().size() < 4) {
        throw std::runtime_error("至少需要 4 个测量点才能执行双级台阶平场优化");
    }

    TINEarthworkCalculator work = base_calc;
    if (!work.has_tin()) work.build_tin();

    const HaulCostParams clean_costs = sanitize_haul_costs(costs);
    const SoilFactors sf = work.soil_factors();
    BalanceResult bal = solve_balance_elevation(work, sf);
    work.set_design_elevation(bal.elevation);
    CalculationResult single_res = work.calculate_volumes();
    HaulPlanResult single_haul = compute_haul_plan(single_res, 4, 3, clean_costs);

    SteppedPlatformResult best;
    best.wall_cost_per_m2 = std::isfinite(wall_cost_per_m2) ? std::max(0.0, wall_cost_per_m2) : 220.0;
    best.single_pad_elevation = bal.elevation;
    best.single_pad_cut = single_res.total_cut;
    best.single_pad_fill = single_res.total_fill;
    best.single_pad_cost = single_haul.estimated_cost;
    best.bench1_elevation = bal.elevation;
    best.bench2_elevation = bal.elevation;
    best.bench1_cut = single_res.total_cut;
    best.bench1_fill = single_res.total_fill;
    best.earthwork_cost = single_haul.estimated_cost;
    best.total_cost = single_haul.estimated_cost;

    struct TriItem {
        SurveyPoint p0, p1, p2;
        double area = 0.0;
        double scale = 1.0;
        double cx = 0.0, cy = 0.0;
        double zmin = 0.0, zmax = 0.0, zmean = 0.0;
    };
    std::vector<TriItem> items;
    items.reserve(single_res.triangles.size());
    double total_area = 0.0;
    double xmin = std::numeric_limits<double>::infinity();
    double xmax = -std::numeric_limits<double>::infinity();
    double ymin = std::numeric_limits<double>::infinity();
    double ymax = -std::numeric_limits<double>::infinity();
    for (const auto& t : single_res.triangles) {
        if (t.is_boundary || !std::isfinite(t.area) || t.area <= 1e-12) continue;
        if (!std::isfinite(t.p0.x) || !std::isfinite(t.p0.y) || !std::isfinite(t.p0.z) ||
            !std::isfinite(t.p1.x) || !std::isfinite(t.p1.y) || !std::isfinite(t.p1.z) ||
            !std::isfinite(t.p2.x) || !std::isfinite(t.p2.y) || !std::isfinite(t.p2.z)) continue;
        TriItem it;
        it.p0 = t.p0;
        it.p1 = t.p1;
        it.p2 = t.p2;
        it.area = t.area;
        double raw_area = tri_area_2d({t.p0.x, t.p0.y}, {t.p1.x, t.p1.y}, {t.p2.x, t.p2.y});
        it.scale = (raw_area > 1e-12) ? std::clamp(it.area / raw_area, 0.0, 1.0) : 1.0;
        it.cx = (t.p0.x + t.p1.x + t.p2.x) / 3.0;
        it.cy = (t.p0.y + t.p1.y + t.p2.y) / 3.0;
        it.zmin = std::min({t.p0.z, t.p1.z, t.p2.z});
        it.zmax = std::max({t.p0.z, t.p1.z, t.p2.z});
        it.zmean = (t.p0.z + t.p1.z + t.p2.z) / 3.0;
        xmin = std::min(xmin, it.cx);
        xmax = std::max(xmax, it.cx);
        ymin = std::min(ymin, it.cy);
        ymax = std::max(ymax, it.cy);
        total_area += it.area;
        items.push_back(std::move(it));
    }

    if (items.size() < 6 || total_area <= 1e-9) {
        best.summary = "有效三角网数量不足，维持单平场平衡标高方案";
        return best;
    }

    auto eval_subset_vol = [&](const std::vector<size_t>& idxs, double h,
                               double& out_cut, double& out_fill,
                               std::vector<Triangle>* out_tris) {
        out_cut = 0.0;
        out_fill = 0.0;
        if (!out_tris) {
            // 二分求平衡标高热循环：完全零堆分配
            for (size_t idx : idxs) {
                const auto& it = items[idx];
                if (h <= it.zmin) {
                    out_cut += it.area * (it.zmean - h);
                } else if (h >= it.zmax) {
                    out_fill += it.area * (h - it.zmean);
                } else {
                    const XY p[3] = {{it.p0.x, it.p0.y}, {it.p1.x, it.p1.y}, {it.p2.x, it.p2.y}};
                    const double vals[3] = {it.p0.z - h, it.p1.z - h, it.p2.z - h};
                    double cvol = clip_tri_by_sign_and_integrate(p, vals, true, nullptr);
                    double fvol = clip_tri_by_sign_and_integrate(p, vals, false, nullptr);
                    out_cut += std::max(0.0, cvol) * it.scale;
                    out_fill += std::max(0.0, -fvol) * it.scale;
                }
            }
            return;
        }
        for (size_t idx : idxs) {
            const auto& it = items[idx];
            double dz0 = it.p0.z - h;
            double dz1 = it.p1.z - h;
            double dz2 = it.p2.z - h;

            double t_cut = 0.0, t_fill = 0.0;
            Triangle tri;
            tri.p0 = it.p0; tri.p1 = it.p1; tri.p2 = it.p2;
            tri.p0.design_z = h; tri.p1.design_z = h; tri.p2.design_z = h;
            tri.p0.delta_z = dz0; tri.p1.delta_z = dz1; tri.p2.delta_z = dz2;
            tri.area = it.area;

            const bool pos = (dz0 > 0.0 || dz1 > 0.0 || dz2 > 0.0);
            const bool neg = (dz0 < 0.0 || dz1 < 0.0 || dz2 < 0.0);
            if (!(pos && neg)) {
                double vol = it.area * (dz0 + dz1 + dz2) / 3.0;
                if (vol >= 0.0) t_cut = vol;
                else t_fill = -vol;
            } else {
                const XY p[3] = {{it.p0.x, it.p0.y}, {it.p1.x, it.p1.y}, {it.p2.x, it.p2.y}};
                const double vals[3] = {dz0, dz1, dz2};
                double cvol = clip_tri_by_sign_and_integrate(p, vals, true, &tri.cut_polygon);
                double fvol = clip_tri_by_sign_and_integrate(p, vals, false, &tri.fill_polygon);
                t_cut = std::max(0.0, cvol) * it.scale;
                t_fill = std::max(0.0, -fvol) * it.scale;
            }
            tri.cut_volume = t_cut;
            tri.fill_volume = t_fill;
            out_cut += t_cut;
            out_fill += t_fill;
            out_tris->push_back(std::move(tri));
        }
    };

    auto solve_subset_balance = [&](const std::vector<size_t>& idxs,
                                    double& out_h, double& out_cut, double& out_fill) {
        if (idxs.empty()) {
            out_h = bal.elevation;
            out_cut = 0.0;
            out_fill = 0.0;
            return;
        }
        double lo = std::numeric_limits<double>::infinity();
        double hi = -std::numeric_limits<double>::infinity();
        for (size_t idx : idxs) {
            lo = std::min(lo, items[idx].zmin);
            hi = std::max(hi, items[idx].zmax);
        }
        if (hi - lo < 1e-6) {
            out_h = lo;
            eval_subset_vol(idxs, out_h, out_cut, out_fill, nullptr);
            return;
        }
        double compact = (std::isfinite(sf.compact) && sf.compact > 1e-6) ? sf.compact : 1.0;
        for (int it = 0; it < 28 && hi - lo > 1e-6; ++it) {
            double mid = 0.5 * (lo + hi);
            double c = 0.0, f = 0.0;
            eval_subset_vol(idxs, mid, c, f, nullptr);
            double surplus = c - f / compact;
            if (surplus > 0.0) lo = mid;
            else hi = mid;
        }
        out_h = 0.5 * (lo + hi);
        eval_subset_vol(idxs, out_h, out_cut, out_fill, nullptr);
    };

    bool found_better = false;
    double best_score_cost = std::numeric_limits<double>::infinity();
    std::vector<size_t> side1, side2;
    side1.reserve(items.size());
    side2.reserve(items.size());
    CalculationResult step_res;
    step_res.triangles.reserve(items.size());

    for (int axis = 0; axis < 2; ++axis) {
        double umin = (axis == 0) ? xmin : ymin;
        double umax = (axis == 0) ? xmax : ymax;
        double perp_span = (axis == 0) ? (ymax - ymin) : (xmax - xmin);
        if (umax - umin < 1.0 || perp_span < 1.0) continue;

        for (int s = 0; s < 9; ++s) {
            double frac = 0.30 + 0.05 * static_cast<double>(s);
            double split = umin + frac * (umax - umin);
            side1.clear();
            side2.clear();
            double area1 = 0.0, area2 = 0.0;
            double band = 0.12 * (umax - umin);
            double p_lo = std::numeric_limits<double>::infinity();
            double p_hi = -std::numeric_limits<double>::infinity();

            for (size_t i = 0; i < items.size(); ++i) {
                double u = (axis == 0) ? items[i].cx : items[i].cy;
                double v = (axis == 0) ? items[i].cy : items[i].cx;
                if (std::abs(u - split) <= band) {
                    p_lo = std::min(p_lo, v);
                    p_hi = std::max(p_hi, v);
                }
                if (u <= split) {
                    side1.push_back(i);
                    area1 += items[i].area;
                } else {
                    side2.push_back(i);
                    area2 += items[i].area;
                }
            }
            if (side1.size() < 3 || side2.size() < 3) continue;
            if (area1 < 0.15 * total_area || area2 < 0.15 * total_area) continue;

            double split_len = (p_hi > p_lo) ? std::min(perp_span, (p_hi - p_lo)) : 0.85 * perp_span;
            split_len = std::max(1.0, split_len);

            double h1 = 0.0, c1 = 0.0, f1 = 0.0;
            double h2 = 0.0, c2 = 0.0, f2 = 0.0;
            solve_subset_balance(side1, h1, c1, f1);
            solve_subset_balance(side2, h2, c2, f2);

            step_res.triangles.clear();
            step_res.soil_balance.factors = sf;
            double check_c1 = 0.0, check_f1 = 0.0, check_c2 = 0.0, check_f2 = 0.0;
            eval_subset_vol(side1, h1, check_c1, check_f1, &step_res.triangles);
            eval_subset_vol(side2, h2, check_c2, check_f2, &step_res.triangles);
            step_res.total_cut = check_c1 + check_c2;
            step_res.total_fill = check_f1 + check_f2;
            step_res.net_volume = step_res.total_cut - step_res.total_fill;
            step_res.soil_balance = SoilBalance{step_res.total_cut, step_res.total_fill, sf};

            HaulPlanResult haul_step = compute_haul_plan(step_res, 4, 3, clean_costs);
            double dh = std::abs(h1 - h2);
            double wall_cost = split_len * dh * best.wall_cost_per_m2;
            double total_c = haul_step.estimated_cost + wall_cost;

            if (std::isfinite(total_c) && total_c < best_score_cost) {
                best_score_cost = total_c;
                found_better = true;
                best.split_axis = axis;
                best.split_coord = split;
                best.split_length = split_len;
                best.bench1_elevation = h1;
                best.bench2_elevation = h2;
                best.bench1_cut = check_c1;
                best.bench1_fill = check_f1;
                best.bench2_cut = check_c2;
                best.bench2_fill = check_f2;
                best.step_height = dh;
                best.step_wall_cost = wall_cost;
                best.earthwork_cost = haul_step.estimated_cost;
                best.total_cost = total_c;
            }
        }
    }

    if (found_better) {
        best.savings_vs_single = best.single_pad_cost - best.total_cost;
        best.savings_pct = (best.single_pad_cost > 1e-6)
                               ? (best.savings_vs_single / best.single_pad_cost * 100.0)
                               : 0.0;
    }

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(2);
    if (!found_better || best.savings_vs_single <= 0.0) {
        oss << "推荐维持单平场 (H0=" << best.single_pad_elevation << " m，造价 ¥"
            << std::setprecision(0) << best.single_pad_cost
            << "；双级台阶加支护成本反而高出 ¥" << std::max(0.0, -best.savings_vs_single) << ")";
    } else {
        oss << "建议沿" << (best.split_axis == 0 ? "X=" : "Y=") << best.split_coord
            << "m 分两级台阶（H1=" << best.bench1_elevation << " m, H2=" << best.bench2_elevation
            << " m, 级差 " << best.step_height << " m），含挡墙总造价 ¥"
            << std::setprecision(0) << best.total_cost
            << "，较单平场节省 ¥" << best.savings_vs_single
            << " (" << std::setprecision(1) << best.savings_pct << "%)";
    }
    best.summary = oss.str();
    return best;
}

FleetEstimateResult estimate_earthwork_fleet(
    const CalculationResult& calc_res,
    const HaulPlanResult* haul,
    const FleetParams& params) {
    FleetEstimateResult out;
    const double total_cut = std::isfinite(calc_res.total_cut) ? std::max(0.0, calc_res.total_cut) : 0.0;
    const double total_fill = std::isfinite(calc_res.total_fill) ? std::max(0.0, calc_res.total_fill) : 0.0;
    const double loose = std::isfinite(calc_res.soil_balance.factors.loose)
                             ? std::max(1.0, calc_res.soil_balance.factors.loose)
                             : 1.0;
    out.loose_cut_volume = total_cut * loose;
    out.compact_fill_volume = total_fill;

    double equiv_nat = std::max(total_cut, 0.35 * total_fill);
    if (equiv_nat <= 1e-6) {
        out.summary = "当前挖填方量为 0，无需机械排班";
        return out;
    }

    double avg_dist = 120.0;
    if (haul) {
        double cross_h = std::isfinite(haul->cross_zone_hauled) ? std::max(0.0, haul->cross_zone_hauled) : 0.0;
        double exp_s = std::isfinite(haul->export_surplus) ? std::max(0.0, haul->export_surplus) : 0.0;
        double bor_d = std::isfinite(haul->borrow_deficit) ? std::max(0.0, haul->borrow_deficit) : 0.0;
        double haul_d = std::isfinite(haul->avg_haul_distance) ? std::max(0.0, haul->avg_haul_distance) : 120.0;
        double int_b = std::isfinite(haul->internal_balanced) ? std::max(0.0, haul->internal_balanced) : 0.0;
        double moved = cross_h + exp_s + bor_d;
        if (moved > 1e-6) {
            avg_dist = (cross_h * haul_d + (exp_s + bor_d) * 800.0) / moved;
        } else if (int_b > 1e-6) {
            avg_dist = 45.0;
        }
    }
    out.avg_haul_dist_m = std::clamp(std::isfinite(avg_dist) ? avg_dist : 120.0, 25.0, 5000.0);

    double truck_speed_kmh = std::isfinite(params.truck_speed_kmh) ? std::clamp(params.truck_speed_kmh, 1.0, 200.0) : 22.0;
    double speed_m_min = std::max(50.0, truck_speed_kmh * 1000.0 / 60.0);
    double work_h = std::isfinite(params.work_hours_per_day) ? std::clamp(params.work_hours_per_day, 1.0, 24.0) : 9.0;
    double truck_cap = std::isfinite(params.truck_capacity_m3) ? std::clamp(params.truck_capacity_m3, 2.0, 1000.0) : 18.0;
    double wait_min = std::isfinite(params.load_dump_wait_min) ? std::clamp(params.load_dump_wait_min, 0.0, 600.0) : 6.5;
    out.truck_cycle_min = std::max(2.0, wait_min + (2.0 * out.avg_haul_dist_m) / speed_m_min);
    out.truck_daily_cap_m3 = ((work_h * 60.0) / out.truck_cycle_min) * truck_cap;

    double exc_rate = std::isfinite(params.exc_rate_m3_per_h) ? std::clamp(params.exc_rate_m3_per_h, 10.0, 100000.0) : 110.0;
    double exc_daily_nat = exc_rate * work_h;
    double target_d = std::isfinite(params.target_days) ? std::clamp(params.target_days, 1.0, 36500.0) : 15.0;
    int max_exc = std::clamp(params.max_excavators, 1, 1000);

    double exc_need_raw = std::ceil(equiv_nat / (exc_daily_nat * target_d));
    out.excavators_needed = clamp_to_int(exc_need_raw, 1, max_exc);

    double exc_days = std::max(0.5, equiv_nat / (static_cast<double>(out.excavators_needed) * exc_daily_nat));
    double loose_need_per_day = (equiv_nat * loose) / exc_days;
    double trucks_raw = std::ceil(loose_need_per_day / out.truck_daily_cap_m3);
    out.trucks_needed = clamp_to_int(trucks_raw, 1, 100000);
    double comp_raw = std::ceil((total_fill / exc_days) / 1800.0);
    out.compaction_sets = clamp_to_int(comp_raw, 1, 10000);

    double raw_days = std::max(
        equiv_nat / (static_cast<double>(out.excavators_needed) * exc_daily_nat),
        (equiv_nat * loose) / (static_cast<double>(out.trucks_needed) * out.truck_daily_cap_m3));
    if (!std::isfinite(raw_days)) raw_days = 36500.0;
    out.estimated_days = (raw_days < 1e12) ? std::max(0.5, std::ceil(raw_days * 10.0) / 10.0) : raw_days;
    out.daily_peak_m3 = std::isfinite((total_cut + total_fill) / out.estimated_days)
                            ? ((total_cut + total_fill) / out.estimated_days)
                            : 0.0;
    double exc_rent = std::isfinite(params.exc_daily_rent) ? std::max(0.0, params.exc_daily_rent) : 3600.0;
    double truck_rent = std::isfinite(params.truck_daily_rent) ? std::max(0.0, params.truck_daily_rent) : 1800.0;
    double dozer_rent = std::isfinite(params.dozer_daily_rent) ? std::max(0.0, params.dozer_daily_rent) : 2600.0;
    double mcost = out.estimated_days *
                   (out.excavators_needed * exc_rent +
                    out.trucks_needed * truck_rent +
                    out.compaction_sets * dozer_rent);
    out.total_machine_cost = std::isfinite(mcost) ? mcost : 0.0;

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "建议配置 " << out.excavators_needed << " 台挖机 + " << out.trucks_needed
        << " 辆自卸车 + " << out.compaction_sets << " 套压实机组，综合运距 "
        << std::setprecision(0) << out.avg_haul_dist_m << " m，预计工期 "
        << std::setprecision(1) << out.estimated_days << " 天，机械台班费约 ¥"
        << std::setprecision(0) << out.total_machine_cost;
    out.summary = oss.str();
    return out;
}

GradeParetoResult compute_grade_pareto_frontier(
    const TINEarthworkCalculator& base_calc,
    const HaulCostParams& costs,
    const GradeOptConstraints& constraints) {
    if (base_calc.points().size() < 3) {
        throw std::runtime_error("至少需要 3 个测量点才能生成多目标 Pareto 前沿");
    }

    TINEarthworkCalculator work = base_calc;
    if (!work.has_tin()) work.build_tin();

    const HaulCostParams clean_costs = sanitize_haul_costs(costs);
    GradeOptConstraints sub_cons = constraints;
    sub_cons.max_evals = std::clamp(constraints.max_evals, 40, 80);
    const int cols = std::clamp(constraints.haul_cols, 1, 8);
    const int rows = std::clamp(constraints.haul_rows, 1, 8);

    std::vector<std::pair<std::string, PlaneDesign>> cands;

    // 1. 成本最优
    auto r_cost = optimize_grade_cost(work, clean_costs, sub_cons);
    cands.push_back({"成本最优", r_cost.optimized.plane});

    // 2. 最小总方量（弱化运距与外运偏差，专注削减挖填总量）
    HaulCostParams vol_costs{100.0, 100.0, 0.0, 0.0, 0.0};
    auto r_vol = optimize_grade_cost(work, vol_costs, sub_cons);
    cands.push_back({"最小总方量", r_vol.optimized.plane});

    // 3. 零外运/借土严格自平衡
    auto safe_mul = [](double v, double factor, double floor_val) noexcept {
        double prod = v * factor;
        if (!std::isfinite(prod)) prod = 1e12;
        return std::max(prod, floor_val);
    };
    HaulCostParams bal_costs = clean_costs;
    bal_costs.export_unit_cost = safe_mul(clean_costs.export_unit_cost, 12.0, 450.0);
    bal_costs.borrow_unit_cost = safe_mul(clean_costs.borrow_unit_cost, 12.0, 500.0);
    auto r_bal = optimize_grade_cost(work, bal_costs, sub_cons);
    cands.push_back({"严格自平衡", r_bal.optimized.plane});

    // 4. 最短场内运距优先
    HaulCostParams haul_costs = clean_costs;
    haul_costs.haul_per_m3_100m = safe_mul(clean_costs.haul_per_m3_100m, 15.0, 60.0);
    auto r_haul = optimize_grade_cost(work, haul_costs, sub_cons);
    cands.push_back({"短距低运功", r_haul.optimized.plane});

    // 5. 平场平衡 & 最小二乘基线（以及折中插值候选，丰富前沿权衡点）
    cands.push_back({"最小二乘斜面", r_cost.best_fit.plane});
    cands.push_back({"平场零平衡", r_cost.flat_balance.plane});

    const PlaneDesign& pc = r_cost.optimized.plane;
    const PlaneDesign& pv = r_vol.optimized.plane;
    const double pv_h_at_pc = pv.elevation(pc.x0, pc.y0);
    for (double a : {0.25, 0.50, 0.75}) {
        PlaneDesign blend{
            pc.x0, pc.y0,
            (1.0 - a) * pc.h0 + a * pv_h_at_pc,
            (1.0 - a) * pc.slope_x + a * pv.slope_x,
            (1.0 - a) * pc.slope_y + a * pv.slope_y
        };
        cands.push_back({"均衡过渡", blend});
    }
    const PlaneDesign& pb = r_bal.optimized.plane;
    const double pb_h_at_pc = pb.elevation(pc.x0, pc.y0);
    for (double a : {0.35, 0.70}) {
        PlaneDesign blend{
            pc.x0, pc.y0,
            (1.0 - a) * pc.h0 + a * pb_h_at_pc,
            (1.0 - a) * pc.slope_x + a * pb.slope_x,
            (1.0 - a) * pc.slope_y + a * pb.slope_y
        };
        cands.push_back({"费用平衡折中", blend});
    }

    const double eff_max_sx = std::isfinite(constraints.max_slope_x) ? std::max(0.0, std::abs(constraints.max_slope_x)) : 5.0;
    const double eff_max_sy = std::isfinite(constraints.max_slope_y) ? std::max(0.0, std::abs(constraints.max_slope_y)) : 5.0;
    const double eff_min_drain = (std::isfinite(constraints.min_drain_slope_pct) && constraints.min_drain_slope_pct > 1e-6)
                                     ? std::min(std::abs(constraints.min_drain_slope_pct), std::hypot(eff_max_sx, eff_max_sy))
                                     : 0.0;

    auto is_feasible = [&](const PlaneDesign& pl) -> bool {
        if (!std::isfinite(pl.h0) || !std::isfinite(pl.slope_x) || !std::isfinite(pl.slope_y)) {
            return false;
        }
        if (std::abs(pl.slope_x) > eff_max_sx + 1e-4 ||
            std::abs(pl.slope_y) > eff_max_sy + 1e-4) {
            return false;
        }
        if (eff_min_drain > 1e-6 &&
            std::hypot(pl.slope_x, pl.slope_y) + 1e-4 < eff_min_drain) {
            return false;
        }
        for (const auto& cp : constraints.control_points) {
            if (!std::isfinite(cp.x) || !std::isfinite(cp.y) || !std::isfinite(cp.target_z)) continue;
            double tol = std::isfinite(cp.max_dev_m) ? std::max(0.0, cp.max_dev_m) : 0.10;
            if (std::abs(pl.elevation(cp.x, cp.y) - cp.target_z) > tol + 1e-3) {
                return false;
            }
        }
        return true;
    };

    auto eval_candidate = [&](const std::string& tag, const PlaneDesign& pl) -> ParetoPlan {
        work.set_design_plane(pl);
        CalculationResult res = work.calculate_volumes();
        HaulPlanResult haul = compute_haul_plan(res, cols, rows, clean_costs);

        double max_c = 0.0, max_f = 0.0;
        for (const auto& t : res.triangles) {
            if (t.is_boundary) continue;
            for (double dz : {t.p0.delta_z, t.p1.delta_z, t.p2.delta_z}) {
                if (!std::isfinite(dz)) continue;
                if (dz > max_c) max_c = dz;
                if (-dz > max_f) max_f = -dz;
            }
        }

        ParetoPlan pp;
        pp.tag = tag;
        pp.summary.label = tag;
        pp.summary.plane = pl;
        pp.summary.cut_volume = res.total_cut;
        pp.summary.fill_volume = res.total_fill;
        pp.summary.haul_work_m3_m = haul.total_work_m3_m;
        pp.summary.export_surplus = haul.export_surplus;
        pp.summary.borrow_deficit = haul.borrow_deficit;
        pp.summary.total_cost = haul.estimated_cost;
        pp.total_moved_volume = res.total_cut + res.total_fill;
        pp.max_cut_depth = max_c;
        pp.max_fill_depth = max_f;
        pp.slope_pct = std::hypot(pl.slope_x, pl.slope_y);
        return pp;
    };

    std::vector<ParetoPlan> evaled;
    evaled.reserve(cands.size());
    for (const auto& [tag, pl] : cands) {
        if (!is_feasible(pl)) continue;
        ParetoPlan pp = eval_candidate(tag, pl);
        if (std::isfinite(pp.summary.total_cost) && std::isfinite(pp.total_moved_volume)) {
            evaled.push_back(std::move(pp));
        }
    }
    if (evaled.empty() && r_cost.converged) {
        ParetoPlan pp = eval_candidate("成本最优", r_cost.optimized.plane);
        if (std::isfinite(pp.summary.total_cost) && std::isfinite(pp.total_moved_volume)) {
            evaled.push_back(std::move(pp));
        }
    }

    // 在三维目标 (total_cost, total_moved_volume, max(max_cut_depth, max_fill_depth)) 上筛选非支配解
    std::vector<ParetoPlan> frontier;
    for (size_t i = 0; i < evaled.size(); ++i) {
        bool dominated = false;
        double dmax_i = std::max(evaled[i].max_cut_depth, evaled[i].max_fill_depth);
        for (size_t j = 0; j < evaled.size(); ++j) {
            if (i == j) continue;
            double dmax_j = std::max(evaled[j].max_cut_depth, evaled[j].max_fill_depth);
            bool le = (evaled[j].summary.total_cost <= evaled[i].summary.total_cost + 1e-6) &&
                      (evaled[j].total_moved_volume <= evaled[i].total_moved_volume + 1e-6) &&
                      (dmax_j <= dmax_i + 1e-6);
            bool lt = (evaled[j].summary.total_cost < evaled[i].summary.total_cost - 1e-3) ||
                      (evaled[j].total_moved_volume < evaled[i].total_moved_volume - 1e-3) ||
                      (dmax_j < dmax_i - 1e-4);
            if (le && lt) {
                dominated = true;
                break;
            }
        }
        if (!dominated) {
            bool dup = false;
            for (const auto& ex : frontier) {
                double ex_dmax = std::max(ex.max_cut_depth, ex.max_fill_depth);
                if (std::abs(ex.summary.total_cost - evaled[i].summary.total_cost) < 1e-2 &&
                    std::abs(ex.total_moved_volume - evaled[i].total_moved_volume) < 1e-2 &&
                    std::abs(ex_dmax - dmax_i) < 1e-3) {
                    dup = true;
                    break;
                }
            }
            if (!dup) frontier.push_back(evaled[i]);
        }
    }

    // 严格弱序字典序排列（杜绝 epsilon 容差窗口导致的 std::sort 非传递 UB）
    std::sort(frontier.begin(), frontier.end(), [](const ParetoPlan& a, const ParetoPlan& b) {
        if (a.summary.total_cost != b.summary.total_cost) {
            return a.summary.total_cost < b.summary.total_cost;
        }
        if (a.total_moved_volume != b.total_moved_volume) {
            return a.total_moved_volume < b.total_moved_volume;
        }
        double da = std::max(a.max_cut_depth, a.max_fill_depth);
        double db = std::max(b.max_cut_depth, b.max_fill_depth);
        if (da != db) return da < db;
        return a.slope_pct < b.slope_pct;
    });

    GradeParetoResult out;
    out.plans = std::move(frontier);
    std::ostringstream oss;
    oss << "已生成 " << out.plans.size() << " 组多目标非支配 Pareto 设计方案";
    if (!out.plans.empty()) {
        oss << std::fixed << std::setprecision(0)
            << "（最低造价 ¥" << out.plans.front().summary.total_cost
            << " / 最小总方量 " << std::min_element(out.plans.begin(), out.plans.end(),
                   [](const ParetoPlan& a, const ParetoPlan& b) {
                       return a.total_moved_volume < b.total_moved_volume;
                   })->total_moved_volume << " m³）";
    }
    out.summary = oss.str();
    return out;
}

MultiBenchResult optimize_multi_bench_terraces(
    const TINEarthworkCalculator& base_calc,
    const HaulCostParams& costs,
    int max_benches,
    double wall_cost_per_m2) {
    auto t0 = std::chrono::steady_clock::now();
    if (base_calc.points().size() < 4) {
        throw std::runtime_error("至少需要 4 个测量点才能执行多级台阶优化");
    }

    TINEarthworkCalculator work = base_calc;
    if (!work.has_tin()) work.build_tin();
    const HaulCostParams clean_costs = sanitize_haul_costs(costs);
    const SoilFactors sf = work.soil_factors();
    const int Kmax = std::clamp(max_benches, 1, 4);
    const double wall_rate = std::isfinite(wall_cost_per_m2) ? std::max(0.0, wall_cost_per_m2) : 220.0;

    BalanceResult bal = solve_balance_elevation(work, sf);
    work.set_design_elevation(bal.elevation);
    CalculationResult single_res = work.calculate_volumes();
    HaulPlanResult single_haul = compute_haul_plan(single_res, 4, 3, clean_costs);

    // 通过最小二乘斜面获取地形主上升坡向 (dx, dy)
    PlaneBalanceResult bf = solve_best_fit_plane(work, sf);
    double gx = std::isfinite(bf.plane.slope_x) ? (bf.plane.slope_x / 100.0) : 0.0;
    double gy = std::isfinite(bf.plane.slope_y) ? (bf.plane.slope_y / 100.0) : 0.0;
    double gn = std::hypot(gx, gy);
    double dx = (gn > 1e-6) ? (gx / gn) : 1.0;
    double dy = (gn > 1e-6) ? (gy / gn) : 0.0;
    double ox = bf.plane.x0;
    double oy = bf.plane.y0;
    double az = std::atan2(dx, dy) * (180.0 / 3.14159265358979323846);
    if (az < 0.0) az += 360.0;
    if (az >= 360.0) az = 0.0;

    MultiBenchResult best;
    best.bench_count = 1;
    best.slope_azimuth_deg = az;
    best.dir_x = dx;
    best.dir_y = dy;
    best.origin_x = ox;
    best.origin_y = oy;
    best.wall_cost_per_m2 = wall_rate;
    best.earthwork_cost = single_haul.estimated_cost;
    best.total_cost = single_haul.estimated_cost;
    best.single_pad_cost = single_haul.estimated_cost;

    struct OrientedTri {
        SurveyPoint p0, p1, p2;
        double area = 0.0;
        double scale = 1.0;
        double zmin = 0.0, zmax = 0.0, zmean = 0.0;
        double s = 0.0, t = 0.0;
        double t_min = 0.0, t_max = 0.0;
        size_t orig_idx = 0;
    };
    std::vector<OrientedTri> items;
    items.reserve(single_res.triangles.size());
    double total_area = 0.0;

    for (size_t tri_i = 0; tri_i < single_res.triangles.size(); ++tri_i) {
        const auto& tr = single_res.triangles[tri_i];
        if (tr.is_boundary || !std::isfinite(tr.area) || tr.area <= 1e-12) continue;
        if (!std::isfinite(tr.p0.x) || !std::isfinite(tr.p0.y) || !std::isfinite(tr.p0.z) ||
            !std::isfinite(tr.p1.x) || !std::isfinite(tr.p1.y) || !std::isfinite(tr.p1.z) ||
            !std::isfinite(tr.p2.x) || !std::isfinite(tr.p2.y) || !std::isfinite(tr.p2.z)) continue;
        OrientedTri it;
        it.p0 = tr.p0; it.p1 = tr.p1; it.p2 = tr.p2;
        it.area = tr.area;
        double raw_area = tri_area_2d({tr.p0.x, tr.p0.y}, {tr.p1.x, tr.p1.y}, {tr.p2.x, tr.p2.y});
        it.scale = (raw_area > 1e-12) ? std::clamp(it.area / raw_area, 0.0, 1.0) : 1.0;
        it.zmin = std::min({tr.p0.z, tr.p1.z, tr.p2.z});
        it.zmax = std::max({tr.p0.z, tr.p1.z, tr.p2.z});
        it.zmean = (tr.p0.z + tr.p1.z + tr.p2.z) / 3.0;
        double cx = (tr.p0.x + tr.p1.x + tr.p2.x) / 3.0;
        double cy = (tr.p0.y + tr.p1.y + tr.p2.y) / 3.0;
        it.s = (cx - ox) * dx + (cy - oy) * dy;
        it.t = -(cx - ox) * dy + (cy - oy) * dx;
        double t0p = -(tr.p0.x - ox) * dy + (tr.p0.y - oy) * dx;
        double t1p = -(tr.p1.x - ox) * dy + (tr.p1.y - oy) * dx;
        double t2p = -(tr.p2.x - ox) * dy + (tr.p2.y - oy) * dx;
        it.t_min = std::min({t0p, t1p, t2p});
        it.t_max = std::max({t0p, t1p, t2p});
        it.orig_idx = tri_i;
        if (!std::isfinite(it.s) || !std::isfinite(it.t)) continue;
        total_area += it.area;
        items.push_back(std::move(it));
    }

    if (items.size() < 8 || total_area <= 1e-9 || Kmax == 1) {
        auto t1 = std::chrono::steady_clock::now();
        best.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
        double s_lo = items.empty() ? 0.0 : items.front().s;
        double s_hi = items.empty() ? 0.0 : items.front().s;
        for (const auto& it : items) {
            s_lo = std::min(s_lo, it.s);
            s_hi = std::max(s_hi, it.s);
        }
        best.benches.push_back({1, s_lo, s_hi, bal.elevation, total_area, single_res.total_cut, single_res.total_fill});
        best.summary = "维持单平场零平衡标高方案";
        return best;
    }

    // 严格弱序排序（消除 1e-12 容差窗口导致的 std::sort 非传递 UB）
    std::sort(items.begin(), items.end(), [](const OrientedTri& a, const OrientedTri& b) {
        if (a.s != b.s) return a.s < b.s;
        if (a.t != b.t) return a.t < b.t;
        return a.orig_idx < b.orig_idx;
    });

    // 沿主坡向切分为 M 个均衡条带 (M <= 16)
    const int M = std::clamp(static_cast<int>(items.size()) / 4, 4, 16);
    const long long n_items_ll = static_cast<long long>(items.size());
    std::vector<int> b_start(static_cast<size_t>(M));
    std::vector<int> b_end(static_cast<size_t>(M));
    std::vector<double> bin_area(static_cast<size_t>(M), 0.0);
    for (int m = 0; m < M; ++m) {
        b_start[m] = static_cast<int>(static_cast<long long>(m) * n_items_ll / M);
        b_end[m] = static_cast<int>(static_cast<long long>(m + 1) * n_items_ll / M);
        for (int idx = b_start[m]; idx < b_end[m]; ++idx) {
            bin_area[m] += items[idx].area;
        }
    }

    // 预计算各相邻条带界线处沿垂直方向的分割线段几何与长度
    std::vector<double> div_s(static_cast<size_t>(M), 0.0);
    std::vector<double> div_len(static_cast<size_t>(M), 0.0);
    std::vector<XY> div_p0(static_cast<size_t>(M)), div_p1(static_cast<size_t>(M));
    for (int m = 0; m + 1 < M; ++m) {
        double sc = 0.5 * (items[b_end[m] - 1].s + items[b_start[m + 1]].s);
        double t_lo = std::numeric_limits<double>::infinity();
        double t_hi = -std::numeric_limits<double>::infinity();
        for (int idx = b_start[m]; idx < b_end[m + 1]; ++idx) {
            t_lo = std::min(t_lo, items[idx].t_min);
            t_hi = std::max(t_hi, items[idx].t_max);
        }
        if (t_hi <= t_lo) { t_lo = -1.0; t_hi = 1.0; }
        div_s[m] = sc;
        div_len[m] = std::max(1.0, t_hi - t_lo);
        div_p0[m] = {ox + sc * dx - t_lo * dy, oy + sc * dy + t_lo * dx};
        div_p1[m] = {ox + sc * dx - t_hi * dy, oy + sc * dy + t_hi * dx};
    }

    // 快速区间 [i..j] 体积与平衡标高求值器（纯栈零堆分配）
    auto eval_range_fast = [&](int i, int j, double h, double& out_cut, double& out_fill) {
        out_cut = 0.0;
        out_fill = 0.0;
        const int i0 = b_start[i], i1 = b_end[j];
        for (int idx = i0; idx < i1; ++idx) {
            const auto& it = items[idx];
            if (h <= it.zmin) {
                out_cut += it.area * (it.zmean - h);
            } else if (h >= it.zmax) {
                out_fill += it.area * (h - it.zmean);
            } else {
                const XY p[3] = {{it.p0.x, it.p0.y}, {it.p1.x, it.p1.y}, {it.p2.x, it.p2.y}};
                const double vals[3] = {it.p0.z - h, it.p1.z - h, it.p2.z - h};
                double cvol = clip_tri_by_sign_and_integrate(p, vals, true, nullptr);
                double fvol = clip_tri_by_sign_and_integrate(p, vals, false, nullptr);
                out_cut += std::max(0.0, cvol) * it.scale;
                out_fill += std::max(0.0, -fvol) * it.scale;
            }
        }
    };

    const double compact = (std::isfinite(sf.compact) && sf.compact > 1e-6) ? sf.compact : 1.0;
    const double loose = (std::isfinite(sf.loose) && sf.loose > 0.0) ? sf.loose : 1.0;
    const double kInf = std::numeric_limits<double>::infinity();
    const size_t mu = static_cast<size_t>(M);
    std::vector<std::vector<double>> seg_h(mu, std::vector<double>(mu, bal.elevation));
    std::vector<std::vector<double>> seg_cost(mu, std::vector<double>(mu, kInf));
    std::vector<std::vector<double>> seg_area(mu, std::vector<double>(mu, 0.0));
    std::vector<std::vector<double>> seg_cut(mu, std::vector<double>(mu, 0.0));
    std::vector<std::vector<double>> seg_fill(mu, std::vector<double>(mu, 0.0));

    for (int i = 0; i < M; ++i) {
        double area_acc = 0.0;
        double zlo = std::numeric_limits<double>::infinity();
        double zhi = -std::numeric_limits<double>::infinity();
        for (int j = i; j < M; ++j) {
            area_acc += bin_area[j];
            for (int idx = b_start[j]; idx < b_end[j]; ++idx) {
                zlo = std::min(zlo, items[idx].zmin);
                zhi = std::max(zhi, items[idx].zmax);
            }
            seg_area[i][j] = area_acc;
            if (area_acc < 0.08 * total_area && !(i == 0 && j == M - 1)) continue;

            double lo = zlo, hi = zhi;
            for (int it = 0; it < 18 && hi - lo > 1e-4; ++it) {
                double mid = 0.5 * (lo + hi);
                double c = 0.0, f = 0.0;
                eval_range_fast(i, j, mid, c, f);
                if (c - f / compact > 0.0) lo = mid;
                else hi = mid;
            }
            double h_opt = 0.5 * (lo + hi);
            double c = 0.0, f = 0.0;
            eval_range_fast(i, j, h_opt, c, f);
            seg_h[i][j] = h_opt;
            seg_cut[i][j] = c;
            seg_fill[i][j] = f;
            // DP 阶段采用台区内挖填与余缺快速代价（各阶段优胜方案随后再由精确 SPFA 调配终审）
            double s_span = items[b_end[j] - 1].s - items[b_start[i]].s;
            double est_d = std::max(5.0, 0.35 * s_span);
            double haul_est = std::min(c, f) * (est_d / 100.0) * clean_costs.haul_per_m3_100m;
            double surp = std::max(0.0, c - f / compact);
            double borr = std::max(0.0, f / compact - c);
            double sc = c * clean_costs.cut_unit_cost + f * clean_costs.fill_unit_cost + haul_est +
                        (surp * loose) * clean_costs.export_unit_cost + borr * clean_costs.borrow_unit_cost;
            if (std::isfinite(sc)) seg_cost[i][j] = sc;
        }
    }

    // DP[k][i][j]: 将条带 [0..j] 分为 k 级台阶，且最后一级为 [i..j] 时的最小累计总成本
    std::vector<std::vector<std::vector<double>>> dp(
        static_cast<size_t>(Kmax + 1), std::vector<std::vector<double>>(mu, std::vector<double>(mu, kInf)));
    std::vector<std::vector<std::vector<int>>> prev_p(
        static_cast<size_t>(Kmax + 1), std::vector<std::vector<int>>(mu, std::vector<int>(mu, -1)));

    for (int j = 0; j < M; ++j) {
        dp[1][0][j] = seg_cost[0][j];
    }
    for (int k = 2; k <= Kmax; ++k) {
        for (int i = k - 1; i < M; ++i) {
            for (int j = i; j < M; ++j) {
                if (!std::isfinite(seg_cost[i][j])) continue;
                double best_v = kInf;
                int best_p = -1;
                for (int p = k - 2; p <= i - 1; ++p) {
                    if (!std::isfinite(dp[k - 1][p][i - 1])) continue;
                    double dh = std::abs(seg_h[p][i - 1] - seg_h[i][j]);
                    double wcost = div_len[i - 1] * dh * wall_rate;
                    double cand = dp[k - 1][p][i - 1] + seg_cost[i][j] + wcost;
                    if (std::isfinite(cand) && cand < best_v) {
                        best_v = cand;
                        best_p = p;
                    }
                }
                dp[k][i][j] = best_v;
                prev_p[k][i][j] = best_p;
            }
        }
    }

    // 对每个候选台阶级数 k=1..Kmax 回溯最优点并做精确 SPFA 调配复核
    CalculationResult step_res;
    step_res.triangles.reserve(items.size());
    for (int k = 1; k <= Kmax; ++k) {
        int last_i = -1;
        double min_dp = kInf;
        for (int i = k - 1; i < M; ++i) {
            if (std::isfinite(dp[k][i][M - 1]) && dp[k][i][M - 1] < min_dp) {
                min_dp = dp[k][i][M - 1];
                last_i = i;
            }
        }
        if (last_i < 0 || !std::isfinite(min_dp)) continue;

        std::vector<std::pair<int, int>> segs;
        segs.reserve(static_cast<size_t>(k));
        int ci = last_i, cj = M - 1;
        bool valid_path = true;
        for (int kk = k; kk >= 1; --kk) {
            if (ci < 0 || cj < ci || cj >= M) {
                valid_path = false;
                break;
            }
            segs.push_back({ci, cj});
            int p = prev_p[kk][ci][cj];
            cj = ci - 1;
            ci = p;
        }
        if (!valid_path || static_cast<int>(segs.size()) != k) continue;
        std::reverse(segs.begin(), segs.end());

        step_res.triangles.clear();
        step_res.soil_balance.factors = sf;
        std::vector<BenchZone> zones;
        std::vector<BenchDivider> divs;
        double wall_sum = 0.0;
        double tot_c = 0.0, tot_f = 0.0;

        for (size_t bi = 0; bi < segs.size(); ++bi) {
            int si = segs[bi].first, sj = segs[bi].second;
            double h = seg_h[si][sj];
            double b_cut = 0.0, b_fill = 0.0;
            for (int idx = b_start[si]; idx < b_end[sj]; ++idx) {
                const auto& it = items[idx];
                double dz0 = it.p0.z - h, dz1 = it.p1.z - h, dz2 = it.p2.z - h;
                Triangle tri;
                tri.p0 = it.p0; tri.p1 = it.p1; tri.p2 = it.p2;
                tri.p0.design_z = h; tri.p1.design_z = h; tri.p2.design_z = h;
                tri.p0.delta_z = dz0; tri.p1.delta_z = dz1; tri.p2.delta_z = dz2;
                tri.area = it.area;
                const bool pos = (dz0 > 0.0 || dz1 > 0.0 || dz2 > 0.0);
                const bool neg = (dz0 < 0.0 || dz1 < 0.0 || dz2 < 0.0);
                if (!(pos && neg)) {
                    double vol = it.area * (dz0 + dz1 + dz2) / 3.0;
                    if (vol >= 0.0) tri.cut_volume = vol;
                    else tri.fill_volume = -vol;
                } else {
                    const XY p[3] = {{it.p0.x, it.p0.y}, {it.p1.x, it.p1.y}, {it.p2.x, it.p2.y}};
                    const double vals[3] = {dz0, dz1, dz2};
                    double cvol = clip_tri_by_sign_and_integrate(p, vals, true, nullptr);
                    double fvol = clip_tri_by_sign_and_integrate(p, vals, false, nullptr);
                    tri.cut_volume = std::max(0.0, cvol) * it.scale;
                    tri.fill_volume = std::max(0.0, -fvol) * it.scale;
                }
                b_cut += tri.cut_volume;
                b_fill += tri.fill_volume;
                step_res.triangles.push_back(std::move(tri));
            }
            tot_c += b_cut;
            tot_f += b_fill;
            zones.push_back({
                static_cast<int>(bi + 1),
                items[b_start[si]].s,
                items[b_end[sj] - 1].s,
                h, seg_area[si][sj], b_cut, b_fill
            });
            if (bi + 1 < segs.size()) {
                int cut_m = sj;
                double h_next = seg_h[segs[bi + 1].first][segs[bi + 1].second];
                double dh = std::abs(h - h_next);
                double wc = div_len[cut_m] * dh * wall_rate;
                wall_sum += wc;
                divs.push_back({div_s[cut_m], div_p0[cut_m], div_p1[cut_m], div_len[cut_m], dh, wc});
            }
        }
        step_res.total_cut = tot_c;
        step_res.total_fill = tot_f;
        step_res.net_volume = tot_c - tot_f;
        step_res.soil_balance = SoilBalance{tot_c, tot_f, sf};

        HaulPlanResult exact_haul = compute_haul_plan(step_res, 4, 3, clean_costs);
        double exact_tot = exact_haul.estimated_cost + wall_sum;

        if (std::isfinite(exact_tot) && exact_tot < best.total_cost) {
            best.bench_count = static_cast<int>(zones.size());
            best.benches = std::move(zones);
            best.dividers = std::move(divs);
            best.total_wall_cost = wall_sum;
            best.earthwork_cost = exact_haul.estimated_cost;
            best.total_cost = exact_tot;
        }
    }

    if (best.benches.empty()) {
        best.benches.push_back({
            1,
            items.front().s,
            items.back().s,
            bal.elevation,
            total_area,
            single_res.total_cut,
            single_res.total_fill
        });
    }

    best.savings_vs_single = best.single_pad_cost - best.total_cost;
    best.savings_pct = (best.single_pad_cost > 1e-6)
                           ? (best.savings_vs_single / best.single_pad_cost * 100.0)
                           : 0.0;
    auto t1 = std::chrono::steady_clock::now();
    best.elapsed_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();

    std::ostringstream oss;
    oss << std::fixed << std::setprecision(1)
        << "主坡向(" << best.slope_azimuth_deg << "°)动态规划优选 " << best.bench_count << " 级台阶：";
    for (size_t i = 0; i < best.benches.size(); ++i) {
        if (i > 0) oss << " / ";
        oss << "H" << best.benches[i].index << "=" << std::setprecision(2) << best.benches[i].elevation << "m";
    }
    oss << std::setprecision(0)
        << "，含挡墙总造价 ¥" << best.total_cost
        << "（较单平场省 " << std::setprecision(1) << best.savings_pct << "%，耗时 "
        << std::setprecision(2) << best.elapsed_ms << " ms）";
    best.summary = oss.str();
    return best;
}

} // namespace tin
