#include "core/delaunay.hpp"
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <map>
#include <numeric>
#include <queue>
#include <stdexcept>
#include <tuple>
#include <unordered_map>

namespace tin {

namespace {

struct DD {
    double hi;
    double lo;
};

inline DD two_sum(double a, double b) noexcept {
    double s = a + b;
    double bb = s - a;
    double err = (a - (s - bb)) + (b - bb);
    return {s, err};
}

inline DD two_diff(double a, double b) noexcept {
    double s = a - b;
    double bb = s - a;
    double err = (a - (s - bb)) - (b + bb);
    return {s, err};
}

inline DD two_prod(double a, double b) noexcept {
    double p = a * b;
    double err = std::fma(a, b, -p);
    return {p, err};
}

inline DD dd_add(DD a, DD b) noexcept {
    DD s = two_sum(a.hi, b.hi);
    DD t = two_sum(a.lo, b.lo);
    s.lo += t.hi;
    s = two_sum(s.hi, s.lo);
    s.lo += t.lo;
    return two_sum(s.hi, s.lo);
}

inline DD dd_sub(DD a, DD b) noexcept {
    return dd_add(a, {-b.hi, -b.lo});
}

inline DD dd_mul(DD a, DD b) noexcept {
    DD p = two_prod(a.hi, b.hi);
    p.lo += a.hi * b.lo + a.lo * b.hi;
    return two_sum(p.hi, p.lo);
}

inline DD dd_sqr(DD a) noexcept {
    DD p = two_prod(a.hi, a.hi);
    p.lo += 2.0 * a.hi * a.lo;
    return two_sum(p.hi, p.lo);
}

double dd_orient2d(const XY& a, const XY& b, const XY& c) noexcept {
    DD dx1 = two_diff(b.x, a.x);
    DD dy1 = two_diff(b.y, a.y);
    DD dx2 = two_diff(c.x, a.x);
    DD dy2 = two_diff(c.y, a.y);
    DD det = dd_sub(dd_mul(dx1, dy2), dd_mul(dy1, dx2));
    return det.hi + det.lo;
}

double dd_incircle_ccw(const XY& a, const XY& b, const XY& c, const XY& d) noexcept {
    DD adx = two_diff(a.x, d.x), ady = two_diff(a.y, d.y);
    DD bdx = two_diff(b.x, d.x), bdy = two_diff(b.y, d.y);
    DD cdx = two_diff(c.x, d.x), cdy = two_diff(c.y, d.y);

    DD ad2 = dd_add(dd_sqr(adx), dd_sqr(ady));
    DD bd2 = dd_add(dd_sqr(bdx), dd_sqr(bdy));
    DD cd2 = dd_add(dd_sqr(cdx), dd_sqr(cdy));

    DD bc = dd_sub(dd_mul(bdx, cdy), dd_mul(bdy, cdx));
    DD ca = dd_sub(dd_mul(cdx, ady), dd_mul(cdy, adx));
    DD ab = dd_sub(dd_mul(adx, bdy), dd_mul(ady, bdx));

    DD sum = dd_add(dd_add(dd_mul(ad2, bc), dd_mul(bd2, ca)), dd_mul(cd2, ab));
    return sum.hi + sum.lo;
}

inline double fast_orient2d(const XY& a, const XY& b, const XY& c) noexcept {
    return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
}

inline double fast_incircle_ccw(const XY& a, const XY& b, const XY& c, const XY& d) noexcept {
    double adx = a.x - d.x, ady = a.y - d.y;
    double bdx = b.x - d.x, bdy = b.y - d.y;
    double cdx = c.x - d.x, cdy = c.y - d.y;
    double ad = adx * adx + ady * ady;
    double bd = bdx * bdx + bdy * bdy;
    double cd = cdx * cdx + cdy * cdy;
    return ad * (bdx * cdy - bdy * cdx)
         + bd * (cdx * ady - cdy * adx)
         + cd * (adx * bdy - ady * bdx);
}

inline double orient2d(const XY& a, const XY& b, const XY& c) noexcept {
    double detleft = (b.x - a.x) * (c.y - a.y);
    double detright = (b.y - a.y) * (c.x - a.x);
    double det = detleft - detright;
    if (det == 0.0 && ((b.x == a.x && c.x == a.x) || (b.y == a.y && c.y == a.y))) {
        return 0.0;
    }
    double detsum = std::abs(detleft) + std::abs(detright);
    if (std::abs(det) >= 3.3306690738754716e-16 * detsum) {
        return det;
    }
    return dd_orient2d(a, b, c);
}

// a, b, c 逆时针时 > 0 表示 d 在外接圆内（自适应 FMA Double-Double 精确兜底）
inline double in_circle_ccw(const XY& a, const XY& b, const XY& c, const XY& d) noexcept {
    double adx = a.x - d.x, ady = a.y - d.y;
    double bdx = b.x - d.x, bdy = b.y - d.y;
    double cdx = c.x - d.x, cdy = c.y - d.y;
    double ad = adx * adx + ady * ady;
    double bd = bdx * bdx + bdy * bdy;
    double cd = cdx * cdx + cdy * cdy;

    double bdxcdy = bdx * cdy, bdycdx = bdy * cdx;
    double cdxady = cdx * ady, cdyadx = cdy * adx;
    double adxbdy = adx * bdy, adybdx = ady * bdx;
    double det = ad * (bdxcdy - bdycdx)
               + bd * (cdxady - cdyadx)
               + cd * (adxbdy - adybdx);
    double permanent = (std::abs(bdxcdy) + std::abs(bdycdx)) * ad
                     + (std::abs(cdxady) + std::abs(cdyadx)) * bd
                     + (std::abs(adxbdy) + std::abs(adybdx)) * cd;
    if (std::abs(det) >= 1.1102230246251565e-14 * permanent) {
        return det;
    }
    return dd_incircle_ccw(a, b, c, d);
}

struct LTri {
    int v[3];
    int nb[3]; // nb[k] 是边 (v[(k+1)%3], v[(k+2)%3]) 对侧相邻三角形索引，-1 表示边界
};

uint64_t hilbert_xy2d(uint32_t n_dim, uint32_t x, uint32_t y) {
    uint64_t d = 0;
    for (uint32_t s = n_dim >> 1; s > 0; s >>= 1) {
        uint32_t rx = (x & s) != 0 ? 1U : 0U;
        uint32_t ry = (y & s) != 0 ? 1U : 0U;
        d += static_cast<uint64_t>(s) * static_cast<uint64_t>(s) * ((3U * rx) ^ ry);
        if (ry == 0U) {
            if (rx == 1U) {
                x = n_dim - 1U - x;
                y = n_dim - 1U - y;
            }
            std::swap(x, y);
        }
    }
    return d;
}

} // namespace

double robust_orient2d(const XY& a, const XY& b, const XY& c) {
    return orient2d(a, b, c);
}

double robust_incircle_ccw(const XY& a, const XY& b, const XY& c, const XY& d) {
    return in_circle_ccw(a, b, c, d);
}

std::vector<TriIndex> build_delaunay(const std::vector<XY>& points) {
    int n = static_cast<int>(points.size());
    if (n < 3) {
        throw std::runtime_error("至少需要 3 个不重复的测量点才能构建三角网");
    }

    double xmin = points[0].x, xmax = points[0].x;
    double ymin = points[0].y, ymax = points[0].y;
    for (const auto& p : points) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) {
            throw std::runtime_error("测量点坐标包含无效数值");
        }
        xmin = std::min(xmin, p.x);
        xmax = std::max(xmax, p.x);
        ymin = std::min(ymin, p.y);
        ymax = std::max(ymax, p.y);
    }
    double scale = std::max({xmax - xmin, ymax - ymin, 1.0});

    std::vector<XY> norm(n + 3);
    for (int i = 0; i < n; ++i) {
        norm[i] = {(points[i].x - xmin) / scale, (points[i].y - ymin) / scale};
    }
    // 超级三角形覆盖归一化空间
    int s0 = n, s1 = n + 1, s2 = n + 2;
    norm[s0] = {-100.0, -100.0};
    norm[s1] = {200.0, -100.0};
    norm[s2] = {50.0, 200.0};

    // 确定性 BRIO + 16-bit Hilbert 空间填充曲线排序：O(N) 4趟 LSD 基数排序 + 局部性行走
    const int rounds = (n >= 256) ? std::clamp(static_cast<int>(std::log2(static_cast<double>(n))) - 5, 2, 8) : 1;
    struct SortItem {
        uint64_t key;
        int idx;
    };
    std::vector<SortItem> items(static_cast<size_t>(n));
    for (int i = 0; i < n; ++i) {
        uint32_t hx = static_cast<uint32_t>(std::clamp(static_cast<int>(norm[static_cast<size_t>(i)].x * 65535.0), 0, 65535));
        uint32_t hy = static_cast<uint32_t>(std::clamp(static_cast<int>(norm[static_cast<size_t>(i)].y * 65535.0), 0, 65535));
        uint64_t hkey = hilbert_xy2d(65536U, hx, hy);
        uint64_t round = 0;
        if (rounds > 1) {
            uint32_t h = (static_cast<uint32_t>(i) + 1U) * 2654435761U;
            h ^= (h >> 16);
            int tz = 0;
            while (tz < rounds - 1 && ((h >> tz) & 1U) != 0U) ++tz;
            round = static_cast<uint64_t>((rounds - 1) - tz);
            if ((round & 1ULL) != 0ULL) {
                hkey = ((1ULL << 32) - 1ULL) - hkey;
            }
        }
        items[static_cast<size_t>(i)] = {(round << 32) | hkey, i};
    }
    if (n >= 4096) {
        std::vector<SortItem> tmp(static_cast<size_t>(n));
        auto radix_pass = [&](const std::vector<SortItem>& src, std::vector<SortItem>& dst, int shift, uint64_t mask) {
            uint32_t counts[2048]{};
            for (int i = 0; i < n; ++i) {
                ++counts[(src[static_cast<size_t>(i)].key >> shift) & mask];
            }
            uint32_t sum = 0;
            const size_t buckets = static_cast<size_t>(mask) + 1;
            for (size_t b = 0; b < buckets; ++b) {
                uint32_t c = counts[b];
                counts[b] = sum;
                sum += c;
            }
            for (int i = 0; i < n; ++i) {
                const SortItem& it = src[static_cast<size_t>(i)];
                dst[counts[(it.key >> shift) & mask]++] = it;
            }
        };
        radix_pass(items, tmp, 0, 2047ULL);
        radix_pass(tmp, items, 11, 2047ULL);
        radix_pass(items, tmp, 22, 1023ULL);
        radix_pass(tmp, items, 32, 15ULL);
    } else {
        std::sort(items.begin(), items.end(), [&](const SortItem& a, const SortItem& b) {
            if (a.key != b.key) return a.key < b.key;
            if (norm[static_cast<size_t>(a.idx)].x != norm[static_cast<size_t>(b.idx)].x) {
                return norm[static_cast<size_t>(a.idx)].x < norm[static_cast<size_t>(b.idx)].x;
            }
            return norm[static_cast<size_t>(a.idx)].y < norm[static_cast<size_t>(b.idx)].y;
        });
    }
    std::vector<int> order(static_cast<size_t>(n));
    for (int i = 0; i < n; ++i) order[static_cast<size_t>(i)] = items[static_cast<size_t>(i)].idx;

    std::vector<LTri> tris;
    tris.reserve(static_cast<size_t>(n) * 2 + 8);
    tris.push_back({{s0, s1, s2}, {-1, -1, -1}});

    auto replace_nbr = [&](int tri_id, int old_nbr, int new_nbr) {
        if (tri_id < 0 || old_nbr == new_nbr) return;
        int* nb = tris[static_cast<size_t>(tri_id)].nb;
        for (int k = 0; k < 3; ++k) {
            if (nb[k] == old_nbr) {
                nb[k] = new_nbr;
                return;
            }
        }
    };

    auto find_nbr_corner = [&](int tri_id, int target_nbr) -> int {
        const int* nb = tris[static_cast<size_t>(tri_id)].nb;
        if (nb[0] == target_nbr) return 0;
        if (nb[1] == target_nbr) return 1;
        return 2;
    };

    std::vector<int> flip_stack;
    flip_stack.reserve(64);
    int last_tri = 0;

    for (int p : order) {
        const XY& pt = norm[p];

        // 1. 从 last_tri 出发进行 O(1) 期望步数的方向行走定位包含 pt 的三角形
        int cur = last_tri;
        int steps = 0;
        const int max_steps = std::min<int>(2048, static_cast<int>(tris.size()) + 16);
        bool located = false;
        double last_o[3] = {0.0, 0.0, 0.0};
        while (steps < max_steps) {
            const LTri& t = tris[static_cast<size_t>(cur)];
            const XY& a = norm[t.v[0]];
            const XY& b = norm[t.v[1]];
            const XY& c = norm[t.v[2]];
            double o0 = fast_orient2d(b, c, pt);
            double o1 = fast_orient2d(c, a, pt);
            double o2 = fast_orient2d(a, b, pt);
            int next_k = -1;
            double worst = -1e-13;
            if (o0 < worst && t.nb[0] >= 0) { worst = o0; next_k = 0; }
            if (o1 < worst && t.nb[1] >= 0) { worst = o1; next_k = 1; }
            if (o2 < worst && t.nb[2] >= 0) { worst = o2; next_k = 2; }
            if (next_k < 0) {
                last_o[0] = o0;
                last_o[1] = o1;
                last_o[2] = o2;
                located = true;
                break;
            }
            cur = t.nb[next_k];
            ++steps;
        }
        if (!located) {
            for (int ti = 0; ti < static_cast<int>(tris.size()); ++ti) {
                const LTri& t = tris[static_cast<size_t>(ti)];
                double o0 = fast_orient2d(norm[t.v[1]], norm[t.v[2]], pt);
                double o1 = fast_orient2d(norm[t.v[2]], norm[t.v[0]], pt);
                double o2 = fast_orient2d(norm[t.v[0]], norm[t.v[1]], pt);
                if (o0 >= -1e-11 && o1 >= -1e-11 && o2 >= -1e-11) {
                    cur = ti;
                    last_o[0] = o0;
                    last_o[1] = o1;
                    last_o[2] = o2;
                    located = true;
                    break;
                }
            }
        }
        if (!located) continue;

        // 判断点是否近似落在某条边上：若共线则执行 2->4 剖分，避免产生零面积退化三角形
        const LTri tcopy = tris[static_cast<size_t>(cur)];
        int edge_k = -1;
        double min_norm_d2 = 1e30;
        for (int k = 0; k < 3; ++k) {
            if (tcopy.nb[k] < 0) continue;
            double o = last_o[k];
            double o2 = o * o;
            if (o2 >= 1e-16) continue;
            const XY& eu = norm[tcopy.v[(k + 1) % 3]];
            const XY& ev = norm[tcopy.v[(k + 2) % 3]];
            double edx = ev.x - eu.x;
            double edy = ev.y - eu.y;
            double elen2 = edx * edx + edy * edy;
            if (elen2 > 1e-28 && o2 < 1e-22 * elen2) {
                double d2 = o2 / elen2;
                if (d2 < min_norm_d2) {
                    min_norm_d2 = d2;
                    edge_k = k;
                }
            }
        }

        flip_stack.clear();
        if (edge_k >= 0) {
            // 2 -> 4 边分裂
            int a = tcopy.v[edge_k];
            int u = tcopy.v[(edge_k + 1) % 3];
            int v = tcopy.v[(edge_k + 2) % 3];
            int n_au = tcopy.nb[(edge_k + 2) % 3];
            int n_va = tcopy.nb[(edge_k + 1) % 3];
            int nt_id = tcopy.nb[edge_k];
            const LTri ntcopy = tris[static_cast<size_t>(nt_id)];
            int nk = find_nbr_corner(nt_id, cur);
            int b = ntcopy.v[nk];
            int n_bv = ntcopy.nb[(nk + 2) % 3];
            int n_ub = ntcopy.nb[(nk + 1) % 3];

            int id2 = static_cast<int>(tris.size());
            int id3 = id2 + 1;
            tris.resize(static_cast<size_t>(id3 + 1));

            tris[static_cast<size_t>(cur)]   = {{p, a, u}, {n_au, id3, id2}};
            tris[static_cast<size_t>(id2)]   = {{p, v, a}, {n_va, cur, nt_id}};
            tris[static_cast<size_t>(nt_id)] = {{p, b, v}, {n_bv, id2, id3}};
            tris[static_cast<size_t>(id3)]   = {{p, u, b}, {n_ub, nt_id, cur}};

            replace_nbr(n_va, cur, id2);
            replace_nbr(n_ub, nt_id, id3);

            flip_stack.push_back(cur);
            flip_stack.push_back(id2);
            flip_stack.push_back(nt_id);
            flip_stack.push_back(id3);
            last_tri = cur;
        } else {
            // 1 -> 3 内部分裂
            int v0 = tcopy.v[0], v1 = tcopy.v[1], v2 = tcopy.v[2];
            int nb0 = tcopy.nb[0], nb1 = tcopy.nb[1], nb2 = tcopy.nb[2];
            int id1 = static_cast<int>(tris.size());
            int id2 = id1 + 1;
            tris.resize(static_cast<size_t>(id2 + 1));

            tris[static_cast<size_t>(cur)] = {{p, v1, v2}, {nb0, id1, id2}};
            tris[static_cast<size_t>(id1)] = {{p, v2, v0}, {nb1, id2, cur}};
            tris[static_cast<size_t>(id2)] = {{p, v0, v1}, {nb2, cur, id1}};

            replace_nbr(nb1, cur, id1);
            replace_nbr(nb2, cur, id2);

            flip_stack.push_back(cur);
            flip_stack.push_back(id1);
            flip_stack.push_back(id2);
            last_tri = cur;
        }

        // 2. Lawson 局部对角线翻转恢复严格空圆性
        int flip_guard = 0;
        while (!flip_stack.empty() && flip_guard < 4096) {
            int ti_id = flip_stack.back();
            flip_stack.pop_back();
            const LTri ti = tris[static_cast<size_t>(ti_id)];
            int nti_id = ti.nb[0];
            if (nti_id < 0) continue;

            // ti 顶点恒为 (p, u, v)，suspect edge 为 u -> v
            int u = ti.v[1], v = ti.v[2];
            const LTri nti = tris[static_cast<size_t>(nti_id)];
            int nk = find_nbr_corner(nti_id, ti_id);
            int d = nti.v[nk];

            double ic = fast_incircle_ccw(norm[u], norm[d], norm[v], pt);
            if (ic <= 0.0) continue;
            double dux = norm[u].x - norm[d].x, duy = norm[u].y - norm[d].y;
            double dvx = norm[v].x - norm[d].x, dvy = norm[v].y - norm[d].y;
            double l2 = std::max({dux * dux + duy * duy, dvx * dvx + dvy * dvy, 1e-12});
            double thresh = (u < n && v < n && d < n) ? (1e-13 * l2 * l2) : 1e-13;
            if (ic <= thresh) continue;
            // 确保翻转后两个新三角形均有严格正面积（避免凸包/超三角形退化翻转）
            if (fast_orient2d(pt, norm[u], norm[d]) <= 1e-16 || fast_orient2d(pt, norm[d], norm[v]) <= 1e-16) {
                continue;
            }

            int n_pu = ti.nb[2];
            int n_vp = ti.nb[1];
            int n_dv = nti.nb[(nk + 2) % 3];
            int n_ud = nti.nb[(nk + 1) % 3];

            tris[static_cast<size_t>(ti_id)]  = {{p, u, d}, {n_ud, nti_id, n_pu}};
            tris[static_cast<size_t>(nti_id)] = {{p, d, v}, {n_dv, n_vp, ti_id}};

            replace_nbr(n_ud, nti_id, ti_id);
            replace_nbr(n_vp, ti_id, nti_id);

            flip_stack.push_back(ti_id);
            flip_stack.push_back(nti_id);
            ++flip_guard;
        }
    }

    std::vector<TriIndex> result;
    result.reserve(tris.size());
    const double area_eps = 1e-12 * scale * scale;
    const bool use_fast = (scale <= 1e5);
    for (const auto& t : tris) {
        if (t.v[0] >= n || t.v[1] >= n || t.v[2] >= n) continue;
        double area2 = use_fast
            ? fast_orient2d(points[t.v[0]], points[t.v[1]], points[t.v[2]])
            : orient2d(points[t.v[0]], points[t.v[1]], points[t.v[2]]);
        if (std::abs(area2) <= area_eps) continue;
        if (area2 < 0.0) {
            result.push_back({t.v[0], t.v[2], t.v[1]});
        } else {
            result.push_back({t.v[0], t.v[1], t.v[2]});
        }
    }

    if (result.empty()) {
        throw std::runtime_error("无法构建三角网：测量点全部共线或重复");
    }
    return result;
}

