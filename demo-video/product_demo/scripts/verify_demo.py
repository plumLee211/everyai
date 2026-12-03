"""최종 산출물 검증: MP4 규격·디코드, SRT, 음량, 화면에 적은 수치와 분석 결과의 일치.

사용: python3 product_demo/scripts/verify_demo.py
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

DEMO = Path(__file__).resolve().parent.parent
REPO = DEMO.parent
FINAL = DEMO / "out" / "final"
BUILD = DEMO / "build"
EVERYAI = Path(os.environ.get("EVERYAI", REPO.parent))  # 앱 저장소 루트

results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    results.append((bool(ok), name, detail))


def load(path: Path):
    return json.loads(path.read_text())


def probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                         check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def ffmpeg_log(*args: str) -> str:
    return subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *args], capture_output=True, text=True).stderr


def mean_db(path: Path, start: float, length: float) -> float:
    log = ffmpeg_log("-ss", str(start), "-t", str(length), "-i", str(path), "-af", "volumedetect", "-f", "null", "-")
    return float(re.search(r"mean_volume: (-?[\d.]+|-inf) dB", log)[1])


story = load(DEMO / "data" / "storyboard.json")
timeline = load(BUILD / "timeline.json")
total = timeline["total"]

# ----- MP4 -----
for name in ("video-teum-demo.mp4", "video-teum-demo_nocaption.mp4"):
    path = FINAL / name
    info = probe(path)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    audio = [s for s in info["streams"] if s["codec_type"] == "audio"]
    duration = float(info["format"]["duration"])
    check((video["width"], video["height"]) == (1920, 1080), f"{name}: 1920x1080")
    check(video["r_frame_rate"] == "30/1", f"{name}: 30fps", video["r_frame_rate"])
    check(video["codec_name"] == "h264" and video["pix_fmt"] == "yuv420p", f"{name}: H.264 yuv420p")
    check(abs(duration - total) < 0.15 and 140 <= duration <= 165, f"{name}: 길이", f"{duration:.2f}s")
    check(len(audio) == 1 and audio[0]["codec_name"] == "aac", f"{name}: 오디오 트랙 AAC 1개")
    errors = ffmpeg_log("-v", "error", "-i", str(path), "-f", "null", "-").strip()
    check(not errors, f"{name}: 전체 디코드 오류 없음", errors[:200])
    black = re.findall(r"black_start:([\d.]+)", ffmpeg_log("-i", str(path), "-vf", "blackdetect=d=0.2:pix_th=0.05", "-an", "-f", "null", "-"))
    check(not black, f"{name}: 검은 화면 구간 없음", ", ".join(black))

# ----- 음량 -----
final = FINAL / "video-teum-demo.mp4"
loud = ffmpeg_log("-i", str(final), "-af", "ebur128=peak=true", "-f", "null", "-")
summary = loud[loud.rindex("Summary:"):]
integrated = float(re.search(r"I:\s+(-?[\d.]+) LUFS", summary)[1])
peak = float(re.search(r"Peak:\s+(-?[\d.]+) dBFS", summary)[1])
check(-18 <= integrated <= -14, "통합 음량", f"{integrated} LUFS")
check(peak <= -1.0, "트루 피크 -1dB 이하", f"{peak} dBFS")
quote_len = story["quote"]["to"] - story["quote"]["from"]
check(mean_db(BUILD / "music.wav", 0, quote_len) < -80, "원본 음성 구간에 배경음악 없음")
check(mean_db(BUILD / "narration.wav", 0, quote_len) < -80, "원본 음성 구간에 내레이션 없음")
check(mean_db(BUILD / "quote.wav", 0, quote_len) > -30, "원본 음성이 들어 있음", f"{mean_db(BUILD / 'quote.wav', 0, quote_len)} dB")
voice_db = mean_db(BUILD / "narration.wav", 20.5, 135)
music_db = mean_db(BUILD / "music.wav", 20.5, 130)
check(voice_db - music_db >= 10, "내레이션이 배경음악보다 10dB 이상 큼", f"voice {voice_db} / music {music_db} dB")

# ----- SRT -----
blocks = [b for b in (FINAL / "video-teum-demo.srt").read_text().strip().split("\n\n")]


def seconds(stamp: str) -> float:
    h, m, rest = stamp.split(":")
    s, ms = rest.split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


cues = []
for block in blocks:
    number, times, *text = block.split("\n")
    start, end = (seconds(t) for t in times.split(" --> "))
    cues.append((int(number), start, end, " ".join(text)))
check([c[0] for c in cues] == list(range(1, len(cues) + 1)), "SRT 번호 연속", f"{len(cues)}개")
check(all(c[1] < c[2] <= total for c in cues), "SRT 시작<끝, 영상 길이 안")
check(all(a[2] <= b[1] + 0.001 for a, b in zip(cues, cues[1:])), "SRT 겹침 없음")
fastest = max(len(c[3]) / (c[2] - c[1]) for c in cues)
check(fastest <= 12, "SRT 읽기 속도 초당 12자 이하", f"최대 {fastest:.1f}자/초")
check(max(len(c[3]) for c in cues) <= 45, "SRT 한 줄 45자 이하")
narration = load(DEMO / "data" / "narration.json")["lines"]
expected = [story["quote"]["caption"]] + [part for line in narration for part in line["cues"]]
check([c[3] for c in cues] == expected, "SRT 문구 = 원본 인용 + 내레이션 원문")
voices = {line: (start, end) for line, start, end in timeline["voices"]}
build_cues = load(BUILD / "cues.json")
check(all(voices[c["line"]][0] - 0.1 <= c["start"] <= voices[c["line"]][1] for c in build_cues if c["line"] != "quote"),
      "자막 시작이 해당 문장의 음성 구간 안")

# ----- 수치와 근거 -----
def without_id(issues: list[dict]) -> list[dict]:
    # 시작 시각이 같은 후보는 앱이 id(무작위)로 순서를 정하므로, id를 뺀 내용으로 다시 정렬해 비교한다
    rows = [{k: v for k, v in issue.items() if k != "id"} for issue in issues]
    return sorted(rows, key=lambda row: json.dumps(row, ensure_ascii=False, sort_keys=True))


for case, session in (("a-e-s", "a"), ("a-n-o", "b"), ("b-m", "c")):
    recorded = load(DEMO / "out" / "recordings" / session / "issues.json")
    stored = load(DEMO / "data" / "evidence" / f"{case}.issues.json")
    check(without_id(recorded) == without_id(stored), f"{case}: 녹화한 분석 결과 = 근거 파일(후보 id 제외)")
error = load(DEMO / "data" / "evidence" / "a-e-s.issues.json")
mismatch = next(i for i in error if i["kind"] == "VALUE_MISMATCH")
chips = " | ".join(c["text"] for s in story["scenes"] for c in s.get("chips", []))
check((int(mismatch["start_s"]), int(mismatch["end_s"])) == (26, 31) and "00:26~00:31" in chips, "금액 후보 구간 00:26~00:31")
blob = json.dumps(mismatch, ensure_ascii=False)
check("5만 원" in blob and "15000원" in blob, "금액 후보 원문 '5만 원' / '15000원'")
check(len(error) == 2 and "후보 2건" in chips, "오류본 후보 2건 표기")
ocr_mode = load(DEMO / "data" / "evidence" / "a-n-o.issues.json")
uncertain = sum(i["kind"] == "OCR_UNCERTAIN" for i in ocr_mode)
check(f"후보 {len(ocr_mode)}건 · 오탐 {len(ocr_mode) - uncertain}건과 인식 불확실 {uncertain}건" in chips, "OCR 모드 정상본 수치 표기")
events = {e["name"]: e for e in load(DEMO / "out" / "recordings" / "a" / "events.json")}
check(events["suggestion"]["phrase"] == "화면 안내: 새봄구청 별관 3층", "문구 후보는 앱이 실제로 만든 것", events["suggestion"]["phrase"])
check(events["confirmed"]["status"] == "검수 상태: 확정", "확정은 앱 상태로 확인")
check("검수 결과를 저장했습니다" in events["export_done"]["text"], "CSV 내보내기 완료 안내")
exports = sorted(Path("/Users/Shared/videoteum-demo/export").glob("A_digital_edu_error_검수결과*.csv"))
check(len(exports) == 2, "내보낸 CSV 파일 존재", ", ".join(p.name for p in exports))

# ----- 화면에 적은 결과 문구와 근거(data/claims.json) -----
screens = " ".join(re.sub(r"<[^>]+>", "", f.read_text()) for f in sorted((BUILD / "captioned").rglob("*.html")))
injected = {e["id"] for e in load(REPO / "data" / "a_digital_edu" / "injected_errors.json")["errors"]}


def app_has_no_phrase(case: str, issue_kind: str) -> bool:
    """녹화에 쓴 앱 코드의 제안 함수가 이 후보에 문구를 내지 않는지 확인한다."""
    code = (
        "import json, sys; sys.path.insert(0, sys.argv[1])\n"
        "from barrierfree.models import Issue, IssueKind, IssueSource, ReviewStatus, SubtitleSource, Verdict\n"
        "from barrierfree.analysis.suggestions import suggest\n"
        "found = [d for d in json.load(open(sys.argv[2])) if d['kind'] == sys.argv[3]]\n"
        "for d in found:\n"
        "    d.update(source=IssueSource(d['source']), kind=IssueKind(d['kind']), verdict=Verdict(d['verdict']),\n"
        "             review_status=ReviewStatus(d['review_status']))\n"
        "    assert suggest(Issue(**d), SubtitleSource.FILE).candidate is None\n"
        "assert found\n"
    )
    run = subprocess.run([str(EVERYAI / ".venv" / "bin" / "python"), "-I", "-B", "-c", code, str(DEMO / "out" / "app_src" / "src"),
                          str(DEMO / "data" / "evidence" / f"{case}.issues.json"), issue_kind], capture_output=True, text=True)
    return run.returncode == 0


def holds(rule: dict) -> bool:
    kind = rule["type"]
    if kind == "no_phrase":
        return app_has_no_phrase(rule["case"], rule["kind"])
    if kind == "injected":
        return set(rule["ids"]) == injected
    if kind == "event":
        log = {e["name"]: e for e in load(DEMO / "out" / "recordings" / rule["session"] / "events.json")}
        return log[rule["name"]][rule["key"]] == rule["equals"]
    if kind == "notice":
        return any(rule["contains"] in n for n in load(DEMO / "data" / "evidence" / f"{rule['case']}.notices.json")["notices"])
    issues = load(DEMO / "data" / "evidence" / f"{rule['case']}.issues.json")
    if kind == "count":
        return len(issues) == rule["expect"]
    if kind == "kinds":
        return sorted(i["kind"] for i in issues) == rule["expect"]
    if kind == "kind_count":
        return sum(i["kind"] == rule["kind"] for i in issues) == rule["expect"]
    if kind == "issue":
        return any(i["kind"] == rule["kind"] and [int(i["start_s"]), int(i["end_s"])] == rule["window"]
                   and all(t in json.dumps(i, ensure_ascii=False) for t in rule["contains"]) for i in issues)
    raise ValueError(kind)


for claim in load(DEMO / "data" / "claims.json")["claims"]:
    shown = claim["on_screen"] in screens
    backed = all(holds(rule) for rule in claim["check"])
    check(shown and backed, f"장면 {claim['scene']} 문구: {claim['on_screen']}",
          "" if shown and backed else f"화면에 있음={shown}, 근거 일치={backed}")

# ----- 녹화에 쓴 앱 코드 = 릴리스 v0.2.3 -----
if (EVERYAI / ".git").exists():
    listing = subprocess.run(["git", "-C", str(EVERYAI), "ls-tree", "-r", "v0.2.3", "--", "src"],
                             check=True, capture_output=True, text=True).stdout.splitlines()
    wrong = []
    for line in listing:
        meta, rel = line.split("\t", 1)
        local = DEMO / "out" / "app_src" / rel
        if not local.exists():
            wrong.append(rel)
            continue
        sha = subprocess.run(["git", "hash-object", "--no-filters", str(local)], check=True, capture_output=True, text=True).stdout.strip()
        if sha != meta.split()[2]:
            wrong.append(rel)
    check(not wrong, "녹화에 쓴 src = v0.2.3", f"{len(listing)}개 파일, 다른 파일 {wrong[:3]}")

failed = [r for r in results if not r[0]]
for ok, name, detail in results:
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
print(f"\n{len(results) - len(failed)}/{len(results)} 통과")
sys.exit(1 if failed else 0)
