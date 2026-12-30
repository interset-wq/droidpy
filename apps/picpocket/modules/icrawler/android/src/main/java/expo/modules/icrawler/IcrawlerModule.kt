package expo.modules.icrawler

import android.Manifest
import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import expo.modules.kotlin.Promise
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import io.github.intersetwq.pymobile.icrawlercore.IcrawlerCore
import io.github.intersetwq.pymobile.icrawlercore.PymobileFiles
import io.github.intersetwq.pymobile.icrawlercore.PymobileForegroundService
import java.io.File
import java.security.SecureRandom
import java.util.concurrent.Executors

class IcrawlerModule : Module() {
  companion object {
    private const val REQUEST_POST_NOTIFICATIONS = 4202
    private val executor = Executors.newSingleThreadExecutor()

    @Volatile
    private var corePort: Int? = null

    @Volatile
    private var coreToken: String? = null

    private fun randomToken(): String {
      val bytes = ByteArray(24)
      SecureRandom().nextBytes(bytes)
      return bytes.joinToString("") { "%02x".format(it) }
    }
  }

  private fun applicationContext(): Context {
    return appContext.reactContext?.applicationContext
      ?: appContext.currentActivity?.applicationContext
      ?: throw IllegalStateException("React context is not available")
  }

  private fun startCore(): Map<String, Any?> {
    val context = applicationContext()
    synchronized(IcrawlerModule::class.java) {
      val existing = corePort
      if (existing != null) {
        return mapOf("port" to existing, "token" to coreToken)
      }
      return java.util.concurrent.FutureTask {
        val existingPort = corePort
        if (existingPort != null) {
          return@FutureTask mapOf("port" to existingPort, "token" to coreToken)
        }
        val token = randomToken()
        val started = IcrawlerCore.start(context, context.filesDir.absolutePath, token)
        corePort = started
        coreToken = token
        mapOf("port" to started, "token" to token)
      }.let { task ->
        executor.execute(task)
        try {
          task.get()
        } catch (error: java.util.concurrent.ExecutionException) {
          throw (error.cause ?: error)
        }
      }
    }
  }

  private fun resolveLibraryFile(context: Context, name: String): File {
    if (name.isEmpty() || name.contains('/') || name.contains('\\')) {
      throw IllegalArgumentException("Invalid file name")
    }
    val dir = File(context.filesDir, "icrawler/library").canonicalFile
    val file = File(dir, name).canonicalFile
    if (file.parentFile != dir || !file.isFile) {
      throw IllegalArgumentException("File is not available")
    }
    return file
  }

  override fun definition() = ModuleDefinition {
    Name("Icrawler")

    AsyncFunction("startCore") {
      startCore()
    }

    AsyncFunction("shareFile") { name: String, mime: String, title: String, promise: Promise ->
      Handler(Looper.getMainLooper()).post {
        try {
          val context = applicationContext()
          val file = resolveLibraryFile(context, name)
          val type = if (mime.isBlank()) "*/*" else mime
          val shared = PymobileFiles.shareFile(context, file, type, title)
          promise.resolve(shared)
        } catch (error: Throwable) {
          promise.reject("share_failed", error.message ?: error.toString(), error)
        }
      }
    }

    AsyncFunction("startForeground") { jobId: String, title: String, text: String, promise: Promise ->
      Handler(Looper.getMainLooper()).post {
        try {
          val context = applicationContext()
          val started = PymobileForegroundService.start(context, jobId, title, text)
          val activity = appContext.currentActivity
          if (
            Build.VERSION.SDK_INT >= 33 &&
              activity != null &&
              activity.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) !=
                android.content.pm.PackageManager.PERMISSION_GRANTED
          ) {
            try {
              activity.requestPermissions(
                arrayOf(Manifest.permission.POST_NOTIFICATIONS),
                REQUEST_POST_NOTIFICATIONS,
              )
            } catch (_: Throwable) {
              // A rejected permission request does not prevent the service from running.
            }
          }
          promise.resolve(started)
        } catch (error: Throwable) {
          promise.reject("foreground_failed", error.message ?: error.toString(), error)
        }
      }
    }

    AsyncFunction("updateForeground") { jobId: String, title: String, text: String ->
      PymobileForegroundService.update(applicationContext(), jobId, title, text)
    }

    AsyncFunction("stopForeground") {
      PymobileForegroundService.stop(applicationContext())
      true
    }
  }
}
