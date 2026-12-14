#pragma once

#include "imgui.h"

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#endif

namespace tin::ui {

#ifdef _WIN32
using NativeWindowHandle = HWND;
#else
using NativeWindowHandle = void*;
#endif

struct ThemeFonts {
    ImFont* regular = nullptr;
    ImFont* kpi = nullptr;
    ImFont* mono = nullptr;
};

// 在 Windows 10/11 上设置沉浸式标题栏主题（深色 #141A23 / 浅色 #F3F6FA）；非 Windows 平台为空操作
void configure_win32_titlebar_theme(NativeWindowHandle hwnd, bool dark_mode);
void configure_win32_dark_titlebar(NativeWindowHandle hwnd);

// 应用南方CASS深色模型/浅色出图风格（供初始化和模式切换复用）
void apply_cass_style(bool dark_mode = true, float dpi_scale = 1.0f);

// 计算 WCAG 2.1 相对亮度对比度（>= 4.5 满足正文 AA 级标准）
double contrast_ratio(const ImVec4& fg, const ImVec4& bg);

// 加载系统清晰中文字体与工程符号，配置南方CASS深灰工业制图样式
ThemeFonts setup_imgui_fonts_and_style(float dpi_scale = 1.0f, float raster_density = 1.0f);

// 工程语义色（ImU32 ABGR / ImVec4）
inline ImVec4 rgba(unsigned char r, unsigned char g, unsigned char b, unsigned char a = 255) {
    return ImVec4(r / 255.0f, g / 255.0f, b / 255.0f, a / 255.0f);
}

inline ImU32 col32(unsigned char r, unsigned char g, unsigned char b, unsigned char a = 255) {
    return IM_COL32(r, g, b, a);
}

// 统一铁路工程 UI 设计 Token（Deep Slate Dark / Daylight Studio Light 双主题）
struct ThemePalette {
    ImVec4 canvas_bg;
    ImVec4 window_bg;
    ImVec4 surface_bg;
    ImVec4 surface_elevated;
    ImVec4 control_bg;
    ImVec4 border;

    ImVec4 text_primary;
    ImVec4 text_secondary;
    ImVec4 accent;
    ImVec4 accent_hover;
    ImVec4 accent_active;

    ImVec4 cut;
    ImVec4 fill;
    ImVec4 success;
    ImVec4 warning;

    ImU32 canvas_bg_u32 = 0;
    ImU32 surface_bg_u32 = 0;
    ImU32 surface_elevated_u32 = 0;
    ImU32 border_u32 = 0;
    ImU32 hud_bg_u32 = 0;
    ImU32 hud_border_u32 = 0;
    ImU32 hud_highlight_u32 = 0;
    ImU32 text_primary_u32 = 0;
    ImU32 text_secondary_u32 = 0;
    ImU32 accent_u32 = 0;
    ImU32 cut_u32 = 0;
    ImU32 fill_u32 = 0;
    ImU32 success_u32 = 0;
    ImU32 warning_u32 = 0;
};

// 获取统一双主题设计 Token
const ThemePalette& theme_palette(bool dark_mode = true);

// 当前已应用的主题模式与 DPI 缩放倍率
bool is_dark_theme();
float current_dpi_scale();

// 绘制毛玻璃风悬浮卡片底（半透明背景 + 顶部微高光边 + 细描边）
void draw_glass_card(ImDrawList* dl, const ImVec2& p0, const ImVec2& p1,
                     bool dark_mode, float rounding = 6.0f, ImU32 border_override = 0);

} // namespace tin::ui
