# 개발 진행 기록

> 기준일: 2026-11-25 · 테스트: `pytest` **106개 통과** (외부 API 전부 mock, FFmpeg/fluidsynth 실제 실행 포함)
> 빠른 테스트만: `pytest -m "not slow"` (1~2초) · 전체: `pytest` (약 80초)

## 공통 실행 준비

```bash
cd trend-shorts-agent
uv venv && uv pip install -e ".[dev,review]"        # 업로드까지 쓰려면 ".[dev,review,publish]"
sudo apt install ffmpeg fluidsynth fluid-soundfont-gm fonts-noto-cjk
cp .env.example .env                                 # 키 입력
```

---

## Phase 1 — 뼈대 ✅
**만든 것**
- `agent/config.py`: `config/settings.yaml` + `.env` → pydantic 검증 `Settings`, 프롬프트 로더(`config/prompts/*.md`)
- `agent/models.py`: runs / videos / topics / topic_videos / scripts / productions (+ BGM 반복 방지용 `bgm_history`)
- `agent/llm.py`: Claude 래퍼 — SDK 지수 백오프 재시도(3회), 토큰·웹검색 비용 집계, structured output(JSON 스키마) /
  텍스트 JSON 추출, web search 서버 툴, `pause_turn` 이어받기, 거절(refusal) 감지
  - 기본 모델 `claude-opus-5-5`, effort `medium`, 거절 시 서버 측 대체 모델(`fallbacks: default`) 사용 → `settings.llm.fallbacks: null` 로 끌 수 있음
- `agent/costs.py`: run 단위 비용/사용량 집계, `budget.max_daily_cost_usd` 초과 시 `BudgetExceeded` 로 중단 (같은 날 재실행해도 누적)
- `agent/context.py`: run 컨텍스트(DB 세션·비용·산출물 경로·상태), `agent/logging_setup.py`: 콘솔 + `data/runs/DATE/run.log`, 단계별 소요시간
- `agent/__main__.py`: typer CLI

## Phase 2 — 수집 ✅ (mock 기준)
- `collectors/youtube.py`: `mostPopular` 차트(1유닛)를 1순위로, `search.list`(100유닛) 보조 → `videos.list` 50개 단위 상세 조회
- 쿼터: 일일 한도의 80% 도달 시 즉시 중단하고 그때까지의 결과로 진행, `runs.quota_used` 에 누적
- 필터: 조회수 ≥ 10만, 48시간 이내, 제외 키워드, 쇼츠 포함 여부, 중복 제거, **지난 7일간 다른 run 에서 주제로 처리된 영상 제외**
- 저장: DB `videos` + `data/runs/DATE/videos.json` (시간당 조회수 포함, 설명 500자). 영상·썸네일은 다운로드하지 않음
- 실행: `python -m agent collect`
- ⚠️ **실제 키로는 아직 실행해 보지 않음** — `YOUTUBE_API_KEY` 넣고 `collect` 한 번 돌려 확인 필요

## Phase 3 — 분석·대본 ✅ (mock 기준)
- `analysis/clustering.py`: Claude structured output 으로 이슈 묶기 → 존재하지 않는 영상 id·중복 배정 제거, 제외 주제(`topics_excluded.json`) 분리,
  점수 = log 정규화한 합산 조회수·평균 views/hour·영상 수·적합도의 가중합 (`topics.weights`)
- `analysis/research.py`: provider `claude`(web search 툴) | `tavily` | `serper`. **검색 결과에 실제 등장한 URL 만 인정**(모델이 지어낸 URL 제거),
  유튜브·SNS 출처 제외, 도메인 2개 미만 또는 모순 시 `confidence: low`
- `writing/script_writer.py`: 조사 자료만으로 장면 JSON 작성, 공백 제외 글자 수 기준 길이 검증(목표의 80~110% 밖이면 최대 2회 재작성),
  제목 40자/화면텍스트 12자/해시태그 정리, 출처는 조사 자료 URL 로 제한
