# 가사 검색 실패 진단 및 수정 — "김경호 및 백청강 - 아버지 (with 김경호)"

## 요약

- **증상**: GSMTC가 보고하는 artist="김경호 및 백청강", title="아버지 (with 김경호)"에 대해 가사 검색이 계속 실패(cache.db에 `source='none'`으로 기록)함.
- **근본 원인**: `src/lyrics/normalizer.py`의 정규화 규칙 두 가지 누락.
  1. `normalize_artist`의 다중 아티스트 구분자 정규식(`_MULTI_ARTIST_RE`)이 `;`, `&`, `x`만 인식하고 한국어 접속사 **"및"**을 인식하지 못해 `"김경호 및 백청강"`이 그대로 검색 아티스트로 사용됨.
  2. `normalize_title`의 노이즈 패턴(`_NOISE_PATTERNS`)이 `(feat...)`, `(ft...)`는 제거하지만 동일한 의미의 협업 표기인 **"(with 아티스트)"**는 제거하지 않아 `"아버지 (with 김경호)"`가 그대로 검색 제목으로 사용됨.
  - 이 두 오염된 문자열(`artist_name="김경호 및 백청강"`, `track_name="아버지 (with 김경호)"`)로는 lrclib의 `/api/get`, `/api/search` 모두 0건이 반환됨을 실제 HTTP 호출로 확인함(아래 검증 참고).

## 수정 내용 (`src/lyrics/normalizer.py`)

1. `_NOISE_PATTERNS`에 `r"\(with\s+[^)]*\)"`, `r"\[with\s+[^\]]*\]"` 추가 — 기존 `feat`/`ft` 패턴과 동일한 스타일(괄호 시작 위치에 키워드가 와야 매치)로, "Dancing with wolves" 같은 무관한 제목을 오염시키지 않으면서 "(with 아티스트)" 협업 표기만 제거.
2. `_MULTI_ARTIST_RE`에 `및`을 구분자로 추가: `r"\s*(?:;|&|\bx\b|및)\s+.*"` — 기존 `;`/`&`/`x` 구분자와 동일한 방식으로 "및" 이후를 잘라내 주 아티스트만 남김.

수정 전/후:
```
normalize_artist('김경호 및 백청강')  :  '김경호 및 백청강'  ->  '김경호'
normalize_title('아버지 (with 김경호)') : '아버지 (with 김경호)' ->  '아버지'
```

## 회귀 검증 (2단계)

**1단계 — 정규화 함수 순수 비교 (수정 전 백업 vs 수정 후, cache.db 전체 192건 traverse)**

`cache.db`의 모든 `track_id`(artist::title, 총 192건)를 대상으로 수정 전 `normalizer.py` 백업본과 수정 후 코드의 `normalize_title`/`normalize_artist` 출력을 전수 비교했다.

- 총 192건 중 **189건은 출력 변화 없음** (회귀 없음).
- 변화가 발생한 3건은 모두 "및"을 포함한 케이스로, 의도한 변경 범위와 정확히 일치:
  - `딘딘 (dindin) 및 송하영 (프로미스나인)::잠이 안와 (prod. 로코베리)` — 이미 `lrclib`로 성공 캐시된 트랙. artist가 `'딘딘'`로 정리됨.
  - `아이리 칸나 및 아카네 리제::hit on shot` — 이미 `netease`로 성공 캐시된 트랙. artist가 `'아이리 칸나'`로 정리됨.
  - `김경호 및 백청강::아버지 (with 김경호)` — 진단 대상 트랙(수정 목표).

**2단계 — 이미 성공했던 2건에 대한 실제 온라인 재검증(회귀가 실제로 발생하는지)**

정규화 결과가 바뀐 3건 중 이미 성공 캐시가 있던 2건에 대해, 수정된(정리된) artist 문자열로 실제 온라인 소스를 다시 호출해 확인했다:

- `lrclib.fetch('딘딘', '잠이 안와 (prod. 로코베리)', '', 0)` → `has_lrc=True, has_plain=True` (정상, 회귀 없음).
- `아이리 칸나 및 아카네 리제::hit on shot`(netease)는 수정 전/후 쿼리 **둘 다** 현재 시점에 결과 없음(`found: False`) — 즉 오늘 시점에 netease가 이 곡을 반환하지 못하는 것은 기존부터의 문제이며 본 수정으로 인한 회귀가 아님을 확인(이미 캐시에 과거 성공 결과가 남아 있어 실사용에는 영향 없음).

또한 기존 노이즈/구분자 패턴(feat, ft, &, ;, x)이 여전히 정상 동작하는지 스팟체크했고 전부 기대값과 일치했다. `python -c "from src.config import ...; from src.app import AppController"` 등 프로젝트 임포트 체인도 정상 동작을 확인했다.

## 온라인 재검색 검증 (대상 트랙)

- 수정 전 문자열로 lrclib `/api/get` 호출 → `404 TrackNotFound`.
- 수정 전 문자열로 `/api/search`(artist+title, title-only 모두) → 0건.
- **수정 후** 정규화된 `artist='김경호'`, `title='아버지'`로 `lrclib.fetch()` 호출 → `has_lrc_text=True, has_plain_text=True`, 실제 싱크(LRC) 가사 정상 수신 확인(첫 줄 `[00:18.36] 어버지 어찌 그렇게 사셨나요` 등).
- `~/.lyrics_overlay/cache.db`에는 이 트랙이 이미 `source='lrclib'`로 정상 가사(LRC 1477자 + plain 857자)와 함께 캐시되어 있음을 확인했다. 캐시 우선순위 구조상(`_fetch_blocking`이 캐시 히트 시 네트워크를 타지 않고 즉시 반환) 사용자는 앱 재실행 시 즉시 정상 가사를 보게 된다.

## 참고 사항

- lrclib 커뮤니티 DB 특성상 "아버지" 제목의 검색 결과가 시점에 따라 변동될 수 있고(다른 아티스트로 오분류된 등록본 포함), `lrclib._search_fallback`의 유사도 임계값(0.5, title 가중치 0.6)은 제목만 정확히 일치해도 통과되는 다소 느슨한 로직이다. 이번 수정 범위에서는 건드리지 않았으나, 향후 오검색(잘못된 아티스트의 동명곡) 가능성을 낮추려면 임계값/가중치 조정을을 별도로 검토할 가치가 있다.
- Musixmatch 소스는 API 401(인증 만료)로 항상 실패하는 상태이며, 이는 본 이슈와 무관한 기존 이슈다.

## 변경 파일

- `src/lyrics/normalizer.py` (변경 내역은 `changes.diff` 참고)
