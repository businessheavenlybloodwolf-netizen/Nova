/**
 * Nova – Google-Brücke (Google Apps Script)
 * Läuft in IHREM Google-Konto. Nova ruft es mit einem geheimen Schlüssel auf (steht unten bei NOVA_TOKEN).
 * Einrichtung: siehe Nova ⚙ -> Google -> "Einfach: Apps Script".
 */
const NOVA_TOKEN = '__NOVA_TOKEN__';          // nicht weitergeben

function doPost(e) {
  let req = {};
  try { req = JSON.parse(e.postData.contents); } catch (err) { return out_({ ok: false, text: 'Ungültige Anfrage' }); }
  if (req.token !== NOVA_TOKEN) return out_({ ok: false, text: 'Falscher Schlüssel' });
  try {
    const fn = ACTIONS[req.action];
    if (!fn) return out_({ ok: false, text: 'Unbekannte Aktion ' + req.action });
    return out_({ ok: true, text: fn(req.args || {}) });
  } catch (err) {
    return out_({ ok: false, text: 'Fehler: ' + err.message });
  }
}

function doGet() { return out_({ ok: true, text: 'Nova-Brücke läuft.' }); }

function out_(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }

const TZ = Session.getScriptTimeZone();
const fmt_ = (d, f) => Utilities.formatDate(d, TZ, f || 'dd.MM. HH:mm');
const day_ = d => { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; };

