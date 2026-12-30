# 가사 검색 실패 목록 정규화 개선 — 작업 보고

## 1. 진단

`~/.lyrics_overlay/cache.db`를 기준선으로 확인한 결과, `source='none'`(검색 실패) 항목은
**31건**이었다 (전체 캐시 202건 중 lrclib 76 / musixmatch 18 / netease 77 / none 31).
실패 트랙 31건의 원문 제목·아티스트를 전수 검토해 패턴을 분류했다.

| 패턴 | 예시 | 건수(추정) |
|---|---|---|
| `(with X)` 피처링 표기가 title에 남음 | `아버지 (with 김경호)` | 1 |
| 다중 아티스트 구분자 `및` 미지원 | `김경호 및 백청강` | 1(+기존 성공 2건에도 잠재) |
| 대괄호 안에 아티스트만 있는 커버 표기(대시 없음) | `걘 아니야 pt.1 [지코 (zico)] / 하나코 나나 cover` | 2 |
| `(음정체크)` 노이즈 미제거 → embedded 폴백까지 오염 | `김경호 - 질주 (음정체크)` | 5 |
| 아티스트 뒤 "영문(한글)" 역방향 병기 미처리 | `maya(마야) - 못다핀 꽃 한송이` | 1 |
| 스타일(볼드) 유니코드 + 브래킷 없는 "Official MV" | `Hebi - Become Official MV` (스타일 유니코드) | 3 |
| 대시/괄호 없이 붙는 "cover by X" | `... cover by tula` | 1(부분) |
| 실제 노래가 아니거나(먹방/스토리 영상), 번역·음차 표기라 원곡 DB와 불일치 | `한국인 전부가 속아버린 초코파이ㄷㄷ`, `1052`(kim kyung ho) 등 | 나머지 |

## 2. 수정 내용 (`src/lyrics/normalizer.py`, `src/lyrics/fetcher.py`, `src/lyrics/sources/lrclib.py`)

- **`_defancy()`** 추가: 유니코드 Mathematical Alphanumeric 블록(볼드/이탤릭 스타일 텍스트)만
  NFKD로 일반 ASCII로 치환. 한글은 전체 NFKD 시 자모 분리가 발생해 위험하므로
  해당 유니코드 블록만 정규식으로 선별 처리.
- **노이즈 패턴 추가**: `(with X)`/`[with X]`, `(음정체크)`/`[음정체크]`, 브래킷 없는
  trailing `official mv/video/audio`, 대시 없는 `cover by ...`.
- **`_MULTI_ARTIST_RE`**에 `및` 추가 (기존 `;`, `&`, `x`와 동일하게 다중 아티스트 분리).
- **`_HANGUL_SUFFIX_RE`** 추가: 기존 `_ROMAN_SUFFIX_RE`(예: `버즈(buzz)` → `버즈`)의 역방향인
  `maya(마야)` → `maya` 케이스 처리.
- **`extract_cover_source()`에 패턴2b 추가**: `곡명 [아티스트] / 커버가수 cover` (브래킷 안에
  대시 없이 아티스트만 있는 형식). 이 함수는 **fetcher.py의 폴백 경로에서만 호출**되므로
  기존 성공 트랙(항상 폴백 이전에 primary 경로에서 성사됨)에는 영향이 없다.
- **`fetcher.py`**: `_fetchers["lrclib"]`가 `_lrclib_fetch()`를 호출하도록 변경.
- **`lrclib.py`**: `fetch_exact()` 신설(= `/api/get` 정확 매치만, fuzzy 검색 폴백 없음).

## 3. 회귀 발견 및 대응 (중요)

OLD(HEAD)와 NEW(정규화 개선 후) 함수로 **성공 트랙 171개 전수**를 정규화해 비교한 결과,
**162개는 출력이 완전히 동일**(=회귀 위험 0)했고, **9개만 정규화 쿼리가 바뀜**을 확인했다.
이 9개를 실제 온라인 소스로 재조회한 결과, `헤비 hebi` 아티스트의 `ryo (supercell) / World Is
Mine (CPK! Remix)` 트랙(원문은 스타일 볼드 유니코드)에서 실제 회귀를 발견했다: LRCLIB DB에
업로더가 스타일 유니코드 원문을 **그대로** 등록해둔 케이스라 `/api/get` 정확 매치가 "우연히"
성립하고 있었는데, `_defancy()`가 이 리터럴 매치를 깨뜨렸다(정규화 후 `/api/search`가 0건 반환).

