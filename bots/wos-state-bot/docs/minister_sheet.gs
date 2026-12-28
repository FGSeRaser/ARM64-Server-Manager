/**
 * WOS State Bot – SvS-Minister-Sheet  ·  von FGSeRaser (https://github.com/FGSeRaser)
 *
 * Trägt die Minister-Zuteilungen aus Discord automatisch in deine SvS-Tabelle ein –
 * genau in dein Layout: 👑 MONDAY - CONSTRUCTION · 👑 TUESDAY - RESEARCH · 👑 THURSDAY - TROOPS
 * mit den Spalten NAME · ID · UTC · HK&TW TIME · DAYS (Slots à 30 Min.).
 * Die Spalten UTC und HK&TW TIME bleiben unangetastet, der Bot füllt nur NAME, ID und DAYS.
 * Zusätzlich gibt es ein Blatt "Bot – Bewerbungen" mit allen Bewerbungen (Wunschzeit, Status).
 *
 * Einrichten (einmalig, 2 Minuten):
 *  1. Im Sheet: Erweiterungen → Apps Script → alles löschen → diesen Code einfügen → Speichern
 *  2. Bereitstellen → Neue Bereitstellung → Zahnrad → "Web-App"
 *       Ausführen als: Ich   ·   Zugriff: Jeder
 *     (Google fragt einmal nach Berechtigung → Konto wählen → Erweitert → "Zu … wechseln" → Zulassen)
 *  3. Die Web-App-URL kopieren (endet auf /exec)
 *  4. In Discord: /minister sheet url:<die URL>
 *
 * Wichtig: Für Montag/Dienstag/Donnerstag ist ab dann der Bot die Quelle. Wer von Hand eingetragen
 * werden soll, bekommt den Slot über Discord (/minister buchen … fuer:@Spieler), sonst überschreibt
 * der nächste Abgleich die Zeile.
 */

const PLAN_BLATT = 'Tabellenblatt1';          // Name deines Plan-Blatts
const BEWERBUNGEN_BLATT = 'Bot – Bewerbungen';
// Wochentag (0 = Montag … 6 = Sonntag) -> Wort in der Block-Überschrift (Zeile 1)
const TAGE = { 0: 'MONDAY', 1: 'TUESDAY', 2: 'WEDNESDAY', 3: 'THURSDAY', 4: 'FRIDAY', 5: 'SATURDAY', 6: 'SUNDAY' };

function doPost(e) {
  const data = JSON.parse(e.postData.contents);
  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const ergebnis = planEintragen(ss, data);
    bewerbungenEintragen(ss, data);
    return antwort({ ok: true, plan: ergebnis });
  } finally {
    lock.releaseLock();
  }
}

