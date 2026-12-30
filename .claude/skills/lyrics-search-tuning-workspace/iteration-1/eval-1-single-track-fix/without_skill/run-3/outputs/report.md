# 가사 검색 실패 수정 — "김경호 및 백청강 - 아버지 (with 김경호)"

## 진단

`~/.lyrics_overlay/cache.db`에서 해당 트랙을 조회하니 `source='none'`(검색 실패 캐시)로
저장되어 있었다.

```
track_id = '김경호 및 백청강::아버지 (with 김경호)'
source   = 'none'
```

`src/lyrics/fetcher.py`의 검색 흐름은 `src/lyrics/normalizer.py`의
`normalize_artist()` / `normalize_title()`으로 정제한 문자열을 온라인 소스(lrclib 등)에
보낸다. 이 두 함수를 실제로 실행해보니 정제가 전혀 되지 않았다.

- `normalize_artist('김경호 및 백청강')` → `'김경호 및 백청강'` (변화 없음)
- `normalize_title('아버지 (with 김경호)')` → `'아버지 (with 김경호)'` (변화 없음)

원인 두 가지:

1. **제목 노이즈 패턴 누락** — `_NOISE_PATTERNS`에는 `(feat. …)`, `(ft. …)` 를 지우는
   패턴은 있지만 한국 가요에서 듀엣/피처링 표기로 흔히 쓰이는 `(with 아티스트명)` 패턴이
   없었다. 그래서 검색 쿼리에 `"(with 김경호)"`가 그대로 섞여 나갔다.
2. **다중 아티스트 구분자 누락** — `_MULTI_ARTIST_RE`는 `;`, `&`, `x`만 구분자로 인식한다.
   GSMTC가 두 아티스트를 한글 접속사 `및`("~와/과")으로 이어붙인 `"김경호 및 백청강"`은
   구분자로 인식되지 않아 통째로 검색 아티스트명으로 전달됐다.

lrclib.net API를 직접 호출해 실제 영향을 확인했다.

- `{track_name: "아버지 (with 김경호)", artist_name: "백청강"}` → 결과 0건
- `{track_name: "아버지 (with 김경호)"}` (제목만) → 결과 0건
- `{track_name: "아버지"}` (제목만, 정제된 형태) → 결과 20건, 그중 PSY(싸이) 원곡
  "아버지"의 싱크 가사(LRC) 등록본 다수 포함

즉 이 곡은 PSY의 "아버지"를 김경호·백청강이 듀엣으로 부른 커버/공연 버전이고, 가사 자체는
PSY 원곡과 동일하다. 문제는 lrclib에 없는 곡이 아니라, 검색 쿼리에 섞인 `"(with 김경호)"`
꼬리표와 `"및"`으로 이어진 아티스트 표기가 검색을 방해하고 있었다는 점이다.

제목만 고쳤을 때(`normalize_title` 수정만 적용)를 별도로 테스트해보니, 검색 자체는
성공했지만(`has_plain=True`) `lrclib._best_match()`의 아티스트 유사도 타이브레이크에서
`"김경호 및 백청강"`이라는 지저분한 문자열이 우연히 `"Insooni - Topic"`과 더 높은
문자열 유사도를 만들어, 정작 정확한(싱크 있는) PSY 항목 대신 싱크 없는 오답을 골랐다.
아티스트 쪽 `및` 분리까지 함께 고쳐야 정답(PSY, synced=True)이 선택됐다.

## 수정

`src/lyrics/normalizer.py` 2곳 수정 (`changes.diff` 참고):

1. `_NOISE_PATTERNS`에 `r"\(with\s+[^)]*\)"`, `r"\[with\s+[^\]]*\]"` 추가 —
   `(feat…)`/`(ft…)`와 동일한 방식으로 제목 속 `(with 아티스트)` 듀엣 표기를 제거.
2. `_MULTI_ARTIST_RE`에 `및`, `그리고`를 기존 `;`/`&`/`x` 구분자 목록에 추가 —
   한글 접속사로 이어진 다중 아티스트 표기도 첫 번째 아티스트만 남기도록 통일.

두 패턴 모두 괄호/대괄호로 감싸인 형태(`(with …)`)이거나 명시적 접속사 토큰(`및`,
`그리고`)만 매치하도록 좁혀서, `"Stay With Me"`처럼 제목에 자연스럽게 들어간 "with"나
`"위드유"`처럼 일반 아티스트명에 붙는 문자열을 잘못 건드리지 않게 했다.

## 검증

