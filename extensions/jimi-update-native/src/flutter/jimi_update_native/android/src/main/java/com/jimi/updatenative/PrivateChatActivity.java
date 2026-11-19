// 维护说明（职责与约束）
// 临时密聊的原生安全窗口，显示文本／照片、水印并控制录入和退出。
// FLAG_SECURE 是系统截屏限制；会话生命周期与普通聊天缓存隔离，退出需撤销任务并清理内存引用。
// 异步图片解码和网络回调必须匹配当前会话，不能把已关闭会话的内容重新加入视图。

package com.jimi.updatenative;

import android.app.Activity;
import android.animation.ValueAnimator;
import android.content.Context;
import android.content.Intent;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Rect;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputFilter;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.view.WindowInsets;
import android.view.inputmethod.EditorInfo;
import android.view.animation.DecelerateInterpolator;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.ProgressBar;
import android.widget.TextView;

import java.nio.ByteBuffer;
import java.nio.CharBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.UUID;

/** Foreground-only secure surface. The intent contains no account, keys, or chat data. */
public final class PrivateChatActivity extends Activity {
    public enum Phase { INVITED, WAITING, VERIFY, CONFIRMED_WAIT, ACTIVE, CLOSED }
    public interface Listener {
        void onState(Phase phase, String codeOrReason);
        /** These callbacks take ownership, including when the screen is closing. */
        void onText(boolean mine, byte[] utf8);
        void onPhoto(boolean mine, byte[] jpeg);
    }
    public interface Session {
        String myNickname();
        String myAccount();
        String peerName();
        /** Subscribe on the main thread and emit the current phase. Null detaches. */
        void observe(Listener listener);
        void accept();
        void confirm();
        boolean supportsPhotos();
        boolean sendText(byte[] utf8);
        boolean sendPhoto(byte[] jpeg);
        void leave();
    }

    private static final String EXTRA_TICKET = "session_ticket";
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static Session pending;
    private static String pendingTicket, activeTicket;
    private static final int PAPER = 0xfff4f7fa, INK = 0xff183441, ACCENT = 0xff205f80;

    /** Must be called on main. Only a live process can consume the one-use ticket. */
    // 审阅说明：仅通过进程内一次性 ticket 交付会话对象，Intent 不携带聊天历史或密钥。
    public static boolean open(Activity host, Session session) {
        if (Looper.myLooper() != Looper.getMainLooper() || host == null || session == null
                || host.isFinishing() || host.isDestroyed()) return false;
        final String ticket = UUID.randomUUID().toString();
        synchronized (PrivateChatActivity.class) {
            if (isOpeningOrVisible()) return false;
            pending = session;
            pendingTicket = ticket;
        }
        try {
            host.startActivity(new Intent(host, PrivateChatActivity.class).putExtra(EXTRA_TICKET, ticket));
            // A vendor ROM may silently block an Activity launch. Bound the handoff lifetime.
            MAIN.postDelayed(() -> expire(ticket), 15_000);
            return true;
        } catch (RuntimeException ignored) {
            expire(ticket);
            return false;
        }
    }

    private static void expire(String ticket) {
        Session abandoned;
        synchronized (PrivateChatActivity.class) {
            if (!ticket.equals(pendingTicket)) return;
            abandoned = pending;
            pending = null;
            pendingTicket = null;
        }
        if (abandoned != null) abandoned.leave();
    }

    public static synchronized boolean isOpeningOrVisible() {
        return pending != null || activeTicket != null;
    }

    // A room may end before Android consumes its launch ticket. Do not let that
    // abandoned handoff block the next invite or clear a newer room's ticket.
    static synchronized void cancelPending(Session session) {
        if (pending != session) return;
        pending = null;
        pendingTicket = null;
    }

    private String ticket;
    private Session session;
    private FrameLayout frame;
    private LinearLayout body;
    private ListView messages;
    private EditText draft;
    private PrivateChatTranscript transcript;
    private PrivateChatPhotoPicker picker;
    private PrivateChatTranscript.Line previewLine;
    private ImageView preview;
    private TextView feedback;
    private Phase phase;
    private boolean invited, accepted;
    private String displayedCode, confirmedCode;
    private String renderedDetail;
    private boolean ended;

