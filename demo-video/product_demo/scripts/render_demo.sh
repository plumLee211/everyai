#!/usr/bin/env bash
# 빌드 → 렌더링(자막 포함/미포함) → 오디오 결합 → 썸네일. 녹화(record_all.sh, sync.py)와 TTS(tts_demo.py)는 미리 해 둔다.
# 사용: product_demo/scripts/render_demo.sh [draft|looks|delivery]   (기본 delivery)
set -euo pipefail
DEMO="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$(dirname "$DEMO")"
QUALITY="${1:-delivery}"
OUT="$DEMO/out/final"
mkdir -p "$OUT"

python3 "$DEMO/scripts/build_demo.py"

render() {  # $1 프로젝트, $2 출력 이름
  (cd "$DEMO/build/$1" && "$REPO/scripts/hf.sh" render --quality "$QUALITY" --fps 30 -o "$DEMO/build/$1.silent.mp4" --quiet)
  ffmpeg -y -v error -i "$DEMO/build/$1.silent.mp4" -i "$DEMO/build/audio_mix.wav" \
    -map 0:v -map 1:a -c:v copy -c:a aac -b:a 192k -shortest -movflags +faststart "$OUT/$2"
  echo "rendered $OUT/$2"
}

render captioned video-teum-demo.mp4
render clean video-teum-demo_nocaption.mp4

(cd "$DEMO/build/thumb" && "$REPO/scripts/hf.sh" snapshot --at 0.5 >/dev/null)
cp "$DEMO"/build/thumb/.hyperframes/artifacts/snapshots/*/frame-00-at-0.5s.png "$OUT/thumbnail.png"
