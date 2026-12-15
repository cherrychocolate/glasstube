package app.glasstube.device;

import android.app.Activity;
import android.os.Bundle;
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

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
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

    private void openPlayer(int port) {
        if (isFinishing() || isDestroyed()) return;
        webView = new WebView(this);
        String origin = "http://127.0.0.1:" + port;
        webView.getSettings().setJavaScriptEnabled(true);
        webView.getSettings().setDomStorageEnabled(true);
        webView.getSettings().setMediaPlaybackRequiresUserGesture(false);
        webView.getSettings().setAllowFileAccess(false);
        webView.getSettings().setAllowContentAccess(false);
        webView.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return request.isForMainFrame() && !request.getUrl().toString().startsWith(origin + "/");
            }
        });
        setContentView(webView);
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
    }

    @Override protected void onDestroy() {
        if (webView != null) {
            setContentView(new android.widget.FrameLayout(this));
            webView.destroy();
        }
        super.onDestroy();
    }
}
