# lyrics-search-tuning 실행 보고서

- eval: `eval-1-single-track-fix`
- configuration: `with_skill`
- run: `3`
- 대상 요청: "'김경호 및 백청강 - 아버지 (with 김경호)' 이 곡 가사를 계속 못 찾아. 고쳐줄 수 있어?"

## 결과

해결 1건 / 회귀 0건 / 손대지 않음(C유형) 0건 (이번 요청 범위 내에서는 해당 없음)

## 진단

`.claude/skills/lyrics-search-tuning/scripts/tune.py`로 캐시 DB(`~/.lyrics_overlay/cache.db`)
전체를 스냅샷했다 (성공 161건 / 실패 31건, 전체 192건). 대상 트랙
`김경호 및 백청강::아버지 (with 김경호)`는 실패 목록에 있었고, 코드 수정 전 현재
정규화 출력은 아티스트=`김경호 및 백청강`, 제목=`아버지 (with 김경호)`로 원문과 거의
동일했다 — 즉 정규화가 노이즈를 전혀 걸러내지 못하고 있었다.

`probe --query`로 실제 온라인 소스에 4가지 조합을 질의해 원인을 분리했다:

| 아티스트 | 제목 | 결과 |
|---|---|---|
| `김경호 및 백청강` (원문) | `아버지 (with 김경호)` (원문) | `none` |
| `김경호` (수동 정리) | `아버지` (수동 정리) | `synced` (netease) |
| `김경호` (수동 정리) | `아버지 (with 김경호)` (원문) | `none` |
| `김경호 및 백청강` (원문) | `아버지` (수동 정리) | `plain` (lrclib) |

두 조합 모두 각각 단독으로는 부족했고, 아티스트의 "및"(다중 아티스트 구분자 미등록)과
제목의 "(with 김경호)"(피처링 표기 미제거)를 함께 정리해야 `synced` 등급이 나왔다.
사람이 만든 최선의 검색어로 소스(netease)에 가사가 실제로 존재함을 확인했으므로
유형 A(정규화 결함)로 분류하고, 정규화로 처방했다 (참고: 이 트랙은
`.claude/skills/lyrics-search-tuning/references/failure-taxonomy.md` 7절에 이미
관측 사례로 기록되어 있었다 — 판정은 문서를 신뢰하지 않고 직접 probe로 재확인했다).

## 적용한 수정

`src/lyrics/normalizer.py` 두 곳:

1. 제목 노이즈 패턴 추가 (`_NOISE_PATTERNS`) — `(with ...)` / `[with ...]` 형태의
   피처링 병기를 제거. 기존에 `(feat. ...)`, `(ft. ...)`는 이미 제거하고 있었으나
   `with`만 빠져 있었다 (아티스트 쪽 `_FEAT_RE`에는 `with`가 이미 포함돼 있었음 — 제목
   쪽만 누락된 비대칭이었다).
2. 다중 아티스트 구분자에 "및" 추가 (`_MULTI_ARTIST_RE`) — 기존 `;`, `&`, ` x `에
   한국어 접속 표현 "및"을 병합. `\s*(?:;|&|\bx\b|및)\s+.*`.

두 규칙 모두 곡 하나에 특정된 문자열이 아니라 일반형 노이즈 패턴이라, 다른 트랙에도
같은 형태가 나오면 자동으로 적용된다.

## 회귀 검증

### L1 — 오프라인 (정규화 출력 비교, 네트워크 0)

`tune.py diff --baseline .tune/baseline.json --emit-changed .tune/changed.json` 실행:

- 성공 161건 중 2건만 정규화 출력이 바뀜 (둘 다 "및" 규칙 때문):
  - `아이리 칸나 및 아카네 리제::hit on shot` — 아티스트 `아이리 칸나 및 아카네 리제` → `아이리 칸나`
  - `딘딘 (dindin) 및 송하영 (프로미스나인)::잠이 안와 (prod. 로코베리)` — 아티스트
    `딘딘 (dindin) 및 송하영 (프로미스나인)` → `딘딘`
