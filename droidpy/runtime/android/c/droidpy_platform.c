#include <jni.h>
#include <Python.h>
#include <android/log.h>
#include <stdlib.h>
#include <string.h>

#include "droidpy_bridge_internal.h"

#define TAG "DroidpyPlatform"

static jclass g_platform_class = NULL;

static jmethodID g_package_name = NULL;
static jmethodID g_files_dir = NULL;
static jmethodID g_cache_dir = NULL;
static jmethodID g_sdk_int = NULL;
static jmethodID g_is_network_connected = NULL;
static jmethodID g_network_type = NULL;
static jmethodID g_battery_level = NULL;
static jmethodID g_is_charging = NULL;
static jmethodID g_app_version = NULL;
static jmethodID g_app_version_code = NULL;
static jmethodID g_device_model = NULL;
static jmethodID g_set_clipboard = NULL;
static jmethodID g_get_clipboard = NULL;
static jmethodID g_share_text = NULL;
static jmethodID g_has_host = NULL;
static jmethodID g_host_count = NULL;
static jmethodID g_invoke_host = NULL;
static jmethodID g_notifications_enabled = NULL;
static jmethodID g_create_notification_channel = NULL;
static jmethodID g_notification_channel_exists = NULL;
static jmethodID g_notify = NULL;
static jmethodID g_notify_with_id = NULL;
static jmethodID g_cancel_notification = NULL;
static jmethodID g_cancel_notification_with_id = NULL;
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
static jmethodID g_pick_document = NULL;
static jmethodID g_create_document = NULL;
static jmethodID g_persist_uri_permission = NULL;
static jmethodID g_release_uri_permission = NULL;
static jmethodID g_copy_content_to_file = NULL;
static jmethodID g_copy_file_to_content = NULL;

typedef struct PermissionCallbackEntry {
    jlong token;
    PyObject *callback;
    struct PermissionCallbackEntry *next;
} PermissionCallbackEntry;

static PermissionCallbackEntry *g_permission_callbacks = NULL;
static jlong g_next_permission_token = 1;

typedef struct DocumentCallbackEntry {
    jlong token;
    PyObject *callback;
    struct DocumentCallbackEntry *next;
} DocumentCallbackEntry;

static DocumentCallbackEntry *g_document_callbacks = NULL;
static jlong g_next_document_token = 1;

static PyObject *g_cancel_callback = NULL;
static jlong g_cancel_token = 0;
static jlong g_next_cancel_token = 1;

