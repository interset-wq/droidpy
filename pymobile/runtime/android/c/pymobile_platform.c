#include <jni.h>
#include <Python.h>
#include <android/log.h>
#include <stdlib.h>
#include <string.h>

#include "pymobile_bridge_internal.h"

#define TAG "PymobilePlatform"

static jclass g_platform_class = NULL;

static jmethodID g_package_name = NULL;
static jmethodID g_files_dir = NULL;
static jmethodID g_cache_dir = NULL;
static jmethodID g_sdk_int = NULL;
static jmethodID g_is_network_connected = NULL;
static jmethodID g_notifications_enabled = NULL;
static jmethodID g_notify = NULL;
static jmethodID g_cancel_notification = NULL;
static jmethodID g_has_permission = NULL;
static jmethodID g_request_permission = NULL;
static jmethodID g_start_foreground = NULL;
static jmethodID g_update_foreground = NULL;
static jmethodID g_stop_foreground = NULL;
static jmethodID g_is_foreground_running = NULL;
static jmethodID g_cancel_foreground = NULL;
static jmethodID g_set_cancel_listener = NULL;
static jmethodID g_content_uri = NULL;
static jmethodID g_open_file = NULL;
static jmethodID g_share_file = NULL;
static jmethodID g_save_to_gallery = NULL;

typedef struct PermissionCallbackEntry {
    jlong token;
    PyObject *callback;
    struct PermissionCallbackEntry *next;
} PermissionCallbackEntry;

static PermissionCallbackEntry *g_permission_callbacks = NULL;
static jlong g_next_permission_token = 1;

static PyObject *g_cancel_callback = NULL;
static jlong g_cancel_token = 0;
static jlong g_next_cancel_token = 1;

static void release_env(int attached) {
    if (attached) {
        JavaVM *vm = pymobile_get_vm();
        if (vm != NULL) {
            (*vm)->DetachCurrentThread(vm);
        }
    }
}

static int ensure_platform(JNIEnv **env_out, int *attached_out) {
    if (g_platform_class == NULL) {
        PyErr_SetString(PyExc_RuntimeError, "Android platform is not initialized");
        return 0;
    }
    JNIEnv *env = pymobile_get_jni_env(attached_out);
    if (env == NULL) {
        PyErr_SetString(PyExc_RuntimeError, "JNI environment unavailable");
        return 0;
    }
    *env_out = env;
    return 1;
}

static void raise_java_exception(JNIEnv *env) {
    jthrowable throwable = (*env)->ExceptionOccurred(env);
    if (throwable == NULL) {
        PyErr_SetString(PyExc_RuntimeError, "Java call failed");
        return;
    }
    (*env)->ExceptionClear(env);
    jclass throwable_class = (*env)->GetObjectClass(env, throwable);
    jmethodID to_string = (*env)->GetMethodID(
            env, throwable_class, "toString", "()Ljava/lang/String;");
    jstring message = NULL;
    if (to_string != NULL) {
        message = (jstring) (*env)->CallObjectMethod(env, throwable, to_string);
    }
    if ((*env)->ExceptionCheck(env)) {
        (*env)->ExceptionClear(env);
        message = NULL;
    }
    char *text = NULL;
    if (message != NULL) {
        const char *utf8 = (*env)->GetStringUTFChars(env, message, NULL);
        if (utf8 != NULL) {
            text = strdup(utf8);
            (*env)->ReleaseStringUTFChars(env, message, utf8);
        }
    }
    const char *detail = text != NULL ? text : "Java exception";

    int is_value_error = 0;
    int is_io_error = 0;
    jclass value_class = (*env)->FindClass(env, "java/lang/IllegalArgumentException");
    if (value_class != NULL) {
        is_value_error = (*env)->IsInstanceOf(env, throwable, value_class);
        (*env)->DeleteLocalRef(env, value_class);
    } else {
        (*env)->ExceptionClear(env);
    }
    jclass io_class = (*env)->FindClass(env, "java/io/IOException");
    if (io_class != NULL) {
        is_io_error = (*env)->IsInstanceOf(env, throwable, io_class);
        (*env)->DeleteLocalRef(env, io_class);
    } else {
        (*env)->ExceptionClear(env);
    }

    if (is_value_error) {
        PyErr_SetString(PyExc_ValueError, detail);
    } else if (is_io_error) {
        PyErr_SetString(PyExc_OSError, detail);
    } else {
        PyErr_SetString(PyExc_RuntimeError, detail);
    }

    free(text);
    if (message != NULL) {
        (*env)->DeleteLocalRef(env, message);
    }
    if (throwable_class != NULL) {
        (*env)->DeleteLocalRef(env, throwable_class);
    }
    (*env)->DeleteLocalRef(env, throwable);
}

