package de.nova.assistent;

import android.Manifest;
import android.app.NotificationManager;
import android.app.role.RoleManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.PowerManager;
import android.provider.Settings;
import androidx.core.app.NotificationManagerCompat;
import androidx.core.content.ContextCompat;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Alle Rechte auf einen Blick + "ADB-Rechte": Wurde Nova per ADB einmalig WRITE_SECURE_SETTINGS gegeben
 * (am PC: ⚙ → Handy per ADB → Rechte übertragen), hält die App Bedienhilfe und Benachrichtigungszugriff selbst an
 * und schaltet nach einem Neustart das WLAN-Debugging wieder ein, damit der PC sich neu verbinden kann.
 */
final class Rights {
    private Rights() {}

    static String accessComponent(Context c) { return c.getPackageName() + "/" + NovaAccessService.class.getName(); }
    static String notifyComponent(Context c) { return c.getPackageName() + "/" + NovaNotifyService.class.getName(); }

    static boolean adb(Context c) {
        return ContextCompat.checkSelfPermission(c, "android.permission.WRITE_SECURE_SETTINGS") == PackageManager.PERMISSION_GRANTED;
    }

    static boolean has(Context c, String perm) {
        return ContextCompat.checkSelfPermission(c, perm) == PackageManager.PERMISSION_GRANTED;
    }

    private static boolean addToList(Context c, String key, String comp) {
        String cur = Settings.Secure.getString(c.getContentResolver(), key);
        if (cur != null && (":" + cur + ":").contains(":" + comp + ":")) return false;
        Settings.Secure.putString(c.getContentResolver(), key, cur == null || cur.isEmpty() ? comp : cur + ":" + comp);
        return true;
    }

    /** Mit ADB-Rechten: Bedienhilfe + Benachrichtigungszugriff selbst wieder einschalten (z. B. nach Update/Neustart). */
    static void heal(Context c) {
        if (!adb(c)) return;
        try {
            if (!NovaAccessService.running() && addToList(c, "enabled_accessibility_services", accessComponent(c)))
                Settings.Secure.putInt(c.getContentResolver(), "accessibility_enabled", 1);
        } catch (Exception ignored) {}
        try {
            if (!NovaNotifyService.enabled(c)) addToList(c, "enabled_notification_listeners", notifyComponent(c));
        } catch (Exception ignored) {}
    }

    /** WLAN-Debugging einschalten (Android 11+), damit der PC per ADB verbinden kann. */
    static JSONObject adbWifi(Context c, boolean on) {
        if (!adb(c)) return PhoneActions.result(false, "Dafür braucht Nova einmalig die ADB-Rechte (am PC: ⚙ → Handy per ADB → Rechte übertragen).");
        try {
            if (on) Settings.Global.putInt(c.getContentResolver(), "development_settings_enabled", 1);
            Settings.Global.putInt(c.getContentResolver(), "adb_wifi_enabled", on ? 1 : 0);
            return PhoneActions.result(true, on ? "WLAN-Debugging ist an." : "WLAN-Debugging ist aus.");
        } catch (Exception e) {
            return PhoneActions.result(false, "WLAN-Debugging ließ sich nicht schalten: " + e.getMessage());
        }
    }

    /** Standort an/aus (geht mit ADB-Rechten auch unterwegs ohne PC). */
    static JSONObject location(Context c, String wert) {
        if (!adb(c)) return null;
        boolean on = !PhoneActions.norm(wert).matches("aus|off|0|false");
        try {
            Settings.Secure.putInt(c.getContentResolver(), Settings.Secure.LOCATION_MODE,
                    on ? Settings.Secure.LOCATION_MODE_HIGH_ACCURACY : Settings.Secure.LOCATION_MODE_OFF);
            return PhoneActions.result(true, on ? "Standort ist an." : "Standort ist aus.");
        } catch (Exception e) { return null; }
    }

    private static JSONObject item(String id, String label, boolean ok, String hint) throws Exception {
        JSONObject o = new JSONObject();
        o.put("id", id); o.put("label", label); o.put("ok", ok); o.put("hint", hint);
        return o;
    }

    /** Checkliste: id, Bezeichnung, erfüllt?, was es bringt. */
    static JSONArray list(Context c) {
        JSONArray a = new JSONArray();
        try {
            NotificationManager nm = c.getSystemService(NotificationManager.class);
            PowerManager pm = c.getSystemService(PowerManager.class);
            boolean assistant = false;
            if (Build.VERSION.SDK_INT >= 29) {
                RoleManager rm = c.getSystemService(RoleManager.class);
                assistant = rm != null && rm.isRoleHeld(RoleManager.ROLE_ASSISTANT);
            }
            boolean fs = Build.VERSION.SDK_INT < 34 || nm.canUseFullScreenIntent();
            a.put(item("access", "Bedienhilfe „Nova“", NovaAccessService.running(), "jede App bedienen: tippen, schreiben, wischen"));
            a.put(item("notify", "Benachrichtigungen lesen", NovaNotifyService.enabled(c), "neue Nachrichten vorlesen und beantworten"));
            a.put(item("contacts", "Kontakte", has(c, Manifest.permission.READ_CONTACTS), "„Ruf Mama an“"));
            a.put(item("phone", "Direkt anrufen", has(c, Manifest.permission.CALL_PHONE), "Anrufe ohne Wähl-Bildschirm"));
            a.put(item("post", "Benachrichtigungen zeigen", NotificationManagerCompat.from(c).areNotificationsEnabled(), "Hinweise und Anrufe von Nova"));
            a.put(item("fullscreen", "Vollbild-Anrufe", fs, "Nova klingelt auch auf dem Sperrbildschirm"));
            a.put(item("dnd", "Lautlos-Zugriff", nm.isNotificationPolicyAccessGranted(), "„Nicht stören“ und ganz lautlos"));
            a.put(item("battery", "Akku nicht einschränken", pm == null || pm.isIgnoringBatteryOptimizations(c.getPackageName()),
                    "Nova schläft im Hintergrund nicht ein"));
            a.put(item("assistant", "Standard-Assistent", assistant, "Taste lang drücken öffnet Nova"));
            a.put(item("adb", "ADB-Rechte (vom PC)", adb(c), "hält alles von selbst an, Standort schalten, PC-Steuerung per ADB"));
        } catch (Exception ignored) {}
        return a;
    }

    /** Intent für die passende Android-Einstellung (null = Laufzeit-Berechtigung, fragt die App selbst). */
    static Intent intent(Context c, String id) {
        Uri pkg = Uri.parse("package:" + c.getPackageName());
        switch (id) {
            case "access": return new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS);
            case "notify":
                if (Build.VERSION.SDK_INT >= 30)
                    return new Intent(Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS)
                            .putExtra(Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME,
                                    new android.content.ComponentName(c, NovaNotifyService.class).flattenToString());
                return new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS);
            case "post": return new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, c.getPackageName());
            case "fullscreen": return Build.VERSION.SDK_INT >= 34 ? new Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, pkg)
                    : new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, pkg);
            case "dnd": return new Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS);
            case "battery": return new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, pkg);
            case "assistant": return new Intent(Settings.ACTION_VOICE_INPUT_SETTINGS);
            case "restricted": return new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, pkg);
            default: return null;
        }
    }
}
