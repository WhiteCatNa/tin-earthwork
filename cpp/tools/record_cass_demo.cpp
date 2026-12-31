// 南方CASS风格 C++20 TIN土方算量工作站（TIN-CASS-SCHOLAR v11.0）
// v4.2 极简真实工程风 1080p 演示录制器（美国加州 Cajon Pass 弯曲铁路 USGS 3DEP 1m 公开数据）
// Iter 2 精修：
//   1. 全字符覆盖预检（补全 轴/渲/岩/剥/离/价/造 等全部字形，确保 0 缺字 0 问号）。
//   2. 第 1 幕演示完方格网步长后关闭粗格网，保持「汇总」与「日光亮色」页面纯净无 93% 干扰项。
//   3. 第 3 幕滚动精调至 315px，让 σm/L 输入框与薄层零线整流判别表完整同框联动。
//   4. 第 4 幕补齐「土方调配费 + 岩土分层开挖造价」真实测算，并移除割穿弯道的直弦廊道线。
//   5. 第 5 幕 3D 锁定黄金横向视角 yaw∈[+16°, +58°]，全程横向铺满 1080p 宽屏并流畅 X 轴剖切。

#include "core/calculator.hpp"
#include "io/io.hpp"
#include "ui/app.hpp"
#include "ui/cad_canvas.hpp"
#include "ui/theme.hpp"
#include "ui/viewport_3d.hpp"
#include "imgui.h"
#include "imgui_internal.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

namespace {

constexpr int kUiW = 1600;
constexpr int kUiH = 900;
constexpr int kOutW = 1920;
constexpr int kOutH = 1080;
constexpr float kBaseScale = static_cast<float>(kOutW) / static_cast<float>(kUiW); // 1.2f
constexpr int kFps = 30;
constexpr float kPi = 3.1415926535f;

inline float min_jerk(float t) {
    t = std::clamp(t, 0.0f, 1.0f);
    const float t2 = t * t;
    const float t3 = t2 * t;
    return t3 * (10.0f + t * (-15.0f + 6.0f * t));
}

inline ImVec2 cubic_bezier(const ImVec2& p0, const ImVec2& p1, const ImVec2& p2, const ImVec2& p3, float t) {
    const float u = 1.0f - t;
    const float u2 = u * u;
    const float t2 = t * t;
    const float b0 = u2 * u;
    const float b1 = 3.0f * u2 * t;
    const float b2 = 3.0f * u * t2;
    const float b3 = t2 * t;
    return ImVec2(
        b0 * p0.x + b1 * p1.x + b2 * p2.x + b3 * p3.x,
        b0 * p0.y + b1 * p1.y + b2 * p2.y + b3 * p3.y);
}

inline bool file_exists(const char* path) {
    if (!path || !path[0]) return false;
    FILE* f = std::fopen(path, "rb");
    if (!f) return false;
    std::fclose(f);
    return true;
}

std::string fmt_num(double v, int dec = 1) {
    if (!std::isfinite(v)) return "0";
    std::ostringstream oss;
    oss << std::fixed << std::setprecision(dec) << v;
    std::string s = oss.str();
    const std::size_t dot = s.find('.');
    std::string int_part = (dot == std::string::npos) ? s : s.substr(0, dot);
    std::string frac_part = (dot == std::string::npos) ? std::string{} : s.substr(dot);
    bool neg = (!int_part.empty() && int_part[0] == '-');
    if (neg) int_part.erase(int_part.begin());
    std::string with_sep;
    for (std::size_t i = 0; i < int_part.size(); ++i) {
        if (i > 0 && (int_part.size() - i) % 3 == 0) with_sep.push_back(',');
        with_sep.push_back(int_part[i]);
    }
    return (neg ? "-" : "") + with_sep + frac_part;
}

std::string fmt_size(std::uintmax_t bytes) {
    std::ostringstream oss;
    if (bytes >= 1024 * 1024) {
        oss << std::fixed << std::setprecision(2) << (static_cast<double>(bytes) / (1024.0 * 1024.0)) << " MB";
    } else {
        oss << std::fixed << std::setprecision(1) << (static_cast<double>(bytes) / 1024.0) << " KB";
    }
    return oss.str();
}

struct FontAtlasView {
    const unsigned char* pixels = nullptr;
    int width = 0;
    int height = 0;
};

struct Framebuffer {
    int width = 0;
    int height = 0;
    std::vector<unsigned char> rgb;

    Framebuffer(int w, int h) : width(w), height(h), rgb(static_cast<std::size_t>(w) * h * 3, 0) {}

    void clear_band(const ImVec4& col, int y0, int y1) {
        const unsigned char r = static_cast<unsigned char>(std::clamp(col.x * 255.0f + 0.5f, 0.0f, 255.0f));
        const unsigned char g = static_cast<unsigned char>(std::clamp(col.y * 255.0f + 0.5f, 0.0f, 255.0f));
        const unsigned char b = static_cast<unsigned char>(std::clamp(col.z * 255.0f + 0.5f, 0.0f, 255.0f));
        unsigned char* p = rgb.data() + static_cast<std::size_t>(y0) * width * 3;
        const std::size_t n = static_cast<std::size_t>(y1 - y0) * width;
        for (std::size_t i = 0; i < n; ++i) {
            p[0] = r;
            p[1] = g;
            p[2] = b;
            p += 3;
        }
    }
};

struct Affine2D {
    float scale = 1.0f;
    float tx = 0.0f;
    float ty = 0.0f;

    inline ImVec2 apply(const ImVec2& p) const {
        return ImVec2(p.x * scale + tx, p.y * scale + ty);
    }
};

struct CameraState {
    float cx = kUiW * 0.5f;
    float cy = kUiH * 0.5f;
    float zoom = 1.0f;

