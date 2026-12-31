#import <Cocoa/Cocoa.h>
#import <Metal/Metal.h>
#import <MetalKit/MetalKit.h>
#import <QuartzCore/QuartzCore.h>

#include "imgui.h"
#include "backends/imgui_impl_metal.h"
#include "backends/imgui_impl_osx.h"

#include "core/version.hpp"
#include "io/io.hpp"
#include "ui/app.hpp"
#include "ui/theme.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <exception>
#include <filesystem>
#include <memory>
#include <optional>
#include <string>

namespace tin::ui {
std::optional<std::string> macos_save_file_dialog(const std::string& title,
                                                  const std::string& default_name);
} // namespace tin::ui

namespace {

float sanitize_backing_scale(CGFloat raw_scale, float fallback = 2.0f) {
    if (raw_scale > 0.0 && std::isfinite(raw_scale)) {
        return std::clamp(static_cast<float>(raw_scale), 1.0f, 3.0f);
    }
    return fallback;
}

float max_available_backing_scale(NSWindow* window) {
    float best = sanitize_backing_scale(window ? window.backingScaleFactor : 0.0, 1.0f);
    NSArray<NSScreen*>* screens = [NSScreen screens];
    for (NSScreen* scr in screens) {
        best = std::max(best, sanitize_backing_scale(scr.backingScaleFactor, 1.0f));
    }
    return std::clamp(best, 1.0f, 3.0f);
}

std::string sanitize_macos_project_stem(const std::string& raw) {
    std::string out;
    out.reserve(raw.size());
    for (unsigned char ch : raw) {
        if (ch < 0x20 || ch == '/' || ch == '\\' || ch == ':' || ch == '*' ||
            ch == '?' || ch == '"' || ch == '<' || ch == '>' || ch == '|') {
            out.push_back('_');
        } else {
            out.push_back(static_cast<char>(ch));
        }
    }
    while (!out.empty() && (out.front() == ' ' || out.front() == '.')) out.erase(out.begin());
    while (!out.empty() && (out.back() == ' ' || out.back() == '.')) out.pop_back();
    if (out.empty()) out = "tin_project";
    return out;
}

bool is_project_json_path(const std::string& path) {
    std::string lower = path;
    for (char& ch : lower) {
        if (ch >= 'A' && ch <= 'Z') {
            ch = static_cast<char>(ch - 'A' + 'a');
        }
    }
    const auto ends_with = [](const std::string& s, const char* suf) {
        const std::size_t n = std::strlen(suf);
        return s.size() >= n && s.compare(s.size() - n, n, suf) == 0;
    };
    return ends_with(lower, ".tinproj.json") || ends_with(lower, ".json");
}

} // namespace

@interface TinAppDelegate : NSObject <NSApplicationDelegate, NSWindowDelegate, MTKViewDelegate>
@property (nonatomic, strong) NSWindow* window;
@property (nonatomic, strong) MTKView* mtkView;
@property (nonatomic, strong) id<MTLDevice> device;
@property (nonatomic, strong) id<MTLCommandQueue> commandQueue;
@end

@implementation TinAppDelegate {
    std::unique_ptr<tin::ui::CassApp> _cassApp;
    std::string _demoFile;
    std::string _lastProjectName;
    bool _imguiContextCreated;
    bool _osxBackendReady;
    bool _metalBackendReady;
    bool _imguiReady;
    bool _shutdownDone;
    bool _exitConfirmed;
    bool _lastDarkTheme;
    bool _lastDirty;
    bool _windowStateSynced;
}

- (instancetype)initWithDemoFile:(const std::string&)demoFile {
    self = [super init];
    if (self) {
        _demoFile = demoFile;
        _imguiContextCreated = false;
        _osxBackendReady = false;
        _metalBackendReady = false;
        _imguiReady = false;
        _shutdownDone = false;
        _exitConfirmed = false;
        _lastDarkTheme = true;
        _lastDirty = false;
        _windowStateSynced = false;
    }
    return self;
}

