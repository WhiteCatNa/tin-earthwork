#import <Cocoa/Cocoa.h>
#import <Metal/Metal.h>
#import <MetalKit/MetalKit.h>

#include "imgui.h"
#include "backends/imgui_impl_metal.h"
#include "backends/imgui_impl_osx.h"

#include "core/version.hpp"
#include "io/io.hpp"
#include "ui/app.hpp"
#include "ui/theme.hpp"

#include <cmath>
#include <filesystem>
#include <memory>
#include <string>

@interface TinAppDelegate : NSObject <NSApplicationDelegate, NSWindowDelegate, MTKViewDelegate>
@property (nonatomic, strong) NSWindow* window;
@property (nonatomic, strong) MTKView* mtkView;
@property (nonatomic, strong) id<MTLDevice> device;
@property (nonatomic, strong) id<MTLCommandQueue> commandQueue;
@end

@implementation TinAppDelegate {
    std::unique_ptr<tin::ui::CassApp> _cassApp;
    std::string _demoFile;
    bool _imguiReady;
}

- (instancetype)initWithDemoFile:(const std::string&)demoFile {
    self = [super init];
    if (self) {
        _demoFile = demoFile;
        _imguiReady = false;
    }
    return self;
}

- (void)setupMenuBar {
    NSMenu* mainMenu = [[NSMenu alloc] init];
    NSMenuItem* appMenuItem = [[NSMenuItem alloc] init];
    [mainMenu addItem:appMenuItem];
    NSMenu* appMenu = [[NSMenu alloc] init];
    NSMenuItem* quitItem = [[NSMenuItem alloc] initWithTitle:@"退出 TIN 土方工作站"
                                                      action:@selector(terminate:)
                                               keyEquivalent:@"q"];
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
    [self.window setAppearance:[NSAppearance appearanceNamed:NSAppearanceNameDarkAqua]];
    [self.window setDelegate:self];
    [self.window center];

    self.mtkView = [[MTKView alloc] initWithFrame:frame device:self.device];
    self.mtkView.colorPixelFormat = MTLPixelFormatBGRA8Unorm;
    self.mtkView.clearColor = MTLClearColorMake(0x1B / 255.0, 0x1D / 255.0, 0x21 / 255.0, 1.0);
    self.mtkView.preferredFramesPerSecond = 60;
    self.mtkView.enableSetNeedsDisplay = NO;
    self.mtkView.paused = NO;
    self.mtkView.delegate = self;

    [self.window setContentView:self.mtkView];
    [self.window makeFirstResponder:self.mtkView];

    IMGUI_CHECKVERSION();
    ImGui::CreateContext();
    ImGuiIO& io = ImGui::GetIO();
    io.ConfigFlags |= ImGuiConfigFlags_NavEnableKeyboard;
    io.IniFilename = nullptr;

    float backingScale = static_cast<float>(self.window.backingScaleFactor > 0.0 ? self.window.backingScaleFactor : 2.0);
    tin::ui::ThemeFonts fonts = tin::ui::setup_imgui_fonts_and_style(1.0f, backingScale);

    ImGui_ImplOSX_Init(self.mtkView);
    ImGui_ImplMetal_Init(self.device);

    _cassApp = std::make_unique<tin::ui::CassApp>((__bridge void*)self.window, fonts);
    if (!_demoFile.empty() && std::filesystem::exists(_demoFile)) {
        if (_cassApp->load_points_from_path(_demoFile)) {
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

    _imguiReady = true;

    [self.window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
}

- (void)mtkView:(MTKView*)view drawableSizeWillChange:(CGSize)size {
    (void)view;
    (void)size;
}

- (void)drawInMTKView:(MTKView*)view {
    if (!_imguiReady) return;

    MTLRenderPassDescriptor* renderPassDescriptor = view.currentRenderPassDescriptor;
    id<CAMetalDrawable> drawable = view.currentDrawable;
    if (!renderPassDescriptor || !drawable) return;

    id<MTLCommandBuffer> commandBuffer = [self.commandQueue commandBuffer];

    ImGui_ImplMetal_NewFrame(renderPassDescriptor);
    ImGui_ImplOSX_NewFrame(view);
    ImGui::NewFrame();

    if (_cassApp) {
        _cassApp->render();
    }

    ImGui::Render();
    ImDrawData* drawData = ImGui::GetDrawData();

    id<MTLRenderCommandEncoder> renderEncoder =
        [commandBuffer renderCommandEncoderWithDescriptor:renderPassDescriptor];
    [renderEncoder pushDebugGroup:@"TIN-CASS ImGui"];
    ImGui_ImplMetal_RenderDrawData(drawData, commandBuffer, renderEncoder);
    [renderEncoder popDebugGroup];
    [renderEncoder endEncoding];

    [commandBuffer presentDrawable:drawable];
    [commandBuffer commit];
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication*)sender {
    (void)sender;
    return YES;
}

- (void)applicationWillTerminate:(NSNotification*)notification {
    (void)notification;
    if (_imguiReady) {
        _imguiReady = false;
        _cassApp.reset();
        ImGui_ImplMetal_Shutdown();
        ImGui_ImplOSX_Shutdown();
        ImGui::DestroyContext();
    }
}

@end

int main(int argc, const char* argv[]) {
    std::string demo_file;
    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if (a == "--demo" && i + 1 < argc) {
            demo_file = argv[++i];
        } else if (!a.empty() && a[0] != '-' && demo_file.empty()) {
            demo_file = a;
        }
    }
    if (demo_file.empty()) {
        std::filesystem::path exe_dir = std::filesystem::path(argv[0]).parent_path();
        std::filesystem::path candidates[] = {
            std::filesystem::current_path() / "test_data_1000.xlsx",
            exe_dir / "test_data_1000.xlsx",
            exe_dir / "../Resources/test_data_1000.xlsx",
            exe_dir / "../../test_data_1000.xlsx",
        };
        for (const auto& cand : candidates) {
            if (std::filesystem::exists(cand)) {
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
}
