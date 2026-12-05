"""Irlanda, storico dei ritardi dall'API di Irish Rail: getTrainMovementsXML?TrainId=<codice>&TrainDate=<dd mon yyyy> dà anche per i giorni passati
(almeno dal 2012) ogni fermata della corsa con ora prevista e ora reale al secondo. Nessuna licenza, «as is»: lettura lenta e con nome dichiarato.
Non c'è l'elenco dei treni di un giorno: i codici sono lettera (A, B, D, E, P) + numero 100-999.

  python -I -X utf8 tools/ie_hist.py <cartella> discover <anno>          # prova tutti i 4500 codici su 6 giorni campione -> codes-<anno>.json
  python -I -X utf8 tools/ie_hist.py <cartella> days <AAAAMMGG> <AAAAMMGG> [--every N]   # un giorno alla volta -> days/<AAAAMMGG>.json.gz

Codici provati per un giorno = codici scoperti per quell'anno + quelli dell'orario attuale (gtfs.zip nella cartella, se c'è).
Ritmo: RATE richieste al secondo in tutto (predefinito 4), su altrettanti fili. Un giorno già scritto non si rifà (ripresa dopo un'interruzione).
Riga salvata per corsa: [codice, origine, destinazione, [[località, tipo (O/S/T/D), arrivo previsto, arrivo reale, partenza prevista, partenza reale], …]]
(orari «HH:MM:SS», vuoti se mancano; tipo T = punto di passaggio senza fermata)."""
import concurrent.futures as cf, csv, datetime as dt, gzip, http.client, io, json, os, re, sys, threading, time, urllib.parse, urllib.request, zipfile

URL = 'https://api.irishrail.ie/realtime/realtime.asmx/getTrainMovementsXML?TrainId=%s&TrainDate=%s'
UA = {'User-Agent': 'RailPulse/1.0 (+https://railpulse.ch; info@railpulse.ch)'}
RATE = float(os.environ.get('RATE', '4'))
THREADS = max(4, int(RATE))   # un filo per richiesta al secondo: con RATE più alto servono più connessioni
MON = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec']
LOCK = threading.Lock(); NEXT = [0.0]


def wait():
    with LOCK:
        now = time.time(); t = max(now, NEXT[0]); NEXT[0] = t + 1 / RATE
    if t > now: time.sleep(t - now)


def tag(x, k):
    m = re.search('<%s>([^<]*)</%s>' % (k, k), x)
    return m.group(1) if m else ''


TL = threading.local()
PATH = '/realtime/realtime.asmx/getTrainMovementsXML?TrainId=%s&TrainDate=%s'


def get(path):
    # una connessione per filo, tenuta aperta: aprendone una nuova a ogni richiesta Irish Rail ne lascia cadere circa una su tre (timeout di 21 s)
    c = getattr(TL, 'c', None)
    if c is None: c = TL.c = http.client.HTTPSConnection('api.irishrail.ie', timeout=40)
    try:
        c.request('GET', path, headers=UA); r = c.getresponse(); b = r.read()
        if r.status != 200: raise OSError('HTTP %d' % r.status)
        LAST[0] = time.time()
        return b.decode('utf-8', 'replace')
    except Exception:
        c.close(); TL.c = None; raise


def fetch(code, d):
    q = PATH % (code, urllib.parse.quote('%02d %s %d' % (d.day, MON[d.month - 1], d.year)))
    for k in range(8):   # intoppi passeggeri: nuovi tentativi sempre più distanti (fino a ~6 minuti in tutto)
        wait()
        try:
            b = get(q)
            break
        except Exception as e:
            print('  ', code, d, 'tentativo', k + 1, type(e).__name__, e, flush=True)
            time.sleep(min(90, 2 * 2 ** k))
    else:
        return ERR   # dopo 8 tentativi: il giorno non si scrive e si riprova al giro dopo
    items = b.split('<objTrainMovements>')[1:]
    if not items: return None
    st = []
    for it in items:
        st.append([tag(it, 'LocationCode'), tag(it, 'LocationType'), tag(it, 'ScheduledArrival'), tag(it, 'Arrival'), tag(it, 'ScheduledDeparture'), tag(it, 'Departure')])
    return [code, tag(items[0], 'TrainOrigin'), tag(items[0], 'TrainDestination'), st]