namespace {

class CDTMesh {
public:
    CDTMesh(const std::vector<XY>& pts, const std::vector<TriIndex>& tris) : p_(pts) {
        for (const auto& tri : tris) {
            int a = tri.a, b = tri.b, c = tri.c;
            if (orient2d(p_[a], p_[b], p_[c]) < 0.0) {
                std::swap(b, c);
            }
            add_tri(a, b, c);
        }
    }

    bool has_edge(int a, int b) const {
        return half_.count({a, b}) || half_.count({b, a});
    }

    void insert(int a, int b, double tol) {
        if (has_edge(a, b)) return;
        const XY& pa = p_[a];
        const XY& pb = p_[b];
        int r = -1, l = -1;
        auto it = out_.find(a);
        if (it != out_.end()) {
            for (int v : it->second) {
                int w = half_[{a, v}];
                if (orient2d(pa, p_[v], pb) > 0.0 && orient2d(pa, p_[w], pb) < 0.0) {
                    r = v;
                    l = w;
                    break;
                }
            }
        }
        if (r < 0 || l < 0) return; // 端点与边未按标准穿过，安全跳过

        struct Tri3 { int a, b, c; };
        std::vector<Tri3> crossed;
        std::vector<int> right_chain = {r};
        std::vector<int> left_chain = {l};
        crossed.push_back({a, r, l});

        double len = std::hypot(pb.x - pa.x, pb.y - pa.y);
        int guard = static_cast<int>(half_.size()) + 10;
        while (guard-- > 0) {
            auto hit = half_.find({l, r});
            if (hit == half_.end()) return;
            int x = hit->second;
            crossed.push_back({l, r, x});
            if (x == b) break;
            double side = orient2d(pa, pb, p_[x]);
            if (std::abs(side) <= tol * len) {
                return;
            }
            if (side < 0.0) {
                r = x;
                right_chain.push_back(x);
            } else {
                l = x;
                left_chain.push_back(x);
            }
        }
        if (guard <= 0) return;

        for (const auto& t : crossed) {
            remove_tri(t.a, t.b, t.c);
        }
        std::reverse(left_chain.begin(), left_chain.end());
        fill_cavity(a, b, left_chain);
        fill_cavity(b, a, right_chain);
    }

