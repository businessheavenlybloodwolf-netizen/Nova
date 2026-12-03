package de.nova.assistent;

import android.util.Base64;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.json.JSONObject;

/** Ende-zu-Ende-Verschlüsselung der Fernverbindung (gleiches Format wie am PC: "n1." + base64url(nonce + daten)). */
final class NovaCrypto {
    private NovaCrypto() {}

    static byte[] unb64(String s) {
        return Base64.decode(s, Base64.URL_SAFE | Base64.NO_PADDING | Base64.NO_WRAP);
    }

    static String b64(byte[] b) {
        return Base64.encodeToString(b, Base64.URL_SAFE | Base64.NO_PADDING | Base64.NO_WRAP);
    }

    static JSONObject open(String text, String keyB64, String topic) throws Exception {
        if (text == null || !text.startsWith("n1.")) throw new Exception("fremd");
        byte[] raw = unb64(text.substring(3));
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(Cipher.DECRYPT_MODE, new SecretKeySpec(unb64(keyB64), "AES"), new GCMParameterSpec(128, raw, 0, 12));
        c.updateAAD(topic.getBytes(StandardCharsets.UTF_8));
        byte[] pt = c.doFinal(raw, 12, raw.length - 12);
        return new JSONObject(new String(pt, StandardCharsets.UTF_8));
    }

    static String seal(JSONObject obj, String keyB64, String topic) throws Exception {
        byte[] nonce = new byte[12];
        new SecureRandom().nextBytes(nonce);
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(unb64(keyB64), "AES"), new GCMParameterSpec(128, nonce));
        c.updateAAD(topic.getBytes(StandardCharsets.UTF_8));
        byte[] ct = c.doFinal(obj.toString().getBytes(StandardCharsets.UTF_8));
        byte[] all = new byte[12 + ct.length];
        System.arraycopy(nonce, 0, all, 0, 12);
        System.arraycopy(ct, 0, all, 12, ct.length);
        return "n1." + b64(all);
    }

    /** Nachricht ans Handy->PC-Thema schicken (z. B. "Anruf abgelehnt"). Läuft im aufrufenden Thread. */
    static void publish(String server, String rid, String keyB64, JSONObject obj) throws Exception {
        String topic = "nova-" + rid + "-pc";
        byte[] rnd = new byte[9];
        new SecureRandom().nextBytes(rnd);
        obj.put("id", b64(rnd));
        obj.put("ts", System.currentTimeMillis());
        obj.put("from", "phone");
        byte[] body = seal(obj, keyB64, topic).getBytes(StandardCharsets.UTF_8);
        HttpURLConnection con = (HttpURLConnection) new URL(server + "/" + topic).openConnection();
        con.setRequestMethod("POST");
        con.setDoOutput(true);
        con.setConnectTimeout(15000);
        con.setReadTimeout(15000);
        try (OutputStream o = con.getOutputStream()) { o.write(body); }
        int code = con.getResponseCode();
        con.disconnect();
        if (code >= 300) throw new Exception("HTTP " + code);
    }
}