static jstring to_jstring(JNIEnv *env, PyObject *value) {
    if (value == Py_None) {
        return NULL;
    }
    PyObject *encoded = PyUnicode_AsEncodedString(value, "utf-16-le", "strict");
    if (encoded == NULL) {
        return NULL;
    }
    Py_ssize_t length = PyBytes_GET_SIZE(encoded);
    const char *bytes = PyBytes_AS_STRING(encoded);
    if (length % 2 != 0) {
        Py_DECREF(encoded);
        PyErr_SetString(PyExc_ValueError, "invalid UTF-16 length");
        return NULL;
    }
    Py_ssize_t chars = length / 2;
    jchar *buffer = (jchar *) malloc((size_t) (chars > 0 ? chars : 1) * sizeof(jchar));
    if (buffer == NULL) {
        Py_DECREF(encoded);
        PyErr_NoMemory();
        return NULL;
    }
    if (chars > 0) {
        memcpy(buffer, bytes, (size_t) length);
    }
    jstring result = (*env)->NewString(env, buffer, (jsize) chars);
    free(buffer);
    Py_DECREF(encoded);
    if (result == NULL && !(*env)->ExceptionCheck(env)) {
        PyErr_NoMemory();
    }
    return result;
}

static PyObject *jstring_to_py(JNIEnv *env, jstring value) {
    if (value == NULL) {
        return Py_NewRef(Py_None);
    }
    jsize length = (*env)->GetStringLength(env, value);
    const jchar *chars = (*env)->GetStringChars(env, value, NULL);
    if (chars == NULL) {
        PyErr_SetString(PyExc_RuntimeError, "failed to read Java string");
        return NULL;
    }
    PyObject *result = PyUnicode_FromKindAndData(
            PyUnicode_2BYTE_KIND, chars, (Py_ssize_t) length);
    (*env)->ReleaseStringChars(env, value, chars);
    return result;
}

static PyObject *call_bool0(jmethodID method) {
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    jboolean result = (*env)->CallStaticBooleanMethod(env, g_platform_class, method);
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        release_env(attached);
        return NULL;
    }
    release_env(attached);
    return PyBool_FromLong(result ? 1 : 0);
}

static PyObject *call_int0(jmethodID method) {
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    jint result = (*env)->CallStaticIntMethod(env, g_platform_class, method);
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        release_env(attached);
        return NULL;
    }
    release_env(attached);
    return PyLong_FromLong((long) result);
}

static PyObject *call_string0(jmethodID method) {
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    jstring result = (jstring) (*env)->CallStaticObjectMethod(env, g_platform_class, method);
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        release_env(attached);
        return NULL;
    }
    PyObject *py = jstring_to_py(env, result);
    if (result != NULL) {
        (*env)->DeleteLocalRef(env, result);
    }
    release_env(attached);
    return py;
}

static PyObject *call_void0(jmethodID method) {
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    (*env)->CallStaticVoidMethod(env, g_platform_class, method);
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        release_env(attached);
        return NULL;
    }
    release_env(attached);
    Py_RETURN_NONE;
}

