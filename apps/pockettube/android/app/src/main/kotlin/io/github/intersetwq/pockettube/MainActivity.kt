package io.github.intersetwq.pockettube

import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.Intent
import android.os.Handler
import android.os.Looper
import androidx.core.content.FileProvider
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import io.github.intersetwq.pymobile.ytdlpcore.YtdlpCore
import java.io.File
import java.security.SecureRandom
import java.util.concurrent.Executors

class MainActivity : FlutterActivity() {
    companion object {
        private const val CHANNEL = "io.github.intersetwq.pockettube/native"

        // The Python core lives in process-global module state, so its port and
        // token must outlive individual Activity instances. A static executor
        // also serializes concurrent startCore calls across recreations.
        private val executor = Executors.newSingleThreadExecutor()

        @Volatile
        private var corePort: Int? = null

        @Volatile
        private var coreToken: String? = null
    }

    private val mainHandler = Handler(Looper.getMainLooper())

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, CHANNEL)
            .setMethodCallHandler { call, result ->
                when (call.method) {
                    "startCore" -> startCore(result)
                    "openFile" -> openFile(
                        call.argument<String>("name"),
                        call.argument<String>("mime"),
                        result,
                    )
                    "shareFile" -> shareFile(
                        call.argument<String>("name"),
                        call.argument<String>("mime"),
                        call.argument<String>("title"),
                        result,
                    )
                    else -> result.notImplemented()
                }
            }
    }

    /**
     * Boots the embedded ytdlp_core Python service on a worker thread and
     * returns {port, token} for the loopback HTTP API.
     */
    private fun startCore(result: MethodChannel.Result) {
        val readyPort = corePort
        if (readyPort != null) {
            result.success(mapOf("port" to readyPort, "token" to coreToken))
            return
        }
        executor.execute {
            try {
                val existingPort = corePort
                if (existingPort != null) {
                    mainHandler.post {
                        result.success(mapOf("port" to existingPort, "token" to coreToken))
                    }
                    return@execute
                }
                val token = randomToken()
                val dataDir = File(filesDir, "ytdlp").absolutePath
                val started = YtdlpCore.start(applicationContext, dataDir, token)
                corePort = started
                coreToken = token
                mainHandler.post { result.success(mapOf("port" to started, "token" to token)) }
            } catch (error: Throwable) {
                mainHandler.post {
                    result.error(
                        "core_start_failed",
                        error.message ?: error.toString(),
                        error.stackTraceToString(),
                    )
                }
            }
        }
    }

    private fun randomToken(): String {
        val bytes = ByteArray(24)
        SecureRandom().nextBytes(bytes)
        return bytes.joinToString("") { "%02x".format(it) }
    }

    private fun resolveDownload(name: String?): File {
        if (name.isNullOrEmpty() || name.contains('/') || name.contains('\\')) {
            throw IllegalArgumentException("Invalid file name")
        }
        val dir = File(filesDir, "ytdlp/downloads").canonicalFile
        val file = File(dir, name).canonicalFile
        if (file.parentFile != dir || !file.isFile) {
            throw IllegalArgumentException("File is not available")
        }
        return file
    }

    private fun openFile(name: String?, mime: String?, result: MethodChannel.Result) {
        try {
            val file = resolveDownload(name)
            val uri = FileProvider.getUriForFile(this, "$packageName.fileprovider", file)
            val type = if (mime.isNullOrBlank()) "*/*" else mime
            val intent = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(uri, type)
                clipData = ClipData.newRawUri(file.name, uri)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            startActivity(intent)
            result.success(true)
        } catch (error: ActivityNotFoundException) {
            result.error("no_handler", "No app on this device can open this file type.", null)
        } catch (error: Throwable) {
            result.error("open_failed", error.message ?: error.toString(), null)
        }
    }

    private fun shareFile(name: String?, mime: String?, title: String?, result: MethodChannel.Result) {
        try {
            val file = resolveDownload(name)
            val uri = FileProvider.getUriForFile(this, "$packageName.fileprovider", file)
            val type = if (mime.isNullOrBlank()) "*/*" else mime
            val intent = Intent(Intent.ACTION_SEND).apply {
                setType(type)
                putExtra(Intent.EXTRA_STREAM, uri)
                if (!title.isNullOrBlank()) putExtra(Intent.EXTRA_SUBJECT, title)
                clipData = ClipData.newRawUri(file.name, uri)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            startActivity(Intent.createChooser(intent, "Share ${file.name}"))
            result.success(true)
        } catch (error: ActivityNotFoundException) {
            result.error("no_handler", "No app on this device can share files.", null)
        } catch (error: Throwable) {
            result.error("share_failed", error.message ?: error.toString(), null)
        }
    }

    override fun onDestroy() {
        executor.shutdown()
        super.onDestroy()
    }
}