    Affine2D to_affine() const {
        const float z = std::clamp(zoom, 1.0f, 2.5f);
        const float hw = (kUiW * 0.5f) / z;
        const float hh = (kUiH * 0.5f) / z;
        const float ccx = std::clamp(cx, hw, kUiW - hw);
        const float ccy = std::clamp(cy, hh, kUiH - hh);
        const float s = kBaseScale * z;
        return Affine2D{s, kOutW * 0.5f - ccx * s, kOutH * 0.5f - ccy * s};
    }
};

inline void sample_atlas_bilinear(const FontAtlasView& atlas, float u, float v,
                                  int& out_r, int& out_g, int& out_b, int& out_a) {
    const float fx = u * static_cast<float>(atlas.width) - 0.5f;
    const float fy = v * static_cast<float>(atlas.height) - 0.5f;
    const int x0 = std::clamp(static_cast<int>(std::floor(fx)), 0, atlas.width - 1);
    const int y0 = std::clamp(static_cast<int>(std::floor(fy)), 0, atlas.height - 1);
    const int x1 = std::min(x0 + 1, atlas.width - 1);
    const int y1 = std::min(y0 + 1, atlas.height - 1);
    const float tx = std::clamp(fx - static_cast<float>(x0), 0.0f, 1.0f);
    const float ty = std::clamp(fy - static_cast<float>(y0), 0.0f, 1.0f);

    const unsigned char* p00 = atlas.pixels + (static_cast<std::size_t>(y0) * atlas.width + x0) * 4;
    const unsigned char* p10 = atlas.pixels + (static_cast<std::size_t>(y0) * atlas.width + x1) * 4;
    const unsigned char* p01 = atlas.pixels + (static_cast<std::size_t>(y1) * atlas.width + x0) * 4;
    const unsigned char* p11 = atlas.pixels + (static_cast<std::size_t>(y1) * atlas.width + x1) * 4;

    const float w00 = (1.0f - tx) * (1.0f - ty);
    const float w10 = tx * (1.0f - ty);
    const float w01 = (1.0f - tx) * ty;
    const float w11 = tx * ty;

    out_r = static_cast<int>(p00[0] * w00 + p10[0] * w10 + p01[0] * w01 + p11[0] * w11 + 0.5f);
    out_g = static_cast<int>(p00[1] * w00 + p10[1] * w10 + p01[1] * w01 + p11[1] * w11 + 0.5f);
    out_b = static_cast<int>(p00[2] * w00 + p10[2] * w10 + p01[2] * w01 + p11[2] * w11 + 0.5f);
    out_a = static_cast<int>(p00[3] * w00 + p10[3] * w10 + p01[3] * w01 + p11[3] * w11 + 0.5f);
}

inline void sample_atlas_nearest(const FontAtlasView& atlas, float u, float v,
                                 int& out_r, int& out_g, int& out_b, int& out_a) {
    const int ix = std::clamp(static_cast<int>(u * static_cast<float>(atlas.width)), 0, atlas.width - 1);
    const int iy = std::clamp(static_cast<int>(v * static_cast<float>(atlas.height)), 0, atlas.height - 1);
    const unsigned char* p = atlas.pixels + (static_cast<std::size_t>(iy) * atlas.width + ix) * 4;
    out_r = p[0];
    out_g = p[1];
    out_b = p[2];
    out_a = p[3];
}

inline bool is_top_left_edge(float ax, float ay, float bx, float by) {
    return (ay == by && bx > ax) || (by < ay);
}

inline void fill_flat_rect(Framebuffer& fb, int x0, int y0, int x1, int y1,
                           int r, int g, int b, int a) {
    if (x0 >= x1 || y0 >= y1 || a <= 0) return;
    const int stride = fb.width * 3;
    if (a == 255) {
        const unsigned char cr = static_cast<unsigned char>(r);
        const unsigned char cg = static_cast<unsigned char>(g);
        const unsigned char cb = static_cast<unsigned char>(b);
        for (int y = y0; y < y1; ++y) {
            unsigned char* dst = fb.rgb.data() + static_cast<std::size_t>(y) * stride + x0 * 3;
            for (int x = x0; x < x1; ++x) {
                dst[0] = cr;
                dst[1] = cg;
                dst[2] = cb;
                dst += 3;
            }
        }
    } else {
        const int inv_a = 255 - a;
        const int ra = r * a + 127;
        const int ga = g * a + 127;
        const int ba = b * a + 127;
        for (int y = y0; y < y1; ++y) {
            unsigned char* dst = fb.rgb.data() + static_cast<std::size_t>(y) * stride + x0 * 3;
            for (int x = x0; x < x1; ++x) {
                dst[0] = static_cast<unsigned char>((ra + dst[0] * inv_a) / 255);
                dst[1] = static_cast<unsigned char>((ga + dst[1] * inv_a) / 255);
                dst[2] = static_cast<unsigned char>((ba + dst[2] * inv_a) / 255);
                dst += 3;
            }
        }
    }
}

void rasterize_triangle(Framebuffer& fb, const FontAtlasView& atlas,
                        ImDrawVert v0, ImDrawVert v1, ImDrawVert v2,
                        int clip_x0, int clip_y0, int clip_x1, int clip_y1) {
    if (!std::isfinite(v0.pos.x) || !std::isfinite(v0.pos.y) ||
        !std::isfinite(v1.pos.x) || !std::isfinite(v1.pos.y) ||
        !std::isfinite(v2.pos.x) || !std::isfinite(v2.pos.y)) {
        return;
    }
    const float tri_min_y = std::min({v0.pos.y, v1.pos.y, v2.pos.y});
    const float tri_max_y = std::max({v0.pos.y, v1.pos.y, v2.pos.y});
    if (tri_max_y < static_cast<float>(clip_y0) || tri_min_y >= static_cast<float>(clip_y1)) return;
    const float tri_min_x = std::min({v0.pos.x, v1.pos.x, v2.pos.x});
    const float tri_max_x = std::max({v0.pos.x, v1.pos.x, v2.pos.x});
    if (tri_max_x < static_cast<float>(clip_x0) || tri_min_x >= static_cast<float>(clip_x1)) return;

    float area = (v1.pos.x - v0.pos.x) * (v2.pos.y - v0.pos.y) -
                 (v1.pos.y - v0.pos.y) * (v2.pos.x - v0.pos.x);
    if (std::fabs(area) < 1e-6f) return;
    if (area < 0.0f) {
        std::swap(v1, v2);
        area = -area;
    }

    const int min_x = std::max(clip_x0, static_cast<int>(std::floor(tri_min_x)));
    const int max_x = std::min(clip_x1 - 1, static_cast<int>(std::ceil(tri_max_x)));
    const int min_y = std::max(clip_y0, static_cast<int>(std::floor(tri_min_y)));
    const int max_y = std::min(clip_y1 - 1, static_cast<int>(std::ceil(tri_max_y)));
    if (min_x > max_x || min_y > max_y) return;

    const float inv_area = 1.0f / area;
    const float dx12 = v2.pos.x - v1.pos.x, dy12 = v2.pos.y - v1.pos.y;
    const float dx20 = v0.pos.x - v2.pos.x, dy20 = v0.pos.y - v2.pos.y;
    const float dx01 = v1.pos.x - v0.pos.x, dy01 = v1.pos.y - v0.pos.y;

    const bool tl12 = is_top_left_edge(v1.pos.x, v1.pos.y, v2.pos.x, v2.pos.y);
    const bool tl20 = is_top_left_edge(v2.pos.x, v2.pos.y, v0.pos.x, v0.pos.y);
    const bool tl01 = is_top_left_edge(v0.pos.x, v0.pos.y, v1.pos.x, v1.pos.y);

    const bool flat_uv = (std::fabs(v0.uv.x - v1.uv.x) < 1e-7f &&
                          std::fabs(v0.uv.y - v1.uv.y) < 1e-7f &&
                          std::fabs(v0.uv.x - v2.uv.x) < 1e-7f &&
                          std::fabs(v0.uv.y - v2.uv.y) < 1e-7f);
    const bool flat_col = (v0.col == v1.col && v1.col == v2.col);

    int flat_r = 0, flat_g = 0, flat_b = 0, flat_a = 0;
    if (flat_col && flat_uv) {
        const int vr = static_cast<int>(v0.col & 0xFFu);
        const int vg = static_cast<int>((v0.col >> 8) & 0xFFu);
        const int vb = static_cast<int>((v0.col >> 16) & 0xFFu);
        const int va = static_cast<int>((v0.col >> 24) & 0xFFu);
        if (va == 0) return;
        int tr = 255, tg = 255, tb = 255, ta = 255;
        sample_atlas_nearest(atlas, v0.uv.x, v0.uv.y, tr, tg, tb, ta);
        flat_a = (va * ta + 127) / 255;
        if (flat_a == 0) return;
        flat_r = (vr * tr + 127) / 255;
        flat_g = (vg * tg + 127) / 255;
        flat_b = (vb * tb + 127) / 255;
    }

    const float c0r = static_cast<float>(v0.col & 0xFFu);
    const float c0g = static_cast<float>((v0.col >> 8) & 0xFFu);
    const float c0b = static_cast<float>((v0.col >> 16) & 0xFFu);
    const float c0a = static_cast<float>((v0.col >> 24) & 0xFFu);
    const float c1r = static_cast<float>(v1.col & 0xFFu);
    const float c1g = static_cast<float>((v1.col >> 8) & 0xFFu);
    const float c1b = static_cast<float>((v1.col >> 16) & 0xFFu);
    const float c1a = static_cast<float>((v1.col >> 24) & 0xFFu);
    const float c2r = static_cast<float>(v2.col & 0xFFu);
    const float c2g = static_cast<float>((v2.col >> 8) & 0xFFu);
    const float c2b = static_cast<float>((v2.col >> 16) & 0xFFu);
    const float c2a = static_cast<float>((v2.col >> 24) & 0xFFu);

    const float px0 = static_cast<float>(min_x) + 0.5f;
    const float py0 = static_cast<float>(min_y) + 0.5f;
    float row_w0 = dx12 * (py0 - v1.pos.y) - dy12 * (px0 - v1.pos.x);
    float row_w1 = dx20 * (py0 - v2.pos.y) - dy20 * (px0 - v2.pos.x);
    float row_w2 = dx01 * (py0 - v0.pos.y) - dy01 * (px0 - v0.pos.x);

    const int stride = fb.width * 3;
    for (int y = min_y; y <= max_y; ++y) {
        float w0 = row_w0;
        float w1 = row_w1;
        float w2 = row_w2;
        unsigned char* dst = fb.rgb.data() + static_cast<std::size_t>(y) * stride + min_x * 3;
        for (int x = min_x; x <= max_x; ++x) {
            const bool inside =
                (w0 > 0.0f || (w0 == 0.0f && tl12)) &&
                (w1 > 0.0f || (w1 == 0.0f && tl20)) &&
                (w2 > 0.0f || (w2 == 0.0f && tl01));
            if (inside) {
                if (flat_col && flat_uv) {
                    if (flat_a == 255) {
                        dst[0] = static_cast<unsigned char>(flat_r);
                        dst[1] = static_cast<unsigned char>(flat_g);
                        dst[2] = static_cast<unsigned char>(flat_b);
                    } else {
                        const int inv_a = 255 - flat_a;
                        dst[0] = static_cast<unsigned char>((flat_r * flat_a + dst[0] * inv_a + 127) / 255);
                        dst[1] = static_cast<unsigned char>((flat_g * flat_a + dst[1] * inv_a + 127) / 255);
                        dst[2] = static_cast<unsigned char>((flat_b * flat_a + dst[2] * inv_a + 127) / 255);
                    }
                } else {
                    const float b0 = w0 * inv_area;
                    const float b1 = w1 * inv_area;
                    const float b2 = 1.0f - b0 - b1;
                    int vr, vg, vb, va;
                    if (flat_col) {
                        vr = static_cast<int>(c0r);
                        vg = static_cast<int>(c0g);
                        vb = static_cast<int>(c0b);
                        va = static_cast<int>(c0a);
                    } else {
                        vr = static_cast<int>(std::clamp(b0 * c0r + b1 * c1r + b2 * c2r + 0.5f, 0.0f, 255.0f));
                        vg = static_cast<int>(std::clamp(b0 * c0g + b1 * c1g + b2 * c2g + 0.5f, 0.0f, 255.0f));
                        vb = static_cast<int>(std::clamp(b0 * c0b + b1 * c1b + b2 * c2b + 0.5f, 0.0f, 255.0f));
                        va = static_cast<int>(std::clamp(b0 * c0a + b1 * c1a + b2 * c2a + 0.5f, 0.0f, 255.0f));
                    }
                    int tr = 255, tg = 255, tb = 255, ta = 255;
                    if (flat_uv) {
                        sample_atlas_nearest(atlas, v0.uv.x, v0.uv.y, tr, tg, tb, ta);
                    } else {
                        const float u = b0 * v0.uv.x + b1 * v1.uv.x + b2 * v2.uv.x;
                        const float v = b0 * v0.uv.y + b1 * v1.uv.y + b2 * v2.uv.y;
                        sample_atlas_bilinear(atlas, u, v, tr, tg, tb, ta);
                    }
                    const int sa = (va * ta + 127) / 255;
                    if (sa > 0) {
                        const int sr = (vr * tr + 127) / 255;
                        const int sg = (vg * tg + 127) / 255;
                        const int sb = (vb * tb + 127) / 255;
                        if (sa == 255) {
                            dst[0] = static_cast<unsigned char>(sr);
                            dst[1] = static_cast<unsigned char>(sg);
                            dst[2] = static_cast<unsigned char>(sb);
                        } else {
                            const int inv_a = 255 - sa;
                            dst[0] = static_cast<unsigned char>((sr * sa + dst[0] * inv_a + 127) / 255);
                            dst[1] = static_cast<unsigned char>((sg * sa + dst[1] * inv_a + 127) / 255);
                            dst[2] = static_cast<unsigned char>((sb * sa + dst[2] * inv_a + 127) / 255);
                        }
                    }
                }
            }
            w0 -= dy12;
            w1 -= dy20;
            w2 -= dy01;
            dst += 3;
        }
        row_w0 += dx12;
        row_w1 += dx20;
        row_w2 += dx01;
    }
}

void rasterize_band(Framebuffer& fb, const FontAtlasView& atlas, const ImDrawData* dd,
                    const ImVec4& clear_col, bool do_clear, const Affine2D& xform,
                    int band_y0, int band_y1) {
    if (do_clear) fb.clear_band(clear_col, band_y0, band_y1);
    if (!dd || dd->CmdListsCount <= 0) return;
    const ImVec2 clip_off = dd->DisplayPos;

    for (int n = 0; n < dd->CmdListsCount; ++n) {
        const ImDrawList* cmd_list = dd->CmdLists[n];
        const ImDrawVert* vtx_buf = cmd_list->VtxBuffer.Data;
        const ImDrawIdx* idx_buf = cmd_list->IdxBuffer.Data;

        for (int cmd_i = 0; cmd_i < cmd_list->CmdBuffer.Size; ++cmd_i) {
            const ImDrawCmd& pcmd = cmd_list->CmdBuffer[cmd_i];
            if (pcmd.UserCallback != nullptr) continue;

            const ImVec2 c0 = xform.apply(ImVec2(pcmd.ClipRect.x - clip_off.x, pcmd.ClipRect.y - clip_off.y));
            const ImVec2 c1 = xform.apply(ImVec2(pcmd.ClipRect.z - clip_off.x, pcmd.ClipRect.w - clip_off.y));
            const int cx0 = std::max(0, static_cast<int>(std::floor(c0.x)));
            const int cy0 = std::max(band_y0, static_cast<int>(std::floor(c0.y)));
            const int cx1 = std::min(fb.width, static_cast<int>(std::ceil(c1.x)));
            const int cy1 = std::min(band_y1, static_cast<int>(std::ceil(c1.y)));
            if (cx1 <= cx0 || cy1 <= cy0) continue;

            const unsigned int elem_count = pcmd.ElemCount;
            unsigned int i = 0;
            while (i + 2 < elem_count) {
                if (i + 5 < elem_count) {
                    const ImDrawIdx i0 = idx_buf[pcmd.IdxOffset + i + 0];
                    const ImDrawIdx i1 = idx_buf[pcmd.IdxOffset + i + 1];
                    const ImDrawIdx i2 = idx_buf[pcmd.IdxOffset + i + 2];
                    const ImDrawIdx i3 = idx_buf[pcmd.IdxOffset + i + 3];
                    const ImDrawIdx i4 = idx_buf[pcmd.IdxOffset + i + 4];
                    const ImDrawIdx i5 = idx_buf[pcmd.IdxOffset + i + 5];
                    if (i0 == i3 && i2 == i4) {
                        const ImDrawVert& a = vtx_buf[pcmd.VtxOffset + i0];
                        const ImDrawVert& b = vtx_buf[pcmd.VtxOffset + i1];
                        const ImDrawVert& c = vtx_buf[pcmd.VtxOffset + i2];
                        const ImDrawVert& d = vtx_buf[pcmd.VtxOffset + i5];
                        if (a.col == b.col && b.col == c.col && c.col == d.col &&
                            std::fabs(a.pos.y - b.pos.y) < 1e-4f && std::fabs(c.pos.y - d.pos.y) < 1e-4f &&
                            std::fabs(a.pos.x - d.pos.x) < 1e-4f && std::fabs(b.pos.x - c.pos.x) < 1e-4f) {
                            const ImVec2 pa = xform.apply(a.pos);
                            const ImVec2 pc = xform.apply(c.pos);
                            const bool is_flat_uv =
                                (std::fabs(a.uv.x - b.uv.x) < 1e-7f && std::fabs(a.uv.y - b.uv.y) < 1e-7f &&
                                 std::fabs(a.uv.x - c.uv.x) < 1e-7f && std::fabs(a.uv.y - c.uv.y) < 1e-7f &&
                                 std::fabs(a.uv.x - d.uv.x) < 1e-7f && std::fabs(a.uv.y - d.uv.y) < 1e-7f);
                            const float rx0f = std::min(pa.x, pc.x);
                            const float rx1f = std::max(pa.x, pc.x);
                            const float ry0f = std::min(pa.y, pc.y);
                            const float ry1f = std::max(pa.y, pc.y);
                            const int rx0 = std::max(cx0, static_cast<int>(std::ceil(rx0f - 0.5f)));
                            const int rx1 = std::min(cx1, static_cast<int>(std::ceil(rx1f - 0.5f)));
                            const int ry0 = std::max(cy0, static_cast<int>(std::ceil(ry0f - 0.5f)));
                            const int ry1 = std::min(cy1, static_cast<int>(std::ceil(ry1f - 0.5f)));
                            const int vr = static_cast<int>(a.col & 0xFFu);
                            const int vg = static_cast<int>((a.col >> 8) & 0xFFu);
                            const int vb = static_cast<int>((a.col >> 16) & 0xFFu);
                            const int va = static_cast<int>((a.col >> 24) & 0xFFu);
                            if (rx0 < rx1 && ry0 < ry1 && va > 0) {
                                if (is_flat_uv) {
                                    int tr = 255, tg = 255, tb = 255, ta = 255;
                                    sample_atlas_nearest(atlas, a.uv.x, a.uv.y, tr, tg, tb, ta);
                                    const int fa = (va * ta + 127) / 255;
                                    if (fa > 0) {
                                        fill_flat_rect(fb, rx0, ry0, rx1, ry1,
                                                       (vr * tr + 127) / 255,
                                                       (vg * tg + 127) / 255,
                                                       (vb * tb + 127) / 255,
                                                       fa);
                                    }
                                    i += 6;
                                    continue;
                                } else if (pc.x > pa.x + 1e-4f && pc.y > pa.y + 1e-4f &&
                                           std::fabs(a.uv.y - b.uv.y) < 1e-6f &&
                                           std::fabs(a.uv.x - d.uv.x) < 1e-6f) {
                                    const float inv_w = 1.0f / (pc.x - pa.x);
                                    const float inv_h = 1.0f / (pc.y - pa.y);
                                    const float du_dx = (c.uv.x - a.uv.x) * inv_w;
                                    const float dv_dy = (c.uv.y - a.uv.y) * inv_h;
                                    const float u_start = a.uv.x + (static_cast<float>(rx0) + 0.5f - pa.x) * du_dx;
                                    const bool use_nearest = (std::fabs(xform.scale - 1.0f) < 1e-4f);
                                    const int stride = fb.width * 3;
                                    for (int y = ry0; y < ry1; ++y) {
                                        const float v = a.uv.y + (static_cast<float>(y) + 0.5f - pa.y) * dv_dy;
                                        float u = u_start;
                                        unsigned char* dst = fb.rgb.data() + static_cast<std::size_t>(y) * stride + rx0 * 3;
                                        for (int x = rx0; x < rx1; ++x) {
                                            int tr = 255, tg = 255, tb = 255, ta = 0;
                                            if (use_nearest) sample_atlas_nearest(atlas, u, v, tr, tg, tb, ta);
                                            else sample_atlas_bilinear(atlas, u, v, tr, tg, tb, ta);
                                            if (ta > 0) {
                                                const int sa = (va * ta + 127) / 255;
                                                if (sa > 0) {
                                                    const int sr = (vr * tr + 127) / 255;
                                                    const int sg = (vg * tg + 127) / 255;
                                                    const int sb = (vb * tb + 127) / 255;
                                                    if (sa == 255) {
                                                        dst[0] = static_cast<unsigned char>(sr);
                                                        dst[1] = static_cast<unsigned char>(sg);
                                                        dst[2] = static_cast<unsigned char>(sb);
                                                    } else {
                                                        const int inv_a = 255 - sa;
                                                        dst[0] = static_cast<unsigned char>((sr * sa + dst[0] * inv_a + 127) / 255);
                                                        dst[1] = static_cast<unsigned char>((sg * sa + dst[1] * inv_a + 127) / 255);
                                                        dst[2] = static_cast<unsigned char>((sb * sa + dst[2] * inv_a + 127) / 255);
                                                    }
                                                }
                                            }
                                            u += du_dx;
                                            dst += 3;
                                        }
                                    }
                                    i += 6;
                                    continue;
                                }
                            } else {
                                i += 6;
                                continue;
                            }
                        }
                    }
                }

                ImDrawVert v0 = vtx_buf[pcmd.VtxOffset + idx_buf[pcmd.IdxOffset + i + 0]];
                ImDrawVert v1 = vtx_buf[pcmd.VtxOffset + idx_buf[pcmd.IdxOffset + i + 1]];
                ImDrawVert v2 = vtx_buf[pcmd.VtxOffset + idx_buf[pcmd.IdxOffset + i + 2]];
                v0.pos = xform.apply(v0.pos);
                v1.pos = xform.apply(v1.pos);
                v2.pos = xform.apply(v2.pos);
                rasterize_triangle(fb, atlas, v0, v1, v2, cx0, cy0, cx1, cy1);
                i += 3;
            }
        }
    }
}

void rasterize_draw_data_mt(Framebuffer& fb, const FontAtlasView& atlas, const ImDrawData* dd,
                            const ImVec4& clear_col, bool do_clear, const Affine2D& xform,
                            int n_threads) {
    const int threads = std::clamp(n_threads, 1, 8);
    if (threads == 1) {
        rasterize_band(fb, atlas, dd, clear_col, do_clear, xform, 0, fb.height);
        return;
    }
    std::vector<std::thread> pool;
    pool.reserve(static_cast<std::size_t>(threads - 1));
    const int band_h = fb.height / threads;
    for (int t = 0; t < threads - 1; ++t) {
        const int y0 = t * band_h;
        const int y1 = (t + 1) * band_h;
        pool.emplace_back([&, y0, y1]() {
            rasterize_band(fb, atlas, dd, clear_col, do_clear, xform, y0, y1);
        });
    }
    rasterize_band(fb, atlas, dd, clear_col, do_clear, xform, (threads - 1) * band_h, fb.height);
    for (auto& th : pool) th.join();
}

// ==================== 极简克制工程 HUD（1920x1080 原生清晰层，100% 字形覆盖） ====================
struct HudFonts {
    ImFont* hero = nullptr;
    ImFont* title = nullptr;
    ImFont* body = nullptr;
    ImFont* kpi = nullptr;
    ImFont* small = nullptr;
};

HudFonts build_hud_fonts() {
    ImGuiIO& io = ImGui::GetIO();
    io.IniFilename = nullptr;
    io.Fonts->TexDesiredWidth = 4096;

    static ImVector<ImWchar> hud_ranges;
    if (hud_ranges.empty()) {
        static const ImWchar extra[] = {0x00A0, 0x00FF, 0x0391, 0x03C9, 0x2000, 0x27BF, 0};
        ImFontGlyphRangesBuilder b;
        b.AddRanges(io.Fonts->GetGlyphRangesChineseSimplifiedCommon());
        b.AddRanges(extra);
        // 显式收录全部视频字幕/标题/工程汉字（含 轴/渲/剥/离/岩/硬/软/造/价/夸/张/框/拖/齿 等）
        b.AddText("轴渲剥离岩硬软造价夸张框拖齿锯印证异形拐弯黏聚豁陡洼廓棱柱辛普森雅可比整流"
                  "噪信噪比渗流涵洞碳排标靶剖切凹凸包络谓词坍缩粗差松散压实路堑路基廊道纵坡"
                  "横断面纵断面高程等高距格网校核调配运距避障圆弧滑面孔隙水压预警安全置信区间"
                  "补测方差灵敏度地貌阴影透视日光亮色对比度离线矢量网格加州曲线铁路工况算量工作站"
                  "南方风格实测对比参数误差范围表土风化总费汇算填挖零线严丝合缝双精平移抖动隐去"
                  "聚焦畅顺滑卡顿单机运行导出报表图纸宽屏隐藏栏统计局域无需整幅重算加密返工斜弯"
                  "贴合净方切回外推消除相互胜远"
                  "¥°±²³·×ησφ—→、一三上不与个中主了伏优会估位低体例侧倍值假偏元入公关内写准刀"
                  "分刻前剪力升占即原受口同含响四国均坐增多大完定察寻小层山左已常干并底开式强当"
                  "彩得必态成拉持按换接操支放效施旋时更最期束条构果染案次步段求沿法演点然照燥特"
                  "独率环生用界白的盘目直矩确示积稳空立简系红约级细绕维美耗联自至般节荐薄虚裁观"
                  "角解设谱起跨转输边选逐键长际青非顶题验（），：");
        b.BuildRanges(&hud_ranges);
    }

    const char* bold_cands[] = {
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    };
    const char* reg_cands[] = {
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    };
    const char* bold_path = nullptr;
    for (const char* p : bold_cands) if (file_exists(p)) { bold_path = p; break; }
    const char* reg_path = nullptr;
    for (const char* p : reg_cands) if (file_exists(p)) { reg_path = p; break; }

    auto load_f = [&](const char* path, float px) -> ImFont* {
        if (!path) return io.Fonts->AddFontDefault();
        ImFontConfig cfg{};
        cfg.OversampleH = 2;
        cfg.OversampleV = 1;
        cfg.PixelSnapH = true;
        ImFont* f = io.Fonts->AddFontFromFileTTF(path, px, &cfg, hud_ranges.Data);
        return f ? f : io.Fonts->AddFontDefault();
    };

    HudFonts hf{};
    hf.hero = load_f(bold_path, 44.0f);
    hf.kpi = load_f(bold_path, 26.0f);
    hf.title = load_f(bold_path, 23.5f);
    hf.body = load_f(reg_path ? reg_path : bold_path, 19.5f);
    hf.small = load_f(reg_path ? reg_path : bold_path, 17.0f);
    return hf;
}

enum class BarDock {
    BottomLeft = 0,
    BottomRight = 1,
    BottomCenter = 2,
};

struct CaptionBar {
    bool visible = false;
    BarDock dock = BarDock::BottomLeft;
    float alpha = 1.0f;
    std::string step_num;
    std::string main_line;
    std::string sub_line;
    float max_width = 940.0f;
};

struct MinimalSlide {
    float alpha = 0.0f;
    bool is_outro = false;
    std::string title;
    std::string subtitle;
    std::string footnote;
    std::vector<std::pair<std::string, std::string>> items;
};

inline ImU32 mul_alpha(ImU32 col, float a) {
    const unsigned char orig_a = static_cast<unsigned char>((col >> 24) & 0xFFu);
    const unsigned char na = static_cast<unsigned char>(std::clamp(static_cast<float>(orig_a) * a + 0.5f, 0.0f, 255.0f));
    return (col & 0x00FFFFFFu) | (static_cast<ImU32>(na) << 24);
}

void draw_cursor_in_ui(const ImVec2& cursor_pos, float click_pulse, bool dragging) {
    ImDrawList* fg = ImGui::GetForegroundDrawList();
    if (!fg) return;
    if (dragging) {
        fg->AddCircle(cursor_pos, 9.5f, IM_COL32(148, 163, 184, 155), 24, 1.8f);
    } else if (click_pulse > 0.0f && click_pulse < 1.0f) {
        const float radius = 4.0f + click_pulse * 18.0f;
        const unsigned char alpha = static_cast<unsigned char>((1.0f - click_pulse) * 185.0f);
        fg->AddCircle(cursor_pos, radius, IM_COL32(96, 165, 250, alpha), 24, 2.0f);
    }
    const float x = cursor_pos.x;
    const float y = cursor_pos.y;
    const ImVec2 shadow[7] = {
        {x + 1.5f, y + 2.0f}, {x + 1.5f, y + 19.5f}, {x + 5.8f, y + 15.6f},
        {x + 9.2f, y + 22.3f}, {x + 11.9f, y + 21.0f}, {x + 8.6f, y + 14.3f}, {x + 14.1f, y + 14.1f},
    };
    const ImVec2 poly[7] = {
        {x, y}, {x, y + 17.8f}, {x + 4.4f, y + 13.8f},
        {x + 7.8f, y + 20.6f}, {x + 10.5f, y + 19.2f}, {x + 7.2f, y + 12.6f}, {x + 12.7f, y + 12.4f},
    };
    fg->AddConvexPolyFilled(shadow, 7, IM_COL32(0, 0, 0, 75));
    fg->AddConvexPolyFilled(poly, 7, IM_COL32(255, 255, 255, 255));
    fg->AddPolyline(poly, 7, IM_COL32(15, 23, 42, 248), ImDrawFlags_Closed, 1.5f);
}

void draw_hud_pass(const HudFonts& hf, const CaptionBar& bar, const MinimalSlide& slide) {
    ImDrawList* dl = ImGui::GetForegroundDrawList();
    if (!dl) return;

    if (bar.visible && bar.alpha > 0.02f && slide.alpha < 0.85f) {
        const float a = bar.alpha * (1.0f - slide.alpha);
        const float pad_x = 22.0f;
        const float pad_y = 14.0f;
        const float badge_w = bar.step_num.empty() ? 0.0f : 42.0f;
        const float wrap_w = bar.max_width - pad_x * 2.0f - badge_w;

        ImVec2 s1 = hf.title->CalcTextSizeA(23.5f, wrap_w, wrap_w, bar.main_line.c_str());
        ImVec2 s2 = bar.sub_line.empty()
                        ? ImVec2(0, 0)
                        : hf.body->CalcTextSizeA(19.5f, wrap_w, wrap_w, bar.sub_line.c_str());

        const float box_w = std::min(bar.max_width, std::max(s1.x, s2.x) + pad_x * 2.0f + badge_w + 8.0f);
        const float box_h = s1.y + (bar.sub_line.empty() ? 0.0f : (s2.y + 7.0f)) + pad_y * 2.0f;

        float bx0 = 28.0f;
        if (bar.dock == BarDock::BottomRight) bx0 = kOutW - 28.0f - box_w;
        else if (bar.dock == BarDock::BottomCenter) bx0 = (kOutW - box_w) * 0.5f;
        const float by0 = kOutH - 26.0f - box_h;

        const ImVec2 p0(bx0, by0);
        const ImVec2 p1(bx0 + box_w, by0 + box_h);

        dl->AddRectFilled(ImVec2(p0.x + 3, p0.y + 5), ImVec2(p1.x + 3, p1.y + 5),
                          mul_alpha(IM_COL32(0, 0, 0, 96), a), 10.0f);
        dl->AddRectFilled(p0, p1, mul_alpha(IM_COL32(15, 21, 31, 234), a), 10.0f);
        dl->AddRect(p0, p1, mul_alpha(IM_COL32(71, 85, 105, 195), a), 10.0f, 0, 1.2f);

        float tx = p0.x + pad_x;
        if (!bar.step_num.empty()) {
            const float cy = p0.y + pad_y + s1.y * 0.5f;
            dl->AddRectFilled(ImVec2(tx, cy - 13.0f), ImVec2(tx + 32.0f, cy + 13.0f),
                              mul_alpha(IM_COL32(51, 65, 85, 220), a), 5.0f);
            ImVec2 nsz = hf.small->CalcTextSizeA(17.0f, 40.0f, 0.0f, bar.step_num.c_str());
            dl->AddText(hf.small, 17.0f, ImVec2(tx + (32.0f - nsz.x) * 0.5f, cy - nsz.y * 0.5f),
                        mul_alpha(IM_COL32(226, 232, 240, 255), a), bar.step_num.c_str());
            tx += badge_w;
        }
        dl->AddText(hf.title, 23.5f, ImVec2(tx, p0.y + pad_y),
                    mul_alpha(IM_COL32(248, 250, 252, 255), a),
                    bar.main_line.c_str(), nullptr, wrap_w);
        if (!bar.sub_line.empty()) {
            dl->AddText(hf.body, 19.5f, ImVec2(tx, p0.y + pad_y + s1.y + 7.0f),
                        mul_alpha(IM_COL32(203, 213, 225, 255), a),
                        bar.sub_line.c_str(), nullptr, wrap_w);
        }
    }

    if (slide.alpha > 0.01f) {
        const float a = std::clamp(slide.alpha, 0.0f, 1.0f);
        dl->AddRectFilled(ImVec2(0, 0), ImVec2(static_cast<float>(kOutW), static_cast<float>(kOutH)),
                          mul_alpha(IM_COL32(14, 19, 27, 255), a));

        const float cx = kOutW * 0.5f;
        if (!slide.is_outro) {
            float y = 390.0f;
            dl->AddRectFilled(ImVec2(cx - 26.0f, y), ImVec2(cx + 26.0f, y + 3.0f),
                              mul_alpha(IM_COL32(96, 165, 250, 235), a), 2.0f);
            y += 28.0f;
            ImVec2 tz = hf.hero->CalcTextSizeA(44.0f, 1600.0f, 0.0f, slide.title.c_str());
            dl->AddText(hf.hero, 44.0f, ImVec2(cx - tz.x * 0.5f, y),
                        mul_alpha(IM_COL32(248, 250, 252, 255), a), slide.title.c_str());
            y += tz.y + 22.0f;
            ImVec2 sz = hf.title->CalcTextSizeA(23.5f, 1600.0f, 0.0f, slide.subtitle.c_str());
            dl->AddText(hf.title, 23.5f, ImVec2(cx - sz.x * 0.5f, y),
                        mul_alpha(IM_COL32(186, 199, 216, 255), a), slide.subtitle.c_str());
            y += sz.y + 20.0f;
            if (!slide.footnote.empty()) {
                ImVec2 fz = hf.body->CalcTextSizeA(19.5f, 1600.0f, 0.0f, slide.footnote.c_str());
                dl->AddText(hf.body, 19.5f, ImVec2(cx - fz.x * 0.5f, y),
                            mul_alpha(IM_COL32(130, 145, 165, 255), a), slide.footnote.c_str());
            }
        } else {
            float y = 138.0f;
            ImVec2 tz = hf.hero->CalcTextSizeA(38.0f, 1600.0f, 0.0f, slide.title.c_str());
            dl->AddText(hf.hero, 38.0f, ImVec2(cx - tz.x * 0.5f, y),
                        mul_alpha(IM_COL32(248, 250, 252, 255), a), slide.title.c_str());
            y += tz.y + 14.0f;
            ImVec2 sz = hf.body->CalcTextSizeA(19.5f, 1600.0f, 0.0f, slide.subtitle.c_str());
            dl->AddText(hf.body, 19.5f, ImVec2(cx - sz.x * 0.5f, y),
                        mul_alpha(IM_COL32(148, 163, 184, 255), a), slide.subtitle.c_str());
            y += sz.y + 46.0f;

            const int cols = 3;
            const float cw = 500.0f;
            const float ch = 186.0f;
            const float gx = 28.0f;
            const float gy = 26.0f;
            const float x0 = cx - (cols * cw + (cols - 1) * gx) * 0.5f;
            for (std::size_t i = 0; i < slide.items.size() && i < 6; ++i) {
                const int r = static_cast<int>(i) / cols;
                const int c = static_cast<int>(i) % cols;
                const float bx = x0 + c * (cw + gx);
                const float by = y + r * (ch + gy);
                dl->AddRectFilled(ImVec2(bx, by), ImVec2(bx + cw, by + ch),
                                  mul_alpha(IM_COL32(22, 29, 40, 248), a), 10.0f);
                dl->AddRect(ImVec2(bx, by), ImVec2(bx + cw, by + ch),
                            mul_alpha(IM_COL32(51, 65, 85, 210), a), 10.0f, 0, 1.2f);
                dl->AddText(hf.kpi, 26.0f, ImVec2(bx + 26.0f, by + 28.0f),
                            mul_alpha(IM_COL32(241, 245, 249, 255), a),
                            slide.items[i].first.c_str(), nullptr, cw - 52.0f);
                dl->AddText(hf.body, 19.5f, ImVec2(bx + 26.0f, by + 78.0f),
                            mul_alpha(IM_COL32(180, 194, 212, 255), a),
                            slide.items[i].second.c_str(), nullptr, cw - 52.0f);
            }
            if (!slide.footnote.empty()) {
                ImVec2 fz = hf.body->CalcTextSizeA(19.0f, 1600.0f, 0.0f, slide.footnote.c_str());
                dl->AddText(hf.body, 19.0f, ImVec2(cx - fz.x * 0.5f, kOutH - 86.0f),
                            mul_alpha(IM_COL32(130, 145, 165, 255), a), slide.footnote.c_str());
            }
        }
    }
}

struct DemoRecorder {
    tin::ui::CassApp& app;
    ImGuiContext* ui_ctx = nullptr;
    ImGuiContext* hud_ctx = nullptr;
    FontAtlasView ui_atlas{};
    FontAtlasView hud_atlas{};
    HudFonts hud_fonts{};
    Framebuffer fb;
    FILE* pipe = nullptr;
    int threads = 2;
    int frame_idx = 0;