ERR = 'ERR'
LAST = [time.time()]


def watchdog():
    # dopo una pausa del computer le connessioni possono restare appese per ore: se per 10 minuti non arriva nessuna risposta
    # il processo esce (codice 3) e il ciclo che lo lancia lo fa ripartire; i giorni già scritti non si rifanno
    while True:
        time.sleep(30)
        if time.time() - LAST[0] > 600:
            print('nessuna risposta da 10 minuti: esco e riparto', flush=True); os._exit(3)
ALL = [p + str(n) for p in 'ABDEP' for n in range(100, 1000)]


def gtfs_codes(src):
    f = os.path.join(src, 'gtfs.zip')
    if not os.path.exists(f): return set()
    z = zipfile.ZipFile(f)
    return {x['trip_short_name'] for x in csv.DictReader(io.TextIOWrapper(z.open('trips.txt'), 'utf-8-sig')) if x.get('trip_short_name')}


def sample_days(y):
    # 6 giorni: inverno, primavera, estate, autunno; feriale, sabato, domenica (codici diversi nel fine settimana)
    out = []
    for m, wd in ((2, 1), (4, 5), (5, 6), (7, 2), (10, 3), (11, 6)):
        d = dt.date(y, m, 8)
        while d.weekday() != wd: d += dt.timedelta(days=1)
        if d < dt.date.today(): out.append(d)
    return out


def discover(src, y):
    p = os.path.join(src, 'codes-%d.json' % y)
    if os.path.exists(p): return set(json.load(open(p)))
    found = set(); miss = set()
    with cf.ThreadPoolExecutor(THREADS) as ex:
        for d in sample_days(y):
            for c, r in zip(ALL, ex.map(lambda c: fetch(c, d), ALL)):
                if r and r != ERR: found.add(c)
                elif r == ERR: miss.add(c)
            print(y, d, 'codici trovati finora', len(found), flush=True)
    if miss: print(y, 'codici senza risposta (aggiunti per prudenza):', len(miss), flush=True); found |= miss
    json.dump(sorted(found), open(p, 'w'))
    return found


def day(src, d, codes):
    out = os.path.join(src, 'days', d.strftime('%Y%m%d') + '.json.gz')
    if os.path.exists(out): return None
    os.makedirs(os.path.dirname(out), exist_ok=True)
    t = time.time()
    with cf.ThreadPoolExecutor(THREADS) as ex:
        rows = [r for r in ex.map(lambda c: fetch(c, d), sorted(codes)) if r]
    bad = [r for r in rows if r == ERR]
    if bad: print(d, len(bad), 'codici senza risposta: giorno non scritto', flush=True); return None

    with gzip.open(out + '.part', 'wt', encoding='utf-8') as f: json.dump(rows, f, separators=(',', ':'))
    os.replace(out + '.part', out)
    print(d, len(rows), 'corse su', len(codes), 'codici,', round(time.time() - t), 's', flush=True)
    return rows


def main():
    src, cmd = sys.argv[1], sys.argv[2]
    threading.Thread(target=watchdog, daemon=True).start()
    os.makedirs(src, exist_ok=True)
    if cmd == 'discover':
        print(len(discover(src, int(sys.argv[3]))), 'codici')
    elif cmd == 'days':
        a = dt.datetime.strptime(sys.argv[3], '%Y%m%d').date(); b = dt.datetime.strptime(sys.argv[4], '%Y%m%d').date()
        every = int(sys.argv[sys.argv.index('--every') + 1]) if '--every' in sys.argv else 1
        G = gtfs_codes(src); cache = {}
        d = a
        while d <= b:
            if d.year not in cache: cache[d.year] = discover(src, d.year) | G
            day(src, d, cache[d.year])
            d += dt.timedelta(days=every)


if __name__ == '__main__':
    main()
