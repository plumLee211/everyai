"""녹화에서 동기 표시(자홍색 화면)를 찾아 영상 시각 = 기록 시각 + offset 을 recordings/<s>/sync.json 에 남긴다."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent


def find_flash(video: Path) -> tuple[float, float]:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-t", "15", "-i", str(video), "-vf", "scale=1:1:flags=area",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        check=True, capture_output=True,
    ).stdout
    frames = [i // 3 for i in range(0, len(raw), 3)
              if raw[i] > 200 and raw[i + 1] < 80 and raw[i + 2] > 200]
    if not frames:
        raise SystemExit(f"동기 표시를 찾지 못했다: {video}")
    return frames[0] / 30, (frames[-1] + 1) / 30


for session in sys.argv[1:] or ["a", "b", "c"]:
    folder = DEMO / "out" / "recordings" / session
    first, last = find_flash(folder / "screen.mp4")
    (folder / "sync.json").write_text(json.dumps({"offset": round(first, 3), "flash_end": round(last, 3)}))
    print(session, "offset", round(first, 3), "flash end", round(last, 3))
