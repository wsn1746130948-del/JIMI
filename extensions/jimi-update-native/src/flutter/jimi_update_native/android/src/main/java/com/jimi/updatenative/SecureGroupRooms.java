package com.jimi.updatenative;

import static com.jimi.updatenative.SecureGroupConversation.*;

import android.app.Activity;
import android.content.*;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.widget.*;

import org.json.*;

import java.security.MessageDigest;
import java.util.*;
import java.util.concurrent.*;

/** One in-window Android view: room navigation never leaves the continuously monitored Activity. */
final class SecureGroupRooms extends LinearLayout {
    static void purge(Context context, String scope, String gid) throws Exception {
        SecureGroupArchive.purge(context, scope, gid);
        SecureGroupFiles.purge(context, scope, gid);
    }

    static void eraseLogin(Context context, String scope) throws Exception {
        SecureGroupFiles.forget(scope);
        SecureGroupArchive.erase(context, scope);
    }

    static boolean reconcile(Context context, String scope, Set<String> active) throws Exception {
        boolean changed = false;
        for (String id : SecureGroupArchive.groupIds(context, scope, false)) {
            if (!active.contains(id)) {
                purge(context, scope, id);
                changed = true;
            }
        }
        return changed;
    }

    private static String purgeHash(String key, String gid) throws Exception {
        byte[] digest =
                MessageDigest.getInstance("SHA-256")
                        .digest(bytes("JIMI vault purge v1\0" + key + "\0" + gid));
        StringBuilder hex = new StringBuilder(64);
        for (byte b : digest) hex.append(String.format(Locale.ROOT, "%02x", b & 255));
        return hex.toString();
    }

    static boolean reconcileHashes(Context context, String scope, String key, Set<String> hashes)
            throws Exception {
        boolean changed = false;
        for (String id : SecureGroupArchive.groupIds(context, scope, false)) {
            if (!hashes.contains(purgeHash(key, id))) {
                purge(context, scope, id);
                changed = true;
            }
        }
        return changed;
    }

    static boolean purgeNotice(Context context, String scope, String key, String hash)
            throws Exception {
        for (String id : SecureGroupArchive.groupIds(context, scope, true)) {
            if (hash.equals(purgeHash(key, id))) {
                purge(context, scope, id);
                return true;
            }
        }
        return false;
    }

    static View open(Activity activity, SecureGroupWire wire) {
        return new SecureGroupRooms(activity, wire);
    }

    private final Activity host;
    private final SecureGroupWire wire;
    private final SecureGroupAppearance colors;
    private final SecureGroupIcons icons;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final LinearLayout panel;
    private final TextView status;
    private volatile boolean closed;
    private JSONObject uploaded;
    private String uploadGroup;
    private String pendingText = "", pendingEvent = "";
    // These two handles only run on the serial worker, never in a camera callback.
    private SecureGroupArchive archive;
    private SecureGroupConversation current;
    private boolean busy;
    private String chat = "";
    private LinearLayout history;
    // Attachment downloads use this view's identity to detect navigation, even back to the same group.
    private volatile ScrollView historyScroll;
    private boolean historyInitialized;
    private EditText draft;
    private int showCount;

    private SecureGroupRooms(Activity activity, SecureGroupWire wire) {
        super(activity);
        host = activity;
        this.wire = wire;
        colors = SecureGroupAppearance.forWindow(activity);
        icons = new SecureGroupIcons(activity);
        setOrientation(VERTICAL);
        setPadding(dp(10), dp(8), dp(10), dp(10));
        setBackgroundColor(colors.bg);
        setSaveEnabled(false);
        setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        panel = new LinearLayout(host);
        panel.setOrientation(VERTICAL);
        addView(panel, new LayoutParams(-1, 0, 1));
        status = label("", 14);
        status.setTextColor(colors.subtext);
        status.setVisibility(GONE);
        addView(status);
    }

    @Override
    protected void onAttachedToWindow() {
        super.onAttachedToWindow();
        if (!closed) list();
    }

