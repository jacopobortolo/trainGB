"""Aggiornamento di una pagina di puntualità (lavoro su GitHub, repository pubblico trainGB, workflow punct.yml; anche a mano in locale).

  python tools/punct_update.py <ch|be|fi|nl|de|it|no|cz|ie|at> <cartella dei riassunti> [anno] [--force] [--dry]

1. Guarda fino a che mese arriva la pagina ONLINE: se è già all'ultimo mese intero non fa niente (esce 0, «niente di nuovo»).
2. Altrimenti lancia lo script del paese, che scarica solo i mesi che mancano e riscrive js/punct-…js e data/…csv.
   Se la fonte non ha ancora pubblicato il mese, i numeri restano quelli di prima.
3. Carica i file cambiati sul sito con tools/punct_push.py (controlli sui numeri compresi; --dry = non carica).
Scrive «changed=1» in $GITHUB_OUTPUT appena la cartella dei riassunti ha un mese nuovo, PRIMA del caricamento: se un controllo
ferma il caricamento il riassunto è salvato lo stesso e il giro dopo non riscarica il mese.
--force lancia lo script del paese anche se il sito è già aggiornato (per rifare i file dopo una correzione al calcolo).
--drop (solo prove, sempre con --dry) cancella prima il riassunto dell'ultimo mese presente, così il giro lo riscarica e lo ricalcola:
prova lo scaricamento e il riassunto sulla macchina del lavoro senza toccare niente.

Cartella dei riassunti (una per paese, tenuta come file della «release» punct-data di trainGB):
  ch  ist-cube/ (anni prima) + ist-cube-h/ (anno in corso)        be  cube/ + ptcar-names.json
  fi  cube/ + stations.json        nl  cube/ + stations-*.csv        de  cube/ + bv-cube/ + stada.json
  it  cube/ (l'archivio di TrainStats, 1,8 GB, si scarica solo quando manca un mese e poi si cancella)
  cz  cube/ + stops.csv (i giorni grezzi di RtView si scaricano solo per i mesi nuovi, uno ogni 5 s come chiesto dall'autore, e sul lavoro si cancellano dopo il riassunto)
  ie  cube/ + stations.xml + codes-<anno>.json (i giorni di Irish Rail si scaricano solo per i mesi nuovi, ~8 richieste al secondo, ~75 minuti
      per un mese, e sul lavoro si cancellano dopo il riassunto; l'orario GTFS attuale, per i codici dei treni, si riscarica ogni volta)
  at  cube/c<AAAAMM>.pkl VUOTI (solo segni «mese fatto», scritti da at_punct.py: l'Austria rilegge ogni volta l'intero file
      di ÖBB, 50 MB, e l'orario GTFS dell'anno, 173 MB, che sul lavoro si cancellano dopo)
  no  q-years-<anno>.json (MAI rifatto: ~100 GB di BigQuery), q-cur/q-ycur dell'ultimo mese, quays.csv, ends-<anno>.csv, se-outline.json
La Norvegia ha bisogno della chiave BigQuery (variabile BQ_KEY = percorso del file): senza, si salta senza errore."""
import calendar, datetime as dt, glob, os, shutil, subprocess, sys, urllib.request
import punct_push

HERE = os.path.dirname(os.path.abspath(__file__))
IE_GTFS = 'https://www.transportforireland.ie/transitData/Data/GTFS_Irish_Rail.zip'
IT_ZIP = 'https://www.dropbox.com/scl/fo/uv5rz6y6gqpkpciyymg0b/ALu4uc7oD0v_iGdFsSYYJZE?rlkey=smo0xhqe4ha7bxjnwfsooagg3&dl=1'


def target(Y, today=None):
    """(anno, mese) dell'ultimo mese intero dell'anno Y, o None se gennaio non è finito."""
    t = today or dt.date.today()
    e = dt.date(t.year, t.month, 1) - dt.timedelta(days=1)
    if e.year > Y: e = dt.date(Y, 12, 31)
    return (e.year, e.month) if e.year == Y else None