    @Override protected void onCreate(Bundle savedInstanceState) {
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        if (Build.VERSION.SDK_INT >= 33) setRecentsScreenshotEnabled(false);
        super.onCreate(savedInstanceState);
        String presented = getIntent().getStringExtra(EXTRA_TICKET);
        getIntent().removeExtra(EXTRA_TICKET);
        synchronized (PrivateChatActivity.class) {
            if (presented == null || !presented.equals(pendingTicket) || pending == null) {
                finish();
                return;
            }
            ticket = presented;
            activeTicket = ticket;
            session = pending;
            pending = null;
            pendingTicket = null;
        }
        frame = new FrameLayout(this);
        frame.setBackgroundColor(PAPER);
        frame.setSaveEnabled(false);
        frame.setSaveFromParentEnabled(false);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            frame.setOnApplyWindowInsetsListener((v, insets) -> {
                android.graphics.Insets space = insets.getInsets(WindowInsets.Type.systemBars() |
                        WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                v.setPadding(space.left, space.top, space.right, space.bottom);
                return insets;
            });
        }
        if (Build.VERSION.SDK_INT >= 26) {
            frame.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        }
        if (Build.VERSION.SDK_INT >= 29) {
            frame.setImportantForContentCapture(View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS);
        }
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setPadding(dp(18), dp(12), dp(18), dp(12));
        frame.addView(column, fill());
        LinearLayout header = new LinearLayout(this);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.addView(text("临时加密聊天", 22, true), weightWidth());
        header.addView(button("退出", false, this::end), wrap());
        column.addView(header);
        column.addView(text(session.peerName(), 16, false));
        body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        column.addView(body, new LinearLayout.LayoutParams(-1, 0, 1));
        frame.addView(new Watermark(this, session.myNickname(), session.myAccount()), fill());
        // Draw useful, protected content even if the session observer cannot
        // provide its first state until after this Activity's first frame.
        body.setGravity(Gravity.CENTER);
        addWaitingIndicator();
        TextView opening = text("正在打开密聊", 18, true);
        opening.setGravity(Gravity.CENTER);
        opening.setPadding(0, dp(12), 0, 0);
        body.addView(opening);
        setContentView(frame);
        transcript = new PrivateChatTranscript(this);
        session.observe(new Listener() {
            @Override public void onState(Phase next, String value) {
                if (ended || next == null) return;
                if (next == Phase.CLOSED) showClosed(value);
                else render(next, value);
            }
            @Override public void onText(boolean mine, byte[] value) {
                receive(mine, value, false);
            }
            @Override public void onPhoto(boolean mine, byte[] value) {
                receive(mine, value, true);
            }
        });
    }

    // 审阅说明：状态失效时应擦除传入字节；有效消息交给有总内存预算的 transcript 持有。
    private void receive(boolean mine, byte[] value, boolean photo) {
        if (value == null) return;
        if (ended || phase != Phase.ACTIVE || transcript == null) {
            Arrays.fill(value, (byte) 0);
            return;
        }
        if (photo) transcript.appendPhoto(mine, value);
        else transcript.appendText(mine, value);
        if (transcript.getCount() > 0) messages.setSelection(transcript.getCount() - 1);
    }

    private void photoSelected(byte[] jpeg) {
        if (!ended && phase == Phase.ACTIVE && session.sendPhoto(jpeg)) {
            receive(true, jpeg, true);
        } else {
            Arrays.fill(jpeg, (byte) 0);
            report("照片暂未发送，请稍后再试。");
        }
    }

    private void report(String message) {
        if (!ended && feedback != null) {
            feedback.setText(message);
            feedback.setVisibility(View.VISIBLE);
        }
    }

    private void sendDraft() {
        if (ended || phase != Phase.ACTIVE || android.text.TextUtils.getTrimmedLength(draft.getText()) == 0) return;
        char[] characters = new char[draft.length()];
        draft.getText().getChars(0, characters.length, characters, 0);
        ByteBuffer encoded = StandardCharsets.UTF_8.encode(CharBuffer.wrap(characters));
        byte[] utf8 = new byte[encoded.remaining()];
        encoded.get(utf8);
        Arrays.fill(characters, '\0');
        if (encoded.hasArray()) Arrays.fill(encoded.array(), (byte) 0);
        if (session.sendText(utf8)) {
            clearDraft();
            receive(true, utf8, false);
        } else {
            Arrays.fill(utf8, (byte) 0);
            report("暂未发送，请稍后再试。");
        }
    }

