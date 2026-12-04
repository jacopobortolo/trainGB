"""BigQuery dal computer, con la chiave dell'account di servizio «railpulse-bq» (progetto railpulse-514319, solo «Utente job BigQuery»).
La chiave sta FUORI dal repository: variabile BQ_KEY (percorso del file JSON), predefinita C:/Users/jacop/secrets/railpulse-514319-*.json.

  python -X utf8 tools/bq.py table <progetto.dataset.tabella>        # colonne, righe, dimensione, partizioni
  python -X utf8 tools/bq.py dry  "<SQL>"                            # quanti byte leggerebbe (gratis)
  python -X utf8 tools/bq.py run  "<SQL>" [file.csv] [--max-gb N]    # esegue (si ferma se legge più di N GB, predefinito 50)

Uso da libreria: from bq import query; rows = query(sql, max_gb=50)."""
import glob, json, os, sys, time, csv
import google.auth.transport.requests
from google.oauth2 import service_account

PROJECT = 'railpulse-514319'
API = 'https://bigquery.googleapis.com/bigquery/v2/projects/%s' % PROJECT


def _sess():
    key = os.environ.get('BQ_KEY') or (glob.glob('C:/Users/jacop/secrets/railpulse-514319-*.json') or [None])[0]
    if not key: sys.exit('chiave BigQuery non trovata (BQ_KEY)')
    cr = service_account.Credentials.from_service_account_file(key, scopes=['https://www.googleapis.com/auth/bigquery'])
    return google.auth.transport.requests.AuthorizedSession(cr)


S = None


def sess():
    global S
    if S is None: S = _sess()
    return S


def table(ref):
    p, d, t = ref.split('.')
    r = sess().get('https://bigquery.googleapis.com/bigquery/v2/projects/%s/datasets/%s/tables/%s' % (p, d, t), timeout=60); r.raise_for_status()
    return r.json()


def dry(sql):
    r = sess().post(API + '/jobs', json={'configuration': {'dryRun': True, 'query': {'query': sql, 'useLegacySql': False}}}, timeout=120)
    if r.status_code != 200: sys.exit('errore %s: %s' % (r.status_code, r.text[:800]))
    return int(r.json()['statistics']['totalBytesProcessed'])


def query(sql, max_gb=50):
    b = dry(sql)
    print('legge %.2f GB' % (b / 1e9), file=sys.stderr)
    if b > max_gb * 1e9: sys.exit('fermo: oltre %d GB' % max_gb)
    r = sess().post(API + '/queries', json={'query': sql, 'useLegacySql': False, 'timeoutMs': 60000, 'maxResults': 50000}, timeout=200)
    if r.status_code != 200: sys.exit('errore %s: %s' % (r.status_code, r.text[:800]))
    j = r.json(); job = j['jobReference']['jobId']; loc = j['jobReference'].get('location')
    while not j.get('jobComplete'):
        time.sleep(2)
        j = sess().get(API + '/queries/' + job, params={'location': loc, 'maxResults': 50000, 'timeoutMs': 60000}, timeout=200).json()
    fields = [f['name'] for f in j['schema']['fields']]
    rows = [[c['v'] for c in row['f']] for row in j.get('rows', [])]
    tok = j.get('pageToken')
    while tok:
        k = sess().get(API + '/queries/' + job, params={'location': loc, 'maxResults': 50000, 'pageToken': tok}, timeout=200).json()
        rows += [[c['v'] for c in row['f']] for row in k.get('rows', [])]; tok = k.get('pageToken')
    print('righe %d, fatturati %.2f GB' % (len(rows), int(j.get('totalBytesProcessed', 0)) / 1e9), file=sys.stderr)
    return fields, rows


if __name__ == '__main__':
    a = sys.argv[1:]
    mg = 50
    if '--max-gb' in a: i = a.index('--max-gb'); mg = float(a[i + 1]); del a[i:i + 2]
    if a[0] == 'table':
        t = table(a[1]); s = t.get('schema', {}).get('fields', [])
        print(json.dumps({'rows': t.get('numRows'), 'GB': round(int(t.get('numBytes', 0)) / 1e9, 1), 'partizioni': t.get('timePartitioning'),
                          'cluster': t.get('clustering'), 'creata': t.get('creationTime'), 'descr': t.get('description')}, ensure_ascii=False))
        for f in s: print(' ', f['name'], f['type'], f.get('mode', ''), (f.get('description') or '')[:120])
    elif a[0] == 'dry': print('%.2f GB' % (dry(a[1]) / 1e9))
    elif a[0] == 'run':
        f, rows = query(a[1], mg)
        if len(a) > 2:
            with open(a[2], 'w', encoding='utf-8', newline='') as o: w = csv.writer(o); w.writerow(f); w.writerows(rows)
        else:
            print('\t'.join(f))
            for r in rows[:60]: print('\t'.join('' if v is None else str(v) for v in r))
