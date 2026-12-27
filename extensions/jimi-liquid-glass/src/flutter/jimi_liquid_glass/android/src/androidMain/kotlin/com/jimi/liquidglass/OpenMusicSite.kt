package com.jimi.liquidglass

import android.app.Activity
import android.app.Dialog
import android.graphics.Color
import android.net.Uri
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.Window
import android.webkit.CookieManager
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import java.io.ByteArrayInputStream

/**
 * First-party listening UI of the open catalogue. The site owns the search,
 * track selection and HTML audio. Never scrape its private API or copy its
 * results into JIMI's list. No strings from a search/session enter the URL.
 */
internal class OpenMusicSite(private val host: Activity, private val closed: () -> Unit) {
    companion object {
        const val HOME = "https://nullrights.com/"

        fun allowed(uri: Uri): Boolean {
            if (uri.scheme!="https" || uri.encodedAuthority !in setOf("nullrights.com","nullrights.com:443")) return false
            return uri.pathSegments.firstOrNull() !in setOf("account","login","admin","me")
        }
    }

    private val dialog = Dialog(host,android.R.style.Theme_DeviceDefault_Light_NoActionBar)
    private var document: WebView? = null
    private var finished = false

    private fun dp(value: Int) = (host.resources.displayMetrics.density*value+.5f).toInt()

    @Suppress("SetJavaScriptEnabled")
    fun show() {
        check(!host.isFinishing && !host.isDestroyed && !finished && document==null)
        val window=checkNotNull(dialog.window)
        dialog.requestWindowFeature(Window.FEATURE_NO_TITLE)
        WindowCompat.setDecorFitsSystemWindows(window,false)
        val page=LinearLayout(dialog.context).apply {
            orientation=LinearLayout.VERTICAL
            setBackgroundColor(Color.rgb(248,248,249))
        }
        ViewCompat.setOnApplyWindowInsetsListener(page) { view,insets ->
            val padding=insets.getInsets(WindowInsetsCompat.Type.systemBars() or
                WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
            view.setPadding(padding.left,padding.top,padding.right,padding.bottom)
            insets
        }
        val browser=WebView(host)
        document=browser
        val bar=LinearLayout(dialog.context).apply { gravity=Gravity.CENTER_VERTICAL }
        fun action(label:String,doIt:()->Unit) = Button(dialog.context, null,android.R.attr.borderlessButtonStyle).apply {
            text=label
            setTextColor(Color.rgb(38,63,96))
            setOnClickListener { doIt() }
        }
        bar.addView(action("关闭",::close),dp(76),MATCH_PARENT)
        bar.addView(TextView(dialog.context).apply {
            text="nullrights.com"
            textSize=16f
            gravity=Gravity.CENTER
            setTextColor(Color.rgb(22,27,34))
        },LinearLayout.LayoutParams(0,MATCH_PARENT,1f))
        bar.addView(action("重新加载") { browser.loadUrl(HOME) },dp(94),MATCH_PARENT)
        val progress=ProgressBar(host,null,android.R.attr.progressBarStyleHorizontal)
        val hint=TextView(dialog.context).apply {
            text="音乐站暂时无法打开，请检查网络后重新加载"
            gravity=Gravity.CENTER
            setTextColor(Color.rgb(32,36,41))
            setPadding(dp(20),dp(24),dp(20),dp(24))
            visibility=View.GONE
        }
        page.addView(bar,MATCH_PARENT,dp(52))
        page.addView(progress,MATCH_PARENT,dp(3))
        page.addView(hint,MATCH_PARENT,WRAP_CONTENT)
        page.addView(browser,LinearLayout.LayoutParams(MATCH_PARENT,0,1f))
        // No native JS interface, shared app headers, picker grants or custom
        // request broker. Browser permissions and new windows stay disabled.
        browser.settings.apply {
            allowContentAccess=false
            allowFileAccess=false
            mixedContentMode=WebSettings.MIXED_CONTENT_NEVER_ALLOW
            mediaPlaybackRequiresUserGesture=true
            javaScriptCanOpenWindowsAutomatically=false
            setSupportMultipleWindows(false)
            setGeolocationEnabled(false)
            javaScriptEnabled=true
            domStorageEnabled=true
        }
        CookieManager.getInstance().setAcceptThirdPartyCookies(browser,false)
        browser.setDownloadListener { _,_,_,_,_ -> }
        browser.webChromeClient=object: WebChromeClient() {
            override fun onPermissionRequest(request:PermissionRequest) = request.deny()
            override fun onProgressChanged(view:WebView,value:Int) {
                if (finished) return
                progress.progress=value
                progress.visibility=if(value>=100)View.INVISIBLE else View.VISIBLE
            }
        }
        browser.webViewClient=object: WebViewClient() {
            override fun shouldOverrideUrlLoading(view:WebView,request:WebResourceRequest) =
                !allowed(request.url)

            override fun shouldInterceptRequest(view:WebView,request:WebResourceRequest):WebResourceResponse? {
                if (allowed(request.url)) return null
                return WebResourceResponse("text/plain","utf-8",ByteArrayInputStream(ByteArray(0)))
            }
            override fun onPageStarted(view:WebView,url:String?,icon:android.graphics.Bitmap?) {
                if (finished) return
                hint.visibility=View.GONE
                browser.visibility=View.VISIBLE
            }
            override fun onReceivedError(view:WebView,request:WebResourceRequest,error:WebResourceError) {
                if (finished || !request.isForMainFrame) return
                hint.visibility=View.VISIBLE
                browser.visibility=View.GONE
            }
        }
        dialog.setOnKeyListener { _,key,event ->
            if(key!=KeyEvent.KEYCODE_BACK || !browser.canGoBack()) false else {
                if (event.action==KeyEvent.ACTION_UP) browser.goBack()
                true
            }
        }
        dialog.setOnDismissListener { destroy() }
        dialog.setContentView(page)
        dialog.show()
        window.setLayout(MATCH_PARENT,MATCH_PARENT)
        WindowCompat.getInsetsController(window,page).apply {
            isAppearanceLightStatusBars=true
            isAppearanceLightNavigationBars=true
        }
        browser.loadUrl(HOME)
    }

    fun close() {
        try { if (dialog.isShowing) dialog.dismiss() } finally { destroy() }
    }

    private fun destroy() {
        if (finished) return
        finished=true
        val old=document
        document=null
        try {
            if (old!=null) {
                old.stopLoading()
                old.onPause()
                (old.parent as? android.view.ViewGroup)?.removeView(old)
                old.webChromeClient=null
                old.webViewClient=WebViewClient()
                old.destroy()
            }
        } finally { closed() }
    }
}
