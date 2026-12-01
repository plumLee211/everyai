"""자막 비교(M1)의 '서로 다른 실수' 집계와 놓친 원인 분류(완벽한 받아쓰기 기준).

- unique: 여러 seed에서 반복해 뽑힌 같은 실수를 한 번만 센다(evaluation-results.md 3.2).
- causes: 놓친 숫자 바꾸기와 맞바꾸기를 원인별로 나눈다(4.1, 4.2). 합산(seed마다 셈) 값이다.

원인 분류는 판정 함수의 내부 단계(`_candidates`, `_coverage`)를 다시 계산해서 낸다. 판정 구조를
바꾸면 이 분류도 함께 고쳐야 한다. 고치기 전의 결과를 설명하는 도구다.

개발용 영상만 본다. 검증용 영상은 원인 분석에 쓰지 않는다(dataset.py).

사용법: python -m tests.eval.m1_causes [--root input]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from tests.eval import dataset, m1_eval
from tests.eval.inject import Mistake, inject

from barrierfree.analysis.entities import compare_entities, extract_entities
from barrierfree.analysis.normalize import normalize_text
from barrierfree.analysis.subtitle_check import _candidates, _coverage, check_subtitles
from barrierfree.config import AnalysisConfig
from barrierfree.models import SpeechSegment, SubtitleCue, Verdict

MASKED = "masked_by_neighbor_value"  # 핵심 정보가 이웃 자막의 같은 값과 짝지어짐
NOT_COMPARED = "difference_not_compared"  # 제자리 자막의 핵심 정보도 일치, 달라진 부분은 안 봄
COVERAGE_PASS = "no_entity_coverage_pass"  # 핵심 정보가 없고 일치율이 기준 이상
LABELS = {
    MASKED: "핵심 정보: 이웃 자막의 같은 값에 가려짐",
    NOT_COMPARED: "제자리 자막과도 핵심 정보가 일치: 달라진 부분은 비교 대상이 아님",
    COVERAGE_PASS: "추출된 핵심 정보 없음: 일치율이 기준 이상",
}
CAUSE_MUTATIONS = ("value", "swap")
_EXAMPLES = 4

Videos = Mapping[str, list[SubtitleCue]]


def unique_outcomes(
    videos: Videos, config: AnalysisConfig, seeds: Iterable[int] = range(m1_eval.SEEDS)
) -> dict[str, dict[str, int]]:
    """실수 종류별 서로 다른 실수의 결과. 같은 실수의 결과가 seed마다 다르면 마지막 값을 쓰고,
    그런 실수의 수를 `conflicting`에 남긴다(함께 넣은 다른 실수의 영향을 받을 수 있다)."""
    seed_list = list(seeds)
    report: dict[str, dict[str, int]] = {}
    for mutation in m1_eval.MUTATIONS:
        levels: dict[tuple[str, float, str, str], str] = {}
        conflicting: set[tuple[str, float, str, str]] = set()
        for name, cues in videos.items():
            speech = m1_eval.oracle_speech(cues)
            clean = check_subtitles(speech, cues, config)
            for seed in seed_list:
                plan = m1_eval._plan(mutation, cues, seed)
                if plan is None:
                    continue
                mutated, mistakes = inject(cues, plan, seed)
                found = m1_eval.new_detections(check_subtitles(speech, mutated, config), clean)
                for m in mistakes:
                    hits = {
                        d.verdict
                        for d in found
                        if min(d.end_s, m.end_s) > max(d.start_s, m.start_s)
                    }
                    level = (
                        "error"
                        if Verdict.ERROR in hits
                        else "review"
                        if Verdict.REVIEW_REQUIRED in hits
                        else "miss"
                    )
                    key = (name, m.start_s, m.original, m.changed)
                    if levels.setdefault(key, level) != level:
                        conflicting.add(key)
                    levels[key] = level
        counts = Counter(levels.values())
        report[mutation] = {
            "unique": len(levels),
            "error": counts["error"],
            "review": counts["review"],
            "miss": counts["miss"],
            "conflicting": len(conflicting),
        }
    return report


def _cause(
    segment: SpeechSegment, mistake: Mistake, mutated: list[SubtitleCue], config: AnalysisConfig
) -> tuple[str | None, int]:
    """(놓친 원인, 후보 자막 수). 판정에서 걸리는 실수면 원인은 None."""
    candidates = _candidates(segment, mutated, config)
    joined = " ".join(c.text for c in candidates)
    source = extract_entities(segment.text)
    diff = compare_entities(source, extract_entities(joined, lenient_dates=True))
    if diff.mismatched or diff.missing:
        return None, len(candidates)
    if source:
        own = next((c.text for c in candidates if c.start_s == mistake.start_s), "")
        alone = compare_entities(source, extract_entities(own, lenient_dates=True))
        return (MASKED if alone.mismatched or alone.missing else NOT_COMPARED), len(candidates)
    coverage = _coverage(normalize_text(segment.text), normalize_text(joined))
    passed = coverage >= config.expression_similarity_min
    return (COVERAGE_PASS if passed else None), len(candidates)


def miss_causes(
    videos: Videos, config: AnalysisConfig, seeds: Iterable[int] = range(m1_eval.SEEDS)
) -> dict[str, dict[str, Any]]:
    seed_list = list(seeds)
    report: dict[str, dict[str, Any]] = {}
    for mutation in CAUSE_MUTATIONS:
        counts: Counter[str] = Counter()
        examples: dict[str, dict[tuple[str, str], dict[str, object]]] = {}
        for name, cues in videos.items():
            speech = m1_eval.oracle_speech(cues)
            for seed in seed_list:
                plan = m1_eval._plan(mutation, cues, seed)
                if plan is None:
                    continue
                mutated, mistakes = inject(cues, plan, seed)
                for m in mistakes:
                    segment = next(
                        s for s in speech if s.start_s == m.start_s and s.end_s == m.end_s
                    )
                    cause, candidates = _cause(segment, m, mutated, config)
                    if cause is None:
                        continue
                    counts[cause] += 1
                    seen = examples.setdefault(cause, {})
                    if len(seen) < _EXAMPLES:
                        seen.setdefault(
                            (name, m.original),
                            {"video": name, "original": m.original, "changed": m.changed,
                             "candidates": candidates},
                        )
        report[mutation] = {
            "counts": dict(sorted(counts.items())),
            "examples": {k: list(v.values()) for k, v in examples.items()},
        }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="M1의 서로 다른 실수 집계와 놓친 원인 분류")
    parser.add_argument("--root", type=Path, default=Path("input"))
    args = parser.parse_args(argv)
    items, skipped = dataset.load(args.root, "dev")
    for name, reason in skipped:
        print(f"건너뜀 {name}: {reason}", file=sys.stderr)
    if not items:
        print("측정할 영상이 없습니다.", file=sys.stderr)
        return 1
    videos = {item.name: item.cues for item in items}
    config = AnalysisConfig()
    unique = unique_outcomes(videos, config)
    causes = miss_causes(videos, config)
    for mutation, row in unique.items():
        total = row["unique"] or 1
        print(
            f"{mutation:<5} 서로 다른 실수 {row['unique']}건 | 오류 {row['error']} "
            f"({row['error'] / total:.0%}) | 검수 필요까지 {row['error'] + row['review']} "
            f"({(row['error'] + row['review']) / total:.0%}) | 놓침 {row['miss']} "
            f"| seed마다 결과가 다른 실수 {row['conflicting']}"
        )
    for mutation, detail in causes.items():
        counts = detail["counts"]
        print(f"[{mutation}] 놓침 {sum(counts.values())}건(seed 합산)")
        for cause, count in counts.items():
            print(f"   {count:>4}  {LABELS[cause]}")
    out = args.root / "results" / "m1_causes_dev.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"unique": unique, "causes": causes}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"저장: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
