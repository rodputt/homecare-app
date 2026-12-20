package com.somoseca.app

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.webkit.*
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.browser.customtabs.CustomTabsIntent
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout
import com.google.android.material.bottomnavigation.BottomNavigationView
import org.json.JSONObject
import java.io.File

/**
 * O site inteiro numa WebView, com a barra de abas nativa por papel (cuidador ou família), localização
 * pelo celular, câmera nas anotações, links externos numa aba do navegador e tela sem conexão.
 * Mesmo desenho do app do iPhone (pasta ios/); o contrato com o site está em homecare/nativo.py.
 */
class MainActivity : AppCompatActivity() {
    private lateinit var web: WebView
    private lateinit var refresh: SwipeRefreshLayout
    private lateinit var tabs: BottomNavigationView
    private lateinit var progress: ProgressBar
    private lateinit var offline: View

    /** key: o nome do papel no site e em GET /app/abas. */
    private enum class Role(val key: String) { SIGNED_OUT(""), CAREGIVER("caregiver"), FAMILY("family"), STAFF("admin") }

    private val store by lazy { TabStore(this) }
    private var role = Role.SIGNED_OUT
    private var shown: List<Tab> = emptyList()
    private var place = "" to ""     // página e seção atuais
    private var asked = 0
    private var settingTab = false

    // Pedidos que esperam uma resposta da pessoa.
    private var geoCallback: GeolocationPermissions.Callback? = null
    private var geoOrigin: String? = null
    private var fileCallback: ValueCallback<Array<Uri>>? = null
    private var cameraFile: Uri? = null

