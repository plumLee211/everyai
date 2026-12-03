#!/usr/bin/env bash
# 장면별 캡처(out/captures/<영상>/*.png)를 3열 콘택트 시트로 묶는다. ocr_check.py 실행 뒤에 쓴다.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
for dir in "$ROOT"/out/captures/*/; do
  name="$(basename "$dir")"
  n=$(ls "$dir"*.png | wc -l | tr -d ' ')
  rows=$(( (n + 2) / 3 ))
  ffmpeg -y -v error -pattern_type glob -i "$dir*.png" \
    -vf "scale=640:360,pad=648:368:4:4:color=0x222222,tile=3x${rows}" -frames:v 1 "$ROOT/out/captures/${name}_contact.png"
  echo "$ROOT/out/captures/${name}_contact.png"
done
