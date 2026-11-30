"""분석 상태의 기록: 소스 상태 안내와 미분석 구간을 저장하고, 다시 열어도 보여 준다."""

from __future__ import annotations

import csv
import sqlite3
import subprocess
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from barrierfree.analysis.timeline_tracks import TrackId, build_tracks
from barrierfree.dev_artifacts import DevArtifacts
from barrierfree.models import AnalysisNote, NoteCode, NoteSource, SpeechSegment
from barrierfree.pipeline import PipelineError, RegionAction, RegionDecision
from barrierfree.review_state import ExportError, ReviewState
from barrierfree.storage import db as db_module
from barrierfree.storage.cache import FileCache
from barrierfree.storage.db import BACKUP_DIR_NAME, SCHEMA_VERSION, connect, migrate
from barrierfree.storage.export import export_csv, export_notes_csv, notes_csv_path
from barrierfree.storage.repository import Repository
from tests import test_pipeline as fixtures
from tests.conftest import MakeVideo
from tests.test_storage import _issue, _session


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[Repository]:
    repository = Repository(tmp_path / "app.db")
    yield repository
    repository.close_all()


@pytest.fixture
def env(tmp_path: Path) -> Iterator[SimpleNamespace]:
    repository = Repository(tmp_path / "app.db")
    cache = FileCache(tmp_path / "cache", repository)
    yield SimpleNamespace(repo=repository, cache=cache, data=tmp_path / "data", tmp=tmp_path)
    repository.close_all()


def _old_database(path: Path) -> None:
    """v0.1.2가 만든 것과 같은 구조(스키마 1)의 DB에 분석 한 건을 넣는다."""
    conn = connect(path)
    conn.executescript(db_module._V1)
    conn.execute(
        "INSERT INTO analysis_session (id, video_path, video_name, video_sha256,"
        " video_duration_ms, status, config_snapshot_json, created_at, finished_at)"
        " VALUES ('old', '/v/a.mp4', 'a.mp4', ?, 1000, 'COMPLETED', '{}',"
        " '2026-01-01', '2026-01-01')",
        ("a" * 64,),
    )
    conn.commit()
    conn.close()


