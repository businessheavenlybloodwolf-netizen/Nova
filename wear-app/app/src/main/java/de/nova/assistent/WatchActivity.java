package de.nova.assistent;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.speech.RecognizerIntent;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import com.google.android.gms.wearable.DataItem;
import com.google.android.gms.wearable.DataMapItem;
import com.google.android.gms.wearable.Wearable;
import java.util.ArrayList;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Nova auf der Uhr: Kugel antippen und sprechen. Antwort kommt vom Handy (falls Nova dort läuft) oder direkt von Claude
 * und wird vorgelesen. Kugel gedrückt halten: Status, eigener Claude-Key, Verlauf löschen.
 */
public class WatchActivity extends Activity {

    private static final int REQ_SPEECH = 1;

    private OrbView orb;
    private TextView title, status, answer;
    private ScrollView scroll;
    private WatchConfig cfg;
    private NovaBrain brain;
    private TextToSpeech tts;
    private boolean ttsReady, busy;
    private int gen;                                   // zählt Anfragen, damit abgebrochene Antworten nicht mehr erscheinen
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Handler ui = new Handler(Looper.getMainLooper());

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        cfg = new WatchConfig(this);
        brain = new NovaBrain(this, cfg);
        Wearable.getMessageClient(this).addListener(brain);
        buildUi();
        tts = new TextToSpeech(this, s -> {
            if (s != TextToSpeech.SUCCESS) return;
            int r = tts.setLanguage(Locale.GERMANY);
            ttsReady = r != TextToSpeech.LANG_MISSING_DATA && r != TextToSpeech.LANG_NOT_SUPPORTED;
        });
        tts.setOnUtteranceProgressListener(new UtteranceProgressListener() {
            @Override public void onStart(String id) {}
            @Override public void onDone(String id) { ui.post(() -> afterSpeech(id)); }
            @Override public void onError(String id) { ui.post(() -> afterSpeech(id)); }
        });
        loadPhoneConfig();
        if (android.os.Build.VERSION.SDK_INT >= 33
                && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != android.content.pm.PackageManager.PERMISSION_GRANTED)
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 2);   // für "Nova-Update bereit"
        if (getIntent().getBooleanExtra(WatchUpdate.EXTRA_INSTALL, false)) ui.postDelayed(this::installUpdate, 300);
        else if (saved == null) ui.postDelayed(this::listen, 400);      // App geöffnet -> gleich zuhören
    }

    @Override
    protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        if (i.getBooleanExtra(WatchUpdate.EXTRA_INSTALL, false)) installUpdate();
    }

    private boolean waitPermission;

    /** Vom Handy geschicktes Update installieren (Benachrichtigung "Nova-Update bereit" angetippt). */
    private void installUpdate() {
        if (!WatchUpdate.pending(this)) { status.setText("Kein Update vorhanden"); return; }
        String msg = WatchUpdate.install(this);
        waitPermission = msg != null && msg.startsWith("Einmalig");
        status.setText(msg == null ? "installiert Update …" : "Update");
        if (msg != null) { answer.setTextColor(Color.WHITE); answer.setText(msg); }
    }

    private int dp(float v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }

    private void buildUi() {
        int screenH = getResources().getDisplayMetrics().heightPixels;
        scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.rgb(2, 3, 10));
        scroll.setVerticalScrollBarEnabled(false);
        scroll.setFocusable(true);
        scroll.setFocusableInTouchMode(true);

        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setGravity(Gravity.CENTER_HORIZONTAL);
        col.setPadding(dp(22), dp(10), dp(22), dp(40));

        title = new TextView(this);
        title.setText(cfg.name().toUpperCase(Locale.GERMANY));
        title.setTextColor(Color.argb(150, 160, 200, 255));
        title.setTextSize(11);
        title.setLetterSpacing(0.3f);
        title.setGravity(Gravity.CENTER);
        col.addView(title);

        orb = new OrbView(this);
        orb.setOnClickListener(v -> onOrbTap());
        orb.setOnLongClickListener(v -> { showMenu(); return true; });
        col.addView(orb, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, (int) (screenH * 0.48f)));

        status = new TextView(this);
        status.setTextColor(Color.argb(170, 200, 210, 230));
        status.setTextSize(12);
        status.setGravity(Gravity.CENTER);
        status.setText("Tippen zum Sprechen");
        col.addView(status);

        TextView news = new TextView(this);                 // Update-Übersicht: was ist neu in Nova
        news.setText("Neu");
        news.setTextColor(Color.argb(200, 160, 200, 255));
        news.setTextSize(12);
        news.setGravity(Gravity.CENTER);
        news.setPadding(dp(14), dp(5), dp(14), dp(5));
        android.graphics.drawable.GradientDrawable bg = new android.graphics.drawable.GradientDrawable();
        bg.setCornerRadius(dp(12));
        bg.setStroke(dp(1), Color.argb(90, 160, 200, 255));
        news.setBackground(bg);
        news.setOnClickListener(v -> showNews());
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(6);
        col.addView(news, lp);

        answer = new TextView(this);
        answer.setTextColor(Color.WHITE);
        answer.setTextSize(15);
        answer.setGravity(Gravity.CENTER);
        answer.setPadding(0, dp(8), 0, 0);
        answer.setOnClickListener(v -> onOrbTap());
        col.addView(answer);

        scroll.addView(col);
        setContentView(scroll);
        scroll.requestFocus();                          // Drehkrone scrollt die Antwort
    }

    @Override
    protected void onResume() {
        super.onResume();
        orb.setRunning(true);
        loadPhoneConfig();
        if (waitPermission && getPackageManager().canRequestPackageInstalls()) {   // zurück aus "Aus dieser Quelle zulassen"
            waitPermission = false;
            ui.postDelayed(this::installUpdate, 300);
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        orb.setRunning(false);
    }

    @Override
    protected void onDestroy() {
        Wearable.getMessageClient(this).removeListener(brain);
        brain.cancel();
        worker.shutdownNow();
        if (tts != null) tts.shutdown();
        super.onDestroy();
    }

    /** Key, Name, Persönlichkeit und Gedächtnis vom Handy holen (das Handy legt sie in der Datenschicht ab). */
    private void loadPhoneConfig() {
        Wearable.getDataClient(this).getDataItems().addOnSuccessListener(buf -> {
            try {
                for (DataItem item : buf) {
                    if (!"/nova/config".equals(item.getUri().getPath())) continue;
                    String json = DataMapItem.fromDataItem(item).getDataMap().getString("json");
                    if (json != null) cfg.savePhone(json);
                }
            } finally {
                buf.release();
            }
            title.setText(cfg.name().toUpperCase(Locale.GERMANY));     // Name kann sich beim Abgleich ändern
        });
    }

    private void setState(OrbView.State s, String label) {
        orb.setState(s);
        if (label != null) status.setText(label);
        boolean active = s != OrbView.State.IDLE && s != OrbView.State.ERROR;
        if (active) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }

    private void onOrbTap() {
        if (busy || (tts != null && tts.isSpeaking())) stopAll();
        else listen();
    }

    private void stopAll() {
        gen++;
        brain.cancel();
        if (tts != null) tts.stop();
        busy = false;
        setState(OrbView.State.IDLE, "Tippen zum Sprechen");
    }

    private void listen() {
        if (busy || isFinishing()) return;
        Intent i = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "de-DE")
                .putExtra(RecognizerIntent.EXTRA_PROMPT, "Ja, Sir?");
        try {
            setState(OrbView.State.LISTENING, "hört zu");
            startActivityForResult(i, REQ_SPEECH);
        } catch (ActivityNotFoundException e) {
            setState(OrbView.State.IDLE, "Keine Spracheingabe – bitte tippen");
            typeQuestion();
        }
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        if (req != REQ_SPEECH) return;
        ArrayList<String> r = data == null ? null : data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS);
        String text = (res == RESULT_OK && r != null && !r.isEmpty()) ? r.get(0).trim() : "";
        if (text.isEmpty()) { setState(OrbView.State.IDLE, "Tippen zum Sprechen"); return; }
        ask(text);
    }

    private void typeQuestion() {
        EditText in = new EditText(this);
        in.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        in.setHint("Frage …");
        new AlertDialog.Builder(this).setView(in)
                .setPositiveButton("Fragen", (d, w) -> { String t = in.getText().toString().trim(); if (!t.isEmpty()) ask(t); })
                .setNegativeButton("Abbrechen", null).show();
    }

    private void ask(String text) {
        busy = true;
        final int my = ++gen;
        answer.setTextColor(Color.argb(200, 170, 190, 220));
        answer.setText("„" + text + "“");
        setState(OrbView.State.THINKING, "denkt nach");
        worker.execute(() -> {
            NovaBrain.Answer a = brain.ask(text, label -> ui.post(() -> { if (my == gen) status.setText(label); }));
            ui.post(() -> showAnswer(my, a));
        });
    }

    private void showAnswer(int my, NovaBrain.Answer a0) {
        if (my != gen || a0.cancelled) return;
        NovaBrain.Answer a = new NovaBrain.Answer(cfg.addr(a0.text), a0.via, a0.error, a0.cancelled);
        busy = false;
        answer.setTextColor(a.error ? Color.rgb(255, 150, 160) : Color.WHITE);
        answer.setText(a.text);
        scroll.smoothScrollTo(0, Math.max(0, answer.getTop() - orb.getHeight() / 2));
        buzz();
        String via = a.via.isEmpty() ? "" : " · " + a.via;
        if (ttsReady && !a.text.isEmpty()) {
            setState(a.error ? OrbView.State.ERROR : OrbView.State.SPEAKING, "spricht" + via);
            Bundle p = new Bundle();
            String say = forSpeech(a.text);
            int max = TextToSpeech.getMaxSpeechInputLength() - 1;      // längere Texte liest Android sonst gar nicht vor
            if (say.length() > max) say = say.substring(0, max);
            tts.speak(say, TextToSpeech.QUEUE_FLUSH, p, (a.error ? "err:" : "ok:") + my);
        } else {
            setState(a.error ? OrbView.State.ERROR : OrbView.State.IDLE, a.error ? "Fehler" : "Antwort" + via);
        }
    }

    /** Nach dem Vorlesen: endet die Antwort mit einer Frage, hört Nova gleich wieder zu. */
    private void afterSpeech(String id) {
        if (id == null || !id.endsWith(":" + gen) || busy) return;
        setState(OrbView.State.IDLE, "Tippen zum Sprechen");
        String t = answer.getText().toString().trim();
        if (id.startsWith("ok:") && t.endsWith("?") && !isFinishing() && hasWindowFocus()) ui.postDelayed(this::listen, 300);
    }

    private static String forSpeech(String t) {
        return t.replaceAll("https?://\\S+", "").replaceAll("[*_#`>|]", "").replaceAll("\\s+", " ").trim();
    }

    private void buzz() {
        try {
            Vibrator v = getSystemService(Vibrator.class);
            if (v != null) v.vibrate(VibrationEffect.createOneShot(35, VibrationEffect.DEFAULT_AMPLITUDE));
        } catch (Exception ignored) {}
    }

    /** Kugel gedrückt halten: Status, eigener Key, Verlauf löschen. */
    private void showMenu() {
        status.setText("prüfe Verbindung …");
        worker.execute(() -> {
            String phone = brain.phoneName();
            ui.post(() -> {
                if (!busy) status.setText("Tippen zum Sprechen");
                String msg = "Handy: " + (phone != null ? "verbunden (" + phone + ")" : "nicht erreichbar")
                        + "\nClaude-Key: " + cfg.keySource()
                        + "\nModell: " + cfg.model()
                        + (cfg.hasPhoneConfig() ? "" : "\n\nÖffne Nova einmal auf dem Handy, dann kommen Key und Einstellungen automatisch.");
                new AlertDialog.Builder(this).setTitle(cfg.name()).setMessage(msg)
                        .setPositiveButton("Key eingeben", (d, w) -> enterKey())
                        .setNeutralButton("Was ist neu", (d, w) -> showNews())
                        .setNegativeButton("Verlauf löschen", (d, w) -> { brain.clearHistory(); answer.setText(""); }).show();
            });
        });
    }

    /** Update-Übersicht: die letzten Nova-Versionen und was neu ist (Release-Texte von GitHub). */
    private void showNews() {
        ScrollView sv = new ScrollView(this);
        TextView tv = new TextView(this);
        tv.setTextColor(Color.rgb(220, 228, 245));
        tv.setTextSize(13);
        tv.setPadding(dp(18), dp(10), dp(18), dp(40));
        tv.setText("Lade …");
        sv.addView(tv);
        AlertDialog dlg = new AlertDialog.Builder(this).setTitle("Was ist neu").setView(sv)
                .setPositiveButton("Schließen", null).show();
        String installed = "";
        try { installed = getPackageManager().getPackageInfo(getPackageName(), 0).versionName; } catch (Exception ignored) {}
        final String inst = installed;
        final String repo = getString(R.string.nova_repo);
        new Thread(() -> {                                  // eigener Thread: eine laufende Frage blockiert die Liste nicht
            CharSequence t = NewsFeed.load(repo, inst);
            ui.post(() -> { if (dlg.isShowing()) { tv.setText(t); sv.scrollTo(0, 0); } });
        }).start();
    }

    private void enterKey() {
        EditText in = new EditText(this);
        in.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        in.setHint("sk-ant-…");
        in.setText(cfg.ownKey());
        new AlertDialog.Builder(this).setTitle("Claude-Key").setView(in)
                .setPositiveButton("Speichern", (d, w) -> cfg.setOwnKey(in.getText().toString()))
                .setNegativeButton("Abbrechen", null).show();
    }
}
