package de.nova.assistent;

import android.Manifest;
import android.app.AlarmManager;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ContentResolver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.database.Cursor;
import android.hardware.camera2.CameraManager;
import android.media.AudioManager;
import android.net.Uri;
import android.os.BatteryManager;
import android.os.SystemClock;
import android.provider.AlarmClock;
import android.provider.ContactsContract;
import android.view.KeyEvent;
import androidx.core.app.NotificationCompat;
import androidx.core.content.ContextCompat;
import java.text.Normalizer;
import java.util.List;
import java.util.Locale;
import org.json.JSONObject;

/**
 * Was Nova auf dem Handy tun kann. Wird aus der App (im Vordergrund) und vom Anruf-Dienst (Befehle vom PC,
 * im Hintergrund) benutzt. Im Hintergrund darf Android keine Apps/Fenster öffnen – dann erscheint eine
 * Benachrichtigung zum Antippen.
 */
final class PhoneActions {
    private PhoneActions() {}

    static String norm(String s) {
        if (s == null) return "";
        String n = Normalizer.normalize(s.toLowerCase(Locale.GERMAN), Normalizer.Form.NFD).replaceAll("\\p{M}", "");
        return n.replaceAll("[^a-z0-9 ]", " ").replaceAll("\\s+", " ").trim();
    }

    static JSONObject result(boolean ok, String text) {
        JSONObject r = new JSONObject();
        try { r.put("ok", ok); r.put("text", text); } catch (Exception ignored) {}
        return r;
    }