static PyObject *call_bool1_str(jmethodID method, PyObject *arg) {
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    jstring jarg = to_jstring(env, arg);
    if (jarg == NULL && PyErr_Occurred()) {
        release_env(attached);
        return NULL;
    }
    jboolean result = (*env)->CallStaticBooleanMethod(env, g_platform_class, method, jarg);
    if (jarg != NULL) {
        (*env)->DeleteLocalRef(env, jarg);
    }
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        release_env(attached);
        return NULL;
    }
    release_env(attached);
    return PyBool_FromLong(result ? 1 : 0);
}

static PyObject *call_string1_str(jmethodID method, PyObject *arg) {
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    jstring jarg = to_jstring(env, arg);
    if (jarg == NULL && PyErr_Occurred()) {
        release_env(attached);
        return NULL;
    }
    jstring result = (jstring) (*env)->CallStaticObjectMethod(
            env, g_platform_class, method, jarg);
    if (jarg != NULL) {
        (*env)->DeleteLocalRef(env, jarg);
    }
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        release_env(attached);
        return NULL;
    }
    PyObject *py = jstring_to_py(env, result);
    if (result != NULL) {
        (*env)->DeleteLocalRef(env, result);
    }
    release_env(attached);
    return py;
}

static PyObject *call_bool2_str(
        jmethodID method, PyObject *arg1, PyObject *arg2) {
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    jstring jarg1 = to_jstring(env, arg1);
    if (jarg1 == NULL && PyErr_Occurred()) {
        release_env(attached);
        return NULL;
    }
    jstring jarg2 = to_jstring(env, arg2);
    if (jarg2 == NULL && PyErr_Occurred()) {
        if (jarg1 != NULL) (*env)->DeleteLocalRef(env, jarg1);
        release_env(attached);
        return NULL;
    }
    jboolean result = (*env)->CallStaticBooleanMethod(
            env, g_platform_class, method, jarg1, jarg2);
    if (jarg1 != NULL) (*env)->DeleteLocalRef(env, jarg1);
    if (jarg2 != NULL) (*env)->DeleteLocalRef(env, jarg2);
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        release_env(attached);
        return NULL;
    }
    release_env(attached);
    return PyBool_FromLong(result ? 1 : 0);
}

static PyObject *call_bool3_str(
        jmethodID method, PyObject *arg1, PyObject *arg2, PyObject *arg3) {
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    jstring jarg1 = to_jstring(env, arg1);
    if (jarg1 == NULL && PyErr_Occurred()) {
        release_env(attached);
        return NULL;
    }
    jstring jarg2 = to_jstring(env, arg2);
    if (jarg2 == NULL && PyErr_Occurred()) {
        if (jarg1 != NULL) (*env)->DeleteLocalRef(env, jarg1);
        release_env(attached);
        return NULL;
    }
    jstring jarg3 = to_jstring(env, arg3);
    if (jarg3 == NULL && PyErr_Occurred()) {
        if (jarg1 != NULL) (*env)->DeleteLocalRef(env, jarg1);
        if (jarg2 != NULL) (*env)->DeleteLocalRef(env, jarg2);
        release_env(attached);
        return NULL;
    }
    jboolean result = (*env)->CallStaticBooleanMethod(
            env, g_platform_class, method, jarg1, jarg2, jarg3);
    if (jarg1 != NULL) (*env)->DeleteLocalRef(env, jarg1);
    if (jarg2 != NULL) (*env)->DeleteLocalRef(env, jarg2);
    if (jarg3 != NULL) (*env)->DeleteLocalRef(env, jarg3);
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        release_env(attached);
        return NULL;
    }
    release_env(attached);
    return PyBool_FromLong(result ? 1 : 0);
}