- (void)syncThemeAndWindowState {
    if (!self.window || !self.mtkView) return;
    const bool dark = tin::ui::is_dark_theme();
    if (!_windowStateSynced || dark != _lastDarkTheme) {
        NSAppearanceName appearanceName = dark ? NSAppearanceNameDarkAqua : NSAppearanceNameAqua;
        [self.window setAppearance:[NSAppearance appearanceNamed:appearanceName]];
        const tin::ui::ThemePalette& pal = tin::ui::theme_palette(dark);
        self.mtkView.clearColor = MTLClearColorMake(pal.window_bg.x, pal.window_bg.y, pal.window_bg.z, 1.0);
        _lastDarkTheme = dark;
    }

    const bool dirty = _cassApp ? _cassApp->is_dirty() : false;
    const std::string projName = _cassApp ? _cassApp->project().project_name : std::string{};
    if (!_windowStateSynced || dirty != _lastDirty || projName != _lastProjectName) {
        [self.window setDocumentEdited:(dirty ? YES : NO)];
        NSString* winTitle = nil;
        if (!projName.empty()) {
            NSString* nsProj = [[NSString alloc] initWithBytes:projName.data()
                                                        length:projName.size()
                                                      encoding:NSUTF8StringEncoding];
            if (nsProj && nsProj.length > 0) {
                winTitle = [NSString stringWithFormat:@"TIN 土方算量工作站 — %@%s (v%s)",
                                                      nsProj,
                                                      dirty ? " *" : "",
                                                      tin::TIN_CASS_VERSION_STR];
            }
        }
        if (!winTitle) {
            winTitle = [NSString stringWithFormat:@"TIN 土方算量工作站 — 南方CASS工程版%s (v%s)",
                                                  dirty ? " *" : "",
                                                  tin::TIN_CASS_VERSION_STR];
        }
        [self.window setTitle:winTitle];
        _lastDirty = dirty;
        _lastProjectName = projName;
    }
    _windowStateSynced = true;
}

- (void)syncDrawableScaleForView:(MTKView*)view {
    if (!view || !view.window) return;
    const float scale = sanitize_backing_scale(view.window.backingScaleFactor, 1.0f);
    if (view.layer) {
        view.layer.contentsScale = static_cast<CGFloat>(scale);
    }
    const CGSize boundsSize = view.bounds.size;
    if (boundsSize.width > 0.0 && boundsSize.height > 0.0) {
        const CGSize backingSize = [view convertSizeToBacking:boundsSize];
        if (backingSize.width > 0.0 && backingSize.height > 0.0) {
            if (std::abs(view.drawableSize.width - backingSize.width) > 0.5 ||
                std::abs(view.drawableSize.height - backingSize.height) > 0.5) {
                view.drawableSize = backingSize;
            }
        }
    }
}

