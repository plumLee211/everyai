"""녹화에서 기록 이벤트 시점의 프레임을 뽑아 확인용 모음 이미지를 만든다. 사용: frames.py <세션> [이름 ...]"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent
session, names = sys.argv[1], sys.argv[2:]
folder = DEMO / "out" / "recordings" / session
offset = json.loads((folder / "sync.json").read_text())["offset"]
events = json.loads((folder / "events.json").read_text())
with tempfile.TemporaryDirectory() as tmp:
    picked = [e for e in events if e["name"] in names]
    for n, event in enumerate(picked, 1):
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{event['t'] + offset + 0.6:.2f}",
                        "-i", str(folder / "screen.mp4"), "-frames:v", "1", "-vf", "scale=960:-1",
                        f"{tmp}/{n:02d}.png"], check=True)
    rows = (len(picked) + 1) // 2
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", f"{tmp}/%02d.png", "-vf",
                    f"tile=2x{rows}:padding=6:color=red", "-frames:v", "1",
                    str(DEMO / "out" / f"sheet_rec_{session}.png")], check=True)
