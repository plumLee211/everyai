#!/usr/bin/env bash
# 네 편을 빌드·렌더링하고 SRT를 만든다. TTS는 미리 scripts/tts.py로 만들어 둔다(data/a_digital_edu/timing.json).
# 사용: scripts/render_all.sh [draft|looks|delivery]   (기본 delivery)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
QUALITY="${1:-delivery}"
OUT="$ROOT/out/final"
mkdir -p "$OUT"
cd "$ROOT"

render() {  # $1 video, $2 variant, $3 output name
  python3 scripts/build.py "$1" "$2" >/dev/null
  (cd "build/$1_$2" && "$ROOT/scripts/hf.sh" render --quality "$QUALITY" --fps 30 -o "$OUT/$3.mp4" --quiet)
  echo "rendered $OUT/$3.mp4"
}

render a_digital_edu normal A_digital_edu_normal
python3 scripts/build_srt.py a_digital_edu normal "$OUT/A_digital_edu_normal.srt"
render a_digital_edu error A_digital_edu_error
python3 scripts/build_srt.py a_digital_edu error "$OUT/A_digital_edu_error.srt"
render b_culture_event music B_culture_event_music

# 무음본: 오디오 요소 없이 렌더링한 뒤 오디오 트랙 자체를 뺀다.
render b_culture_event silent B_culture_event_silent_tmp
ffmpeg -y -v error -i "$OUT/B_culture_event_silent_tmp.mp4" -map 0:v -c:v copy -an "$OUT/B_culture_event_silent.mp4"
rm -f "$OUT/B_culture_event_silent_tmp.mp4"
echo "rendered $OUT/B_culture_event_silent.mp4 (no audio track)"

# 내레이션 음성 파일(변형본별 전체 트랙)
cp out/tts/a_digital_edu/normal/narration.wav "$OUT/A_digital_edu_normal_narration.wav"
cp out/tts/a_digital_edu/error/narration.wav "$OUT/A_digital_edu_error_narration.wav"
