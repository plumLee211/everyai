# Video Teum 시연 영상 (자체 제작)

공공 영상 접근성 검수 도구 Video Teum의 소개서 캡처와 기능 시연에 쓰려고 직접 만든 가상 공공 안내 영상이다.
정답(의도한 오류)을 아는 영상이라 도구가 무엇을 찾고 무엇을 놓치는지 있는 그대로 보여 줄 수 있다.
Video Teum 앱 저장소(everyai)의 `demo-video/` 폴더에 있는 별도 프로젝트다. 앱 코드는 읽기만 한다.
**아래 명령과 경로는 모두 `demo-video/` 기준이다.** 앱 저장소 루트는 `..`이다.

| 영상 | 길이 | 내용 |
|---|---|---|
| A 주민 디지털 교육 프로그램 안내 — 정상본 | 66.6초 | 한국어 내레이션, 화면 안내 문자, 하단 발화 자막, 외부 SRT. 세 채널이 모두 일치 |
| A — 오류 삽입본 | 66.6초 | 같은 장면·디자인에 오류 5건(조건어 반전 2, 금액 불일치 1, 화면에만 있는 장소 1, 음성에만 있는 시간 1) |
| B 지역 문화행사 안내 — 음악본 | 37.0초 | 화면 안내 문자 + 가사 없는 배경음악. 내레이션·외부 자막 없음 |
| B — 무음본 | 37.0초 | 같은 화면, 오디오 트랙 없음 |

모든 기관·사업·행사명은 가상이다(새봄구 등). 화면마다 "시연용 가상 안내" 배지가 있고 마지막 장면에 고지 문구가 있다.

## 저장소 구성

| 위치 | 내용 | 고치는 법 |
|---|---|---|
| `data/`, `templates/`, `scripts/` | 가상 안내 영상 A·B(도구가 분석하는 대상) | 이 문서 |
| `product_demo/` | 제출용 제품 실증 영상(위 영상과 실제 앱 녹화를 사용) | [product_demo/README.md](product_demo/README.md) |
| `assets/` | 두 영상이 함께 쓰는 글꼴·음악·GSAP | 라이선스는 `docs/LICENSES.md` |

영상·음성·자막 파일은 저장소에 없다. 각 문서의 "다시 만들기"로 생성한다.

## 최종 산출물

`out/`은 git에 넣지 않는다(용량). 다시 만들려면 아래 "다시 만들기"를 따른다.

| 산출물 | 경로 |
|---|---|
| 정상 영상 MP4·SRT | `out/final/A_digital_edu_normal.mp4`, `.srt` |
| 오류 삽입 영상 MP4·SRT | `out/final/A_digital_edu_error.mp4`, `.srt` |
| 내레이션 없는 영상 MP4 | `out/final/B_culture_event_music.mp4`, `out/final/B_culture_event_silent.mp4`(오디오 트랙 없음) |
| 내레이션 음성 파일 | `out/final/A_digital_edu_{normal,error}_narration.wav`(전체 트랙), `out/tts/a_digital_edu/<변형본>/n01~n09.wav`(문장별) |
| 장면별 스토리보드 | `docs/storyboard.md` |
| 의도적으로 삽입한 오류 목록 | `docs/injected_errors.md`(원본 `data/a_digital_edu/injected_errors.json`) |
| 주요 장면 캡처 | `out/captures/<영상>/<장면>.png`, 콘택트 시트 `docs/captures/*_contact.png` |
| Video Teum 실제 분석 결과 | `docs/analysis_results.md`(원본 `out/reports/videoteum/*.json`) |
| 외부 자산 라이선스 | `docs/LICENSES.md` |
| 영상 제작 소스코드 | `data/`, `templates/`, `scripts/`, `assets/` |

## 구조

```
data/                 원본 데이터(여기만 고친다)
  a_digital_edu/      scenes.json  screen_text.json  narration.json  subtitles.json  injected_errors.json
                      timing.json  ← scripts/tts.py가 음성 길이를 재서 만든다
  b_culture_event/    scenes.json  screen_text.json
templates/a, b/       HyperFrames 장면(HTML/CSS/SVG/GSAP). {{키}} 자리에 데이터가 들어간다
scripts/
  tts.py              문장별 TTS → 길이 측정 → 장면 시각(timing.json) → FFmpeg로 변형본별 내레이션 트랙 합성
  build.py            데이터 + 템플릿 → build/<영상>_<변형본>/ (HyperFrames 프로젝트)
  build_srt.py        subtitles.json + 계산된 시각 → SRT
  render_all.sh       네 편 빌드·렌더링, SRT·내레이션 복사, 무음본 오디오 트랙 제거
  verify.py           정답 대조·문구·SRT·타이밍·MP4 규격 검증
  ocr_check.py        렌더된 MP4의 장면 캡처를 EasyOCR로 읽어 데이터와 대조(캡처 생성 겸용)
  stt_check.py        TTS 발음 확인(숫자·날짜·조건어)
  run_videoteum.py    Video Teum 분석을 GUI 없이 실행해 결과를 그대로 저장
  make_docs.py        storyboard.md, injected_errors.md 생성
  contact_sheet.sh    장면 캡처 콘택트 시트
  hf.sh               HyperFrames CLI 실행(고정 버전, Node 22.19+, 원격 측정 끔)
```

### 데이터 원칙

