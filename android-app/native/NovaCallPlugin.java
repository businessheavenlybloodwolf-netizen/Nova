package de.nova.assistent;

import android.Manifest;
import android.app.NotificationManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;
import android.os.PowerManager;
import android.provider.Settings;
import androidx.core.app.NotificationManagerCompat;
import androidx.core.content.ContextCompat;
import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;
import org.json.JSONObject;

/** Schnittstelle der App zum Anruf-Dienst. */
@CapacitorPlugin(name = "NovaCall", permissions = {
        @Permission(strings = {Manifest.permission.POST_NOTIFICATIONS}, alias = "notifications")})
public class NovaCallPlugin extends Plugin {

    private SharedPreferences prefs() {
        return NovaCallService.prefs(getContext());
    }

    @PluginMethod
    public void configure(PluginCall call) {
        SharedPreferences.Editor e = prefs().edit();
        String server = call.getString("server", ""), rid = call.getString("rid", ""), key = call.getString("key", "");
        boolean enabled = Boolean.TRUE.equals(call.getBoolean("enabled", true)) && !server.isEmpty() && !rid.isEmpty() && !key.isEmpty();
        if (!rid.equals(prefs().getString("rid", ""))) e.remove("since");
        e.putString("server", server).putString("rid", rid).putString("key", key)
                .putInt("ring", call.getInt("ring", 45)).putBoolean("enabled", enabled).apply();
        Context c = getContext();
        Intent svc = new Intent(c, NovaCallService.class);
        try {
            if (enabled) ContextCompat.startForegroundService(c, svc); else c.stopService(svc);
        } catch (Exception ex) {
            call.reject("Dienst startet nicht: " + ex.getMessage());
            return;
        }
        status(call);
    }

    @PluginMethod
    public void status(PluginCall call) {
        Context c = getContext();
        JSObject r = new JSObject();
        r.put("enabled", prefs().getBoolean("enabled", false));
        r.put("notifications", NotificationManagerCompat.from(c).areNotificationsEnabled());
        boolean fs = true;
        if (Build.VERSION.SDK_INT >= 34) fs = c.getSystemService(NotificationManager.class).canUseFullScreenIntent();
        r.put("fullScreen", fs);
        PowerManager pm = c.getSystemService(PowerManager.class);
        r.put("battery", pm == null || pm.isIgnoringBatteryOptimizations(c.getPackageName()));
        call.resolve(r);
    }

    @PluginMethod
    public void requestNotifications(PluginCall call) {
        if (Build.VERSION.SDK_INT < 33 || getPermissionState("notifications") == PermissionState.GRANTED) {
            status(call);
            return;
        }
        requestPermissionForAlias("notifications", call, "notifCallback");
    }

    @PermissionCallback
    private void notifCallback(PluginCall call) {
        status(call);
    }

    @PluginMethod
    public void openFullScreenSettings(PluginCall call) {
        try {
            Intent i = Build.VERSION.SDK_INT >= 34
                    ? new Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, Uri.parse("package:" + getContext().getPackageName()))
                    : new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, getContext().getPackageName());
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            getContext().startActivity(i);
            call.resolve();
        } catch (Exception e) {
            call.reject(e.getMessage());
        }
    }

    @PluginMethod
    public void openBatterySettings(PluginCall call) {
        try {
            Intent i = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + getContext().getPackageName()));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            getContext().startActivity(i);
            call.resolve();
        } catch (Exception e) {
            call.reject(e.getMessage());
        }
    }

    /** Was ist gerade los? state = "answered" (über die Benachrichtigung angenommen) | "ringing" | null */
    @PluginMethod
    public void takeCall(PluginCall call) {
        SharedPreferences p = prefs();
        JSObject r = new JSObject();
        try {
            String answered = p.getString("answered", "");
            if (!answered.isEmpty()) {
                p.edit().remove("answered").remove("ringing").apply();
                r.put("state", "answered");
                r.put("call", new JSObject(answered));
            } else {
                String ringing = p.getString("ringing", "");
                if (!ringing.isEmpty() && System.currentTimeMillis() < p.getLong("ringingUntil", 0)) {
                    r.put("state", "ringing");
                    r.put("call", new JSObject(ringing));
                }
            }
        } catch (Exception ignored) {}
        call.resolve(r);
    }

    @PluginMethod
    public void answer(PluginCall call) {
        getContext().getSystemService(NotificationManager.class).cancel(NovaCallService.ID_CALL);
        SharedPreferences p = prefs();
        String ringing = p.getString("ringing", "");
        p.edit().remove("ringing").remove("answered").apply();
        JSObject r = new JSObject();
        try { if (!ringing.isEmpty()) r.put("call", new JSObject(ringing)); } catch (Exception ignored) {}
        call.resolve(r);
    }

    /** Klingeln auf diesem Handy testen (ohne PC). */
    @PluginMethod
    public void testRing(PluginCall call) {
        try {
            JSONObject c = new JSONObject();
            c.put("id", "lokal-" + System.currentTimeMillis());
            c.put("text", call.getString("text", "Das ist ein Testanruf. Wenn Sie mich hören, funktioniert alles."));
            c.put("reason", "Test");
            c.put("name", call.getString("name", "Nova"));
            c.put("local", true);
            NovaCallService.showCall(getContext(), c);
            call.resolve();
        } catch (Exception e) {
            call.reject(e.getMessage());
        }
    }

    @PluginMethod
    public void decline(PluginCall call) {
        Intent i = new Intent(getContext(), NovaCallReceiver.class).setAction(NovaCallService.ACTION_DECLINE);
        getContext().sendBroadcast(i);
        call.resolve();
    }
}