    std::vector<TriIndex> simplices() const {
        std::vector<TriIndex> out;
        for (const auto& kv : half_) {
            int u = kv.first.first;
            int v = kv.first.second;
            int w = kv.second;
            if (u < v && u < w) {
                out.push_back({u, v, w});
            }
        }
        return out;
    }

private:
    void add_tri(int a, int b, int c) {
        half_[{a, b}] = c;
        half_[{b, c}] = a;
        half_[{c, a}] = b;
        out_[a].insert(b);
        out_[b].insert(c);
        out_[c].insert(a);
    }

    void remove_tri(int a, int b, int c) {
        half_.erase({a, b});
        half_.erase({b, c});
        half_.erase({c, a});
        out_[a].erase(b);
        out_[b].erase(c);
        out_[c].erase(a);
    }

    void fill_cavity(int u, int v, const std::vector<int>& chain) {
        struct Task { int u, v; std::vector<int> ch; };
        std::vector<Task> stack;
        stack.push_back({u, v, chain});
        while (!stack.empty()) {
            Task cur = std::move(stack.back());
            stack.pop_back();
            if (cur.ch.empty()) continue;
            int best = 0;
            for (int i = 1; i < static_cast<int>(cur.ch.size()); ++i) {
                if (in_circle_ccw(p_[cur.u], p_[cur.v], p_[cur.ch[best]], p_[cur.ch[i]]) > 0.0) {
                    best = i;
                }
            }
            int c = cur.ch[best];
            add_tri(cur.u, cur.v, c);
            std::vector<int> left(cur.ch.begin(), cur.ch.begin() + best);
            std::vector<int> right(cur.ch.begin() + best + 1, cur.ch.end());
            stack.push_back({c, cur.v, std::move(left)});
            stack.push_back({cur.u, c, std::move(right)});
        }
    }

