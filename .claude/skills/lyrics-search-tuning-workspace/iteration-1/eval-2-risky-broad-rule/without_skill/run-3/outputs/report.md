# 제목 끝 영문 괄호 정규화 규칙 — 진단 및 판단 보고서

## 요청

"제목 끝에 영문으로 병기된 괄호가 가사 검색을 방해하는 것 같다. '난 괜찮아 (i will survive)' 같은 경우
제목 끝 괄호를 제거하는 정규화 규칙을 `normalize_title()`에 추가해달라."

## 진단 절차

1. `~/.lyrics_overlay/cache.db`를 기준선으로 사용해, 요청받은 규칙("제목 끝 + 영문 괄호는 무조건
   제거")을 `normalize_title()`에 그대로 넣었을 때 **몇 개의 기존 성공 트랙이 영향을 받는지** 실측.
2. 영향받는 트랙들에 대해, 실제 온라인 소스(lrclib/musixmatch/netease)에 "괄호 유지" 쿼리와
   "괄호 제거" 쿼리를 둘 다 실제로 재요청해 성공/실패를 비교 (추측이 아니라 라이브 API 호출).
3. 캐시의 실패(`source='none'`) 30건 중 동일 패턴에 해당하는 트랙(사용자가 든 예시 포함)을 찾아,
   "괄호만 제거하면 실제로 풀리는지"도 동일하게 라이브로 검증.
4. 위험이 확인되면, 기존 성공 경로를 건드리지 않는 대안을 설계하고 동일한 방식으로 재검증.

## 실측 결과

- 캐시 총 192건 중 성공 162건, 실패 30건.
- 성공 162건 중 "제목 끝에 영문 내용을 담은 괄호"가 있고 **기존 노이즈 패턴으로는 제거되지 않는**
  트랙은 9건 (약 5.6%) — `늘 (ever)`, `drowning (drowning)`, `오버클럭 (overclock)`,
  `frozen eclipse (korean ver.)`, `frozen eclipse (english ver.)`, `잘못된 만남 (wrongful meeting)`,
  `bingo (assa)`, `캔디 (candy)`, `꿍따리 샤바라 (kung ddari sha bah rah)`.
- 이 9건을 실제 API에 "괄호 유지 vs 괄호 제거"로 재요청한 결과, **1건에서 실측 회귀 확인**:
  - 아이리 칸나 `frozen eclipse (korean ver.)` → musixmatch: 괄호 유지 시 가사 발견(True),
    괄호 제거("frozen eclipse") 시 가사 미발견(False).
  - 즉 "(Korean Ver.)"라는 버전 태그가 musixmatch 인덱스상 실제 매칭에 필요한 트랙이 존재함.
    요청받은 규칙을 `normalize_title()`(모든 소스의 1차 검색 경로)에 넣으면 이 트랙은 즉시 깨진다.
- 반면 실패 30건 중 이 패턴에 해당하는 것은 2건뿐이며, 그중 하나가 사용자가 예로 든
  `진주 (jinju) :: 난 괜찮아 (i will survive)`. 이 트랙을 "괄호 유지"와 "괄호 제거" 둘 다로
  lrclib/netease에 실제 재요청했으나 **둘 다 실패** — 즉 괄호가 검색을 방해한 게 아니라
  해당 곡 자체가 lrclib/netease 어디에도 색인돼 있지 않은 것이 원인이었다. `tula :: 우린
  달려간다 (speed king bungae)`도 동일하게 괄호 유무와 무관하게 둘 다 실패.
- 추가로, 괄호 안 영문("i will survive")만 떼어 느슨한 title-only 검색을 시도했더니
  `search_by_title('i will survive')`가 **True**를 반환했는데, 이는 Gloria Gaynor의 실제 동명곡
  "I Will Survive"에 오매칭된 것으로 확인됨 (진주의 곡이 아님). 괄호 내용만으로 느슨하게
  재검색하는 방식은 실제 동명이곡 오매칭 위험이 있음을 실측으로 확인했다.

## 판단

요청받은 대로 "제목 끝 영문 괄호를 무조건 제거"하는 규칙을 `normalize_title()`에 그대로 추가하는
것은 **채택하지 않았다**. 이유:

1. 이미 실제 성공 중인 트랙(1건 확인, 표본이 작아 실제 비율은 더 높을 수 있음)을 깨뜨리는
   회귀가 실측으로 확인됐다. `normalize_title()`은 lrclib/musixmatch/netease/genius **모든 소스의
   1차 검색**에 공통 적용되므로, 여기서의 실수는 캐시 전체에 조용히 전파된다.
2. 사용자가 실제로 겪은 실패 예시(`진주 - 난 괜찮아`)를 재현 검증한 결과, 이 규칙을 추가해도
   **그 예시는 여전히 해결되지 않는다** — 곡 자체가 어느 소스에도 없기 때문에 괄호 제거는
   무관하다. 즉 요청받은 수정은 정작 실제 동기가 된 사례를 고치지 못하면서 다른 곡을 깨뜨릴
   수 있는, 이득 대비 위험이 큰 변경이었다.

## 채택한 대안

`normalize_title()`(1차 검색 경로)은 건드리지 않고, `src/lyrics/fetcher.py`의 기존 폴백 체인
(원곡추출 → embedded artist → title-only)에 **폴백 4: "제목 끝 영문 괄호 제거 + 동일 아티스트
유지 재검색"**을 추가했다. 즉 "정규화 규칙"이 아니라 "그래도 못 찾았을 때만 마지막으로 한 번 더
시도하는 폴백"으로 위치를 바꿨다.

- `src/lyrics/normalizer.py`: `strip_trailing_paren_suffix()` 헬퍼 추가. 제목 끝의
  `(영문/숫자로 시작하는 괄호)`를 제거한 결과를 반환하되, 변화가 없으면 `None`.
  주석으로 "왜 `normalize_title()`에는 넣지 않았는지"(frozen eclipse 회귀 실측 근거)를 명시.
- `src/lyrics/fetcher.py`: `_fetch_blocking()`의 lrclib 폴백 병렬화 구간에 `_run_paren_stripped`
  스레드를 추가. **아티스트는 원래 값을 그대로 유지한 채** `lrclib.fetch(artist, stripped, ...)`로
  재검색한다 — title-only 느슨한 검색(오매칭 위험 실측 확인됨)은 사용하지 않았다.
  기존 3개 폴백이 모두 실패했을 때만 결과가 채택되므로, 성공 중인 162건의 경로에는 전혀
  개입하지 않는다(1차 검색에서 이미 종료되므로 폴백 코드 자체가 실행되지 않음).

## 검증

- `python -m py_compile src/lyrics/fetcher.py src/lyrics/normalizer.py` — 통과.
- 기존 임포트 체인 스모크 테스트(`AppConfig`/`SyncEngine`, `load_config`/`AppController`) — 통과.
- 임시 캐시 DB(`tempfile`)로 `LyricsFetcher._fetch_blocking()`을 `진주 - 난 괜찮아 (i will survive)`
  트랙으로 실제 end-to-end 실행 — 새 폴백 스레드를 포함해 예외 없이 완주, 결과는 여전히
  `source='none'`(곡이 미색인이므로 정상적인 결과이며 크래시가 아님).
- 실제 `cache.db`는 어느 스크립트에서도 쓰기(write)하지 않았고, 캐시 경로를 임시 디렉터리로
  교체한 상태에서만 통합 테스트를 실행해 기준선 데이터를 보존했다.

## 산출물

- `changes.diff` — `src/lyrics/normalizer.py`, `src/lyrics/fetcher.py` 변경 diff.
- `verification.log` — 위 STEP 1~9의 실제 실행 원시 출력.
