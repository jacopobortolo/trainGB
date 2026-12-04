"""Repubblica Ceca, storico dei ritardi da RtView/JrUtil di David Koňařík (https://rt.jr.ggu.cz, dati dei treni dal 13.6.2021).
L'API dichiara il riuso senza restrizioni; l'autore ha confermato il 4.12.2026 l'uso per le pagine di puntualità e chiesto:
scaricare un giorno alla volta e lavorare i dati da noi, al massimo 1 richiesta al secondo (noi: una ogni RATE secondi, predefinito 5).

  python -I -X utf8 tools/cz_hist.py <cartella> <AAAAMMGG> <AAAAMMGG>

Una richiesta per giorno: /api/stophistory?tripIdLike=-CZTRAINT-%&fromDate=G&toDate=G (tutti i treni partiti quel giorno, ~25 MB di CSV)
salvata compressa così com'è in <cartella>/days/<AAAAMMGG>.csv.gz (~2,6 MB). Un giorno già scritto non si rifà.
Colonne: tripid, tripstartdate, stopid (-SR70ST-<numero SR70>), tripstopindex, timezone, arrivedat, shouldarriveat, departedat,
shoulddepartat (ora locale, al minuto; il reale vuoto = non rilevato), stopped (t = fermata, f = solo passaggio).
I trip con «nahradni-doprava» sono autobus sostitutivi."""
import datetime as dt, gzip, os, sys, time, urllib.request

URL = 'https://rt.jr.ggu.cz/api/stophistory?tripIdLike=-CZTRAINT-%25&fromDate={d}&toDate={d}'
UA = {'User-Agent': 'RailPulse/1.0 (+https://railpulse.ch; info@railpulse.ch)', 'Accept-Encoding': 'gzip'}
RATE = float(os.environ.get('RATE', '5'))


def fetch(d):
    for k in range(8):
        try:
            r = urllib.request.urlopen(urllib.request.Request(URL.format(d=d.isoformat()), headers=UA), timeout=600)
            b = r.read()
            if r.headers.get('Content-Encoding') == 'gzip': b = gzip.decompress(b)
            if not b.startswith(b'tripid,'): raise OSError('risposta inattesa: %r' % b[:80])
            return b
        except Exception as e:
            print('  ', d, 'tentativo', k + 1, type(e).__name__, e, flush=True)
            time.sleep(min(600, 15 * 2 ** k))
    return None


def main():
    src = sys.argv[1]
    a = dt.datetime.strptime(sys.argv[2], '%Y%m%d').date(); b = dt.datetime.strptime(sys.argv[3], '%Y%m%d').date()
    os.makedirs(os.path.join(src, 'days'), exist_ok=True)
    d = a
    while d <= b:
        out = os.path.join(src, 'days', d.strftime('%Y%m%d') + '.csv.gz')
        if not os.path.exists(out):
            t = time.time(); body = fetch(d)
            if body is None:
                print(d, 'non scaricato: si riprova al giro dopo', flush=True)
            else:
                with gzip.open(out + '.part', 'wb') as f: f.write(body)
                os.replace(out + '.part', out)
                print(d, body.count(b'\n') - 1, 'righe,', round(time.time() - t, 1), 's', flush=True)
            time.sleep(max(0, RATE - (time.time() - t)))
        d += dt.timedelta(days=1)


if __name__ == '__main__':
    main()
