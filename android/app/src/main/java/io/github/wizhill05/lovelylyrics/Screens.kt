package io.github.wizhill05.lovelylyrics

import android.animation.ValueAnimator
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.Rect
import android.graphics.RenderEffect
import android.graphics.Shader
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.os.Build
import android.provider.Settings
import android.text.Layout
import android.text.SpannableString
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.text.style.StyleSpan
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.pow

/*
 * The app's native screens (everything that is not the WebView): first-run onboarding, the
 * start-up wait and the failure screen. They use the Brat theme of web/css/app.css so the app
 * looks like one thing: flat lime (#8ace00), black ink, Carlito (the Calibri-compatible font the
 * web theme asks for) in lowercase, stretched 1.18x tall and softly blurred for the big line.
 *
 * Built in code with platform views only (no androidx). Each screen draws lime edge to edge and
 * keeps its content clear of the status/navigation bars and display cutouts.
 */

// ---- shared look ----------------------------------------------------------------------------

/** Base of the three screens: lime background, inset handling, dark bar icons, relayout on rotation. */
abstract class BratScreen(context: Context) : FrameLayout(context) {

    protected val lime = context.getColor(R.color.lyly_lime)
    protected val ink = context.getColor(R.color.lyly_ink)
    protected val inkMuted = context.getColor(R.color.lyly_ink_muted)
    protected val carlito: Typeface = loadCarlito(context)
    protected val uiMedium: Typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)

    /** System bars + display cutout, in px. Content is padded by this plus [gutter]. */
    protected var safe = Rect()
        private set
    protected val gutter get() = dp(24)

    private var barsController: WindowInsetsController? = null

    init {
        setBackgroundColor(lime)
        // Swallow touches so nothing underneath (e.g. the WebView) reacts while a screen is up.
        isClickable = true
        setOnApplyWindowInsetsListener { _, insets ->
            val r = readSafeInsets(insets)
            if (r != safe) {
                safe = r
                onSafeInsetsChanged()
            }
            insets
        }
    }

    /** Called when [safe] changes; subclasses re-pad their content. */
    protected abstract fun onSafeInsetsChanged()

    /** Called on rotation / font-size changes; subclasses rebuild their layout. */
    protected abstract fun relayout()

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        requestApplyInsets()
        useDarkBarIcons(true)
    }

    override fun onDetachedFromWindow() {
        useDarkBarIcons(false)
        super.onDetachedFromWindow()
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        relayout()
    }

    /** Dark status/navigation bar icons on lime while this screen is attached; restored after. */
    @Suppress("DEPRECATION")
    private fun useDarkBarIcons(on: Boolean) {
        val mask = LIGHT_BARS_MASK
        if (Build.VERSION.SDK_INT >= 30) {
            if (on) {
                val c = windowInsetsController ?: return
                if (heldBy++ == 0) savedBars = c.systemBarsAppearance and mask
                c.setSystemBarsAppearance(mask, mask)
                barsController = c
            } else {
                val c = barsController ?: return
                barsController = null
                if (--heldBy == 0) c.setSystemBarsAppearance(savedBars, mask)
            }
        } else {
            // Pre-R: view flags only count while this view is attached and visible.
            val flags = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR or View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
            systemUiVisibility = if (on) systemUiVisibility or flags else systemUiVisibility and flags.inv()
        }
    }

    protected fun dp(v: Number): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), resources.displayMetrics).toInt()

    /** Phone held sideways: too short for the stacked layout. */
    protected fun isShortLandscape(): Boolean {
        val c = resources.configuration
        return c.orientation == Configuration.ORIENTATION_LANDSCAPE && c.screenHeightDp < 520
    }

    protected fun animationsOn(): Boolean =
        ValueAnimator.areAnimatorsEnabled() &&
            Settings.Global.getFloat(context.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) != 0f

    /** The big soft lowercase line (web: .brat-word / the landing page's .line). */
    protected fun bigLine(text: CharSequence, sizeSp: Float): TextView = TextView(context).apply {
        this.text = text
        typeface = carlito
        setTextColor(ink)
        gravity = Gravity.CENTER
        // scaleY(1.18) without breaking layout: a 1.18x taller font squeezed back horizontally.
        setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp * STRETCH)
        textScaleX = 1f / STRETCH
        letterSpacing = -0.02f
        setLineSpacing(0f, 0.9f)
        breakStrategy = BALANCED
        // Room for the blur so it is not clipped at the view's edge.
        setPadding(dp(8), dp(6), dp(8), dp(6))
        soften(this)
        if (Build.VERSION.SDK_INT >= 28) isAccessibilityHeading = true
    }

    /** Calm explanation text in Carlito; bold parts of [text] get full ink. */
    protected fun body(text: CharSequence, sizeSp: Float, muted: Boolean = true): TextView = TextView(context).apply {
        this.text = inkBold(text)
        typeface = carlito
        setTextColor(if (muted) inkMuted else ink)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, sizeSp)
        gravity = Gravity.CENTER
        setLineSpacing(0f, 1.12f)
        breakStrategy = BALANCED
    }

    /** A pill button: black with lime text ([primary]) or the light-theme chip look. */
    protected fun pill(text: CharSequence, primary: Boolean, onClick: () -> Unit): Button = Button(context).apply {
        this.text = text
        setAllCaps(false)
        typeface = uiMedium
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 17f)
        letterSpacing = 0f
        setTextColor(if (primary) lime else ink)
        stateListAnimator = null
        elevation = 0f
        minHeight = dp(52)
        minimumHeight = dp(52)
        minWidth = dp(148)
        minimumWidth = dp(148)
        setPadding(dp(28), dp(12), dp(28), dp(12))
        val shape = GradientDrawable().apply {
            cornerRadius = dp(999).toFloat()
            if (primary) {
                setColor(ink)
            } else {
                setColor(context.getColor(R.color.lyly_chip_fill))
                setStroke(dp(1), context.getColor(R.color.lyly_chip_line))
            }
        }
        val ripple = context.getColor(if (primary) R.color.lyly_ripple_on_ink else R.color.lyly_ripple_on_lime)
        background = RippleDrawable(ColorStateList.valueOf(ripple), shape, null)
        setOnClickListener { onClick() }
    }

    protected fun space(heightDp: Int): View = View(context).apply {
        layoutParams = LinearLayout.LayoutParams(1, dp(heightDp))
    }

    protected fun flex(): View = View(context).apply {
        layoutParams = LinearLayout.LayoutParams(1, 0, 1f)
    }

    protected fun wrap(gravity: Int = Gravity.CENTER_HORIZONTAL) =
        LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            .also { it.gravity = gravity }

    protected fun matchWidth() =
        LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)

    private fun soften(v: TextView) {
        if (Build.VERSION.SDK_INT >= 31) {
            // CSS blur(1.4px): a Gaussian with sigma 1.4dp. RenderEffect takes a radius,
            // which Skia turns into sigma = 0.57735 * radius + 0.5.
            val sigma = 1.4f * resources.displayMetrics.density
            val radius = max(0f, (sigma - 0.5f) / 0.57735f)
            v.setRenderEffect(RenderEffect.createBlurEffect(radius, radius, Shader.TileMode.DECAL))
        } else {
            // Older Android has no view blur: a same-colour halo gives a similar soft edge.
            v.setShadowLayer(dp(2).toFloat(), 0f, 0f, 0x73000000)
        }
    }

    private fun inkBold(text: CharSequence): CharSequence {
        if (text !is Spanned) return text
        val out = SpannableString(text)
        for (s in text.getSpans(0, text.length, StyleSpan::class.java)) {
            if (s.style and Typeface.BOLD != 0) {
                out.setSpan(
                    ForegroundColorSpan(ink),
                    text.getSpanStart(s), text.getSpanEnd(s), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE
                )
            }
        }
        return out
    }

    companion object {
        private const val STRETCH = 1.18f
        /** Even line lengths for centred text (no one-word last lines). */
        protected const val BALANCED = Layout.BREAK_STRATEGY_BALANCED
        private const val LIGHT_BARS_MASK =
            WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS

        // Screens can overlap briefly while one replaces another: restore only when the last goes.
        private var heldBy = 0
        private var savedBars = 0
        private var carlitoCache: Typeface? = null

        private fun loadCarlito(context: Context): Typeface =
            carlitoCache ?: try {
                context.resources.getFont(R.font.carlito).also { carlitoCache = it }
            } catch (e: Exception) {
                Typeface.SANS_SERIF
            }

        @Suppress("DEPRECATION")
        private fun readSafeInsets(insets: WindowInsets): Rect {
            if (Build.VERSION.SDK_INT >= 30) {
                val i = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                return Rect(i.left, i.top, i.right, i.bottom)
            }
            val r = Rect(
                insets.systemWindowInsetLeft, insets.systemWindowInsetTop,
                insets.systemWindowInsetRight, insets.systemWindowInsetBottom
            )
            if (Build.VERSION.SDK_INT >= 28) {
                insets.displayCutout?.let {
                    r.left = max(r.left, it.safeInsetLeft)
                    r.top = max(r.top, it.safeInsetTop)
                    r.right = max(r.right, it.safeInsetRight)
                    r.bottom = max(r.bottom, it.safeInsetBottom)
                }
            }
            return r
        }
    }
}