    private val askLocation = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { r ->
        val ok = r[Manifest.permission.ACCESS_FINE_LOCATION] == true || r[Manifest.permission.ACCESS_COARSE_LOCATION] == true
        geoCallback?.invoke(geoOrigin, ok, false)
        geoCallback = null
        if (ok) Shift.refresh(this)
    }
    private val askNotifications = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }
    private val askCamera = registerForActivityResult(ActivityResultContracts.RequestPermission()) { openChooser(it) }
    private val pickFile = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { res ->
        val data = res.data
        val uris = when {
            res.resultCode != RESULT_OK -> null
            data?.clipData != null -> Array(data.clipData!!.itemCount) { data.clipData!!.getItemAt(it).uri }
            data?.data != null -> arrayOf(data.data!!)
            cameraFile != null -> arrayOf(cameraFile!!)
            else -> null
        }
        fileCallback?.onReceiveValue(uris)
        fileCallback = null
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        buildViews()

        with(web.settings) {
            javaScriptEnabled = true
            domStorageEnabled = true
            setGeolocationEnabled(true)
            mediaPlaybackRequiresUserGesture = true
            allowFileAccess = false
            userAgentString = "$userAgentString ${App.agent}"
        }
        CookieManager.getInstance().setAcceptCookie(true)
        web.addJavascriptInterface(Bridge(), "EcaAndroid")
        web.webViewClient = Client()
        web.webChromeClient = Chrome()
        web.setDownloadListener { url, _, _, _, _ -> openOutside(Uri.parse(url)) }

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (web.canGoBack()) web.goBack() else { isEnabled = false; onBackPressedDispatcher.onBackPressed() }
            }
        })

        val start = intent?.data?.takeIf { App.isOurs(it) }?.toString() ?: App.url("/")
        if (savedInstanceState != null) web.restoreState(savedInstanceState) else web.loadUrl(start)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        intent.data?.takeIf { App.isOurs(it) }?.let { web.loadUrl(it.toString()) }
    }

    override fun onResume() {
        super.onResume()
        if (role == Role.CAREGIVER) Shift.refresh(this)
        loadTabs()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        web.saveState(outState)
    }

    // ------------------------------------------------------------------ telas

    private fun buildViews() {
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(getColor(R.color.ground)) }
        val stage = FrameLayout(this)
        web = WebView(this).apply { setBackgroundColor(getColor(R.color.ground)) }
        refresh = SwipeRefreshLayout(this).apply {
            addView(web)
            setColorSchemeColors(getColor(R.color.ink))
            setOnRefreshListener { offline.visibility = View.GONE; web.reload() }
        }
        progress = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            isIndeterminate = false; max = 100; visibility = View.GONE
            progressTintList = ContextCompat.getColorStateList(this@MainActivity, R.color.ink)
        }
        offline = buildOffline()
        stage.addView(refresh, FrameLayout.LayoutParams(-1, -1))
        stage.addView(progress, FrameLayout.LayoutParams(-1, dp(3), Gravity.TOP))
        stage.addView(offline, FrameLayout.LayoutParams(-1, -1))

        tabs = BottomNavigationView(this).apply {
            setBackgroundColor(getColor(R.color.surface))
            itemIconTintList = ContextCompat.getColorStateList(this@MainActivity, R.color.tab_item)
            itemTextColor = ContextCompat.getColorStateList(this@MainActivity, R.color.tab_item)
            labelVisibilityMode = BottomNavigationView.LABEL_VISIBILITY_LABELED
            isItemActiveIndicatorEnabled = false   // sem a pílula lilás do Material: só o ícone e o texto, como no iPhone
            visibility = View.GONE
            setOnItemSelectedListener { item -> if (!settingTab) choose(shown[item.itemId]); true }
            setOnItemReselectedListener { item -> if (!settingTab) choose(shown[item.itemId]) }
        }
        root.addView(stage, LinearLayout.LayoutParams(-1, 0, 1f))
        root.addView(tabs, LinearLayout.LayoutParams(-1, -2))
        setContentView(root)
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime())
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            WindowInsetsCompat.CONSUMED
        }
    }

    private fun buildOffline(): View = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        gravity = Gravity.CENTER_VERTICAL
        setPadding(dp(24), dp(24), dp(24), dp(24))
        setBackgroundColor(Color.WHITE)
        visibility = View.GONE
        isClickable = true
        addView(TextView(context).apply {
            setText(R.string.offline); textSize = 20f; setTextColor(getColor(R.color.ink))
        })
        addView(Button(context).apply {
            setText(R.string.retry); isAllCaps = false
            setOnClickListener { offlineRetry() }
        }, LinearLayout.LayoutParams(-1, -2).apply { topMargin = dp(24) })
    }

    private fun offlineRetry() {
        offline.visibility = View.GONE
        if (web.url?.let { App.isOurs(Uri.parse(it)) } == true) web.reload() else web.loadUrl(App.url("/"))
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    // ------------------------------------------------------------------ abas

    private fun pageChanged(path: String, section: String) {
        when {
            path == "/app" -> { enter(Role.CAREGIVER); Shift.refresh(this) }
            path == "/familia" -> enter(Role.FAMILY)
            path == "/painel" -> enter(Role.STAFF)
            path == "/entrar" || path.startsWith("/convite") -> { enter(Role.SIGNED_OUT); Shift.stop(this) }
            // /conta, /privacidade, /termos, /suporte: as abas continuam as de quem está logado.
        }
        place = path to section
        mark()
        if (role == Role.CAREGIVER && android.os.Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)   // a notificação do plantão em andamento
        }
    }

    /** Troca de conta: mostra a última lista conhecida e pede a atual ao site. */
    private fun enter(new: Role) {
        if (new == Role.SIGNED_OUT) store.forget()
        if (new == role) return
        role = new
        asked++                      // uma resposta da conta anterior não vale mais
        showTabs(store.last(new.key))
        loadTabs()
    }

    private fun loadTabs() {
        if (role != Role.CAREGIVER && role != Role.FAMILY) return
        val ticket = ++asked
        val key = role.key
        store.fetch(key) { list ->
            if (ticket != asked || isDestroyed) return@fetch
            store.keep(key, list)
            if (list != shown) { showTabs(list); mark() }
        }
    }

    private fun showTabs(list: List<Tab>) {
        settingTab = true
        tabs.menu.clear()
        list.forEachIndexed { i, t -> tabs.menu.add(0, i, i, t.title).setIcon(t.drawable) }
        shown = list
        tabs.visibility = if (list.isEmpty()) View.GONE else View.VISIBLE
        settingTab = false
    }

    /** Marca a aba da página atual. Uma seção sem aba (a entrevista) conta como a primeira aba da página. */
    private fun mark() {
        val (path, section) = place
        val tab = shown.firstOrNull { it.page == path && it.section.orEmpty() == section }
            ?: shown.firstOrNull { it.page == path } ?: shown.firstOrNull { path in it.also }
        settingTab = true
        if (tab != null) tabs.selectedItemId = shown.indexOf(tab)
        else {   // página fora das abas (a conta da família): nenhuma marcada
            tabs.menu.setGroupCheckable(0, true, false)
            for (i in shown.indices) tabs.menu.getItem(i).isChecked = false
            tabs.menu.setGroupCheckable(0, true, true)
        }
        settingTab = false
    }

    private fun choose(tab: Tab) {
        val section = tab.section
        when {
            web.url?.let { Uri.parse(it).path } != tab.page -> web.loadUrl(App.url(tab.path))
            section != null -> web.evaluateJavascript("window.ecaSection && window.ecaSection('$section')", null)
            else -> web.scrollTo(0, 0)
        }
    }

    // ------------------------------------------------------------------ fora do site, arquivos

    private fun openOutside(uri: Uri) {
        try {
            if (uri.scheme == "http" || uri.scheme == "https") CustomTabsIntent.Builder().build().launchUrl(this, uri)
            else startActivity(Intent(Intent.ACTION_VIEW, uri))
        } catch (_: Exception) { }
    }

    private fun openChooser(withCamera: Boolean) {
        val pick = Intent(Intent.ACTION_GET_CONTENT).apply { addCategory(Intent.CATEGORY_OPENABLE); type = "image/*" }
        val extra = mutableListOf<Intent>()
        cameraFile = null
        if (withCamera) {
            val dir = File(cacheDir, "fotos").apply { mkdirs() }
            val file = File.createTempFile("foto", ".jpg", dir)
            cameraFile = FileProvider.getUriForFile(this, "$packageName.files", file)
            extra += Intent(android.provider.MediaStore.ACTION_IMAGE_CAPTURE)
                .putExtra(android.provider.MediaStore.EXTRA_OUTPUT, cameraFile)
                .addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
        }
        val chooser = Intent.createChooser(pick, null).putExtra(Intent.EXTRA_INITIAL_INTENTS, extra.toTypedArray())
        pickFile.launch(chooser)
    }

    private inner class Client : WebViewClientCompatShim() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val uri = request.url
            if (App.isOurs(uri)) return false
            openOutside(uri)
            return true
        }

        override fun onPageFinished(view: WebView, url: String?) {
            refresh.isRefreshing = false
            CookieManager.getInstance().flush()
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (request.isForMainFrame) { refresh.isRefreshing = false; offline.visibility = View.VISIBLE }
        }
    }

    private inner class Chrome : WebChromeClient() {
        override fun onProgressChanged(view: WebView, newProgress: Int) {
            progress.progress = newProgress
            progress.visibility = if (newProgress < 100) View.VISIBLE else View.GONE
        }

        override fun onGeolocationPermissionsShowPrompt(origin: String, callback: GeolocationPermissions.Callback) {
            if (!App.isOurs(Uri.parse(origin))) return callback.invoke(origin, false, false)
            val granted = ContextCompat.checkSelfPermission(this@MainActivity, Manifest.permission.ACCESS_FINE_LOCATION) ==
                PackageManager.PERMISSION_GRANTED
            if (granted) return callback.invoke(origin, true, false)
            geoCallback = callback; geoOrigin = origin
            askLocation.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION))
        }

        override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
            fileCallback?.onReceiveValue(null)
            fileCallback = callback
            val cam = ContextCompat.checkSelfPermission(this@MainActivity, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED
            if (cam) openChooser(true) else askCamera.launch(Manifest.permission.CAMERA)
            return true
        }

        override fun onJsAlert(view: WebView, url: String, message: String, result: JsResult): Boolean {
            AlertDialog.Builder(this@MainActivity).setMessage(message)
                .setPositiveButton("OK") { _, _ -> result.confirm() }.setOnCancelListener { result.confirm() }.show()
            return true
        }

        override fun onJsConfirm(view: WebView, url: String, message: String, result: JsResult): Boolean {
            AlertDialog.Builder(this@MainActivity).setMessage(message)
                .setPositiveButton("OK") { _, _ -> result.confirm() }
                .setNegativeButton("Cancelar") { _, _ -> result.cancel() }
                .setOnCancelListener { result.cancel() }.show()
            return true
        }

        override fun onJsPrompt(view: WebView, url: String, message: String, defaultValue: String?, result: JsPromptResult): Boolean {
            val input = android.widget.EditText(this@MainActivity).apply { setText(defaultValue ?: "") }
            AlertDialog.Builder(this@MainActivity).setMessage(message).setView(input)
                .setPositiveButton("OK") { _, _ -> result.confirm(input.text.toString()) }
                .setNegativeButton("Cancelar") { _, _ -> result.cancel() }
                .setOnCancelListener { result.cancel() }.show()
            return true
        }
    }

    /** Mensagens de static/js/nativo.js: window.EcaAndroid.postMessage(JSON). */
    private inner class Bridge {
        @JavascriptInterface
        fun postMessage(json: String) {
            val msg = try { JSONObject(json) } catch (_: Exception) { return }
            runOnUiThread {
                val url = web.url?.let { Uri.parse(it) } ?: return@runOnUiThread
                if (!App.isOurs(url)) return@runOnUiThread
                when (msg.optString("action")) {
                    "page" -> pageChanged(msg.optString("path"), msg.optString("section"))
                    "plantao" -> Shift.refresh(this@MainActivity)
                }
            }
        }
    }
}

/** WebViewClient comum; separado só para deixar claro que nada do androidx.webkit é exigido aqui. */
open class WebViewClientCompatShim : WebViewClient()