- `writing/fact_checker.py`: 조사 대조 수정 + 플래그(defamation/medical/investment/unsupported/sensitive) + 규칙 기반 안전망 + low_confidence/length
- 한 주제 실패가 전체를 멈추지 않음(해당 주제만 `failed`), 단계별 멱등(`--force` 로 강제)
- 실행: `python -m agent run-daily` 또는 `cluster` / `research` / `write` 개별 → `data/runs/DATE/shortlist.md`
- ⚠️ 실제 Claude 호출로 대본 품질(300자 내외 달성률)은 아직 확인 안 함 — 첫 실행 후 프롬프트 튜닝 필요할 수 있음

## Phase 4 — 검토 UI + 알림 ✅
- `review/actions.py`: 후보 조회, 승인/반려/보류, 수정(새 버전으로 저장, 이전 버전 `superseded`), 자동 승인(`require_approval: false` 시 차단 플래그 없는 상위 N개)
- `review/app.py`: Streamlit — 날짜 선택, 상태 필터, 장면별 내레이션 수정, 리스크·출처·근거 영상 표시, 승인/보류/반려/수정 저장 버튼
  (AppTest 로 승인 버튼 → DB 반영 확인)
- `notify.py`: Slack / Telegram 웹훅 (없으면 로그만). 후보 생성·제작 완료·실패 시 전송
- 실행: `python -m agent review` (브라우저) / 터미널: `python -m agent candidates`, `python -m agent decide 12 approve`

## Phase 5 — 제작 ✅
- `production/tts/`: 어댑터 `elevenlabs`(with-timestamps 문자 정렬 → 단어 타임스탬프) / `google`(선택) / `dummy`(오프라인 테스트용)
- 60초 초과 시 말속도 자동 조정(상한 `max_tts_speed` 1.15배), 그래도 넘으면 `failed` + "대본 축약 필요"
- `production/visuals.py` — **실제 영상·사진으로 화면 채우기** (2026-11-25 개선)
  - 대본의 장면마다 `visual_query`(촬영 가능한 구체적 장면, 영문) + `visual_subject`(보여줄 실존 인물·기관·장소의 영문 위키백과 표기)
  - 우선순위 `production.visual_sources`: ① Wikimedia Commons 인물·기관 사진(CC0/PD/CC BY/BY-SA 만, NC·ND·로고 제외, 키 불필요)
    ② Pexels **영상 클립** ③ Pixabay **영상 클립** ④ Pexels/Pixabay 사진 ⑤ (최후) 타이포그래피 카드
  - 같은 인물 사진은 한 영상에 최대 2장, 같은 클립/사진 재사용 없음, 클립은 세로·HD 우선·80MB 상한
  - 영상 클립: 9:16 크롭 + 장면 길이에 맞춰 반복/자르기 + 원본 소리 제거 + 은은한 줌. 가로 인물 사진: 얼굴이 안 잘리게 흐린 배경 위 가운데 배치
  - 설명란에 출처 자동 표기 (`"파일명" by 작가, 라이선스, via Wikimedia Commons URL` — CC BY 계열 표기 의무 충족)
  - ⚠️ 이 개발 환경은 외부망이 막혀 있어 Pexels/Pixabay/Commons 실제 호출은 못 해봤고 API 문서 형식대로 구현 + mock 테스트만 함
  - 뉴스 방송 화면·다른 유튜버 영상·기사 사진은 저작권 때문에 쓰지 않음 (특정 사건 '그 현장' 영상은 얻을 수 없고, 비슷한 분위기의 실사 클립으로 대체)
- `production/subtitles.py`: 단어 타임스탬프 → SRT + ASS(한 줄 14자, 중앙 하단, 외곽선)
- `production/composer.py`: 장면별 켄번스(줌인/줌아웃/좌우·상하 팬 순환) + 상단 타이틀 → 연결 → 자막 번인 → loudnorm -14 LUFS, H.264 veryfast
- 산출물: `final.mp4`, `meta.json`(제목·설명(출처/이미지 크레딧/AI 공개 문구)·해시태그·합성 미디어 표기), `subtitles.srt`, `bgm.wav`, `bgm_meta.json`
- 검증: 길이 ≤ 60초, 1080x1920, 오디오 존재·피크 < 0 dB·무음 아님 → 실패 시 `productions.status = failed` + 오류
- **키 없이 확인**: `python -m agent sample` → 샘플 대본으로 51초 1080x1920 MP4 생성 확인 (−13.9 LUFS)