static PyObject *call_string4_str(
        jmethodID method, PyObject *arg1, PyObject *arg2,
        PyObject *arg3, PyObject *arg4) {
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    jstring jarg1 = to_jstring(env, arg1);
    if (jarg1 == NULL && PyErr_Occurred()) {
        release_env(attached);
        return NULL;
    }
    jstring jarg2 = to_jstring(env, arg2);
    if (jarg2 == NULL && PyErr_Occurred()) {
        if (jarg1 != NULL) (*env)->DeleteLocalRef(env, jarg1);
        release_env(attached);
        return NULL;
    }
    jstring jarg3 = to_jstring(env, arg3);
    if (jarg3 == NULL && PyErr_Occurred()) {
        if (jarg1 != NULL) (*env)->DeleteLocalRef(env, jarg1);
        if (jarg2 != NULL) (*env)->DeleteLocalRef(env, jarg2);
        release_env(attached);
        return NULL;
    }
    jstring jarg4 = to_jstring(env, arg4);
    if (jarg4 == NULL && PyErr_Occurred()) {
        if (jarg1 != NULL) (*env)->DeleteLocalRef(env, jarg1);
        if (jarg2 != NULL) (*env)->DeleteLocalRef(env, jarg2);
        if (jarg3 != NULL) (*env)->DeleteLocalRef(env, jarg3);
        release_env(attached);
        return NULL;
    }
    jstring result = (jstring) (*env)->CallStaticObjectMethod(
            env, g_platform_class, method, jarg1, jarg2, jarg3, jarg4);
    if (jarg1 != NULL) (*env)->DeleteLocalRef(env, jarg1);
    if (jarg2 != NULL) (*env)->DeleteLocalRef(env, jarg2);
    if (jarg3 != NULL) (*env)->DeleteLocalRef(env, jarg3);
    if (jarg4 != NULL) (*env)->DeleteLocalRef(env, jarg4);
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        release_env(attached);
        return NULL;
    }
    PyObject *py = jstring_to_py(env, result);
    if (result != NULL) {
        (*env)->DeleteLocalRef(env, result);
    }
    release_env(attached);
    return py;
}

static PyObject *py_package_name(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_string0(g_package_name);
}

static PyObject *py_files_dir(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_string0(g_files_dir);
}

static PyObject *py_cache_dir(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_string0(g_cache_dir);
}

static PyObject *py_sdk_int(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_int0(g_sdk_int);
}

static PyObject *py_is_network_connected(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_bool0(g_is_network_connected);
}

static PyObject *py_notifications_enabled(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_bool0(g_notifications_enabled);
}

static PyObject *py_notify(PyObject *self, PyObject *args) {
    PyObject *title;
    PyObject *text;
    if (!PyArg_ParseTuple(args, "OO", &title, &text)) {
        return NULL;
    }
    return call_bool2_str(g_notify, title, text);
}

static PyObject *py_cancel_notification(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_void0(g_cancel_notification);
}

static PyObject *py_has_permission(PyObject *self, PyObject *args) {
    PyObject *permission;
    if (!PyArg_ParseTuple(args, "O", &permission)) {
        return NULL;
    }
    return call_bool1_str(g_has_permission, permission);
}

static void remove_permission_callback(jlong token, PyObject **callback_out) {
    PermissionCallbackEntry **link = &g_permission_callbacks;
    while (*link != NULL) {
        PermissionCallbackEntry *entry = *link;
        if (entry->token == token) {
            *link = entry->next;
            if (callback_out != NULL) {
                *callback_out = entry->callback;
            } else {
                Py_XDECREF(entry->callback);
            }
            free(entry);
            return;
        }
        link = &entry->next;
    }
}

static jlong add_permission_callback(PyObject *callback) {
    PermissionCallbackEntry *entry = (PermissionCallbackEntry *) malloc(sizeof(*entry));
    if (entry == NULL) {
        PyErr_NoMemory();
        return 0;
    }
    jlong token = g_next_permission_token++;
    if (g_next_permission_token <= 0) {
        g_next_permission_token = 1;
    }
    entry->token = token;
    entry->callback = Py_NewRef(callback);
    entry->next = g_permission_callbacks;
    g_permission_callbacks = entry;
    return token;
}

