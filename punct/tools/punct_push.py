"""Carica sul sito i numeri di una pagina di puntualità appena rigenerati (lavoro mensile su GitHub, senza deploy).

  python tools/punct_push.py <ch|be|fi|nl|de|it|no|…> [anno] [--dry] [--force]

Legge i file che lo script del paese ha scritto nella cartella del progetto (js/punct-<cc>-<anno>.js, …-stops.js,
data/<paese>-train-punctuality-<anno>-*.csv; Svizzera: js/punct-<anno>.js) e li confronta con quelli che il sito serve
adesso (GET /data/<nome>). Carica solo i file cambiati (PUT /api/punct/<nome>, Bearer SOCIAL_CRON_KEY), prima le tabelle
e per ultimo il file principale, così la pagina non vede mai numeri nuovi con tabelle vecchie a metà.

Prima di caricare controlla i numeri: se qualcosa non torna NON carica niente ed esce con errore (codice 2), così il
lavoro fallisce e GitHub avvisa. Controlli (rispetto ai numeri online):
  - il periodo non torna indietro e finisce l'ultimo giorno di un mese; i mesi sono di fila da gennaio;
  - gli arrivi misurati non calano (tolleranza 2 %: i gestori correggono i file) e, per ogni mese in più, crescono;
  - la puntualità dell'anno non salta di più di 3 punti; nessun mese nuovo sotto 30 % o sopra 100 %;
  - linee e stazioni non scendono sotto l'80 % di prima; gli anni passati già pubblicati non cambiano di più di 0,5 punti.
--force salta i controlli sui confronti (non quelli di forma): solo a mano, dopo aver guardato i numeri.
--dry dice cosa farebbe. Esce 0 anche se non c'è niente di nuovo («uguale a quello online»)."""
import calendar, datetime as dt, glob, hashlib, json, os, sys, urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
SITE = os.environ.get('SITE', 'https://railpulse.ch')
ADJ = {'ch': 'swiss', 'be': 'belgian', 'fi': 'finnish', 'nl': 'dutch', 'de': 'german', 'it': 'italian', 'no': 'norwegian', 'ie': 'irish', 'cz': 'czech', 'at': 'austrian'}
UA = 'railpulse-punct'


def parse(txt):
    i = txt.index('window.TB_PUNCT = ') + len('window.TB_PUNCT = ')
    return json.loads(txt[i:txt.rindex(';')])


KV = {}   # nome -> True se il sito lo serve già dal caricamento (X-Source: kv), False se è ancora il file di riserva del sito


def live(name):
    try:
        with urllib.request.urlopen(urllib.request.Request(SITE + '/data/' + name + '?x=' + str(int(dt.datetime.now().timestamp())), headers={'User-Agent': UA}), timeout=120) as r:
            KV[name] = r.headers.get('X-Source') == 'kv'
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404: return None
        raise


