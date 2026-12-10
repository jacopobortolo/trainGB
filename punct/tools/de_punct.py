"""Germania: puntualità di un anno, linea per linea e stazione per stazione, dall'archivio di piebro su Hugging Face
(https://huggingface.co/datasets/piebro/deutsche-bahn-data, CC BY 4.0, NON ufficiale: raccolto dall'API Timetables di Deutsche Bahn).
File: monthly_processed_data/data-AAAA-MM.parquet (una riga per fermata di ogni corsa; tutte le stazioni solo dal 2.11.2025).
  python -X utf8 tools/de_punct.py <cartella> [anno] [-j N]
Serve pyarrow (pacchetti dell'utente: quindi senza -I). Prepara <cartella>/cube/c<AAAAMM>.pkl per ogni mese (scarica il file se manca, lo riassume e lo CANCELLA), poi scrive
js/punct-de-<anno>.js (window.TB_PUNCT, stessa forma di js/punct-2026.js, cc = 'de'), js/punct-de-<anno>-stops.js e i CSV
data/german-train-punctuality-<anno>-*.csv. Nomi e posizioni delle stazioni: <cartella>/stada.json (numero EVA -> [nome, lat, lon, Land],
dall'API Station Data di DB, vedi stada() qui sotto).
Regole (metodo comune delle pagine di puntualità): solo treni (fuori autobus); arrivi alle stazioni tedesche (EVA 80…); ritardo = ora
cambiata - ora prevista, in minuti interi come li dà l'API: puntuale = meno di 3 minuti (0, 1, 2; l'anticipo conta puntuale), seconda cifra
meno di 5 minuti. Arrivi soppressi contati a parte. Scartati ritardi oltre 6 ore e anticipi oltre 1 ora.
Linea: treni regionali e S-Bahn = numero di linea (RE9, S7…), separato per zona (corse con lo stesso numero unite se hanno un capolinea in
comune: la S1 di Berlino e quella di Monaco restano due linee); lunga percorrenza (senza numero di linea) = tipo + coppia di capolinea."""
import collections, csv, datetime as dt, glob, json, os, pickle, re, sys, urllib.request
from multiprocessing import Pool

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
BASE = 'https://huggingface.co/datasets/piebro/deutsche-bahn-data/resolve/main/monthly_processed_data/data-%s-%s.parquet'
UA = {'User-Agent': 'RailPulse/1.0 (+https://railpulse.ch)'}
LONG = {'ICE', 'IC', 'EC', 'ECE', 'EN', 'NJ', 'RJ', 'RJX', 'TGV', 'EST', 'FLX', 'D', 'ES', 'THA', 'IRE_L'}
NOT_TRAIN = {'Bus', 'BUS', 'bus', 'SEV', 'Ersatz', 'Fähre', 'Schiff'}
# sigla del tipo (o dell'impresa) -> nome mostrato accanto alla linea
OPN = {'S': 'S-Bahn', 'RB': 'Regionalbahn', 'RE': 'Regional-Express', 'IRE': 'Interregio-Express', 'ICE': 'ICE', 'IC': 'Intercity', 'EC': 'EuroCity',
       'ECE': 'EuroCity-Express', 'NJ': 'Nightjet', 'EN': 'EuroNight', 'RJ': 'Railjet', 'RJX': 'Railjet Xpress', 'TGV': 'TGV', 'FLX': 'Flixtrain', 'EST': 'Eurostar',
       'ag': 'agilis', 'vlx': 'vlexx', 'ARV': 'Arverio', 'HLB': 'Hessische Landesbahn', 'ERB': 'enno/erixx', 'NX': 'National Express', 'NWB': 'NordWestBahn',
       'ME': 'metronom', 'BRB': 'Bayerische Regiobahn', 'OE': 'ODEG', 'SWE': 'SWEG', 'VIA': 'VIAS', 'AVG': 'AVG (Albtal)', 'EB': 'Erfurter Bahn',
       'MRB': 'Mitteldeutsche Regiobahn', 'NEB': 'Niederbarnimer Eisenbahn', 'STB': 'Süd-Thüringen-Bahn', 'CAN': 'cantus', 'VBG': 'vogtlandbahn',
       'WFB': 'WestfalenBahn', 'TL': 'trilex', 'RT': 'RegioTram', 'OPB': 'oberpfalzbahn', 'CB': 'City-Bahn Chemnitz', 'ENO': 'enno', 'erx': 'erixx',
       'SBB': 'SBB Deutschland', 'TR': 'Transregio', 'NBE': 'nordbahn', 'ABR': 'Abellio', 'RRB': 'Rurtalbahn', 'SBH': 'SBH (Hessen)',
       'BOB': 'Bayerische Oberlandbahn', 'ALX': 'alex', 'WB': 'Westbahn', 'R': 'Regionalzug'}


