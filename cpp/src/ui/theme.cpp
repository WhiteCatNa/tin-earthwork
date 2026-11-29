#include "ui/theme.hpp"
#ifdef _WIN32
#include <dwmapi.h>
#endif
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <vector>

namespace tin::ui {

void configure_win32_dark_titlebar(NativeWindowHandle hwnd) {
#ifdef _WIN32
    if (!hwnd) return;
    BOOL dark = TRUE;
    DwmSetWindowAttribute(hwnd, 20 /* DWMWA_USE_IMMERSIVE_DARK_MODE */, &dark, sizeof(dark));
    COLORREF caption = RGB(0x18, 0x1C, 0x22);
    DwmSetWindowAttribute(hwnd, 35 /* DWMWA_CAPTION_COLOR */, &caption, sizeof(caption));
#else
    (void)hwnd;
#endif
}

namespace {

bool file_exists(const char* path) {
    FILE* f = std::fopen(path, "rb");
    if (!f) return false;
    std::fclose(f);
    return true;
}

double linearize_srgb(double c) {
    return (c <= 0.03928) ? (c / 12.92) : std::pow((c + 0.055) / 1.055, 2.4);
}

double relative_luminance(const ImVec4& col) {
    return 0.2126 * linearize_srgb(col.x) +
           0.7152 * linearize_srgb(col.y) +
           0.0722 * linearize_srgb(col.z);
}

} // namespace

double contrast_ratio(const ImVec4& fg, const ImVec4& bg) {
    double l1 = relative_luminance(fg);
    double l2 = relative_luminance(bg);
    if (l1 < l2) std::swap(l1, l2);
    return (l1 + 0.05) / (l2 + 0.05);
}

void apply_cass_style(bool dark_mode, float dpi_scale) {
    (void)dark_mode; // 工作区外壳采用南方CASS哑光石墨工程制图主题（去除了多余装饰感），画布在深炭底/白底蓝图间切换
    ImGuiStyle& st = ImGui::GetStyle();
    st.WindowRounding = 0.0f;
    st.ChildRounding = 1.0f;
    st.FrameRounding = 1.0f;
    st.PopupRounding = 1.0f;
    st.ScrollbarRounding = 1.0f;
    st.GrabRounding = 1.0f;
    st.TabRounding = 1.0f;

    st.WindowBorderSize = 1.0f;
    st.ChildBorderSize = 1.0f;
    st.PopupBorderSize = 1.0f;
    st.FrameBorderSize = 1.0f;
    st.TabBorderSize = 1.0f;

    st.WindowPadding = ImVec2(7.0f, 7.0f);
    st.FramePadding = ImVec2(7.0f, 4.0f);
    st.ItemSpacing = ImVec2(6.0f, 5.0f);
    st.ItemInnerSpacing = ImVec2(5.0f, 4.0f);
    st.ScrollbarSize = 10.0f;

    ImVec4* c = st.Colors;
    c[ImGuiCol_Text] = rgba(0xE4, 0xE7, 0xEC);
    c[ImGuiCol_TextDisabled] = rgba(0x7A, 0x80, 0x8A);
    c[ImGuiCol_WindowBg] = rgba(0x25, 0x27, 0x2B);
    c[ImGuiCol_ChildBg] = rgba(0x1F, 0x21, 0x25);
    c[ImGuiCol_PopupBg] = rgba(0x20, 0x23, 0x28, 0xFA);
    c[ImGuiCol_Border] = rgba(0x38, 0x3C, 0x43);
    c[ImGuiCol_BorderShadow] = rgba(0, 0, 0, 0);

    c[ImGuiCol_FrameBg] = rgba(0x16, 0x18, 0x1C);
    c[ImGuiCol_FrameBgHovered] = rgba(0x1E, 0x22, 0x28);
    c[ImGuiCol_FrameBgActive] = rgba(0x25, 0x2D, 0x38);

    c[ImGuiCol_TitleBg] = rgba(0x1B, 0x1D, 0x21);
    c[ImGuiCol_TitleBgActive] = rgba(0x26, 0x2B, 0x33);
    c[ImGuiCol_TitleBgCollapsed] = rgba(0x1B, 0x1D, 0x21);
    c[ImGuiCol_MenuBarBg] = rgba(0x1B, 0x1D, 0x21);

    c[ImGuiCol_ScrollbarBg] = rgba(0x18, 0x1A, 0x1E);
    c[ImGuiCol_ScrollbarGrab] = rgba(0x3D, 0x42, 0x4B);
    c[ImGuiCol_ScrollbarGrabHovered] = rgba(0x4F, 0x56, 0x62);
    c[ImGuiCol_ScrollbarGrabActive] = rgba(0x2D, 0x5D, 0x8C);

    c[ImGuiCol_CheckMark] = rgba(0x63, 0xA4, 0xD8);
    c[ImGuiCol_SliderGrab] = rgba(0x2D, 0x5D, 0x8C);
    c[ImGuiCol_SliderGrabActive] = rgba(0x3B, 0x74, 0xAB);

    c[ImGuiCol_Button] = rgba(0x31, 0x35, 0x3D);
    c[ImGuiCol_ButtonHovered] = rgba(0x3E, 0x44, 0x4E);
    c[ImGuiCol_ButtonActive] = rgba(0x2D, 0x5D, 0x8C);

    c[ImGuiCol_Header] = rgba(0x2A, 0x35, 0x42);
    c[ImGuiCol_HeaderHovered] = rgba(0x34, 0x43, 0x54);
    c[ImGuiCol_HeaderActive] = rgba(0x2D, 0x5D, 0x8C);

    c[ImGuiCol_Separator] = rgba(0x38, 0x3C, 0x43);
    c[ImGuiCol_SeparatorHovered] = rgba(0x2D, 0x5D, 0x8C);
    c[ImGuiCol_SeparatorActive] = rgba(0x4C, 0x8B, 0xC2);

    c[ImGuiCol_Tab] = rgba(0x1B, 0x1D, 0x21);
    c[ImGuiCol_TabHovered] = rgba(0x2E, 0x34, 0x3E);
    c[ImGuiCol_TabSelected] = rgba(0x2A, 0x35, 0x44);
    c[ImGuiCol_TabSelectedOverline] = rgba(0x3B, 0x74, 0xAB);

    c[ImGuiCol_TableHeaderBg] = rgba(0x27, 0x2B, 0x31);
    c[ImGuiCol_TableBorderStrong] = rgba(0x3A, 0x3F, 0x47);
    c[ImGuiCol_TableBorderLight] = rgba(0x2F, 0x33, 0x3A);
    c[ImGuiCol_TableRowBg] = rgba(0x1F, 0x21, 0x25);
    c[ImGuiCol_TableRowBgAlt] = rgba(0x23, 0x26, 0x2B);

    c[ImGuiCol_TextSelectedBg] = rgba(0x2D, 0x5D, 0x8C, 0x88);
    c[ImGuiCol_ModalWindowDimBg] = rgba(0x0B, 0x0D, 0x10, 0xAA);

    if (dpi_scale != 1.0f) {
        st.ScaleAllSizes(dpi_scale);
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
            0x0391, 0x03C9, // Δ Σ α β 等希腊字母
            0x2000, 0x26FF, // — • ✓ ✕ ▲ ▼ ● ○ □ ■ ★ 等几何符号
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
            b.BuildRanges(&kpi_ranges);
        }
    }

    float density = std::clamp(raster_density, 1.0f, 3.0f);

    const char* latin_candidates[] = {
#ifdef _WIN32
        "C:\\Windows\\Fonts\\segoeui.ttf",
        "C:\\Windows\\Fonts\\msyh.ttc",
#elif defined(__APPLE__)
        "/System/Library/Fonts/SFNS.ttf",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
#else
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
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
        if (chosen_latin && chosen_cjk && std::string(chosen_latin) != std::string(chosen_cjk)) {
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
        return f;
    };

    ThemeFonts fonts;
    float base_px = 14.5f * dpi_scale;
    float kpi_px = 19.5f * dpi_scale;
    float mono_px = 13.5f * dpi_scale;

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

    apply_cass_style(true, dpi_scale);
    return fonts;
}

} // namespace tin::ui
