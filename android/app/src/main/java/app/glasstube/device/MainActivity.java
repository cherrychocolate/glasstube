package app.glasstube.device;

import android.app.Activity;
import android.os.Bundle;
import android.view.View;
import android.os.PowerManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.WebResourceRequest;
import android.widget.TextView;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;

public final class MainActivity extends Activity {
    private static final Object ASSET_LOCK = new Object();
    private WebView webView;
    private final BroadcastReceiver powerReceiver = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) { syncPowerMode(); }
    };

    private void syncPowerMode() {
        if (webView == null) return;
        boolean enabled = getSystemService(PowerManager.class).isPowerSaveMode();
        webView.evaluateJavascript("window.glassTubePowerSaver=" + enabled +
            ";window.dispatchEvent(new Event('glasstube-power-change'))", null);
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        registerReceiver(powerReceiver, new IntentFilter(PowerManager.ACTION_POWER_SAVE_MODE_CHANGED));
        TextView status = new TextView(this);
        status.setText("正在启动 GlassTube…");
        setContentView(status);
        new Thread(() -> {
            try {
                File root = new File(getFilesDir(), "glasstube-public");
                synchronized (ASSET_LOCK) {
                    copyAsset("index.html", new File(root, "index.html"));
                    for (String name : new String[]{"bilibili","bilibili-discovery.js","bilibili-service.css",
                            "bilibili-service.js","shell.css","shell.js"}) {
                        copyAsset(name, new File(root, name));
                    }
                    if (!Python.isStarted()) Python.start(new AndroidPlatform(getApplicationContext()));
                }
                int port = Python.getInstance().getModule("android_host")
                    .callAttr("start", root.getAbsolutePath()).toInt();
                runOnUiThread(() -> openPlayer(port));
            } catch (Exception error) {
                android.util.Log.e("GlassTube", "Unable to start embedded player", error);
                runOnUiThread(() -> status.setText("GlassTube 无法启动，请查看应用日志。"));
            }
        }, "GlassTube startup").start();
    }

    private void copyAsset(String path, File output) throws IOException {
        String[] children = getAssets().list(path);
        if (children != null && children.length > 0) {
            for (String child : children) copyAsset(path + "/" + child, new File(output, child));
            return;
        }
        File parent = output.getParentFile();
        if (!parent.isDirectory() && !parent.mkdirs()) throw new IOException("Cannot create assets directory");
        try (InputStream input = getAssets().open(path); FileOutputStream target = new FileOutputStream(output)) {
            byte[] buffer = new byte[32768];
            int length;
            while ((length = input.read(buffer)) != -1) target.write(buffer, 0, length);
        }
    }

    @Override public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) {
            getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION |
                View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
        }
    }

    @Override public void onBackPressed() {
        if (webView == null) {
            super.onBackPressed();
            return;
        }
        webView.evaluateJavascript("Boolean(window.BilibiliService?.back())", handled -> {
            if (!"true".equals(handled)) finish();
        });
    }

    private void openPlayer(int port) {
        if (isFinishing() || isDestroyed()) return;
        webView = new WebView(this);
        String origin = "http://127.0.0.1:" + port;
        webView.getSettings().setJavaScriptEnabled(true);
        webView.getSettings().setDomStorageEnabled(true);
        webView.getSettings().setUseWideViewPort(true);
        webView.getSettings().setLoadWithOverviewMode(false);
        webView.getSettings().setTextZoom(100);
        webView.setFocusableInTouchMode(true);
        webView.getSettings().setMediaPlaybackRequiresUserGesture(false);
        webView.getSettings().setAllowFileAccess(false);
        webView.getSettings().setAllowContentAccess(false);
        webView.setWebViewClient(new WebViewClient() {
            @Override public void onPageFinished(WebView view, String url) { syncPowerMode(); }
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return request.isForMainFrame() && !request.getUrl().toString().startsWith(origin + "/");
            }
        });
        setContentView(webView);
        webView.requestFocus();
        webView.loadUrl(origin + "/");
    }

    @Override protected void onPause() {
        if (webView != null) {
            webView.evaluateJavascript("document.querySelectorAll('video').forEach(v=>v.pause())", null);
            webView.onPause();
        }
        super.onPause();
    }

    @Override protected void onResume() {
        super.onResume();
        if (webView != null) webView.onResume();
        syncPowerMode();
    }

    @Override protected void onDestroy() {
        unregisterReceiver(powerReceiver);
        if (webView != null) {
            setContentView(new android.widget.FrameLayout(this));
            webView.destroy();
        }
        super.onDestroy();
    }
}
