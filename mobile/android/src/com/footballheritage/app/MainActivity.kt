package com.footballheritage.app

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.content.res.ColorStateList
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PixelFormat
import android.graphics.ColorFilter
import android.graphics.drawable.Drawable
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.InputFilter
import android.text.TextWatcher
import android.view.Gravity
import android.view.MotionEvent
import android.view.Surface
import android.view.SurfaceHolder
import android.view.SurfaceView
import android.view.View
import android.view.WindowManager
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.ImageView
import org.json.JSONObject

class MainActivity : Activity(), SurfaceHolder.Callback {
    companion object {
        private const val DEFAULT_BACKEND = "https://footballheritage-backend.vercel.app"
        init { System.loadLibrary("fh_gpui") }
    }

    private external fun nativeStart(): Int
    private external fun nativeSurface(surface: Surface, density: Float): Int
    private external fun nativeSurfaceDestroyed()
    private external fun nativeLifecycle(resumed: Int)
    private external fun nativeTouch(action: Int, id: Int, x: Float, y: Float)
    private external fun nativeInput(text: String, increment: Int)
    private external fun nativeConnect(origin: String)
    private external fun nativeStatus(): String
    private external fun nativeNavigate(route: String)
    private external fun nativePreview(enabled: Int)
    private external fun nativeUiState(): String
    private external fun nativeLogin(email: String, password: String)
    private external fun nativeMessage(prompt: String)