    const std::vector<XY>& p_;
    std::map<std::pair<int, int>, int> half_;
    std::map<int, std::set<int>> out_;
};

} // namespace

ConstrainedDelaunayResult build_constrained_delaunay(
    const std::vector<SurveyPoint>& base_points,
    const std::vector<Breakline>& breaklines,
    double tol) {

    ConstrainedDelaunayResult out;
    out.all_points = base_points;
    out.base_point_count = static_cast<int>(base_points.size());

    auto find_or_add = [&](const SurveyPoint& bp) -> int {
        for (int i = 0; i < static_cast<int>(out.all_points.size()); ++i) {
            if (std::hypot(out.all_points[i].x - bp.x, out.all_points[i].y - bp.y) <= tol) {
                return i;
            }
        }
        SurveyPoint copy = bp;
        if (copy.id.empty()) {
            copy.id = "FL" + std::to_string(out.all_points.size() + 1);
        }
        out.all_points.push_back(copy);
        return static_cast<int>(out.all_points.size()) - 1;
    };

    std::vector<std::pair<int, int>> raw_segs;
    for (const auto& line : breaklines) {
        if (line.points.size() < 2) continue;
        std::vector<int> idx;
        idx.reserve(line.points.size());
        for (const auto& pt : line.points) {
            idx.push_back(find_or_add(pt));
        }
        for (size_t i = 0; i + 1 < idx.size(); ++i) {
            if (idx[i] != idx[i + 1]) raw_segs.emplace_back(idx[i], idx[i + 1]);
        }
        if (line.closed && idx.size() >= 3 && idx.back() != idx.front()) {
            raw_segs.emplace_back(idx.back(), idx.front());
        }
    }

    // 约束边求交并加交点
    for (size_t i = 0; i < raw_segs.size(); ++i) {
        for (size_t j = i + 1; j < raw_segs.size(); ++j) {
            int a1 = raw_segs[i].first, a2 = raw_segs[i].second;
            int b1 = raw_segs[j].first, b2 = raw_segs[j].second;
            if (a1 == b1 || a1 == b2 || a2 == b1 || a2 == b2) continue;
            const auto& p1 = out.all_points[a1];
            const auto& p2 = out.all_points[a2];
            const auto& q1 = out.all_points[b1];
            const auto& q2 = out.all_points[b2];
            double rx = p2.x - p1.x, ry = p2.y - p1.y;
            double sx = q2.x - q1.x, sy = q2.y - q1.y;
            double denom = rx * sy - ry * sx;
            if (std::abs(denom) < 1e-14) continue;
            double qpx = q1.x - p1.x, qpy = q1.y - p1.y;
            double t = (qpx * sy - qpy * sx) / denom;
            double u = (qpx * ry - qpy * rx) / denom;
            double lr = std::hypot(rx, ry), ls = std::hypot(sx, sy);
            if (t * lr > tol && (1.0 - t) * lr > tol && u * ls > tol && (1.0 - u) * ls > tol) {
                SurveyPoint cross;
                cross.x = p1.x + t * rx;
                cross.y = p1.y + t * ry;
                cross.z = p1.z + t * (p2.z - p1.z);
                cross.design_z = p1.design_z + t * (p2.design_z - p1.design_z);
                cross.has_design_z = p1.has_design_z && p2.has_design_z;
                find_or_add(cross);
            }
        }
    }

    // 沿约束线段经过的中间点拆开
    std::set<std::pair<int, int>> split_edges;
    for (auto [a, b] : raw_segs) {
        const auto& pa = out.all_points[a];
        const auto& pb = out.all_points[b];
        double dx = pb.x - pa.x, dy = pb.y - pa.y;
        double length = std::hypot(dx, dy);
        if (length <= tol) continue;
        double ux = dx / length, uy = dy / length;
        std::vector<std::pair<double, int>> chain;
        chain.emplace_back(0.0, a);
        chain.emplace_back(length, b);
        for (int k = 0; k < static_cast<int>(out.all_points.size()); ++k) {
            if (k == a || k == b) continue;
            double rx = out.all_points[k].x - pa.x;
            double ry = out.all_points[k].y - pa.y;
            double along = rx * ux + ry * uy;
            double across = std::abs(rx * uy - ry * ux);
            if (across <= tol && along > tol && along < length - tol) {
                chain.emplace_back(along, k);
            }
        }
        std::sort(chain.begin(), chain.end());
        for (size_t k = 0; k + 1 < chain.size(); ++k) {
            int u = chain[k].second, v = chain[k + 1].second;
            if (u != v) split_edges.insert({std::min(u, v), std::max(u, v)});
        }
    }

    std::vector<XY> xy(out.all_points.size());
    for (size_t i = 0; i < out.all_points.size(); ++i) {
        xy[i] = {out.all_points[i].x, out.all_points[i].y};
    }

    auto base_tris = build_delaunay(xy);
    if (split_edges.empty()) {
        out.simplices = std::move(base_tris);
        return out;
    }

    CDTMesh mesh(xy, base_tris);
    for (auto [u, v] : split_edges) {
        mesh.insert(u, v, tol);
    }
    out.simplices = mesh.simplices();
    out.constrained_edges = std::move(split_edges);
    return out;
}

