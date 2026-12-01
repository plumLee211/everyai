"""수정 방향 제안: 만드는 규칙, 고친 문구의 저장, 검수 화면과 CSV."""

from __future__ import annotations

import csv
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from PyQt6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from barrierfree.analysis.compare_rows import CompareData
from barrierfree.analysis.screen_check import check_screen
from barrierfree.analysis.subtitle_check import check_subtitles
from barrierfree.analysis.suggestions import (
    NARRATION_PREFIX,
    SuggestionKind,
    direction_label,
    suggest,
    unrecognized_seconds,
)
from barrierfree.config import AnalysisConfig
from barrierfree.media.subtitles import load_subtitle_file
from barrierfree.models import (
    Issue,
    IssueKind,
    IssueSource,
    ReviewStatus,
    ScreenText,
    SpeechSegment,
    SubtitleCue,
    SubtitleSource,
    Verdict,
)
from barrierfree.review_state import ExportError, ReviewState, SaveError
from barrierfree.storage.compare_data import save_compare_data
from barrierfree.storage.repository import Repository
from barrierfree.storage.suggestion_store import (
    MAX_TEXT_CHARS,
    SuggestionFileError,
    load_edits,
    save_edit,
    suggestions_path,
)
from barrierfree.ui.review_page import ReviewPage, uncertainty_text
from tests.fakes import FakeDialogs, FakePlayer, make_state

CFG = AnalysisConfig()


def _speech(
    text: str, start: float = 0.0, end: float = 4.0, logprob: float = -0.2
) -> SpeechSegment:
    return SpeechSegment(start, end, text, logprob, 0.0)


def _m1(spoken: str, shown: str | None, logprob: float = -0.2) -> Issue:
    cues = [] if shown is None else [SubtitleCue(0.0, 4.0, shown)]
    [issue] = check_subtitles([_speech(spoken, logprob=logprob)], cues, CFG)
    return issue


def _screen(text: str, speech: list[SpeechSegment], start: float = 30.0) -> Issue:
    shown = ScreenText(text, start, start + 10.0, 0.9, (0.1, 0.1, 0.5, 0.05))
    [issue] = check_screen([shown], [], speech, [], 120.0, CFG)
    return issue


# ---------- 규칙: 실제 점검이 만든 지적으로 확인한다 ----------


def test_speech_without_a_subtitle_suggests_adding_the_transcript() -> None:
    result = suggest(_m1("신청은 가까운 주민센터에서 합니다", None), SubtitleSource.FILE)
    assert result.kind is SuggestionKind.ADD_SUBTITLE
    assert result.candidate == "신청은 가까운 주민센터에서 합니다"
    assert "정답이 아닙니다" in result.caution


def test_a_value_missing_from_the_subtitle_shows_both_and_the_missing_value() -> None:
    issue = _m1("신청은 3월 5일까지 해 주세요", "신청해 주세요")
    result = suggest(issue, SubtitleSource.OCR)
    assert issue.kind is IssueKind.VALUE_MISSING
    assert result.kind is SuggestionKind.FIX_SUBTITLE and result.candidate == issue.speech_text
    text = "\n".join(result.evidence)
    assert "'3월 5일'" in text
    assert "신청해 주세요" not in text  # 원문은 비교 자료에 한 번만 보인다
    assert "OCR" in result.caution


def test_different_values_get_no_candidate_and_show_both_sides() -> None:
    result = suggest(_m1("신청은 3월 5일까지입니다", "신청 마감 3월 6일"), SubtitleSource.FILE)
    assert result.kind is SuggestionKind.CHECK_VALUES and result.candidate is None
    assert any("3월 5일" in line and "3월 6일" in line for line in result.evidence)
    assert "어느 쪽이 맞는지" in result.guidance


def test_a_different_value_on_screen_gets_no_candidate() -> None:
    issue = _screen("문의 02-123-4567", [_speech("문의는 02-123-9999로 해 주세요", 30.0, 35.0)])
    assert issue.kind is IssueKind.SCREEN_VALUE_MISMATCH
    result = suggest(issue, SubtitleSource.FILE)
    assert result.kind is SuggestionKind.CHECK_VALUES and result.candidate is None
    assert any("4567" in line and "9999" in line for line in result.evidence)


