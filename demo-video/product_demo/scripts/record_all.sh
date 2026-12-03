#!/usr/bin/env bash
# 세 세션을 차례로 녹화한다. 매번 새 데이터 폴더로 실제 분석을 새로 돌린다.
# 사용: product_demo/scripts/record_all.sh [a b c]
set -euo pipefail
DEMO="$(cd "$(dirname "$0")/.." && pwd)"
EVERYAI="${EVERYAI:-$(cd "$DEMO/../.." && pwd)}"  # 앱 저장소 루트
SESSIONS=("$@"); [ ${#SESSIONS[@]} -gt 0 ] || SESSIONS=(a b c)
for s in "${SESSIONS[@]}"; do
  rm -rf "$DEMO/out/recordings/$s" "$DEMO/out/appdata/rec_$s"
  mkdir -p "$DEMO/out/recordings/$s"
  PYTHONPATH="$DEMO/out/app_src/src" BARRIERFREE_DATA_DIR="$DEMO/out/appdata/rec_$s" \
    caffeinate -d "$EVERYAI/.venv/bin/python" "$DEMO/scripts/record_app.py" \
    --session "$s" --out "$DEMO/out/recordings/$s" > "$DEMO/out/recordings/$s/driver.log" 2>&1 \
    && echo "$s ok" || { echo "$s FAILED"; exit 1; }
done
