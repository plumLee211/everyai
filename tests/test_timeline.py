"""타임라인: 트랙 계산, 상태 설명, 누르기와 검수 화면 연동."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PyQt6.QtCore import QPointF, Qt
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
    issues = [_issue(10, 30), _issue(10, 30, Verdict.REVIEW_REQUIRED),
              _issue(10, 30, Verdict.UNDETERMINED)]
    widget = _widget(qtbot, issues)
    picked: list[str] = []
    widget.issue_requested.connect(picked.append)
    row = [t.id for t in widget.canvas.tracks].index(TrackId.CANDIDATE)
    first, second, third = widget.canvas.tracks[row].spans
    widget.canvas.click_at(widget.canvas.span_rect(row, first).center())
    crowded = widget.canvas.span_rect(row, second).center()  # 넘친 것은 둘째 줄에 함께 있다
    for _ in range(2):
        widget.canvas.click_at(crowded)
        widget.set_selected(picked[-1])
    assert set(picked) == {i.id for i in issues}
    assert (second.lane, third.lane, third.overflow) == (1, 1, True)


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


# ---------- 눈금, 겹침, 단일 시점, 잘못된 시간, 막대의 글 ----------


def _speech_only(
    segments: list[tuple[float, float, str]], duration: float = 100.0
) -> list[Track]:
    data = CompareData([SpeechSegment(a, b, t, -0.2, 0.0) for a, b, t in segments], [], [], [])
    return build_tracks(data, [], [], SubtitleSource.FILE, duration_s=duration)


def test_overlapping_intervals_use_a_second_lane_without_changing_their_times() -> None:
    spans = _by_id(_speech_only([(0, 10, "a"), (5, 12, "b"), (6, 8, "c"), (12, 20, "d")]))[
        TrackId.SPEECH
    ].spans
    assert [(s.lane, s.overflow) for s in spans] == [
        (0, False), (1, False), (1, True), (0, False),
    ]
    assert [(s.start_s, s.end_s) for s in spans] == [(0, 10), (5, 12), (6, 8), (12, 20)]


def test_an_item_outside_the_video_is_counted_not_moved_inside() -> None:
    track = _by_id(_speech_only([(10, 20, "안"), (150, 160, "밖")]))[TrackId.SPEECH]
    assert [s.start_s for s in track.spans] == [10] and track.invalid == 1
    only_bad = _by_id(_speech_only([(150, 160, "밖")]))[TrackId.SPEECH]
    assert "시간이 잘못된 항목 1건" in only_bad.status


def test_a_single_moment_stays_a_point_on_the_timeline(qtbot: QtBot) -> None:
    widget = AnalysisTimeline()
    qtbot.addWidget(widget)
    widget.canvas.resize(690, 200)
    widget.set_content(_speech_only([(50, 50, "한 순간")]), 100.0)
    [span] = widget.canvas.tracks[0].spans
    assert span.point and span.end_s == 50
    assert widget.canvas.span_rect(0, span).width() <= 10
    assert "한 순간" in widget.canvas.tooltip_at(widget.canvas.span_rect(0, span).center())
    assert not widget.grab().isNull()


@pytest.mark.parametrize(("duration", "step"), [(38.0, 5), (600.0, 60), (1200.0, 120)])
def test_the_ruler_spacing_follows_the_length_and_width(
    qtbot: QtBot, duration: float, step: int
) -> None:
    widget = _widget(qtbot, [])
    widget.set_content(build_tracks(DATA, [], [], SubtitleSource.FILE), duration)
    ticks = widget.canvas.ticks()
    assert ticks[0] == 0 and ticks[1] - ticks[0] == step and ticks[-1] <= duration


def test_clicking_the_ruler_moves_to_that_time(qtbot: QtBot) -> None:
    widget = _widget(qtbot, [_issue(40, 60)])
    seen: list[float] = []
    picked: list[str] = []
    widget.seek_requested.connect(seen.append)
    widget.issue_requested.connect(picked.append)
    widget.canvas.click_at(QPointF(widget.canvas.x_for(50), 6))
    assert seen == [pytest.approx(50, abs=0.5)] and picked == []


def test_clicking_a_bar_shows_its_whole_text_as_plain_text(qtbot: QtBot) -> None:
    long_text = "<b>태그처럼 보이는</b> " + "아주 긴 말 " * 40
    widget = AnalysisTimeline()
    qtbot.addWidget(widget)
    widget.resize(690, 300)
    widget.canvas.resize(690, widget.canvas.height())
    widget.set_content(_speech_only([(10, 60, long_text)]), 100.0)
    assert widget.detail_label.isHidden()
    widget.canvas.click_at(_point(widget, 30, TrackId.SPEECH))
    assert long_text.strip() in widget.detail_label.text()
    assert widget.detail_label.textFormat() == Qt.TextFormat.PlainText
    widget.canvas.click_at(_point(widget, 80, TrackId.SPEECH))
    assert widget.detail_label.isHidden()


def test_items_with_wrong_times_are_announced_under_the_timeline(qtbot: QtBot) -> None:
    widget = AnalysisTimeline()
    qtbot.addWidget(widget)
    widget.set_content(_speech_only([(10, 20, "안"), (150, 160, "밖")]), 100.0)
    assert "음성 인식 1건" in widget.detail_label.text() and not widget.detail_label.isHidden()


def test_a_crowded_tooltip_is_cut_short(qtbot: QtBot) -> None:
    widget = AnalysisTimeline()
    qtbot.addWidget(widget)
    widget.canvas.resize(690, 200)
    widget.set_content(_speech_only([(10, 60, f"말 {i}") for i in range(30)]), 100.0)
    crowded = next(s for s in widget.canvas.tracks[0].spans if s.overflow)
    text = widget.canvas.tooltip_at(widget.canvas.span_rect(0, crowded).center())
    assert len(text.splitlines()) <= 9 and "외 " in text


def test_an_unknown_length_turns_the_time_axis_off_and_says_so(qtbot: QtBot) -> None:
    widget = _widget(qtbot, [_issue(10, 12)])
    widget.set_content(build_tracks(DATA, [], [], SubtitleSource.FILE), 0.0)
    seen: list[float] = []
    widget.seek_requested.connect(seen.append)
    widget.canvas.click_at(QPointF(300, 6))
    assert seen == [] and widget.canvas.ticks() == []
    assert "영상 길이를 알 수 없" in widget.detail_label.text()
    assert not widget.grab().isNull()


def test_moving_the_playhead_does_not_lay_out_the_bars_again(qtbot: QtBot) -> None:
    """재생 중에는 위치가 계속 바뀐다. 그때마다 모든 구간을 다시 그리면 긴 영상에서 버벅인다."""
    widget = AnalysisTimeline()
    qtbot.addWidget(widget)
    widget.resize(900, 300)
    segments = [(i * 0.5, i * 0.5 + 2, f"말 {i}") for i in range(2000)]
    widget.set_content(_speech_only(segments, 1200.0), 1200.0)
    widget.show()
    widget.grab()
    drawn = widget.canvas.layer_renders
    for second in range(1, 20):
        widget.set_position(float(second))
        widget.grab()
    assert widget.canvas.layer_renders == drawn
    widget.set_selected("x")  # 보이는 내용이 바뀌면 다시 그린다
    widget.grab()
    assert widget.canvas.layer_renders == drawn + 1


def test_the_number_of_lanes_is_not_recounted_while_drawing() -> None:
    track = _speech_only([(0, 10, "a"), (5, 12, "b")])[0]
    assert track.lanes == 2 and "lanes" in vars(track)  # 한 번 계산해 둔 값이다


def test_picked_text_stays_after_a_review_updates_the_marks(qtbot: QtBot) -> None:
    widget = _widget(qtbot, [])
    widget.canvas.click_at(_point(widget, 15.0, TrackId.SPEECH))
    shown = widget.detail_label.text()
    widget.set_content(build_tracks(DATA, [], [], SubtitleSource.FILE), 100.0)
    assert shown and widget.detail_label.text() == shown
    widget.clear_picked()  # 다른 분석을 열면 지운다
    assert widget.detail_label.isHidden()


def test_the_ruler_writes_hours_like_the_rest_of_the_screen(qtbot: QtBot) -> None:
    widget = _widget(qtbot, [])
    widget.set_content(build_tracks(DATA, [], [], SubtitleSource.FILE), 7200.0)
    assert widget.canvas.tick_label(5400) == "1:30:00"


def test_a_track_whose_items_are_all_wrong_keeps_its_first_reason() -> None:
    data = CompareData([SpeechSegment(900, 901, "밖", -0.2, 0.0)], [], [], [])
    note = _note(NoteCode.EMPTY_TRANSCRIPT)
    track = _by_id(build_tracks(data, [], [note], SubtitleSource.FILE, duration_s=100))[
        TrackId.SPEECH
    ]
    assert NO_RESULT in track.status and "시간이 잘못된 항목 1건" in track.status


# ---------- 막대 중심 표시와 키보드 탐색 ----------


def _labels(widget: AnalysisTimeline, track_id: TrackId) -> list[str]:
    row = [t.id for t in widget.canvas.tracks].index(track_id)
    return [widget.canvas.bar_label(row, s) for s in widget.canvas.tracks[row].spans]


def test_observed_bars_carry_no_sentences(qtbot: QtBot) -> None:
    widget = _widget(qtbot, [])
    for track in (TrackId.SPEECH, TrackId.SCREEN, TrackId.SUBTITLE):
        assert set(_labels(widget, track)) == {""}
    # 원문은 눌러서 볼 수 있다
    widget.canvas.click_at(_point(widget, 15.0, TrackId.SUBTITLE))
    assert "신청 3월 6일까지" in widget.detail_label.text()


def test_the_same_candidate_label_is_not_repeated_side_by_side(qtbot: QtBot) -> None:
    other = Issue(
        source=IssueSource.M1, kind=IssueKind.EXPRESSION_DIFFERENCE,
        verdict=Verdict.REVIEW_REQUIRED, start_s=70, end_s=95, reason="r",
    )
    widget = _widget(qtbot, [_issue(0, 25), _issue(30, 55), other])
    assert _labels(widget, TrackId.CANDIDATE) == ["주요 정보 불일치 의심", "", "표현 차이"]


def test_a_narrow_candidate_has_a_shape_but_no_label(qtbot: QtBot) -> None:
    assert _labels(_widget(qtbot, [_issue(10, 11)]), TrackId.CANDIDATE) == [""]


def test_rows_are_tall_enough_and_bars_keep_their_times(qtbot: QtBot) -> None:
    widget = _widget(qtbot, [_issue(40, 60)])
    for row, track in enumerate(widget.canvas.tracks):
        top = widget.canvas.row_center_y(track.id)
        next_top = (
            widget.canvas.row_center_y(widget.canvas.tracks[row + 1].id)
            if row + 1 < len(widget.canvas.tracks)
            else None
        )
        if next_top is not None:
            assert 28 <= next_top - top <= 36
        for span in track.spans:
            assert widget.canvas.span_rect(row, span).left() == pytest.approx(
                widget.canvas.x_for(span.start_s)
            )


def test_the_original_text_can_be_read_with_the_keyboard_alone(qtbot: QtBot) -> None:
    widget = _widget(qtbot, [_issue(40, 60)])
    seeks: list[float] = []
    opened: list[str] = []
    widget.seek_requested.connect(seeks.append)
    widget.issue_requested.connect(opened.append)
    assert widget.canvas.focusPolicy() & Qt.FocusPolicy.TabFocus
    qtbot.keyClick(widget.canvas, Qt.Key.Key_Right)  # 첫 구간
    assert "신청은 3월 5일까지" in widget.detail_label.text()
    assert seeks == []  # 옮겨 보기만 하면 영상은 그대로다
    qtbot.keyClick(widget.canvas, Qt.Key.Key_Return)
    assert seeks == [10.0]
    qtbot.keyClick(widget.canvas, Qt.Key.Key_Down)  # 화면 글자 트랙의 가까운 구간
    assert "문의 02-123-4567" in widget.detail_label.text()
    qtbot.keyClick(widget.canvas, Qt.Key.Key_Right)
    assert "흐린 글자" in widget.detail_label.text() and "불확실" in widget.detail_label.text()
    qtbot.keyClick(widget.canvas, Qt.Key.Key_Down)
    qtbot.keyClick(widget.canvas, Qt.Key.Key_Down)  # 검수 후보
    qtbot.keyClick(widget.canvas, Qt.Key.Key_Return)
    assert len(opened) == 1
    assert "신청" in widget.canvas.accessibleDescription() or "검수" in (
        widget.canvas.accessibleDescription()
    )
    assert not widget.grab().isNull()  # 초점 테두리를 그린다


def test_keys_do_nothing_harmful_without_spans(qtbot: QtBot) -> None:
    widget = _widget(qtbot, [])
    widget.set_content(build_tracks(None, [], [], SubtitleSource.NONE), 100.0)
    for key in (Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_Return):
        qtbot.keyClick(widget.canvas, key)
    assert widget.canvas.cursor_span() is None


def test_the_cursor_is_dropped_when_another_analysis_is_opened(qtbot: QtBot) -> None:
    widget = _widget(qtbot, [])
    qtbot.keyClick(widget.canvas, Qt.Key.Key_Right)
    assert widget.canvas.cursor_span() is not None
    widget.clear_picked()
    assert widget.canvas.cursor_span() is None


def test_focus_is_visible_before_any_bar_is_chosen(qtbot: QtBot) -> None:
    """Tab으로 들어온 직후에도 어디에 초점이 있는지 보여야 한다."""
    widget = _widget(qtbot, [])
    widget.show()
    widget.activateWindow()
    plain = widget.canvas.grab().toImage()
    widget.canvas.setFocus(Qt.FocusReason.TabFocusReason)
    qtbot.waitUntil(widget.canvas.hasFocus, timeout=2000)
    assert widget.canvas.cursor_span() is None
    assert widget.canvas.grab().toImage() != plain
