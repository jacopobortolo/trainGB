// Istantanea d'Europa per railpulse.ch/europe (dal 29.11.2026): apre la mappa in un browser senza finestra, aspetta che tutti i paesi abbiano
// i treni e i doppioni ai confini siano tolti, poi fa scrivere ALLA PAGINA STESSA l'elenco dei treni (TB.eu.snapshot() in js/eu-app.js) e lo
// carica sul sito compresso: il file leggero (PUT /api/live/eu/l: i punti della mappa) e quello completo in parti (eu/f0, eu/f1…: tutte le fermate).
// Chi apre la mappa scarica quelli invece di orari, stazioni e ritardi di 36 paesi. Stessi numeri della pagina per costruzione: non c'è un
// secondo calcolo da tenere allineato. «live=1» nell'indirizzo = la pagina carica nel modo classico (non legge l'istantanea che sta per scrivere).
// Gira nel repository PUBBLICO jacopobortolo/trainGB (secondo lavoro di dl-log.yml, un giro su due: ogni ~12 minuti; minuti gratuiti): questa è la copia di
// riferimento, se cambia va ricopiata là. Un'apertura di pagina per giro (~90 richieste al sito): non metterla in un ciclo più fitto.
// Uso: SOCIAL_CRON_KEY=… node tools/eu_snap.js      (DRY=1: stampa le misure senza caricare)
const zlib = require('zlib');
const SITE = process.env.SITE || 'https://railpulse.ch';
const PART = 4200000;   // JSON per parte del file completo: compresso resta sotto ~1,6 MB (D1: 2 MB per riga)
const UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36 railpulse-eu-snap';

