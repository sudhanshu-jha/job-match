#!/bin/bash
# Ask the running API to scrape both sources every 2 minutes.
# 202 = scrape started, 409 = one is still running (this round skipped).
#   pipeline/scrape_loop.sh                      # foreground, Ctrl+C to stop
#   nohup pipeline/scrape_loop.sh > scrape-loop.log 2>&1 &
API=${API:-http://localhost:8000}
while true; do
  code=$(curl -s -m 10 -o /dev/null -w "%{http_code}" -X POST -H "Content-Type: application/json" \
    -d '{"source":"both","headless":true}' "$API/api/scrape")
  echo "$(date +%H:%M:%S) $code"
  sleep 120
done
