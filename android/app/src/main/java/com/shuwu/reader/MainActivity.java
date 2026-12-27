package com.shuwu.reader;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.Dialog;
import android.app.DownloadManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONObject;

import java.net.URLDecoder;
import java.util.HashSet;
import java.util.Set;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

@SuppressLint("JavascriptInterface")
public class MainActivity extends Activity {
    private WebView web;
    private int serverPort = 0;

    private Dialog loginDialog;
    private WebView loginWeb;
    private TextView loginStatusView;
    private final Handler uiHandler = new Handler(Looper.getMainLooper());
    private Runnable loginPollTask;
    private final AtomicBoolean loginVerifying = new AtomicBoolean(false);
    private String lastTriedCookie = "";
    private long lastFailTime = 0;
    private final Set<String> autoClickedUrls = new HashSet<>();

    private static final String LOGIN_ENTRY_URL = "https://fanqienovel.com/bookshelf";
    private static final String MOBILE_CHROME_UA =
            "Mozilla/5.0 (Linux; Android 13; 2210132C) AppleWebKit/537.36 (KHTML, like Gecko) "
                    + "Chrome/120.0.0.0 Mobile Safari/537.36";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (Build.VERSION.SDK_INT >= 23) {
            getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
        }
        getWindow().setStatusBarColor(Color.parseColor("#F2EDE3"));
        getWindow().setNavigationBarColor(Color.parseColor("#FCFBF7"));

