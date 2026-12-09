package de.nova.assistent;

import android.content.Context;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import io.github.muntashirakon.adb.AbsAdbConnectionManager;
import io.github.muntashirakon.adb.AdbStream;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.math.BigInteger;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.KeyFactory;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.PrivateKey;
import java.security.Security;
import java.security.cert.Certificate;
import java.security.cert.CertificateFactory;
import java.security.spec.PKCS8EncodedKeySpec;
import java.util.Date;
import org.bouncycastle.asn1.x500.X500Name;
import org.bouncycastle.cert.jcajce.JcaX509CertificateConverter;
import org.bouncycastle.cert.jcajce.JcaX509v3CertificateBuilder;
import org.bouncycastle.operator.jcajce.JcaContentSignerBuilder;
import org.conscrypt.Conscrypt;

/**
 * Nova-App zum ersten Mal auf die Uhr bringen – ganz ohne PC. Die Handy-App spricht dafür mit dem
 * "Debugging über WLAN" der Uhr (wie ADB am PC): einmal mit dem Code der Uhr koppeln, dann verbinden und
 * die neueste NovaWatch.apk installieren. Handy und Uhr müssen im selben WLAN sein.
 */
@CapacitorPlugin(name = "NovaAdb")
public class NovaAdbPlugin extends Plugin {

    private static boolean tlsReady;

    /** ADB-Verbindung mit eigenem, gespeichertem Schlüssel (die Uhr merkt sich das Handy nach dem Koppeln). */
    static final class Mgr extends AbsAdbConnectionManager {
        private final PrivateKey key;
        private final Certificate cert;

        Mgr(Context c) throws Exception {
            setApi(30);                                               // Wear OS 3+: Android 11 oder neuer
            File kf = new File(c.getFilesDir(), "nova_adb.key"), cf = new File(c.getFilesDir(), "nova_adb.crt");
            if (kf.exists() && cf.exists()) {
                key = KeyFactory.getInstance("RSA").generatePrivate(new PKCS8EncodedKeySpec(readAll(kf)));
                cert = CertificateFactory.getInstance("X.509").generateCertificate(new ByteArrayInputStream(readAll(cf)));
            } else {
                KeyPairGenerator g = KeyPairGenerator.getInstance("RSA");
                g.initialize(2048);
                KeyPair kp = g.generateKeyPair();
                key = kp.getPrivate();
                X500Name name = new X500Name("CN=Nova");
                long now = System.currentTimeMillis();
                JcaX509v3CertificateBuilder b = new JcaX509v3CertificateBuilder(name, BigInteger.valueOf(now),
                        new Date(now - 86_400_000L), new Date(now + 3650L * 86_400_000L), name, kp.getPublic());
                cert = new JcaX509CertificateConverter().getCertificate(b.build(new JcaContentSignerBuilder("SHA256withRSA").build(key)));
                write(kf, key.getEncoded());
                write(cf, cert.getEncoded());
            }
        }

        @Override protected PrivateKey getPrivateKey() { return key; }
        @Override protected Certificate getCertificate() { return cert; }
        @Override protected String getDeviceName() { return "Nova-Handy"; }
    }

    private static byte[] readAll(File f) throws Exception {
        try (InputStream in = new FileInputStream(f)) { return readAll(in); }
    }

    private static byte[] readAll(InputStream in) throws Exception {
        ByteArrayOutputStream o = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        for (int n; (n = in.read(buf)) > 0; ) o.write(buf, 0, n);
        return o.toByteArray();
    }

    private static void write(File f, byte[] b) throws Exception {
        try (OutputStream o = new FileOutputStream(f)) { o.write(b); }
    }

    private void status(String state, String text) {
        JSObject o = new JSObject();
        o.put("state", state);
        o.put("text", text);
        notifyListeners("watchInstall", o);
    }

    /** Befehl auf der Uhr ausführen und die Ausgabe lesen. */
    private static String exec(Mgr m, String cmd) throws Exception {
        AdbStream st = m.openStream("exec:" + cmd);
        ByteArrayOutputStream o = new ByteArrayOutputStream();
        byte[] buf = new byte[4096];
        for (int n; (n = st.read(buf, 0, buf.length)) > 0; ) o.write(buf, 0, n);
        try { st.close(); } catch (Exception ignored) {}
        return o.toString("UTF-8").trim();
    }

    private static int port(String hostPort) {
        int i = hostPort.lastIndexOf(':');
        return i < 0 ? -1 : Integer.parseInt(hostPort.substring(i + 1).trim());
    }

    private static String host(String hostPort) {
        int i = hostPort.lastIndexOf(':');
        return (i < 0 ? hostPort : hostPort.substring(0, i)).trim();
    }