### 1) 대상 트랙 재검증 (전체 파이프라인, `LyricsFetcher._fetch_blocking`)

수정 전: `lrclib.fetch('김경호 및 백청강', '아버지 (with 김경호)', '', 0)` → `None` (완전 실패)

수정 후: 동일한 `TrackInfo(title='아버지 (with 김경호)', artist='김경호 및 백청강', ...)`로
실제 앱이 쓰는 `_fetch_blocking()`을 그대로 호출한 결과:

```
track_id = 김경호 및 백청강::아버지 (with 김경호)
source   = lrclib
has_lrc  = True   (싱크 가사, [00:18.36] 부터 시작)
has_plain= True
```

`~/.lyrics_overlay/cache.db`도 확인 — 해당 트랙의 캐시 항목이 `source='none'`에서
`source='lrclib', has_lrc=1, has_plain=1`로 실제로 갱신되었다.

### 2) 회귀 검증 (2단계)

**1단계 — 정규화 함수 diff 스캔**: `git show HEAD:...normalizer.py`(수정 전)와 수정 후
버전을 각각 로드해, 캐시에 저장된 기존 202개 트랙 전체의 `track_id`를 `artist::title`로
분해한 뒤 `normalize_artist`/`normalize_title` 출력을 비교했다.

- 총 202개 항목 중 출력이 달라진 건 5개(2.5%)뿐.
- 그중 1개는 이번에 고친 대상 트랙(`source='none'` → 정상화 대상).
- 나머지 4개는 이미 `source != 'none'`으로 성공해 있던 트랙(lrclib 1건, netease 3건) —
  이 4건이 실제로 깨지지 않았는지가 회귀 검증의 핵심.

**2단계 — 온라인 소스 재조회 비교**: 위 4건에 대해 기존(수정 전) 정규화 문자열과
새(수정 후) 정규화 문자열로 각각 실제 lrclib/netease API를 다시 호출해 비교했다.

- lrclib 1건 (`딘딘 (dindin) 및 송하영 (프로미스나인)` → `딘딘`, "잠이 안와 (prod. 로코베리)"):
  수정 전/후 쿼리 모두 성공했고, 반환된 LRC 텍스트가 **바이트 단위로 동일**함을 확인.
- netease 3건: 수정 전/후 쿼리 모두 `None`을 반환. 다만 이 환경에서 이미
  `source='netease'`로 저장돼 있던 다른 검증된 트랙(`김경호 - delete`)을 그대로
  재조회해도 `None`이 나와, netease 소스 자체가 현재 샌드박스 네트워크에서
  응답하지 않는 상태임을 확인했다(수정과 무관한 환경 요인, 수정 전/후 동일하게 실패이므로
  회귀 아님).

추가로 `Stay With Me (feat. Chanyeol)` → `Stay With Me`, `안되나요[with 신용재]` →
`안되나요` 등 8개 제목/아티스트 케이스를 더 훑어 오탐(over-stripping)이 없는지 확인했다.
`위드유(with you)` 한 건이 아티스트명 앞부분만 남는 현상을 발견했지만, git HEAD(수정 전)
버전에서도 동일하게 발생하는 기존 `_FEAT_RE`의 사전 존재 버그로, 이번 수정과 무관함을
git 히스토리 버전과 직접 비교해 확인했다(이번 작업 범위 밖으로 판단, 미수정).

`CLAUDE.md`에 명시된 두 스모크 커맨드
(`from src.config import AppConfig; from src.sync.engine import SyncEngine`,
`from src.config import load_config; from src.app import AppController`)도 모두 `OK`.

## 결론

- 실패 원인: `normalize_title()`이 `(with 아티스트)` 듀엣 표기를 걸러내지 못하고,
  `normalize_artist()`가 한글 접속사 `및`을 다중 아티스트 구분자로 인식하지 못해
  검색 쿼리가 오염됨.
- 수정: `src/lyrics/normalizer.py`에 `(with …)`/`[with …]` 노이즈 패턴과 `및`/`그리고`
  다중 아티스트 구분자 2줄 추가.
- 결과: 대상 트랙이 PSY 원곡 "아버지"의 싱크 가사(lrclib)로 정상 매칭되어
  캐시가 `none` → `lrclib`(싱크+plain 보유)로 갱신됨.
- 회귀: 기존 캐시 202건 중 5건만 정규화 출력이 바뀌었고, 그중 이미 성공 상태였던 4건은
  라이브 재조회로 동일 결과(1건 바이트 동일, 3건은 환경 요인으로 양쪽 다 실패)임을 확인.
  깨진 기존 트랙 없음.