/** A vertical LinearLayout that never grows wider than [maxWidthPx] (tablets, landscape). */
private class Column(context: Context, private val maxWidthPx: Int) : LinearLayout(context) {
    init {
        orientation = VERTICAL
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val mode = MeasureSpec.getMode(widthMeasureSpec)
        val size = MeasureSpec.getSize(widthMeasureSpec)
        val spec = if (mode != MeasureSpec.UNSPECIFIED && size > maxWidthPx) {
            MeasureSpec.makeMeasureSpec(maxWidthPx, mode)
        } else {
            widthMeasureSpec
        }
        super.onMeasure(spec, heightMeasureSpec)
    }
}

// ---- onboarding -----------------------------------------------------------------------------

/**
 * First run: asks for notification access (Android's name for what [MediaListener] needs).
 * [onAllow] should open Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS.
 */
class OnboardingView(context: Context, private val onAllow: () -> Unit) : BratScreen(context) {

    private val scroll = ScrollView(context).apply {
        isFillViewport = true
        clipToPadding = false
        isVerticalScrollBarEnabled = false
        overScrollMode = OVER_SCROLL_IF_CONTENT_SCROLLS
    }

    init {
        addView(scroll, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        relayout()
    }

    override fun onSafeInsetsChanged() {
        scroll.setPadding(safe.left + gutter, safe.top + gutter, safe.right + gutter, safe.bottom + gutter)
    }

    override fun relayout() {
        onSafeInsetsChanged()
        scroll.removeAllViews()
        scroll.addView(if (isShortLandscape()) buildLandscape() else buildPortrait())
    }

    private fun buildPortrait(): View {
        val page = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
        }
        page.addView(wordmark(), wrap())
        page.addView(flex())
        val col = Column(context, dp(460)).apply { gravity = Gravity.CENTER_HORIZONTAL }
        col.addView(bigLine(context.getString(R.string.onboard_line), 50f), matchWidth())
        col.addView(space(14))
        col.addView(body(context.getText(R.string.onboard_explain), 19f), matchWidth())
        col.addView(space(36))
        col.addView(allowButton(), wrap())
        col.addView(space(20))
        col.addView(steps(), wrap())
        page.addView(col, matchWidth())
        page.addView(flex())
        page.addView(space(28))
        return page
    }

