"""tests/eval의 측정 도구: 받아쓰기 정확도(stt_eval)와 자막 비교 성능(m1_eval)."""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path

import pytest

from barrierfree.config import AnalysisConfig
from barrierfree.media.subtitles import write_srt
from barrierfree.models import IssueKind, SpeechSegment, SubtitleCue, Verdict
from tests.eval import dataset, m1_eval, stt_eval

HOLDOUT = ("검증용_갑", "검증용_을")
CUES = [
    SubtitleCue(0.0, 3.0, "안녕하세요 복지 서비스를 안내해 드리겠습니다"),
    SubtitleCue(20.0, 23.0, "신청 마감은 3월 15일입니다"),
    SubtitleCue(40.0, 43.0, "서류는 가까운 주민센터에서 받으실 수 있어요"),
    SubtitleCue(60.0, 63.0, "궁금한 점은 담당 부서로 문의해 주세요"),
]


def _video_set(
    root: Path, names: list[str], *, srt_for: list[str], holdout: tuple[str, ...] = HOLDOUT
) -> None:
    listing = root / "eval" / "videos.json"
    listing.parent.mkdir(exist_ok=True)
    listing.write_text(json.dumps({"holdout": list(holdout)}), encoding="utf-8")
    for name in names:
        (root / f"{name}.mp4").write_bytes(b"x")
    for name in srt_for:
        write_srt(CUES, root / f"{name}.srt")


# ---------- 평가 자료 고르기 ----------


def test_holdout_videos_are_excluded_unless_asked_for(tmp_path: Path) -> None:
    names = ["가", *HOLDOUT]
    _video_set(tmp_path, names, srt_for=names)
    assert [i.name for i in dataset.load(tmp_path, "dev")[0]] == ["가"]
    assert [i.name for i in dataset.load(tmp_path, "holdout")[0]] == names[1:]
    assert len(dataset.load(tmp_path, "all")[0]) == 3


def test_holdout_names_match_even_when_the_filesystem_decomposes_hangul(tmp_path: Path) -> None:
    name = unicodedata.normalize("NFD", HOLDOUT[0])
    _video_set(tmp_path, [name], srt_for=[name], holdout=(HOLDOUT[0],))
    assert dataset.load(tmp_path, "dev")[0] == []


@pytest.mark.parametrize("split", ["dev", "holdout"])
@pytest.mark.parametrize(
    "content", [None, '{"holdout": []}', '{"ocr_default": ["가"]}', '{"holdout": "가"}', "[]"]
)
def test_without_a_holdout_list_no_video_is_picked(
    tmp_path: Path, split: str, content: str | None
) -> None:
    """목록 없이 고르면 검증용 영상이 개발용에 섞인다."""
    _video_set(tmp_path, ["가"], srt_for=["가"], holdout=("가",))
    listing = tmp_path / "eval" / "videos.json"
    if content is None:
        listing.unlink()
    else:
        listing.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError):
        dataset.load(tmp_path, split)
    assert [i.name for i in dataset.load(tmp_path, "all")[0]] == ["가"]


@pytest.mark.parametrize("split", ["dev", "holdout"])
@pytest.mark.parametrize(
    "wrong", ["검증용_오타", f"{HOLDOUT[1]} ", f"{HOLDOUT[1]}.mp4"], ids=["오타", "공백", "확장자"]
)
def test_a_holdout_name_that_matches_no_video_stops_the_run(
    tmp_path: Path, split: str, wrong: str
) -> None:
    """이름이 하나라도 틀리면 그 검증용 영상이 개발용으로 분류된다."""
    names = ["가", *HOLDOUT]
    _video_set(tmp_path, names, srt_for=names, holdout=(HOLDOUT[0], wrong))
    with pytest.raises(ValueError):
        dataset.load(tmp_path, split)


def test_videos_without_a_usable_subtitle_are_reported_not_silently_dropped(
    tmp_path: Path,
) -> None:
    _video_set(tmp_path, ["가", "나", "다", HOLDOUT[0]], srt_for=["가"], holdout=(HOLDOUT[0],))
    (tmp_path / "나.srt").write_bytes(b"")
    items, skipped = dataset.load(tmp_path, "dev")
    assert [i.name for i in items] == ["가"]
    assert sorted(name for name, _reason in skipped) == ["나", "다"]


# ---------- 받아쓰기 지표 ----------


@pytest.mark.parametrize(
    ("a", "b", "distance"),
    [("", "", 0), ("abc", "abc", 0), ("abc", "", 3), ("", "ab", 2), ("kitten", "sitting", 3)],
)
def test_edit_distance(a: str, b: str, distance: int) -> None:
    assert stt_eval.edit_distance(a, b) == distance


def test_cer_ignores_spacing_punctuation_and_segmentation() -> None:
    score = stt_eval.score_text(["신청 마감은,", "3월 15일입니다."], ["신청마감은 3월15일 입니다"])
    assert score.char_errors == 0 and score.chars > 0 and score.cer == 0


def test_cer_counts_a_misheard_syllable() -> None:
    score = stt_eval.score_text(["나비가 날아가지 않는다면"], ["너부가 날아가지 않는다면"])
    assert score.char_errors == 2
    assert score.cer == pytest.approx(2 / score.chars)


