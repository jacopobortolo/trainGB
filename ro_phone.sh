#!/data/data/com.termux/files/usr/bin/sh
# Romania (dal 8.12.2026): gira sul telefono del titolare (Pixel, app Termux) ogni ~15 giorni con termux-job-scheduler.
# data.gov.ro non risponde ai server di GitHub né a Cloudflare; dal telefono sì. Lo script chiede al sito quali file servono (/api/ro/todo),
# li scarica da data.gov.ro e li invia al sito (/api/ro/put). Il lavoro notturno (tools/ro_xml.py) li legge da lì. Vedi worker/ro.js.
# Chiave: file ~/.ro_key con la chiave RO_PUT_KEY (solo per questo, non quella del lavoro notturno). Registro: ~/ro_phone.log.
# Copia pubblica per l'installazione: https://raw.githubusercontent.com/jacopobortolo/trainGB/main/ro_phone.sh (tenerla uguale a questa).
SITE=https://railpulse.ch
KEY=$(cat "$HOME/.ro_key" 2>/dev/null)
LOG="$HOME/ro_phone.log"
T="${TMPDIR:-$PREFIX/tmp}/ro_file"
[ -n "$KEY" ] || { echo "$(date) manca ~/.ro_key" >> "$LOG"; exit 1; }
echo "$(date) inizio" >> "$LOG"
seen=" "; nok=0; nko=0
# due giri: al primo arrivano gli elenchi dei file di ogni gestore, al secondo il sito sa quali XML chiedere
for pass in 1 2; do
  list=$(curl -fsS --max-time 60 -H "Authorization: Bearer $KEY" "$SITE/api/ro/todo") || { echo "$(date) elenco non letto" >> "$LOG"; exit 1; }
  for u in $list; do
    case "$seen" in *" $u "*) continue ;; esac
    seen="$seen$u "
    if curl -fsSL --retry 3 --retry-delay 10 --max-time 300 -A railpulse.ch -o "$T" "$u" &&
       r=$(curl -fsS --max-time 300 -X PUT -H "Authorization: Bearer $KEY" -H "X-Url: $u" -H "Content-Type: application/octet-stream" --data-binary "@$T" "$SITE/api/ro/put"); then
      nok=$((nok + 1)); echo "$(date) $r ${u##*/}" >> "$LOG"
    else
      nko=$((nko + 1)); echo "$(date) ERRORE ${u##*/}" >> "$LOG"
    fi
  done
done
rm -f "$T"
echo "$(date) fine: $nok inviati, $nko errori" >> "$LOG"