    private fun buildLandscape(): View {
        val row = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val left = Column(context, dp(460)).apply { gravity = Gravity.CENTER_HORIZONTAL }
        left.addView(bigLine(context.getString(R.string.onboard_line), 42f), matchWidth())
        left.addView(space(12))
        left.addView(body(context.getText(R.string.onboard_explain), 18f), matchWidth())
        val right = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
        }
        right.addView(allowButton(), wrap())
        right.addView(space(18))
        right.addView(steps(), wrap())
        row.addView(left, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.1f))
        row.addView(View(context), LinearLayout.LayoutParams(dp(32), 1))
        row.addView(right, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        return row
    }

    private fun wordmark(): TextView = TextView(context).apply {
        text = context.getString(R.string.app_name)
        typeface = carlito
        setTextColor(inkMuted)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 18f)
        // The big line says the rest; TalkBack gets the app name from the window title.
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    private fun allowButton(): Button = pill(context.getString(R.string.onboard_allow), primary = true, onAllow).apply {
        minWidth = dp(240)
        minimumWidth = dp(240)
        minHeight = dp(56)
        minimumHeight = dp(56)
        contentDescription = context.getString(R.string.onboard_allow_a11y)
    }

    /** "1 Tap Allow access / 2 Find lovelylyrics / 3 Turn it on" in a chip-coloured card. */
    private fun steps(): View {
        val card = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(18), dp(14), dp(22), dp(14))
            minimumWidth = dp(240)
            background = GradientDrawable().apply {
                cornerRadius = dp(20).toFloat()
                setColor(context.getColor(R.color.lyly_chip_fill))
                setStroke(dp(1), context.getColor(R.color.lyly_chip_line))
            }
        }
        val labels = intArrayOf(R.string.onboard_step_1, R.string.onboard_step_2, R.string.onboard_step_3)
        labels.forEachIndexed { i, res ->
            val label = context.getText(res)
            val row = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                isFocusable = true
                contentDescription = context.getString(R.string.onboard_steps_a11y, i + 1, label.toString())
                if (i > 0) setPadding(0, dp(10), 0, 0)
            }
            val badge = TextView(context).apply {
                text = (i + 1).toString()
                gravity = Gravity.CENTER
                typeface = uiMedium
                setTextColor(lime)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
                importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
                background = GradientDrawable().apply {
                    shape = GradientDrawable.OVAL
                    setColor(ink)
                }
            }
            val size = max(dp(26), (dp(26) * resources.configuration.fontScale).toInt())
            row.addView(badge, LinearLayout.LayoutParams(size, size))
            row.addView(body(label, 18f, muted = false).apply {
                gravity = Gravity.START
                importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
            }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                marginStart = dp(12)
            })
            card.addView(row, matchWidth())
        }
        return card
    }
}

