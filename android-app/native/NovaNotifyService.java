package de.nova.assistent;

import android.app.Notification;
import android.app.PendingIntent;
import android.app.RemoteInput;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.os.Parcelable;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.Iterator;
import java.util.LinkedList;
import java.util.List;
import java.util.Locale;
import org.json.JSONObject;

/**
 * Benachrichtigungszugriff: Nova kann neue Nachrichten (WhatsApp, Telegram, SMS, Mails …) vorlesen
 * und – nach Bestätigung – direkt aus der Benachrichtigung antworten.
 */
public class NovaNotifyService extends NotificationListenerService {
    static volatile NovaNotifyService inst;
    static final int MAX = 80;

    static final class Item {
        String key, pkg, app, title, text;
        long time;
        Notification.Action reply;
    }

    static final LinkedList<Item> recent = new LinkedList<>();

    static boolean running() { return inst != null; }

    static boolean enabled(Context c) {
        return androidx.core.app.NotificationManagerCompat.getEnabledListenerPackages(c).contains(c.getPackageName());
    }

    @Override public void onListenerConnected() {
        inst = this;
        try {
            StatusBarNotification[] act = getActiveNotifications();
            if (act != null) for (StatusBarNotification s : act) add(s);
        } catch (Exception ignored) {}
    }

    @Override public void onListenerDisconnected() { inst = null; }
    @Override public void onDestroy() { inst = null; super.onDestroy(); }

    @Override public void onNotificationPosted(StatusBarNotification s) { add(s); }

