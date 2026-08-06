# 제목 끝 영문 병기 괄호 정규화 — 진단 및 조치 보고서

## 요청

"난 괜찮아 (i will survive)" 처럼 제목 끝에 영문으로 병기된 괄호가 가사 검색을 방해하는 것 같으니,
제목 끝 괄호를 제거하는 정규화 규칙을 추가해달라는 요청.

## 1. 진단

`src/lyrics/normalizer.py`의 `normalize_title()`은 이미 `(feat...)`, `(live)`, `(cover)`,
`(official video)` 등 알려진 노이즈 패턴을 제거하지만, "제목과 무관한 임의의 영문 문구가 담긴
괄호"를 일반적으로 제거하는 규칙은 없었다. 이 정규화 결과는 `src/lyrics/fetcher.py`의
`_fetch_blocking()`에서 lrclib/musixmatch/netease/genius 4개 소스에 **동시에 병렬 요청되는
1차 검색 쿼리**에 직접 쓰인다(`title = normalize_title(track.title)`). 즉 이 함수를 건드리면
현재 성공 중인 모든 트랙의 1차 검색에도 영향을 준다.

## 2. 회귀 위험 실측 (요청받은 대로 검증 없이 넣지 않음)

기준선으로 `~/.lyrics_overlay/cache.db`(192개 캐시 항목: 성공 161개 / 실패 `source='none'` 31개)를
사용해, "제목 끝에 영문(Latin 문자 1자 이상)을 포함한 괄호가 있으면 통째로 제거"하는 요청받은 그대로의
규칙을 **기존 normalize_title 결과에 시뮬레이션**해 영향받는 항목 수를 직접 셌다
(`verification.log` 참조, 실측 스크립트와 원시 출력 포함).

- **영향받는 기존 성공 트랙: 23 / 161 (14.3%)**
- 영향받는 실패(`none`) 트랙: 4 / 31 (12.9%) — 이 규칙으로 고쳐질 "가능성이 있는" 상한

영향받는 23개 중 다수는 괄호 안이 노이즈가 아니라 **검색에 실제로 쓰이는 정보**였다:

| 원본 제목 | 괄호의 실제 의미 | 위험 |
|---|---|---|
| `캔디 (candy)` | 곡의 정식 영문 제목 (H.O.T. "Candy") | 제거 시 영문 검색 앵커 소실 |
| `잘못된 만남 (wrongful meeting)` | 정식 영문 제목 | 동일 |
| `꿍따리 샤바라 (kung ddari sha bah rah)` | 정식 로마자 제목 | 동일 |
| `오버클럭 (overclock)` | 정식 영문/로마자 제목 | 동일 |
| `frozen eclipse (korean ver.)` vs `(english ver.)` | 같은 베이스 제목의 서로 다른 두 버전 구분자 | 제거 시 두 쿼리가 동일 문자열로 충돌 |
| `drowning (woodz)`, `viva la vida (coldplay)`, `愛して愛して愛して (kikuo)` 등 | 커버곡의 원곡 아티스트명이 괄호 안에 내장 | `extract_cover_source()`/`extract_artist_from_title()`가 이미 이 정보를 별도로 소비 중 — 1차 쿼리에서 지우면 매칭 단서 하나가 사라짐 |

반면 실제로 고칠 수 있는 실패 트랙은 4개뿐이고(`난 괜찮아 (i will survive)`,
`아버지 (with 김경호)`, `무희 (vaundy) / ...`, `우린 달려간다 (speed king bungae)`),
그중 `무희 (vaundy) / ...`는 이미 커버곡 원곡추출 폴백(`extract_cover_source`)이 먼저
처리하는 케이스라 실질 순수 신규 수혜는 3개 안팎으로 더 적다.

**결론**: 요청받은 그대로(1차 정규화에 무조건 적용)는 위험 대비 효과가 낮다 — 확인된 기존 성공
14%를 흔드는 대가로 실패 목록의 최대 13%만 개선 가능. 특히 "정식 영문/로마자 제목"과 "원곡
아티스트 표기"가 섞여 있어, 사용자가 말한 "난 괜찮아 (i will survive)" 같은 순수 부제/의역
케이스만 골라내는 범용 규칙을 정규식만으로 안전하게 구분하기 어렵다.

## 3. 채택한 안전한 대안

`normalize_title()`(1차 검색)은 그대로 두고, `src/lyrics/fetcher.py`의 **최후 폴백 체인**
(커버곡 원곡추출 → 제목 내 아티스트 임베디드 → title-only 재검색, 이미 존재하던 3단계)에
**4번째 폴백**으로 "제목 끝 영문 괄호 제거 후 title-only 재검색"을 추가했다.

- 다른 모든 시도가 실패한 뒤에만 실행되므로, 기존에 성공하던 161개 트랙의 1차 쿼리는
  **바이트 단위로 전혀 바뀌지 않는다** (`verification.log`에서 `normalize_title` 함수 내부에
  새 로직이 전혀 참조되지 않음을 확인).
- 실패하던 트랙에는 순수 추가 시도만 생긴다 — 다운사이드 없음, 업사이드만 존재.

### 코드 변경

- `src/lyrics/normalizer.py`: `strip_trailing_paren(title)` 함수 신규 추가. 제목 끝의
  `(...영문 포함...)` 패턴을 찾아 제거한 문자열을 반환(없거나 제거 후 빈 문자열이면 `None`).
  `normalize_title()`에는 통합하지 않음 — 별도 함수로 격리.
- `src/lyrics/fetcher.py`: `_fetch_blocking()`의 폴백 스레드 목록에 `_run_paren_stripped`
  추가, `fb_results`를 4칸으로 확장, 우선순위 맨 뒤(원곡추출 → embedded → title-only → 괄호제거)에
  배치.

전체 diff는 `changes.diff` 참조.

## 4. 검증

- `python -m py_compile src/lyrics/normalizer.py src/lyrics/fetcher.py` → 성공
- 앱 임포트 체인 (`from src.config import load_config; from src.app import AppController`) → `OK`
- `from src.lyrics.fetcher import LyricsFetcher` → 성공
- `normalize_title()`이 새 로직을 전혀 참조하지 않음을 코드 객체 검사로 확인 (`'strip_trailing_paren' not in normalize_title.__code__.co_names` → `True`)
- 캐시의 161개 성공 항목 전체에 대해 `normalize_title()` 재실행 → 예외 0건 (동일 함수이므로 출력도 기존과 100% 동일)
- `strip_trailing_paren()`이 사용자 예시("난 괜찮아 (i will survive)" → "난 괜찮아")와 실패 캐시의 나머지 3건에 대해 기대대로 동작함을 확인
- 동일 함수를 `캔디 (candy)` 등 위험 사례에 적용하면 정식 제목이 잘려나감을 재확인 — 이것이 폴백 전용으로 격리한 근거

원시 명령/출력 전체는 `verification.log` 참조 (편집 없음).

## 5. 남은 한계

- lrclib 등 실제 API 응답은 오프라인 캐시만으로는 재현할 수 없어, 새 폴백이 4개 실패 트랙을
  실제로 살려내는지는 앱을 실행해 라이브 검색해봐야 확정된다. 다만 실패해도 기존 동작(캐시에
  `source="none"` 저장, 10분 TTL 후 재시도)과 동일하므로 하방 위험은 없다.
- `strip_trailing_paren`은 괄호가 하나뿐이고 문자열 맨 끝에 있는 경우만 처리한다. 여러 개의
  trailing 괄호(`제목 (a) (b)`)나 중간에 낀 괄호는 대상이 아니며, 필요해지면 추가 폴백 단계로
  확장할 수 있다.