    /** Aktion ausführen. background = true: vom Dienst aus (Fenster nur per Benachrichtigung). */
    static JSONObject run(Context c, String action, JSONObject a, boolean background) {
        try {
            switch (action) {
                case "app_oeffnen": return openApp(c, a.optString("ziel"), background);
                case "anrufen": return call(c, a.optString("ziel"), background);
                case "sms": return sms(c, a.optString("ziel"), a.optString("text"), background);
                case "whatsapp": return whatsapp(c, a.optString("ziel"), a.optString("text"), background);
                case "wecker": return alarm(c, a.optString("zeit"), a.optString("text", "Nova"), background);
                case "timer": return timer(c, a.optInt("sekunden", 60), a.optString("text", "Nova"), background);
                case "navigation": return launch(c, new Intent(Intent.ACTION_VIEW, Uri.parse("google.navigation:q=" + Uri.encode(a.optString("ziel")))),
                        "Navigation nach " + a.optString("ziel"), background,
                        new Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=" + Uri.encode(a.optString("ziel")))));
                case "webseite": {
                    String u = a.optString("ziel");
                    if (!u.matches("(?i)^https?://.*")) u = "https://www.google.com/search?q=" + Uri.encode(u);
                    return launch(c, new Intent(Intent.ACTION_VIEW, Uri.parse(u)), "Webseite öffnen", background, null);
                }
                case "lautstaerke": return volume(c, a.optString("wert"));
                case "klingelmodus": return ringer(c, a.optString("wert"));
                case "taschenlampe": return torch(c, a.optString("wert"));
                case "musik": return media(c, a.optString("wert"));
                case "medien": return mediaSearch(c, a.optString("ziel"), a.optString("wert"), background);
                case "akku": return battery(c);
                case "einstellungen": {
                    if (norm(a.optString("ziel")).contains("standort") && !a.optString("wert").isEmpty()) {
                        JSONObject r = Rights.location(c, a.optString("wert"));      // mit ADB-Rechten direkt schalten
                        if (r != null) return r;
                    }
                    return settings(c, a.optString("ziel", a.optString("wert")), background);
                }
                case "benachrichtigungen": return NovaNotifyService.list(c, a.optString("ziel"), a.optString("wert"));
                case "antworten": return NovaNotifyService.reply(c, a.optString("ziel"), a.optString("text"), a.optBoolean("bestaetigt", false));
                case "adb_wlan": return Rights.adbWifi(c, !norm(a.optString("wert")).matches("aus|off|0"));
                case "rechte": {
                    StringBuilder b = new StringBuilder("Rechte der Nova-App:");
                    org.json.JSONArray l = Rights.list(c);
                    for (int i = 0; i < l.length(); i++) {
                        JSONObject o = l.optJSONObject(i);
                        b.append("\n").append(o.optBoolean("ok") ? "✓ " : "✗ ").append(o.optString("label")).append(" – ").append(o.optString("hint"));
                    }
                    return result(true, b.toString());
                }
                case "bildschirm": case "tippen": case "lange_tippen": case "eingeben": case "scrollen": case "taste":
                case "ziehen": case "wischen": case "aktion": {
                    NovaAccessService s = NovaAccessService.inst;
                    if (s == null) return result(false, "Dafür muss in der Nova-App unter ⚙ → Handy-Steuerung die Bedienhilfe "
                            + "\"Nova\" eingeschaltet sein (einmalig).");
                    boolean ok2 = a.optBoolean("bestaetigt", false);
                    switch (action) {
                        case "bildschirm": return result(true, s.screen(3500, norm(a.optString("wert")).startsWith("pos")));
                        case "ziehen": return s.drag(a.optString("ziel"), a.optString("wert"), ok2);
                        case "wischen": return s.swipe(a.optString("ziel"), a.optString("wert"));
                        case "aktion": return s.elementAction(a.optString("ziel"), a.optString("wert"), ok2);
                        case "tippen": return s.tapAction(a.optString("ziel"), false, ok2);
                        case "lange_tippen": return s.tapAction(a.optString("ziel"), true, ok2);
                        case "eingeben": return s.type(a.optString("text"), a.optString("ziel"));
                        case "scrollen": return s.scroll(a.optString("wert", a.optString("ziel", "runter")));
                        default: return s.key(a.optString("wert", a.optString("ziel")));
                    }
                }
                default: return result(false, "Unbekannte Handy-Aktion: " + action);
            }
        } catch (SecurityException e) {
            return result(false, "Dafür fehlt eine Berechtigung: " + e.getMessage());
        } catch (Exception e) {
            return result(false, "Fehler: " + e.getMessage());
        }
    }

    /** Fenster/App öffnen – im Vordergrund direkt, im Hintergrund als Benachrichtigung zum Antippen. */
    /** Name, Paket, Art (musik/video), Such-Webseite (%s = Suchbegriff) */
    static final String[][] MEDIA_APPS = {
        {"spotify", "com.spotify.music", "musik", "spotify:search:%s"},
        {"youtube music", "com.google.android.apps.youtube.music", "musik", "https://music.youtube.com/search?q=%s"},
        {"deezer", "deezer.android.app", "musik", "https://www.deezer.com/search/%s"},
        {"soundcloud", "com.soundcloud.android", "musik", "https://soundcloud.com/search?q=%s"},
        {"amazon music", "com.amazon.mp3", "musik", "https://music.amazon.de/search/%s"},
        {"apple music", "com.apple.android.music", "musik", "https://music.apple.com/de/search?term=%s"},
        {"tidal", "com.aspiro.tidal", "musik", "https://listen.tidal.com/search?q=%s"},
        {"youtube", "com.google.android.youtube", "video", "https://www.youtube.com/results?search_query=%s"},
        {"netflix", "com.netflix.mediaclient", "video", "https://www.netflix.com/search?q=%s"},
        {"prime", "com.amazon.avod.thirdpartyclient", "video", "https://www.amazon.de/s?k=%s&i=instant-video"},
        {"disney", "com.disney.disneyplus", "video", "https://www.disneyplus.com/search?q=%s"},
        {"twitch", "tv.twitch.android.app", "video", "https://www.twitch.tv/search?term=%s"},
        {"tiktok", "com.zhiliaoapp.musically", "video", "https://www.tiktok.com/search?q=%s"},
    };

    static boolean installed(Context c, String pkg) {
        try { c.getPackageManager().getPackageInfo(pkg, 0); return true; } catch (Exception e) { return false; }
    }

    /** Musik suchen und gleich abspielen (wie "Spiele X auf Spotify" beim Google Assistant) bzw. Video-Suche öffnen. */
    static JSONObject mediaSearch(Context c, String q, String platform, boolean background) {
        if (q == null || q.trim().isEmpty()) return result(false, "Was soll ich suchen? (ziel = Titel, Künstler oder Video)");
        String p = norm(platform);
        String[] app = null;
        for (String[] m : MEDIA_APPS) {
            if (!p.isEmpty() && (p.contains(m[0]) || m[0].contains(p))) { app = m; break; }
        }
        if (app == null) {                       // nichts/"musik"/"video": erste installierte App dieser Art
            String kind = p.contains("video") || p.contains("film") || p.contains("serie") ? "video" : "musik";
            for (String[] m : MEDIA_APPS) if (m[2].equals(kind) && installed(c, m[1])) { app = m; break; }
            if (app == null) app = MEDIA_APPS[7];  // YouTube (zur Not im Browser)
        }
        String web = String.format(app[3], Uri.encode(q));
        Intent fallback = new Intent(Intent.ACTION_VIEW, Uri.parse(web));
        if (app[2].equals("musik") && installed(c, app[1])) {
            Intent i = new Intent("android.media.action.MEDIA_PLAY_FROM_SEARCH").setPackage(app[1])
                    .putExtra(android.app.SearchManager.QUERY, q)
                    .putExtra("android.intent.extra.focus", "vnd.android.cursor.item/*");
            JSONObject r = launch(c, i, q + " auf " + app[0] + " abspielen", background, fallback);
            return r;
        }
        Intent i;
        if (app[1].equals("com.google.android.youtube") && installed(c, app[1])) {
            i = new Intent(Intent.ACTION_SEARCH).setPackage(app[1]).putExtra("query", q);
        } else {
            i = fallback;
            if (installed(c, app[1]) && !web.startsWith("spotify:")) i = new Intent(Intent.ACTION_VIEW, Uri.parse(web)).setPackage(app[1]);
        }
        JSONObject r = launch(c, i, "Suche nach " + q + " in " + app[0], background, fallback);
        try {
            if (r.optBoolean("ok") && app[2].equals("video"))
                r.put("text", r.optString("text") + " Zum Abspielen: bildschirm (Treffer sind nummeriert), dann tippen auf das gewünschte Video.");
        } catch (Exception ignored) {}
        return r;
    }

    static JSONObject launch(Context c, Intent i, String label, boolean background, Intent fallback) {
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        if (fallback != null && i.resolveActivity(c.getPackageManager()) == null) {
            i = fallback.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        }
        if (!background || NovaAccessService.running()) {   // mit Bedienhilfe darf Nova auch aus dem Hintergrund öffnen
            try {
                c.startActivity(i);
                return result(true, label + " – erledigt.");
            } catch (Exception e) {
                if (!background) throw e;
            }
        }
        NovaCallService.createChannels(c);
        PendingIntent pi = PendingIntent.getActivity(c, (int) (SystemClock.uptimeMillis() % 100000), i,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        NotificationCompat.Builder b = new NotificationCompat.Builder(c, NovaCallService.CH_ACTION)
                .setSmallIcon(android.R.drawable.ic_menu_send)
                .setContentTitle("Nova: " + label)
                .setContentText("Zum Ausführen antippen")
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setAutoCancel(true)
                .setContentIntent(pi);
        c.getSystemService(NotificationManager.class).notify(100 + (int) (SystemClock.uptimeMillis() % 1000), b.build());
        return result(true, label + " – liegt als Benachrichtigung auf dem Handy bereit (Android erlaubt das Öffnen aus dem Hintergrund nicht).");
    }

    static JSONObject settings(Context c, String what, boolean bg) {
        String w = norm(what);
        String act = android.provider.Settings.ACTION_SETTINGS, name = "Einstellungen";
        boolean q = android.os.Build.VERSION.SDK_INT >= 29;
        if (w.contains("wlan") || w.contains("wifi")) { act = q ? android.provider.Settings.Panel.ACTION_WIFI : android.provider.Settings.ACTION_WIFI_SETTINGS; name = "WLAN"; }
        else if (w.contains("bluetooth")) { act = android.provider.Settings.ACTION_BLUETOOTH_SETTINGS; name = "Bluetooth"; }
        else if (w.contains("daten") || w.contains("internet") || w.contains("mobil")) { act = q ? android.provider.Settings.Panel.ACTION_INTERNET_CONNECTIVITY : android.provider.Settings.ACTION_WIRELESS_SETTINGS; name = "Internet"; }
        else if (w.contains("flug")) { act = android.provider.Settings.ACTION_AIRPLANE_MODE_SETTINGS; name = "Flugmodus"; }
        else if (w.contains("nfc")) { act = android.provider.Settings.ACTION_NFC_SETTINGS; name = "NFC"; }
        else if (w.contains("hotspot") || w.contains("tether")) { act = android.provider.Settings.ACTION_WIRELESS_SETTINGS; name = "Netzwerk & Hotspot"; }
        else if (w.contains("lautstarke") || w.contains("volume")) { act = q ? android.provider.Settings.Panel.ACTION_VOLUME : android.provider.Settings.ACTION_SOUND_SETTINGS; name = "Lautstärke"; }
        else if (w.contains("ton") || w.contains("sound") || w.contains("klingel")) { act = android.provider.Settings.ACTION_SOUND_SETTINGS; name = "Töne"; }
        else if (w.contains("display") || w.contains("hellig") || w.contains("bildschirm")) { act = android.provider.Settings.ACTION_DISPLAY_SETTINGS; name = "Display"; }
        else if (w.contains("akku") || w.contains("batter") || w.contains("energie")) { act = android.provider.Settings.ACTION_BATTERY_SAVER_SETTINGS; name = "Akku"; }
        else if (w.contains("standort") || w.contains("gps") || w.contains("location")) { act = android.provider.Settings.ACTION_LOCATION_SOURCE_SETTINGS; name = "Standort"; }
        else if (w.contains("app")) { act = android.provider.Settings.ACTION_APPLICATION_SETTINGS; name = "Apps"; }
        else if (w.contains("speicher")) { act = android.provider.Settings.ACTION_INTERNAL_STORAGE_SETTINGS; name = "Speicher"; }
        else if (w.contains("datum") || w.contains("uhr")) { act = android.provider.Settings.ACTION_DATE_SETTINGS; name = "Datum & Uhrzeit"; }
        else if (w.contains("sprache")) { act = android.provider.Settings.ACTION_LOCALE_SETTINGS; name = "Sprache"; }
        else if (w.contains("bedienungshilfe") || w.contains("barriere")) { act = android.provider.Settings.ACTION_ACCESSIBILITY_SETTINGS; name = "Bedienungshilfen"; }
        else if (w.contains("storen")) { act = "android.settings.ZEN_MODE_SETTINGS"; name = "Bitte nicht stören"; }
        return launch(c, new Intent(act), "Einstellungen: " + name, bg, new Intent(android.provider.Settings.ACTION_SETTINGS));
    }

    static JSONObject openApp(Context c, String name, boolean bg) {
        String want = norm(name);
        if (want.isEmpty()) return result(false, "Welche App?");
        PackageManager pm = c.getPackageManager();
        Intent main = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        List<ResolveInfo> apps = pm.queryIntentActivities(main, 0);
        ResolveInfo best = null;
        int bestScore = 0;
        for (ResolveInfo ri : apps) {
            String label = norm(String.valueOf(ri.loadLabel(pm)));
            int score = label.equals(want) ? 3 : label.startsWith(want) ? 2 : (label.contains(want) || want.contains(label)) ? 1 : 0;
            if (score > bestScore) { bestScore = score; best = ri; }
        }
        if (best == null) return result(false, "Keine App namens \"" + name + "\" gefunden.");
        Intent i = pm.getLaunchIntentForPackage(best.activityInfo.packageName);
        if (i == null) return result(false, "Die App lässt sich nicht öffnen.");
        return launch(c, i, String.valueOf(best.loadLabel(pm)) + " öffnen", bg, null);
    }

    /** Nummer zu einem Namen aus den Kontakten (braucht die Kontakte-Berechtigung). */
    static String[] contact(Context c, String who) {
        String digits = who.replaceAll("[^0-9+]", "");
        if (digits.length() >= 4) return new String[]{who, digits};
        if (ContextCompat.checkSelfPermission(c, Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) return null;
        ContentResolver cr = c.getContentResolver();
        String want = norm(who);
        String[] best = null;
        int bestScore = 0;
        try (Cursor cur = cr.query(ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
                new String[]{ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME, ContactsContract.CommonDataKinds.Phone.NUMBER}, null, null, null)) {
            while (cur != null && cur.moveToNext()) {
                String n = cur.getString(0), num = cur.getString(1);
                String nn = norm(n);
                int score = nn.equals(want) ? 3 : nn.startsWith(want) ? 2 : nn.contains(want) ? 1 : 0;
                if (score > bestScore) { bestScore = score; best = new String[]{n, num}; }
            }
        }
        return best;
    }

    static JSONObject call(Context c, String who, boolean bg) {
        String[] ct = contact(c, who);
        if (ct == null) {
            if (ContextCompat.checkSelfPermission(c, Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED)
                return result(false, "Ich darf Ihre Kontakte noch nicht lesen – bitte in der Nova-App unter ⚙ → Handy-Steuerung erlauben, oder sagen Sie die Nummer.");
            return result(false, "Keinen Kontakt \"" + who + "\" gefunden.");
        }
        boolean direct = ContextCompat.checkSelfPermission(c, Manifest.permission.CALL_PHONE) == PackageManager.PERMISSION_GRANTED;
        Intent i = new Intent(direct ? Intent.ACTION_CALL : Intent.ACTION_DIAL, Uri.parse("tel:" + Uri.encode(ct[1])));
        return launch(c, i, (direct ? "Anruf bei " : "Wählen: ") + ct[0], bg, null);
    }

    static JSONObject sms(Context c, String who, String text, boolean bg) {
        String[] ct = contact(c, who);
        String num = ct != null ? ct[1] : "";
        Intent i = new Intent(Intent.ACTION_SENDTO, Uri.parse("smsto:" + Uri.encode(num))).putExtra("sms_body", text);
        return launch(c, i, "SMS" + (ct != null ? " an " + ct[0] : "") + " vorbereitet – bitte nur noch Senden tippen", bg, null);
    }

    static JSONObject whatsapp(Context c, String who, String text, boolean bg) {
        String[] ct = who.isEmpty() ? null : contact(c, who);
        String num = ct != null ? ct[1].replaceAll("[^0-9]", "").replaceFirst("^0(?=[1-9])", "49") : "";
        Uri u = Uri.parse("https://wa.me/" + num + "?text=" + Uri.encode(text));
        return launch(c, new Intent(Intent.ACTION_VIEW, u), "WhatsApp" + (ct != null ? " an " + ct[0] : "") + " vorbereitet – bitte nur noch Senden tippen", bg, null);
    }

    static JSONObject alarm(Context c, String time, String label, boolean bg) {
        String[] hm = time.replaceAll("[^0-9:.]", "").split("[:.]");
        if (hm.length == 0 || hm[0].isEmpty()) return result(false, "Für wann soll der Wecker gestellt werden?");
        int h = Integer.parseInt(hm[0]) % 24, m = hm.length > 1 && !hm[1].isEmpty() ? Integer.parseInt(hm[1]) % 60 : 0;
        Intent i = new Intent(AlarmClock.ACTION_SET_ALARM).putExtra(AlarmClock.EXTRA_HOUR, h).putExtra(AlarmClock.EXTRA_MINUTES, m)
                .putExtra(AlarmClock.EXTRA_MESSAGE, label).putExtra(AlarmClock.EXTRA_SKIP_UI, true);
        return launch(c, i, String.format(Locale.GERMAN, "Wecker %02d:%02d", h, m), bg, null);
    }

    static JSONObject timer(Context c, int seconds, String label, boolean bg) {
        Intent i = new Intent(AlarmClock.ACTION_SET_TIMER).putExtra(AlarmClock.EXTRA_LENGTH, Math.max(1, seconds))
                .putExtra(AlarmClock.EXTRA_MESSAGE, label).putExtra(AlarmClock.EXTRA_SKIP_UI, true);
        return launch(c, i, "Timer " + (seconds >= 60 ? (seconds / 60) + " Min." : seconds + " Sek."), bg, null);
    }

    static JSONObject volume(Context c, String v) {
        AudioManager am = c.getSystemService(AudioManager.class);
        int s = AudioManager.STREAM_MUSIC, max = am.getStreamMaxVolume(s);
        String w = norm(v);
        if (w.matches("\\d+")) am.setStreamVolume(s, Math.round(Math.min(100, Integer.parseInt(w)) / 100f * max), 0);
        else if (w.contains("lauter") || w.equals("up")) am.adjustStreamVolume(s, AudioManager.ADJUST_RAISE, 0);
        else if (w.contains("leiser") || w.equals("down")) am.adjustStreamVolume(s, AudioManager.ADJUST_LOWER, 0);
        else if (w.contains("stumm") || w.equals("mute") || w.equals("aus")) am.adjustStreamVolume(s, AudioManager.ADJUST_MUTE, 0);
        else if (w.contains("an") || w.equals("unmute")) am.adjustStreamVolume(s, AudioManager.ADJUST_UNMUTE, 0);
        int now = Math.round(am.getStreamVolume(s) * 100f / Math.max(1, max));
        return result(true, "Medienlautstärke jetzt " + now + " %.");
    }

    static JSONObject ringer(Context c, String v) {
        AudioManager am = c.getSystemService(AudioManager.class);
        String w = norm(v);
        if (w.contains("normal") || w.contains("laut") || w.contains("klingel")) {
            am.setRingerMode(AudioManager.RINGER_MODE_NORMAL);
            return result(true, "Klingelton ist wieder an.");
        }
        if (w.contains("lautlos") || w.contains("still") || w.contains("silent")) {
            NotificationManager nm = c.getSystemService(NotificationManager.class);
            if (nm.isNotificationPolicyAccessGranted()) {
                am.setRingerMode(AudioManager.RINGER_MODE_SILENT);
                return result(true, "Handy ist lautlos.");
            }
            am.setRingerMode(AudioManager.RINGER_MODE_VIBRATE);
            return result(true, "Handy ist auf Vibration gestellt (für ganz lautlos braucht Nova den Zugriff auf \"Bitte nicht stören\").");
        }
        am.setRingerMode(AudioManager.RINGER_MODE_VIBRATE);
        return result(true, "Handy ist auf Vibration gestellt.");
    }

    static JSONObject torch(Context c, String v) throws Exception {
        CameraManager cm = c.getSystemService(CameraManager.class);
        boolean on = !norm(v).matches(".*\\b(aus|off|0)\\b.*");
        for (String id : cm.getCameraIdList()) {
            Boolean flash = cm.getCameraCharacteristics(id).get(android.hardware.camera2.CameraCharacteristics.FLASH_INFO_AVAILABLE);
            if (Boolean.TRUE.equals(flash)) {
                cm.setTorchMode(id, on);
                return result(true, "Taschenlampe " + (on ? "an." : "aus."));
            }
        }
        return result(false, "Dieses Handy hat keine Taschenlampe.");
    }

    static JSONObject media(Context c, String v) {
        String w = norm(v);
        int key = w.contains("weiter") || w.contains("next") || w.contains("nachst") ? KeyEvent.KEYCODE_MEDIA_NEXT
                : w.contains("zuruck") || w.contains("vorher") || w.contains("prev") ? KeyEvent.KEYCODE_MEDIA_PREVIOUS
                : w.contains("pause") || w.contains("stop") || w.contains("anhalt") ? KeyEvent.KEYCODE_MEDIA_PAUSE
                : w.contains("play") || w.contains("abspiel") || w.contains("weiterspiel") || w.contains("start") ? KeyEvent.KEYCODE_MEDIA_PLAY
                : KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE;
        AudioManager am = c.getSystemService(AudioManager.class);
        am.dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, key));
        am.dispatchMediaKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, key));
        return result(true, "Musik: erledigt.");
    }

    static JSONObject battery(Context c) {
        BatteryManager bm = c.getSystemService(BatteryManager.class);
        int pct = bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY);
        boolean charging = bm.isCharging();
        return result(true, "Akku: " + pct + " %" + (charging ? ", lädt gerade." : "."));
    }
}