// ---- loading --------------------------------------------------------------------------------

/**
 * Shown while Python and the helper start (5-20 s on a first launch). Like the web page's
 * waiting screen: one small muted line centred on lime, with three dots breathing below it.
 * After [SLOW_AFTER_MS] a second line explains that the first start is slow.
 */
class LoadingView(context: Context) : BratScreen(context) {

    private val message = TextView(context).apply {
        text = context.getString(R.string.loading_default)
        typeface = carlito
        setTextColor(inkMuted)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 20f)
        gravity = Gravity.CENTER
        setLineSpacing(0f, 1.12f)
        breakStrategy = BALANCED
        accessibilityLiveRegion = ACCESSIBILITY_LIVE_REGION_POLITE
    }

    private val dots = List(3) {
        View(context).apply {
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(ink)
            }
            alpha = DOT_REST
            importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        }
    }

    private val slow = TextView(context).apply {
        text = context.getString(R.string.loading_slow)
        typeface = carlito
        setTextColor(inkMuted)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
        gravity = Gravity.CENTER
        setLineSpacing(0f, 1.12f)
        breakStrategy = BALANCED
        visibility = INVISIBLE
        accessibilityLiveRegion = ACCESSIBILITY_LIVE_REGION_POLITE
    }

    private val box = Column(context, dp(420)).apply { gravity = Gravity.CENTER_HORIZONTAL }

    private var pulse: ValueAnimator? = null
    private var slowShown = false
    private val showSlow = Runnable {
        slowShown = true
        slow.visibility = VISIBLE
        if (animationsOn()) {
            slow.alpha = 0f
            slow.animate().alpha(1f).setDuration(500).start()
        }
    }

    init {
        box.addView(message, matchWidth())
        box.addView(space(18))
        val row = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
        dots.forEachIndexed { i, d ->
            row.addView(d, LinearLayout.LayoutParams(dp(7), dp(7)).apply { if (i > 0) marginStart = dp(9) })
        }
        box.addView(row, wrap())
        box.addView(space(22))
        box.addView(slow, matchWidth())
        addView(box, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT, Gravity.CENTER))
        onSafeInsetsChanged()
    }

    /** Replaces the small line, e.g. "starting python…", "loading your lyrics…". */
    fun setMessage(text: String) {
        message.text = text
    }

    override fun onSafeInsetsChanged() {
        setPadding(safe.left + gutter, safe.top + gutter, safe.right + gutter, safe.bottom + gutter)
    }

    override fun relayout() {
        requestLayout()
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        if (!slowShown) postDelayed(showSlow, SLOW_AFTER_MS)
        updatePulse()
    }

    override fun onDetachedFromWindow() {
        removeCallbacks(showSlow)
        stopPulse()
        super.onDetachedFromWindow()
    }

    override fun onVisibilityAggregated(isVisible: Boolean) {
        super.onVisibilityAggregated(isVisible)
        updatePulse()
    }

    private fun updatePulse() {
        val run = isAttachedToWindow && isShown && animationsOn()
        if (run && pulse == null) {
            pulse = ValueAnimator.ofFloat(0f, 1f).apply {
                duration = 1400
                repeatCount = ValueAnimator.INFINITE
                interpolator = null // linear
                addUpdateListener { a ->
                    val t = a.animatedValue as Float
                    dots.forEachIndexed { i, d ->
                        // A soft wave that passes left to right.
                        val phase = ((t - i * 0.16f) % 1f + 1f) % 1f
                        val w = (0.5 - 0.5 * cos(2 * PI * phase)).pow(1.6).toFloat()
                        d.alpha = DOT_LOW + (1f - DOT_LOW) * w
                    }
                }
                start()
            }
        } else if (!run) {
            stopPulse()
        }
    }

    private fun stopPulse() {
        pulse?.cancel()
        pulse = null
        dots.forEach { it.alpha = DOT_REST }
    }

    private companion object {
        const val SLOW_AFTER_MS = 8000L
        const val DOT_LOW = 0.18f
        const val DOT_REST = 0.45f
    }
}