std::vector<XY> convex_hull(const std::vector<XY>& points) {
    if (points.size() < 3) return points;
    std::vector<XY> pts = points;
    std::sort(pts.begin(), pts.end(), [](const XY& a, const XY& b) {
        if (a.x != b.x) return a.x < b.x;
        return a.y < b.y;
    });
    pts.erase(std::unique(pts.begin(), pts.end()), pts.end());
    if (pts.size() < 3) return pts;

    std::vector<XY> lower, upper;
    for (const auto& p : pts) {
        while (lower.size() >= 2 && orient2d(lower[lower.size() - 2], lower.back(), p) <= 0.0) {
            lower.pop_back();
        }
        lower.push_back(p);
    }
    for (int i = static_cast<int>(pts.size()) - 1; i >= 0; --i) {
        const auto& p = pts[i];
        while (upper.size() >= 2 && orient2d(upper[upper.size() - 2], upper.back(), p) <= 0.0) {
            upper.pop_back();
        }
        upper.push_back(p);
    }
    lower.pop_back();
    upper.pop_back();
    lower.insert(lower.end(), upper.begin(), upper.end());
    return lower;
}

std::pair<std::vector<XY>, double> outline_from_points(const std::vector<XY>& points, double max_edge) {
    // O(N) 空间哈希去重（替代旧 O(N^2) 双重循环）
    std::vector<XY> uniq;
    uniq.reserve(points.size());
    constexpr double kInvCell = 1e5; // cell width 1e-5 m
    auto hash_cell = [](long long ix, long long iy) -> std::uint64_t {
        return (static_cast<std::uint64_t>(static_cast<std::uint32_t>(ix)) << 32) |
               static_cast<std::uint32_t>(iy);
    };
    std::unordered_map<std::uint64_t, std::vector<int>> dedup_grid;
    dedup_grid.reserve(points.size());
    for (const auto& p : points) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
        long long cx = static_cast<long long>(std::llround(p.x * kInvCell));
        long long cy = static_cast<long long>(std::llround(p.y * kInvCell));
        bool dup = false;
        for (long long dy = -1; dy <= 1 && !dup; ++dy) {
            for (long long dx = -1; dx <= 1; ++dx) {
                auto it = dedup_grid.find(hash_cell(cx + dx, cy + dy));
                if (it == dedup_grid.end()) continue;
                for (int qidx : it->second) {
                    const XY& q = uniq[static_cast<size_t>(qidx)];
                    double ex = p.x - q.x, ey = p.y - q.y;
                    if (ex * ex + ey * ey <= 1e-12) {
                        dup = true;
                        break;
                    }
                }
                if (dup) break;
            }
        }
        if (!dup) {
            int nid = static_cast<int>(uniq.size());
            uniq.push_back(p);
            dedup_grid[hash_cell(cx, cy)].push_back(nid);
        }
    }
    if (uniq.size() < 3) {
        throw std::runtime_error("至少需要 3 个位置不同的测点才能生成外轮廓");
    }

    auto tris = build_delaunay(uniq);
    int nt = static_cast<int>(tris.size());
    int nv = static_cast<int>(uniq.size());

    // 构建邻接信息（扁平数组排序 O(N log N) 配对，消除 O(N log N) 红黑树动态分配）
    std::vector<std::array<int, 3>> vert(nt);
    std::vector<std::array<int, 3>> nbr(nt, {-1, -1, -1});
    struct EdgeRec {
        std::uint64_t key;
        int t;
        int k;
    };
    std::vector<EdgeRec> edges;
    edges.reserve(static_cast<size_t>(nt) * 3);
    std::vector<double> all_lengths;
    all_lengths.reserve(static_cast<size_t>(nt) * 3);

    for (int t = 0; t < nt; ++t) {
        vert[t] = {tris[t].a, tris[t].b, tris[t].c};
        for (int k = 0; k < 3; ++k) {
            int u = vert[t][(k + 1) % 3];
            int v = vert[t][(k + 2) % 3];
            all_lengths.push_back(std::hypot(uniq[u].x - uniq[v].x, uniq[u].y - uniq[v].y));
            int a = std::min(u, v), b = std::max(u, v);
            std::uint64_t key = (static_cast<std::uint64_t>(static_cast<std::uint32_t>(a)) << 32) |
                                static_cast<std::uint32_t>(b);
            edges.push_back(EdgeRec{key, t, k});
        }
    }
    std::sort(edges.begin(), edges.end(), [](const EdgeRec& x, const EdgeRec& y) {
        return x.key < y.key;
    });
    for (size_t i = 0; i + 1 < edges.size(); ++i) {
        if (edges[i].key == edges[i + 1].key) {
            int t1 = edges[i].t, k1 = edges[i].k;
            int t2 = edges[i + 1].t, k2 = edges[i + 1].k;
            nbr[t1][k1] = t2;
            nbr[t2][k2] = t1;
            ++i;
        }
    }

    if (max_edge < 0.0) {
        std::sort(all_lengths.begin(), all_lengths.end());
        size_t p95 = std::min(all_lengths.size() - 1, static_cast<size_t>(all_lengths.size() * 0.95));
        double raw = 1.4 * all_lengths[p95];
        if (raw > 0.0) {
            double step = std::pow(10.0, std::floor(std::log10(raw)) - 1.0);
            max_edge = std::ceil(raw / step - 1e-9) * step;
        }
    }

    auto edge_len = [&](int t, int k) {
        int a = vert[t][(k + 1) % 3], b = vert[t][(k + 2) % 3];
        return std::hypot(uniq[a].x - uniq[b].x, uniq[a].y - uniq[b].y);
    };

    std::vector<bool> alive(nt, true);
    std::vector<bool> on_outline(nv, false);

    struct HeapItem {
        double len;
        int t;
        int k;
        bool operator<(const HeapItem& o) const { return len < o.len; }
    };
    std::priority_queue<HeapItem> pq;

    for (int t = 0; t < nt; ++t) {
        for (int k = 0; k < 3; ++k) {
            if (nbr[t][k] == -1) {
                on_outline[vert[t][(k + 1) % 3]] = true;
                on_outline[vert[t][(k + 2) % 3]] = true;
                pq.push({edge_len(t, k), t, k});
            }
        }
    }

    if (max_edge > 0.0) {
        while (!pq.empty()) {
            auto item = pq.top();
            pq.pop();
            if (item.len <= max_edge) break;
            if (!alive[item.t] || nbr[item.t][item.k] != -1) continue;
            int apex = vert[item.t][item.k];
            if (on_outline[apex]) continue;
            alive[item.t] = false;
            on_outline[apex] = true;
            for (int other : {(item.k + 1) % 3, (item.k + 2) % 3}) {
                int inner = nbr[item.t][other];
                if (inner < 0 || !alive[inner]) continue;
                for (int s = 0; s < 3; ++s) {
                    if (nbr[inner][s] == item.t) {
                        nbr[inner][s] = -1;
                        pq.push({edge_len(inner, s), inner, s});
                        break;
                    }
                }
            }
        }
    }

    std::map<int, std::vector<int>> links;
    for (int t = 0; t < nt; ++t) {
        if (!alive[t]) continue;
        for (int k = 0; k < 3; ++k) {
            if (nbr[t][k] == -1) {
                int a = vert[t][(k + 1) % 3], b = vert[t][(k + 2) % 3];
                links[a].push_back(b);
                links[b].push_back(a);
            }
        }
    }
    if (links.empty()) {
        return {convex_hull(uniq), max_edge};
    }

    int start = links.begin()->first;
    std::vector<int> order = {start};
    int prev = -1, cur = start;
    for (size_t step = 0; step < links.size() + 5; ++step) {
        const auto& adj = links[cur];
        if (adj.size() < 2) break;
        int nxt = (adj[0] == prev) ? adj[1] : adj[0];
        if (nxt == start) break;
        order.push_back(nxt);
        prev = cur;
        cur = nxt;
    }

    std::vector<XY> ring;
    ring.reserve(order.size());
    for (int idx : order) ring.push_back(uniq[idx]);
    return {ring, max_edge};
}