def _version(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


# ---------- DB 업그레이드 ----------


def test_old_database_is_upgraded_and_its_history_stays_readable(tmp_path: Path) -> None:
    path = tmp_path / "barrierfree.db"
    _old_database(path)
    repository = Repository(path)
    try:
        assert _version(path) == SCHEMA_VERSION == 2
        assert repository.get_session("old").video_name == "a.mp4"
        assert repository.list_notes("old") == []
    finally:
        repository.close_all()


def test_upgrade_keeps_a_copy_the_old_app_can_still_open(tmp_path: Path) -> None:
    path = tmp_path / "barrierfree.db"
    _old_database(path)
    Repository(path).close_all()
    [copy] = list((tmp_path / BACKUP_DIR_NAME).glob("*/barrierfree.db"))
    assert _version(copy) == 1
    conn = sqlite3.connect(copy)
    assert conn.execute("SELECT id FROM analysis_session").fetchall() == [("old",)]
    conn.close()


def test_new_or_current_database_makes_no_upgrade_copy(tmp_path: Path) -> None:
    path = tmp_path / "barrierfree.db"
    Repository(path).close_all()
    Repository(path).close_all()
    assert not (tmp_path / BACKUP_DIR_NAME).exists()


def test_database_is_left_as_it_was_when_the_copy_cannot_be_made(tmp_path: Path) -> None:
    path = tmp_path / "barrierfree.db"
    _old_database(path)
    (tmp_path / BACKUP_DIR_NAME).write_text("폴더 자리에 파일이 있다", encoding="utf-8")
    with pytest.raises(OSError):
        Repository(path)
    assert _version(path) == 1


def test_upgrade_copy_includes_rows_still_in_the_write_ahead_log(tmp_path: Path) -> None:
    path = tmp_path / "barrierfree.db"
    _old_database(path)
    writer = connect(path)
    writer.execute("PRAGMA wal_autocheckpoint = 0")
    writer.execute("UPDATE analysis_session SET video_name = 'in-wal.mp4' WHERE id = 'old'")
    writer.commit()  # 본 파일에는 아직 반영되지 않는다
    try:
        Repository(path).close_all()
        [copy] = list((tmp_path / BACKUP_DIR_NAME).glob("*/barrierfree.db"))
        conn = sqlite3.connect(copy)
        assert conn.execute("SELECT video_name FROM analysis_session").fetchall() == [
            ("in-wal.mp4",)
        ]
        conn.close()
    finally:
        writer.close()


def test_a_copy_that_fails_midway_is_removed_and_blocks_the_upgrade(tmp_path: Path) -> None:
    path = tmp_path / "barrierfree.db"
    _old_database(path)

    class _Failing:
        def __init__(self, conn: sqlite3.Connection) -> None:
            self._conn = conn

        def execute(self, sql: str) -> sqlite3.Cursor:
            return self._conn.execute(sql)

        def backup(self, target: sqlite3.Connection) -> None:
            raise sqlite3.OperationalError("disk full")

    conn = connect(path)
    with pytest.raises(OSError):
        db_module.backup_before_upgrade(_Failing(conn), path)  # type: ignore[arg-type]
    conn.close()
    assert list((tmp_path / BACKUP_DIR_NAME).iterdir()) == []
    assert _version(path) == 1


def test_a_failing_upgrade_script_leaves_the_old_structure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "barrierfree.db"
    _old_database(path)
    broken = db_module._V2.replace("PRAGMA user_version = 2;", "SELECT * FROM no_such_table;")
    monkeypatch.setattr(db_module, "_V2", broken)
    with pytest.raises(sqlite3.OperationalError):
        Repository(path)
    assert _version(path) == 1
    conn = sqlite3.connect(path)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    conn.close()
    assert "analysis_note" not in names


def test_without_the_data_lock_an_old_database_is_not_upgraded(tmp_path: Path) -> None:
    # 다른 창(특히 이전 버전)이 쓰고 있을 수 있다. 올리면 그 창이 열지 못하게 된다.
    path = tmp_path / "barrierfree.db"
    _old_database(path)
    with pytest.raises(RuntimeError, match="모두 닫고"):
        Repository(path, allow_upgrade=False)
    assert _version(path) == 1 and not (tmp_path / BACKUP_DIR_NAME).exists()


def test_without_the_data_lock_current_and_new_databases_still_open(tmp_path: Path) -> None:
    Repository(tmp_path / "a.db", allow_upgrade=False).close_all()
    Repository(tmp_path / "a.db", allow_upgrade=False).close_all()


def test_repository_reports_where_the_upgrade_copy_is(tmp_path: Path) -> None:
    path = tmp_path / "barrierfree.db"
    _old_database(path)
    upgraded = Repository(path)
    assert upgraded.upgrade_backup is not None
    assert (upgraded.upgrade_backup / "barrierfree.db").is_file()
    upgraded.close_all()
    again = Repository(path)
    assert again.upgrade_backup is None
    again.close_all()


def test_migrating_twice_is_harmless(tmp_path: Path) -> None:
    conn = connect(tmp_path / "a.db")
    migrate(conn)
    migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    conn.close()


# ---------- 저장 ----------

NOTES = [
    AnalysisNote(NoteCode.EMPTY_TRANSCRIPT, NoteSource.STT, "받아쓰기 없음", 0.0, 12.5),
    AnalysisNote(NoteCode.SUBTITLE_PARTIAL, NoteSource.SUBTITLE, "자막 일부를 읽지 못함"),
]


def test_notes_are_saved_with_the_issues_and_survive_reopening(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "app.db")
    session_id = _session(repository)
    repository.complete_session(session_id, [_issue()], NOTES)
    repository.close_all()
    reopened = Repository(tmp_path / "app.db")
    try:
        assert reopened.list_notes(session_id) == NOTES
    finally:
        reopened.close_all()


def test_a_failed_save_keeps_neither_issues_nor_notes(repo: Repository) -> None:
    session_id = _session(repo)
    duplicate = _issue()
    with pytest.raises(sqlite3.IntegrityError):
        repo.complete_session(session_id, [duplicate, duplicate], NOTES)
    assert repo.list_notes(session_id) == [] and repo.list_issues(session_id) == []


def test_an_interval_needs_both_ends() -> None:
    with pytest.raises(ValueError):
        AnalysisNote(NoteCode.NO_AUDIO, NoteSource.STT, "x", 1.0, None)
    with pytest.raises(ValueError):
        AnalysisNote(NoteCode.NO_AUDIO, NoteSource.STT, "x", 5.0, 1.0)


# ---------- 검수 화면의 안내 ----------


def test_review_notices_come_from_the_saved_notes_and_are_not_repeated(repo: Repository) -> None:
    session_id = _session(repo)
    repo.complete_session(session_id, [_issue()], NOTES)
    state = ReviewState(repo, session_id, extra_notices=["받아쓰기 없음"])
    notices = state.notices()
    assert sum("받아쓰기 없음" in n for n in notices) == 1
    assert any("00:00~00:12" in n and "받아쓰기 없음" in n for n in notices)
    assert any("자막 일부를 읽지 못함" in n for n in notices)


def test_no_issues_is_not_shown_as_clean_when_something_was_not_checked(
    repo: Repository,
) -> None:
    session_id = _session(repo)
    repo.complete_session(session_id, [], NOTES)
    text = " ".join(ReviewState(repo, session_id).notices())
    assert "점검하지 못한 구간" in text
    assert "검수 후보가 0건" in text and "뜻이 아닙니다" in text


def test_no_unchecked_wording_when_there_is_no_unchecked_interval(repo: Repository) -> None:
    session_id = _session(repo)
    repo.complete_session(session_id, [], NOTES[1:])
    assert "점검하지 못한 구간" not in " ".join(ReviewState(repo, session_id).notices())


# ---------- 내보내기 ----------


def _rows(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle))


