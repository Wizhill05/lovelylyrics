plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "io.github.wizhill05.lovelylyrics.testplayer"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.wizhill05.lovelylyrics.testplayer"
        minSdk = 26
        targetSdk = 36
        versionCode = 1
        versionName = "1.0-test"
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
}