    ImVec2 cursor{800.0f, 450.0f};
    float click_pulse = 1.0f;
    bool visual_dragging = false;
    int move_seq = 0;

    CameraState cam{};
    CaptionBar bar{};
    MinimalSlide slide{};

    DemoRecorder(tin::ui::CassApp& a, ImGuiContext* uctx, ImGuiContext* hctx,
                 const FontAtlasView& uat, const FontAtlasView& hat, const HudFonts& hf,
                 FILE* fp, int n_threads)
        : app(a), ui_ctx(uctx), hud_ctx(hctx), ui_atlas(uat), hud_atlas(hat), hud_fonts(hf),
          fb(kOutW, kOutH), pipe(fp), threads(n_threads) {}

    ImGuiWindow* find_ui_window(const char* substr) {
        ImGui::SetCurrentContext(ui_ctx);
        ImGuiContext* g = ImGui::GetCurrentContext();
        if (!g) return nullptr;
        for (int i = 0; i < g->Windows.Size; ++i) {
            ImGuiWindow* w = g->Windows[i];
            if (w && w->Name && std::strstr(w->Name, substr) != nullptr) return w;
        }
        return nullptr;
    }

    void scroll_ui_child(const char* substr, float target_y, int anim_frames = 16) {
        step_frame();
        step_frame();
        ImGui::SetCurrentContext(ui_ctx);
        ImGuiWindow* w = find_ui_window(substr);
        if (!w) {
            std::cerr << "[warn] child window not found: " << substr << "\n";
            return;
        }
        const float start_y = w->Scroll.y;
        const float max_y = std::max(0.0f, w->ScrollMax.y);
        const float clamped = std::clamp(target_y, 0.0f, max_y);
        std::cout << "[scroll] " << w->Name << " max=" << max_y
                  << " " << start_y << " -> " << clamped << "\n";
        if (anim_frames <= 1 || std::fabs(clamped - start_y) < 1.0f) {
            w->Scroll.y = clamped;
            step_frame();
            return;
        }
        for (int i = 1; i <= anim_frames; ++i) {
            const float s = min_jerk(static_cast<float>(i) / static_cast<float>(anim_frames));
            if (ImGuiWindow* cur = find_ui_window(substr)) {
                const float cur_max = std::max(0.0f, cur->ScrollMax.y);
                cur->Scroll.y = std::clamp(start_y + (clamped - start_y) * s, 0.0f, cur_max);
            }
            step_frame();
        }
    }

