"""내레이션 TTS 생성, 길이 측정, 장면 시간 계산, 변형본별 내레이션 트랙 합성.

사용: .venv/bin/python scripts/tts.py a_digital_edu [--force]

- 문장별 wav는 tts 문자열의 해시로 캐시한다(out/tts/cache). 같은 문장은 다시 합성하지 않는다.
- 장면 길이는 두 변형본 중 긴 음성에 맞춰 같게 잡는다(정상본과 오류본의 장면 시각이 같다).
- 결과: data/<video>/timing.json (장면·음성 시각), out/tts/<video>/<variant>/narration.wav
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEED = 1.0
SAMPLE_RATE = 44100


def load_tts():
    # macOS(대소문자 무시 파일 시스템)에서는 일본어용 MeCab과 한국어용 mecab 패키지가 같은 폴더로 겹친다.
    # 한국어만 쓰므로 MeloTTS가 import 시점에 요구하는 일본어 MeCab을 빈 모듈로 막는다.
    stub = types.ModuleType("MeCab")
    stub.Tagger = lambda *a, **k: None
    sys.modules.setdefault("MeCab", stub)
    from melo.api import TTS

    model = TTS(language="KR", device="cpu")
    return model, model.hps.data.spk2id["KR"]


def duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    return round(float(out), 3)


def synth_lines(video: str, force: bool) -> dict:
    narration = json.loads((ROOT / "data" / video / "narration.json").read_text())
    cache = ROOT / "out" / "tts" / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    model = spk = None
    result: dict = {}
    for variant in ("normal", "error"):
        result[variant] = {}
        for line_id, line in narration[variant].items():
            key = hashlib.sha1(f"melo-kr|{SPEED}|{line['tts']}".encode()).hexdigest()[:16]
            wav = cache / f"{key}.wav"
            if force or not wav.exists():
                if model is None:
                    model, spk = load_tts()
                raw = cache / f"{key}.raw.wav"
                model.tts_to_file(line["tts"], spk, str(raw), speed=SPEED, quiet=True)
                # 앞뒤 무음을 걷어 내 실제 발화 길이로 맞춘다.
                subprocess.run(
                    ["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-af",
                     "silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
                     "silenceremove=start_periods=1:start_threshold=-45dB,areverse",
                     "-ar", str(SAMPLE_RATE), "-ac", "1", str(wav)],
                    check=True,
                )
                raw.unlink()
            out_dir = ROOT / "out" / "tts" / video / variant
            out_dir.mkdir(parents=True, exist_ok=True)
            dst = out_dir / f"{line_id}.wav"
            dst.write_bytes(wav.read_bytes())
            result[variant][line_id] = {"wav": str(dst.relative_to(ROOT)), "duration_s": duration(dst),
                                        "tts": line["tts"], "cache": wav.name}
    return result


def plan_timing(video: str, lines: dict) -> dict:
    scenes = json.loads((ROOT / "data" / video / "scenes.json").read_text())
    t = scenes["timing"]
    cursor = 0.0
    out_scenes = []
    for i, scene in enumerate(scenes["scenes"]):
        vo = max(lines[v][scene["line"]]["duration_s"] for v in ("normal", "error"))
        dur = max(t["min_scene_s"], t["voice_lead_s"] + vo + t["voice_tail_s"])
        if i == len(scenes["scenes"]) - 1:
            dur += t["last_scene_extra_s"]
        dur = round(round(dur * scenes["fps"]) / scenes["fps"], 3)  # 프레임 경계에 맞춘다
        out_scenes.append({
            "id": scene["id"], "start": round(cursor, 3), "duration": dur,
            "voice_start": round(cursor + t["voice_lead_s"], 3),
            "voice_duration": {v: lines[v][scene["line"]]["duration_s"] for v in ("normal", "error")},
        })
        cursor += dur
    return {"total": round(cursor, 3), "scenes": out_scenes, "lines": lines,
            "tts_engine": "MeloTTS KR (MIT)", "speed": SPEED}


def mix_track(video: str, timing: dict, variant: str) -> Path:
    scenes = json.loads((ROOT / "data" / video / "scenes.json").read_text())
    line_of = {s["id"]: s["line"] for s in scenes["scenes"]}
    inputs, filters = [], []
    for i, sc in enumerate(timing["scenes"]):
        wav = ROOT / timing["lines"][variant][line_of[sc["id"]]]["wav"]
        inputs += ["-i", str(wav)]
        ms = int(round(sc["voice_start"] * 1000))
        filters.append(f"[{i}]adelay={ms}|{ms}[a{i}]")
    n = len(timing["scenes"])
    mix = "".join(f"[a{i}]" for i in range(n))
    filters.append(f"{mix}amix=inputs={n}:normalize=0,apad,atrim=0:{timing['total']},"
                   f"loudnorm=I=-16:TP=-1.5:LRA=11,aresample={SAMPLE_RATE}[out]")
    dst = ROOT / "out" / "tts" / video / variant / "narration.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(filters),
                    "-map", "[out]", "-ac", "2", str(dst)], check=True)
    return dst


def main() -> None:
    video = sys.argv[1]
    force = "--force" in sys.argv
    lines = synth_lines(video, force)
    timing = plan_timing(video, lines)
    (ROOT / "data" / video / "timing.json").write_text(json.dumps(timing, ensure_ascii=False, indent=2) + "\n")
    for variant in ("normal", "error"):
        track = mix_track(video, timing, variant)
        print(f"{variant}: {track.relative_to(ROOT)} {duration(track)}s")
    for sc in timing["scenes"]:
        print(f"{sc['id']} start={sc['start']:6.2f} dur={sc['duration']:5.2f} vo={sc['voice_duration']}")
    print(f"total={timing['total']}s")


if __name__ == "__main__":
    main()