// ---- error ----------------------------------------------------------------------------------

/**
 * Something failed (Python, the helper, the page). [show] takes a short plain [title] sentence
 * ("The lyrics helper didn't start.") and the technical [detail] (traceback, log tail).
 * "Try again" calls [onRetry]; "Copy details" puts both on the clipboard.
 */
class ErrorView(context: Context, private val onRetry: () -> Unit) : BratScreen(context) {

    private var title = ""
    private var detail = ""

    private val detailText = TextView(context).apply {
        typeface = Typeface.MONOSPACE
        setTextColor(ink)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
        setLineSpacing(0f, 1.15f)
        setTextIsSelectable(true)
        setPadding(dp(16), dp(14), dp(16), dp(14))
    }
    private val detailScroll = ScrollView(context).apply {
        isNestedScrollingEnabled = true
        isFillViewport = true
        scrollBarStyle = SCROLLBARS_INSIDE_INSET
        clipToOutline = true
        background = GradientDrawable().apply {
            cornerRadius = dp(16).toFloat()
            setColor(context.getColor(R.color.lyly_chip_fill))
            setStroke(dp(1), context.getColor(R.color.lyly_chip_line))
        }
        addView(detailText, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
    }
    private val titleText = TextView(context)
    private val copyButton = pill(context.getString(R.string.error_copy), primary = false) { copy() }.apply {
        // TalkBack reads the label change ("Copied") without a deprecated announce call.
        accessibilityLiveRegion = ACCESSIBILITY_LIVE_REGION_POLITE
    }
    private val retryButton = pill(context.getString(R.string.error_retry), primary = true) { onRetry() }
    private val resetCopy = Runnable { copyButton.text = context.getString(R.string.error_copy) }

    /** Outer scroller (portrait) or the left column's scroller (landscape). */
    private val outer = ScrollView(context).apply {
        isFillViewport = true
        clipToPadding = false
        isVerticalScrollBarEnabled = false
        overScrollMode = OVER_SCROLL_IF_CONTENT_SCROLLS
    }
    private var landscape = false

    init {
        relayout()
    }

    fun show(title: String, detail: String) {
        this.title = title
        this.detail = detail
        titleText.text = title
        titleText.visibility = if (title.isBlank()) GONE else VISIBLE
        detailText.text = detail.ifBlank { "(no details)" }
        detailScroll.scrollTo(0, 0)
        outer.scrollTo(0, 0)
        removeCallbacks(resetCopy)
        resetCopy.run()
    }

    override fun onSafeInsetsChanged() {
        if (landscape) {
            outer.setPadding(0, 0, 0, 0)
            setPadding(safe.left + gutter, safe.top + gutter, safe.right + gutter, safe.bottom + gutter)
        } else {
            setPadding(0, 0, 0, 0)
            outer.setPadding(safe.left + gutter, safe.top + gutter, safe.right + gutter, safe.bottom + gutter)
        }
    }

    override fun relayout() {
        for (v in listOf(titleText, detailScroll, copyButton, retryButton, outer)) (v.parent as? ViewGroup)?.removeView(v)
        outer.removeAllViews()
        removeAllViews()
        landscape = isShortLandscape()
        styleTitle()
        if (landscape) buildLandscape() else buildPortrait()
        onSafeInsetsChanged()
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        if (!landscape) post { sizeDetailBox() }
    }

    override fun onDetachedFromWindow() {
        removeCallbacks(resetCopy)
        super.onDetachedFromWindow()
    }

    private fun styleTitle() {
        titleText.apply {
            typeface = carlito
            setTextColor(ink)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 20f)
            gravity = Gravity.CENTER
            setLineSpacing(0f, 1.12f)
        breakStrategy = BALANCED
        }
    }

