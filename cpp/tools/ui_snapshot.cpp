// 无头界面截图：加载 .tinproj.json，算量后把工作站界面光栅化为 PPM。
// 复用 record_cass_demo.cpp 的软件光栅器，不依赖窗口系统。
// 用法：ui_snapshot <工程.tinproj.json> <输出.ppm> [2d|3d] [light|dark] [检查器页签] [缩放倍数] [操作…]
// 操作：nocalc 只导入不算量；grid=20 方格网校核；sections=20,0[,序号] 平行断面并选中其中一条；tri=auto,跨度 选中一个跨零三角形并放大；
//       hide=points,tin 关闭图层；view=x,y,跨度 视口居中并放大；nomenu 隐藏左侧菜单
#define main record_cass_demo_main
#include "record_cass_demo.cpp"
#undef main

#include <cstdio>
#include <fstream>

int main(int argc, char** argv) {
    if (argc < 3) {
        std::cerr << "Usage: " << argv[0] << " <in.tinproj.json> <out.ppm> [2d|3d] [light|dark] [tab] [scale] [ops...]\n";
        return 2;
    }
    const bool view3d = argc > 3 && std::string(argv[3]) == "3d";
    const bool dark = !(argc > 4 && std::string(argv[4]) == "light");
    const int tab = argc > 5 ? std::atoi(argv[5]) : 2;
    const float scale = argc > 6 ? static_cast<float>(std::atof(argv[6])) : 2.0f;

    IMGUI_CHECKVERSION();
    ImGui::CreateContext();
    ImGuiIO& io = ImGui::GetIO();
    io.IniFilename = nullptr;
    io.DisplaySize = ImVec2(static_cast<float>(kUiW), static_cast<float>(kUiH));
    io.DeltaTime = 1.0f / 60.0f;
    io.BackendFlags |= ImGuiBackendFlags_RendererHasVtxOffset;
    tin::ui::ThemeFonts fonts = tin::ui::setup_imgui_fonts_and_style(1.0f, scale);
    unsigned char* tex = nullptr;
    int tw = 0, th = 0;
    io.Fonts->GetTexDataAsRGBA32(&tex, &tw, &th);
    io.Fonts->SetTexID(static_cast<ImTextureID>(1));
    FontAtlasView atlas{tex, tw, th};

    tin::ui::CassApp app(nullptr, fonts);
    app.set_dark_mode(dark);
    bool calc = true;
    double grid = 0.0, sec_step = 0.0, sec_az = 0.0, tri_span = 0.0, vx = 0.0, vy = 0.0, vspan = 0.0;
    int sec_idx = -1;
    std::string hide;
    for (int i = 7; i < argc; ++i) {
        const std::string a = argv[i];
        if (a == "nocalc") calc = false;
        else if (a == "nomenu") app.set_screen_menu_visible(false);
        else if (a.rfind("grid=", 0) == 0) grid = std::atof(a.c_str() + 5);
        else if (a.rfind("sections=", 0) == 0) std::sscanf(a.c_str() + 9, "%lf,%lf,%d", &sec_step, &sec_az, &sec_idx);
        else if (a.rfind("tri=auto,", 0) == 0) tri_span = std::atof(a.c_str() + 9);
        else if (a.rfind("view=", 0) == 0) std::sscanf(a.c_str() + 5, "%lf,%lf,%lf", &vx, &vy, &vspan);
        else if (a.rfind("hide=", 0) == 0) {
            hide = a;
        }
        else { std::cerr << "Unknown op: " << a << "\n"; return 2; }
    }
    if (!app.load_project_from_path(argv[1])) {
        std::cerr << "Load failed\n";
        return 1;
    }
    if (grid > 0.0) app.enable_grid_check(true, grid);
    if (calc && !app.run_calculation()) {
        std::cerr << "Load or calculation failed\n";
        return 1;
    }
    app.set_inspector_tab(tab);
    app.set_3d_view(view3d);
    auto frames = [&](int n) {
        for (int i = 0; i < n; ++i) {
            ImGui::NewFrame();
            app.render();
            ImGui::Render();
        }
    };
    frames(4);
    app.zoom_extents();
    if (calc && sec_step > 0.0) {
        app.run_sections_action(sec_step, sec_az);
        if (sec_idx >= 0) app.select_section(sec_idx);
    }
    if (calc && tri_span > 0.0) {
        // 面积最大的跨零三角形，便于看清零线
        const tin::Triangle* best = nullptr;
        for (const auto& t : app.result()->triangles)
            if (t.cut_volume > 1.0 && t.fill_volume > 1.0 && (!best || std::min(t.cut_volume, t.fill_volume) > std::min(best->cut_volume, best->fill_volume))) best = &t;
        if (best) {
            app.set_selected_triangle(best->id);
            const double cx = (best->p0.x + best->p1.x + best->p2.x) / 3.0, cy = (best->p0.y + best->p1.y + best->p2.y) / 3.0;
            app.canvas().focus_point(cx, cy, tri_span);
            std::printf("tri %d area=%.3f cut=%.3f fill=%.3f dz=%.3f,%.3f,%.3f xy=%.2f,%.2f %.2f,%.2f %.2f,%.2f\n", best->id, best->area, best->cut_volume, best->fill_volume,
                        best->p0.delta_z, best->p1.delta_z, best->p2.delta_z,
                        best->p0.x, best->p0.y, best->p1.x, best->p1.y, best->p2.x, best->p2.y);
        }
    }
    if (!hide.empty()) {  // 算量会重新打开部分图层，放在算量之后关
        auto& L = app.canvas().layers;
        if (hide.find("points") != std::string::npos) L.points = false;
        if (hide.find("tin") != std::string::npos) L.tin = false;
        if (hide.find("contours") != std::string::npos) L.contours = false;
        if (hide.find("result") != std::string::npos) L.cut_fill = L.tin = L.zero_contour = L.contours = false;
    }
    if (vspan > 0.0) app.canvas().focus_point(vx, vy, vspan);
    app.set_inspector_tab(tab);
    frames(8);

    Framebuffer fb(static_cast<int>(kUiW * scale), static_cast<int>(kUiH * scale));
    rasterize_draw_data_mt(fb, atlas, ImGui::GetDrawData(), ImGui::GetStyle().Colors[ImGuiCol_WindowBg], true,
                           Affine2D{scale, 0.0f, 0.0f}, 4);
    std::ofstream out(argv[2], std::ios::binary);
    out << "P6\n" << fb.width << " " << fb.height << "\n255\n";
    out.write(reinterpret_cast<const char*>(fb.rgb.data()), static_cast<std::streamsize>(fb.rgb.size()));
    const auto* r = app.result();
    if (!r) return out ? 0 : 1;
    if (r->grid_check)
        std::cout << "grid=" << r->grid_check->spacing << " cut=" << r->grid_check->total_cut << " fill=" << r->grid_check->total_fill
                  << " area=" << r->grid_check->computed_area << "\n";
    std::cout << "cut=" << r->total_cut << " fill=" << r->total_fill << " tris=" << r->triangle_count
              << " elapsed_ms=" << r->elapsed_ms << "\n";
    return out ? 0 : 1;
}