def test_export_writes_the_analysis_state_next_to_the_results(
    repo: Repository, tmp_path: Path
) -> None:
    session_id = _session(repo)
    repo.complete_session(session_id, [_issue()], NOTES)
    out = export_csv(repo, session_id, tmp_path / "결과.csv")
    assert not notes_csv_path(out).exists()  # 지적 CSV 저장은 다른 파일을 건드리지 않는다
    companion = export_notes_csv(repo, session_id, out)
    assert companion == notes_csv_path(out) and companion.name == "결과_분석상태.csv"
    header, first, second, source_row = _rows(companion)
    assert header == ["영상 파일명", "대상", "시작 시간", "종료 시간", "내용"]
    assert first[1:4] == ["음성 인식", "00:00:00.000", "00:00:12.500"]
    assert second[1:4] == ["자막", "", ""]
    assert first[4].startswith("[미분석] ") or first[4].startswith("[")
    assert source_row[1] == "자막" and "자막 파일" in source_row[4]  # 무엇과 대조했는지
    assert len(_rows(out)[0]) == 15  # 분석 상태는 지적 CSV에 섞지 않는다


@pytest.mark.parametrize(
    ("code", "label"),
    [
        (NoteCode.NO_AUDIO, "미분석"),
        (NoteCode.SUBTITLE_NONE, "미분석"),
        (NoteCode.EMPTY_TRANSCRIPT, "인식 결과 없음"),
        (NoteCode.NO_SCREEN_TEXT, "인식 결과 없음"),
        (NoteCode.SPEECH_CHECK_FAILED, "확인 실패"),
        (NoteCode.SUBTITLE_PARTIAL, "확인 실패"),
        (NoteCode.COMPARE_DATA_FAILED, "확인 실패"),
        (NoteCode.SPEECH_MAYBE_MISSED, "누락 의심"),
    ],
)
def test_each_state_says_which_kind_of_gap_it_is(
    repo: Repository, tmp_path: Path, code: NoteCode, label: str
) -> None:
    session_id = _session(repo)
    note = AnalysisNote(code, NoteSource.STT, "설명", 1.0, 2.0)
    repo.complete_session(session_id, [_issue()], [note])
    shown = ReviewState(repo, session_id).notices()
    assert any(f"· {label} 00:01~00:02] 설명" in n for n in shown)
    rows = _rows(export_notes_csv(repo, session_id, tmp_path / "x.csv"))
    assert rows[1][4] == f"[{label}] 설명"


