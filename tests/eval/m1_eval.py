"""자막 비교(M1)의 거짓 경보와 탐지율을 GUI 없이 잰다. `check_subtitles`를 직접 부른다.

- 거짓 경보: 정답 자막을 그대로 넣었는데 나온 지적.
- 탐지율: 실수를 한 종류씩 넣은 자막에서 찾아낸 비율. **실수를 넣어서 새로 생긴 지적만** 인정한다.
  맞는 자막에서도 뜨던 지적이 실수 위치와 겹치는 것은 탐지가 아니다.
- 완벽한 받아쓰기(oracle): 정답 자막을 음성 구간으로 쓴다. 여기서도 놓치면 판정 규칙의 문제다.
  음성 구간 경계가 자막과 같아서 정렬 문제는 실제보다 적게 보인다.

사용법: python -m tests.eval.m1_eval [--root input] [--set dev] [--models oracle small ...]
받아쓰기는 stt_eval이 저장한 것을 쓴다(`oracle`은 필요 없다).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from tests.eval import dataset, stt_eval
from tests.eval.inject import Plan, inject
from tests.eval.score import Detection, GroundTruthItem, score_video

from barrierfree.analysis.subtitle_check import check_subtitles
from barrierfree.config import AnalysisConfig
from barrierfree.media.ffmpeg import FfmpegError, probe
from barrierfree.models import Issue, SpeechSegment, SubtitleCue, Verdict

ORACLE = "oracle"
MUTATIONS = ("value", "drop", "swap")
SEEDS = 20
PER_RUN = 2  # 한 번에 넣는 실수 수(swap은 한 쌍)


@dataclass(frozen=True)
class Alarm:
    start_s: float
    end_s: float
    kind: str
    verdict: str
    reason: str
    speech: str | None
    subtitle: str | None


@dataclass
class MutationResult:
    mistakes: int = 0
    found_error: int = 0  # '오류'로 찾음
    found_any: int = 0  # '오류' 또는 '검수 필요'로 찾음
    found_undetermined: int = 0  # '판단 불가'로만 걸림(위 두 값에는 없다)
    missed: list[dict[str, object]] = field(default_factory=list)


@dataclass(frozen=True)
class VideoResult:
    clean_issues: list[Issue]
    false_alarms: list[Alarm]
    by_mutation: dict[str, MutationResult]


def oracle_speech(cues: list[SubtitleCue]) -> list[SpeechSegment]:
    return [SpeechSegment(c.start_s, c.end_s, c.text, 0.0, 0.0) for c in cues]


def _key(issue: Issue) -> tuple[float, float, str, str]:
    return (issue.start_s, issue.end_s, issue.kind.value, issue.verdict.value)


def new_detections(issues: list[Issue], clean: list[Issue]) -> list[Detection]:
    existing = {_key(i) for i in clean}
    return [
        Detection(i.start_s, i.end_s, i.source.value, i.verdict)
        for i in issues
        if _key(i) not in existing
    ]


def _plan(mutation: str, cues: list[SubtitleCue], seed: int) -> Plan | None:
    """이 영상에 넣을 수 있는 만큼만 계획한다. 하나도 못 넣으면 None."""
    for count in range(PER_RUN if mutation != "swap" else 1, 0, -1):
        plan = Plan(**{f"{mutation}s": count})
        try:
            inject(cues, plan, seed)
        except ValueError:
            continue
        return plan
    return None


def evaluate_video(
    speech: list[SpeechSegment],
    cues: list[SubtitleCue],
    config: AnalysisConfig,
    seeds: Iterable[int] = range(SEEDS),
) -> VideoResult:
    clean = check_subtitles(speech, cues, config)
    alarms = [
        Alarm(i.start_s, i.end_s, i.kind.value, i.verdict.value, i.reason,
              i.speech_text, i.comparison_text)
        for i in clean
    ]
    seed_list = list(seeds)
    by_mutation: dict[str, MutationResult] = {}
    for mutation in MUTATIONS:
        result = by_mutation[mutation] = MutationResult()
        for seed in seed_list:
            plan = _plan(mutation, cues, seed)
            if plan is None:
                continue
            mutated, mistakes = inject(cues, plan, seed)
            found = new_detections(check_subtitles(speech, mutated, config), clean)
            truths = [GroundTruthItem(m.start_s, m.end_s, m.source) for m in mistakes]
            score = score_video(mutation, truths, found)
            result.mistakes += len(truths)
            result.found_error += score.true_positives
            result.found_any += score.true_positives + score.review_required_hits
            for mistake in mistakes:
                verdicts = {
                    d.verdict
                    for d in found
                    if min(d.end_s, mistake.end_s) > max(d.start_s, mistake.start_s)
                }
                if verdicts == {Verdict.UNDETERMINED}:
                    result.found_undetermined += 1
                if not verdicts - {Verdict.UNDETERMINED}:
                    result.missed.append({"seed": seed, **asdict(mistake)})
    return VideoResult(clean, alarms, by_mutation)


def summarize(results: list[tuple[VideoResult, float]]) -> dict[str, object]:
    """영상별 비율을 평균내지 않고 건수를 합친다. 두 번째 값은 영상 길이(초)다."""
    minutes = sum(seconds for _r, seconds in results) / 60
    alarms = Counter(f"{a.verdict}/{a.kind}" for r, _s in results for a in r.false_alarms)
    mutations: dict[str, object] = {}
    for mutation in MUTATIONS:
        parts = [r.by_mutation[mutation] for r, _s in results]
        total = sum(p.mistakes for p in parts)
        error, found = sum(p.found_error for p in parts), sum(p.found_any for p in parts)
        mutations[mutation] = {
            "mistakes": total, "found_error": error, "found_any": found,
            "found_undetermined": sum(p.found_undetermined for p in parts),
            "recall_error": error / total if total else None,
            "recall_any": found / total if total else None,
        }
    return {
        "minutes": minutes,
        "false_alarms": dict(sorted(alarms.items())),
        "false_alarms_per_minute": sum(alarms.values()) / minutes if minutes else None,
        "by_mutation": mutations,
    }


def _percent(value: object) -> str:
    return f"{value * 100:.0f}%" if isinstance(value, float | int) else "—"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="자막 비교(M1)의 거짓 경보와 탐지율")
    parser.add_argument("--root", type=Path, default=Path("input"))
    parser.add_argument("--set", dest="split", choices=dataset.SPLITS, default="dev")
    parser.add_argument("--models", nargs="+", default=[ORACLE, *stt_eval.DEFAULT_MODELS])
    args = parser.parse_args(argv)
    items, skipped = dataset.load(args.root, args.split)
    for name, reason in skipped:
        print(f"건너뜀 {name}: {reason}", file=sys.stderr)
    if not items:
        print("측정할 영상이 없습니다.", file=sys.stderr)
        return 1
    results_dir = args.root / "results"
    config = AnalysisConfig()
    report: dict[str, object] = {}
    details: dict[str, object] = {}
    for model in args.models:
        collected: list[tuple[VideoResult, float]] = []
        per_video: dict[str, object] = {}
        for item in items:
            try:
                if model == ORACLE:
                    speech = oracle_speech(item.cues)
                else:
                    path = stt_eval.transcript_path(results_dir, model, item.video)
                    speech = stt_eval.load_transcript(path).segments
                seconds = probe(item.video).duration_s
            except (FfmpegError, OSError, ValueError, KeyError) as exc:
                print(f"실패 {model} {item.name}: {exc} (stt_eval을 먼저 실행)", file=sys.stderr)
                return 1
            result = evaluate_video(speech, item.cues, config)
            collected.append((result, seconds))
            per_video[item.name] = {
                "false_alarms": [asdict(a) for a in result.false_alarms],
                "missed": {m: r.missed for m, r in result.by_mutation.items()},
            }
        summary = summarize(collected)
        report[model], details[model] = summary, per_video
        mutations = summary["by_mutation"]
        assert isinstance(mutations, dict)
        parts = "  ".join(
            f"{name} 오류 {_percent(m['recall_error'])}/+검수 {_percent(m['recall_any'])}"
            f"({m['mistakes']})"
            for name, m in mutations.items()
        )
        print(f"{model:<9} 거짓 경보 {summary['false_alarms_per_minute']:.2f}/분  {parts}")
        print(f"          {summary['false_alarms']}", flush=True)
    results_dir.mkdir(parents=True, exist_ok=True)
    for name, data in ((f"m1_{args.split}", report), (f"m1_{args.split}_details", details)):
        (results_dir / f"{name}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(f"저장: {results_dir}/m1_{args.split}.json, _details.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
