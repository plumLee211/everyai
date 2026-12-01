"""검수 후보를 어떻게 확인하고 고칠지의 제안. 정해진 틀로만 만들며 새 모델을 쓰지 않는다.

원칙
- **어느 쪽이 맞는지 정하지 않는다.** 값이 서로 다르면 양쪽을 보이고 후보 문구를 만들지 않는다.
- 인식이 불확실하면 후보 문구를 만들지 않고 원본 확인을 요청한다.
- 후보 문구는 이미 인식한 글자를 옮긴 것이며, 누락이 확인되기 전에는 수정안이 아니다.
- 받아쓴 말이 없는 시간은 '말이 없었다'는 뜻이 아니다. 측정한 값으로만 보인다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any

from barrierfree.models import (
    Issue,
    IssueKind,
    IssueSource,
    SpeechSegment,
    SubtitleSource,
    Verdict,
)


class SuggestionKind(StrEnum):
    ADD_SUBTITLE = "자막 추가"
    FIX_SUBTITLE = "자막 수정"
    ADD_NARRATION = "음성 안내 추가"
    CHECK_VALUES = "서로 다른 값·조건 확인"
    CHECK_SOURCE = "원본 영상 확인"
    JUDGE = "직접 판단"


CANDIDATE_CAUTION = (
    "누락이 확인된 경우에 참고할 자동 후보이며 정답이 아닙니다. "
    "인식한 글자를 옮긴 것이라 틀린 글자가 있을 수 있습니다."
)
NARRATION_PREFIX = "화면 안내: "
# 읽지 못한 블록의 시각은 알 수 없다. 어느 구간이 빠졌는지는 말하지 않는다
PARTIAL_SUBTITLE_NOTICE = (
    "자막 파일의 일부를 읽지 못한 분석입니다. 원본 자막 파일을 먼저 확인하세요."
)
_UNCERTAIN_BELOW = 0.5  # 이 값 미만이면 'AI 인식이 불확실'로 본다(D-07 미확정, 임시값)
_NARRATION_KINDS = {
    IssueKind.SCREEN_ONLY_INFO,
    IssueKind.ALWAYS_ON_SCREEN,
    IssueKind.MENTIONED_ELSEWHERE,
}


@dataclass(frozen=True)
class Suggestion:
    kind: SuggestionKind
    guidance: str
    evidence: list[str] = field(default_factory=list)
    candidate: str | None = None  # None이면 문구를 제안하지 않는다
    caution: str = ""


def is_uncertain(issue: Issue) -> bool:
    """인식이 불확실한 후보인가. 상세의 안내와 제안이 같은 기준을 쓴다."""
    return issue.verdict is Verdict.UNDETERMINED or (
        issue.confidence is not None and issue.confidence < _UNCERTAIN_BELOW
    )


def direction_label(issue: Issue) -> str:
    """어느 정보가 어디로 전달되는지를 본 후보인가. 지원하지 않는 방향은 이름도 없다."""
    return {
        IssueSource.M1: "음성 → 자막",
        IssueSource.M2: "화면 글자 → 음성",
        IssueSource.M2_SCREEN_DEPENDENT: "화면 의존 표현",
    }[issue.source]


def _records(issue: Issue, key: str) -> list[dict[str, Any]]:
    """저장된 근거의 목록. 모양이 다른 항목은 쓰지 않는다."""
    value = issue.evidence.get(key, [])
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _value_lines(issue: Issue) -> list[str]:
    lines: list[str] = []
    if issue.source is IssueSource.M1:
        for pair in _records(issue, "mismatched"):
            spoken, shown = pair.get("speech"), pair.get("subtitle")
            if isinstance(spoken, dict) and isinstance(shown, dict):
                lines.append(
                    f"다른 값: 음성 '{spoken.get('raw', '')}' / 자막 '{shown.get('raw', '')}'"
                )
        lines += [
            f"자막에서 확인하지 못한 값: '{item.get('raw', '')}'"
            for item in _records(issue, "missing")
        ]
        return lines
    for item in _records(issue, "unmatched"):
        if item.get("speech_raw"):
            lines.append(
                f"화면 '{item.get('raw', '')}' / 가까이서 말한 같은 종류의 값 "
                f"'{item['speech_raw']}'"
            )
        else:
            lines.append(f"음성에서 확인하지 못한 화면의 값: '{item.get('raw', '')}'")
    return lines


def unrecognized_seconds(
    start: float, end: float, speech: Sequence[SpeechSegment]
) -> float:
    """구간 안에서 받아쓴 말이 없는 시간(초). 겹치는 받아쓰기는 한 번만 뺀다."""
    covered, cursor = 0.0, start
    for left, right in sorted((s.start_s, s.end_s) for s in speech):
        left, right = max(left, cursor), min(right, end)
        if right > left:
            covered += right - left
            cursor = right
    return max(0.0, end - start - covered)


def _subtitle_caution(source: SubtitleSource) -> str:
    if source is SubtitleSource.OCR:
        return " 비교한 자막은 영상에 보이는 자막을 OCR로 읽은 것입니다."
    return ""


def _narration(issue: Issue, speech: Sequence[SpeechSegment] | None) -> Suggestion:
    text = (issue.comparison_text or "").strip()
    # 화면 글자와 받아쓴 말의 원문은 비교 자료에 보이므로 근거에 다시 적지 않는다
    evidence = _value_lines(issue)
    if not issue.speech_text:
        evidence.append("가까이서 받아쓴 글자가 없습니다(말이 없었다는 뜻은 아닙니다).")
    if issue.evidence.get("also_in_subtitle"):
        evidence.append("같은 내용이 자막에도 있습니다.")
    duration = max(0.0, issue.end_s - issue.start_s)
    timing = f"화면에 보이는 시간: {duration:.0f}초"
    if speech:
        silent = unrecognized_seconds(issue.start_s, issue.end_s, speech)
        timing += f" · 그중 받아쓴 말이 없는 시간: {silent:.0f}초(말이 없었다는 뜻은 아닙니다)"
    evidence.append(timing)

    guidance = "원본 영상에서 음성으로 전달되지 않은 것이 맞는지 확인한 뒤 안내 문구를 검토하세요."
    if issue.kind is IssueKind.MENTIONED_ELSEWHERE:
        guidance = (
            "같은 값을 다른 시점에서는 말했습니다. 이 화면에서도 안내가 필요한지 판단하세요."
        )
    return Suggestion(
        SuggestionKind.ADD_NARRATION,
        guidance,
        evidence,
        NARRATION_PREFIX + text if text else None,
        CANDIDATE_CAUTION,
    )


def suggest(
    issue: Issue,
    source: SubtitleSource,
    speech: Sequence[SpeechSegment] | None = None,
    *,
    subtitle_partial: bool = False,
) -> Suggestion:
    """후보 한 건의 제안. `speech`는 대조 자료의 받아쓰기이며 없으면 시간 측정을 생략한다.

    `subtitle_partial`은 자막 파일의 일부를 읽지 못한 분석이다. 자막을 넣거나 고치라는 제안에만
    원본 자막을 먼저 확인하라고 덧붙인다.
    """
    result = _by_kind(issue, source, speech)
    if result.candidate is None or not is_uncertain(issue):
        if subtitle_partial and result.kind in (
            SuggestionKind.ADD_SUBTITLE,
            SuggestionKind.FIX_SUBTITLE,
        ):
            return replace(result, guidance=f"{PARTIAL_SUBTITLE_NOTICE} {result.guidance}")
        return result
    # 문구를 낼 종류라도 인식이 불확실하면 내지 않는다. 근거는 그대로 보인다.
    return Suggestion(
        SuggestionKind.CHECK_SOURCE,
        "인식이 불확실해 문구를 제안하지 않습니다. 원본 영상을 확인해 주세요.",
        result.evidence,
    )


def _by_kind(
    issue: Issue, source: SubtitleSource, speech: Sequence[SpeechSegment] | None
) -> Suggestion:
    # 불확실하면 종류와 관계없이 원본 확인이 먼저다
    if issue.verdict is Verdict.UNDETERMINED:
        return Suggestion(
            SuggestionKind.CHECK_SOURCE,
            "인식이 불확실하거나 비교할 근거가 부족합니다. 원본 영상을 확인해 주세요.",
        )
    conditions = [
        f"다른 표현: 음성 '{item.get('speech', '')}' / 자막 '{item.get('subtitle', '')}'"
        for item in _records(issue, "condition")
    ]
    # 조건어가 반대인 자막에는, 값이 빠진 것이 함께 있어도 음성 문장을 후보로 내지 않는다
    if conditions or issue.kind is IssueKind.CONDITION_MISMATCH:
        values = _value_lines(issue)
        return Suggestion(
            SuggestionKind.CHECK_VALUES,
            "조건을 나타내는 말이 서로 다릅니다. 어느 쪽이 맞는지 원본에서 확인하세요.",
            [*conditions, *values],
        )
    if issue.kind in (IssueKind.VALUE_MISMATCH, IssueKind.SCREEN_VALUE_MISMATCH):
        return Suggestion(
            SuggestionKind.CHECK_VALUES,
            "서로 다른 값입니다. 어느 쪽이 맞는지, 같은 대상을 가리키는지 원본에서 확인하세요.",
            _value_lines(issue),
        )
    if issue.kind is IssueKind.SUBTITLE_MISSING and (issue.speech_text or "").strip():
        return Suggestion(
            SuggestionKind.ADD_SUBTITLE,
            "이 구간에 자막이 정말 없는지 확인한 뒤 추가할 문구를 검토하세요.",
            ["이 구간에서 대응하는 자막을 찾지 못했습니다."],
            (issue.speech_text or "").strip(),
            CANDIDATE_CAUTION + _subtitle_caution(source),
        )
    if issue.kind is IssueKind.VALUE_MISSING and (issue.speech_text or "").strip():
        return Suggestion(
            SuggestionKind.FIX_SUBTITLE,
            "자막에 값이 정말 빠졌는지 확인한 뒤, 음성 문장을 참고해 자막을 검토하세요.",
            _value_lines(issue),
            (issue.speech_text or "").strip(),
            CANDIDATE_CAUTION + _subtitle_caution(source),
        )
    if issue.kind in _NARRATION_KINDS:
        return _narration(issue, speech)
    if issue.kind is IssueKind.SCREEN_DEPENDENT:
        return Suggestion(
            SuggestionKind.JUDGE,
            "화면을 보지 않아도 필요한 정보를 알 수 있는지 영상을 보고 판단하세요.",
        )
    return Suggestion(
        SuggestionKind.JUDGE,
        "두 내용이 같은 정보를 전달하는지 영상을 보고 판단하세요.",
    )
