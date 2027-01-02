# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 프로젝트

현재 PC에서 재생 중인 음악을 감지해, 화면 위에 **클릭 투과(click-through)·항상 위(always-on-top)** 오버레이로 가사를 음악 흐름에 맞춰 실시간 트래킹하며 표시하는 Windows 전용 데스크톱 앱.

**기술 스택**: Python 3.14 · PySide6 6.11 · winrt 4 (winsdk는 Python 3.13부터 설치 파일이 없어 사용하지 않음) · requests · syncedlyrics(netease 소스용, 선택적)

## 개발 명령

```bash
# 앱 실행
python main.py

# 재시작 (실행 중인 앱을 정상 종료해 설정을 저장한 뒤 새로 시작)
python main.py --restart

# 의존성 설치 (목록은 pyproject.toml의 dependencies에서만 관리)
pip install -e .

# 자동 테스트 (약 20초, 사용자 설정·캐시와 인터넷은 사용하지 않음). 일부만: python -m unittest tests.test_fetcher
python -m unittest

# 깃허브에 올리거나 PR을 받으면 같은 테스트를 깨끗한 Windows에서 자동 실행 (.github/workflows/tests.yml, Python 3.13과 3.14)

# 배포용 실행 파일(zip) 만들기 (약 2분, 필요: pip install pyinstaller)
python packaging/build_exe.py

# 설치 파일까지 만들기 (약 3분, 필요: winget install JRSoftware.InnoSetup)
python packaging/build_exe.py --installer

# 코어 모듈 빠른 검증 (UI 없이)
python -c "from src.config import AppConfig; from src.sync.engine import SyncEngine; print('OK')"

# 전체 임포트 체인 확인
python -c "from src.config import load_config; from src.app import AppController; print('OK')"
```

## 아키텍처

```
main.py                      # 진입점 — QApplication + AppController.start()
src/
├── app.py                   # AppController: 모든 컴포넌트를 연결하는 중앙 조율자
├── instance.py              # 앱을 하나만 실행(잠금), 실행 중인 앱에 종료·관리 창 열기 요청 (QLocalServer), exit_process(충돌 없이 바로 종료)
├── log.py                   # 오류 기록 파일 설정 (app.log), describe(오류)
├── protect.py               # API 키 암호화 (Windows DPAPI)
├── config.py                # AppConfig dataclass + JSON 영속화 (load_config/save_config)
├── history.py               # SettingsHistory: 설정 되돌리기 (전체를 비교해 바뀐 항목만 기록)
├── backup.py                # 고른 가사·싱크·내 테마를 파일로 내보내고 불러옴
├── version.py               # VERSION: 앱의 버전, REPO: 깃허브 저장소 (업데이트 확인과 LRCLIB에 알리는 주소)
├── updater.py               # Updater: 새 버전 확인, 설치 파일을 받아 확인하고 실행
├── media/
│   ├── base.py              # TrackInfo dataclass
│   ├── gsmtc.py             # GsmtcWorker: QThread에서 asyncio로 GSMTC 이벤트 구독
│   ├── position.py          # PositionTracker: 재생 위치 추정 + 잘못된 위치 통지 무시
│   ├── rename.py            # RenameWatch: 재생 중에 곡의 이름만 바뀌었는지, 다음 곡인지 구분
│   ├── apple_music.py       # split_album: Apple Music이 가수와 함께 보내는 앨범을 나눔
│   └── service_filter.py    # ServiceFilter: 재생 서비스 판별(앱 ID/창 제목 대조) + 허용 목록 적용
├── lyrics/
│   ├── lrc_parser.py        # LRC 형식 파서 → list[LrcLine(time_ms, text)]
│   ├── normalizer.py        # 제목/아티스트 정규화
│   ├── matching.py          # TrackMatcher: 검색 후보가 재생 중인 곡인지 판정 (모든 소스 공유)
│   ├── song_guess.py        # 영상 제목에 묻힌 곡명 추정 (첫 검색이 실패했을 때의 재검색용)
│   ├── cache.py             # SQLite 가사 캐시 (~/.lyrics_overlay/cache.db)
│   ├── cache_file.py        # 저장 파일 열기(표 만들기, 온전한지 확인, 하루 한 번 사본), 깨진 파일 되살리기
│   ├── pronounce.py         # 발음 표기 (일본어→한글/로마자, 중국어→한글/병음)
│   ├── kana_romaji.py       # 가타카나 → 로마자 (헵번식)
│   ├── chinese_hangul.py    # 중국어 → 한글 (외래어 표기법)
│   ├── japanese_reading.py  # 일본어 단어 읽기를 문맥에 맞게 교정 (예외 단어 추가 위치)
│   ├── japanese_number.py   # 일본어 숫자 읽기 (13秒 → 十三秒, 단위에 따라 달라지는 읽기 표)
│   ├── rare_kanji.py        # 사전이 모르는 한자의 읽기 (옛 글자 변환, 동사 어간)
│   ├── language.py          # 가사 언어 감지, 제작 정보 줄 구분
│   ├── language_version.py  # 제목의 언어 버전 표시(KR Version 등) 찾기, 가사가 그 언어인지 확인
│   ├── romaji.py            # 로마자로 적은 일본어 가사 감지, 일본어 가사와 같은 노래인지 소리로 비교
│   ├── translator.py        # LyricsTranslator: 발음+번역 조율, 캐시, 실패 시 재시도 정책
│   ├── translators/         # 번역 서비스 (deepl, claude, google) — 선택한 서비스부터 PROVIDERS 순서로 자동 전환
│   ├── fetcher.py           # LyricsFetcher: ThreadPoolExecutor로 비동기 패치
│   ├── candidates.py        # CandidateSearch: 가사 직접 고르기용 후보 검색 (버리지 않고 정렬만)
│   ├── availability.py      # SourceUnavailable: 서버가 답하지 못한 검색을 "가사 없음"과 구분, Server: 거절한 서버를 쉬게 함
│   ├── race.py              # SearchRace: 동시 검색 결과 중 무엇을 언제 보여 줄지 결정 (대기 시간 상수)
│   └── sources/
│       ├── _synced.py       # syncedlyrics 헬퍼 (netease용, 연결 재사용)
│       ├── lrclib.py        # LRCLIB API (무료, LRC 제공, 1차 소스)
│       └── netease.py       # NetEase (syncedlyrics 경유, LRC, 일본/중화권 강점)
├── sync/
│   └── engine.py            # SyncEngine: bisect로 position → LyricState 매핑
└── ui/
    ├── theme.py             # 관리 창의 색(WindowColors, 오버레이 테마에서 계산)과 스타일시트
    ├── fonts.py             # 앱의 기본 글꼴(프리텐다드, fonts/ 폴더의 파일)과 일본어용 글꼴
    ├── icons.py             # 아이콘 목록(ICONS)과 그리기 (끝이 둥근 선으로 직접 그림)
    ├── widgets.py           # 공용 부품: SectionCard, ToggleSwitch, IconButton, LabeledButton, AlbumArt, ColumnScroll, page_title, note, text_style, ignore_wheel 등
    ├── sidebar.py           # Sidebar: 왼쪽 메뉴와 그 아래의 MiniPlayer
    ├── now_playing.py       # NowPlayingPage(앨범 그림 + 전체 가사), MiniPlayer
    ├── overlay.py           # LyricsOverlay: 클릭 투과 + 항상 위 반투명 창 (가사는 lyrics_view.py가 그림)
    ├── lyrics_view.py       # LyricsView: 가사 그리기, 현재 줄 따라가기, 줄 전환 애니메이션 (오버레이·재생 중 화면·미리 보기 공용)
    ├── playback_bar.py      # PlaybackBar: 재생 중 화면의 이전 곡·재생·다음 곡·반복 버튼
    ├── pause_hider.py       # PauseHider: 일시정지하면 오버레이 숨기기
    ├── overlay_colors.py    # 오버레이 테마 목록(PRESETS)과 글자·배경색 규칙
    ├── looks.py             # 고를 수 있는 모양(기본 테마 + 내 테마)의 목록과 적용 (테마 화면·트레이 공용)
    ├── theme_page.py        # ThemePage: 분류(테마·애니메이션·글꼴·색)별 모양 설정과 미리 보기
    ├── help_page.py         # HelpPage: 주제별 도움말 (글은 locales의 help_*)
    ├── lazy_list.py         # LazyRowList: 보이는 줄의 위젯만 만드는 목록
    ├── library.py           # LibraryPage: 저장된 가사 목록, 재검색·가사 고르기 버튼
    ├── lyrics_picker.py     # LyricsPicker: 가사 직접 고르기 창 (검색어 수정, 미리 보기)
    ├── main_window.py       # MainWindow: 왼쪽 메뉴 + 페이지 전환, 곡 정보를 화면에 전달
    ├── main_window_host.py  # MainWindowHost: 관리 창을 처음 열 때 만들고, 그동안 온 정보를 기억했다가 넘김
    ├── category_view.py     # CategoryView: 화면 제목 + 분류 탭 + 카드 (설정·테마 화면의 바탕)
    ├── undo_bar.py          # UndoBar: 자동 저장 안내와 되돌리기 버튼, 설정 항목이 있는 화면 표(_PLACES)
    ├── settings_page.py     # SettingsPage: 분류(일반·오버레이·재생 서비스·가사 검색·번역·단축키)별 설정
    ├── dialogs.py           # AppDialog(테마 색을 따르는 창), confirm(확인), ask_text(이름 입력)
    ├── welcome.py           # WelcomeDialog: 처음 실행 안내 (서비스 고르기, 오버레이 옮겨 보기, 단축키)
    ├── color_dialog.py      # 색 고르기 창 (색상판, 색 번호, 추천 색, 화면에서 고르기)
    ├── menu.py              # PopupMenu: 관리 창과 같은 모양의 메뉴 (트레이·보관함 공용)
    ├── tray.py              # SystemTray: 트레이 아이콘 + 컨텍스트 메뉴
    ├── hotkeys.py           # HotkeyManager: Windows(RegisterHotKey)에 전역 단축키 등록·변경
    ├── backup_card.py       # BackupCard: 설정의 백업 내보내기·불러오기
    ├── update_card.py       # UpdateCard: 설정의 지금 버전, 새 버전 확인·업데이트
    └── hotkey_card.py       # HotkeyCard: 설정에서 키를 눌러 단축키 바꾸기
tests/                       # 자동 테스트 (표준 unittest). __init__.py가 설정·캐시 경로를 임시 폴더로 바꾸고 접속을 차단
```

