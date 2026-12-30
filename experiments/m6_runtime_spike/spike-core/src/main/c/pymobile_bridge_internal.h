#ifndef PYMOBILE_BRIDGE_INTERNAL_H
#define PYMOBILE_BRIDGE_INTERNAL_H

#include <jni.h>
#include <Python.h>

JavaVM *pymobile_get_vm(void);

JNIEnv *pymobile_get_jni_env(int *attached);

PyMODINIT_FUNC PyInit_pymobile_android(void);

#endif
