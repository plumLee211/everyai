"""제품 시연 영상 내레이션 합성과 길이 측정.

사용(저장소 루트): .venv/bin/python product_demo/scripts/tts_demo.py [--force]
결과: product_demo/out/tts/<id>.wav, product_demo/data/voice_durations.json
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DEMO.parent / "scripts"))
from tts import SAMPLE_RATE, SPEED, duration, load_tts  # noqa: E402


def main() -> None:
    force = "--force" in sys.argv
    lines = json.loads((DEMO / "data" / "narration.json").read_text())["lines"]
    for line in lines:
        assert "".join(line["cues"]).replace(" ", "") == line["text"].replace(" ", ""), line["id"]
    out = DEMO / "out" / "tts"
    cache = out / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    model = spk = None
    durations: dict[str, float] = {}
    for line in lines:
        key = hashlib.sha1(f"melo-kr|{SPEED}|{line['tts']}".encode()).hexdigest()[:16]
        wav = cache / f"{key}.wav"
        if force or not wav.exists():
            if model is None:
                model, spk = load_tts()
            raw = cache / f"{key}.raw.wav"
            model.tts_to_file(line["tts"], spk, str(raw), speed=SPEED, quiet=True)
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-af",
                 "silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
                 "silenceremove=start_periods=1:start_threshold=-45dB,areverse",
                 "-ar", str(SAMPLE_RATE), "-ac", "1", str(wav)],
                check=True,
            )
            raw.unlink()
        dst = out / f"{line['id']}.wav"
        dst.write_bytes(wav.read_bytes())
        durations[line["id"]] = duration(dst)
    (DEMO / "data" / "voice_durations.json").write_text(json.dumps(durations, indent=2) + "\n")
    per_scene: dict[int, float] = {}
    for line in lines:
        per_scene[line["scene"]] = per_scene.get(line["scene"], 0) + durations[line["id"]]
    for scene, total in sorted(per_scene.items()):
        print(f"scene {scene}: {total:6.2f}s")
    print(f"voice total {sum(durations.values()):.2f}s")


if __name__ == "__main__":
    main()
