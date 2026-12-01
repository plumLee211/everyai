"""받아쓰기 누락을 알아낼 신호와 원인 후보를 비교한다(analysis-policy-review.md 2.1).

- vad: 앱과 같은 기본값의 VAD를 따로 호출해, 저장된 받아쓰기와 비교한다. 모델을 돌리지 않는다.
- words: `word_timestamps=True`로 다시 받아써서 단어가 덮지 않는 발화를 찾고, 옵션 없이 받아쓴
  저장본과 달라지는지 본다. 이 차이에는 실행마다의 변동이 섞일 수 있다. 옵션의 영향이라고
  말하려면 `stt_checks repeat`로 변동을 확인해야 한다. 모델을 돌린다(몇 분 걸린다).
- variants: 확인된 누락 영상에서 VAD 설정을 바꿔 보고, 의심 구간만 잘라 다시 인식한다.

확인된 누락 구간과 확인용 문구는 영상 내용이므로 저장소에 넣지 않고
`<자료>/eval/omissions.json`에서 읽는다.
  {"영상": {"intervals": [[시작, 끝], ...], "clips": [[시작, 끝], ...], "phrases": ["...", ...]}}

기준값(3초, 초당 2자)은 이 파일의 누락 구간을 보며 골랐다. 검증된 값이 아니다.

사용법: python -m tests.eval.omission {vad,words,variants} [--root input] [--models base ...]
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from tests.eval import dataset, stt_eval

from barrierfree.engines.stt import _cached_model_path
from barrierfree.media.ffmpeg import extract_audio
from barrierfree.models import SpeechSegment

Span = tuple[float, float]
SAMPLE_RATE = 16000
MIN_GAP_S = 3.0
MAX_DENSITY = 2.0  # 발화 1초당 글자 수가 이보다 적으면 의심
VARIANTS: dict[str, dict[str, Any]] = {
    "app": {"vad_filter": True},
    "no_vad": {"vad_filter": False},
    "vad_split_500ms": {"vad_filter": True, "vad_parameters": {"min_silence_duration_ms": 500}},
    "word_timestamps": {"vad_filter": True, "word_timestamps": True},
}


# ---------- 계산 ----------


def merge_spans(spans: list[Span]) -> list[Span]:
    merged: list[Span] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def covered(start: float, end: float, spans: list[Span]) -> float:
    return sum(max(0.0, min(end, y) - max(start, x)) for x, y in spans)


def uncovered(speech: list[Span], used: list[Span], min_gap: float) -> list[Span]:
    """발화 구간 가운데 `used`가 덮지 않는 `min_gap`초 이상의 연속 구간."""
    result: list[Span] = []
    for start, end in speech:
        cursor = start
        for x, y in merge_spans(used):
            if y <= cursor or x >= end:
                continue
            if x - cursor >= min_gap:
                result.append((round(cursor, 1), round(x, 1)))
            cursor = max(cursor, y)
        if end - cursor >= min_gap:
            result.append((round(cursor, 1), round(end, 1)))
    return result


def densities(speech: list[Span], segments: list[SpeechSegment]) -> list[tuple[float, Span]]:
    """발화가 3초 이상 들어 있는 받아쓰기 구간의 (발화 1초당 글자 수, 구간)."""
    result: list[tuple[float, Span]] = []
    for segment in segments:
        spoken = covered(segment.start_s, segment.end_s, speech)
        if spoken >= MIN_GAP_S:
            characters = len(segment.text.replace(" ", ""))
            result.append((characters / spoken, (segment.start_s, segment.end_s)))
    return result


def sparse_segments(
    speech: list[Span], segments: list[SpeechSegment], max_density: float
) -> list[Span]:
    return [span for density, span in densities(speech, segments) if density < max_density]


def match_flags(flags: list[Span], known: list[Span]) -> tuple[list[Span], list[Span]]:
    """(겹치는 알림이 있는 누락 구간, 어느 누락과도 겹치지 않는 알림)."""

    def overlaps(a: Span, b: Span) -> bool:
        return min(a[1], b[1]) > max(a[0], b[0])

    caught = [k for k in known if any(overlaps(f, k) for f in flags)]
    extra = [f for f in flags if not any(overlaps(f, k) for k in known)]
    return caught, extra


def _is_span(span: object) -> bool:
    return (
        isinstance(span, list)
        and len(span) == 2
        and all(isinstance(v, int | float) for v in span)
        and span[0] < span[1]
    )


def load_known(path: Path) -> dict[str, dict[str, Any]]:
    """확인된 누락 파일. 없으면 빈 값, 형식이 틀리면 ValueError."""
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("누락 파일의 최상위는 객체여야 합니다.")
    for name, entry in data.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("intervals"), list):
            raise ValueError(f"{name}: intervals가 필요합니다.")
        for key in ("intervals", "clips"):
            for span in entry.get(key, []):
                if not _is_span(span):
                    raise ValueError(f"{name}: {key}의 구간이 올바르지 않습니다: {span}")
        phrases = entry.get("phrases", [])
        if not isinstance(phrases, list) or not all(isinstance(p, str) for p in phrases):
            raise ValueError(f"{name}: phrases는 문자열 목록이어야 합니다.")
    return data


# ---------- 실행 ----------


def _audio(item: dataset.Item) -> Any:
    from faster_whisper.audio import decode_audio

    with tempfile.TemporaryDirectory() as work:
        wav = extract_audio(item.video, Path(work) / "audio.wav")
        return decode_audio(str(wav), sampling_rate=SAMPLE_RATE)


def _vad_spans(audio: Any) -> list[Span]:
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    return [
        (c["start"] / SAMPLE_RATE, c["end"] / SAMPLE_RATE)
        for c in get_speech_timestamps(audio, VadOptions())
    ]


def _model(name: str) -> Any:
    from faster_whisper import WhisperModel

    bundled = stt_eval.REPO_ROOT / "models"
    local = bundled / f"models--Systran--faster-whisper-{name}"
    directory = str(bundled) if local.is_dir() else None
    return WhisperModel(
        _cached_model_path(name, directory),
        device="cpu",
        compute_type="int8",
        download_root=directory,
    )


def _transcribe(model: Any, audio: Any, **options: Any) -> list[Any]:
    segments, _info = model.transcribe(
        audio, language="ko", condition_on_previous_text=False, **options
    )
    return list(segments)


def _words(segments: list[Any]) -> list[Span]:
    return [(float(w.start), float(w.end)) for s in segments for w in (s.words or [])]


def _intervals(known: dict[str, dict[str, Any]], name: str) -> list[Span]:
    return [(float(a), float(b)) for a, b in known.get(name, {}).get("intervals", [])]


def run_vad(
    args: argparse.Namespace, items: list[dataset.Item], known: dict[str, dict[str, Any]]
) -> dict[str, object]:
    videos: dict[str, object] = {}
    vad: dict[str, list[Span]] = {}
    for item in items:
        audio = _audio(item)
        started = time.perf_counter()
        spans = vad[item.name] = _vad_spans(audio)
        elapsed = time.perf_counter() - started
        duration = len(audio) / SAMPLE_RATE
        references = [(c.start_s, c.end_s) for c in item.cues]
        share = sum(covered(a, b, spans) for a, b in references) / sum(
            b - a for a, b in references
        )
        omitted = [
            {"interval": k, "vad_speech_s": round(covered(*k, spans), 1)}
            for k in _intervals(known, item.name)
        ]
        videos[item.name] = {
            "duration_s": duration,
            "vad_speech_s": sum(b - a for a, b in spans),
            "vad_spans": spans,
            "reference_time_in_vad": share,
            "vad_elapsed_s": elapsed,
            "known_omissions": omitted,
        }
        print(
            f"{item.name}: 길이 {duration:.0f}s, VAD 발화 {sum(b - a for a, b in spans):.0f}s"
            f"({len(spans)}구간), 정답 자막 시간 중 VAD 발화 {share:.0%}, VAD {elapsed:.2f}s"
        )
        for row in omitted:
            a, b = row["interval"]
            print(f"   누락 {a}-{b}s 중 VAD 발화 {row['vad_speech_s']}s / {b - a:.1f}s")
    models: dict[str, object] = {}
    for model in args.models:
        per_video: dict[str, object] = {}
        flags_by_video: dict[str, list[Span]] = {}
        for item in items:
            path = stt_eval.transcript_path(args.root / "results", model, item.video)
            segments = stt_eval.load_transcript(path).segments
            used = [(s.start_s, s.end_s) for s in segments]
            gaps = uncovered(vad[item.name], used, MIN_GAP_S)
            sparse = sparse_segments(vad[item.name], segments, MAX_DENSITY)
            per_video[item.name] = {
                "uncovered_1_5s": uncovered(vad[item.name], used, 1.5),
                "uncovered_3s": gaps,
                "sparse_lt2": sparse,
                "sparse_lt3": sparse_segments(vad[item.name], segments, 3.0),
            }
            flags_by_video[item.name] = gaps + sparse
        models[model] = per_video
        print(f"== {model}: 구간 빈틈({MIN_GAP_S:.0f}초 이상) 또는 초당 {MAX_DENSITY:.0f}자 미만")
        for name, flags in flags_by_video.items():
            if flags:
                print(f"   {name}: {flags}")
    return {"videos": videos, "models": models}


def run_words(
    args: argparse.Namespace, items: list[dataset.Item], known: dict[str, dict[str, Any]]
) -> dict[str, object]:
    audios = {item.name: _audio(item) for item in items}
    vad = {name: _vad_spans(audio) for name, audio in audios.items()}
    total = sum(len(a) for a in audios.values()) / SAMPLE_RATE
    report: dict[str, object] = {}
    for name in args.models:
        model = _model(name)
        per_video: dict[str, Any] = {}
        elapsed = 0.0
        for item in items:
            started = time.perf_counter()
            segments = _transcribe(
                model, audios[item.name], vad_filter=True, word_timestamps=True
            )
            elapsed += time.perf_counter() - started
            saved = stt_eval.load_transcript(
                stt_eval.transcript_path(args.root / "results", name, item.video)
            ).segments
            new_text = "".join(s.text.strip() for s in segments).replace(" ", "")
            old_text = "".join(s.text for s in saved).replace(" ", "")
            references = [c.text for c in item.cues]
            before = stt_eval.score_text(references, [s.text for s in saved])
            after = stt_eval.score_text(references, [s.text for s in segments])
            words = _words(segments)
            joined = " ".join(s.text for s in segments)
            per_video[item.name] = {
                "differs_from_saved": new_text != old_text,
                "cer_saved": before.cer,
                "cer_with_words": after.cer,
                "numbers_with_words": f"{after.numbers_found}/{after.numbers}",
                "phrases_found": [
                    p for p in known.get(item.name, {}).get("phrases", []) if p in joined
                ],
                "gaps": {
                    str(int(g)): uncovered(vad[item.name], words, g) for g in (2.0, 3.0, 5.0)
                },
            }
        changed = sum(v["differs_from_saved"] for v in per_video.values())
        report[name] = {"time_ratio": elapsed / total, "videos": per_video}
        print(
            f"== {name} (시간비 {elapsed / total:.2f}, 저장본과 글자가 다른 영상 "
            f"{changed}/{len(items)})"
        )
        for threshold in ("2", "3", "5"):
            flags = [
                f"{video} {a}-{b}"
                for video, row in per_video.items()
                for a, b in row["gaps"][threshold]
            ]
            print(f"   단어가 덮지 않는 발화 {threshold}초 이상: {len(flags)}건 {flags}")
        for video, row in per_video.items():
            if video in known:
                print(
                    f"   {video}: CER {row['cer_saved']:.1%} -> {row['cer_with_words']:.1%}, "
                    f"숫자 {row['numbers_with_words']}, 확인용 문구 "
                    f"{len(row['phrases_found'])}/{len(known[video].get('phrases', []))}"
                )
    return report


def run_variants(
    args: argparse.Namespace, items: list[dataset.Item], known: dict[str, dict[str, Any]]
) -> dict[str, object]:
    by_name = {item.name: item for item in items}
    report: dict[str, object] = {}
    for video, entry in known.items():
        item = by_name[video]
        audio = _audio(item)
        references = [c.text for c in item.cues]
        for name in args.models:
            model = _model(name)
            rows: dict[str, object] = {}
            print(f"== {video} / {name}")
            for label, options in VARIANTS.items():
                segments = _transcribe(model, audio, **options)
                text = " ".join(s.text for s in segments)
                score = stt_eval.score_text(references, [s.text for s in segments])
                words = sorted(_words(segments))
                word_gaps = [
                    (round(a[1], 1), round(b[0], 1))
                    for a, b in zip(words, words[1:], strict=False)
                    if b[0] - a[1] >= MIN_GAP_S
                ]
                found = sum(p in text for p in entry.get("phrases", []))
                rows[label] = {
                    "cer": score.cer,
                    "numbers": f"{score.numbers_found}/{score.numbers}",
                    "phrases_found": found,
                    "word_gaps": word_gaps,
                }
                print(
                    f"   {label:<16} CER {score.cer:.1%} 숫자 "
                    f"{score.numbers_found}/{score.numbers} 확인용 문구 "
                    f"{found}/{len(entry.get('phrases', []))} {word_gaps or ''}",
                    flush=True,
                )
            clips: list[dict[str, object]] = []
            for start, end in entry.get("clips", []):
                part = audio[int(start * SAMPLE_RATE) : int(end * SAMPLE_RATE)]
                text = " / ".join(
                    s.text.strip() for s in _transcribe(model, part, vad_filter=True)
                )
                clips.append({"clip": [start, end], "text": text})
                print(f"   구간 재인식 {start}-{end}s: {text}")
            report[f"{video}/{name}"] = {"variants": rows, "clips": clips}
    return report


_COMMANDS = {
    "vad": (run_vad, list(stt_eval.DEFAULT_MODELS)),
    "words": (run_words, ["base", "small", "medium", "turbo"]),
    "variants": (run_variants, ["base", "medium", "turbo"]),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="받아쓰기 누락 신호와 원인 후보 비교")
    parser.add_argument("command", choices=tuple(_COMMANDS))
    parser.add_argument("--root", type=Path, default=Path("input"))
    parser.add_argument("--models", nargs="+")
    args = parser.parse_args(argv)
    runner, default_models = _COMMANDS[args.command]
    args.models = args.models or default_models
    items = dataset.load(args.root, "dev")[0]
    if not items:
        print("측정할 영상이 없습니다.", file=sys.stderr)
        return 1
    known_path = args.root / "eval" / "omissions.json"
    try:
        known = load_known(known_path)
    except (OSError, ValueError) as exc:
        print(f"누락 파일을 읽을 수 없습니다: {exc}", file=sys.stderr)
        return 1
    if not known and args.command == "variants":
        print(f"확인된 누락 파일이 필요합니다: {known_path}", file=sys.stderr)
        return 1
    report = runner(args, items, known)
    out = args.root / "results" / f"omission_{args.command}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"저장: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