        web = new WebView(this);
        WebSettings ws = web.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setLoadWithOverviewMode(true);
        ws.setUseWideViewPort(true);
        ws.setSupportZoom(false);
        ws.setBuiltInZoomControls(false);
        ws.setDisplayZoomControls(false);
        if (Build.VERSION.SDK_INT >= 21) {
            ws.setMixedContentMode(WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE);
        }
        CookieManager.getInstance().setAcceptCookie(true);
        web.setBackgroundColor(Color.parseColor("#F2EDE3"));
        web.addJavascriptInterface(new ShuWuBridge(), "ShuWuNative");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                String url = request.getUrl().toString();
                return handleUrl(url);
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                return handleUrl(url);
            }
        });

        web.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String userAgent, String contentDisposition,
                                        String mimetype, long contentLength) {
                handleDownload(url, contentDisposition, mimetype);
            }
        });

        setContentView(web);
        web.loadDataWithBaseURL(null, loadingHtml("正在启动书屋引擎…"), "text/html", "utf-8", null);

        new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    if (!Python.isStarted()) {
                        Python.start(new AndroidPlatform(MainActivity.this));
                    }
                    Python py = Python.getInstance();
                    PyObject mod = py.getModule("mobile_server");
                    final int port = mod.callAttr("start_server", getFilesDir().getAbsolutePath()).toInt();
                    serverPort = port;
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            if (!isFinishing()) {
                                web.loadUrl("http://127.0.0.1:" + port + "/");
                            }
                        }
                    });
                } catch (final Exception e) {
                    final String msg = String.valueOf(e);
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            web.loadDataWithBaseURL(null, loadingHtml("引擎启动失败：" + msg), "text/html", "utf-8", null);
                        }
                    });
                }
            }
        }, "shuwu-python-start").start();
    }

    // ------------------------------------------------------------------ JS 桥（H5 调用原生）

    private class ShuWuBridge {
        @JavascriptInterface
        public void login() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    openLoginDialog();
                }
            });
        }

        @JavascriptInterface
        public void clearWebCookies() {
            runOnUiThread(new Runnable() {
                @Override
                public void run() {
                    try {
                        CookieManager cm = CookieManager.getInstance();
                        cm.removeAllCookies(null);
                        cm.flush();
                    } catch (Exception ignored) {
                    }
                }
            });
        }
    }

    // ------------------------------------------------------------------ 番茄官方登录窗口

    private void openLoginDialog() {
        if (loginDialog != null && loginDialog.isShowing()) {
            return;
        }
        autoClickedUrls.clear();
        lastTriedCookie = "";
        lastFailTime = 0;

        final Dialog dialog = new Dialog(this);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.parseColor("#F5F1E8"));

        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setPadding(dp(14), dp(8), dp(10), dp(8));

        TextView title = new TextView(this);
        title.setText("登录番茄小说");
        title.setTextColor(Color.parseColor("#221E19"));
        title.setTextSize(16);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        bar.addView(title, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        Button doneBtn = new Button(this);
        doneBtn.setText("完成");
        doneBtn.setTextSize(13);
        doneBtn.setTextColor(Color.parseColor("#C43B28"));
        doneBtn.setBackgroundColor(Color.TRANSPARENT);
        doneBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                tryExtractLoginCookie(true);
            }
        });
        bar.addView(doneBtn);

        Button closeBtn = new Button(this);
        closeBtn.setText("关闭");
        closeBtn.setTextSize(13);
        closeBtn.setTextColor(Color.parseColor("#6E6558"));
        closeBtn.setBackgroundColor(Color.TRANSPARENT);
        closeBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                dialog.dismiss();
            }
        });
        bar.addView(closeBtn);

        loginStatusView = new TextView(this);
        loginStatusView.setText("支持番茄/抖音扫码或手机验证码登录；登录成功会自动识别并返回");
        loginStatusView.setTextColor(Color.parseColor("#82796B"));
        loginStatusView.setTextSize(11);
        loginStatusView.setPadding(dp(14), dp(6), dp(14), dp(8));
        loginStatusView.setBackgroundColor(Color.parseColor("#EFEAE0"));

        loginWeb = new WebView(this);
        WebSettings ws = loginWeb.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setDatabaseEnabled(true);
        ws.setLoadWithOverviewMode(true);
        ws.setUseWideViewPort(true);
        ws.setBuiltInZoomControls(true);
        ws.setDisplayZoomControls(false);
        ws.setUserAgentString(MOBILE_CHROME_UA);
        if (Build.VERSION.SDK_INT >= 21) {
            ws.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        }
        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        if (Build.VERSION.SDK_INT >= 21) {
            cm.setAcceptThirdPartyCookies(loginWeb, true);
        }

        loginWeb.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return handleLoginUrl(request.getUrl().toString());
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                return handleLoginUrl(url);
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                super.onPageFinished(view, url);
                // 官网非登录框页面，自动点一次「登录」按钮弹出官方登录框
                if (url != null && url.startsWith("https://fanqienovel.com") && !autoClickedUrls.contains(url)) {
                    autoClickedUrls.add(url);
                    view.postDelayed(new Runnable() {
                        @Override
                        public void run() {
                            if (loginWeb == null) return;
                            String js = "(function(){try{var els=document.querySelectorAll('button,a,div,span');"
                                    + "for(var i=0;i<els.length;i++){var e=els[i];var t=(e.innerText||'').trim();"
                                    + "if((t==='登录'||t==='立即登录')&&t.length<=4){e.click();return;}}}catch(x){}})();";
                            loginWeb.evaluateJavascript(js, null);
                        }
                    }, 1200);
                }
            }
        });

        root.addView(bar, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(loginStatusView, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        LinearLayout.LayoutParams wvLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f);
        root.addView(loginWeb, wvLp);

        dialog.setContentView(root);
        dialog.setCanceledOnTouchOutside(false);
        dialog.setOnDismissListener(new android.content.DialogInterface.OnDismissListener() {
            @Override
            public void onDismiss(android.content.DialogInterface d) {
                cleanupLoginDialog();
            }
        });
        dialog.show();

        Window w = dialog.getWindow();
        if (w != null) {
            w.setBackgroundDrawable(new ColorDrawable(Color.parseColor("#F5F1E8")));
            WindowManager.LayoutParams lp = w.getAttributes();
            lp.width = (int) (getResources().getDisplayMetrics().widthPixels * 0.96);
            lp.height = (int) (getResources().getDisplayMetrics().heightPixels * 0.88);
            w.setAttributes(lp);
            w.setGravity(Gravity.CENTER);
        }

        loginDialog = dialog;
        loginWeb.loadUrl(LOGIN_ENTRY_URL);

        loginPollTask = new Runnable() {
            @Override
            public void run() {
                if (loginDialog == null || !loginDialog.isShowing()) {
                    return;
                }
                tryExtractLoginCookie(false);
                uiHandler.postDelayed(this, 1500);
            }
        };
        uiHandler.postDelayed(loginPollTask, 1800);
    }

    private boolean handleLoginUrl(String url) {
        if (url == null) return true;
        if (url.startsWith("http://") || url.startsWith("https://")) {
            // 登录过程中的所有网页跳转都留在登录窗口内，避免跳出到外部浏览器丢失 Cookie
            return false;
        }
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (Exception ignored) {
        }
        return true;
    }

    private void cleanupLoginDialog() {
        if (loginPollTask != null) {
            uiHandler.removeCallbacks(loginPollTask);
            loginPollTask = null;
        }
        loginDialog = null;
        loginStatusView = null;
        if (loginWeb != null) {
            try {
                loginWeb.stopLoading();
                loginWeb.setVisibility(View.GONE);
                ViewGroup parent = (ViewGroup) loginWeb.getParent();
                if (parent != null) parent.removeView(loginWeb);
                loginWeb.destroy();
            } catch (Exception ignored) {
            }
            loginWeb = null;
        }
    }

    private void tryExtractLoginCookie(final boolean force) {
        final String cookie;
        try {
            cookie = CookieManager.getInstance().getCookie("https://fanqienovel.com/");
        } catch (Exception e) {
            return;
        }
        if (cookie == null || cookie.trim().isEmpty()) {
            if (force) {
                Toast.makeText(this, "尚未检测到登录 Cookie，请先扫码或输入手机号验证码登录", Toast.LENGTH_SHORT).show();
            }
            return;
        }
        boolean hasSession = cookie.contains("sessionid=") && !cookie.contains("sessionid=;");
        if (!force && !hasSession) {
            return;
        }
        long now = System.currentTimeMillis();
        if (!force) {
            if (loginVerifying.get()) return;
            if (cookie.equals(lastTriedCookie) && now - lastFailTime < 10000) return;
        } else {
            if (loginVerifying.get()) {
                Toast.makeText(this, "正在验证登录状态…", Toast.LENGTH_SHORT).show();
                return;
            }
        }
        loginVerifying.set(true);
        if (loginStatusView != null) {
            loginStatusView.setText("检测到登录状态，正在验证账号…");
        }
        new Thread(new Runnable() {
            @Override
            public void run() {
                String name = "";
                String err = "";
                boolean ok = false;
                try {
                    if (!Python.isStarted()) {
                        Python.start(new AndroidPlatform(MainActivity.this));
                    }
                    PyObject mod = Python.getInstance().getModule("mobile_server");
                    String json = mod.callAttr("login_with_cookie_json", cookie).toString();
                    JSONObject jo = new JSONObject(json);
                    ok = jo.optBoolean("ok", false);
                    if (ok) {
                        JSONObject u = jo.optJSONObject("user");
                        if (u != null) name = u.optString("name", "");
                    } else {
                        err = jo.optString("error", "验证未通过");
                    }
                } catch (Exception e) {
                    err = String.valueOf(e);
                }
                final boolean fok = ok;
                final String fname = name;
                final String ferr = err;
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        loginVerifying.set(false);
                        if (fok) {
                            Toast.makeText(MainActivity.this, "番茄登录成功：" + fname, Toast.LENGTH_LONG).show();
                            if (loginDialog != null) {
                                loginDialog.dismiss();
                            }
                            notifyWebLoginResult(true, fname, "");
                        } else {
                            lastTriedCookie = cookie;
                            lastFailTime = System.currentTimeMillis();
                            if (loginStatusView != null) {
                                loginStatusView.setText("未确认登录：" + ferr + "（登录完成后可点右上角「完成」）");
                            }
                            if (force) {
                                Toast.makeText(MainActivity.this, "登录校验未通过：" + ferr, Toast.LENGTH_LONG).show();
                            }
                        }
                    }
                });
            }
        }, "shuwu-verify-login").start();
    }

    private void notifyWebLoginResult(boolean ok, String name, String msg) {
        if (web != null) {
            String js = "window.onNativeLoginResult && window.onNativeLoginResult(" + ok + ", "
                    + JSONObject.quote(name == null ? "" : name) + ", "
                    + JSONObject.quote(msg == null ? "" : msg) + ");";
            web.evaluateJavascript(js, null);
        }
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density + 0.5f);
    }

    // ------------------------------------------------------------------ 原有网页与下载逻辑

    private boolean handleUrl(String url) {
        if (url == null || url.startsWith("http://127.0.0.1") || url.startsWith("http://localhost")
                || url.startsWith("data:") || url.startsWith("about:")) {
            return false;
        }
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (Exception ignored) {
        }
        return true;
    }

    private void handleDownload(String url, String contentDisposition, String mimetype) {
        String filename = extractFilename(contentDisposition);
        if (filename == null || filename.isEmpty()) {
            boolean isEpub = (mimetype != null && mimetype.contains("epub")) || url.contains("fmt=epub");
            filename = "book_" + System.currentTimeMillis() + (isEpub ? ".epub" : ".txt");
        }
        filename = filename.replaceAll("[\\\\/:*?\"<>|]", "_");

        if (Build.VERSION.SDK_INT <= 28 && Build.VERSION.SDK_INT >= 23
                && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.WRITE_EXTERNAL_STORAGE}, 1001);
            Toast.makeText(this, "请授予存储权限后重新点击导出", Toast.LENGTH_LONG).show();
            return;
        }

        try {
            DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
            req.setTitle(filename);
            req.setDescription("书屋电子书");
            req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            req.setVisibleInDownloadsUi(true);
            req.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, "书屋/" + filename);
            req.allowScanningByMediaScanner();
            DownloadManager dm = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
            if (dm != null) {
                dm.enqueue(req);
                Toast.makeText(this, "正在导出到：下载/书屋/" + filename, Toast.LENGTH_LONG).show();
            }
        } catch (Exception e) {
            Toast.makeText(this, "导出失败：" + e.getMessage(), Toast.LENGTH_LONG).show();
        }
    }

    private static String extractFilename(String cd) {
        if (cd == null) return null;
        Matcher m = Pattern.compile("filename\\*=UTF-8''([^;]+)", Pattern.CASE_INSENSITIVE).matcher(cd);
        if (m.find()) {
            try {
                return URLDecoder.decode(m.group(1).trim(), "UTF-8");
            } catch (Exception ignored) {
            }
        }
        m = Pattern.compile("filename=\"?([^\";]+)\"?", Pattern.CASE_INSENSITIVE).matcher(cd);
        if (m.find()) {
            return m.group(1).trim();
        }
        return null;
    }

    private static String loadingHtml(String text) {
        return "<!DOCTYPE html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                + "<style>body{margin:0;background:#F2EDE3;color:#221E19;font-family:sans-serif;display:flex;flex-direction:column;align-items:center;justify-content:center;height:100vh}"
                + ".seal{width:64px;height:64px;border-radius:14px;background:linear-gradient(135deg,#D3442E,#B52C1B);color:#FFF9EE;font-size:40px;display:flex;align-items:center;justify-content:center;font-family:serif;margin-bottom:22px;box-shadow:0 6px 20px rgba(196,59,40,.3)}"
                + "p{color:#82796B;font-size:14px}</style></head><body><div class='seal'>书</div><p>" + escapeHtml(text) + "</p></body></html>";
    }

    private static String escapeHtml(String s) {
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
    }

    @Override
    public void onBackPressed() {
        if (loginDialog != null && loginDialog.isShowing()) {
            loginDialog.dismiss();
            return;
        }
        if (web != null && web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        try {
            if (loginDialog != null) {
                loginDialog.dismiss();
            }
        } catch (Exception ignored) {
        }
        if (web != null) {
            try {
                web.destroy();
            } catch (Exception ignored) {
            }
        }
        super.onDestroy();
    }
}
