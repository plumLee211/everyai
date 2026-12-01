"""UI 시안(Figma "배리어프리 영상 AI 점검 도구 - UI 초안")의 색·글꼴·공통 위젯 스타일.

색은 시안 PNG에서 읽은 근사값이다(Figma 변수는 MCP 호출 한도로 읽지 못했다). 시안의 토큰을 받으면
`COLORS`만 바꾸면 된다. 위젯은 객체 이름(`objectName`)과 동적 속성(`variant`, `tone`)으로 스타일을
고르므로, 화면 코드에는 색이 직접 나오지 않는다.
"""

from __future__ import annotations

from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication, QFrame, QLabel, QSizePolicy, QVBoxLayout, QWidget

COLORS = {
    "primary": "#2F5BD0",
    "primary_hover": "#274CB0",
    "primary_weak": "#E8EEFC",
    "text": "#1D2433",
    "muted": "#5F6677",
    "faint": "#8A91A3",
    "border": "#E4E7EE",
    "surface": "#FFFFFF",
    "app_bg": "#F5F6FA",
    "sidebar_bg": "#F8F9FC",
    "tile_bg": "#F8F9FC",
    "info_bg": "#E8EEFC",
    "info_fg": "#2F5BD0",
    "success_bg": "#E4F4EA",
    "success_fg": "#2C7A4B",
    "warn_bg": "#FFF3D1",
    "warn_fg": "#8A5A00",
    "danger_bg": "#FDE8E8",
    "danger_fg": "#B83A3A",
    "neutral_bg": "#EEF0F5",
    "neutral_fg": "#4A5164",
    "player_bg": "#1B1E26",
    "player_fg": "#F2F4F8",
}

FONT_FAMILY = '"Apple SD Gothic Neo", "Malgun Gothic", "Segoe UI", sans-serif'

TONES = ("success", "warn", "danger", "info", "neutral")


def palette() -> QPalette:
    """Qt의 기본 색. 정하지 않으면 시스템의 다크 모드 색이 쓰여, 스타일시트가 칠하지 않는 곳에서
    어두운 배경에 어두운 글자가 된다. 이 앱의 색은 밝은 화면 한 벌뿐이다."""
    c = COLORS
    role, group = QPalette.ColorRole, QPalette.ColorGroup
    result = QPalette()
    for target, name in (
        (role.Window, "app_bg"), (role.WindowText, "text"),
        (role.Base, "surface"), (role.AlternateBase, "tile_bg"), (role.Text, "text"),
        (role.Button, "surface"), (role.ButtonText, "text"), (role.BrightText, "surface"),
        (role.ToolTipBase, "surface"), (role.ToolTipText, "text"),
        (role.PlaceholderText, "muted"),
        (role.Highlight, "primary"), (role.HighlightedText, "surface"),
        (role.Link, "primary"), (role.LinkVisited, "primary_hover"),
        (role.Light, "surface"), (role.Midlight, "neutral_bg"), (role.Mid, "border"),
        (role.Dark, "faint"), (role.Shadow, "muted"),
    ):
        result.setColor(target, QColor(c[name]))
    for target in (role.WindowText, role.Text, role.ButtonText):
        result.setColor(group.Disabled, target, QColor(c["faint"]))
    return result


def apply(app: QApplication) -> None:
    """앱의 모양을 입힌다. 시스템이 다크 모드여도 같은 색이 나온다."""
    app.setStyle("Fusion")  # 시안 스타일시트가 플랫폼 기본 모양에 가려지지 않게 한다
    app.setPalette(palette())
    app.setStyleSheet(stylesheet())