    private void clearDraft() {
        if (draft == null) return;
        int length = draft.length();
        if (length != 0) draft.getText().replace(0, length, CharBuffer.wrap(new char[length]));
        draft.getText().clear();
    }

    void preview(PrivateChatTranscript.Line line) {
        if (ended || line.bitmap == null || line.wiped || frame == null) return;
        dismissPreview(previewLine);
        previewLine = line;
        preview = new ImageView(this);
        preview.setSaveEnabled(false);
        preview.setContentDescription("关闭密聊照片");
        preview.setBackgroundColor(PAPER);
        preview.setScaleType(ImageView.ScaleType.FIT_CENTER);
        preview.setImageBitmap(line.bitmap);
        preview.setOnClickListener(v -> dismissPreview(line));
        // Keep the viewer in the same FLAG_SECURE surface, below the watermark.
        frame.addView(preview, frame.getChildCount() - 1, fill());
    }

    void dismissPreview(PrivateChatTranscript.Line line) {
        if (preview == null || line != previewLine) return;
        preview.setImageDrawable(null);
        preview.setOnClickListener(null);
        frame.removeView(preview);
        preview = null;
        previewLine = null;
    }

    private void render(Phase next, String value) {
        if (phase == Phase.ACTIVE && next == Phase.ACTIVE) return;
        if (phase == Phase.ACTIVE && next != Phase.ACTIVE) {
            end();
            return;
        }
        if (next == Phase.INVITED) invited = true;
        if (next == Phase.VERIFY || next == Phase.CONFIRMED_WAIT) {
            if ((invited && !accepted) || value == null || !value.matches("[0-9A-F]{4}(-[0-9A-F]{4}){2}")
                    || (displayedCode != null && !displayedCode.equals(value))
                    || (next == Phase.CONFIRMED_WAIT && !value.equals(confirmedCode))) {
                showClosed("密聊安全码无法核对，会话已结束");
                return;
            }
            displayedCode = value;
        }
        if (next == Phase.ACTIVE && (confirmedCode == null || !confirmedCode.equals(displayedCode))) {
            showClosed("安全码尚未核对，密聊已结束");
            return;
        }
        String detail = value == null ? "" : value;
        // Validate the security state above before suppressing identical
        // notifications. Polling must not rebuild or replay the same card.
        if (phase == next && detail.equals(renderedDetail)) return;
        phase = next;
        renderedDetail = detail;
        body.animate().cancel();
        body.removeAllViews();
        if (next == Phase.ACTIVE) {
            body.setGravity(Gravity.NO_GRAVITY);
            messages = new ListView(this);
            messages.setSaveEnabled(false);
            messages.setDivider(null);
            messages.setVerticalScrollBarEnabled(false);
            messages.setStackFromBottom(true);
            messages.setAdapter(transcript);
            body.addView(messages, new LinearLayout.LayoutParams(-1, 0, 1));
            feedback = text("", 13, false);
            feedback.setVisibility(View.GONE);
            body.addView(feedback);
            LinearLayout compose = new LinearLayout(this);
            compose.setGravity(Gravity.CENTER_VERTICAL);
            compose.addView(button("照片", false, () -> {
                if (!session.supportsPhotos()) {
                    report("对方需要更新 JIMI 才能接收密聊照片。");
                    return;
                }
                if (picker == null) picker = new PrivateChatPhotoPicker(this, this::photoSelected, this::report);
                picker.open();
            }), wrap());
            draft = new PrivateInput(this);
            draft.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE |
                    InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
            int options = EditorInfo.IME_FLAG_NO_EXTRACT_UI | EditorInfo.IME_FLAG_NO_FULLSCREEN;
            if (Build.VERSION.SDK_INT >= 26) options |= EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING;
            draft.setImeOptions(options);
            draft.setSaveEnabled(false);
            draft.setMaxLines(4);
            draft.setFilters(new InputFilter[]{new InputFilter.LengthFilter(2000)});
            draft.setTextColor(INK);
            draft.setHint("输入密聊消息");
            draft.setBackground(shape(0xffffffff, 20));
            draft.setPadding(dp(14), dp(9), dp(10), dp(9));
            compose.addView(draft, weightWidth());
            compose.addView(button("发送", true, this::sendDraft), wrap());
            body.addView(compose);
            animateContent();
            return;
        }
        body.setGravity(Gravity.CENTER);
        if (next == Phase.WAITING || next == Phase.CONFIRMED_WAIT) addWaitingIndicator();
        TextView title = text(next == Phase.INVITED ? "收到密聊邀请" :
                next == Phase.WAITING ? "等待对方回应" : "核对安全码", 23, true);
        title.setGravity(Gravity.CENTER);
        body.addView(title);
        String note = next == Phase.INVITED ? "同意后，请和好友本人核对安全码。离开页面会结束本次密聊。" :
                next == Phase.WAITING ? "好友同意后，你们将看到同一组安全码。" :
                next == Phase.CONFIRMED_WAIT ? "你已确认。正在等待好友核对安全码。" :
                "请当面或通过另一次可信语音通话，逐组核对两台手机的安全码。不同就离开。";
        TextView info = text(note, 15, false);
        info.setGravity(Gravity.CENTER);
        info.setPadding(dp(12), dp(12), dp(12), dp(16));
        body.addView(info);
        // This is a protocol step, not a time estimate or a download percent.
        // The composer appears only after the existing mutual-confirmation gate.
        TextView step = text("连接步骤 " +
                (next == Phase.VERIFY || next == Phase.CONFIRMED_WAIT ? "2 / 3" : "1 / 3"), 12, false);
        step.setGravity(Gravity.CENTER);
        step.setTextColor(0xff647882);
        step.setPadding(0, 0, 0, dp(16));
        body.addView(step);
        if (next == Phase.VERIFY || next == Phase.CONFIRMED_WAIT) {
            TextView code = text(value, 23, true);
            code.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
            code.setGravity(Gravity.CENTER);
            body.addView(code);
        }
        if (next == Phase.INVITED) {
            body.addView(button("同意邀请", true, () -> {
                accepted = true;
                session.accept();
            }));
            body.addView(button("拒绝", false, this::end));
        } else if (next == Phase.VERIFY) {
            body.addView(button("已和好友核对，安全码相同", true, () -> {
                confirmedCode = displayedCode;
                session.confirm();
            }));
        }
        animateContent();
    }