## Phase 5-1 — 배경음악 ✅
- `bgm/mood.py`: Claude 로 8종 분위기 + 템포/키 (범위 밖 값 보정), 실패 시 키워드 휴리스틱
- `bgm/generator.py`: 프리셋(`presets.yaml`) + 시드(run 날짜 + topic_id) → 코드 진행·베이스·패드·아르페지오·드럼·(고음역) 멜로디 작곡,
  인트로 1마디(드럼 없음) → 본문 → 엔딩 홀드, Hook 3초 안에 심벌/팀파니 임팩트 1회(sad 제외) → fluidsynth(FluidR3_GM, MIT) 렌더 →
  정확한 길이(영상+0.5초)·RMS 노멀라이즈·피크 −1 dBFS·페이드 → `bgm_meta.json`(직접 생성 증빙)
- 같은 시드 `avoid_repeat_days` 동안 재사용 금지(`bgm_history`)
- `bgm/library.py`: 곡마다 `<곡>.license.json` 필수(폴더 단위 `license.json` 은 곡 1개일 때만), NC/ND/비상업 → 거부, 자동 다운로드 없음
- 믹싱: 내레이션 −18 dBFS 정규화, BGM 은 말하는 동안 `volume`(0.08 ≈ −22 dB) 수준, 공백에서는 `ducking_db` 만큼 부드럽게 복귀(0.12초 램프)
- `sad` 는 볼륨 0.05, `sad_disable: true` 면 BGM 없이
- 실행: `python -m agent bgm-samples` → `data/bgm_samples/<mood>/bgm.wav` 8종

## Phase 6 — 스케줄링 ✅
- `scheduler.py`: `fcntl` 락 파일(`data/daily.lock`)로 동시 실행 방지 + 날짜별 완료 마커로 하루 1회 보장, 실패 시 알림(마커 없음 → 재시도 가능)
- 방법 1 (상주): `python -m agent schedule` — APScheduler, 매일 `schedule.run_at` (Asia/Seoul), 시작 시점에 오늘 실행이 빠졌으면 즉시 1회
- 방법 2 (cron): `python -m agent crontab` 출력 줄을 `crontab -e` 에 추가 (`daily-job` 명령 사용)
- `require_approval: false` 면 자동 승인된 대본을 같은 실행에서 바로 제작

## Phase 7 — 업로드(선택) 🟡 코드만
- `publish/youtube_upload.py`: OAuth(설치형 앱 플로우, 토큰 `data/youtube_token.json`), `videos.insert` 재개 가능 업로드, 기본 **비공개**,
  `containsSyntheticMedia: true`, 제목에 `#shorts`
- 실행: `settings.yaml` 의 `publish.enabled: true` → `python -m agent publish --production-id 5`
- ⚠️ 실제 업로드는 테스트하지 않음 (요청 바디만 단위 테스트)

---

## 남은 TODO / 확인 필요
- [ ] 실제 키로 1회 실행: `collect` → `run-daily` → 검토 → `produce` (YouTube / Anthropic / ElevenLabs / Pexels)
- [ ] ElevenLabs `voice_id` 설정 (한국어 보이스), 실제 낭독 속도에 맞춰 `script.chars_per_second` 보정 (현재 5.2자/초 가정)
- [ ] 첫 실행 대본 품질 확인 후 `config/prompts/*.md` 튜닝
- [ ] Pexels/Pixabay/Commons 실제 키로 1회 확인 (영상 클립 검색어 품질 점검)
- [ ] 공식 보도자료 사진(기업·기관 뉴스룸) 소스 추가 검토 — 사이트별 이용 조건 확인 필요
- [ ] Whisper 기반 자막 싱크 (Google TTS 는 현재 글자 비례 추정)
- [ ] 라우드니스: 현재 loudnorm 1-pass. 필요하면 2-pass 로 정확도 향상
- [ ] 첫 업로드 몇 편은 비공개로 올려 Content ID 경고 여부 확인 (법적·정책 체크리스트)

