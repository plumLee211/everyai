"""외부 자막(SRT) 생성. 원문은 data/<video>/subtitles.json, 시각은 build가 계산한 cues.json이다.

사용: python3 scripts/build_srt.py a_digital_edu normal <출력 경로.srt>
음성 인식 결과는 쓰지 않는다. 하단 발화 자막(영상에 그려진 자막)과 같은 원문·시각이다.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def stamp(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def main() -> None:
    video, variant, dst = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    cues = json.loads((ROOT / "build" / f"{video}_{variant}" / "cues.json").read_text())
    blocks = [f"{i}\n{stamp(c['start'])} --> {stamp(c['end'])}\n{c['text']}\n" for i, c in enumerate(cues, 1)]
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("\n".join(blocks), encoding="utf-8")
    print(f"{dst} ({len(cues)} cues)")


if __name__ == "__main__":
    main()
