# Lyrics Overlay

현재 PC에서 재생 중인 음악을 자동으로 감지해, 화면 위에 **클릭 투과(click-through)·항상 위(always-on-top)** 오버레이로 가사를 **음악 흐름에 맞춰 실시간 트래킹**하며 표시하는 Windows 전용 데스크톱 앱입니다.

Spotify, YouTube Music, 브라우저 등 Windows 미디어 세션(GSMTC)을 지원하는 모든 플레이어에서 동작합니다.

---

## 주요 기능

- 🎵 **자동 음악 감지** — Windows 미디어 세션(GSMTC)으로 재생 중인 곡을 자동 인식
- 📜 **실시간 싱크 가사** — 재생 위치에 맞춰 가사를 한 줄씩 하이라이트하며 따라감
- 🪟 **클릭 투과 오버레이** — 항상 위에 떠 있지만 마우스 입력은 통과해 작업에 방해되지 않음 (잠금 해제 시 드래그로 이동 가능)
- 🔍 **멀티소스 가사 검색** — 여러 소스를 동시에 병렬 조회하고 **싱크 가사를 우선** 선택
- 💾 **로컬 LRC 폴더** — 직접 보유한 `.lrc`/`.txt` 가사 파일 사용 가능
- ⏱️ **트랙별 오프셋 보정** — 곡마다 싱크 오프셋을 저장해 재생 시 자동 복원
- 🌐 **다국어 지원** — 한국어 / English / 日本語
- 📌 **시스템 트레이** — 트레이 아이콘으로 백그라운드 상주

---

## 설치

### 요구 사항
- Windows 10/11
- Python 3.14

### 의존성 설치

```bash
pip install PySide6 winsdk keyboard requests beautifulsoup4 syncedlyrics
```

> `syncedlyrics`는 Musixmatch·NetEase 가사 소스에 필요합니다. 설치하지 않으면 해당 소스만 자동 비활성화되고 나머지 기능은 정상 동작합니다.

### 실행

```bash
python main.py
```

---

## 사용법

1. 앱을 실행하면 시스템 트레이에 아이콘이 상주합니다.
2. 음악을 재생하면 자동으로 곡을 감지해 가사를 검색하고 오버레이에 표시합니다.
3. 오버레이 위치를 옮기려면 **위치 잠금을 해제**(`Ctrl+Alt+K`)한 뒤 드래그하세요.
4. 가사 싱크가 어긋나면 **오프셋 단축키**로 곡별로 미세 조정할 수 있습니다 (자동 저장됨).

### 기본 단축키

| 동작 | 단축키 |
|------|--------|
| 오버레이 표시/숨김 | `Ctrl+Alt+L` |
| 위치 잠금 토글 | `Ctrl+Alt+K` |
| 글자 크게 | `Ctrl+Alt+=` |
| 글자 작게 | `Ctrl+Alt+-` |
| 싱크 오프셋 + | `Ctrl+Alt+]` |
| 싱크 오프셋 − | `Ctrl+Alt+[` |
| 재생 중인 곡의 가사 직접 고르기 | `Ctrl+Alt+P` |

> 단축키는 설정에서 변경할 수 있습니다.

---

## 가사 소스

온라인 소스를 **동시에 병렬 요청**한 뒤, 다음 우선순위로 가사를 선택합니다:

1. **싱크 가사(LRC)가 1순위** — 어떤 소스든 싱크 가사를 제공하면 우선 표시
2. **싱크 가사가 여러 개면** 사용자가 설정한 소스 우선순위 순으로 선택
3. **싱크 가사가 하나도 없으면** 미싱크(plain) 가사라도 표시

| 소스 | 형식 | 비고 |
|------|------|------|
| **LRCLIB** | 싱크 | 무료·무인증, 기본 1차 소스 |
| **Musixmatch** | 싱크 | `syncedlyrics` 경유 |
| **NetEase** | 싱크 | `syncedlyrics` 경유, 일본·중화권 곡 강점 |
| **로컬 폴더** | 싱크/plain | 직접 보유한 `.lrc`/`.txt` |
| **Genius** | plain | API 키 필요 |
| **AZLyrics** | plain | 최후 수단 (스크래핑) |

소스 우선순위는 설정 화면에서 드래그로 변경할 수 있습니다.

---

## 설정 파일 위치

| 파일 | 용도 |
|------|------|
| `~/.lyrics_overlay/config.json` | 앱 설정 (오버레이 위치·크기·단축키·소스 우선순위 등) |
| `~/.lyrics_overlay/cache.db` | 가사 SQLite 캐시 |

---

## 프로젝트 구조

```
main.py                      # 진입점 — QApplication + AppController.start()
src/
├── app.py                   # 모든 컴포넌트를 연결하는 중앙 조율자
├── config.py                # 설정 dataclass + JSON 영속화
├── i18n.py                  # 다국어 처리
├── media/                   # GSMTC 음악 감지 (재생 위치 외삽)
├── lyrics/                  # 가사 파싱·정규화·캐시·멀티소스 패칭
│   └── sources/             # lrclib · musixmatch · netease · genius · azlyrics
├── sync/                    # 재생 위치 → 가사 라인 매핑 엔진
└── ui/                      # 오버레이 · 메인 윈도우 · 트레이 · 단축키
```

자세한 아키텍처와 신호 흐름은 [`CLAUDE.md`](CLAUDE.md)를 참고하세요.

---

## 기술 스택

Python 3.14 · PySide6 · winsdk(GSMTC) · keyboard · requests · beautifulsoup4 · syncedlyrics

---

## 라이선스

개인 프로젝트입니다. 가사 데이터의 저작권은 각 제공처 및 원저작자에게 있으며, 본 앱은 개인적 용도로만 사용하시기 바랍니다.
