package io.xclouder.anywhere;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.inputmethod.InputMethodManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.Locale;

public final class MainActivity extends Activity implements AudioSession.Listener {
    private static final int TEAL = 0xff007568, INK = 0xff163635, MUTED = 0xff56706f;
    private EditText endpoint, token;
    private TextView timer, status, result;
    private Button button;
    private AudioSession session;
    private boolean recording;

    private int dp(int n) {
        return Math.round(n * getResources().getDisplayMetrics().density);
    }

    private GradientDrawable shape(int color, int radius) {
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(color);
        bg.setCornerRadius(dp(radius));
        return bg;
    }

    private LinearLayout.LayoutParams params(int width, int height, int margin) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(width, height);
        p.topMargin = dp(margin);
        return p;
    }

    private TextView text(LinearLayout parent, String value, int size, int color, int top) {
        TextView t = new TextView(this);
        t.setText(value);
        t.setTextSize(size);
        t.setTextColor(color);
        parent.addView(t, params(-1, -2, top));
        return t;
    }

    private EditText field(LinearLayout parent, String hint, int type) {
        EditText e = new EditText(this);
        e.setHint(hint);
        e.setTextSize(15);
        e.setTextColor(INK);
        e.setHintTextColor(MUTED);
        e.setSingleLine(true);
        e.setInputType(InputType.TYPE_CLASS_TEXT | type);
        e.setBackground(shape(Color.WHITE, 12));
        e.setPadding(dp(15), 0, dp(15), 0);
        parent.addView(e, params(-1, dp(52), 10));
        return e;
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        ScrollView scroll = new ScrollView(this);
        if (Build.VERSION.SDK_INT >= 30) {
            scroll.setOnApplyWindowInsetsListener((v, w) -> {
                android.graphics.Insets i = w.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                v.setPadding(i.left, i.top, i.right, i.bottom);
                return w;
            });
        }
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        root.setPadding(dp(24), dp(24), dp(24), dp(32));
        scroll.addView(root);
        TextView title = text(root, "Anywhere", 24, INK, 0);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setGravity(Gravity.CENTER_VERTICAL);
        title.setCompoundDrawablesWithIntrinsicBounds(R.drawable.voice, 0, 0, 0);
        title.setCompoundDrawablePadding(dp(12));
        text(root, "连接设置", 14, MUTED, 26);
        endpoint = field(root, "wss://你的域名/v1/audio", InputType.TYPE_TEXT_VARIATION_URI);
        endpoint.setText(getPreferences(MODE_PRIVATE).getString("url", ""));
        token = field(root, "音源令牌", InputType.TYPE_TEXT_VARIATION_PASSWORD);
        token.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        timer = text(root, "00:00", 42, INK, 26);
        timer.setGravity(Gravity.CENTER);
        timer.setTypeface(Typeface.MONOSPACE);
        status = text(root, "点击开始，录音时实时上传", 14, MUTED, 4);
        status.setGravity(Gravity.CENTER);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        button = new Button(this);
        button.setTextSize(17);
        button.setTextColor(Color.WHITE);
        button.setOnClickListener(v -> toggle());
        root.addView(button, params(dp(128), dp(128), 20));
        text(root, "本次转写", 14, MUTED, 28);
        result = text(root, "转写文本会显示在这里", 17, MUTED, 10);
        result.setTextIsSelectable(true);
        result.setMinHeight(dp(102));
        result.setBackground(shape(Color.WHITE, 14));
        result.setPadding(dp(16), dp(16), dp(16), dp(16));
        setButton("开始录音", TEAL, true);
        setContentView(scroll);
    }

    private void setButton(String label, int color, boolean enabled) {
        button.setText(label);
        button.setBackground(shape(color, 64));
        button.setEnabled(enabled);
        button.setKeepScreenOn(session != null);
    }

    private void toggle() {
        if (recording) {
            session.stop();
            setButton("结束中", MUTED, false);
            return;
        }
        String url = endpoint.getText().toString().trim();
        String secret = token.getText().toString().trim();
        if (!(url.startsWith("wss://") || url.startsWith("ws://")) || secret.isEmpty()) {
            status.setText("请输入 WebSocket 地址和音源令牌");
            return;
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 1);
            return;
        }
        getSystemService(InputMethodManager.class).hideSoftInputFromWindow(token.getWindowToken(), 0);
        endpoint.setEnabled(false);
        token.setEnabled(false);
        status.setText("正在连接，请稍候…");
        timer.setText("00:00");
        result.setText("等待转写…");
        result.setTextColor(MUTED);
        session = new AudioSession(this);
        setButton("连接中", MUTED, false);
        try {
            session.start(url, secret);
            getPreferences(MODE_PRIVATE).edit().putString("url", url).apply();
        } catch (IllegalArgumentException e) {
            finished("地址或令牌格式错误", null);
        }
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(code, permissions, grantResults);
        if (code == 1 && grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED)
            toggle();
        else status.setText("请在系统设置中允许使用麦克风");
    }

    @Override public void progress(int seconds, int limit) {
        recording = true;
        timer.setText(String.format(Locale.ROOT, "%02d:%02d", seconds / 60, seconds % 60));
        status.setText("录音中 · 最长 " + limit + " 秒");
        setButton("结束录音", 0xffba4235, true);
    }

    @Override public void processing(int seconds) {
        recording = false;
        timer.setText(String.format(Locale.ROOT, "%02d:%02d", seconds / 60, seconds % 60));
        status.setText("录音已结束，正在转写…");
        setButton("转写中", MUTED, false);
    }

    @Override public void finished(String message, String transcript) {
        recording = false;
        session = null;
        endpoint.setEnabled(true);
        token.setEnabled(true);
        status.setText(message);
        result.setTextColor(transcript == null ? MUTED : INK);
        result.setText(transcript == null ? "暂无结果" : transcript);
        setButton("开始录音", TEAL, true);
    }

    @Override protected void onStop() {
        if (session != null) {
            session.cancel();
            finished("已断开连接", null);
        }
        super.onStop();
    }
}