def test_uncertain_recognition_gets_no_candidate() -> None:
    issue = _m1("신청은 3월 5일까지 해 주세요", None, logprob=-3.0)
    assert issue.verdict is Verdict.UNDETERMINED
    result = suggest(issue, SubtitleSource.FILE)
    assert result.kind is SuggestionKind.CHECK_SOURCE and result.candidate is None


def test_screen_only_information_suggests_narration_with_measured_time() -> None:
    speech = [_speech("안내를 시작합니다", 30.0, 34.0)]
    result = suggest(_screen("문의 02-123-4567", speech), SubtitleSource.FILE, speech)
    assert result.kind is SuggestionKind.ADD_NARRATION
    assert result.candidate == NARRATION_PREFIX + "문의 02-123-4567"
    timing = result.evidence[-1]
    assert "10초" in timing and "6초" in timing and "말이 없었다는 뜻은 아닙니다" in timing


def test_without_a_transcript_the_silent_time_is_not_claimed() -> None:
    speech = [_speech("안내를 시작합니다", 30.0, 34.0)]
    for heard in (None, []):
        result = suggest(_screen("문의 02-123-4567", speech), SubtitleSource.FILE, heard)
        assert "받아쓴 말이 없는 시간" not in result.evidence[-1]


def test_screen_text_with_no_speech_at_all_gets_no_narration() -> None:
    issue = _screen("문의 02-123-4567", [])
    assert issue.kind is IssueKind.NO_SPEECH_TO_COMPARE
    assert suggest(issue, SubtitleSource.FILE, []).candidate is None


def test_a_value_spoken_at_another_time_says_so_first() -> None:
    issue = _screen("문의 02-123-4567", [_speech("문의는 02-123-4567입니다", 100.0, 105.0)])
    assert issue.kind is IssueKind.MENTIONED_ELSEWHERE
    result = suggest(issue, SubtitleSource.FILE)
    assert result.guidance.startswith("같은 값을 다른 시점에서는 말했습니다")


@pytest.mark.parametrize(
    ("kind", "source"),
    [
        (IssueKind.EXPRESSION_DIFFERENCE, IssueSource.M1),
        (IssueKind.SCREEN_DEPENDENT, IssueSource.M2_SCREEN_DEPENDENT),
    ],
)
def test_other_candidates_are_left_to_the_reviewer(kind: IssueKind, source: IssueSource) -> None:
    issue = Issue(source=source, kind=kind, verdict=Verdict.REVIEW_REQUIRED,
                  start_s=0, end_s=1, reason="r", speech_text="여기 보시면")
    result = suggest(issue, SubtitleSource.FILE)
    assert result.kind is SuggestionKind.JUDGE and result.candidate is None


def test_only_directions_the_engine_compares_have_names() -> None:
    labels = {
        direction_label(Issue(source=s, kind=IssueKind.SCREEN_DEPENDENT,
                              verdict=Verdict.REVIEW_REQUIRED, start_s=0, end_s=1, reason="r"))
        for s in IssueSource
    }
    assert labels == {"음성 → 자막", "화면 글자 → 음성", "화면 의존 표현"}


def test_unrecognized_time_counts_overlapping_speech_once() -> None:
    speech = [_speech("a", 2.0, 6.0), _speech("b", 4.0, 8.0), _speech("c", 20.0, 30.0)]
    assert unrecognized_seconds(0.0, 10.0, speech) == pytest.approx(4.0)


# ---------- 저장 ----------

def test_edits_are_saved_and_removed(tmp_path: Path) -> None:
    session = uuid4().hex
    assert load_edits(tmp_path, session) == {}
    save_edit(tmp_path, session, "a", "고친 문구")
    save_edit(tmp_path, session, "b", "")
    assert load_edits(tmp_path, session) == {"a": "고친 문구", "b": ""}
    save_edit(tmp_path, session, "a", None)
    assert load_edits(tmp_path, session) == {"b": ""}


def test_a_path_like_analysis_id_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="분석 id"):
        suggestions_path(tmp_path, "../밖")


# ---------- 검수 화면·CSV ----------


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[Repository]:
    r = Repository(tmp_path / "app.db")
    yield r
    r.close_all()


