package com.jimi.liquidglass

import android.app.Activity
import android.app.AlertDialog
import android.content.res.ColorStateList
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ColorFilter
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.ArrayAdapter
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.ScrollView
import android.widget.TextView
import kotlin.math.min

/** Presentation snapshot supplied by JIMI, never by the HTML pack or its permission requests. */
internal data class FunctionChromeStyle(
    val background: Int = 0xFFFCFDFE.toInt(), val text: Int = 0xFF111827.toInt(),
    val subtext: Int = 0xFF667085.toInt(), val accent: Int = 0xFF2563EB.toInt(),
    val titleSize: Float = 20f, val radius: Int = 28, val inset: Int = 18,
) {
    companion object {
        fun from(value: Any?): FunctionChromeStyle {
            val data = value as? Map<*, *> ?: return FunctionChromeStyle()
            val fallback = FunctionChromeStyle()
            fun color(key: String, default: Int): Int {
                val raw = data[key] as? String ?: return default
                return if (Regex("#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?").matches(raw)) Color.parseColor(raw) else default
            }
            fun dimension(key: String, default: Int, range: IntRange): Int {
                val raw = (data[key] as? Number)?.toDouble() ?: return default
                return if (raw.isFinite() && raw == raw.toInt().toDouble() && raw.toInt() in range) raw.toInt() else default
            }
            return FunctionChromeStyle(color("bgcolor", fallback.background), color("text", fallback.text),
                color("subtext", fallback.subtext), color("accent", fallback.accent),
                dimension("title_size", 20, 16..24).toFloat(), dimension("radius", 28, 0..48), dimension("inset", 18, 8..40))
        }
    }
}

/** Native counterpart of the main dialog tokens; one shell styles consent and permission management. */
internal class FunctionChrome(private val activity: Activity, private val style: FunctionChromeStyle) {
    private fun dp(value: Int) = (value * activity.resources.displayMetrics.density + .5f).toInt()
    private fun shape(color: Int, radius: Int) = GradientDrawable().apply {
        setColor(color); cornerRadius = dp(radius).toFloat()
    }
    private fun text(value: String, size: Float, color: Int, bold: Boolean = false) = TextView(activity).apply {
        this.text = value; textSize = size; setTextColor(color)
        typeface = if (bold) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
        includeFontPadding = false
    }