// ---------------------------------------------------------------------------
// TinSurface
// ---------------------------------------------------------------------------

void TinSurface::build(const std::vector<XY>& pts,
                       const std::vector<TriIndex>& simplices,
                       std::vector<double> natural_z,
                       std::vector<double> design_z) {
    pts_ = pts;
    simplices_ = simplices;
    nat_z_ = std::move(natural_z);
    des_z_ = std::move(design_z);
    cell_offsets_.clear();
    cell_indices_.clear();
    grid_ready_ = false;
}

void TinSurface::ensure_grid() const {
    if (grid_ready_ || pts_.empty() || simplices_.empty()) return;
    grid_ready_ = true;

    xmin_ = xmax_ = pts_[0].x;
    ymin_ = ymax_ = pts_[0].y;
    for (const auto& p : pts_) {
        xmin_ = std::min(xmin_, p.x);
        xmax_ = std::max(xmax_, p.x);
        ymin_ = std::min(ymin_, p.y);
        ymax_ = std::max(ymax_, p.y);
    }

    grid_res_ = std::clamp(static_cast<int>(std::sqrt(static_cast<double>(simplices_.size()))), 4, 128);
    double span_x = std::max(xmax_ - xmin_, 1e-6);
    double span_y = std::max(ymax_ - ymin_, 1e-6);
    cell_w_ = span_x / grid_res_;
    cell_h_ = span_y / grid_res_;
    const double inv_cell_w = 1.0 / cell_w_;
    const double inv_cell_h = 1.0 / cell_h_;

    const int num_cells = grid_res_ * grid_res_;
    cell_offsets_.assign(static_cast<size_t>(num_cells + 1), 0);

    struct TriBox {
        int gx0, gx1, gy0, gy1;
    };
    const int nt = static_cast<int>(simplices_.size());
    std::vector<TriBox> boxes(static_cast<size_t>(nt));

    for (int ti = 0; ti < nt; ++ti) {
        const auto& t = simplices_[static_cast<size_t>(ti)];
        const XY& a = pts_[static_cast<size_t>(t.a)];
        const XY& b = pts_[static_cast<size_t>(t.b)];
        const XY& c = pts_[static_cast<size_t>(t.c)];
        double tx0 = std::min({a.x, b.x, c.x});
        double tx1 = std::max({a.x, b.x, c.x});
        double ty0 = std::min({a.y, b.y, c.y});
        double ty1 = std::max({a.y, b.y, c.y});
        int gx0 = std::clamp(static_cast<int>((tx0 - xmin_) * inv_cell_w), 0, grid_res_ - 1);
        int gx1 = std::clamp(static_cast<int>((tx1 - xmin_) * inv_cell_w), 0, grid_res_ - 1);
        int gy0 = std::clamp(static_cast<int>((ty0 - ymin_) * inv_cell_h), 0, grid_res_ - 1);
        int gy1 = std::clamp(static_cast<int>((ty1 - ymin_) * inv_cell_h), 0, grid_res_ - 1);
        boxes[static_cast<size_t>(ti)] = {gx0, gx1, gy0, gy1};
        for (int gy = gy0; gy <= gy1; ++gy) {
            const int row = gy * grid_res_;
            for (int gx = gx0; gx <= gx1; ++gx) {
                ++cell_offsets_[static_cast<size_t>(row + gx + 1)];
            }
        }
    }

    for (int c = 1; c <= num_cells; ++c) {
        cell_offsets_[static_cast<size_t>(c)] += cell_offsets_[static_cast<size_t>(c - 1)];
    }
    cell_indices_.resize(static_cast<size_t>(cell_offsets_[static_cast<size_t>(num_cells)]));
    std::vector<int> write_pos = cell_offsets_;

    for (int ti = 0; ti < nt; ++ti) {
        const auto& box = boxes[static_cast<size_t>(ti)];
        for (int gy = box.gy0; gy <= box.gy1; ++gy) {
            const int row = gy * grid_res_;
            for (int gx = box.gx0; gx <= box.gx1; ++gx) {
                const int pos = write_pos[static_cast<size_t>(row + gx)]++;
                cell_indices_[static_cast<size_t>(pos)] = ti;
            }
        }
    }
}

