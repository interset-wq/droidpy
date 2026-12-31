#include <jni.h>
#include <Python.h>
#include <android/log.h>
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "droidpy_bridge_internal.h"

#define TAG "DroidpyBridge"

static int initialized = 0;
static JavaVM *g_vm = NULL;

#define JNI_DEL(env, ref) do { if ((ref) != NULL) { (*env)->DeleteLocalRef((env), (ref)); } } while (0)
#define IsInstanceOf(env, obj, cls) ((*env)->IsInstanceOf((env), (obj), (cls)))

JNIEXPORT jint JNICALL JNI_OnLoad(JavaVM *vm, void *reserved) {
    (void) reserved;
    g_vm = vm;
    return JNI_VERSION_1_6;
}

static void throw_runtime(JNIEnv *env, const char *class_name, const char *message) {
    jclass cls = (*env)->FindClass(env, class_name);
    if (cls != NULL) {
        (*env)->ThrowNew(env, cls, message ? message : "");
    }
}

static void format_python_error(char *buffer, size_t size, const char *prefix) {
    PyObject *exc_type = NULL;
    PyObject *exc_value = NULL;
    PyObject *exc_tb = NULL;
    PyErr_Fetch(&exc_type, &exc_value, &exc_tb);
    PyErr_NormalizeException(&exc_type, &exc_value, &exc_tb);
    const char *type_text = "Exception";
    const char *value_text = "";
    PyObject *type_name = exc_type ? PyObject_Str(exc_type) : NULL;
    if (type_name != NULL) {
        const char *text = PyUnicode_AsUTF8(type_name);
        if (text != NULL) {
            type_text = text;
        }
    }
    PyObject *value_name = exc_value ? PyObject_Str(exc_value) : NULL;
    if (value_name != NULL) {
        const char *text = PyUnicode_AsUTF8(value_name);
        if (text != NULL) {
            value_text = text;
        }
    }
    snprintf(buffer, size, "%s: %s: %s", prefix ? prefix : "Python error", type_text, value_text);
    Py_XDECREF(type_name);
    Py_XDECREF(value_name);
    Py_XDECREF(exc_type);
    Py_XDECREF(exc_value);
    Py_XDECREF(exc_tb);
    PyErr_Clear();
}

static int preload_boot_extension(const char *native_dir) {
    /*
     * Android release installs only extract native libraries whose basename
     * starts with "lib" (and ends with ".so"). Our extension modules use
     * libdroidpy_ext_<module><EXT_SUFFIX>, but CPython itself needs zlib to
     * import encodings from the compressed stdlib zip before droidpy_loader
     * can register the custom finder. Load zlib and register it as a builtin
     * module before Py_InitializeFromConfig.
     */
    DIR *dir = opendir(native_dir);
    if (dir == NULL) {
        __android_log_print(ANDROID_LOG_WARN, TAG,
                "cannot open native dir %s for zlib preload: errno=%d", native_dir, errno);
        return 0;
    }
    const char *prefix = "libdroidpy_ext_zlib.";
    size_t prefix_len = strlen(prefix);
    struct dirent *entry;
    while ((entry = readdir(dir)) != NULL) {
        const char *name = entry->d_name;
        size_t name_len = strlen(name);
        if (name_len <= prefix_len + 3 || strncmp(name, prefix, prefix_len) != 0 ||
                strcmp(name + name_len - 3, ".so") != 0) {
            continue;
        }
        char path[2048];
        int written = snprintf(path, sizeof(path), "%s/%s", native_dir, name);
        if (written <= 0 || (size_t) written >= sizeof(path)) {
            continue;
        }
        void *handle = dlopen(path, RTLD_NOW | RTLD_LOCAL);
        if (handle == NULL) {
            __android_log_print(ANDROID_LOG_WARN, TAG, "zlib dlopen failed: %s",
                    dlerror() ? dlerror() : "unknown error");
            continue;
        }
        typedef PyObject *(*initfunc)(void);
        initfunc init = (initfunc) dlsym(handle, "PyInit_zlib");
        if (init == NULL) {
            __android_log_print(ANDROID_LOG_WARN, TAG, "PyInit_zlib symbol missing in %s", path);
            dlclose(handle);
            continue;
        }
        if (PyImport_AppendInittab("zlib", init) < 0) {
            __android_log_print(ANDROID_LOG_WARN, TAG, "PyImport_AppendInittab(zlib) failed");
            dlclose(handle);
            continue;
        }
        closedir(dir);
        return 1;
    }
    closedir(dir);
    __android_log_print(ANDROID_LOG_WARN, TAG, "no libdroidpy_ext_zlib.*.so found in %s", native_dir);
    return 0;
}

