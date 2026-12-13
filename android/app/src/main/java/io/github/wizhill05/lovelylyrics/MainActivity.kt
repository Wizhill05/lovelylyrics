package io.github.wizhill05.lovelylyrics

import android.app.Activity
import android.content.ComponentName
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.util.Log
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.webkit.ConsoleMessage
import android.webkit.CookieManager
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import java.net.HttpURLConnection
import java.net.URL

/**
 * One screen at a time, never a blank one:
 *
 *  onboarding  until notification access is granted (Android's name for "see what's playing")
 *  loading     while Python and the helper start (the first launch unpacks Python: 5-20 s)
 *  web         the shared web/ page from the in-process helper on 127.0.0.1:47523
 *  error       anything that went wrong, in words, with the details and "Try again"
 *
 * The WebView stays hidden behind the loading screen until the page has really loaded.
 */
class MainActivity : Activity() {

    private enum class Screen { ONBOARDING, LOADING, WEB, ERROR }

    private lateinit var root: FrameLayout
    private lateinit var webView: WebView
    private lateinit var onboarding: OnboardingView
    private lateinit var loading: LoadingView
    private lateinit var errorView: ErrorView

    private var screen = Screen.LOADING
    private val main = Handler(Looper.getMainLooper())
    private var watchToken = 0          // bumps to cancel an older watcher thread
    private var pageRetries = 0
    private var pageLoaded = false