def test_number_recall_counts_each_reference_number_once() -> None:
    score = stt_eval.score_text(["3월 15일, 15명"], ["3월 15일 그리고 50명"])
    assert (score.numbers_found, score.numbers) == (2, 3)


def test_adjacent_numbers_are_not_glued_together_by_removing_spaces() -> None:
    score = stt_eval.score_text(["2024 3 명"], ["2024 3 명"])
    assert (score.numbers_found, score.numbers) == (2, 2)


def test_scores_add_up_by_counts_not_by_averaging_rates() -> None:
    total = stt_eval.add_scores(
        [stt_eval.TextScore(1, 10, 1, 1), stt_eval.TextScore(9, 90, 0, 3)]
    )
    assert total == stt_eval.TextScore(10, 100, 1, 4)
    assert total.cer == pytest.approx(0.1) and total.number_recall == pytest.approx(0.25)


def test_a_saved_transcript_is_reused_without_loading_the_model(tmp_path: Path) -> None:
    calls: list[str] = []

    def transcribe(video: Path) -> tuple[list[SpeechSegment], float]:
        calls.append(video.name)
        return [SpeechSegment(0.0, 1.0, "안녕하세요", -0.2, 0.0)], 2.5

    video = tmp_path / "가.mp4"
    video.write_bytes(b"x")
    first = stt_eval.cached_transcript(tmp_path / "out", "small", video, transcribe)
    second = stt_eval.cached_transcript(tmp_path / "out", "small", video, transcribe)
    assert first == second and calls == ["가.mp4"]
    assert second.elapsed_s == 2.5 and second.segments[0].text == "안녕하세요"


# ---------- 자막 비교(M1) 측정 ----------


def speech(cues: list[SubtitleCue]) -> list[SpeechSegment]:
    return m1_eval.oracle_speech(cues)


def test_correct_subtitles_with_perfect_transcript_raise_no_false_alarm() -> None:
    result = m1_eval.evaluate_video(speech(CUES), CUES, AnalysisConfig(), seeds=range(3))
    assert result.false_alarms == []


def test_a_changed_number_is_detected_and_counted_per_mistake_type() -> None:
    result = m1_eval.evaluate_video(speech(CUES), CUES, AnalysisConfig(), seeds=range(3))
    value = result.by_mutation["value"]
    assert value.mistakes == 3 and value.found_error == 3
    assert value.found_any == 3 and value.missed == []


def test_an_alarm_that_exists_without_the_mistake_is_not_credited() -> None:
    """맞는 자막에서도 뜨던 지적이 실수 위치와 겹친다고 '탐지'로 세면 탐지율이 부풀려진다."""
    wrong = [SpeechSegment(20.0, 23.0, "신청 마감은 3월 20일입니다", 0.0, 0.0)]
    result = m1_eval.evaluate_video(wrong, [CUES[1]], AnalysisConfig(), seeds=range(2))
    assert [a.kind for a in result.false_alarms] == [IssueKind.VALUE_MISMATCH.value]
    dropped = result.by_mutation["drop"]
    assert dropped.mistakes == 2 and dropped.found_error == 2  # 종류가 달라진 새 지적은 인정
    unchanged = m1_eval.new_detections(result.clean_issues, result.clean_issues)
    assert unchanged == []


def test_a_mistake_flagged_only_as_undetermined_is_counted_apart_from_a_clean_miss() -> None:
    unsure = [SpeechSegment(20.0, 23.0, "신청 마감은 3월 15일입니다", -3.0, 0.0)]  # 인식 불확실
    result = m1_eval.evaluate_video(unsure, [CUES[1]], AnalysisConfig(), seeds=range(2))
    value = result.by_mutation["value"]
    assert (value.found_error, value.found_any, value.found_undetermined) == (0, 0, 2)


def test_mutation_types_that_cannot_be_applied_are_reported_as_zero_mistakes() -> None:
    cues = [SubtitleCue(0.0, 3.0, "숫자가 하나도 없는 문장입니다")]
    result = m1_eval.evaluate_video(speech(cues), cues, AnalysisConfig(), seeds=range(2))
    assert result.by_mutation["value"].mistakes == 0
    assert result.by_mutation["swap"].mistakes == 0
    assert result.by_mutation["drop"].mistakes == 2


def test_summary_adds_counts_across_videos_and_reports_false_alarms_per_minute() -> None:
    config = AnalysisConfig()
    one = m1_eval.evaluate_video(speech(CUES), CUES, config, seeds=range(2))
    wrong = [SpeechSegment(20.0, 23.0, "신청 마감은 3월 20일입니다", 0.0, 0.0)]
    two = m1_eval.evaluate_video(wrong, [CUES[1]], config, seeds=range(2))
    summary = m1_eval.summarize([(one, 90.0), (two, 30.0)])
    assert summary["minutes"] == pytest.approx(2.0)
    assert summary["false_alarms"] == {f"{Verdict.ERROR.value}/VALUE_MISMATCH": 1}
    assert summary["false_alarms_per_minute"] == pytest.approx(0.5)
    drop = summary["by_mutation"]["drop"]
    assert drop["mistakes"] == 6 and 0 <= drop["recall_error"] <= drop["recall_any"] <= 1
    json.dumps(summary, ensure_ascii=False)  # 결과 파일로 저장할 수 있어야 한다
