"""Idiomatic Kotlin code generator for droidpy typed bindings."""

from __future__ import annotations

from .bindings import (
    BindingModel,
    EnumModel,
    FunctionModel,
    HandleModel,
    PojoModel,
    TypeRef,
    _Writer,
    parse_bindings,
)

_KT_KEYWORDS = {
    "as", "break", "class", "continue", "do", "else", "false", "for", "fun",
    "if", "in", "interface", "is", "null", "object", "package", "return",
    "super", "this", "throw", "true", "try", "typealias", "typeof", "val",
    "var", "when", "while", "by", "catch", "constructor", "delegate",
    "dynamic", "field", "file", "finally", "get", "import", "init", "param",
    "property", "receiver", "set", "setparam", "where", "actual", "abstract",
    "annotation", "companion", "const", "crossinline", "data", "enum",
    "expect", "external", "final", "infix", "inline", "inner", "internal",
    "lateinit", "noinline", "open", "operator", "out", "override",
    "private", "protected", "public", "reified", "sealed", "suspend",
    "tailrec", "vararg",
}


def kotlin_str(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("$", "\\$")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _kt_name(name: str) -> str:
    return f"`{name}`" if name in _KT_KEYWORDS else name


def _kt_type(type_ref: TypeRef) -> str:
    kind = type_ref.kind
    if kind == "bool":
        return "Boolean"
    if kind == "int":
        return "Long"
    if kind == "float":
        return "Double"
    if kind == "str":
        return "String"
    if kind == "bytes":
        return "ByteArray"
    if kind == "none":
        return "Unit"
    if kind == "list":
        return f"List<{_kt_type(type_ref.args[0])}>"
    if kind == "dict":
        return f"Map<String, {_kt_type(type_ref.args[0])}>"
    if kind == "optional":
        return _kt_type(type_ref.args[0]) + "?"
    if kind in ("pojo", "enum", "handle", "callable"):
        assert type_ref.name is not None
        return type_ref.name
    raise ValueError(f"unsupported Kotlin type: {kind}")


def _begin_try(writer: _Writer) -> None:
    writer.begin("try {")


def _emit_catch(writer: _Writer, message_expr: str) -> None:
    writer.level -= 1
    writer.line("} catch (e: PyException) {")
    writer.level += 1
    writer.line(f"throw DroidpyException.from(e, {message_expr})")
    writer.level -= 1
    writer.line("}")


def _emit_py_to_kt(
    writer: _Writer,
    expr: str,
    type_ref: TypeRef,
    name: str,
    *,
    context: str,
) -> str:
    kind = type_ref.kind
    if kind == "none":
        return name
    if kind == "optional":
        inner = type_ref.args[0]
        writer.line(f"var {name}: {_kt_type(inner)}? = null")
        writer.begin(f"if (!DroidpyRuntime.isNone({expr})) {{")
        tmp = writer.fresh("value")
        _emit_py_to_kt(writer, expr, inner, tmp, context=context)
        writer.line(f"{name} = {tmp}")
        writer.end("}")
        return name
    if kind == "bool":
        writer.line(f"val {name}: Boolean = {expr}.toBoolean()")
    elif kind == "int":
        writer.line(f"val {name}: Long = {expr}.toLong()")
    elif kind == "float":
        writer.line(f"val {name}: Double = {expr}.toDouble()")
    elif kind == "str":
        writer.line(f"val {name}: String = {expr}.toString()")
    elif kind == "bytes":
        writer.line(f"val {name}: ByteArray = DroidpyRuntime.fromPythonBytes({expr})")
    elif kind == "list":
        inner = type_ref.args[0]
        item_name = writer.fresh("item")
        writer.line(f"val {name}: MutableList<{_kt_type(inner)}> = mutableListOf()")
        writer.begin(f"for ({item_name} in {expr}.asList()) {{")
        converted = writer.fresh("element")
        _emit_py_to_kt(writer, item_name, inner, converted, context=context)
        writer.line(f"{name}.add({converted})")
        writer.end("}")
    elif kind == "dict":
        inner = type_ref.args[0]
        entry_name = writer.fresh("entry")
        writer.line(f"val {name}: MutableMap<String, {_kt_type(inner)}> = mutableMapOf()")
        writer.begin(f"for ({entry_name} in {expr}.asMap().entries) {{")
        converted = writer.fresh("value")
        _emit_py_to_kt(writer, f"{entry_name}.value", inner, converted, context=context)
        writer.line(f"{name}[{entry_name}.key.toString()] = {converted}")
        writer.end("}")
    elif kind in ("pojo", "enum", "handle"):
        assert type_ref.name is not None
        writer.line(f"val {name}: {type_ref.name} = {type_ref.name}.fromPython({expr})")
    elif kind == "callable":
        assert type_ref.name is not None and type_ref.returns is not None
        callback = type_ref.name
        fn_name = writer.fresh("callback")
        writer.line(f"val {fn_name}: DroidpyObject = {expr}.persist()")
        args = ", ".join(
            f"arg{index}: {_kt_type(param)}" for index, param in enumerate(type_ref.args)
        )
        lambda_head = f"{callback} {{ {args} ->" if args else f"{callback} {{"
        writer.begin(f"val {name}: {callback} = {lambda_head}")
        writer.begin("DroidpyScope.open().use {")
        _begin_try(writer)
        py_args: list[str] = []
        for index, param_type in enumerate(type_ref.args):
            py_name = writer.fresh("pyArg")
            _emit_kt_to_py(writer, f"arg{index}", param_type, py_name, context=context)
            py_args.append(py_name)
        call_expr = f"{fn_name}.call({', '.join(py_args)})"
        if type_ref.returns.kind == "none":
            writer.line(call_expr)
            writer.line("Unit")
        else:
            out_name = writer.fresh("callResult")
            writer.line(f"val {out_name}: DroidpyObject = {call_expr}")
            result_name = writer.fresh("result")
            _emit_py_to_kt(writer, out_name, type_ref.returns, result_name, context=context)
            writer.line(result_name)
        _emit_catch(writer, kotlin_str(_callback_context(context)))
        writer.end("}")
        writer.end("}")
    else:
        raise ValueError(f"unsupported Python-to-Kotlin conversion: {kind}")
    return name


def _callback_context(context: str) -> str:
    return context + "$callback"


def _emit_kt_to_py(
    writer: _Writer,
    expr: str,
    type_ref: TypeRef,
    name: str,
    *,
    context: str,
) -> str:
    kind = type_ref.kind
    if kind == "optional":
        inner = type_ref.args[0]
        writer.begin(f"val {name}: Any? = if ({expr} == null) {{")
        writer.line("null")
        writer.level -= 1
        writer.line("} else {")
        writer.level += 1
        tmp = writer.fresh("value")
        _emit_kt_to_py(writer, expr, inner, tmp, context=context)
        writer.line(tmp)
        writer.level -= 1
        writer.line("}")
        return name
    if kind in ("bool", "int", "float", "str"):
        writer.line(f"val {name}: Any? = {expr}")
    elif kind == "bytes":
        writer.line(f"val {name}: Any? = DroidpyRuntime.toPythonBytes({expr})")
    elif kind == "list":
        inner = type_ref.args[0]
        list_name = writer.fresh("list")
        item_name = writer.fresh("item")
        writer.line(f"val {list_name}: DroidpyObject = DroidpyRuntime.newList()")
        writer.begin(f"for ({item_name} in {expr}) {{")
        py_item = writer.fresh("pyItem")
        _emit_kt_to_py(writer, item_name, inner, py_item, context=context)
        writer.line(f'{list_name}.callAttr("append", {py_item})')
        writer.end("}")
        writer.line(f"val {name}: Any? = {list_name}")
    elif kind == "dict":
        inner = type_ref.args[0]
        dict_name = writer.fresh("dict")
        entry_name = writer.fresh("entry")
        writer.line(f"val {dict_name}: DroidpyObject = DroidpyRuntime.newDict()")
        writer.begin(f"for ({entry_name} in {expr}.entries) {{")
        py_value = writer.fresh("pyValue")
        _emit_kt_to_py(writer, f"{entry_name}.value", inner, py_value, context=context)
        writer.line(f'{dict_name}.callAttr("__setitem__", {entry_name}.key, {py_value})')
        writer.end("}")
        writer.line(f"val {name}: Any? = {dict_name}")
    elif kind in ("pojo", "enum"):
        writer.line(f"val {name}: Any? = {expr}.toPython()")
    elif kind == "handle":
        writer.line(f"val {name}: Any? = {expr}.pythonObject()")
    elif kind == "callable":
        writer.line(f'val {name}: Any? = DroidpyRuntime.wrapCallback({expr}, "call")')
    elif kind == "none":
        writer.line(f"val {name}: Any? = DroidpyRuntime.none()")
    else:
        raise ValueError(f"unsupported Kotlin-to-Python conversion: {kind}")
    return name


def _render_runtime_kt(namespace: str, shared_runtime: dict | None = None) -> str:
    if shared_runtime is not None:
        host_import = "import io.github.intersetwq.droidpy.runtime.DroidpyRuntimeHost\n"
        init_code = (
            "        DroidpyRuntimeHost.ensureCore(\n"
            "            application,\n"
            f"            {kotlin_str(str(shared_runtime['core_id']))},\n"
            f"            {kotlin_str(str(shared_runtime['asset_path']))},\n"
            "        )"
        )
    else:
        host_import = ""
        init_code = "        DroidpyBridge.initialize(application)"
    template = '''package __NAMESPACE__

import android.content.Context
import android.content.pm.ApplicationInfo

import io.github.intersetwq.droidpy.runtime.DroidpyBridge
import io.github.intersetwq.droidpy.runtime.DroidpyObject
import io.github.intersetwq.droidpy.runtime.DroidpyProfiler
__HOST_IMPORT__
import java.util.concurrent.CompletableFuture
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.function.Supplier
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlin.coroutines.suspendCoroutine

/** Generated by droidpy. Do not edit. */
internal object DroidpyRuntime {
    private val modules = ConcurrentHashMap<String, DroidpyObject>()
    private val executor: ExecutorService = Executors.newCachedThreadPool { runnable ->
        Thread(runnable, "droidpy-call").apply { isDaemon = true }
    }
    @Volatile private var helper: DroidpyObject? = null
    @Volatile private var noneValue: DroidpyObject? = null

    @Synchronized
    fun initialize(context: Context) {
        val application = context.applicationContext
__INIT_CODE__
        val debuggable = (application.applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) != 0
        DroidpyHandles.setDebug(debuggable)
    }

    fun isStarted(): Boolean = DroidpyBridge.isStarted()

    fun ensureStarted() {
        DroidpyBridge.ensureStarted()
    }

    fun helper(): DroidpyObject {
        ensureStarted()
        helper?.let { return it }
        synchronized(DroidpyRuntime) {
            helper?.let { return it }
            val loaded = module("_droidpy_runtime")
            helper = loaded
            return loaded
        }
    }

    fun module(name: String): DroidpyObject {
        ensureStarted()
        modules[name]?.let { return it }
        val loaded = DroidpyBridge.module(name).persist()
        val raced = modules.putIfAbsent(name, loaded)
        return raced ?: loaded
    }

    fun getAttr(target: DroidpyObject, name: String): DroidpyObject =
        helper().callAttr("get_attr", target, name)

    fun setAttr(target: DroidpyObject, name: String, value: Any?) {
        helper().callAttr("set_attr", target, name, value)
    }

    fun hasAttr(target: DroidpyObject, name: String): Boolean =
        helper().callAttr("has_attr", target, name).toBoolean()

    fun isNone(value: DroidpyObject): Boolean = value.isNone()

    fun none(): DroidpyObject {
        noneValue?.let { return it }
        synchronized(DroidpyRuntime) {
            noneValue?.let { return it }
            val loaded = DroidpyBridge.none().persist()
            noneValue = loaded
            return loaded
        }
    }

    fun newList(): DroidpyObject = DroidpyBridge.newList()

    fun newDict(): DroidpyObject = DroidpyBridge.newDict()

    fun getClass(moduleName: String, className: String): DroidpyObject =
        DroidpyBridge.getClass(moduleName, className)

    fun enumMember(moduleName: String, enumName: String, member: String): DroidpyObject =
        DroidpyBridge.enumMember(moduleName, enumName, member)

    fun wrapCallback(callback: Any?, method: String): DroidpyObject =
        DroidpyBridge.wrapCallback(callback, method)

    fun toPythonBytes(value: ByteArray): DroidpyObject = DroidpyBridge.fromBytes(value)

    fun fromPythonBytes(value: DroidpyObject): ByteArray = DroidpyBridge.toBytes(value)

    fun persist(value: DroidpyObject): DroidpyObject = value.persist()

    fun <T> profile(label: String, body: () -> T): T =
        DroidpyProfiler.measure(label, Supplier { body() })

    fun <T> async(block: () -> T): CompletableFuture<T> {
        val future = CompletableFuture<T>()
        executor.execute {
            try {
                future.complete(block())
            } catch (error: Throwable) {
                future.completeExceptionally(error)
            }
        }
        return future
    }

    fun asyncVoid(block: () -> Unit): CompletableFuture<Void> {
        val future = CompletableFuture<Void>()
        executor.execute {
            try {
                block()
                future.complete(null)
            } catch (error: Throwable) {
                future.completeExceptionally(error)
            }
        }
        return future
    }

    suspend fun <T> awaitAsync(block: () -> T): T = suspendCoroutine { continuation ->
        executor.execute {
            try {
                continuation.resume(block())
            } catch (error: Throwable) {
                continuation.resumeWithException(error)
            }
        }
    }
}
'''
    return (
        template.replace("__NAMESPACE__", namespace)
        .replace("__HOST_IMPORT__", host_import)
        .replace("__INIT_CODE__", init_code)
    )


def _render_handles_kt(namespace: str) -> str:
    template = '''package __NAMESPACE__

import io.github.intersetwq.droidpy.runtime.DroidpyObject
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicLong

/** Generated by droidpy. Do not edit. */
internal object DroidpyHandles {
    private data class Entry(
        val obj: DroidpyObject,
        val typeName: String,
        val allocation: String?,
    )

    private val nextId = AtomicLong()
    private val live = ConcurrentHashMap<Long, Entry>()

    @Volatile
    private var debugEnabled = false

    fun setDebug(enabled: Boolean) {
        debugEnabled = enabled
    }

    fun isDebugEnabled(): Boolean = debugEnabled

    fun register(obj: DroidpyObject, typeName: String): Long {
        obj.persist()
        val id = nextId.incrementAndGet()
        val allocation = if (debugEnabled) captureAllocation() else null
        live[id] = Entry(obj, typeName, allocation)
        return id
    }

    fun acquire(id: Long): DroidpyObject {
        val entry = live[id]
            ?: throw IllegalStateException("droidpy handle $id has already been closed")
        return entry.obj
    }

    fun release(id: Long) {
        val entry = live.remove(id) ?: return
        try {
            entry.obj.close()
        } catch (_: RuntimeException) {
            // The Python object is being released; its close hook already ran.
        }
    }

    fun openCount(): Int = live.size

    fun dumpLeaks(): String {
        val ids = live.keys.sorted()
        val builder = StringBuilder()
        builder.append("open handles: ").append(ids.size).append('\\n')
        for (id in ids) {
            val entry = live[id] ?: continue
            builder.append("handle ").append(id).append(' ').append(entry.typeName)
            if (!entry.allocation.isNullOrEmpty()) {
                builder.append('\\n').append(entry.allocation)
            }
            builder.append('\\n')
        }
        return builder.toString().trim()
    }

    private fun captureAllocation(): String {
        val frames = Throwable().stackTrace
        val builder = StringBuilder()
        val limit = minOf(frames.size, 12)
        for (index in 2 until limit) {
            if (index > 2) {
                builder.append('\\n')
            }
            builder.append("at ").append(frames[index])
        }
        return builder.toString()
    }
}
'''
    return template.replace("__NAMESPACE__", namespace)


def _render_exception_kt(namespace: str) -> str:
    template = '''package __NAMESPACE__

import io.github.intersetwq.droidpy.runtime.PyException

private fun buildDroidpyMessage(type: String, message: String, traceback: String): String {
    val head = if (message.isEmpty()) type else "$type: $message"
    if (traceback.isEmpty() || traceback == head) {
        return head
    }
    return head + "\\n" + traceback
}

/** Generated by droidpy. Do not edit. */
class DroidpyException internal constructor(
    val pythonType: String,
    val pythonMessage: String,
    val pythonTraceback: String,
    cause: PyException?,
) : RuntimeException(buildDroidpyMessage(pythonType, pythonMessage, pythonTraceback), cause) {
    companion object {
        internal fun from(error: PyException, context: String): DroidpyException {
            val raw = error.message ?: ""
            val normalized = raw.replace("\\r\\n", "\\n")
            val lines = normalized.split("\\n")
            var last = ""
            for (index in lines.indices.reversed()) {
                if (lines[index].trim().isNotEmpty()) {
                    last = lines[index].trim()
                    break
                }
            }
            var type = "PythonError"
            var message = last
            val colon = last.indexOf(':')
            if (colon > 0) {
                val candidate = last.substring(0, colon).trim()
                if (Regex("[A-Za-z_][A-Za-z0-9_.]*").matches(candidate)) {
                    type = candidate
                    message = last.substring(colon + 1).trim()
                }
            }
            val limit = minOf(lines.size, 40)
            val traceback = StringBuilder()
            for (index in 0 until limit) {
                if (index > 0) {
                    traceback.append('\\n')
                }
                traceback.append(lines[index])
            }
            if (lines.size > limit) {
                traceback.append("\\n... (trimmed)")
            }
            if (traceback.length > 6000) {
                traceback.setLength(6000)
                traceback.append("\\n... (trimmed)")
            }
            var trimmed = traceback.toString().trim()
            if (trimmed.isEmpty()) {
                trimmed = last
            }
            return DroidpyException(type, message, trimmed, error)
        }
    }
}
'''
    return template.replace("__NAMESPACE__", namespace)


def _render_callback_kt(callback, namespace: str) -> str:
    writer = _Writer()
    writer.line(f"package {namespace}")
    writer.line()
    writer.line("/** Generated by droidpy from a Python Callable annotation. Do not edit. */")
    writer.begin(f"fun interface {callback.name} {{")
    args = ", ".join(
        f"arg{index}: {_kt_type(param)}"
        for index, param in enumerate(callback.params)
    )
    writer.line(f"fun call({args}): {_kt_type(callback.returns)}")
    writer.end("}")
    return writer.render()


def _render_enum_kt(enum: EnumModel, namespace: str) -> str:
    writer = _Writer()
    writer.line(f"package {namespace}")
    writer.line()
    writer.line("import io.github.intersetwq.droidpy.runtime.DroidpyObject")
    writer.line()
    writer.line(f"/** Generated by droidpy from enum {enum.module}.{enum.name}. Do not edit. */")
    writer.begin(f"enum class {enum.name} {{")
    for index, member in enumerate(enum.members):
        suffix = ";" if index == len(enum.members) - 1 else ","
        writer.line(member + suffix)
    writer.line()
    writer.line(
        f"internal fun toPython(): DroidpyObject = "
        f"DroidpyRuntime.enumMember({kotlin_str(enum.module)}, {kotlin_str(enum.name)}, name)"
    )
    writer.line()
    writer.begin("companion object {")
    writer.begin(f"internal fun fromPython(value: DroidpyObject): {enum.name} {{")
    writer.line('val member = DroidpyRuntime.getAttr(value, "name").toString()')
    writer.begin(f"for (candidate in {enum.name}.values()) {{")
    writer.begin("if (candidate.name == member) {")
    writer.line("return candidate")
    writer.end("}")
    writer.end("}")
    writer.line(
        f"throw IllegalArgumentException({kotlin_str(f'unknown {enum.name} member: ')} + member)"
    )
    writer.end("}")
    writer.end("}")
    writer.end("}")
    return writer.render()


def _has_bytes_field(pojo: PojoModel) -> bool:
    return any(field.type.kind == "bytes" for field in pojo.fields)


def _render_pojo_kt(pojo: PojoModel, namespace: str) -> str:
    writer = _Writer()
    writer.line(f"package {namespace}")
    writer.line()
    writer.line("import io.github.intersetwq.droidpy.runtime.DroidpyObject")
    writer.line()
    writer.line(
        f"/** Generated by droidpy from dataclass {pojo.module}.{pojo.name}. Do not edit. */"
    )
    if pojo.fields:
        writer.begin(f"data class {pojo.name}(")
        for field in pojo.fields:
            default = f" = {field.kotlin_default}" if field.kotlin_default is not None else ""
            writer.line(
                f"val {_kt_name(field.java_name)}: {_kt_type(field.type)}{default},"
            )
        writer.end(") {")
    else:
        writer.begin(f"class {pojo.name} {{")
    if _has_bytes_field(pojo):
        writer.line()
        writer.line("override fun equals(other: Any?): Boolean {")
        writer.level += 1
        writer.line("if (this === other) return true")
        writer.line(f"if (other !is {pojo.name}) return false")
        conditions = []
        for field in pojo.fields:
            name = _kt_name(field.java_name)
            if field.type.kind == "bytes":
                conditions.append(f"this.{name}.contentEquals(other.{name})")
            else:
                conditions.append(f"this.{name} == other.{name}")
        writer.line("return " + " && ".join(conditions))
        writer.level -= 1
        writer.line("}")
        writer.line()
        writer.line("override fun hashCode(): Int {")
        writer.level += 1
        writer.line("var result = 1")
        for field in pojo.fields:
            name = _kt_name(field.java_name)
            if field.type.kind == "bytes":
                expr = f"{name}.contentHashCode()"
            elif field.type.kind == "int":
                expr = f"{name}.hashCode()"
            else:
                expr = f"{name}?.hashCode() ?: 0"
            writer.line(f"result = 31 * result + {expr}")
        writer.line("return result")
        writer.level -= 1
        writer.line("}")
    writer.line()
    writer.begin("internal fun toPython(): DroidpyObject {")
    writer.line(
        f"val cls = DroidpyRuntime.getClass({kotlin_str(pojo.module)}, {kotlin_str(pojo.name)})"
    )
    py_fields: list[str] = []
    for field in pojo.fields:
        var = writer.fresh("field")
        _emit_kt_to_py(
            writer,
            _kt_name(field.java_name),
            field.type,
            var,
            context=f"{pojo.module}.{pojo.name}.{field.python_name}",
        )
        py_fields.append(var)
    writer.line(f"return cls.call({', '.join(py_fields)})")
    writer.end("}")
    writer.line()
    writer.begin("companion object {")
    writer.begin(f"internal fun fromPython(value: DroidpyObject): {pojo.name} {{")
    args: list[str] = []
    for field in pojo.fields:
        var = writer.fresh("field")
        _emit_py_to_kt(
            writer,
            f"DroidpyRuntime.getAttr(value, {kotlin_str(field.python_name)})",
            field.type,
            var,
            context=f"{pojo.module}.{pojo.name}.{field.python_name}",
        )
        args.append(var)
    writer.line(f"return {pojo.name}({', '.join(args)})")
    writer.end("}")
    writer.end("}")
    writer.end("}")
    return writer.render()


def _emit_call_body(
    writer: _Writer,
    *,
    call_expr: str,
    returns: TypeRef,
    context: str,
) -> None:
    if returns.kind == "none":
        writer.line(call_expr)
        writer.line("Unit")
        return
    result = writer.fresh("result")
    writer.line(f"val {result}: DroidpyObject = {call_expr}")
    converted = writer.fresh("value")
    _emit_py_to_kt(writer, result, returns, converted, context=context)
    writer.line(converted)


def _render_client_function_kt(writer: _Writer, function: FunctionModel) -> None:
    params = ", ".join(
        f"{_kt_name(param.java_name)}: {_kt_type(param.type)}"
        for param in function.params
    )
    args = ", ".join(_kt_name(param.java_name) for param in function.params)
    return_type = _kt_type(function.returns)
    context = f"{function.module}.{function.python_name}"
    name = _kt_name(function.java_name)
    async_name = _kt_name(function.java_name + "Async")
    await_name = _kt_name(function.java_name + "Await")
    writer.line("@JvmStatic")
    writer.begin(f"fun {name}({params}): {return_type} {{")
    writer.begin(f"return DroidpyRuntime.profile({kotlin_str(context)}) {{")
    writer.line("DroidpyRuntime.ensureStarted()")
    writer.begin("DroidpyScope.open().use {")
    _begin_try(writer)
    writer.line(
        f"val function = DroidpyRuntime.getAttr("
        f"DroidpyRuntime.module({kotlin_str(function.module)}), "
        f"{kotlin_str(function.python_name)})"
    )
    py_args: list[str] = []
    for param in function.params:
        var = writer.fresh("pyArg")
        _emit_kt_to_py(
            writer,
            _kt_name(param.java_name),
            param.type,
            var,
            context=context,
        )
        py_args.append(var)
    _emit_call_body(
        writer,
        call_expr=f"function.call({', '.join(py_args)})",
        returns=function.returns,
        context=context,
    )
    _emit_catch(writer, kotlin_str(context))
    writer.end("}")
    writer.end("}")
    writer.end("}")
    writer.line()

    if function.returns.kind == "none":
        async_type = "Void"
        async_call = f"DroidpyRuntime.asyncVoid {{ {name}({args}) }}"
        await_type = "Unit"
        await_body = f"{name}({args})"
    else:
        async_type = return_type
        async_call = f"DroidpyRuntime.async {{ {name}({args}) }}"
        await_type = return_type
        await_body = f"{name}({args})"
    writer.line("@JvmStatic")
    writer.line(f"fun {async_name}({params}): CompletableFuture<{async_type}> =")
    writer.level += 1
    writer.line(async_call)
    writer.level -= 1
    writer.line()
    writer.line(f"suspend fun {await_name}({params}): {await_type} =")
    writer.level += 1
    writer.line(f"DroidpyRuntime.awaitAsync {{ {await_body} }}")
    writer.level -= 1
    writer.line()


def _render_client_kt(model: BindingModel, namespace: str) -> str:
    writer = _Writer()
    writer.line(f"package {namespace}")
    writer.line()
    writer.line("import android.content.Context")
    writer.line()
    writer.line("import io.github.intersetwq.droidpy.runtime.PyException")
    writer.line("import io.github.intersetwq.droidpy.runtime.DroidpyObject")
    writer.line("import io.github.intersetwq.droidpy.runtime.DroidpyScope")
    writer.line()
    writer.line("import java.util.concurrent.CompletableFuture")
    writer.line()
    writer.line("/** Generated by droidpy typed bindings. Do not edit. */")
    writer.begin(f"object {model.client_class} {{")
    writer.line("@JvmStatic")
    writer.begin("fun initialize(context: Context) {")
    writer.line("DroidpyRuntime.initialize(context)")
    writer.end("}")
    writer.line()
    writer.line("@JvmStatic")
    writer.line("fun isInitialized(): Boolean = DroidpyRuntime.isStarted()")
    writer.line()
    writer.line("@JvmStatic")
    writer.begin("fun setHandleDebug(enabled: Boolean) {")
    writer.line("DroidpyHandles.setDebug(enabled)")
    writer.end("}")
    writer.line()
    writer.line("@JvmStatic")
    writer.line("fun openHandleCount(): Int = DroidpyHandles.openCount()")
    writer.line()
    writer.line("@JvmStatic")
    writer.line("fun dumpOpenHandles(): String = DroidpyHandles.dumpLeaks()")
    writer.line()
    for function in model.functions:
        _render_client_function_kt(writer, function)
    writer.end("}")
    return writer.render()


def _render_handle_kt(handle: HandleModel, namespace: str) -> str:
    writer = _Writer()
    writer.line(f"package {namespace}")
    writer.line()
    writer.line("import io.github.intersetwq.droidpy.runtime.PyException")
    writer.line("import io.github.intersetwq.droidpy.runtime.DroidpyObject")
    writer.line("import io.github.intersetwq.droidpy.runtime.DroidpyScope")
    writer.line()
    writer.line("import java.util.concurrent.CompletableFuture")
    writer.line()
    writer.line(f"/** Generated by droidpy from class {handle.module}.{handle.name}. Do not edit. */")
    writer.begin(f"class {handle.name} : AutoCloseable {{")
    writer.line("private val handle: Long")
    writer.line("@Volatile private var closed: Boolean = false")
    writer.line()
    ctor_params = ", ".join(
        f"{_kt_name(param.java_name)}: {_kt_type(param.type)}"
        for param in handle.init_params
    )
    writer.begin(f"constructor({ctor_params}) {{")
    writer.line("DroidpyRuntime.ensureStarted()")
    writer.begin("val created = DroidpyScope.open().use {")
    _begin_try(writer)
    writer.line(
        f"val cls = DroidpyRuntime.getClass({kotlin_str(handle.module)}, {kotlin_str(handle.name)})"
    )
    py_args: list[str] = []
    for param in handle.init_params:
        var = writer.fresh("pyArg")
        _emit_kt_to_py(
            writer,
            _kt_name(param.java_name),
            param.type,
            var,
            context=f"{handle.module}.{handle.name}.__init__",
        )
        py_args.append(var)
    writer.line(f"val instance = cls.call({', '.join(py_args)})")
    writer.line(
        f"DroidpyHandles.register(instance, {kotlin_str(f'{handle.module}.{handle.name}')})"
    )
    _emit_catch(writer, kotlin_str(f"{handle.module}.{handle.name}.__init__"))
    writer.end("}")
    writer.line("this.handle = created")
    writer.end("}")
    writer.line()
    writer.begin("private constructor(handle: Long) {")
    writer.line("this.handle = handle")
    writer.end("}")
    writer.line()
    writer.begin("internal fun pythonObject(): DroidpyObject {")
    writer.begin("if (closed) {")
    writer.line(f"throw IllegalStateException({kotlin_str(f'{handle.name} is closed')})")
    writer.end("}")
    writer.line("return DroidpyHandles.acquire(handle)")
    writer.end("}")
    writer.line()
    for method in handle.methods:
        params = ", ".join(
            f"{_kt_name(param.java_name)}: {_kt_type(param.type)}"
            for param in method.params
        )
        args = ", ".join(_kt_name(param.java_name) for param in method.params)
        context = f"{handle.module}.{handle.name}.{method.python_name}"
        name = _kt_name(method.java_name)
        async_name = _kt_name(method.java_name + "Async")
        await_name = _kt_name(method.java_name + "Await")
        return_type = _kt_type(method.returns)
        writer.begin(f"fun {name}({params}): {return_type} {{")
        writer.begin(f"return DroidpyRuntime.profile({kotlin_str(context)}) {{")
        writer.line("val target = pythonObject()")
        writer.begin("DroidpyScope.open().use {")
        _begin_try(writer)
        py_args: list[str] = []
        for param in method.params:
            var = writer.fresh("pyArg")
            _emit_kt_to_py(
                writer,
                _kt_name(param.java_name),
                param.type,
                var,
                context=context,
            )
            py_args.append(var)
        call_args = ", ".join([kotlin_str(method.python_name), *py_args])
        _emit_call_body(
            writer,
            call_expr=f"target.callAttr({call_args})",
            returns=method.returns,
            context=context,
        )
        _emit_catch(writer, kotlin_str(context))
        writer.end("}")
        writer.end("}")
        writer.end("}")
        writer.line()
        if method.returns.kind == "none":
            async_type = "Void"
            async_call = f"DroidpyRuntime.asyncVoid {{ {name}({args}) }}"
            await_type = "Unit"
            await_body = f"{name}({args})"
        else:
            async_type = return_type
            async_call = f"DroidpyRuntime.async {{ {name}({args}) }}"
            await_type = return_type
            await_body = f"{name}({args})"
        writer.line(f"fun {async_name}({params}): CompletableFuture<{async_type}> =")
        writer.level += 1
        writer.line(async_call)
        writer.level -= 1
        writer.line()
        writer.line(f"suspend fun {await_name}({params}): {await_type} =")
        writer.level += 1
        writer.line(f"DroidpyRuntime.awaitAsync {{ {await_body} }}")
        writer.level -= 1
        writer.line()
    for prop in handle.properties:
        context = f"{handle.module}.{handle.name}.{prop.python_name}"
        prop_name = prop.getter[3:]
        prop_name = prop_name[:1].lower() + prop_name[1:]
        kt_prop = _kt_name(prop_name)
        prop_type = _kt_type(prop.type)
        keyword = "var" if prop.setter is not None else "val"
        writer.line(f"{keyword} {kt_prop}: {prop_type}")
        writer.begin("get() {")
        writer.begin(f"return DroidpyRuntime.profile({kotlin_str(context)}) {{")
        writer.line("val target = pythonObject()")
        writer.begin("DroidpyScope.open().use {")
        _begin_try(writer)
        writer.line(
            f"val value = DroidpyRuntime.getAttr(target, {kotlin_str(prop.python_name)})"
        )
        converted = writer.fresh("value")
        _emit_py_to_kt(writer, "value", prop.type, converted, context=context)
        writer.line(converted)
        _emit_catch(writer, kotlin_str(context))
        writer.end("}")
        writer.end("}")
        writer.end("}")
        if prop.setter is not None:
            writer.begin("set(value) {")
            writer.begin(f"DroidpyRuntime.profile({kotlin_str(context)}) {{")
            writer.line("val target = pythonObject()")
            writer.begin("DroidpyScope.open().use {")
            _begin_try(writer)
            py_value = writer.fresh("pyValue")
            _emit_kt_to_py(writer, "value", prop.type, py_value, context=context)
            writer.line(
                f"DroidpyRuntime.setAttr(target, {kotlin_str(prop.python_name)}, {py_value})"
            )
            _emit_catch(writer, kotlin_str(context))
            writer.end("}")
            writer.end("}")
            writer.end("}")
        writer.line()
    writer.begin("override fun close() {")
    writer.begin("if (closed) {")
    writer.line("return")
    writer.end("}")
    writer.line("closed = true")
    writer.begin("DroidpyScope.open().use {")
    _begin_try(writer)
    if handle.has_close:
        writer.line("val target = DroidpyHandles.acquire(handle)")
        writer.begin('if (DroidpyRuntime.hasAttr(target, "close")) {')
        writer.line('target.callAttr("close")')
        writer.end("}")
    else:
        writer.line("Unit")
    writer.level -= 1
    writer.line("} catch (e: PyException) {")
    writer.level += 1
    writer.line(
        f"throw DroidpyException.from(e, {kotlin_str(f'{handle.module}.{handle.name}.close')})"
    )
    writer.level -= 1
    writer.line("} finally {")
    writer.level += 1
    writer.line("DroidpyHandles.release(handle)")
    writer.level -= 1
    writer.line("}")
    writer.end("}")
    writer.end("}")
    writer.line()
    writer.begin("companion object {")
    writer.line(f"internal fun fromPython(value: DroidpyObject): {handle.name} =")
    writer.level += 1
    writer.line(
        f"{handle.name}(DroidpyHandles.register(value, {kotlin_str(f'{handle.module}.{handle.name}')}))"
    )
    writer.level -= 1
    writer.end("}")
    writer.end("}")
    return writer.render()


def generate_kotlin_bindings(
    config,
    shared_runtime: dict | None = None,
    runtime: str = "droidpy",
) -> dict[str, str]:
    """Parse ``[bind]`` exports and return generated Kotlin files."""
    if runtime not in ("droidpy", "jni"):
        raise ValueError(f"unsupported bindings runtime: {runtime}")
    if not config.bind.exports:
        return {}
    model = parse_bindings(config)
    namespace = config.android.namespace
    if config.bind.language == "both":
        namespace = namespace + ".kt"
    files: dict[str, str] = {
        "DroidpyRuntime.kt": _render_runtime_kt(namespace, shared_runtime),
        "DroidpyHandles.kt": _render_handles_kt(namespace),
        "DroidpyException.kt": _render_exception_kt(namespace),
        f"{model.client_class}.kt": _render_client_kt(model, namespace),
    }
    for pojo in model.pojos:
        files[f"{pojo.name}.kt"] = _render_pojo_kt(pojo, namespace)
    for enum in model.enums:
        files[f"{enum.name}.kt"] = _render_enum_kt(enum, namespace)
    for callback in model.callbacks:
        files[f"{callback.name}.kt"] = _render_callback_kt(callback, namespace)
    for handle in model.handles:
        files[f"{handle.name}.kt"] = _render_handle_kt(handle, namespace)
    return files