- (BOOL)confirmExitIfNeeded {
    if (_exitConfirmed || _shutdownDone || !_cassApp) {
        return YES;
    }
    _cassApp->poll_async_tasks();
    const bool dirty = _cassApp->is_dirty();
    const bool busy = _cassApp->is_async_busy();
    if (!dirty && !busy) {
        _exitConfirmed = true;
        return YES;
    }

    const BOOL wasPaused = self.mtkView ? self.mtkView.paused : YES;
    if (self.mtkView) {
        self.mtkView.paused = YES;
    }

    NSAlert* alert = [[NSAlert alloc] init];
    alert.alertStyle = NSAlertStyleWarning;

    BOOL allowExit = NO;
    if (dirty) {
        alert.messageText = @"当前工程存在未保存的修改，是否保存后退出？";
        alert.informativeText = busy
            ? @"检测到未保存的工程变更，且仍有后台导入/算量任务正在运行。选择“保存并退出”将先安全取消后台任务并执行原子保存。"
            : @"选择“保存并退出”将采用原子写入保存工程文件，避免直接退出丢失当前编辑。";
        [alert addButtonWithTitle:@"保存并退出"];
        [alert addButtonWithTitle:@"放弃修改并退出"];
        [alert addButtonWithTitle:@"取消"];

        const NSModalResponse resp = [alert runModal];
        if (resp == NSAlertFirstButtonReturn) {
            if (_cassApp->is_async_busy()) {
                _cassApp->cancel_async_tasks();
                _cassApp->wait_async_tasks();
            }
            std::optional<std::string> targetPath = _cassApp->current_project_path();
            if (!targetPath || targetPath->empty()) {
                const std::string defName =
                    sanitize_macos_project_stem(_cassApp->project().project_name) + ".tinproj.json";
                targetPath = tin::ui::macos_save_file_dialog("保存 TIN 工程文件", defName);
            }
            if (targetPath && !targetPath->empty()) {
                if (_cassApp->save_project_to_path(*targetPath)) {
                    [self syncThemeAndWindowState];
                    _exitConfirmed = true;
                    allowExit = YES;
                } else {
                    NSAlert* errAlert = [[NSAlert alloc] init];
                    errAlert.alertStyle = NSAlertStyleCritical;
                    errAlert.messageText = @"保存工程失败，已阻止退出以保护未保存修改";
                    const std::string& st = _cassApp->status_text();
                    if (!st.empty()) {
                        NSString* nsMsg = [[NSString alloc] initWithBytes:st.data()
                                                                   length:st.size()
                                                                 encoding:NSUTF8StringEncoding];
                        if (nsMsg) errAlert.informativeText = nsMsg;
                    }
                    [errAlert addButtonWithTitle:@"返回工程"];
                    [errAlert runModal];
                }
            }
        } else if (resp == NSAlertSecondButtonReturn) {
            _exitConfirmed = true;
            allowExit = YES;
        }
    } else {
        alert.messageText = @"后台导入或 TIN 算量任务仍在运行，是否立即退出？";
        alert.informativeText = @"立即退出将安全取消并等待后台线程回收，不会破坏已有工程文件。";
        [alert addButtonWithTitle:@"取消任务并退出"];
        [alert addButtonWithTitle:@"继续等待"];

        const NSModalResponse resp = [alert runModal];
        if (resp == NSAlertFirstButtonReturn) {
            _exitConfirmed = true;
            allowExit = YES;
        }
    }

    if (!allowExit && self.mtkView && _imguiReady && !(self.window && [self.window isMiniaturized])) {
        self.mtkView.paused = wasPaused;
    }
    return allowExit;
}

- (void)shutdownResources {
    if (_shutdownDone) return;
    _shutdownDone = true;
    _imguiReady = false;

    if (self.mtkView) {
        self.mtkView.paused = YES;
        self.mtkView.delegate = nil;
    }
    if (self.window) {
        [self.window setDelegate:nil];
    }
    if (_cassApp) {
        // 先显式取消并等待后台异步导入/算量线程完全退出，再销毁 CassApp 与 ImGui 上下文
        _cassApp->cancel_async_tasks();
        _cassApp->wait_async_tasks();
        _cassApp.reset();
    }
    if (_metalBackendReady) {
        ImGui_ImplMetal_Shutdown();
        _metalBackendReady = false;
    }
    if (_osxBackendReady) {
        ImGui_ImplOSX_Shutdown();
        _osxBackendReady = false;
    }
    if (_imguiContextCreated) {
        ImGui::DestroyContext();
        _imguiContextCreated = false;
    }
    self.commandQueue = nil;
    self.device = nil;
}

- (void)setupMenuBar {
    NSMenu* mainMenu = [[NSMenu alloc] init];
    NSMenuItem* appMenuItem = [[NSMenuItem alloc] init];
    [mainMenu addItem:appMenuItem];
    NSMenu* appMenu = [[NSMenu alloc] init];
    NSMenuItem* hideItem = [[NSMenuItem alloc] initWithTitle:@"隐藏 TIN 土方工作站"
                                                      action:@selector(hide:)
                                               keyEquivalent:@"h"];
    NSMenuItem* quitItem = [[NSMenuItem alloc] initWithTitle:@"退出 TIN 土方工作站"
                                                      action:@selector(terminate:)
                                               keyEquivalent:@"q"];
    [appMenu addItem:hideItem];
    [appMenu addItem:[NSMenuItem separatorItem]];
    [appMenu addItem:quitItem];
    [appMenuItem setSubmenu:appMenu];
    [NSApp setMainMenu:mainMenu];
}