    /**
     * pair = "IP:Port" aus "Mit Kopplungscode koppeln" (nur beim ersten Mal, mit code),
     * connect = "IP:Port" unter "Debugging über WLAN" (leer = im WLAN suchen), url = NovaWatch.apk.
     */
    @PluginMethod
    public void installWatch(PluginCall call) {
        final String pair = call.getString("pair", "").trim(), code = call.getString("code", "").replaceAll("\\s", "");
        final String conn = call.getString("connect", "").trim(), url = call.getString("url", "");
        if (!url.startsWith("https://")) { call.reject("Ungültige Adresse"); return; }
        new Thread(() -> {
            Mgr m = null;
            try {
                synchronized (NovaAdbPlugin.class) {
                    if (!tlsReady) { Security.insertProviderAt(Conscrypt.newProvider(), 1); tlsReady = true; }   // TLS 1.3 fürs Koppeln
                }
                m = new Mgr(getContext());
                if (!pair.isEmpty() && !code.isEmpty()) {
                    status("pair", "Kopple mit der Uhr …");
                    if (!m.pair(host(pair), port(pair), code)) throw new Exception("Koppeln abgelehnt – Code und IP:Port prüfen (Koppel-Fenster auf der Uhr offen lassen).");
                }
                status("connect", "Verbinde mit der Uhr …");
                boolean ok = conn.isEmpty() ? m.autoConnect(getContext(), 10_000) : m.connect(host(conn), port(conn));
                if (!ok) throw new Exception(conn.isEmpty() ? "Uhr im WLAN nicht gefunden – IP:Port von „Debugging über WLAN“ eintragen."
                        : "Verbindung zur Uhr fehlgeschlagen – IP:Port prüfen.");
                String kind = exec(m, "getprop ro.build.characteristics");
                if (!kind.contains("watch")) throw new Exception("Das verbundene Gerät ist keine Uhr (" + kind + ").");
                String model = exec(m, "getprop ro.product.model");

                status("download", "Lade die Uhr-App …");
                File f = download(url);
                status("install", "Installiere auf " + model + " …");
                AdbStream st = m.openStream("exec:cmd package install -r -S " + f.length());
                try (InputStream in = new FileInputStream(f)) {
                    byte[] buf = new byte[64 * 1024];
                    long sent = 0;
                    int last = -1;
                    for (int n; (n = in.read(buf)) > 0; ) {
                        st.write(buf, 0, n);
                        sent += n;
                        int pct = (int) (sent * 100 / f.length());
                        if (pct / 10 != last) { last = pct / 10; status("install", "Installiere auf " + model + " … " + pct + " %"); }
                    }
                    st.flush();
                }
                ByteArrayOutputStream o = new ByteArrayOutputStream();
                byte[] buf = new byte[4096];
                for (int n; (n = st.read(buf, 0, buf.length)) > 0; ) o.write(buf, 0, n);
                try { st.close(); } catch (Exception ignored) {}
                String res = o.toString("UTF-8").trim();
                if (!res.contains("Success")) {
                    if (res.contains("UPDATE_INCOMPATIBLE"))
                        throw new Exception("Auf der Uhr ist eine Nova-App mit anderer Signatur – dort einmal deinstallieren, dann nochmal.");
                    throw new Exception("Installation fehlgeschlagen: " + res);
                }
                exec(m, "monkey -p de.nova.assistent -c android.intent.category.LAUNCHER 1");   // Uhr-App gleich öffnen
                JSObject r = new JSObject();
                r.put("watch", model);
                status("done", "Nova ist auf der Uhr (" + model + ") installiert.");
                call.resolve(r);
            } catch (Exception e) {
                String msg = e.getMessage() == null ? e.toString() : e.getMessage();
                status("error", msg);
                call.reject(msg);
            } finally {
                if (m != null) try { m.disconnect(); } catch (Exception ignored) {}
            }
        }).start();
    }

    private File download(String url) throws Exception {
        File dir = new File(getContext().getCacheDir(), "updates");
        if (!dir.exists() && !dir.mkdirs()) throw new Exception("Ordner fehlt");
        File out = new File(dir, "NovaWatch.apk");
        String current = url;
        for (int hop = 0; hop < 6; hop++) {
            HttpURLConnection con = (HttpURLConnection) new URL(current).openConnection();
            con.setInstanceFollowRedirects(false);
            con.setConnectTimeout(20000);
            con.setReadTimeout(30000);
            con.setRequestProperty("User-Agent", "Nova-App");
            try {
                int code = con.getResponseCode();
                if (code >= 300 && code < 400) {
                    String loc = con.getHeaderField("Location");
                    if (loc == null || !loc.startsWith("https://")) throw new Exception("Weiterleitung ungültig");
                    current = loc;
                    continue;
                }
                if (code != 200) throw new Exception("HTTP " + code);
                long total = con.getContentLengthLong();
                long done;
                try (InputStream in = con.getInputStream(); OutputStream fo = new FileOutputStream(out)) {
                    byte[] all = readAll(in);
                    fo.write(all);
                    done = all.length;
                }
                if (done < 1024 * 1024 || (total > 0 && done != total)) throw new Exception("Download unvollständig");
                return out;
            } finally {
                con.disconnect();
            }
        }
        throw new Exception("Zu viele Weiterleitungen");
    }
}
