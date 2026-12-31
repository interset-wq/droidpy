#ifndef DROIDPY_BRIDGE_INTERNAL_H
#define DROIDPY_BRIDGE_INTERNAL_H

#include <jni.h>
#include <Python.h>

JavaVM *droidpy_get_vm(void);

JNIEnv *droidpy_get_jni_env(int *attached);

PyMODINIT_FUNC PyInit_droidpy_android(void);

jobject droidpy_py_to_java_value(JNIEnv *env, PyObject *value);
PyObject *droidpy_java_to_py_value(JNIEnv *env, jobject object);

#endif