    private var customView: View? = null
    private var customViewCallback: WebChromeClient.CustomViewCallback? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        root = FrameLayout(this).apply { setBackgroundColor(Color.parseColor("#8ace00")) }
        buildWebView()
        onboarding = OnboardingView(this) { openNotificationAccessSettings() }
        loading = LoadingView(this)
        errorView = ErrorView(this) { retry() }
        val full = FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        root.addView(webView, full)
        root.addView(loading, FrameLayout.LayoutParams(full))
        root.addView(errorView, FrameLayout.LayoutParams(full))
        root.addView(onboarding, FrameLayout.LayoutParams(full))
        setContentView(root)
        decide()
    }

    override fun onResume() {
        super.onResume()
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        hideSystemBars()
        if (hasNotificationAccess()) MediaBridge.ensureStarted(applicationContext)
        decide()
    }

    override fun onPause() {
        super.onPause()
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }

    override fun onDestroy() {
        watchToken++
        main.removeCallbacksAndMessages(null)
        super.onDestroy()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) hideSystemBars()
    }

    @Deprecated("Back exits the app (unless a full-screen custom view is showing).")
    override fun onBackPressed() {
        if (customView != null) hideCustomView() else finish()
    }

    // ------------------------------------------------------------------
    // Which screen

    private fun decide() {
        if (!hasNotificationAccess()) {
            show(Screen.ONBOARDING)
            return
        }
        when (screen) {
            Screen.ONBOARDING -> startLoading()
            Screen.LOADING -> if (!pageLoaded) startLoading()
            Screen.WEB, Screen.ERROR -> {}
        }
    }

    private fun show(s: Screen) {
        screen = s
        onboarding.visibility = if (s == Screen.ONBOARDING) View.VISIBLE else View.GONE
        loading.visibility = if (s == Screen.LOADING) View.VISIBLE else View.GONE
        errorView.visibility = if (s == Screen.ERROR) View.VISIBLE else View.GONE
        // The WebView keeps loading behind the loading screen; it is only shown once ready.
        webView.visibility = if (s == Screen.WEB) View.VISIBLE else View.INVISIBLE
        root.setBackgroundColor(Color.parseColor(if (s == Screen.WEB) "#07090d" else "#8ace00"))
    }

    private fun showError(title: String, detail: String) {
        watchToken++
        Log.e(TAG, "$title\n$detail")
        errorView.show(title, detail)
        show(Screen.ERROR)
    }

    private fun retry() {
        pageRetries = 0
        pageLoaded = false
        LovelyApp.instance.startHelper()   // no-op while it still runs
        startLoading()
    }

    // ------------------------------------------------------------------
    // Start-up: wait for the helper, then load the page

    private fun startLoading() {
        show(Screen.LOADING)
        loading.setMessage("starting lovelylyrics…")
        setTokenCookie()
        val token = ++watchToken
        val started = SystemClock.elapsedRealtime()
        Thread({
            var slowShown = false
            while (token == watchToken) {
                val (phase, detail) = LovelyApp.instance.helperState()
                if (phase == "failed" || phase == "stopped") {
                    val tail = LovelyApp.instance.helperLogTail()
                    post(token) {
                        showError(
                            "The lyrics helper didn't start.",
                            detail.ifBlank { "The helper stopped without saying why." } +
                                if (tail.isNotBlank() && !detail.contains(tail)) "\n\n--- helper log ---\n$tail" else ""
                        )
                    }
                    return@Thread
                }
                if (helperAnswers()) {
                    post(token) { loadPage() }
                    return@Thread
                }
                val waited = SystemClock.elapsedRealtime() - started
                if (!slowShown && waited > 6_000) {
                    slowShown = true
                    post(token) { loading.setMessage("the first start takes a little longer…") }
                }
                if (waited > 90_000) {
                    val tail = LovelyApp.instance.helperLogTail()
                    post(token) {
                        showError(
                            "The lyrics helper is taking too long to start.",
                            "The helper did not answer on 127.0.0.1:$PORT within 90 seconds " +
                                "(state: $phase).\n\n--- helper log ---\n${tail.ifBlank { "(empty)" }}"
                        )
                    }
                    return@Thread
                }
                try {
                    Thread.sleep(250)
                } catch (e: InterruptedException) {
                    return@Thread
                }
            }
        }, "lovelylyrics-wait").start()
    }

    private fun post(token: Int, block: () -> Unit) {
        main.post { if (token == watchToken && !isFinishing) block() }
    }

    private fun helperAnswers(): Boolean = try {
        val c = (URL(SERVER_URL).openConnection() as HttpURLConnection).apply {
            connectTimeout = 500
            readTimeout = 1500
            instanceFollowRedirects = false
        }
        val code = c.responseCode
        c.disconnect()
        code in 200..399
    } catch (e: Exception) {
        false
    }

    private fun loadPage() {
        loading.setMessage("opening your lyrics…")
        pageLoaded = false
        webView.loadUrl(SERVER_URL)
    }

    private fun onPageReady() {
        if (pageLoaded) return
        pageLoaded = true
        pageRetries = 0
        show(Screen.WEB)
        hideSystemBars()
    }

    // ------------------------------------------------------------------
    // Notification access

    private fun hasNotificationAccess(): Boolean {
        val enabled = Settings.Secure.getString(contentResolver, "enabled_notification_listeners") ?: return false
        val ours = ComponentName(this, MediaListener::class.java)
        return enabled.split(":").any { ComponentName.unflattenFromString(it) == ours }
    }

    private fun openNotificationAccessSettings() {
        val ours = ComponentName(this, MediaListener::class.java).flattenToString()
        val intents = buildList {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                // Straight to our own switch on Android 11+.
                add(Intent(Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS)
                    .putExtra(Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME, ours))
            }
            add(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
            add(Intent(Settings.ACTION_SETTINGS))
        }
        for (intent in intents) {
            try {
                startActivity(intent)
                return
            } catch (e: Exception) {
                Log.w(TAG, "could not open ${intent.action}", e)
            }
        }
    }

    // ------------------------------------------------------------------
    // WebView

    private fun buildWebView() {
        WebView.setWebContentsDebuggingEnabled(true)   // debug build: chrome://inspect works
        webView = WebView(this).apply {
            setBackgroundColor(Color.parseColor("#07090d"))
            visibility = View.INVISIBLE
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                mediaPlaybackRequiresUserGesture = false
                allowFileAccess = false
                allowContentAccess = false
            }
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                    val url = request?.url?.toString() ?: return false
                    if (url.startsWith(SERVER_URL)) return false
                    try {
                        startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                    } catch (e: Exception) {
                        Log.w(TAG, "could not open external link $url", e)
                    }
                    return true
                }

                override fun onPageFinished(view: WebView?, url: String?) {
                    if (url != null && url.startsWith(SERVER_URL) && screen == Screen.LOADING) {
                        // Give the page's first paint a moment so the switch isn't a flash.
                        main.postDelayed({ if (screen == Screen.LOADING) onPageReady() }, 350)
                    }
                }

                override fun onReceivedError(view: WebView?, request: WebResourceRequest?, error: WebResourceError?) {
                    if (request?.isForMainFrame != true) return
                    pageLoaded = false
                    if (pageRetries++ < 3) {
                        Log.w(TAG, "page load failed (${error?.description}); retrying")
                        startLoading()
                    } else {
                        showError(
                            "The lyrics page didn't load.",
                            "WebView error ${error?.errorCode}: ${error?.description}\nURL: ${request.url}"
                        )
                    }
                }

                override fun onRenderProcessGone(view: WebView?, detail: RenderProcessGoneDetail?): Boolean {
                    // The page's renderer crashed or was killed: rebuild the whole screen.
                    Log.e(TAG, "WebView renderer gone (crash=${detail?.didCrash()})")
                    main.post { recreate() }
                    return true
                }
            }
            webChromeClient = object : WebChromeClient() {
                override fun onConsoleMessage(msg: ConsoleMessage?): Boolean {
                    if (msg != null) Log.i("lovelylyrics.web", "${msg.messageLevel()}: ${msg.message()} (${msg.sourceId()}:${msg.lineNumber()})")
                    return true
                }

                override fun onShowCustomView(view: View?, callback: CustomViewCallback?) {
                    if (view == null || customView != null) {
                        callback?.onCustomViewHidden()
                        return
                    }
                    customView = view
                    customViewCallback = callback
                    root.addView(view, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
                }

                override fun onHideCustomView() {
                    hideCustomView()
                }
            }
        }
    }

    private fun hideCustomView() {
        val view = customView ?: return
        root.removeView(view)
        customView = null
        customViewCallback?.onCustomViewHidden()
        customViewCallback = null
    }

    private fun setTokenCookie() {
        val manager = CookieManager.getInstance()
        manager.setAcceptCookie(true)
        manager.setCookie(SERVER_URL, "lyl_token=${LovelyApp.instance.token}; Path=/")
        manager.flush()
    }

    // ------------------------------------------------------------------
    // System UI

    private fun hideSystemBars() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.setDecorFitsSystemWindows(false)
            window.insetsController?.let { controller ->
                controller.hide(WindowInsets.Type.statusBars() or WindowInsets.Type.navigationBars())
                controller.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            }
        } else {
            @Suppress("DEPRECATION")
            window.decorView.systemUiVisibility = (
                View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY or
                    View.SYSTEM_UI_FLAG_FULLSCREEN or
                    View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or
                    View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or
                    View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION or
                    View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                )
        }
    }

    companion object {
        private const val TAG = "lovelylyrics.MainActivity"
        private const val PORT = 47523
        private const val SERVER_URL = "http://127.0.0.1:$PORT/"
    }
}
