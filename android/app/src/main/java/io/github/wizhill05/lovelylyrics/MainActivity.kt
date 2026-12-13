package io.github.wizhill05.lovelylyrics

import android.app.Activity
import android.content.ComponentName
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.webkit.CookieManager
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import java.net.HttpURLConnection
import java.net.URL

/**
 * Full-screen immersive WebView showing the shared web/ page, served by the
 * in-process Python helper on 127.0.0.1:47523 (see docs/ANDROID.md).
 * Until notification access is granted, shows a native explainer instead.
 */
class MainActivity : Activity() {

    private lateinit var webView: WebView
    private lateinit var permissionView: LinearLayout

    private var showingWeb = false
    private var webLoadStarted = false
    private var polling = false

    private var customView: View? = null
    private var customViewCallback: WebChromeClient.CustomViewCallback? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        permissionView = buildPermissionView()
        buildWebView()
        if (hasNotificationAccess()) {
            showWeb()
        } else {
            setContentView(permissionView)
        }
    }

    override fun onResume() {
        super.onResume()
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        hideSystemBars()
        if (hasNotificationAccess()) {
            if (!showingWeb) showWeb()
        } else if (showingWeb) {
            setContentView(permissionView)
            showingWeb = false
        }
    }

    override fun onPause() {
        super.onPause()
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) hideSystemBars()
    }

    /** Back exits the app (unless a full-screen custom view is showing). */
    override fun onBackPressed() {
        if (customView != null) {
            hideCustomView()
        } else {
            finish()
        }
    }

    // ------------------------------------------------------------------
    // Permission screen

    private fun hasNotificationAccess(): Boolean {
        val enabled = Settings.Secure.getString(
            contentResolver,
            "enabled_notification_listeners"
        ) ?: return false
        val ours = ComponentName(this, MediaListener::class.java).flattenToString()
        return enabled.split(":").any { it == ours }
    }

    private fun buildPermissionView(): LinearLayout {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.parseColor("#8ace00"))
            val pad = dpToPx(24)
            setPadding(pad, pad, pad, pad)
        }

        val itemParams =
            ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)

        val title = TextView(this).apply {
            text = "lovelylyrics needs to see what's playing"
            setTextColor(Color.BLACK)
            textSize = 22f
            typeface = Typeface.DEFAULT_BOLD
            gravity = Gravity.CENTER
        }
        root.addView(title, itemParams)

        val body = TextView(this).apply {
            text = "Android calls this \"notification access\". Nothing is read from " +
                "your notifications — it's only how lovelylyrics can see which song is playing."
            setTextColor(Color.BLACK)
            textSize = 16f
            gravity = Gravity.CENTER
            setPadding(0, dpToPx(12), 0, dpToPx(20))
        }
        root.addView(body, itemParams)

        val allow = Button(this).apply {
            text = "Allow"
            setOnClickListener {
                try {
                    startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
                } catch (e: Exception) {
                    Log.w(TAG, "could not open notification listener settings", e)
                }
            }
        }
        val buttonParams = LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT,
            ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { gravity = Gravity.CENTER_HORIZONTAL }
        root.addView(allow, buttonParams)

        return root
    }

    // ------------------------------------------------------------------
    // WebView

    private fun showWeb() {
        showingWeb = true
        setContentView(webView)
        hideSystemBars()
        if (!webLoadStarted) {
            webLoadStarted = true
            setTokenCookie()
            pollThenLoad()
        }
    }

    private fun buildWebView() {
        webView = WebView(this).apply {
            setBackgroundColor(Color.BLACK)
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                mediaPlaybackRequiresUserGesture = false
                allowFileAccess = false
                allowContentAccess = false
                // WebGL needs hardware acceleration, which is on by default.
            }
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(
                    view: WebView?,
                    request: WebResourceRequest?
                ): Boolean {
                    val url = request?.url?.toString() ?: return false
                    if (url.startsWith(SERVER_URL)) return false
                    try {
                        startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
                    } catch (e: Exception) {
                        Log.w(TAG, "could not open external link $url", e)
                    }
                    return true
                }

                override fun onReceivedError(
                    view: WebView?,
                    request: WebResourceRequest?,
                    error: android.webkit.WebResourceError?
                ) {
                    // First launch unpacks Python and can be slow: if the page itself
                    // failed to load, wait for the helper again instead of showing an error.
                    if (request?.isForMainFrame == true) {
                        view?.postDelayed({ pollThenLoad() }, 1000L)
                    }
                }
            }
            webChromeClient = object : WebChromeClient() {
                override fun onShowCustomView(view: View?, callback: CustomViewCallback?) {
                    val custom = view
                    if (custom == null || customView != null) {
                        callback?.onCustomViewHidden()
                        return
                    }
                    customView = custom
                    customViewCallback = callback
                    webView.visibility = View.GONE
                    val decor = window.decorView as? ViewGroup ?: return
                    decor.addView(
                        custom,
                        ViewGroup.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.MATCH_PARENT
                        )
                    )
                }

                override fun onHideCustomView() {
                    hideCustomView()
                }
            }
        }
    }

    private fun hideCustomView() {
        val view = customView ?: return
        (view.parent as? ViewGroup)?.removeView(view)
        customView = null
        customViewCallback?.onCustomViewHidden()
        customViewCallback = null
        if (::webView.isInitialized) {
            webView.visibility = View.VISIBLE
        }
    }

    private fun setTokenCookie() {
        val token = (application as? LovelyApp)?.token ?: return
        val manager = CookieManager.getInstance()
        manager.setAcceptCookie(true)
        manager.setCookie(SERVER_URL, "lyl_token=$token; Path=/")
        manager.flush()
    }

    /** Poll the helper (250 ms apart, up to ~60 s), then load the page. */
    private fun pollThenLoad() {
        if (polling) return
        polling = true
        Thread({
            val deadline = System.currentTimeMillis() + 60_000L
            var up = false
            while (System.currentTimeMillis() < deadline) {
                try {
                    val connection = (URL(SERVER_URL).openConnection() as HttpURLConnection).apply {
                        connectTimeout = 500
                        readTimeout = 500
                        requestMethod = "GET"
                        instanceFollowRedirects = false
                    }
                    val code = connection.responseCode
                    connection.disconnect()
                    if (code in 200..399) {
                        up = true
                        break
                    }
                } catch (e: Exception) {
                    // Helper not up yet; keep polling.
                }
                try {
                    Thread.sleep(250)
                } catch (e: InterruptedException) {
                    Thread.currentThread().interrupt()
                    break
                }
            }
            if (!up) Log.w(TAG, "helper did not respond within 60 s; loading anyway")
            runOnUiThread {
                polling = false
                if (showingWeb && ::webView.isInitialized) {
                    webView.loadUrl(SERVER_URL)
                }
            }
        }, "lovelylyrics-poll").start()
    }

    // ------------------------------------------------------------------
    // System UI / misc

    private fun hideSystemBars() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.setDecorFitsSystemWindows(false)
            window.insetsController?.let { controller ->
                controller.hide(WindowInsets.Type.statusBars() or WindowInsets.Type.navigationBars())
                controller.systemBarsBehavior =
                    WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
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

    private fun dpToPx(dp: Int): Int = (dp * resources.displayMetrics.density).toInt()

    companion object {
        private const val TAG = "lovelylyrics.MainActivity"
        private const val SERVER_URL = "http://127.0.0.1:47523/"
    }
}