    private val handler = Handler(Looper.getMainLooper())
    private lateinit var search: EditText
    private lateinit var status: TextView
    private lateinit var surface: SurfaceView
    private lateinit var developerToolbar: LinearLayout
    private lateinit var developerControls: LinearLayout
    private lateinit var bottomNav: LinearLayout
    private lateinit var chatPanel: LinearLayout
    private lateinit var composer: EditText
    private lateinit var previewButton: Button
    private val navItems = mutableListOf<Pair<ImageView, TextView>>()
    private val routes = listOf("scores", "predictions", "best", "chat", "more")
    private var route = "welcome"
    private var selectedTab = 0
    private var backend = ""
    private var lastStatus = ""
    private val poll = object : Runnable {
        override fun run() {
            val next = nativeStatus()
            if (next != lastStatus) {
                lastStatus = next
                status.text = next
                surface.contentDescription = "Football Heritage. $route. $next"
            }
            handler.postDelayed(this, 400)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = Color.rgb(0,41,27)
        window.navigationBarColor = Color.rgb(240,242,239)
        window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        val preferences = getSharedPreferences("connection", MODE_PRIVATE)
        backend = savedInstanceState?.getString("backend")
            ?: intent.getStringExtra("backend") ?: preferences.getString("origin", DEFAULT_BACKEND) ?: DEFAULT_BACKEND
        nativeStart()

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.rgb(9, 26, 32))
            fitsSystemWindows = true
        }
        val toolbar = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(18), dp(4), dp(10), dp(4))
        }
        developerToolbar = toolbar
        toolbar.addView(Button(this).apply {
            text = "‹"
            contentDescription = "Back to app"
            minWidth = dp(36)
            setOnClickListener { nativeNavigate("more") }
        }, LinearLayout.LayoutParams(dp(42), dp(48)))
        toolbar.addView(TextView(this).apply {
            text = "Developer"
            textSize = 15f
            setTextColor(Color.rgb(242, 245, 239))
        }, LinearLayout.LayoutParams(0, dp(52), 1f))
        toolbar.addView(Button(this).apply {
            text = "Connect"
            contentDescription = "Set backend connection"
            setOnClickListener { connectionDialog() }
        })
        toolbar.addView(Button(this).apply {
            text = "Preview ↗"
            textSize = 11f
            contentDescription = "Open backend preview"
            setOnClickListener { openBackendPreview() }
        })
        root.addView(toolbar)

        surface = object : SurfaceView(this) {
            override fun onTouchEvent(event: MotionEvent): Boolean {
                if (event.pointerCount != 1) return true
                nativeTouch(event.actionMasked, event.getPointerId(0), event.x, event.y)
                if (event.actionMasked == MotionEvent.ACTION_UP) performClick()
                return true
            }
            override fun performClick(): Boolean { super.performClick(); return true }
        }.apply {
            holder.addCallback(this@MainActivity)
            contentDescription = "Football Heritage sports preview"
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
        }
        root.addView(surface, LinearLayout.LayoutParams(-1, 0, 1f))

        val controls = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(18), dp(8), dp(18), dp(12))
        }
        developerControls = controls
        controls.addView(TextView(this).apply {
            text = "Backend preview: $backend/health"
            textSize = 11f
            setTextColor(Color.rgb(140,224,180))
            contentDescription = "Backend preview link"
            setOnClickListener { openBackendPreview() }
        })
        previewButton = Button(this).apply {
            text = "Explore reference design"
            contentDescription = "Toggle reference design data"
            setOnClickListener {
                val state = JSONObject(nativeUiState())
                nativePreview(if (state.optBoolean("demo")) 0 else 1)
            }
        }
        controls.addView(previewButton, LinearLayout.LayoutParams(-1, dp(42)))
        val label = TextView(this).apply {
            text = "Search sports"
            setTextColor(Color.rgb(140, 224, 180))
        }
        controls.addView(label)
        search = EditText(this).apply {
            id = View.generateViewId()
            hint = "Football, basketball…"
            contentDescription = "Search sports"
            setSingleLine(true)
            setTextColor(Color.WHITE)
            setHintTextColor(Color.rgb(171, 189, 187))
            filters = arrayOf(InputFilter.LengthFilter(256))
            setText(savedInstanceState?.getString("query") ?: intent.getStringExtra("query") ?: "")
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
                    nativeInput(s?.toString() ?: "", 0)
                }
                override fun afterTextChanged(s: Editable?) {}
            })
        }
        label.labelFor = search.id
        controls.addView(search, LinearLayout.LayoutParams(-1, dp(52)))
        controls.addView(Button(this).apply {
            text = "Check native interaction"
            contentDescription = "Increase native touch count"
            setOnClickListener { nativeInput(search.text.toString(), 1) }
        }, LinearLayout.LayoutParams(-1, dp(48)))
        status = TextView(this).apply {
            textSize = 12f
            setTextColor(Color.rgb(171, 189, 187))
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
        }
        controls.addView(status)
        root.addView(controls)
        chatPanel = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(16), dp(8), dp(16), dp(8))
            setBackgroundColor(Color.rgb(240,242,239))
        }
        composer = EditText(this).apply {
            hint = "Ask a question…"
            contentDescription = "Ask Football Heritage"
            textSize = 14f
            setSingleLine(true)
            setTextColor(Color.rgb(32,39,35))
            setHintTextColor(Color.rgb(105,116,108))
            background = android.graphics.drawable.GradientDrawable().apply { setColor(Color.WHITE); cornerRadius = dp(24).toFloat() }
            setPadding(dp(16),0,dp(12),0)
            filters = arrayOf(InputFilter.LengthFilter(500))
            setText(savedInstanceState?.getString("message") ?: "")
        }
        chatPanel.addView(composer, LinearLayout.LayoutParams(0, dp(46), 1f))
        chatPanel.addView(Button(this).apply {
            text = "➤"
            contentDescription = "Send chat message"
            setTextColor(Color.WHITE)
            backgroundTintList = ColorStateList.valueOf(Color.rgb(20,123,76))
            background = android.graphics.drawable.GradientDrawable().apply { setColor(Color.rgb(20,123,76)); cornerRadius = dp(24).toFloat() }
            setOnClickListener {
                val value = composer.text.toString().trim()
                if (value.isNotEmpty()) { nativeMessage(value); composer.text.clear() }
                (getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(composer.windowToken, 0)
            }
        }, LinearLayout.LayoutParams(dp(52), dp(46)))
        root.addView(chatPanel)
        bottomNav = LinearLayout(this).apply {
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(4),dp(5),dp(4),dp(4))
            setBackgroundColor(Color.rgb(250,251,248))
            elevation = dp(3).toFloat()
        }
        listOf("Scores", "Predictions", "Best Picks", "Chat", "More").forEachIndexed { index, title ->
            val item = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.CENTER
                isClickable = true
                isFocusable = true
                contentDescription = title
                setOnClickListener { nativeNavigate(routes[index]) }
                if (index == 4) setOnLongClickListener { nativeNavigate("developer"); true }
            }
            val image = ImageView(this).apply { setImageDrawable(AppIconDrawable(index, Color.rgb(32,39,35))) }
            val labelView = TextView(this).apply { text = title; textSize = 10f; gravity = Gravity.CENTER }
            item.addView(image, LinearLayout.LayoutParams(dp(24),dp(24)))
            item.addView(labelView, LinearLayout.LayoutParams(-1,dp(22)))
            navItems.add(image to labelView)
            bottomNav.addView(item, LinearLayout.LayoutParams(0,dp(55),1f))
        }
        root.addView(bottomNav)
        setContentView(root)
        if (savedInstanceState == null && intent.getBooleanExtra("reference_preview",false)) nativePreview(1)
        route = savedInstanceState?.getString("route") ?: intent.getStringExtra("page")
            ?: if (preferences.getBoolean("introduced",false)) "scores" else "welcome"
        applyRoute(route)
        nativeNavigate(route)
        nativeInput(search.text.toString(), 0)
        if (backend.isNotEmpty()) nativeConnect(backend)
    }

    private fun connectionDialog() {
        val entry = EditText(this).apply {
            hint = "https://your-backend.example"
            contentDescription = "Backend HTTPS origin"
            setSingleLine(true)
            inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_VARIATION_URI
            setText(backend)
        }
        AlertDialog.Builder(this).setTitle("Connect to Football Heritage")
            .setMessage("Enter your backend HTTPS origin. HTTP is supported only on loopback for local development.")
            .setView(entry).setNegativeButton("Cancel", null)
            .setPositiveButton("Connect") { _, _ ->
                backend = entry.text.toString().trim()
                getSharedPreferences("connection", MODE_PRIVATE).edit().putString("origin", backend).apply()
                nativeConnect(backend)
            }.show()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putString("query", search.text.toString())
        outState.putString("backend", backend)
        outState.putString("route", route)
        outState.putString("message", composer.text.toString())
        super.onSaveInstanceState(outState)
    }

    override fun onResume() { super.onResume(); nativeLifecycle(1); handler.post(poll) }
    override fun onPause() { handler.removeCallbacks(poll); nativeLifecycle(0); super.onPause() }
    override fun onDestroy() { handler.removeCallbacks(poll); super.onDestroy() }
    override fun surfaceCreated(holder: SurfaceHolder) { nativeSurface(holder.surface, resources.displayMetrics.density) }
    override fun surfaceChanged(holder: SurfaceHolder, format: Int, width: Int, height: Int) {
        nativeSurface(holder.surface, resources.displayMetrics.density)
    }
    override fun surfaceDestroyed(holder: SurfaceHolder) { nativeSurfaceDestroyed() }
    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    private fun applyRoute(value: String) {
        route = value
        surface.contentDescription = "Football Heritage. $value. ${nativeStatus()}"
        val dark = value == "developer" || value == "welcome"
        window.navigationBarColor = if (dark) Color.rgb(9,26,32) else Color.rgb(240,242,239)
        window.decorView.systemUiVisibility = if (dark) 0 else View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
        developerToolbar.visibility = if (value == "developer") View.VISIBLE else View.GONE
        developerControls.visibility = if (value == "developer") View.VISIBLE else View.GONE
        bottomNav.visibility = if (value == "welcome" || value == "developer") View.GONE else View.VISIBLE
        chatPanel.visibility = if (value == "chat") View.VISIBLE else View.GONE
        val tab = routes.indexOf(value)
        if (tab >= 0) selectedTab = tab
        if (value in listOf("settings","help","notifications","favourites","offline","responsible")) selectedTab = 4
        navItems.forEachIndexed { index, pair ->
            val color = if (index == selectedTab) Color.rgb(20,123,76) else Color.rgb(32,39,35)
            pair.first.setImageDrawable(AppIconDrawable(index,color))
            pair.second.setTextColor(color)
        }
        if (value != "welcome") getSharedPreferences("connection",MODE_PRIVATE).edit().putBoolean("introduced",true).apply()
        if (value == "developer") {
            val demo = JSONObject(nativeUiState()).optBoolean("demo")
            previewButton.text = if (demo) "Use live backend data" else "Explore reference design"
        }
    }

    fun onNativeRoute(value: String) { runOnUiThread {
        when {
            value == "dialog:connection" -> connectionDialog()
            value == "dialog:login" -> loginDialog()
            value == "dialog:day" -> AlertDialog.Builder(this).setTitle("Match day").setItems(arrayOf("Today","Upcoming")) { _, index -> nativeNavigate(if(index==0) "filter:today" else "filter:upcoming") }.show()
            value == "dialog:league" -> {
                val values = JSONObject(nativeUiState()).optJSONArray("leagues")
                val leagues = mutableListOf("All leagues")
                if (values != null) for (i in 0 until values.length()) { val name=values.optString(i); if(name !in leagues) leagues.add(name) }
                AlertDialog.Builder(this).setTitle("Competition").setItems(leagues.toTypedArray()) { _, index -> nativeNavigate("league:" + if(index==0) "" else leagues[index]) }.show()
            }
            value == "compose" -> {
                composer.setText(JSONObject(nativeUiState()).optString("draft"))
                composer.requestFocus()
                (getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager).showSoftInput(composer,InputMethodManager.SHOW_IMPLICIT)
            }
            else -> applyRoute(value)
        }
    } }

    private fun openBackendPreview() {
        val uri = Uri.parse(backend)
        val allowed = uri.scheme == "https" || (uri.scheme == "http" && uri.host in listOf("127.0.0.1","::1","[::1]"))
        if (!allowed || uri.host.isNullOrEmpty() || uri.userInfo != null || uri.query != null || uri.fragment != null) {
            connectionDialog(); return
        }
        startActivity(Intent(Intent.ACTION_VIEW,uri.buildUpon().path("/health").build()))
    }

    private fun loginDialog() {
        val fields = LinearLayout(this).apply { orientation=LinearLayout.VERTICAL; setPadding(dp(20),dp(8),dp(20),0) }
        val email = EditText(this).apply { hint="Email"; contentDescription="Email"; inputType=android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS; setSingleLine(true) }
        val password = EditText(this).apply { hint="Password"; contentDescription="Password"; inputType=android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD; setSingleLine(true) }
        fields.addView(email); fields.addView(password)
        val dialog=AlertDialog.Builder(this).setTitle("Log in to Football Heritage").setMessage("Your session lasts until the app closes.")
            .setView(fields).setNegativeButton("Cancel",null).setPositiveButton("Log in") { _,_ ->
                nativeLogin(email.text.toString().trim(),password.text.toString())
                password.text.clear()
            }.create()
        dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        dialog.show()
    }

    @Deprecated("Android legacy back callback")
    override fun onBackPressed() {
        if (route == "developer") nativeNavigate("more")
        else if (route !in listOf("scores","welcome")) nativeNavigate("back")
        else super.onBackPressed()
    }

    // GPUI host callbacks. Editing belongs to the real Android EditText so IME,
    // selection, Unicode deletion and accessibility retain platform semantics.
    fun gpuiShowKeyboard(kind: Int, session: Long) { runOnUiThread {
        search.requestFocus()
        (getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager).showSoftInput(search, InputMethodManager.SHOW_IMPLICIT)
    } }
    fun gpuiHideKeyboard() { runOnUiThread {
        (getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(search.windowToken, 0)
        search.clearFocus()
    } }
    fun gpuiResetComposition(session: Long) { runOnUiThread {
        (getSystemService(INPUT_METHOD_SERVICE) as InputMethodManager).restartInput(search)
    } }
}