static PyObject *py_request_permission(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *permission;
    PyObject *callback;
    if (!PyArg_ParseTuple(args, "OO", &permission, &callback)) {
        return NULL;
    }
    if (!PyCallable_Check(callback)) {
        PyErr_SetString(PyExc_TypeError, "callback must be callable");
        return NULL;
    }
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    jlong token = add_permission_callback(callback);
    if (token == 0) {
        release_env(attached);
        return NULL;
    }
    jstring jpermission = to_jstring(env, permission);
    if (jpermission == NULL && PyErr_Occurred()) {
        remove_permission_callback(token, NULL);
        release_env(attached);
        return NULL;
    }
    jboolean result = (*env)->CallStaticBooleanMethod(
            env, g_platform_class, g_request_permission, jpermission, token);
    if (jpermission != NULL) {
        (*env)->DeleteLocalRef(env, jpermission);
    }
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        remove_permission_callback(token, NULL);
        release_env(attached);
        return NULL;
    }
    if (!result) {
        remove_permission_callback(token, NULL);
    }
    release_env(attached);
    return PyBool_FromLong(result ? 1 : 0);
}

static PyObject *py_start_foreground(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *job_id;
    PyObject *title;
    PyObject *text;
    if (!PyArg_ParseTuple(args, "OOO", &job_id, &title, &text)) {
        return NULL;
    }
    return call_bool3_str(g_start_foreground, job_id, title, text);
}

static PyObject *py_update_foreground(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *job_id;
    PyObject *title;
    PyObject *text;
    if (!PyArg_ParseTuple(args, "OOO", &job_id, &title, &text)) {
        return NULL;
    }
    return call_bool3_str(g_update_foreground, job_id, title, text);
}

static PyObject *py_stop_foreground(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_void0(g_stop_foreground);
}

static PyObject *py_is_foreground_running(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_bool0(g_is_foreground_running);
}

static PyObject *py_cancel_foreground(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_bool0(g_cancel_foreground);
}

static PyObject *py_set_foreground_cancel_listener(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *callback;
    if (!PyArg_ParseTuple(args, "O", &callback)) {
        return NULL;
    }
    if (callback != Py_None && !PyCallable_Check(callback)) {
        PyErr_SetString(PyExc_TypeError, "callback must be callable or None");
        return NULL;
    }
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    Py_CLEAR(g_cancel_callback);
    g_cancel_token = 0;
    if (callback != Py_None) {
        g_cancel_callback = Py_NewRef(callback);
        g_cancel_token = g_next_cancel_token++;
        if (g_next_cancel_token <= 0) {
            g_next_cancel_token = 1;
        }
    }
    (*env)->CallStaticVoidMethod(
            env, g_platform_class, g_set_cancel_listener, (jlong) g_cancel_token);
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        release_env(attached);
        return NULL;
    }
    release_env(attached);
    Py_RETURN_NONE;
}

static PyObject *py_content_uri(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *path;
    if (!PyArg_ParseTuple(args, "O", &path)) {
        return NULL;
    }
    return call_string1_str(g_content_uri, path);
}

static PyObject *py_open_file(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *path;
    PyObject *mime = Py_None;
    if (!PyArg_ParseTuple(args, "O|O", &path, &mime)) {
        return NULL;
    }
    return call_bool2_str(g_open_file, path, mime);
}

static PyObject *py_share_file(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *path;
    PyObject *mime = Py_None;
    PyObject *title = Py_None;
    if (!PyArg_ParseTuple(args, "O|OO", &path, &mime, &title)) {
        return NULL;
    }
    return call_bool3_str(g_share_file, path, mime, title);
}