def _issues() -> list[Issue]:
    return [
        Issue(source=IssueSource.M1, kind=IssueKind.SUBTITLE_MISSING, verdict=Verdict.ERROR,
              start_s=10, end_s=14, reason="자막 없음", speech_text="접수는 월요일에 시작합니다"),
        Issue(source=IssueSource.M1, kind=IssueKind.VALUE_MISMATCH, verdict=Verdict.ERROR,
              start_s=20, end_s=24, reason="값 다름", speech_text="3월 5일",
              comparison_text="3월 6일"),
        Issue(source=IssueSource.M2, kind=IssueKind.SCREEN_ONLY_INFO,
              verdict=Verdict.REVIEW_REQUIRED, start_s=30, end_s=40, reason="화면에만",
              comparison_text="=HYPERLINK(\"x\")"),
    ]


class Env:
    def __init__(self, qtbot: QtBot, repo: Repository, data_dir: Path) -> None:
        self.repo, self.data = repo, data_dir
        self.session = make_state(repo, _issues()).session_id
        save_compare_data(
            data_dir, self.session,
            CompareData([_speech("접수는 월요일에 시작합니다", 10, 14)], [], [], []),
        )
        self.dialogs = FakeDialogs()
        self.page = ReviewPage(self.dialogs, FakePlayer)
        qtbot.addWidget(self.page)
        self.state = self.open()

    def open(self) -> ReviewState:
        state = ReviewState(self.repo, self.session, data_dir=self.data)
        self.page.load(state, None)
        return state

    @property
    def panel(self) -> Any:
        return self.page.suggestion_panel

    def edits(self) -> dict[str, str]:
        return load_edits(self.data, self.session)


@pytest.fixture
def env(qtbot: QtBot, repo: Repository, tmp_path: Path) -> Env:
    return Env(qtbot, repo, tmp_path / "data")


def test_the_review_page_still_fits_the_smallest_window(env: Env, qtbot: QtBot) -> None:
    """제안 상자가 상세 영역을 키워 최소 창(1000x680)보다 높아지면 작은 노트북에서 잘린다."""
    env.page.table_view.selectRow(2)
    env.page.resize(1000, 680)
    env.page.show()
    qtbot.wait(20)
    assert env.page.minimumSizeHint().height() <= 680


def test_the_panel_follows_the_selection(env: Env) -> None:
    assert env.panel.editor.isHidden() and env.panel.copy_button.isHidden()
    env.page.table_view.selectRow(0)
    assert "자막 추가" in env.panel.title_label.text()
    assert env.panel.editor.toPlainText() == "접수는 월요일에 시작합니다"
    env.page.table_view.selectRow(1)
    assert "서로 다른 값·조건" in env.panel.title_label.text()
    assert env.panel.editor.isHidden() and env.panel.copy_button.isHidden()


def test_showing_a_candidate_does_not_count_as_an_edit(env: Env) -> None:
    env.page.table_view.selectRow(0)
    env.page.table_view.selectRow(1)
    assert env.edits() == {}


def test_an_edit_is_kept_when_moving_on_and_after_reopening(env: Env) -> None:
    env.page.table_view.selectRow(0)
    env.panel.editor.setPlainText("접수는 월요일부터입니다")
    env.page.table_view.selectRow(1)  # 입력 직후에 다른 후보로 가도 남는다
    assert list(env.edits().values()) == ["접수는 월요일부터입니다"]
    env.open()
    env.page.table_view.selectRow(0)
    assert env.panel.editor.toPlainText() == "접수는 월요일부터입니다"
    env.panel.restore_button.click()
    assert env.edits() == {}
    assert env.panel.editor.toPlainText() == "접수는 월요일에 시작합니다"


def test_reviewing_does_not_lose_the_text_being_edited(env: Env) -> None:
    env.page.table_view.selectRow(0)
    env.panel.editor.setPlainText("고치는 중")
    env.page.confirm_button.click()
    assert env.panel.editor.toPlainText() == "고치는 중"
    assert list(env.edits().values()) == ["고치는 중"]


def test_leaving_the_page_saves_the_text(env: Env) -> None:
    env.page.table_view.selectRow(0)
    env.panel.editor.setPlainText("나가기 직전")
    env.page.pause_playback()
    assert list(env.edits().values()) == ["나가기 직전"]


def test_copy_puts_the_shown_text_on_the_clipboard(env: Env) -> None:
    env.page.table_view.selectRow(0)
    env.panel.editor.setPlainText("복사할 문구")
    env.panel.copy_button.click()
    assert QApplication.clipboard().text() == "복사할 문구"