    void write_current_fb() {
        if (!pipe) return;
        const std::size_t expected = fb.rgb.size();
        if (std::fwrite(fb.rgb.data(), 1, expected, pipe) != expected) {
            std::cerr << "Failed writing frame " << frame_idx << " to ffmpeg pipe\n";
            std::exit(2);
        }
    }

    void step_frame(float wheel = 0.0f, bool mouse_down = false, bool right_down = false) {
        const Affine2D cam_xform = cam.to_affine();
        const bool dark = tin::ui::is_dark_theme();

        ImGui::SetCurrentContext(ui_ctx);
        {
            ImGuiIO& io = ImGui::GetIO();
            io.DisplaySize = ImVec2(static_cast<float>(kUiW), static_cast<float>(kUiH));
            io.DisplayFramebufferScale = ImVec2(1.0f, 1.0f);
            io.DeltaTime = 1.0f / static_cast<float>(kFps);
            io.AddMousePosEvent(cursor.x, cursor.y);
            io.AddMouseButtonEvent(0, mouse_down);
            io.AddMouseButtonEvent(1, right_down);
            if (std::fabs(wheel) > 1e-6f) io.AddMouseWheelEvent(0.0f, wheel);

            ImGui::NewFrame();
            app.render();
            if (slide.alpha < 0.85f) {
                draw_cursor_in_ui(cursor, click_pulse, visual_dragging || mouse_down);
            }
            ImGui::Render();

            if (pipe && slide.alpha < 0.995f) {
                const auto& pal = tin::ui::theme_palette(dark);
                rasterize_draw_data_mt(fb, ui_atlas, ImGui::GetDrawData(), pal.window_bg, true, cam_xform, threads);
            }
        }

        if (pipe) {
            ImGui::SetCurrentContext(hud_ctx);
            ImGuiIO& hio = ImGui::GetIO();
            hio.DisplaySize = ImVec2(static_cast<float>(kOutW), static_cast<float>(kOutH));
            hio.DisplayFramebufferScale = ImVec2(1.0f, 1.0f);
            hio.DeltaTime = 1.0f / static_cast<float>(kFps);

            ImGui::NewFrame();
            draw_hud_pass(hud_fonts, bar, slide);
            ImGui::Render();

            const Affine2D id_xform{1.0f, 0.0f, 0.0f};
            const bool need_clear = (slide.alpha >= 0.995f);
            rasterize_draw_data_mt(fb, hud_atlas, ImGui::GetDrawData(),
                                   ImVec4(0.055f, 0.075f, 0.106f, 1.0f), need_clear, id_xform, threads);
            write_current_fb();
        }

        ImGui::SetCurrentContext(ui_ctx);

        if (click_pulse < 1.0f) click_pulse = std::min(1.0f, click_pulse + 0.085f);
        ++frame_idx;
        if (pipe && (frame_idx % 120 == 0)) {
            std::cout << "[progress] frame=" << frame_idx
                      << " (" << std::fixed << std::setprecision(1)
                      << (static_cast<double>(frame_idx) / kFps) << "s)" << std::endl;
        }
    }