def stada(src):
    """Numero EVA -> [nome, lat, lon, Land] da Station Data (StaDa) di DB; serve DB_CLIENT_ID e DB_API_KEY (.dev.vars). Scritto una volta."""
    p = os.path.join(src, 'stada.json')
    if os.path.exists(p): return json.load(open(p, encoding='utf-8'))
    import requests
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    env = {}
    for line in open(os.path.join(ROOT, '.dev.vars'), encoding='utf-8'):
        a, _, b = line.partition('='); env[a.strip()] = b.strip().strip('"')
    h = {'DB-Client-Id': env['DB_CLIENT_ID'], 'DB-Api-Key': env['DB_API_KEY'], 'Accept': 'application/json'}
    out = {}
    for off in range(0, 9000, 1000):
        r = requests.get('https://apis.deutschebahn.com/db-api-marketplace/apis/station-data/v2/stations?limit=1000&offset=%d' % off, headers=h, timeout=90); r.raise_for_status()
        res = r.json().get('result', [])
        for x in res:
            for ev in x.get('evaNumbers', []):
                c = ev.get('geographicCoordinates', {}).get('coordinates')
                if c: out['%08d' % ev['number']] = [x['name'], round(c[1], 5), round(c[0], 5), x.get('federalState')]
        if len(res) < 1000: break
    json.dump(out, open(p, 'w', encoding='utf-8'), ensure_ascii=False)
    return out


def files(Y):
    now = dt.date.today()
    return ['%d%02d' % (Y, m) for m in range(1, 13) if dt.date(Y, m, 1) < dt.date(now.year, now.month, 1)]