---

## 데스크톱 프로그램 모드 (서버 불필요) ✅ — 2026-11-25 추가
- `agent/ui/app.py` 통합 제어판 (`python -m agent app`, 바탕화면 아이콘): 홈(분석 시작·제작 버튼·진행 로그) / 후보 검토 / 만든 영상(미리보기·저장·제목/설명 복사·폴더 열기) /
  설정(API 키 → `.env`, 동작 설정 → `config/settings.local.yaml`) / 자동 실행(등록·해제) / 점검
- 긴 작업은 별도 프로세스로 실행(`agent/ui/jobs.py`) → 화면을 새로고침하거나 닫아도 계속 진행, 동시에 하나만
- `agent/doctor.py` / `python -m agent doctor`: FFmpeg·필터·한글 폰트·키·폴더 권한 점검 + 해결 방법
- 설치/실행 스크립트: `install_windows.bat`·`start_windows.bat`, `install_mac.command`·`start_mac.command`, `install_linux.sh`·`start_linux.sh`
- Windows 대응: 파일 락(msvcrt), 맑은 고딕/애플 SD 고딕 자동 사용, FFmpeg 필터 경로(드라이브 문자) 이스케이프, concat 경로 슬래시
- 배경음악: fluidsynth·사운드폰트가 없으면 내장 numpy 신시사이저로 렌더링 (`bgm/synth.py`)
- 자동 실행: Windows 작업 스케줄러(`schtasks`) + 시작프로그램 보충 실행 / Mac·Linux crontab + `@reboot` 보충, `daily-job --if-due`
- ⚠️ Linux 에서만 실제 실행 확인. **Windows·Mac 설치 스크립트와 작업 스케줄러 등록은 실제 PC 에서 아직 시험하지 않음**
  (이 개발 환경에 Windows/Mac 이 없음). 첫 설치 때 문제가 생기면 콘솔 메시지를 알려 주세요.

## 무료 LLM: Google Gemini ✅ — 2026-11-25 추가 (기본값)
- `agent/llm_gemini.py`: Claude 래퍼와 같은 인터페이스. `settings.llm.provider: gemini`(기본) | `claude`, 키 `GEMINI_API_KEY`
- JSON 출력(responseSchema, 거부 시 스키마 없이 재시도), 웹 조사는 Google 검색 그라운딩 → 출처 리다이렉트 주소를 실제 기사 주소로 풀어서 검증
- 무료 등급 대비: 호출 간 최소 6초 간격, 429/5xx 재시도(retryDelay 준수), 하루 한도 초과 시 안내 메시지
- 설정한 모델 이름이 없으면(404) 사용 가능한 안정판 flash 모델로 자동 전환
- ⚠️ 이 개발 환경에서는 Google 서버·문서에 접속할 수 없어 **실제 Gemini 호출은 미검증** (REST 형식대로 구현 + mock 테스트).
  기본 모델 `gemini-2.5-flash`, 무료 등급 호출 한도·데이터 이용 조건은 AI Studio 에서 확인 필요

## ⚽ 일본 축구 명경기 복기 ✅ — 2026-12-06 추가
- `agent/football.py`: 일본이 뛴 명경기 20경기 목록(골 기록 포함) → Wikimedia Commons 에서 **그 경기에서 찍힌** 자유 라이선스 사진·영상을 자동 검색
  (경기 분류 + 설명에 일본·상대 팀·날짜/연도가 모두 있는 파일만, NC·ND·로고 제외)