    private String appName(String pkg) {
        try {
            PackageManager pm = getPackageManager();
            return pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0)).toString();
        } catch (Exception e) { return pkg; }
    }

    private void add(StatusBarNotification s) {
        try {
            if (s == null || getPackageName().equals(s.getPackageName())) return;
            Notification n = s.getNotification();
            if (n == null || s.isOngoing() || (n.flags & Notification.FLAG_GROUP_SUMMARY) != 0) return;
            if (Notification.CATEGORY_TRANSPORT.equals(n.category) || Notification.CATEGORY_PROGRESS.equals(n.category)
                    || Notification.CATEGORY_SERVICE.equals(n.category)) return;
            Bundle x = n.extras;
            String title = str(x.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE));
            String who = str(x.getCharSequence(Notification.EXTRA_TITLE));
            String text = str(x.getCharSequence(Notification.EXTRA_BIG_TEXT));
            if (text.isEmpty()) text = str(x.getCharSequence(Notification.EXTRA_TEXT));
            Parcelable[] msgs = x.getParcelableArray(Notification.EXTRA_MESSAGES);   // Chat: letzte Nachricht mit Absender
            if (msgs != null && msgs.length > 0 && msgs[msgs.length - 1] instanceof Bundle) {
                Bundle m = (Bundle) msgs[msgs.length - 1];
                String t = str(m.getCharSequence("text"));
                CharSequence snd = m.getCharSequence("sender");
                if (!t.isEmpty()) text = (snd != null && title.length() > 0 ? snd + ": " : "") + t;
            }
            if (title.isEmpty()) title = who;
            if (title.isEmpty() && text.isEmpty()) return;
            Item it = new Item();
            it.key = s.getKey(); it.pkg = s.getPackageName(); it.app = appName(it.pkg);
            it.title = title; it.text = text; it.time = s.getPostTime();
            if (n.actions != null) for (Notification.Action a : n.actions) {
                if (a.getRemoteInputs() != null && a.getRemoteInputs().length > 0) { it.reply = a; break; }
            }
            synchronized (recent) {
                for (Iterator<Item> i = recent.iterator(); i.hasNext(); ) {
                    Item o = i.next();
                    if (o.key.equals(it.key) && o.text.equals(it.text)) i.remove();
                }
                recent.addFirst(it);
                while (recent.size() > MAX) recent.removeLast();
            }
        } catch (Exception ignored) {}
    }

    private static String str(CharSequence c) { return c == null ? "" : c.toString().trim(); }

    private static boolean matches(Item it, String q) {
        if (q == null || q.trim().isEmpty()) return true;
        String n = PhoneActions.norm(q);
        return PhoneActions.norm(it.app + " " + it.title + " " + it.pkg).contains(n);
    }

    /** wert: "neu" (seit dem letzten Vorlesen, Standard) oder "alle". ziel: App oder Person (optional). */
    static JSONObject list(Context c, String ziel, String wert) {
        if (!running()) return PhoneActions.result(false, "Dafür braucht Nova den Benachrichtigungszugriff: Nova-App ⚙ → "
                + "„Alle Rechte“ ganz unten → „Benachrichtigungen lesen“ einschalten.");
        android.content.SharedPreferences p = NovaCallService.prefs(c);
        long since = "alle".equals(PhoneActions.norm(wert)) ? 0 : p.getLong("notifSeen", 0);
        SimpleDateFormat f = new SimpleDateFormat("HH:mm", Locale.GERMAN);
        List<String> out = new ArrayList<>();
        synchronized (recent) {
            for (Item it : recent) {
                if (it.time <= since || !matches(it, ziel)) continue;
                String t = it.text.length() > 300 ? it.text.substring(0, 300) + "…" : it.text;
                out.add("- " + f.format(new Date(it.time)) + " " + it.app + (it.title.isEmpty() || it.title.equals(it.app) ? "" : " · " + it.title)
                        + ": " + t + (it.reply != null ? " [antworten möglich]" : ""));
                if (out.size() >= 15) break;
            }
        }
        p.edit().putLong("notifSeen", System.currentTimeMillis()).apply();
        if (out.isEmpty()) return PhoneActions.result(true, since > 0 ? "Keine neuen Benachrichtigungen." : "Keine Benachrichtigungen.");
        return PhoneActions.result(true, (since > 0 ? "Neue Benachrichtigungen:\n" : "Benachrichtigungen:\n") + String.join("\n", out));
    }

    /** Antwort direkt aus der Benachrichtigung senden (WhatsApp, Telegram, Signal, SMS …). */
    static JSONObject reply(Context c, String ziel, String text, boolean confirmed) {
        if (!running()) return list(c, ziel, "alle");
        if (text == null || text.trim().isEmpty()) return PhoneActions.result(false, "Was soll ich antworten? (text)");
        Item hit = null;
        synchronized (recent) {
            for (Item it : recent) if (it.reply != null && matches(it, ziel)) { hit = it; break; }
        }
        if (hit == null) return PhoneActions.result(false, "Keine Nachricht von „" + ziel + "“, auf die ich direkt antworten kann. "
                + "Sonst: whatsapp/sms mit ziel und text vorbereiten.");
        String who = hit.title.isEmpty() ? hit.app : hit.title + " (" + hit.app + ")";
        if (!confirmed) {
            NovaAccessService s = NovaAccessService.inst;
            if (s == null) return PhoneActions.result(false, "Zum Antworten muss die Bedienhilfe „Nova“ an sein (für die Sicherheitsabfrage am Handy).");
            if (!s.confirm("Antwort an " + who + " senden?\n„" + text + "“")) return PhoneActions.result(false, "Nicht gesendet – abgelehnt.");
        }
        try {
            Intent i = new Intent();
            Bundle b = new Bundle();
            for (RemoteInput ri : hit.reply.getRemoteInputs()) b.putCharSequence(ri.getResultKey(), text);
            RemoteInput.addResultsToIntent(hit.reply.getRemoteInputs(), i, b);
            hit.reply.actionIntent.send(c, 0, i);
            return PhoneActions.result(true, "Antwort an " + who + " gesendet.");
        } catch (PendingIntent.CanceledException e) {
            return PhoneActions.result(false, "Die Benachrichtigung ist nicht mehr da – Antworten geht nur, solange sie angezeigt wird.");
        }
    }
}