def month(path, ym=None):
    import pyarrow.parquet as pq, pyarrow.compute as pc
    cols = ['eva', 'train_type', 'line_number', 'train_line_ride_id', 'train_line_station_num', 'arrival_planned_time', 'arrival_change_time', 'arrival_is_canceled']
    f = pq.ParquetFile(path)
    # passo 1: capolinea di ogni corsa (fermata con il numero più basso e più alto)
    END = {}
    for b in f.iter_batches(batch_size=1 << 20, columns=['train_line_ride_id', 'train_line_station_num', 'eva']):
        for r, n, e in zip(b.column(0).to_pylist(), b.column(1).to_pylist(), b.column(2).to_pylist()):
            x = END.get(r)
            if x is None: END[r] = [n, e, n, e]
            else:
                if n < x[0]: x[0] = n; x[1] = e
                if n > x[2]: x[2] = n; x[3] = e
    A = collections.defaultdict(lambda: [0, 0, 0, 0])      # (etichetta, verso, stazione) -> [arrivi, <3 min, <5 min, minuti di ritardo]
    S = collections.defaultdict(lambda: [0, 0, 0, 0])
    D = collections.defaultdict(lambda: [0, 0])
    Hh = collections.defaultdict(lambda: [0, 0])
    LH = collections.defaultdict(lambda: [0, 0])
    R = collections.defaultdict(int)
    SEQ = collections.defaultdict(lambda: [0, 0])
    TY = collections.defaultdict(lambda: collections.Counter())   # (etichetta, verso) -> tipi (per il nome della linea)
    sched = canc = n = far = 0
    K = collections.defaultdict(lambda: [0, 0])   # controllo con i numeri di DB: (lunga percorrenza?) -> [arrivi, entro 5:59 min]
    lo = hi = None
    if ym:
        y0, m0 = int(ym[:4]), int(ym[4:]); e0 = dt.date(1970, 1, 1)
        lo = (dt.date(y0, m0, 1) - e0).days; hi = (dt.date(y0 + m0 // 12, m0 % 12 + 1, 1) - e0).days
    for b in f.iter_batches(batch_size=1 << 20, columns=cols):
        ap = b.column(5); ac = b.column(6)
        pm = pc.divide(pc.cast(ap, 'int64'), 60_000_000_000).to_pylist()        # minuti dall'epoca, ora locale tedesca (come dà l'API)
        cm = pc.divide(pc.cast(ac, 'int64'), 60_000_000_000).to_pylist()
        for ev, ty, ln, rid, num, p, c, cx in zip(b.column(0).to_pylist(), b.column(1).to_pylist(), b.column(2).to_pylist(), b.column(3).to_pylist(),
                                               b.column(4).to_pylist(), pm, cm, b.column(7).to_pylist()):
            if p is None or not ty or ty in NOT_TRAIN or not ev or not ev.startswith('080'): continue
            if lo is not None and not lo <= p // 1440 < hi: continue   # solo i giorni del mese (il file ha anche il bordo del mese prima)
            sched += 1
            if cx: canc += 1; continue
            if c is None: continue
            d = c - p
            if d > 360 or d < -60: far += 1; continue
            n += 1
            o3 = 1 if d < 3 else 0; o5 = 1 if d < 5 else 0; dp = d if d > 0 else 0
            day = p // 1440; h = p % 1440 // 60; we = (day + 3) % 7 >= 5
            a = S[ev]; a[0] += 1; a[1] += o3; a[2] += o5; a[3] += dp
            a = D[day]; a[0] += 1; a[1] += o3
            a = Hh[(h, we)]; a[0] += 1; a[1] += o3
            a = K[ty in LONG]; a[0] += 1; a[1] += 1 if d < 6 else 0
            e = END[rid]
            lab = (ty + ' ' + ln if ln.isdigit() else ln) if ln else (ty if ty in LONG else None)
            if not lab: continue
            di = e[1] + '>' + e[3]; k = (lab, di)
            if num == e[2]: R[k] += 1; TY[k][ty] += 1
            a = A[(lab, di, ev)]; a[0] += 1; a[1] += o3; a[2] += o5; a[3] += dp
            q = SEQ[(lab, di, ev)]; q[0] += num; q[1] += 1
            if not we: a = LH[(lab, di, h)]; a[0] += 1; a[1] += o3
    print(os.path.basename(path), n, 'arrivi su', sched, '| soppressi', canc, '| fuori scala', far, flush=True)
    return dict(A=dict(A), S=dict(S), D=dict(D), H=dict(Hh), LH=dict(LH), R=dict(R), SEQ=dict(SEQ), TY={k: dict(v) for k, v in TY.items()}, K=dict(K),
                sched=sched, canc=canc)


def cube(job):
    src, k = job
    out = os.path.join(src, 'cube', 'c%s.pkl' % k)
    if os.path.exists(out): return out
    f = os.path.join(src, 'data-%s-%s.parquet' % (k[:4], k[4:]))
    if not os.path.exists(f):
        for i in range(3):
            try:
                with urllib.request.urlopen(urllib.request.Request(BASE % (k[:4], k[4:]), headers=UA), timeout=1200) as r, open(f + '.dl', 'wb') as w:
                    while True:
                        b = r.read(1 << 22)
                        if not b: break
                        w.write(b)
                os.replace(f + '.dl', f); break
            except Exception as e:
                print(k, 'scaricamento fallito', i + 1, e, flush=True)
                if i == 2: return None
    q = month(f, k)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out + '.part', 'wb') as w: pickle.dump(q, w)
    os.replace(out + '.part', out)
    if not os.environ.get('KEEP'): os.remove(f)   # KEEP=1: tiene il file (prove)
    return out


def add(dst, src, n):
    for k, v in src.items():
        a = dst.get(k)
        if a is None: dst[k] = list(v) if isinstance(v, list) else v
        elif isinstance(v, list):
            for i in range(n): a[i] += v[i]
        else: dst[k] = a + v


def pretty(lab):
    return re.sub(r'^([A-Za-z]+)(\d)', r'\1 \2', lab)


def main():
    a = [x for x in sys.argv[1:] if not x.startswith('-')]
    J = int(sys.argv[sys.argv.index('-j') + 1]) if '-j' in sys.argv else 4
    if '-j' in sys.argv: a = [x for x in a if x != str(J)]
    src = a[0]; Y = int(a[1]) if len(a) > 1 else 2026
    ST = stada(src)
    if Y < 2026 and os.path.exists(os.path.join(src, 'bv-names.json')):   # stazioni non di DB (assenti da StaDa): nomi da tools/de_bv_lines.py --names
        for k, v in json.load(open(os.path.join(src, 'bv-names.json'), encoding='utf-8')).items(): ST.setdefault(k, v)
    PASTY = Y < 2026   # anni passati: riassunti mensili di tools/de_bv_lines.py (archivio Bahn-Vorhersage, ODbL), niente da scaricare
    if PASTY:
        outs = {os.path.basename(f)[1:7]: f for f in sorted(glob.glob(os.path.join(src, 'bv-cube', 'l%d??.pkl' % Y)))}; ks = sorted(outs)
    else:
        ks = files(Y)
        with Pool(J) as p: outs = dict(zip(ks, p.map(cube, [(src, k) for k in ks])))
    cur = [k for k in ks if outs.get(k)]
    if not cur: sys.exit('nessun mese per il ' + str(Y))
    A, S, D, Hh, LH, R, SEQ, TY, KK = {}, {}, {}, {}, {}, {}, {}, {}, {}; sched = canc = 0
    for k in cur:
        q = pickle.load(open(outs[k], 'rb'))
        if PASTY:   # in questo archivio la stessa linea compare come «S 1» e «S1»: una sola etichetta
            nl = lambda lab: re.sub(r'^([A-Za-z]+) (\d)', r'\1\2', lab)
            for name, w in (('A', 4), ('SEQ', 2), ('LH', 2)):
                z = {}
                for kk, v in q[name].items():
                    if kk[0] is None: continue
                    k2 = (nl(kk[0]),) + kk[1:]; x = z.get(k2)
                    if x is None: z[k2] = list(v)
                    else:
                        for i2 in range(w): x[i2] += v[i2]
                q[name] = z
            z = {}
            for kk, v in q['R'].items():
                if kk[0] is not None: k2 = (nl(kk[0]), kk[1]); z[k2] = z.get(k2, 0) + v
            q['R'] = z; z = {}
            for kk, v in q['TY'].items():
                if kk[0] is not None: z.setdefault((nl(kk[0]), kk[1]), collections.Counter()).update({c: n for c, n in v.items() if c})
            q['TY'] = z
        add(A, q['A'], 4); add(S, q['S'], 4); add(D, q['D'], 2); add(Hh, q['H'], 2); add(LH, q['LH'], 2); add(SEQ, q['SEQ'], 2)
        for kk, v in q['R'].items(): R[kk] = R.get(kk, 0) + v
        for kk, v in q['TY'].items():
            c = TY.setdefault(kk, collections.Counter()); c.update(v)
        sched += q['sched']; canc += q['canc']
        for kk, v in q['K'].items(): x = KK.setdefault(kk, [0, 0]); x[0] += v[0]; x[1] += v[1]
    if PASTY:   # solo i giorni dell'anno (i file sono per giorno UTC)
        e0 = dt.date(1970, 1, 1); D = {k: v for k, v in D.items() if (e0 + dt.timedelta(days=k)).year == Y}
        md = sorted(v[0] for v in D.values())[len(D) // 2]; D = {k: v for k, v in D.items() if v[0] >= 0.2 * md}   # via l'ora di bordo dei giorni lasciati fuori (file per giorno UTC, giorni locali)
    pc = lambda a, b: round(100 * a / b, 1) if b else None
    nm = lambda st: (ST.get(st) or [st])[0]
    T = [sum(v[i] for v in S.values()) for i in range(4)]
    # ---- linee: lunga percorrenza = tipo + coppia di capolinea; regionali = numero di linea, separato per zona (capolinea in comune)
    par = {}

    def find(x):
        while par.setdefault(x, x) != x: par[x] = par[par[x]]; x = par[x]
        return x
    for (lab, di) in R:
        o, d = di.split('>')
        if lab not in LONG: par[find((lab, o))] = find((lab, d))

    def lid_of(lab, di):
        o, d = di.split('>')
        if lab in LONG: return lab + '|' + '~'.join(sorted((o, d)))
        return lab + '|' + find((lab, o))[1]
    lns = collections.defaultdict(lambda: [0, 0, 0, 0]); dirs = collections.defaultdict(dict); LID = {}
    for (lab, di, st), v in A.items():
        lid = LID.get((lab, di)) or LID.setdefault((lab, di), lid_of(lab, di))
        x = lns[lid]
        for i in range(4): x[i] += v[i]
        p = dirs[lid].setdefault(di, {}); w = p.get(st)
        if w is None: p[st] = list(v)
        else:
            for i in range(4): w[i] += v[i]
    RL = collections.defaultdict(int); TYL = collections.defaultdict(collections.Counter); SQ = collections.defaultdict(lambda: [0, 0])
    for (lab, di), v in R.items(): RL[(LID.get((lab, di)) or lid_of(lab, di), di)] += v
    for (lab, di), v in TY.items(): TYL[LID.get((lab, di)) or lid_of(lab, di)].update(v)
    for (lab, di, st), v in SEQ.items():
        q = SQ[(LID[(lab, di)], di, st)]; q[0] += v[0]; q[1] += v[1]
    LHL = collections.defaultdict(lambda: [0, 0])
    for (lab, di, h), v in LH.items():
        lid = LID.get((lab, di))
        if lid: q = LHL[(lid, h)]; q[0] += v[0]; q[1] += v[1]
    MIN_L = 20000
    lines, lstops, lids = [], [], []
    for lid, v in sorted(lns.items(), key=lambda kv: kv[1][1] / kv[1][0]):
        if v[0] < (MIN_L // 2 if lid.split('|')[0] in LONG else MIN_L): continue   # lunga percorrenza: le coppie di capolinea dividono le linee, soglia più bassa
        dd = sorted(dirs[lid].items(), key=lambda kv: -RL.get((lid, kv[0]), 0))
        top = dd[0][0].split('>')
        lab = lid.split('|')[0]; ty = TYL[lid].most_common(1)[0][0] if TYL[lid] else lab
        kind = 'l' if lab in LONG or ty in LONG else 'r'
        op = OPN.get(ty, ty)
        lines.append([op, pretty(lab), nm(top[0]), nm(top[1]), v[0], pc(v[1], v[0]), pc(v[2], v[0]), round(60 * v[3] / v[0]), kind, [pc(v[1], v[0])]]); lids.append(lid)
        out = []; used = set()
        for di, pts in dd:
            if len(out) == 2: break
            if di in used or (out and di.split('>')[1] == out[0][3]): continue
            used.add(di)
            order = sorted(pts, key=lambda st: SQ[(lid, di, st)][0] / SQ[(lid, di, st)][1])
            rows = [[nm(st), pts[st][0], pc(pts[st][1], pts[st][0])] for st in order if pts[st][0] >= 300]
            if len(rows) >= 3: out.append([nm(di.split('>')[1]), RL.get((lid, di), 0), rows, di.split('>')[1]])
        out = [o[:3] for o in out]
        tot = sum(x[0] for (l2, h), x in LHL.items() if l2 == lid)
        hours = [[h, pc(x[1], x[0])] for (l2, h), x in sorted(LHL.items(), key=lambda kv: kv[0][1]) if l2 == lid and x[0] >= max(300, tot / 60)]
        lstops.append([out, hours])
    MIN_S = 20000
    st = sorted((s for s, v in S.items() if v[0] >= MIN_S and s in ST), key=lambda s: -S[s][0])
    stns = [[nm(s), S[s][0], pc(S[s][1], S[s][0]), pc(S[s][2], S[s][0]), ST[s][1], ST[s][2], [pc(S[s][1], S[s][0])]] for s in st]
    iso = lambda day: (dt.date(1970, 1, 1) + dt.timedelta(days=day)).isoformat()
    days = sorted(D)
    cal = sorted([iso(d), pc(v[1], v[0])] for d, v in D.items())
    dl = sorted(cal, key=lambda r: r[1])
    wd = [[0, 0], [0, 0]]
    for d, v in D.items():
        k = 1 if (d + 3) % 7 >= 5 else 0; wd[k][0] += v[0]; wd[k][1] += v[1]
    mm = collections.defaultdict(lambda: [0, 0])
    for d, v in D.items(): m = int(iso(d)[5:7]); mm[m][0] += v[0]; mm[m][1] += v[1]
    hh = collections.defaultdict(lambda: [0, 0])
    for (h, we), v in Hh.items():
        if not we: hh[h][0] += v[0]; hh[h][1] += v[1]
    months = [[m, pc(v[1], v[0])] for m, v in sorted(mm.items())]
    # Anni passati: cubi di tools/de_bv.py (archivio Bahn-Vorhersage, Mobilithek, ODbL) in <src>/bv-cube. Tabella = anni interi, curva = tutti i mesi.
    BV = {}
    for f in sorted(glob.glob(os.path.join(src, 'bv-cube', 'bv*.pkl'))):
        q = pickle.load(open(f, 'rb'))
        if q['y'] < Y: BV[q['y']] = q
    full = [y for y in sorted(BV) if BV[y]['days'] >= 320]   # giorni buoni (tolti quelli mancanti o raccolti male, vedi tools/de_bv_lines.py): 2022 348, 2023 327, 2024 348, 2025 338
    YS = {y: BV[y]['S'] for y in full}; YS[Y] = {int(k): v for k, v in S.items()}
    yy = full + [Y]
    panel = [s for s in YS[Y] if all(YS[y].get(s, (0,))[0] >= 2000 for y in yy)] if full else []
    years = []
    for y in yy:
        n = sum(YS[y][s][0] for s in panel); l = sum(YS[y][s][1] for s in panel)
        if y == Y: a = pc(T[1], T[0])
        else: m = BV[y]['M']; a = pc(sum(v[1] for v in m.values()), sum(v[0] for v in m.values()))
        years.append([y, pc(l, n) if n else None, n, None, a, None])
    monthly = [[ym, pc(v[1], v[0])] for y in sorted(BV) for ym, v in sorted(BV[y]['M'].items()) if v[0] and ym // 100 == y]
    for y in sorted(BV):
        m = BV[y]['M']; t8 = [sum(v[i] for v in m.values()) for i in range(8)]
        print('bv', y, BV[y]['days'], 'giorni', t8[0], 'arrivi p3', pc(t8[1], t8[0]), 'p5', pc(t8[2], t8[0]), 'soppressi', pc(t8[3], t8[0] + t8[3]), 'lp<6', pc(t8[5], t8[4]), 'reg<6', pc(t8[7], t8[6]))
    print('anni', years, 'stazioni fisse', len(panel))
    out = dict(cc='de', y=Y, frm=iso(days[0]), to=iso(days[-1]), days=len(days), n=T[0], sched=sched - canc, runs=sum(R.values()),
               p3=pc(T[1], T[0]), p5=pc(T[2], T[0]), avg=round(60 * T[3] / T[0]), wk=[pc(wd[0][1], wd[0][0]), pc(wd[1][1], wd[1][0])],
               canc=pc(canc, sched), months=months, hours=[[h, pc(v[1], v[0])] for h, v in sorted(hh.items()) if v[0] > T[0] / 200],
               worst=dl[:10], best=dl[-5:][::-1], cal=cal, ops=[], hist=None, lines=lines, stations=stns, k6=[pc(KK[True][1], KK[True][0]), pc(KK[False][1], KK[False][0])], src='bv' if PASTY else 'piebro',
               yy=yy, years=years, panel=len(panel), monthly=monthly + [[Y * 100 + m, p] for m, p in months])
    BVS = 'Source: parsed train delays of Bahn-Vorhersage (Mobilithek, Open Database License; credits: Bahn-Vorhersage, Deutsche Bahn, Trainline, DELFI), unofficial, collected from Deutsche Bahn data. This table is offered under the ODbL. Analysis: RailPulse, https://railpulse.ch/punctuality-de-%d' % Y
    HEAD = "// Generato da tools/de_punct.py dai riassunti di tools/de_bv_lines.py (archivio Bahn-Vorhersage, Mobilithek, ODbL; crediti: Bahn-Vorhersage, Deutsche Bahn, Trainline, DELFI; questi numeri sono offerti con ODbL): non modificare a mano.\n" if PASTY else "// Generato da tools/de_punct.py dall'archivio di piebro (deutsche-bahn-data, CC BY 4.0, non ufficiale, dall'API Timetables di DB): non modificare a mano.\n"
    w = lambda rel, txt: open(os.path.join(ROOT, rel), 'w', encoding='utf-8', newline='\n').write(txt)
    w('js/punct-de-%d.js' % Y, HEAD + 'window.TB_PUNCT = ' + json.dumps(out, ensure_ascii=False, separators=(',', ':')) + ';\n')
    w('js/punct-de-%d-stops.js' % Y, HEAD + 'window.TB_PUNCT_STOPS = ' + json.dumps(lstops, ensure_ascii=False, separators=(',', ':')) + ';\n')
    SRC = BVS if PASTY else 'Source: deutsche-bahn-data by piebro (CC BY 4.0, unofficial, collected from the Deutsche Bahn Timetables API). Analysis: RailPulse, https://railpulse.ch/punctuality-de-%d' % Y

    def wcsv(name, head, rows, src=None):
        with open(os.path.join(ROOT, 'data', 'german-train-punctuality-%d-%s.csv' % (Y, name)), 'w', encoding='utf-8', newline='') as f:
            f.write('# ' + (src or SRC) + '. Period: %s to %s. On time = arrival delay under 3 whole minutes, trains only, German stations.\n' % (out['frm'], out['to']))
            c = csv.writer(f, lineterminator='\n'); c.writerow(head); c.writerows(rows)
    wcsv('lines', ['rank_least_punctual', 'type_or_operator', 'line', 'from', 'to', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'mean_delay_s', 'type'],
         [[i + 1] + r[:8] + ['long-distance' if r[8] == 'l' else 'regional'] for i, r in enumerate(lines)])
    wcsv('stations', ['station', 'arrivals', 'on_time_3min_pct', 'on_time_5min_pct', 'lat', 'lon'], [r[:6] for r in stns])
    wcsv('line-stops', ['line', 'from', 'to', 'towards', 'stop_order', 'stop', 'arrivals', 'on_time_3min_pct'],
         [[lines[i][1], lines[i][2], lines[i][3], d[0], k + 1] + s for i, ds in enumerate(lstops) for d in ds[0] for k, s in enumerate(d[2])])
    wcsv('days', ['date', 'on_time_3min_pct'], cal)
    if len(years) > 1: wcsv('years', ['year', 'on_time_3min_pct_fixed_stations', 'arrivals_fixed_stations', 'on_time_3min_pct_all'], [[y[0], y[1], y[2], y[4]] for y in years],
                                 BVS if PASTY else 'Source: %d from deutsche-bahn-data by piebro (CC BY 4.0); earlier years from the parsed train delays of Bahn-Vorhersage (Open Database License, credits: Bahn-Vorhersage, Deutsche Bahn, Trainline, DELFI). This table is offered under the ODbL. Analysis: RailPulse, https://railpulse.ch/punctuality-de-%d' % (Y, Y))
    print('arrivi', T[0], 'su', sched, 'soppressi', canc, out['canc'], '% | p3', out['p3'], 'p5', out['p5'], 'ritardo medio s', out['avg'], '| linee', len(lines), 'stazioni', len(stns))
    print('controllo DB (entro 5:59): lunga percorrenza', pc(KK[True][1], KK[True][0]), 'regionali', pc(KK[False][1], KK[False][0]))
    print('feriali/fine settimana', out['wk'], 'mesi', months)
    print('peggiori', [(r[0], r[1], r[2], r[3], r[4], r[5]) for r in lines[:10]]); print('migliori', [(r[0], r[1], r[2], r[3], r[5]) for r in lines[-6:]])
    print('lunga percorrenza', [(r[1], r[2], r[3], r[4], r[5]) for r in lines if r[8] == 'l'][:12])
    print('stazioni', [(r[0], r[1], r[2]) for r in stns[:10]], 'giorni peggiori', dl[:5])
    for f in ('js/punct-de-%d.js' % Y, 'js/punct-de-%d-stops.js' % Y): print(f, os.path.getsize(os.path.join(ROOT, f)), 'byte')


if __name__ == '__main__':
    main()
