#import <Cocoa/Cocoa.h>

#include <optional>
#include <string>

namespace tin::ui {

std::optional<std::string> macos_open_file_dialog(const std::string& title) {
    @autoreleasepool {
        NSOpenPanel* panel = [NSOpenPanel openPanel];
        [panel setCanChooseFiles:YES];
        [panel setCanChooseDirectories:NO];
        [panel setAllowsMultipleSelection:NO];
        if (!title.empty()) {
            [panel setTitle:[NSString stringWithUTF8String:title.c_str()]];
        }
        if ([panel runModal] == NSModalResponseOK) {
            NSURL* url = [[panel URLs] firstObject];
            if (url && [url path]) {
                const char* utf8 = [[url path] UTF8String];
                if (utf8) return std::string(utf8);
            }
        }
    }
    return std::nullopt;
}

std::optional<std::string> macos_save_file_dialog(const std::string& title,
                                                  const std::string& default_name) {
    @autoreleasepool {
        NSSavePanel* panel = [NSSavePanel savePanel];
        if (!title.empty()) {
            [panel setTitle:[NSString stringWithUTF8String:title.c_str()]];
        }
        if (!default_name.empty()) {
            [panel setNameFieldStringValue:[NSString stringWithUTF8String:default_name.c_str()]];
        }
        if ([panel runModal] == NSModalResponseOK) {
            NSURL* url = [panel URL];
            if (url && [url path]) {
                const char* utf8 = [[url path] UTF8String];
                if (utf8) return std::string(utf8);
            }
        }
    }
    return std::nullopt;
}

void macos_terminate_app() {
    @autoreleasepool {
        [NSApp terminate:nil];
    }
}

} // namespace tin::ui
