"""Norvegia: puntualità di un anno, linea per linea e stazione per stazione, dalla tabella di Entur su Google BigQuery
`ent-data-sharing-ext-prd.realtime_siri_et.realtime_siri_et_last_recorded` (NLOD 1.0, «Data from Entur»; ultimo messaggio SIRI-ET di ogni corsa,
una riga per fermata, dal 2020). Interrogazioni con tools/bq.py (chiave dell'account di servizio del progetto railpulse-514319, fuori dal repository).
  python -X utf8 tools/no_punct.py <cartella> [anno] [--dry]
Le risposte delle interrogazioni restano in <cartella>/q-*.json: si rifanno solo se mancano (cancellarle per rifare).
Scrive js/punct-no-<anno>.js, js/punct-no-<anno>-stops.js e data/norwegian-train-punctuality-<anno>-*.csv.
Regole (metodo comune): solo treni (vehicleMode rail); arrivi alle fermate dopo la prima (sequenceNr > 1) con orario d'arrivo; misurati = non
«estimated» e con arrivalTime; ritardo = arrivalTime - aimedArrivalTime in secondi; puntuale < 180 s, seconda cifra < 5 min; fermate o corse
soppresse contate a parte; ritardi oltre 6 ore o anticipi oltre un'ora scartati; solo stazioni in Norvegia (fuori quelle svedesi delle linee
per Stoccolma, Göteborg, Luleå). La fonte cambia nel tempo (NSB 2020-21, Bane NOR 2021-25, Vy e Go-Ahead dal 2025): una riga per stazione e
orario previsto (doppioni tolti), stazione = nome senza «stasjon»."""
import collections, csv, datetime as dt, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bq

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
T = '`ent-data-sharing-ext-prd.realtime_siri_et.realtime_siri_et_last_recorded`'
SRC = "('FLT','GJB','GOA','NSB','SJN','VYG','VYT','BNR','SJV')"
BINS = 60


def base(frm, to):
    return """WITH b AS (
  SELECT operatingDate dte, lineRef ln, originName o, destinationName de, directionRef dr, REGEXP_EXTRACT(stopPointRef, r'(\\d+)$') q, sequenceNr seq,
    IFNULL(stopCancellation, FALSE) OR IFNULL(journeyCancellation, FALSE) cx,
    NOT IFNULL(estimated, FALSE) AND arrivalTime IS NOT NULL rec,
    TIMESTAMP_DIFF(arrivalTime, aimedArrivalTime, SECOND) d, aimedArrivalTime a
  FROM %s
  WHERE dataSource IN %s AND vehicleMode = 'rail' AND operatingDate BETWEEN '%s' AND '%s' AND sequenceNr > 1 AND aimedArrivalTime IS NOT NULL
  QUALIFY ROW_NUMBER() OVER (PARTITION BY LOWER(REGEXP_REPLACE(stopPointName, r' (stasjon|station)$', '')), aimedArrivalTime
                             ORDER BY (NOT IFNULL(estimated, FALSE) AND arrivalTime IS NOT NULL) DESC, dataSource DESC) = 1),
m AS (SELECT *, rec AND NOT cx AND d BETWEEN -3600 AND 21600 ok FROM b)
""" % (T, SRC, frm, to)


AGG = "COUNT(*) sch, COUNTIF(cx) cx, COUNTIF(ok) n, COUNTIF(ok AND d < 180) l3, COUNTIF(ok AND d < 300) l5, SUM(IF(ok AND d > 0, d, 0)) ds, SUM(IF(ok, seq, 0)) sq, COUNTIF(seq = 2) r2"


def q_cur(Y, last):
    return base('%d-01-01' % Y, last) + """, z AS (SELECT *, EXTRACT(HOUR FROM a AT TIME ZONE 'Europe/Oslo') hr, EXTRACT(DAYOFWEEK FROM dte) IN (1, 7) we,
  IF(ok, DIV(d + 300, 30), NULL) bn FROM m)
SELECT GROUPING(ln) gl, GROUPING(q) gq, GROUPING(dte) gd, GROUPING(hr) gh, GROUPING(bn) gb, GROUPING(o) go,
  ln, o, de, dr, q, CAST(dte AS STRING) day, hr, we, bn, """ + AGG + """
FROM z GROUP BY GROUPING SETS ((ln, o, de, dr, q), (dte, q), (hr, we, q), (ln, hr, we), (bn, q))"""


