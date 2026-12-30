package io.github.intersetwq.pockettube

import android.Manifest
import android.os.Build
import android.os.Handler
import android.os.Looper
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import io.github.intersetwq.pymobile.ytdlpcore.PymobileFiles
import io.github.intersetwq.pymobile.ytdlpcore.PymobileForegroundService
import io.github.intersetwq.pymobile.ytdlpcore.PymobilePermissions
import io.github.intersetwq.pymobile.ytdlpcore.YtdlpCore
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.SecureRandom
import java.util.concurrent.Executors

class MainActivity : FlutterActivity() {
    companion object {
        private const val CHANNEL = "io.github.intersetwq.pockettube/native"
        private const val REQUEST_POST_NOTIFICATIONS = 4201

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
        PymobileForegroundService.setCancelListener { jobId -> cancelCoreJob(jobId) }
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
                    "startForeground" -> startForeground(
                        call.argument<String>("jobId"),
                        call.argument<String>("title"),
                        call.argument<String>("text"),
                        result,
                    )
                    "updateForeground" -> updateForeground(
                        call.argument<String>("jobId"),
                        call.argument<String>("title"),
                        call.argument<String>("text"),
                        result,
                    )
                    "stopForeground" -> stopForeground(result)
                    else -> result.notImplemented()
                }
            }
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray,
    ) {
        PymobilePermissions.handleResult(this, requestCode, permissions, grantResults)
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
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

    private fun startForeground(
        jobId: String?,
        title: String?,
        text: String?,
        result: MethodChannel.Result,
    ) {
        val started = PymobileForegroundService.start(
            applicationContext,
            jobId ?: "",
            title ?: "Downloading",
            text ?: "Running in background",
        )
        if (Build.VERSION.SDK_INT >= 33 &&
            !PymobilePermissions.has(this, Manifest.permission.POST_NOTIFICATIONS)
        ) {
            try {
                PymobilePermissions.request(
                    this,
                    Manifest.permission.POST_NOTIFICATIONS,
                    REQUEST_POST_NOTIFICATIONS,
                ) { _, _, _ -> }
            } catch (_: Throwable) {
                // A rejected permission request does not prevent the service from running.
            }
        }
        result.success(started)
    }

    private fun updateForeground(
        jobId: String?,
        title: String?,
        text: String?,
        result: MethodChannel.Result,
    ) {
        result.success(
            PymobileForegroundService.update(
                applicationContext,
                jobId ?: "",
                title ?: "Downloading",
                text ?: "Running in background",
            ),
        )
    }

    private fun stopForeground(result: MethodChannel.Result) {
        PymobileForegroundService.stop(applicationContext)
        result.success(true)
    }

    private fun cancelCoreJob(jobId: String) {
        val port = corePort ?: return
        val token = coreToken ?: return
        executor.execute {
            var connection: HttpURLConnection? = null
            try {
                connection = URL("http://127.0.0.1:$port/api/v1/jobs/$jobId/cancel")
                    .openConnection() as HttpURLConnection
                connection.requestMethod = "POST"
                connection.connectTimeout = 5000
                connection.readTimeout = 5000
                connection.setRequestProperty("Authorization", "Bearer $token")
                connection.responseCode
            } catch (_: Throwable) {
                // The service may already be stopped; the notification still closes.
            } finally {
                connection?.disconnect()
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
            val type = if (mime.isNullOrBlank()) "*/*" else mime
            if (!PymobileFiles.openFile(this, file, type)) {
                result.error("no_handler", "No app on this device can open this file type.", null)
            } else {
                result.success(true)
            }
        } catch (error: Throwable) {
            result.error("open_failed", error.message ?: error.toString(), null)
        }
    }

    private fun shareFile(name: String?, mime: String?, title: String?, result: MethodChannel.Result) {
        try {
            val file = resolveDownload(name)
            val type = if (mime.isNullOrBlank()) "*/*" else mime
            if (!PymobileFiles.shareFile(this, file, type, title)) {
                result.error("no_handler", "No app on this device can share files.", null)
            } else {
                result.success(true)
            }
        } catch (error: Throwable) {
            result.error("share_failed", error.message ?: error.toString(), null)
        }
    }
}
