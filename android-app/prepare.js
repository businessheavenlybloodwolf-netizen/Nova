// Baut den www-Ordner für die APK aus der Handy-App (../mobile) und richtet das Android-Projekt ein.
// Aufruf: node prepare.js [version]    (z. B. v1.0.21; wird in der App für die Update-Prüfung angezeigt)
const fs = require('fs'), path = require('path');
const root = path.join(__dirname, '..'), www = path.join(__dirname, 'www');
const version = process.argv[2] || 'dev';
fs.rmSync(www, { recursive: true, force: true });
fs.cpSync(path.join(root, 'mobile'), www, { recursive: true });
fs.copyFileSync(path.join(root, 'personality_default.txt'), path.join(www, 'personality.txt'));
fs.copyFileSync(path.join(__dirname, 'node_modules/@capacitor/core/dist/capacitor.js'), path.join(www, 'capacitor.js'));
let repo = '';
try { repo = fs.readFileSync(path.join(root, 'update_repo.txt'), 'utf8').trim(); } catch {}
fs.writeFileSync(path.join(www, 'version.json'), JSON.stringify({ version, repo, native: true }));
const idx = path.join(www, 'index.html');
let html = fs.readFileSync(idx, 'utf8');
html = html.replace('<script type="module" src="app.js"></script>', '<script src="capacitor.js"></script>\n<script type="module" src="app.js"></script>');
fs.writeFileSync(idx, html);
fs.rmSync(path.join(www, 'sw.js'), { force: true });          // in der App kein Service Worker nötig
console.log('www vorbereitet:', version, repo);
