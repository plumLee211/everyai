"""받아쓰기 측정의 점검 두 가지.

- overlap: 정답 자막의 시작·끝 시각이 어떤 모델의 받아쓰기와 같은지 센다(evaluation-results.md 4.5).
  정답이 특정 모델의 초안에서 나왔을 가능성을 보는 신호이며, 정답이 틀렸다는 뜻은 아니다.
- repeat: 같은 영상을 같은 코드로 다시 받아써서 저장본과 같은지 본다(4.4, 4.6).

사용법:
  python -m tests.eval.stt_checks overlap [--root input] [--models base small ...]
  python -m tests.eval.stt_checks repeat [--root input] [--runs 3] [--pair 모델:영상 ...]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from tests.eval import dataset, stt_eval

from barrierfree.models import SpeechSegment, SubtitleCue

TIME_TOLERANCE_S = 0.05


def reference_overlap(cues: list[SubtitleCue], segments: list[SpeechSegment]) -> tuple[int, int]:
    """(시작·끝 시각이 모두 같은 자막 수, 시작 시각과 글자가 같은 자막 수)."""
    same_time = sum(
        any(
            abs(c.start_s - s.start_s) <= TIME_TOLERANCE_S
            and abs(c.end_s - s.end_s) <= TIME_TOLERANCE_S
            for s in segments
        )
        for c in cues
    )
    same_text = sum(
        any(
            abs(c.start_s - s.start_s) <= TIME_TOLERANCE_S and c.text.strip() == s.text.strip()
            for s in segments
        )
        for c in cues
    )
    return same_time, same_text


def summarize_run(cues: list[SubtitleCue], segments: list[SpeechSegment]) -> dict[str, object]:
    score = stt_eval.score_text([c.text for c in cues], [s.text for s in segments])
    joined = "|".join(s.text for s in segments)
    return {
        "cer": score.cer,
        "numbers": f"{score.numbers_found}/{score.numbers}",
        "segments": len(segments),
        "digest": hashlib.sha1(joined.encode("utf-8")).hexdigest()[:8],
        "first": segments[0].text[:22] if segments else "",
    }


def _overlap(args: argparse.Namespace, items: dict[str, dataset.Item]) -> dict[str, object]:
    report: dict[str, object] = {}
    for name, item in items.items():
        row: dict[str, object] = {}
        for model in args.models:
            path = stt_eval.transcript_path(args.root / "results", model, item.video)
            if not path.is_file():
                row[model] = None
                continue
            segments = stt_eval.load_transcript(path).segments
            same_time, same_text = reference_overlap(item.cues, segments)
            row[model] = {"same_time": same_time, "same_text": same_text, "cues": len(item.cues)}
        report[name] = row
        print(
            name,
            " | ".join(
                f"{m} {v['same_time']}/{v['cues']}(글자 {v['same_text']})"
                if isinstance(v, dict)
                else f"{m} 받아쓰기 없음"
                for m, v in row.items()
            ),
        )
    return report


def _repeat(args: argparse.Namespace, items: dict[str, dataset.Item]) -> dict[str, object]:
    report: dict[str, object] = {}
    for pair in args.pair:
        model, _, name = pair.partition(":")
        item = items[name]
        saved = stt_eval.load_transcript(
            stt_eval.transcript_path(args.root / "results", model, item.video)
        )
        transcribe = stt_eval._engine_transcriber(model)
        runs = [{"label": "saved", **summarize_run(item.cues, saved.segments)}]
        for index in range(1, args.runs + 1):
            segments, _elapsed = transcribe(item.video)
            runs.append({"label": f"rerun{index}", **summarize_run(item.cues, segments)})
        for run in runs:
            cer = run["cer"]
            assert isinstance(cer, float)
            print(
                f"{model:<9}{name} {run['label']}: CER {cer:.1%} 숫자 {run['numbers']} "
                f"구간 {run['segments']} 해시 {run['digest']} 첫구간 '{run['first']}'",
                flush=True,
            )
        distinct = len({r["digest"] for r in runs})
        print(f"{model:<9}{name}: 서로 다른 출력 {distinct}가지 / {len(runs)}회(저장본 포함)")
        report[pair] = {"runs": runs, "distinct_outputs": distinct}
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="받아쓰기의 정답 시간 대조와 반복 실행")
    parser.add_argument("command", choices=("overlap", "repeat"))
    parser.add_argument("--root", type=Path, default=Path("input"))
    parser.add_argument("--models", nargs="+", default=list(stt_eval.DEFAULT_MODELS))
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--pair", nargs="+", help="기본값은 videos.json의 repeat_pairs")
    args = parser.parse_args(argv)
    items = {i.name: i for i in dataset.load(args.root, "dev")[0]}
    if not items:
        print("측정할 영상이 없습니다.", file=sys.stderr)
        return 1
    if args.command == "repeat":
        args.pair = args.pair or dataset.video_list(args.root, "repeat_pairs")
        if not args.pair:
            print("--pair를 주거나 videos.json에 repeat_pairs를 적으세요.", file=sys.stderr)
            return 1
        unknown = [p for p in args.pair if p.partition(":")[2] not in items]
        if unknown:
            print(f"개발용 영상이 아닙니다: {unknown}", file=sys.stderr)
            return 1
        report = _repeat(args, items)
    else:
        report = _overlap(args, items)
    out = args.root / "results" / f"stt_{args.command}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"저장: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