    void hold_calm(int frames) {
        if (frames <= 0) return;
        int remain = frames;
        int warmup = 2;
        while (remain > 0 && (warmup > 0 || click_pulse < 1.0f)) {
            step_frame();
            --remain;
            if (warmup > 0) --warmup;
        }
        while (remain > 0) {
            write_current_fb();
            ++frame_idx;
            --remain;
            if (pipe && (frame_idx % 120 == 0)) {
                std::cout << "[progress] frame=" << frame_idx
                          << " (" << std::fixed << std::setprecision(1)
                          << (static_cast<double>(frame_idx) / kFps) << "s)" << std::endl;
            }
        }
    }

    void animate_camera(float target_cx, float target_cy, float target_zoom, int frames = 22) {
        const CameraState start = cam;
        for (int i = 1; i <= frames; ++i) {
            const float s = min_jerk(static_cast<float>(i) / static_cast<float>(frames));
            cam.cx = start.cx + (target_cx - start.cx) * s;
            cam.cy = start.cy + (target_cy - start.cy) * s;
            cam.zoom = start.zoom + (target_zoom - start.zoom) * s;
            step_frame();
        }
        cam.cx = target_cx;
        cam.cy = target_cy;
        cam.zoom = target_zoom;
    }

    void reset_camera(int frames = 18) {
        animate_camera(kUiW * 0.5f, kUiH * 0.5f, 1.0f, frames);
    }

    void glide_to(const ImVec2& target, int override_frames = 0, bool mouse_down = false, float curve_hint = 0.0f) {
        const ImVec2 p0 = cursor;
        const float dx = target.x - p0.x;
        const float dy = target.y - p0.y;
        const float dist = std::hypot(dx, dy);
        if (dist < 1.5f) {
            cursor = target;
            step_frame(0.0f, mouse_down);
            return;
        }
        int frames = override_frames;
        if (frames <= 0) {
            frames = static_cast<int>(std::round(10.0f + 7.5f * std::log2(1.0f + dist / 55.0f)));
            frames = std::clamp(frames, 12, 30);
        }
        const float nx = -dy / dist;
        const float ny = dx / dist;
        const int seq = move_seq++;
        const float sign = (curve_hint != 0.0f)
                               ? curve_hint
                               : (((seq & 1) == 0 ? 1.0f : -1.0f) * (0.07f + 0.03f * std::sin(static_cast<float>(seq) * 1.7f)));
        const float bow = std::clamp(dist * sign, -60.0f, 60.0f);

        const ImVec2 p1(p0.x + dx * 0.30f + nx * bow * 0.95f,
                        p0.y + dy * 0.30f + ny * bow * 0.95f);
        const ImVec2 p2(p0.x + dx * 0.74f + nx * bow * 0.45f,
                        p0.y + dy * 0.74f + ny * bow * 0.45f);

        for (int i = 1; i <= frames; ++i) {
            const float s = min_jerk(static_cast<float>(i) / static_cast<float>(frames));
            cursor = cubic_bezier(p0, p1, p2, target, s);
            step_frame(0.0f, mouse_down);
        }
        cursor = target;
    }

    void real_click(const ImVec2& target, int hover_dwell = 5, int after_hold = 5) {
        glide_to(target);
        for (int i = 0; i < hover_dwell; ++i) step_frame(0.0f, false);
        click_pulse = 0.01f;
        for (int i = 0; i < 3; ++i) step_frame(0.0f, true);
        step_frame(0.0f, false);
        if (after_hold > 0) hold_calm(after_hold);
    }

    void real_drag(const ImVec2& from, const ImVec2& to, int drag_frames = 28) {
        glide_to(from);
        for (int i = 0; i < 4; ++i) step_frame(0.0f, false);
        click_pulse = 0.01f;
        step_frame(0.0f, true);
        step_frame(0.0f, true);
        glide_to(to, drag_frames, true, 0.04f);
        step_frame(0.0f, true);
        step_frame(0.0f, false);
    }
};

} // namespace