    private void addWaitingIndicator() {
        ProgressBar spinner = new ProgressBar(this);
        spinner.setSaveEnabled(false);
        spinner.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        spinner.setIndeterminateTintList(ColorStateList.valueOf(ACCENT));
        LinearLayout.LayoutParams position = new LinearLayout.LayoutParams(dp(26), dp(26));
        position.gravity = Gravity.CENTER_HORIZONTAL;
        position.bottomMargin = dp(12);
        body.addView(spinner, position);
    }

    private void animateContent() {
        if (body == null) return;
        body.setAlpha(1f);
        body.setTranslationY(0f);
        if (Build.VERSION.SDK_INT >= 26 && !ValueAnimator.areAnimatorsEnabled()) return;
        body.setAlpha(.65f);
        body.setTranslationY(dp(6));
        // No completion callback or minimum dwell: a ready state can replace
        // this immediately, and cancel() cannot retain the secure conversation.
        body.animate().alpha(1f).translationY(0f).setDuration(160)
                .setInterpolator(new DecelerateInterpolator()).start();
    }

    private Button button(String label, boolean primary, Runnable action) {
        Button b = new Button(this);
        b.setAllCaps(false);
        b.setText(label);
        b.setTextColor(primary ? 0xffffffff : INK);
        b.setBackground(shape(primary ? ACCENT : 0xffe5edf1, 22));
        b.setOnClickListener(v -> { if (!ended) action.run(); });
        return b;
    }

