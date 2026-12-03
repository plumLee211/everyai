"""TTS 발음 확인: 문장별 wav를 faster-whisper로 받아써 숫자·날짜·조건어가 의도대로 들리는지 본다.

받아쓴 결과는 확인용이다. 내레이션·자막 데이터를 고치는 데 쓰지 않는다.
faster-whisper가 설치된 파이썬으로 실행한다(예: everyai의 .venv, 모델 폴더 지정).

  <python> -I scripts/stt_check.py a_digital_edu --models <faster-whisper 모델 폴더> [--model medium]
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEY = re.compile(r"\d[\d,]*\s*(?:세|월|일|원|시|층|명)|이상|이하|부터|까지|초과|미만")


def keys(text: str) -> list[str]:
    # 받아쓰기는 "5만원"처럼 만 단위로 적기도 하므로 숫자로 풀어 같은 값으로 비교한다.
    text = re.sub(r"(\d+)\s*만\s*(\d+)\s*천\s*원", lambda m: f"{int(m[1]) * 10000 + int(m[2]) * 1000}원", text)
    text = re.sub(r"(\d+)\s*만\s*원", lambda m: f"{int(m[1]) * 10000}원", text)
    return [re.sub(r"[\s,]", "", k) for k in KEY.findall(text)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--models", required=True)
    ap.add_argument("--model", default="medium")
    args = ap.parse_args()

    from faster_whisper import WhisperModel

    model = WhisperModel(args.model, device="cpu", compute_type="int8",
                         download_root=args.models, local_files_only=True)
    timing = json.loads((ROOT / "data" / args.video / "timing.json").read_text())
    narration = json.loads((ROOT / "data" / args.video / "narration.json").read_text())
    report, bad = [], 0
    for variant, lines in timing["lines"].items():
        for line_id, info in lines.items():
            segs, _ = model.transcribe(str(ROOT / info["wav"]), language="ko", beam_size=5)
            heard = " ".join(s.text.strip() for s in segs)
            want = keys(narration[variant][line_id]["text"])
            got = keys(heard)
            missing = [k for k in want if k not in got]
            ok = not missing
            bad += not ok
            report.append({"variant": variant, "line": line_id, "ok": ok, "expected_keys": want,
                           "heard_keys": got, "heard": heard, "text": narration[variant][line_id]["text"]})
            print(f"{'OK ' if ok else 'BAD'} {variant:6} {line_id} want={want} got={got}\n     heard: {heard}")
    out = ROOT / "out" / "reports"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"stt_check_{args.video}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\n{bad} line(s) with key mismatch")


if __name__ == "__main__":
    main()