def q_years(last):
    return base('2020-01-01', last) + """SELECT GROUPING(ln) gl, GROUPING(mo) gm, y, mo, ln, q, """ + AGG + """
FROM (SELECT *, EXTRACT(YEAR FROM dte) y, EXTRACT(MONTH FROM dte) mo FROM m) GROUP BY GROUPING SETS ((y, mo, q), (y, ln, q))"""


def q_ycur(Y, last):
    # i mesi dell'anno in corso nella stessa forma di q_years: l'interrogazione di tutti gli anni (~100 GB) si fa UNA volta
    # (q-years-<anno>.json, da cui si tengono solo gli anni prima), quella dell'anno in corso si rifà a ogni mese nuovo (~20 GB)
    return base('%d-01-01' % Y, last) + """SELECT GROUPING(ln) gl, GROUPING(mo) gm, y, mo, ln, q, """ + AGG + """
FROM (SELECT *, EXTRACT(YEAR FROM dte) y, EXTRACT(MONTH FROM dte) mo FROM m) GROUP BY GROUPING SETS ((y, mo, q), (y, ln, q))"""


def last_day(Y, today=None):
    """Ultimo giorno dell'ultimo mese intero dell'anno Y (None se gennaio non è ancora finito)."""
    t = today or dt.date.today()
    e = dt.date(t.year, t.month, 1) - dt.timedelta(days=1)
    if e.year > Y: e = dt.date(Y, 12, 31)
    return e.isoformat() if e.year == Y else None


def cached(path, sql, dry):
    if os.path.exists(path): return json.load(open(path, encoding='utf-8'))
    print('interrogazione: %.1f GB' % (bq.dry(sql) / 1e9), flush=True)
    if dry: return None
    f, rows = bq.query(sql, max_gb=120)
    out = [dict(zip(f, r)) for r in rows]
    json.dump(out, open(path, 'w', encoding='utf-8'))
    return out


def feed_names(cc):
    """Nomi del feed delle righe che l'elenco chiama col nome unico (js/st-raw.js, «paese:codice|nome del feed», dal 22.12.2026). Queste pagine tengono
    i nomi di prima: così nomi delle stazioni, abbinamento per nome e indirizzi delle linee non cambiano quando un elenco viene rinominato."""
    try: t = open(os.path.join(ROOT, 'js', 'st-raw.js'), encoding='utf-8').read()
    except OSError: return {}
    m = re.search(r'TB_STRAW = "((?:[^"\\]|\\.)*)"', t)
    out = {}
    for ln in (json.loads('"' + m.group(1) + '"').split('\n') if m else []):
        k, _, n = ln.partition('|')
        if k.startswith(cc + ':'): out[k[len(cc) + 1:]] = n
    return out


def stations():
    s = open(os.path.join(ROOT, 'js', 'no-stations.js'), encoding='utf-8').read()
    U = {}; F = feed_names('no')
    for line in re.search(r'TB_UK = "(.*?)";', s, re.S).group(1).split('\\n'):
        p = line.split('|')
        if len(p) >= 4: U[p[0]] = [F.get(p[0], p[1]), float(p[2]), float(p[3])]
    Q = json.loads(re.search(r'TB_NOQ = (\{.*?\});', s, re.S).group(1))
    return U, Q


def inside(lon, lat, polys):
    for poly in polys:
        for ring in poly[:1]:
            c = False; n = len(ring)
            for i in range(n):
                x1, y1 = ring[i]; x2, y2 = ring[i - 1]
                if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1: c = not c
            if c: return True
    return False


