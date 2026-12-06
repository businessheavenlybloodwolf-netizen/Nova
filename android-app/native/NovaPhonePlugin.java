package de.nova.assistent;

import android.Manifest;
import android.app.NotificationManager;
import android.app.role.RoleManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.provider.Settings;
import androidx.core.content.ContextCompat;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;
import org.json.JSONObject;

/** Handy-Steuerung durch Nova (App im Vordergrund) + Standard-Assistent. */
@CapacitorPlugin(name = "NovaPhone", permissions = {
        @Permission(strings = {Manifest.permission.READ_CONTACTS}, alias = "contacts"),
        @Permission(strings = {Manifest.permission.CALL_PHONE}, alias = "phone")})
public class NovaPhonePlugin extends Plugin {

    @PluginMethod
    public void run(PluginCall call) {
        String action = call.getString("action", "");
        JSObject args = call.getObject("args", new JSObject());
        new Thread(() -> {                         // nicht im UI-Thread: Bedienhilfe wartet ggf. auf Bestätigung
            JSONObject r = PhoneActions.run(getActivity(), action, args, false);
            JSObject out = new JSObject();
            out.put("ok", r.optBoolean("ok"));
            out.put("text", r.optString("text"));
            call.resolve(out);
        }).start();
    }

    @PluginMethod
    public void status(PluginCall call) {
        JSObject r = new JSObject();
        r.put("contacts", ContextCompat.checkSelfPermission(getContext(), Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED);
        r.put("phone", ContextCompat.checkSelfPermission(getContext(), Manifest.permission.CALL_PHONE) == PackageManager.PERMISSION_GRANTED);
        r.put("dnd", getContext().getSystemService(NotificationManager.class).isNotificationPolicyAccessGranted());
        boolean assistant = false;
        if (Build.VERSION.SDK_INT >= 29) {
            RoleManager rm = getContext().getSystemService(RoleManager.class);
            assistant = rm != null && rm.isRoleHeld(RoleManager.ROLE_ASSISTANT);
        }
        r.put("assistant", assistant);
        r.put("access", NovaAccessService.running());
        call.resolve(r);
    }

    /** Checkliste aller Rechte (heilt vorher, falls ADB-Rechte da sind). */
    @PluginMethod
    public void rights(PluginCall call) {
        Rights.heal(getContext());
        JSObject r = new JSObject();
        r.put("list", Rights.list(getContext()));
        r.put("adbBoot", NovaCallService.prefs(getContext()).getBoolean("adbBoot", true));
        r.put("sdk", Build.VERSION.SDK_INT);
        call.resolve(r);
    }

    /** Passende Android-Einstellung zu einem Punkt der Checkliste öffnen. */
    @PluginMethod
    public void openRight(PluginCall call) {
        String id = call.getString("id", "");
        if (id.equals("contacts") || id.equals("phone")) { requestPermissions(call); return; }
        Intent i = Rights.intent(getContext(), id);
        if (i == null) { call.reject("unbekannt"); return; }
        try {
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            getContext().startActivity(i);
            call.resolve();
        } catch (Exception e) {
            open(call, new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, android.net.Uri.parse("package:" + getContext().getPackageName())));
        }
    }

    @PluginMethod
    public void setAdbBoot(PluginCall call) {
        NovaCallService.prefs(getContext()).edit().putBoolean("adbBoot", Boolean.TRUE.equals(call.getBoolean("on", true))).apply();
        call.resolve();
    }

    @PluginMethod
    public void requestPermissions(PluginCall call) {
        requestPermissionForAliases(new String[]{"contacts", "phone"}, call, "permsCallback");
    }

    @PermissionCallback
    private void permsCallback(PluginCall call) {
        status(call);
    }

    private void open(PluginCall call, Intent i) {
        try {
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            getContext().startActivity(i);
            call.resolve();
        } catch (Exception e) {
            call.reject(e.getMessage());
        }
    }

    @PluginMethod
    public void openDndSettings(PluginCall call) {
        open(call, new Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS));
    }

    /** Android-Einstellung "Bedienungshilfen" (dort "Nova" einschalten). */
    @PluginMethod
    public void openAccessSettings(PluginCall call) {
        open(call, new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS));
    }

    /** App-Info von Nova (dort ⋮ → "Eingeschränkte Einstellungen zulassen", nötig bei Android 13+ für installierte APKs). */
    @PluginMethod
    public void openAppInfo(PluginCall call) {
        open(call, new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, android.net.Uri.parse("package:" + getContext().getPackageName())));
    }

    /** Android-Einstellung "Standard-Apps" -> "Digitaler Assistent" (dort Nova auswählen). */
    @PluginMethod
    public void openAssistantSettings(PluginCall call) {
        try {
            Intent i = new Intent(Settings.ACTION_VOICE_INPUT_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            getContext().startActivity(i);
            call.resolve();
        } catch (Exception e) {
            open(call, new Intent(Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS));
        }
    }

    /** Läuft diese Ansicht als Overlay (Assistenten-Knopf)? */
    @PluginMethod
    public void isAssist(PluginCall call) {
        JSObject r = new JSObject();
        r.put("assist", getActivity() instanceof AssistActivity);
        call.resolve(r);
    }

    /** Overlay ist bereit (durchsichtig umgestellt) -> einblenden. */
    @PluginMethod
    public void assistReady(PluginCall call) {
        if (getActivity() instanceof AssistActivity) getActivity().runOnUiThread(() -> ((AssistActivity) getActivity()).reveal());
        call.resolve();
    }

    /** Overlay schließen (bleibt im Hintergrund warm, damit es beim nächsten Mal sofort da ist). */
    @PluginMethod
    public void closeAssist(PluginCall call) {
        if (getActivity() instanceof AssistActivity) getActivity().runOnUiThread(() -> getActivity().moveTaskToBack(true));
        call.resolve();
    }

    /** Wurde Nova als Assistent gestartet (langes Drücken / Headset-Taste)? Wird beim Abfragen zurückgesetzt. */
    @PluginMethod
    public void takeAssist(PluginCall call) {
        android.content.SharedPreferences p = NovaCallService.prefs(getContext());
        long t = p.getLong("assistAt", 0);
        p.edit().remove("assistAt").apply();
        JSObject r = new JSObject();
        r.put("assist", t > 0 && System.currentTimeMillis() - t < 15000);
        call.resolve(r);
    }
}