static void release_env(int attached) {
    if (attached) {
        JavaVM *vm = droidpy_get_vm();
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
    JNIEnv *env = droidpy_get_jni_env(attached_out);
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

static PyObject *call_long0(jmethodID method) {
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    jlong result = (*env)->CallStaticLongMethod(env, g_platform_class, method);
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        release_env(attached);
        return NULL;
    }
    release_env(attached);
    return PyLong_FromLongLong((long long) result);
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

static PyObject *call_bool1_str_long(
        jmethodID method, PyObject *arg, jlong value) {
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
    jboolean result = (*env)->CallStaticBooleanMethod(
            env, g_platform_class, method, jarg, value);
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

static PyObject *call_bool1_str2_bool(
        jmethodID method, PyObject *arg, jboolean first, jboolean second) {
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
    jboolean result = (*env)->CallStaticBooleanMethod(
            env, g_platform_class, method, jarg, first, second);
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

static PyObject *call_long2_str(jmethodID method, PyObject *arg1, PyObject *arg2) {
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
    jlong result = (*env)->CallStaticLongMethod(
            env, g_platform_class, method, jarg1, jarg2);
    if (jarg1 != NULL) (*env)->DeleteLocalRef(env, jarg1);
    if (jarg2 != NULL) (*env)->DeleteLocalRef(env, jarg2);
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        release_env(attached);
        return NULL;
    }
    release_env(attached);
    return PyLong_FromLongLong((long long) result);
}

static PyObject *call_bool2_str_long(
        jmethodID method, PyObject *arg1, PyObject *arg2, jlong value) {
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
            env, g_platform_class, method, jarg1, jarg2, value);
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

static PyObject *call_bool3_str_long(
        jmethodID method, PyObject *arg1, PyObject *arg2, PyObject *arg3, jlong value) {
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
            env, g_platform_class, method, jarg1, jarg2, jarg3, value);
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

static PyObject *call_bool3_str_int(
        jmethodID method, PyObject *arg1, PyObject *arg2, PyObject *arg3, jint value) {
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
            env, g_platform_class, method, jarg1, jarg2, jarg3, value);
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

static PyObject *call_void1_int(jmethodID method, jint value) {
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    (*env)->CallStaticVoidMethod(env, g_platform_class, method, value);
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        release_env(attached);
        return NULL;
    }
    release_env(attached);
    Py_RETURN_NONE;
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

static PyObject *py_network_type(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_string0(g_network_type);
}

static PyObject *py_battery_level(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_int0(g_battery_level);
}

static PyObject *py_is_charging(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_bool0(g_is_charging);
}

static PyObject *py_app_version(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_string0(g_app_version);
}

static PyObject *py_app_version_code(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_long0(g_app_version_code);
}

static PyObject *py_device_model(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_string0(g_device_model);
}

static PyObject *py_set_clipboard(PyObject *self, PyObject *args) {
    PyObject *text;
    if (!PyArg_ParseTuple(args, "O", &text)) {
        return NULL;
    }
    return call_bool1_str(g_set_clipboard, text);
}

static PyObject *py_get_clipboard(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_string0(g_get_clipboard);
}

static PyObject *py_share_text(PyObject *self, PyObject *args) {
    PyObject *text;
    PyObject *title = Py_None;
    PyObject *mime = Py_None;
    if (!PyArg_ParseTuple(args, "O|OO", &text, &title, &mime)) {
        return NULL;
    }
    return call_bool3_str(g_share_text, text, title, mime);
}

static PyObject *py_call_host(PyObject *self, PyObject *args) {
    (void) self;
    Py_ssize_t count = PyTuple_GET_SIZE(args);
    if (count < 2) {
        PyErr_SetString(PyExc_TypeError, "call_host() requires name and method");
        return NULL;
    }
    PyObject *name = PyTuple_GET_ITEM(args, 0);
    PyObject *method = PyTuple_GET_ITEM(args, 1);
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    jstring jname = NULL;
    jstring jmethod = NULL;
    jclass object_class = NULL;
    jobjectArray jargs = NULL;
    PyObject *py_result = NULL;
    jname = to_jstring(env, name);
    if (jname == NULL && PyErr_Occurred()) {
        goto cleanup;
    }
    jmethod = to_jstring(env, method);
    if (jmethod == NULL && PyErr_Occurred()) {
        goto cleanup;
    }
    object_class = (*env)->FindClass(env, "java/lang/Object");
    if (object_class == NULL) {
        if ((*env)->ExceptionCheck(env)) {
            (*env)->ExceptionClear(env);
        }
        PyErr_SetString(PyExc_RuntimeError, "cannot resolve java/lang/Object");
        goto cleanup;
    }
    jargs = (*env)->NewObjectArray(env, (jsize) (count - 2), object_class, NULL);
    if (jargs == NULL) {
        if ((*env)->ExceptionCheck(env)) {
            (*env)->ExceptionClear(env);
        }
        PyErr_NoMemory();
        goto cleanup;
    }
    for (Py_ssize_t index = 2; index < count; index++) {
        jobject jarg = droidpy_py_to_java_value(env, PyTuple_GET_ITEM(args, index));
        if (jarg == NULL && PyErr_Occurred()) {
            goto cleanup;
        }
        (*env)->SetObjectArrayElement(env, jargs, (jsize) (index - 2), jarg);
        if (jarg != NULL) {
            (*env)->DeleteLocalRef(env, jarg);
        }
        if ((*env)->ExceptionCheck(env)) {
            raise_java_exception(env);
            goto cleanup;
        }
    }
    PyThreadState *thread_state = PyEval_SaveThread();
    jobject jresult = (*env)->CallStaticObjectMethod(
            env, g_platform_class, g_invoke_host, jname, jmethod, jargs);
    PyEval_RestoreThread(thread_state);
    if ((*env)->ExceptionCheck(env)) {
        if (jresult != NULL) {
            (*env)->DeleteLocalRef(env, jresult);
        }
        raise_java_exception(env);
        goto cleanup;
    }
    py_result = droidpy_java_to_py_value(env, jresult);
    if (jresult != NULL) {
        (*env)->DeleteLocalRef(env, jresult);
    }
cleanup:
    if (jargs != NULL) {
        (*env)->DeleteLocalRef(env, jargs);
    }
    if (object_class != NULL) {
        (*env)->DeleteLocalRef(env, object_class);
    }
    if (jname != NULL) {
        (*env)->DeleteLocalRef(env, jname);
    }
    if (jmethod != NULL) {
        (*env)->DeleteLocalRef(env, jmethod);
    }
    release_env(attached);
    return py_result;
}

static PyObject *py_has_host(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *name;
    if (!PyArg_ParseTuple(args, "O", &name)) {
        return NULL;
    }
    return call_bool1_str(g_has_host, name);
}

static PyObject *py_host_count(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_int0(g_host_count);
}

static PyObject *py_notifications_enabled(PyObject *self, PyObject *args) {
    (void) self;
    (void) args;
    return call_bool0(g_notifications_enabled);
}

static PyObject *py_create_notification_channel(PyObject *self, PyObject *args) {
    PyObject *channel_id;
    PyObject *name;
    PyObject *importance = Py_None;
    if (!PyArg_ParseTuple(args, "OO|O", &channel_id, &name, &importance)) {
        return NULL;
    }
    return call_bool3_str(
            g_create_notification_channel, channel_id, name, importance);
}

static PyObject *py_notification_channel_exists(PyObject *self, PyObject *args) {
    PyObject *channel_id;
    if (!PyArg_ParseTuple(args, "O", &channel_id)) {
        return NULL;
    }
    return call_bool1_str(g_notification_channel_exists, channel_id);
}

static int parse_notification_id(PyObject *value, jint *out) {
    if (value == Py_None) {
        *out = -1;
        return 0;
    }
    long long parsed = PyLong_AsLongLong(value);
    if (parsed == -1 && PyErr_Occurred()) {
        return -1;
    }
    if (parsed < 0 || parsed > 0x7fffffffLL) {
        PyErr_SetString(PyExc_ValueError, "notification_id must be between 0 and 2147483647");
        return -1;
    }
    *out = (jint) parsed;
    return 0;
}

static PyObject *py_notify(PyObject *self, PyObject *args) {
    PyObject *title;
    PyObject *text;
    PyObject *channel_id = Py_None;
    PyObject *notification_id = Py_None;
    if (!PyArg_ParseTuple(args, "OO|OO", &title, &text, &channel_id, &notification_id)) {
        return NULL;
    }
    if (channel_id == Py_None && notification_id == Py_None) {
        return call_bool2_str(g_notify, title, text);
    }
    jint parsed_id = -1;
    if (parse_notification_id(notification_id, &parsed_id) != 0) {
        return NULL;
    }
    JNIEnv *env = NULL;
    int attached = 0;
    if (!ensure_platform(&env, &attached)) {
        return NULL;
    }
    jstring jtitle = to_jstring(env, title);
    if (jtitle == NULL && PyErr_Occurred()) {
        release_env(attached);
        return NULL;
    }
    jstring jtext = to_jstring(env, text);
    if (jtext == NULL && PyErr_Occurred()) {
        if (jtitle != NULL) (*env)->DeleteLocalRef(env, jtitle);
        release_env(attached);
        return NULL;
    }
    jstring jchannel = to_jstring(env, channel_id);
    if (jchannel == NULL && PyErr_Occurred()) {
        if (jtitle != NULL) (*env)->DeleteLocalRef(env, jtitle);
        if (jtext != NULL) (*env)->DeleteLocalRef(env, jtext);
        release_env(attached);
        return NULL;
    }
    jboolean result = (*env)->CallStaticBooleanMethod(
            env, g_platform_class, g_notify_with_id, jtitle, jtext, jchannel, parsed_id);
    if (jtitle != NULL) (*env)->DeleteLocalRef(env, jtitle);
    if (jtext != NULL) (*env)->DeleteLocalRef(env, jtext);
    if (jchannel != NULL) (*env)->DeleteLocalRef(env, jchannel);
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        release_env(attached);
        return NULL;
    }
    release_env(attached);
    return PyBool_FromLong(result ? 1 : 0);
}

static PyObject *py_cancel_notification(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *notification_id = Py_None;
    if (!PyArg_ParseTuple(args, "|O", &notification_id)) {
        return NULL;
    }
    if (notification_id == Py_None) {
        return call_void0(g_cancel_notification);
    }
    jint parsed_id = -1;
    if (parse_notification_id(notification_id, &parsed_id) != 0) {
        return NULL;
    }
    return call_void1_int(g_cancel_notification_with_id, parsed_id);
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

static void remove_document_callback(jlong token, PyObject **callback_out) {
    DocumentCallbackEntry **link = &g_document_callbacks;
    while (*link != NULL) {
        DocumentCallbackEntry *entry = *link;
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

static jlong add_document_callback(PyObject *callback) {
    DocumentCallbackEntry *entry = (DocumentCallbackEntry *) malloc(sizeof(*entry));
    if (entry == NULL) {
        PyErr_NoMemory();
        return 0;
    }
    jlong token = g_next_document_token++;
    if (g_next_document_token <= 0) {
        g_next_document_token = 1;
    }
    entry->token = token;
    entry->callback = Py_NewRef(callback);
    entry->next = g_document_callbacks;
    g_document_callbacks = entry;
    return token;
}

static PyObject *py_pick_document(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *mime;
    PyObject *callback;
    if (!PyArg_ParseTuple(args, "OO", &mime, &callback)) {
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
    jlong token = add_document_callback(callback);
    if (token == 0) {
        release_env(attached);
        return NULL;
    }
    jstring jmime = to_jstring(env, mime);
    if (jmime == NULL && PyErr_Occurred()) {
        remove_document_callback(token, NULL);
        release_env(attached);
        return NULL;
    }
    jboolean result = (*env)->CallStaticBooleanMethod(
            env, g_platform_class, g_pick_document, jmime, token);
    if (jmime != NULL) {
        (*env)->DeleteLocalRef(env, jmime);
    }
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        remove_document_callback(token, NULL);
        release_env(attached);
        return NULL;
    }
    if (!result) {
        remove_document_callback(token, NULL);
    }
    release_env(attached);
    return PyBool_FromLong(result ? 1 : 0);
}

static PyObject *py_create_document(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *display_name;
    PyObject *mime;
    PyObject *callback;
    if (!PyArg_ParseTuple(args, "OOO", &display_name, &mime, &callback)) {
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
    jlong token = add_document_callback(callback);
    if (token == 0) {
        release_env(attached);
        return NULL;
    }
    jstring jname = to_jstring(env, display_name);
    if (jname == NULL && PyErr_Occurred()) {
        remove_document_callback(token, NULL);
        release_env(attached);
        return NULL;
    }
    jstring jmime = to_jstring(env, mime);
    if (jmime == NULL && PyErr_Occurred()) {
        if (jname != NULL) (*env)->DeleteLocalRef(env, jname);
        remove_document_callback(token, NULL);
        release_env(attached);
        return NULL;
    }
    jboolean result = (*env)->CallStaticBooleanMethod(
            env, g_platform_class, g_create_document, jname, jmime, token);
    if (jname != NULL) (*env)->DeleteLocalRef(env, jname);
    if (jmime != NULL) (*env)->DeleteLocalRef(env, jmime);
    if ((*env)->ExceptionCheck(env)) {
        raise_java_exception(env);
        remove_document_callback(token, NULL);
        release_env(attached);
        return NULL;
    }
    if (!result) {
        remove_document_callback(token, NULL);
    }
    release_env(attached);
    return PyBool_FromLong(result ? 1 : 0);
}

static PyObject *py_persist_uri_permission(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *uri;
    PyObject *read = Py_None;
    PyObject *write = Py_None;
    if (!PyArg_ParseTuple(args, "O|OO", &uri, &read, &write)) {
        return NULL;
    }
    int read_flag = 1;
    int write_flag = 0;
    if (read != Py_None) {
        read_flag = PyObject_IsTrue(read);
        if (read_flag < 0) {
            return NULL;
        }
    }
    if (write != Py_None) {
        write_flag = PyObject_IsTrue(write);
        if (write_flag < 0) {
            return NULL;
        }
    }
    return call_bool1_str2_bool(
            g_persist_uri_permission, uri, (jboolean) read_flag, (jboolean) write_flag);
}

static PyObject *py_release_uri_permission(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *uri;
    if (!PyArg_ParseTuple(args, "O", &uri)) {
        return NULL;
    }
    return call_bool1_str(g_release_uri_permission, uri);
}

static PyObject *py_copy_content_to_file(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *uri;
    PyObject *path;
    if (!PyArg_ParseTuple(args, "OO", &uri, &path)) {
        return NULL;
    }
    return call_long2_str(g_copy_content_to_file, uri, path);
}

static PyObject *py_copy_file_to_content(PyObject *self, PyObject *args) {
    (void) self;
    PyObject *path;
    PyObject *uri;
    if (!PyArg_ParseTuple(args, "OO", &path, &uri)) {
        return NULL;
    }
    return call_long2_str(g_copy_file_to_content, path, uri);
}

JNIEXPORT void JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyPlatform_nativeRegister(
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
    CACHE_METHOD(g_network_type, "networkType", "()Ljava/lang/String;");
    CACHE_METHOD(g_battery_level, "batteryLevel", "()I");
    CACHE_METHOD(g_is_charging, "isCharging", "()Z");
    CACHE_METHOD(g_app_version, "appVersion", "()Ljava/lang/String;");
    CACHE_METHOD(g_app_version_code, "appVersionCode", "()J");
    CACHE_METHOD(g_device_model, "deviceModel", "()Ljava/lang/String;");
    CACHE_METHOD(
            g_set_clipboard, "setClipboard",
            "(Ljava/lang/String;)Z");
    CACHE_METHOD(g_get_clipboard, "getClipboard", "()Ljava/lang/String;");
    CACHE_METHOD(
            g_share_text, "shareText",
            "(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)Z");
    CACHE_METHOD(g_has_host, "hasHost", "(Ljava/lang/String;)Z");
    CACHE_METHOD(g_host_count, "hostCount", "()I");
    CACHE_METHOD(
            g_invoke_host, "invokeHost",
            "(Ljava/lang/String;Ljava/lang/String;[Ljava/lang/Object;)Ljava/lang/Object;");
    CACHE_METHOD(g_notifications_enabled, "notificationsEnabled", "()Z");
    CACHE_METHOD(
            g_create_notification_channel, "createNotificationChannel",
            "(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)Z");
    CACHE_METHOD(
            g_notification_channel_exists, "notificationChannelExists",
            "(Ljava/lang/String;)Z");
    CACHE_METHOD(g_notify, "notify", "(Ljava/lang/String;Ljava/lang/String;)Z");
    CACHE_METHOD(
            g_notify_with_id, "notifyWithId",
            "(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;I)Z");
    CACHE_METHOD(g_cancel_notification, "cancelNotification", "()V");
    CACHE_METHOD(g_cancel_notification_with_id, "cancelNotificationWithId", "(I)V");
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
    CACHE_METHOD(
            g_pick_document, "pickDocument",
            "(Ljava/lang/String;J)Z");
    CACHE_METHOD(
            g_create_document, "createDocument",
            "(Ljava/lang/String;Ljava/lang/String;J)Z");
    CACHE_METHOD(
            g_persist_uri_permission, "persistUriPermission",
            "(Ljava/lang/String;ZZ)Z");
    CACHE_METHOD(
            g_release_uri_permission, "releaseUriPermission",
            "(Ljava/lang/String;)Z");
    CACHE_METHOD(
            g_copy_content_to_file, "copyContentToFile",
            "(Ljava/lang/String;Ljava/lang/String;)J");
    CACHE_METHOD(
            g_copy_file_to_content, "copyFileToContent",
            "(Ljava/lang/String;Ljava/lang/String;)J");
#undef CACHE_METHOD
}

JNIEXPORT void JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyPlatform_nativePermissionResult(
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
Java_io_github_intersetwq_droidpy_runtime_DroidpyPlatform_nativeDocumentResult(
        JNIEnv *env, jclass cls, jlong token, jstring uri, jstring name, jstring error) {
    (void) cls;
    if (!Py_IsInitialized()) {
        return;
    }
    PyGILState_STATE gil = PyGILState_Ensure();
    PyObject *callback = NULL;
    remove_document_callback((jlong) token, &callback);
    if (callback != NULL) {
        PyObject *py_uri = jstring_to_py(env, uri);
        PyObject *py_name = jstring_to_py(env, name);
        PyObject *py_error = jstring_to_py(env, error);
        if (py_uri != NULL && py_name != NULL && py_error != NULL) {
            PyObject *result = PyObject_CallFunctionObjArgs(
                    callback, py_uri, py_name, py_error, NULL);
            if (result == NULL) {
                PyErr_Print();
            } else {
                Py_DECREF(result);
            }
        } else {
            PyErr_Print();
        }
        Py_XDECREF(py_uri);
        Py_XDECREF(py_name);
        Py_XDECREF(py_error);
        Py_DECREF(callback);
    }
    PyGILState_Release(gil);
}

JNIEXPORT void JNICALL
Java_io_github_intersetwq_droidpy_runtime_DroidpyPlatform_nativeForegroundCancel(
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

static PyMethodDef DroidpyAndroidMethods[] = {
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
    {"network_type", py_network_type, METH_NOARGS,
     "Return the active network type: wifi, cellular, ethernet, vpn, bluetooth, other, none or unknown."},
    {"battery_level", py_battery_level, METH_NOARGS,
     "Return the battery percentage (0-100) or -1 when unavailable."},
    {"is_charging", py_is_charging, METH_NOARGS,
     "Return whether the device battery is charging."},
    {"app_version", py_app_version, METH_NOARGS,
     "Return the application versionName."},
    {"app_version_code", py_app_version_code, METH_NOARGS,
     "Return the application versionCode."},
    {"device_model", py_device_model, METH_NOARGS,
     "Return the device model name."},
    {"set_clipboard", py_set_clipboard, METH_VARARGS,
     "Copy plain text to the system clipboard."},
    {"get_clipboard", py_get_clipboard, METH_NOARGS,
     "Return clipboard text or None when unavailable."},
    {"share_text", py_share_text, METH_VARARGS,
     "Share text through the system chooser."},
    {"call_host", py_call_host, METH_VARARGS,
     "Invoke a registered host callback by name and method with converted arguments."},
    {"has_host", py_has_host, METH_VARARGS,
     "Return whether a named host callback is registered."},
    {"host_count", py_host_count, METH_NOARGS,
     "Return the number of registered host callbacks."},
    {"notifications_enabled", py_notifications_enabled, METH_NOARGS,
     "Return whether app notifications are enabled."},
    {"create_notification_channel", py_create_notification_channel, METH_VARARGS,
     "Create a notification channel (API 26+)."},
    {"notification_channel_exists", py_notification_channel_exists, METH_VARARGS,
     "Return whether a notification channel exists (API 26+)."},
    {"notify", py_notify, METH_VARARGS,
     "Post a notification, optionally on a channel with an explicit id."},
    {"cancel_notification", py_cancel_notification, METH_VARARGS,
     "Cancel the default or explicit notification id."},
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
    {"pick_document", py_pick_document, METH_VARARGS,
     "Open the SAF document picker and invoke callback(uri, name, error)."},
    {"create_document", py_create_document, METH_VARARGS,
     "Open the SAF create-document picker and invoke callback(uri, name, error)."},
    {"persist_uri_permission", py_persist_uri_permission, METH_VARARGS,
     "Take persistable read/write permission for a content URI."},
    {"release_uri_permission", py_release_uri_permission, METH_VARARGS,
     "Release persistable permission for a content URI."},
    {"copy_content_to_file", py_copy_content_to_file, METH_VARARGS,
     "Copy a content URI into a file under filesDir/cacheDir and return the byte count."},
    {"copy_file_to_content", py_copy_file_to_content, METH_VARARGS,
     "Copy a file under filesDir/cacheDir into a writable content URI and return the byte count."},
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef droidpy_android_module = {
    PyModuleDef_HEAD_INIT,
    "droidpy_android",
    "Curated Android platform API for droidpy Python cores.",
    -1,
    DroidpyAndroidMethods,
    NULL,
    NULL,
    NULL,
    NULL
};

PyMODINIT_FUNC PyInit_droidpy_android(void) {
    return PyModule_Create(&droidpy_android_module);
}