static void start_runtime_common(
        JNIEnv *env, jclass cls, jstring payload_dir, jstring native_library_dir) {
    (void) cls;
    if (initialized) {
        return;
    }
    if (payload_dir == NULL || native_library_dir == NULL) {
        throw_runtime(env, "java/lang/IllegalArgumentException",
                "payloadDir and nativeLibraryDir are required");
        return;
    }
    const char *payload_utf8 = (*env)->GetStringUTFChars(env, payload_dir, NULL);
    const char *native_utf8 = (*env)->GetStringUTFChars(env, native_library_dir, NULL);
    char stdlib_zip[2048];
    snprintf(stdlib_zip, sizeof(stdlib_zip), "%s/stdlib.zip", payload_utf8);

    PyConfig config;
    PyConfig_InitPythonConfig(&config);
    config.install_signal_handlers = 0;
    config.write_bytecode = 0;
    config.parse_argv = 0;
    /* The loader owns sys.path (stdlib zip + native dir + wheels); skip the
     * site import and user-site probing to shorten Python startup. */
    config.site_import = 0;
    config.user_site_directory = 0;
    config.pathconfig_warnings = 0;
    PyStatus status = PyConfig_SetBytesString(&config, &config.prefix, payload_utf8);
    if (!PyStatus_Exception(status)) {
        status = PyConfig_SetBytesString(&config, &config.exec_prefix, payload_utf8);
    }
    if (!PyStatus_Exception(status)) {
        status = PyConfig_SetBytesString(&config, &config.base_prefix, payload_utf8);
    }
    if (!PyStatus_Exception(status)) {
        status = PyConfig_SetBytesString(&config, &config.base_exec_prefix, payload_utf8);
    }
    if (!PyStatus_Exception(status)) {
        wchar_t *wide_zip = Py_DecodeLocale(stdlib_zip, NULL);
        wchar_t *wide_native = Py_DecodeLocale(native_utf8, NULL);
        if (wide_zip == NULL || wide_native == NULL) {
            status = PyStatus_NoMemory();
        } else {
            config.module_search_paths_set = 1;
            status = PyWideStringList_Append(&config.module_search_paths, wide_zip);
            if (!PyStatus_Exception(status)) {
                status = PyWideStringList_Append(&config.module_search_paths, wide_native);
            }
        }
        if (wide_zip != NULL) {
            PyMem_RawFree(wide_zip);
        }
        if (wide_native != NULL) {
            PyMem_RawFree(wide_native);
        }
    }
    if (PyStatus_Exception(status)) {
        PyConfig_Clear(&config);
        char message[512];
        snprintf(message, sizeof(message), "PyConfig failed: %s",
                status.err_msg ? status.err_msg : (status.func ? status.func : "unknown error"));
        (*env)->ReleaseStringUTFChars(env, payload_dir, payload_utf8);
        (*env)->ReleaseStringUTFChars(env, native_library_dir, native_utf8);
        throw_runtime(env, "java/lang/RuntimeException", message);
        return;
    }
    if (PyImport_AppendInittab("droidpy_android", PyInit_droidpy_android) < 0) {
        PyConfig_Clear(&config);
        (*env)->ReleaseStringUTFChars(env, payload_dir, payload_utf8);
        (*env)->ReleaseStringUTFChars(env, native_library_dir, native_utf8);
        throw_runtime(env, "java/lang/RuntimeException", "PyImport_AppendInittab failed");
        return;
    }
    preload_boot_extension(native_utf8);
    status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) {
        char message[512];
        snprintf(message, sizeof(message), "Py_InitializeFromConfig failed: %s",
                status.err_msg ? status.err_msg : (status.func ? status.func : "unknown error"));
        __android_log_print(ANDROID_LOG_ERROR, TAG, "%s (stdlib=%s)", message, stdlib_zip);
        if (PyErr_Occurred()) {
            char detail[1024];
            format_python_error(detail, sizeof(detail), "init error");
            __android_log_print(ANDROID_LOG_ERROR, TAG, "%s", detail);
            PyErr_Clear();
        }
        (*env)->ReleaseStringUTFChars(env, payload_dir, payload_utf8);
        (*env)->ReleaseStringUTFChars(env, native_library_dir, native_utf8);
        throw_runtime(env, "java/lang/RuntimeException", message);
        return;
    }

    char error_message[2048] = "";
    char summary[512] = "";
    PyObject *loader = PyImport_ImportModule("droidpy_loader");
    if (loader == NULL) {
        format_python_error(error_message, sizeof(error_message), "import droidpy_loader");
    } else {
        PyObject *install = PyObject_GetAttrString(loader, "install");
        Py_DECREF(loader);
        if (install == NULL) {
            format_python_error(error_message, sizeof(error_message), "droidpy_loader.install");
        } else {
            PyObject *result = PyObject_CallFunction(install, "ss", payload_utf8, native_utf8);
            Py_DECREF(install);
            if (result == NULL) {
                format_python_error(error_message, sizeof(error_message), "payload loader install");
            } else {
                const char *text = PyUnicode_AsUTF8(result);
                if (text != NULL) {
                    snprintf(summary, sizeof(summary), "%s", text);
                }
                Py_DECREF(result);
            }
        }
    }
    (*env)->ReleaseStringUTFChars(env, payload_dir, payload_utf8);
    (*env)->ReleaseStringUTFChars(env, native_library_dir, native_utf8);

    if (error_message[0] != '\0') {
        PyEval_SaveThread();
        throw_runtime(env, "java/lang/RuntimeException", error_message);
        return;
    }
    initialized = 1;
    __android_log_print(ANDROID_LOG_INFO, TAG, "Python initialized: %s; %s",
            Py_GetVersion(), summary);
    PyEval_SaveThread();
}

JNIEXPORT void JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeStart(
        JNIEnv *env, jclass cls, jstring payload_dir, jstring native_library_dir) {
    start_runtime_common(env, cls, payload_dir, native_library_dir);
}

/* ---- M6.3 typed JNI bridge ---- */

static int ensure_started(JNIEnv *env) {
    if (!initialized) {
        throw_runtime(env, "java/lang/IllegalStateException", "Python runtime is not started");
        return 0;
    }
    return 1;
}

static JNIEnv *get_jni_env(int *attached) {
    *attached = 0;
    if (g_vm == NULL) {
        return NULL;
    }
    JNIEnv *env = NULL;
    jint code = (*g_vm)->GetEnv(g_vm, (void **) &env, JNI_VERSION_1_6);
    if (code == JNI_EDETACHED) {
        if ((*g_vm)->AttachCurrentThread(g_vm, &env, NULL) != JNI_OK) {
            return NULL;
        }
        *attached = 1;
    } else if (code != JNI_OK) {
        return NULL;
    }
    return env;
}

JavaVM *droidpy_get_vm(void) {
    return g_vm;
}

JNIEnv *droidpy_get_jni_env(int *attached) {
    return get_jni_env(attached);
}

static PyObject *jstring_to_py(JNIEnv *env, jstring value) {
    if (value == NULL) {
        return Py_NewRef(Py_None);
    }
    jsize length = (*env)->GetStringLength(env, value);
    if (length <= 0) {
        return PyUnicode_FromStringAndSize("", 0);
    }
    const jchar *chars = (*env)->GetStringChars(env, value, NULL);
    if (chars == NULL) {
        PyErr_SetString(PyExc_RuntimeError, "failed to read Java string");
        return NULL;
    }
    Py_UCS4 *buffer = (Py_UCS4 *) malloc((size_t) length * sizeof(Py_UCS4));
    if (buffer == NULL) {
        (*env)->ReleaseStringChars(env, value, chars);
        return PyErr_NoMemory();
    }
    Py_ssize_t count = 0;
    for (jsize index = 0; index < length; index++) {
        Py_UCS4 ch = (Py_UCS4) chars[index];
        if (ch >= 0xD800 && ch <= 0xDBFF && index + 1 < length) {
            Py_UCS4 low = (Py_UCS4) chars[index + 1];
            if (low >= 0xDC00 && low <= 0xDFFF) {
                ch = 0x10000 + ((ch - 0xD800) << 10) + (low - 0xDC00);
                index++;
            }
        }
        buffer[count++] = ch;
    }
    (*env)->ReleaseStringChars(env, value, chars);
    PyObject *result = PyUnicode_FromKindAndData(
            PyUnicode_4BYTE_KIND, buffer, count);
    free(buffer);
    return result;
}

static jstring py_to_jstring(JNIEnv *env, PyObject *value) {
    PyObject *text = PyObject_Str(value);
    if (text == NULL) {
        return NULL;
    }
    const char *utf8 = PyUnicode_AsUTF8(text);
    jstring result = utf8 != NULL ? (*env)->NewStringUTF(env, utf8) : NULL;
    if (utf8 == NULL) {
        PyErr_SetString(PyExc_RuntimeError, "failed to encode Python string");
    }
    Py_DECREF(text);
    return result;
}