    fun dialog(title: String, message: String? = null): AlertDialog.Builder {
        val heading = text(title, style.titleSize, style.text, bold = true).apply { setPadding(dp(24), dp(24), dp(24), dp(12)) }
        return AlertDialog.Builder(activity).setCustomTitle(heading).also { builder ->
            if (message != null) {
                val body = text(message, 14f, style.subtext).apply {
                    setPadding(dp(24), dp(4), dp(24), dp(12)); setLineSpacing(dp(4).toFloat(), 1f)
                }
                builder.setView(object : ScrollView(activity) {
                    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
                        val maxHeight = (resources.displayMetrics.heightPixels * .45f).toInt()
                        super.onMeasure(widthMeasureSpec, MeasureSpec.makeMeasureSpec(
                            min(MeasureSpec.getSize(heightMeasureSpec).takeIf { it > 0 } ?: maxHeight, maxHeight),
                            MeasureSpec.AT_MOST))
                    }
                }.apply { isFillViewport = false; isVerticalScrollBarEnabled = false; addView(body) })
            }
        }
    }

    fun items(rows: List<String>) = object : ArrayAdapter<String>(activity, android.R.layout.simple_list_item_1, rows) {
        override fun getView(position: Int, convertView: View?, parent: ViewGroup): View =
            (super.getView(position, convertView, parent) as TextView).apply {
                setTextColor(style.text); textSize = 15f; gravity = Gravity.CENTER_VERTICAL
                includeFontPadding = false; setPadding(dp(24), dp(12), dp(24), dp(12))
                minHeight = dp(52)
            }
    }

    fun show(dialog: AlertDialog) {
        dialog.show()
        dialog.window?.apply {
            setBackgroundDrawable(shape(style.background, style.radius))
            addFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND)
            attributes = attributes.apply { dimAmount = .45f }
            setLayout(min(dp(560), activity.resources.displayMetrics.widthPixels - dp(style.inset * 2)), WindowManager.LayoutParams.WRAP_CONTENT)
        }
        dialog.listView?.apply { setBackgroundColor(Color.TRANSPARENT); divider = null }
        for (which in listOf(AlertDialog.BUTTON_NEGATIVE, AlertDialog.BUTTON_NEUTRAL, AlertDialog.BUTTON_POSITIVE)) {
            dialog.getButton(which)?.apply {
                isAllCaps = false; textSize = 14f; includeFontPadding = false
                gravity = Gravity.CENTER; setTextColor(style.accent)
                minWidth = 0; minimumWidth = 0; minHeight = dp(48); minimumHeight = dp(48)
                setPadding(dp(16), 0, dp(16), 0)
                background = RippleDrawable(ColorStateList.valueOf((style.accent and 0x00FFFFFF) or 0x18000000),
                    null, shape(Color.WHITE, 24))
            }
        }
    }

    fun orb(symbol: FunctionSymbol, description: String, action: () -> Unit) = ImageButton(activity).apply {
        contentDescription = description
        setImageDrawable(FunctionSymbolDrawable(symbol, style.text, dp(24)))
        scaleType = ImageView.ScaleType.CENTER
        minimumWidth = 0; minimumHeight = 0
        setPadding(0, 0, 0, 0)
        val circle = GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            setColor((style.background and 0x00FFFFFF) or 0xEA000000.toInt())
        }
        background = RippleDrawable(ColorStateList.valueOf((style.accent and 0x00FFFFFF) or 0x20000000), circle, null)
        setOnClickListener { action() }
    }
}

internal enum class FunctionSymbol { BACK, SHARE, MORE }

/** All three icons use the same centred 24dp viewport, independent of font baselines/Android themes. */
internal class FunctionSymbolDrawable(private val symbol: FunctionSymbol, color: Int, private val size: Int) : Drawable() {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        this.color = color; strokeWidth = 2f; strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND
    }
    override fun getIntrinsicWidth() = size
    override fun getIntrinsicHeight() = size
    override fun draw(canvas: Canvas) {
        val checkpoint = canvas.save()
        val side = min(bounds.width(), bounds.height()).toFloat()
        canvas.translate(bounds.exactCenterX() - side / 2, bounds.exactCenterY() - side / 2)
        canvas.scale(side / 24, side / 24)
        paint.style = Paint.Style.STROKE
        when (symbol) {
            FunctionSymbol.BACK -> canvas.drawPath(Path().apply {
                moveTo(19f, 12f); lineTo(5f, 12f); moveTo(12f, 5f); lineTo(5f, 12f); lineTo(12f, 19f)
            }, paint)
            FunctionSymbol.SHARE -> {
                canvas.drawLine(7f, 11f, 17f, 6f, paint); canvas.drawLine(7f, 13f, 17f, 18f, paint)
                paint.style = Paint.Style.FILL
                for ((x, y) in listOf(6f to 12f, 18f to 5f, 18f to 19f)) canvas.drawCircle(x, y, 2.6f, paint)
            }
            FunctionSymbol.MORE -> {
                paint.style = Paint.Style.FILL
                for (x in listOf(5f, 12f, 19f)) canvas.drawCircle(x, 12f, 1.6f, paint)
            }
        }
        canvas.restoreToCount(checkpoint)
    }
    override fun setAlpha(alpha: Int) { paint.alpha = alpha; invalidateSelf() }
    override fun setColorFilter(colorFilter: ColorFilter?) { paint.colorFilter = colorFilter; invalidateSelf() }
    @Deprecated("Android compatibility") override fun getOpacity() = PixelFormat.TRANSLUCENT
}