def main():
    a = [x for x in sys.argv[1:] if not x.startswith('-')]
    src = a[0]; Y = int(a[1]) if len(a) > 1 else 2026; dry = '--dry' in sys.argv
    last = last_day(Y)
    if not last: sys.exit('nessun mese intero per il %d' % Y)
    cur = cached(os.path.join(src, 'q-cur-%d-%s.json' % (Y, last)), q_cur(Y, last), dry)
    yf = os.path.join(src, 'q-years-%d.json' % Y)
    if not os.path.exists(yf): sys.exit('manca %s (tutti gli anni, ~100 GB di interrogazione): non si rifà da qui' % yf)
    ycur = cached(os.path.join(src, 'q-ycur-%d-%s.json' % (Y, last)), q_ycur(Y, last), dry)
    if dry: return
    yrs = [r for r in json.load(open(yf, encoding='utf-8')) if int(r['y'] or 0) < Y] + ycur
    for f in os.listdir(src):   # le risposte dei mesi prima non servono più
        if re.fullmatch(r'q-y?cur-%d-\d{4}-\d\d-\d\d\.json' % Y, f) and last not in f: os.remove(os.path.join(src, f))
    U, QM = stations()
    # stazioni estere = dentro il contorno della Svezia (js/se-areas.js a piena risoluzione, esportato in <cartella>/se-outline.json):
    # il contorno semplificato della Norvegia lascerebbe fuori le stazioni sulla costa
    SE = [[r] for r in json.load(open(os.path.join(src, 'se-outline.json'), encoding='utf-8'))]
    BYNAME = {}
    for sid, u in U.items(): BYNAME.setdefault(re.sub(r' (stasjon|station)$', '', u[0]).lower(), u)
    sn_cache = {}
    # quay -> stazione (nome, lat, lon) e se sta in Norvegia; i marciapiedi sconosciuti prendono il nome dall'inventario (quays.csv)
    QN = {}
    qf = os.path.join(src, 'quays.csv')
    if os.path.exists(qf):
        for r in csv.DictReader(open(qf, encoding='utf-8')): QN[r['q']] = re.sub(r' (stasjon|station)$', '', r['sn'] or '')

    def st_of(q):
        if q in sn_cache: return sn_cache[q]
        sid = QM.get(q); u = U.get(sid) if sid else None
        if u:
            nm = re.sub(r' (stasjon|station)$', '', u[0]); r = (nm, u[1], u[2], not inside(u[2], u[1], SE))
        else:
            nm = QN.get(q) or ('?' + str(q)); u = BYNAME.get(nm.lower())   # marciapiede nuovo: posizione dal nome
            r = (nm, u[1], u[2], not inside(u[2], u[1], SE)) if u else (nm, None, None, True)
        sn_cache[q] = r; return r
    I = lambda v: int(v or 0)
    pc = lambda a, b: round(100 * a / b, 1) if b else None
    lab = lambda ln: (ln or '').split(':')[-1]
    # ---- anno in corso
    A = collections.defaultdict(lambda: [0, 0, 0, 0]); S = collections.defaultdict(lambda: [0, 0, 0, 0]); D = collections.defaultdict(lambda: [0, 0])
    Hh = collections.defaultdict(lambda: [0, 0]); LH = collections.defaultdict(lambda: [0, 0]); R = collections.defaultdict(int)
    SEQ = collections.defaultdict(lambda: [0, 0]); HG = [0] * (BINS + 2); sched = canc = 0; foreign = set(); OPS = {}
    for r in cur:
        gl, gq, gd, gh, gb, go = (I(r[k]) for k in ('gl', 'gq', 'gd', 'gh', 'gb', 'go'))
        if not gq:
            nm, la, lo, no = st_of(r['q'])
            if not no: foreign.add(nm); continue
        n, l3, l5, ds = I(r['n']), I(r['l3']), I(r['l5']), I(r['ds'])
        if not gl and not go and not gq:     # (ln, o, de, q)
            lid = lab(r['ln']); di = (r['o'] + '>' + r['de']) if r['o'] and r['de'] else '#' + str(r['dr'] or '')
            if lid and ':' in (r['ln'] or ''): OPS[lid] = r['ln'].split(':')[0]
            if lid:
                x = A[(lid, di, nm)]; x[0] += n; x[1] += l3; x[2] += l5; x[3] += ds
                q2 = SEQ[(lid, di, nm)]; q2[0] += I(r['sq']); q2[1] += n
                R[(lid, di)] += I(r['r2'])
            x = S[nm]; x[0] += n; x[1] += l3; x[2] += l5; x[3] += ds
            sched += I(r['sch']); canc += I(r['cx'])
            S.setdefault(nm, x); S[nm]
            sn_cache.setdefault(('pos', nm), (la, lo))
        elif not gd:                          # (dte, q)
            x = D[r['day']]; x[0] += n; x[1] += l3
        elif not gh and not gq:               # (hr, we, q)
            x = Hh[(I(r['hr']), r['we'] in (True, 'true'))]; x[0] += n; x[1] += l3
        elif not gh and not gl:               # (ln, hr, we)
            if r['we'] not in (True, 'true') and lab(r['ln']):
                x = LH[(lab(r['ln']), I(r['hr']))]; x[0] += n; x[1] += l3
        elif not gb and r['bn'] is not None:  # (bn, q)
            b = I(r['bn']); HG[0 if b < 0 else BINS + 1 if b >= BINS else b + 1] += n
    TT = [sum(v[i] for v in S.values()) for i in range(4)]
    ENDS = {}; best = {}
    ef = os.path.join(src, 'ends-%d.csv' % Y)   # SELECT lineRef, directionRef, prima e ultima fermata di ogni corsa, quante corse (vedi CLAUDE.md)
    if os.path.exists(ef):
        for r in csv.DictReader(open(ef, encoding='utf-8')):
            k = (lab(r['ln']), r['dr'] or ''); c = int(r['c'])
            if c > best.get(k, 0): best[k] = c; ENDS[k] = [re.sub(r' (stasjon|station)$', '', r['f']), re.sub(r' (stasjon|station)$', '', r['l'])]
    print('stazioni estere tolte:', sorted(foreign))
    print('anno', Y, 'arrivi misurati', TT[0], 'p3', pc(TT[1], TT[0]), 'p5', pc(TT[2], TT[0]), 'previsti', sched, 'soppressi', pc(canc, sched))
    unk = sorted(((v[0], k) for k, v in S.items() if k.startswith('?') or sn_cache.get(('pos', k), (None,))[0] is None), reverse=True)[:15]
    print('stazioni senza posizione (prime 15):', unk)
    # linee
    lns = collections.defaultdict(lambda: [0, 0, 0, 0]); dirs = collections.defaultdict(dict)
    for (lid, di, st), v in A.items():
        x = lns[lid]
        for i in range(4): x[i] += v[i]
        dirs[lid].setdefault(di, {})[st] = v
    lines, lstops, lids = [], [], []
    for lid, v in sorted(lns.items(), key=lambda kv: kv[1][1] / max(1, kv[1][0])):
        if v[0] < 10000: continue
        dd = sorted(dirs[lid].items(), key=lambda kv: -R.get((lid, kv[0]), 0))
        def ends(di):   # capolinea: dal nome della corsa o, se manca (Vy), dalla coppia prima/ultima fermata più frequente del verso (ends-<anno>.csv)
            if not di.startswith('#'): return [re.sub(r' (stasjon|station)$', '', x) for x in di.split('>')]
            if (lid, di[1:]) in ENDS: return ENDS[(lid, di[1:])]
            pts = dirs[lid][di]; o = sorted((s for s in pts if pts[s][0] >= 100) or pts, key=lambda st: SEQ[(lid, di, st)][0] / max(1, SEQ[(lid, di, st)][1]))
            return [o[0], o[-1]]
        an, bn_ = ends(dd[0][0])
        cs = OPS.get(lid, '')
        kind = 'l' if re.match(r'^F\d', lid) or (cs == 'GOA' and lid in ('50', '51', '52')) else 'r'   # F = lunga percorrenza (Vy, SJ); 50-52 = Sørlandsbanen e Jærbanen lunghe di Go-Ahead
        rel = {'FLY1': 'Flytoget', 'FLY2': 'Flytoget'}.get(lid, lid)
        opn = {'VYG': 'Vy', 'NSB': 'Vy', 'GOA': 'Go-Ahead', 'FLT': 'Flytoget', 'SJN': 'SJ Nord', 'SJV': 'SJ', 'BNR': ''}.get(cs, cs)
        lines.append([opn, rel, an, bn_, v[0], pc(v[1], v[0]), pc(v[2], v[0]), round(v[3] / v[0]), kind, [pc(v[1], v[0])]]); lids.append(lid)
        out = []; used = set()
        for di, pts in dd:
            if len(out) == 2: break
            ee = tuple(sorted(ends(di)))
            if ee in used and not di.startswith('#'): continue
            used.add(ee)
            order = sorted(pts, key=lambda st: SEQ[(lid, di, st)][0] / max(1, SEQ[(lid, di, st)][1]))
            rows = [[st, pts[st][0], pc(pts[st][1], pts[st][0])] for st in order if pts[st][0] >= 300]
            if len(rows) >= 3: out.append([ends(di)[1], R.get((lid, di), 0), rows])
        tot = sum(x[0] for (l2, h), x in LH.items() if l2 == lid)
        hours = [[h, pc(x[1], x[0])] for (l2, h), x in sorted(LH.items(), key=lambda kv: kv[0][1]) if l2 == lid and x[0] >= max(300, tot / 60)]
        lstops.append([out, hours])
    # stazioni
    POS = {k[1]: v for k, v in sn_cache.items() if isinstance(k, tuple)}
    st = sorted((s for s, v in S.items() if v[0] >= 3000 and POS.get(s, (None,))[0] is not None), key=lambda s: -S[s][0])
    stns = [[s, S[s][0], pc(S[s][1], S[s][0]), pc(S[s][2], S[s][0]), POS[s][0], POS[s][1], [pc(S[s][1], S[s][0])]] for s in st]
    days = sorted(D)
    cal = sorted([d, pc(v[1], v[0])] for d, v in D.items() if v[0])
    dl = sorted(cal, key=lambda r: r[1])
    wd = [[0, 0], [0, 0]]
    for d, v in D.items():
        k = 1 if dt.date.fromisoformat(d).weekday() >= 5 else 0; wd[k][0] += v[0]; wd[k][1] += v[1]
    mm = collections.defaultdict(lambda: [0, 0])
    for d, v in D.items(): m = int(d[5:7]); mm[m][0] += v[0]; mm[m][1] += v[1]
    hh = collections.defaultdict(lambda: [0, 0])
    for (h, we), v in Hh.items():
        if not we: hh[h][0] += v[0]; hh[h][1] += v[1]
    months = [[m, pc(v[1], v[0])] for m, v in sorted(mm.items())]
    # ---- anni (interi) e mesi
    YS = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0])); YM = collections.defaultdict(lambda: [0, 0, 0])
    YL = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0])); YLS = collections.defaultdict(lambda: collections.defaultdict(set))
    for r in yrs:
        nm, la, lo, no = st_of(r['q'])
        if not no: continue
        y = I(r['y']); n, l3 = I(r['n']), I(r['l3'])
        if not I(r['gm']):
            x = YS[y][nm]; x[0] += n; x[1] += l3
            z = YM[(y, I(r['mo']))]; z[0] += n; z[1] += l3; z[2] += I(r['sch']) - I(r['cx'])
        else:
            lid = lab(r['ln'])
            if lid:
                x = YL[y][lid]; x[0] += n; x[1] += l3
                if n >= 50: YLS[y][lid].add(nm)
    full = [y for y in sorted(YS) if y < Y and sum(1 for (yy_, m) in YM if yy_ == y) == 12 and min(YM[(y, m)][0] for m in range(1, 13)) > 0]
    yy = full + [Y]
    YS[Y] = {k: v[:2] for k, v in S.items()}
    SCH = {y: sum(v[2] for (yy_, m), v in YM.items() if yy_ == y) for y in full}; SCH[Y] = sched - canc
    tot = lambda Sx: [sum(v[i] for v in Sx.values()) for i in range(2)]
    panel = [s for s in S if all(s in YS[y] and YS[y][s][0] >= 2000 for y in yy)]
    years = []
    for y in yy:
        t = tot(YS[y]); n = sum(YS[y][s][0] for s in panel); l = sum(YS[y][s][1] for s in panel)
        years.append([y, pc(l, n), n, pc(t[0], SCH[y]), pc(t[1], t[0]), None])
    monthly = [[y * 100 + m, pc(v[1], v[0])] for (y, m), v in sorted(YM.items()) if v[0] and y in full] + [[Y * 100 + m, p] for m, p in months]
    mine = {lid: set(s for (l2, di, s), v in A.items() if l2 == lid and v[0] >= 50) for lid in lns}

    def ln_hist(lid, curv):
        out = []
        for y in yy:
            if y == Y: out.append(curv); continue
            v = YL[y].get(lid); o = YLS[y].get(lid, set()); m2 = mine[lid]
            j = len(m2 & o) / len(m2 | o) if (m2 | o) else 0
            out.append(pc(v[1], v[0]) if v and v[0] >= 8000 and j >= .6 else None)
        return out
    for lid, r in zip(lids, lines): r[9] = ln_hist(lid, r[5])
    for s, r in zip(st, stns):
        r[6] = [pc(YS[y][s][1], YS[y][s][0]) if s in YS[y] and YS[y][s][0] >= 2000 else None for y in yy]
    print('anni interi', full, '| insieme fisso', len(panel), 'stazioni')
    print('anni (anno, tutte, insieme fisso, copertura)', [(y[0], y[4], y[1], y[3]) for y in years])
    out = dict(cc='no', y=Y, frm=days[0], to=days[-1], days=len(days), n=TT[0], sched=sched - canc, runs=sum(R.values()),
               p3=pc(TT[1], TT[0]), p5=pc(TT[2], TT[0]), avg=round(TT[3] / TT[0]), wk=[pc(wd[0][1], wd[0][0]), pc(wd[1][1], wd[1][0])],
               canc=pc(canc, sched), months=months, hours=[[h, pc(v[1], v[0])] for h, v in sorted(hh.items()) if v[0] > TT[0] / 200],
               worst=dl[:10], best=dl[-5:][::-1], cal=cal, ops=[], hist={'r': HG}, lines=lines, stations=stns,
               yy=yy, years=years, panel=len(panel), monthly=monthly)
    HEAD = '// Generato da tools/no_punct.py dalla tabella SIRI-ET di Entur su BigQuery (Data from Entur, NLOD 1.0): non modificare a mano.\n'
    w = lambda rel, txt: open(os.path.join(ROOT, rel), 'w', encoding='utf-8', newline='\n').write(txt)
    w('js/punct-no-%d.js' % Y, HEAD + 'window.TB_PUNCT = ' + json.dumps(out, ensure_ascii=False, separators=(',', ':')) + ';\n')
    w('js/punct-no-%d-stops.js' % Y, HEAD + 'window.TB_PUNCT_STOPS = ' + json.dumps(lstops, ensure_ascii=False, separators=(',', ':')) + ';\n')
    SRCT = 'Source: Data from Entur (SIRI-ET history on BigQuery, NLOD 1.0). Analysis: RailPulse, https://railpulse.ch/punctuality-no-%d' % Y

    def wcsv(name, head, rows):
        with open(os.path.join(ROOT, 'data', 'norwegian-train-punctuality-%d-%s.csv' % (Y, name)), 'w', encoding='utf-8', newline='') as f:
            f.write('# ' + SRCT + '. Period: %s to %s. On time = arrival less than 180 s after the timetable, trains only, Norwegian stations.\n' % (out['frm'], out['to']))
            c = csv.writer(f, lineterminator='\n'); c.writerow(head); c.writerows(rows)
    wcsv('lines', ['rank_least_punctual', 'operator', 'line', 'from', 'to', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'mean_delay_s', 'type'],
         [[i + 1] + r[:8] + ['long-distance' if r[8] == 'l' else 'local/regional'] for i, r in enumerate(lines)])
    wcsv('stations', ['station', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'lat', 'lon'], [r[:6] for r in stns])
    wcsv('line-stops', ['line', 'from', 'to', 'towards', 'stop_order', 'stop', 'arrivals', 'on_time_3min_pct'],
         [[lines[i][1], lines[i][2], lines[i][3], d[0], k + 1] + s for i, ds in enumerate(lstops) for d in ds[0] for k, s in enumerate(d[2])])
    wcsv('days', ['date', 'on_time_3min_pct'], cal)
    wcsv('years', ['year', 'on_time_3min_pct_fixed_stations', 'arrivals_fixed_stations', 'measured_pct', 'on_time_3min_pct_all'], [[y[0], y[1], y[2], y[3], y[4]] for y in years])
    print('linee', len(lines), 'stazioni', len(stns), '| feriali/fine settimana', out['wk'])
    print('peggiori', [(r[1], r[2], r[3], r[4], r[5]) for r in lines[:8]]); print('migliori', [(r[1], r[2], r[3], r[5]) for r in lines[-5:]])
    print('stazioni', [(r[0], r[1], r[2]) for r in stns[:10]], 'giorni peggiori', dl[:5])
    for f in ('js/punct-no-%d.js' % Y, 'js/punct-no-%d-stops.js' % Y): print(f, os.path.getsize(os.path.join(ROOT, f)), 'byte')


if __name__ == '__main__':
    main()
