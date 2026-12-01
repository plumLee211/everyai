"""후보의 탐지 값과 비교 결과 표현: 목록 카드·상세 비교 줄이 쓰는 값, 타임라인 막대의 대비."""

from __future__ import annotations

from barrierfree.analysis.timeline_tracks import TrackId
from barrierfree.models import Issue, IssueKind, IssueSource, Verdict
from barrierfree.ui import theme
from barrierfree.ui.issue_model import card_text, value_comparison
from barrierfree.ui.timeline import _INK, FILLS, LANE_BG


def _issue(source: IssueSource, evidence: dict[str, object]) -> Issue:
    kind = IssueKind.VALUE_MISSING if source is IssueSource.M1 else IssueKind.SCREEN_ONLY_INFO
    return Issue(source=source, kind=kind, verdict=Verdict.REVIEW_REQUIRED,
                 start_s=35, end_s=38, reason="사유", evidence=evidence)


def _money(raw: str) -> dict[str, object]:
    return {"kind": "MONEY", "value": raw, "raw": raw}


def test_a_screen_value_missing_from_speech_is_an_observation_not_a_fact() -> None:
    values = value_comparison(_issue(IssueSource.M2, {"unmatched": [
        {"type": "ONLY", **_money("5,000원")},
    ]}))
    assert values is not None
    assert (values.value, values.kind, values.more) == ("5,000원", "금액", 0)
    assert values.source_title == "화면 문자 인식" and values.target_title == "음성 인식 결과"
    assert values.target_text == "해당 금액 미확인"
    assert "찾지 못" not in values.target_text  # 말하지 않았다고 단정하지 않는다


def test_a_nearby_different_value_and_a_later_mention_are_named() -> None:
    near = value_comparison(_issue(IssueSource.M2, {"unmatched": [
        {"type": "MISMATCH", **_money("5,000원"), "speech_raw": "3천 원"},
    ]}))
    assert near is not None and near.target_text == "가까운 금액 '3천 원'"
    later = value_comparison(_issue(IssueSource.M2, {"unmatched": [
        {"type": "ELSEWHERE", **_money("5,000원"), "gap_s": 12.4},
    ]}))
    assert later is not None and later.target_text == "약 12초 떨어진 곳에서 확인"


def test_speech_to_subtitle_values_use_the_subtitle_title() -> None:
    pair = {"speech": _money("5,000원"), "subtitle": _money("3,000원")}
    values = value_comparison(
        _issue(IssueSource.M1, {"mismatched": [pair], "missing": [_money("2명")]}), "자막 파일"
    )
    assert values is not None
    assert (values.value, values.more, values.short) == ("5,000원", 1, "5,000원 외 1")
    assert values.source_title == "음성 인식 결과" and values.target_title == "자막 파일"
    assert values.target_text == "'3,000원' (다른 값)"
    missing = value_comparison(_issue(IssueSource.M1, {"missing": [_money("5,000원")]}))
    assert missing is not None and missing.target_text == "해당 금액 미확인"


def test_no_stored_value_keeps_the_old_card() -> None:
    assert value_comparison(_issue(IssueSource.M2, {})) is None
    assert value_comparison(_issue(IssueSource.M1, {"missing": "깨진 값"})) is None
    odd = value_comparison(_issue(IssueSource.M2, {"unmatched": [{"kind": "UNKNOWN", "raw": "x"}]}))
    assert odd is not None and odd.kind == "" and odd.target_text == "해당 값 미확인"


def test_the_card_text_for_screen_readers_carries_the_value() -> None:
    text = card_text(_issue(IssueSource.M2, {"unmatched": [{"type": "ONLY", **_money("5,000원")}]}))
    assert "금액 5,000원" in text


def _luminance(hex_color: str) -> float:
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_timeline_bars_stand_out_from_the_lane_with_room_to_spare() -> None:
    # 그래픽 요소의 기준은 3:1이다. 딱 맞추지 않고 여유를 둔다
    for track in (TrackId.SPEECH, TrackId.SCREEN, TrackId.SUBTITLE, TrackId.GAP):
        assert _contrast(FILLS[track], LANE_BG) >= 3.5, track
        assert _contrast(FILLS[track], theme.COLORS["surface"]) >= 3.5, track
    assert _contrast(_INK, LANE_BG) >= 7  # 옅은 후보 채움의 범위는 외곽선이 알린다


def test_the_value_shown_is_the_one_that_made_the_candidate_kind() -> None:
    # 누락 후보인데 앞의 항목이 다른 시점에 언급된 값이면, 그 값을 대표로 보이면 안 된다
    issue = _issue(IssueSource.M2, {"unmatched": [
        {"type": "ELSEWHERE", **_money("5,000원"), "gap_s": 40.0},
        {"type": "ONLY", "kind": "PHONE", "raw": "02-123-4567"},
    ]})
    values = value_comparison(issue)
    assert values is not None
    assert (values.value, values.kind, values.more) == ("02-123-4567", "전화번호", 1)
    assert values.target_text == "해당 전화번호 미확인"


def test_broken_evidence_shows_nothing_odd() -> None:
    empty = {"unmatched": [{"kind": "MONEY", "raw": None}]}
    assert value_comparison(_issue(IssueSource.M2, empty)) is None
    empty = {"unmatched": [{"kind": "MONEY", "raw": " "}]}
    assert value_comparison(_issue(IssueSource.M2, empty)) is None
    for gap in (float("nan"), True, None):
        later = value_comparison(_issue(IssueSource.M2, {"unmatched": [
            {"type": "ELSEWHERE", **_money("5,000원"), "gap_s": gap},
        ]}))
        assert later is not None and later.target_text == "다른 시점에서 확인"
    broken = _issue(IssueSource.M2, {})
    broken.evidence = ["옛 형식"]  # type: ignore[assignment]
    assert value_comparison(broken) is None
    pair = {"speech": _money("5,000원"), "subtitle": {}}
    m1 = value_comparison(_issue(IssueSource.M1, {"mismatched": [pair]}))
    assert m1 is not None and m1.target_text == "다른 값"