def _export(env: Env, tmp_path: Path) -> list[dict[str, str]]:
    out = env.state.export_csv(tmp_path / "결과.csv")
    with out.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def test_the_csv_carries_direction_and_suggestion_after_the_old_columns(
    env: Env, tmp_path: Path
) -> None:
    env.page.table_view.selectRow(0)
    env.panel.editor.setPlainText("고친 자막")
    env.page.flush_edits()
    first, second, third = _export(env, tmp_path)
    assert list(first)[:11][-1] == "검수 상태"
    assert list(first)[11:] == ["점검 방향", "제안 종류", "제안 문구", "제안 수정 여부"]
    assert (first["점검 방향"], first["제안 문구"], first["제안 수정 여부"]) == (
        "음성 → 자막", "고친 자막", "사용자 수정",
    )
    assert (second["제안 종류"], second["제안 문구"], second["제안 수정 여부"]) == (
        "서로 다른 값·조건 확인", "", "",
    )
    assert third["점검 방향"] == "화면 글자 → 음성"
    assert third["제안 수정 여부"] == "자동 후보(미수정)"
    assert third["제안 문구"].startswith(NARRATION_PREFIX)


def test_a_dismissed_candidate_exports_no_automatic_suggestion(env: Env, tmp_path: Path) -> None:
    env.page.table_view.selectRow(0)
    env.page.dismiss_button.click()
    assert env.state.issues[0].review_status is ReviewStatus.DISMISSED
    first = _export(env, tmp_path)[0]
    assert (first["제안 종류"], first["제안 문구"]) == ("", "")


def test_text_that_looks_like_a_formula_is_escaped_in_the_csv(env: Env, tmp_path: Path) -> None:
    env.page.table_view.selectRow(0)
    env.panel.editor.setPlainText("=1+1")
    env.page.flush_edits()
    assert _export(env, tmp_path)[0]["제안 문구"] == "'=1+1"


def test_an_unreadable_edit_file_is_reported_and_never_overwritten(
    env: Env, tmp_path: Path
) -> None:
    path = suggestions_path(env.data, env.session)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("깨진 파일", encoding="utf-8")
    env.open()
    env.page.table_view.selectRow(0)
    assert "읽지 못했습니다" in env.panel.error_label.text()
    env.panel.editor.setPlainText("새 문구")
    env.page.flush_edits()
    assert path.read_text(encoding="utf-8") == "깨진 파일"
    with pytest.raises(ExportError):
        env.page._state.export_csv(tmp_path / "x.csv")  # noqa: SLF001
    with pytest.raises(SuggestionFileError):
        load_edits(env.data, env.session)


def test_a_failed_save_keeps_the_text_for_this_screen_and_the_export(
    repo: Repository, tmp_path: Path
) -> None:
    state = make_state(repo, _issues())  # 저장할 위치가 없다
    first = state.issues[0].id
    with pytest.raises(SaveError):
        state.save_suggestion_text(first, "남아야 하는 문구")
    assert state.suggestion_edit(first) == "남아야 하는 문구"
    out = state.export_csv(tmp_path / "y.csv")
    assert "남아야 하는 문구" in out.read_text(encoding="utf-8-sig")


# ---------- 리뷰에서 확인한 문제 ----------


@pytest.mark.parametrize("confidence", [0.0, 0.4, 0.49])
def test_what_the_detail_calls_uncertain_gets_no_candidate(confidence: float) -> None:
    """상세가 '인식이 불확실합니다'라고 하는 항목에 문구를 제안하면 서로 어긋난다."""
    issue = Issue(source=IssueSource.M1, kind=IssueKind.SUBTITLE_MISSING, verdict=Verdict.ERROR,
                  start_s=0, end_s=4, reason="r", speech_text="흐릿하게 들린 말",
                  confidence=confidence)
    assert uncertainty_text(issue)
    result = suggest(issue, SubtitleSource.FILE)
    assert result.candidate is None and result.kind is SuggestionKind.CHECK_SOURCE


def test_uncertain_values_are_still_shown_side_by_side() -> None:
    issue = _m1("신청은 3월 5일까지입니다", "신청 마감 3월 6일", logprob=-0.9)
    assert uncertainty_text(issue)
    result = suggest(issue, SubtitleSource.FILE)
    assert result.kind is SuggestionKind.CHECK_VALUES and result.candidate is None
    assert any("3월 6일" in line for line in result.evidence)


