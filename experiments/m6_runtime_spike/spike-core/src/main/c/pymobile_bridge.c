#include <jni.h>
#include <Python.h>
#include <android/log.h>
#include <stdio.h>
#include <string.h>

#define TAG "PymobileSpike"

static int initialized = 0;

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

JNIEXPORT void JNICALL
Java_io_github_intersetwq_pymobile_spike_PymobileRuntime_start(
        JNIEnv *env, jclass cls, jstring payload_dir, jstring native_library_dir) {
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
    status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) {
        char message[512];
        snprintf(message, sizeof(message), "Py_InitializeFromConfig failed: %s",
                status.err_msg ? status.err_msg : (status.func ? status.func : "unknown error"));
        (*env)->ReleaseStringUTFChars(env, payload_dir, payload_utf8);
        (*env)->ReleaseStringUTFChars(env, native_library_dir, native_utf8);
        throw_runtime(env, "java/lang/RuntimeException", message);
        return;
    }

    char error_message[2048] = "";
    char summary[512] = "";
    PyObject *loader = PyImport_ImportModule("pymobile_loader");
    if (loader == NULL) {
        format_python_error(error_message, sizeof(error_message), "import pymobile_loader");
    } else {
        PyObject *install = PyObject_GetAttrString(loader, "install");
        Py_DECREF(loader);
        if (install == NULL) {
            format_python_error(error_message, sizeof(error_message), "pymobile_loader.install");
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

JNIEXPORT jstring JNICALL
Java_io_github_intersetwq_pymobile_spike_PymobileRuntime_call(
        JNIEnv *env, jclass cls, jstring module, jstring function, jstring argument) {
    if (!initialized) {
        throw_runtime(env, "java/lang/IllegalStateException", "PymobileRuntime.start not called");
        return NULL;
    }
    if (module == NULL || function == NULL) {
        throw_runtime(env, "java/lang/IllegalArgumentException", "module and function are required");
        return NULL;
    }
    const char *module_utf8 = (*env)->GetStringUTFChars(env, module, NULL);
    const char *function_utf8 = (*env)->GetStringUTFChars(env, function, NULL);
    const char *argument_utf8 = argument ? (*env)->GetStringUTFChars(env, argument, NULL) : NULL;

    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *py_module = PyImport_ImportModule(module_utf8);
    PyObject *py_result = NULL;
    const char *error_class = NULL;
    char error_message[2048];
    error_message[0] = '\0';

    if (py_module != NULL) {
        PyObject *py_function = PyObject_GetAttrString(py_module, function_utf8);
        if (py_function != NULL) {
            if (argument_utf8 != NULL) {
                py_result = PyObject_CallFunction(py_function, "s", argument_utf8);
            } else {
                py_result = PyObject_CallNoArgs(py_function);
            }
            Py_DECREF(py_function);
        }
        Py_DECREF(py_module);
    }

    if (py_result == NULL) {
        PyObject *exc_type = NULL;
        PyObject *exc_value = NULL;
        PyObject *exc_tb = NULL;
        PyErr_Fetch(&exc_type, &exc_value, &exc_tb);
        PyErr_NormalizeException(&exc_type, &exc_value, &exc_tb);
        char type_name[256] = "Exception";
        int is_value_error = 0;
        if (exc_type != NULL) {
            is_value_error = PyObject_IsSubclass(exc_type, PyExc_ValueError) > 0;
            PyObject *name = PyObject_Str(exc_type);
            if (name != NULL) {
                const char *text = PyUnicode_AsUTF8(name);
                if (text != NULL) {
                    snprintf(type_name, sizeof(type_name), "%s", text);
                }
                Py_DECREF(name);
            }
        }
        if (exc_value != NULL) {
            PyObject *text = PyObject_Str(exc_value);
            if (text != NULL) {
                const char *utf8 = PyUnicode_AsUTF8(text);
                if (utf8 != NULL) {
                    snprintf(error_message, sizeof(error_message), "%s: %s", type_name, utf8);
                }
                Py_DECREF(text);
            }
        } else {
            snprintf(error_message, sizeof(error_message), "%s", type_name);
        }
        if (is_value_error || strstr(type_name, "ValueError") != NULL) {
            error_class = "java/lang/IllegalArgumentException";
        } else {
            error_class = "java/lang/RuntimeException";
        }
        Py_XDECREF(exc_type);
        Py_XDECREF(exc_value);
        Py_XDECREF(exc_tb);
    } else {
        PyObject *text = PyObject_Str(py_result);
        if (text != NULL) {
            const char *utf8 = PyUnicode_AsUTF8(text);
            if (utf8 != NULL) {
                snprintf(error_message, sizeof(error_message), "%s", utf8);
            }
            Py_DECREF(text);
        }
        Py_DECREF(py_result);
    }

    PyGILState_Release(gil);
    (*env)->ReleaseStringUTFChars(env, module, module_utf8);
    (*env)->ReleaseStringUTFChars(env, function, function_utf8);
    if (argument != NULL) {
        (*env)->ReleaseStringUTFChars(env, argument, argument_utf8);
    }

    if (py_result == NULL) {
        throw_runtime(env, error_class ? error_class : "java/lang/RuntimeException",
                error_message[0] ? error_message : "Python call failed");
        return NULL;
    }
    return (*env)->NewStringUTF(env, error_message);
}