def cube_path(cc, src, Y, m):
    ym = '%d%02d' % (Y, m)
    if cc == 'ch': return os.path.join(src, 'ist-cube-h', 'c%s.pkl' % ym)
    if cc == 'no': return os.path.join(src, 'q-cur-%d-%d-%02d-%02d.json' % (Y, Y, m, calendar.monthrange(Y, m)[1]))
    return os.path.join(src, 'cube', 'c%s.pkl' % ym)


def have(cc, src, Y, m): return os.path.exists(cube_path(cc, src, Y, m))


def online_month(cc, Y):
    """Mese a cui arriva la pagina online (0 se non c'è o è di un altro anno)."""
    try:
        b = punct_push.live(('punct-%d.js' % Y) if cc == 'ch' else 'punct-%s-%d.js' % (cc, Y))
        d = punct_push.parse(b.decode('utf-8')) if b else None
        return int(d['to'][5:7]) if d and d.get('y') == Y else 0
    except Exception as e:
        print('pagina online non leggibile:', e); return 0


def run(*a):
    print('>', ' '.join(a), flush=True)
    subprocess.run([sys.executable, '-X', 'utf8'] + [os.path.join(HERE, a[0])] + list(a[1:]), check=True)


def fetch(url, dst):
    req = urllib.request.Request(url, headers={'User-Agent': 'RailPulse/1.0 (+https://railpulse.ch; info@railpulse.ch)'})
    with urllib.request.urlopen(req, timeout=1800) as r, open(dst + '.dl', 'wb') as w:
        while True:
            b = r.read(1 << 22)
            if not b: break
            w.write(b)
    os.replace(dst + '.dl', dst)
    print('scaricato', dst, os.path.getsize(dst) >> 20, 'MB', flush=True)


def country(cc, src, Y, m):
    y = str(Y)
    if cc == 'ch':
        h = os.path.join(src, 'ist-cube-h'); os.makedirs(h, exist_ok=True)
        miss = ['%d-%02d' % (Y, k) for k in range(1, m + 1) if not os.path.exists(os.path.join(h, 'c%d%02d.pkl' % (Y, k)))]
        if miss: run('ist_cube.py', h, *miss, '-j', '2')
        run('ist_punct.py', os.path.join(src, 'ist-cube') + ';' + h, y)
    elif cc == 'be':
        run('be_cubes.py', src, y, y, '-j', '2'); run('be_punct.py', src, y)
    elif cc in ('fi', 'nl', 'de'):
        run(cc + '_punct.py', src, y, '-j', '2')
    elif cc == 'it':
        z = os.path.join(src, 'trainstats.zip')
        try:
            # l'archivio (1,8 GB, Dropbox di un volontario) si scarica solo se manca il riassunto di un mese: una volta al mese
            if not os.path.exists(z) and not have(cc, src, Y, m): fetch(IT_ZIP, z)
            run('it_punct.py', src, y, '-j', '3')
        finally:
            if os.environ.get('GITHUB_ACTIONS') and os.path.exists(z): os.remove(z)   # in locale lo zip resta
    elif cc == 'no':
        run('no_punct.py', src, y)
    elif cc == 'ie':
        try:
            miss = [k for k in range(1, m + 1) if not have(cc, src, Y, k)]
            if miss:
                try: fetch(IE_GTFS, os.path.join(src, 'gtfs.zip'))   # codici dei treni dell'orario attuale, oltre a codes-<anno>.json
                except Exception as e: print("orario GTFS non scaricato (restano i codici dell'anno):", e, flush=True)
                a = '%d%02d01' % (Y, miss[0]); b = '%d%02d%02d' % (Y, miss[-1], calendar.monthrange(Y, miss[-1])[1])
                for k in range(3):   # un giorno con codici senza risposta non si scrive: si riprova (i giorni già scritti si saltano)
                    r = subprocess.run([sys.executable, '-I', '-X', 'utf8', os.path.join(HERE, 'ie_hist.py'), src, 'days', a, b], env=dict(os.environ, RATE=os.environ.get('RATE', '8')))
                    n = len(glob.glob(os.path.join(src, 'days', '%d%02d??.json.gz' % (Y, miss[-1]))))
                    if n == calendar.monthrange(Y, miss[-1])[1]: break
                    print('ie: giorni scaricati del %02d.%d: %d, riprovo' % (miss[-1], Y, n), flush=True)
            run('ie_punct.py', src, y, '-j', '2')
        finally:   # i giorni grezzi non vanno nel file dei riassunti
            if os.environ.get('GITHUB_ACTIONS'): shutil.rmtree(os.path.join(src, 'days'), ignore_errors=True)
    elif cc == 'at':
        try:
            run('at_punct.py', src, y, '--fetch')
        finally:   # i file scaricati (corse, orario GTFS, GeoNetz) non vanno nel file dei riassunti: restano solo i segni dei mesi
            if os.environ.get('GITHUB_ACTIONS'):
                shutil.rmtree(os.path.join(src, 'src'), ignore_errors=True)
                if os.path.exists(os.path.join(src, 'mmtis_zugfahrten.zip')): os.remove(os.path.join(src, 'mmtis_zugfahrten.zip'))
    elif cc == 'cz':
        try:
            run('cz_punct.py', src, y, '-j', '2')
        finally:   # i giorni grezzi (~2,6 MB l'uno) non vanno nel file dei riassunti
            if os.environ.get('GITHUB_ACTIONS'): shutil.rmtree(os.path.join(src, 'days'), ignore_errors=True)