def test_narration_without_nearby_transcript_does_not_claim_silence() -> None:
    issue = _screen("문의 02-123-4567", [_speech("안내를 마칩니다", 100.0, 104.0)])
    assert issue.speech_text is None
    assert "말이 없었다는 뜻은 아닙니다" in "\n".join(suggest(issue, SubtitleSource.FILE).evidence)


def test_a_save_failure_stays_visible_when_the_candidate_is_shown_again(
    qtbot: QtBot, repo: Repository
) -> None:
    page = ReviewPage(FakeDialogs(), FakePlayer)
    qtbot.addWidget(page)
    page.load(make_state(repo, _issues()), None)  # 저장할 위치가 없어 저장이 실패한다
    page.table_view.selectRow(0)
    page.suggestion_panel.editor.setPlainText("저장되지 않는 문구")
    page.flush_edits()
    page.confirm_button.click()  # 같은 후보를 다시 그린다
    assert "저장" in page.suggestion_panel.error_label.text()
    page.table_view.selectRow(2)  # 실패한 입력이 다른 후보의 저장으로 넘어가지 않는다
    assert page.suggestion_panel.error_label.text() == ""
    page.table_view.selectRow(0)
    assert page.suggestion_panel.editor.toPlainText() == "저장되지 않는 문구"
    assert "저장" in page.suggestion_panel.error_label.text()


def test_a_very_long_edit_is_the_same_on_screen_and_after_reopening(env: Env) -> None:
    first = env.state.issues[0].id
    env.state.save_suggestion_text(first, "가" * (MAX_TEXT_CHARS + 10))
    assert env.state.suggestion_edit(first) == env.edits()[first]


def test_an_emptied_suggestion_is_exported_as_emptied(env: Env, tmp_path: Path) -> None:
    env.page.table_view.selectRow(0)
    env.panel.editor.setPlainText("")
    env.page.flush_edits()
    first = _export(env, tmp_path)[0]
    assert (first["제안 문구"], first["제안 수정 여부"]) == ("", "사용자가 비움")


def test_the_export_error_says_which_file_to_move(env: Env, tmp_path: Path) -> None:
    path = suggestions_path(env.data, env.session)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("깨진 파일", encoding="utf-8")
    state = env.open()
    with pytest.raises(ExportError, match=path.name):
        state.export_csv(tmp_path / "x.csv")


def test_evidence_does_not_repeat_the_materials_shown_above_it() -> None:
    speech = [_speech("안내를 시작합니다", 30.0, 34.0)]
    findings = [
        _m1("신청은 가까운 주민센터에서 합니다", None),
        _m1("신청은 3월 5일까지입니다", "신청 마감 3월 6일"),
        _screen("문의 02-123-4567", speech),
    ]
    for issue in findings:
        text = "\n".join(suggest(issue, SubtitleSource.FILE, speech).evidence)
        assert "음성 인식:" not in text and "화면 글자:" not in text and "자막:" not in text
        for original in (issue.speech_text, issue.comparison_text):
            assert not original or original not in text


def test_a_reversed_condition_gets_no_candidate_and_shows_both_words() -> None:
    issue = _m1("현장 접수가 가능합니다", "현장 접수가 불가합니다")
    assert issue.kind is IssueKind.CONDITION_MISMATCH
    result = suggest(issue, SubtitleSource.FILE)
    assert result.kind is SuggestionKind.CHECK_VALUES and result.candidate is None
    assert any("가능" in line and "불가" in line for line in result.evidence)
    assert "어느 쪽이 맞는지" in result.guidance


def test_a_missing_value_with_a_reversal_offers_no_subtitle_text() -> None:
    """받아쓴 문장을 후보로 내면 반대인 두 말 중 음성이 맞다고 앱이 정한 것이 된다."""
    issue = _m1("5일부터 참가비 3만원을 받습니다", "5일까지 참가비를 받습니다")
    assert issue.kind is IssueKind.VALUE_MISSING and issue.evidence["condition"]
    result = suggest(issue, SubtitleSource.FILE)
    assert result.candidate is None and result.kind is SuggestionKind.CHECK_VALUES
    text = "\n".join(result.evidence)
    assert "부터" in text and "3만원" in text


# ---------- 읽지 못한 자막 블록이 있는 분석 (ACC-11) ----------

