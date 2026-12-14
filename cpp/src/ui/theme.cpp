#include "ui/theme.hpp"
#ifdef _WIN32
#include <dwmapi.h>
#endif
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>

namespace tin::ui {

void configure_win32_titlebar_theme(NativeWindowHandle hwnd, bool dark_mode) {
#ifdef _WIN32
    if (!hwnd) return;
    BOOL dark = dark_mode ? TRUE : FALSE;
    DwmSetWindowAttribute(hwnd, 20 /* DWMWA_USE_IMMERSIVE_DARK_MODE */, &dark, sizeof(dark));
    COLORREF caption = dark_mode ? RGB(0x14, 0x1A, 0x23) : RGB(0xF3, 0xF6, 0xFA);
    DwmSetWindowAttribute(hwnd, 35 /* DWMWA_CAPTION_COLOR */, &caption, sizeof(caption));
#else
    (void)hwnd;
    (void)dark_mode;
#endif
}

void configure_win32_dark_titlebar(NativeWindowHandle hwnd) {
    configure_win32_titlebar_theme(hwnd, true);
}

namespace {

bool file_exists(const char* path) {
    if (!path || path[0] == '\0') return false;
    FILE* f = std::fopen(path, "rb");
    if (!f) return false;
    std::fclose(f);
    return true;
}

double linearize_srgb(double c) {
    if (!std::isfinite(c)) return 0.0;
    c = std::clamp(c, 0.0, 1.0);
    return (c <= 0.04045) ? (c / 12.92) : std::pow((c + 0.055) / 1.055, 2.4);
}

double relative_luminance(const ImVec4& col) {
    return 0.2126 * linearize_srgb(col.x) +
           0.7152 * linearize_srgb(col.y) +
           0.0722 * linearize_srgb(col.z);
}

bool g_dark_theme = true;
float g_dpi_scale = 1.0f;

ThemePalette build_dark_palette() {
    ThemePalette p{};
    p.canvas_bg = rgba(0x0F, 0x14, 0x1B);
    p.window_bg = rgba(0x14, 0x1A, 0x23);
    p.surface_bg = rgba(0x1B, 0x23, 0x30);
    p.surface_elevated = rgba(0x21, 0x2B, 0x3A);
    p.control_bg = rgba(0x12, 0x18, 0x21);
    p.border = rgba(0x2C, 0x3A, 0x4E);

    p.text_primary = rgba(0xF1, 0xF5, 0xF9);
    p.text_secondary = rgba(0x94, 0xA3, 0xB8);
    p.accent = rgba(0x60, 0xA5, 0xFA);
    p.accent_hover = rgba(0x93, 0xC5, 0xFD);
    p.accent_active = rgba(0x25, 0x63, 0xEB);

    p.cut = rgba(0xF8, 0x71, 0x71);
    p.fill = rgba(0x38, 0xBD, 0xF8);
    p.success = rgba(0x22, 0xC5, 0x5E);
    p.warning = rgba(0xF5, 0x9E, 0x0B);

    p.canvas_bg_u32 = col32(0x0F, 0x14, 0x1B);
    p.surface_bg_u32 = col32(0x1B, 0x23, 0x30);
    p.surface_elevated_u32 = col32(0x21, 0x2B, 0x3A);
    p.border_u32 = col32(0x2C, 0x3A, 0x4E);
    p.hud_bg_u32 = col32(0x11, 0x18, 0x22, 224);
    p.hud_border_u32 = col32(0x2C, 0x3A, 0x4E, 235);
    p.hud_highlight_u32 = col32(0x94, 0xA3, 0xB8, 44);
    p.text_primary_u32 = col32(0xF1, 0xF5, 0xF9);
    p.text_secondary_u32 = col32(0x94, 0xA3, 0xB8);
    p.accent_u32 = col32(0x60, 0xA5, 0xFA);
    p.cut_u32 = col32(0xF8, 0x71, 0x71);
    p.fill_u32 = col32(0x38, 0xBD, 0xF8);
    p.success_u32 = col32(0x22, 0xC5, 0x5E);
    p.warning_u32 = col32(0xF5, 0x9E, 0x0B);
    return p;
}

ThemePalette build_light_palette() {
    ThemePalette p{};
    p.canvas_bg = rgba(0xEB, 0xF0, 0xF6);
    p.window_bg = rgba(0xF3, 0xF6, 0xFA);
    p.surface_bg = rgba(0xFF, 0xFF, 0xFF);
    p.surface_elevated = rgba(0xE8, 0xEE, 0xF6);
    p.control_bg = rgba(0xF8, 0xFA, 0xFC);
    p.border = rgba(0xCB, 0xD5, 0xE1);

    p.text_primary = rgba(0x0F, 0x17, 0x2A);
    p.text_secondary = rgba(0x47, 0x55, 0x69);
    p.accent = rgba(0x1D, 0x4E, 0xD8);
    p.accent_hover = rgba(0x25, 0x63, 0xEB);
    p.accent_active = rgba(0x1E, 0x40, 0xAF);

    p.cut = rgba(0xB9, 0x1C, 0x1C);
    p.fill = rgba(0x03, 0x69, 0xA1);
    p.success = rgba(0x16, 0x65, 0x34);
    p.warning = rgba(0x9A, 0x44, 0x04);

    p.canvas_bg_u32 = col32(0xEB, 0xF0, 0xF6);
    p.surface_bg_u32 = col32(0xFF, 0xFF, 0xFF);
    p.surface_elevated_u32 = col32(0xE8, 0xEE, 0xF6);
    p.border_u32 = col32(0xCB, 0xD5, 0xE1);
    p.hud_bg_u32 = col32(0xFF, 0xFF, 0xFF, 235);
    p.hud_border_u32 = col32(0xCB, 0xD5, 0xE1, 245);
    p.hud_highlight_u32 = col32(0xFF, 0xFF, 0xFF, 245);
    p.text_primary_u32 = col32(0x0F, 0x17, 0x2A);
    p.text_secondary_u32 = col32(0x47, 0x55, 0x69);
    p.accent_u32 = col32(0x1D, 0x4E, 0xD8);
    p.cut_u32 = col32(0xB9, 0x1C, 0x1C);
    p.fill_u32 = col32(0x03, 0x69, 0xA1);
    p.success_u32 = col32(0x16, 0x65, 0x34);
    p.warning_u32 = col32(0x9A, 0x44, 0x04);
    return p;
}

} // namespace

const ThemePalette& theme_palette(bool dark_mode) {
    static const ThemePalette kDark = build_dark_palette();
    static const ThemePalette kLight = build_light_palette();
    return dark_mode ? kDark : kLight;
}

bool is_dark_theme() {
    return g_dark_theme;
}

float current_dpi_scale() {
    return g_dpi_scale;
}

void draw_glass_card(ImDrawList* dl, const ImVec2& p0, const ImVec2& p1,
                     bool dark_mode, float rounding, ImU32 border_override) {
    if (!dl || p1.x <= p0.x || p1.y <= p0.y) return;
    const ThemePalette& pal = theme_palette(dark_mode);
    const ImU32 bcol = (border_override != 0) ? border_override : pal.hud_border_u32;
    dl->AddRectFilled(p0, p1, pal.hud_bg_u32, rounding);
    // 顶部微高光边，强化悬浮毛玻璃层次感
    const float inset = std::min(rounding, (p1.x - p0.x) * 0.25f);
    if (p1.x - p0.x > inset * 2.0f + 4.0f) {
        dl->AddLine(ImVec2(p0.x + inset, p0.y + 1.0f),
                    ImVec2(p1.x - inset, p0.y + 1.0f),
                    pal.hud_highlight_u32, 1.0f);
    }
    dl->AddRect(p0, p1, bcol, rounding, 0, 1.0f);
}

double contrast_ratio(const ImVec4& fg, const ImVec4& bg) {
    double l1 = relative_luminance(fg);
    double l2 = relative_luminance(bg);
    if (l1 < l2) std::swap(l1, l2);
    return (l1 + 0.05) / (l2 + 0.05);
}

void apply_cass_style(bool dark_mode, float dpi_scale) {
    const float safe_dpi = (std::isfinite(dpi_scale) && dpi_scale > 0.25f)
                               ? std::clamp(dpi_scale, 0.5f, 4.0f)
                               : 1.0f;
    g_dark_theme = dark_mode;
    g_dpi_scale = safe_dpi;
    if (!ImGui::GetCurrentContext()) return;

    // 先重置为干净基准样式，避免运行时反复切换深浅主题/DPI 时 ScaleAllSizes 累乘漂移
    ImGuiStyle& st = ImGui::GetStyle();
    st = ImGuiStyle();

    // 统一现代工程工作站圆角几何与呼吸感间距
    st.WindowRounding = 6.0f;
    st.ChildRounding = 6.0f;
    st.FrameRounding = 5.0f;
    st.PopupRounding = 6.0f;
    st.ScrollbarRounding = 5.0f;
    st.GrabRounding = 4.0f;
    st.TabRounding = 5.0f;

    st.WindowBorderSize = 1.0f;
    st.ChildBorderSize = 1.0f;
    st.PopupBorderSize = 1.0f;
    st.FrameBorderSize = 1.0f;
    st.TabBorderSize = 0.0f;
    st.TabBarOverlineSize = 2.0f;

    st.WindowPadding = ImVec2(8.0f, 8.0f);
    st.FramePadding = ImVec2(8.0f, 4.0f);
    st.ItemSpacing = ImVec2(7.0f, 5.5f);
    st.ItemInnerSpacing = ImVec2(5.0f, 4.0f);
    st.CellPadding = ImVec2(6.0f, 4.0f);
    st.ScrollbarSize = 10.0f;

    const ThemePalette& pal = theme_palette(dark_mode);
    ImVec4* c = st.Colors;
    c[ImGuiCol_Text] = pal.text_primary;
    c[ImGuiCol_TextDisabled] = pal.text_secondary;
    c[ImGuiCol_WindowBg] = pal.window_bg;
    c[ImGuiCol_ChildBg] = pal.surface_bg;
    c[ImGuiCol_Border] = pal.border;
    c[ImGuiCol_BorderShadow] = rgba(0, 0, 0, 0);

    if (dark_mode) {
        c[ImGuiCol_PopupBg] = rgba(0x16, 0x1D, 0x28, 0xFA);
        c[ImGuiCol_FrameBg] = pal.control_bg;
        c[ImGuiCol_FrameBgHovered] = rgba(0x1D, 0x26, 0x35);
        c[ImGuiCol_FrameBgActive] = rgba(0x23, 0x31, 0x46);

        c[ImGuiCol_TitleBg] = rgba(0x12, 0x18, 0x21);
        c[ImGuiCol_TitleBgActive] = rgba(0x1D, 0x26, 0x35);
        c[ImGuiCol_TitleBgCollapsed] = rgba(0x12, 0x18, 0x21);
        c[ImGuiCol_MenuBarBg] = rgba(0x12, 0x18, 0x21);

        c[ImGuiCol_ScrollbarBg] = rgba(0x10, 0x16, 0x1E);
        c[ImGuiCol_ScrollbarGrab] = rgba(0x36, 0x46, 0x5D);
        c[ImGuiCol_ScrollbarGrabHovered] = rgba(0x49, 0x5E, 0x7B);
        c[ImGuiCol_ScrollbarGrabActive] = pal.accent;

        c[ImGuiCol_CheckMark] = pal.accent_hover;
        c[ImGuiCol_SliderGrab] = pal.accent;
        c[ImGuiCol_SliderGrabActive] = pal.accent_hover;

        c[ImGuiCol_Button] = rgba(0x24, 0x30, 0x42);
        c[ImGuiCol_ButtonHovered] = rgba(0x2E, 0x3E, 0x55);
        c[ImGuiCol_ButtonActive] = pal.accent_active;

        c[ImGuiCol_Header] = rgba(0x22, 0x31, 0x46);
        c[ImGuiCol_HeaderHovered] = rgba(0x2B, 0x40, 0x5C);
        c[ImGuiCol_HeaderActive] = pal.accent_active;

        c[ImGuiCol_Separator] = pal.border;
        c[ImGuiCol_SeparatorHovered] = pal.accent;
        c[ImGuiCol_SeparatorActive] = pal.accent_hover;

        c[ImGuiCol_Tab] = rgba(0x16, 0x1D, 0x28);
        c[ImGuiCol_TabHovered] = rgba(0x26, 0x35, 0x4B);
        c[ImGuiCol_TabSelected] = rgba(0x22, 0x33, 0x4D);
        c[ImGuiCol_TabSelectedOverline] = pal.accent;

        c[ImGuiCol_TableHeaderBg] = rgba(0x1F, 0x29, 0x38);
        c[ImGuiCol_TableBorderStrong] = rgba(0x33, 0x44, 0x5B);
        c[ImGuiCol_TableBorderLight] = rgba(0x26, 0x33, 0x46);
        c[ImGuiCol_TableRowBg] = rgba(0x18, 0x20, 0x2C);
        c[ImGuiCol_TableRowBgAlt] = rgba(0x1D, 0x26, 0x34);

        c[ImGuiCol_TextSelectedBg] = rgba(0x3B, 0x82, 0xF6, 0x66);
        c[ImGuiCol_PlotHistogram] = pal.accent_active;
        c[ImGuiCol_PlotHistogramHovered] = pal.accent;
        c[ImGuiCol_NavHighlight] = pal.accent;
        c[ImGuiCol_ModalWindowDimBg] = rgba(0x07, 0x0B, 0x10, 0xB4);
    } else {
        c[ImGuiCol_PopupBg] = rgba(0xFF, 0xFF, 0xFF, 0xFA);
        c[ImGuiCol_FrameBg] = pal.control_bg;
        c[ImGuiCol_FrameBgHovered] = rgba(0xEB, 0xF1, 0xF8);
        c[ImGuiCol_FrameBgActive] = rgba(0xDB, 0xE6, 0xF6);

        c[ImGuiCol_TitleBg] = rgba(0xE6, 0xEC, 0xF5);
        c[ImGuiCol_TitleBgActive] = rgba(0xDB, 0xE6, 0xF6);
        c[ImGuiCol_TitleBgCollapsed] = rgba(0xE6, 0xEC, 0xF5);
        c[ImGuiCol_MenuBarBg] = rgba(0xE8, 0xEE, 0xF6);

        c[ImGuiCol_ScrollbarBg] = rgba(0xEE, 0xF2, 0xF7);
        c[ImGuiCol_ScrollbarGrab] = rgba(0xB4, 0xC2, 0xD4);
        c[ImGuiCol_ScrollbarGrabHovered] = rgba(0x94, 0xA6, 0xBE);
        c[ImGuiCol_ScrollbarGrabActive] = pal.accent;

        c[ImGuiCol_CheckMark] = pal.accent;
        c[ImGuiCol_SliderGrab] = pal.accent;
        c[ImGuiCol_SliderGrabActive] = pal.accent_active;

        c[ImGuiCol_Button] = rgba(0xE5, 0xEC, 0xF5);
        c[ImGuiCol_ButtonHovered] = rgba(0xD6, 0xE2, 0xF2);
        c[ImGuiCol_ButtonActive] = rgba(0xBF, 0xD4, 0xF0);

        c[ImGuiCol_Header] = rgba(0xE2, 0xEB, 0xF8);
        c[ImGuiCol_HeaderHovered] = rgba(0xD2, 0xE2, 0xF6);
        c[ImGuiCol_HeaderActive] = rgba(0xBF, 0xD6, 0xF5);

        c[ImGuiCol_Separator] = pal.border;
        c[ImGuiCol_SeparatorHovered] = pal.accent;
        c[ImGuiCol_SeparatorActive] = pal.accent_active;

        c[ImGuiCol_Tab] = rgba(0xE8, 0xEE, 0xF6);
        c[ImGuiCol_TabHovered] = rgba(0xD7, 0xE4, 0xF6);
        c[ImGuiCol_TabSelected] = rgba(0xFF, 0xFF, 0xFF);
        c[ImGuiCol_TabSelectedOverline] = pal.accent;

        c[ImGuiCol_TableHeaderBg] = rgba(0xEC, 0xF1, 0xF8);
        c[ImGuiCol_TableBorderStrong] = rgba(0xBD, 0xCA, 0xDA);
        c[ImGuiCol_TableBorderLight] = rgba(0xDC, 0xE4, 0xEE);
        c[ImGuiCol_TableRowBg] = rgba(0xFF, 0xFF, 0xFF);
        c[ImGuiCol_TableRowBgAlt] = rgba(0xF8, 0xFA, 0xFC);

        c[ImGuiCol_TextSelectedBg] = rgba(0x1D, 0x4E, 0xD8, 0x44);
        c[ImGuiCol_PlotHistogram] = rgba(0x93, 0xC5, 0xFD);
        c[ImGuiCol_PlotHistogramHovered] = rgba(0x60, 0xA5, 0xFA);
        c[ImGuiCol_NavHighlight] = pal.accent;
        c[ImGuiCol_ModalWindowDimBg] = rgba(0x0F, 0x17, 0x2A, 0x58);
    }

    if (safe_dpi != 1.0f) {
        st.ScaleAllSizes(safe_dpi);
    }
}

ThemeFonts setup_imgui_fonts_and_style(float dpi_scale, float raster_density) {
    ImGuiIO& io = ImGui::GetIO();
    io.IniFilename = nullptr; // 每次启动保持整洁的南方CASS布局
    io.Fonts->TexDesiredWidth = 8192;

    // 构建汉字全集（主 UI）、常用简体集（命令行等宽）及工程上标/符号表
    static ImVector<ImWchar> ranges;
    static ImVector<ImWchar> common_ranges;
    static ImVector<ImWchar> kpi_ranges;
    if (ranges.empty()) {
        static const ImWchar extra_ranges[] = {
            0x00A0, 0x00FF, // ° ± ² ³ × ÷ 等
            0x0391, 0x03C9, // Δ Σ α β η σ φ 等希腊字母
            0x2000, 0x27BF, // — • ✓ ✕ ▲ ▼ ● ○ □ ■ ★ 等几何与工程符号
            0,
        };
        {
            ImFontGlyphRangesBuilder b;
            b.AddRanges(io.Fonts->GetGlyphRangesChineseFull());
            b.AddRanges(extra_ranges);
            b.BuildRanges(&ranges);
        }
        {
            ImFontGlyphRangesBuilder b;
            b.AddRanges(io.Fonts->GetGlyphRangesChineseSimplifiedCommon());
            b.AddRanges(extra_ranges);
            b.BuildRanges(&common_ranges);
        }
        {
            ImFontGlyphRangesBuilder b;
            b.AddRanges(io.Fonts->GetGlyphRangesDefault());
            b.AddRanges(extra_ranges);
            b.AddText("待核验安全预警无噪声万公顷亩通过异常正常未保存加载中失败错误");
            b.BuildRanges(&kpi_ranges);
        }
    }

    const float safe_dpi = (std::isfinite(dpi_scale) && dpi_scale > 0.25f)
                               ? std::clamp(dpi_scale, 0.5f, 4.0f)
                               : 1.0f;
    const float density = std::isfinite(raster_density)
                              ? std::clamp(raster_density, 1.0f, 3.0f)
                              : 1.0f;

    const char* latin_candidates[] = {
#ifdef _WIN32
        "C:\\Windows\\Fonts\\segoeui.ttf",
        "C:\\Windows\\Fonts\\msyh.ttc",
#elif defined(__APPLE__)
        "/System/Library/Fonts/SFNS.ttf",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
#else
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
#endif
    };
    const char* cjk_candidates[] = {
#ifdef _WIN32
        "C:\\Windows\\Fonts\\msyh.ttc",
        "C:\\Windows\\Fonts\\msyh.ttf",
        "C:\\Windows\\Fonts\\simhei.ttf",
        "C:\\Windows\\Fonts\\Deng.ttf",
        "C:\\Windows\\Fonts\\simsun.ttc",
#elif defined(__APPLE__)
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
#else
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
#endif
    };
    const char* chosen_latin = nullptr;
    for (const char* p : latin_candidates) {
        if (file_exists(p)) {
            chosen_latin = p;
            break;
        }
    }
    const char* chosen_cjk = nullptr;
    for (const char* p : cjk_candidates) {
        if (file_exists(p)) {
            chosen_cjk = p;
            break;
        }
    }

    const char* mono_candidates[] = {
#ifdef _WIN32
        "C:\\Windows\\Fonts\\consola.ttf",
        "C:\\Windows\\Fonts\\simhei.ttf",
#elif defined(__APPLE__)
        "/System/Library/Fonts/SFNSMono.ttf",
        "/System/Library/Fonts/Menlo.ttc",
#else
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
#endif
    };
    const char* chosen_mono = nullptr;
    for (const char* p : mono_candidates) {
        if (file_exists(p)) {
            chosen_mono = p;
            break;
        }
    }

    auto make_cfg = [&](bool merge, int oversample) {
        ImFontConfig cfg{};
        cfg.MergeMode = merge;
        cfg.OversampleH = oversample;
        cfg.OversampleV = 1;
        cfg.PixelSnapH = true;
        cfg.RasterizerDensity = density;
        return cfg;
    };

    auto build_merged_font = [&](float px, const ImWchar* cjk_glyphs, int oversample) -> ImFont* {
        ImFont* f = nullptr;
        if (chosen_latin && chosen_cjk && std::strcmp(chosen_latin, chosen_cjk) != 0) {
            ImFontConfig base_cfg = make_cfg(false, 2);
            f = io.Fonts->AddFontFromFileTTF(chosen_latin, px, &base_cfg, io.Fonts->GetGlyphRangesDefault());
            if (f) {
                ImFontConfig merge_cfg = make_cfg(true, oversample);
                io.Fonts->AddFontFromFileTTF(chosen_cjk, px + 0.5f, &merge_cfg, cjk_glyphs);
            }
        }
        if (!f && chosen_cjk) {
            ImFontConfig cjk_cfg = make_cfg(false, oversample);
            f = io.Fonts->AddFontFromFileTTF(chosen_cjk, px, &cjk_cfg, cjk_glyphs);
        }
        if (!f && chosen_latin) {
            ImFontConfig latin_cfg = make_cfg(false, 2);
            f = io.Fonts->AddFontFromFileTTF(chosen_latin, px, &latin_cfg, io.Fonts->GetGlyphRangesDefault());
        }
        return f;
    };

    ThemeFonts fonts;
    float base_px = 14.5f * safe_dpi;
    float kpi_px = 19.5f * safe_dpi;
    float mono_px = 13.5f * safe_dpi;

    fonts.regular = build_merged_font(base_px, ranges.Data, 1);
    fonts.kpi = build_merged_font(kpi_px, kpi_ranges.Data, 1);
    if (!fonts.regular) {
        fonts.regular = io.Fonts->AddFontDefault();
    }
    if (!fonts.kpi) {
        fonts.kpi = fonts.regular;
    }

    if (chosen_mono) {
        ImFontConfig mcfg = make_cfg(false, 2);
        fonts.mono = io.Fonts->AddFontFromFileTTF(
            chosen_mono, mono_px, &mcfg, io.Fonts->GetGlyphRangesDefault());
        if (chosen_cjk && fonts.mono) {
            ImFontConfig merge_cfg = make_cfg(true, 1);
            io.Fonts->AddFontFromFileTTF(chosen_cjk, mono_px + 0.5f, &merge_cfg, common_ranges.Data);
        }
    }
    if (!fonts.mono) {
        fonts.mono = fonts.regular;
    }

    apply_cass_style(true, safe_dpi);
    return fonts;
}

} // namespace tin::ui