    private fun buildPortrait() {
        val page = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
        }
        page.addView(flex())
        val col = Column(context, dp(560)).apply { gravity = Gravity.CENTER_HORIZONTAL }
        col.addView(bigLine(context.getString(R.string.error_line), 46f), matchWidth())
        col.addView(space(12))
        col.addView(titleText, matchWidth())
        col.addView(space(8))
        col.addView(body(context.getString(R.string.error_hint), 17f), matchWidth())
        col.addView(space(24))
        col.addView(detailsLabel(), matchWidth())
        col.addView(space(8))
        col.addView(detailScroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(220)))
        col.addView(space(20))
        col.addView(buttons(), wrap())
        page.addView(col, matchWidth())
        page.addView(flex())
        page.addView(space(12))
        outer.addView(page)
        addView(outer, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        sizeDetailBox()
    }

    private fun buildLandscape() {
        val row = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
        val left = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
        }
        left.addView(bigLine(context.getString(R.string.error_line), 38f), matchWidth())
        left.addView(space(10))
        left.addView(titleText, matchWidth())
        left.addView(space(6))
        left.addView(body(context.getString(R.string.error_hint), 16f), matchWidth())
        left.addView(space(18))
        left.addView(buttons(), wrap())
        outer.addView(left, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        val right = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        right.addView(detailsLabel(), matchWidth())
        right.addView(space(8))
        right.addView(detailScroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        row.addView(outer, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f))
        row.addView(View(context), LinearLayout.LayoutParams(dp(28), 1))
        row.addView(right, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f))
        addView(row, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
    }

    /** Portrait: the detail box takes about a third of the screen, between 150 and 420dp. */
    private fun sizeDetailBox() {
        if (landscape || height == 0) return
        val want = (height * 0.32f).toInt().coerceIn(dp(150), dp(420))
        val lp = detailScroll.layoutParams ?: return
        if (lp.height != want) {
            lp.height = want
            detailScroll.layoutParams = lp
        }
    }

    private fun detailsLabel(): TextView = TextView(context).apply {
        text = context.getString(R.string.error_details_label)
        typeface = uiMedium
        setTextColor(inkMuted)
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
        letterSpacing = 0.06f
        setAllCaps(true)
        setPadding(dp(4), 0, 0, 0)
        if (Build.VERSION.SDK_INT >= 28) isAccessibilityHeading = true
    }

    /** Side by side; stacked when large text would not fit two pills in a row. */
    private fun buttons(): View {
        val c = resources.configuration
        val stack = c.fontScale >= 1.3f || c.screenWidthDp < 360
        val box = LinearLayout(context).apply {
            orientation = if (stack) LinearLayout.VERTICAL else LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
        }
        val gap = dp(12)
        box.addView(retryButton, LinearLayout.LayoutParams(
            if (stack) ViewGroup.LayoutParams.MATCH_PARENT else ViewGroup.LayoutParams.WRAP_CONTENT,
            ViewGroup.LayoutParams.WRAP_CONTENT
        ))
        box.addView(copyButton, LinearLayout.LayoutParams(
            if (stack) ViewGroup.LayoutParams.MATCH_PARENT else ViewGroup.LayoutParams.WRAP_CONTENT,
            ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { if (stack) topMargin = gap else marginStart = gap })
        return box
    }

    private fun copy() {
        val text = listOf(title, detail).filter { it.isNotBlank() }.joinToString("\n\n")
        val cm = context.getSystemService(ClipboardManager::class.java) ?: return
        cm.setPrimaryClip(ClipData.newPlainText(context.getString(R.string.error_clip_label), text))
        copyButton.text = context.getString(R.string.error_copied)
        removeCallbacks(resetCopy)
        postDelayed(resetCopy, 2000)
    }
}
