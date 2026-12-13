"""Austria: puntualità di un anno, linea per linea e stazione per stazione, dal file ufficiale «Zuglaufdaten» di ÖBB-Infrastruktur
(data.oebb.at, dataset «Datenbereitstellung gemäß Delegierter Verordnung (EU) 2024/490», CC BY 3.0 AT: citare «Datenquelle: ÖBB-Infrastruktur AG»
con il link a infrastruktur.oebb.at; il portale chiede di accettare le condizioni d'uso: accettate dal titolare il 13.12.2026).
  python -I -X utf8 tools/at_punct.py <cartella> [anno] [--fetch]
<cartella>/mmtis_zugfahrten.zip   il file delle corse (50 MB, un CSV per settimana; --fetch lo riscarica)
<cartella>/src/gtfs<anno>.zip     orario GTFS di ÖBB-Personenverkehr dell'anno (tipo del treno, linea, capolinea pubblici; scaricato se manca)
<cartella>/src/geonetz2024.zip    GeoNetz di ÖBB-Infrastruktur (nome e posizione dei punti della rete, sigla DB640; scaricato se manca)
Scrive js/punct-at-<anno>.js (window.TB_PUNCT, stessa forma delle altre pagine, cc = 'at'), js/punct-at-<anno>-stops.js e i CSV
data/austrian-train-punctuality-<anno>-*.csv. Il file è piccolo: si rilegge tutto ogni volta, nessun riassunto mensile.

DIVERSO dalle altre pagine: il file ha UNA riga per corsa (numero del treno, giorno, primo e ultimo punto della corsa sulla rete ÖBB con ora
prevista e reale al secondo), non una per fermata. Quindi si misura solo la FINE della corsa, e l'ultimo punto non è il marciapiede:
di solito è un punto della rete 1-5 minuti prima del capolinea (scarto mediano 2 minuti, misurato sul 18.2.2026), oppure il confine
per i treni che escono dall'Austria. Regole comuni tenute: puntuale = meno di 180 s, seconda cifra meno di 5 minuti, anticipo = puntuale,
scartati i ritardi oltre 6 ore e gli anticipi oltre un'ora, corse soppresse (file «ausgefallen») contate a parte, solo mesi interi da gennaio.
Tipo e linea: numero del treno → corsa dell'orario GTFS attiva quel giorno (la più vicina per ora d'arrivo); linea = sigla della linea
(S1, REX7, CJX5…; le corse con la stessa sigla e un capolinea in comune sono una linea) oppure tipo + coppia di capolinea (RJ, RJX, NJ, IC…).
Stazione = quella a cui appartiene l'ultimo punto della corsa («… (in Wbf)» → Wien Hbf); confine e punti esteri non sono stazioni."""
import calendar, collections, csv, datetime as dt, io, json, math, os, re, sys, urllib.request, zipfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
UA = {'User-Agent': 'RailPulse/1.0 (+https://railpulse.ch; info@railpulse.ch)'}
ZUG = 'https://static.web.oebb.at/open-data/infra/datenbereitstellung/delVO_mmtis/mmtis_zugfahrten.zip'
GTFS = 'https://static.web.oebb.at/open-data/soll-fahrplan-gtfs/GTFS_Fahrplan_%d.zip'
GEO = 'https://data.oebb.at/dam/jcr:d4780bb2-390e-4288-b540-dff1ae1b27ae/GeoNetz_12-2024.zip'
BINS = 60   # istogramma: passi di 30 s da -5 a +25 minuti
LONG = {'RJ', 'RJX', 'NJ', 'ICE', 'EC', 'IC', 'EN', 'D', 'IR', 'ES', 'WB'}
MIN_LINE, MIN_ST = 1000, 1000
norm = lambda s: re.sub(r'\s+', '', s).upper()


def fetch(url, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=600) as r, open(path + '.part', 'wb') as w:
        while True:
            b = r.read(1 << 20)
            if not b: break
            w.write(b)
    os.replace(path + '.part', path)