def check(new, old, force):
    """Elenco dei problemi (vuoto = si può caricare)."""
    bad = []
    try:
        to = dt.date.fromisoformat(new['to']); frm = dt.date.fromisoformat(new['frm'])
    except Exception:
        return ['periodo illeggibile: %r %r' % (new.get('frm'), new.get('to'))]
    if frm != dt.date(new['y'], 1, 1): bad.append('il periodo non comincia il 1° gennaio: ' + new['frm'])
    if to.year != new['y'] or to.day != calendar.monthrange(to.year, to.month)[1]: bad.append("il periodo non finisce l'ultimo giorno di un mese: " + new['to'])
    ms = [m[0] for m in new.get('months') or []]
    gaps = set(new.get('gaps') or [])   # mesi senza dati dichiarati dalla fonte (Cechia: maggio 2026): ammessi solo se elencati
    if ms != [k for k in range(1, to.month + 1) if k not in gaps] or len(gaps) > 3: bad.append('mesi non di fila da gennaio a %d: %s (buchi dichiarati %s)' % (to.month, ms, sorted(gaps)))
    for m, p in new.get('months') or []:
        if p is None or not 30 <= p <= 100: bad.append('mese %d con puntualità %s' % (m, p))
    if not new.get('n') or not new.get('lines') or not new.get('stations'): bad.append('numeri mancanti (arrivi, linee o stazioni)')
    if not (0 < (new.get('p3') or 0) <= 100): bad.append('puntualità %s' % new.get('p3'))
    if bad or old is None or force: return bad
    if old.get('y') != new['y']: return bad   # anno nuovo: nessun confronto
    if new['to'] < old['to']: bad.append('il periodo torna indietro: %s → %s' % (old['to'], new['to']))
    if new['n'] < old['n'] * 0.98: bad.append('arrivi misurati in calo: %d → %d' % (old['n'], new['n']))
    if new['to'] > old['to'] and new['n'] <= old['n']: bad.append('un mese in più ma gli arrivi non crescono: %d → %d' % (old['n'], new['n']))
    if abs(new['p3'] - old['p3']) > 3: bad.append("puntualità dell'anno: %s → %s" % (old['p3'], new['p3']))
    for k in ('lines', 'stations'):
        if len(new[k]) < 0.8 * len(old[k]): bad.append('%s: %d → %d' % (k, len(old[k]), len(new[k])))
    oy = {r[0]: r[1] for r in old.get('years') or [] if r[0] != old['y']}
    for r in new.get('years') or []:
        if r[0] in oy and oy[r[0]] is not None and r[1] is not None and abs(r[1] - oy[r[0]]) > 0.5: bad.append('anno %d cambiato: %s → %s' % (r[0], oy[r[0]], r[1]))
    if oy and len([r for r in new.get('years') or [] if r[0] != new['y']]) < len(oy): bad.append('anni passati spariti')
    return bad


def main():
    a = [x for x in sys.argv[1:] if not x.startswith('-')]
    if not a or a[0] not in ADJ: sys.exit(__doc__)
    cc = a[0]; Y = int(a[1]) if len(a) > 1 else 2026
    dry, force = '--dry' in sys.argv, '--force' in sys.argv
    base = 'punct-%d' % Y if cc == 'ch' else 'punct-%s-%d' % (cc, Y)
    main_f = os.path.join(ROOT, 'js', base + '.js')
    csvs = sorted(glob.glob(os.path.join(ROOT, 'data', '%s-train-punctuality-%d-*.csv' % (ADJ[cc], Y))))
    files = csvs + [os.path.join(ROOT, 'js', base + '-stops.js'), main_f]   # il file principale per ultimo
    for f in files:
        if not os.path.exists(f): sys.exit('manca ' + f)
    new = parse(open(main_f, encoding='utf-8').read())
    cur = live(base + '.js')
    old = parse(cur.decode('utf-8')) if cur else None
    print(cc, 'online:', old and (old['to'], old['n'], old['p3']), '| nuovo:', (new['to'], new['n'], new['p3']), flush=True)
    bad = check(new, old, force)
    if bad:
        print('NON CARICO %s: ' % cc + '; '.join(bad), flush=True); sys.exit(2)
    key = os.environ.get('SOCIAL_CRON_KEY', '')
    if not dry and not key: sys.exit('SOCIAL_CRON_KEY mancante: non carico')
    sent = 0
    for f in files:
        name = os.path.basename(f); body = open(f, 'rb').read()
        was = live(name)
        # uguale e già caricato: niente; uguale ma ancora file di riserva: si carica una volta, così il sito sa fino a quando arriva la pagina
        if was is not None and hashlib.sha256(was).digest() == hashlib.sha256(body).digest() and KV.get(name): continue
        if dry: print('  caricherei', name, len(body), 'byte'); sent += 1; continue
        req = urllib.request.Request(SITE + '/api/punct/' + name, data=body, method='PUT', headers={'Authorization': 'Bearer ' + key, 'User-Agent': UA,
                                     'Content-Type': 'application/javascript' if name.endswith('.js') else 'text/csv'})
        print('  caricato', urllib.request.urlopen(req, timeout=180).read().decode('utf-8'), flush=True); sent += 1
    print(cc, 'uguale a quello online: niente da caricare' if not sent else '%d file %s' % (sent, 'da caricare (prova)' if dry else 'caricati'))


if __name__ == '__main__':
    main()