_PARTIAL_WORDS = ("자막 파일의 일부를 읽지 못한", "원본 자막 파일을 먼저 확인")


def _has_partial_notice(guidance: str) -> bool:
    return all(words in guidance for words in _PARTIAL_WORDS)


def _broken_srt_findings(tmp_path: Path) -> tuple[list[Issue], list[SpeechSegment], int]:
    """둘째 블록의 시각 표기가 틀린 SRT. 파일에는 있는 자막이 점검에서 빠진다."""
    path = tmp_path / "broken.srt"
    path.write_text(
        "1\n00:00:01,000 --> 00:00:04,000\n첫 번째 안내 문장입니다\n\n"
        "2\n00:00:20,000 -> 00:00:24,000\n신청은 주민센터에서 받습니다\n",
        encoding="utf-8",
    )
    loaded = load_subtitle_file(path)
    speech = [
        _speech("첫 번째 안내 문장입니다", 1.0, 4.0),
        _speech("신청은 주민센터에서 받습니다", 20.0, 24.0),
    ]
    return check_subtitles(speech, loaded.cues, CFG), speech, loaded.skipped_blocks


def test_a_suggestion_to_add_a_subtitle_warns_when_blocks_were_not_read(tmp_path: Path) -> None:
    [issue], speech, skipped = _broken_srt_findings(tmp_path)
    assert skipped == 1 and issue.kind is IssueKind.SUBTITLE_MISSING

    plain = suggest(issue, SubtitleSource.FILE, speech)
    warned = suggest(issue, SubtitleSource.FILE, speech, subtitle_partial=True)

    assert _has_partial_notice(warned.guidance)
    assert warned.guidance.endswith(plain.guidance)  # 원래 안내는 남는다
    # 제안의 종류, 근거, 문구 후보, 주의는 바뀌지 않는다
    assert (warned.kind, warned.evidence, warned.candidate, warned.caution) == (
        plain.kind, plain.evidence, plain.candidate, plain.caution
    )
    # 어느 구간을 읽지 못했는지는 알 수 없으므로 시각을 말하지 않는다
    notice = warned.guidance.removesuffix(plain.guidance)
    assert not any(ch.isdigit() for ch in notice)
    assert not _has_partial_notice(plain.guidance)


def test_a_suggestion_to_fix_a_subtitle_warns_when_blocks_were_not_read() -> None:
    issue = _m1("접수는 3월 5일까지입니다", "접수 안내입니다")
    warned = suggest(issue, SubtitleSource.FILE, subtitle_partial=True)
    assert warned.kind is SuggestionKind.FIX_SUBTITLE and warned.candidate is not None
    assert _has_partial_notice(warned.guidance)


@pytest.mark.parametrize(
    "issue",
    [
        _m1("접수는 3월 5일까지입니다", "접수는 3월 6일까지입니다"),  # 다른 값
        _m1("신청은 가까운 주민센터에서 합니다", None, logprob=-2.0),  # 불확실
        _screen("문의 02-123-4567", [_speech("안내 말씀 드립니다", 30, 34)]),  # 음성 안내
    ],
    ids=["values", "uncertain", "narration"],
)
def test_other_suggestions_do_not_mention_unread_blocks(issue: Issue) -> None:
    assert suggest(issue, SubtitleSource.FILE, subtitle_partial=True) == suggest(
        issue, SubtitleSource.FILE
    )


@pytest.mark.parametrize("partial", [True, False])
def test_the_review_warns_only_for_an_analysis_with_unread_blocks(
    repo: Repository, tmp_path: Path, partial: bool
) -> None:
    session = make_state(repo, _issues()).session_id
    if partial:
        repo.connection().execute(
            "INSERT INTO analysis_note (session_id, code, source, message, created_at)"
            " VALUES (?, 'SUBTITLE_PARTIAL', 'SUBTITLE', '1개 구간을 읽지 못했습니다.',"
            " datetime('now'))",
            (session,),
        )
        repo.connection().commit()
    state = ReviewState(repo, session, data_dir=tmp_path / "data")
    missing = state.issues[0]

    assert _has_partial_notice(state.suggestion(missing.id).guidance) is partial
    # 후보의 유형, 판정, 검수 상태는 그대로다
    assert (missing.kind, missing.verdict, missing.review_status) == (
        IssueKind.SUBTITLE_MISSING, Verdict.ERROR, ReviewStatus.UNREVIEWED
    )
