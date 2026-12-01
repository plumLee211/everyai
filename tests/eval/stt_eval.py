"""음성 인식 모델별 정확도와 처리 시간을 잰다. 앱과 같은 코드(추출, 엔진, 옵션)를 쓴다.

- CER: 정규화(수사·기호 통일, 공백 제거)한 글자의 편집거리 ÷ 정답 글자 수. 영상 전체를 이어서
  비교하므로 구간을 어떻게 나눴는지는 영향을 주지 않는다. 건수를 합쳐 계산한다.
- 숫자 재현율: 정답에 있는 숫자가 받아쓰기에도 있는 비율. 위치는 보지 않으므로 높게 나올 수 있다.
- 처리 시간 비율: 받아쓰기 시간 ÷ 영상 길이(모델 로딩 제외). 이 PC의 수치다.

받아쓰기는 `<자료>/results/stt/<모델>/<영상>.json`에 저장해 두고 다시 쓴다.

사용법: python -m tests.eval.stt_eval [--root input] [--set dev] [--models base small ...]
"""

from __future__ import annotations

import argparse
import json
import platform
import re
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from tests.eval import dataset

from barrierfree.analysis.normalize import normalize_text
from barrierfree.engines.stt import (
    FasterWhisperEngine,
    SttError,
    segments_from_payload,
    segments_to_payload,
)
from barrierfree.media.ffmpeg import FfmpegError, extract_audio, probe
from barrierfree.models import SpeechSegment

DEFAULT_MODELS = ("base", "small", "medium", "turbo", "large-v3")
REPO_ROOT = Path(__file__).resolve().parents[2]
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


@dataclass(frozen=True)
class TextScore:
    char_errors: int
    chars: int
    numbers_found: int
    numbers: int

    @property
    def cer(self) -> float | None:
        return self.char_errors / self.chars if self.chars else None

    @property
    def number_recall(self) -> float | None:
        return self.numbers_found / self.numbers if self.numbers else None


@dataclass(frozen=True)
class Transcript:
    segments: list[SpeechSegment]
    elapsed_s: float


def edit_distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            current.append(
                min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb))
            )
        previous = current
    return previous[-1]


def score_text(reference: list[str], hypothesis: list[str]) -> TextScore:
    # 숫자는 공백이 남은 상태에서 센다. 공백을 먼저 지우면 이웃한 숫자가 하나로 붙는다.
    ref = normalize_text(" ".join(reference), keep_spaces=True)
    hyp = normalize_text(" ".join(hypothesis), keep_spaces=True)
    wanted, got = Counter(_NUMBER.findall(ref)), Counter(_NUMBER.findall(hyp))
    ref_chars, hyp_chars = ref.replace(" ", ""), hyp.replace(" ", "")
    return TextScore(
        edit_distance(ref_chars, hyp_chars),
        len(ref_chars),
        sum((wanted & got).values()),
        sum(wanted.values()),
    )


def add_scores(scores: list[TextScore]) -> TextScore:
    return TextScore(
        sum(s.char_errors for s in scores),
        sum(s.chars for s in scores),
        sum(s.numbers_found for s in scores),
        sum(s.numbers for s in scores),
    )


def transcript_path(results: Path, model: str, video: Path) -> Path:
    return results / "stt" / model / f"{video.stem}.json"


def load_transcript(path: Path) -> Transcript:
    data = json.loads(path.read_text(encoding="utf-8"))
    return Transcript(segments_from_payload(data["segments"]), float(data["elapsed_s"]))


def cached_transcript(
    results: Path,
    model: str,
    video: Path,
    transcribe: Callable[[Path], tuple[list[SpeechSegment], float]],
) -> Transcript:
    path = transcript_path(results, model, video)
    if path.is_file():
        return load_transcript(path)
    segments, elapsed = transcribe(video)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"elapsed_s": elapsed, "segments": segments_to_payload(segments)}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return Transcript(segments, elapsed)


def _engine_transcriber(model: str) -> Callable[[Path], tuple[list[SpeechSegment], float]]:
    """모델은 처음 필요할 때 한 번만 불러온다. 저장소 models/에 있으면 그것을 쓴다."""
    bundled = REPO_ROOT / "models"
    local = bundled / f"models--Systran--faster-whisper-{model}"
    engine = FasterWhisperEngine(
        model, device="cpu", compute_type="int8",
        model_dir=str(bundled) if local.is_dir() else None,
    )

    def transcribe(video: Path) -> tuple[list[SpeechSegment], float]:
        engine.prepare()
        with tempfile.TemporaryDirectory() as work:
            audio = extract_audio(video, Path(work) / "audio.wav")
            started = time.perf_counter()
            segments = engine.transcribe(audio)
            return segments, round(time.perf_counter() - started, 2)

    return transcribe


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="음성 인식 모델별 정확도와 처리 시간")
    parser.add_argument("--root", type=Path, default=Path("input"))
    parser.add_argument("--set", dest="split", choices=dataset.SPLITS, default="dev")
    parser.add_argument("--models", nargs="+", default=list(DEFAULT_MODELS))
    args = parser.parse_args(argv)
    items, skipped = dataset.load(args.root, args.split)
    for name, reason in skipped:
        print(f"건너뜀 {name}: {reason}", file=sys.stderr)
    if not items:
        print("측정할 영상이 없습니다.", file=sys.stderr)
        return 1
    results = args.root / "results"
    report: dict[str, object] = {"split": args.split, "machine": platform.processor(), "models": {}}
    models: dict[str, object] = {}
    for model in args.models:
        transcribe = _engine_transcriber(model)
        scores: list[TextScore] = []
        videos: dict[str, object] = {}
        elapsed = duration = 0.0
        for item in items:
            try:
                length = probe(item.video).duration_s
                transcript = cached_transcript(results, model, item.video, transcribe)
            except (FfmpegError, SttError, OSError, ValueError) as exc:
                print(f"실패 {model} {item.name}: {exc}", file=sys.stderr)
                return 1
            score = score_text(
                [c.text for c in item.cues], [s.text for s in transcript.segments]
            )
            scores.append(score)
            elapsed += transcript.elapsed_s
            duration += length
            videos[item.name] = {
                "cer": score.cer, "numbers": f"{score.numbers_found}/{score.numbers}",
                "time_ratio": round(transcript.elapsed_s / length, 3),
            }
            print(
                f"  {model:<9} {item.name:<14} CER {_percent(score.cer):>6}  "
                f"숫자 {score.numbers_found}/{score.numbers}  "
                f"시간비 {transcript.elapsed_s / length:.2f}",
                flush=True,
            )
        total = add_scores(scores)
        models[model] = {
            "cer": total.cer, "char_errors": total.char_errors, "chars": total.chars,
            "number_recall": total.number_recall,
            "numbers": f"{total.numbers_found}/{total.numbers}",
            "time_ratio": round(elapsed / duration, 3), "videos": videos,
        }
        print(
            f"{model:<9} 합계 CER {_percent(total.cer)}  숫자 재현율 "
            f"{_percent(total.number_recall)} ({total.numbers_found}/{total.numbers})  "
            f"시간비 {elapsed / duration:.2f}",
            flush=True,
        )
    report["models"] = models
    out = results / f"stt_{args.split}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"저장: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
