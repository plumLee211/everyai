"""산출물 검증. 실패가 하나라도 있으면 종료 코드 1.

사용: python3 scripts/verify.py
검사 항목
 1. 오류 정답 대조: normal과 error 데이터의 모든 차이 = injected_errors.json의 changed 항목(빠짐·추가 없음)
 2. 빌드 문구: 변형본별 화면 문자가 빌드된 HTML에 그대로 있고, 오류본에 정상값이 섞여 들어가지 않았는지
 3. SRT: 번호 연속, 시작<끝, 겹침 없음, 영상 길이 이내, 원문이 subtitles.json과 같음
 4. 타이밍: 자막 구간이 해당 음성 구간 근처에 있고, 음성이 장면 안에서 끝나는지
 5. MP4: 1920×1080, 30fps, 길이, 오디오 트랙 유무
"""

from __future__ import annotations

import html
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FINAL = ROOT / "out" / "final"
A = "a_digital_edu"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))


def load(video: str, name: str):
    return json.loads((ROOT / "data" / video / name).read_text())


def data_diffs() -> set[tuple]:
    diffs = set()
    screen = load(A, "screen_text.json")
    for k in screen["normal"]:
        if screen["normal"][k] != screen["error"][k]:
            diffs.add(("screen", k, screen["normal"][k], screen["error"][k]))
    nar = load(A, "narration.json")
    for k in nar["normal"]:
        if nar["normal"][k]["text"] != nar["error"][k]["text"]:
            diffs.add(("voice", k, nar["normal"][k]["text"], nar["error"][k]["text"]))
        if (nar["normal"][k]["text"] == nar["error"][k]["text"]) != (nar["normal"][k]["tts"] == nar["error"][k]["tts"]):
            check(f"narration {k}: text와 tts가 함께 바뀜", False, "표기와 읽기형 중 하나만 바뀌었다")
    subs = load(A, "subtitles.json")
    for k in subs["normal"]:
        n = [c["text"] for c in subs["normal"][k]]
        e = [c["text"] for c in subs["error"][k]]
        if n == e:
            continue
        if len(n) == len(e) and sum(a != b for a, b in zip(n, e)) == 1:
            i = next(i for i, (a, b) in enumerate(zip(n, e)) if a != b)
            diffs.add(("subtitle", f"{k}[{i}]", n[i], e[i]))
        else:
            diffs.add(("subtitle", k, " / ".join(n), " / ".join(e)))
    return diffs


def check_answer_key() -> None:
    expected = set()
    for err in load(A, "injected_errors.json")["errors"]:
        for c in err["changed"]:
            expected.add((c["channel"], c["key"], c["normal"], c["error"]))
    actual = data_diffs()
    check("정답 대조: 데이터 차이가 모두 정답에 기록됨", not (actual - expected), str(sorted(actual - expected)))
    check("정답 대조: 정답의 항목이 모두 데이터에 있음", not (expected - actual), str(sorted(expected - actual)))


def built_text(variant: str) -> str:
    d = ROOT / "build" / f"{A}_{variant}"
    return "\n".join(p.read_text() for p in sorted(d.rglob("*.html")))


def check_build_text() -> None:
    screen = load(A, "screen_text.json")
    for variant in ("normal", "error"):
        text = built_text(variant)
        missing = [k for k, v in screen[variant].items() if v and html.escape(v) not in text]
        check(f"빌드 문구({variant}): 화면 문자 전부 포함", not missing, str(missing))
    # 화면 안내 문자만 본다. 하단 발화 자막(captions.html)은 음성·자막 채널이라 정상값이 그대로 있는 것이 맞다.
    err_dir = ROOT / "build" / f"{A}_error"
    err_text = "\n".join(p.read_text() for p in sorted(err_dir.rglob("*.html")) if p.name != "captions.html")
    leaked = []
    for err in load(A, "injected_errors.json")["errors"]:
        for c in err["changed"]:
            if c["channel"] == "screen" and c["normal"] and html.escape(c["normal"]) in err_text:
                leaked.append(c["normal"])
    check("빌드 문구(error): 오류 위치에 정상값이 남아 있지 않음", not leaked, str(leaked))
    b = load("b_culture_event", "screen_text.json")
    for variant in ("music", "silent"):
        d = ROOT / "build" / f"b_culture_event_{variant}"
        text = "\n".join(p.read_text() for p in d.rglob("*.html"))
        vals = dict(b["default"]); vals.update(b.get("variant_overrides", {}).get(variant, {}))
        missing = [k for k, v in vals.items() if v and html.escape(v) not in text]
        check(f"빌드 문구(B {variant}): 화면 문자 전부 포함", not missing, str(missing))


def parse_srt(path: Path) -> list[dict]:
    blocks = path.read_text(encoding="utf-8").strip().split("\n\n")
    cues = []
    for b in blocks:
        lines = b.split("\n")
        m = re.match(r"(\d+):(\d+):(\d+),(\d+) --> (\d+):(\d+):(\d+),(\d+)", lines[1])
        g = list(map(int, m.groups()))
        cues.append({"n": int(lines[0]), "start": g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000,
                     "end": g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000, "text": "\n".join(lines[2:])})
    return cues


def probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                         check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def check_srt_and_timing() -> None:
    timing = load(A, "timing.json")
    subs = load(A, "subtitles.json")
    scenes = {s["id"]: s for s in load(A, "scenes.json")["scenes"]}
    line_scene = {s["line"]: s["id"] for s in scenes.values()}
    tscene = {s["id"]: s for s in timing["scenes"]}
    for variant in ("normal", "error"):
        srt = FINAL / f"A_digital_edu_{variant}.srt"
        if not srt.exists():
            check(f"SRT({variant}) 존재", False, str(srt)); continue
        cues = parse_srt(srt)
        nums_ok = [c["n"] for c in cues] == list(range(1, len(cues) + 1))
        order_ok = all(c["start"] < c["end"] for c in cues)
        overlap = [cues[i]["n"] for i in range(1, len(cues)) if cues[i]["start"] < cues[i - 1]["end"]]
        within = all(c["end"] <= timing["total"] for c in cues)
        expected_texts = [c["text"] for line in subs[variant].values() for c in line]
        check(f"SRT({variant}): 번호 연속", nums_ok)
        check(f"SRT({variant}): 시작<끝", order_ok)
        check(f"SRT({variant}): 겹침 없음", not overlap, str(overlap))
        check(f"SRT({variant}): 영상 길이 이내", within)
        check(f"SRT({variant}): 원문 = subtitles.json", [c["text"] for c in cues] == expected_texts)
        # 자막 구간은 그 줄의 음성 구간 안팎 0.7초 안에 있어야 한다.
        built = json.loads((ROOT / "build" / f"{A}_{variant}" / "cues.json").read_text())
        far = []
        for c in built:
            sc = tscene[line_scene[c["line"]]]
            vs, ve = sc["voice_start"], sc["voice_start"] + sc["voice_duration"][variant]
            if c["start"] < vs - 0.3 or c["end"] > ve + 0.7 or c["end"] > sc["start"] + sc["duration"]:
                far.append((c["line"], c["index"], c["start"], c["end"], vs, ve))
        check(f"타이밍({variant}): 자막이 음성 구간과 맞음", not far, str(far))
    late = [s["id"] for s in timing["scenes"]
            if s["voice_start"] + max(s["voice_duration"].values()) > s["start"] + s["duration"] - 0.5]
    check("타이밍: 음성이 장면 끝 0.5초 전에 끝남", not late, str(late))


def check_mp4() -> None:
    timing = load(A, "timing.json")
    b_total = sum(s["duration"] for s in load("b_culture_event", "scenes.json")["scenes"])
    spec = {
        "A_digital_edu_normal.mp4": (timing["total"], True),
        "A_digital_edu_error.mp4": (timing["total"], True),
        "B_culture_event_music.mp4": (b_total, True),
        "B_culture_event_silent.mp4": (b_total, False),
    }
    for name, (dur, has_audio) in spec.items():
        p = FINAL / name
        if not p.exists():
            check(f"MP4 {name} 존재", False); continue
        info = probe(p)
        v = [s for s in info["streams"] if s["codec_type"] == "video"]
        a = [s for s in info["streams"] if s["codec_type"] == "audio"]
        fps = v[0]["r_frame_rate"] if v else "?"
        real = float(info["format"]["duration"])
        check(f"MP4 {name}: 1920×1080", bool(v) and v[0]["width"] == 1920 and v[0]["height"] == 1080)
        check(f"MP4 {name}: 30fps", fps in ("30/1", "30000/1000"), fps)
        check(f"MP4 {name}: 길이 {dur:.2f}s ±0.1", abs(real - dur) <= 0.1, f"{real:.3f}s")
        check(f"MP4 {name}: 오디오 트랙 {'있음' if has_audio else '없음'}", bool(a) == has_audio, f"{len(a)} audio stream(s)")
    a_dur = float(probe(FINAL / "A_digital_edu_normal.mp4")["format"]["duration"]) if (FINAL / "A_digital_edu_normal.mp4").exists() else 0
    check("A 길이 60~70초", 60 <= a_dur <= 70, f"{a_dur:.2f}s")
    check("B 길이 30~40초", 30 <= b_total <= 40, f"{b_total:.2f}s")


def main() -> None:
    check_answer_key()
    check_build_text()
    check_srt_and_timing()
    check_mp4()
    bad = [r for r in results if not r[1]]
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail and not ok else (f"  ({detail})" if detail else "")))
    print(f"\n{len(results) - len(bad)}/{len(results)} passed")
    out = ROOT / "out" / "reports"; out.mkdir(parents=True, exist_ok=True)
    (out / "verify.json").write_text(json.dumps([{"check": n, "ok": o, "detail": d} for n, o, d in results],
                                                ensure_ascii=False, indent=2))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