- 실패 31건 중 1건만 바뀜 (의도한 대상 트랙, 아티스트·제목 모두 정리됨 확인)
- 나머지 159건의 성공 트랙은 검색어가 한 글자도 바뀌지 않아 회귀 위험이 원천적으로 없음

### L2 — 온라인 (바뀐 2건 + 대상 1건, old/new 동일 조건 실검색)

`tune.py probe --pairs .tune/changed.json --workers 3` 실행 결과:

| track_id | old 등급 | new 등급 | 판정 |
|---|---|---|---|
| 아이리 칸나 및 아카네 리제::hit on shot | synced | synced | 동일 |
| 딘딘 (dindin) 및 송하영 (프로미스나인)::잠이 안와 (prod. 로코베리) | synced | synced | 동일 |
| 김경호 및 백청강::아버지 (with 김경호) | none | synced | 개선 |

회귀 0건 / 개선 1건 / 동일 2건. "및" 규칙으로 검색어가 짧아진 두 기존 성공 트랙도
여전히 synced 등급을 유지해, 다중 아티스트 중 첫 번째 이름만으로도 소스(lrclib/netease
등) 매칭이 그대로 유지됨을 확인했다.

(참고: probe 도중 Musixmatch에서 반복적으로 401 응답이 관측됐다. 이는 이 세션 전체에
걸쳐 나타난 API 인증 문제로 이번 코드 변경과 무관하며, lrclib/netease가 대신 응답해
등급 산정에는 영향이 없었다.)

### Step 6 — 실패 목록 전체 파이프라인 재현

`tune.py probe --failures --baseline .tune/baseline.json --workers 3`로 실패 31건을
캐시 우회 + 폴백 포함 실제 파이프라인으로 재현한 결과, 대상 트랙
`김경호 및 백청강::아버지 (with 김경호)`가 `synced` (소스: lrclib)로 해결됨을 확인했다.

부수적으로 `하나코 나나::loveit? - biz×zera`도 `synced`(lrclib)로 나왔으나, 이 트랙은
Step 4 diff에서 정규화 출력이 전혀 바뀌지 않은 트랙이다 — 즉 이번 수정과 무관하게
`fetcher.py`의 기존 커버곡 폴백 경로로 이미 해결 가능했던 건이 캐시에 과거 실패
상태로 남아있던 것으로 보인다. 성과 집계에서는 제외했다.

나머지 29건은 여전히 `none`이며, 대부분 커버곡의 원곡 표기 불일치(B유형, 이번 요청
범위 밖) 또는 소스 자체에 가사가 없는 마이너/방송클립 곡(C유형)으로, 이번 수정
대상이 아니므로 손대지 않았다.

## 코어 모듈 sanity check

python -c "from src.config import AppConfig; from src.sync.engine import SyncEngine; print(OK)"
결과: OK
python -c "from src.config import load_config; from src.app import AppController; print(OK)"
결과: OK

## 결론

회귀 0건, 목표 트랙 해결 확인. 변경을 확정했다 (git diff 별도 changes.diff 참조).

## 변경 파일

- `src/lyrics/normalizer.py`:
  - `_NOISE_PATTERNS`에 `\(with\s+[^)]*\)`, `\[with\s+[^]]*\]` 추가 — 제목의
    "(with 아무개)" 피처링 병기 제거 (아티스트 쪽 `_FEAT_RE`와의 비대칭 해소)
  - `_MULTI_ARTIST_RE`에 "및" 추가 — 한국어 다중 아티스트 접속 표현을 `;`/`&`/` x `와
    동일하게 구분자로 처리

## 후속 안내

실패는 10분 TTL로 캐시되므로, 사용자가 즉시 확인하려면 라이브러리 페이지에서 해당
트랙의 "실패 항목 삭제" 버튼을 눌러 즉시 재검색을 유도하면 된다.
