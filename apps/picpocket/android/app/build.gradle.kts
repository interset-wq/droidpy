plugins {
    id("com.android.application")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

// Build one ABI at a time, matching the pymobile AAR:
//   flutter build apk --release --target-platform android-arm64
//   flutter build apk --release --target-platform android-x64
val flutterTargetPlatform = providers.gradleProperty("target-platform").orNull ?: "android-arm64"
val androidAbi = when (flutterTargetPlatform) {
    "android-arm64" -> "arm64-v8a"
    "android-x64" -> "x86_64"
    else -> throw GradleException(
        "Unsupported target platform '$flutterTargetPlatform'. " +
            "Build with --target-platform android-arm64 or android-x64.",
    )
}

android {
    namespace = "io.github.intersetwq.picpocket"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        applicationId = "io.github.intersetwq.picpocket"
        // The pymobile AAR targets API 24+.
        minSdk = 24
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
        ndk {
            abiFilters += androidAbi
        }
    }

    packaging {
        jniLibs {
            // Chaquopy loads the Python runtime from extracted native libraries.
            useLegacyPackaging = true
            excludes += listOf("armeabi-v7a", "arm64-v8a", "x86", "x86_64")
                .filter { it != androidAbi }
                .map { "lib/$it/**" }
        }
    }

    buildTypes {
        release {
            // Demo builds are signed with the debug key so `flutter build apk --release` works as-is.
            signingConfig = signingConfigs.getByName("debug")
        }
    }
}

dependencies {
    implementation(files("libs/icrawler_core-0.1.0-android.aar"))
    implementation("androidx.core:core:1.13.1")
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

flutter {
    source = "../.."
}
