#import "PythonBridge.h"
#import <Python/Python.h>

static NSError *BridgeError(NSString *message) {
    return [NSError errorWithDomain:@"StudyPython" code:1
                           userInfo:@{NSLocalizedDescriptionKey: message}];
}

static void ReleaseBrowser(PyObject *capsule) {
    void *pointer = PyCapsule_GetPointer(capsule, "StudyBrowser");
    if (pointer != NULL) CFRelease(pointer);
}

static PyObject *CallBrowserWithPool(PyObject *capsule, PyObject *arguments) {
    const char *json;
    double timeout;
    if (!PyArg_ParseTuple(arguments, "sd", &json, &timeout)) return NULL;
    StudyBrowserHandler handler = (__bridge StudyBrowserHandler)PyCapsule_GetPointer(capsule, "StudyBrowser");
    NSString *request = [NSString stringWithUTF8String:json];
    dispatch_semaphore_t finished = dispatch_semaphore_create(0);
    __block NSString *response;
    long wait;
    Py_BEGIN_ALLOW_THREADS
    handler(request, ^(NSString *result) {
        response = result;
        dispatch_semaphore_signal(finished);
    });
    wait = dispatch_semaphore_wait(finished, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(timeout * NSEC_PER_SEC)));
    Py_END_ALLOW_THREADS
    if (wait != 0) {
        PyErr_SetString(PyExc_TimeoutError, "iOS 网页响应超时。");
        return NULL;
    }
    if (response == nil) {
        PyErr_SetString(PyExc_RuntimeError, "当前网页已离开或操作不可用。");
        return NULL;
    }
    return PyUnicode_FromString(response.UTF8String);
}

static PyObject *CallBrowser(PyObject *capsule, PyObject *arguments) {
    @autoreleasepool {
        return CallBrowserWithPool(capsule, arguments);
    }
}

static PyMethodDef BrowserMethod = {"browser", CallBrowser, METH_VARARGS, NULL};

static NSError *StartPython(void) {
    NSURL *python = [NSBundle.mainBundle.resourceURL URLByAppendingPathComponent:@"python"];
    NSURL *support = [NSFileManager.defaultManager URLsForDirectory:NSApplicationSupportDirectory
                                                         inDomains:NSUserDomainMask].firstObject;
    if (python == nil || support == nil) {
        return BridgeError(@"找不到 Python 运行环境。");
    }
    setenv("XXTCRACKED_USER_ROOT", support.fileSystemRepresentation, 1);
    NSURL *certificates = [python URLByAppendingPathComponent:@"cacert.pem"];
    setenv("SSL_CERT_FILE", certificates.fileSystemRepresentation, 1);

    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.write_bytecode = 0;
    config.install_signal_handlers = 0;
    config.module_search_paths_set = 1;
    PyStatus status = PyConfig_SetBytesString(&config, &config.home, python.fileSystemRepresentation);
    for (NSString *component in @[@"lib/python3.13", @"lib/python3.13/lib-dynload", @"app"]) {
        if (PyStatus_Exception(status)) break;
        NSURL *directory = [python URLByAppendingPathComponent:component];
        wchar_t *path = Py_DecodeLocale(directory.fileSystemRepresentation, NULL);
        if (path == NULL) {
            status = PyStatus_NoMemory();
            break;
        }
        status = PyWideStringList_Append(&config.module_search_paths, path);
        PyMem_RawFree(path);
    }
    if (!PyStatus_Exception(status)) {
        status = Py_InitializeFromConfig(&config);
    }
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) {
        NSLog(@"Python initialization failed: %s", status.err_msg ?: "unknown error");
        return BridgeError(@"无法启动 Python 后端。");
    }
    PyEval_SaveThread();
    return nil;
}

NSString *StudyPythonCall(NSString *request, NSError **error) {
    return StudyPythonCallWithBrowser(request, nil, error);
}

NSString *StudyPythonCallWithBrowser(NSString *request, StudyBrowserHandler browser, NSError **error) {
    static dispatch_once_t once;
    static NSError *startupError;
    dispatch_once(&once, ^{ startupError = StartPython(); });
    if (startupError != nil) {
        if (error != NULL) *error = startupError;
        return nil;
    }

    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *module = PyImport_ImportModule("ios_backend");
    PyObject *result = NULL;
    if (module && browser) {
        void *pointer = (__bridge_retained void *)[browser copy];
        PyObject *capsule = PyCapsule_New(pointer, "StudyBrowser", ReleaseBrowser);
        if (!capsule) CFRelease(pointer);
        PyObject *callback = capsule ? PyCFunction_New(&BrowserMethod, capsule) : NULL;
        if (callback) result = PyObject_CallMethod(module, "dispatch", "sO", request.UTF8String, callback);
        Py_XDECREF(callback);
        Py_XDECREF(capsule);
    } else if (module) {
        result = PyObject_CallMethod(module, "dispatch", "s", request.UTF8String);
    }
    const char *text = result ? PyUnicode_AsUTF8(result) : NULL;
    NSString *response = text ? [NSString stringWithUTF8String:text] : nil;
    if (response == nil) {
        // Exceptions can contain request data; do not print them.
        PyErr_Clear();
        if (error != NULL) *error = BridgeError(@"Python 后端未能完成请求。");
    }
    Py_XDECREF(result);
    Py_XDECREF(module);
    PyGILState_Release(gil);
    return response;
}