int main(int argc, char** argv) {
    std::cout << std::unitbuf;
    if (argc < 3) {
        std::cerr << "Usage: " << argv[0] << " <cajon_pass_case1b.tinproj.json> <output.mp4>\n";
        return 2;
    }
    const std::string input_proj = argv[1];
    const std::string output_mp4 = argv[2];
    if (!std::filesystem::exists(input_proj)) {
        std::cerr << "Input project not found: " << input_proj << "\n";
        return 1;
    }

    IMGUI_CHECKVERSION();

    ImGuiContext* ui_ctx = ImGui::CreateContext();
    ImGui::SetCurrentContext(ui_ctx);
    ImGuiIO& uio = ImGui::GetIO();
    uio.IniFilename = nullptr;
    uio.DisplaySize = ImVec2(static_cast<float>(kUiW), static_cast<float>(kUiH));
    uio.DisplayFramebufferScale = ImVec2(1.0f, 1.0f);
    uio.BackendFlags |= ImGuiBackendFlags_RendererHasVtxOffset;

    tin::ui::ThemeFonts ui_fonts = tin::ui::setup_imgui_fonts_and_style(1.0f, 1.6f);
    unsigned char* ui_tex = nullptr;
    int ui_tw = 0, ui_th = 0;
    uio.Fonts->GetTexDataAsRGBA32(&ui_tex, &ui_tw, &ui_th);
    if (!ui_tex || ui_tw <= 0 || ui_th <= 0) {
        std::cerr << "Failed to build UI font atlas\n";
        return 1;
    }
    uio.Fonts->SetTexID(static_cast<ImTextureID>(1));
    FontAtlasView ui_atlas{ui_tex, ui_tw, ui_th};

    ImGuiContext* hud_ctx = ImGui::CreateContext();
    ImGui::SetCurrentContext(hud_ctx);
    ImGuiIO& hio = ImGui::GetIO();
    hio.IniFilename = nullptr;
    hio.DisplaySize = ImVec2(static_cast<float>(kOutW), static_cast<float>(kOutH));
    hio.DisplayFramebufferScale = ImVec2(1.0f, 1.0f);
    hio.BackendFlags |= ImGuiBackendFlags_RendererHasVtxOffset;

    HudFonts hud_fonts = build_hud_fonts();
    unsigned char* hud_tex = nullptr;
    int hud_tw = 0, hud_th = 0;
    hio.Fonts->GetTexDataAsRGBA32(&hud_tex, &hud_tw, &hud_th);
    if (!hud_tex || hud_tw <= 0 || hud_th <= 0) {
        std::cerr << "Failed to build HUD font atlas\n";
        return 1;
    }
    hio.Fonts->SetTexID(static_cast<ImTextureID>(2));
    FontAtlasView hud_atlas{hud_tex, hud_tw, hud_th};

    ImGui::SetCurrentContext(ui_ctx);

    const std::string ff_cmd =
        "ffmpeg -y -loglevel warning "
        "-f rawvideo -pix_fmt rgb24 -s " + std::to_string(kOutW) + "x" + std::to_string(kOutH) +
        " -r " + std::to_string(kFps) + " -i - "
        "-c:v libx264 -preset medium -crf 17 -pix_fmt yuv420p -movflags +faststart "
        "\"" + output_mp4 + "\"";
    FILE* ff_pipe = popen(ff_cmd.c_str(), "w");
    if (!ff_pipe) {
        std::cerr << "Failed to spawn ffmpeg\n";
        return 1;
    }

    const int n_threads = std::clamp<int>(static_cast<int>(std::thread::hardware_concurrency()), 2, 6);
    std::cout << "[render] v4.2 " << kOutW << "x" << kOutH << " @" << kFps
              << "fps | UI " << kUiW << "x" << kUiH << " | threads=" << n_threads << "\n";

    tin::ui::CassApp app(nullptr, ui_fonts);
    DemoRecorder rec(app, ui_ctx, hud_ctx, ui_atlas, hud_atlas, hud_fonts, ff_pipe, n_threads);

    auto world_to_screen = [&](double wx, double wy) -> ImVec2 {
        return app.canvas().world_to_screen_pos(wx, wy);
    };
    auto canvas_pt = [&](float fx, float fy) -> ImVec2 {
        ImVec2 o = app.canvas().last_view_origin();
        ImVec2 s = app.canvas().last_view_size();
        if (s.x > 100.0f && s.y > 100.0f) return ImVec2(o.x + s.x * fx, o.y + s.y * fy);
        return ImVec2(200.0f + 960.0f * fx, 140.0f + 560.0f * fy);
    };
    auto isolate_clean_layers = [&](bool show_grid, bool show_sections, bool show_haul, bool show_recs) {
        auto& L = app.canvas().layers;
        L.cut_fill = true;
        L.tin = true;
        L.zero_contour = true;
        L.contours = true;
        L.boundary = true;
        L.points = true;
        L.point_labels = false;
        L.grid = show_grid;
        L.sections = show_sections;
        L.profile = show_sections;
        L.haul = show_haul;
        L.slope = false;
        L.anomalies = false;
        L.survey_recs = show_recs;
        L.stepped = false;
        L.runoff = false;
        L.trench = false;
        L.stockpile = false;
        L.viewshed = false;
        L.flood = false;
    };

    if (!app.load_project_from_path(input_proj)) {
        std::cerr << "Failed to load Cajon Pass project: " << input_proj << "\n";
        pclose(ff_pipe);
        return 1;
    }
    isolate_clean_layers(false, false, false, false);
    app.set_inspector_tab(0);
    app.zoom_extents();

    FILE* saved_pipe = rec.pipe;
    rec.pipe = nullptr;
    rec.step_frame();
    rec.step_frame();
    rec.step_frame();
    rec.pipe = saved_pipe;
    rec.frame_idx = 0;

    // ==================== 幕 0（0 - 2.6s）：极简工程片头 ====================
    rec.slide.is_outro = false;
    rec.slide.title = "TIN 土方算量工作站";
    rec.slide.subtitle = "C++20  ·  南方 CASS 操作风格  ·  美国 Cajon Pass 弯曲铁路实测演示";
    rec.slide.footnote = "USGS 3DEP 1m LiDAR  ·  1,293 实测点  ·  272 顶点凹边界  ·  双期设计纵坡对比";
    rec.slide.alpha = 1.0f;
    rec.hold_calm(56);
    for (int i = 1; i <= 18; ++i) {
        rec.slide.alpha = 1.0f - min_jerk(static_cast<float>(i) / 18.0f);
        rec.step_frame();
    }
    rec.slide.alpha = 0.0f;

    // ==================== 幕 1（2.6 - 16.5s）：弯曲红线对照 + 核心参数实调 + 弯道居中 2x 特写 ====================
    double bnd_area = app.result()->computed_area;
    double bnd_cut = app.result()->total_cut;
    double bnd_fill = app.result()->total_fill;
    double bnd_ms = app.result()->elapsed_ms;
    int bnd_tris = app.result()->triangle_count;

    // 1A: 外接矩形边界对照
    app.generate_rect_boundary(0.0);
    app.run_calculation();
    app.zoom_extents();
    const double rect_area = app.result()->computed_area;
    const double area_over_pct = (bnd_area > 1e-6) ? ((rect_area - bnd_area) / bnd_area * 100.0) : 0.0;

    rec.bar = CaptionBar{};
    rec.bar.visible = true;
    rec.bar.dock = BarDock::BottomLeft;
    rec.bar.step_num = "01";
    rec.bar.main_line = "外接矩形边界对照：弯道外侧会误包非施工山体";
    rec.bar.sub_line = "4 顶点外接矩形面积 " + fmt_num(rect_area, 0) + " m²（比实际红线多算 +" +
                       fmt_num(area_over_pct, 1) + "%）";
    rec.cursor = canvas_pt(0.20f, 0.28f);
    rec.hold_calm(56);

    // 恢复 272 顶点弯曲凹红线 + 配置核心参数
    app.undo();
    app.enable_contours(true, 0.50);
    app.enable_grid_check(true, 15.0);
    app.set_soil_factors(1.25, 1.05);
    app.run_calculation();
    isolate_clean_layers(true, false, false, false);
    app.zoom_extents();

    bnd_area = app.result()->computed_area;
    bnd_cut = app.result()->total_cut;
    bnd_fill = app.result()->total_fill;
    bnd_ms = app.result()->elapsed_ms;
    bnd_tris = app.result()->triangle_count;

    rec.bar.main_line = "切回 272 顶点弯曲红线 · 按边界裁切并配置算量参数";
    rec.bar.sub_line = "精确裁剪面积 " + fmt_num(bnd_area, 1) + " m²（" + std::to_string(bnd_tris) +
                       " 个三角面，耗时 " + fmt_num(bnd_ms, 2) + " ms）  |  Ks=1.25  Ks'=1.05  等高距 0.50 m";
    rec.hold_calm(38);

    // 1B: 镜头推近右侧「参数」面板（1.68x），实调方格网步长 15m -> 10m
    rec.animate_camera(1158.0f, 315.0f, 1.68f, 22);
    rec.glide_to(ImVec2(1330.0f, 435.0f), 14);
    rec.hold_calm(20);

    rec.click_pulse = 0.01f;
    app.enable_grid_check(true, 10.0);
    app.run_calculation();
    rec.bar.main_line = "实调方格网校核步长：15.0 m -> 10.0 m 实时重算";
    rec.bar.sub_line = "细长斜弯廊道上粗方格网受锯齿边界影响大，约束 TIN 沿红线一刀切更贴合实测";
    rec.glide_to(ImVec2(1380.0f, 496.0f), 14);
    rec.click_pulse = 0.01f;
    rec.hold_calm(44);

    // 演示完方格网参数后关闭粗方格网，使「汇总」与「白底出图」页面纯净无 93% 锯齿干扰！
    app.enable_grid_check(false, 10.0);
    app.run_calculation();
    isolate_clean_layers(false, false, false, false);
    app.set_inspector_tab(2);
    rec.step_frame();
    rec.step_frame();

    // 1C: 2.0x 居中推近弯道中段特写（铁路斜贯画面正中！）
    ImVec2 bend_mid = world_to_screen(459815.0, 3799360.0);
    int mixed_id = app.first_mixed_triangle_id();
    if (mixed_id >= 0) app.set_selected_triangle(mixed_id);

    rec.bar.dock = BarDock::BottomLeft;
    rec.bar.main_line = "2× 弯道特写：7 位大地坐标无偏移，零填挖线与等高线严丝合缝";
    rec.bar.sub_line = "挖方 " + fmt_num(bnd_cut, 1) + " m³  |  填方 " + fmt_num(bnd_fill, 1) +
                       " m³  |  净方 " + fmt_num(app.result()->net_volume, 1) + " m³（0.50 m 等高距）";
    rec.animate_camera(bend_mid.x, bend_mid.y, 1.95f, 22);
    rec.glide_to(ImVec2(bend_mid.x - 125.0f, bend_mid.y + 65.0f), 14);
    rec.hold_calm(60);

    app.set_selected_triangle(-1);

    // ==================== 幕 2（16.5 - 28.0s）：收起左栏宽屏 + 框选秒算 + 纵横断面棱柱体 ====================
    rec.reset_camera(18);
    rec.bar.dock = BarDock::BottomLeft;
    rec.bar.step_num = "02";
    rec.bar.main_line = "隐藏左侧流程栏切换宽屏 · 弯道拖框实时统计局域方量";
    rec.bar.sub_line = "左键拉框即刻汇总框内面积与挖填，无需重算整幅三角网";

    rec.glide_to(ImVec2(1135.0f, 38.0f), 16);
    rec.click_pulse = 0.01f;
    for (int i = 0; i < 4; ++i) rec.step_frame();
    app.set_screen_menu_visible(false);
    app.zoom_extents();
    for (int i = 0; i < 4; ++i) rec.step_frame();

    // 2A: 框选查询 + 1.8x 推近看清悬浮方量框
    app.set_tool_mode(tin::ui::CadToolMode::BoxQuery);
    rec.step_frame();
    ImVec2 bx0 = world_to_screen(459750.0, 3799420.0);
    ImVec2 bx1 = world_to_screen(459885.0, 3799282.0);
    rec.real_drag(bx0, bx1, 26);
    if (app.canvas().box_query_result) {
        const auto& bq = *app.canvas().box_query_result;
        rec.bar.sub_line = "框选范围：面积 " + fmt_num(bq.area, 1) + " m²  |  挖 " +
                           fmt_num(bq.cut_volume, 1) + " m³  |  填 " + fmt_num(bq.fill_volume, 1) + " m³";
    }
    rec.animate_camera((bx0.x + bx1.x) * 0.5f + 55.0f, (bx0.y + bx1.y) * 0.5f, 1.78f, 20);
    rec.hold_calm(48);

    // 2B: 清框 -> 沿铁路中线拾取 A -> A' 纵断面（341.8m）-> 横断面参数 30m -> 20m / 45° / 棱柱体
    app.canvas().clear_queries();
    rec.reset_camera(16);
    app.set_tool_mode(tin::ui::CadToolMode::PickProfile);
    rec.step_frame();
    ImVec2 rail_nw = world_to_screen(459642.0, 3799510.0);
    ImVec2 rail_se = world_to_screen(459978.0, 3799192.0);
    rec.real_click(rail_nw, 4, 5);
    rec.real_click(rail_se, 4, 5);
    app.set_tool_mode(tin::ui::CadToolMode::Select);
    isolate_clean_layers(false, true, false, false);

    app.set_section_prismoidal(false);
    app.run_sections_action(30.0, 45.0);
    app.set_inspector_tab(3);
    rec.step_frame();
    rec.step_frame();

    rec.bar.main_line = "沿铁路中线切纵断面 · 调节横断面间距与辛普森棱柱体公式";
    rec.bar.sub_line = "当前：间距 30.0 m | 方位角 45° | 平均断面法  ->  升级 20.0 m 棱柱体校核";
    rec.animate_camera(1152.0f, 385.0f, 1.64f, 20);
    rec.hold_calm(32);

    rec.glide_to(ImVec2(1310.0f, 244.0f), 14);
    rec.click_pulse = 0.01f;
    app.set_section_prismoidal(true);
    app.run_sections_action(20.0, 45.0);
    double sec_diff_pct = 0.0;
    if (app.result() && app.result()->sections) {
        const auto& sec = *app.result()->sections;
        sec_diff_pct = (std::fabs(app.result()->total_cut) > 1e-6)
            ? ((sec.total_cut - app.result()->total_cut) / app.result()->total_cut * 100.0) : 0.0;
        rec.bar.main_line = "已切换 20.0 m 辛普森棱柱体公式 · 与约束 TIN 相互印证";
        rec.bar.sub_line = std::to_string(sec.stations.size()) + " 条横断面：挖 " +
                           fmt_num(sec.total_cut, 1) + " / 填 " + fmt_num(sec.total_fill, 1) +
                           " m³（与 TIN 挖方偏差 " + (sec_diff_pct >= 0 ? "+" : "") +
                           fmt_num(sec_diff_pct, 1) + "%）";
        std::cout << "[ACT2] Sections=" << sec.stations.size() << " diff=" << sec_diff_pct << "%\n";
    }
    rec.hold_calm(56);

    // ==================== 幕 3（28.0 - 41.5s）：σm/L 参数与薄层零线整流表同框联动 + 8 个优先补测点 ====================
    isolate_clean_layers(false, false, false, true);
    app.set_inspector_tab(6); // 方案优化页
    app.set_measure_sigma(0.030);
    app.set_corr_length(0.0);
    app.set_recommend_count(8);
    app.run_uncertainty_action();

    const double jci_a = app.jacobian_report() ? app.jacobian_report()->net_ci95_m3 : 0.0;
    const double eta_a = app.jacobian_report() ? app.jacobian_report()->thin_layer_eta : 0.0;
    const double rect_a = app.jacobian_report() ? app.jacobian_report()->analytical_false_fill_m3 : 0.0;

    // 精调滚动到 315px：上方显示 σm / L / 推荐点数，下方同框显示 95%区间与薄层零线整流判别表！
    rec.scroll_ui_child("##tab_ai_scroll", 315.0f, 16);

    rec.bar.dock = BarDock::BottomLeft;
    rec.bar.step_num = "03";
    rec.bar.main_line = "薄层误差与补测推荐：按测量误差 σm 与空间相关长度 L 估算";
    rec.bar.sub_line = "参数 [1]：σm=0.030 m  L=0.0 m（独立点）  ->  95% 区间 ±" + fmt_num(jci_a, 1) +
                       " m³，信噪比 η=" + fmt_num(eta_a, 1);
    rec.animate_camera(1155.0f, 385.0f, 1.66f, 18);
    rec.glide_to(ImVec2(1335.0f, 226.0f), 14);
    rec.hold_calm(42);

    // 调参 [2]：空间相关长度 L: 0.0 m -> 15.0 m
    rec.glide_to(ImVec2(1335.0f, 256.0f), 12);
    rec.click_pulse = 0.01f;
    app.set_measure_sigma(0.030);
    app.set_corr_length(15.0);
    app.run_uncertainty_action();
    const double jci_b = app.jacobian_report() ? app.jacobian_report()->net_ci95_m3 : 0.0;
    const double rect_b = app.jacobian_report() ? app.jacobian_report()->analytical_false_fill_m3 : 0.0;
    rec.bar.sub_line = "调参 [2]：相关长度 L 调至 15.0 m  ->  95% 区间 ±" + fmt_num(jci_a, 1) +
                       " -> ±" + fmt_num(jci_b, 1) + " m³，虚假填方 +" + fmt_num(rect_b, 1) + " m³";
    rec.hold_calm(46);

    // 调参 [3]：测量中误差 σm: 0.030 m -> 0.050 m
    rec.glide_to(ImVec2(1335.0f, 226.0f), 12);
    rec.click_pulse = 0.01f;
    app.set_measure_sigma(0.050);
    app.set_corr_length(15.0);
    app.run_uncertainty_action();
    const double jci_c = app.jacobian_report() ? app.jacobian_report()->net_ci95_m3 : 0.0;
    const double eta_c = app.jacobian_report() ? app.jacobian_report()->thin_layer_eta : 0.0;
    const double rect_c = app.jacobian_report() ? app.jacobian_report()->analytical_false_fill_m3 : 0.0;
    rec.bar.sub_line = "调参 [3]：σm 放宽至 0.050 m  ->  95% 区间增至 ±" + fmt_num(jci_c, 1) +
                       " m³，信噪比 η=" + fmt_num(eta_c, 1) + "，虚假填方 +" + fmt_num(rect_c, 1) + " m³";
    rec.hold_calm(46);

    // 复归标准 RTK 参数 (0.030m, 12.0m)，居中推近弯道查看 8 个优先补测点位
    app.set_measure_sigma(0.030);
    app.set_corr_length(12.0);
    app.run_uncertainty_action();
    const double jci_std = app.jacobian_report() ? app.jacobian_report()->net_ci95_m3 : 0.0;
    std::cout << "[ACT3] Unc A=" << jci_a << " B=" << jci_b << " C=" << jci_c
              << " std=" << jci_std << " rect_a=" << rect_a << "\n";

    rec.bar.dock = BarDock::BottomLeft;
    rec.bar.main_line = "图面自动标出最值得加密的 8 个补测点位，不必全区返工";
    rec.bar.sub_line = "标准工况（σm=0.030 m，L=12.0 m）：95% 误差区间 ±" + fmt_num(jci_std, 1) + " m³";
    ImVec2 rec_mid = world_to_screen(459825.0, 3799350.0);
    rec.animate_camera(rec_mid.x + 15.0f, rec_mid.y + 5.0f, 1.65f, 20);
    rec.glide_to(ImVec2(rec_mid.x - 160.0f, rec_mid.y + 85.0f), 14);
    rec.hold_calm(54);

    // ==================== 幕 4（41.5 - 57.5s）：分镜隔离 — 调配算费 -> 岩土分层开挖造价 -> Bishop 边坡 ====================
    // 4A: 土方调配优化（不调用直弦 run_corridor_action，保持弯曲铁路纯净！）
    rec.reset_camera(18);
    isolate_clean_layers(false, false, true, false);
    app.set_haul_grid(4, 3);
    app.compute_haul_action();
    app.run_carbon_action();
    app.set_inspector_tab(5); // 专题页
    rec.step_frame();
    rec.step_frame();
    rec.scroll_ui_child("##tab_eng_scroll", 130.0f, 12);

    const double haul_cross = app.haul_result() ? app.haul_result()->cross_zone_hauled : 0.0;
    const double haul_dist = app.haul_result() ? app.haul_result()->avg_haul_distance : 0.0;
    const double haul_cost = app.haul_result() ? app.haul_result()->estimated_cost : 0.0;
    const double co2_t = app.carbon_result() ? app.carbon_result()->total_co2e_ton : 0.0;

    rec.bar.dock = BarDock::BottomLeft;
    rec.bar.step_num = "04";
    rec.bar.main_line = "土方调配与费用测算：4×3 分区自动寻优最低运距方案";
    rec.bar.sub_line = "跨区调配 " + fmt_num(haul_cross, 1) + " m³  |  平均运距 " + fmt_num(haul_dist, 1) +
                       " m  |  估算调配费用 ¥" + fmt_num(haul_cost, 0);
    rec.glide_to(canvas_pt(0.20f, 0.28f), 14);
    rec.hold_calm(62);

    // 4B: 岩土分层开挖造价测算（按 表土14 / 一般土20 / 软岩48 / 硬岩92 元/m³ 实时汇总挖方费用！）
    isolate_clean_layers(false, false, false, false);
    rec.scroll_ui_child("##tab_eng_scroll", 575.0f, 14);
    rec.bar.main_line = "土方开挖造价测算：按岩土分层单价实时汇总自然方、松散方与总费";
    rec.bar.sub_line = "参数：表土剥离 14  |  一般土方 20  |  强风化软岩 48  |  中风化硬岩 92 元/m³";
    rec.animate_camera(1155.0f, 355.0f, 1.70f, 18);
    rec.glide_to(ImVec2(1380.0f, 310.0f), 14);
    rec.click_pulse = 0.01f;
    app.run_geo_strata_action();
    double geo_cost = 0.0;
    if (app.geo_strata_result()) {
        geo_cost = app.geo_strata_result()->total_cost;
        rec.bar.sub_line = "测算完成：挖方 " + fmt_num(app.geo_strata_result()->total_cut_m3, 1) +
                           " m³，岩土分层开挖总造价 ¥" + fmt_num(geo_cost, 0) + "（含四色分层占比彩条）";
        std::cout << "[ACT4B] GeoStrata cut=" << app.geo_strata_result()->total_cut_m3
                  << " cost=" << geo_cost << "\n";
    }
    rec.hold_calm(56);

    // 4C: Bishop 边坡稳定参数 + 圆弧滑面同框实操（向上面已展开造价，精准滚至 845px！）
    tin::BishopSlopeParams bp{};
    bp.height_m = 8.0;
    bp.slope_ratio = 1.25;
    bp.cohesion_kpa = 18.0;
    bp.friction_deg = 24.0;
    bp.unit_weight_kn_m3 = 19.5;
    bp.pore_pressure_ru = 0.00;
    app.set_bishop_params(bp);
    app.run_bishop_stability_action();
    const double fs_dry = app.bishop_result() ? app.bishop_result()->fs_min : 0.0;

    rec.scroll_ui_child("##tab_eng_scroll", 845.0f, 14);
    rec.bar.main_line = "边坡稳定验算（Bishop 简化法）：参数输入与圆弧滑面实时联动";
    rec.bar.sub_line = "干燥工况：H=8.0 m  坡率 1:1.25  c=18 kPa  φ=24°  ru=0.00  ->  Fs = " + fmt_num(fs_dry, 3);
    rec.glide_to(ImVec2(1330.0f, 332.0f), 12);
    rec.hold_calm(46);

    rec.click_pulse = 0.01f;
    bp.pore_pressure_ru = 0.30;
    app.set_bishop_params(bp);
    app.run_bishop_stability_action();
    const double fs_wet = app.bishop_result() ? app.bishop_result()->fs_min : 0.0;
    std::cout << "[ACT4C] Bishop dry=" << fs_dry << " wet=" << fs_wet << " CO2=" << co2_t << "\n";

    rec.bar.main_line = "调高孔隙水压力 ru：0.00 -> 0.30，滑面与安全系数即时重算";
    rec.bar.sub_line = "最小安全系数 Fs：" + fmt_num(fs_dry, 3) + " -> " + fmt_num(fs_wet, 3) +
                       "（同步核算碳排放 " + fmt_num(co2_t, 1) + " tCO2e）";
    rec.hold_calm(58);

    // ==================== 幕 5（57.5 - 68.5s）：宽屏 3D 全程横向霸屏 + Z 夸张 & X 轴动态剖切 ====================
    rec.reset_camera(16);
    rec.glide_to(ImVec2(1018.0f, 38.0f), 14);
    rec.click_pulse = 0.01f;
    for (int i = 0; i < 4; ++i) rec.step_frame();

    app.set_3d_view(true);
    app.set_3d_color_mode(tin::ui::ColorMode3D::CutFill);
    auto& v3d = app.viewport_3d();
    v3d.reset_isometric();
    v3d.fit_long_axis(382.0, 371.0);
    // 从第一帧就锁定黄金横向视角 yaw=+18°（不再出现竖直视角！）
    v3d.yaw_deg = 18.0f;
    v3d.pitch_deg = 31.0f;
    v3d.z_exaggeration = 2.0f;
    v3d.zoom = 1.65f;
    v3d.show_design_plane = true;
    v3d.show_wireframe = true;
    v3d.clip_enabled = false;
    v3d.flood_enabled = false;

    rec.bar.dock = BarDock::BottomCenter;
    rec.bar.step_num = "05";
    rec.bar.main_line = "三维地形视口：红挖青填与设计面环绕，Z 轴高程夸张 2× -> 5×";
    rec.bar.sub_line = "大坐标双精度平移渲染无抖动，直接观察曲线铁路路基起伏形态";
    rec.animate_camera(592.0f, 430.0f, 1.32f, 20);

    // 5A: CutFill + Z 夸张 2.0x -> 5.0x（yaw: +18° -> +44°，全程横向大宽屏！）
    rec.glide_to(ImVec2(900.0f, 620.0f), 10);
    rec.visual_dragging = true;
    for (int i = 0; i < 74; ++i) {
        const float t = static_cast<float>(i) / 73.0f;
        const float s = min_jerk(t);
        v3d.yaw_deg = 18.0f + 26.0f * s;
        v3d.pitch_deg = 31.0f + 5.0f * std::sin(t * kPi);
        v3d.z_exaggeration = 2.0f + 3.0f * s;
        rec.cursor = ImVec2(900.0f - 85.0f * s, 620.0f - 14.0f * std::sin(t * kPi));
        rec.step_frame();
    }
    rec.visual_dragging = false;

    // 5B: 高程色谱（Elevation，yaw: +44° -> +58°）
    app.set_3d_color_mode(tin::ui::ColorMode3D::Elevation);
    rec.bar.main_line = "切换高程色谱（1,134 ~ 1,146 m），路基纵坡层次一目了然";
    rec.bar.sub_line = "Z 轴夸张倍率 5.0×  |  原生三维网格实时旋转无卡顿";
    rec.click_pulse = 0.01f;
    rec.visual_dragging = true;
    for (int i = 0; i < 58; ++i) {
        const float t = static_cast<float>(i) / 57.0f;
        const float s = min_jerk(t);
        v3d.yaw_deg = 44.0f + 14.0f * s;
        v3d.pitch_deg = 31.0f - 3.0f * s;
        rec.cursor = ImVec2(815.0f + 60.0f * s, 615.0f - 8.0f * std::sin(t * kPi));
        rec.step_frame();
    }
    rec.visual_dragging = false;

    // 5C: 地貌阴影 + 关闭设计面外框 + 黄金横向角 X 轴实时动态剖切！
    app.set_3d_color_mode(tin::ui::ColorMode3D::Hillshade);
    v3d.show_design_plane = false;
    v3d.clip_enabled = true;
    v3d.clip_axis = 0;
    rec.bar.main_line = "地貌阴影 + X 轴实时动态剖切，逐段透视铁路路基断面";
    rec.bar.sub_line = "剖切比例 0.96 -> 0.34 -> 0.92 实时滑动（已隐去外框聚焦地形断面）";
    rec.click_pulse = 0.01f;
    for (int i = 0; i < 102; ++i) {
        const float t = static_cast<float>(i) / 101.0f;
        const float s = min_jerk(t);
        v3d.yaw_deg = 58.0f - 36.0f * s; // 保持在 [+22°, +58°] 全程横向大特写！
        v3d.pitch_deg = 28.0f + 6.0f * std::sin(t * kPi);
        v3d.clip_ratio = 0.34f + 0.62f * std::fabs(1.0f - 2.0f * t);
        rec.step_frame();
    }
    v3d.clip_enabled = false;
    v3d.show_design_plane = true;

    // ==================== 幕 6（68.5 - 75.5s）：纯净白底日光主题 + 实盘导出 + 极简实测汇总 ====================
    rec.reset_camera(16);
    app.set_3d_view(false);
    app.set_selected_triangle(-1);
    isolate_clean_layers(false, false, false, false);
    app.set_inspector_tab(2);
    app.zoom_extents();
    for (int i = 0; i < 6; ++i) rec.step_frame();

    const std::filesystem::path exp_dir = "/content/demo_exports";
    std::error_code ec;
    std::filesystem::create_directories(exp_dir, ec);
    std::string svg_sz = "—", html_sz = "—", dxf_sz = "—", glb_sz = "—";
    if (app.result()) {
        const std::string svg_p = (exp_dir / "cajon_pass_plan.svg").string();
        const std::string html_p = (exp_dir / "cajon_pass_report.html").string();
        const std::string dxf_p = (exp_dir / "cajon_pass_overlays.dxf").string();
        const std::string glb_p = (exp_dir / "cajon_pass_3d.glb").string();
        try {
            tin::export_publication_svg(app.project(), *app.result(), svg_p,
                                        app.haul_result(), app.multi_bench_result(), app.flood_result());
            tin::export_ai_report_html(app.project(), app.result(), app.grade_opt_result(),
                                       app.health_report(), app.uncertainty_report(),
                                       app.significance_report(), app.drainage_report(),
                                       app.diagnosis_summary(), html_p,
                                       app.stepped_result(), app.fleet_result(),
                                       app.pareto_result(), app.multi_bench_result(),
                                       app.geo_strata_result(), app.bishop_result(),
                                       app.stormwater_result(), app.carbon_result(),
                                       app.storage_result(), app.pad_result(), app.stakeout_result());
            tin::export_ai_overlays_dxf(app.result(), app.health_report(), app.uncertainty_report(),
                                        app.haul_result(), nullptr, dxf_p);
            tin::export_glb_mesh(*app.result(), glb_p, 2.0, true);
            svg_sz = fmt_size(std::filesystem::file_size(svg_p));
            html_sz = fmt_size(std::filesystem::file_size(html_p));
            dxf_sz = fmt_size(std::filesystem::file_size(dxf_p));
            glb_sz = fmt_size(std::filesystem::file_size(glb_p));
            app.log_cmd("成果导出完成: SVG(" + svg_sz + ") | 离线HTML(" + html_sz +
                        ") | DXF(" + dxf_sz + ") | glTF(" + glb_sz + ")");
            std::cout << "[ACT6] Exports SVG=" << svg_sz << " HTML=" << html_sz
                      << " DXF=" << dxf_sz << " GLB=" << glb_sz << "\n";
        } catch (const std::exception& e) {
            app.log_cmd(std::string("导出异常: ") + e.what());
        }
    }

    rec.glide_to(ImVec2(1078.0f, 38.0f), 14);
    rec.click_pulse = 0.01f;
    for (int i = 0; i < 4; ++i) rec.step_frame();
    app.set_dark_mode(false);

    rec.bar.dock = BarDock::BottomLeft;
    rec.bar.step_num = "06";
    rec.bar.main_line = "切换白底日光出图主题 · 同步导出图纸与报表成果";
    rec.bar.sub_line = "实盘生成：矢量 SVG (" + svg_sz + ")  |  离线 HTML (" + html_sz +
                       ")  |  CAD DXF (" + dxf_sz + ")  |  3D glTF (" + glb_sz + ")";
    rec.glide_to(canvas_pt(0.18f, 0.24f), 14);
    rec.hold_calm(74);

    // ==================== 极简实测汇总收尾（3.4s） ====================
    rec.slide.is_outro = true;
    rec.slide.title = "Cajon Pass 弯曲铁路实测汇总";
    rec.slide.subtitle = "C++20 约束 TIN 土方算量工作站（1,293 测点 / 272 顶点弯曲凹边界）";
    rec.slide.footnote = "支持 macOS Metal / Windows D3D11 / Linux CLI  ·  离线单机运行";
    rec.slide.items = {
        {fmt_num(bnd_ms, 2) + " ms 构网算量",
         "精确裁剪面积 " + fmt_num(bnd_area, 1) + " m²，消除外接矩形 +" + fmt_num(area_over_pct, 1) + "% 无效外推"},
        {"横断面校核 " + std::string(sec_diff_pct >= 0 ? "+" : "") + fmt_num(sec_diff_pct, 1) + "%",
         "20 m 辛普森棱柱体横断面与约束 TIN 相互印证，弯道精度远胜粗格网"},
        {"±" + fmt_num(jci_std, 1) + " m³ 误差区间",
         "按 σm 与相关长度 L 估算薄层误差，自动标出最值得补测的 8 个点位"},
        {"调配与费用测算",
         "跨区调配 " + fmt_num(haul_cross, 1) + " m³（调配费 ¥" + fmt_num(haul_cost, 0) + "），分层开挖造价 ¥" + fmt_num(geo_cost, 0)},
        {"边坡稳定验算",
         "Bishop 圆弧滑面站内求解，孔隙水压 ru 0.00→0.30 安全系数 " + fmt_num(fs_dry, 2) + "→" + fmt_num(fs_wet, 2)},
        {"3D 剖切与导图",
         "宽屏三维动态剖切 + 白底出图，一键输出 SVG / 离线 HTML / DXF / glTF"},
    };
    for (int i = 1; i <= 18; ++i) {
        rec.slide.alpha = min_jerk(static_cast<float>(i) / 18.0f);
        rec.step_frame();
    }
    rec.slide.alpha = 1.0f;
    rec.hold_calm(84);

    const int ff_rc = pclose(ff_pipe);
    ImGui::SetCurrentContext(hud_ctx);
    ImGui::DestroyContext(hud_ctx);
    ImGui::SetCurrentContext(ui_ctx);
    ImGui::DestroyContext(ui_ctx);

    if (ff_rc != 0) {
        std::cerr << "ffmpeg exited with status " << ff_rc << "\n";
        return 1;
    }
    std::cout << "DEMO_VIDEO_OK frames=" << rec.frame_idx
              << " duration_s=" << (static_cast<double>(rec.frame_idx) / kFps)
              << " output=" << output_mp4 << "\n";
    return 0;
}
