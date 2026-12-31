import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

// Single-ABI builds: pass -Pabi=x86_64 or -Pabi=arm64-v8a (default).
val appAbi = (providers.gradleProperty("abi").orNull ?: "arm64-v8a")

// Release signing: set DROIDPY_RELEASE_KEYSTORE, DROIDPY_RELEASE_KEYSTORE_PASSWORD,
// DROIDPY_RELEASE_KEY_ALIAS and DROIDPY_RELEASE_KEY_PASSWORD (environment variables,
// -P Gradle properties or root keystore.properties) to sign release builds with
// a real key. Otherwise release builds use the debug key for demo builds.
val signingProperties = Properties().apply {
    val propertiesFile = rootProject.file("keystore.properties")
    if (propertiesFile.isFile) {
        propertiesFile.inputStream().use { load(it) }
    }
}
fun signingValue(name: String): String? =
    providers.gradleProperty(name).orNull
        ?: signingProperties.getProperty(name)
        ?: System.getenv(name)
val releaseKeyStore = signingValue("DROIDPY_RELEASE_KEYSTORE")
val releaseKeyStorePassword = signingValue("DROIDPY_RELEASE_KEYSTORE_PASSWORD")
val releaseKeyAlias = signingValue("DROIDPY_RELEASE_KEY_ALIAS")
val releaseKeyPassword = signingValue("DROIDPY_RELEASE_KEY_PASSWORD")
val releaseSigningRequested = listOf(
    releaseKeyStore,
    releaseKeyStorePassword,
    releaseKeyAlias,
    releaseKeyPassword,
).any { !it.isNullOrBlank() }
if (releaseSigningRequested) {
    val missing = listOf(
        "DROIDPY_RELEASE_KEYSTORE" to releaseKeyStore,
        "DROIDPY_RELEASE_KEYSTORE_PASSWORD" to releaseKeyStorePassword,
        "DROIDPY_RELEASE_KEY_ALIAS" to releaseKeyAlias,
        "DROIDPY_RELEASE_KEY_PASSWORD" to releaseKeyPassword,
    ).filter { it.second.isNullOrBlank() }.map { it.first }
    if (missing.isNotEmpty()) {
        throw GradleException(
            "Incomplete release signing configuration; missing: " + missing.joinToString(", "),
        )
    }
    val keystoreFile = rootProject.file(releaseKeyStore!!)
    if (!keystoreFile.isFile) {
        throw GradleException("Release keystore not found: $keystoreFile")
    }
}

android {
    namespace = "io.github.intersetwq.droidpy.readlater"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.intersetwq.droidpy.readlater"
        minSdk = 24
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0"
        ndk {
            abiFilters += appAbi
        }
    }

    signingConfigs {
        if (releaseSigningRequested) {
            create("release") {
                storeFile = rootProject.file(releaseKeyStore!!)
                storePassword = releaseKeyStorePassword!!
                keyAlias = releaseKeyAlias!!
                keyPassword = releaseKeyPassword!!
            }
        }
    }

    packaging {
        jniLibs {
            // droidpy loads Python extension modules from nativeLibraryDir.
            useLegacyPackaging = true
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = if (releaseSigningRequested) {
                signingConfigs.getByName("release")
            } else {
                signingConfigs.getByName("debug")
            }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
    }
}

kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
    }
}

dependencies {
    implementation(files("libs/trafilatura_core-0.1.0-android.aar"))
    implementation(platform("androidx.compose:compose-bom:2025.01.01"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-viewmodel-ktx:2.8.7")
}
