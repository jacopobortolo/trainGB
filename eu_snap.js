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
async function put(name, obj, extra) {
  const gz = zlib.gzipSync(JSON.stringify(obj), { level: 9 });
  if (gz.length > 1900000) throw new Error(name + ': ' + gz.length + ' byte compressi, oltre il limite di una riga');
  const r = await fetch(SITE + '/api/live/eu/' + name, { method: 'PUT', headers: { Authorization: 'Bearer ' + (process.env.SOCIAL_CRON_KEY || ''), 'Content-Type': 'application/gzip', 'X-Ts': String(obj.ts), 'User-Agent': 'railpulse-eu-snap', ...extra }, body: gz });
  const t = (await r.text()).slice(0, 160);
  console.log(name + ':', gz.length, 'byte →', r.status, t);
  if (!r.ok) throw new Error(name + ' non salvato: ' + r.status + ' ' + t);
}
async function main() {
  const { chromium } = require('playwright');   // qui e non in cima: le prove usano split() senza il browser
  const b = await chromium.launch();
  try {
    const p = await (await b.newContext({ viewport: { width: 1100, height: 800 }, serviceWorkers: 'block', userAgent: UA })).newPage();
    await p.goto(SITE + '/europe?l=en&live=1', { waitUntil: 'domcontentloaded', timeout: 60000 });
    await p.waitForFunction(() => window.TB && TB.eu && TB.eu.snapshot && TB.eu.countries.size >= 40 && [...TB.eu.countries.values()].every((c) => c.firstDone), null, { timeout: 150000 });
    await p.waitForTimeout(12000);   // i ritardi che arrivano dopo l'orario (Francia, Spagna, Germania…) e i doppioni ai confini
    const { light, full } = await p.evaluate(() => { const s = TB.eu.snapshot(); return { light: s.light, full: s.full }; });
    const withTrains = Object.values(light.c).filter((c) => c.t.length).length;
    console.log('istantanea:', light.n, 'treni sulla mappa,', full.n, 'non ancora arrivati,', withTrains, 'paesi con treni,', light.done + '/' + light.all, 'caricati');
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
module.exports = { split };