    TextView text(String value, int sp, boolean bold) {
        TextView t = new TextView(this);
        t.setText(value);
        t.setTextSize(sp);
        t.setTextColor(INK);
        if (bold) t.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        t.setSaveEnabled(false);
        t.setTextIsSelectable(false);
        return t;
    }

    int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }
    GradientDrawable shape(int color, int radius) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(radius));
        return d;
    }
    private static FrameLayout.LayoutParams fill() { return new FrameLayout.LayoutParams(-1, -1); }
    private static LinearLayout.LayoutParams wrap() { return new LinearLayout.LayoutParams(-2, -2); }
    private static LinearLayout.LayoutParams weightWidth() { return new LinearLayout.LayoutParams(0, -2, 1); }

    private static final class PrivateInput extends EditText {
        PrivateInput(Context context) { super(context); }
        @Override public boolean onTextContextMenuItem(int id) {
            if (id == android.R.id.copy || id == android.R.id.cut || id == android.R.id.shareText) return false;
            return super.onTextContextMenuItem(id);
        }
    }

    /** Drawn above every bubble, scroll-independent. A plain View never consumes touches. */
    static final class Watermark extends View {
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Rect clip = new Rect();
        private final String name, account;
        Watermark(Context context, String name, String account) {
            super(context);
            this.name = name == null ? "" : name.replace('\n', ' ');
            this.account = account == null ? "" : account.replace('\n', ' ');
            setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
            setSaveEnabled(false);
            paint.setColor(0x22304b59);
            paint.setTextSize(12 * getResources().getDisplayMetrics().scaledDensity);
        }
        @Override protected void onDraw(Canvas canvas) {
            int width = getWidth(), height = getHeight();
            float d = getResources().getDisplayMetrics().density;
            int save = canvas.save();
            canvas.rotate(-26, width / 2f, height / 2f);
            canvas.getClipBounds(clip);
            float pitch = Math.max(154 * d, Math.min(width * .8f, Math.max(paint.measureText(name), paint.measureText(account))) + 32 * d);
            for (float y = clip.top - 93 * d; y < clip.bottom + 93 * d; y += 93 * d) {
                for (float x = clip.left - pitch; x < clip.right; x += pitch) {
                    canvas.drawText(name, x, y, paint);
                    canvas.drawText(account, x, y + paint.getTextSize() * 1.25f, paint);
                }
            }
            canvas.restoreToCount(save);
        }
    }

    // 审阅说明：先置 ended 防止重入，再释放选图器、预览、草稿、消息及会话监听。
    private void discard() {
        if (ended) return;
        ended = true;
        if (body != null) body.animate().cancel();
        displayedCode = null;
        confirmedCode = null;
        renderedDetail = null;
        if (picker != null) { picker.close(); picker = null; }
        dismissPreview(previewLine);
        clearDraft();
        if (transcript != null) transcript.close();
        if (messages != null) messages.setAdapter(null);
        if (frame != null) frame.removeAllViews();
        draft = null;
        messages = null;
        transcript = null;
        body = null;
        frame = null;
        feedback = null;
        phase = null;
        Session old = session;
        session = null;
        synchronized (PrivateChatActivity.class) {
            if (ticket != null && ticket.equals(activeTicket)) activeTicket = null;
        }
        if (old != null) {
            old.observe(null);
            old.leave();
        }
    }
    private void showClosed(String reason) {
        discard();
        if (isFinishing() || isDestroyed()) return;
        android.widget.Toast.makeText(getApplicationContext(),
                reason == null || reason.trim().isEmpty() ? "密聊已结束" : reason,
                android.widget.Toast.LENGTH_SHORT).show();
        finish();
    }
    private void end() {
        discard();
        if (!isFinishing()) finish();
    }
    @Override public void onBackPressed() {
        if (preview != null) dismissPreview(previewLine);
        else end();
    }
    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        if (!ended && picker != null) picker.onRequestPermissionsResult(code);
    }
    @Override protected void onStop() { end(); super.onStop(); }
    @Override protected void onDestroy() { end(); super.onDestroy(); }
    // 审阅说明：禁止 Android Bundle 恢复临时会话内容；离开后需要重新邀请并核对安全码。
    @Override protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        out.clear(); // Do not recreate a chat or its contents from an Android Bundle.
    }
}
