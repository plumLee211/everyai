"""타임라인: 트랙 계산, 상태 설명, 누르기와 검수 화면 연동."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PyQt6.QtCore import QPointF
from pytestqt.qtbot import QtBot

from barrierfree.analysis.compare_rows import CompareData
from barrierfree.analysis.timeline_tracks import (
    NO_AUDIO,
    NO_CANDIDATES,
    NO_RESULT,
    NO_SUBTITLE_FILE,
    NO_VIEW_DATA,
    Track,
    TrackId,
    build_tracks,
)
from barrierfree.models import (
    AnalysisNote,
    Issue,
    IssueKind,
    IssueSource,
    NoteCode,
    NoteSource,
    ReviewStatus,
    ScreenText,
    SpeechSegment,
    SubtitleCue,
    SubtitleSource,
    Verdict,
)
from barrierfree.storage.repository import Repository
from barrierfree.ui.review_page import ReviewPage
from barrierfree.ui.timeline import CAPTION, AnalysisTimeline
from tests.fakes import FakeDialogs, FakePlayer, make_state

DATA = CompareData(
    speech=[SpeechSegment(10.0, 20.0, "신청은 3월 5일까지", -0.2, 0.0)],
    screen=[ScreenText("문의 02-123-4567", 30.0, 40.0, 0.9, None)],
    uncertain=[ScreenText("흐린 글자", 50.0, 55.0, 0.2, None)],
    cues=[SubtitleCue(10.0, 20.0, "신청 3월 6일까지")],
)


def _issue(start: float, end: float, verdict: Verdict = Verdict.ERROR) -> Issue:
    return Issue(
        source=IssueSource.M1, kind=IssueKind.VALUE_MISMATCH, verdict=verdict,
        start_s=start, end_s=end, reason="날짜가 다릅니다.",
    )


def _by_id(tracks: list[Track]) -> dict[TrackId, Track]:
    return {t.id: t for t in tracks}


def _tracks(
    data: CompareData | None = DATA,
    issues: list[Issue] | None = None,
    notes: list[AnalysisNote] | None = None,
    source: SubtitleSource = SubtitleSource.FILE,
) -> dict[TrackId, Track]:
    return _by_id(build_tracks(data, issues or [], notes or [], source))


def _note(code: NoteCode, start: float | None = None, end: float | None = None) -> AnalysisNote:
    return AnalysisNote(code, NoteSource.STT, "설명", start, end)


def test_only_observed_intervals_become_spans() -> None:
    tracks = _tracks()
    assert [(s.start_s, s.end_s) for s in tracks[TrackId.SPEECH].spans] == [(10.0, 20.0)]
    assert [(s.start_s, s.faint) for s in tracks[TrackId.SCREEN].spans] == [
        (50.0, True), (30.0, False),
    ]
    assert [(s.start_s, s.end_s) for s in tracks[TrackId.SUBTITLE].spans] == [(10.0, 20.0)]
    assert tracks[TrackId.SUBTITLE].label == "자막 파일"
    assert tracks[TrackId.GAP].spans == []


@pytest.mark.parametrize(
    ("code", "track", "status"),
    [
        (NoteCode.NO_AUDIO, TrackId.SPEECH, NO_AUDIO),
        (NoteCode.EMPTY_TRANSCRIPT, TrackId.SPEECH, NO_RESULT),
        (NoteCode.NO_SCREEN_TEXT, TrackId.SCREEN, NO_RESULT),
    ],
)
def test_a_track_without_results_says_why(code: NoteCode, track: TrackId, status: str) -> None:
    empty = CompareData([], [], [], [])
    assert _tracks(empty, notes=[_note(code)])[track].status == status
    # 대조 자료가 없는 분석이어도 저장된 이유가 먼저다
    assert _tracks(None, notes=[_note(code)])[track].status == status


def test_an_analysis_without_view_data_does_not_look_empty() -> None:
    tracks = _tracks(None)
    for track in (TrackId.SPEECH, TrackId.SCREEN, TrackId.SUBTITLE):
        assert tracks[track].status == NO_VIEW_DATA and tracks[track].spans == []


def test_a_missing_subtitle_file_is_shown_as_not_provided() -> None:
    assert _tracks(source=SubtitleSource.NONE)[TrackId.SUBTITLE].status == NO_SUBTITLE_FILE
    assert _tracks(source=SubtitleSource.OCR)[TrackId.SUBTITLE].label == "추출한 자막"


def test_no_status_claims_that_speech_or_text_did_not_exist() -> None:
    empty = CompareData([], [], [], [])
    texts = [t.status for t in build_tracks(empty, [], [], SubtitleSource.FILE)]
    assert not any("말 없" in t or "무음" in t or "정상" in t for t in texts)
    assert _by_id(build_tracks(empty, [], [], SubtitleSource.FILE))[
        TrackId.CANDIDATE
    ].status == NO_CANDIDATES
    assert "뜻이 아닙니다" in CAPTION and "전달된 것은 아닙니다" in CAPTION


def test_gaps_come_from_saved_intervals_and_narrow_ones_stay_on_top() -> None:
    notes = [
        _note(NoteCode.SPEECH_MAYBE_MISSED, 5.0, 8.0),
        _note(NoteCode.SUBTITLE_NONE, 0.0, 100.0),
        _note(NoteCode.NO_SCREEN_TEXT),  # 구간이 없는 안내는 구간으로 그리지 않는다
    ]
    spans = _tracks(notes=notes)[TrackId.GAP].spans
    assert [(s.start_s, s.faint) for s in spans] == [(0.0, False), (5.0, True)]
    assert "누락 의심" in spans[1].tooltip and "미분석" in spans[0].tooltip


def test_a_candidate_tooltip_keeps_verdict_and_review_state_apart() -> None:
    [span] = _tracks(issues=[_issue(10, 12)])[TrackId.CANDIDATE].spans
    assert "자동 판정 문제 의심" in span.tooltip and "미검토" in span.tooltip
    assert span.review is ReviewStatus.UNREVIEWED


# ---------- 위젯 ----------


def _widget(qtbot: QtBot, issues: list[Issue]) -> AnalysisTimeline:
    widget = AnalysisTimeline()
    qtbot.addWidget(widget)
    widget.resize(690, 140)
    widget.canvas.resize(690, widget.canvas.height())
    widget.set_content(build_tracks(DATA, issues, [], SubtitleSource.FILE), 100.0)
    return widget


def _point(widget: AnalysisTimeline, seconds: float, track: TrackId) -> QPointF:
    return QPointF(widget.canvas.x_for(seconds) + 1, widget.canvas.row_center_y(track))


def test_clicking_a_track_asks_to_move_to_that_time(qtbot: QtBot) -> None:
    widget = _widget(qtbot, [])
    seen: list[float] = []
    widget.seek_requested.connect(seen.append)
    widget.canvas.click_at(_point(widget, 50.0, TrackId.SPEECH))
    assert seen == [pytest.approx(50.0, abs=0.5)]
    widget.canvas.click_at(QPointF(3, widget.canvas.row_center_y(TrackId.SPEECH)))  # 줄 이름
    assert len(seen) == 1


def test_overlapping_candidates_can_all_be_reached(qtbot: QtBot) -> None:
    first, second = _issue(10, 30), _issue(10, 30, Verdict.REVIEW_REQUIRED)
    widget = _widget(qtbot, [first, second])
    picked: list[str] = []
    widget.issue_requested.connect(picked.append)
    point = _point(widget, 20.0, TrackId.CANDIDATE)
    widget.canvas.click_at(point)
    widget.set_selected(picked[-1])
    widget.canvas.click_at(point)
    assert set(picked) == {first.id, second.id}


def test_a_candidate_at_the_very_end_stays_inside_and_clickable(qtbot: QtBot) -> None:
    last = _issue(99.9, 100.0)
    widget = _widget(qtbot, [last])
    row = [t.id for t in widget.canvas.tracks].index(TrackId.CANDIDATE)
    rect = widget.canvas.span_rect(row, widget.canvas.tracks[row].spans[0])
    assert rect.right() <= widget.canvas.width() and rect.width() >= 13


def test_tooltip_shows_the_text_under_the_pointer(qtbot: QtBot) -> None:
    widget = _widget(qtbot, [])
    assert "신청은 3월 5일까지" in widget.canvas.tooltip_at(_point(widget, 15.0, TrackId.SPEECH))
    assert widget.canvas.tooltip_at(_point(widget, 80.0, TrackId.SPEECH)) == ""


def test_it_paints_every_state_without_error(qtbot: QtBot) -> None:
    issues = [_issue(1, 2), _issue(3, 4, Verdict.UNDETERMINED)]
    issues[0].review_status = ReviewStatus.DISMISSED
    issues[1].review_status = ReviewStatus.CONFIRMED
    widget = _widget(qtbot, issues)
    widget.set_selected(issues[1].id)
    assert not widget.grab().isNull()
    widget.set_content(build_tracks(None, [], [], SubtitleSource.NONE), 0.0)
    assert not widget.grab().isNull()


# ---------- 검수 화면 연동 ----------


@pytest.fixture
def page(qtbot: QtBot, tmp_path: Path) -> Iterator[tuple[ReviewPage, FakePlayer]]:
    repo = Repository(tmp_path / "app.db")
    player = FakePlayer()
    widget = ReviewPage(FakeDialogs(), lambda: player)
    qtbot.addWidget(widget)
    widget.load(make_state(repo, [_issue(10, 12), _issue(40, 45)]), None)
    yield widget, player
    repo.close_all()


def _marks(widget: ReviewPage) -> Track:
    return _by_id(widget.timeline.canvas.tracks)[TrackId.CANDIDATE]


def test_selecting_in_the_list_highlights_it_on_the_timeline(page) -> None:  # noqa: ANN001
    widget, _ = page
    widget.table_view.selectRow(1)
    assert widget.timeline.canvas.selected == widget.selected_issue_id is not None


def test_picking_a_candidate_opens_it_from_either_tab_and_moves_the_video(page) -> None:  # noqa: ANN001
    widget, player = page
    target = _marks(widget).spans[1].issue_id
    widget.tabs.setCurrentIndex(1)
    widget.timeline.issue_requested.emit(target)
    assert widget.tabs.currentIndex() == 0 and widget.selected_issue_id == target
    assert player.seeks[-1] == 40 and not player.playing
    player.seek(70)  # 다른 곳으로 옮긴 뒤 같은 후보를 다시 눌러도 이동한다
    widget.timeline.issue_requested.emit(target)
    assert player.seeks[-1] == 40


def test_the_playhead_follows_the_player_and_timeline_clicks_move_it(page) -> None:  # noqa: ANN001
    widget, player = page
    player.position_changed.emit(33.0)
    assert widget.timeline.canvas.position_s == 33.0
    widget.timeline.seek_requested.emit(55.0)
    assert player.seeks[-1] == 55.0 and widget.timeline.canvas.position_s == 55.0


def test_reviewing_updates_the_mark_on_the_timeline(page) -> None:  # noqa: ANN001
    widget, _ = page
    widget.table_view.selectRow(0)
    widget.dismiss_button.click()
    assert _marks(widget).spans[0].review is ReviewStatus.DISMISSED
    assert widget.timeline.canvas.selected == widget.selected_issue_id


@pytest.mark.parametrize(
    "code",
    [NoteCode.SPEECH_CHECK_FAILED, NoteCode.SUBTITLE_PARTIAL, NoteCode.COMPARE_DATA_FAILED],
)
def test_a_gap_without_a_time_does_not_leave_the_gap_track_blank(code: NoteCode) -> None:
    track = _tracks(notes=[_note(code)])[TrackId.GAP]
    assert track.spans == [] and "특정할 수 없는 안내 1건" in track.status


def test_an_empty_gap_track_does_not_read_as_fully_checked() -> None:
    status = _tracks()[TrackId.GAP].status
    assert "모두 점검했다는 뜻 아님" in status