def test_export_without_notes_says_none_were_recorded(repo: Repository, tmp_path: Path) -> None:
    session_id = _session(repo)
    repo.complete_session(session_id, [])
    rows = _rows(export_notes_csv(repo, session_id, tmp_path / "x.csv"))
    assert "기록된 안내가 없습니다" in rows[1][4]
    # 지적 CSV에는 머리글만 남으므로, 0건의 뜻을 함께 저장하는 파일에 적는다
    assert rows[-1][1] == "검수 결과" and "뜻이 아니" in rows[-1][4]


def test_an_earlier_state_file_of_ours_is_replaced(repo: Repository, tmp_path: Path) -> None:
    session_id = _session(repo)
    repo.complete_session(session_id, [], NOTES)
    export_notes_csv(repo, session_id, tmp_path / "x.csv")
    assert len(_rows(export_notes_csv(repo, session_id, tmp_path / "x.csv"))) == 5


def test_a_users_own_file_with_that_name_is_not_overwritten(
    repo: Repository, tmp_path: Path
) -> None:
    session_id = _session(repo)
    repo.complete_session(session_id, [], NOTES)
    mine = tmp_path / "x_분석상태.csv"
    mine.write_text("내가 만든 표\n", encoding="utf-8")
    with pytest.raises(FileExistsError):
        export_notes_csv(repo, session_id, tmp_path / "x.csv")
    assert mine.read_text(encoding="utf-8") == "내가 만든 표\n"
    assert sorted(p.name for p in tmp_path.glob("*.csv*")) == ["x_분석상태.csv"]


def test_results_are_saved_even_when_the_state_file_cannot_be(
    repo: Repository, tmp_path: Path
) -> None:
    session_id = _session(repo)
    repo.complete_session(session_id, [_issue()], NOTES)
    (tmp_path / "x_분석상태.csv").mkdir()  # 그 이름에는 쓸 수 없다
    state = ReviewState(repo, session_id)
    saved = state.export_csv(tmp_path / "x.csv")
    assert saved.is_file()
    with pytest.raises(ExportError):
        state.export_notes(saved)
    assert saved.is_file()


# ---------- 파이프라인 ----------


def _run(
    env: SimpleNamespace,
    video: Path,
    *,
    speech: list[SpeechSegment],
    subtitle: bool = True,
    confirm: RegionAction | None = None,
) -> tuple[str, list[AnalysisNote]]:
    pipeline = fixtures.build(
        env,
        fixtures.FakeStt(speech),
        fixtures.FakeOcr(),
        fixtures.Scenes(),
        confirm=(lambda _e: RegionDecision(confirm)) if confirm else None,
    )
    path = fixtures.srt_for(env, fixtures.SENTENCES) if subtitle else None
    result = pipeline.run(video, path)
    notes = env.repo.list_notes(result.session_id)
    assert result.notices == [n.message for n in notes]
    return result.session_id, notes


def _codes(notes: list[AnalysisNote]) -> set[NoteCode]:
    return {n.code for n in notes}


def test_video_without_audio_leaves_the_whole_video_unchecked_for_speech(
    env: SimpleNamespace, make_video: MakeVideo
) -> None:
    _, notes = _run(env, make_video(seconds=10, audio=False), speech=fixtures.SPEECH)
    [note] = [n for n in notes if n.code is NoteCode.NO_AUDIO]
    assert note.source is NoteSource.STT
    assert note.start_s == 0.0 and note.end_s == pytest.approx(10.0, abs=0.2)


def test_empty_transcript_is_recorded_without_claiming_silence(
    env: SimpleNamespace, make_video: MakeVideo
) -> None:
    _, notes = _run(env, make_video(seconds=10), speech=[])
    [note] = [n for n in notes if n.code is NoteCode.EMPTY_TRANSCRIPT]
    assert "구분할 수 없습니다" in note.message and note.end_s is not None
    assert NoteCode.NO_AUDIO not in _codes(notes)