이를 근본적으로 막기 위해 `lrclib.py`에 `fetch_exact()`(exact-only, fuzzy 폴백 없음)를 추가하고,
`fetcher.py`가 **원본(비정규화) 제목으로 먼저 정확 매치를 시도한 뒤, 없을 때만 정규화 값으로
기존 로직을 그대로 수행**하도록 안전망을 넣었다. exact-only이므로 오탐(다른 곡 매칭) 위험이
없고, 정규화가 오히려 성공률을 낮추는 경우를 원천 차단한다. 수정 후 해당 트랙 재확인:
`fetch_exact(raw_artist, raw_title) -> True` (정상 복구, `verification.log` STEP 3~4).

## 4. 검증 결과 (실제 온라인 호출)

`run_all_verification.py`로 fetcher의 핵심 로직(캐시/Qt 제외)을 재현해 실제 lrclib/musixmatch/netease
API를 호출했다 (`verification.log` STEP 5에 전체 원본 로그 포함).

- **정규화 쿼리가 바뀐 9개 성공 트랙**: **8/9 성공** 유지 확인.
  실패한 1건(`포뮬러일formula1 / 부활 - 마술사 (음정체크)`)은 이 환경에서 Musixmatch API가
  **전면 401 인증 오류** 상태였기 때문으로, OLD(변경 전) 쿼리로도 동일하게 401이 재현되어
  정규화 변경과 무관한 사전 환경 이슈임을 확인했다(CLAUDE.md에도 "musixmatch(간헐적)"로 명시).
- **정규화 쿼리가 안 바뀐 성공 트랙 15개 샘플**(소스별 5개씩): **14/15 성공**.
  유일한 실패(`kim kyung ho::for 2000 ad`)도 원 소스가 musixmatch였던 트랙으로, 동일한
  401 이슈. 정규화 출력 자체가 바뀌지 않았으므로 코드 변경과는 무관.
- **기존 실패(source=none) 31개 트랙 전수 재시도**: **9/31(약 29%) 신규 해결**.

  해결된 트랙:
  1. `김경호 및 백청강 :: 아버지 (with 김경호)` — lrclib(normalized)
  2. `하나코 나나 :: enemy [imagine dragons x j.i.d] / 하나코 나나 cover` — lrclib(cover_src)
  3. `maya official :: maya(마야) - 못다핀 꽃 한송이 m/v` — lrclib(embedded)
  4. `포뮬러일formula1 :: 김경호 - 질주 (음정체크)` — lrclib(embedded)
  5. `포뮬러일formula1 :: 김경호 - dracula (음정체크)` — lrclib(embedded)
  6. `hebi. :: Hebi - Become Official MV` (스타일 유니코드 원문) — lrclib(embedded)
  7. `hebi. :: hebi - '늘 (ever)' official mv` — lrclib(embedded)
  8. `하나코 나나 :: loveit? - biz×zera / 하나코 나나 cover` — lrclib(title_only)
  9. `유즈하 리코 :: phony [포니 / ツミキ] / 유즈하 리코 yuzuha riko cover` — lrclib(cover_src)

  여전히 실패하는 22건은 (a) 실제로 노래가 아닌 콘텐츠(먹방/스토리/음원공개 공지 영상),
  (b) 일본어 원곡의 한글 음차·번역 제목이라 LRCLIB/NetEase 색인과 근본적으로 불일치
  (예: `사신`(요네즈 켄시), `무희`(vaundy)), (c) 로마자 표기 아티스트명이 원곡 DB의 한글
  표기와 매칭되지 않는 경우(`kim kyung ho`, `kyung ho kim`), (d) Musixmatch 전용으로만
  존재해 현재 401 이슈로 확인 불가한 경우 등으로, 순수 텍스트 정규화만으로는 해결이
  어려워 이번 범위에서는 보류했다(번역 사전·아티스트명 매핑 테이블 등 별도 작업 필요).

## 5. 결론

- 실패 트랙 31건 중 **9건(약 29%)을 정규화 개선만으로 해결**.
- 기존 성공 171건 중 정규화 출력이 바뀐 9건을 전수 재검증해 **회귀 1건을 실제로 발견**했고,
  `lrclib.fetch_exact()` + "원본 먼저, 실패 시 정규화값" 안전망으로 **그 자리에서 수정·재검증**해
  0건으로 만들었다. 나머지 162건은 정규화 출력 자체가 바뀌지 않아 회귀 가능성이 없다.
- 스팟체크 및 재검증에서 관측된 나머지 2건의 실패는 모두 이 환경의 Musixmatch API
  401 이슈(정규화 변경 전 쿼리로도 동일 재현)로, 코드 변경과 무관함을 확인했다.

## 관련 파일

- `src/lyrics/normalizer.py`
- `src/lyrics/fetcher.py`
- `src/lyrics/sources/lrclib.py`