- (void)applicationDidFinishLaunching:(NSNotification*)notification {
    (void)notification;
    [self setupMenuBar];

    self.device = MTLCreateSystemDefaultDevice();
    if (!self.device) {
        NSLog(@"Metal device creation failed.");
        [NSApp terminate:nil];
        return;
    }
    self.commandQueue = [self.device newCommandQueue];
    if (!self.commandQueue) {
        NSLog(@"Metal command queue creation failed.");
        [self shutdownResources];
        [NSApp terminate:nil];
        return;
    }

    NSRect frame = NSMakeRect(0, 0, 1440, 900);
    NSWindowStyleMask style = NSWindowStyleMaskTitled |
                              NSWindowStyleMaskClosable |
                              NSWindowStyleMaskMiniaturizable |
                              NSWindowStyleMaskResizable;
    self.window = [[NSWindow alloc] initWithContentRect:frame
                                              styleMask:style
                                                backing:NSBackingStoreBuffered
                                                  defer:NO];
    NSString* winTitle = [NSString stringWithFormat:@"TIN 土方算量工作站 — 南方CASS工程版 (v%s)", tin::TIN_CASS_VERSION_STR];
    [self.window setTitle:winTitle];
    [self.window setContentMinSize:NSMakeSize(640, 420)];
    [self.window setAppearance:[NSAppearance appearanceNamed:NSAppearanceNameDarkAqua]];
    [self.window setDelegate:self];
    [self.window center];

    const tin::ui::ThemePalette& initPal = tin::ui::theme_palette(true);
    self.mtkView = [[MTKView alloc] initWithFrame:frame device:self.device];
    self.mtkView.colorPixelFormat = MTLPixelFormatBGRA8Unorm;
    self.mtkView.clearColor = MTLClearColorMake(initPal.window_bg.x, initPal.window_bg.y, initPal.window_bg.z, 1.0);
    self.mtkView.autoResizeDrawable = YES;
    self.mtkView.preferredFramesPerSecond = 60;
    self.mtkView.enableSetNeedsDisplay = NO;
    self.mtkView.paused = NO;
    self.mtkView.delegate = self;

    [self.window setContentView:self.mtkView];
    [self.window makeFirstResponder:self.mtkView];
    [self syncDrawableScaleForView:self.mtkView];

    try {
        IMGUI_CHECKVERSION();
        ImGui::CreateContext();
        _imguiContextCreated = true;
        ImGuiIO& io = ImGui::GetIO();
        io.ConfigFlags |= ImGuiConfigFlags_NavEnableKeyboard;
        io.IniFilename = nullptr;

        // 按本机可用显示器最大 Retina 倍率栅格化字体图集，跨 1x/2x 显示器拖拽不模糊且无需运行时重建字体指针
        const float rasterDensity = max_available_backing_scale(self.window);
        tin::ui::ThemeFonts fonts = tin::ui::setup_imgui_fonts_and_style(1.0f, rasterDensity);

        if (!ImGui_ImplOSX_Init(self.mtkView)) {
            NSLog(@"ImGui_ImplOSX_Init failed.");
            [self shutdownResources];
            [NSApp terminate:nil];
            return;
        }
        _osxBackendReady = true;

        if (!ImGui_ImplMetal_Init(self.device)) {
            NSLog(@"ImGui_ImplMetal_Init failed.");
            [self shutdownResources];
            [NSApp terminate:nil];
            return;
        }
        _metalBackendReady = true;

        _cassApp = std::make_unique<tin::ui::CassApp>((__bridge void*)self.window, fonts);
        if (!_demoFile.empty()) {
            std::error_code ec;
            if (std::filesystem::exists(std::filesystem::path(_demoFile), ec) && !ec) {
                if (is_project_json_path(_demoFile)) {
                    if (_cassApp->load_project_from_path(_demoFile)) {
                        _cassApp->zoom_extents();
                        _cassApp->set_inspector_tab(2);
                    }
                } else if (_cassApp->load_points_from_path(_demoFile)) {
                    double target_h = 50.0;
                    if (!(_cassApp->min_z() < target_h && target_h < _cassApp->max_z())) {
                        target_h = std::round(_cassApp->avg_z() * 100.0) / 100.0;
                    }
                    _cassApp->set_design_elevation(target_h);
                    _cassApp->generate_rect_boundary(0.0);
                    _cassApp->enable_grid_check(true, 15.0);
                    _cassApp->enable_contours(true, 0.0);
                    _cassApp->run_calculation();
                    _cassApp->generate_quick_profile(true);
                    _cassApp->compute_haul_action();
                    _cassApp->zoom_extents();
                    _cassApp->set_inspector_tab(2);
                }
            }
        }
        [self syncThemeAndWindowState];
    } catch (const std::exception& e) {
        NSLog(@"Application startup failed: %s", e.what());
        [self shutdownResources];
        [NSApp terminate:nil];
        return;
    } catch (...) {
        NSLog(@"Application startup failed with unknown exception.");
        [self shutdownResources];
        [NSApp terminate:nil];
        return;
    }

    _imguiReady = true;

    [self.window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
}

- (void)windowDidMiniaturize:(NSNotification*)notification {
    (void)notification;
    if (self.mtkView) {
        self.mtkView.paused = YES;
    }
}

- (void)windowDidDeminiaturize:(NSNotification*)notification {
    (void)notification;
    if (self.mtkView && _imguiReady) {
        [self syncDrawableScaleForView:self.mtkView];
        self.mtkView.paused = NO;
    }
}

- (void)windowDidChangeBackingProperties:(NSNotification*)notification {
    (void)notification;
    if (self.mtkView) {
        [self syncDrawableScaleForView:self.mtkView];
    }
}

- (BOOL)windowShouldClose:(NSWindow*)sender {
    (void)sender;
    return [self confirmExitIfNeeded];
}

- (void)windowWillClose:(NSNotification*)notification {
    (void)notification;
    [self shutdownResources];
}

- (void)mtkView:(MTKView*)view drawableSizeWillChange:(CGSize)size {
    (void)size;
    if (view && view.window && view.layer) {
        view.layer.contentsScale = static_cast<CGFloat>(sanitize_backing_scale(view.window.backingScaleFactor, 1.0f));
    }
}

- (void)drawInMTKView:(MTKView*)view {
    if (!_imguiReady || _shutdownDone || !self.commandQueue || !view || !view.window) return;
    if (self.window && [self.window isMiniaturized]) return;
    if (view.bounds.size.width <= 0.0 || view.bounds.size.height <= 0.0) return;
    if (view.drawableSize.width <= 0.0 || view.drawableSize.height <= 0.0) return;
    if (view.window.backingScaleFactor <= 0.0) return;

    @autoreleasepool {
        [self syncThemeAndWindowState];

        MTLRenderPassDescriptor* renderPassDescriptor = view.currentRenderPassDescriptor;
        id<CAMetalDrawable> drawable = view.currentDrawable;
        if (!renderPassDescriptor || !drawable || !drawable.texture) return;

        const CGFloat bw = view.bounds.size.width;
        const CGFloat bh = view.bounds.size.height;
        const CGFloat dw = static_cast<CGFloat>(drawable.texture.width);
        const CGFloat dh = static_cast<CGFloat>(drawable.texture.height);
        if (dw <= 0.0 || dh <= 0.0) return;

        id<MTLCommandBuffer> commandBuffer = [self.commandQueue commandBuffer];
        if (!commandBuffer) return;

        ImGui_ImplMetal_NewFrame(renderPassDescriptor);
        ImGui_ImplOSX_NewFrame(view);

        // 实时对齐逻辑尺寸与实际 Metal drawable 像素倍率，防止实时缩放或跨屏切换产生视口拉伸/裁剪
        ImGuiIO& io = ImGui::GetIO();
        io.DisplaySize = ImVec2(static_cast<float>(bw), static_cast<float>(bh));
        io.DisplayFramebufferScale = ImVec2(static_cast<float>(dw / bw), static_cast<float>(dh / bh));
        if (!std::isfinite(io.DeltaTime) || io.DeltaTime <= 0.0f) {
            io.DeltaTime = 1.0f / 60.0f;
        }

        ImGui::NewFrame();

        if (_cassApp) {
            try {
                _cassApp->render();
            } catch (const std::exception& e) {
                NSLog(@"Unhandled exception in CassApp::render(): %s", e.what());
            } catch (...) {
                NSLog(@"Unhandled unknown exception in CassApp::render().");
            }
        }

        // 若本帧内切换了深浅主题或修改了工程脏状态，立即同步窗口外观与未保存小圆点
        [self syncThemeAndWindowState];

        ImGui::Render();
        ImDrawData* drawData = ImGui::GetDrawData();

        id<MTLRenderCommandEncoder> renderEncoder =
            [commandBuffer renderCommandEncoderWithDescriptor:renderPassDescriptor];
        if (!renderEncoder) return;

        [renderEncoder pushDebugGroup:@"TIN-CASS ImGui"];
        if (drawData) {
            ImGui_ImplMetal_RenderDrawData(drawData, commandBuffer, renderEncoder);
        }
        [renderEncoder popDebugGroup];
        [renderEncoder endEncoding];

        [commandBuffer presentDrawable:drawable];
        [commandBuffer commit];
    }
}

- (BOOL)application:(NSApplication*)sender openFile:(NSString*)filename {
    (void)sender;
    if (!filename || filename.length == 0) return NO;
    const char* utf8 = [filename UTF8String];
    if (!utf8 || !*utf8) return NO;
    const std::string path(utf8);
    if (!_cassApp) {
        _demoFile = path;
        return YES;
    }
    if (is_project_json_path(path)) {
        if (_cassApp->load_project_from_path(path)) {
            _cassApp->zoom_extents();
            _cassApp->set_inspector_tab(2);
            [self syncThemeAndWindowState];
            return YES;
        }
        return NO;
    }
    if (_cassApp->load_points_from_path(path)) {
        _cassApp->zoom_extents();
        [self syncThemeAndWindowState];
        return YES;
    }
    return NO;
}

- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication*)sender {
    (void)sender;
    return [self confirmExitIfNeeded] ? NSTerminateNow : NSTerminateCancel;
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication*)sender {
    (void)sender;
    return YES;
}