### 신호 흐름

```
GsmtcWorker(QThread)
  track_changed  →  AppController._on_track_changed  →  LyricsFetcher.fetch_async
  track_renamed  →  AppController._on_track_renamed  (같은 곡으로 기억하고 가사 유지)
  thumbnail_ready →  MainWindowHost.set_thumbnail → MainWindow

LyricsFetcher(ThreadPool)
  lyrics_ready   →  SyncEngine.load_lrc   (싱크 가사)
  plain_ready    →  SyncEngine.load_plain  (plain 가사)
  fetch_failed   →  Overlay.set_no_lyrics
  fetch_interrupted → Overlay.set_unavailable, 잠시 뒤 다시 검색

QTimer 100ms → AppController._tick → SyncEngine.get_state(position) → Overlay.update_state
```

### 핵심 설계 결정

- **GSMTC 외삽**: 플레이어가 알려 준 위치에 `last_updated_time` 이후 흐른 시간을 더해 100ms마다 위치 추정 (Firefox는 약 15초마다만 push). 이미 반영한 통지와 길이·위치가 모두 0인 빈 통지는 무시해 가사가 처음으로 튀지 않게 함. 배속(`playback_rate`)이면 흐른 시간에 배속을 곱하고, 멈춘 동안 0으로 알려 오는 값은 무시
- **Apple Music과 플로**: 앱은 앱 ID로 판별(`service_filter._APPS`). 플로 PC 앱은 `com.music-flo.www`(설치 파일에서 확인, 실제 재생은 확인하지 못함)이고, Edge의 앱 창은 앱 ID에 사이트 주소가 들어 있음. 웹 플레이어는 창 제목에 곡명이 나오지 않아 서비스 이름만으로 판별하고(`_MUSIC_SITES`), 유튜브 창이 있으면 미리 보기일 수 있어 인정하지 않음. 가려진 유튜브가 자동으로 튼 다음 영상이 플로로 잡히지 않도록, 제목으로 확인한 유튜브나 창으로 확인한 웹 플레이어에서 12초(`_BREAK_SEC`) 안에 이어진 재생은 보이는 창이 바뀌어도 같은 서비스로 봄(`_site_of`). 확인하지 못한 판정(기타 등)은 근거로 쓰지 말 것. 플로를 듣는 중에 유튜브 창이 잠깐 보인 뒤로 계속 막혔음. 대신 유튜브를 보다가 12초 안에 플로를 틀면, 그만큼 쉴 때까지 유튜브로 봄. 같은 곡이면 오래 멈췄다가 틀어도 같은 서비스로 봄. 단, 유튜브로 본 곡은 웹 플레이어 창만 보이면 다시 판단(그러지 않으면 잘못 본 플로가 풀리지 않음). Apple Music 앱은 가수 칸에 `가수 — 앨범`을 넣어 보내므로 `gsmtc._Props`가 읽을 때 나눔(`apple_music.split_album`)
- **막힌 이유 안내**: `media_blocked`가 판별한 서비스를 함께 알리고, 관리 창(`MainWindow._idle_status`)과 트레이 메뉴의 맨 위(`SystemTray._show_blocked_reason`)에 표시. 유튜브와 기타는 웹 플레이어를 잘못 본 것일 수 있어 단정하지 않고 탭을 별도 창으로 여는 방법도 적음. 영상을 볼 때마다 뜨지 않도록 알림은 쓰지 않음
- **서비스 추가**: `SERVICES`와 `_APPS`, locales의 `service_<이름>`. 음악 서비스면 `DEFAULT_ALLOWED`에도 넣으면 기존 사용자에게도 한 번 켜 줌(`config.known_services`에 없는 것만, 사용자가 끈 서비스는 그대로)
- **허용 서비스**: `config.allowed_services`에 있는 서비스만 가사 표시. 브라우저는 PWA도 같은 앱 ID로 잡혀, 곡 제목이 `YouTube Music` 창 제목에 있는지로 유튜브와 구분. 유튜브 뮤직 창은 있는데 3초간 일치하지 않으면 **허용하고 알림**. 단, 유튜브 뮤직 창이 비어 있거나 이미 확인한 다른 곡을 표시 중이고, 유튜브 창이 떠 있거나 이번 실행에서 유튜브 뮤직을 확인한 적이 있으면 유튜브 뮤직이 아니라고 보고 허용 목록을 따름(유튜브 미리 보기 등). 유튜브 뮤직은 재생 중에 곡명의 언어를 바꿔(`kaiju` → `怪獣`) 창 제목과 달라지기도 하므로, 창 제목으로 한 번 확인한 재생 세션은 그 프로세스에 유튜브 뮤직 창만 있는 동안(PWA) 계속 유튜브 뮤직으로 봄(`_shows_only_music`)
- **유튜브 뮤직의 재생 세션**: 프로세스마다 하나만(`ServiceFilter._music_sessions`), 창 제목에 지금 그 곡이 표시될 때만 기록. 제목과 가수가 같다는 이유로 다른 세션을 믿지 말 것. 유튜브 뮤직에서 들은 곡의 영상이 유튜브에서 미리 보기로 재생되면, 그 뒤의 모든 유튜브 영상이 유튜브 뮤직으로 잡혔음. 세션 목록을 다시 읽어 객체가 바뀌면 `forget_session`으로 알리고, 같은 곡의 새 객체가 직후에만 이어받음
- **처음 보는 브라우저**: 앱 ID가 `_BROWSER_APP_ID`에 없어도 유튜브·유튜브 뮤직 창에 같은 제목이 있으면 그 서비스로 보고, 없으면 기타. Dia·Arc(`TheBrowserCompany`)는 창 종류가 알려지지 않아 창을 띄운 프로세스의 앱 ID로 찾음(`_packaged_windows`). 판별 결과는 앱 ID별로 한 번씩 `app.log`에 남음(제목은 남기지 않음). 일시정지 중이거나 판정을 기다리는 동안은 기록하지 않으므로, `unknown`은 재생 중에 끝내 구분하지 못했다는 뜻
- **클릭 투과**: `Qt.WindowTransparentForInput` 플래그 토글. 비활성 시 드래그 이동 가능
- **화면 구성이 바뀔 때**: `overlay.x, y`는 사용자가 정한 자리로, 직접 끌거나 모니터를 고를 때만 저장. 해상도가 낮아지거나 모니터를 빼서 보이지 않으면 창만 보이는 곳으로 옮기고(`LyricsOverlay._visible_place`) 설정은 그대로 두어, 화면이 돌아오면 정한 자리로 복귀. 일부러 화면 끝에 걸쳐 둔 창은 옮기지 않음. 지금 실제 자리가 필요하면 설정 대신 `AppController.overlay_area()` 사용
- **재생 중에 바뀐 곡명**: 유튜브 뮤직은 시작한 지 2~10초 안에 제목을 다른 언어로 바꾸기도 함(`怪獣` → `Kaiju`). 가수가 같고 제목의 문자 종류가 다르면 `RenameWatch`가 곡 길이가 그대로인지 확인하고, 결론이 날 때까지(길면 20초) 보여 주던 가사를 유지. 같은 곡이면 `config.track_names`(다른 이름 → 저장한 식별자)에 기억해, 다음부터 `TrackInfo.track_id()`가 저장한 식별자를 반환. 새 이름 쪽에만 직접 고른 가사나 싱크가 있으면 그쪽을 쓰고, 양쪽 모두 있으면 합치지 않음. 지금 이름으로 만든 식별자가 필요하면 `name_id()` 사용
- **멈춘 채로 앱을 켰을 때**: 멈춘 유튜브 뮤직은 창 제목에 곡명이 없음. 앱을 켠 뒤 아무것도 재생되지 않은 동안에만, 전에 가사를 저장한 곡이거나 유튜브 창이 없으면 유튜브 뮤직으로 봄(`ServiceFilter._was_playing_music`). 재생하면 창 제목으로 다시 판별
- **플레이어를 닫았을 때**: 따라가던 재생이 5초(`gsmtc._ENDED_SEC`) 동안 보이지 않거나 제목 없이 멈춰 있으면 `media_ended`로 알려 가사를 비움. 정지 알림 없이 사라지기도 해, 그대로 두면 가사가 계속 흘러감. 세션 목록을 다시 읽으면 같은 재생도 새 객체로 오므로 앱 ID·제목·가수로도 비교
- **곡을 넘기는 순간**: 크롬과 Edge는 재생 세션이 0.3초쯤 사라졌다가 새로 생기고, 파이어폭스는 다음 곡을 0.5초쯤 멈춘 상태로 먼저 알림. 그동안 다른 앱에 멈춰 둔 곡(Spotify 등)으로 옮기지 않도록 `GsmtcWorker._is_changing`이 2초(`_CHANGING_SEC`)까지 기다리고, `_pick`은 곡·세션·앱이 같은 순으로 고름. 재생 중인 다른 곡으로는 바로 옮김. 그동안 다른 앱의 꺼 둔 영상이 재생 중이어도 기다리고, 듣던 플레이어에서 꺼 둔 것을 재생하면 바로 비움(`blocked_here`). 웹 플레이어는 멈춘 곡도 판별하지만(`_site_of(playing=False)`) 기억하거나 재생으로 기록하지 않음
- **닫힌 세션**: 창을 닫은 직후에 목록을 읽으면 닫힌 세션이 남아 마지막 곡을 계속 답함. 상태가 `CLOSED`인 세션은 없는 것으로 봄(`GsmtcWorker._refresh`). 곡을 열지 않은 유튜브 뮤직은 가수 없이 `YouTube Music`이라고만 알려 오므로, 멈춘 채 가수가 없는 세션은 빈 것으로 봄(따라가면 앱이 곡으로 보지 않아 이전 가사가 남음). 재생 중이면 광고일 수 있으므로 계속 따라갈 것. 놓으면 다음 곡이 광고의 길이를 받음
- **늦게 오는 곡 길이**: 곡 정보는 앨범 그림 때문에 한 번 더 오기도 함. 이전 곡과 똑같은 길이는 남아 있던 값일 수 있어, 3초 뒤에 새로 알려 오거나 20초가 지나야 받아들임(`_is_same_length`). 곡 정보가 한 번 더 올 때 `TrackInfo`를 새로 만들면 나중에 온 길이가 앱과 검색에 전해지지 않으므로, 같은 곡이면 알려 둔 객체를 고침(`GsmtcWorker._emit_track`)
- **가사를 볼 곳이 없으면 검색하지 않음**: 오버레이가 꺼져 있고 재생 중 화면도 보이지 않을 때(`AppController._are_lyrics_shown`). 미룬 검색(`_search_skipped`)은 둘 중 하나가 보이면 시작
- **오프셋 캐싱**: 트랙별 싱크 오프셋을 `config.track_offsets[track_id]`에 저장해 재생 시 자동 복원. `reset_offset`은 저장한 값을 지워 기본 오프셋으로 되돌림
- **줄을 눌러 노래 옮기기**: 재생 중 화면에서 줄을 한 번 누르면 노래를 그 줄로 옮김(`AppController.seek_to_line` → `GsmtcWorker.seek`). 유튜브는 광고 중에 요청을 무시하면서도 성공했다고 답하므로 `_change_position`이 위치가 정말 바뀌었는지 확인하고, 아니면 `seek_failed`로 안내. 한 번인지 두 번인지는 `LyricsView`가 0.3초(`_CLICK_WAIT_MS`) 기다려 정함. 기다리지 않으면 더블클릭으로 싱크를 맞출 때 노래가 먼저 움직임
- **재생 조작 버튼**: 버튼은 `GsmtcWorker`에 요청만 하고, 모양은 플레이어가 알려 준 상태(`playback_changed`, `controls_changed`)를 따름. 곡이 바뀌는 순간에는 아무 조작도 못 한다고 잠깐 알려 오므로 `PlaybackBar`가 0.5초 기다렸다가 흐리게 함
- **반복은 있는 기능을 먼저 사용**: 플레이어가 반복을 지원하면(`is_repeat_enabled`, Spotify) 그 상태를 직접 바꾸고 플레이어에서 바꾼 것도 따름. 이때는 앱을 꺼도 플레이어의 반복이 남음. 곡이 바뀌는 순간에는 반복을 못 한다고 알려 오므로 반복 기능이 있는 앱인지는 기억해 둠(`_repeat_apps`). `winrt-Windows.Media`가 없으면 아래 방식만 사용
- **직접 처리하는 한 곡 반복**: 브라우저는 Windows의 반복 조작을 지원하지 않으므로, 곡이 끝나기 1초 전에 처음으로 옮김(`GsmtcWorker._repeat_if_ending`). 옮기지 못하면 되풀이하지 않고, 다음 곡으로 넘어간 뒤에 알림(먼저 알리면 곡이 바뀌며 안내가 지워지고, 광고가 끝난 것을 실패로 잘못 봄). 곡 길이를 모르면 반복하지 않음. 잊고 지내지 않도록 저장하지 않으며, 관리 창을 닫아도 끌 수 있게 트레이에도 있음(지원하지 않는 플레이어면 켤 수 없고, 트레이에서 바꾸면 오버레이에 결과를 표시)
- **워커의 신호**: `GsmtcWorker`의 신호는 다른 스레드에서 오므로 `AppController`의 메서드에 연결할 것. lambda나 `MainWindowHost`(QObject가 아님)에 연결하면 그 스레드에서 화면을 고쳐 앱이 멈출 수 있음
- **줄을 더블클릭해 싱크 맞추기**: 재생 중 화면에서 두 번 누른 줄이 처음 누른 순간에 시작하도록 오프셋을 정함(`AppController.sync_to_line`). `LyricsView.load(pick_lines=True)`로 띄운 가사만 누를 수 있고 오버레이는 창을 끌어야 하므로 제외. 싱크 되돌리기는 한 단계만 가능하며, 가사가 바뀌거나 다른 방법으로 오프셋을 바꾸면 감춤. 커버마다 어긋난 정도가 다르므로 같은 가사라도 오프셋은 공유하지 않음
- **소스 선택 (싱크 우선)**: 캐시 → 로컬 폴더 → 온라인 소스(lrclib/netease) **동시 병렬 요청**. 응답들 중 ① 싱크(LRC) 가사 1순위, ② 싱크가 여럿이면 `source_priority` 순서로 tiebreak, ③ 싱크가 없으면 plain 가사. 단, 가수까지 확인한 결과(`TrackMatcher.is_verified` → 결과의 `verified`)가 소스 순서보다 먼저이고, 제목만 같은 결과뿐이면 1.5초까지 나머지 소스를 기다림. lrclib에 없으면 다른 소스를 기다리지 않고 폴백(원곡추출/embedded/별칭/title-only/추정한 곡명)을 시작. 캐시 히트 시 즉시 반환
- **뺀 소스**: Musixmatch·Genius·AZLyrics는 허락 없는 비공개 API나 페이지 긁기로 가사를 가져와 뺐음(Musixmatch는 비슷한 프로그램에 제거를 요구한 적이 있음). 다시 넣지 말 것. 예전에 저장한 곡은 그대로 쓰고, 설정의 순서에서는 `config._update_sources`가 뺌
- **서버끼리 대조하기**: 한 번 보여 준 가사는 바꾸지 않음(사용자 결정). 가수를 확인하지 못한 싱크 가사는 `SearchRace._confirmed`가 다른 가사와 비교: 서로 다른 서버의 가사가 같으면(곡 길이를 알 때만) 나머지를 기다리지 않고, 가수까지 확인한 싱크 없는 가사와 다른 노래면 싱크 없는 가사를 고름. 한글 제목(커버와, 가나가 함께 있는 번역 제목은 제외)인데 일본어 가사면 가수를 확인한 한국어 가사를 1.5초까지 기다림
- **동명이곡 거르기**: 가수가 일치하거나(커버는 제목에 적힌 원곡 가수 포함), 확인할 수 없으면 제목·곡 길이가 맞아야 채택. 맞는 후보가 없으면 엉뚱한 가사 대신 실패로 처리. 가수를 확인하지 못한 후보는 다른 언어로 부른 버전 표시(`Russian ver.` 등, `language_version.has_mark`)가 있거나 가사가 러시아어면 거절
- **제목에 적힌 언어 버전**: 같은 가수가 다른 언어로 부른 버전은 제목과 곡 길이가 같아 가수까지 맞아도 구분되지 않음. 제목에 `KR Version`, `日本語版` 같은 표시가 있으면 다른 언어로 표시된 후보를 거절하고, 가사가 그 언어인지도 확인해 아니면 다음 후보를 봄(`TrackMatcher.in_right_language`). 표시를 빼고도 검색하며, 표시는 여러 곡에 똑같이 붙으므로 제목을 비교할 때는 뺌(`without_mark`). 여러 언어를 적은 표시(`KOR/ENG Ver.`)는 섞어 부른 것이므로 가사의 언어는 확인하지 않고, 같은 언어들이 적힌 후보를 먼저 고름(`version_languages`). `Korean cover`는 한국인이 불렀다는 뜻일 수도 있어 언어를 정하는 데 쓰지 않음. 새 표기는 `language_version._NAMES`에 추가
- **한글로 적힌 외국 가수**: 서버는 `아도`로 Ado를 찾지 못하므로, 가수만 한글이고 제목에는 한글이 없는 곡(커버 제외)은 로마자 이름으로도 동시에 검색(`LyricsFetcher._roman_singer`)
- **영상 제목 속 곡명**: 따옴표·홍보 문구·커버 표시가 섞인 제목은 `song_guess.guess_songs`가 곡명을 추정하고, 첫 검색이 실패했을 때만 lrclib과 NetEase에서 다시 검색. 추정한 곡명은 짧고 흔해 동명이곡이 많으므로 판정은 더 엄격한 `GuessMatcher`를 사용. 새 제목 형태는 정규화 규칙(`normalizer.py`, 모든 곡의 첫 검색이 바뀜)보다 여기에 추가하고 `tests/test_song_guess.py`에 사례를 넣을 것
- **원곡 가수를 알 수 없는 커버**: `유령도쿄／Cover`처럼 번역한 제목만 있으면, 그 제목으로 lrclib에 등록된 노래가 하나뿐일 때만(3개 이상 등록되고 가사가 모두 같은 노래) 채택(`LrclibSearch.search_only_song`). `appetite`처럼 짧거나 같은 제목의 다른 노래가 있으면 찾지 않음
- **풀린 글자**: 맥에서 만든 제목은 한글이 자음과 모음으로 풀려 있어(NFD) 서버가 찾지 못하므로 검색할 때 `normalizer.compose`로 합침. `track_id`는 저장된 가사와 연결이 끊기지 않도록 원래 글자를 그대로 사용
- **가사 직접 고르기**: 고른 가사는 캐시에 `chosen=1`로 저장되어 자동 검색이 덮어쓰지 않음(`cache.put`은 건너뛰고 `cache.replace`만 바꿈). 가사 내용이 바뀌면 번역과 트랙 오프셋을 초기화. 재검색은 새 가사를 찾았을 때만 기존 가사를 바꿈. 고른 가사를 지우면 맞춘 싱크도 지우고, 자동으로 찾은 가사를 지우면 싱크는 남김(같은 가사를 다시 찾음)
- **깨진 저장 파일**: 열 때 `quick_check`로 확인하고 하루에 한 번 `cache.backup.db`를 만듦. 깨졌으면 `cache.broken.db`로 옮기고, 읽히는 내용에 사본의 내용을 더해 새로 만든 뒤 트레이로 알림(`cache_file.repair`). 새 파일을 다 만든 뒤에 바꾸므로, 도중에 실패하면 그대로 두고 다음에 다시 시도. 잠김이나 디스크 부족은 파일을 바꾸지 않음(`is_broken`). `cache.py`에서 데이터베이스를 쓰는 함수에는 `@_locked`를 붙이고 그 안에서 다른 `@_locked` 함수를 부르지 말 것(멈춤). 열을 추가하면 `_DDL`과 `_ADDED_COLUMNS`에 함께 추가
- **저장 파일을 쓰지 못할 때**: 디스크가 가득 차거나 파일이 잠겨도 찾은 가사와 번역은 보여 줌. 검색·번역 중에 쓰는 `cache.py`의 함수는 `@_optional`이 오류를 기록만 하고 넘기며, 저장하지 못했으면 실행할 때마다 한 번 트레이로 알림(`on_save_failed`). 사용자가 시킨 일(`replace`, `delete`, `list_all`, `read` 등)은 `cache.ERRORS`를 일으키므로 부르는 쪽에서 안내할 것. 저장된 가사를 읽지 못했을 때는 `put`하지 말 것. 읽지 못한 것을 없는 것으로 보면 있던 가사를 덮음(`LyricsFetcher._read_saved`). 가사를 바꾸다 실패하면 이전 가사의 번역·싱크와 어긋나지 않게 바꾸지 않음
- **싱크 없는 가사**: 곡 길이에 대한 비율로 위치를 어림해 스크롤(`SyncEngine._plain_state`). 저장한 지 7일이 지난 곡은 재생할 때 배경에서 다시 검색해 싱크 가사를 찾았을 때만 교체. 직접 고른 가사와 로컬 파일은 제외
- **옛 가사 다시 확인**: 엉뚱한 곡을 받아들이던 판정 규칙을 고치면 `matching.RULES_VERSION`을 올릴 것. 이전 버전으로 저장한 싱크 가사는 재생할 때 배경에서 다시 검색해 **다른 노래의 가사였을 때만** 교체(`LyricsFetcher._recheck`, `same_lyrics`). 새 가사의 가수를 확인하지 못했으면 교체하지 않음. 같은 노래면 번역과 오프셋을 유지하도록 그대로 두고 다시 확인하지 않음. 찾지 못했거나 새 가사만 로마자·영어라 비교할 수 없으면 그대로 두고 7일 뒤 재시도. 곡 길이를 모르면 확인하지 않음
- **일본어 가사를 로마자보다 우선**: 고른 가사가 로마자면(`romaji.is_romaji`) 같은 노래의 일본어 가사를 lrclib에서 더 찾고(`LrclibSearch._in_japanese`, 최대 2초), 다른 소스의 일본어 가사도 기다림(`race.py`). 같은 노래인지는 가나 부분의 소리로 확인하므로 가수·제목 표기가 달라도 되지만, 곡 길이는 로마자 가사만큼 맞아야 함. 로마자로 저장된 곡은 재생할 때 확인하고(이후 7일마다) 일본어 가사를 찾으면 교체(`_recheck`)
- **같은 가사의 싱크 등록본 찾기**: lrclib에서 가수까지 확인한 싱크 없는 가사만 찾으면, 가사가 같고 싱크도 있는 등록본을 더 찾음(`LrclibSearch.search_synced_copy`, 요청 최대 4번). 같은 노래가 다른 언어의 제목으로 따로 등록된 경우가 많기 때문(`여로` = `Voyage`). 제목과 가수가 달라도 되므로 가사는 `is_complete_copy`(한국어판과 일본어판을 혼동하지 않도록 한글·일본어 부분끼리 비교, 일부만 적은 가사는 거절), 길이는 `fitting_sync`로 확인함(재생 중인 곡과 12초 이내, 모르면 등록본과 3초 이내). 제목과 가수로 모두 찾아본 뒤 같은 가수의 것을 먼저 고름. 순위는 설정한 소스 다음, 원곡 재검색보다 앞. 다른 소스를 1초까지 기다린 뒤 시작하고, 거절당해도 검색 실패로 치지 않음
- **서버가 답하지 못한 검색**: 소스는 연결 끊김·거절(403, 429, 5xx 등)이면 None 대신 `handle_failure(log, 하던 일, e)`로 `SourceUnavailable`을 일으키고, 검색을 이어서 시도할 때는 `or` 대신 `first_found`를 쓸 것. 다른 소스에서도 찾지 못했으면 "가사 없음"으로 저장하지 않고, 재생 중이면 30초·1분·2분·5분(이후 5분마다) 뒤 다시 검색(`AppController._retry_fetch`)
- **서버 요청 제한**: lrclib과 NetEase는 짧은 시간에 수십 번 요청하면 거절함(429 등). 저장된 곡 전체를 한꺼번에 다시 검색하지 말 것. 검색 규칙을 고친 뒤의 비교는 저장된 응답을 쓰는 `.claude/skills/lyrics-search-tuning/scripts/replay.py`로 할 것
- **곡을 빨리 넘길 때**: 3초 안에 이어서 바뀐 곡은 저장된 가사만 바로 보여 주고, 넘길 때마다 0.5초씩(최대 1.5초) 기다려 아직 듣고 있을 때만 검색. 저장된 가사를 다시 확인하는 것도 5초 들은 뒤에 시작(`LyricsFetcher._is_staying`). 모두 검색하면 10초에 60번 넘게 요청해 거절당함
- **거절한 서버 쉬게 하기**: 소스의 모든 요청은 `SERVER.ask`를 거침. 거절(403, 429, 본문의 거절 코드는 `PermissionError`로 알림)당하면 5분, 이어서 또 거절당하면 10·20·30분 동안 요청하지 않고 바로 `SourceUnavailable(retry_after)`을 일으킴. 연결 끊김과 5xx는 쉬지 않음. 사용자가 직접 시킨 후보 검색은 `by_user=True`로 쉬는 중에도 요청
- **거절 중에 찾은 가사**: 답하지 못한 서버가 있으면 가수까지 확인한 싱크 가사만 확정하고, 나머지는 `settled=False`로 저장해 10분이 지난 뒤 재생할 때 다시 확인(`cache._PROVISIONAL`). 재검색에서는 저장된 가사가 있으면 바꾸지 않음
- **Google 번역 바꾸기**: 번역은 만든 서비스(`translations.provider`)와 함께 저장. `google`로 저장된 곡은 재생할 때 저장된 번역을 먼저 보여 주고, 선택한 서비스로만 다시 번역해 바꿈(`LyricsTranslator._upgrade`). 실패해도 알리지 않음. `provider`가 NULL이면 어디서 번역했는지 모르므로 그대로 둠
- **Claude 모델 고르기**: 설정에는 `claude.MODELS`의 키(`opus`, `sonnet`, `haiku`)만 저장하므로 새 버전이 나오면 값만 바꿀 것. 기본은 Sonnet. Haiku는 거절 시 대체 모델(`fallbacks`)을 지원하지 않아 빼고 보냄. 모델을 바꿔도 저장된 번역은 그대로 둠
- **같은 가사의 번역 다시 쓰기**: 가사가 모두 같으면(시각과 빈 줄은 달라도 됨) 다른 이름으로 저장된 곡의 번역을 서비스 이름과 함께 복사(`cache.shared_translation`). 선택한 서비스의 번역이 먼저이고, 이미 번역이 있는 곡은 Google 번역을 선택한 서비스의 것으로 바꿀 때만 사용. 사용자가 누른 다시 번역은 항상 새로 요청
- **한 줄에 섞인 번역**: DeepL은 짧은 줄의 번역에 문맥(`context`)으로 보낸 다른 줄까지 넣기도 함. 원문보다 너무 긴 줄(`has_other_lines`)은 문맥 없이 다시 요청하고, 그래도 길면 비움. 이미 저장된 곡은 그 줄을 비워 보여 주고 선택한 서비스로 다시 번역
- **번역 요청의 시간 제한**: deep-translator는 응답을 끝없이 기다리므로 `google._translator`가 그 라이브러리 안의 `requests`만 시간 제한이 있는 것으로 바꿈. 한 곡에 쓰는 시간도 120초로 제한
- **번역 키 문제 알리기**: 키가 틀리거나(`AUTH`) 한도를 다 쓰면(`QUOTA`) 다른 서비스로 번역하더라도 `LyricsTranslator.key_problem`으로 한 번 알리고, 풀리거나 키를 바꿀 때까지 설정의 번역에 표시. 한 번뿐인 안내이므로 오버레이가 보이지 않으면 트레이로 알리고, 이어지는 번역 결과 안내(`_notice`)가 덮지 않게 함. 연결 실패(`BUSY`)와 Google의 일시적 거절(`LIMITED`)은 사용자가 고칠 것이 아니므로 제외. 키가 없는 사람에게 Google의 일시적 실패를 키 입력 안내로 보여 주지 말 것
- **재생 중에 언어를 바꿀 때**: `AppController._on_language_changed`가 이전 언어의 번역을 지우고 새 언어로 다시 요청. 그 뒤에 도착한 이전 언어의 번역은 저장만 하고 표시하지 않음(`LyricsTranslator._latest_lang`)
- **다시 번역**: 기존 번역이 있으면 선택한 서비스만 사용하고, 실패하면 기존 번역 유지. 최근 오류로 쉬는 서비스도 다시 묻되, 대신 쓰는 서비스의 키 문제(`AUTH`, `QUOTA`)는 그대로 건너뜀
- **단축키 방식**: 키보드 훅으로 눌린 키를 직접 기억하는 방식(keyboard 라이브러리)은 사용하지 말 것. 뗐다는 신호를 놓친 키가 하나만 있어도 모든 단축키가 멈추고(키 코드가 0인 키가 눌린 채로 남는 PC가 있었음), PC가 바쁘면 Windows가 훅을 조용히 끊음. `RegisterHotKey`는 등록한 스레드에만 알리므로 `hotkeys._Listener` 스레드가 등록·해제·대기를 모두 맡음. 다른 프로그램이 먼저 쓰는 키는 등록되지 않으며, 시작할 때 트레이와 설정 화면에서 알림(`unavailable`)
- **단축키 추가**: `HotkeyConfig` 항목, `HotkeyManager.register_all`의 콜백, locales의 `hk_<항목 이름>`을 함께 추가하면 설정 화면에 자동 표시
- **API 키 저장**: 이름이 `_api_key`로 끝나는 설정 항목은 `save_config`가 자동으로 암호화. 메모리의 `AppConfig`에는 원래 값이 있으므로 출력하거나 기록하지 말 것
- **오버레이 색**: `OverlayColors`에서만 만들고 색을 직접 적지 않음. 오버레이에 새 라벨을 추가하면 `apply_style`에서도 다시 칠할 것. 테마 추가는 `PRESETS` 한 줄과 locales의 `theme_<이름>`
- **가사 그리기**: 줄마다 위젯을 두지 않고 `LyricsView`가 직접 그림. 모든 줄이 현재 줄 크기로 자리를 잡고 나머지는 줄여 그려서, 줄이 바뀌어도 높이가 그대로라 움직임이 끊기지 않음. 모양은 `LyricsStyle`로만 전달
- **오버레이 기본 높이**: 168 (`OverlayConfig.height`). 발음과 번역이 붙은 일본어 줄은 대부분 96~104이고 곡 이름과 싱크 표시가 58을 차지하므로, 줄이면 처음 설치한 사람의 가사가 잘림. 그래도 창보다 큰 줄은 가사부터 보이게 위를 맞춤(`LyricsView._target_scroll`)
- **싱크 없는 가사의 색**: 강조할 줄이 없으므로 모든 줄을 `LyricsView._plain_colors`로 그림. 싱크 가사의 멀리 있는 줄 색을 쓰면 곡 내내 읽기 어려움
- **재생 중 화면의 배치**: 앨범 그림·제목·버튼 한 줄을 세로 가운데에 둠. 상태 글과 싱크 되돌리기는 그 아래의 남는 자리(`extra`)에 두어, 나타나거나 사라져도 위의 것이 움직이지 않게 함. 가사가 보이면 상태 글은 4초 뒤 감추고(`MainWindow._hide_status`), 가사가 없을 때는 이유이므로 남김. 버튼 한 줄이 236이므로 `_ART_SIZES`의 작은 값을 그보다 줄이지 말 것
- **왼쪽 메뉴의 너비**: 창 너비에 맞춰 200~248(`Sidebar.fit`). 더 넓히면 가장 작은 창에서 영어 설정 분류 이름이 잘리고 가사 자리가 모자람
- **가사 간격과 강조**: `overlay.line_gap`(줄 사이)·`row_gap`(가사·발음·번역 사이)·`emphasis`(현재 줄의 색, `lyrics_view.EMPHASES`와 locales의 `emphasis_<이름>`). 설정의 오버레이에 있고, 애니메이션처럼 내 테마에는 넣지 않음. 간격은 오버레이와 테마 미리 보기에만, 강조 방식은 재생 중 화면에도 적용
- **그리기 비용**: 줄마다 그려 둔 그림(`LyricsView._sprites`)을 옮기기만 하고 강조가 바뀌는 줄만 새로 그림. 움직이는 동안에는 글자가 있는 세로 띠(`_band`)만 다시 칠함. 줄의 모습을 바꾸는 항목을 추가하면 `_relayout`을 거치게 해 그림을 버릴 것. 창 전체 크기의 그림을 매 장면 만들면 1600×900에서 CPU를 5배 씀
- **재생 감지 재시작**: 연결하지 못하거나 10번 연달아 읽지 못하면 `GsmtcWorker._keep_watching`이 2·5·15·60초(이후 60초마다) 뒤 다시 연결
- **일시정지하면 숨기기**: `overlay.hide_when_paused`. 숨긴 동안에도 사용자가 켜 둔 것이므로, 검색할지 정할 때는 `_overlay.isVisible()` 대신 `AppController.is_overlay_visible()`을 사용. 단축키로 직접 표시하거나 잠금을 풀면 숨기지 않음
- **하나만 실행**: `main.py`가 `acquire_instance_lock`을 얻지 못하면 실행 중인 앱의 관리 창만 열고 끝남
- **재생 감지 비용**: 곡 정보 읽기가 가장 비싸므로 `gsmtc._Watched`가 변경 알림이 온 뒤 2초 동안과, 알림을 놓쳤을 때를 대비한 5초 간격으로만 읽음. 0.5초 주기에서는 재생 상태와 창 제목만 확인
- **제작 정보 줄**: NetEase가 붙이는 `作词 : …` 같은 줄은 `language.is_credit`으로 구분해 언어 판별과 발음에서 제외(가사 화면에는 표시). 새 이름표는 `_CREDIT_WORD`에 추가. `【이름】: 가사`처럼 부르는 사람을 적은 줄은 가사이므로 제외하지 말 것
- **발음 사전 메모리**: pypinyin은 약 50MB를 쓰므로 곡마다 `pronounce_lines`가 끝나면 내림. pypinyin의 단어 사전을 빼면(`PYPINYIN_NO_PHRASES`) 银行을 잘못 읽으므로 사용하지 말 것. 가사 전체의 발음은 `pronounce`를 직접 반복하지 말고 `pronounce_lines` 사용
- **숫자 읽기**: `write_digits`가 아라비아 숫자를 한자로 바꾼 뒤 사전이 단위와 함께 읽고, `read_number`가 틀린 읽기(`三百`, `九時`, `二日`)를 바로잡음. 단위에 따라 달라지는 읽기는 `japanese_number.py`의 표에, 사전이 단위로 표시하지 않는 말은 `japanese_reading._NOUN_COUNTERS`에, 통째로 읽는 말(`三日月`)은 `_PHRASES`에 추가. 사전이 `三千`이나 `二十二`를 인명으로 읽는 것은 `_split_name`이 나눔. `10分`, `30分`은 `十分`으로 바꾸면 충분(ジュウブン)으로 읽으므로 `_TENS_OF_MINUTES`가 분까지 미리 읽음. `1, 2, 3`이나 `4443で`처럼 부르는 법을 알 수 없는 숫자는 추측하지 않고 그대로 둠
- **드문 한자**: sudachi가 읽지 못하는 한자는 `rare_kanji.py`가 옛 글자를 지금 글자로 바꾸거나(`隱す` → `隠す`), 사전에 있는 활용형에서 어간을 읽음(`眺む` ← `眺める`). 그래도 모르면 한자를 그대로 표시. 빠진 옛 글자는 `_OLD_AND_NEW`에, 특정 단어는 `japanese_reading._FIXED`에 추가. 앞뒤에 따라 달라지는 읽기(`側`, `良い`, `一日中`)는 `_contextual`에 추가. pykakasi는 GPL이고 메모리를 100MB 쓰면서 `拂う`를 후츠로 읽는 등 자주 틀려 뺐음
- **줄 전환 애니메이션**: `motion_duration`·`motion_curve`가 강도를 시간과 탄력으로 바꿈. 화면 높이보다 멀리 이동하거나 창이 숨겨져 있으면 움직이지 않음. 멈춰 있을 때는 타이머가 돌지 않음
- **스타일시트 그림**: 화살표와 체크 표시는 `src/ui/icons/*.svg` (Qt 스타일시트는 테두리로 삼각형을 그리지 못함)
- **내 테마**: `overlay.saved_themes`에 이름별로 저장(색·글꼴·굵기, 애니메이션 제외). 읽을 때는 `read_saved_theme` 사용. 저장할 항목을 늘리면 `SavedTheme`과 `looks.current_look`·`looks.use`를 함께 고칠 것
- **위아래 흐리게**: `overlay.edge_fade`. 이어지는 가사가 있는 쪽만, 현재 줄을 가리지 않는 높이까지만 흐림. 재생 중 화면만 더 넓고 강하게 흐림(`LyricsStyle.deep_fade`). 창에 바로 그리면 배경까지 흐려지므로 흐린 부분만 `LyricsView._paint_edge`에서 따로 그림. 외곽선은 줄 그림에 미리 들어 있음
- **관리 창 색**: 위젯에 색을 직접 적지 않음. 글자는 `text_style(위젯, 역할, 크기)`, 상태는 `set_state`, 직접 그리는 위젯은 `theme.colors()`를 사용. 기본 테마는 원래 색 그대로이고, 다른 테마는 `window_colors`가 읽을 수 있는 명암비로 맞춤
- **관리 창 모양**: 강조색은 하나(`accent`)만 쓰고, 주의·위험만 `warning`·`danger`. 묶음은 테두리 대신 `SectionCard`의 바탕으로 나누고, 켜고 끄는 설정은 모두 `ToggleSwitch` 줄(`SettingsPage._add_toggle`)로 만듦. 설명은 줄의 `hint`나 `add_note`. 자주 쓰지 않거나 되돌릴 수 없는 동작은 메뉴 안에 둠
- **아이콘**: 문구에 `⚙`·`♫` 같은 기호를 넣지 않음(PC에 따라 색 있는 그림으로 보임, 테스트로 확인). `icons.ICONS`에 도형으로 추가해(16칸 좌표, 굵기와 둥근 끝은 모두 같음) `IconButton`(바탕이 있는 네모는 `filled=True`)·`LabeledButton`·`paint_icon`으로 그리고, 아이콘만 있는 버튼에는 이름을 넣음. Windows 아이콘 글꼴은 모양이 각지고 버전마다 달라 쓰지 않음(사용자 결정)
- **설정 페이지를 다시 만들 때**: 단축키 입력을 기다리던 페이지가 사라질 수 있으므로 `_build_page_settings`가 먼저 `pause_hotkeys(False)`를 부름. 빼면 모든 단축키가 멈춘 채로 남음
- **설정 분류 추가**: `settings_page._CATEGORIES`에 이름, `_build_<이름>`, locales의 `settings_<이름>`
- **설정 자동 저장**: 저장 버튼 없이 바꾼 뒤 0.5초 후 저장. 설정 화면에서 값을 바꾸면 `changed`를 보내고(`SettingsPage._set`), 단축키나 끌기로 바꾸면 `AppController._changed_outside`를 호출. 후자는 저장만 하고 되돌리기에는 넣지 않음
- **설정 파일의 사본**: 저장할 때마다 `config.backup.json`에도 같은 내용을 씀(지운 API 키가 사본에 남지 않게 항상 함께). 설정 파일이 깨졌거나 비어 있거나 읽을 수 없으면 사본으로 되살리고, 사본도 깨졌으면 기본값으로 시작. 이때 읽지 못한 파일을 `config.broken.json`으로 옮기기 전에는 저장하지 않음(`_keep_original`, 잠겼을 뿐 멀쩡할 수 있음). 어느 쪽이었는지는 `config.recovery`에 남아 시작할 때 트레이로 알림. 설정 파일이 아예 없으면 사용자가 초기화한 것이므로 사본을 쓰지 않음
- **설정 되돌리기**: 설정·테마 화면에서만 Ctrl+Z / Ctrl+Y. 설정 항목을 추가하면 `undo_bar._PLACES`에 넣고(빠지면 테스트 실패), 바꿀 때 실행할 동작이 있으면 `AppController._apply_settings`에도 추가. 되돌린 뒤에는 두 화면을 새로 만들어 값을 표시
- **백업**: 다시 만들기 어려운 것만 넣음(고른 가사, 싱크, 내 테마). 싱크를 맞춘 곡은 가사가 달라지면 어긋나므로 가사도 함께 넣음. API 키와 창 위치는 넣지 않음. 불러온 파일은 믿을 수 없으므로 `backup.read`에서 형식을 확인할 것. 자동으로 찾은 가사는 이 PC에서 직접 정한 가사를 덮지 않음
- **입력칸의 Ctrl+Z**: 입력칸이 있는 설정 페이지는 다 만든 뒤 `leave_undo_to_window(page)` 호출. Qt의 가려진 입력칸은 Ctrl+Z에 내용을 모두 지워 API 키가 사라짐
- **작은 창**: `QMessageBox`·`QInputDialog`·`QColorDialog` 대신 `dialogs.confirm`·`dialogs.ask_text`·`color_dialog.pick_color` 사용(폴더와 파일 고르기만 Windows 창). 버튼에는 "예" 대신 할 일을 적고, 지우는 일은 `danger=True`(빨간 버튼, Enter를 누르면 취소). 관리 창 없이 열 때는 부모를 None으로 하면 맨 앞에 표시. 테스트에서는 `src.ui.dialogs.confirm` 등을 대신함. 창을 만들 때의 `ensurePolished`를 빼면 띄우지 않고 지운 창의 색이 다음 창에 남음
- **처음 실행 안내**: `welcome_done`이 False면 시작할 때 표시. 설정 파일이 있는데 이 항목이 없으면 기존 사용자이므로 표시하지 않음. 설정은 고르는 즉시 `AppController`로 적용. 옮겨 보는 단계에서만 오버레이의 잠금을 풀고, 넘어가거나 닫거나 앱을 끝내면 다시 잠금(`guide_moving`). 단계 추가는 `welcome._STEPS`
- **켜짐 표시가 있는 버튼**: `clicked` 대신 `toggled`에 연결. 화면 읽기 프로그램의 켜고 끄기는 `clicked`를 보내지 않아 눌러도 반응하지 않았음. 코드에서 표시만 맞출 때는 신호가 나가지 않게 `widgets.show_checked` 사용
- **접근성 이름**: 조작할 수 있는 위젯에는 모두 이름이 있어야 함(테스트로 확인). `SectionCard.add_row`는 이름과 식별자를 자동으로 넣음. 창의 버튼은 내용보다 뒤에 읽히게 함(`FormDialog.fit`)
- **화면을 실제로 눌러 보기**: `.claude/skills/ui-check`의 시험용 앱과 agent-desktop을 사용. 사용자가 켜 둔 앱은 조작하지 말 것
- **메뉴**: 트레이와 보관함의 메뉴는 `QMenu` 대신 `menu.PopupMenu` 사용. 항목 자리는 스타일시트, 모양은 `paintEvent`가 그림(항목 높이 40, 아이콘은 `ICONS` 이름). 켜고 끄는 항목은 `add_toggle`로 만들고 메뉴를 열 때(`SystemTray._refresh`) 상태를 맞춤
- **트레이 테마 아이콘**: `tray._theme_icon`이 현재 가사·나머지 글자·배경 색을 그림.
- **휠**: 숫자 칸·목록·막대가 있는 페이지는 다 만든 뒤 `ignore_wheel(page)` 호출. 휠로 페이지를 넘기다가 값이 바뀌는 것을 막음
- **기본 글꼴**: 프리텐다드(OFL, `src/ui/fonts/`의 Regular·SemiBold·Bold)를 `fonts.install`이 읽음. 프리텐다드에는 한자가 없으므로 가나가 있는 글은 `fonts.for_text`(라벨은 `show_name`)로 일본어 글꼴을 써서 한 줄에 글꼴이 섞이지 않게 함. 힌팅을 켜면 작은 글자에서 `ㅡ`가 사라져 `크`가 `ㅋ`처럼 보이므로 켜지 말 것
- **8의 배수(8포인트 그리드)**: 관리 창의 크기와 간격은 8의 배수, 좁은 곳은 4의 배수. 버튼과 입력칸은 높이 32, 설정 줄은 48(설명이 있으면 56, 구분선 1px 포함). 글자 크기는 12·14·16·20·24. 가사 줄 높이도 4의 배수로 올림. Qt의 기본 간격은 6이므로 새 배치에는 `setSpacing`을 적을 것. `tests/test_layout.py`가 모든 화면을 검사
- **글꼴 목록**: `FontCombo`가 처음 열 때 채움. 미리 채우면 앱 시작이 0.8초 느려졌음
- **긴 목록**: 줄마다 위젯이 있는 목록은 `LazyRowList` 사용. 모두 만들면 435곡에서 글자를 칠 때마다 1.7초 멈췄음
- **도움말**: 사용법이 바뀌면 `help_*` 문구(3개 언어)도 함께 고칠 것
- **오류 기록**: `except`에서 오류를 넘길 때 `log.warning`에 `describe(e)`를 쓰거나 `log.exception`을 사용. 예외 문구, 가사, API 키는 기록하지 않음. 시작할 때 앱·Windows·Python의 버전과 설치 종류를 남기므로(`main._environment`) 다른 PC의 문제는 이 줄부터 확인
- **관리 창은 처음 열 때 만듦**: 앱 코드는 `MainWindow`를 직접 부르지 않고 `MainWindowHost`를 거침. 창에 새 정보를 전달할 때는 창이 없어도 기억해야 하면 `_keep`(필요 없어지는 이전 것은 `replaces`), 아니면 `_tell`로 메서드를 추가하고 `WindowNotOpenedTest`에 상황을 추가. 다른 화면에도 필요한 일(테마 색 정하기 등)은 관리 창이 아니라 `AppController`에 둘 것
- **관리 창 없이 조작**: 관리 창은 보통 닫혀 있으므로 재생 중인 곡에 대한 동작과 안내는 단축키·트레이·오버레이(`flash_message`)만으로도 쓸 수 있어야 함. 결과 안내는 `AppController._report`로 보냄. 재생 중 화면의 상태 줄에 잠시만 보일 안내는 `set_status` 대신 `flash_status`
- **가사 표시 지연 줄이기**: 곡 변경은 GSMTC 이벤트로 바로 감지. 순위가 더 높은 소스가 늦으면 싱크 가사는 1.5초, 싱크 없는 가사는 3초까지만 대기(`race.py`). 곡이 끝나기 20초 전에 서버에 미리 접속(`prepare_next`)
- **실행 파일 배포**: `packaging/build_exe.py`가 폴더형 exe와 zip을 만듦. 실행 중에 이름으로 불러오는 라이브러리나 데이터 파일을 추가하면 `_COLLECTED`나 `--add-data`에도 추가. 버전은 `pyproject.toml`과 `src/version.py` 두 곳(다르면 테스트 실패)
- **배포판의 라이선스**: GPL 파일(Qt 가상 키보드, PyInstaller 코드)은 빌드가 빼고, 남아 있으면 `_check`가 멈춤. 라이브러리에 들어 있지 않은 안내문은 `packaging/licenses/<이름>/`에 넣으면 함께 배포됨. PySide6를 올리면 `Qt/third-party.txt`, Python을 올리면 `Python/incorporated-software.txt`, 일본어 사전을 올리면 `sudachidict-core/LEGAL.txt`도 같은 버전의 원문으로 바꿀 것
- **설치 파일**: `packaging/installer.iss`(Inno Setup 6, UTF-8 BOM 필요). 관리자 권한 없이 `%LOCALAPPDATA%\Programs\LyricsOverlay`에 설치. `AppId`를 바꾸면 기존 설치를 덮어쓰지 못하므로 바꾸지 말 것. 파일을 바꾸거나 지우기 전에, 앱이 실행 중이면(`AppMutex`, `instance._SERVER_NAME`과 같은 이름) 설치된 앱을 `--quit`으로 실행해 실행 중인 앱이 설정을 저장하고 끝나게 함(어느 폴더의 앱이든 끝남). 실행 중이 아닐 때도 요구하면 파일이 빠져 켜지지 않는 앱을 다시 설치하거나 제거할 수 없음. 제거할 때 자동 실행은 그 폴더의 앱을 가리킬 때만 지우고, `~/.lyrics_overlay`는 남김. 그래서 배포판은 시작할 때 자동 실행 등록을 설정과 맞춤(`config.repair_startup_registry`, 함께 쓰는 다른 폴더의 앱이 있으면 설치한 앱만 가져옴)
- **앱에서 업데이트**: 켠 뒤 30초에 한 번, 이후 하루에 한 번 깃허브의 최신 배포를 확인하고 버전마다 한 번만 알림(`update_notified`). 사용자가 누를 때만 설치 파일을 `~/.lyrics_overlay/update`에 받고, 우리 저장소의 주소이며 깃허브가 알려 준 SHA-256과 같을 때만 실행. 설치 파일이 `--quit`으로 앱을 끝내고 바꾼 뒤 `--restart --updated`로 다시 켬(`/UPDATE=1`일 때만). 설치 파일로 설치한 앱(`unins*.exe`가 있는 폴더)에서만 가능하고, zip은 배포 페이지를 열며, `python main.py`에서는 확인하지 않음. 배포할 때 태그는 `v<버전>`, 설치 파일 이름은 `LyricsOverlay-<버전>-setup.exe`여야 찾음. 파일을 바꾸는 도중에 취소하면 앱이 망가지므로 `/NOCANCEL`을 빼지 말 것
- **로마자 표기**: `kana_romaji.py`의 표로 직접 변환.
- **앱 아이콘**: `packaging/app_icon.svg`(16~24px는 `app_icon_small.svg`)를 고친 뒤 `python packaging/make_icon.py`로 `src/ui/icons/app.ico`를 다시 만들 것. 코드에서는 `theme.app_icon()` 사용
- **소스 추가 확장점**: `LyricsFetcher.search_online`의 `searches` dict에 한 줄 추가하면 병렬 + 싱크 우선 선택이 자동 적용. 후보 선택은 `TrackMatcher`에 맡길 것
- **가수 이름 정리**: `normalize_artist`는 피처링과 협업 표시가 이름의 일부일 때(`Daft Punk`의 ft, `X JAPAN`의 x) 자르지 않아야 함. 잘리면 첫 검색이 늘 헛돌고 흔한 제목에서 다른 가수의 가사가 나옴. 새 표시는 `tests/test_normalizer.py`의 이름들로 확인
- **시각이 없는 로컬 `.lrc`**: 싱크 없는 가사로 쓰고(`without_tags`), 내용이 없으면 온라인에서 찾음
- **로컬 가사 파일의 글자 형식**: `fetcher.read_text`가 UTF-8이 아니면 CP949로 읽음. 파일을 직접 `read_text(encoding="utf-8", errors="ignore")`로 읽으면 옛 한글 파일에서 한글이 사라짐

### 설정 파일 위치

- `~/.lyrics_overlay/config.json` — 앱 설정
- `~/.lyrics_overlay/config.backup.json` — 저장할 때마다 함께 쓰는 설정의 사본 (`config.broken.json`은 깨져서 보관한 파일)
- `~/.lyrics_overlay/cache.db` — 가사 SQLite 캐시 (번역 포함)
- `~/.lyrics_overlay/cache.backup.db` — 하루에 한 번 만드는 가사 캐시의 사본 (`cache.broken.db`는 깨져서 옮겨 둔 파일)
- `~/.lyrics_overlay/app.log` — 오류 기록 (300KB를 넘으면 `app.log.1`로 옮김)

## 코딩 스타일

- 함수에는 동작 설명용 간략한 주석 추가
- K&R 스타일 중괄호 (Python에는 해당 없으나 다른 언어 작성 시 적용)
- 버그를 고치거나 규칙을 바꾸면 `tests/`에 재현 테스트를 함께 추가
- 유지보수성 우선 — 기능 추가 시 기존 모듈 경계(media/lyrics/sync/ui) 준수
- `ui → sync → {media, lyrics}` 단방향 의존 유지
