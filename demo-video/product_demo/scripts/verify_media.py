"""내레이션 발음(받아쓰기)과 화면에 입힌 자막(OCR)을 원문과 대조한다. everyai 파이썬 환경으로 실행한다.

사용: <everyai>/.venv/bin/python -I product_demo/scripts/verify_media.py --models <모델 폴더>
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import subprocess
import tempfile
from pathlib import Path

import easyocr
from faster_whisper import WhisperModel

DEMO = Path(__file__).resolve().parent.parent
FINAL = DEMO / "out" / "final" / "video-teum-demo.mp4"

ap = argparse.ArgumentParser()
ap.add_argument("--models", required=True)
args = ap.parse_args()


def norm(text: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", text).lower()


def ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


whisper = WhisperModel("medium", device="cpu", compute_type="int8", download_root=args.models, local_files_only=True)


def transcribe(path: Path) -> str:
    segments, _ = whisper.transcribe(str(path), language="ko", beam_size=5, condition_on_previous_text=False)
    return " ".join(s.text.strip() for s in segments)


report: dict = {"stt": [], "ocr": []}
print("== 발음(받아쓰기) ==")
for line in json.loads((DEMO / "data" / "narration.json").read_text())["lines"]:
    heard = transcribe(DEMO / "out" / "tts" / f"{line['id']}.wav")
    score = max(ratio(line["text"], heard), ratio(line["tts"], heard))
    report["stt"].append({"id": line["id"], "text": line["text"], "heard": heard, "ratio": round(score, 3)})
    print(f"{line['id']} {score:.2f} | {heard}")

with tempfile.TemporaryDirectory() as tmp:
    quote = Path(tmp) / "quote.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-t", "5", "-i", str(FINAL), "-vn", str(quote)], check=True)
    heard = transcribe(quote)
    report["quote"] = heard
    print("quote(최종 MP4 0~5초) |", heard)

    print("== 입힌 자막(OCR) ==")
    reader = easyocr.Reader(["ko", "en"], gpu=False, model_storage_directory=args.models, download_enabled=False,
                            verbose=False)
    cues = json.loads((DEMO / "build" / "cues.json").read_text())
    for n, cue in enumerate(cues, 1):
        frame = Path(tmp) / f"{n}.png"
        middle = (cue["start"] + cue["end"]) / 2
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{middle:.3f}", "-i", str(FINAL), "-frames:v", "1",
                        "-vf", "crop=1920:116:0:962", str(frame)], check=True)
        read = " ".join(reader.readtext(str(frame), detail=0))
        score = ratio(cue["text"], read)
        report["ocr"].append({"n": n, "text": cue["text"], "read": read, "ratio": round(score, 3)})
        if score < 0.93:
            print(f"{n:02d} {score:.2f} | 원문 {cue['text']} | 읽음 {read}")

out = DEMO / "out" / "qa" / "media_report.json"
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(report, ensure_ascii=False, indent=2))
print("OCR 최저", min(r["ratio"] for r in report["ocr"]), "평균",
      round(sum(r["ratio"] for r in report["ocr"]) / len(report["ocr"]), 3), f"({len(report['ocr'])}개)")
print("STT 최저", min(r["ratio"] for r in report["stt"]))