def points(src):
    """sigla DB640 senza spazi, in maiuscolo → [nome, lat, lon, confine, sigla della stazione madre]"""
    z = zipfile.ZipFile(os.path.join(src, 'src', 'geonetz2024.zip'))
    inner = [n for n in z.namelist() if n.endswith('GeoJSON.zip')][0]
    g = zipfile.ZipFile(io.BytesIO(z.read(inner)))
    j = json.loads(g.read([n for n in g.namelist() if n.endswith('.json')][0]))
    P = {}
    for f in j['features']:
        p = f['properties']
        if not p.get('RP_DB640'): continue
        nm = p['RP_NAME']; m = re.search(r'\(in ([^)]+)\)\s*$', nm)
        P[norm(p['RP_DB640'])] = [re.sub(r'\s*\(in [^)]+\)\s*$', '', nm), round(p['RP_LAT'], 4), round(p['RP_LON'], 4),
                                  bool(p.get('RP_BORDER')) or nm.startswith(('Staatsgrenze', 'Grenze ')), norm(m.group(1)) if m else None]
    return P


def station(P, code):
    """Stazione a cui appartiene un punto: (chiave, nome, lat, lon) | 'border' | None (sigla sconosciuta: quasi sempre estero)."""
    k = norm(code); p = P.get(k)
    if not p: return None
    if p[3]: return 'border'
    for _ in range(3):
        q = P.get(p[4]) if p[4] else None
        if not q or q is p: break
        k, p = norm(p[4]), q
    return (k, p[0], p[1], p[2])


def timetable(src, Y):
    """numero del treno → [(giorni di servizio, tipo, sigla della linea | '', partenza s, da, arrivo s, a)]"""
    G = zipfile.ZipFile(os.path.join(src, 'src', 'gtfs%d.zip' % Y)); pre = [n for n in G.namelist() if n.endswith('trips.txt')][0][:-9]
    rd = lambda n: csv.DictReader(io.TextIOWrapper(G.open(pre + n), 'utf-8-sig'))
    routes = {r['route_id']: r for r in rd('routes.txt')}
    stops = {}; XY = {}
    rows = list(rd('stops.txt')); byid = {s['stop_id']: s for s in rows}
    for s in rows:
        par = byid.get(s.get('parent_station') or '') or s
        stops[s['stop_id']] = clean(par['stop_name'])
        try: XY[stops[s['stop_id']]] = (round(float(par['stop_lat']), 4), round(float(par['stop_lon']), 4))
        except ValueError: pass
    days = collections.defaultdict(set); D0 = dt.date(Y - 1, 12, 1); D1 = dt.date(Y, 12, 31)
    wk = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']
    for c in rd('calendar.txt'):
        a = max(D0, dt.datetime.strptime(c['start_date'], '%Y%m%d').date()); b = min(D1, dt.datetime.strptime(c['end_date'], '%Y%m%d').date())
        while a <= b:
            if c[wk[a.weekday()]] == '1': days[c['service_id']].add(a.isoformat())
            a += dt.timedelta(1)
    for c in rd('calendar_dates.txt'):
        d = c['date'][:4] + '-' + c['date'][4:6] + '-' + c['date'][6:]
        (days[c['service_id']].add if c['exception_type'] == '1' else days[c['service_id']].discard)(d)
    T = {}
    for t in rd('trips.txt'):
        r = routes[t['route_id']]
        if r['route_type'] != '2': continue
        m = re.match(r'^(.*?)\s*(\d+)$', (t.get('trip_short_name') or '').strip())
        if not m or not m.group(1): continue
        rs = r['route_short_name'].replace(' ', '')
        T[t['trip_id']] = [m.group(2).lstrip('0'), m.group(1).strip(), rs if re.match(r'^(S|R|REX|CJX)\d+$', rs) else '', days[t['service_id']], None, None]
    sec = lambda s: int(s[:2]) * 3600 + int(s[3:5]) * 60 + int(s[6:8])
    for s in rd('stop_times.txt'):
        t = T.get(s['trip_id'])
        if not t: continue
        q = int(s['stop_sequence'])
        if t[4] is None or q < t[4][0]: t[4] = (q, sec(s['departure_time']), stops.get(s['stop_id'], '?'))
        if t[5] is None or q > t[5][0]: t[5] = (q, sec(s['arrival_time']), stops.get(s['stop_id'], '?'))
    out = collections.defaultdict(list)
    for t in T.values():
        if t[4] and t[5]: out[t[0]].append((t[3], t[1], t[2], t[4][1], t[4][2], t[5][1], t[5][2]))
    used = {x[4] for l in out.values() for x in l} | {x[6] for l in out.values() for x in l}
    return out, {k: v for k, v in XY.items() if k in used}


