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

JNIEXPORT void JNICALL
Java_io_github_intersetwq_pymobile_spike_PymobileRuntime_start(
        JNIEnv *env, jclass cls, jstring home) {
    if (initialized) {
        return;
    }
    if (home == NULL) {
        throw_runtime(env, "java/lang/IllegalArgumentException", "home is required");
        return;
    }
    const char *home_utf8 = (*env)->GetStringUTFChars(env, home, NULL);
    PyConfig config;
    PyConfig_InitPythonConfig(&config);
    config.install_signal_handlers = 0;
    config.write_bytecode = 0;
    PyStatus status = PyConfig_SetBytesString(&config, &config.home, home_utf8);
    (*env)->ReleaseStringUTFChars(env, home, home_utf8);
    if (PyStatus_Exception(status)) {
        PyConfig_Clear(&config);
        throw_runtime(env, "java/lang/RuntimeException",
                status.err_msg ? status.err_msg : "PyConfig home failed");
        return;
    }
    status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) {
        throw_runtime(env, "java/lang/RuntimeException",
                status.err_msg ? status.err_msg : "Py_InitializeFromConfig failed");
        return;
    }
    initialized = 1;
    __android_log_print(ANDROID_LOG_INFO, TAG, "Python initialized: %s", Py_GetVersion());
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
    char error_message[1024];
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
        const char *value_text = "";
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