    @Override
    protected void onDetachedFromWindow() {
        closed = true;
        uploaded = null;
        main.removeCallbacksAndMessages(null);
        // Drain on the same serial worker to avoid a late get/put touching a closed archive.
        worker.execute(
                () -> {
                    closeRoom();
                    if (archive != null) archive.close();
                });
        worker.shutdown();
        panel.removeAllViews();
        super.onDetachedFromWindow();
    }

    private void closeRoom() {
        if (current != null) current.archive.close();
        current = null;
    }

    private int dp(int n) {
        return Math.round(n * getResources().getDisplayMetrics().density);
    }

    private TextView label(String value, int size) {
        TextView t = new TextView(host);
        t.setTextSize(size);
        t.setTextColor(colors.text);
        t.setPadding(dp(10), dp(6), dp(10), dp(6));
        t.setText(value);
        t.setSaveEnabled(false);
        return t;
    }

    private void setStatus(String message) {
        status.setText(message);
        status.setVisibility(message.isEmpty() ? GONE : VISIBLE);
    }

    private GradientDrawable surface(int fill, int radius, boolean outlined) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(fill);
        shape.setCornerRadius(dp(radius));
        if (outlined) shape.setStroke(dp(1), colors.border);
        return shape;
    }

    private RippleDrawable touchSurface(int fill, int radius, boolean outlined) {
        return new RippleDrawable(android.content.res.ColorStateList.valueOf(colors.pressed),
                surface(fill, radius, outlined), surface(Color.WHITE, radius, false));
    }

    private EditText inputField(String hint) {
        EditText text = new EditText(host);
        text.setTextColor(colors.text);
        text.setHintTextColor(colors.subtext);
        text.setTextSize(16);
        text.setHint(hint);
        text.setSaveEnabled(false);
        text.setSingleLine();
        text.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        text.setImeOptions(
                EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING | EditorInfo.IME_ACTION_DONE);
        return text;
    }

    private EditText entry(LinearLayout target, String hint) {
        EditText text = inputField(hint);
        text.setBackground(surface(colors.input, 18, true));
        text.setPadding(dp(14), dp(10), dp(14), dp(10));
        text.setMinHeight(dp(50));
        LayoutParams position = new LayoutParams(-1, -2);
        position.setMargins(dp(4), dp(8), dp(4), dp(6));
        target.addView(text, position);
        return text;
    }

    private void button(LinearLayout target, String text, Runnable click) {
        Button b = action(text, click);
        b.setMinHeight(dp(48));
        b.setPadding(dp(14), dp(8), dp(14), dp(8));
        b.setBackground(touchSurface(colors.card, 18, true));
        LayoutParams position = new LayoutParams(-1, -2);
        position.setMargins(dp(4), dp(5), dp(4), dp(3));
        target.addView(b, position);
    }

    private Button action(String text, Runnable click) {
        Button b = new Button(host);
        b.setAllCaps(false);
        b.setSaveEnabled(false);
        b.setStateListAnimator(null);
        b.setMinWidth(0);
        b.setMinimumWidth(0);
        b.setMinHeight(0);
        b.setMinimumHeight(0);
        b.setTextColor(colors.text);
        b.setText(text);
        b.setOnClickListener(
                v -> {
                    if (!busy && !closed && wire.valid()) click.run();
                });
        return b;
    }

    private Button iconButton(String icon, String description, String fallback,
                              int fill, int ink, boolean outlined, Runnable click) {
        Button b = action(description, click);
        b.setTextColor(ink);
        b.setTextSize(24);
        b.setGravity(Gravity.CENTER);
        b.setPadding(0, 0, 0, 0);
        b.setBackground(touchSurface(fill, 27, outlined));
        if (!icons.apply(b, icon, fallback)) b.setTextSize(12);
        b.setContentDescription(description);
        return b;
    }

    private void headerAction(LinearLayout bar, String icon, String label, String fallback, Runnable click) {
        Button b = iconButton(icon, label, fallback, colors.card, colors.text, true, click);
        LayoutParams position = new LayoutParams(dp(52), dp(54));
        position.setMarginStart(dp(8));
        bar.addView(b, position);
    }

    private LinearLayout page(String title) {
        return page(title, null, false);
    }

    private LinearLayout page(String title, Runnable back, boolean conversation) {
        main.removeCallbacks(poll);
        chat = "";
        history = null;
        historyScroll = null;
        draft = null;
        panel.removeAllViews();
        LinearLayout bar = new LinearLayout(host);
        bar.setTag("secure-group-header");
        bar.setGravity(Gravity.CENTER_VERTICAL);
        if (back != null) {
            Button b = iconButton("back", "返回", "返回", colors.card, colors.text, true, back);
            LayoutParams position = new LayoutParams(dp(52), dp(54));
            position.setMarginEnd(dp(8));
            bar.addView(b, position);
        }
        TextView heading = label(title, conversation ? 18 : 26);
        heading.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        heading.setGravity(Gravity.CENTER_VERTICAL);
        if (conversation) {
            heading.setSingleLine();
            heading.setEllipsize(TextUtils.TruncateAt.END);
            heading.setPaddingRelative(dp(8), dp(6), dp(10), dp(6));
            LinearLayout identity = new LinearLayout(host);
            identity.setGravity(Gravity.CENTER_VERTICAL);
            identity.setPaddingRelative(dp(7), 0, 0, 0);
            identity.setMinimumHeight(dp(54));
            identity.setBackground(surface(colors.card, 27, true));
            identity.addView(groupAvatar(40), new LayoutParams(dp(40), dp(40)));
            identity.addView(heading, new LayoutParams(0, -2, 1));
            bar.addView(identity, new LayoutParams(0, -2, 1));
        } else {
            heading.setMinHeight(dp(54));
            bar.addView(heading, new LayoutParams(0, -2, 1));
        }
        LayoutParams header = new LayoutParams(-1, -2);
        header.bottomMargin = dp(10);
        panel.addView(bar, header);
        setStatus("");
        return bar;
    }

    private LinearLayout scrolling() {
        return scrolling(new ScrollView(host));
    }

    private LinearLayout scrolling(ScrollView scroll) {
        LinearLayout rows = new LinearLayout(host);
        rows.setOrientation(VERTICAL);
        scroll.setVerticalScrollBarEnabled(false);
        scroll.addView(rows);
        panel.addView(scroll, new LayoutParams(-1, 0, 1));
        return rows;
    }

    private interface Task {
        Runnable run() throws Exception;
    }

    private void run(Task task) {
        if (closed || busy || !wire.valid()) return;
        busy = true;
        worker.execute(
                () -> {
                    Runnable done;
                    try {
                        if (closed || !wire.valid()) throw new IllegalStateException();
                        if (archive == null)
                            archive = SecureGroupArchive.open(host, wire.archiveScope());
                        done = task.run();
                    } catch (Exception e) {
                        if (current != null) {
                            // A rejected frame or failed disk write may have mutated transient MLS
                            // state.
                            // Always restart from the last authenticated persisted snapshot.
                            String id = current.gid;
                            closeRoom();
                            try {
                                if (!closed && wire.valid())
                                    current = SecureGroupConversation.load(archive, wire, id);
                            } catch (Exception ignored) {
                            }
                        }
                        String msg = "操作未完成，请返回重试";
                        if (e instanceof SecureGroupWire.Failure) {
                            String reason = ((SecureGroupWire.Failure) e).reason;
                            if (reason.equals("VAULT_REKEY_REQUIRED")) msg = "请先在成员管理中移除已注销的设备";
                            else if (reason.equals("VAULT_CONFLICT")) msg = "群状态已更新，请刷新后重试";
                        }
                        String display = msg;
                        done =
                                () -> {
                                    setStatus(display);
                                    if (panel.getChildCount() == 1)
                                        button(panel, "返回群列表", this::list);
                                };
                    }
                    Runnable render = done;
                    main.post(
                            () -> {
                                busy = false;
                                if (closed || !wire.valid()) return;
                                render.run();
                                if (!chat.isEmpty()) {
                                    main.removeCallbacks(poll);
                                    main.postDelayed(poll, 3500);
                                }
                            });
                });
    }

    private final Runnable poll =
            () -> {
                if (!closed && !chat.isEmpty() && !busy) refreshMessages(false);
            };

    private void list() {
        LinearLayout bar = page("加密群", host::finish, false);
        headerAction(bar, "join", "申请加入", "加入", () -> applyPage(""));
        headerAction(bar, "add", "创建加密群", "创建", this::createPage);
        run(
                () -> {
                    closeRoom();
                    SecureGroupConversation.finishCreate(archive, wire);
                    JSONArray groups = wire.request("list", new JSONObject()).getJSONArray("rooms");
                    JSONArray missing =
                            wire.request("rejoin-list", new JSONObject()).getJSONArray("rooms");
                    List<String[]> rooms = new ArrayList<>();
                    for (int i = 0; i < groups.length(); i++) {
                        String gid = groups.getJSONObject(i).getString("group");
                        try (SecureGroupArchive local = archive.existingChild(gid, false)) {
                            byte[] title = local == null ? null : local.get("label");
                            rooms.add(
                                    new String[] {
                                        gid,
                                        local == null ? "待确认的加密群"
                                                : (title == null ? "加密群" : string(title)),
                                        local == null ? "待设备确认" : gid.substring(0, 6)
                                    });
                        }
                    }
                    return () -> {
                        LinearLayout items = scrolling();
                        if (rooms.isEmpty() && missing.length() == 0) {
                            TextView empty = label("还没有加密群", 15);
                            empty.setTextColor(colors.subtext);
                            empty.setGravity(Gravity.CENTER);
                            empty.setPadding(dp(12), dp(30), dp(12), dp(18));
                            items.addView(empty);
                        }
                        for (String[] item : rooms)
                            groupRow(items, item[1], item[2], () -> openRoom(item[0]));
                        for (int i = 0; i < missing.length(); i++) {
                            String gid = missing.optJSONObject(i).optString("group");
                            groupRow(items, "重新申请加入", gid.substring(0, 6), () -> applyPage(gid));
                        }
                        button(
                                panel,
                                "我的设备指纹",
                                () -> {
                                    try {
                                        setStatus(fingerprint(wire.publicKey()));
                                    } catch (Exception ignored) {
                                    }
                                });
                    };
                });
    }

    private void groupRow(LinearLayout rows, String title, String note, Runnable open) {
        LinearLayout row = new LinearLayout(host);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(dp(12), dp(8), dp(12), dp(8));
        row.setBackground(touchSurface(colors.card, 21, true));
        row.setFocusable(true);
        row.setOnClickListener(v -> {
            if (!busy && !closed && wire.valid()) open.run();
        });
        row.addView(groupAvatar(40), new LayoutParams(dp(40), dp(40)));
        LinearLayout identity = new LinearLayout(host);
        identity.setOrientation(VERTICAL);
        TextView name = label(title, 16);
        name.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        name.setSingleLine();
        name.setEllipsize(TextUtils.TruncateAt.END);
        name.setPadding(dp(10), 0, dp(4), 0);
        identity.addView(name);
        TextView subtitle = label(note, 12);
        subtitle.setTextColor(colors.subtext);
        subtitle.setPadding(dp(10), dp(2), dp(4), 0);
        identity.addView(subtitle);
        row.addView(identity, new LayoutParams(0, -2, 1));
        LayoutParams position = new LayoutParams(-1, -2);
        position.bottomMargin = dp(8);
        rows.addView(row, position);
    }

    private TextView groupAvatar(int size) {
        TextView avatar = label("", size / 2);
        avatar.setGravity(Gravity.CENTER);
        avatar.setPadding(0, 0, 0, 0);
        avatar.setTextColor(colors.accent);
        avatar.setBackground(surface(colors.active, size / 2, false));
        icons.apply(avatar, "group", "群");
        avatar.setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
        return avatar;
    }

    private void applyPage(String gid) {
        page("申请加入加密群");
        EditText input = entry(panel, "群号");
        input.setText(gid);
        button(
                panel,
                "发送入群申请",
                () -> {
                    String group = input.getText().toString().trim();
                    run(
                            () -> {
                                SecureGroupConversation.apply(archive, wire, group);
                                return () -> {
                                    page("申请已发送");
                                    panel.addView(label("请等待现有成员确认。如果所有原设备都已丢失，可以返回列表创建新群。", 16));
                                    button(panel, "返回群列表", this::list);
                                };
                            });
                });
        button(panel, "返回", this::list);
    }

    private void createPage() {
        page("创建加密群");
        EditText title = entry(panel, "群名称");
        button(
                panel,
                "创建",
                () -> {
                    String name = title.getText().toString().trim();
                    if (name.isEmpty() || name.length() > 80) {
                        setStatus("请输入 1 至 80 字的群名");
                        return;
                    }
                    run(
                            () -> {
                                closeRoom();
                                current = SecureGroupConversation.create(archive, wire, name);
                                String gid = current.gid;
                                return () -> showRoom(gid, name);
                            });
                });
        button(panel, "返回", this::list);
    }

    private void openRoom(String gid) {
        run(
                () -> {
                    closeRoom();
                    current = SecureGroupConversation.load(archive, wire, gid);
                    if (current != null) {
                        String title = current.saved.optString("title", "加密群");
                        return () -> showRoom(gid, title);
                    }
                    JSONObject welcome =
                            wire.request("welcome", new JSONObject().put("group", gid));
                    String inviter = welcome.getString("inviter"), pin = fingerprint(inviter);
                    return () -> {
                        page("确认邀请设备");
                        panel.addView(label("请与邀请人核对设备指纹", 16));
                        panel.addView(label(pin, 18));
                        button(
                                panel,
                                "已核对，进入加密群",
                                () ->
                                        run(
                                                () -> {
                                                    current =
                                                            SecureGroupConversation.accept(
                                                                    archive, wire, gid, welcome,
                                                                    inviter);
                                                    return () -> showRoom(gid, "加密群");
                                                }));
                        button(panel, "返回", this::list);
                    };
                });
    }

    private void showRoom(String gid, String title) {
        LinearLayout bar = page(title, this::list, true);
        headerAction(bar, "settings", "群管理", "管理", () -> manage(gid, 0));
        chat = gid;
        showCount = 20;
        pendingText = "";
        pendingEvent = "";
        historyScroll = new ScrollView(host);
        history = scrolling(historyScroll);
        historyInitialized = false;
        LinearLayout controls = new LinearLayout(host);
        controls.setTag("secure-group-composer");
        controls.setGravity(Gravity.CENTER_VERTICAL);
        controls.setPadding(dp(5), dp(4), dp(5), dp(4));
        controls.setBackground(surface(colors.card, 28, true));
        LayoutParams composer = new LayoutParams(-1, -2);
        composer.topMargin = dp(7);
        panel.addView(controls, composer);
        Button attachment = iconButton(
                "add", "添加附件", "附件", Color.TRANSPARENT, colors.text, false,
                () -> {
                    if (uploaded != null && gid.equals(uploadGroup)) {
                        deliverUpload();
                        return;
                    }
                    SecureGroupFiles.attach(
                            host,
                            gid,
                            wire,
                            file -> {
                                if (!closed && wire.valid()) {
                                    uploaded = file;
                                    uploadGroup = gid;
                                    deliverUpload();
                                }
                            });
                });
        controls.addView(attachment, new LayoutParams(dp(44), dp(44)));
        draft = inputField("输入消息");
        draft.setTag("secure-group-chat-input");
        draft.setBackground(null);
        draft.setPadding(dp(7), dp(8), dp(7), dp(8));
        draft.setMinimumHeight(dp(44));
        controls.addView(draft, new LayoutParams(0, -2, 1));
        Button send = iconButton(
                "send", "发送消息", "发送", colors.accent, colors.onAccent, false,
                () -> {
                    String value = draft.getText().toString();
                    if (value.trim().isEmpty()) return;
                    if (!value.equals(pendingText)) {
                        pendingEvent = randomId();
                        pendingText = value;
                    }
                    String event = pendingEvent;
                    run(
                            () -> {
                                current.send(
                                        new JSONObject()
                                                .put("type", "text")
                                                .put("text", value)
                                                .put("event", event));
                                return () -> {
                                    pendingText = "";
                                    pendingEvent = "";
                                    if (value.contentEquals(draft.getText())) draft.setText("");
                                    refreshMessages(true);
                                };
                            });
                });
        controls.addView(send, new LayoutParams(dp(44), dp(44)));
        refreshMessages(true);
    }

    private void deliverUpload() {
        if (closed || !wire.valid() || uploaded == null || !chat.equals(uploadGroup)) return;
        if (busy) {
            main.postDelayed(this::deliverUpload, 100);
            return;
        }
        JSONObject file = uploaded;
        run(
                () -> {
                    current.send(
                            new JSONObject()
                                    .put("type", "file")
                                    .put("file", file)
                                    .put("event", file.getString("blob")));
                    return () -> {
                        if (uploaded == file) uploaded = null;
                        refreshMessages(true);
                    };
                });
    }

    private void refreshMessages(boolean force) {
        run(
                () -> {
                    int before = current.saved.optInt("count");
                    boolean more = current.sync();
                    int count = current.saved.optInt("count");
                    if (!force && before == count) return () -> {};
                    List<JSONObject> rows = new ArrayList<>();
                    for (int n = Math.max(1, count - showCount + 1); n <= count; n++)
                        rows.add(current.history(n));
                    return () -> {
                        ScrollView scroll = historyScroll;
                        int offset = scroll.getScrollY();
                        int height = history.getHeight();
                        boolean atBottom = !historyInitialized || !scroll.canScrollVertically(1);
                        history.removeAllViews();
                        if (count > showCount) {
                            button(history, "更早消息", () -> {
                                showCount += 20;
                                refreshMessages(true);
                            });
                        }
                        for (JSONObject row : rows) {
                            if (row == null) continue;
                            boolean own = row.optString("sender").equals(wire.publicKey());
                            if (row.optString("type").equals("text"))
                                history.addView(bubble(row.optString("text"), own, false, null));
                            if (row.optString("type").equals("file")
                                    && row.optJSONObject("file") != null) {
                                JSONObject file = row.optJSONObject("file");
                                history.addView(bubble(file.optString("name", "查看附件"), own, true,
                                        () -> SecureGroupFiles.preview(host, chat, wire, file,
                                                () -> !closed && historyScroll == scroll)));
                            }
                        }
                        setStatus(more ? "正在读取后续消息" : "");
                        historyInitialized = true;
                        scroll.post(() -> {
                            if (historyScroll != scroll || closed) return;
                            if (atBottom) scroll.scrollTo(0, history.getHeight());
                            else scroll.scrollTo(0, count == before && force
                                    ? offset + Math.max(0, history.getHeight() - height) : offset);
                        });
                    };
                });
    }

    private View bubble(String content, boolean own, boolean attachment, Runnable openAttachment) {
        LinearLayout row = new LinearLayout(host);
        row.setTag(own ? "secure-group-own-message" : "secure-group-incoming-message");
        row.setGravity(own ? Gravity.END : Gravity.START);
        row.setPadding(0, dp(3), 0, dp(3));
        TextView body = label(content, 14);
        body.setTextColor(own ? colors.onAccent : colors.text);
        body.setPadding(dp(10), dp(8), dp(10), dp(8));
        body.setMaxWidth(dp(Math.max(140, Math.min(274, getResources().getConfiguration().screenWidthDp - 78))));
        GradientDrawable fill = surface(own ? colors.accent : colors.card, 17, !own);
        int round = dp(17), corner = dp(7);
        int left = own ? round : corner, right = own ? corner : round;
        fill.setCornerRadii(new float[] {left, left, right, right, round, round, round, round});
        body.setBackground(fill);
        if (attachment) {
            TextView fileIcon = label("", 20);
            fileIcon.setTextColor(own ? colors.onAccent : colors.text);
            icons.apply(fileIcon, "file", "附件");
            fileIcon.setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
            fileIcon.setPadding(dp(4), dp(7), dp(4), 0);
            if (!own) row.addView(fileIcon);
            body.setContentDescription("查看附件 " + content);
            body.setFocusable(true);
            body.setOnClickListener(v -> {
                if (!busy && !closed && wire.valid()) openAttachment.run();
            });
            row.addView(body);
            if (own) row.addView(fileIcon);
        } else {
            if (!own) {
                TextView avatar = groupAvatar(34);
                avatar.setContentDescription("群成员");
                avatar.setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_YES);
                LayoutParams size = new LayoutParams(dp(34), dp(34));
                size.setMarginEnd(dp(7));
                row.addView(avatar, size);
            }
            row.addView(body);
        }
        return row;
    }

    private void manage(String gid, long after) {
        page("群管理");
        run(
                () -> {
                    JSONObject roster = wire.request("roster", new JSONObject().put("group", gid));
                    boolean owner = roster.getString("owner").equals(wire.publicKey());
                    JSONArray members = roster.getJSONArray("members");
                    JSONArray applications =
                            wire.request(
                                            "requests",
                                            new JSONObject().put("group", gid).put("after", after))
                                    .getJSONArray("requests");
                    return () -> {
                        LinearLayout rows = scrolling();
                        button(
                                rows,
                                "复制群号",
                                () -> {
                                    ClipboardManager cb =
                                            host.getSystemService(ClipboardManager.class);
                                    cb.setPrimaryClip(ClipData.newPlainText("JIMI 群号", gid));
                                    setStatus("群号已复制");
                                });
                        for (int i = 0; i < applications.length(); i++) {
                            JSONObject applicant = applications.optJSONObject(i);
                            button(
                                    rows,
                                    "入群申请 · " + applicant.optString("uid"),
                                    () -> review(gid, applicant));
                        }
                        if (applications.length() == 8)
                            button(
                                    rows,
                                    "更多申请",
                                    () -> manage(gid, applications.optJSONObject(7).optLong("id")));
                        for (int i = 0; i < members.length(); i++) {
                            JSONObject member = members.optJSONObject(i);
                            String key = member.optString("key"), uid = member.optString("uid");
                            if (!key.equals(wire.publicKey())
                                    && (owner || !member.optBoolean("active")))
                                button(
                                        rows,
                                        "移除成员 · " + uid,
                                        () ->
                                                confirm(
                                                        "移除 " + uid + " 并清除对方的本群记录？",
                                                        () ->
                                                                run(
                                                                        () -> {
                                                                            current.remove(key);
                                                                            return () ->
                                                                                    manage(gid, 0);
                                                                        }),
                                                        () -> manage(gid, 0)));
                            else rows.addView(label("成员 · " + uid, 16));
                        }
                        if (owner)
                            button(
                                    rows,
                                    "解散加密群",
                                    () ->
                                            confirm(
                                                    "解散群聊并删除所有成员的本群记录？",
                                                    () ->
                                                            run(
                                                                    () -> {
                                                                        wire.request(
                                                                                "dissolve",
                                                                                new JSONObject()
                                                                                        .put(
                                                                                                "group",
                                                                                                gid));
                                                                        closeRoom();
                                                                        purge(
                                                                                host,
                                                                                wire.archiveScope(),
                                                                                gid);
                                                                        return this::list;
                                                                    }),
                                                    () -> manage(gid, 0)));
                        button(panel, "返回聊天", () -> openRoom(gid));
                    };
                });
    }

    private void review(String gid, JSONObject application) {
        page("入群申请");
        String uid = application.optString("uid");
        try {
            panel.addView(label("请与账号 " + uid + " 的本人核对新设备指纹", 16));
            panel.addView(label(fingerprint(application.getString("key")), 18));
        } catch (Exception e) {
            setStatus("申请无效");
            return;
        }
        button(
                panel,
                "已核对，同意加入",
                () ->
                        run(
                                () -> {
                                    current.add(application);
                                    return () -> manage(gid, 0);
                                }));
        button(
                panel,
                "拒绝",
                () ->
                        run(
                                () -> {
                                    wire.request(
                                            "decide-no",
                                            new JSONObject()
                                                    .put("group", gid)
                                                    .put("kid", application.getString("kid")));
                                    return () -> manage(gid, 0);
                                }));
        button(panel, "返回", () -> manage(gid, 0));
    }

    private void confirm(String prompt, Runnable yes, Runnable back) {
        page(prompt);
        button(panel, "确认", yes);
        button(panel, "取消", back);
    }
}
