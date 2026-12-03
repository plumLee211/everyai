"""데이터와 타이밍에서 docs/storyboard.md, docs/injected_errors.md를 만든다(손으로 고치지 않는다).

사용: python3 scripts/make_docs.py   (build/ 아래 cues.json이 있어야 자막 시각이 채워진다)
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
A, B = "a_digital_edu", "b_culture_event"


def load(video: str, name: str):
    return json.loads((ROOT / "data" / video / name).read_text())


def ts(t: float) -> str:
    m, s = divmod(t, 60)
    return f"{int(m):02d}:{s:05.2f}"


def cell(s: str) -> str:
    return (s or "—").replace("|", "\\|").replace("\n", " ")


def storyboard() -> str:
    scenes = load(A, "scenes.json")["scenes"]
    timing = {s["id"]: s for s in load(A, "timing.json")["scenes"]}
    total = load(A, "timing.json")["total"]
    screen = load(A, "screen_text.json")
    nar = load(A, "narration.json")
    subs = load(A, "subtitles.json")
    out = ["# 장면별 스토리보드", "",
           "이 문서는 `scripts/make_docs.py`가 `data/`에서 만든다. 문구를 바꾸려면 데이터 파일을 고친 뒤 다시 만든다.", "",
           f"## A. 주민 디지털 교육 프로그램 안내 (1920×1080, 30fps, {total:.1f}초)", "",
           "가상 기관 `새봄구 디지털배움센터`의 `스마트폰 첫걸음 교실` 안내. 상단~중단은 화면 안내 문자, 하단 띠는 발화 자막(외부 SRT와 같은 원문).",
           "정상본(normal)과 오류 삽입본(error)은 같은 장면·디자인·시각을 쓴다. 굵게 표시한 칸이 두 변형본이 다른 곳이다.", ""]
    for sc in scenes:
        t = timing[sc["id"]]
        out += [f"### {sc['id']} {sc['name']} — {ts(t['start'])}~{ts(t['start'] + t['duration'])} (사례 {sc['case']}, 레이아웃 `{sc['layout']}`)", ""]
        out += ["| 채널 | 정상본 | 오류 삽입본 |", "|---|---|---|"]
        for k in [k for k in screen["normal"] if k.startswith(sc["id"] + ".")]:
            n, e = screen["normal"][k], screen["error"][k]
            mark = "**" if n != e else ""
            out.append(f"| 화면 `{k}` | {mark}{cell(n)}{mark} | {mark}{cell(e)}{mark} |")
        line = sc["line"]
        n, e = nar["normal"][line]["text"], nar["error"][line]["text"]
        mark = "**" if n != e else ""
        out.append(f"| 음성 `{line}` | {mark}{cell(n)}{mark} | {mark}{cell(e)}{mark} |")
        n = " / ".join(c["text"] for c in subs["normal"][line]); e = " / ".join(c["text"] for c in subs["error"][line])
        mark = "**" if n != e else ""
        out.append(f"| 자막 `{line}` | {mark}{cell(n)}{mark} | {mark}{cell(e)}{mark} |")
        out.append(f"| TTS 읽기형 | {cell(nar['normal'][line]['tts'])} | {cell(nar['error'][line]['tts'])} |")
        out.append("")
    bsc = load(B, "scenes.json")["scenes"]
    bs = load(B, "screen_text.json")
    total_b = sum(s["duration"] for s in bsc)
    out += [f"## B. 지역 문화행사 안내 (1920×1080, 30fps, {total_b:.1f}초)", "",
            "화면 안내 문자와 가사 없는 배경음악만 있다. 내레이션과 외부 자막은 없다. 무음본은 같은 화면에 오디오 트랙이 없다.", "",
            "| 장면 | 시각 | 화면 문자 |", "|---|---|---|"]
    cursor = 0.0
    for sc in bsc:
        texts = " / ".join(v for k, v in bs["default"].items() if k.startswith(sc["id"] + ".") and v)
        out.append(f"| {sc['id']} {sc['name']} | {ts(cursor)}~{ts(cursor + sc['duration'])} | {cell(texts)} |")
        cursor += sc["duration"]
    out += ["", "무음본(silent)에서는 음악을 쓰지 않으므로 b6의 음악 출처 문구를 표시하지 않는다.", ""]
    return "\n".join(out)


def errors_doc() -> str:
    inj = load(A, "injected_errors.json")
    timing = {s["id"]: s for s in load(A, "timing.json")["scenes"]}
    cues_path = ROOT / "build" / f"{A}_error" / "cues.json"
    cues = json.loads(cues_path.read_text()) if cues_path.exists() else []
    out = ["# 의도적으로 삽입한 오류 목록 (영상 A 오류 삽입본)", "",
           "원본 데이터: `data/a_digital_edu/injected_errors.json`. 이 문서는 `scripts/make_docs.py`가 만든다.",
           "`scripts/verify.py`는 정상본과 오류본 데이터의 모든 차이가 아래 목록과 정확히 같은지 확인한다.", "",
           "| ID | 사례 | 장면·시각 | 종류 | 바뀐 채널 | 정상값 | 삽입값 | 그대로 둔 채널 | 예상 탐지 |", "|---|---|---|---|---|---|---|---|---|"]
    for e in inj["errors"]:
        t = timing[e["scene"]]
        for c in e["changed"]:
            when = f"{e['scene']} {ts(t['start'])}~{ts(t['start'] + t['duration'])}"
            if c["channel"] == "subtitle":
                line = c["key"].split("[")[0]
                idx = int(c["key"].split("[")[1][:-1]) if "[" in c["key"] else None
                hit = [q for q in cues if q["line"] == line and (idx is None or q["index"] == idx)]
                if hit:
                    when += f" (자막 {ts(hit[0]['start'])}~{ts(hit[-1]['end'])})"
            keep = ", ".join(f"{k}: {v}" for k, v in e["unchanged_channels"].items())
            out.append(f"| {e['id']} | {e['case']} | {when} | {e['kind']} | {c['channel']} `{c['key']}` | {cell(c['normal'])} | {cell(c['error'])} | {cell(keep)} | {cell(e['expected_detection'])} |")
    out += ["", "## 대조군(오류 없음)", "", "| 사례 | 장면 | 종류 | 기대 |", "|---|---|---|---|"]
    for c in inj["controls"]:
        out.append(f"| {c['case']} | {c['scene']} | {c['kind']} | {c['expect']} |")
    out += ["", "예상 탐지는 Video Teum 기능 정의서를 읽고 적은 예상이다. 실제 분석 결과는 `docs/analysis_results.md`에 따로 적는다.", ""]
    return "\n".join(out)


def main() -> None:
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "storyboard.md").write_text(storyboard())
    (ROOT / "docs" / "injected_errors.md").write_text(errors_doc())
    print("docs/storyboard.md, docs/injected_errors.md")


if __name__ == "__main__":
    main()