- 실제 사진·영상이 모자란 경기(영상 0개이고 사진 `football.min_photos` 장 미만)는 **건너뜀** → 사진 없는 영상은 만들지 않음
- 대본: 위키백과 경기 기록 + 골 기록으로 ⚡ 결과 먼저 대본, 장면마다 실제 자료 배정 (영상 우선·첫 장면 영상·연달아 같은 자료 없음),
  영상은 쓸 때마다 다른 구간(원래 소리 없음), 사진은 장면마다 다른 부분 확대 + 촬영자·라이선스 표기
- CLI `football-scan [--refresh]`, `football [--match KEY] [--review]` · 화면 ⚽ 섹션 · 완전 자동 분야 `jpfootball`(매일 1편)
- 2026-12-06 실제 Commons 확인 후 수정:
  - 원인: Commons 가 짧은 시간에 몰린 요청을 429 로 막음 → 전부 '사진 0장'으로 저장되던 버그. 요청 간격 + Retry-After 대기, 실패 결과는 저장 안 함
  - 원본 파일 받기는 429 로 막힘 → Wikimedia 표준 크기 썸네일(1920/1280/960px, thumb.wikimedia.org)로 받기
  - 파일 검색은 축구 낱말 + 일본 + 상대 + 연도가 모두 있어야 통과 (식물·외교 사진 제외), png(선발 명단 그림) 제외
  - Commons 경기 분류('X v Japan, 날짜', 'FIFA World Cup Match N, X v Japan')를 자동으로 찾아 목록 확장 (약 47경기 발견,
    사진 많은 경기: 2019 아시안컵 결승·준결승, 2018 월드컵 3경기, 2022 독일전, 2016·2019 나데시코 등)
  - 사진 장면 = 그 무렵 사진 1~3장을 확대·축소하며 넘기는 짧은 영상, 촬영자·라이선스 표기
  - 실제 사진 16장으로 벨기에전 영상 제작 확인 (대본은 가짜 LLM)

## 🗡 일본 시대극 하이라이트 (2026.12.07-1)
- `agent/classics.py` `JIDAI_FILMS` 6편: 人情紙風船(1937)·丹下左膳余話 百萬両の壺(1935)·河内山宗俊(1936) — 山中貞雄(1938년 사망),
  忠魂義烈 実録忠臣蔵(1928) — 牧野省三(1929년 사망), 元禄忠臣蔵(1941)·残菊物語(1939) — 溝口健二(1956년 사망).
- 기준: 일본 옛 저작권법(감독 사망 후 38년)과 공개 후 50년이 2004년 연장 전에 모두 끝난 작품 + Commons 에 실제 전편 영상이 있는 것.
  구로사와·이토 다이스케·이나가키·기누가사 작품은 아직 보호 중이라 제외. 雄呂血(1925)는 Commons 에 영상이 없어 제외.
- 화면: 🏠 홈 → 🧸 옛날 애니 아래 '🗡 일본 시대극' 선택 + 버튼 (기존 classic film 작업 그대로 사용).
- Commons 영상 파생본은 webm(vp9) 우선 — 3시간짜리 元禄忠臣蔵 360p mov 1.5GB → 480p webm 0.8GB (900MB 제한 안).
- `commons_videos` 가 429/503 에 Retry-After 만큼 기다렸다 다시 시도.

## 🔁 반복 루프 쇼츠 (2026.12.07-2) — 명화·고전 영화·시대극
- `agent/loop.py` + `make_classic(..., loop=True)` / CLI `classic film --loop` / `--ab`(같은 작품 📺 기본 + 🔁 루프 두 편).
- 형식: 0초에 실제 장면(제목 화면 없음) · 25초(`script.loop_seconds`) · 질문 하나·답 하나 · 답은 마지막 짧은 한 문장(약 2초)
  · 화면 글자는 위쪽 질문 한 줄뿐(자막·출처·구독 버튼·진행 막대 없음, `script.loop_subtitles` 로 자막 켜기) · 장면 자리 1080x1320(화면 69%).
- 이음매: 영화는 1번 장면 = AI 가 고른 위치의 장면 전환점부터, 마지막 장면 = 그 바로 앞 구간(클립 **끝** 부분을 써서 1번 시작 시각에 정확히 끝남).
  그림은 마지막 줌아웃 1.0 → 첫 장면 1.0 에서 줌인. 장면 사이 전환 효과 없음(컷), 끝 여운 0.25초, 배경음악 페이드 0.05/0.25초.
