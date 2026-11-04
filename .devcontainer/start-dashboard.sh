#!/usr/bin/env bash
# Startet das Dashboard im Hintergrund, falls es noch nicht läuft (Codespace-Start und jedes Öffnen).
cd "$(dirname "$0")/.." || exit 1
if curl -fs -o /dev/null -H "Host: localhost:8501" http://127.0.0.1:8501/api/jobs; then
  echo "Jobfinder-Dashboard läuft bereits auf Port 8501."
  exit 0
fi
# Neueste Code-Version holen (Updates kommen so automatisch beim nächsten Start an)
git pull --ff-only -q origin main 2>/dev/null || echo "Hinweis: git pull nicht möglich – starte mit vorhandenem Stand."
setsid nohup python dashboard.py --no-browser --sync > /tmp/jobfinder-dashboard.log 2>&1 < /dev/null &
for _ in $(seq 1 30); do
  if curl -fs -o /dev/null -H "Host: localhost:8501" http://127.0.0.1:8501/api/jobs; then
    echo "Jobfinder-Dashboard gestartet – öffne es über den Tab „Ports“ (Globus-Symbol bei Port 8501)."
    exit 0
  fi
  sleep 1
done
echo "Dashboard startet nicht – Details: cat /tmp/jobfinder-dashboard.log"
