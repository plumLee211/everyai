# EveryAI

**영상의 틈**은 영상의 음성과 화면 문자(자막 포함) 사이에서 정보 전달이 누락됐거나 서로 다른 것으로 보이는 **후보**를 확인하는 데스크톱 검수 보조 도구입니다. 공공기관의 영상 담당자와 접근성 검수·모니터링 담당자를 대상으로 합니다.

[소개 페이지](https://plumlee211.github.io/everyai/)에서 화면, 검증 결과와 한계, 설치 파일을 볼 수 있습니다.

주요 활용 상황은 다음과 같습니다.

- **영상 납품 검수:** 받은 영상에서 확인할 곳을 먼저 추립니다.
- **게시 전 점검:** 게시하기 전에 음성·자막·화면 글자를 대조합니다.
- **게시 영상 모니터링:** 이미 게시한 영상을 다시 확인합니다.

영상·자막 편집, 화면해설 생성, 배리어프리 영상 제작, 접근성 인증은 하지 않습니다. 후보가 없어도 문제가 없다는 뜻이 아닙니다.

## 주요 기능

- 음성과 자막을 대조해 누락이나 불일치가 의심되는 구간을 표시합니다.
- 화면 글자의 정해 둔 값(날짜, 금액, 연락처 등)이 음성에서 확인되는지 대조합니다.
- 담당자가 영상 구간을 확인해 후보를 확정하거나 기각하고 CSV로 내보냅니다.
- 영상과 분석 결과는 로컬에서 처리합니다.

## 요구 사항

- Python 3.11 (3.12 이상은 지원하지 않습니다)
- 영상 분석을 위한 FFmpeg 및 ffprobe (`PATH`에서 찾을 수 있어야 합니다. macOS: `brew install ffmpeg`)
- 첫 영상 분석 때 음성 인식·OCR 모델을 내려받을 인터넷 연결 또는 별도 모델 파일(설정 화면에서 경로 지정)

## 설치 및 실행

```bash
python3.11 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
python -m pip install -e .   # 의존성(requirements.txt)과 src/barrierfree 패키지를 함께 설치
python -m barrierfree
```

저장소에는 `models/`와 `ffmpeg/` 폴더가 없습니다. 패키징용 폴더라서 개발 실행에는 필요 없습니다.

Windows(`.exe`)와 macOS(`.app`) 패키징 절차와 미검증 항목은 [`build/README.md`](build/README.md)를 참고하세요.

## 개발

개발 도구와 git hook은 아래처럼 설치합니다. Gitleaks 8.30.0도 별도로 설치해야 합니다.

```bash
python -m pip install -r requirements-dev.txt   # 런타임 의존성 + 패키지 + 개발 도구(pytest, ruff, mypy, pre-commit)
pre-commit install   # 커밋 hook과 push hook이 함께 설치된다
```

Gitleaks는 [공식 v8.30.0 릴리스](https://github.com/gitleaks/gitleaks/releases/tag/v8.30.0)에서 설치하세요.

| 시점 | 실행하는 검사 | 걸리는 시간 |
|---|---|---|
| 커밋 | Ruff, mypy, Gitleaks(staged 변경의 비밀정보 패턴) | 수 초 |
| push | 전체 pytest | 1~2분 |

- hook은 `.venv`를 활성화한 터미널에서 실행해야 합니다. GitHub Desktop 같은 GUI는 `.venv`가 PATH에 없어 `ruff: command not found`로 실패할 수 있습니다.
- hook은 각자 설치해야 동작하고 `--no-verify`로 건너뛸 수 있으므로, 최종 기준은 CI입니다.

```bash
ruff check .
mypy src
pytest
```

GitHub Actions는 `master` 브랜치 push와 pull request에서 위 세 검사를 실행합니다.

### 분석 중간 산출물 저장(개발용)

분석이 무엇을 들었고 읽었는지 눈과 귀로 확인하려면 폴더를 환경변수로 지정합니다. 지정한 항목만 저장하며, 아무것도 지정하지 않으면(기본) 분석 동작과 결과는 달라지지 않습니다.

| 환경변수 | 저장하는 것 |
|---|---|
| `BARRIERFREE_AUDIO_DIR` | 영상 음성(`영상_세션.mp3`)과 같은 이름의 음성 인식 결과(`.srt`) |
| `BARRIERFREE_IMAGE_DIR` | 1초 간격 화면 캡처(JPG), 영상별 하위 폴더 |
| `BARRIERFREE_OCR_DIR` | 분석이 읽은 화면 글자를 자막처럼 묶은 `.srt` |

```bash
BARRIERFREE_AUDIO_DIR=docs BARRIERFREE_OCR_DIR=docs/ocr python -m barrierfree
```

저장에 실패해도 분석은 계속되고 안내 메시지만 남습니다. 결과 파일(`docs/*.mp3`, `*.srt`, `docs/image/`, `docs/ocr/`)은 gitignore 대상입니다.

## 문서

포함 문서와 보관 기준은 [`docs/README.md`](docs/README.md)에서 확인할 수 있습니다. 제출용 PDF·DOCX와 외부에서 받은 자료는 저장소에 포함하지 않습니다.

## 라이선스

현재 비공개 저장소 준비 단계이며, 공개 전 라이선스를 결정할 예정입니다.