- 실제 『大列車強盗』 (Commons 480p) 로 시험: 0초 총잡이 장면, 마지막 화면(겨누는 장면) → 첫 화면(쏘는 장면)으로 이어짐, 18초.
- 화면: 🏠 홈 → 🎨/🎬 하이라이트의 '영상 형식' (기본값 🔁 루프 · 🆚 A/B · 📺 기본 · ⚡ 결과 먼저).

## 🔧 YouTube 소리 끊김 수정 (2026.12.17-1)
- 증상: PC 에서 틀면 괜찮은데 YouTube 에 올리면 중간에 소리가 끊김.
- 원인: 마지막 단계의 FFmpeg `loudnorm`(음량 맞추기, 3초 단위 처리)이 사용자 PC 의 최신 FFmpeg 에서 오디오를 3초씩 통째로
  빠뜨림 → mp4 오디오 타임스탬프에 구멍(패킷 하나가 2.98초). 올린 영상 「AIのハッキングをテトリスで防ぐ」 은 8.0초·16.8초에 3초씩,
  총 6초가 비어 있었음. PC 플레이어는 남은 소리를 이어서 틀고(대신 점점 화면보다 앞섬), YouTube 는 구멍 자리를 무음으로 둠.
- 수정: `composer.normalize_loudness` 가 음량을 직접 맞춤(측정 → 한 번에 이득 → 넘치는 곳만 10ms 단위로 누름), loudnorm 안 씀.
  `probe`/`validate` 가 오디오 구멍(패킷 > 0.2초)을 찾으면 제작 실패로 처리.
- 이미 만든 영상: `python -m agent fix-audio` (또는 🎬 만든 영상 ▸ 🔧 버튼) — 화면은 그대로, work/mix.wav 로 소리만 다시 붙임.
  원본은 `final_소리끊김_원본.mp4` 로 남김. 이미 올린 영상은 고친 파일로 다시 올려야 함.

## 🎨 색 공간 오류 · 61초 길이 허용 (2026.12.29-1)
- 오류: `Impossible to convert ... Color spaces: src: ycgco` — 최신 FFmpeg(2026 빌드)는 드문 색 공간(ycgco 등)으로 표시된
  소스 영상을 크기·형식 변환할 수 없음 (예전 FFmpeg 는 무시하고 진행). 최신 FFmpeg 로 재현 확인.
- 수정: `run_ffmpeg` 가 이 오류를 만나면 입력 파일 중 색 공간이 표준이 아닌 것만 `setparams` 로 bt709 표시를 바꾼 사본
  (`<이름>_bt709.mp4`, 한 번 만들면 다시 씀)으로 바꿔 한 번 더 실행. 모든 영상 단계(장면·클립·고전 영화 자르기 등)에 적용됨.
- 길이: `validate` 는 YouTube Shorts 최대 3분(180초)을 넘을 때만 실패. 목표 길이(60초)를 조금 넘으면 경고만 (61.13초 영상 통과).
- 최신 FFmpeg(N-131011, 2026-12-28 빌드)로 전체 테스트 실행해 확인.

## 🚀 업로드까지 한 번에 (2026.12.30-1)
- 🏠 홈 '할 일' 위 스위치 「🚀 업로드까지 한 번에」 → 아래 분석 버튼(① 오늘 트렌드 / 🧒 / ⚽ / 🇯🇵)에 `--auto` 가 붙음.
- `run-daily --auto`: 이번 실행만 require_approval=False · auto_upload=True · privacy=private 로 바꿔 실행
  (수집 → 주제 → 조사 → 대본 → 팩트체크 → 상위 N개 자동 승인 → 제작 → 비공개 업로드). 저장된 설정은 안 바뀜.
  리스크 표시 대본·기사 사진 미리보기 영상은 제외, 하루 최대 업로드 수 지킴. 끝나면 영상별 결과·YouTube 링크 출력.
