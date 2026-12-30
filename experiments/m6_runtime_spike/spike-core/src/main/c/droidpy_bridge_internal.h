#ifndef DROIDPY_BRIDGE_INTERNAL_H
#define DROIDPY_BRIDGE_INTERNAL_H

#include <jni.h>
#include <Python.h>

JavaVM *droidpy_get_vm(void);

JNIEnv *droidpy_get_jni_env(int *attached);

PyMODINIT_FUNC PyInit_droidpy_android(void);

#endif
