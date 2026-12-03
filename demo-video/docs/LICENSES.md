# 외부 자산과 도구의 라이선스 기록

조사일: 2026-12-02. 영상에 들어가는 자산과 제작에 쓴 도구를 나눠 적는다. 이미지 생성 AI는 쓰지 않았다(일러스트·아이콘은 모두 `templates/`의 SVG를 직접 작성했다).

## 영상에 들어가는 자산

| 자산 | 위치 | 출처 | 라이선스 | 표기 |
|---|---|---|---|---|
| Pretendard 1.3.9 (Regular·Medium·SemiBold·Bold·ExtraBold) | `assets/fonts/` | github.com/orioncactus/pretendard 릴리스 | SIL Open Font License 1.1 (`assets/fonts/OFL-Pretendard.txt`) | 글꼴 파일을 그대로 포함 |
| 배경음악 "Easy Lemon", Kevin MacLeod | `assets/music/easy_lemon.mp3` | incompetech.com (Royalty Free Music) | CC BY 4.0 | 영상 B 음악본 마지막 장면과 이 문서에 표기. 무음본에는 음악이 없어 표기하지 않음 |
| 내레이션 음성 | `out/tts/` (생성물) | MeloTTS 한국어 모델로 로컬 합성 | 아래 TTS 항목 참고 | — |
| 일러스트·아이콘 | `templates/*/compositions/*.html` 안의 SVG | 직접 작성 | 이 저장소의 소스 | — |
| 가상 기관·행사명(새봄구 등) | `data/` | 직접 작성한 가상의 이름 | — | 영상마다 "시연용 가상 안내" 배지와 고지 문구를 넣음 |

## 렌더링에 포함되는 코드

| 코드 | 위치 | 라이선스 |
|---|---|---|
| GSAP 3.15.0 | `assets/vendor/gsap.min.js` (npm `gsap`에서 복사) | GreenSock Standard "No Charge" License (gsap.com/standard-license). 파일 머리말에 고지가 있다 |

## 제작 도구(영상에 포함되지 않음)

| 도구 | 용도 | 라이선스 |
|---|---|---|
| HyperFrames CLI 0.10.9 (npm `hyperframes`) | HTML 장면을 MP4로 렌더링 | Apache-2.0 |
| HyperFrames 공식 Agent Skills (github.com/heygen-com/hyperframes, 커밋 `0940201`) | 작성 규칙 참고 | Apache-2.0 |
| MeloTTS (myshell-ai/MeloTTS) | 한국어 TTS | 코드 MIT(설치본 LICENSE 확인). 모델 `myshell-ai/MeloTTS-Korean`은 모델 페이지에 MIT로 표기되어 있으나 내려받은 파일에 라이선스 문서가 없다. **배포 전에 모델 페이지에서 다시 확인한다** |
| `kykim/bert-kor-base` | MeloTTS가 한국어 문장 특징 추출에 자동으로 내려받는 BERT | 내려받은 파일에 라이선스 표기가 없다. **배포 전에 확인한다** |
| FFmpeg | 내레이션 합성·음량 정규화·무음본 생성·캡처 | LGPL/GPL(Homebrew 빌드). 산출물에 FFmpeg 코드는 포함되지 않는다 |
| faster-whisper, EasyOCR (everyai 환경) | 발음 확인·화면 글자 확인(검증용) | MIT, Apache-2.0 |

## 확인하지 못한 것

- 음원·폰트·코드의 라이선스는 위 출처의 문서를 기준으로 적었다. 법률 검토는 아니다.
- MeloTTS 한국어 모델과 `kykim/bert-kor-base`의 라이선스는 파일로 확인하지 못했다(위 표 굵은 글씨).

## 제품 시연 영상(`product_demo/`)

조사일: 2026-12-03. 위 항목에 더해 다음을 쓴다.

| 자산 | 영상 안에서의 쓰임 | 라이선스·표기 |
|---|---|---|
| Video Teum v0.2.3 앱 화면 | 실제 실행 화면 녹화 | 제출 팀의 자체 제품 |
| 예시 영상 A 정상·오류본, B 음악본 | 장면 1의 원본 인용, 녹화 속 분석 대상 | 이 저장소의 자체 제작물(위 항목) |
| 배경음악 "Easy Lemon", Kevin MacLeod | 장면 2부터 끝까지 낮은 음량으로 반복 | CC BY 4.0. 마지막 화면에 "Easy Lemon" Kevin MacLeod (incompetech.com) · CC BY 4.0 표기 |
| 내레이션 | MeloTTS 한국어 합성 음성 | 마지막 화면에 합성 음성임을 표기. 모델 라이선스는 위 TTS 항목대로 확인이 필요 |
| Pretendard, GSAP, HyperFrames, FFmpeg | 위와 같음 | 위와 같음 |