static void throw_python_exception(JNIEnv *env) {
    PyObject *exc_type = NULL;
    PyObject *exc_value = NULL;
    PyObject *exc_tb = NULL;
    PyErr_Fetch(&exc_type, &exc_value, &exc_tb);
    PyErr_NormalizeException(&exc_type, &exc_value, &exc_tb);
    PyObject *joined = NULL;
    if (exc_type != NULL) {
        PyObject *tb_module = PyImport_ImportModule("traceback");
        if (tb_module != NULL) {
            PyObject *parts = PyObject_CallMethod(
                    tb_module, "format_exception", "OOO", exc_type,
                    exc_value != NULL ? exc_value : Py_None,
                    exc_tb != NULL ? exc_tb : Py_None);
            if (parts != NULL) {
                PyObject *empty = PyUnicode_FromString("");
                if (empty != NULL) {
                    joined = PyUnicode_Join(empty, parts);
                    Py_DECREF(empty);
                }
                Py_DECREF(parts);
            }
            Py_DECREF(tb_module);
        }
        if (PyErr_Occurred()) {
            PyErr_Clear();
        }
        if (joined == NULL) {
            PyObject *type_text = PyObject_Str(exc_type);
            PyObject *value_text = exc_value != NULL ? PyObject_Str(exc_value) : NULL;
            if (type_text != NULL) {
                const char *type_utf8 = PyUnicode_AsUTF8(type_text);
                const char *value_utf8 = value_text != NULL ? PyUnicode_AsUTF8(value_text) : "";
                if (type_utf8 != NULL) {
                    static char fallback[2048];
                    snprintf(fallback, sizeof(fallback), "%s: %s", type_utf8, value_utf8 ? value_utf8 : "");
                    joined = PyUnicode_FromString(fallback);
                }
            }
            Py_XDECREF(type_text);
            Py_XDECREF(value_text);
            if (PyErr_Occurred()) {
                PyErr_Clear();
            }
        }
    }
    const char *message = "Python error";
    if (joined != NULL) {
        const char *utf8 = PyUnicode_AsUTF8(joined);
        if (utf8 != NULL) {
            message = utf8;
        }
    }
    jclass cls = (*env)->FindClass(env, "io/github/intersetwq/droidpy/runtime/PyException");
    if (cls == NULL) {
        (*env)->ExceptionClear(env);
        throw_runtime(env, "java/lang/RuntimeException", message);
    } else {
        jmethodID ctor = (*env)->GetMethodID(env, cls, "<init>", "(Ljava/lang/String;)V");
        if (ctor != NULL) {
            jstring jmessage = (*env)->NewStringUTF(env, message);
            jobject exception = (*env)->NewObject(env, cls, ctor, jmessage);
            if (exception != NULL) {
                (*env)->Throw(env, (jthrowable) exception);
                (*env)->DeleteLocalRef(env, exception);
            }
            if (jmessage != NULL) {
                (*env)->DeleteLocalRef(env, jmessage);
            }
        }
        (*env)->DeleteLocalRef(env, cls);
    }
    Py_XDECREF(joined);
    Py_XDECREF(exc_type);
    Py_XDECREF(exc_value);
    Py_XDECREF(exc_tb);
    PyErr_Clear();
}

static PyObject **g_handles = NULL;
static unsigned char *g_handle_used = NULL;
static size_t g_handle_capacity = 0;
static size_t g_handle_next = 0;
static size_t g_handle_live = 0;
static size_t *g_handle_free = NULL;
static size_t g_handle_free_count = 0;
static size_t g_handle_free_capacity = 0;

static long handle_alloc(PyObject *object) {
    size_t index;
    if (g_handle_free_count > 0) {
        index = g_handle_free[--g_handle_free_count];
    } else {
        if (g_handle_next >= g_handle_capacity) {
            size_t new_capacity = g_handle_capacity == 0 ? 256 : g_handle_capacity * 2;
            PyObject **new_handles = realloc(g_handles, new_capacity * sizeof(PyObject *));
            if (new_handles == NULL) {
                return 0;
            }
            g_handles = new_handles;
            unsigned char *new_used = realloc(g_handle_used, new_capacity * sizeof(unsigned char));
            if (new_used == NULL) {
                return 0;
            }
            g_handle_used = new_used;
            memset(g_handle_used + g_handle_capacity, 0, new_capacity - g_handle_capacity);
            g_handle_capacity = new_capacity;
        }
        index = g_handle_next++;
    }
    g_handles[index] = object;
    g_handle_used[index] = 1;
    g_handle_live++;
    return (long) (index + 1);
}

static PyObject *handle_resolve(long id) {
    if (id <= 0) {
        return NULL;
    }
    size_t index = (size_t) (id - 1);
    if (index >= g_handle_capacity || !g_handle_used[index] || g_handles[index] == NULL) {
        return NULL;
    }
    PyObject *object = g_handles[index];
    Py_INCREF(object);
    return object;
}

static void handle_release(long id) {
    if (id <= 0) {
        return;
    }
    size_t index = (size_t) (id - 1);
    if (index >= g_handle_capacity || !g_handle_used[index]) {
        return;
    }
    PyObject *object = g_handles[index];
    g_handles[index] = NULL;
    g_handle_used[index] = 0;
    g_handle_live--;
    if (g_handle_free_count >= g_handle_free_capacity) {
        size_t new_capacity = g_handle_free_capacity == 0 ? 64 : g_handle_free_capacity * 2;
        size_t *new_free = realloc(g_handle_free, new_capacity * sizeof(size_t));
        if (new_free != NULL) {
            g_handle_free = new_free;
            g_handle_free_capacity = new_capacity;
        }
    }
    if (g_handle_free_count < g_handle_free_capacity) {
        g_handle_free[g_handle_free_count++] = index;
    }
    Py_XDECREF(object);
}

