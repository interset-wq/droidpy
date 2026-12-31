"""Runtime helpers imported by droidpy generated Java bindings."""


def is_none(value):
    return value is None


def none():
    return None


def get_attr(target, name):
    return getattr(target, name)


def set_attr(target, name, value):
    setattr(target, name, value)


def has_attr(target, name):
    return hasattr(target, name)


def wrap_callback(java_object, method_name):
    method = getattr(java_object, method_name)

    def callback(*args):
        return method(*args)

    return callback


def to_bytes(value):
    return bytes(value)


def diagnostics_json():
    import json

    import droidpy_loader

    return json.dumps(droidpy_loader.diagnostics(), sort_keys=True)
