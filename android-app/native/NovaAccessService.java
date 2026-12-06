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

    String screen(int maxChars) { return screen(maxChars, false); }

    /** pos = true: zu jedem Element die Mitte in Pixeln (für ziehen/tippen an Koordinaten). */
    String screen(int maxChars, boolean pos) {
        AccessibilityNodeInfo r = root();
        if (r == null) return "Den Bildschirm kann ich gerade nicht lesen (gesperrt?).";
        List<AccessibilityNodeInfo> all = new ArrayList<>();
        collect(r, all, 0);
        synchronized (last) { last.clear(); last.addAll(all); }
        DisplayMetrics dm = getResources().getDisplayMetrics();
        StringBuilder sb = new StringBuilder("App: " + appName(r) + (pos ? " · Bildschirm " + dm.widthPixels + "x" + dm.heightPixels : "") + "\n");
        for (int i = 0; i < all.size(); i++) {
            AccessibilityNodeInfo n = all.get(i);
            String l = label(n);
            if (l.length() > 80) l = l.substring(0, 80) + "…";
            String kind = n.isEditable() ? " (Eingabefeld" + (n.isFocused() ? ", aktiv" : "") + ")"
                    : n.isCheckable() ? (n.isChecked() ? " (Schalter: an)" : " (Schalter: aus)")
                    : clickableUp(n) ? " (Knopf)" : "";
            String at = "";
            if (pos) { Rect b = new Rect(); n.getBoundsInScreen(b); at = " @" + b.centerX() + "," + b.centerY(); }
            String line = "[" + (i + 1) + "] " + (l.isEmpty() ? "–" : l) + kind + at + "\n";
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
        float[] xy = coords(ziel);
        if (xy != null) {                                      // freie Stelle (x,y in Pixeln oder Prozent)
            boolean ok = gesture(xy[0], xy[1], xy[0], xy[1], longPress ? 700 : 60);
            return PhoneActions.result(ok, after((ok ? "Getippt bei " : "Tippen hat nicht geklappt bei ") + (int) xy[0] + "," + (int) xy[1] + "."));
        }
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

    // ---------------- Freie Hand: ziehen, wischen ----------------
    /** "540,1200" (Pixel) oder "50%,80%" (Prozent vom Bildschirm) -> Punkt, sonst null. */
    float[] coords(String spec) {
        if (spec == null) return null;
        java.util.regex.Matcher m = java.util.regex.Pattern.compile("^\\s*(\\d+(?:\\.\\d+)?)(%?)\\s*[,;x ]\\s*(\\d+(?:\\.\\d+)?)(%?)\\s*$").matcher(spec);
        if (!m.find()) return null;
        DisplayMetrics dm = getResources().getDisplayMetrics();
        float x = Float.parseFloat(m.group(1)), y = Float.parseFloat(m.group(3));
        if (!m.group(2).isEmpty()) x = dm.widthPixels * x / 100f;
        if (!m.group(4).isEmpty()) y = dm.heightPixels * y / 100f;
        return new float[]{Math.min(x, dm.widthPixels - 1), Math.min(y, dm.heightPixels - 1)};
    }

    private float[] point(String spec, String[] labelOut) {
        float[] xy = coords(spec);
        if (xy != null) return xy;
        AccessibilityNodeInfo n = find(spec, false);
        if (n == null) return null;
        Rect b = new Rect();
        n.getBoundsInScreen(b);
        if (labelOut != null) labelOut[0] = label(n);
        return new float[]{b.exactCenterX(), b.exactCenterY()};
    }

    /** Richtung (oben/unten/links/rechts) vom Startpunkt aus: bis kurz vor den Rand (z. B. Symbol auf die nächste Seite). */
    private float[] direction(String w, float[] from) {
        String d = PhoneActions.norm(w);
        DisplayMetrics dm = getResources().getDisplayMetrics();
        float m = 12 * dm.density;
        if (d.matches(".*\\b(rechts|right)\\b.*")) return new float[]{dm.widthPixels - m, from[1]};
        if (d.matches(".*\\b(links|left)\\b.*")) return new float[]{m, from[1]};
        if (d.matches(".*\\b(oben|hoch|up)\\b.*")) return new float[]{from[0], dm.heightPixels * 0.12f};
        if (d.matches(".*\\b(unten|runter|down)\\b.*")) return new float[]{from[0], dm.heightPixels * 0.88f};
        return null;
    }

    private boolean dispatchWait(GestureDescription.StrokeDescription st, long ms) {
        GestureDescription g = new GestureDescription.Builder().addStroke(st).build();
        CountDownLatch l = new CountDownLatch(1);
        AtomicBoolean ok = new AtomicBoolean(false);
        main.post(() -> dispatchGesture(g, new GestureResultCallback() {
            @Override public void onCompleted(GestureDescription d) { ok.set(true); l.countDown(); }
            @Override public void onCancelled(GestureDescription d) { l.countDown(); }
        }, null));
        try { l.await(ms + 2000, TimeUnit.MILLISECONDS); } catch (InterruptedException ignored) {}
        return ok.get();
    }

    /** Gedrückt halten, langsam ziehen, am Ziel kurz halten, loslassen (wie mit dem Finger).
     *  Die Bewegung läuft in kleinen Stücken (Launcher erkennen sonst kein Ziehen). */
    private boolean dragGesture(float x1, float y1, float x2, float y2, long hold, long endHold) {
        float d = getResources().getDisplayMetrics().density;
        Path p1 = new Path(); p1.moveTo(x1, y1); p1.lineTo(x1 + 1, y1 + 1);            // minimal bewegen, aber unter der Wischschwelle
        GestureDescription.StrokeDescription st = new GestureDescription.StrokeDescription(p1, 0, hold, true);
        if (!dispatchWait(st, hold)) { android.util.Log.w("NovaAccess", "Ziehen: Halten abgebrochen"); return false; }
        float sx = x1 + 1, sy = y1 + 1;
        int steps = 3;                                                        // wenige, längere Abschnitte
        long seg = Math.max(250, (long) (Math.hypot(x2 - sx, y2 - sy) / d * 1.2 / steps));
        for (int i = 1; i <= steps; i++) {
            float nx = sx + (x2 - sx) / (steps - i + 1), ny = sy + (y2 - sy) / (steps - i + 1);
            Path p = new Path(); p.moveTo(sx, sy); p.lineTo(nx, ny);
            st = st.continueStroke(p, 0, seg, true);
            if (!dispatchWait(st, seg)) {
                android.util.Log.w("NovaAccess", "Ziehen: Abschnitt " + i + " abgebrochen");
                gesture(nx, ny, nx, ny, 50);                                  // hängenden Finger lösen
                return false;
            }
            sx = nx; sy = ny;
        }
        Path p3 = new Path(); p3.moveTo(sx, sy); p3.lineTo(sx + 1, sy);
        st = st.continueStroke(p3, 0, endHold, false);
        boolean ok = dispatchWait(st, endHold);
        android.util.Log.i("NovaAccess", "Ziehen " + (int) x1 + "," + (int) y1 + " -> " + (int) x2 + "," + (int) y2 + " ok=" + ok);
        return ok;
    }

    /** ziel = was (Element-Nummer/Text oder x,y), wert = wohin (Element, x,y oder Richtung). */
    JSONObject drag(String ziel, String wert, boolean confirmed) {
        String[] fromL = {ziel}, toL = {wert};
        float[] a = point(ziel, fromL);
        if (a == null) return PhoneActions.result(false, "\"" + ziel + "\" sehe ich nicht.\n\n" + screen(1800, true));
        float[] b = direction(wert, a);
        if (b == null) b = point(wert, toL);
        if (b == null) return PhoneActions.result(false, "Wohin? \"" + wert + "\" sehe ich nicht (Element, x,y oder links/rechts/oben/unten).\n\n" + screen(1800, true));
        if (!confirmed && PhoneActions.norm(toL[0] + " " + wert).matches(RISKY)) {
            if (!confirm("„" + fromL[0] + "“ auf „" + toL[0] + "“ ziehen?"))
                return PhoneActions.result(false, "Nicht verschoben – der Nutzer hat es nicht bestätigt.");
        }
        boolean edge = direction(wert, a) != null && PhoneActions.norm(wert).matches(".*\\b(rechts|links|right|left)\\b.*");
        boolean ok = dragGesture(a[0], a[1], b[0], b[1], 900, edge ? 1500 : 450);   // am Rand halten = nächste Seite
        return PhoneActions.result(ok, after(ok ? "Verschoben: „" + fromL[0] + "“ → „" + toL[0] + "“." : "Ziehen hat nicht geklappt."));
    }

    /** Schnelles Wischen (z. B. Benachrichtigung wegwischen, Seite blättern, Story weiter). */
    JSONObject swipe(String ziel, String wert) {
        DisplayMetrics dm = getResources().getDisplayMetrics();
        float[] a = ziel == null || ziel.isEmpty() ? new float[]{dm.widthPixels / 2f, dm.heightPixels / 2f} : point(ziel, null);
        if (a == null) return PhoneActions.result(false, "\"" + ziel + "\" sehe ich nicht.\n\n" + screen(1800, true));
        float[] b = coords(wert);
        if (b == null) {
            String d = PhoneActions.norm(wert);
            float dx = dm.widthPixels * 0.4f, dy = dm.heightPixels * 0.3f;
            if (d.matches(".*\\b(rechts|right)\\b.*")) b = new float[]{a[0] + dx, a[1]};
            else if (d.matches(".*\\b(links|left)\\b.*")) b = new float[]{a[0] - dx, a[1]};
            else if (d.matches(".*\\b(oben|hoch|up)\\b.*")) b = new float[]{a[0], a[1] - dy};
            else if (d.matches(".*\\b(unten|runter|down)\\b.*")) b = new float[]{a[0], a[1] + dy};
            else return PhoneActions.result(false, "Richtung: links, rechts, oben oder unten (oder Ziel x,y).");
        }
        b[0] = Math.max(1, Math.min(b[0], dm.widthPixels - 1));
        b[1] = Math.max(1, Math.min(b[1], dm.heightPixels - 1));
        boolean ok = gesture(a[0], a[1], b[0], b[1], 250);
        return PhoneActions.result(ok, after(ok ? "Gewischt." : "Wischen hat nicht geklappt."));
    }

    // ---------------- Bedienhilfe-Aktionen eines Elements (Verschieben, Entfernen, App-Info, Nach oben …) ----------------
    private static String actionName(AccessibilityNodeInfo.AccessibilityAction a) {
        if (a.getLabel() != null && a.getLabel().length() > 0) return a.getLabel().toString();
        int id = a.getId();
        if (id == AccessibilityNodeInfo.ACTION_CLICK) return "antippen";
        if (id == AccessibilityNodeInfo.ACTION_LONG_CLICK) return "lange drücken";
        if (id == AccessibilityNodeInfo.ACTION_SCROLL_FORWARD) return "weiter scrollen";
        if (id == AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD) return "zurück scrollen";
        if (id == AccessibilityNodeInfo.ACTION_EXPAND) return "ausklappen";
        if (id == AccessibilityNodeInfo.ACTION_COLLAPSE) return "einklappen";
        if (id == AccessibilityNodeInfo.ACTION_DISMISS) return "schließen";
        if (id == AccessibilityNodeInfo.ACTION_COPY) return "kopieren";
        if (id == AccessibilityNodeInfo.ACTION_CUT) return "ausschneiden";
        if (id == AccessibilityNodeInfo.ACTION_PASTE) return "einfügen";
        if (Build.VERSION.SDK_INT >= 34) {
            if (id == android.R.id.accessibilityActionDragStart) return "ziehen starten";
            if (id == android.R.id.accessibilityActionDragDrop) return "hier ablegen";
            if (id == android.R.id.accessibilityActionDragCancel) return "ziehen abbrechen";
        }
        return null;                                                          // Fokus, Auswahl usw. nicht anzeigen
    }

    private static List<AccessibilityNodeInfo.AccessibilityAction> actionsUp(AccessibilityNodeInfo n) {
        List<AccessibilityNodeInfo.AccessibilityAction> out = new ArrayList<>();
        int depth = 0;
        for (AccessibilityNodeInfo p = n; p != null && depth < 3; p = p.getParent(), depth++)
            for (AccessibilityNodeInfo.AccessibilityAction a : p.getActionList()) if (actionName(a) != null) out.add(a);
        return out;
    }

    /** wert leer: Aktionen auflisten; sonst die passende ausführen (z. B. "Verschieben", "Entfernen", "Nach oben"). */
    JSONObject elementAction(String ziel, String wert, boolean confirmed) {
        AccessibilityNodeInfo n = find(ziel, false);
        if (n == null) return PhoneActions.result(false, "\"" + ziel + "\" sehe ich nicht.\n\n" + screen(1800));
        String l = label(n).isEmpty() ? ziel : label(n);
        if (wert == null || wert.trim().isEmpty()) {
            StringBuilder b = new StringBuilder("Aktionen für „" + l + "“:");
            for (AccessibilityNodeInfo.AccessibilityAction a : actionsUp(n)) b.append("\n- ").append(actionName(a));
            return PhoneActions.result(true, b.toString());
        }
        String want = PhoneActions.norm(wert);
        int depth = 0;
        for (AccessibilityNodeInfo p = n; p != null && depth < 3; p = p.getParent(), depth++) {
            for (AccessibilityNodeInfo.AccessibilityAction a : p.getActionList()) {
                String nm = actionName(a);
                if (nm == null || !PhoneActions.norm(nm).contains(want)) continue;
                if (!confirmed && PhoneActions.norm(nm).matches(RISKY) && !confirm("„" + l + "“: " + nm + "?"))
                    return PhoneActions.result(false, "Nicht ausgeführt – der Nutzer hat es nicht bestätigt.");
                boolean ok = p.performAction(a.getId());
                return PhoneActions.result(ok, after((ok ? "Ausgeführt: " : "Hat nicht geklappt: ") + nm + " (" + l + ")."));
            }
        }
        StringBuilder b = new StringBuilder("Die Aktion „" + wert + "“ gibt es für „" + l + "“ nicht. Möglich:");
        for (AccessibilityNodeInfo.AccessibilityAction a : actionsUp(n)) b.append("\n- ").append(actionName(a));
        return PhoneActions.result(false, b.toString());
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