static PyObject *py_save_to_gallery(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *path;
    PyObject *display_name = Py_None;
    PyObject *mime = Py_None;
    PyObject *album = Py_None;
    if (!PyArg_ParseTuple(args, "O|OOO", &path, &display_name, &mime, &album)) {
        return NULL;
    }
    return call_string4_str(g_save_to_gallery, path, display_name, mime, album);
}

JNIEXPORT void JNICALL
Java_io_github_intersetwq_pymobile_runtime_PymobilePlatform_nativeRegister(
        JNIEnv *env, jclass cls) {
    if (g_platform_class != NULL) {
        (*env)->DeleteGlobalRef(env, g_platform_class);
        g_platform_class = NULL;
    }
    g_platform_class = (jclass) (*env)->NewGlobalRef(env, cls);
    if (g_platform_class == NULL) {
        return;
    }
#define CACHE_METHOD(field, name, signature)                                      \
    do {                                                                          \
        field = (*env)->GetStaticMethodID(env, g_platform_class, name, signature); \
        if (field == NULL) {                                                      \
            return;                                                               \
        }                                                                         \
    } while (0)
    CACHE_METHOD(g_package_name, "packageName", "()Ljava/lang/String;");
    CACHE_METHOD(g_files_dir, "filesDir", "()Ljava/lang/String;");
    CACHE_METHOD(g_cache_dir, "cacheDir", "()Ljava/lang/String;");
    CACHE_METHOD(g_sdk_int, "sdkInt", "()I");
    CACHE_METHOD(g_is_network_connected, "isNetworkConnected", "()Z");
    CACHE_METHOD(g_notifications_enabled, "notificationsEnabled", "()Z");
    CACHE_METHOD(g_notify, "notify", "(Ljava/lang/String;Ljava/lang/String;)Z");
    CACHE_METHOD(g_cancel_notification, "cancelNotification", "()V");
    CACHE_METHOD(g_has_permission, "hasPermission", "(Ljava/lang/String;)Z");
    CACHE_METHOD(g_request_permission, "requestPermission", "(Ljava/lang/String;J)Z");
    CACHE_METHOD(
            g_start_foreground, "startForeground",
            "(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)Z");
    CACHE_METHOD(
            g_update_foreground, "updateForeground",
            "(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)Z");
    CACHE_METHOD(g_stop_foreground, "stopForeground", "()V");
    CACHE_METHOD(g_is_foreground_running, "isForegroundRunning", "()Z");
    CACHE_METHOD(g_cancel_foreground, "cancelForeground", "()Z");
    CACHE_METHOD(g_set_cancel_listener, "setCancelListener", "(J)V");
    CACHE_METHOD(g_content_uri, "contentUri", "(Ljava/lang/String;)Ljava/lang/String;");
    CACHE_METHOD(
            g_open_file, "openFile",
            "(Ljava/lang/String;Ljava/lang/String;)Z");
    CACHE_METHOD(
            g_share_file, "shareFile",
            "(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)Z");
    CACHE_METHOD(
            g_save_to_gallery, "saveToGallery",
            "(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;");
#undef CACHE_METHOD
}

