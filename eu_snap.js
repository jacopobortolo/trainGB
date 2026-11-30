// Istantanea d'Europa per railpulse.ch/europe (dal 29.11.2026): apre la mappa in un browser senza finestra, aspetta che tutti i paesi abbiano
// i treni e i doppioni ai confini siano tolti, poi fa scrivere ALLA PAGINA STESSA l'elenco dei treni (TB.eu.snapshot() in js/eu-app.js) e lo
// carica sul sito compresso: il file leggero (PUT /api/live/eu/l: i punti della mappa) e quello completo in parti (eu/f0, eu/f1…: tutte le fermate).
// Chi apre la mappa scarica quelli invece di orari, stazioni e ritardi di 36 paesi. Stessi numeri della pagina per costruzione: non c'è un
// secondo calcolo da tenere allineato. «live=1» nell'indirizzo = la pagina carica nel modo classico (non legge l'istantanea che sta per scrivere).
// Gira nel repository PUBBLICO jacopobortolo/trainGB (secondo lavoro di dl-log.yml, ogni ~6 minuti; minuti gratuiti): questa è la copia di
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
async function put(name, obj, extra) {
  const gz = zlib.gzipSync(JSON.stringify(obj), { level: 9 });
  if (gz.length > 1900000) throw new Error(name + ': ' + gz.length + ' byte compressi, oltre il limite di una riga');
  const r = await fetch(SITE + '/api/live/eu/' + name, { method: 'PUT', headers: { Authorization: 'Bearer ' + (process.env.SOCIAL_CRON_KEY || ''), 'Content-Type': 'application/gzip', 'X-Ts': String(obj.ts), 'User-Agent': 'railpulse-eu-snap', ...extra }, body: gz });
  const t = (await r.text()).slice(0, 160);
  console.log(name + ':', gz.length, 'byte →', r.status, t);
  if (!r.ok) throw new Error(name + ' non salvato: ' + r.status + ' ' + t);
}
// Norvegia: la pagina chiede 8 feed di Entur insieme e Entur ne ammette pochi al minuto; dalla sede di Cloudflare dove capita questo programma (ogni
// volta diversa, quasi mai visitata) uno o due tornavano come copia vecchia di ore e quei treni risultavano in orario (30.11.2026). Qui si leggono prima,
// uno alla volta, e una copia vecchia si riprova finché è fresca (al massimo ~55 s): la pagina poi trova le copie appena lette.
async function warmNo() {
  const t0 = Date.now(), get = async (kind, d) => { try { const r = await fetch(SITE + '/api/no/' + kind + '?d=' + d, { headers: { 'User-Agent': UA } }); await r.arrayBuffer(); return r.ok && !/STALE/.test(r.headers.get('x-cache') || '') ? 1 : 0; } catch (e) { return 0; } };
  let todo = ['VYG', 'GOA', 'FLT', 'SJN', 'BNR'], n = 0;
  for (let round = 0; todo.length && Date.now() - t0 < 55000; round++) {
    if (round) await new Promise((r) => setTimeout(r, 17000));
    const left = []; for (const d of todo) { n++; if (!(await get('et', d))) left.push(d); }
    todo = left;
  }
  for (const d of ['VYG', 'GOA', 'FLT']) { n++; await get('vm', d); }
  console.log('norvegia, lettura prima della pagina:', n, 'richieste in', Math.round((Date.now() - t0) / 1000), 's, feed rimasti vecchi:', todo.join(',') || 'nessuno');
}
// Ritardi letti da fonti di volontari (Portogallo, Romania) o lente da lontano (Spagna): dalle sedi americane di Cloudflare dove capita questo programma
// la fonte a volte non risponde e, senza una copia in quella sede, il paese restava tutto «senza dato» (Portogallo: 10 giri su 20 il 30.11.2026).
// Qui si chiedono prima, con tre nuovi tentativi: una lettura riuscita lascia in quella sede una copia valida 10 minuti che la pagina poi trova.
async function warmRt() {
  const out = [];
  for (const cc of ['pt', 'ro', 'es']) {
    let ok = 0, n = 0, why = '';
    for (; n < 4 && !ok; n++) {
      if (n) await new Promise((r) => setTimeout(r, 4000));
      try { const r = await fetch(SITE + '/api/' + cc + '/rt?dbg=1', { headers: { 'User-Agent': UA } }), t = await r.text(); if (r.ok && t.slice(0, 9) !== '{"error":') ok = 1; else why = r.status + ' ' + t.slice(0, 140); } catch (e) { why = String(e.message || e).slice(0, 80); }
    }
    out.push(cc + (ok ? (n > 1 ? ' al tentativo ' + n + ' (prima: ' + why + ')' : ' ok') : ' NON letto: ' + why));
  }
  console.log('ritardi letti prima della pagina:', out.join(' | '));
}
async function main() {
  await warmNo();
  await warmRt();
  const { chromium } = require('playwright');   // qui e non in cima: le prove usano split() senza il browser
  const b = await chromium.launch();
  try {
    const p = await (await b.newContext({ viewport: { width: 1100, height: 800 }, serviceWorkers: 'block', userAgent: UA })).newPage();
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
module.exports = { split, bands };
