package io.xclouder.anywhere;

import android.annotation.SuppressLint;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Handler;
import android.os.Looper;

import org.json.JSONObject;

import java.io.IOException;
import java.util.concurrent.TimeUnit;

import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;
import okhttp3.WebSocket;
import okhttp3.WebSocketListener;
import okio.ByteString;

final class AudioSession extends WebSocketListener {
    interface Listener {
        void progress(int seconds, int limit);
        void processing(int seconds);
        void finished(String message, String transcript);
    }

    private static final OkHttpClient CLIENT = new OkHttpClient.Builder()
            .connectTimeout(8, TimeUnit.SECONDS).pingInterval(20, TimeUnit.SECONDS)
            .followRedirects(false).build();
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Listener listener;
    private WebSocket socket;
    private volatile boolean stopped, cancelled;
    private boolean started;
    private final Runnable timeout = () -> finish("等待服务超时", null);

    AudioSession(Listener listener) {
        this.listener = listener;
    }

    void start(String url, String token) {
        Request request = new Request.Builder().url(url)
                .header("Authorization", "Bearer " + token).build();
        socket = CLIENT.newWebSocket(request, this);
        main.postDelayed(timeout, 12000);
    }

    void stop() {
        stopped = true;
    }

    void cancel() {
        cancelled = true;
        main.removeCallbacks(timeout);
        if (socket != null) socket.cancel();
    }

    private void finish(String message, String text) {
        main.post(() -> {
            if (cancelled) return;
            cancel();
            listener.finished(message, text);
        });
    }

    @Override public void onMessage(WebSocket ws, String raw) {
        try {
            JSONObject msg = new JSONObject(raw);
            switch (msg.getString("type")) {
                case "ready":
                    int ms = msg.getInt("max_ms");
                    if (started || ms < 1000 || ms > 300000 || msg.getInt("sample_rate") != 16000)
                        throw new IOException();
                    started = true;
                    main.removeCallbacks(timeout);
                    new Thread(() -> capture(ws, ms), "pcm-upload").start();
                    break;
                case "transcript":
                    int queued = msg.getInt("queued");
                    finish(queued == 0 ? "转写完成 · 未授权接收应用" : "已加入 " + queued + " 个应用的投递队列",
                            msg.getString("text"));
                    break;
                case "error":
                    String reason = msg.getString("error");
                    finish("no_speech".equals(reason) ? "未检测到语音，请重试" : "服务提示 · " + reason, null);
                    break;
                default:
                    throw new IOException();
            }
        } catch (Exception e) {
            finish("服务返回了无法识别的数据", null);
        }
    }

    @Override public void onFailure(WebSocket ws, Throwable error, Response response) {
        finish(response != null && response.code() == 403 ? "音源令牌无效" : "连接失败，请检查地址和网络", null);
    }

    @Override public void onClosing(WebSocket ws, int code, String reason) {
        ws.close(1000, null);
        finish("连接已关闭", null);
    }

    @SuppressLint("MissingPermission") // MainActivity checks before opening the WebSocket.
    private void capture(WebSocket ws, int limitMs) {
        if (cancelled) return;
        AudioRecord mic = null;
        try {
            int min = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT);
            mic = new AudioRecord(MediaRecorder.AudioSource.MIC, 16000, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT, Math.max(min, 6400));
            mic.startRecording();
            if (mic.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) throw new IOException();
            byte[] buffer = new byte[1280]; // 40 ms PCM16LE
            int sent = 0, lastSecond = -1;
            while (!cancelled && !stopped && sent < limitMs * 32) {
                int seconds = sent / 32000;
                if (seconds != lastSecond) {
                    lastSecond = seconds;
                    main.post(() -> { if (!cancelled && !stopped) listener.progress(seconds, limitMs / 1000); });
                }
                int n = mic.read(buffer, 0, Math.min(buffer.length, limitMs * 32 - sent));
                if (n <= 0) throw new IOException();
                if (ws.queueSize() > 64000 || !ws.send(ByteString.of(buffer, 0, n))) {
                    finish("网络拥堵，录音已取消", null);
                    return;
                }
                sent += n;
            }
            if (cancelled) return;
            if (!ws.send("end")) throw new IOException();
            int duration = sent / 32000;
            main.post(() -> {
                if (cancelled) return;
                listener.processing(duration);
                main.postDelayed(timeout, 300000);
            });
        } catch (Exception e) {
            finish("录音失败，请检查麦克风与连接", null);
        } finally {
            if (mic != null) mic.release();
        }
    }
}