- 내레이션(`narration.json`), 화면 문자(`screen_text.json`), 외부 자막(`subtitles.json`)은 서로 독립된 파일이다.
  외부 자막은 음성 인식 결과로 만들거나 덮어쓰지 않는다. 하단 발화 자막과 SRT는 같은 원문·같은 시각이다.
- 정상본과 오류본은 같은 템플릿을 쓰고 데이터만 다르다. 두 변형본의 장면 시각도 같다(긴 쪽 음성에 맞춤).
- 오류는 데이터 파일에만 있다. `verify.py`가 "정상본과 오류본 데이터의 모든 차이 = `injected_errors.json`"을 확인하므로,
  누가 오류를 고치거나 기록 없이 바꾸면 검증이 실패한다.
- `narration.json`의 `text`는 말한 내용의 표기, `tts`는 TTS에 넣는 읽기형이다(예: `15,000원` → `만 오천 원`).
  발음을 고칠 때는 `tts`만 바꾼다.

## 다시 만들기

필요한 것: macOS(Apple Silicon에서 확인), Node 22.19 이상(`brew install node@22`, keg-only라 기본 node는 그대로), FFmpeg, Python 3.11, `uv`.

```bash
# 1) 도구 설치
npm_config_cache=$PWD/.npm-cache /opt/homebrew/opt/node@22/bin/npm install     # hyperframes 0.10.9, gsap 3.15.0
uv venv -p 3.11 .venv
uv pip install -p .venv/bin/python -r requirements-tts.txt
uv pip uninstall -p .venv/bin/python mecab-python3 python-mecab-ko
uv pip install -p .venv/bin/python python-mecab-ko==1.3.7
.venv/bin/python -m unidic download

# 2) 내레이션 생성과 장면 시각 계산 (문장별 캐시: out/tts/cache)
.venv/bin/python scripts/tts.py a_digital_edu

# 3) 렌더링 (네 편, 약 2~3분)
scripts/render_all.sh delivery

# 4) 문서와 검증
python3 scripts/make_docs.py
python3 scripts/verify.py
```

everyai 환경이 있으면 추가 검증과 실제 분석을 할 수 있다(`demo-video/` 밖에는 파일을 쓰지 않는다).

```bash
E=..   # 앱 저장소 루트
$E/.venv/bin/python -I scripts/stt_check.py a_digital_edu --models $E/models   # 발음 확인
$E/.venv/bin/python -I scripts/ocr_check.py --models $E/models                 # 화면 글자 확인 + 장면 캡처
scripts/contact_sheet.sh
PYTHONPATH=$E/src BARRIERFREE_MODEL_DIR=$E/models $E/.venv/bin/python scripts/run_videoteum.py
```

### 고치는 방법

| 바꾸고 싶은 것 | 고칠 곳 | 다시 실행 |
|---|---|---|
| 화면 문구 | `data/<영상>/screen_text.json` | 3, 4 |
| 내레이션 문장 | `narration.json`의 `text`와 `tts` | 2, 3, 4 |
| 외부 자막 | `subtitles.json`(`anchor`는 자막이 시작되는 내레이션 문구) | 3, 4 |
| 오류 추가·변경 | 해당 데이터 + `injected_errors.json`에 같은 차이를 기록 | 2(음성이면), 3, 4 |
| 디자인·움직임 | `templates/<a|b>/` | 3 |

미리보기: `cd build/a_digital_edu_normal && ../../scripts/hf.sh preview`. build 폴더는 생성물이므로 미리보기에서 고친 내용은 템플릿에 옮겨야 남는다.

## 검증 결과 (2026-12-02)

- `verify.py` 38/38 통과: 정답 대조, 빌드 문구, SRT(번호·순서·겹침·길이·원문), 자막-음성 타이밍, MP4(1920×1080, 30fps, 길이, 오디오 트랙 유무)
- `ocr_check.py` 30/30 장면 일치: 렌더된 프레임에서 화면 문자와 하단 자막이 데이터대로 읽힘. 오류본 s07에서 지운 시간 문구가 화면에 없음
- `stt_check.py`: 18문장 모두 숫자·날짜·조건어가 의도대로 들림(받아쓰기 기준). 가상 지명 "새봄구"는 "세봉구"로 받아써지는 경우가 있다
- HyperFrames `check`(네 편): 오류 0. 남긴 경고와 이유
  - `timeline_track_too_dense`(A): 자막 파일 하나에 자막 17개. 자막은 한 트랙에 모으는 것이 규칙이라 그대로 둠
  - `dead_stretch`(A 오류본 42.5~45.9초): 시간 문구를 뺀 s07에서 화면이 3.4초 멈춤. 오류 삽입으로 생긴 정지라 그대로 둠
  - `film_silent`(B 무음본): 요청한 오디오 없는 변형본
- 음량: A -15.9 LUFS, B -18.4 LUFS(ffmpeg ebur128). **소리는 측정만 했고 사람이 들어 보지는 않았다**

## 알려진 한계

- TTS는 오픈소스 로컬 모델(MeloTTS)이라 상용 음성보다 억양이 단조롭다.
- 하단 발화 자막은 외부 SRT와 같은 내용을 영상에 그린 것이다. 그래서 오류본 E1(자막의 "이하")은 영상 화면에도 보인다.
- 자막 시각은 내레이션 문자 위치 비율로 나눈 근사값이다(쉼표 뒤 쉼은 반영하지 않음). 자막이 음성 구간 안팎 0.7초 안에 있는지만 검증한다.
- 장면 안의 등장 시각도 음성 길이 비율로 잡은 근사값이다.