def main():
    a = [x for x in sys.argv[1:] if not x.startswith('-')]
    if len(a) < 2 or a[0] not in ('ch', 'be', 'fi', 'nl', 'de', 'it', 'no', 'cz', 'ie', 'at'): sys.exit(__doc__)
    cc, src = a[0], a[1]; Y = int(a[2]) if len(a) > 2 else 2026
    force, dry, drop = '--force' in sys.argv, '--dry' in sys.argv, '--drop' in sys.argv
    if drop and not dry: sys.exit('--drop solo con --dry')
    t = target(Y)
    if not t: print(cc, 'nessun mese intero per il', Y); return
    if cc == 'no' and not os.environ.get('BQ_KEY') and not have(cc, src, *t):   # con le risposte già salvate la chiave non serve
        print('no: manca la chiave BigQuery (BQ_KEY) e il %02d.%d non è ancora stato chiesto: saltata' % (t[1], t[0])); return
    if drop:
        last = [k for k in range(t[1], 0, -1) if have(cc, src, Y, k)][:1]
        if not last or cc == 'it': sys.exit('--drop: niente da togliere per ' + cc)
        if cc == 'no':   # anche la seconda risposta del mese: il giro rifà le due interrogazioni BigQuery (~35 GB sul TB gratuito)
            for f in glob.glob(os.path.join(src, 'q-ycur-%d-*.json' % Y)): os.remove(f)
        os.remove(cube_path(cc, src, Y, last[0])); print(cc, 'prova: tolto il riassunto del %02d.%d' % (last[0], Y), flush=True)
    om = online_month(cc, Y)
    if om >= t[1] and not force and not drop:
        print(cc, 'niente di nuovo: la pagina online arriva già al %02d.%d' % (t[1], t[0])); return
    was = have(cc, src, *t)
    country(cc, src, *t)
    now = have(cc, src, *t)
    if not now: print(cc, 'la fonte non ha ancora il %02d.%d: i numeri restano quelli di prima' % (t[1], t[0]), flush=True)
    if now and not was and not dry and os.environ.get('GITHUB_OUTPUT'):
        open(os.environ['GITHUB_OUTPUT'], 'a').write('changed=1\n')   # prima del caricamento: se un controllo lo ferma il riassunto resta
    # PUSH_FORCE=1 (ingresso push_force del lavoro, solo a mano): salta i confronti con i numeri online, dopo una correzione voluta agli anni passati
    run('punct_push.py', cc, str(Y), *(['--dry'] if dry else []), *(['--force'] if os.environ.get('PUSH_FORCE') == '1' else []))


if __name__ == '__main__':
    main()
