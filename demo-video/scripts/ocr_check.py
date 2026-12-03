"""렌더된 MP4에서 장면별 대표 프레임을 뽑아(주요 장면 캡처) 화면 문자를 EasyOCR로 읽고 데이터와 대조한다.

EasyOCR이 설치된 파이썬으로 실행한다(예: everyai의 .venv와 모델 폴더). 결과는 확인용이며 데이터를 고치지 않는다.
  <python> -I scripts/ocr_check.py --models <EasyOCR 모델 폴더>
출력: out/captures/<영상>/<장면>.png, out/reports/ocr_check.json
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FINAL = ROOT / "out" / "final"
CAP = ROOT / "out" / "captures"


def norm(s: str) -> str:
    return re.sub(r"[\s·•.,~\-()\"':]", "", s)


def found(want: str, texts: list[str]) -> float:
    """기대 문구가 OCR 결과 어딘가에 있는 정도(0~1). 문구 하나가 여러 상자로 나뉠 수 있어 이어 붙여서도 본다."""
    w = norm(want)
    joined = norm("".join(texts))
    if w in joined:
        return 1.0
    best = max((SequenceMatcher(None, w, norm(t)).ratio() for t in texts), default=0.0)
    # 이어 붙인 문자열 안에서 가장 비슷한 같은 길이 구간
    for i in range(max(1, len(joined) - len(w) + 1)):
        best = max(best, SequenceMatcher(None, w, joined[i:i + len(w)]).ratio())
    return round(best, 3)


def grab(video: Path, t: float, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1", str(dst)], check=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", required=True)
    args = ap.parse_args()
    import easyocr

    reader = easyocr.Reader(["ko", "en"], gpu=False, model_storage_directory=args.models, download_enabled=False, verbose=False)
    report, fails = [], 0

    jobs = []
    a_timing = json.loads((ROOT / "data" / "a_digital_edu" / "timing.json").read_text())
    a_screen = json.loads((ROOT / "data" / "a_digital_edu" / "screen_text.json").read_text())
    for variant in ("normal", "error"):
        cues = json.loads((ROOT / "build" / f"a_digital_edu_{variant}" / "cues.json").read_text())
        for sc in a_timing["scenes"]:
            t = round(sc["start"] + sc["duration"] - 0.55, 3)  # 다 나타난 뒤, 나가기 전
            keys = [k for k in a_screen[variant] if k.startswith(sc["id"] + ".") and a_screen[variant][k]]
            want = [a_screen[variant][k] for k in keys]
            absent = [a_screen["normal"][k] for k in a_screen[variant]
                      if k.startswith(sc["id"] + ".") and not a_screen[variant][k] and a_screen["normal"][k]]
            cue = [c["text"] for c in cues if c["start"] <= t < c["end"]]
            jobs.append((f"A_digital_edu_{variant}", sc["id"], t, want + cue, absent))
    b_scenes = json.loads((ROOT / "data" / "b_culture_event" / "scenes.json").read_text())["scenes"]
    b_screen = json.loads((ROOT / "data" / "b_culture_event" / "screen_text.json").read_text())
    for variant in ("music", "silent"):
        vals = dict(b_screen["default"]); vals.update(b_screen.get("variant_overrides", {}).get(variant, {}))
        cursor = 0.0
        for sc in b_scenes:
            t = round(cursor + sc["duration"] - 0.6, 3)
            want = [v for k, v in vals.items() if k.startswith(sc["id"] + ".") and v]
            jobs.append((f"B_culture_event_{variant}", sc["id"], t, want, []))
            cursor += sc["duration"]

    for name, scene, t, want, absent in jobs:
        png = CAP / name / f"{scene}_{t:06.2f}s.png"
        grab(FINAL / f"{name}.mp4", t, png)
        texts = [r[1] for r in reader.readtext(str(png))]
        checks = [{"want": w, "score": found(w, texts)} for w in want]
        absent_hits = [{"absent": w, "score": found(w, texts)} for w in absent]
        ok = all(c["score"] >= 0.8 for c in checks) and all(a["score"] < 0.8 for a in absent_hits)
        fails += not ok
        report.append({"video": name, "scene": scene, "time": t, "ok": ok, "checks": checks,
                       "absent": absent_hits, "ocr": texts, "capture": str(png.relative_to(ROOT))})
        low = [c for c in checks if c["score"] < 0.8]
        print(f"{'OK ' if ok else 'LOW'} {name:28} {scene} t={t:6.2f} " + (f"low={low}" if low else "") +
              (f" absent-but-seen={[a for a in absent_hits if a['score'] >= 0.8]}" if any(a['score'] >= 0.8 for a in absent_hits) else ""))
    out = ROOT / "out" / "reports"; out.mkdir(parents=True, exist_ok=True)
    (out / "ocr_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\n{len(report) - fails}/{len(report)} scenes matched (OCR score ≥ 0.8)")


if __name__ == "__main__":
    main()