def test_no_screen_text_is_recorded_as_a_state_not_an_interval(
    env: SimpleNamespace, make_video: MakeVideo
) -> None:
    _, notes = _run(env, make_video(seconds=10), speech=fixtures.SPEECH)
    [note] = [n for n in notes if n.code is NoteCode.NO_SCREEN_TEXT]
    assert note.source is NoteSource.OCR and note.start_s is None


def test_development_messages_are_shown_once_but_not_saved(
    env: SimpleNamespace, make_video: MakeVideo, tmp_path: Path
) -> None:
    blocked = tmp_path / "파일"
    blocked.write_text("x", encoding="utf-8")
    pipeline = fixtures.build(
        env, fixtures.FakeStt(fixtures.SPEECH), fixtures.FakeOcr(), fixtures.Scenes(),
        dev=DevArtifacts(audio_dir=blocked / "sub"),
    )
    result = pipeline.run(make_video(seconds=10), fixtures.srt_for(env, fixtures.SENTENCES))
    saved = [n.message for n in env.repo.list_notes(result.session_id)]
    assert any("저장하지 못했습니다" in n for n in result.notices)
    assert not any("저장하지 못했습니다" in n for n in saved)


def test_region_without_subtitles_leaves_the_subtitle_comparison_unchecked(
    env: SimpleNamespace, make_video: MakeVideo
) -> None:
    session_id, notes = _run(
        env, make_video(seconds=10), speech=fixtures.SPEECH, subtitle=False,
        confirm=RegionAction.NONE,
    )
    [note] = [n for n in notes if n.code is NoteCode.SUBTITLE_NONE]
    assert note.source is NoteSource.SUBTITLE and note.end_s is not None
    shown = ReviewState(env.repo, session_id).notices()
    assert sum("자막 파일을 등록하지 않았습니다" in n for n in shown) == 1
    assert not any("자막이 없는 영상" in n for n in shown)  # 화면용 대체 문구가 겹치지 않는다


# ---------- 음성·화면이 영상 길이보다 일찍 끝남 (ACC-12) ----------

_EARLY = "SOURCE_ENDS_EARLY"


class _FramesUntil(fixtures.Scenes):
    """`until`초까지만 프레임을 준다. 뒤가 끊긴 파일에서 ffmpeg가 주는 모습이다."""

    def __init__(self, until: float) -> None:
        super().__init__()
        self.until = until

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        for t, frame in super().__call__(*args, **kwargs):
            if t < self.until:
                yield t, frame


def _ends(notes: list[AnalysisNote]) -> dict[NoteSource, AnalysisNote]:
    return {n.source: n for n in notes if n.code.value == _EARLY}


def _analyze_with(
    env: SimpleNamespace, video: Path, frames: Any = None
) -> tuple[str, list[AnalysisNote]]:
    pipeline = fixtures.build(
        env, fixtures.FakeStt(fixtures.SPEECH), fixtures.FakeOcr(),
        fixtures.Scenes() if frames is None else frames,
    )
    result = pipeline.run(video, fixtures.srt_for(env, fixtures.SENTENCES))
    return result.session_id, env.repo.list_notes(result.session_id)


@pytest.fixture
def audio_ends_early(tmp_path: Path, ffmpeg_exe: str, video_encoder: str) -> Path:
    """화면은 20초, 소리는 8초인 영상."""
    out = tmp_path / "short_audio.mp4"
    subprocess.run(
        [ffmpeg_exe, "-v", "error", "-y",
         "-f", "lavfi", "-i", "testsrc=size=640x360:rate=10:duration=20",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
         "-c:v", video_encoder, "-pix_fmt", "yuv420p", "-c:a", "aac", str(out)],
        check=True, capture_output=True,
    )
    return out


