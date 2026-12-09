package de.nova.assistent;

import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ActivityNotFoundException;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.net.Uri;
import android.provider.Settings;
import com.google.android.gms.wearable.Wearable;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/**
 * Update der Uhr-App über das Handy: Die Handy-App schickt die neue NovaWatch.apk per Bluetooth (Wear-Datenschicht),
 * die Uhr legt sie ab, meldet sich mit einer Benachrichtigung und installiert sie nach einem Tipp
 * (Android fragt dabei immer selbst nach – "Installieren").
 */
final class WatchUpdate {
    private WatchUpdate() {}

    static final String APK_PATH = "/nova/apk", VERSION = "/nova/version", VERSION_REPLY = "/nova/version_reply",
            STATUS = "/nova/update";
    static final String EXTRA_INSTALL = "nova_install_update";
    private static final String CHANNEL = "nova_update";
    private static final int NOTIFY_ID = 42;

    static File file(Context c) { return new File(c.getFilesDir(), "update.apk"); }

    static boolean pending(Context c) { return file(c).length() > 1024 * 1024; }

    static String version(Context c) {
        try { return c.getPackageManager().getPackageInfo(c.getPackageName(), 0).versionName; } catch (Exception e) { return ""; }
    }

    /** Status ans Handy melden (für die Anzeige in der Handy-App). */
    static void report(Context c, String state, String text) {
        String node = c.getSharedPreferences("nova_watch", Context.MODE_PRIVATE).getString("updateFrom", "");
        if (node.isEmpty()) return;
        try {
            byte[] b = new JSONObject().put("state", state).put("text", text).put("version", version(c))
                    .toString().getBytes(StandardCharsets.UTF_8);
            Wearable.getMessageClient(c).sendMessage(node, STATUS, b);
        } catch (Exception ignored) {}
    }

    /** APK ist angekommen: Benachrichtigung zum Installieren zeigen. */
    static void notifyReady(Context c) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null) return;
        nm.createNotificationChannel(new NotificationChannel(CHANNEL, "Nova-Updates", NotificationManager.IMPORTANCE_HIGH));
        Intent open = new Intent(c, WatchActivity.class).putExtra(EXTRA_INSTALL, true)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent pi = PendingIntent.getActivity(c, 1, open, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification n = new Notification.Builder(c, CHANNEL)
                .setSmallIcon(android.R.drawable.stat_sys_download_done)
                .setContentTitle("Nova-Update bereit")
                .setContentText("Tippen zum Installieren")
                .setContentIntent(pi).setAutoCancel(true).build();
        try { nm.notify(NOTIFY_ID, n); } catch (SecurityException ignored) {}   // Benachrichtigungen verboten
    }

    static void clearNotification(Context c) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(NOTIFY_ID);
    }

    /**
     * Installation starten (aus der sichtbaren Uhr-App heraus). Rückgabe: Hinweis für die Anzeige oder null,
     * wenn Android jetzt selbst den Installieren-Dialog zeigt.
     */
    static String install(Activity a) {
        clearNotification(a);
        File f = file(a);
        if (!pending(a)) return "Kein Update vorhanden.";
        if (!a.getPackageManager().canRequestPackageInstalls()) {
            try {
                a.startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + a.getPackageName())));
                report(a, "permission", "Auf der Uhr „Aus dieser Quelle zulassen“ einschalten, dann auf der Uhr nochmal Nova öffnen.");
                return "Einmalig erlauben: „Aus dieser Quelle zulassen“ einschalten, dann zurück zu Nova.";
            } catch (ActivityNotFoundException e) {
                report(a, "blocked", "Diese Uhr erlaubt keine Installation aus Apps – bitte am PC: python tablet/nova_tablet.py uhr");
                return "Diese Uhr erlaubt keine Installation aus Apps. Update bitte am PC: python tablet/nova_tablet.py uhr";
            }
        }
        try {
            PackageInstaller pi = a.getPackageManager().getPackageInstaller();
            PackageInstaller.SessionParams sp = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            sp.setAppPackageName(a.getPackageName());
            int id = pi.createSession(sp);
            try (PackageInstaller.Session s = pi.openSession(id)) {
                try (InputStream in = new FileInputStream(f); OutputStream out = s.openWrite("nova", 0, f.length())) {
                    byte[] buf = new byte[64 * 1024];
                    for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
                    s.fsync(out);
                }
                Intent done = new Intent(a, Result.class);
                PendingIntent p = PendingIntent.getBroadcast(a, id, done, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_MUTABLE);
                s.commit(p.getIntentSender());
            }
            report(a, "installing", "Uhr installiert das Update …");
            return null;
        } catch (Exception e) {
            report(a, "error", "Installation fehlgeschlagen: " + e.getMessage());
            return "Installation fehlgeschlagen: " + e.getMessage();
        }
    }

    /** Ergebnis der Installation (Android ruft das auf). */
    public static final class Result extends BroadcastReceiver {
        @Override
        public void onReceive(Context c, Intent i) {
            int st = i.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
            if (st == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                Intent confirm = i.getParcelableExtra(Intent.EXTRA_INTENT);
                if (confirm != null) {
                    confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                    try { c.startActivity(confirm); } catch (Exception e) {
                        report(c, "error", "Installieren-Dialog ließ sich nicht öffnen: " + e.getMessage());
                    }
                }
            } else if (st == PackageInstaller.STATUS_SUCCESS) {
                file(c).delete();
                report(c, "done", "Uhr-App aktualisiert.");
            } else {
                String msg = i.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
                if (st == PackageInstaller.STATUS_FAILURE_ABORTED) msg = "auf der Uhr abgebrochen";
                else if (st == PackageInstaller.STATUS_FAILURE_CONFLICT || st == PackageInstaller.STATUS_FAILURE_INCOMPATIBLE)
                    msg = "andere Signatur – Nova einmal auf der Uhr deinstallieren und per PC installieren";
                report(c, "error", "Update nicht installiert: " + msg);
            }
        }
    }
}