- (void)applicationWillTerminate:(NSNotification*)notification {
    (void)notification;
    [self shutdownResources];
}

@end

int main(int argc, const char* argv[]) {
    try {
        std::string demo_file;
        for (int i = 1; i < argc; ++i) {
            if (!argv || !argv[i]) continue;
            std::string a = argv[i];
            if (a == "--demo" && i + 1 < argc && argv[i + 1]) {
                demo_file = argv[++i];
            } else if (!a.empty() && a[0] != '-' && demo_file.empty()) {
                demo_file = a;
            }
        }
        if (demo_file.empty()) {
            std::error_code ec;
            std::filesystem::path cwd = std::filesystem::current_path(ec);
            std::filesystem::path exe_dir;
            if (argc > 0 && argv && argv[0]) {
                exe_dir = std::filesystem::path(argv[0]).parent_path();
            }
            std::filesystem::path candidates[] = {
                ec ? std::filesystem::path("test_data_1000.xlsx") : (cwd / "test_data_1000.xlsx"),
                exe_dir / "test_data_1000.xlsx",
                exe_dir / "../Resources/test_data_1000.xlsx",
                exe_dir / "../../test_data_1000.xlsx",
            };
            for (const auto& cand : candidates) {
                std::error_code exists_ec;
                if (!cand.empty() && std::filesystem::exists(cand, exists_ec) && !exists_ec) {
                    demo_file = cand.string();
                    break;
                }
            }
        }

        @autoreleasepool {
            [NSApplication sharedApplication];
            [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
            TinAppDelegate* delegate = [[TinAppDelegate alloc] initWithDemoFile:demo_file];
            [NSApp setDelegate:delegate];
            [NSApp run];
        }
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "TIN Earthwork macOS fatal error: %s\n", e.what());
        return 1;
    } catch (...) {
        std::fprintf(stderr, "TIN Earthwork macOS fatal unknown error.\n");
        return 1;
    }
}
