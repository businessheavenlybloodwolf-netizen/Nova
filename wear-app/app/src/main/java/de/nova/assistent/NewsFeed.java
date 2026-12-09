package de.nova.assistent;

import android.graphics.Color;
import android.graphics.Typeface;
import android.text.SpannableStringBuilder;
import android.text.Spanned;
import android.text.style.ForegroundColorSpan;
import android.text.style.RelativeSizeSpan;
import android.text.style.StyleSpan;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.TimeZone;
import org.json.JSONArray;
import org.json.JSONObject;

/** Update-Übersicht für die Uhr: Release-Texte von GitHub, kurz aufbereitet. */
final class NewsFeed {
    private NewsFeed() {}

    static CharSequence load(String repo, String installed) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL("https://api.github.com/repos/" + repo + "/releases?per_page=15").openConnection();
            c.setConnectTimeout(10_000);
            c.setReadTimeout(15_000);
            c.setRequestProperty("Accept", "application/vnd.github+json");
            c.setRequestProperty("User-Agent", "Nova-Watch");
            if (c.getResponseCode() != 200) return "Update-Infos gerade nicht abrufbar (GitHub " + c.getResponseCode() + ").";
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            try (InputStream in = c.getInputStream()) {
                byte[] buf = new byte[8192];
                for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
            }
            return format(new JSONArray(out.toString("UTF-8")), installed);
        } catch (Exception e) {
            return "Update-Infos gerade nicht abrufbar – keine Internetverbindung?";
        } finally {
            if (c != null) c.disconnect();
        }
    }

    static CharSequence format(JSONArray rels, String installed) throws Exception {
        SpannableStringBuilder b = new SpannableStringBuilder();
        SimpleDateFormat in = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US);
        in.setTimeZone(TimeZone.getTimeZone("UTC"));
        SimpleDateFormat outFmt = new SimpleDateFormat("dd.MM. HH:mm", Locale.GERMANY);
        outFmt.setTimeZone(TimeZone.getTimeZone("Europe/Berlin"));
        int shown = 0;
        for (int i = 0; i < rels.length() && shown < 10; i++) {
            JSONObject r = rels.getJSONObject(i);
            if (r.optBoolean("draft")) continue;
            String tag = r.optString("tag_name"), title = null;
            StringBuilder pts = new StringBuilder(), text = new StringBuilder();
            for (String l : r.optString("body").replace("\r", "").split("\n")) {
                String t = l.trim();
                if (t.isEmpty() || t.matches("(?i)^(Co-Authored-By|Claude-Session|Signed-off-by|🤖|https://claude\\.ai/).*")) continue;
                if (title == null) { title = t.replaceAll("\\s*\\(#\\d+\\)\\s*$", ""); continue; }
                if (t.matches("^[-*•]\\s+.*")) pts.append("• ").append(t.replaceFirst("^[-*•]\\s+", "")).append('\n');
                else if (t.endsWith(":") && t.length() < 40) pts.append(t.substring(0, t.length() - 1).toUpperCase(Locale.GERMANY)).append('\n');
                else text.append(text.length() > 0 ? " " : "").append(t);
            }
            if (title == null) title = tag;
            if (title.matches("(?i)^(CI|Build|Intern)\\b.*")) continue;      // interne Änderungen weglassen
            shown++;
            int s0 = b.length();
            b.append(title).append('\n');
            b.setSpan(new StyleSpan(Typeface.BOLD), s0, b.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            String when = "";
            try { Date d = in.parse(r.optString("published_at")); if (d != null) when = " · " + outFmt.format(d) + " Uhr"; } catch (Exception ignored) {}
            boolean mine = !installed.isEmpty() && tag.replaceFirst("^v", "").equals(installed.replaceFirst("^v", ""));
            int m0 = b.length();
            b.append(tag).append(when).append(mine ? " · installiert" : "").append('\n');
            b.setSpan(new ForegroundColorSpan(mine ? Color.rgb(120, 230, 170) : Color.rgb(130, 150, 190)), m0, b.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            b.setSpan(new RelativeSizeSpan(0.85f), m0, b.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            if (pts.length() == 0 && text.length() > 0)                 // nur Fließtext: kurz anreißen
                pts.append(text.length() > 180 ? text.substring(0, 180) + " …" : text).append('\n');
            b.append(pts).append('\n');
        }
        return b.length() == 0 ? "Keine Updates gefunden." : b;
    }
}
