package de.nova.assistent;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Path;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.DisplayMetrics;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import org.json.JSONObject;

/**
 * Bedienungshilfe "Nova": damit kann Nova jede App bedienen – Bildschirm lesen, tippen, Text eingeben,
 * scrollen, Zurück/Startseite usw. Aktiv nur, wenn der Nutzer sie in den Android-Einstellungen einschaltet.
 * Riskante Knöpfe (Senden, Kaufen, Löschen …) fragt Nova vorher per Einblendung am Handy nach.
 */
public class NovaAccessService extends AccessibilityService {
    static volatile NovaAccessService inst;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final List<AccessibilityNodeInfo> last = new ArrayList<>();   // Nummern aus dem letzten "bildschirm"

    static boolean running() { return inst != null; }

    @Override protected void onServiceConnected() { inst = this; android.util.Log.i("NovaAccess", "Bedienhilfe aktiv"); }
    @Override public void onAccessibilityEvent(AccessibilityEvent e) {}
    @Override public void onInterrupt() {}
    @Override public boolean onUnbind(Intent i) { inst = null; return super.onUnbind(i); }
    @Override public void onDestroy() { inst = null; super.onDestroy(); }

    static final String RISKY = ".*\\b(senden|send|absenden|abschicken|kaufen|buy|bezahlen|zahlen|pay|bestellen|order|kostenpflichtig|"
            + "uberweisen|loschen|delete|entfernen|deinstallieren|uninstall|zurucksetzen|reset|abonnieren|subscribe|posten|post|"
            + "veroffentlichen|publish|teilen|share|anrufen|call|bestatigen|confirm|abmelden|logout)\\b.*";

    // ---------------- Bildschirm lesen ----------------
    private AccessibilityNodeInfo root() {
        AccessibilityNodeInfo r = getRootInActiveWindow();
        if (r == null) {
            try { Thread.sleep(400); } catch (InterruptedException ignored) {}
            r = getRootInActiveWindow();
        }
        return r;
    }

    private static String label(AccessibilityNodeInfo n) {
        CharSequence t = n.getText(), d = n.getContentDescription();
        String s = t != null && t.length() > 0 ? t.toString() : d != null ? d.toString() : "";
        if (s.isEmpty() && Build.VERSION.SDK_INT >= 26 && n.getHintText() != null) s = n.getHintText().toString();
        return s.replaceAll("\\s+", " ").trim();
    }

    private static boolean clickableUp(AccessibilityNodeInfo n) {
        for (AccessibilityNodeInfo p = n; p != null; p = p.getParent()) if (p.isClickable()) return true;
        return false;
    }

    private void collect(AccessibilityNodeInfo n, List<AccessibilityNodeInfo> out, int depth) {
        if (n == null || depth > 40 || out.size() > 400) return;
        if (n.isVisibleToUser()) {
            String l = label(n);
            if (!l.isEmpty() || n.isEditable() || n.isCheckable()) out.add(n);
        }
        for (int i = 0; i < n.getChildCount(); i++) collect(n.getChild(i), out, depth + 1);
    }