/** Füllt NAME / ID / DAYS im Block des passenden Wochentags. */
function planEintragen(ss, data) {
  const sh = ss.getSheetByName(PLAN_BLATT) || ss.getSheets()[0];
  const wort = TAGE[data.weekday];
  // Das Blatt hat keine Daten, nur Wochentage: nur die aktuelle Woche eintragen (heute … +6 Tage),
  // sonst würde ein leerer Montag in zwei Wochen den kommenden Montag überschreiben.
  const heute = new Date(); heute.setUTCHours(0, 0, 0, 0);
  const abstand = Math.round((new Date(data.day + 'T00:00:00Z') - heute) / 86400000);
  if (abstand < 0 || abstand > 6) return 'übersprungen (' + data.day + ' liegt nicht in dieser Woche)';
  // Noch nichts im Bot für diesen Tag? Dann nichts anfassen (von Hand Eingetragenes bleibt stehen)
  if (!data.plan.length && !data.applications.length) return 'übersprungen (keine Daten)';
  const werte = sh.getDataRange().getDisplayValues();
  if (werte.length < 3) return 'Blatt leer';

  // Block finden: Spalte, in deren Überschrift (Zeile 1) der Wochentag steht
  const kopf = werte[0];
  let start = -1;
  for (let c = 0; c < kopf.length; c++) {
    if (String(kopf[c]).toUpperCase().indexOf(wort) >= 0) { start = c; break; }
  }
  if (start < 0) return 'kein Block für ' + wort;

  // Spalten im Block aus Zeile 2 lesen (NAME, ID, UTC, …, DAYS)
  const spalten = {};
  for (let c = start; c < Math.min(start + 8, werte[1].length); c++) {
    const t = String(werte[1][c]).trim().toUpperCase();
    if (c > start && String(kopf[c]).trim() !== '') break;   // nächster Block beginnt
    if (t === 'NAME' && spalten.name === undefined) spalten.name = c;
    else if (t === 'ID' && spalten.id === undefined) spalten.id = c;
    else if (t === 'UTC' && spalten.utc === undefined) spalten.utc = c;
    else if (t.indexOf('DAY') === 0 && spalten.days === undefined) spalten.days = c;
  }
  if (spalten.name === undefined || spalten.utc === undefined) return 'Spalten NAME/UTC nicht gefunden';

  // Zeile pro Slot: "00:00 - 00:30" -> "00:00"
  const zeileVon = {};
  for (let r = 2; r < werte.length; r++) {
    const m = String(werte[r][spalten.utc]).match(/(\d{1,2}):(\d{2})/);
    if (m) zeileVon[('0' + m[1]).slice(-2) + ':' + m[2]] = r;
  }
  const zeilen = Object.values(zeileVon);
  if (!zeilen.length) return 'keine Zeitslots gefunden';
  const erste = Math.min.apply(null, zeilen), letzte = Math.max.apply(null, zeilen);

  // Alles im Block neu schreiben (NAME, ID, DAYS) – UTC/HK-Zeit bleiben stehen
  const n = letzte - erste + 1;
  const namen = [], ids = [], tage = [];
  for (let i = 0; i < n; i++) { namen.push(['']); ids.push(['']); tage.push(['']); }
  let eingetragen = 0;
  data.plan.forEach(function (p) {
    const r = zeileVon[p.start];
    if (r === undefined) return;
    const i = r - erste;
    namen[i] = [(p.alliance ? '[' + p.alliance + '] ' : '') + p.name];
    ids[i] = [p.fid ? "'" + p.fid : ''];
    tage[i] = [p.speedups ? p.speedups : ''];
    eingetragen++;
  });
  sh.getRange(erste + 1, spalten.name + 1, n, 1).setValues(namen);
  if (spalten.id !== undefined) sh.getRange(erste + 1, spalten.id + 1, n, 1).setValues(ids);
  if (spalten.days !== undefined) sh.getRange(erste + 1, spalten.days + 1, n, 1).setValues(tage);
  return eingetragen + ' Slots für ' + wort + ' (' + data.day + ')';
}

/** Eigenes Blatt mit allen Bewerbungen (Tage, die nicht im Abgleich sind, bleiben stehen). */
function bewerbungenEintragen(ss, data) {
  let sh = ss.getSheetByName(BEWERBUNGEN_BLATT);
  const kopf = ['Tag', 'Posten', 'Name', 'Spieler-ID', 'Allianz', 'Wunschzeit (UTC)', 'Beschleuniger (Tage)', 'Status', 'Slot (UTC)'];
  if (!sh) {
    sh = ss.insertSheet(BEWERBUNGEN_BLATT);
    sh.getRange(1, 1, 1, kopf.length).setValues([kopf]).setFontWeight('bold').setBackground('#1f2a44').setFontColor('#ffffff');
    sh.setFrozenRows(1);
  }
  const alt = sh.getLastRow() > 1 ? sh.getRange(2, 1, sh.getLastRow() - 1, kopf.length).getDisplayValues() : [];
  const behalten = alt.filter(function (z) { return z[0] && z[0] !== data.day; });
  const neu = data.applications.map(function (a) {
    return [data.day, a.position, a.name, a.fid ? "'" + a.fid : '', a.alliance, a.wish, a.speedups, status(a.status), a.slot];
  });
  const alle = behalten.concat(neu).sort(function (x, y) {
    return (x[0] + x[1] + x[8]).localeCompare(y[0] + y[1] + y[8]);
  });
  if (sh.getLastRow() > 1) sh.getRange(2, 1, sh.getLastRow() - 1, kopf.length).clearContent();
  if (alle.length) sh.getRange(2, 1, alle.length, kopf.length).setValues(alle);
  sh.autoResizeColumns(1, kopf.length);
}

function status(s) {
  return { offen: '⏳ offen', zugeteilt: '✅ zugeteilt', abgelehnt: '❌ abgelehnt' }[s] || s;
}

function antwort(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

/** Zum Ausprobieren im Apps-Script-Editor: trägt einen Test-Slot am Montag 14:00 ein. */
function test() {
  const r = planEintragen(SpreadsheetApp.getActiveSpreadsheet(), {
    day: '2026-12-28', weekday: 0,
    plan: [{ position: 'Construction', start: '14:00', end: '14:30', name: 'Test', fid: '12345678', alliance: 'BNN', speedups: 25 }]
  });
  Logger.log(r);
}