const ACTIONS = {
  kalender_termine: a => {
    const cal = CalendarApp.getDefaultCalendar();
    const start = a.start_ms ? new Date(a.start_ms) : day_(new Date());
    const end = a.end_ms ? new Date(a.end_ms) : new Date(start.getTime() + 86400000);
    let ev = cal.getEvents(start, end);
    if (a.suche) ev = ev.filter(e => e.getTitle().toLowerCase().indexOf(String(a.suche).toLowerCase()) >= 0);
    if (!ev.length) return 'Keine Termine in diesem Zeitraum.';
    return 'Termine:\n' + ev.slice(0, 25).map(e => '- ' + (e.isAllDayEvent() ? fmt_(e.getStartTime(), 'dd.MM.') + ' (ganztägig)' : fmt_(e.getStartTime()))
      + ': ' + e.getTitle() + (e.getLocation() ? ' (' + e.getLocation() + ')' : '')).join('\n');
  },
  kalender_anlegen: a => {
    if (!a.start_ms) return 'Wann soll der Termin sein?';
    const start = new Date(a.start_ms), end = new Date(a.end_ms || a.start_ms + 3600000);
    const opt = {};
    if (a.ort) opt.location = a.ort;
    if (a.beschreibung) opt.description = a.beschreibung;
    const e = CalendarApp.getDefaultCalendar().createEvent(a.titel || 'Termin', start, end, opt);
    if (a.erinnerung_minuten) { e.removeAllReminders(); e.addPopupReminder(Number(a.erinnerung_minuten)); }
    return 'Im Google-Kalender eingetragen: ' + e.getTitle() + ' am ' + fmt_(start) + '.';
  },
  kalender_loeschen: a => {
    const now = new Date(), q = String(a.suche || '').toLowerCase();
    const ev = CalendarApp.getDefaultCalendar().getEvents(now, new Date(now.getTime() + 90 * 86400000))
      .filter(e => q && e.getTitle().toLowerCase().indexOf(q) >= 0);
    if (!ev.length) return 'Keinen kommenden Termin zu "' + a.suche + '" gefunden.';
    const t = ev[0].getTitle() + ' (' + fmt_(ev[0].getStartTime()) + ')';
    ev[0].deleteEvent();
    return 'Termin gelöscht: ' + t + '.';
  },
  mails_suchen: a => {
    const n = Math.max(1, Math.min(Number(a.anzahl) || 5, 15));
    const threads = GmailApp.search(a.suche || 'is:unread in:inbox', 0, n);
    if (!threads.length) return 'Keine passenden Mails.';
    return 'Mails:\n' + threads.map(t => {
      const m = t.getMessages().slice(-1)[0];
      return '- [' + m.getId() + '] von ' + m.getFrom() + ': ' + m.getSubject() + ' – ' + m.getPlainBody().replace(/\s+/g, ' ').slice(0, 120);
    }).join('\n');
  },
  mail_lesen: a => {
    const m = GmailApp.getMessageById(a.id);
    if (!m) return 'Mail nicht gefunden.';
    return 'Von: ' + m.getFrom() + '\nBetreff: ' + m.getSubject() + '\nDatum: ' + fmt_(m.getDate(), 'dd.MM.yyyy HH:mm') + '\n\n' + m.getPlainBody().slice(0, 4000);
  },
  mail_entwurf: a => {
    if (!a.an) return 'An wen? (E-Mail-Adresse)';
    GmailApp.createDraft(a.an, a.betreff || '', a.text || '');
    return 'Entwurf an ' + a.an + ' liegt in Gmail bereit.';
  },
  mail_senden: a => {
    if (!/@/.test(a.an || '')) return 'An welche E-Mail-Adresse?';
    GmailApp.sendEmail(a.an, a.betreff || '', a.text || '');
    return 'Mail an ' + a.an + ' gesendet (Betreff: ' + (a.betreff || '') + ').';
  },
  aufgaben: a => {
    const tl = tasklist_();
    const items = (Tasks.Tasks.list(tl, { showCompleted: false, maxResults: 30 }).items || []);
    if (!items.length) return 'Keine offenen Aufgaben.';
    return 'Offene Aufgaben:\n' + items.map(t => '- ' + t.title + (t.due ? ' (fällig ' + t.due.slice(0, 10) + ')' : '')).join('\n');
  },
  aufgabe_anlegen: a => {
    const task = { title: a.titel || 'Aufgabe' };
    if (a.notiz) task.notes = a.notiz;
    if (a.faellig_ms) task.due = Utilities.formatDate(new Date(a.faellig_ms), 'UTC', "yyyy-MM-dd'T'00:00:00.000'Z'");
    const t = Tasks.Tasks.insert(task, tasklist_());
    return 'Aufgabe angelegt: ' + t.title + '.';
  },
  aufgabe_erledigt: a => {
    const tl = tasklist_(), q = String(a.suche || '').toLowerCase();
    const hit = (Tasks.Tasks.list(tl, { showCompleted: false, maxResults: 100 }).items || []).find(t => q && t.title.toLowerCase().indexOf(q) >= 0);
    if (!hit) return 'Keine offene Aufgabe zu "' + a.suche + '" gefunden.';
    hit.status = 'completed';
    Tasks.Tasks.update(hit, tl, hit.id);
    return 'Erledigt: ' + hit.title + '.';
  },
  drive_suchen: a => {
    const q = String(a.suche || '').replace(/"/g, ' ');
    const it = DriveApp.searchFiles('title contains "' + q + '" or fullText contains "' + q + '"');
    const out = [];
    while (it.hasNext() && out.length < 8) { const f = it.next(); out.push('- ' + f.getName() + ' (geändert ' + fmt_(f.getLastUpdated(), 'dd.MM.yyyy') + ') ' + f.getUrl()); }
    return out.length ? 'Google Drive:\n' + out.join('\n') : 'Nichts in Google Drive gefunden.';
  },
  kontakt_suchen: a => {
    if (typeof People === 'undefined') return 'Für Kontakte bitte im Apps-Script-Editor unter "Dienste" die "People API" hinzufügen und neu bereitstellen.';
    const r = People.People.searchContacts({ query: a.name || '', readMask: 'names,emailAddresses,phoneNumbers', pageSize: 5 });
    const res = r.results || [];
    if (!res.length) return 'Keinen passenden Kontakt gefunden.';
    return 'Kontakte:\n' + res.map(x => {
      const p = x.person || {};
      return '- ' + ((p.names || [])[0] || {}).displayName + ((p.emailAddresses || []).length ? ' | ' + p.emailAddresses.map(e => e.value).join(', ') : '')
        + ((p.phoneNumbers || []).length ? ' | ' + p.phoneNumbers.map(t => t.value).join(', ') : '');
    }).join('\n');
  },
  youtube_suchen: a => {
    if (typeof YouTube === 'undefined') return 'Für YouTube bitte im Apps-Script-Editor unter "Dienste" die "YouTube Data API" hinzufügen und neu bereitstellen.';
    const r = YouTube.Search.list('snippet', { q: a.suche || '', maxResults: 5, type: 'video', relevanceLanguage: 'de' });
    const items = r.items || [];
    if (!items.length) return 'Keine Videos gefunden.';
    return 'YouTube:\n' + items.map(i => '- ' + i.snippet.title + ' (' + i.snippet.channelTitle + ') https://youtu.be/' + i.id.videoId).join('\n');
  },
};

function tasklist_() {
  if (typeof Tasks === 'undefined') throw new Error('Für Aufgaben bitte im Apps-Script-Editor unter "Dienste" die "Tasks API" hinzufügen und neu bereitstellen.');
  const lists = Tasks.Tasklists.list({ maxResults: 1 }).items || [];
  if (!lists.length) throw new Error('Keine Aufgabenliste gefunden.');
  return lists[0].id;
}

/** Zum Testen im Editor: einmal ausführen -> Google fragt nach den Berechtigungen. */
function testNova() {
  Logger.log(ACTIONS.kalender_termine({}));
  Logger.log(ACTIONS.mails_suchen({ anzahl: 2 }));
}