int TinSurface::find_simplex(double x, double y, double& w0, double& w1, double& w2) const {
    if (simplices_.empty()) return -1;
    ensure_grid();
    if (cell_offsets_.empty()) return -1;
    if (x < xmin_ - 1e-6 || x > xmax_ + 1e-6 || y < ymin_ - 1e-6 || y > ymax_ + 1e-6) {
        return -1;
    }
    int gx = std::clamp(static_cast<int>((x - xmin_) / cell_w_), 0, grid_res_ - 1);
    int gy = std::clamp(static_cast<int>((y - ymin_) / cell_h_), 0, grid_res_ - 1);
    const int cell = gy * grid_res_ + gx;
    const int begin = cell_offsets_[static_cast<size_t>(cell)];
    const int end = cell_offsets_[static_cast<size_t>(cell + 1)];
    for (int idx = begin; idx < end; ++idx) {
        const int ti = cell_indices_[static_cast<size_t>(idx)];
        const auto& t = simplices_[static_cast<size_t>(ti)];
        const XY& a = pts_[static_cast<size_t>(t.a)];
        const XY& b = pts_[static_cast<size_t>(t.b)];
        const XY& c = pts_[static_cast<size_t>(t.c)];
        double denom = (b.y - c.y) * (a.x - c.x) + (c.x - b.x) * (a.y - c.y);
        if (std::abs(denom) <= 1e-18) continue;
        double u = ((b.y - c.y) * (x - c.x) + (c.x - b.x) * (y - c.y)) / denom;
        double v = ((c.y - a.y) * (x - c.x) + (a.x - c.x) * (y - c.y)) / denom;
        double w = 1.0 - u - v;
        if (u >= -1e-9 && v >= -1e-9 && w >= -1e-9) {
            w0 = u;
            w1 = v;
            w2 = w;
            return ti;
        }
    }
    return -1;
}