def test_speech_that_ends_before_the_video_is_recorded_as_unchecked(
    env: SimpleNamespace, audio_ends_early: Path
) -> None:
    _, notes = _analyze_with(env, audio_ends_early)

    ends = _ends(notes)
    assert set(ends) == {NoteSource.STT}  # 화면은 끝까지 읽었다
    note = ends[NoteSource.STT]
    assert note.start_s == pytest.approx(8.0, abs=0.5) and note.end_s == pytest.approx(20, abs=0.5)
    # 원인은 알 수 없으므로 단정하지 않고, 점검하지 않았다는 사실은 분명히 한다
    assert "수 있습니다" in note.message and "점검하지 않았습니다" in note.message


def test_frames_that_end_before_the_video_are_recorded_as_unchecked(
    env: SimpleNamespace, make_video: MakeVideo
) -> None:
    _, notes = _analyze_with(env, make_video(seconds=20), _FramesUntil(8.0))

    ends = _ends(notes)
    assert set(ends) == {NoteSource.OCR}
    assert (ends[NoteSource.OCR].start_s, ends[NoteSource.OCR].end_s) == pytest.approx(
        (8.0, 20.0), abs=0.5
    )


@pytest.mark.parametrize("frames_until", [20.0, 18.5], ids=["whole", "within-tolerance"])
def test_a_video_read_to_the_end_gets_no_early_end_note(
    env: SimpleNamespace, make_video: MakeVideo, frames_until: float
) -> None:
    _, notes = _analyze_with(env, make_video(seconds=20), _FramesUntil(frames_until))
    assert _ends(notes) == {}


def test_the_early_end_is_reported_again_when_results_come_from_the_cache(
    env: SimpleNamespace, audio_ends_early: Path
) -> None:
    _, first = _analyze_with(env, audio_ends_early, _FramesUntil(8.0))
    again = _FramesUntil(20.0)  # 캐시를 쓰면 프레임을 다시 읽지 않는다
    _, second = _analyze_with(env, audio_ends_early, again)

    assert again.calls == []
    assert set(_ends(first)) == set(_ends(second)) == {NoteSource.STT, NoteSource.OCR}


def test_the_review_and_the_state_file_show_the_unread_end(
    env: SimpleNamespace, make_video: MakeVideo
) -> None:
    session, _ = _analyze_with(env, make_video(seconds=20), _FramesUntil(8.0))
    state = ReviewState(env.repo, session, data_dir=env.data)

    notices = state.notices()
    assert "점검하지 못한 구간이 있습니다" in notices[0]
    assert any("미분석 00:08~00:20" in line for line in notices)
    gap = next(
        t for t in build_tracks(state.compare_data(), state.issues, state.notes(),
                                state.session.subtitle_source, duration_s=20.0)
        if t.id is TrackId.GAP
    )
    assert any(span.start_s == pytest.approx(8.0, abs=0.5) for span in gap.spans)
    out = export_notes_csv(env.repo, session, env.tmp / "result.csv")
    assert any("[미분석]" in cell and "화면" in cell for row in _rows(out) for cell in row)


def test_a_cut_off_file_never_completes_silently(
    env: SimpleNamespace, tmp_path: Path, make_video: MakeVideo, ffmpeg_exe: str
) -> None:
    """헤더가 앞에 있는 MP4의 뒤를 잘라낸다. ffmpeg 버전에 따라 오류로 끝나거나,
    경고만 남기고 정상 종료한다. 어느 쪽이든 안내 없는 완료는 아니어야 한다."""
    whole = make_video(seconds=20)
    front = tmp_path / "front.mp4"
    subprocess.run(
        [ffmpeg_exe, "-v", "error", "-y", "-i", str(whole), "-c", "copy",
         "-movflags", "+faststart", str(front)],
        check=True, capture_output=True,
    )
    cut = tmp_path / "cut.mp4"
    data = front.read_bytes()
    cut.write_bytes(data[: int(len(data) * 0.4)])
    pipeline = fixtures.build(
        env, fixtures.FakeStt(fixtures.SPEECH), fixtures.FakeOcr(), None  # 진짜 프레임 공급
    )

    try:
        result = pipeline.run(cut)
    except PipelineError:
        return
    assert _ends(env.repo.list_notes(result.session_id))