def stylesheet() -> str:
    c = COLORS
    return f"""
* {{ font-family: {FONT_FAMILY}; font-size: 13px; color: {c["text"]}; }}
QMainWindow, QDialog {{ background: {c["app_bg"]}; }}
QToolTip {{ background: {c["text"]}; color: {c["surface"]}; border: 0; padding: 4px 6px; }}

/* ---- 헤더·사이드바 ---- */
#AppHeader {{ background: {c["surface"]}; border-bottom: 1px solid {c["border"]}; }}
#Brand {{ color: {c["primary"]}; font-size: 18px; font-weight: 700; }}
#WorkTitle {{ font-size: 14px; font-weight: 600; }}
#Sidebar {{ background: {c["sidebar_bg"]}; border-right: 1px solid {c["border"]}; }}
#Sidebar QLabel#SidebarSection {{ color: {c["muted"]}; font-size: 12px; }}
#Sidebar QFrame#SidebarDivider {{ background: {c["border"]}; max-height: 1px; border: 0; }}
#Sidebar QPushButton {{
    text-align: left; border: 0; border-radius: 8px; padding: 9px 12px;
    background: transparent; color: {c["text"]}; font-weight: 500;
}}
#Sidebar QPushButton:hover {{ background: {c["neutral_bg"]}; }}
#Sidebar QPushButton[selected="true"] {{ background: {c["primary_weak"]}; color: {c["primary"]}; }}
#Sidebar QPushButton[recent="true"] {{ padding: 5px 12px; font-size: 12px; color: {c["muted"]}; }}
#Sidebar QPushButton:disabled {{ color: {c["faint"]}; }}
#Breadcrumb {{ color: {c["muted"]}; font-size: 12px; }}

/* ---- 카드·텍스트 ---- */
QFrame[card="true"] {{
    background: {c["surface"]}; border: 1px solid {c["border"]}; border-radius: 12px;
}}
QFrame[tile="true"] {{ background: {c["tile_bg"]}; border: 0; border-radius: 8px; }}
QFrame[tile="true"] QLabel {{ background: transparent; }}
QFrame[card="true"] QLabel {{ background: transparent; border: 0; }}
QLabel[role="title"] {{ font-size: 26px; font-weight: 700; }}
/* 글자 단계(자체 기준): 제목 18 · 영역 16 · 본문 14 · 보조 12. 12px 아래는 쓰지 않는다 */
QLabel[role="section"] {{ font-size: 16px; font-weight: 700; }}
QLabel[role="muted"] {{ color: {c["muted"]}; }}
QLabel[role="caption"] {{ color: {c["muted"]}; font-size: 12px; }}
QLabel[role="error"] {{ color: {c["danger_fg"]}; }}

QFrame[banner="info"] {{ background: {c["primary_weak"]}; border: 0; border-radius: 8px; }}
QFrame[banner="info"] QLabel {{ background: transparent; }}
QFrame[banner="warn"] {{ background: {c["warn_bg"]}; border: 0; border-radius: 8px; }}
QFrame[banner="warn"] QLabel {{ background: transparent; color: {c["warn_fg"]}; }}

/* ---- 칩(상태 표시) ---- */
QLabel[chip="true"] {{ border-radius: 6px; padding: 4px 8px; font-size: 12px; font-weight: 600; }}
QLabel[chip="true"][tone="success"] {{ background: {c["success_bg"]}; color: {c["success_fg"]}; }}
QLabel[chip="true"][tone="warn"] {{ background: {c["warn_bg"]}; color: {c["warn_fg"]}; }}
QLabel[chip="true"][tone="danger"] {{ background: {c["danger_bg"]}; color: {c["danger_fg"]}; }}
QLabel[chip="true"][tone="info"] {{ background: {c["primary_weak"]}; color: {c["primary"]}; }}
QLabel[chip="true"][tone="neutral"] {{ background: {c["neutral_bg"]}; color: {c["neutral_fg"]}; }}

/* ---- 버튼 ---- */
QPushButton {{
    background: {c["surface"]}; border: 1px solid {c["border"]}; border-radius: 8px;
    padding: 9px 18px; font-weight: 600;
}}
QPushButton:hover {{ background: {c["app_bg"]}; }}
QPushButton:disabled {{ color: {c["faint"]}; background: {c["neutral_bg"]}; }}
QPushButton[variant="primary"] {{ background: {c["primary"]}; border-color: {c["primary"]};
    color: {c["surface"]}; }}
QPushButton[variant="primary"]:hover {{ background: {c["primary_hover"]}; }}
QPushButton[variant="primary"]:disabled {{ background: #A9BBE8; border-color: #A9BBE8;
    color: {c["surface"]}; }}
QPushButton[variant="link"] {{ border: 0; background: transparent; color: {c["muted"]};
    padding: 4px 8px; font-weight: 500; }}
QPushButton[variant="link"]:hover {{ color: {c["primary"]}; background: transparent; }}
QPushButton:focus {{ border: 1px solid {c["primary"]}; }}
QPushButton[compact="true"] {{ padding: 3px 10px; border-radius: 6px; }}
QPushButton:checked {{ background: {c["primary_weak"]}; color: {c["primary"]}; }}

/* ---- 입력 ---- */
QLineEdit, QComboBox {{
    background: {c["surface"]}; border: 1px solid {c["border"]}; border-radius: 8px;
    padding: 7px 10px; min-height: 18px;
}}
QComboBox::drop-down {{ border: 0; width: 22px; }}
/* 키보드 초점이 어디 있는지 보이게 한다 */
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{ border: 1px solid {c["primary"]}; }}
QTabBar::tab:focus {{ color: {c["primary"]}; text-decoration: underline; }}
QComboBox QAbstractItemView {{ background: {c["surface"]}; border: 1px solid {c["border"]};
    selection-background-color: {c["primary_weak"]}; selection-color: {c["text"]}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px;
    border: 1px solid {c["faint"]}; background: {c["surface"]}; }}
QCheckBox::indicator:checked {{ background: {c["primary"]}; border-color: {c["primary"]}; }}

QProgressBar {{ background: {c["neutral_bg"]}; border: 0; border-radius: 6px; max-height: 12px;
    min-height: 12px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {c["primary"]}; border-radius: 6px; }}
QSlider::groove:horizontal {{ background: {c["neutral_bg"]}; height: 5px; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {c["primary"]}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {c["surface"]}; border: 2px solid {c["primary"]};
    width: 12px; margin: -5px 0; border-radius: 7px; }}

/* ---- 탭 ---- */
QTabWidget::pane {{ border: 0; }}
QTabBar::tab {{
    background: {c["neutral_bg"]}; color: {c["neutral_fg"]};
    border: 1px solid {c["border"]}; border-bottom: 2px solid {c["border"]};
    border-top-left-radius: 8px; border-top-right-radius: 8px;
    padding: 7px 16px; margin-right: 4px; font-weight: 600;
}}
QTabBar::tab:hover {{ color: {c["text"]}; }}
QTabBar::tab:selected {{
    background: {c["surface"]}; color: {c["primary"]}; border-bottom-color: {c["primary"]};
}}

/* ---- 문제 목록 ---- */
QTableView {{ background: transparent; border: 0; gridline-color: transparent;
    selection-background-color: {c["primary_weak"]}; selection-color: {c["text"]};
    alternate-background-color: transparent; outline: 0; }}
QTableView::item {{ padding: 8px 6px; border-bottom: 1px solid {c["border"]}; }}
QHeaderView::section {{ background: transparent; border: 0; color: {c["muted"]};
    font-size: 12px; padding: 4px 6px; }}

/* ---- 검수 화면 ---- */
#ReviewContent {{ background: transparent; }}
QScrollArea#ReviewScroll, QScrollArea#DetailScroll, QScrollArea#NoticeBox {{
    background: transparent; border: 0; }}
#DetailScrollBody {{ background: transparent; }}

/* ---- 분석 요약 팝오버 ---- */
#SummaryPopup {{ background: {c["surface"]}; border: 1px solid {c["border"]};
    border-radius: 10px; }}
#SummaryPopup QLabel {{ background: transparent; }}

/* ---- 메뉴 ---- */
QMenu {{ background: {c["surface"]}; border: 1px solid {c["border"]}; padding: 4px; }}
QMenu::item {{ padding: 8px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {c["primary_weak"]}; color: {c["text"]}; }}

/* ---- 스크롤바 ---- */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: #C5CAD6; border-radius: 4px; min-height: 32px;
    min-width: 32px; margin: 1px; }}
QScrollBar::handle:hover {{ background: {c["faint"]}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* ---- 플레이어 ---- */
#PlayerPanel {{ background: {c["player_bg"]}; border-radius: 12px; }}
#PlayerPanel QLabel {{ color: {c["player_fg"]}; background: transparent; }}
#PlayerPanel QPushButton {{ background: transparent; color: {c["player_fg"]};
    border: 1px solid #4A5064; padding: 5px 12px; }}
#PlayerPanel QPushButton:hover {{ background: #2A2F3C; }}
#PlayerPanel QSlider::groove:horizontal {{ background: #F2F4F8; }}

/* ---- 비교 상자(검수 상세) ---- */
QFrame[compare="speech"] {{ background: {c["tile_bg"]}; border: 0; border-radius: 8px; }}
QFrame[compare="subtitle"] {{ background: {c["primary_weak"]}; border: 0; border-radius: 8px; }}
QFrame[compare] QLabel {{ background: transparent; }}
/* 상세는 원문을 읽는 곳이라 글자를 조금 키운다 */
QFrame[detail="true"] QLabel {{ font-size: 14px; }}
QFrame[detail="true"] QLabel[role="section"] {{ font-size: 16px; }}
QFrame[detail="true"] QLabel[role="caption"] {{ font-size: 12px; }}
QFrame[detail="true"] QLabel[chip="true"] {{ font-size: 12px; }}

/* ---- OCR 영역 미리보기(분석 설정) ---- */
#OcrPreview {{ background: {c["player_bg"]}; border-radius: 8px; }}
"""