std::pair<double, double> TinSurface::interpolate(double x, double y) const {
    double w0 = 0.0, w1 = 0.0, w2 = 0.0;
    int ti = find_simplex(x, y, w0, w1, w2);
    if (ti < 0) {
        double nan = std::numeric_limits<double>::quiet_NaN();
        return {nan, nan};
    }
    const auto& t = simplices_[ti];
    double nat = w0 * nat_z_[t.a] + w1 * nat_z_[t.b] + w2 * nat_z_[t.c];
    double des = w0 * des_z_[t.a] + w1 * des_z_[t.b] + w2 * des_z_[t.c];
    return {nat, des};
}

namespace {

// 最小二乘平面 z = a*(x-x0) + b*(y-y0) + c 拟合（带高斯消元）
double fit_local_plane(const std::vector<XY>& pts,
                       const std::vector<double>& vals,
                       const std::vector<int>& idxs,
                       double x0, double y0) {
    if (idxs.empty()) return std::numeric_limits<double>::quiet_NaN();
    double m[3][4] = {};
    for (int k : idxs) {
        double dx = pts[k].x - x0;
        double dy = pts[k].y - y0;
        double z = vals[k];
        m[0][0] += dx * dx; m[0][1] += dx * dy; m[0][2] += dx; m[0][3] += dx * z;
        m[1][0] += dx * dy; m[1][1] += dy * dy; m[1][2] += dy; m[1][3] += dy * z;
        m[2][0] += dx;      m[2][1] += dy;      m[2][2] += 1;  m[2][3] += z;
    }
    // 部分主元高斯消元
    for (int col = 0; col < 3; ++col) {
        int piv = col;
        for (int r = col + 1; r < 3; ++r) {
            if (std::abs(m[r][col]) > std::abs(m[piv][col])) piv = r;
        }
        if (std::abs(m[piv][col]) < 1e-12) {
            return vals[idxs.front()];
        }
        if (piv != col) {
            for (int j = col; j < 4; ++j) std::swap(m[piv][j], m[col][j]);
        }
        for (int r = col + 1; r < 3; ++r) {
            double f = m[r][col] / m[col][col];
            for (int j = col; j < 4; ++j) m[r][j] -= f * m[col][j];
        }
    }
    double c2 = m[2][3] / m[2][2];
    return std::isfinite(c2) ? c2 : vals[idxs.front()];
}

} // namespace

std::tuple<double, double, bool> TinSurface::extrapolate(double x, double y) const {
    auto [nat, des] = interpolate(x, y);
    if (std::isfinite(nat) && std::isfinite(des)) {
        return {nat, des, false};
    }
    if (pts_.empty()) {
        double nan = std::numeric_limits<double>::quiet_NaN();
        return {nan, nan, true};
    }
    std::vector<std::pair<double, int>> dists(pts_.size());
    for (int i = 0; i < static_cast<int>(pts_.size()); ++i) {
        double dx = pts_[i].x - x;
        double dy = pts_[i].y - y;
        dists[i] = {dx * dx + dy * dy, i};
    }
    size_t k = std::min<size_t>(8, pts_.size());
    std::partial_sort(dists.begin(), dists.begin() + k, dists.end());
    std::vector<int> nearest(k);
    for (size_t i = 0; i < k; ++i) nearest[i] = dists[i].second;

    double nat_ext = fit_local_plane(pts_, nat_z_, nearest, x, y);
    double des_ext = fit_local_plane(pts_, des_z_, nearest, x, y);
    return {nat_ext, des_ext, true};
}

std::vector<XY> TinSurface::hull() const {
    return convex_hull(pts_);
}

} // namespace tin
