"""병합 전 OCR 관측을 저장하고, 저장한 관측으로 병합만 다시 실행한다.

병합 규칙을 고치기 전후를 같은 입력으로 비교하려는 것이다. OCR을 다시 돌리지 않아도 된다.
관측은 앱의 OCR 캐시와 같은 형식이며, 프레임 생략까지 앱과 같게 적용한 **뒤**, 병합하기 **전**의
값이다. 생략한 프레임은 직전 결과를 그대로 가진다(`engine_calls_at`에 없는 시각).
생략을 끈 기준선은 아니다.

- capture: 앱과 같은 코드·설정으로 OCR을 돌려 `<자료>/results/ocr_raw/<영상>__<pass>.json`에
  저장한다. 있는 파일은 덮어쓰지 않는다. pass는 full(전체 화면)과 strip(자막 파일이 없을 때의
  하단 스캔, 좌표는 띠 기준)이다.
  `--no-skip`은 프레임 생략을 끄고 `ocr_raw_noskip/`에 저장한다.
- report: 저장한 관측을 병합해 화면 문자 수를 세고, full은 M2 지적 수도 센다. M2에는 저장된
  받아쓰기(--stt-model, 앱 기본값 small)와 정답 SRT(외부 자막으로 간주)를 쓴다.
  OCR 정확도를 재는 것이 아니다.

사용법:
  python -m tests.eval.ocr_dump capture [--root input] [--videos 이름 ...]
  python -m tests.eval.ocr_dump report [--root input] [--stt-model small]
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import platform
import sys
import time
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any

from tests.eval import dataset, stt_eval

from barrierfree.analysis.entities import extract_entities
from barrierfree.analysis.normalize import normalize_text
from barrierfree.analysis.screen_check import check_screen
from barrierfree.analysis.subtitle_check import _coverage
from barrierfree.config import AnalysisConfig
from barrierfree.engines.ocr import (
    EasyOcrEngine,
    Frame,
    OcrBox,
    OcrEngine,
    OcrError,
    OcrObservation,
    OcrResult,
    merge_observations,
    observations_from_payload,
    observations_to_payload,
    run_ocr,
)
from barrierfree.media.ffmpeg import FfmpegError, iter_frames, probe
from barrierfree.models import ScreenText, SpeechSegment
from barrierfree.pipeline import _remap_strip
from barrierfree.storage.cache import hash_file

PASSES = ("full", "strip")
PRESENCE_LEVELS = (0.5, 0.8)


class _Recorder:
    """엔진을 부른 프레임을 기록한다. 부르지 않은 프레임은 생략된 것이다."""

    def __init__(self, engine: OcrEngine) -> None:
        self._engine = engine
        self.last_time = 0.0
        self.calls_at: list[float] = []

    def read(self, frame: Frame) -> list[OcrBox]:
        self.calls_at.append(self.last_time)
        return self._engine.read(frame)


def capture_pass(
    frames: Iterable[tuple[float, Frame]], engine: OcrEngine, config: AnalysisConfig
) -> dict[str, Any]:
    recorder = _Recorder(engine)

    def timed() -> Iterable[tuple[float, Frame]]:
        for t, frame in frames:
            recorder.last_time = t
            yield t, frame

    started = time.perf_counter()
    observations = run_ocr(timed(), recorder, config)
    return {
        "elapsed_s": round(time.perf_counter() - started, 2),
        "frames": len(observations),
        "engine_calls_at": recorder.calls_at,
        "observations": observations_to_payload(observations),
    }


def save_record(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:  # 있으면 FileExistsError
        json.dump(record, handle, ensure_ascii=False, indent=1)


def load_record(path: Path) -> tuple[dict[str, Any], list[OcrObservation]]:
    record = json.loads(path.read_text(encoding="utf-8"))
    return record, observations_from_payload(record["observations"])


def check_same_video(record: dict[str, Any], video: Path) -> None:
    """관측을 만든 영상과 지금 영상이 같은 파일인지 확인한다."""
    if record["meta"]["video_sha256"] != hash_file(video):
        raise ValueError(f"관측을 만든 영상과 지금 파일이 다릅니다: {video.name}")


def merge_record(
    record: dict[str, Any],
    observations: list[OcrObservation],
    config: AnalysisConfig,
    *,
    fps: float,
    bottom_ratio: float | None,
) -> OcrResult:
    if bottom_ratio is not None:
        observations = _remap_strip(observations, bottom_ratio)
    return merge_observations(observations, config, 1.0 / fps)


def unmatched_counts(
    texts: list[ScreenText], speech: list[SpeechSegment], config: AnalysisConfig
) -> dict[str, dict[str, int]]:
    """두 방향에서 상대 소스에 글자가 충분히 보이지 않는 항목 수. **검수량의 규모를 보는 값**이다.

    글자 겹침만 본다(2글자 이상 이어진 일치의 비율). 문제의 수가 아니며, 기준에 따라 크게 달라진다.
    상대를 시간 창 안에서 모아 비교하므로 '있다'가 바르게 전달됐다는 뜻도 아니다.
    """

    def near(start: float, end: float, a: float, b: float, window: float) -> bool:
        return b >= start - window and a <= end + window

    screen_share: list[float] = []
    for text in texts:
        pool = " ".join(
            s.text
            for s in speech
            if near(text.start_s, text.end_s, s.start_s, s.end_s, config.screen_near_window_s)
        )
        screen_share.append(_coverage(normalize_text(text.text), normalize_text(pool)))
    speech_share: list[float] = []
    for segment in speech:
        if len(normalize_text(segment.text)) < config.min_speech_chars:
            continue
        pool = " ".join(
            t.text
            for t in texts
            if near(segment.start_s, segment.end_s, t.start_s, t.end_s, config.candidate_window_s)
        )
        speech_share.append(_coverage(normalize_text(segment.text), normalize_text(pool)))
    return {
        name: {"total": len(shares)}
        | {f"below_{level}": sum(v < level for v in shares) for level in PRESENCE_LEVELS}
        for name, shares in (("screen_to_speech", screen_share), ("speech_to_screen", speech_share))
    }


def _record_path(root: Path, name: str, mode: str, *, no_skip: bool = False) -> Path:
    folder = "ocr_raw_noskip" if no_skip else "ocr_raw"
    return root / "results" / folder / f"{name}__{mode}.json"


def _pass_settings(config: AnalysisConfig, mode: str) -> tuple[float, float | None]:
    if mode == "strip":
        return config.subtitle_ocr_fps, config.subtitle_region_ratio
    return config.screen_ocr_fps, None


def _model_files(directory: Path) -> dict[str, str]:
    return {p.name: hash_file(p) for p in sorted(directory.glob("*.pth"))}


def capture(args: argparse.Namespace, items: dict[str, dataset.Item]) -> int:
    config = AnalysisConfig()
    if args.no_skip:  # 차이가 0 이상이면 읽으므로 모든 프레임을 읽는다
        config = replace(config, frame_diff_skip_threshold=0.0)
    models = stt_eval.REPO_ROOT / "models"
    engine = EasyOcrEngine(gpu=False, model_dir=str(models))
    engine.prepare()
    for name in args.videos:
        item = items[name]
        info = probe(item.video)
        sha = hash_file(item.video)
        for mode in args.passes:
            path = _record_path(args.root, name, mode, no_skip=args.no_skip)
            if path.exists():
                print(f"건너뜀(이미 있음): {path}")
                continue
            fps, ratio = _pass_settings(config, mode)
            frames = iter_frames(
                item.video, fps=fps, max_width=config.ocr_max_width, bottom_ratio=ratio, info=info
            )
            record = capture_pass(frames, engine, config)
            record["meta"] = {
                "video": name,
                "video_sha256": sha,
                "duration_s": info.duration_s,
                "pass": mode,
                "fps": fps,
                "max_width": config.ocr_max_width,
                "bottom_ratio": ratio,
                "frame_diff_skip_threshold": config.frame_diff_skip_threshold,
                "engine": engine.engine_name,
                "easyocr": importlib.metadata.version("easyocr"),
                "torch": importlib.metadata.version("torch"),
                "model_files_sha256": _model_files(models),
                "gpu": False,
                "python": platform.python_version(),
                "platform": platform.platform(),
                "captured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            }
            save_record(path, record)
            print(
                f"{name} {mode}: 프레임 {record['frames']}, OCR 실행 "
                f"{len(record['engine_calls_at'])}회, 시간비 "
                f"{record['elapsed_s'] / info.duration_s:.2f} -> {path}",
                flush=True,
            )
    return 0


def report(args: argparse.Namespace, items: dict[str, dataset.Item]) -> int:
    config = AnalysisConfig()
    result: dict[str, object] = {}
    for name in args.videos:
        item = items[name]
        for mode in args.passes:
            path = _record_path(args.root, name, mode)
            record, observations = load_record(path)
            check_same_video(record, item.video)
            meta = record["meta"]
            merged = merge_record(
                record, observations, config, fps=meta["fps"], bottom_ratio=meta["bottom_ratio"]
            )
            minutes = meta["duration_s"] / 60
            row: dict[str, Any] = {
                "raw_boxes": sum(len(o.boxes) for o in observations),
                "frames": record["frames"],
                "engine_calls": len(record["engine_calls_at"]),
                "time_ratio": record["elapsed_s"] / meta["duration_s"],
                "confident": len(merged.texts),
                "uncertain": len(merged.uncertain),
                "confident_per_min": len(merged.texts) / minutes,
                "all_per_min": (len(merged.texts) + len(merged.uncertain)) / minutes,
                "with_entities": sum(bool(extract_entities(t.text)) for t in merged.texts),
                "merged_texts": [
                    [round(t.start_s, 1), round(t.end_s, 1), t.text, round(t.confidence, 2)]
                    for t in merged.texts
                ],
            }
            line = (
                f"{name} {mode}: 원시 글자 {row['raw_boxes']} -> 확실 {row['confident']}"
                f"({row['confident_per_min']:.0f}/분), 불확실 {row['uncertain']}, "
                f"합계 {row['all_per_min']:.0f}/분, 핵심 정보 있음 {row['with_entities']}, "
                f"OCR {row['engine_calls']}/{row['frames']}프레임, 시간비 {row['time_ratio']:.2f}"
            )
            if mode == "full":
                transcript = stt_eval.load_transcript(
                    stt_eval.transcript_path(args.root / "results", args.stt_model, item.video)
                )
                issues = check_screen(
                    merged.texts, merged.uncertain, transcript.segments, item.cues,
                    meta["duration_s"], config,
                )
                kinds = Counter(f"{i.kind.value}/{i.verdict.value}" for i in issues)
                row["m2_issues"] = dict(sorted(kinds.items()))
                row["m2_details"] = [
                    [round(i.start_s, 1), i.kind.value, i.reason, i.comparison_text]
                    for i in issues
                ]
                top = 1.0 - config.subtitle_region_ratio
                row["confident_in_bottom_region"] = sum(
                    t.box is not None and t.box[1] + t.box[3] / 2 >= top for t in merged.texts
                )
                row["unmatched"] = unmatched_counts(merged.texts, transcript.segments, config)
                line += f", M2 지적 {len(issues)} {row['m2_issues']}"
            result[f"{name}/{mode}"] = row
            print(line)
            if mode == "full":
                print(
                    f"   확실한 문자 중 하단 영역 {row['confident_in_bottom_region']}건 | "
                    f"상대에서 글자가 덜 보이는 항목({minutes:.2f}분): "
                    + ", ".join(
                        f"{side} 기준 {level} 미만 {v[f'below_{level}']}/{v['total']}"
                        f"({v[f'below_{level}'] / minutes:.0f}/분)"
                        for side, v in row["unmatched"].items()
                        for level in PRESENCE_LEVELS
                    )
                )
    out = args.root / "results" / "ocr_report.json"
    out.write_text(
        json.dumps({"stt_model": args.stt_model, "passes": result}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"저장: {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="병합 전 OCR 관측 저장과 병합 재실행")
    parser.add_argument("command", choices=("capture", "report"))
    parser.add_argument("--root", type=Path, default=Path("input"))
    parser.add_argument("--videos", nargs="+", help="기본값은 videos.json의 ocr_default")
    parser.add_argument("--passes", nargs="+", choices=PASSES, default=list(PASSES))
    parser.add_argument("--stt-model", default="small")
    parser.add_argument(
        "--no-skip", action="store_true", help="capture: 프레임 생략을 끈 관측을 따로 저장"
    )
    args = parser.parse_args(argv)
    items = {i.name: i for i in dataset.load(args.root, "dev")[0]}  # 검증용 영상은 고를 수 없다
    requested = args.videos or dataset.video_list(args.root, "ocr_default")
    if not requested:
        print("--videos를 주거나 videos.json에 ocr_default를 적으세요.", file=sys.stderr)
        return 1
    args.videos = [unicodedata.normalize("NFC", v) for v in requested]
    unknown = [v for v in args.videos if v not in items]
    if unknown:
        print(f"개발용 영상이 아닙니다: {unknown}", file=sys.stderr)
        return 1
    try:
        return (capture if args.command == "capture" else report)(args, items)
    except (FfmpegError, OcrError, OSError, ValueError, KeyError) as exc:
        print(f"실패: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
