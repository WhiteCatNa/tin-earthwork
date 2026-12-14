#import <Cocoa/Cocoa.h>

#include <optional>
#include <string>

namespace tin::ui {

namespace {

NSString* utf8_to_nsstring(const std::string& s) {
    if (s.empty()) return nil;
    return [[NSString alloc] initWithBytes:s.data()
                                    length:s.size()
                                  encoding:NSUTF8StringEncoding];
}

std::optional<std::string> url_to_utf8_path(NSURL* url) {
    if (!url || ![url isFileURL]) return std::nullopt;
    const char* fs_path = [url fileSystemRepresentation];
    if (fs_path && fs_path[0] != '\0') {
        return std::string(fs_path);
    }
    NSString* path = [url path];
    if (path) {
        const char* utf8 = [path UTF8String];
        if (utf8 && utf8[0] != '\0') {
            return std::string(utf8);
        }
    }
    return std::nullopt;
}

} // namespace

std::optional<std::string> macos_open_file_dialog(const std::string& title) {
    if (![NSThread isMainThread]) return std::nullopt;
    @autoreleasepool {
        NSWindow* prevKey = NSApp ? [NSApp keyWindow] : nil;
        std::optional<std::string> chosen;
        @try {
            NSOpenPanel* panel = [NSOpenPanel openPanel];
            [panel setCanChooseFiles:YES];
            [panel setCanChooseDirectories:NO];
            [panel setAllowsMultipleSelection:NO];
            [panel setResolvesAliases:YES];
            if (NSString* ns_title = utf8_to_nsstring(title)) {
                [panel setTitle:ns_title];
            }
            if ([panel runModal] == NSModalResponseOK) {
                chosen = url_to_utf8_path([[panel URLs] firstObject]);
            }
        } @catch (NSException* ex) {
            NSLog(@"macos_open_file_dialog exception: %@", ex);
        }
        if (prevKey) {
            [prevKey makeKeyAndOrderFront:nil];
        }
        return chosen;
    }
}

std::optional<std::string> macos_save_file_dialog(const std::string& title,
                                                  const std::string& default_name) {
    if (![NSThread isMainThread]) return std::nullopt;
    @autoreleasepool {
        NSWindow* prevKey = NSApp ? [NSApp keyWindow] : nil;
        std::optional<std::string> chosen;
        @try {
            NSSavePanel* panel = [NSSavePanel savePanel];
            [panel setCanCreateDirectories:YES];
            [panel setExtensionHidden:NO];
            [panel setCanSelectHiddenExtension:YES];
            if (NSString* ns_title = utf8_to_nsstring(title)) {
                [panel setTitle:ns_title];
            }
            if (NSString* ns_name = utf8_to_nsstring(default_name)) {
                [panel setNameFieldStringValue:ns_name];
            }
            if ([panel runModal] == NSModalResponseOK) {
                chosen = url_to_utf8_path([panel URL]);
            }
        } @catch (NSException* ex) {
            NSLog(@"macos_save_file_dialog exception: %@", ex);
        }
        if (prevKey) {
            [prevKey makeKeyAndOrderFront:nil];
        }
        return chosen;
    }
}

void macos_terminate_app() {
    @autoreleasepool {
        @try {
            if ([NSThread isMainThread]) {
                if (NSApp) [NSApp terminate:nil];
            } else {
                dispatch_async(dispatch_get_main_queue(), ^{
                    if (NSApp) [NSApp terminate:nil];
                });
            }
        } @catch (NSException* ex) {
            NSLog(@"macos_terminate_app exception: %@", ex);
        }
    }
}

} // namespace tin::ui
