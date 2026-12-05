package de.nova.tablet;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.TextView;

import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;

/**
 * Nova Tablet: Vollbild-App für das Nova-Terminal.
 * Redet nur über 127.0.0.1 – das ist per USB-Kabel (adb reverse) mit Nova am PC verbunden.
 * Die Oberfläche kommt von Nova am PC, damit sie immer zur PC-Version passt.
 * Dazu kommen Dinge, die eine Webseite nicht kann: Vollbild, Bildschirm bleibt an,
 * Sprachausgabe ohne Antippen, Spracherkennung von Android, Warte-Bildschirm ohne PC,
 * und die App kann als Startbildschirm gewählt werden.
 */
public class MainActivity extends Activity {
    private static final String PREFIX = "http://127.0.0.1:";
    private static final int REQ_MIC = 7;

    private WebView web;
    private TextView status;
    private SharedPreferences prefs;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private boolean pageShown = false;
    private boolean probing = false;
    private SpeechRecognizer recognizer;
    private boolean wantListen = false;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        prefs = getSharedPreferences("nova", MODE_PRIVATE);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
                | WindowManager.LayoutParams.FLAG_FULLSCREEN);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.rgb(2, 4, 12));
        web = new WebView(this);
        web.setBackgroundColor(Color.rgb(2, 4, 12));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);   // Novas Antworten sofort abspielen
        s.setTextZoom(100);
        s.setCacheMode(WebSettings.LOAD_NO_CACHE);
        web.addJavascriptInterface(new Bridge(), "NovaApp");
        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, String url) {
                return !url.startsWith(PREFIX);          // nichts außer Nova öffnen
            }

            @Override
            public void onReceivedError(WebView v, int code, String desc, String url) {
                lost();                                   // bis Android 5.1 nur für die Seite selbst
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) lost();
            }
        });
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));

        status = new TextView(this);
        status.setBackgroundColor(Color.rgb(2, 4, 12));
        status.setTextColor(Color.rgb(200, 210, 230));
        status.setTextSize(22);
        status.setGravity(Gravity.CENTER);
        status.setPadding(60, 60, 60, 60);
        status.setTypeface(Typeface.SANS_SERIF);
        root.addView(status, new FrameLayout.LayoutParams(-1, -1));
        setContentView(root);

        takePairing(getIntent());
        start();
    }

    @Override
    protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        if (takePairing(i)) {
            pageShown = false;
            start();
        }
    }

    /** Kopplung vom PC: nova_tablet.py einrichten schickt die Adresse samt Schlüssel. */
    private boolean takePairing(Intent i) {
        if (i == null) return false;
        String url = i.getStringExtra("url");
        Uri d = i.getData();
        if (url == null && d != null) url = d.toString();
        if (url == null || !url.startsWith(PREFIX) || !url.contains("t=")) return false;
        prefs.edit().putString("url", url).apply();
        return true;
    }

    private String url() {
        return prefs.getString("url", null);
    }

    private void start() {
        if (url() == null) {
            showStatus("Nova Tablet\n\nNoch nicht mit dem PC gekoppelt.\n\n"
                    + "Tablet per USB anschließen, Nova am PC starten und dort ausführen:\n\n"
                    + "python nova_tablet.py einrichten");
            return;
        }
        if (!pageShown) {
            showStatus("Nova Tablet\n\nVerbinde mit Nova am PC (USB) …");
            probe();
        }
    }

    private void lost() {
        pageShown = false;
        showStatus("Nova Tablet\n\nKeine Verbindung zum PC.\n\n"
                + "USB-Kabel stecken lassen und Nova am PC starten –\ndas Tablet verbindet sich dann von selbst.");
        probe();
    }

    /** Prüft im Hintergrund, ob Nova am PC über das Kabel erreichbar ist; lädt dann die Oberfläche. */
    private void probe() {
        if (probing) return;
        probing = true;
        final String u = url();
        new Thread(new Runnable() {
            public void run() {
                int code = -1;
                try {
                    String base = u.substring(0, u.indexOf("/", PREFIX.length()));
                    String tok = u.substring(u.indexOf("t=") + 2);
                    HttpURLConnection c = (HttpURLConnection) new URL(base + "/phone/tablet/ping").openConnection();
                    c.setConnectTimeout(2500);
                    c.setReadTimeout(4000);
                    c.setRequestProperty("x-nova-token", tok);
                    code = c.getResponseCode();
                    c.disconnect();
                } catch (Exception ignored) {
                }
                final int res = code;
                ui.post(new Runnable() {
                    public void run() {
                        probing = false;
                        if (res == 200) {
                            pageShown = true;
                            web.loadUrl(u);
                            status.setVisibility(View.GONE);
                        } else {
                            if (res == 401 || res == 403) {
                                showStatus("Nova Tablet\n\nDer PC kennt dieses Tablet nicht mehr.\n\n"
                                        + "Am PC nochmal ausführen:\npython nova_tablet.py einrichten");
                            }
                            ui.postDelayed(new Runnable() {
                                public void run() { if (!pageShown) probe(); }
                            }, 3000);
                        }
                    }
                });
            }
        }).start();
    }

    private void showStatus(String text) {
        status.setText(text);
        status.setVisibility(View.VISIBLE);
    }

    @Override
    public void onWindowFocusChanged(boolean focus) {
        super.onWindowFocusChanged(focus);
        if (focus && Build.VERSION.SDK_INT >= 19) {
            getWindow().getDecorView().setSystemUiVisibility(
                    View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_FULLSCREEN
                            | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                            | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN);
        }
    }

    @Override
    public void onBackPressed() {
        js("window.novaAppBack && novaAppBack()");      // zurück zur Nova-Ansicht, App bleibt offen
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
        if (!pageShown) start();
    }

    @Override
    protected void onPause() {
        stopListening();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        if (recognizer != null) recognizer.destroy();
        web.destroy();
        super.onDestroy();
    }

    private void js(final String code) {
        ui.post(new Runnable() {
            public void run() {
                if (Build.VERSION.SDK_INT >= 19) web.evaluateJavascript(code, null);
                else web.loadUrl("javascript:" + code);
            }
        });
    }

    private static String quote(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (char ch : s.toCharArray()) {
            if (ch == '"' || ch == '\\') b.append('\\').append(ch);
            else if (ch < 32 || ch == 0x2028 || ch == 0x2029) b.append(String.format("\\u%04x", (int) ch));
            else b.append(ch);
        }
        return b.append('"').toString();
    }

    // ---------- Spracherkennung von Android (ersetzt die des Browsers) ----------

    private boolean micAllowed() {
        return Build.VERSION.SDK_INT < 23
                || checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED;
    }

    private void startListening() {
        if (!micAllowed()) {
            wantListen = true;
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_MIC);
            return;
        }
        if (recognizer == null) {
            recognizer = SpeechRecognizer.createSpeechRecognizer(this);
            recognizer.setRecognitionListener(new RecognitionListener() {
                public void onReadyForSpeech(Bundle p) { js("window.novaAppSpeechState && novaAppSpeechState('listening')"); }
                public void onBeginningOfSpeech() { }
                public void onRmsChanged(float v) { }
                public void onBufferReceived(byte[] b) { }
                public void onEndOfSpeech() { }
                public void onError(int e) { js("window.novaAppSpeechEnd && novaAppSpeechEnd(" + e + ")"); }
                public void onPartialResults(Bundle r) { }
                public void onEvent(int t, Bundle p) { }
                public void onResults(Bundle r) {
                    ArrayList<String> l = r.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                    if (l != null && !l.isEmpty()) js("window.novaAppSpeech && novaAppSpeech(" + quote(l.get(0)) + ")");
                    js("window.novaAppSpeechEnd && novaAppSpeechEnd(0)");
                }
            });
        }
        Intent i = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "de-DE");
        i.putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
        i.putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, getPackageName());
        recognizer.startListening(i);
    }

    private void stopListening() {
        if (recognizer != null) recognizer.cancel();
    }

    @Override
    public void onRequestPermissionsResult(int req, String[] perms, int[] res) {
        if (req == REQ_MIC) {
            boolean ok = res.length > 0 && res[0] == PackageManager.PERMISSION_GRANTED;
            if (ok && wantListen) startListening();
            else js("window.novaAppSpeechEnd && novaAppSpeechEnd(9)");
            wantListen = false;
        }
    }

    /** Für die Oberfläche: window.NovaApp.* */
    private class Bridge {
        @JavascriptInterface
        public boolean speechAvailable() {
            return SpeechRecognizer.isRecognitionAvailable(MainActivity.this);
        }

        @JavascriptInterface
        public void listen() {
            ui.post(new Runnable() { public void run() { startListening(); } });
        }

        @JavascriptInterface
        public void stopListen() {
            ui.post(new Runnable() { public void run() { stopListening(); } });
        }

        @JavascriptInterface
        public String version() {
            try {
                return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
            } catch (Exception e) {
                return "";
            }
        }
    }
}