function split(full) {   // paesi in parti sotto PART byte di JSON; un paese da solo più grande resta in una parte sua
  const parts = []; let cur = {}, size = 0;
  for (const cc of Object.keys(full.c)) {
    const z = JSON.stringify(full.c[cc]).length;
    if (size && size + z > PART) { parts.push(cur); cur = {}; size = 0; }
    cur[cc] = full.c[cc]; size += z;
  }
  parts.push(cur);
  return parts.map((c, i) => ({ v: full.v, ts: full.ts, part: i, c }));
}
// fasce di ritardo per paese come le conta la mappa (ritardo alla prossima fermata): [in orario, 2–5, oltre 5, senza dato]. Va nel log di ogni giro:
// se un paese ha i treni ma nessun ritardo, la fonte ha dato al programma una copia vecchia o i ritardi non erano ancora arrivati.
function bands(full) {
  const T = full.ts / 1000, out = {};
  for (const cc of Object.keys(full.c)) {
    const k = [0, 0, 0, 0];
    for (const t of full.c[cc].t) {
      if (t[5] & 2) continue;
      const b = t[7], s = t[8], m = s.length / 3, ex = (i) => b + s[3 * i + 1] + s[3 * i + 2];
      if (m < 2 || T < ex(0) || T > ex(m - 1)) continue;
      let i = 1; while (i < m - 1 && ex(i) <= T) i++;
      const d = s[3 * i + 2] / 60;
      if (t[5] & 1) k[3]++; else if (d > 5) k[2]++; else if (d >= 2) k[1]++; else k[0]++;
    }
    if (k[0] + k[1] + k[2] + k[3]) out[cc] = k;
  }
  return out;
}
// ---- Ritardi del giro prima (dal 30.11.2026) ----
// Una fonte che per un giro non risponde (Polonia, Portogallo, Paesi Bassi con 502; Norvegia rifiutata da Entur) lasciava quel paese tutto «senza dato»,
// o senza treni, per tutti i visitatori fino al giro dopo. Se un paese esce con meno della metà dei ritardi noti del giro prima (o senza treni), i suoi treni
// senza dato prendono il ritardo che avevano nell'istantanea di prima (quello della prossima fermata, messo su tutte le fermate; niente posizione comunicata);
// se mancano del tutto si riprende il paese di prima, senza i treni arrivati. Al massimo KEEP_N giri di fila (campo «kept» del paese) e solo se
// l'istantanea di prima ha meno di KEEP_AGE: poi il paese torna com'è uscito. Il file leggero di quei paesi si rifà dal completo (lightOf).
const KEEP_N = 2, KEEP_AGE = 20 * 60000, AHEAD = 2100;   // dal 9.12.2026 un giro ogni ~12 minuti (limite di 100'000 richieste al giorno): età e finestra più larghe
const nextDelay = (t, T) => {   // ritardo (s) alla prossima fermata, come lo usa la mappa; null se senza dato
  if (t[5] & 1) return null;
  const b = t[7], s = t[8], m = s.length / 3; let i = 1; while (i < m - 1 && b + s[3 * i + 1] + s[3 * i + 2] <= T) i++;
  return m < 2 ? null : s[3 * i + 2];
};
function lightOf(fc, ts) {   // treni del file leggero di un paese ricavati dal completo: stessa regola di TB.eu.snapshot() in js/eu-app.js
  const now = ts / 1000, li = new Map(), LS = [], LT = [];
  for (const t of fc.t) {
    const b = t[7], s = t[8], m = s.length / 3, sc = (i) => b + s[3 * i + 1], ex = (i) => sc(i) + s[3 * i + 2];
    if (m < 2 || ex(0) > now + AHEAD) continue;
    let i0 = 0; while (i0 < m - 1 && ex(i0 + 1) <= now) i0++;
    let i1 = Math.min(m - 1, i0 + 1); while (i1 < m - 1 && ex(i1) <= now + AHEAD) i1++;
    const ls = [];
    for (let k = i0; k <= i1; k++) {
      const q = fc.s[s[3 * k]], kk = q[0] + '|' + q[1]; let i = li.get(kk);
      if (i === undefined) { i = LS.length; li.set(kk, i); LS.push([q[0], q[1]]); }
      ls.push(i, Math.round(sc(k) - now), s[3 * k + 2]);
    }
    LT.push([t[5], t[6], ls]);
  }
  return { s: LS, t: LT };
}
function carry(light, full, prev) {   // prev = file completo di prima (parti unite) o null. Cambia light e full sul posto; restituisce le righe per il log
  const notes = [];
  if (!prev || !prev.c || full.ts - prev.ts > KEEP_AGE || full.ts <= prev.ts) return notes;
  const T = full.ts / 1000, TP = prev.ts / 1000, bNew = bands(full), bOld = bands(prev);
  for (const cc of Object.keys(prev.c)) {
    const pc = prev.c[cc], o = bOld[cc], knownOld = o ? o[0] + o[1] + o[2] : 0, kept = (pc.kept || 0) + 1;
    if (knownOld < 10 || kept > KEEP_N || !full.c[cc] || !light.c[cc]) continue;
    const fc = full.c[cc], n = bNew[cc], knownNew = n ? n[0] + n[1] + n[2] : 0;
    if (knownNew * 2 >= knownOld) continue;
    let how;
    if (!fc.t.length) {   // paese senza treni: quello di prima, senza i treni arrivati da più di 5 minuti e senza posizioni comunicate
      fc.s = pc.s; fc.t = pc.t.filter((t) => { const s = t[8], k = s.length - 3; return t[7] + s[k + 1] + s[k + 2] >= T - 300; }).map((t) => { const q = t.slice(); q[6] = 0; return q; });
      how = fc.t.length + ' treni ripresi dal giro prima';
    } else {
      const old = new Map(); for (const t of pc.t) if (t[0]) old.set(t[0], t);
      let k = 0;
      for (const t of fc.t) {
        if (!(t[5] & 1) || !t[0]) continue;
        const q = old.get(t[0]), d = q ? nextDelay(q, TP) : null; if (d == null) continue;
        const s = t[8]; for (let i = 2; i < s.length; i += 3) s[i] = d;
        t[5] &= ~1; t[6] = 0; k++;
      }
      if (!k) continue;
      how = k + ' treni col ritardo del giro prima';
    }
    fc.kept = kept; Object.assign(light.c[cc], lightOf(fc, full.ts));
    notes.push(cc + ' ' + how + ' (giro ' + kept + ' di ' + KEEP_N + ', ritardi noti ' + knownNew + ' contro ' + knownOld + ')');
  }
  if (notes.length) { full.n = Object.values(full.c).reduce((a, c) => a + c.t.length, 0); light.n = Object.values(light.c).reduce((a, c) => a + c.t.length, 0); }
  return notes;
}
async function prevFull() {   // il file completo pubblicato adesso (quello del giro prima), parti unite; null se manca o le parti non sono dello stesso istante
  const get = async (name) => { const r = await fetch(SITE + '/api/live/eu/' + name + '?x=' + Date.now(), { headers: { 'User-Agent': 'railpulse-eu-snap' } }); if (!r.ok) return null; const b = Buffer.from(await r.arrayBuffer()); return JSON.parse(b[0] === 0x1f && b[1] === 0x8b ? zlib.gunzipSync(b) : b); };
  try {
    const l = await get('l'); if (!l || !l.ts) return null;
    const out = { ts: l.ts, c: {} };
    for (let i = 0; i < (l.parts || 1); i++) { const q = await get('f' + i); if (!q || q.ts !== l.ts) return null; Object.assign(out.c, q.c); }
    return out;
  } catch (e) { return null; }
}
// Avvisi di ritardo (dal 20.12.2026, worker/alerts.js): dall'istantanea completa i treni con almeno `min` minuti di ritardo alla prossima fermata,
// in viaggio o in partenza entro un'ora, come { paese: { chiave dello storico «partenza|HHMM|arrivo»: [minuti, prossima fermata, partenza della corsa (s)] } }. Le iscrizioni
// stanno solo sul sito (questo repository è pubblico): qui partono i soli ritardi e il confronto lo fa il sito. Treni senza dato e battelli fuori.
// Limite: di un treno di confine resta sulla mappa una copia sola, quindi l'avviso scatta solo per la chiave di quel paese.
const TRN = (() => { try { return require('./trn.js'); } catch (e) { return require('../js/trn.js'); } })();
function late(full, min) {
  const now = full.ts / 1000, out = {}; let n = 0;
  for (const cc of Object.keys(full.c)) {
    const c = full.c[cc], o = {};
    for (const t of c.t || []) {
      const st = t[8], base = t[7]; if ((t[5] & 7) || !Array.isArray(st) || st.length < 6) continue;   /* 4 = ritardo stimato dalla posizione: nessun avviso su una stima */
      if (base + st[1] > now + 3600) continue;
      let q = st.length - 3; for (let i = 0; i < st.length; i += 3) if (base + st[i + 1] + st[i + 2] >= now) { q = i; break; }
      const m = Math.round(st[q + 2] / 60); if (!(m >= (min || 5)) || m > 600) continue;
      const a = c.s[st[0]], b = c.s[st[st.length - 3]], nx = c.s[st[q]]; if (!a || !b || a[2] == null || b[2] == null) continue;
      o[TRN.key(a[2], TRN.hm(cc, (base + st[1]) * 1000), b[2])] = [m, (nx && nx[3]) || '', Math.round(base + st[1])]; n++;   // terzo: partenza della corsa (il sito ci riconosce una corsa nuova)
    }
    if (Object.keys(o).length) out[cc] = o;
  }
  return { d: out, n };
}
async function fire(full) {
  const l = late(full, 5);
  if (process.env.DRY || !process.env.SOCIAL_CRON_KEY) { console.log('avvisi: treni con 5+ minuti', l.n, '(non inviati)'); return; }
  try {
    const r = await fetch(SITE + '/api/push/fire', { method: 'POST', headers: { Authorization: 'Bearer ' + process.env.SOCIAL_CRON_KEY, 'Content-Type': 'application/json', 'User-Agent': 'railpulse-eu-snap' }, body: JSON.stringify({ ts: full.ts, d: l.d }) });
    console.log('avvisi: treni con 5+ minuti', l.n, '→', r.status, (await r.text()).slice(0, 160));
  } catch (e) { console.log('avvisi non inviati:', String(e.message || e).slice(0, 120)); }   // un errore qui non ferma l'istantanea
}
async function put(name, obj, extra) {
  const gz = zlib.gzipSync(JSON.stringify(obj), { level: 9 });
  if (gz.length > 1900000) throw new Error(name + ': ' + gz.length + ' byte compressi, oltre il limite di una riga');
  const r = await fetch(SITE + '/api/live/eu/' + name, { method: 'PUT', headers: { Authorization: 'Bearer ' + (process.env.SOCIAL_CRON_KEY || ''), 'Content-Type': 'application/gzip', 'X-Ts': String(obj.ts), 'User-Agent': 'railpulse-eu-snap', ...extra }, body: gz });
  const t = (await r.text()).slice(0, 160);
  console.log(name + ':', gz.length, 'byte →', r.status, t);
  if (!r.ok) throw new Error(name + ' non salvato: ' + r.status + ' ' + t);
}
// Letture PRIMA della pagina, fatte DAL BROWSER (stessa connessione e quindi stessa sede di Cloudflare della pagina: fatte da Node finivano a volte in
// un'altra sede e la pagina trovava copie vecchie o nessuna copia: Norvegia difettosa in 6 giri su 48 il pomeriggio del 30.11.2026).
// Norvegia: la pagina chiede 8 feed di Entur insieme e Entur ne ammette pochi al minuto: qui si leggono uno alla volta e una copia vecchia o un errore
// si riprova (al massimo ~55 s). Portogallo, Romania, Spagna: fonti che a tratti non rispondono, tre nuovi tentativi.
async function warm(p) {
  await p.goto(SITE + '/robots.txt', { waitUntil: 'domcontentloaded', timeout: 30000 });
  const r = await p.evaluate(async () => {
    const t0 = Date.now(), wait = (ms) => new Promise((r) => setTimeout(r, ms)); let colo = '';
    const get = async (path) => { try { const r = await fetch(path, { cache: 'no-store' }), t = await r.text(); colo = (r.headers.get('cf-ray') || '').split('-').pop() || colo; return r.ok && !/STALE/.test(r.headers.get('x-cache') || '') && t.slice(0, 9) !== '{"error":' ? '' : r.status + ' ' + (r.headers.get('x-cache') || '') + ' ' + (r.ok ? '' : t.slice(0, 80)); } catch (e) { return String(e.message || e).slice(0, 60); } };
    let todo = ['VYG', 'GOA', 'FLT', 'SJN', 'BNR'], n = 0;
    for (let round = 0; todo.length && Date.now() - t0 < 55000; round++) {
      if (round) await wait(17000);
      const left = []; for (const d of todo) { n++; if (await get('/api/no/et?d=' + d)) left.push(d); }
      todo = left;
    }
    for (const d of ['VYG', 'GOA', 'FLT']) { n++; await get('/api/no/vm?d=' + d); }
    const no = n + ' richieste in ' + Math.round((Date.now() - t0) / 1000) + ' s, feed rimasti vecchi: ' + (todo.join(',') || 'nessuno'), rt = [];
    for (const cc of ['pt', 'ro', 'es']) {
      let k = 0, why = 'x';
      for (; k < 4 && why; k++) { if (k) await wait(4000); why = await get('/api/' + cc + '/rt?dbg=1'); }
      rt.push(cc + (why ? ' NON letto: ' + why : k > 1 ? ' al tentativo ' + k : ' ok'));
    }
    return { no, rt: rt.join(' | '), colo };
  });
  console.log('norvegia, lettura prima della pagina:', r.no);
  console.log('ritardi letti prima della pagina:', r.rt, '| sede', r.colo || '?');
}
async function main() {
  const prev = await prevFull();
  const { chromium } = require('playwright');   // qui e non in cima: le prove usano split() senza il browser
  const b = await chromium.launch();
  try {
    const p = await (await b.newContext({ viewport: { width: 1100, height: 800 }, serviceWorkers: 'block', userAgent: UA })).newPage();
    await warm(p).catch((e) => console.log('lettura prima della pagina non riuscita:', String(e.message || e).slice(0, 120)));
    const api = [];   // risposte delle fonti: quelle non buone o servite da una copia vecchia finiscono nel log
    let fly = 0, lastApi = Date.now();   // richieste /api in corso: l'istantanea si scrive quando la pagina ha smesso di chiedere dati
    const isApi = (q) => q.url().indexOf('/api/') >= 0, end = (q) => { if (isApi(q)) { fly = Math.max(0, fly - 1); lastApi = Date.now(); } };
    p.on('request', (q) => { if (isApi(q)) { fly++; lastApi = Date.now(); } }); p.on('requestfinished', end); p.on('requestfailed', end);
    p.on('response', (r) => { const u = r.url(); if (u.indexOf('/api/') < 0) return; const h = r.headers(); api.push([u.replace(SITE, ''), r.status(), h['x-cache'] || '', h['cf-ray'] ? h['cf-ray'].split('-').pop() : '']); });
    await p.goto(SITE + '/europe?l=en&live=1', { waitUntil: 'domcontentloaded', timeout: 60000 });
    await p.waitForFunction(() => window.TB && TB.eu && TB.eu.snapshot && TB.eu.countries.size >= 40 && [...TB.eu.countries.values()].every((c) => c.firstDone), null, { timeout: 150000 });
    // i ritardi arrivano dopo l'orario (Francia, Spagna, Germania…) e i treni in forte ritardo si recuperano dalle fette delle ore prima con altre
    // richieste: si aspetta che per 5 secondi non ci sia nessuna richiesta /api in corso (almeno 12 s, al massimo 60), non un tempo fisso
    const t1 = Date.now(); await p.waitForTimeout(12000);
    while (Date.now() - t1 < 60000 && (fly > 0 || Date.now() - lastApi < 5000)) await p.waitForTimeout(500);
    console.log('attesa dei ritardi:', Math.round((Date.now() - t1) / 1000), 's, richieste in corso', fly);
    const { light, full } = await p.evaluate(() => { const s = TB.eu.snapshot(); return { light: s.light, full: s.full }; });
    const kept = carry(light, full, prev);
    console.log('ritardi tenuti dal giro prima:', kept.length ? kept.join(' | ') : 'nessuno' + (prev ? '' : ' (istantanea di prima non letta)'));
    const withTrains = Object.values(light.c).filter((c) => c.t.length).length;
    console.log('istantanea:', light.n, 'treni sulla mappa,', full.n, 'non ancora arrivati,', withTrains, 'paesi con treni,', light.done + '/' + light.all, 'caricati');
    const bd = bands(full);
    console.log('fasce:', Object.keys(bd).map((cc) => cc + ' ' + bd[cc].join('/')).join(' | '));
    const odd = api.filter((a) => a[1] !== 200 || /STALE/.test(a[2]));
    console.log('risposte /api:', api.length, '| sede', (api.find((a) => a[3]) || [])[3] || '?', '| non buone o vecchie:', odd.length, odd.slice(0, 30).map((a) => a[0].slice(0, 60) + ' ' + a[1] + ' ' + a[2]).join(' ; '));
    console.log('norvegia:', api.filter((a) => a[0].indexOf('/api/no/') === 0).map((a) => a[0].slice(8) + ' ' + a[1] + ' ' + a[2]).join(' ; '));
    if (light.done < light.all) throw new Error('paesi non tutti caricati');
    if (light.n < 200 || withTrains < 15) throw new Error('troppo pochi treni o paesi: resta l\'istantanea di prima');
    const parts = split(full); light.parts = parts.length;
    if (parts.length > 9) throw new Error('troppe parti: ' + parts.length);
    await fire(full);   // avvisi di ritardo: prima dei caricamenti, così partono anche se un caricamento fallisce
    if (process.env.DRY) {
      console.log('leggero:', JSON.stringify(light).length, 'byte di JSON,', zlib.gzipSync(JSON.stringify(light), { level: 9 }).length, 'compressi');
      parts.forEach((q, i) => console.log('completo, parte', i, ':', Object.keys(q.c).length, 'paesi,', JSON.stringify(q).length, 'byte di JSON,', zlib.gzipSync(JSON.stringify(q), { level: 9 }).length, 'compressi'));
      return;
    }
    for (let i = 0; i < parts.length; i++) await put('f' + i, parts[i], {});   // prima le parti: il file leggero dice quante sono
    await put('l', light, { 'X-N': String(light.n), 'X-C': String(withTrains) });
  } finally { await b.close(); }
}
if (require.main === module) main().catch((e) => { console.error('istantanea saltata:', e.message); process.exit(1); });
module.exports = { split, bands, carry, lightOf, late };