def set_tone(label: QLabel, tone: str) -> None:
    """칩의 색을 바꾼다(속성이 바뀌면 스타일을 다시 적용해야 한다)."""
    if tone not in TONES:
        raise ValueError(tone)
    label.setProperty("tone", tone)
    repolish(label)


def repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def chip(text: str, tone: str = "neutral") -> QLabel:
    label = QLabel(text)
    label.setProperty("chip", True)
    label.setProperty("tone", tone)
    return label


def role(label: QLabel, name: str) -> QLabel:
    """텍스트 역할(title/section/muted/caption/error)을 지정한다."""
    label.setProperty("role", name)
    return label


def shrinkable(label: QLabel) -> QLabel:
    """글의 길이가 배치의 최소 폭을 정하지 않게 한다(줄 바꿈을 켠 라벨은 높이로 늘어난다)."""
    policy = label.sizePolicy()
    policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
    label.setSizePolicy(policy)
    return label


def compact(button: QWidget) -> None:
    """좁은 패널 안의 작은 버튼."""
    button.setProperty("compact", True)


def primary(button: QWidget) -> None:
    button.setProperty("variant", "primary")


def link(button: QWidget) -> None:
    button.setProperty("variant", "link")


def card(margins: tuple[int, int, int, int] = (20, 20, 20, 20), spacing: int = 12) -> QFrame:
    """흰 배경의 둥근 카드. 안쪽은 `card.layout()`(세로)에 채운다."""
    frame = QFrame()
    frame.setProperty("card", True)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return frame


def tile() -> QFrame:
    frame = QFrame()
    frame.setProperty("tile", True)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(12, 12, 12, 12)
    layout.setSpacing(6)
    return frame


def banner(kind: str = "info") -> QFrame:
    frame = QFrame()
    frame.setProperty("banner", kind)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 12, 16, 12)
    layout.setSpacing(4)
    return frame