static PyObject *get_attr_from_module(const char *module_name, const char *attr_name) {
    PyObject *module = PyImport_ImportModule(module_name);
    if (module == NULL) {
        return NULL;
    }
    PyObject *value = PyObject_GetAttrString(module, attr_name);
    Py_DECREF(module);
    return value;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeModule(
        JNIEnv *env, jclass cls, jstring name) {
    (void) cls;
    if (!ensure_started(env) || name == NULL) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    const char *utf8 = (*env)->GetStringUTFChars(env, name, NULL);
    PyObject *module = PyImport_ImportModule(utf8);
    (*env)->ReleaseStringUTFChars(env, name, utf8);
    jlong result = 0;
    if (module == NULL) {
        throw_python_exception(env);
    } else {
        result = handle_alloc(module);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeNone(
        JNIEnv *env, jclass cls) {
    (void) cls;
    if (!ensure_started(env)) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    jlong result = handle_alloc(Py_NewRef(Py_None));
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeNewList(
        JNIEnv *env, jclass cls) {
    (void) cls;
    if (!ensure_started(env)) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *list = PyList_New(0);
    jlong result = 0;
    if (list == NULL) {
        throw_python_exception(env);
    } else {
        result = handle_alloc(list);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeNewDict(
        JNIEnv *env, jclass cls) {
    (void) cls;
    if (!ensure_started(env)) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *dict = PyDict_New();
    jlong result = 0;
    if (dict == NULL) {
        throw_python_exception(env);
    } else {
        result = handle_alloc(dict);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeGetClass(
        JNIEnv *env, jclass cls, jstring module_name, jstring class_name) {
    (void) cls;
    if (!ensure_started(env) || module_name == NULL || class_name == NULL) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    const char *module_utf8 = (*env)->GetStringUTFChars(env, module_name, NULL);
    const char *class_utf8 = (*env)->GetStringUTFChars(env, class_name, NULL);
    PyObject *value = get_attr_from_module(module_utf8, class_utf8);
    (*env)->ReleaseStringUTFChars(env, module_name, module_utf8);
    (*env)->ReleaseStringUTFChars(env, class_name, class_utf8);
    jlong result = 0;
    if (value == NULL) {
        throw_python_exception(env);
    } else {
        result = handle_alloc(value);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeEnumMember(
        JNIEnv *env, jclass cls, jstring module_name, jstring enum_name, jstring member) {
    (void) cls;
    if (!ensure_started(env) || module_name == NULL || enum_name == NULL || member == NULL) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    const char *module_utf8 = (*env)->GetStringUTFChars(env, module_name, NULL);
    const char *enum_utf8 = (*env)->GetStringUTFChars(env, enum_name, NULL);
    const char *member_utf8 = (*env)->GetStringUTFChars(env, member, NULL);
    PyObject *enum_class = get_attr_from_module(module_utf8, enum_utf8);
    PyObject *value = enum_class != NULL ? PyObject_GetAttrString(enum_class, member_utf8) : NULL;
    Py_XDECREF(enum_class);
    (*env)->ReleaseStringUTFChars(env, module_name, module_utf8);
    (*env)->ReleaseStringUTFChars(env, enum_name, enum_utf8);
    (*env)->ReleaseStringUTFChars(env, member, member_utf8);
    jlong result = 0;
    if (value == NULL) {
        throw_python_exception(env);
    } else {
        result = handle_alloc(value);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeFromBool(
        JNIEnv *env, jclass cls, jboolean value) {
    (void) cls;
    if (!ensure_started(env)) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    jlong result = handle_alloc(PyBool_FromLong(value ? 1 : 0));
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeFromLong(
        JNIEnv *env, jclass cls, jlong value) {
    (void) cls;
    if (!ensure_started(env)) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *object = PyLong_FromLongLong((long long) value);
    jlong result = 0;
    if (object == NULL) {
        throw_python_exception(env);
    } else {
        result = handle_alloc(object);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeFromDouble(
        JNIEnv *env, jclass cls, jdouble value) {
    (void) cls;
    if (!ensure_started(env)) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *object = PyFloat_FromDouble((double) value);
    jlong result = 0;
    if (object == NULL) {
        throw_python_exception(env);
    } else {
        result = handle_alloc(object);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeFromString(
        JNIEnv *env, jclass cls, jstring value) {
    (void) cls;
    if (!ensure_started(env)) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *object = jstring_to_py(env, value);
    jlong result = 0;
    if (object == NULL) {
        throw_python_exception(env);
    } else {
        result = handle_alloc(object);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeFromBytes(
        JNIEnv *env, jclass cls, jbyteArray value) {
    (void) cls;
    if (!ensure_started(env)) {
        return 0;
    }
    if (value == NULL) {
        throw_runtime(env, "java/lang/IllegalArgumentException", "bytes value is required");
        return 0;
    }
    jsize length = (*env)->GetArrayLength(env, value);
    jbyte *bytes = malloc((size_t) length + 1);
    if (bytes == NULL) {
        throw_runtime(env, "java/lang/OutOfMemoryError", "unable to allocate bytes");
        return 0;
    }
    (*env)->GetByteArrayRegion(env, value, 0, length, bytes);
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *object = PyBytes_FromStringAndSize((const char *) bytes, (Py_ssize_t) length);
    free(bytes);
    jlong result = 0;
    if (object == NULL) {
        throw_python_exception(env);
    } else {
        result = handle_alloc(object);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeGetAttr(
        JNIEnv *env, jclass cls, jlong handle, jstring name) {
    (void) cls;
    if (!ensure_started(env) || name == NULL) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *target = handle_resolve(handle);
    jlong result = 0;
    if (target == NULL) {
        throw_runtime(env, "java/lang/IllegalStateException", "invalid Python handle");
    } else {
        const char *utf8 = (*env)->GetStringUTFChars(env, name, NULL);
        PyObject *value = PyObject_GetAttrString(target, utf8);
        (*env)->ReleaseStringUTFChars(env, name, utf8);
        Py_DECREF(target);
        if (value == NULL) {
            throw_python_exception(env);
        } else {
            result = handle_alloc(value);
        }
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT void JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeSetAttr(
        JNIEnv *env, jclass cls, jlong handle, jstring name, jlong value_handle) {
    (void) cls;
    if (!ensure_started(env) || name == NULL) {
        return;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *target = handle_resolve(handle);
    PyObject *value = handle_resolve(value_handle);
    if (target == NULL || value == NULL) {
        throw_runtime(env, "java/lang/IllegalStateException", "invalid Python handle");
    } else {
        const char *utf8 = (*env)->GetStringUTFChars(env, name, NULL);
        int status = PyObject_SetAttrString(target, utf8, value);
        (*env)->ReleaseStringUTFChars(env, name, utf8);
        if (status < 0) {
            throw_python_exception(env);
        }
    }
    Py_XDECREF(target);
    Py_XDECREF(value);
    PyGILState_Release(gil);
}

JNIEXPORT jboolean JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeHasAttr(
        JNIEnv *env, jclass cls, jlong handle, jstring name) {
    (void) cls;
    if (!ensure_started(env) || name == NULL) {
        return JNI_FALSE;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *target = handle_resolve(handle);
    jboolean result = JNI_FALSE;
    if (target == NULL) {
        throw_runtime(env, "java/lang/IllegalStateException", "invalid Python handle");
    } else {
        const char *utf8 = (*env)->GetStringUTFChars(env, name, NULL);
        int status = PyObject_HasAttrString(target, utf8);
        (*env)->ReleaseStringUTFChars(env, name, utf8);
        if (status < 0) {
            throw_python_exception(env);
        } else {
            result = status ? JNI_TRUE : JNI_FALSE;
        }
        Py_DECREF(target);
    }
    PyGILState_Release(gil);
    return result;
}

static PyObject *build_args_tuple(JNIEnv *env, jlongArray arg_handles) {
    jsize count = arg_handles != NULL ? (*env)->GetArrayLength(env, arg_handles) : 0;
    PyObject *tuple = PyTuple_New((Py_ssize_t) count);
    if (tuple == NULL) {
        return NULL;
    }
    if (count == 0) {
        return tuple;
    }
    jlong *ids = malloc((size_t) count * sizeof(jlong));
    if (ids == NULL) {
        Py_DECREF(tuple);
        PyErr_NoMemory();
        return NULL;
    }
    (*env)->GetLongArrayRegion(env, arg_handles, 0, count, ids);
    for (jsize i = 0; i < count; i++) {
        PyObject *item = handle_resolve((long) ids[i]);
        if (item == NULL) {
            PyErr_Format(PyExc_RuntimeError, "invalid Python handle %lld", (long long) ids[i]);
            free(ids);
            Py_DECREF(tuple);
            return NULL;
        }
        PyTuple_SET_ITEM(tuple, i, item);
    }
    free(ids);
    return tuple;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeCall(
        JNIEnv *env, jclass cls, jlong callable_handle, jlongArray arg_handles) {
    (void) cls;
    if (!ensure_started(env)) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *callable = handle_resolve(callable_handle);
    PyObject *args = callable != NULL ? build_args_tuple(env, arg_handles) : NULL;
    PyObject *result = NULL;
    if (callable == NULL) {
        throw_runtime(env, "java/lang/IllegalStateException", "invalid Python handle");
    } else if (args == NULL) {
        throw_python_exception(env);
    } else {
        result = PyObject_CallObject(callable, args);
        if (result == NULL) {
            throw_python_exception(env);
        }
    }
    Py_XDECREF(callable);
    Py_XDECREF(args);
    jlong output = result != NULL ? handle_alloc(result) : 0;
    PyGILState_Release(gil);
    return output;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeCallAttr(
        JNIEnv *env, jclass cls, jlong target_handle, jstring name, jlongArray arg_handles) {
    (void) cls;
    if (!ensure_started(env) || name == NULL) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *target = handle_resolve(target_handle);
    PyObject *args = target != NULL ? build_args_tuple(env, arg_handles) : NULL;
    PyObject *callable = NULL;
    PyObject *result = NULL;
    if (target == NULL) {
        throw_runtime(env, "java/lang/IllegalStateException", "invalid Python handle");
    } else if (args == NULL) {
        throw_python_exception(env);
    } else {
        const char *utf8 = (*env)->GetStringUTFChars(env, name, NULL);
        callable = PyObject_GetAttrString(target, utf8);
        (*env)->ReleaseStringUTFChars(env, name, utf8);
        if (callable == NULL) {
            throw_python_exception(env);
        } else {
            result = PyObject_CallObject(callable, args);
            if (result == NULL) {
                throw_python_exception(env);
            }
        }
    }
    Py_XDECREF(callable);
    Py_XDECREF(args);
    Py_XDECREF(target);
    jlong output = result != NULL ? handle_alloc(result) : 0;
    PyGILState_Release(gil);
    return output;
}

JNIEXPORT jboolean JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeIsNone(
        JNIEnv *env, jclass cls, jlong handle) {
    (void) cls;
    if (!ensure_started(env)) {
        return JNI_FALSE;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *object = handle_resolve(handle);
    jboolean result = JNI_FALSE;
    if (object == NULL) {
        throw_runtime(env, "java/lang/IllegalStateException", "invalid Python handle");
    } else {
        result = object == Py_None ? JNI_TRUE : JNI_FALSE;
        Py_DECREF(object);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jboolean JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeToBoolean(
        JNIEnv *env, jclass cls, jlong handle) {
    (void) cls;
    if (!ensure_started(env)) {
        return JNI_FALSE;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *object = handle_resolve(handle);
    jboolean result = JNI_FALSE;
    if (object == NULL) {
        throw_runtime(env, "java/lang/IllegalStateException", "invalid Python handle");
    } else {
        int truth = PyObject_IsTrue(object);
        if (truth < 0) {
            throw_python_exception(env);
        } else {
            result = truth ? JNI_TRUE : JNI_FALSE;
        }
        Py_DECREF(object);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeToLong(
        JNIEnv *env, jclass cls, jlong handle) {
    (void) cls;
    if (!ensure_started(env)) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *object = handle_resolve(handle);
    jlong result = 0;
    if (object == NULL) {
        throw_runtime(env, "java/lang/IllegalStateException", "invalid Python handle");
    } else {
        long long value = PyLong_AsLongLong(object);
        if (value == -1 && PyErr_Occurred()) {
            throw_python_exception(env);
        } else {
            result = (jlong) value;
        }
        Py_DECREF(object);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jdouble JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeToDouble(
        JNIEnv *env, jclass cls, jlong handle) {
    (void) cls;
    if (!ensure_started(env)) {
        return 0.0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *object = handle_resolve(handle);
    jdouble result = 0.0;
    if (object == NULL) {
        throw_runtime(env, "java/lang/IllegalStateException", "invalid Python handle");
    } else {
        double value = PyFloat_AsDouble(object);
        if (value == -1.0 && PyErr_Occurred()) {
            throw_python_exception(env);
        } else {
            result = (jdouble) value;
        }
        Py_DECREF(object);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jstring JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeToString(
        JNIEnv *env, jclass cls, jlong handle) {
    (void) cls;
    if (!ensure_started(env)) {
        return NULL;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *object = handle_resolve(handle);
    jstring result = NULL;
    if (object == NULL) {
        throw_runtime(env, "java/lang/IllegalStateException", "invalid Python handle");
    } else {
        result = py_to_jstring(env, object);
        if (result == NULL) {
            throw_python_exception(env);
        }
        Py_DECREF(object);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jbyteArray JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeToBytes(
        JNIEnv *env, jclass cls, jlong handle) {
    (void) cls;
    if (!ensure_started(env)) {
        return NULL;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *object = handle_resolve(handle);
    jbyteArray result = NULL;
    if (object == NULL) {
        throw_runtime(env, "java/lang/IllegalStateException", "invalid Python handle");
    } else {
        char *buffer = NULL;
        Py_ssize_t length = 0;
        if (PyBytes_AsStringAndSize(object, &buffer, &length) < 0) {
            throw_python_exception(env);
        } else {
            result = (*env)->NewByteArray(env, (jsize) length);
            if (result != NULL) {
                (*env)->SetByteArrayRegion(env, result, 0, (jsize) length, (const jbyte *) buffer);
            }
        }
        Py_DECREF(object);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jlongArray JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeAsList(
        JNIEnv *env, jclass cls, jlong handle) {
    (void) cls;
    if (!ensure_started(env)) {
        return NULL;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *object = handle_resolve(handle);
    jlongArray result = NULL;
    if (object == NULL) {
        throw_runtime(env, "java/lang/IllegalStateException", "invalid Python handle");
    } else {
        PyObject *sequence = PySequence_Fast(object, "value is not iterable");
        if (sequence == NULL) {
            throw_python_exception(env);
        } else {
            Py_ssize_t length = PySequence_Fast_GET_SIZE(sequence);
            jlong *ids = malloc((size_t) length * sizeof(jlong) + 1);
            if (ids == NULL) {
                throw_runtime(env, "java/lang/OutOfMemoryError", "unable to allocate list handles");
            } else {
                for (Py_ssize_t i = 0; i < length; i++) {
                    PyObject *item = PySequence_Fast_GET_ITEM(sequence, i);
                    Py_INCREF(item);
                    ids[i] = (jlong) handle_alloc(item);
                }
                result = (*env)->NewLongArray(env, (jsize) length);
                if (result != NULL) {
                    (*env)->SetLongArrayRegion(env, result, 0, (jsize) length, ids);
                }
                free(ids);
            }
            Py_DECREF(sequence);
        }
        Py_DECREF(object);
    }
    PyGILState_Release(gil);
    return result;
}

JNIEXPORT jlongArray JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeAsMap(
        JNIEnv *env, jclass cls, jlong handle) {
    (void) cls;
    if (!ensure_started(env)) {
        return NULL;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *object = handle_resolve(handle);
    jlongArray result = NULL;
    if (object == NULL) {
        throw_runtime(env, "java/lang/IllegalStateException", "invalid Python handle");
    } else {
        PyObject *items = PyMapping_Items(object);
        if (items == NULL) {
            throw_python_exception(env);
        } else {
            Py_ssize_t count = PyList_GET_SIZE(items);
            jlong *ids = malloc((size_t) count * 2 * sizeof(jlong) + 1);
            if (ids == NULL) {
                throw_runtime(env, "java/lang/OutOfMemoryError", "unable to allocate map handles");
            } else {
                for (Py_ssize_t i = 0; i < count; i++) {
                    PyObject *pair = PyList_GET_ITEM(items, i);
                    PyObject *key = PyTuple_GET_ITEM(pair, 0);
                    PyObject *value = PyTuple_GET_ITEM(pair, 1);
                    Py_INCREF(key);
                    Py_INCREF(value);
                    ids[i * 2] = (jlong) handle_alloc(key);
                    ids[i * 2 + 1] = (jlong) handle_alloc(value);
                }
                result = (*env)->NewLongArray(env, (jsize) (count * 2));
                if (result != NULL) {
                    (*env)->SetLongArrayRegion(env, result, 0, (jsize) (count * 2), ids);
                }
                free(ids);
            }
            Py_DECREF(items);
        }
        Py_DECREF(object);
    }
    PyGILState_Release(gil);
    return result;
}

/* Java object -> Python value conversion used by Java callbacks. */
PyObject *droidpy_java_to_py_value(JNIEnv *env, jobject object);

static PyObject *java_number_to_py(JNIEnv *env, jobject object) {
    jclass number_class = (*env)->FindClass(env, "java/lang/Number");
    jmethodID long_value = (*env)->GetMethodID(env, number_class, "longValue", "()J");
    jmethodID double_value = (*env)->GetMethodID(env, number_class, "doubleValue", "()D");
    jclass integer_class = (*env)->FindClass(env, "java/lang/Integer");
    jclass short_class = (*env)->FindClass(env, "java/lang/Short");
    jclass byte_class = (*env)->FindClass(env, "java/lang/Byte");
    jclass long_class = (*env)->FindClass(env, "java/lang/Long");
    jclass double_class = (*env)->FindClass(env, "java/lang/Double");
    jclass float_class = (*env)->FindClass(env, "java/lang/Float");
    PyObject *result = NULL;
    if (IsInstanceOf(env, object, integer_class) || IsInstanceOf(env, object, short_class)
            || IsInstanceOf(env, object, byte_class) || IsInstanceOf(env, object, long_class)) {
        jlong value = (*env)->CallLongMethod(env, object, long_value);
        result = PyLong_FromLongLong((long long) value);
    } else if (IsInstanceOf(env, object, double_class) || IsInstanceOf(env, object, float_class)) {
        jdouble value = (*env)->CallDoubleMethod(env, object, double_value);
        result = PyFloat_FromDouble((double) value);
    }
    JNI_DEL(env, number_class);
    JNI_DEL(env, integer_class);
    JNI_DEL(env, short_class);
    JNI_DEL(env, byte_class);
    JNI_DEL(env, long_class);
    JNI_DEL(env, double_class);
    JNI_DEL(env, float_class);
    return result;
}

PyObject *droidpy_java_to_py_value(JNIEnv *env, jobject object) {
    if (object == NULL) {
        return Py_NewRef(Py_None);
    }
    jclass boolean_class = (*env)->FindClass(env, "java/lang/Boolean");
    if (IsInstanceOf(env, object, boolean_class)) {
        jmethodID method = (*env)->GetMethodID(env, boolean_class, "booleanValue", "()Z");
        jboolean value = (*env)->CallBooleanMethod(env, object, method);
        JNI_DEL(env, boolean_class);
        return PyBool_FromLong(value ? 1 : 0);
    }
    JNI_DEL(env, boolean_class);
    jclass string_class = (*env)->FindClass(env, "java/lang/String");
    if (IsInstanceOf(env, object, string_class)) {
        JNI_DEL(env, string_class);
        return jstring_to_py(env, (jstring) object);
    }
    JNI_DEL(env, string_class);
    jclass bytes_class = (*env)->FindClass(env, "[B");
    if (IsInstanceOf(env, object, bytes_class)) {
        JNI_DEL(env, bytes_class);
        jsize length = (*env)->GetArrayLength(env, (jbyteArray) object);
        jbyte *bytes = malloc((size_t) length + 1);
        if (bytes == NULL) {
            return PyErr_NoMemory();
        }
        (*env)->GetByteArrayRegion(env, (jbyteArray) object, 0, length, bytes);
        PyObject *result = PyBytes_FromStringAndSize((const char *) bytes, (Py_ssize_t) length);
        free(bytes);
        return result;
    }
    JNI_DEL(env, bytes_class);
    jclass number_class = (*env)->FindClass(env, "java/lang/Number");
    if (IsInstanceOf(env, object, number_class)) {
        JNI_DEL(env, number_class);
        return java_number_to_py(env, object);
    }
    JNI_DEL(env, number_class);
    jclass list_class = (*env)->FindClass(env, "java/util/List");
    if (IsInstanceOf(env, object, list_class)) {
        jmethodID size_method = (*env)->GetMethodID(env, list_class, "size", "()I");
        jmethodID get_method = (*env)->GetMethodID(env, list_class, "get", "(I)Ljava/lang/Object;");
        jint size = (*env)->CallIntMethod(env, object, size_method);
        PyObject *list = PyList_New((Py_ssize_t) size);
        if (list == NULL) {
            JNI_DEL(env, list_class);
            return NULL;
        }
        for (jint i = 0; i < size; i++) {
            jobject item = (*env)->CallObjectMethod(env, object, get_method, i);
            PyObject *converted = droidpy_java_to_py_value(env, item);
            if (item != NULL) {
                JNI_DEL(env, item);
            }
            if (converted == NULL) {
                Py_DECREF(list);
                JNI_DEL(env, list_class);
                return NULL;
            }
            PyList_SET_ITEM(list, i, converted);
        }
        JNI_DEL(env, list_class);
        return list;
    }
    JNI_DEL(env, list_class);
    jclass map_class = (*env)->FindClass(env, "java/util/Map");
    if (IsInstanceOf(env, object, map_class)) {
        jclass entry_set_class = (*env)->FindClass(env, "java/util/Set");
        jclass iterator_class = (*env)->FindClass(env, "java/util/Iterator");
        jclass entry_class = (*env)->FindClass(env, "java/util/Map$Entry");
        jmethodID entry_set = (*env)->GetMethodID(env, map_class, "entrySet", "()Ljava/util/Set;");
        jmethodID iterator_method = (*env)->GetMethodID(env, entry_set_class, "iterator", "()Ljava/util/Iterator;");
        jmethodID has_next = (*env)->GetMethodID(env, iterator_class, "hasNext", "()Z");
        jmethodID next = (*env)->GetMethodID(env, iterator_class, "next", "()Ljava/lang/Object;");
        jmethodID get_key = (*env)->GetMethodID(env, entry_class, "getKey", "()Ljava/lang/Object;");
        jmethodID get_value = (*env)->GetMethodID(env, entry_class, "getValue", "()Ljava/lang/Object;");
        PyObject *dict = PyDict_New();
        if (dict == NULL) {
            JNI_DEL(env, map_class);
            JNI_DEL(env, entry_set_class);
            JNI_DEL(env, iterator_class);
            JNI_DEL(env, entry_class);
            return NULL;
        }
        jobject set = (*env)->CallObjectMethod(env, object, entry_set);
        jobject iterator = (*env)->CallObjectMethod(env, set, iterator_method);
        while ((*env)->CallBooleanMethod(env, iterator, has_next)) {
            jobject entry = (*env)->CallObjectMethod(env, iterator, next);
            jobject key = (*env)->CallObjectMethod(env, entry, get_key);
            jobject value = (*env)->CallObjectMethod(env, entry, get_value);
            PyObject *py_key = droidpy_java_to_py_value(env, key);
            PyObject *py_value = py_key != NULL ? droidpy_java_to_py_value(env, value) : NULL;
            if (key != NULL) JNI_DEL(env, key);
            if (value != NULL) JNI_DEL(env, value);
            if (entry != NULL) JNI_DEL(env, entry);
            if (py_key == NULL || py_value == NULL) {
                Py_XDECREF(py_key);
                Py_XDECREF(py_value);
                Py_DECREF(dict);
                dict = NULL;
                break;
            }
            PyDict_SetItem(dict, py_key, py_value);
            Py_DECREF(py_key);
            Py_DECREF(py_value);
        }
        if (iterator != NULL) JNI_DEL(env, iterator);
        if (set != NULL) JNI_DEL(env, set);
        JNI_DEL(env, map_class);
        JNI_DEL(env, entry_set_class);
        JNI_DEL(env, iterator_class);
        JNI_DEL(env, entry_class);
        return dict;
    }
    JNI_DEL(env, map_class);
    PyErr_Format(PyExc_TypeError, "unsupported Java callback result type");
    return NULL;
}


static jobject box_boolean(JNIEnv *env, jboolean value) {
    jclass cls = (*env)->FindClass(env, "java/lang/Boolean");
    jmethodID method = (*env)->GetStaticMethodID(env, cls, "valueOf", "(Z)Ljava/lang/Boolean;");
    jobject result = (*env)->CallStaticObjectMethod(env, cls, method, value);
    JNI_DEL(env, cls);
    return result;
}

static jobject box_long(JNIEnv *env, jlong value) {
    jclass cls = (*env)->FindClass(env, "java/lang/Long");
    jmethodID method = (*env)->GetStaticMethodID(env, cls, "valueOf", "(J)Ljava/lang/Long;");
    jobject result = (*env)->CallStaticObjectMethod(env, cls, method, value);
    JNI_DEL(env, cls);
    return result;
}

static jobject box_double(JNIEnv *env, jdouble value) {
    jclass cls = (*env)->FindClass(env, "java/lang/Double");
    jmethodID method = (*env)->GetStaticMethodID(env, cls, "valueOf", "(D)Ljava/lang/Double;");
    jobject result = (*env)->CallStaticObjectMethod(env, cls, method, value);
    JNI_DEL(env, cls);
    return result;
}

jobject droidpy_py_to_java_value(JNIEnv *env, PyObject *value) {
    if (value == Py_None) {
        return NULL;
    }
    if (PyBool_Check(value)) {
        return box_boolean(env, value == Py_True ? JNI_TRUE : JNI_FALSE);
    }
    if (PyLong_Check(value)) {
        long long number = PyLong_AsLongLong(value);
        if (number == -1 && PyErr_Occurred()) {
            return NULL;
        }
        return box_long(env, (jlong) number);
    }
    if (PyFloat_Check(value)) {
        return box_double(env, (jdouble) PyFloat_AS_DOUBLE(value));
    }
    if (PyUnicode_Check(value)) {
        return py_to_jstring(env, value);
    }
    if (PyBytes_Check(value)) {
        Py_ssize_t length = PyBytes_GET_SIZE(value);
        jbyteArray result = (*env)->NewByteArray(env, (jsize) length);
        if (result != NULL) {
            (*env)->SetByteArrayRegion(env, result, 0, (jsize) length,
                    (const jbyte *) PyBytes_AS_STRING(value));
        }
        return result;
    }
    if (PyList_Check(value) || PyTuple_Check(value)) {
        PyObject *sequence = PySequence_Fast(value, "not a sequence");
        if (sequence == NULL) {
            return NULL;
        }
        jclass cls = (*env)->FindClass(env, "java/util/ArrayList");
        jmethodID ctor = (*env)->GetMethodID(env, cls, "<init>", "()V");
        jmethodID add = (*env)->GetMethodID(env, cls, "add", "(Ljava/lang/Object;)Z");
        jobject list = (*env)->NewObject(env, cls, ctor);
        Py_ssize_t length = PySequence_Fast_GET_SIZE(sequence);
        for (Py_ssize_t i = 0; i < length && !PyErr_Occurred(); i++) {
            PyObject *item = PySequence_Fast_GET_ITEM(sequence, i);
            jobject jitem = droidpy_py_to_java_value(env, item);
            if (PyErr_Occurred()) {
                break;
            }
            (*env)->CallBooleanMethod(env, list, add, jitem);
            JNI_DEL(env, jitem);
        }
        JNI_DEL(env, cls);
        Py_DECREF(sequence);
        if (PyErr_Occurred()) {
            JNI_DEL(env, list);
            return NULL;
        }
        return list;
    }
    if (PyDict_Check(value)) {
        jclass cls = (*env)->FindClass(env, "java/util/HashMap");
        jmethodID ctor = (*env)->GetMethodID(env, cls, "<init>", "()V");
        jmethodID put = (*env)->GetMethodID(env, cls, "put",
                "(Ljava/lang/Object;Ljava/lang/Object;)Ljava/lang/Object;");
        jobject map = (*env)->NewObject(env, cls, ctor);
        PyObject *key = NULL;
        PyObject *item = NULL;
        Py_ssize_t position = 0;
        while (PyDict_Next(value, &position, &key, &item)) {
            jobject jkey = droidpy_py_to_java_value(env, key);
            if (PyErr_Occurred()) {
                break;
            }
            jobject jvalue = droidpy_py_to_java_value(env, item);
            if (PyErr_Occurred()) {
                JNI_DEL(env, jkey);
                break;
            }
            (*env)->CallObjectMethod(env, map, put, jkey, jvalue);
            JNI_DEL(env, jkey);
            JNI_DEL(env, jvalue);
        }
        JNI_DEL(env, cls);
        if (PyErr_Occurred()) {
            JNI_DEL(env, map);
            return NULL;
        }
        return map;
    }
    PyErr_Format(PyExc_TypeError, "unsupported Python callback argument type");
    return NULL;
}

static Py_ssize_t g_java_callback_refs = 0;

typedef struct {
    PyObject_HEAD
    jobject callback;
    jmethodID call_method;
} DroidpyJavaCallable;

static void java_callable_dealloc(PyObject *self_object) {
    DroidpyJavaCallable *self = (DroidpyJavaCallable *) self_object;
    if (self->callback != NULL && g_vm != NULL) {
        int attached = 0;
        JNIEnv *env = get_jni_env(&attached);
        if (env != NULL) {
            (*env)->DeleteGlobalRef(env, self->callback);
            self->callback = NULL;
            if (g_java_callback_refs > 0) {
                g_java_callback_refs--;
            }
            if (attached) {
                (*g_vm)->DetachCurrentThread(g_vm);
            }
        }
    }
    Py_TYPE(self_object)->tp_free(self_object);
}

static PyObject *java_callable_call(PyObject *self_object, PyObject *args, PyObject *kwargs) {
    DroidpyJavaCallable *self = (DroidpyJavaCallable *) self_object;
    if (kwargs != NULL && PyDict_Size(kwargs) > 0) {
        PyErr_SetString(PyExc_TypeError, "callback keyword arguments are not supported");
        return NULL;
    }
    int attached = 0;
    JNIEnv *env = get_jni_env(&attached);
    if (env == NULL) {
        PyErr_SetString(PyExc_RuntimeError, "JNI environment unavailable");
        return NULL;
    }
    Py_ssize_t count = PyTuple_GET_SIZE(args);
    jclass object_class = (*env)->FindClass(env, "java/lang/Object");
    jobjectArray java_args = (*env)->NewObjectArray(env, (jsize) count, object_class, NULL);
    JNI_DEL(env, object_class);
    for (Py_ssize_t i = 0; i < count; i++) {
        PyObject *arg = PyTuple_GET_ITEM(args, i);
        jobject java_arg = droidpy_py_to_java_value(env, arg);
        if (PyErr_Occurred()) {
            JNI_DEL(env, java_args);
            if (attached) {
                (*g_vm)->DetachCurrentThread(g_vm);
            }
            return NULL;
        }
        (*env)->SetObjectArrayElement(env, java_args, (jsize) i, java_arg);
        JNI_DEL(env, java_arg);
    }
    jobject java_result = (*env)->CallObjectMethod(env, self->callback, self->call_method, java_args);
    PyObject *result = NULL;
    if ((*env)->ExceptionCheck(env)) {
        jthrowable throwable = (*env)->ExceptionOccurred(env);
        (*env)->ExceptionClear(env);
        jclass throwable_class = (*env)->GetObjectClass(env, throwable);
        jmethodID to_string = (*env)->GetMethodID(env, throwable_class, "toString", "()Ljava/lang/String;");
        jstring message = (jstring) (*env)->CallObjectMethod(env, throwable, to_string);
        const char *utf8 = message != NULL ? (*env)->GetStringUTFChars(env, message, NULL) : NULL;
        PyErr_Format(PyExc_RuntimeError, "Java callback failed: %s",
                utf8 != NULL ? utf8 : "unknown error");
        if (message != NULL) {
            (*env)->ReleaseStringUTFChars(env, message, utf8);
            JNI_DEL(env, message);
        }
        JNI_DEL(env, throwable_class);
        JNI_DEL(env, throwable);
    } else {
        result = droidpy_java_to_py_value(env, java_result);
    }
    JNI_DEL(env, java_result);
    JNI_DEL(env, java_args);
    if (attached) {
        (*g_vm)->DetachCurrentThread(g_vm);
    }
    return result;
}

static PyTypeObject DroidpyJavaCallable_Type = {
    PyVarObject_HEAD_INIT(NULL, 0)
    .tp_name = "droidpy.JavaCallback",
    .tp_basicsize = sizeof(DroidpyJavaCallable),
    .tp_flags = Py_TPFLAGS_DEFAULT,
    .tp_call = java_callable_call,
    .tp_dealloc = java_callable_dealloc,
    .tp_free = PyObject_Free,
};

static int g_callback_type_ready = 0;

JNIEXPORT jlong JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeWrapCallback(
        JNIEnv *env, jclass cls, jobject callback) {
    (void) cls;
    if (!ensure_started(env)) {
        return 0;
    }
    if (callback == NULL) {
        throw_runtime(env, "java/lang/IllegalArgumentException", "callback is required");
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    if (!g_callback_type_ready) {
        if (PyType_Ready(&DroidpyJavaCallable_Type) < 0) {
            throw_python_exception(env);
            PyGILState_Release(gil);
            return 0;
        }
        g_callback_type_ready = 1;
    }
    jclass callback_class = (*env)->GetObjectClass(env, callback);
    jmethodID method = (*env)->GetMethodID(
            env, callback_class, "call",
            "([Ljava/lang/Object;)Ljava/lang/Object;");
    JNI_DEL(env, callback_class);
    if (method == NULL) {
        (*env)->ExceptionClear(env);
        throw_runtime(env, "java/lang/IllegalArgumentException", "callback call method missing");
        PyGILState_Release(gil);
        return 0;
    }
    jobject global = (*env)->NewGlobalRef(env, callback);
    if (global == NULL) {
        throw_runtime(env, "java/lang/OutOfMemoryError", "unable to register callback");
        PyGILState_Release(gil);
        return 0;
    }
    DroidpyJavaCallable *object = PyObject_New(DroidpyJavaCallable, &DroidpyJavaCallable_Type);
    if (object == NULL) {
        (*env)->DeleteGlobalRef(env, global);
        throw_python_exception(env);
        PyGILState_Release(gil);
        return 0;
    }
    object->callback = global;
    object->call_method = method;
    g_java_callback_refs++;
    jlong handle = handle_alloc((PyObject *) object);
    PyGILState_Release(gil);
    return handle;
}

JNIEXPORT void JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeRelease(
        JNIEnv *env, jclass cls, jlong handle) {
    (void) env;
    (void) cls;
    if (!Py_IsInitialized()) {
        return;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    handle_release((long) handle);
    PyGILState_Release(gil);
}

JNIEXPORT jint JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeLiveHandleCount(
        JNIEnv *env, jclass cls) {
    (void) env;
    (void) cls;
    if (!initialized || !Py_IsInitialized()) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    jint count = (jint) g_handle_live;
    PyGILState_Release(gil);
    return count;
}

JNIEXPORT jint JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyBridge_nativeLiveCallbackRefCount(
        JNIEnv *env, jclass cls) {
    (void) env;
    (void) cls;
    if (!initialized || !Py_IsInitialized()) {
        return 0;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    jint count = (jint) g_java_callback_refs;
    PyGILState_Release(gil);
    return count;
}
