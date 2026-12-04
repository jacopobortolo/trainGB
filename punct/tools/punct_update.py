"""Aggiornamento di una pagina di puntualità (lavoro su GitHub, repository pubblico trainGB, workflow punct.yml; anche a mano in locale).

  python tools/punct_update.py <ch|be|fi|nl|de|it|no> <cartella dei riassunti> [anno] [--force] [--dry]

1. Guarda se il riassunto dell'ultimo mese intero c'è già nella cartella: se sì non fa niente (esce 0, «niente di nuovo»).
2. Altrimenti lancia lo script del paese, che scarica solo i mesi che mancano e riscrive js/punct-…js e data/…csv.
   Se la fonte non ha ancora pubblicato il mese, i numeri restano quelli di prima.
3. Carica i file cambiati sul sito con tools/punct_push.py (controlli sui numeri compresi; --dry = non carica).
Scrive «changed=1» in $GITHUB_OUTPUT quando la cartella dei riassunti è cambiata (il lavoro la salva di nuovo).
--force lancia lo script del paese anche se il mese c'è già (per rifare i file dopo una correzione al calcolo).

Cartella dei riassunti (una per paese, tenuta come file della «release» punct-data di trainGB):
  ch  ist-cube/ (anni prima) + ist-cube-h/ (anno in corso)        be  cube/ + ptcar-names.json
  fi  cube/ + stations.json        nl  cube/ + stations-*.csv        de  cube/ + bv-cube/ + stada.json
  it  cube/ (l'archivio di TrainStats, 1,8 GB, si scarica solo quando manca un mese e poi si cancella)
  no  q-years-<anno>.json (MAI rifatto: ~100 GB di BigQuery), q-cur/q-ycur dell'ultimo mese, quays.csv, ends-<anno>.csv, se-outline.json
La Norvegia ha bisogno della chiave BigQuery (variabile BQ_KEY = percorso del file): senza, si salta senza errore."""
import datetime as dt, os, subprocess, sys, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
IT_ZIP = 'https://www.dropbox.com/scl/fo/uv5rz6y6gqpkpciyymg0b/ALu4uc7oD0v_iGdFsSYYJZE?rlkey=smo0xhqe4ha7bxjnwfsooagg3&dl=1'


def target(Y, today=None):
    """(anno, mese) dell'ultimo mese intero dell'anno Y, o None se gennaio non è finito."""
    t = today or dt.date.today()
    e = dt.date(t.year, t.month, 1) - dt.timedelta(days=1)
    if e.year > Y: e = dt.date(Y, 12, 31)
    return (e.year, e.month) if e.year == Y else None


def have(cc, src, Y, m):
    ym = '%d%02d' % (Y, m)
    if cc == 'ch': return os.path.exists(os.path.join(src, 'ist-cube-h', 'c%s.pkl' % ym))
    if cc == 'no':
        import calendar
        return os.path.exists(os.path.join(src, 'q-cur-%d-%d-%02d-%02d.json' % (Y, Y, m, calendar.monthrange(Y, m)[1])))
    return os.path.exists(os.path.join(src, 'cube', 'c%s.pkl' % ym))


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
            if not os.path.exists(z): fetch(IT_ZIP, z)
            run('it_punct.py', src, y, '-j', '3')
        finally:
            if os.environ.get('GITHUB_ACTIONS') and os.path.exists(z): os.remove(z)   # in locale lo zip resta
    elif cc == 'no':
        run('no_punct.py', src, y)


def main():
    a = [x for x in sys.argv[1:] if not x.startswith('-')]
    if len(a) < 2 or a[0] not in ('ch', 'be', 'fi', 'nl', 'de', 'it', 'no'): sys.exit(__doc__)
    cc, src = a[0], a[1]; Y = int(a[2]) if len(a) > 2 else 2026
    force, dry = '--force' in sys.argv, '--dry' in sys.argv
    t = target(Y)
    if not t: print(cc, 'nessun mese intero per il', Y); return
    was = have(cc, src, *t)
    if was and not force:
        print(cc, 'niente di nuovo: il %02d.%d è già riassunto' % (t[1], t[0])); return
    if cc == 'no' and not os.environ.get('BQ_KEY'):
        print('no: manca la chiave BigQuery (BQ_KEY): saltata'); return
    country(cc, src, *t)
    now = have(cc, src, *t)
    if not now: print(cc, 'la fonte non ha ancora il %02d.%d: i numeri restano quelli di prima' % (t[1], t[0]), flush=True)
    run('punct_push.py', cc, str(Y), *(['--dry'] if dry else []))
    if now and not was and os.environ.get('GITHUB_OUTPUT'):
        open(os.environ['GITHUB_OUTPUT'], 'a').write('changed=1\n')


if __name__ == '__main__':
    main()