    private String appName(AccessibilityNodeInfo r) {
        if (r == null || r.getPackageName() == null) return "?";
        String pkg = r.getPackageName().toString();
        try {
            PackageManager pm = getPackageManager();
            return pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0)) + " (" + pkg + ")";
        } catch (Exception e) { return pkg; }
    }

    String screen(int maxChars) {
        AccessibilityNodeInfo r = root();
        if (r == null) return "Den Bildschirm kann ich gerade nicht lesen (gesperrt?).";
        List<AccessibilityNodeInfo> all = new ArrayList<>();
        collect(r, all, 0);
        synchronized (last) { last.clear(); last.addAll(all); }
        StringBuilder sb = new StringBuilder("App: " + appName(r) + "\n");
        for (int i = 0; i < all.size(); i++) {
            AccessibilityNodeInfo n = all.get(i);
            String l = label(n);
            if (l.length() > 80) l = l.substring(0, 80) + "…";
            String kind = n.isEditable() ? " (Eingabefeld" + (n.isFocused() ? ", aktiv" : "") + ")"
                    : n.isCheckable() ? (n.isChecked() ? " (Schalter: an)" : " (Schalter: aus)")
                    : clickableUp(n) ? " (Knopf)" : "";
            String line = "[" + (i + 1) + "] " + (l.isEmpty() ? "–" : l) + kind + "\n";
            if (sb.length() + line.length() > maxChars) { sb.append("… (weitere Einträge, ggf. scrollen)\n"); break; }
            sb.append(line);
        }
        return sb.toString().trim();
    }

    // ---------------- Elemente finden ----------------
    private AccessibilityNodeInfo find(String ziel, boolean editable) {
        String z = ziel == null ? "" : ziel.trim();
        if (z.matches("\\d{1,3}")) {
            int i = Integer.parseInt(z) - 1;
            synchronized (last) { if (i >= 0 && i < last.size()) return last.get(i); }
            return null;
        }
        String want = PhoneActions.norm(z);
        if (want.isEmpty()) return null;
        AccessibilityNodeInfo r = root();
        if (r == null) return null;
        List<AccessibilityNodeInfo> all = new ArrayList<>();
        collect(r, all, 0);
        AccessibilityNodeInfo best = null;
        int bestScore = 0;
        for (AccessibilityNodeInfo n : all) {
            if (editable && !n.isEditable()) continue;
            String l = PhoneActions.norm(label(n));
            String id = n.getViewIdResourceName() == null ? "" : PhoneActions.norm(n.getViewIdResourceName().replaceAll(".*/", "").replace('_', ' '));
            int s = l.equals(want) ? 6 : l.startsWith(want) ? 4 : l.contains(want) ? 3 : id.equals(want) ? 3 : id.contains(want) ? 2
                    : (!l.isEmpty() && want.contains(l) && l.length() > 2) ? 1 : 0;
            if (s > 0 && clickableUp(n)) s++;
            if (s > bestScore) { bestScore = s; best = n; }
        }
        return best;
    }

    private boolean tap(AccessibilityNodeInfo n, boolean longPress) {
        int act = longPress ? AccessibilityNodeInfo.ACTION_LONG_CLICK : AccessibilityNodeInfo.ACTION_CLICK;
        for (AccessibilityNodeInfo p = n; p != null; p = p.getParent()) {
            if ((longPress ? p.isLongClickable() : p.isClickable()) && p.performAction(act)) return true;
        }
        Rect b = new Rect();
        n.getBoundsInScreen(b);
        return gesture(b.exactCenterX(), b.exactCenterY(), b.exactCenterX(), b.exactCenterY(), longPress ? 700 : 60);
    }

    private boolean gesture(float x1, float y1, float x2, float y2, long ms) {
        Path p = new Path();
        p.moveTo(x1, y1);
        if (x1 != x2 || y1 != y2) p.lineTo(x2, y2);
        GestureDescription g = new GestureDescription.Builder().addStroke(new GestureDescription.StrokeDescription(p, 0, ms)).build();
        CountDownLatch l = new CountDownLatch(1);
        AtomicBoolean ok = new AtomicBoolean(false);
        main.post(() -> dispatchGesture(g, new GestureResultCallback() {
            @Override public void onCompleted(GestureDescription d) { ok.set(true); l.countDown(); }
            @Override public void onCancelled(GestureDescription d) { l.countDown(); }
        }, null));
        try { l.await(ms + 2000, TimeUnit.MILLISECONDS); } catch (InterruptedException ignored) {}
        return ok.get();
    }

    private String after(String text) {
        try { Thread.sleep(900); } catch (InterruptedException ignored) {}
        return text + "\n\nJetzt auf dem Bildschirm:\n" + screen(1800);
    }

    // ---------------- Nachfragen per Einblendung ----------------
    boolean confirm(String question) {
        CountDownLatch l = new CountDownLatch(1);
        AtomicBoolean ok = new AtomicBoolean(false);
        View[] box = new View[1];
        main.post(() -> {
            try {
                float dp = getResources().getDisplayMetrics().density;
                LinearLayout v = new LinearLayout(this);
                v.setOrientation(LinearLayout.VERTICAL);
                int pad = (int) (18 * dp);
                v.setPadding(pad, pad, pad, pad);
                GradientDrawable bg = new GradientDrawable();
                bg.setColor(Color.parseColor("#F00B1020"));
                bg.setCornerRadius(18 * dp);
                bg.setStroke((int) dp, Color.parseColor("#553AA8FF"));
                v.setBackground(bg);
                TextView t = new TextView(this);
                t.setText("Nova: " + question);
                t.setTextColor(Color.WHITE);
                t.setTextSize(17);
                v.addView(t);
                LinearLayout row = new LinearLayout(this);
                row.setGravity(Gravity.END);
                row.setPadding(0, (int) (12 * dp), 0, 0);
                Button no = new Button(this), yes = new Button(this);
                no.setText("Nein");
                yes.setText("Ja");
                yes.setTextColor(Color.parseColor("#02030A"));
                yes.setBackgroundColor(Color.parseColor("#3AA8FF"));
                no.setOnClickListener(x -> l.countDown());
                yes.setOnClickListener(x -> { ok.set(true); l.countDown(); });
                row.addView(no);
                row.addView(yes);
                v.addView(row);
                WindowManager.LayoutParams lp = new WindowManager.LayoutParams(WindowManager.LayoutParams.MATCH_PARENT,
                        WindowManager.LayoutParams.WRAP_CONTENT, WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE, PixelFormat.TRANSLUCENT);
                lp.gravity = Gravity.TOP;
                lp.y = (int) (60 * dp);
                lp.horizontalMargin = 0.03f;
                getSystemService(WindowManager.class).addView(v, lp);
                box[0] = v;
            } catch (Exception e) {
                android.util.Log.w("NovaAccess", "Einblendung", e);
                l.countDown();
            }
        });
        try { l.await(45, TimeUnit.SECONDS); } catch (InterruptedException ignored) {}
        main.post(() -> { try { if (box[0] != null) getSystemService(WindowManager.class).removeView(box[0]); } catch (Exception ignored) {} });
        return ok.get();
    }

    // ---------------- Aktionen ----------------
    JSONObject tapAction(String ziel, boolean longPress, boolean confirmed) {
        AccessibilityNodeInfo n = find(ziel, false);
        if (n == null) return PhoneActions.result(false, "\"" + ziel + "\" sehe ich auf dem Bildschirm nicht.\n\n" + screen(1800));
        String l = label(n);
        if (!confirmed && PhoneActions.norm(l + " " + ziel).matches(RISKY)) {
            if (!confirm("„" + (l.isEmpty() ? ziel : l) + "“ antippen?"))
                return PhoneActions.result(false, "Nicht angetippt – der Nutzer hat es nicht bestätigt.");
        }
        boolean ok = tap(n, longPress);
        return PhoneActions.result(ok, after((ok ? (longPress ? "Lange gedrückt: " : "Angetippt: ") : "Antippen hat nicht geklappt: ") + "„" + (l.isEmpty() ? ziel : l) + "“."));
    }

    JSONObject type(String text, String ziel) {
        AccessibilityNodeInfo n = ziel != null && !ziel.isEmpty() ? find(ziel, !ziel.matches("\\d{1,3}")) : null;
        AccessibilityNodeInfo r = root();
        if (n == null && r != null) n = r.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        if (n == null && r != null) {
            List<AccessibilityNodeInfo> all = new ArrayList<>();
            collect(r, all, 0);
            for (AccessibilityNodeInfo x : all) if (x.isEditable()) { n = x; break; }
        }
        if (n == null || !n.isEditable()) return PhoneActions.result(false, "Kein Eingabefeld gefunden.\n\n" + screen(1500));
        if (!n.isFocused()) n.performAction(AccessibilityNodeInfo.ACTION_CLICK);
        Bundle b = new Bundle();
        b.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text);
        boolean ok = n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, b);
        return PhoneActions.result(ok, after(ok ? "Eingegeben: „" + text + "“." : "Eingeben hat nicht geklappt."));
    }

    private AccessibilityNodeInfo biggestScrollable(AccessibilityNodeInfo n, AccessibilityNodeInfo best, int depth) {
        if (n == null || depth > 40) return best;
        if (n.isScrollable() && n.isVisibleToUser()) {
            Rect a = new Rect(), b = new Rect();
            n.getBoundsInScreen(a);
            if (best != null) best.getBoundsInScreen(b);
            if (best == null || a.width() * a.height() > b.width() * b.height()) best = n;
        }
        for (int i = 0; i < n.getChildCount(); i++) best = biggestScrollable(n.getChild(i), best, depth + 1);
        return best;
    }

    JSONObject scroll(String dir) {
        String w = PhoneActions.norm(dir);
        boolean back = w.contains("hoch") || w.contains("oben") || w.contains("up") || w.contains("zuruck") || w.contains("links") || w.contains("left");
        boolean horiz = w.contains("links") || w.contains("rechts") || w.contains("left") || w.contains("right");
        AccessibilityNodeInfo s = biggestScrollable(root(), null, 0);
        boolean ok = s != null && s.performAction(back ? AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD : AccessibilityNodeInfo.ACTION_SCROLL_FORWARD);
        if (!ok) {                                           // Wischgeste als Ersatz
            DisplayMetrics dm = getResources().getDisplayMetrics();
            float cx = dm.widthPixels / 2f, cy = dm.heightPixels / 2f, dy = dm.heightPixels * 0.3f, dx = dm.widthPixels * 0.35f;
            ok = horiz ? gesture(back ? cx - dx : cx + dx, cy, back ? cx + dx : cx - dx, cy, 350)
                       : gesture(cx, back ? cy - dy : cy + dy, cx, back ? cy + dy : cy - dy, 350);
        }
        return PhoneActions.result(ok, after(ok ? "Gescrollt (" + (back ? "zurück/hoch" : "weiter/runter") + ")." : "Scrollen hat nicht geklappt."));
    }

    JSONObject key(String v) {
        String w = PhoneActions.norm(v);
        int a;
        String name;
        if (w.contains("zuruck") || w.equals("back")) { a = GLOBAL_ACTION_BACK; name = "Zurück"; }
        else if (w.contains("home") || w.contains("start")) { a = GLOBAL_ACTION_HOME; name = "Startbildschirm"; }
        else if (w.contains("letzte") || w.contains("apps") || w.contains("recent") || w.contains("multitask")) { a = GLOBAL_ACTION_RECENTS; name = "Letzte Apps"; }
        else if (w.contains("schnell") || w.contains("quick")) { a = GLOBAL_ACTION_QUICK_SETTINGS; name = "Schnelleinstellungen"; }
        else if (w.contains("benachricht") || w.contains("notif")) { a = GLOBAL_ACTION_NOTIFICATIONS; name = "Benachrichtigungen"; }
        else if ((w.contains("sperr") || w.contains("lock")) && Build.VERSION.SDK_INT >= 28) { a = GLOBAL_ACTION_LOCK_SCREEN; name = "Bildschirm gesperrt"; }
        else if ((w.contains("screenshot") || w.contains("bildschirmfoto")) && Build.VERSION.SDK_INT >= 28) { a = GLOBAL_ACTION_TAKE_SCREENSHOT; name = "Bildschirmfoto"; }
        else if (w.contains("aus") || w.contains("power")) { a = GLOBAL_ACTION_POWER_DIALOG; name = "Ein/Aus-Menü"; }
        else return PhoneActions.result(false, "Unbekannte Taste: " + v + " (zurück, home, letzte apps, benachrichtigungen, schnelleinstellungen, sperren, screenshot).");
        boolean ok = performGlobalAction(a);
        if (!ok) return PhoneActions.result(false, name + " hat nicht geklappt.");
        return PhoneActions.result(true, a == GLOBAL_ACTION_LOCK_SCREEN || a == GLOBAL_ACTION_TAKE_SCREENSHOT ? name + " – erledigt." : after(name + " – erledigt."));
    }
}