def clean(n):
    n = re.sub(r'\s+(Bahnhof|Bahnhst|Bahnhof \(.*\))$', '', n.strip())
    n = re.sub(r'\s+(železniška postaja|železniška posta|pályaudvar|vasútállomás)$', '', n)
    return n.replace('Hauptbahnhof', 'Hbf')


def main():
    a = [x for x in sys.argv[1:] if not x.startswith('-')]
    src = a[0]; Y = int(a[1]) if len(a) > 1 else 2026
    zf = os.path.join(src, 'mmtis_zugfahrten.zip')
    if '--fetch' in sys.argv or not os.path.exists(zf): fetch(ZUG, zf)
    if not os.path.exists(os.path.join(src, 'src', 'gtfs%d.zip' % Y)): fetch(GTFS % Y, os.path.join(src, 'src', 'gtfs%d.zip' % Y))
    if not os.path.exists(os.path.join(src, 'src', 'geonetz2024.zip')): fetch(GEO, os.path.join(src, 'src', 'geonetz2024.zip'))
    P = points(src); TT, XY = timetable(src, Y)
    GRID = collections.defaultdict(list)
    for nm, (la, lo) in XY.items(): GRID[(int(la * 10), int(lo * 10))].append((nm, la, lo))
    km = lambda la, lo, la2, lo2: math.hypot((la - la2) * 111.2, (lo - lo2) * 111.2 * math.cos(math.radians(la)))

    def nearest(la, lo, lim):
        best = None
        for i in (-1, 0, 1):
            for j in (-1, 0, 1):
                for nm, la2, lo2 in GRID.get((int(la * 10) + i, int(lo * 10) + j), ()):
                    d = km(la, lo, la2, lo2)
                    if d <= lim and (best is None or d < best[0]): best = (d, nm)
        return best and best[1]
    NEAR = {}
    print('punti della rete', len(P), '| numeri di treno nell\'orario', len(TT), flush=True)
    Z = zipfile.ZipFile(zf); ys = str(Y)
    rows = []; cancel = {}
    for n in Z.namelist():
        base = n.endswith('_zugfahrten.csv'); can = n.endswith('_ausgefallen.csv')
        if not (base or can): continue
        for r in csv.DictReader(io.TextIOWrapper(Z.open(n), 'utf-8-sig')):
            if r['betriebstag'][:4] != ys: continue
            if can: cancel[(r['zugnummer'], r['betriebstag'], r['start_betriebsstelle'])] = 1
            else: rows.append(r)
    seen = set(); dup = both = 0; R = []
    for r in rows:
        k = (r['zugnummer'], r['betriebstag'], r['start_betriebsstelle'])
        if k in seen: dup += 1; continue
        seen.add(k)
        if k in cancel: both += 1; continue   # una corsa soppressa non conta tra le previste misurabili
        R.append(r)
    alld = sorted({r['betriebstag'] for r in R})
    # mesi interi, di fila da gennaio: l'ultimo giorno del mese deve essere nei dati
    last = alld[-1]; months_ok = []
    for m in range(1, 13):
        end = '%d-%02d-%02d' % (Y, m, calendar.monthrange(Y, m)[1])
        if end <= last: months_ok.append(m)
        else: break
    if not months_ok: sys.exit('nessun mese intero per il ' + ys)
    lim = '%d-%02d-%02d' % (Y, months_ok[-1], calendar.monthrange(Y, months_ok[-1])[1])
    R = [r for r in R if r['betriebstag'] <= lim]; canc = sum(1 for k in cancel if k[1] <= lim)
    print('corse', len(R), 'fino al', lim, '| soppresse', canc, '| doppioni', dup, '| soppresse presenti anche nel file principale', both, flush=True)
    ts = lambda s: dt.datetime.strptime(s, '%Y-%m-%dT%H:%M:%S%z')
    sod = lambda s: int(s[11:13]) * 3600 + int(s[14:16]) * 60 + int(s[17:19])
    near = lambda x, y: min((x - y) % 86400, (y - x) % 86400)
    S = collections.defaultdict(lambda: [0, 0, 0, 0]); D = collections.defaultdict(lambda: [0, 0]); Hh = collections.defaultdict(lambda: [0, 0])
    HG = [0] * (BINS + 2); RAW = collections.defaultdict(lambda: [0, 0, 0, 0]); LH = collections.defaultdict(lambda: [0, 0])
    SN = {}; n = out_n = 0; kind = collections.Counter(); nomatch = collections.Counter(); unk = collections.Counter(); ended = collections.Counter()
    T4 = [0, 0, 0, 0]; how = collections.Counter()
    for r in R:
        if not r['ankunftzeit_soll'] or not r['ankunftzeit_ist']: continue
        d = (ts(r['ankunftzeit_ist']) - ts(r['ankunftzeit_soll'])).total_seconds()
        if d < -3600 or d > 6 * 3600: out_n += 1; continue
        n += 1; day = r['betriebstag']; we = dt.date.fromisoformat(day).weekday() >= 5
        o3 = 1 if d < 180 else 0; o5 = 1 if d < 300 else 0; dl = d if d > 0 else 0
        T4[0] += 1; T4[1] += o3; T4[2] += o5; T4[3] += dl
        x = D[day]; x[0] += 1; x[1] += o3
        h = int(r['ankunftzeit_soll'][11:13]); x = Hh[(h, we)]; x[0] += 1; x[1] += o3
        bb = int((d + 300) // 30); HG[0 if bb < 0 else BINS + 1 if bb >= BINS else bb + 1] += 1
        st = station(P, r['ziel_betriebsstelle'])
        # tipo e linea dall'orario: la corsa attiva quel giorno più vicina per ora d'arrivo (se manca il giorno, la più vicina tra tutte)
        c = TT.get(r['zugnummer']); t = None
        if c:
            arr = sod(r['ankunftzeit_soll']); act = [q for q in c if day in q[0]] or c
            t = min(act, key=lambda q: near(q[5], arr))
        if st is None: unk[r['ziel_betriebsstelle']] += 1; ended['estero o sconosciuto'] += 1
        elif st == 'border': ended['confine'] += 1
        else:
            # nome pubblico della stazione: il capolinea della corsa dell'orario se è lì vicino (entro 8 km e 10 minuti), altrimenti la
            # stazione dell'orario più vicina al punto (3 km), altrimenti il nome del punto della rete
            nm = None
            if t and near(t[5], arr) <= 600 and t[6] in XY and km(st[2], st[3], XY[t[6]][0], XY[t[6]][1]) <= 8: nm = t[6]
            if nm is None:
                if st[0] not in NEAR: NEAR[st[0]] = nearest(st[2], st[3], 3)
                nm = NEAR[st[0]]
            if nm is None: nm = st[1]; SN.setdefault(nm, (nm, st[2], st[3])); how['punto'] += 1
            else: SN[nm] = (nm,) + XY[nm]; how['orario'] += 1
            ended['stazione'] += 1; x = S[nm]; x[0] += 1; x[1] += o3; x[2] += o5; x[3] += dl
        if not t: nomatch[int(r['zugnummer']) // 1000] += 1; kind['?'] += 1; continue
        kind[t[1]] += 1
        x = RAW[(t[1], t[2], t[4], t[6])]; x[0] += 1; x[1] += o3; x[2] += o5; x[3] += dl
        if not we: x = LH[(t[1], t[2], t[4], t[6], h)]; x[0] += 1; x[1] += o3
    sched = len(R) + canc
    print('misurate', n, 'su', sched, '| scartate (oltre 6 h o un\'ora di anticipo)', out_n, '| fine corsa', dict(ended), flush=True)
    print('tipi', kind.most_common(14)); print('senza corsa nell\'orario, per migliaia del numero', sorted(nomatch.items()))
    print('sigle sconosciute più frequenti', unk.most_common(12)); print('nome della stazione da', dict(how))
    # linee: con la sigla (S1, REX7…) le corse che condividono un capolinea sono la stessa linea; senza, tipo + coppia di capolinea
    par = {}
    def find(x):
        while par.setdefault(x, x) != x: par[x] = par[par[x]]; x = par[x]
        return x
    for (ty, lab, a0, b0) in RAW:
        if lab: par[find((lab, a0))] = find((lab, b0))
    lid_of = lambda ty, lab, a0, b0: ('L', lab, find((lab, a0))) if lab else ('T', ty) + tuple(sorted((a0, b0)))
    LN = collections.defaultdict(lambda: [0, 0, 0, 0]); ENDS = collections.defaultdict(collections.Counter); DEST = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0]))
    LHH = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0])); TYP = collections.defaultdict(collections.Counter)
    for (ty, lab, a0, b0), v in RAW.items():
        lid = lid_of(ty, lab, a0, b0); x = LN[lid]
        for i in range(4): x[i] += v[i]
        ENDS[lid][a0] += v[0]; ENDS[lid][b0] += v[0]; TYP[lid][ty] += v[0]
        q = DEST[lid][b0]; q[0] += v[0]; q[1] += v[1]
    for (ty, lab, a0, b0, h), v in LH.items():
        q = LHH[lid_of(ty, lab, a0, b0)][h]; q[0] += v[0]; q[1] += v[1]
    pc = lambda a, b: round(100 * a / b, 1) if b else None
    lines, lstops = [], []
    for lid, v in sorted(LN.items(), key=lambda kv: kv[1][1] / kv[1][0]):
        if v[0] < MIN_LINE: continue
        if lid[0] == 'L':
            name = lid[1]; e = [k for k, _ in ENDS[lid].most_common(2)]; a0, b0 = (e + e)[:2]
            long = False
        else:
            name = lid[1]; a0, b0 = lid[2], lid[3]; long = lid[1] in LONG
        lines.append(['ÖBB', name, a0, b0, v[0], pc(v[1], v[0]), pc(v[2], v[0]), round(v[3] / v[0]), 'l' if long else 'r', [pc(v[1], v[0])]])
        dd = sorted(DEST[lid].items(), key=lambda kv: -kv[1][0])[:2]
        out = [[nm, q[0], [[nm, q[0], pc(q[1], q[0])]]] for nm, q in dd if q[0] >= 200]
        tot = sum(q[0] for q in LHH[lid].values())
        hours = [[h, pc(q[1], q[0])] for h, q in sorted(LHH[lid].items()) if q[0] >= max(60, tot / 60)]
        lstops.append([out, hours])
    st = sorted((s for s, v in S.items() if v[0] >= MIN_ST), key=lambda s: -S[s][0])
    stns = [[SN[s][0], S[s][0], pc(S[s][1], S[s][0]), pc(S[s][2], S[s][0]), SN[s][1], SN[s][2], [pc(S[s][1], S[s][0])]] for s in st]
    days = sorted(D); cal = sorted([d, pc(v[1], v[0])] for d, v in D.items()); dls = sorted(cal, key=lambda r: r[1])
    wd = [[0, 0], [0, 0]]; mm = collections.defaultdict(lambda: [0, 0])
    for d, v in D.items():
        kk = 1 if dt.date.fromisoformat(d).weekday() >= 5 else 0; wd[kk][0] += v[0]; wd[kk][1] += v[1]
        m = int(d[5:7]); mm[m][0] += v[0]; mm[m][1] += v[1]
    hh = collections.defaultdict(lambda: [0, 0])
    for (h, we), v in Hh.items():
        if not we: hh[h][0] += v[0]; hh[h][1] += v[1]
    months = [[m, pc(v[1], v[0])] for m, v in sorted(mm.items())]
    out = dict(cc='at', y=Y, frm=days[0], to=days[-1], days=len(days), n=T4[0], sched=sched - canc, runs=len(R),
               p3=pc(T4[1], T4[0]), p5=pc(T4[2], T4[0]), avg=round(T4[3] / T4[0]), wk=[pc(wd[0][1], wd[0][0]), pc(wd[1][1], wd[1][0])],
               canc=pc(canc, sched), months=months, hours=[[h, pc(v[1], v[0])] for h, v in sorted(hh.items()) if v[0] > T4[0] / 200],
               worst=dls[:10], best=dls[-5:][::-1], cal=cal, ops=[], hist={'r': HG}, lines=lines, stations=stns,
               yy=[Y], years=[], panel=0, monthly=[[Y * 100 + m, p] for m, p in months],
               end=[pc(ended['stazione'], n), pc(ended['confine'] + ended['estero o sconosciuto'], n)], nol=pc(kind['?'], n))
    HEAD = '// Generato da tools/at_punct.py dal file «Zuglaufdaten» di ÖBB-Infrastruktur (Datenquelle: ÖBB-Infrastruktur AG, CC BY 3.0 AT): non modificare a mano.\n'
    w = lambda rel, txt: open(os.path.join(ROOT, rel), 'w', encoding='utf-8', newline='\n').write(txt)
    w('js/punct-at-%d.js' % Y, HEAD + 'window.TB_PUNCT = ' + json.dumps(out, ensure_ascii=False, separators=(',', ':')) + ';\n')
    w('js/punct-at-%d-stops.js' % Y, HEAD + 'window.TB_PUNCT_STOPS = ' + json.dumps(lstops, ensure_ascii=False, separators=(',', ':')) + ';\n')
    SRC = 'Datenquelle: ÖBB-Infrastruktur AG (https://infrastruktur.oebb.at/de/), CC BY 3.0 AT. Analysis: RailPulse, https://railpulse.ch/punctuality-at-%d' % Y

    def wcsv(name, head, rws):
        with open(os.path.join(ROOT, 'data', 'austrian-train-punctuality-%d-%s.csv' % (Y, name)), 'w', encoding='utf-8', newline='') as f:
            f.write('# ' + SRC + '. Period: %s to %s. One arrival per train run, at the end of its run on the OeBB network. On time = less than 180 s late.\n' % (out['frm'], out['to']))
            c = csv.writer(f, lineterminator='\n'); c.writerow(head); c.writerows(rws)
    wcsv('lines', ['rank_least_punctual', 'operator', 'line', 'from', 'to', 'runs', 'on_time_3min_pct', 'on_time_5min_pct', 'mean_delay_s', 'type'],
         [[i + 1] + r[:8] + ['long-distance' if r[8] == 'l' else 'regional/S-Bahn'] for i, r in enumerate(lines)])
    wcsv('stations', ['station', 'runs_ending_here', 'on_time_3min_pct', 'on_time_5min_pct', 'lat', 'lon'], [r[:6] for r in stns])
    wcsv('days', ['date', 'on_time_3min_pct'], cal)
    print('corse misurate', T4[0], 'su', sched, '| soppresse', canc, out['canc'], '% | p3', out['p3'], 'p5', out['p5'], 'ritardo medio s', out['avg'], '| linee', len(lines), 'stazioni', len(stns))
    print('feriali/fine settimana', out['wk'], 'mesi', months, '| fine corsa in stazione / confine o estero %', out['end'])
    print('peggiori', [(r[1], r[2], r[3], r[4], r[5]) for r in lines[:10]]); print('migliori', [(r[1], r[2], r[3], r[4], r[5]) for r in lines[-6:]])
    print('stazioni', [(r[0], r[1], r[2]) for r in stns[:14]]); print('giorni peggiori', dls[:6])
    for f in ('js/punct-at-%d.js' % Y, 'js/punct-at-%d-stops.js' % Y): print(f, os.path.getsize(os.path.join(ROOT, f)), 'byte')
    # segni «mese fatto» per tools/punct_update.py (stesso nome dei riassunti degli altri paesi, ma vuoti: qui non c'è niente da conservare)
    os.makedirs(os.path.join(src, 'cube'), exist_ok=True)
    for m in months_ok: open(os.path.join(src, 'cube', 'c%d%02d.pkl' % (Y, m)), 'ab').close()


if __name__ == '__main__':
    main()
