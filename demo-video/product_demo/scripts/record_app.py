"""릴리스 앱(v0.2.3)을 실제로 띄워 조작하며 창 영역만 녹화한다.

앱 코드는 바꾸지 않는다. 버튼·후보·타임라인은 실제 위젯을 클릭한다. 우회는 하나뿐이다:
파일 열기·저장 시스템 창 대신 정해 둔 경로를 돌려준다(영상에 "파일 선택 창 생략"으로 표기).
영역 확인 창과 저장 완료 안내는 앱의 진짜 창을 띄우고 눌러 닫는다.

사용:
  PYTHONPATH=product_demo/out/app_src/src BARRIERFREE_DATA_DIR=<새 폴더> \
  <everyai>/.venv/bin/python product_demo/scripts/record_app.py --session a --out <폴더> [--dry]
--dry: 화면에 띄우지 않고(offscreen) 녹화 없이 흐름만 검증하며 단계별 grab 이미지를 남긴다.
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import dataclasses
import json
import re
import subprocess
import sys
import time
import traceback
from pathlib import Path

from PyQt6.QtCore import QPoint, Qt, QTimer
from PyQt6.QtGui import QCursor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QApplication,
    QDialogButtonBox,
    QMenu,
    QMessageBox,
    QTextBrowser,
    QWidget,
)

import barrierfree
import barrierfree.app as A
from barrierfree.ui.region_dialog import RegionDialog

VIDEOS = Path("/Users/Shared/videoteum-demo")
EXPORT_DIR = VIDEOS / "export"  # 저장 완료 창에 경로가 보이므로 개인 폴더가 아닌 곳을 쓴다
MODELS = "/Users/Shared/videoteum-qa/models"
SESSIONS = {
    "a": ("A_digital_edu_error.mp4", "A_digital_edu_error.srt"),
    "b": ("A_digital_edu_normal.mp4", None),
    "c": ("B_culture_event_music.mp4", None),
}
WIN_X, WIN_Y, WIN_W, WIN_H = 36, 66, 1440, 900

ap = argparse.ArgumentParser()
ap.add_argument("--session", required=True, choices=SESSIONS)
ap.add_argument("--out", required=True)
ap.add_argument("--dry", action="store_true")
args = ap.parse_args()

OUT = Path(args.out).resolve()
OUT.mkdir(parents=True, exist_ok=True)
EXPORT_DIR.mkdir(parents=True, exist_ok=True)
video_path = VIDEOS / SESSIONS[args.session][0]
srt_path = VIDEOS / SESSIONS[args.session][1] if SESSIONS[args.session][1] else None
EVENTS: list[dict] = []
T0 = time.monotonic()


class DemoDialogs(A.QtDialogs):
    def ask_open_video(self) -> Path | None:
        return video_path

    def ask_open_subtitle(self) -> Path | None:
        return srt_path

    def ask_save_csv(self, default_name: str) -> Path | None:
        return EXPORT_DIR / default_name


# ----- 커서: 접근성 권한 없이 옮길 수 있는 CGWarpMouseCursorPosition -----


class CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


cg = None
if not args.dry:
    cg = ctypes.CDLL(ctypes.util.find_library("CoreGraphics"))
    cg.CGWarpMouseCursorPosition.argtypes = [CGPoint]


def warp(x: float, y: float) -> None:
    if cg is not None:
        cg.CGWarpMouseCursorPosition(CGPoint(x, y))


app = QApplication(sys.argv)
app.setApplicationName(A.APP_NAME)
A.theme.apply(app)
assert "app_src" in barrierfree.__file__, f"릴리스 코드가 아니다: {barrierfree.__file__}"

data_dir = A.default_data_dir()
assert str(OUT.parent.parent) in str(data_dir), f"BARRIERFREE_DATA_DIR를 지정해야 한다: {data_dir}"
data_dir.mkdir(parents=True, exist_ok=True)
(data_dir / "settings.json").write_text(
    json.dumps({"whisper_model": None, "model_dir": MODELS, "subtitle_region_ratio": 0.25})
)
dialogs = DemoDialogs()
A.configure_logging(data_dir)
assert A.ensure_ffmpeg(dialogs)
lock = A.acquire_data_lock(data_dir)
holder: list = []
services = A.build_services(
    data_dir, dialogs, parent_window=lambda: holder[0] if holder else None,
    repair_database=lock is not None,
)
window = A.MainWindow(services)
holder.append(window)
if not args.dry:
    window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
window.setGeometry(WIN_X, WIN_Y, WIN_W, WIN_H)
window.show()
window.raise_()
window.activateWindow()

reg, rev = window.register_page, window.review_page
recorder: subprocess.Popen | None = None
flash_at = T0


# ----- 기록 -----


def rect_of(widget: QWidget, local=None) -> list[int]:
    """창 안쪽 좌표(논리 px)의 [x, y, w, h]."""
    r = local if local is not None else widget.rect()
    top_left = widget.mapToGlobal(r.topLeft()) - window.mapToGlobal(QPoint(0, 0))
    return [top_left.x(), top_left.y(), r.width(), r.height()]


def mark(name: str, **extra) -> None:
    t = round(time.monotonic() - flash_at, 3)
    EVENTS.append({"t": t, "name": name, **extra})
    print(f"[{t:8.2f}] {name} {extra if extra else ''}", flush=True)
    if args.dry:
        shots = OUT / "dry"
        shots.mkdir(exist_ok=True)
        window.grab().save(str(shots / f"{len(EVENTS):02d}-{name.replace(':', '-')}.png"))


def review_rects() -> dict:
    rects = {
        "player": rect_of(rev.player.video_widget),
        "timeline": rect_of(rev.timeline),
        "tabs": rect_of(rev.tabs),
        "table": rect_of(rev.table_view),
        "detail": rect_of(rev.detail_scroll),
        "export": rect_of(rev.export_menu_button),
    }
    for key, widget in (
        ("value_row", rev.value_row), ("suggestion", rev.suggestion_panel),
        ("confirm", rev.confirm_button), ("status", rev.status_label),
        ("copy", rev.suggestion_panel.copy_button),
    ):
        if widget.isVisible():
            rects[key] = rect_of(widget)
    return rects


# ----- 조작(제너레이터: yield 는 밀리초 대기) -----


def move_to(widget: QWidget, point: QPoint | None = None, ms: int = 650):
    target = widget.mapToGlobal(point if point is not None else widget.rect().center())
    start = QCursor.pos()
    steps = max(1, ms // 16)
    for i in range(1, steps + 1):
        k = i / steps
        k = k * k * (3 - 2 * k)  # 부드럽게 출발하고 멈춘다
        warp(start.x() + (target.x() - start.x()) * k, start.y() + (target.y() - start.y()) * k)
        yield 16


def click(widget: QWidget, name: str, point: QPoint | None = None, move_ms: int = 650):
    local = point if point is not None else widget.rect().center()
    yield from move_to(widget, local, move_ms)
    yield 250
    pos = widget.mapToGlobal(local) - window.mapToGlobal(QPoint(0, 0))
    mark(f"click:{name}", pos=[pos.x(), pos.y()], rect=rect_of(widget))
    # 눌러서 모달 창·메뉴가 뜨면 click이 막히므로 다음 이벤트 루프에서 누른다
    QTimer.singleShot(0, lambda: QTest.mouseClick(
        widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, local))
    yield 350


def wait_for(predicate, what: str, timeout_s: float = 420):
    start = time.monotonic()
    while not predicate():
        if time.monotonic() - start > timeout_s:
            raise TimeoutError(what)
        yield 200


def smooth_scroll(bar, target: int, ms: int = 900):
    start = bar.value()
    target = max(bar.minimum(), min(bar.maximum(), target))
    steps = max(1, ms // 33)
    for i in range(1, steps + 1):
        k = i / steps
        k = k * k * (3 - 2 * k)
        bar.setValue(round(start + (target - start) * k))
        yield 33


def timeline_point(issue_id: str) -> QPoint:
    canvas = rev.timeline.canvas
    for row, track in enumerate(canvas.tracks):
        for span in track.spans:
            if span.issue_id == issue_id:
                return canvas.span_rect(row, span).center().toPoint()
    raise LookupError(issue_id)


def sorted_issues() -> list:
    return sorted(window._review_state.issues, key=lambda i: (i.start_s, i.end_s))


def dump_issues() -> None:
    state = window._review_state
    (OUT / "issues.json").write_text(json.dumps(
        [dataclasses.asdict(i) for i in state.issues], ensure_ascii=False, indent=1, default=str))
    (OUT / "notices.json").write_text(json.dumps(
        {"notices": list(state.notices()), "notes": [dataclasses.asdict(n) for n in state.notes()]},
        ensure_ascii=False, indent=1, default=str))


def row_point(row: int) -> QPoint:
    table = rev.table_view
    return QPoint(int(table.viewport().width() * 0.45),
                  table.rowViewportPosition(row) + table.rowHeight(row) // 2)


# ----- 흐름 -----


def register_and_analyze():
    mark("register_empty", button=rect_of(reg.video_button))
    yield 2500
    yield from click(reg.video_button, "video")
    yield 1800
    mark("register_video")
    if srt_path is not None:
        yield from click(reg.subtitle_button, "subtitle")
        yield 2000
        mark("register_srt", start=rect_of(reg.start_button))
    else:
        yield 1500
    yield from click(reg.start_button, "start")
    mark("analysis_start")
    yield 1500
    if srt_path is None:
        yield from wait_for(
            lambda: isinstance(QApplication.activeModalWidget(), RegionDialog), "region dialog")
        yield 800
        dialog = QApplication.activeModalWidget()
        mark("region_dialog", dialog=rect_of(dialog), text=dialog.summary_label.text(),
             choice=("confirm" if dialog.confirm_radio.isChecked() else
                     "none" if dialog.none_radio.isChecked() else "adjust"))
        yield 4000
        ok = dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok)
        yield from click(ok, "region_ok")
        mark("region_closed")
    yield from wait_for(lambda: window.stack.currentWidget() is rev, "analysis")
    mark("analysis_done")
    yield 2500
    dump_issues()
    issues = sorted_issues()
    mark("review_loaded", rects=review_rects(),
         issues=[{"kind": str(i.kind), "start": i.start_s, "end": i.end_s} for i in issues])
    yield 3000


def session_a():
    yield from register_and_analyze()
    issues = sorted_issues()
    amount = next((i for i in issues if "VALUE_MISMATCH" in str(i.kind)), None)
    other = next((i for i in issues if "SCREEN_ONLY" in str(i.kind)), None)
    if amount is None or other is None:
        raise LookupError("기대한 후보가 없다: " + ", ".join(str(i.kind) for i in issues))
    canvas = rev.timeline.canvas

    # 타임라인을 따라 훑고, 금액 후보 막대를 눌러 이동한다
    yield from move_to(canvas, QPoint(int(canvas.x_for(2)), int(canvas.height() * 0.2)), 900)
    mark("timeline_hover", rects=review_rects())
    yield from move_to(canvas, QPoint(int(canvas.x_for(58)), int(canvas.height() * 0.45)), 3200)
    yield 600
    yield from click(canvas, "timeline_candidate", timeline_point(amount.id), 1200)
    yield 1500
    mark("amount_selected", rects=review_rects())
    yield 4500

    # 원본을 재생해 확인한다(앱의 재생 버튼)
    yield from click(rev.player.play_button, "play")
    yield 4200
    yield from click(rev.player.play_button, "pause", move_ms=80)
    yield 600
    mark("amount_checked", rects=review_rects())
    yield 3500

    # 대조 보기
    bar_widget = rev.tabs.tabBar()
    yield from click(bar_widget, "tab_compare", bar_widget.tabRect(1).center())
    yield 1500
    browser = rev.compare_view.findChild(QTextBrowser)
    scrollbar = browser.verticalScrollBar()
    mark("compare_open", rects=review_rects(), browser=rect_of(browser), scroll=scrollbar.value())
    yield 2500
    document = browser.document()
    target = None
    block = document.begin()
    while block.isValid():
        text = block.text()
        match = re.match(r"\s*(\d\d):(\d\d)~(\d\d):(\d\d)", text)
        if match:
            start = int(match[1]) * 60 + int(match[2])
            end = int(match[3]) * 60 + int(match[4])
            if start <= amount.start_s + 1 < end + 1:
                target = int(document.documentLayout().blockBoundingRect(block).top())
                break
        block = block.next()
    mark("compare_target", y=target)
    yield from move_to(browser)
    if target is not None:
        yield from smooth_scroll(scrollbar, target - 8, 1600)
    yield 800
    mark("compare_amount", rects=review_rects(), browser=rect_of(browser), scroll=scrollbar.value())
    yield 5000
    yield from click(bar_widget, "tab_list", bar_widget.tabRect(0).center())
    yield 1500

    # 사람이 판단해 확정한다
    mark("before_confirm", rects=review_rects())
    yield 1000
    yield from click(rev.confirm_button, "confirm")
    yield 1200
    mark("confirmed", rects=review_rects(), status=rev.status_label.text())
    yield 3000

    # 문구 후보가 있는 후보
    row = next(r for r in range(rev.table_view.model().rowCount())
               if r != rev.table_view.currentIndex().row())
    yield from click(rev.table_view.viewport(), "card_other", row_point(row))
    yield 1500
    mark("other_selected", rects=review_rects(), phrase=rev.suggestion_panel.editor.toPlainText(),
         title=rev.suggestion_panel.title_label.text())
    yield 2500
    if not rev.suggestion_panel.editor.isVisible():
        raise LookupError("문구 후보가 생성되지 않았다: " + rev.suggestion_panel.title_label.text())
    scroll_area = rev.detail_scroll
    inner = scroll_area.widget()
    panel_top = rev.suggestion_panel.mapTo(inner, QPoint(0, 0)).y()
    yield from move_to(scroll_area.viewport())
    yield from smooth_scroll(scroll_area.verticalScrollBar(), panel_top - 8, 1200)
    yield 600
    mark("suggestion", rects=review_rects(), phrase=rev.suggestion_panel.editor.toPlainText(),
         title=rev.suggestion_panel.title_label.text(),
         guidance=rev.suggestion_panel.guidance_label.text())
    yield 4000
    clipboard = QApplication.clipboard()
    saved_clipboard = clipboard.text()
    yield from click(rev.suggestion_panel.copy_button, "copy_phrase")
    yield 1500
    mark("copied", rects=review_rects(), clipboard=clipboard.text())
    clipboard.setText(saved_clipboard)  # 사용자의 클립보드를 돌려놓는다
    yield 2000

    # CSV 내보내기
    yield from click(rev.export_menu_button, "export_menu")
    yield from wait_for(lambda: isinstance(QApplication.activePopupWidget(), QMenu), "menu", 10)
    yield 900
    menu = QApplication.activePopupWidget()
    action_rect = menu.actionGeometry(rev.export_action)
    mark("export_menu_open", menu=rect_of(menu))
    yield from move_to(menu, action_rect.center())
    menu.setActiveAction(rev.export_action)
    yield 700
    yield from click(menu, "export_csv", action_rect.center(), 80)
    yield from wait_for(lambda: isinstance(QApplication.activeModalWidget(), QMessageBox),
                        "export info", 15)
    yield 600
    box = QApplication.activeModalWidget()
    mark("export_done", box=rect_of(box), text=box.text())
    yield 3500
    yield from click(box.buttons()[0], "export_ok")
    yield 2000
    mark("end", rects=review_rects())


def session_b():
    yield from register_and_analyze()
    yield from click(rev.table_view.viewport(), "card_first", row_point(0))
    yield 1500
    mark("first_selected", rects=review_rects())
    yield 6000
    mark("end", rects=review_rects())


def session_c():
    yield from register_and_analyze()
    mark("banner", rects=review_rects(), notices=list(window._review_state.notices()),
         notices_rect=rect_of(rev.notices))
    yield 1500
    yield from click(rev.table_view.viewport(), "card_first", row_point(0))
    yield 1500
    mark("first_selected", rects=review_rects())
    yield 7000
    mark("end", rects=review_rects())


def start_recorder() -> subprocess.Popen:
    listing = subprocess.run(
        ["ffmpeg", "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
        capture_output=True, text=True).stderr
    device = re.search(r"\[(\d+)\] Capture screen 0", listing)[1]
    geo = window.geometry()
    scale = int(window.devicePixelRatioF())
    crop = f"crop={geo.width() * scale}:{geo.height() * scale}:{geo.x() * scale}:{geo.y() * scale}"
    mark("recorder", crop=crop, device=device, scale=scale,
         window=[geo.x(), geo.y(), geo.width(), geo.height()])
    log = open(OUT / "ffmpeg.log", "w")
    return subprocess.Popen(
        ["ffmpeg", "-y", "-hide_banner", "-f", "avfoundation", "-framerate", "30",
         "-capture_cursor", "1", "-pixel_format", "uyvy422", "-i", f"{device}:none",
         "-vf", f"{crop},fps=30", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12",
         "-pix_fmt", "yuv420p", str(OUT / "screen.mp4")],
        stdin=subprocess.PIPE, stdout=log, stderr=log)


def whole():
    global recorder, flash_at
    yield 2000
    if not args.dry:
        recorder = start_recorder()
        warp(WIN_X + WIN_W * 0.6, WIN_Y + WIN_H * 0.8)
        yield 2500
        # 녹화 시각과 기록 시각을 맞추는 표시(잘라 낸다)
        flash = QWidget(window)
        flash.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        flash.setStyleSheet("background:#ff00ff;")
        flash.setGeometry(window.rect())
        flash.show()
        flash.raise_()
        flash_at = time.monotonic()
        mark("sync_flash")
        yield 500
        flash.hide()
        yield 800
    yield from {"a": session_a, "b": session_b, "c": session_c}[args.session]()
    yield 1000


def finish(code: int) -> None:
    (OUT / "events.json").write_text(json.dumps(EVENTS, ensure_ascii=False, indent=1, default=str))
    if recorder is not None and recorder.poll() is None:
        recorder.communicate(b"q", timeout=60)
    app.exit(code)


runner = whole()


def step() -> None:
    try:
        delay = next(runner)
    except StopIteration:
        finish(0)
        return
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        window.grab().save(str(OUT / "failure.png"))
        finish(1)
        return
    QTimer.singleShot(delay, step)


QTimer.singleShot(500, step)
code = app.exec()
if recorder is not None and recorder.poll() is None:
    recorder.kill()
services.repo.close_all()
if lock is not None:
    lock.unlock()
sys.exit(code)