private class AppIconDrawable(private val kind:Int, private val color:Int): Drawable() {
    private val paint=Paint(Paint.ANTI_ALIAS_FLAG).apply { style=Paint.Style.STROKE; strokeWidth=1.7f; strokeCap=Paint.Cap.ROUND; strokeJoin=Paint.Join.ROUND; this.color=this@AppIconDrawable.color }
    override fun draw(canvas:Canvas) {
        canvas.save(); canvas.translate(bounds.left.toFloat(),bounds.top.toFloat()); canvas.scale(bounds.width()/24f,bounds.height()/24f)
        when(kind) {
            0 -> { canvas.drawCircle(12f,12f,8.5f,paint); val path=Path();path.moveTo(12f,7f);path.lineTo(17f,11f);path.lineTo(15f,17f);path.lineTo(9f,17f);path.lineTo(7f,11f);path.close();canvas.drawPath(path,paint) }
            1 -> { canvas.drawLine(5f,20f,5f,12f,paint);canvas.drawLine(10f,20f,10f,5f,paint);canvas.drawLine(15f,20f,15f,9f,paint);canvas.drawLine(20f,20f,20f,2f,paint) }
            2 -> { val path=Path(); for(i in 0..9){val angle=Math.PI/5*i-Math.PI/2;val radius=if(i%2==0)9f else 4.5f; val x=12f+Math.cos(angle).toFloat()*radius;val y=12f+Math.sin(angle).toFloat()*radius;if(i==0)path.moveTo(x,y)else path.lineTo(x,y)};path.close();canvas.drawPath(path,paint) }
            3 -> {canvas.drawRoundRect(3f,3f,21f,18f,7f,7f,paint);canvas.drawLine(7f,18f,5f,22f,paint)}
            else -> {paint.style=Paint.Style.FILL;for(x in listOf(5f,12f,19f))canvas.drawCircle(x,12f,1.6f,paint);paint.style=Paint.Style.STROKE}
        }
        canvas.restore()
    }
    override fun setAlpha(alpha:Int){paint.alpha=alpha}
    override fun setColorFilter(filter:ColorFilter?){paint.colorFilter=filter}
    @Deprecated("Drawable opacity") override fun getOpacity():Int=PixelFormat.TRANSLUCENT
}
