#include "core/delaunay.hpp"
#include <algorithm>
#include <array>
#include <atomic>
#include <bit>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <limits>
#include <queue>
#include <stdexcept>
#include <tuple>
#include <unordered_map>
#include <utility>
#include <vector>

namespace tin {

namespace {

std::atomic<std::uint64_t> g_orient2d_calls{0};
std::atomic<std::uint64_t> g_orient2d_exact_fallbacks{0};
std::atomic<std::uint64_t> g_incircle_calls{0};
std::atomic<std::uint64_t> g_incircle_exact_fallbacks{0};

inline void accumulate_predicate_stats(const PredicateStats& local) noexcept {
    if (local.orient2d_calls) {
        g_orient2d_calls.fetch_add(local.orient2d_calls, std::memory_order_relaxed);
    }
    if (local.orient2d_exact_fallbacks) {
        g_orient2d_exact_fallbacks.fetch_add(local.orient2d_exact_fallbacks, std::memory_order_relaxed);
    }
    if (local.incircle_calls) {
        g_incircle_calls.fetch_add(local.incircle_calls, std::memory_order_relaxed);
    }
    if (local.incircle_exact_fallbacks) {
        g_incircle_exact_fallbacks.fetch_add(local.incircle_exact_fallbacks, std::memory_order_relaxed);
    }
}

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

int expansion_sum_zeroelim(int elen, const double* e, int flen, const double* f,
                           double* h, int hcap) noexcept {
    if (hcap <= 0) return 0;
    int hlen = std::min(elen, hcap);
    for (int i = 0; i < hlen; ++i) h[i] = e[i];
    for (int j = 0; j < flen; ++j) {
        double q = f[j];
        int out = 0;
        for (int i = 0; i < hlen; ++i) {
            DD s = two_sum(q, h[i]);
            q = s.hi;
            if (s.lo != 0.0 && out < hcap) {
                h[out++] = s.lo;
            }
        }
        if ((q != 0.0 || out == 0) && out < hcap) {
            h[out++] = q;
        }
        hlen = out;
    }
    return hlen;
}

int scale_expansion_zeroelim(int elen, const double* e, double b, double* h, int hcap) noexcept {
    if (elen <= 0 || hcap <= 0) return 0;
    if (b == 0.0) {
        h[0] = 0.0;
        return 1;
    }
    DD p = two_prod(e[0], b);
    double q = p.hi;
    int hindex = 0;
    if (p.lo != 0.0 && hindex < hcap) h[hindex++] = p.lo;
    for (int i = 1; i < elen; ++i) {
        DD prod = two_prod(e[i], b);
        DD s1 = two_sum(q, prod.lo);
        if (s1.lo != 0.0 && hindex < hcap) h[hindex++] = s1.lo;
        DD s2 = two_sum(prod.hi, s1.hi);
        q = s2.hi;
        if (s2.lo != 0.0 && hindex < hcap) h[hindex++] = s2.lo;
    }
    if ((q != 0.0 || hindex == 0) && hindex < hcap) {
        h[hindex++] = q;
    }
    return hindex;
}

int compress_expansion(int elen, const double* e, double* h, int hcap) noexcept {
    if (elen <= 0 || hcap <= 0) return 0;
    const int n = std::min(elen, hcap);
    double q = e[n - 1];
    int bottom = n - 1;
    for (int i = n - 2; i >= 0; --i) {
        DD s = two_sum(q, e[i]);
        if (s.lo != 0.0) {
            if (bottom >= 0) h[bottom--] = s.hi;
            q = s.lo;
        } else {
            q = s.hi;
        }
    }
    int top = 0;
    for (int i = bottom + 1; i < n; ++i) {
        DD s = two_sum(h[i], q);
        if (s.lo != 0.0 && top < hcap) {
            h[top++] = s.lo;
        }
        q = s.hi;
    }
    if ((q != 0.0 || top == 0) && top < hcap) {
        h[top++] = q;
    }
    return top;
}

int cross2_exact(double x1, double y1, double x2, double y2, double out[4]) noexcept {
    DD p1 = two_prod(x1, y2);
    DD p2 = two_prod(y1, x2);
    double e1[2] = {};
    int len1 = 0;
    if (p1.lo != 0.0) e1[len1++] = p1.lo;
    if (p1.hi != 0.0 || len1 == 0) e1[len1++] = p1.hi;
    double e2[2] = {};
    int len2 = 0;
    if (p2.lo != 0.0) e2[len2++] = -p2.lo;
    if (p2.hi != 0.0 || len2 == 0) e2[len2++] = -p2.hi;
    return expansion_sum_zeroelim(len1, e1, len2, e2, out, 4);
}

double rescale_signed_result(double val, int exp_shift) noexcept {
    if (val == 0.0 || exp_shift == 0) return val;
    double res = std::ldexp(val, exp_shift);
    if (res == 0.0) return (val > 0.0) ? 1e-300 : -1e-300;
    if (!std::isfinite(res)) return (val > 0.0) ? 1e300 : -1e300;
    return res;
}

#if defined(__GNUC__) || defined(__clang__)
#define TIN_NOINLINE_COLD __attribute__((noinline, cold))
#elif defined(_MSC_VER)
#define TIN_NOINLINE_COLD __declspec(noinline)
#else
#define TIN_NOINLINE_COLD
#endif

// Stage-3 精确 Shewchuk 浮点展开定向谓词（零堆分配，100% 精确符号，含 2 的幂次防溢出/下溢缩放）
TIN_NOINLINE_COLD double exact_orient2d(const XY& a, const XY& b, const XY& c) noexcept {
    if (!std::isfinite(a.x) || !std::isfinite(a.y) ||
        !std::isfinite(b.x) || !std::isfinite(b.y) ||
        !std::isfinite(c.x) || !std::isfinite(c.y)) {
        return std::numeric_limits<double>::quiet_NaN();
    }
    const double max_abs = std::max({
        std::abs(a.x), std::abs(a.y),
        std::abs(b.x), std::abs(b.y),
        std::abs(c.x), std::abs(c.y)
    });
    if (max_abs == 0.0) return 0.0;
    int exp = 0;
    std::frexp(max_abs, &exp);
    int shift = 0;
    double ax = a.x, ay = a.y, bx = b.x, by = b.y, cx = c.x, cy = c.y;
    if (exp > 120 || exp < -120) {
        shift = exp;
        const double inv = std::ldexp(1.0, -shift);
        ax *= inv; ay *= inv;
        bx *= inv; by *= inv;
        cx *= inv; cy *= inv;
    }
    double ab[4] = {}, bc[4] = {}, ca[4] = {};
    int ablen = cross2_exact(ax, ay, bx, by, ab);
    int bclen = cross2_exact(bx, by, cx, cy, bc);
    int calen = cross2_exact(cx, cy, ax, ay, ca);
    double abbc[8] = {}, sum[12] = {}, comp[12] = {};
    int abbclen = expansion_sum_zeroelim(ablen, ab, bclen, bc, abbc, 8);
    int slen = expansion_sum_zeroelim(abbclen, abbc, calen, ca, sum, 12);
    int clen = compress_expansion(slen, sum, comp, 12);
    if (clen > 1) {
        clen = compress_expansion(clen, comp, sum, 12);
        return rescale_signed_result(clen > 0 ? sum[clen - 1] : 0.0, 2 * shift);
    }
    return rescale_signed_result(clen > 0 ? comp[clen - 1] : 0.0, 2 * shift);
}

// Stage-3 精确 Shewchuk 浮点展开空圆谓词（零堆分配，彻底消除 106-bit 截断误零与旋转共圆死循环）
TIN_NOINLINE_COLD double exact_incircle_ccw(const XY& a, const XY& b, const XY& c, const XY& d) noexcept {
    if (!std::isfinite(a.x) || !std::isfinite(a.y) ||
        !std::isfinite(b.x) || !std::isfinite(b.y) ||
        !std::isfinite(c.x) || !std::isfinite(c.y) ||
        !std::isfinite(d.x) || !std::isfinite(d.y)) {
        return std::numeric_limits<double>::quiet_NaN();
    }
    const double max_abs = std::max({
        std::abs(a.x), std::abs(a.y),
        std::abs(b.x), std::abs(b.y),
        std::abs(c.x), std::abs(c.y),
        std::abs(d.x), std::abs(d.y)
    });
    if (max_abs == 0.0) return 0.0;
    int exp = 0;
    std::frexp(max_abs, &exp);
    int shift = 0;
    double ax = a.x, ay = a.y, bx = b.x, by = b.y;
    double cx = c.x, cy = c.y, dx = d.x, dy = d.y;
    if (exp > 60 || exp < -60) {
        shift = exp;
        const double inv = std::ldexp(1.0, -shift);
        ax *= inv; ay *= inv;
        bx *= inv; by *= inv;
        cx *= inv; cy *= inv;
        dx *= inv; dy *= inv;
    }

    double ab[4] = {}, bc[4] = {}, cd[4] = {}, da[4] = {}, ac[4] = {}, bd[4] = {};
    int ablen = cross2_exact(ax, ay, bx, by, ab);
    int bclen = cross2_exact(bx, by, cx, cy, bc);
    int cdlen = cross2_exact(cx, cy, dx, dy, cd);
    int dalen = cross2_exact(dx, dy, ax, ay, da);
    int aclen = cross2_exact(ax, ay, cx, cy, ac);
    int bdlen = cross2_exact(bx, by, dx, dy, bd);

    double neg_ac[4] = {}, neg_bd[4] = {};
    for (int i = 0; i < aclen && i < 4; ++i) neg_ac[i] = -ac[i];
    for (int i = 0; i < bdlen && i < 4; ++i) neg_bd[i] = -bd[i];

    auto sum3_orient = [](int l1, const double* e1, int l2, const double* e2,
                          int l3, const double* e3, double out[12]) noexcept -> int {
        double t12[8] = {}, raw[12] = {};
        int n12 = expansion_sum_zeroelim(l1, e1, l2, e2, t12, 8);
        int n123 = expansion_sum_zeroelim(n12, t12, l3, e3, raw, 12);
        return compress_expansion(n123, raw, out, 12);
    };

    // det = +(a^2)*orient(b,c,d) - (b^2)*orient(c,d,a) + (c^2)*orient(d,a,b) - (d^2)*orient(a,b,c)
    double bcd[12] = {}, cda[12] = {}, dab[12] = {}, abc[12] = {};
    int bcdlen = sum3_orient(bclen, bc, cdlen, cd, bdlen, neg_bd, bcd);
    int cdalen = sum3_orient(cdlen, cd, dalen, da, aclen, ac, cda);
    int dablen = sum3_orient(dalen, da, ablen, ab, bdlen, bd, dab);
    int abclen = sum3_orient(ablen, ab, bclen, bc, aclen, neg_ac, abc);

    auto scale_norm2 = [](int len, const double* e, double x, double y,
                          double out[96], bool negate) noexcept -> int {
        double tx1[24] = {}, tx2[48] = {}, ty1[24] = {}, ty2[48] = {}, raw[96] = {};
        int nx1 = scale_expansion_zeroelim(len, e, x, tx1, 24);
        int nx2 = scale_expansion_zeroelim(nx1, tx1, x, tx2, 48);
        int ny1 = scale_expansion_zeroelim(len, e, y, ty1, 24);
        int ny2 = scale_expansion_zeroelim(ny1, ty1, y, ty2, 48);
        int nsum = expansion_sum_zeroelim(nx2, tx2, ny2, ty2, raw, 96);
        int ncomp = compress_expansion(nsum, raw, out, 96);
        if (negate) {
            for (int i = 0; i < ncomp && i < 96; ++i) out[i] = -out[i];
        }
        return ncomp;
    };

    double a_term[96] = {}, b_term[96] = {}, c_term[96] = {}, d_term[96] = {};
    int alen = scale_norm2(bcdlen, bcd, ax, ay, a_term, false);
    int blen = scale_norm2(cdalen, cda, bx, by, b_term, true);
    int clen = scale_norm2(dablen, dab, cx, cy, c_term, false);
    int dlen = scale_norm2(abclen, abc, dx, dy, d_term, true);

    double ab_raw[192] = {}, ab_term[192] = {}, cd_raw[192] = {}, cd_term[192] = {};
    int ab_rlen = expansion_sum_zeroelim(alen, a_term, blen, b_term, ab_raw, 192);
    int ab_clen = compress_expansion(ab_rlen, ab_raw, ab_term, 192);
    int cd_rlen = expansion_sum_zeroelim(clen, c_term, dlen, d_term, cd_raw, 192);
    int cd_clen = compress_expansion(cd_rlen, cd_raw, cd_term, 192);

    double fin_raw[384] = {}, fin_comp[384] = {};
    int flen = expansion_sum_zeroelim(ab_clen, ab_term, cd_clen, cd_term, fin_raw, 384);
    int outlen = compress_expansion(flen, fin_raw, fin_comp, 384);
    if (outlen > 1) {
        outlen = compress_expansion(outlen, fin_comp, fin_raw, 384);
        return rescale_signed_result(outlen > 0 ? fin_raw[outlen - 1] : 0.0, 4 * shift);
    }
    return rescale_signed_result(outlen > 0 ? fin_comp[outlen - 1] : 0.0, 4 * shift);
}

// 隔离冷路径（noinline+cold 防 GCC 13 膨胀热循环栈帧与寄存器溢写）：
// 内置零舍入精确证书（免除规则网格斜共线点退化至 Stage-3），不满足时走 106-bit DD -> Stage-3 精确展开
TIN_NOINLINE_COLD double orient2d_slow(
    const XY& a, const XY& b, const XY& c, double det, double detsum, PredicateStats& st) noexcept {
    if (!std::isfinite(det) || !std::isfinite(detsum)) {
        if (!std::isfinite(a.x) || !std::isfinite(a.y) ||
            !std::isfinite(b.x) || !std::isfinite(b.y) ||
            !std::isfinite(c.x) || !std::isfinite(c.y)) {
            return det;
        }
        ++st.orient2d_exact_fallbacks;
        return exact_orient2d(a, b, c);
    }
    ++st.orient2d_exact_fallbacks;
    const DD dx1 = two_diff(b.x, a.x);
    const DD dy1 = two_diff(b.y, a.y);
    const DD dx2 = two_diff(c.x, a.x);
    const DD dy2 = two_diff(c.y, a.y);

    if (dx1.lo == 0.0 && dy1.lo == 0.0 && dx2.lo == 0.0 && dy2.lo == 0.0) {
        const DD p1 = two_prod(dx1.hi, dy2.hi);
        const DD p2 = two_prod(dy1.hi, dx2.hi);
        if (std::isfinite(p1.hi) && std::isfinite(p2.hi) &&
            (dx1.hi == 0.0 || std::abs(dx1.hi) >= 1e-140) &&
            (dy1.hi == 0.0 || std::abs(dy1.hi) >= 1e-140) &&
            (dx2.hi == 0.0 || std::abs(dx2.hi) >= 1e-140) &&
            (dy2.hi == 0.0 || std::abs(dy2.hi) >= 1e-140)) {
            if (p1.hi == p2.hi) {
                return p1.lo - p2.lo;
            }
            const double diff = (p1.hi - p2.hi) + (p1.lo - p2.lo);
            if (std::isfinite(diff) && diff != 0.0) {
                return diff;
            }
        }
    }

    const DD ddet = dd_sub(dd_mul(dx1, dy2), dd_mul(dy1, dx2));
    const double dd = ddet.hi + ddet.lo;
    if (std::isfinite(dd) && std::abs(dd) > 1e-28 * detsum) {
        return dd;
    }
    return exact_orient2d(a, b, c);
}

// 隔离冷路径：先以零舍入精确证书（及 48B 6 项精确和）O(1) 判定规则网格/整数点集上所有共圆四点
// （含 45°正方形、等腰梯形、旋转矩形等），彻底消除规则大网数十万次 23KB Stage-3 展开；其余走 106-bit DD -> Stage-3
TIN_NOINLINE_COLD double incircle_slow(
    const XY& a, const XY& b, const XY& c, const XY& d,
    double det, double permanent, PredicateStats& st) noexcept {
    if (!std::isfinite(det) || !std::isfinite(permanent)) {
        if (!std::isfinite(a.x) || !std::isfinite(a.y) ||
            !std::isfinite(b.x) || !std::isfinite(b.y) ||
            !std::isfinite(c.x) || !std::isfinite(c.y) ||
            !std::isfinite(d.x) || !std::isfinite(d.y)) {
            return det;
        }
        ++st.incircle_exact_fallbacks;
        return exact_incircle_ccw(a, b, c, d);
    }
    if ((a.x == d.x && c.y == d.y && b.x == c.x && b.y == a.y) ||
        (a.y == d.y && c.x == d.x && b.y == c.y && b.x == a.x)) {
        return 0.0;
    }
    if (permanent == 0.0) {
        const double max_diff = std::max({
            std::abs(a.x - d.x), std::abs(a.y - d.y),
            std::abs(b.x - d.x), std::abs(b.y - d.y),
            std::abs(c.x - d.x), std::abs(c.y - d.y)
        });
        if (max_diff == 0.0 || max_diff >= 1e-70) {
            return 0.0;
        }
        ++st.incircle_exact_fallbacks;
        return exact_incircle_ccw(a, b, c, d);
    }

    ++st.incircle_exact_fallbacks;

    const DD adx = two_diff(a.x, d.x), ady = two_diff(a.y, d.y);
    const DD bdx = two_diff(b.x, d.x), bdy = two_diff(b.y, d.y);
    const DD cdx = two_diff(c.x, d.x), cdy = two_diff(c.y, d.y);

    if (adx.lo == 0.0 && ady.lo == 0.0 && bdx.lo == 0.0 && bdy.lo == 0.0 &&
        cdx.lo == 0.0 && cdy.lo == 0.0) {
        auto in_safe_scale = [](double v) noexcept -> bool {
            const double av = std::abs(v);
            return av == 0.0 || (av >= 1e-60 && av <= 1e60);
        };
        if (in_safe_scale(adx.hi) && in_safe_scale(ady.hi) &&
            in_safe_scale(bdx.hi) && in_safe_scale(bdy.hi) &&
            in_safe_scale(cdx.hi) && in_safe_scale(cdy.hi)) {
            const DD ax2 = two_prod(adx.hi, adx.hi), ay2 = two_prod(ady.hi, ady.hi);
            const DD bx2 = two_prod(bdx.hi, bdx.hi), by2 = two_prod(bdy.hi, bdy.hi);
            const DD cx2 = two_prod(cdx.hi, cdx.hi), cy2 = two_prod(cdy.hi, cdy.hi);
            const DD ad2_e = two_sum(ax2.hi, ay2.hi);
            const DD bd2_e = two_sum(bx2.hi, by2.hi);
            const DD cd2_e = two_sum(cx2.hi, cy2.hi);

            const DD bc1 = two_prod(bdx.hi, cdy.hi), bc2 = two_prod(bdy.hi, cdx.hi);
            const DD ca1 = two_prod(cdx.hi, ady.hi), ca2 = two_prod(cdy.hi, adx.hi);
            const DD ab1 = two_prod(adx.hi, bdy.hi), ab2 = two_prod(ady.hi, bdx.hi);
            const DD bc_e = two_diff(bc1.hi, bc2.hi);
            const DD ca_e = two_diff(ca1.hi, ca2.hi);
            const DD ab_e = two_diff(ab1.hi, ab2.hi);

            if (ax2.lo == 0.0 && ay2.lo == 0.0 && ad2_e.lo == 0.0 &&
                bx2.lo == 0.0 && by2.lo == 0.0 && bd2_e.lo == 0.0 &&
                cx2.lo == 0.0 && cy2.lo == 0.0 && cd2_e.lo == 0.0 &&
                bc1.lo == 0.0 && bc2.lo == 0.0 && bc_e.lo == 0.0 &&
                ca1.lo == 0.0 && ca2.lo == 0.0 && ca_e.lo == 0.0 &&
                ab1.lo == 0.0 && ab2.lo == 0.0 && ab_e.lo == 0.0) {
                const DD t1 = two_prod(ad2_e.hi, bc_e.hi);
                const DD t2 = two_prod(bd2_e.hi, ca_e.hi);
                const DD t3 = two_prod(cd2_e.hi, ab_e.hi);
                if (t1.lo == 0.0 && t2.lo == 0.0 && t3.lo == 0.0) {
                    const DD s12 = two_sum(t1.hi, t2.hi);
                    if (s12.lo == 0.0) {
                        const DD s123 = two_sum(s12.hi, t3.hi);
                        if (s123.lo == 0.0) {
                            return s123.hi;
                        }
                    }
                }
                double e1[2] = {}, e2[2] = {}, e3[2] = {}, s12[4] = {}, s123[6] = {}, comp[6] = {};
                int l1 = 0, l2 = 0, l3 = 0;
                if (t1.lo != 0.0) e1[l1++] = t1.lo;
                if (t1.hi != 0.0 || l1 == 0) e1[l1++] = t1.hi;
                if (t2.lo != 0.0) e2[l2++] = t2.lo;
                if (t2.hi != 0.0 || l2 == 0) e2[l2++] = t2.hi;
                if (t3.lo != 0.0) e3[l3++] = t3.lo;
                if (t3.hi != 0.0 || l3 == 0) e3[l3++] = t3.hi;
                const int l12 = expansion_sum_zeroelim(l1, e1, l2, e2, s12, 4);
                const int l123 = expansion_sum_zeroelim(l12, s12, l3, e3, s123, 6);
                int clen = compress_expansion(l123, s123, comp, 6);
                if (clen > 1) {
                    clen = compress_expansion(clen, comp, s123, 6);
                    return (clen > 0) ? s123[clen - 1] : 0.0;
                }
                return (clen > 0) ? comp[clen - 1] : 0.0;
            }
        }
    }

    const DD ad2 = dd_add(dd_sqr(adx), dd_sqr(ady));
    const DD bd2 = dd_add(dd_sqr(bdx), dd_sqr(bdy));
    const DD cd2 = dd_add(dd_sqr(cdx), dd_sqr(cdy));

    const DD bc = dd_sub(dd_mul(bdx, cdy), dd_mul(bdy, cdx));
    const DD ca = dd_sub(dd_mul(cdx, ady), dd_mul(cdy, adx));
    const DD ab = dd_sub(dd_mul(adx, bdy), dd_mul(ady, bdx));

    const DD sum = dd_add(dd_add(dd_mul(ad2, bc), dd_mul(bd2, ca)), dd_mul(cd2, ab));
    const double dd = sum.hi + sum.lo;
    if (std::isfinite(dd) && std::abs(dd) > 1e-28 * permanent) {
        return dd;
    }
    return exact_incircle_ccw(a, b, c, d);
}

#undef TIN_NOINLINE_COLD

inline double adaptive_orient2d(const XY& a, const XY& b, const XY& c, PredicateStats& st) noexcept {
    ++st.orient2d_calls;
    const double dx1 = b.x - a.x;
    const double dy1 = b.y - a.y;
    const double dx2 = c.x - a.x;
    const double dy2 = c.y - a.y;
    const double detleft = dx1 * dy2;
    const double detright = dy1 * dx2;
    const double det = detleft - detright;
    const double detsum = std::abs(detleft) + std::abs(detright);
    if (std::abs(det) > 3.3306690738754716e-16 * detsum) {
        return det;
    }
    if (detsum == 0.0 && (dx1 == 0.0 || dy2 == 0.0) && (dy1 == 0.0 || dx2 == 0.0)) {
        return 0.0;
    }
    return orient2d_slow(a, b, c, det, detsum, st);
}

// a, b, c 逆时针时 > 0 表示 d 在外接圆内（fast-filter + 精确零舍入证书 + 106-bit DD + Stage-3 Shewchuk 精确展开）
inline double adaptive_incircle_ccw(const XY& a, const XY& b, const XY& c, const XY& d, PredicateStats& st) noexcept {
    ++st.incircle_calls;
    const double adx = a.x - d.x, ady = a.y - d.y;
    const double bdx = b.x - d.x, bdy = b.y - d.y;
    const double cdx = c.x - d.x, cdy = c.y - d.y;
    const double ad = adx * adx + ady * ady;
    const double bd = bdx * bdx + bdy * bdy;
    const double cd = cdx * cdx + cdy * cdy;

    const double bdxcdy = bdx * cdy, bdycdx = bdy * cdx;
    const double cdxady = cdx * ady, cdyadx = cdy * adx;
    const double adxbdy = adx * bdy, adybdx = ady * bdx;
    const double det = ad * (bdxcdy - bdycdx)
                     + bd * (cdxady - cdyadx)
                     + cd * (adxbdy - adybdx);
    const double permanent = (std::abs(bdxcdy) + std::abs(bdycdx)) * ad
                           + (std::abs(cdxady) + std::abs(cdyadx)) * bd
                           + (std::abs(adxbdy) + std::abs(adybdx)) * cd;
    if (std::abs(det) > 1.1102230246251565e-14 * permanent) {
        return det;
    }
    if (std::isfinite(det) && std::isfinite(permanent) &&
        ((a.x == d.x && c.y == d.y && b.x == c.x && b.y == a.y) ||
         (a.y == d.y && c.x == d.x && b.y == c.y && b.x == a.x))) {
        return 0.0;
    }
    return incircle_slow(a, b, c, d, det, permanent, st);
}

// 融合空圆判定 + 凸四边形校验：复用已计算的 adxbdy-adybdx (= orient2d(d,a,b)) 与 bdxcdy-bdycdx (= orient2d(d,b,c))
inline bool adaptive_incircle_and_convex_ccw(
    const XY& a, const XY& b, const XY& c, const XY& d, PredicateStats& st) noexcept {
    ++st.incircle_calls;
    const double adx = a.x - d.x, ady = a.y - d.y;
    const double bdx = b.x - d.x, bdy = b.y - d.y;
    const double cdx = c.x - d.x, cdy = c.y - d.y;
    const double ad = adx * adx + ady * ady;
    const double bd = bdx * bdx + bdy * bdy;
    const double cd = cdx * cdx + cdy * cdy;

    const double bdxcdy = bdx * cdy, bdycdx = bdy * cdx;
    const double cdxady = cdx * ady, cdyadx = cdy * adx;
    const double adxbdy = adx * bdy, adybdx = ady * bdx;

    const double o_dbc = bdxcdy - bdycdx;
    const double o_dca = cdxady - cdyadx;
    const double o_dab = adxbdy - adybdx;

    const double sum_dbc = std::abs(bdxcdy) + std::abs(bdycdx);
    const double sum_dca = std::abs(cdxady) + std::abs(cdyadx);
    const double sum_dab = std::abs(adxbdy) + std::abs(adybdx);

    const double det = ad * o_dbc + bd * o_dca + cd * o_dab;
    const double permanent = sum_dbc * ad + sum_dca * bd + sum_dab * cd;

    double ic = det;
    if (!(std::abs(det) > 1.1102230246251565e-14 * permanent)) {
        if (std::isfinite(det) && std::isfinite(permanent) &&
            ((a.x == d.x && c.y == d.y && b.x == c.x && b.y == a.y) ||
             (a.y == d.y && c.x == d.x && b.y == c.y && b.x == a.x))) {
            return false;
        }
        ic = incircle_slow(a, b, c, d, det, permanent, st);
    }
    if (!(ic > 0.0)) return false;

    ++st.orient2d_calls;
    double o1 = o_dab;
    if (!(std::abs(o1) > 3.3306690738754716e-16 * sum_dab)) {
        if (sum_dab == 0.0 && (adx == 0.0 || bdy == 0.0) && (ady == 0.0 || bdx == 0.0)) {
            return false;
        }
        o1 = orient2d_slow(d, a, b, o1, sum_dab, st);
    }
    if (!(o1 > 0.0)) return false;

    ++st.orient2d_calls;
    double o2 = o_dbc;
    if (!(std::abs(o2) > 3.3306690738754716e-16 * sum_dbc)) {
        if (sum_dbc == 0.0 && (bdx == 0.0 || cdy == 0.0) && (bdy == 0.0 || cdx == 0.0)) {
            return false;
        }
        o2 = orient2d_slow(d, b, c, o2, sum_dbc, st);
    }
    return o2 > 0.0;
}

inline double orient2d(const XY& a, const XY& b, const XY& c) noexcept {
    PredicateStats local;
    double v = adaptive_orient2d(a, b, c, local);
    accumulate_predicate_stats(local);
    return v;
}

inline double in_circle_ccw(const XY& a, const XY& b, const XY& c, const XY& d) noexcept {
    PredicateStats local;
    double v = adaptive_incircle_ccw(a, b, c, d, local);
    accumulate_predicate_stats(local);
    return v;
}

struct LTri {
    int v[3];
    int nb[3]; // nb[k] 是边 (v[(k+1)%3], v[(k+2)%3]) 对侧相邻三角形索引，-1 表示边界
};

constexpr int kNext3[3] = {1, 2, 0};
constexpr int kPrev3[3] = {2, 0, 1};

// 1-bit 状态机转 2-bit-per-axis 64B 单缓存行 LUT（与标准 16-bit Hilbert 曲线位级一致，无分支）
constexpr std::array<std::uint8_t, 16> kHilbert1Bit = {
    4,  1, 11,  2, // state 0: (1<<2)|0, (0<<2)|1, (2<<2)|3, (0<<2)|2
    0, 15,  5,  6, // state 1: (0<<2)|0, (3<<2)|3, (1<<2)|1, (1<<2)|2
   10,  9,  3, 12, // state 2: (2<<2)|2, (2<<2)|1, (0<<2)|3, (3<<2)|0
   14,  7, 13,  8  // state 3: (3<<2)|2, (1<<2)|3, (3<<2)|1, (2<<2)|0
};

constexpr std::array<std::uint8_t, 64> make_hilbert_2bit_lut() noexcept {
    std::array<std::uint8_t, 64> lut{};
    for (std::uint32_t st = 0; st < 4U; ++st) {
        for (std::uint32_t hx2 = 0; hx2 < 4U; ++hx2) {
            for (std::uint32_t hy2 = 0; hy2 < 4U; ++hy2) {
                std::uint32_t rx1 = (hx2 >> 1) & 1U;
                std::uint32_t ry1 = (hy2 >> 1) & 1U;
                std::uint8_t e1 = kHilbert1Bit[(st << 2) | (rx1 << 1) | ry1];
                std::uint32_t q1 = static_cast<std::uint32_t>(e1 & 3U);
                std::uint32_t s1 = static_cast<std::uint32_t>(e1 >> 2);

                std::uint32_t rx0 = hx2 & 1U;
                std::uint32_t ry0 = hy2 & 1U;
                std::uint8_t e0 = kHilbert1Bit[(s1 << 2) | (rx0 << 1) | ry0];
                std::uint32_t q0 = static_cast<std::uint32_t>(e0 & 3U);
                std::uint32_t s0 = static_cast<std::uint32_t>(e0 >> 2);

                lut[(st << 4) | (hx2 << 2) | hy2] =
                    static_cast<std::uint8_t>((s0 << 4) | (q1 << 2) | q0);
            }
        }
    }
    return lut;
}

constexpr std::array<std::uint8_t, 64> kHilbert2Bit = make_hilbert_2bit_lut();

inline std::uint64_t hilbert16_xy2d(std::uint32_t x, std::uint32_t y) noexcept {
    std::uint32_t d = 0;
    std::uint32_t st = 0;
    for (int shift = 14; shift >= 0; shift -= 2) {
        std::uint32_t idx = (st << 4) | (((x >> shift) & 3U) << 2) | ((y >> shift) & 3U);
        std::uint8_t e = kHilbert2Bit[idx];
        d = (d << 4) | static_cast<std::uint32_t>(e & 15U);
        st = static_cast<std::uint32_t>(e >> 4);
    }
    return static_cast<std::uint64_t>(d);
}

struct FastU64Hash {
    size_t operator()(std::uint64_t x) const noexcept {
        x ^= x >> 33;
        x *= 0xff51afd7ed558ccdULL;
        x ^= x >> 33;
        return static_cast<size_t>(x);
    }
};

inline std::uint64_t pack_edge_u64(int a, int b) noexcept {
    return (static_cast<std::uint64_t>(static_cast<std::uint32_t>(a)) << 32) |
           static_cast<std::uint64_t>(static_cast<std::uint32_t>(b));
}

inline std::uint64_t mix_cell_hash(long long ix, long long iy) noexcept {
    std::uint64_t hx = static_cast<std::uint64_t>(ix) * 0x9e3779b97f4a7c15ULL;
    std::uint64_t hy = static_cast<std::uint64_t>(iy) * 0xbf58476d1ce4e5b9ULL;
    std::uint64_t h = hx ^ (hy + 0x9e3779b97f4a7c15ULL + (hx << 6) + (hx >> 2));
    h ^= h >> 33;
    h *= 0xff51afd7ed558ccdULL;
    h ^= h >> 33;
    return h;
}

inline size_t next_pow2_size(size_t n) noexcept {
    size_t p = 64;
    while (p < n && p < (size_t{1} << 28)) p <<= 1;
    return p;
}

} // namespace

PredicateStats get_predicate_stats() {
    return PredicateStats{
        g_orient2d_calls.load(std::memory_order_relaxed),
        g_orient2d_exact_fallbacks.load(std::memory_order_relaxed),
        g_incircle_calls.load(std::memory_order_relaxed),
        g_incircle_exact_fallbacks.load(std::memory_order_relaxed)
    };
}

void reset_predicate_stats() {
    g_orient2d_calls.store(0, std::memory_order_relaxed);
    g_orient2d_exact_fallbacks.store(0, std::memory_order_relaxed);
    g_incircle_calls.store(0, std::memory_order_relaxed);
    g_incircle_exact_fallbacks.store(0, std::memory_order_relaxed);
}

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
    int min_x_idx = 0, max_x_idx = 0, min_y_idx = 0, max_y_idx = 0;
    for (int i = 0; i < n; ++i) {
        const auto& p = points[static_cast<size_t>(i)];
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) {
            throw std::runtime_error("测量点坐标包含无效数值");
        }
        if (p.x < xmin) { xmin = p.x; min_x_idx = i; }
        if (p.x > xmax) { xmax = p.x; max_x_idx = i; }
        if (p.y < ymin) { ymin = p.y; min_y_idx = i; }
        if (p.y > ymax) { ymax = p.y; max_y_idx = i; }
    }
    const double span_x = xmax - xmin;
    const double span_y = ymax - ymin;
    if (!std::isfinite(span_x) || !std::isfinite(span_y)) {
        throw std::runtime_error("测量点坐标跨度超出数值范围");
    }
    const double max_span = std::max(span_x, span_y);
    if (max_span <= 0.0 || max_span < 1e-150) {
        throw std::runtime_error("无法构建三角网：测量点全部共线或重复");
    }
    int scale_exp = 0;
    std::frexp(max_span, &scale_exp);
    const int clamped_exp = std::min(scale_exp, 1020);
    const double inv_scale = std::ldexp(1.0, -clamped_exp); // 严格 2 的幂次，零尾数舍入

    // O(1) 快退全局共线检测：捕获数值共线对角点集（如 y=0.3x），同时不误杀微尺度或合法细长带状测区
    PredicateStats local_stats;
    {
        const int ia = (span_x >= span_y) ? min_x_idx : min_y_idx;
        const int ib = (span_x >= span_y) ? max_x_idx : max_y_idx;
        const XY na{(points[static_cast<size_t>(ia)].x - xmin) * inv_scale,
                    (points[static_cast<size_t>(ia)].y - ymin) * inv_scale};
        const XY nb{(points[static_cast<size_t>(ib)].x - xmin) * inv_scale,
                    (points[static_cast<size_t>(ib)].y - ymin) * inv_scale};
        const double ab2 = (nb.x - na.x) * (nb.x - na.x) + (nb.y - na.y) * (nb.y - na.y);
        const double col_thresh = 1e-14 * ab2;
        auto is_non_collinear = [&](int idx) noexcept -> bool {
            if (idx == ia || idx == ib) return false;
            const XY nc{(points[static_cast<size_t>(idx)].x - xmin) * inv_scale,
                        (points[static_cast<size_t>(idx)].y - ymin) * inv_scale};
            return std::abs(adaptive_orient2d(na, nb, nc, local_stats)) > col_thresh;
        };
        const int probe1 = (span_x >= span_y) ? min_y_idx : min_x_idx;
        const int probe2 = (span_x >= span_y) ? max_y_idx : max_x_idx;
        bool non_collinear = is_non_collinear(probe1) || is_non_collinear(probe2);
        if (!non_collinear) {
            for (int i = 0; i < n; ++i) {
                if (is_non_collinear(i)) {
                    non_collinear = true;
                    break;
                }
            }
        }
        if (!non_collinear) {
            accumulate_predicate_stats(local_stats);
            throw std::runtime_error("无法构建三角网：测量点全部共线或重复");
        }
    }

    // 确定性 BRIO + 16-bit Hilbert 空间填充曲线排序：两轴各自满量程量化（适配 100:1 狭长铁路带状测区）
    // 排序缓冲在独立作用域内回收，避免与后续 tris 峰值内存叠加
    std::vector<int> order(static_cast<size_t>(n));
    {
        const int rounds = (n >= 256)
            ? std::clamp(static_cast<int>(std::log2(static_cast<double>(n))) - 5, 2, 8)
            : 1;
        const double inv_hx = (span_x > 0.0 && std::isfinite(65535.0 / span_x)) ? (65535.0 / span_x) : 0.0;
        const double inv_hy = (span_y > 0.0 && std::isfinite(65535.0 / span_y)) ? (65535.0 / span_y) : 0.0;

        if (n >= 4096) {
            // 8B 紧凑 SortItem32 + MSB 轮次分桶 + 轮内 3 趟 (11+11+10 bit) 直写 order：
            // 排序峰值内存由 16B*2n 降至 8B*(n + n/2)，访存带宽降 2.4x，结果与 64-bit 稳定基数排序位级一致
            auto brio_round = [rounds](int i) noexcept -> std::uint32_t {
                std::uint32_t h = (static_cast<std::uint32_t>(i) + 1U) * 2654435761U;
                h ^= (h >> 16);
                int tz = std::min(rounds - 1, std::countr_one(h));
                return static_cast<std::uint32_t>((rounds - 1) - tz);
            };

            std::array<std::uint32_t, 8> round_cnt{};
            for (int i = 0; i < n; ++i) {
                ++round_cnt[brio_round(i)];
            }
            std::array<std::uint32_t, 9> round_off{};
            std::uint32_t max_rcnt = 0;
            for (int r = 0; r < rounds; ++r) {
                const std::uint32_t rc = round_cnt[static_cast<size_t>(r)];
                round_off[static_cast<size_t>(r + 1)] = round_off[static_cast<size_t>(r)] + rc;
                if (rc > max_rcnt) max_rcnt = rc;
            }

            struct SortItem32 {
                std::uint32_t key;
                int idx;
            };
            std::vector<SortItem32> items(static_cast<size_t>(n));
            std::array<std::uint32_t, 8> round_cur{};
            for (int r = 0; r < rounds; ++r) {
                round_cur[static_cast<size_t>(r)] = round_off[static_cast<size_t>(r)];
            }

            for (int i = 0; i < n; ++i) {
                const XY& src = points[static_cast<size_t>(i)];
                const std::uint32_t hx = static_cast<std::uint32_t>(
                    std::clamp(static_cast<int>((src.x - xmin) * inv_hx), 0, 65535));
                const std::uint32_t hy = static_cast<std::uint32_t>(
                    std::clamp(static_cast<int>((src.y - ymin) * inv_hy), 0, 65535));
                std::uint32_t hkey = static_cast<std::uint32_t>(hilbert16_xy2d(hx, hy));
                const std::uint32_t round = brio_round(i);
                if ((round & 1U) != 0U) {
                    hkey = 0xffffffffU - hkey;
                }
                items[round_cur[round]++] = {hkey, i};
            }

            auto prefix_sum = [](std::uint32_t* counts, size_t buckets) noexcept {
                std::uint32_t sum = 0;
                for (size_t b = 0; b < buckets; ++b) {
                    std::uint32_t c = counts[b];
                    counts[b] = sum;
                    sum += c;
                }
            };

            std::vector<SortItem32> tmp(static_cast<size_t>(max_rcnt));
            for (int r = 0; r < rounds; ++r) {
                const size_t rbeg = round_off[static_cast<size_t>(r)];
                const size_t rend = round_off[static_cast<size_t>(r + 1)];
                const size_t rcnt = rend - rbeg;
                if (rcnt == 0) continue;
                if (rcnt == 1) {
                    order[rbeg] = items[rbeg].idx;
                    continue;
                }
                if (rcnt <= 64) {
                    for (size_t j = rbeg + 1; j < rend; ++j) {
                        const SortItem32 val = items[j];
                        size_t k = j;
                        while (k > rbeg && val.key < items[k - 1].key) {
                            items[k] = items[k - 1];
                            --k;
                        }
                        items[k] = val;
                    }
                    for (size_t j = rbeg; j < rend; ++j) {
                        order[j] = items[j].idx;
                    }
                    continue;
                }

                std::uint32_t c0[2048]{};
                std::uint32_t c1[2048]{};
                std::uint32_t c2[1024]{};
                SortItem32* const slice = items.data() + rbeg;
                for (size_t j = 0; j < rcnt; ++j) {
                    const std::uint32_t key = slice[j].key;
                    ++c0[key & 2047U];
                    ++c1[(key >> 11) & 2047U];
                    ++c2[(key >> 22) & 1023U];
                }
                prefix_sum(c0, 2048);
                prefix_sum(c1, 2048);
                prefix_sum(c2, 1024);

                SortItem32* const tbuf = tmp.data();
                for (size_t j = 0; j < rcnt; ++j) {
                    const SortItem32 it = slice[j];
                    tbuf[c0[it.key & 2047U]++] = it;
                }
                for (size_t j = 0; j < rcnt; ++j) {
                    const SortItem32 it = tbuf[j];
                    slice[c1[(it.key >> 11) & 2047U]++] = it;
                }
                int* const out_ord = order.data() + rbeg;
                for (size_t j = 0; j < rcnt; ++j) {
                    const SortItem32 it = slice[j];
                    out_ord[c2[(it.key >> 22) & 1023U]++] = it.idx;
                }
            }
        } else {
            struct SortItem {
                std::uint64_t key;
                int idx;
            };
            std::vector<SortItem> items(static_cast<size_t>(n));
            for (int i = 0; i < n; ++i) {
                const XY& src = points[static_cast<size_t>(i)];
                std::uint32_t hx = static_cast<std::uint32_t>(
                    std::clamp(static_cast<int>((src.x - xmin) * inv_hx), 0, 65535));
                std::uint32_t hy = static_cast<std::uint32_t>(
                    std::clamp(static_cast<int>((src.y - ymin) * inv_hy), 0, 65535));
                std::uint64_t hkey = hilbert16_xy2d(hx, hy);
                std::uint64_t round = 0;
                if (rounds > 1) {
                    std::uint32_t h = (static_cast<std::uint32_t>(i) + 1U) * 2654435761U;
                    h ^= (h >> 16);
                    int tz = std::min(rounds - 1, std::countr_one(h));
                    round = static_cast<std::uint64_t>((rounds - 1) - tz);
                    if ((round & 1ULL) != 0ULL) {
                        hkey = ((1ULL << 32) - 1ULL) - hkey;
                    }
                }
                items[static_cast<size_t>(i)] = {(round << 32) | hkey, i};
            }
            std::sort(items.begin(), items.end(), [&](const SortItem& a, const SortItem& b) {
                if (a.key != b.key) return a.key < b.key;
                const XY& pa = points[static_cast<size_t>(a.idx)];
                const XY& pb = points[static_cast<size_t>(b.idx)];
                if (pa.x != pb.x) return pa.x < pb.x;
                if (pa.y != pb.y) return pa.y < pb.y;
                return a.idx < b.idx;
            });
            for (int i = 0; i < n; ++i) {
                order[static_cast<size_t>(i)] = items[static_cast<size_t>(i)].idx;
            }
        }
    }

    // 按 BRIO+Hilbert 插入序重排归一化坐标，提升大规模点云构网热路径 L1/L2 缓存局部性
    std::vector<XY> norm(static_cast<size_t>(n + 3));
    for (int i = 0; i < n; ++i) {
        const XY& src = points[static_cast<size_t>(order[static_cast<size_t>(i)])];
        norm[static_cast<size_t>(i)] = {(src.x - xmin) * inv_scale, (src.y - ymin) * inv_scale};
    }
    // 精确二进制浮点超级三角形覆盖归一化空间 [0, 1]^2
    const int s0 = n, s1 = n + 1, s2 = n + 2;
    norm[static_cast<size_t>(s0)] = {-1024.0, -1024.0};
    norm[static_cast<size_t>(s1)] = {2048.0, -1024.0};
    norm[static_cast<size_t>(s2)] = {512.0, 2048.0};

    std::vector<LTri> tris;
    tris.reserve(static_cast<size_t>(n) * 2 + 4);
    tris.push_back(LTri{{s0, s1, s2}, {-1, -1, -1}});

    auto replace_nbr = [&](int tri_id, int old_nbr, int new_nbr) noexcept {
        if (tri_id < 0 || old_nbr == new_nbr) return;
        int* nb = tris[static_cast<size_t>(tri_id)].nb;
        if (nb[0] == old_nbr) { nb[0] = new_nbr; return; }
        if (nb[1] == old_nbr) { nb[1] = new_nbr; return; }
        if (nb[2] == old_nbr) { nb[2] = new_nbr; return; }
    };

    auto find_nbr_in = [](const int nb[3], int target_nbr) noexcept -> int {
        if (nb[0] == target_nbr) return 0;
        if (nb[1] == target_nbr) return 1;
        return 2;
    };

    std::vector<int> flip_stack;
    flip_stack.reserve(128);
    int last_tri = 0;
    const int max_flips = std::max(8192, n + 16);

    for (int p = 0; p < n; ++p) {
        const XY& pt = norm[static_cast<size_t>(p)];

        // 1. Remembering Stochastic Walk：延迟加载第 3 顶点并复用已过入边符号，降低随机访存与谓词开销
        int cur = last_tri;
        int prev = -1;
        double prev_o = 0.0;
        int steps = 0;
        const int max_steps = std::max(4096, static_cast<int>(tris.size()) + 16);
        bool located = false;
        double last_o[3] = {0.0, 0.0, 0.0};
        while (steps < max_steps) {
            const LTri& t = tris[static_cast<size_t>(cur)];

            if (prev < 0) {
                // last_tri.v[0] 恒为上一插入点 p-1（已在 L1 缓存），先测与 v0 相邻的两条边 (v2,v0)/(v0,v1) 可覆盖 ~83% 一步出边
                const XY& v0 = norm[static_cast<size_t>(t.v[0])];
                const XY& v2 = norm[static_cast<size_t>(t.v[2])];
                double o1 = adaptive_orient2d(v2, v0, pt, local_stats);
                if (o1 < 0.0 && t.nb[1] >= 0) { prev = cur; cur = t.nb[1]; prev_o = o1; ++steps; continue; }
                const XY& v1 = norm[static_cast<size_t>(t.v[1])];
                double o2 = adaptive_orient2d(v0, v1, pt, local_stats);
                if (o2 < 0.0 && t.nb[2] >= 0) { prev = cur; cur = t.nb[2]; prev_o = o2; ++steps; continue; }
                double o0 = adaptive_orient2d(v1, v2, pt, local_stats);
                if (o0 < 0.0 && t.nb[0] >= 0) { prev = cur; cur = t.nb[0]; prev_o = o0; ++steps; continue; }
                last_o[0] = o0;
                last_o[1] = o1;
                last_o[2] = o2;
                located = true;
                break;
            }

            const int in_k = (t.nb[0] == prev) ? 0 : ((t.nb[1] == prev) ? 1 : 2);
            int k1 = kNext3[in_k];
            int k2 = kPrev3[in_k];
            if ((steps & 1) != 0) std::swap(k1, k2);

            const XY& va1 = norm[static_cast<size_t>(t.v[kNext3[k1]])];
            const XY& vb1 = norm[static_cast<size_t>(t.v[kPrev3[k1]])];
            double ok1 = adaptive_orient2d(va1, vb1, pt, local_stats);
            if (ok1 < 0.0 && t.nb[k1] >= 0) {
                prev = cur;
                cur = t.nb[k1];
                prev_o = ok1;
                ++steps;
                continue;
            }
            const XY& va2 = norm[static_cast<size_t>(t.v[kNext3[k2]])];
            const XY& vb2 = norm[static_cast<size_t>(t.v[kPrev3[k2]])];
            double ok2 = adaptive_orient2d(va2, vb2, pt, local_stats);
            if (ok2 < 0.0 && t.nb[k2] >= 0) {
                prev = cur;
                cur = t.nb[k2];
                prev_o = ok2;
                ++steps;
                continue;
            }
            last_o[k1] = ok1;
            last_o[k2] = ok2;
            if (prev_o <= -1e-6) {
                last_o[in_k] = -prev_o;
            } else {
                const XY& vai = norm[static_cast<size_t>(t.v[kNext3[in_k]])];
                const XY& vbi = norm[static_cast<size_t>(t.v[kPrev3[in_k]])];
                last_o[in_k] = adaptive_orient2d(vai, vbi, pt, local_stats);
                if (last_o[in_k] < 0.0 && t.nb[in_k] >= 0) {
                    prev = cur;
                    cur = t.nb[in_k];
                    prev_o = last_o[in_k];
                    ++steps;
                    continue;
                }
            }
            located = true;
            break;
        }
        if (!located) {
            const int ntris = static_cast<int>(tris.size());
            for (int ti = 0; ti < ntris; ++ti) {
                const LTri& t = tris[static_cast<size_t>(ti)];
                double o0 = adaptive_orient2d(norm[static_cast<size_t>(t.v[1])], norm[static_cast<size_t>(t.v[2])], pt, local_stats);
                if (o0 < 0.0) continue;
                double o1 = adaptive_orient2d(norm[static_cast<size_t>(t.v[2])], norm[static_cast<size_t>(t.v[0])], pt, local_stats);
                if (o1 < 0.0) continue;
                double o2 = adaptive_orient2d(norm[static_cast<size_t>(t.v[0])], norm[static_cast<size_t>(t.v[1])], pt, local_stats);
                if (o2 >= 0.0) {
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

        // 严格内点快路径：归一化空间最大边长 < 3435 < 4096，当三边有向面积均 >= 1e-8 时，
        // 数学上不可能重合顶点 (dist<=1e-12 => |o|<4.1e-9) 也不可能触发近边 2->4 分裂 (o^2>=1e-16)
        const LTri tcopy = tris[static_cast<size_t>(cur)];
        int edge_k = -1;
        if (!(last_o[0] >= 1e-8 && last_o[1] >= 1e-8 && last_o[2] >= 1e-8)) {
            // 仅跳过归一化坐标完全重合的退化重复点，避免误丢 CDT 所需极近特征线端点
            bool is_dup_vertex = false;
            for (int k = 0; k < 3; ++k) {
                const XY& vk = norm[static_cast<size_t>(tcopy.v[k])];
                if (pt.x == vk.x && pt.y == vk.y) {
                    is_dup_vertex = true;
                    break;
                }
            }
            if (is_dup_vertex) continue;

            // 判断点是否落在某条边上（精确共线或极近边）：满足严格凸四边形条件时执行 2->4 剖分
            double min_norm_d2 = 1e30;
            for (int k = 0; k < 3; ++k) {
                if (tcopy.nb[k] < 0) continue;
                double o = last_o[k];
                if (o == 0.0) {
                    if (0.0 < min_norm_d2) {
                        min_norm_d2 = 0.0;
                        edge_k = k;
                    }
                    continue;
                }
                double o2 = o * o;
                if (o2 >= 1e-16) continue;
                const XY& eu = norm[static_cast<size_t>(tcopy.v[kNext3[k]])];
                const XY& ev = norm[static_cast<size_t>(tcopy.v[kPrev3[k]])];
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

            if (edge_k >= 0) {
                int a = tcopy.v[edge_k];
                int u = tcopy.v[kNext3[edge_k]];
                int v = tcopy.v[kPrev3[edge_k]];
                int nt_id = tcopy.nb[edge_k];
                const LTri ntcopy = tris[static_cast<size_t>(nt_id)];
                int nk = find_nbr_in(ntcopy.nb, cur);
                int b = ntcopy.v[nk];
                if (adaptive_orient2d(pt, norm[static_cast<size_t>(a)], norm[static_cast<size_t>(u)], local_stats) <= 0.0 ||
                    adaptive_orient2d(pt, norm[static_cast<size_t>(v)], norm[static_cast<size_t>(a)], local_stats) <= 0.0 ||
                    adaptive_orient2d(pt, norm[static_cast<size_t>(b)], norm[static_cast<size_t>(v)], local_stats) <= 0.0 ||
                    adaptive_orient2d(pt, norm[static_cast<size_t>(u)], norm[static_cast<size_t>(b)], local_stats) <= 0.0) {
                    edge_k = -1;
                }
            }
        }

        flip_stack.clear();
        if (edge_k >= 0) {
            // 2 -> 4 边分裂
            int a = tcopy.v[edge_k];
            int u = tcopy.v[kNext3[edge_k]];
            int v = tcopy.v[kPrev3[edge_k]];
            int n_au = tcopy.nb[kPrev3[edge_k]];
            int n_va = tcopy.nb[kNext3[edge_k]];
            int nt_id = tcopy.nb[edge_k];
            const LTri ntcopy = tris[static_cast<size_t>(nt_id)];
            int nk = find_nbr_in(ntcopy.nb, cur);
            int b = ntcopy.v[nk];
            int n_bv = ntcopy.nb[kPrev3[nk]];
            int n_ub = ntcopy.nb[kNext3[nk]];

            int id2 = static_cast<int>(tris.size());
            int id3 = id2 + 1;

            tris[static_cast<size_t>(cur)]   = LTri{{p, a, u}, {n_au, id3, id2}};
            tris[static_cast<size_t>(nt_id)] = LTri{{p, b, v}, {n_bv, id2, id3}};
            tris.push_back(LTri{{p, v, a}, {n_va, cur, nt_id}});
            tris.push_back(LTri{{p, u, b}, {n_ub, nt_id, cur}});

            replace_nbr(n_va, cur, id2);
            replace_nbr(n_ub, nt_id, id3);

            if (n_au >= 0) flip_stack.push_back(cur);
            if (n_va >= 0) flip_stack.push_back(id2);
            if (n_bv >= 0) flip_stack.push_back(nt_id);
            if (n_ub >= 0) flip_stack.push_back(id3);
            last_tri = cur;
        } else {
            if (last_o[0] <= 0.0 || last_o[1] <= 0.0 || last_o[2] <= 0.0) {
                continue;
            }
            // 1 -> 3 内部分裂
            int v0 = tcopy.v[0], v1 = tcopy.v[1], v2 = tcopy.v[2];
            int nb0 = tcopy.nb[0], nb1 = tcopy.nb[1], nb2 = tcopy.nb[2];
            int id1 = static_cast<int>(tris.size());
            int id2 = id1 + 1;

            tris[static_cast<size_t>(cur)] = LTri{{p, v1, v2}, {nb0, id1, id2}};
            tris.push_back(LTri{{p, v2, v0}, {nb1, id2, cur}});
            tris.push_back(LTri{{p, v0, v1}, {nb2, cur, id1}});

            replace_nbr(nb1, cur, id1);
            replace_nbr(nb2, cur, id2);

            if (nb0 >= 0) flip_stack.push_back(cur);
            if (nb1 >= 0) flip_stack.push_back(id1);
            if (nb2 >= 0) flip_stack.push_back(id2);
            last_tri = cur;
        }

        // 2. Lawson 局部对角线翻转恢复严格空圆性（含无穷远超顶点精确渐近语义，防止浅凸包边凹陷丢失）
        int flip_guard = 0;
        while (!flip_stack.empty() && flip_guard < max_flips) {
            int ti_id = flip_stack.back();
            flip_stack.pop_back();
            const LTri ti = tris[static_cast<size_t>(ti_id)];
            int nti_id = ti.nb[0];
            if (nti_id < 0) continue;

            // ti 顶点恒为 (p, u, v)，suspect edge 为 u -> v
            int u = ti.v[1], v = ti.v[2];
            const LTri nti = tris[static_cast<size_t>(nti_id)];
            int nk = find_nbr_in(nti.nb, ti_id);
            int d = nti.v[nk];

            const XY& pu = norm[static_cast<size_t>(u)];
            const XY& pv = norm[static_cast<size_t>(v)];
            const XY& pd = norm[static_cast<size_t>(d)];

            const bool u_real = (u < n);
            const bool v_real = (v < n);
            const bool d_real = (d < n);

            if (u_real && v_real) {
                if (!d_real) {
                    // 实凸包边 u-v 外侧为超顶点 d：渐近空圆判据恒负，严禁向超顶点翻转破坏实凸包
                    continue;
                }
                if (!adaptive_incircle_and_convex_ccw(pu, pd, pv, pt, local_stats)) {
                    continue;
                }
            } else if (d_real && (u_real != v_real)) {
                // 单超顶点跨实凸包凹槽边：严格凸四边形即满足无穷远空圆极限，消除有限超三角形导致的凸包漏角
                if (adaptive_orient2d(pt, pu, pd, local_stats) <= 0.0 ||
                    adaptive_orient2d(pt, pd, pv, local_stats) <= 0.0) {
                    continue;
                }
            } else {
                // 双超顶点情形沿用有限超三角形精确空圆判据
                if (!adaptive_incircle_and_convex_ccw(pu, pd, pv, pt, local_stats)) {
                    continue;
                }
            }

            int n_pu = ti.nb[2];
            int n_vp = ti.nb[1];
            int n_dv = nti.nb[kPrev3[nk]];
            int n_ud = nti.nb[kNext3[nk]];

            tris[static_cast<size_t>(ti_id)]  = LTri{{p, u, d}, {n_ud, nti_id, n_pu}};
            tris[static_cast<size_t>(nti_id)] = LTri{{p, d, v}, {n_dv, n_vp, ti_id}};

            replace_nbr(n_ud, nti_id, ti_id);
            replace_nbr(n_vp, ti_id, nti_id);

            if (n_ud >= 0) flip_stack.push_back(ti_id);
            if (n_dv >= 0) flip_stack.push_back(nti_id);
            ++flip_guard;
        }
    }

    // 释放 norm 与 flip_stack 降低峰值内存；1->3、2->4 及 Lawson 翻转均严格维护正向 CCW 不变量，
    // 无需二次全量 orient2d 校验，既免除百万次随机访存也杜绝误删合法细长内三角形导致网内破洞
    std::vector<XY>().swap(norm);
    std::vector<int>().swap(flip_stack);

    std::vector<TriIndex> result;
    result.reserve(tris.size());
    for (const auto& t : tris) {
        if (t.v[0] >= n || t.v[1] >= n || t.v[2] >= n) continue;
        result.push_back({
            order[static_cast<size_t>(t.v[0])],
            order[static_cast<size_t>(t.v[1])],
            order[static_cast<size_t>(t.v[2])]
        });
    }
    accumulate_predicate_stats(local_stats);

    if (result.empty()) {
        throw std::runtime_error("无法构建三角网：测量点全部共线或重复");
    }
    return result;
}

namespace {

class CDTMesh {
public:
    CDTMesh(const std::vector<XY>& pts, const std::vector<TriIndex>& tris)
        : p_(pts), out_(pts.size()) {
        half_.reserve(tris.size() * 3 + 32);
        for (const auto& tri : tris) {
            int a = tri.a, b = tri.b, c = tri.c;
            if (a == b || b == c || c == a) continue;
            double o = adaptive_orient2d(p_[static_cast<size_t>(a)], p_[static_cast<size_t>(b)],
                                         p_[static_cast<size_t>(c)], stats_);
            if (o == 0.0) continue;
            if (o < 0.0) {
                std::swap(b, c);
            }
            add_tri(a, b, c);
        }
    }

    ~CDTMesh() {
        accumulate_predicate_stats(stats_);
    }

    bool has_edge(int a, int b) const noexcept {
        return half_.find(pack_edge_u64(a, b)) != half_.end() ||
               half_.find(pack_edge_u64(b, a)) != half_.end();
    }

    bool is_constrained(int a, int b) const noexcept {
        return constrained_.count({std::min(a, b), std::max(a, b)}) > 0;
    }

    const std::set<std::pair<int, int>>& constrained_edges() const noexcept {
        return constrained_;
    }

    void insert(int start_a, int start_b, double tol) {
        const int npts = static_cast<int>(p_.size());
        if (start_a == start_b || start_a < 0 || start_b < 0 ||
            start_a >= npts || start_b >= npts) {
            return;
        }
        std::vector<std::pair<int, int>> pending;
        pending.reserve(16);
        pending.emplace_back(start_a, start_b);
        int split_budget = npts * 2 + 64;

        while (!pending.empty()) {
            auto [a, b] = pending.back();
            pending.pop_back();
            if (a == b) continue;
            if (has_edge(a, b)) {
                constrained_.insert({std::min(a, b), std::max(a, b)});
                continue;
            }

            const XY& pa = p_[static_cast<size_t>(a)];
            const XY& pb = p_[static_cast<size_t>(b)];
            const double abx = pb.x - pa.x;
            const double aby = pb.y - pa.y;
            const double len2 = abx * abx + aby * aby;
            if (len2 <= 0.0) continue;
            const double len = std::sqrt(len2);
            const double tol_area = tol * len;

            int r = -1, l = -1;
            int collinear_next = -1;
            double best_dot = std::numeric_limits<double>::infinity();
            const auto& adj_a = out_[static_cast<size_t>(a)];
            for (int v : adj_a) {
                auto hit = half_.find(pack_edge_u64(a, v));
                if (hit == half_.end()) continue;
                int w = hit->second;
                const XY& pv = p_[static_cast<size_t>(v)];
                const XY& pw = p_[static_cast<size_t>(w)];
                double ov = adaptive_orient2d(pa, pv, pb, stats_);
                double ow = adaptive_orient2d(pa, pw, pb, stats_);
                if (ov > 0.0 && ow < 0.0) {
                    r = v;
                    l = w;
                    break;
                }
                auto check_collinear_cand = [&](int cand, const XY& pc, double orient_v) {
                    const double cx = pc.x - pa.x, cy = pc.y - pa.y;
                    const double dot = cx * abx + cy * aby;
                    const double c2 = cx * cx + cy * cy;
                    const double dbx = pb.x - pc.x, dby = pb.y - pc.y;
                    const double db2 = dbx * dbx + dby * dby;
                    if (dot > 0.0 && dot < len2 && c2 < len2 && db2 < len2) {
                        const bool exact_col = (orient_v == 0.0);
                        const bool near_col = (dot > tol_area && dot < len2 - tol_area) &&
                            (std::abs(orient_v) <= tol_area ||
                             orient_v * orient_v <= 1e-24 * len2 * c2);
                        if ((exact_col || near_col) && dot < best_dot) {
                            best_dot = dot;
                            collinear_next = cand;
                        }
                    }
                };
                check_collinear_cand(v, pv, ov);
                check_collinear_cand(w, pw, ow);
            }

            if (r < 0 || l < 0) {
                if (collinear_next >= 0 && split_budget > 0) {
                    --split_budget;
                    if (has_edge(a, collinear_next)) {
                        constrained_.insert({std::min(a, collinear_next), std::max(a, collinear_next)});
                    } else {
                        pending.emplace_back(a, collinear_next);
                    }
                    pending.emplace_back(collinear_next, b);
                }
                continue;
            }

            struct Tri3 { int a, b, c; };
            std::vector<Tri3> crossed;
            std::vector<int> right_chain;
            std::vector<int> left_chain;
            crossed.reserve(16);
            right_chain.reserve(16);
            left_chain.reserve(16);
            right_chain.push_back(r);
            left_chain.push_back(l);
            crossed.push_back({a, r, l});

            bool reached = false;
            bool blocked_by_constraint = false;
            int hit_collinear = -1;
            int guard = static_cast<int>(half_.size()) + 16;
            while (guard-- > 0) {
                if (is_constrained(l, r)) {
                    blocked_by_constraint = true;
                    break;
                }
                auto hit = half_.find(pack_edge_u64(l, r));
                if (hit == half_.end()) break;
                int x = hit->second;
                crossed.push_back({l, r, x});
                if (x == b) {
                    reached = true;
                    break;
                }
                const XY& px = p_[static_cast<size_t>(x)];
                double side = adaptive_orient2d(pa, pb, px, stats_);
                double dax = px.x - pa.x, day = px.y - pa.y;
                double ax2 = dax * dax + day * day;
                double dot = dax * abx + day * aby;
                double dbx = pb.x - px.x, dby = pb.y - px.y;
                double db2 = dbx * dbx + dby * dby;
                if (dot > 0.0 && dot < len2 && ax2 < len2 && db2 < len2) {
                    const bool exact_col = (side == 0.0);
                    const bool near_col = (dot > tol_area && dot < len2 - tol_area) &&
                        (std::abs(side) <= tol_area ||
                         side * side <= 1e-24 * len2 * ax2);
                    if (exact_col || near_col) {
                        hit_collinear = x;
                        break;
                    }
                }
                if (side < 0.0) {
                    r = x;
                    right_chain.push_back(x);
                } else {
                    l = x;
                    left_chain.push_back(x);
                }
            }

            if (hit_collinear >= 0 && split_budget > 0) {
                --split_budget;
                pending.emplace_back(hit_collinear, b);
                pending.emplace_back(a, hit_collinear);
                continue;
            }
            if (!reached || blocked_by_constraint) continue;

            for (const auto& t : crossed) {
                remove_tri(t.a, t.b, t.c);
            }
            std::reverse(left_chain.begin(), left_chain.end());

            std::vector<std::pair<int, int>> new_internal_edges;
            new_internal_edges.reserve(left_chain.size() + right_chain.size());
            fill_cavity(a, b, left_chain, new_internal_edges);
            fill_cavity(b, a, right_chain, new_internal_edges);
            constrained_.insert({std::min(a, b), std::max(a, b)});
            restore_delaunay(new_internal_edges);
        }
    }

    std::vector<TriIndex> simplices() const {
        std::vector<TriIndex> out;
        out.reserve(half_.size() / 3 + 1);
        for (const auto& kv : half_) {
            int u = static_cast<int>(kv.first >> 32);
            int v = static_cast<int>(kv.first & 0xffffffffULL);
            int w = kv.second;
            if (u < v && u < w) {
                out.push_back({u, v, w});
            }
        }
        std::sort(out.begin(), out.end(), [](const TriIndex& lhs, const TriIndex& rhs) {
            if (lhs.a != rhs.a) return lhs.a < rhs.a;
            if (lhs.b != rhs.b) return lhs.b < rhs.b;
            return lhs.c < rhs.c;
        });
        return out;
    }

private:
    void add_out_edge(int u, int v) {
        auto& adj = out_[static_cast<size_t>(u)];
        for (int w : adj) {
            if (w == v) return;
        }
        adj.push_back(v);
    }

    void remove_out_edge(int u, int v) {
        auto& adj = out_[static_cast<size_t>(u)];
        for (size_t i = 0; i < adj.size(); ++i) {
            if (adj[i] == v) {
                adj[i] = adj.back();
                adj.pop_back();
                return;
            }
        }
    }

    void add_tri(int a, int b, int c) {
        half_[pack_edge_u64(a, b)] = c;
        half_[pack_edge_u64(b, c)] = a;
        half_[pack_edge_u64(c, a)] = b;
        add_out_edge(a, b);
        add_out_edge(b, c);
        add_out_edge(c, a);
    }

    void remove_tri(int a, int b, int c) {
        half_.erase(pack_edge_u64(a, b));
        half_.erase(pack_edge_u64(b, c));
        half_.erase(pack_edge_u64(c, a));
        remove_out_edge(a, b);
        remove_out_edge(b, c);
        remove_out_edge(c, a);
    }

    bool segments_proper_intersect(int a, int b, int c, int d) const noexcept {
        if (a == c || a == d || b == c || b == d) return false;
        const XY& pa = p_[static_cast<size_t>(a)];
        const XY& pb = p_[static_cast<size_t>(b)];
        const XY& pc = p_[static_cast<size_t>(c)];
        const XY& pd = p_[static_cast<size_t>(d)];
        if (std::max(pa.x, pb.x) < std::min(pc.x, pd.x) ||
            std::max(pc.x, pd.x) < std::min(pa.x, pb.x) ||
            std::max(pa.y, pb.y) < std::min(pc.y, pd.y) ||
            std::max(pc.y, pd.y) < std::min(pa.y, pb.y)) {
            return false;
        }
        double o1 = adaptive_orient2d(pa, pb, pc, stats_);
        double o2 = adaptive_orient2d(pa, pb, pd, stats_);
        if ((o1 >= 0.0 && o2 >= 0.0) || (o1 <= 0.0 && o2 <= 0.0)) return false;
        double o3 = adaptive_orient2d(pc, pd, pa, stats_);
        double o4 = adaptive_orient2d(pc, pd, pb, stats_);
        return (o3 > 0.0 && o4 < 0.0) || (o3 < 0.0 && o4 > 0.0);
    }

    // 基于精确可视性校验 + 106-bit Double-Double 空圆判据的 Anglada 腔体重剖分（严格杜绝凹腔重叠/反转三角形）
    void fill_cavity(int u, int v, const std::vector<int>& chain,
                     std::vector<std::pair<int, int>>& internal_edges) {
        if (chain.empty()) return;
        struct Task { int u, v; int lo, hi; };
        std::vector<Task> stack;
        stack.reserve(chain.size() + 4);
        stack.push_back({u, v, 0, static_cast<int>(chain.size())});

        std::vector<int> poly;
        while (!stack.empty()) {
            Task cur = stack.back();
            stack.pop_back();
            const int k = cur.hi - cur.lo;
            if (k <= 0) continue;
            const XY& pu = p_[static_cast<size_t>(cur.u)];
            const XY& pv = p_[static_cast<size_t>(cur.v)];
            if (k == 1) {
                int c = chain[static_cast<size_t>(cur.lo)];
                if (adaptive_orient2d(pu, pv, p_[static_cast<size_t>(c)], stats_) > 0.0) {
                    add_tri(cur.u, cur.v, c);
                }
                continue;
            }

            poly.clear();
            poly.reserve(static_cast<size_t>(k + 2));
            poly.push_back(cur.u);
            poly.push_back(cur.v);
            for (int idx = cur.lo; idx < cur.hi; ++idx) {
                poly.push_back(chain[static_cast<size_t>(idx)]);
            }
            const int m_edges = static_cast<int>(poly.size());

            auto is_valid_apex = [&](int i) -> bool {
                const int c = chain[static_cast<size_t>(i)];
                const XY& pc = p_[static_cast<size_t>(c)];
                if (adaptive_orient2d(pu, pv, pc, stats_) <= 0.0) return false;
                for (int j = cur.lo; j < cur.hi; ++j) {
                    if (j == i) continue;
                    const XY& q = p_[static_cast<size_t>(chain[static_cast<size_t>(j)])];
                    if (adaptive_orient2d(pu, pv, q, stats_) >= 0.0 &&
                        adaptive_orient2d(pv, pc, q, stats_) >= 0.0 &&
                        adaptive_orient2d(pc, pu, q, stats_) >= 0.0) {
                        return false;
                    }
                }
                const bool diag_vc = (i > cur.lo);
                const bool diag_cu = (i + 1 < cur.hi);
                for (int m = 1; m < m_edges; ++m) {
                    int ea = poly[static_cast<size_t>(m)];
                    int eb = poly[static_cast<size_t>((m + 1 == m_edges) ? 0 : (m + 1))];
                    if (diag_vc && segments_proper_intersect(cur.v, c, ea, eb)) return false;
                    if (diag_cu && segments_proper_intersect(c, cur.u, ea, eb)) return false;
                }
                return true;
            };

            int best = -1;
            for (int i = cur.lo; i < cur.hi; ++i) {
                if (!is_valid_apex(i)) continue;
                const XY& pi = p_[static_cast<size_t>(chain[static_cast<size_t>(i)])];
                if (best < 0 ||
                    adaptive_incircle_ccw(pu, pv, p_[static_cast<size_t>(chain[static_cast<size_t>(best)])], pi, stats_) > 0.0) {
                    best = i;
                }
            }
            if (best < 0) {
                double best_orient = 0.0;
                for (int i = cur.lo; i < cur.hi; ++i) {
                    const XY& pi = p_[static_cast<size_t>(chain[static_cast<size_t>(i)])];
                    double o = adaptive_orient2d(pu, pv, pi, stats_);
                    if (o > best_orient) {
                        best_orient = o;
                        best = i;
                    }
                }
                if (best < 0) continue;
            }
            int c = chain[static_cast<size_t>(best)];
            add_tri(cur.u, cur.v, c);
            if (cur.lo < best) {
                internal_edges.emplace_back(std::min(c, cur.v), std::max(c, cur.v));
                stack.push_back({c, cur.v, cur.lo, best});
            }
            if (best + 1 < cur.hi) {
                internal_edges.emplace_back(std::min(cur.u, c), std::max(cur.u, c));
                stack.push_back({cur.u, c, best + 1, cur.hi});
            }
        }
    }

    void restore_delaunay(std::vector<std::pair<int, int>>& flip_stack) {
        const std::int64_t max_flips = std::max<std::int64_t>(4096, static_cast<std::int64_t>(half_.size()) * 2);
        std::int64_t max_pops = max_flips * 8;
        std::int64_t flips = 0;
        while (!flip_stack.empty() && flips < max_flips && max_pops-- > 0) {
            auto [a, b] = flip_stack.back();
            flip_stack.pop_back();
            if (is_constrained(a, b)) continue;

            auto it_ab = half_.find(pack_edge_u64(a, b));
            auto it_ba = half_.find(pack_edge_u64(b, a));
            if (it_ab == half_.end() || it_ba == half_.end()) continue;

            int c = it_ab->second;
            int d = it_ba->second;
            if (c == d || has_edge(c, d)) continue;

            const XY& pa = p_[static_cast<size_t>(a)];
            const XY& pb = p_[static_cast<size_t>(b)];
            const XY& pc = p_[static_cast<size_t>(c)];
            const XY& pd = p_[static_cast<size_t>(d)];

            if (adaptive_orient2d(pa, pd, pc, stats_) <= 0.0 ||
                adaptive_orient2d(pb, pc, pd, stats_) <= 0.0) {
                continue;
            }
            if (adaptive_incircle_ccw(pa, pb, pc, pd, stats_) <= 0.0) {
                continue;
            }

            remove_tri(a, b, c);
            remove_tri(b, a, d);
            add_tri(a, d, c);
            add_tri(b, c, d);
            ++flips;

            const std::pair<int, int> quad_edges[4] = {
                {std::min(a, d), std::max(a, d)},
                {std::min(d, b), std::max(d, b)},
                {std::min(b, c), std::max(b, c)},
                {std::min(c, a), std::max(c, a)}
            };
            for (const auto& qe : quad_edges) {
                if (!is_constrained(qe.first, qe.second)) {
                    flip_stack.push_back(qe);
                }
            }
        }
    }

    const std::vector<XY>& p_;
    std::unordered_map<std::uint64_t, int, FastU64Hash> half_;
    std::vector<std::vector<int>> out_;
    std::set<std::pair<int, int>> constrained_;
    mutable PredicateStats stats_;
};

} // namespace

ConstrainedDelaunayResult build_constrained_delaunay(
    const std::vector<SurveyPoint>& base_points,
    const std::vector<Breakline>& breaklines,
    double tol) {

    ConstrainedDelaunayResult out;
    size_t bl_pt_total = 0;
    for (const auto& line : breaklines) bl_pt_total += line.points.size();
    out.all_points.reserve(base_points.size() + bl_pt_total + 32);
    out.all_points = base_points;
    out.base_point_count = static_cast<int>(base_points.size());

    const double safe_tol = (std::isfinite(tol) && tol > 0.0) ? tol : 1e-9;
    const double tol2 = safe_tol * safe_tol;
    const double cell_sz = std::max(safe_tol, 1e-6);
    const double inv_cell = 1.0 / cell_sz;

    double ox = std::numeric_limits<double>::infinity();
    double oy = std::numeric_limits<double>::infinity();
    for (const auto& p : out.all_points) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) {
            throw std::runtime_error("CDT 基础测点坐标包含非有限数值");
        }
        ox = std::min(ox, p.x);
        oy = std::min(oy, p.y);
    }
    for (const auto& line : breaklines) {
        for (const auto& p : line.points) {
            if (!std::isfinite(p.x) || !std::isfinite(p.y)) {
                throw std::runtime_error("特征线顶点坐标包含非有限数值");
            }
            ox = std::min(ox, p.x);
            oy = std::min(oy, p.y);
        }
    }
    if (!std::isfinite(ox) || !std::isfinite(oy)) {
        ox = 0.0;
        oy = 0.0;
    }

    std::vector<XY> local_xy;
    local_xy.reserve(base_points.size() + bl_pt_total + 32);
    for (const auto& p : out.all_points) {
        const double lx = p.x - ox;
        const double ly = p.y - oy;
        if (!std::isfinite(lx) || !std::isfinite(ly)) {
            throw std::runtime_error("CDT 坐标跨度超出数值范围");
        }
        local_xy.push_back({lx, ly});
    }

    const size_t hash_cap = next_pow2_size((base_points.size() + bl_pt_total + 32) * 2);
    const size_t hash_mask = hash_cap - 1;
    std::vector<int> cell_head(hash_cap, -1);
    std::vector<int> next_in_cell;
    next_in_cell.reserve(base_points.size() + bl_pt_total + 32);
    bool hash_ok = true;

    auto insert_point_hash = [&](int idx, double lx, double ly) {
        if (!hash_ok) return;
        double sx = lx * inv_cell;
        double sy = ly * inv_cell;
        if (!std::isfinite(sx) || !std::isfinite(sy) || std::abs(sx) > 1e15 || std::abs(sy) > 1e15) {
            hash_ok = false;
            return;
        }
        long long cx = static_cast<long long>(std::llround(sx));
        long long cy = static_cast<long long>(std::llround(sy));
        size_t slot = static_cast<size_t>(mix_cell_hash(cx, cy)) & hash_mask;
        next_in_cell[static_cast<size_t>(idx)] = cell_head[slot];
        cell_head[slot] = idx;
    };

    next_in_cell.assign(local_xy.size(), -1);
    for (int i = 0; i < static_cast<int>(local_xy.size()); ++i) {
        insert_point_hash(i, local_xy[static_cast<size_t>(i)].x,
                          local_xy[static_cast<size_t>(i)].y);
    }

    auto find_or_add = [&](const SurveyPoint& bp) -> int {
        const XY lp{bp.x - ox, bp.y - oy};
        if (!std::isfinite(lp.x) || !std::isfinite(lp.y)) {
            throw std::runtime_error("CDT 特征线坐标跨度超出数值范围");
        }
        if (hash_ok) {
            double sx = lp.x * inv_cell;
            double sy = lp.y * inv_cell;
            if (std::isfinite(sx) && std::isfinite(sy) && std::abs(sx) <= 1e15 && std::abs(sy) <= 1e15) {
                long long cx = static_cast<long long>(std::llround(sx));
                long long cy = static_cast<long long>(std::llround(sy));
                int best_idx = -1;
                double best_d2 = tol2;
                for (long long dy = -1; dy <= 1; ++dy) {
                    for (long long dx = -1; dx <= 1; ++dx) {
                        size_t slot = static_cast<size_t>(mix_cell_hash(cx + dx, cy + dy)) & hash_mask;
                        for (int q = cell_head[slot]; q >= 0; q = next_in_cell[static_cast<size_t>(q)]) {
                            double ex = local_xy[static_cast<size_t>(q)].x - lp.x;
                            double ey = local_xy[static_cast<size_t>(q)].y - lp.y;
                            double d2 = ex * ex + ey * ey;
                            if (d2 <= best_d2) {
                                if (best_idx < 0 || d2 < best_d2 || (d2 == best_d2 && q < best_idx)) {
                                    best_d2 = d2;
                                    best_idx = q;
                                }
                            }
                        }
                    }
                }
                if (best_idx >= 0) return best_idx;
            } else {
                hash_ok = false;
            }
        }
        if (!hash_ok) {
            int best_idx = -1;
            double best_d2 = tol2;
            for (int i = 0; i < static_cast<int>(local_xy.size()); ++i) {
                double ex = local_xy[static_cast<size_t>(i)].x - lp.x;
                double ey = local_xy[static_cast<size_t>(i)].y - lp.y;
                double d2 = ex * ex + ey * ey;
                if (d2 <= best_d2) {
                    if (best_idx < 0 || d2 < best_d2 || (d2 == best_d2 && i < best_idx)) {
                        best_d2 = d2;
                        best_idx = i;
                    }
                }
            }
            if (best_idx >= 0) return best_idx;
        }
        SurveyPoint copy = bp;
        if (copy.id.empty()) {
            copy.id = "FL" + std::to_string(out.all_points.size() + 1);
        }
        int nid = static_cast<int>(out.all_points.size());
        out.all_points.push_back(std::move(copy));
        local_xy.push_back(lp);
        next_in_cell.push_back(-1);
        insert_point_hash(nid, lp.x, lp.y);
        return nid;
    };

    std::vector<std::pair<int, int>> raw_segs;
    {
        std::set<std::pair<int, int>> seen_raw;
        raw_segs.reserve(bl_pt_total);
        auto push_raw = [&](int u, int v) {
            if (u == v) return;
            std::pair<int, int> key{std::min(u, v), std::max(u, v)};
            if (seen_raw.insert(key).second) {
                raw_segs.push_back(key);
            }
        };
        for (const auto& line : breaklines) {
            if (line.points.size() < 2) continue;
            std::vector<int> idx;
            idx.reserve(line.points.size());
            for (const auto& pt : line.points) {
                idx.push_back(find_or_add(pt));
            }
            for (size_t i = 0; i + 1 < idx.size(); ++i) {
                push_raw(idx[i], idx[i + 1]);
            }
            if (line.closed && idx.size() >= 3 && idx.back() != idx.front()) {
                push_raw(idx.back(), idx.front());
            }
        }
    }

    PredicateStats local_stats;

    // 1) 基于精确谓词 + X 扫描线剪枝检测特征线严格相交并用防相消参数 t = o3/(o3-o4) 插点
    //    坐标全部值拷贝避免 find_or_add 扩容 local_xy 引起悬空引用，并记录 forced_splits 确保 CGCS2000 极小 tol 必拆分
    auto insert_proper_crossings = [&](const std::vector<std::pair<int, int>>& segs,
                                       std::vector<std::vector<int>>& forced_splits) -> bool {
        bool any_hit = false;
        const size_t ns = segs.size();
        forced_splits.assign(ns, {});
        if (ns < 2) return false;

        struct SegBox {
            double x0, y0, x1, y1;
            size_t idx;
        };
        std::vector<SegBox> boxes;
        boxes.reserve(ns);
        for (size_t i = 0; i < ns; ++i) {
            const XY p1 = local_xy[static_cast<size_t>(segs[i].first)];
            const XY p2 = local_xy[static_cast<size_t>(segs[i].second)];
            boxes.push_back({
                std::min(p1.x, p2.x) - safe_tol,
                std::min(p1.y, p2.y) - safe_tol,
                std::max(p1.x, p2.x) + safe_tol,
                std::max(p1.y, p2.y) + safe_tol,
                i
            });
        }
        std::sort(boxes.begin(), boxes.end(), [](const SegBox& lhs, const SegBox& rhs) {
            if (lhs.x0 != rhs.x0) return lhs.x0 < rhs.x0;
            return lhs.idx < rhs.idx;
        });

        std::vector<std::pair<size_t, size_t>> cand_pairs;
        for (size_t pi = 0; pi < ns; ++pi) {
            const SegBox& bi = boxes[pi];
            const int a1 = segs[bi.idx].first, a2 = segs[bi.idx].second;
            for (size_t pj = pi + 1; pj < ns; ++pj) {
                const SegBox& bj = boxes[pj];
                if (bj.x0 > bi.x1) break;
                if (bj.y1 < bi.y0 || bj.y0 > bi.y1) continue;
                const int b1 = segs[bj.idx].first, b2 = segs[bj.idx].second;
                if (a1 == b1 || a1 == b2 || a2 == b1 || a2 == b2) continue;
                const size_t lo = std::min(bi.idx, bj.idx);
                const size_t hi = std::max(bi.idx, bj.idx);
                cand_pairs.emplace_back(lo, hi);
            }
        }
        std::sort(cand_pairs.begin(), cand_pairs.end());

        for (const auto& [i, j] : cand_pairs) {
            const int a1 = segs[i].first, a2 = segs[i].second;
            const int b1 = segs[j].first, b2 = segs[j].second;
            // 按值读取，防止 find_or_add 触发 local_xy / out.all_points 重新分配导致悬空引用
            const XY p1 = local_xy[static_cast<size_t>(a1)];
            const XY p2 = local_xy[static_cast<size_t>(a2)];
            const XY q1 = local_xy[static_cast<size_t>(b1)];
            const XY q2 = local_xy[static_cast<size_t>(b2)];

            const double o1 = adaptive_orient2d(p1, p2, q1, local_stats);
            const double o2 = adaptive_orient2d(p1, p2, q2, local_stats);
            if (!((o1 > 0.0 && o2 < 0.0) || (o1 < 0.0 && o2 > 0.0))) continue;
            const double o3 = adaptive_orient2d(q1, q2, p1, local_stats);
            const double o4 = adaptive_orient2d(q1, q2, p2, local_stats);
            if (!((o3 > 0.0 && o4 < 0.0) || (o3 < 0.0 && o4 > 0.0))) continue;

            const double denom_t = o3 - o4;
            double t = 0.5;
            if (std::isfinite(denom_t) && denom_t != 0.0) {
                t = std::clamp(o3 / denom_t, 0.0, 1.0);
            } else {
                const double half_denom = 0.5 * o3 - 0.5 * o4;
                if (std::isfinite(half_denom) && half_denom != 0.0) {
                    t = std::clamp((0.5 * o3) / half_denom, 0.0, 1.0);
                }
            }
            const double lx = p1.x + t * (p2.x - p1.x);
            const double ly = p1.y + t * (p2.y - p1.y);
            const SurveyPoint gp1 = out.all_points[static_cast<size_t>(a1)];
            const SurveyPoint gp2 = out.all_points[static_cast<size_t>(a2)];
            SurveyPoint cross;
            cross.x = ox + lx;
            cross.y = oy + ly;
            cross.z = gp1.z + t * (gp2.z - gp1.z);
            cross.design_z = gp1.design_z + t * (gp2.design_z - gp1.design_z);
            cross.delta_z = cross.z - cross.design_z;
            cross.has_design_z = gp1.has_design_z && gp2.has_design_z;
            const size_t before_n = out.all_points.size();
            const int cid = find_or_add(cross);
            if (out.all_points.size() > before_n) {
                any_hit = true;
            }
            if (cid != a1 && cid != a2) {
                forced_splits[i].push_back(cid);
                any_hit = true;
            }
            if (cid != b1 && cid != b2) {
                forced_splits[j].push_back(cid);
                any_hit = true;
            }
        }
        return any_hit;
    };

    // 2) 沿约束线段经过的中间点（实测共线点、T 型交点、重叠特征线端点与交叉点）用 X 排序滑窗 + 精确谓词拆分
    auto split_segments_at_vertices = [&](const std::vector<std::pair<int, int>>& segs,
                                          const std::vector<std::vector<int>>& forced_splits) {
        std::set<std::pair<int, int>> split;
        std::vector<std::pair<double, int>> chain;
        const int npts = static_cast<int>(local_xy.size());

        struct XIdx {
            double x;
            int idx;
        };
        std::vector<XIdx> x_sorted;
        x_sorted.reserve(static_cast<size_t>(npts));
        for (int k = 0; k < npts; ++k) {
            x_sorted.push_back({local_xy[static_cast<size_t>(k)].x, k});
        }
        std::sort(x_sorted.begin(), x_sorted.end(), [](const XIdx& lhs, const XIdx& rhs) {
            if (lhs.x != rhs.x) return lhs.x < rhs.x;
            return lhs.idx < rhs.idx;
        });

        for (size_t si = 0; si < segs.size(); ++si) {
            const auto [a, b] = segs[si];
            const XY pa = local_xy[static_cast<size_t>(a)];
            const XY pb = local_xy[static_cast<size_t>(b)];
            const double dx = pb.x - pa.x, dy = pb.y - pa.y;
            const double length = std::hypot(dx, dy);
            if (length <= safe_tol || !std::isfinite(length)) continue;
            const double inv_len = 1.0 / length;
            const double ux = dx * inv_len, uy = dy * inv_len;
            const double sxmin = std::min(pa.x, pb.x) - safe_tol;
            const double sxmax = std::max(pa.x, pb.x) + safe_tol;
            const double symin = std::min(pa.y, pb.y) - safe_tol;
            const double symax = std::max(pa.y, pb.y) + safe_tol;
            chain.clear();
            chain.emplace_back(0.0, a);
            chain.emplace_back(length, b);

            auto lo_it = std::lower_bound(
                x_sorted.begin(), x_sorted.end(), sxmin,
                [](const XIdx& item, double val) { return item.x < val; });
            auto hi_it = std::upper_bound(
                lo_it, x_sorted.end(), sxmax,
                [](double val, const XIdx& item) { return val < item.x; });
            for (auto it = lo_it; it != hi_it; ++it) {
                const int k = it->idx;
                if (k == a || k == b) continue;
                const XY& pk = local_xy[static_cast<size_t>(k)];
                if (pk.y < symin || pk.y > symax) continue;
                const double rx = pk.x - pa.x;
                const double ry = pk.y - pa.y;
                const double along = rx * ux + ry * uy;
                if (along <= safe_tol || along >= length - safe_tol) continue;
                const double across = std::abs(adaptive_orient2d(pa, pb, pk, local_stats)) * inv_len;
                if (across <= safe_tol) {
                    chain.emplace_back(along, k);
                }
            }
            if (si < forced_splits.size()) {
                for (int cid : forced_splits[si]) {
                    if (cid == a || cid == b) continue;
                    const XY& pc = local_xy[static_cast<size_t>(cid)];
                    const double along = (pc.x - pa.x) * ux + (pc.y - pa.y) * uy;
                    if (along > 0.0 && along < length) {
                        chain.emplace_back(along, cid);
                    }
                }
            }
            std::sort(chain.begin(), chain.end());
            for (size_t k = 0; k + 1 < chain.size(); ++k) {
                const int u = chain[k].second, v = chain[k + 1].second;
                if (u != v) split.insert({std::min(u, v), std::max(u, v)});
            }
        }
        return split;
    };

    std::vector<std::vector<int>> forced_splits;
    insert_proper_crossings(raw_segs, forced_splits);
    std::set<std::pair<int, int>> split_edges = split_segments_at_vertices(raw_segs, forced_splits);

    // 极少数近切交点吸附后二次相交收敛 pass（最多 4 轮，达不动点即停）
    for (int pass = 0; pass < 4 && !split_edges.empty(); ++pass) {
        std::vector<std::pair<int, int>> cur_segs(split_edges.begin(), split_edges.end());
        if (!insert_proper_crossings(cur_segs, forced_splits)) break;
        auto next_edges = split_segments_at_vertices(cur_segs, forced_splits);
        if (next_edges == split_edges) break;
        split_edges = std::move(next_edges);
    }

    auto base_tris = build_delaunay(local_xy);
    if (split_edges.empty()) {
        accumulate_predicate_stats(local_stats);
        out.simplices = std::move(base_tris);
        return out;
    }

    // 短约束边优先插入：最小化腔体尺寸并降低狭长退化构型的恢复复杂度
    std::vector<std::pair<int, int>> ordered_edges(split_edges.begin(), split_edges.end());
    std::sort(ordered_edges.begin(), ordered_edges.end(), [&](const auto& e1, const auto& e2) {
        const XY& a1 = local_xy[static_cast<size_t>(e1.first)];
        const XY& b1 = local_xy[static_cast<size_t>(e1.second)];
        const XY& a2 = local_xy[static_cast<size_t>(e2.first)];
        const XY& b2 = local_xy[static_cast<size_t>(e2.second)];
        double d1 = (b1.x - a1.x) * (b1.x - a1.x) + (b1.y - a1.y) * (b1.y - a1.y);
        double d2 = (b2.x - a2.x) * (b2.x - a2.x) + (b2.y - a2.y) * (b2.y - a2.y);
        if (d1 != d2) return d1 < d2;
        return e1 < e2;
    });

    // 若调用方传入了含重复坐标的 base_points，BRIO 排序可能令 build_delaunay 保留较大序号的重复顶点，
    // 而 find_or_add 吸附到较小序号；统一重映射到较小规范序号确保约束边端点必在基础网中
    {
        const size_t n_all = local_xy.size();
        std::vector<std::uint8_t> in_mesh(n_all, 0);
        for (const auto& t : base_tris) {
            in_mesh[static_cast<size_t>(t.a)] = 1;
            in_mesh[static_cast<size_t>(t.b)] = 1;
            in_mesh[static_cast<size_t>(t.c)] = 1;
        }
        bool any_missing = false;
        for (const auto& [u, v] : ordered_edges) {
            if (!in_mesh[static_cast<size_t>(u)] || !in_mesh[static_cast<size_t>(v)]) {
                any_missing = true;
                break;
            }
        }
        if (any_missing) {
            std::vector<int> remap(n_all);
            for (size_t i = 0; i < n_all; ++i) remap[i] = static_cast<int>(i);
            std::vector<int> order_xy(n_all);
            for (size_t i = 0; i < n_all; ++i) order_xy[i] = static_cast<int>(i);
            std::sort(order_xy.begin(), order_xy.end(), [&](int i, int j) {
                const XY& pi = local_xy[static_cast<size_t>(i)];
                const XY& pj = local_xy[static_cast<size_t>(j)];
                if (pi.x != pj.x) return pi.x < pj.x;
                if (pi.y != pj.y) return pi.y < pj.y;
                return i < j;
            });
            for (size_t i = 0; i < n_all; ) {
                const XY& ref = local_xy[static_cast<size_t>(order_xy[i])];
                const int canon = order_xy[i];
                size_t j = i + 1;
                while (j < n_all && local_xy[static_cast<size_t>(order_xy[j])] == ref) {
                    remap[static_cast<size_t>(order_xy[j])] = canon;
                    ++j;
                }
                i = j;
            }
            for (auto& t : base_tris) {
                t.a = remap[static_cast<size_t>(t.a)];
                t.b = remap[static_cast<size_t>(t.b)];
                t.c = remap[static_cast<size_t>(t.c)];
            }
        }
    }

    accumulate_predicate_stats(local_stats);
    CDTMesh mesh(local_xy, base_tris);
    for (auto [u, v] : ordered_edges) {
        mesh.insert(u, v, safe_tol);
    }
    out.simplices = mesh.simplices();
    out.constrained_edges = mesh.constrained_edges();
    return out;
}

std::vector<XY> convex_hull(const std::vector<XY>& points) {
    if (points.empty()) return {};
    std::vector<XY> pts;
    pts.reserve(points.size());
    for (const auto& p : points) {
        if (std::isfinite(p.x) && std::isfinite(p.y)) {
            pts.push_back(p);
        }
    }
    if (pts.size() <= 1) return pts;
    std::sort(pts.begin(), pts.end(), [](const XY& a, const XY& b) {
        if (a.x != b.x) return a.x < b.x;
        return a.y < b.y;
    });
    pts.erase(std::unique(pts.begin(), pts.end()), pts.end());
    if (pts.size() < 3) return pts;

    PredicateStats local_stats;
    std::vector<XY> lower, upper;
    lower.reserve(std::min<size_t>(pts.size(), 64));
    upper.reserve(std::min<size_t>(pts.size(), 64));
    for (const auto& p : pts) {
        while (lower.size() >= 2 &&
               adaptive_orient2d(lower[lower.size() - 2], lower.back(), p, local_stats) <= 0.0) {
            lower.pop_back();
        }
        lower.push_back(p);
    }
    for (int i = static_cast<int>(pts.size()) - 1; i >= 0; --i) {
        const auto& p = pts[static_cast<size_t>(i)];
        while (upper.size() >= 2 &&
               adaptive_orient2d(upper[upper.size() - 2], upper.back(), p, local_stats) <= 0.0) {
            upper.pop_back();
        }
        upper.push_back(p);
    }
    accumulate_predicate_stats(local_stats);
    lower.pop_back();
    upper.pop_back();
    lower.insert(lower.end(), upper.begin(), upper.end());
    return lower;
}

std::pair<std::vector<XY>, double> outline_from_points(const std::vector<XY>& points, double max_edge) {
    if (!std::isfinite(max_edge)) {
        throw std::runtime_error("最长边必须是有限数字");
    }
    // 零节点堆分配 O(N) 扁平空间哈希去重（相对原点量化，避免 CGCS2000 7 位坐标精度/溢出风险）
    std::vector<XY> uniq;
    uniq.reserve(points.size());

    double ox = 0.0, oy = 0.0;
    bool has_origin = false;
    for (const auto& p : points) {
        if (std::isfinite(p.x) && std::isfinite(p.y)) {
            ox = p.x;
            oy = p.y;
            has_origin = true;
            break;
        }
    }

    if (has_origin) {
        constexpr double kInvCell = 1e5; // cell width 1e-5 m
        const size_t hash_cap = next_pow2_size(points.size() * 2);
        const size_t hash_mask = hash_cap - 1;
        std::vector<int> cell_head(hash_cap, -1);
        std::vector<int> next_in_cell;
        next_in_cell.reserve(points.size());
        bool hash_ok = true;

        for (const auto& p : points) {
            if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
            bool dup = false;
            double rx = (p.x - ox) * kInvCell;
            double ry = (p.y - oy) * kInvCell;
            if (hash_ok && std::abs(rx) <= 1e15 && std::abs(ry) <= 1e15) {
                long long cx = static_cast<long long>(std::llround(rx));
                long long cy = static_cast<long long>(std::llround(ry));
                for (long long dy = -1; dy <= 1 && !dup; ++dy) {
                    for (long long dx = -1; dx <= 1; ++dx) {
                        size_t slot = static_cast<size_t>(mix_cell_hash(cx + dx, cy + dy)) & hash_mask;
                        for (int qidx = cell_head[slot]; qidx >= 0; qidx = next_in_cell[static_cast<size_t>(qidx)]) {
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
                    size_t slot = static_cast<size_t>(mix_cell_hash(cx, cy)) & hash_mask;
                    next_in_cell.push_back(cell_head[slot]);
                    cell_head[slot] = nid;
                }
            } else {
                hash_ok = false;
                for (const auto& q : uniq) {
                    double ex = p.x - q.x, ey = p.y - q.y;
                    if (ex * ex + ey * ey <= 1e-12) {
                        dup = true;
                        break;
                    }
                }
                if (!dup) {
                    uniq.push_back(p);
                    next_in_cell.push_back(-1);
                }
            }
        }
    }
    if (uniq.size() < 3) {
        throw std::runtime_error("至少需要 3 个位置不同的测点才能生成外轮廓");
    }

    auto tris = build_delaunay(uniq);
    const int nt = static_cast<int>(tris.size());
    const int nv = static_cast<int>(uniq.size());

    // O(N) CSR 分桶配对构建三角邻接（替代 O(N log N) 全边排序）
    std::vector<std::array<int, 3>> vert(static_cast<size_t>(nt));
    std::vector<std::array<int, 3>> nbr(static_cast<size_t>(nt), {-1, -1, -1});
    std::vector<int> deg(static_cast<size_t>(nv) + 1, 0);
    const bool need_auto_edge = (max_edge < 0.0);

    for (int t = 0; t < nt; ++t) {
        const auto& tr = tris[static_cast<size_t>(t)];
        vert[static_cast<size_t>(t)] = {tr.a, tr.b, tr.c};
        const int v0 = tr.a, v1 = tr.b, v2 = tr.c;
        ++deg[static_cast<size_t>(std::min(v1, v2)) + 1];
        ++deg[static_cast<size_t>(std::min(v2, v0)) + 1];
        ++deg[static_cast<size_t>(std::min(v0, v1)) + 1];
    }
    for (int a = 1; a <= nv; ++a) {
        deg[static_cast<size_t>(a)] += deg[static_cast<size_t>(a - 1)];
    }

    struct HalfRec {
        int b;
        int t;
        int k;
    };
    std::vector<HalfRec> recs(static_cast<size_t>(nt) * 3);
    std::vector<int> cursor = deg;
    for (int t = 0; t < nt; ++t) {
        const auto& vt = vert[static_cast<size_t>(t)];
        for (int k = 0; k < 3; ++k) {
            int u = vt[static_cast<size_t>(kNext3[k])];
            int v = vt[static_cast<size_t>(kPrev3[k])];
            int a = std::min(u, v);
            int b = std::max(u, v);
            recs[static_cast<size_t>(cursor[static_cast<size_t>(a)]++)] = HalfRec{b, t, k};
        }
    }

    for (int a = 0; a < nv; ++a) {
        const int beg = deg[static_cast<size_t>(a)];
        const int end = deg[static_cast<size_t>(a + 1)];
        const int cnt = end - beg;
        if (cnt < 2) continue;
        if (cnt <= 16) {
            for (int i = beg; i < end; ++i) {
                int bi = recs[static_cast<size_t>(i)].b;
                if (bi < 0) continue;
                for (int j = i + 1; j < end; ++j) {
                    if (recs[static_cast<size_t>(j)].b == bi) {
                        int t1 = recs[static_cast<size_t>(i)].t, k1 = recs[static_cast<size_t>(i)].k;
                        int t2 = recs[static_cast<size_t>(j)].t, k2 = recs[static_cast<size_t>(j)].k;
                        nbr[static_cast<size_t>(t1)][static_cast<size_t>(k1)] = t2;
                        nbr[static_cast<size_t>(t2)][static_cast<size_t>(k2)] = t1;
                        recs[static_cast<size_t>(j)].b = -1;
                        break;
                    }
                }
            }
        } else {
            std::sort(recs.begin() + beg, recs.begin() + end, [](const HalfRec& x, const HalfRec& y) {
                return x.b < y.b;
            });
            for (int i = beg; i + 1 < end; ++i) {
                if (recs[static_cast<size_t>(i)].b == recs[static_cast<size_t>(i + 1)].b) {
                    int t1 = recs[static_cast<size_t>(i)].t, k1 = recs[static_cast<size_t>(i)].k;
                    int t2 = recs[static_cast<size_t>(i + 1)].t, k2 = recs[static_cast<size_t>(i + 1)].k;
                    nbr[static_cast<size_t>(t1)][static_cast<size_t>(k1)] = t2;
                    nbr[static_cast<size_t>(t2)][static_cast<size_t>(k2)] = t1;
                    ++i;
                }
            }
        }
    }

    auto edge_len2 = [&](int t, int k) noexcept -> double {
        const auto& vt = vert[static_cast<size_t>(t)];
        const XY& pa = uniq[static_cast<size_t>(vt[static_cast<size_t>(kNext3[k])])];
        const XY& pb = uniq[static_cast<size_t>(vt[static_cast<size_t>(kPrev3[k])])];
        double dx = pa.x - pb.x;
        double dy = pa.y - pb.y;
        return dx * dx + dy * dy;
    };

    // 按唯一无向边 (nbr[t][k] < t) 收集平方边长，与 Python outline.py 口径严格一致，O(N) nth_element 取 P95
    if (need_auto_edge) {
        std::vector<double> uniq_len2;
        uniq_len2.reserve(static_cast<size_t>(nt) * 2);
        for (int t = 0; t < nt; ++t) {
            const auto& nb = nbr[static_cast<size_t>(t)];
            for (int k = 0; k < 3; ++k) {
                if (nb[static_cast<size_t>(k)] < t) {
                    uniq_len2.push_back(edge_len2(t, k));
                }
            }
        }
        if (!uniq_len2.empty()) {
            size_t p95 = std::min(uniq_len2.size() - 1, static_cast<size_t>(uniq_len2.size() * 0.95));
            std::nth_element(uniq_len2.begin(),
                             uniq_len2.begin() + static_cast<std::ptrdiff_t>(p95),
                             uniq_len2.end());
            double raw = 1.4 * std::sqrt(uniq_len2[p95]);
            if (std::isfinite(raw) && raw > 0.0) {
                double step = std::pow(10.0, std::floor(std::log10(raw)) - 1.0);
                if (std::isfinite(step) && step > 0.0) {
                    double rounded = std::ceil(raw / step - 1e-9) * step;
                    max_edge = std::isfinite(rounded) ? rounded : raw;
                } else {
                    max_edge = raw;
                }
            } else {
                max_edge = 0.0;
            }
        }
    }

    std::vector<std::uint8_t> alive(static_cast<size_t>(nt), 1);
    std::vector<std::uint8_t> on_outline(static_cast<size_t>(nv), 0);

    struct HeapItem {
        double len2;
        int t;
        int k;
        bool operator<(const HeapItem& o) const noexcept {
            if (len2 != o.len2) return len2 < o.len2;
            if (t != o.t) return t > o.t;
            return k > o.k;
        }
    };
    std::vector<HeapItem> init_heap;
    init_heap.reserve(static_cast<size_t>(std::min(nt, 4 * static_cast<int>(std::sqrt(static_cast<double>(nv))) + 64)));

    for (int t = 0; t < nt; ++t) {
        const auto& nb = nbr[static_cast<size_t>(t)];
        const auto& vt = vert[static_cast<size_t>(t)];
        for (int k = 0; k < 3; ++k) {
            if (nb[static_cast<size_t>(k)] == -1) {
                on_outline[static_cast<size_t>(vt[static_cast<size_t>(kNext3[k])])] = 1;
                on_outline[static_cast<size_t>(vt[static_cast<size_t>(kPrev3[k])])] = 1;
                init_heap.push_back({edge_len2(t, k), t, k});
            }
        }
    }

    if (max_edge > 0.0) {
        const double max_edge_sq = max_edge * max_edge;
        std::priority_queue<HeapItem, std::vector<HeapItem>> pq(std::less<HeapItem>{}, std::move(init_heap));
        while (!pq.empty()) {
            auto item = pq.top();
            pq.pop();
            if (item.len2 <= max_edge_sq) break;
            if (!alive[static_cast<size_t>(item.t)] ||
                nbr[static_cast<size_t>(item.t)][static_cast<size_t>(item.k)] != -1) {
                continue;
            }
            int apex = vert[static_cast<size_t>(item.t)][static_cast<size_t>(item.k)];
            if (on_outline[static_cast<size_t>(apex)]) continue;
            alive[static_cast<size_t>(item.t)] = 0;
            on_outline[static_cast<size_t>(apex)] = 1;
            const int others[2] = {kNext3[item.k], kPrev3[item.k]};
            for (int other : others) {
                int inner = nbr[static_cast<size_t>(item.t)][static_cast<size_t>(other)];
                if (inner < 0 || !alive[static_cast<size_t>(inner)]) continue;
                auto& inb = nbr[static_cast<size_t>(inner)];
                for (int s = 0; s < 3; ++s) {
                    if (inb[static_cast<size_t>(s)] == item.t) {
                        inb[static_cast<size_t>(s)] = -1;
                        double l2 = edge_len2(inner, s);
                        if (l2 > max_edge_sq) {
                            pq.push({l2, inner, s});
                        }
                        break;
                    }
                }
            }
        }
    }

    // 所有存活三角形严格逆时针，边界半边 a -> b 直接构成单连通 CCW 外环（零红黑树分配）
    std::vector<int> next_v(static_cast<size_t>(nv), -1);
    int start = nv;
    size_t bnd_edges = 0;
    bool manifold_ok = true;
    for (int t = 0; t < nt; ++t) {
        if (!alive[static_cast<size_t>(t)]) continue;
        const auto& nb = nbr[static_cast<size_t>(t)];
        const auto& vt = vert[static_cast<size_t>(t)];
        for (int k = 0; k < 3; ++k) {
            if (nb[static_cast<size_t>(k)] == -1) {
                int a = vt[static_cast<size_t>(kNext3[k])];
                int b = vt[static_cast<size_t>(kPrev3[k])];
                if (next_v[static_cast<size_t>(a)] != -1) {
                    manifold_ok = false;
                }
                next_v[static_cast<size_t>(a)] = b;
                ++bnd_edges;
                if (a < start) start = a;
            }
        }
    }
    if (!manifold_ok || start >= nv || bnd_edges < 3) {
        return {convex_hull(uniq), max_edge};
    }

    std::vector<XY> ring;
    ring.reserve(static_cast<size_t>(std::min(nv, 4 * static_cast<int>(std::sqrt(static_cast<double>(nv))) + 64)));
    int cur = start;
    for (int step = 0; step < nv + 2; ++step) {
        ring.push_back(uniq[static_cast<size_t>(cur)]);
        cur = next_v[static_cast<size_t>(cur)];
        if (cur == start || cur < 0) break;
    }
    if (cur != start || ring.size() < 3 || ring.size() != bnd_edges) {
        return {convex_hull(uniq), max_edge};
    }
    return {ring, max_edge};
}

// ---------------------------------------------------------------------------
// TinSurface
// ---------------------------------------------------------------------------

TinSurface::TinSurface(const TinSurface& other)
    : pts_(other.pts_),
      simplices_(other.simplices_),
      nat_z_(other.nat_z_),
      des_z_(other.des_z_) {
    std::lock_guard<std::mutex> lock(other.grid_mtx_);
    if (other.grid_ready_.load(std::memory_order_acquire)) {
        xmin_ = other.xmin_;
        ymin_ = other.ymin_;
        xmax_ = other.xmax_;
        ymax_ = other.ymax_;
        cell_w_ = other.cell_w_;
        cell_h_ = other.cell_h_;
        inv_cell_w_ = other.inv_cell_w_;
        inv_cell_h_ = other.inv_cell_h_;
        grid_res_ = other.grid_res_;
        cell_offsets_ = other.cell_offsets_;
        cell_indices_ = other.cell_indices_;
        grid_ready_.store(true, std::memory_order_release);
    }
}

TinSurface& TinSurface::operator=(const TinSurface& other) {
    if (this == &other) return *this;
    std::scoped_lock lock(grid_mtx_, other.grid_mtx_);
    pts_ = other.pts_;
    simplices_ = other.simplices_;
    nat_z_ = other.nat_z_;
    des_z_ = other.des_z_;
    if (other.grid_ready_.load(std::memory_order_acquire)) {
        xmin_ = other.xmin_;
        ymin_ = other.ymin_;
        xmax_ = other.xmax_;
        ymax_ = other.ymax_;
        cell_w_ = other.cell_w_;
        cell_h_ = other.cell_h_;
        inv_cell_w_ = other.inv_cell_w_;
        inv_cell_h_ = other.inv_cell_h_;
        grid_res_ = other.grid_res_;
        cell_offsets_ = other.cell_offsets_;
        cell_indices_ = other.cell_indices_;
        grid_ready_.store(true, std::memory_order_release);
    } else {
        cell_offsets_.clear();
        cell_indices_.clear();
        grid_ready_.store(false, std::memory_order_release);
    }
    return *this;
}

TinSurface::TinSurface(TinSurface&& other) noexcept
    : pts_(std::move(other.pts_)),
      simplices_(std::move(other.simplices_)),
      nat_z_(std::move(other.nat_z_)),
      des_z_(std::move(other.des_z_)),
      xmin_(other.xmin_),
      ymin_(other.ymin_),
      xmax_(other.xmax_),
      ymax_(other.ymax_),
      cell_w_(other.cell_w_),
      cell_h_(other.cell_h_),
      inv_cell_w_(other.inv_cell_w_),
      inv_cell_h_(other.inv_cell_h_),
      grid_res_(other.grid_res_),
      cell_offsets_(std::move(other.cell_offsets_)),
      cell_indices_(std::move(other.cell_indices_)),
      grid_ready_(other.grid_ready_.load(std::memory_order_relaxed)) {
    other.grid_ready_.store(false, std::memory_order_relaxed);
}

TinSurface& TinSurface::operator=(TinSurface&& other) noexcept {
    if (this == &other) return *this;
    pts_ = std::move(other.pts_);
    simplices_ = std::move(other.simplices_);
    nat_z_ = std::move(other.nat_z_);
    des_z_ = std::move(other.des_z_);
    xmin_ = other.xmin_;
    ymin_ = other.ymin_;
    xmax_ = other.xmax_;
    ymax_ = other.ymax_;
    cell_w_ = other.cell_w_;
    cell_h_ = other.cell_h_;
    inv_cell_w_ = other.inv_cell_w_;
    inv_cell_h_ = other.inv_cell_h_;
    grid_res_ = other.grid_res_;
    cell_offsets_ = std::move(other.cell_offsets_);
    cell_indices_ = std::move(other.cell_indices_);
    grid_ready_.store(other.grid_ready_.load(std::memory_order_relaxed), std::memory_order_relaxed);
    other.grid_ready_.store(false, std::memory_order_relaxed);
    return *this;
}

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
    grid_ready_.store(false, std::memory_order_relaxed);
}

void TinSurface::build(std::vector<XY>&& pts,
                       std::vector<TriIndex>&& simplices,
                       std::vector<double> natural_z,
                       std::vector<double> design_z) {
    pts_ = std::move(pts);
    simplices_ = std::move(simplices);
    nat_z_ = std::move(natural_z);
    des_z_ = std::move(design_z);
    cell_offsets_.clear();
    cell_indices_.clear();
    grid_ready_.store(false, std::memory_order_relaxed);
}

namespace {

inline int clamp_grid_idx(double v, int max_idx) noexcept {
    if (!(v > 0.0)) return 0;
    const double hi = static_cast<double>(max_idx);
    if (v >= hi) return max_idx;
    return static_cast<int>(v);
}

} // namespace

void TinSurface::ensure_grid() const {
    if (grid_ready_.load(std::memory_order_acquire) || pts_.empty() || simplices_.empty()) return;
    std::lock_guard<std::mutex> lock(grid_mtx_);
    if (grid_ready_.load(std::memory_order_relaxed) || pts_.empty() || simplices_.empty()) return;

    double l_xmin = std::numeric_limits<double>::infinity();
    double l_xmax = -std::numeric_limits<double>::infinity();
    double l_ymin = std::numeric_limits<double>::infinity();
    double l_ymax = -std::numeric_limits<double>::infinity();
    for (const auto& p : pts_) {
        if (!std::isfinite(p.x) || !std::isfinite(p.y)) continue;
        l_xmin = std::min(l_xmin, p.x);
        l_xmax = std::max(l_xmax, p.x);
        l_ymin = std::min(l_ymin, p.y);
        l_ymax = std::max(l_ymax, p.y);
    }
    const double raw_sx = l_xmax - l_xmin;
    const double raw_sy = l_ymax - l_ymin;
    if (!std::isfinite(l_xmin) || !std::isfinite(l_ymin) ||
        !std::isfinite(raw_sx) || !std::isfinite(raw_sy)) {
        cell_offsets_.clear();
        cell_indices_.clear();
        grid_ready_.store(true, std::memory_order_release);
        return;
    }

    const int l_res = std::clamp(static_cast<int>(std::sqrt(static_cast<double>(simplices_.size()))), 4, 256);
    const double span_x = (raw_sx > 0.0) ? std::max(raw_sx, 1e-30) : 1.0;
    const double span_y = (raw_sy > 0.0) ? std::max(raw_sy, 1e-30) : 1.0;
    const double l_cw = span_x / l_res;
    const double l_ch = span_y / l_res;
    const double l_icw = 1.0 / l_cw;
    const double l_ich = 1.0 / l_ch;

    const int num_cells = l_res * l_res;
    std::vector<int> l_offsets(static_cast<size_t>(num_cells + 1), 0);

    struct TriBox {
        int gx0, gx1, gy0, gy1;
        bool valid;
    };
    const int npts = static_cast<int>(pts_.size());
    const int nt = static_cast<int>(simplices_.size());
    std::vector<TriBox> boxes(static_cast<size_t>(nt), {0, 0, 0, 0, false});

    for (int ti = 0; ti < nt; ++ti) {
        const auto& t = simplices_[static_cast<size_t>(ti)];
        if (t.a < 0 || t.b < 0 || t.c < 0 || t.a >= npts || t.b >= npts || t.c >= npts) {
            continue;
        }
        const XY& a = pts_[static_cast<size_t>(t.a)];
        const XY& b = pts_[static_cast<size_t>(t.b)];
        const XY& c = pts_[static_cast<size_t>(t.c)];
        if (!std::isfinite(a.x) || !std::isfinite(a.y) ||
            !std::isfinite(b.x) || !std::isfinite(b.y) ||
            !std::isfinite(c.x) || !std::isfinite(c.y)) {
            continue;
        }
        double tx0 = std::min({a.x, b.x, c.x});
        double tx1 = std::max({a.x, b.x, c.x});
        double ty0 = std::min({a.y, b.y, c.y});
        double ty1 = std::max({a.y, b.y, c.y});
        int gx0 = clamp_grid_idx((tx0 - l_xmin) * l_icw - 1e-9, l_res - 1);
        int gx1 = clamp_grid_idx((tx1 - l_xmin) * l_icw + 1e-9, l_res - 1);
        int gy0 = clamp_grid_idx((ty0 - l_ymin) * l_ich - 1e-9, l_res - 1);
        int gy1 = clamp_grid_idx((ty1 - l_ymin) * l_ich + 1e-9, l_res - 1);
        boxes[static_cast<size_t>(ti)] = {gx0, gx1, gy0, gy1, true};
        for (int gy = gy0; gy <= gy1; ++gy) {
            const int row = gy * l_res;
            for (int gx = gx0; gx <= gx1; ++gx) {
                ++l_offsets[static_cast<size_t>(row + gx + 1)];
            }
        }
    }

    for (int c = 1; c <= num_cells; ++c) {
        l_offsets[static_cast<size_t>(c)] += l_offsets[static_cast<size_t>(c - 1)];
    }
    std::vector<int> l_indices(static_cast<size_t>(l_offsets[static_cast<size_t>(num_cells)]));
    std::vector<int> write_pos = l_offsets;

    for (int ti = 0; ti < nt; ++ti) {
        const auto& box = boxes[static_cast<size_t>(ti)];
        if (!box.valid) continue;
        for (int gy = box.gy0; gy <= box.gy1; ++gy) {
            const int row = gy * l_res;
            for (int gx = box.gx0; gx <= box.gx1; ++gx) {
                const int pos = write_pos[static_cast<size_t>(row + gx)]++;
                l_indices[static_cast<size_t>(pos)] = ti;
            }
        }
    }

    xmin_ = l_xmin;
    xmax_ = l_xmax;
    ymin_ = l_ymin;
    ymax_ = l_ymax;
    grid_res_ = l_res;
    cell_w_ = l_cw;
    cell_h_ = l_ch;
    inv_cell_w_ = l_icw;
    inv_cell_h_ = l_ich;
    cell_offsets_ = std::move(l_offsets);
    cell_indices_ = std::move(l_indices);
    grid_ready_.store(true, std::memory_order_release);
}

int TinSurface::find_simplex(double x, double y, double& w0, double& w1, double& w2) const {
    if (simplices_.empty() || !std::isfinite(x) || !std::isfinite(y)) return -1;
    if (!grid_ready_.load(std::memory_order_acquire)) {
        ensure_grid();
    }
    if (cell_offsets_.empty()) return -1;
    const double margin_x = std::max(1e-6, (xmax_ - xmin_) * 1e-9);
    const double margin_y = std::max(1e-6, (ymax_ - ymin_) * 1e-9);
    if (x < xmin_ - margin_x || x > xmax_ + margin_x || y < ymin_ - margin_y || y > ymax_ + margin_y) {
        return -1;
    }
    int gx = clamp_grid_idx((x - xmin_) * inv_cell_w_, grid_res_ - 1);
    int gy = clamp_grid_idx((y - ymin_) * inv_cell_h_, grid_res_ - 1);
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
        if (denom == 0.0 || !std::isfinite(denom)) continue;
        double inv_d = 1.0 / denom;
        if (!std::isfinite(inv_d)) continue;
        double u_num = (b.y - c.y) * (x - c.x) + (c.x - b.x) * (y - c.y);
        if (denom > 0.0) {
            const double eps = -1e-9 * denom;
            if (u_num < eps) continue;
            double v_num = (c.y - a.y) * (x - c.x) + (a.x - c.x) * (y - c.y);
            if (v_num < eps) continue;
            double w_num = denom - u_num - v_num;
            if (w_num < eps) continue;
            w0 = u_num * inv_d;
            w1 = v_num * inv_d;
            w2 = 1.0 - w0 - w1;
            return ti;
        } else {
            const double eps = -1e-9 * denom; // > 0
            if (u_num > eps) continue;
            double v_num = (c.y - a.y) * (x - c.x) + (a.x - c.x) * (y - c.y);
            if (v_num > eps) continue;
            double w_num = denom - u_num - v_num;
            if (w_num > eps) continue;
            w0 = u_num * inv_d;
            w1 = v_num * inv_d;
            w2 = 1.0 - w0 - w1;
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
    const auto& t = simplices_[static_cast<size_t>(ti)];
    const size_t ia = static_cast<size_t>(t.a);
    const size_t ib = static_cast<size_t>(t.b);
    const size_t ic = static_cast<size_t>(t.c);
    if (ia >= nat_z_.size() || ib >= nat_z_.size() || ic >= nat_z_.size() ||
        ia >= des_z_.size() || ib >= des_z_.size() || ic >= des_z_.size()) {
        double nan = std::numeric_limits<double>::quiet_NaN();
        return {nan, nan};
    }
    double nat = w0 * nat_z_[ia] + w1 * nat_z_[ib] + w2 * nat_z_[ic];
    double des = w0 * des_z_[ia] + w1 * des_z_[ib] + w2 * des_z_[ic];
    return {nat, des};
}

namespace {

// 局部锚点 + 质心中心化 2x2 闭式最小二乘平面拟合（抗 CGCS2000 大坐标相消、远距外推病态及共线点发散）
double fit_local_plane(const std::vector<XY>& pts,
                       const std::vector<double>& vals,
                       const int* idxs,
                       size_t count,
                       double x0, double y0) {
    if (count == 0) return std::numeric_limits<double>::quiet_NaN();
    size_t anchor_k = static_cast<size_t>(idxs[0]);
    double fallback = vals[anchor_k];
    if (!std::isfinite(fallback) || !std::isfinite(pts[anchor_k].x) || !std::isfinite(pts[anchor_k].y)) {
        bool found = false;
        for (size_t i = 0; i < count; ++i) {
            const size_t k = static_cast<size_t>(idxs[i]);
            if (std::isfinite(vals[k]) && std::isfinite(pts[k].x) && std::isfinite(pts[k].y)) {
                anchor_k = k;
                fallback = vals[k];
                found = true;
                break;
            }
        }
        if (!found) return std::numeric_limits<double>::quiet_NaN();
    }
    if (count < 3) return fallback;

    const double ax = pts[anchor_k].x;
    const double ay = pts[anchor_k].y;
    const double az = fallback;
    double sum_dx = 0.0, sum_dy = 0.0, sum_dz = 0.0;
    size_t valid_n = 0;
    for (size_t i = 0; i < count; ++i) {
        const size_t k = static_cast<size_t>(idxs[i]);
        const double z = vals[k];
        if (!std::isfinite(z) || !std::isfinite(pts[k].x) || !std::isfinite(pts[k].y)) continue;
        sum_dx += pts[k].x - ax;
        sum_dy += pts[k].y - ay;
        sum_dz += z - az;
        ++valid_n;
    }
    if (valid_n < 3) return fallback;
    const double inv_n = 1.0 / static_cast<double>(valid_n);
    const double cx = sum_dx * inv_n;
    const double cy = sum_dy * inv_n;
    const double cz = sum_dz * inv_n;

    double sxx = 0.0, sxy = 0.0, syy = 0.0, sxz = 0.0, syz = 0.0;
    for (size_t i = 0; i < count; ++i) {
        const size_t k = static_cast<size_t>(idxs[i]);
        const double z = vals[k];
        if (!std::isfinite(z) || !std::isfinite(pts[k].x) || !std::isfinite(pts[k].y)) continue;
        const double dx = (pts[k].x - ax) - cx;
        const double dy = (pts[k].y - ay) - cy;
        const double dz = (z - az) - cz;
        sxx += dx * dx;
        sxy += dx * dy;
        syy += dy * dy;
        sxz += dx * dz;
        syz += dy * dz;
    }
    const double trace = sxx + syy;
    const double det = sxx * syy - sxy * sxy;
    if (!std::isfinite(det) || !std::isfinite(trace) || trace <= 0.0 ||
        det <= 1e-10 * trace * trace) {
        return fallback;
    }
    const double inv_det = 1.0 / det;
    const double a = (syy * sxz - sxy * syz) * inv_det;
    const double b = (sxx * syz - sxy * sxz) * inv_det;
    const double est = (az + cz) + a * ((x0 - ax) - cx) + b * ((y0 - ay) - cy);
    return std::isfinite(est) ? est : fallback;
}

} // namespace

std::tuple<double, double, bool> TinSurface::extrapolate(double x, double y) const {
    if (!std::isfinite(x) || !std::isfinite(y)) {
        double nan = std::numeric_limits<double>::quiet_NaN();
        return {nan, nan, true};
    }
    auto [nat, des] = interpolate(x, y);
    if (std::isfinite(nat) && std::isfinite(des)) {
        return {nat, des, false};
    }
    if (pts_.empty() || nat_z_.size() < pts_.size() || des_z_.size() < pts_.size()) {
        double nan = std::numeric_limits<double>::quiet_NaN();
        return {nan, nan, true};
    }

    // 零堆分配栈上 Top-8 最近邻选择（跳过非有限坐标，替代全量 N 元素分配 + partial_sort）
    constexpr size_t kMaxNearest = 8;
    const size_t npts = pts_.size();
    std::array<std::pair<double, int>, kMaxNearest> top{};
    size_t k_found = 0;
    size_t max_pos = 0;
    double max_d2 = -1.0;

    for (size_t i = 0; i < npts; ++i) {
        if (!std::isfinite(pts_[i].x) || !std::isfinite(pts_[i].y)) continue;
        double dx = pts_[i].x - x;
        double dy = pts_[i].y - y;
        double d2 = dx * dx + dy * dy;
        if (!std::isfinite(d2)) continue;
        if (k_found < kMaxNearest) {
            top[k_found] = {d2, static_cast<int>(i)};
            if (d2 > max_d2) {
                max_d2 = d2;
                max_pos = k_found;
            }
            ++k_found;
        } else if (d2 < max_d2) {
            top[max_pos] = {d2, static_cast<int>(i)};
            max_pos = 0;
            max_d2 = top[0].first;
            for (size_t j = 1; j < k_found; ++j) {
                if (top[j].first > max_d2) {
                    max_d2 = top[j].first;
                    max_pos = j;
                }
            }
        }
    }
    if (k_found == 0) {
        double nan = std::numeric_limits<double>::quiet_NaN();
        return {nan, nan, true};
    }
    for (size_t i = 1; i < k_found; ++i) {
        const auto key = top[i];
        size_t j = i;
        while (j > 0 && key < top[j - 1]) {
            top[j] = top[j - 1];
            --j;
        }
        top[j] = key;
    }
    std::array<int, kMaxNearest> nearest{};
    for (size_t i = 0; i < k_found; ++i) nearest[i] = top[i].second;

    double nat_ext = fit_local_plane(pts_, nat_z_, nearest.data(), k_found, x, y);
    double des_ext = fit_local_plane(pts_, des_z_, nearest.data(), k_found, x, y);
    return {nat_ext, des_ext, true};
}

std::vector<XY> TinSurface::hull() const {
    return convex_hull(pts_);
}

} // namespace tin
