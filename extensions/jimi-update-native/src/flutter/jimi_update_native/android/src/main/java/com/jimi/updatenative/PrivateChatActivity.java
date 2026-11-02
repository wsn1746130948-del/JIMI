package com.jimi.updatenative;

import android.app.Activity;
import android.content.Context;
import android.content.Intent;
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
import android.widget.BaseAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.UUID;

/** Foreground-only secure surface. The intent contains no account, keys, or chat data. */
public final class PrivateChatActivity extends Activity {
    public enum Phase { INVITED, WAITING, VERIFY, CONFIRMED_WAIT, ACTIVE, CLOSED }
    public interface Listener {
        void onState(Phase phase, String codeOrReason);
        void onText(boolean mine, String text);
    }
    public interface Session {
        String myNickname();
        String myAccount();
        String peerName();
        /** Subscribe on the main thread and emit the current phase. Null detaches. */
        void observe(Listener listener);
        void accept();
        void confirm();
        void send(String text);
        void leave();
    }

    private static final String EXTRA_TICKET = "session_ticket";
    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static Session pending;
    private static String pendingTicket, activeTicket;
    private static final int PAPER = 0xfff4f7fa, INK = 0xff183441, ACCENT = 0xff205f80;

    /** Must be called on main. Only a live process can consume the one-use ticket. */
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

    private String ticket;
    private Session session;
    private FrameLayout frame;
    private LinearLayout body;
    private ListView messages;
    private EditText draft;
    private Transcript transcript;
    private Phase phase;
    private boolean invited, accepted;
    private String displayedCode, confirmedCode;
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
        header.addView(button("离开", false, this::end), wrap());
        column.addView(header);
        column.addView(text(session.peerName(), 16, false));
        body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        column.addView(body, new LinearLayout.LayoutParams(-1, 0, 1));
        frame.addView(new Watermark(this, session.myNickname(), session.myAccount()), fill());
        setContentView(frame);
        transcript = new Transcript();
        session.observe(new Listener() {
            @Override public void onState(Phase next, String value) {
                if (ended || next == null) return;
                if (next == Phase.CLOSED) showClosed(value);
                else render(next, value);
            }
            @Override public void onText(boolean mine, String value) {
                if (ended || phase != Phase.ACTIVE || value == null || value.isEmpty()) return;
                transcript.append(mine, value);
                messages.setSelection(transcript.getCount() - 1);
            }
        });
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
        phase = next;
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
            LinearLayout compose = new LinearLayout(this);
            compose.setGravity(Gravity.CENTER_VERTICAL);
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
            compose.addView(button("发送", true, () -> {
                if (ended || phase != Phase.ACTIVE) return;
                String message = draft.getText().toString();
                if (!message.trim().isEmpty()) {
                    draft.getText().clear();
                    session.send(message);
                }
            }), wrap());
            body.addView(compose);
            return;
        }
        body.setGravity(Gravity.CENTER);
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

    private TextView text(String value, int sp, boolean bold) {
        TextView t = new TextView(this);
        t.setText(value);
        t.setTextSize(sp);
        t.setTextColor(INK);
        if (bold) t.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        t.setSaveEnabled(false);
        t.setTextIsSelectable(false);
        return t;
    }

    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }
    private GradientDrawable shape(int color, int radius) {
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

    private static final class Line {
        final boolean mine;
        final String text;
        Line(boolean mine, String text) { this.mine = mine; this.text = text; }
    }
    private final class Transcript extends BaseAdapter {
        // Bound foreground RAM even if a peer floods a long-running session.
        private static final int MAX_LINES = 2000;
        private final ArrayList<Line> lines = new ArrayList<>();
        void append(boolean mine, String text) {
            if (lines.size() == MAX_LINES) lines.remove(0);
            lines.add(new Line(mine, text));
            notifyDataSetChanged();
        }
        @Override public int getCount() { return lines.size(); }
        @Override public Line getItem(int index) { return lines.get(index); }
        @Override public long getItemId(int index) { return index; }
        @Override public View getView(int index, View recycled, ViewGroup parent) {
            FrameLayout row = recycled instanceof FrameLayout ? (FrameLayout) recycled : new FrameLayout(parent.getContext());
            Line line = getItem(index);
            TextView bubble;
            if (row.getChildCount() == 0) {
                bubble = text("", 16, false);
                bubble.setPadding(dp(13), dp(8), dp(13), dp(8));
                row.addView(bubble);
            } else bubble = (TextView) row.getChildAt(0);
            bubble.setText(line.text);
            bubble.setBackground(shape(line.mine ? 0xffcce9eb : 0xffffffff, 17));
            FrameLayout.LayoutParams p = new FrameLayout.LayoutParams(-2, -2, line.mine ? Gravity.END : Gravity.START);
            p.setMargins(dp(line.mine ? 32 : 3), dp(3), dp(line.mine ? 3 : 32), dp(3));
            bubble.setLayoutParams(p);
            return row;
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

    private void discard() {
        if (ended) return;
        ended = true;
        displayedCode = null;
        confirmedCode = null;
        if (draft != null) draft.getText().clear();
        if (messages != null) {
            for (int i = 0; i < messages.getChildCount(); i++) {
                View row = messages.getChildAt(i);
                if (row instanceof FrameLayout bubble && bubble.getChildAt(0) instanceof TextView text)
                    text.setText("");
            }
            messages.setAdapter(null);
        }
        if (transcript != null) transcript.lines.clear();
        if (frame != null) frame.removeAllViews();
        draft = null;
        messages = null;
        transcript = null;
        body = null;
        frame = null;
        Session old = session;
        session = null;
        if (old != null) {
            old.observe(null);
            old.leave();
        }
        synchronized (PrivateChatActivity.class) {
            if (ticket != null && ticket.equals(activeTicket)) activeTicket = null;
        }
    }
    private void showClosed(String reason) {
        discard();
        if (isFinishing() || isDestroyed()) return;
        TextView status = text(reason == null || reason.trim().isEmpty() ? "密聊已结束" : reason, 17, true);
        status.setPadding(dp(18), 0, dp(18), 0);
        status.setGravity(Gravity.CENTER);
        status.setBackgroundColor(PAPER);
        setContentView(status);
        status.postDelayed(this::finish, 1600);
    }
    private void end() {
        discard();
        if (!isFinishing()) finish();
    }
    @Override public void onBackPressed() { end(); }
    @Override protected void onStop() { end(); super.onStop(); }
    @Override protected void onDestroy() { end(); super.onDestroy(); }
    @Override protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        out.clear(); // Do not recreate a chat or its contents from an Android Bundle.
    }
}