JNIEXPORT void JNICALL
Java_io_github_intersetwq_pymobile_runtime_PymobilePlatform_nativePermissionResult(
        JNIEnv *env, jclass cls, jlong token, jstring permission,
        jboolean granted, jboolean permanently_denied) {
    (void) cls;
    if (!Py_IsInitialized()) {
        return;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *callback = NULL;
    remove_permission_callback((jlong) token, &callback);
    if (callback != NULL) {
        PyObject *py_permission = jstring_to_py(env, permission);
        PyObject *py_granted = PyBool_FromLong(granted ? 1 : 0);
        PyObject *py_denied = PyBool_FromLong(permanently_denied ? 1 : 0);
        if (py_permission != NULL && py_granted != NULL && py_denied != NULL) {
            PyObject *result = PyObject_CallFunctionObjArgs(
                    callback, py_permission, py_granted, py_denied, NULL);
            if (result == NULL) {
                PyErr_Print();
            } else {
                Py_DECREF(result);
            }
        } else {
            PyErr_Print();
        }
        Py_XDECREF(py_permission);
        Py_XDECREF(py_granted);
        Py_XDECREF(py_denied);
        Py_DECREF(callback);
    }
    PyGILState_Release(gil);
}

JNIEXPORT void JNICALL
Java_io_github_intersetwq_pymobile_runtime_PymobilePlatform_nativeForegroundCancel(
        JNIEnv *env, jclass cls, jlong token, jstring job_id) {
    (void) cls;
    if (!Py_IsInitialized()) {
        return;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    if (g_cancel_callback != NULL && token == g_cancel_token) {
        PyObject *py_job_id = jstring_to_py(env, job_id);
        if (py_job_id != NULL) {
            PyObject *result = PyObject_CallOneArg(g_cancel_callback, py_job_id);
            if (result == NULL) {
                PyErr_Print();
            } else {
                Py_DECREF(result);
            }
            Py_DECREF(py_job_id);
        } else {
            PyErr_Print();
        }
    }
    PyGILState_Release(gil);
}

static PyMethodDef PymobileAndroidMethods[] = {
    {"package_name", py_package_name, METH_NOARGS,
     "Return the application package name."},
    {"files_dir", py_files_dir, METH_NOARGS,
     "Return the application files directory path."},
    {"cache_dir", py_cache_dir, METH_NOARGS,
     "Return the application cache directory path."},
    {"sdk_int", py_sdk_int, METH_NOARGS,
     "Return the Android SDK level."},
    {"is_network_connected", py_is_network_connected, METH_NOARGS,
     "Return whether an internet-capable network is active."},
    {"notifications_enabled", py_notifications_enabled, METH_NOARGS,
     "Return whether app notifications are enabled."},
    {"notify", py_notify, METH_VARARGS,
     "Post a platform notification."},
    {"cancel_notification", py_cancel_notification, METH_NOARGS,
     "Cancel the platform notification."},
    {"has_permission", py_has_permission, METH_VARARGS,
     "Return whether an Android permission is granted."},
    {"request_permission", py_request_permission, METH_VARARGS,
     "Request an Android permission and invoke callback(permission, granted, permanently_denied)."},
    {"start_foreground", py_start_foreground, METH_VARARGS,
     "Start or update the data-sync foreground service."},
    {"update_foreground", py_update_foreground, METH_VARARGS,
     "Update the data-sync foreground service notification."},
    {"stop_foreground", py_stop_foreground, METH_NOARGS,
     "Stop the foreground service."},
    {"is_foreground_running", py_is_foreground_running, METH_NOARGS,
     "Return whether the platform foreground service is running."},
    {"cancel_foreground", py_cancel_foreground, METH_NOARGS,
     "Trigger the foreground service cancel action."},
    {"set_foreground_cancel_listener", py_set_foreground_cancel_listener, METH_VARARGS,
     "Set or clear the foreground service cancel callback."},
    {"content_uri", py_content_uri, METH_VARARGS,
     "Return a read-only content URI for a file under filesDir or cacheDir."},
    {"open_file", py_open_file, METH_VARARGS,
     "Open a file with the system viewer."},
    {"share_file", py_share_file, METH_VARARGS,
     "Share a file through the system chooser."},
    {"save_to_gallery", py_save_to_gallery, METH_VARARGS,
     "Save a file to MediaStore and return its content URI."},
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef pymobile_android_module = {
    PyModuleDef_HEAD_INIT,
    "pymobile_android",
    "Curated Android platform API for pymobile Python cores.",
    -1,
    PymobileAndroidMethods,
    NULL,
    NULL,
    NULL,
    NULL
};

PyMODINIT_FUNC PyInit_pymobile_android(void) {
    return PyModule_Create(&pymobile_android_module);
}
