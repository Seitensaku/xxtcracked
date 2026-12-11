/* Native macOS arm64 launcher linked against the latest macOS SDK (26/27+) so AppKit
 * activates the genuine Liquid Glass design system instead of macOS 15 compatibility mode.
 *
 * Mirrors launcher/Launcher.cs on Windows:
 * - Zero dependency on system Python (loads bundled runtime_macos/lib/libpython3.12.dylib)
 * - Works both inside an .app bundle (Contents/MacOS/xxtcracked) and at repo root (./xxtcracked-mac)
 * - Forwards all CLI arguments transparently to app.py
 */

#import <Foundation/Foundation.h>
#include <dlfcn.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef int (*py_bytes_main_fn)(int argc, char **argv);

static void prepend_path_env(void) {
    const char *home = getenv("HOME");
    const char *old_path = getenv("PATH");
    NSMutableString *new_path = [NSMutableString stringWithString:@"/opt/homebrew/bin:/usr/local/bin"];
    if (home && home[0]) {
        [new_path appendFormat:@":%s/.local/bin", home];
    }
    if (old_path && old_path[0]) {
        [new_path appendFormat:@":%s", old_path];
    }
    setenv("PATH", new_path.UTF8String, 1);
}

int main(int argc, char **argv) {
    @autoreleasepool {
        NSString *exePath = [[NSProcessInfo processInfo] arguments].firstObject;
        NSString *resolvedExe = [[NSURL fileURLWithPath:exePath] URLByResolvingSymlinksInPath].path;
        NSString *exeDir = [resolvedExe stringByDeletingLastPathComponent];

        NSFileManager *fm = [NSFileManager defaultManager];
        NSString *baseDir = nil;
        BOOL inAppBundle = NO;

        // 1. Inside .app bundle: Contents/MacOS/xxtcracked -> Contents/Resources/
        NSString *bundleRes = [[exeDir stringByDeletingLastPathComponent] stringByAppendingPathComponent:@"Resources"];
        if ([fm fileExistsAtPath:[bundleRes stringByAppendingPathComponent:@"app.py"]] &&
            [fm fileExistsAtPath:[bundleRes stringByAppendingPathComponent:@"runtime_macos/lib/libpython3.12.dylib"]]) {
            baseDir = bundleRes;
            inAppBundle = YES;
        } else if ([fm fileExistsAtPath:[exeDir stringByAppendingPathComponent:@"app.py"]] &&
                   [fm fileExistsAtPath:[exeDir stringByAppendingPathComponent:@"runtime_macos/lib/libpython3.12.dylib"]]) {
            // 2. Repo root portable binary: ./xxtcracked-mac
            baseDir = exeDir;
        } else {
            fprintf(stderr, "[xxtcracked] 未找到 app.py 或 runtime_macos/lib/libpython3.12.dylib\n");
            return 1;
        }

        NSString *runtimeDir = [baseDir stringByAppendingPathComponent:@"runtime_macos"];
        NSString *dylibPath = [runtimeDir stringByAppendingPathComponent:@"lib/libpython3.12.dylib"];
        NSString *appPyPath = [baseDir stringByAppendingPathComponent:@"app.py"];

        prepend_path_env();
        setenv("PYTHONHOME", runtimeDir.UTF8String, 1);
        setenv("PYTHONNOUSERSITE", "1", 1);
        setenv("PYTHONDONTWRITEBYTECODE", "1", 1);

        if (inAppBundle && (!getenv("XXTCRACKED_USER_ROOT") || getenv("XXTCRACKED_USER_ROOT")[0] == '\0')) {
            const char *home = getenv("HOME");
            if (home && home[0]) {
                NSString *userRoot = [[NSString stringWithUTF8String:home]
                    stringByAppendingPathComponent:@"Library/Application Support/xxtcracked"];
                [fm createDirectoryAtPath:userRoot withIntermediateDirectories:YES attributes:nil error:nil];
                setenv("XXTCRACKED_USER_ROOT", userRoot.UTF8String, 1);
            }
        }

        void *handle = dlopen(dylibPath.UTF8String, RTLD_NOW | RTLD_GLOBAL);
        if (!handle) {
            fprintf(stderr, "[xxtcracked] 无法加载 Python 运行库 %s: %s\n", dylibPath.UTF8String, dlerror());
            return 1;
        }

        py_bytes_main_fn py_main = (py_bytes_main_fn)dlsym(handle, "Py_BytesMain");
        if (!py_main) {
            fprintf(stderr, "[xxtcracked] 未找到 Py_BytesMain 符号: %s\n", dlerror());
            return 1;
        }

        // Build argv: [python_exe_placeholder, "-B", app.py, <original user args...>]
        int py_argc = argc + 2;
        char **py_argv = (char **)calloc((size_t)(py_argc + 1), sizeof(char *));
        NSString *pyExePath = [runtimeDir stringByAppendingPathComponent:@"bin/python3"];
        py_argv[0] = strdup(pyExePath.UTF8String);
        py_argv[1] = strdup("-B");
        py_argv[2] = strdup(appPyPath.UTF8String);
        for (int i = 1; i < argc; i++) {
            py_argv[i + 2] = argv[i];
        }

        int rc = py_main(py_argc, py_argv);
        free(py_argv[0]);
        free(py_argv[1]);
        free(py_argv[2]);
        free(py_argv);
        return rc;
    }
}
