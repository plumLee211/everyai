"""tests/eval의 분석 도구 가운데 모델 없이 확인할 수 있는 계산(입력은 만든 문장이다)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest

from barrierfree.config import AnalysisConfig
from barrierfree.engines.ocr import OcrBox
from barrierfree.models import ScreenText, SpeechSegment, SubtitleCue
from tests.eval import m1_causes, m1_eval, ocr_dump, omission, stt_checks

CFG = AnalysisConfig()


def _speech(start: float, end: float, text: str) -> SpeechSegment:
    return SpeechSegment(start, end, text, -0.2, 0.0)


# ---------- M1: 서로 다른 실수와 놓친 원인 ----------

PLAIN = [
    SubtitleCue(0.0, 3.0, "도서관에서는 책을 빌려 드립니다"),
    SubtitleCue(3.0, 6.0, "체육관에서는 운동 기구를 씁니다"),
]
ONE_VALUE = [
    SubtitleCue(0.0, 3.0, "접수는 3월 2일에 시작합니다"),
    SubtitleCue(3.0, 6.0, "진행은 천천히 하겠습니다"),
]
SHARED_VALUE = [
    SubtitleCue(0.0, 3.0, "접수는 3월 2일에 시작합니다"),
    SubtitleCue(3.0, 6.0, "강좌도 3월 2일에 문을 엽니다"),
]


def test_unique_outcomes_count_each_distinct_mistake_once() -> None:
    result = m1_causes.unique_outcomes({"가": PLAIN}, CFG, seeds=range(5))
    swap = result["swap"]
    assert swap["unique"] == 2  # 5번 뽑아도 맞바뀐 자막은 두 개다
    assert swap["miss"] + swap["error"] + swap["review"] == swap["unique"]
    assert swap["conflicting"] == 0


@pytest.mark.parametrize(
    ("cues", "counts"),
    [
        (PLAIN, {"no_entity_coverage_pass": 2}),
        (ONE_VALUE, {"masked_by_neighbor_value": 1, "no_entity_coverage_pass": 1}),
        (SHARED_VALUE, {"difference_not_compared": 2}),
    ],
)
def test_missed_swaps_are_classified_by_cause(
    cues: list[SubtitleCue], counts: dict[str, int]
) -> None:
    result = m1_causes.miss_causes({"가": cues}, CFG, seeds=range(1))
    assert result["swap"]["counts"] == counts


def test_missed_number_outside_the_extraction_rules_is_classified() -> None:
    cues = [SubtitleCue(0.0, 3.0, "3월 2일부터 정책 7가지를 새로 안내해 드립니다")]
    result = m1_causes.miss_causes({"가": cues}, CFG, seeds=range(20))
    assert "difference_not_compared" in result["value"]["counts"]


def test_cause_counts_agree_with_the_missed_mistakes_of_m1_eval() -> None:
    cues = PLAIN + [SubtitleCue(20.0, 23.0, "안내 전화는 114로 해 주세요")]
    evaluated = m1_eval.evaluate_video(m1_eval.oracle_speech(cues), cues, CFG, seeds=range(20))
    causes = m1_causes.miss_causes({"가": cues}, CFG, seeds=range(20))
    for mutation in ("value", "swap"):
        assert sum(causes[mutation]["counts"].values()) == len(
            evaluated.by_mutation[mutation].missed
        )


# ---------- STT: 정답과 받아쓰기의 시간 대조 ----------


def test_reference_overlap_counts_matching_times_and_texts() -> None:
    cues = [SubtitleCue(0.0, 2.0, "첫 문장"), SubtitleCue(2.0, 4.0, "둘째 문장")]
    segments = [_speech(0.04, 2.0, "첫 문장"), _speech(2.3, 4.0, "둘째 문장")]
    assert stt_checks.reference_overlap(cues, segments) == (1, 1)


def test_transcript_summary_distinguishes_different_outputs() -> None:
    cues = [SubtitleCue(0.0, 2.0, "접수는 2일입니다")]
    same = stt_checks.summarize_run(cues, [_speech(0, 2, "접수는 2일입니다")])
    other = stt_checks.summarize_run(cues, [_speech(0, 2, "접수는 9일입니다")])
    assert same["cer"] == 0.0 and same["numbers"] == "1/1"
    assert same["digest"] != other["digest"]


# ---------- 받아쓰기 누락 신호 ----------


def test_uncovered_speech_reports_long_gaps_only() -> None:
    speech = [(0.0, 30.0)]
    used = [(0.0, 5.0), (6.0, 8.0), (20.0, 29.0)]
    assert omission.uncovered(speech, used, 3.0) == [(8.0, 20.0)]
    assert omission.uncovered(speech, used, 0.9) == [(5.0, 6.0), (8.0, 20.0), (29.0, 30.0)]


def test_sparse_segment_is_a_long_stretch_with_few_characters() -> None:
    speech = [(0.0, 40.0)]
    segments = [_speech(0, 20, "짧은 문장"), _speech(20, 24, "이 구간은 글자가 충분히 많습니다")]
    assert omission.sparse_segments(speech, segments, 2.0) == [(0.0, 20.0)]


def test_flags_are_matched_to_known_omissions_by_overlap() -> None:
    flags = [(8.0, 20.0), (50.0, 53.0)]
    caught, extra = omission.match_flags(flags, [(10.0, 18.0), (30.0, 35.0)])
    assert caught == [(10.0, 18.0)]
    assert extra == [(50.0, 53.0)]


def test_omission_file_is_optional_but_a_broken_one_is_an_error(tmp_path: Path) -> None:
    assert omission.load_known(tmp_path / "없음.json") == {}
    broken = tmp_path / "broken.json"
    broken.write_text('{"가": {"intervals": [[5, 1]]}}', encoding="utf-8")
    with pytest.raises(ValueError):
        omission.load_known(broken)


# ---------- OCR 원시 관측 ----------


class _Engine:
    engine_name = "fake-ocr"
    model_name = "default"

    def read(self, frame: np.ndarray) -> list[OcrBox]:
        text = "문의 02-1234-5678" if frame[0, 0, 0] else "안내 문구"
        return [OcrBox(text, 0.9, (0.1, 0.1, 0.4, 0.1))]


def _frames() -> Iterator[tuple[float, np.ndarray]]:
    for t, value in enumerate((0, 0, 200, 200)):
        yield float(t), np.full((36, 64, 3), value, np.uint8)


def test_captured_observations_can_be_merged_again_without_ocr(tmp_path: Path) -> None:
    record = ocr_dump.capture_pass(_frames(), _Engine(), CFG)
    assert record["frames"] == 4
    assert record["engine_calls_at"] == [0.0, 2.0]  # 생략한 프레임도 구분해 남긴다
    path = tmp_path / "관측.json"
    ocr_dump.save_record(path, record)

    loaded, observations = ocr_dump.load_record(path)
    merged = ocr_dump.merge_record(loaded, observations, CFG, fps=1.0, bottom_ratio=None)
    assert [t.text for t in merged.texts] == ["안내 문구", "문의 02-1234-5678"]


def test_the_no_skip_baseline_is_stored_apart_from_the_app_like_capture(tmp_path: Path) -> None:
    app = ocr_dump._record_path(tmp_path, "가", "full")
    baseline = ocr_dump._record_path(tmp_path, "가", "full", no_skip=True)
    assert app != baseline and baseline.parent.name == "ocr_raw_noskip"


def test_existing_capture_is_not_overwritten(tmp_path: Path) -> None:
    path = tmp_path / "관측.json"
    ocr_dump.save_record(path, ocr_dump.capture_pass(_frames(), _Engine(), CFG))
    with pytest.raises(FileExistsError):
        ocr_dump.save_record(path, ocr_dump.capture_pass(_frames(), _Engine(), CFG))


def test_bottom_strip_positions_are_restored_to_the_full_frame(tmp_path: Path) -> None:
    record = ocr_dump.capture_pass(_frames(), _Engine(), CFG)
    path = tmp_path / "strip.json"
    ocr_dump.save_record(path, record)
    loaded, observations = ocr_dump.load_record(path)
    merged = ocr_dump.merge_record(loaded, observations, CFG, fps=2.0, bottom_ratio=0.25)
    box = merged.texts[0].box
    assert box is not None and box[1] == pytest.approx(0.775)  # 0.75 + 0.1 * 0.25


def test_unmatched_counts_look_both_ways() -> None:
    texts = [
        ScreenText("접수는 시청에서", 0.0, 3.0, 0.9, None),
        ScreenText("주차 불가 안내", 0.0, 3.0, 0.9, None),
    ]
    speech = [_speech(0, 3, "접수는 시청에서"), _speech(30, 33, "문의는 전화로 해 주세요")]
    counts = ocr_dump.unmatched_counts(texts, speech, CFG)
    assert counts["screen_to_speech"] == {"total": 2, "below_0.5": 1, "below_0.8": 1}
    assert counts["speech_to_screen"] == {"total": 2, "below_0.5": 1, "below_0.8": 1}


@pytest.mark.parametrize(
    "entry",
    [
        '{"intervals": [[1, 5]], "phrases": "확인 문구"}',
        '{"intervals": [[1, 5]], "phrases": [3]}',
        '{"intervals": [5]}',
        '{"intervals": [["1", "5"]]}',
    ],
)
def test_wrong_types_in_the_omission_file_are_rejected(tmp_path: Path, entry: str) -> None:
    path = tmp_path / "omissions.json"
    path.write_text('{"가": ' + entry + "}", encoding="utf-8")
    with pytest.raises(ValueError):
        omission.load_known(path)


def test_observations_of_a_different_video_file_are_rejected(tmp_path: Path) -> None:
    video = tmp_path / "가.mp4"
    video.write_bytes(b"first")
    record = {"meta": {"video_sha256": ocr_dump.hash_file(video)}}
    ocr_dump.check_same_video(record, video)
    video.write_bytes(b"second")
    with pytest.raises(ValueError):
        ocr_dump.check_same_video(record, video)


def test_cause_analysis_cannot_be_pointed_at_the_holdout_videos() -> None:
    with pytest.raises(SystemExit):
        m1_causes.main(["--set", "holdout"])
