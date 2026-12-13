plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

// Pack the repo's web/ folder as assets/web in the APK.
val webAssetsDir = layout.buildDirectory.dir("generated/webAssets")
val copyWebAssets by tasks.registering(Copy::class) {
    from(file("../../web"))
    into(webAssetsDir.map { it.dir("web") })
    exclude("**/__pycache__/**")
}
tasks.matching { it.name.startsWith("merge") && it.name.endsWith("Assets") }
    .configureEach { dependsOn(copyWebAssets) }

android {
    namespace = "io.github.wizhill05.lovelylyrics"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.wizhill05.lovelylyrics"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = "1.0"
        ndk {
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }

    sourceSets {
        getByName("main") {
            assets.srcDir(webAssetsDir)
        }
    }

    packaging {
        resources.excludes += "/META-INF/{AL2.0,LGPL2.1}"
    }
}

chaquopy {
    defaultConfig {
        version = "3.13"
    }
    // ABIs come from android.defaultConfig.ndk.abiFilters above.
    this.sourceSets.getByName("main").apply {
        srcDir(file("../../helper"))
        exclude("**/__pycache__/**")
        exclude("**/tests/**")
    }
}
