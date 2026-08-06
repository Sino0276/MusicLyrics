# 가사 검색 실패 수정 — "김경호 및 백청강 - 아버지 (with 김경호)"

## 요청

사용자: "'김경호 및 백청강 - 아버지 (with 김경호)' 이 곡 가사를 계속 못 찾아. 고쳐줄 수 있어?"

## 진단 (Step 0~2)

`.claude/skills/lyrics-search-tuning/scripts/tune.py`로 캐시 DB(`~/.lyrics_overlay/cache.db`)
기준선을 떴다 — **성공 161건 / 실패 31건 (전체 192건)**. 실패 목록에 대상 트랙이 있었다:

```
김경호 및 백청강::아버지 (with 김경호)
  정규화 → 아티스트='김경호 및 백청강'  제목='아버지 (with 김경호)'
```

현재 검색어로 직접 질의(`probe --query`)한 결과:

| 검색어 | 결과 |
|---|---|
| `김경호 및 백청강 / 아버지 (with 김경호)` (현재 정규화 출력 그대로) | `none` |
| `김경호 / 아버지` (사람이 손질한 검색어) | `synced (netease)` |

소스에는 가사가 존재하고, 손질한 검색어로는 바로 잡힌다 → **유형 A(정규화 결함)**로 확정.

원인 두 가지:
1. **아티스트**: `및`이 다중 아티스트 구분자로 처리되지 않음. 기존 `_MULTI_ARTIST_RE`는
   `;` / `&` / ` x `만 인식하고 한국어 관용 접속사 `및`은 빠져 있었다.
2. **제목**: `(with 김경호)`처럼 곡 자체의 협업 표기(`(feat. …)`, `(ft. …)`와 같은 계열)를
   지우는 규칙이 없었다. `normalizer.py`의 `_NOISE_PATTERNS`에는 `feat`/`ft`용 괄호 제거
   규칙만 있고 `with`용이 없었다.

## 수정 (Step 3)

`src/lyrics/normalizer.py` 두 곳을 최소 변경했다 (패턴 하나만 조건을 좁혀 추가, 기존 규칙은
건드리지 않음):

1. `_NOISE_PATTERNS`에 `\(with\s+[^)]*\)` / `\[with\s+[^]]*\]` 추가 — 기존 `feat`/`ft` 괄호
   제거 규칙과 동일한 형태로, "with"라는 알려진 협업 키워드가 괄호 안에 있을 때만 지운다
   (임의의 괄호를 지우지 않음).
2. `_MULTI_ARTIST_RE`에 `및`을 구분자로 추가 — `r"\s*(?:;|&|및|\bx\b)\s+.*"`. 기존 `;`/`&`/`x`
   구분자와 같은 자리에 나란히 추가했을 뿐, 그 외 로직은 그대로다.

두 변경 모두 "노이즈처럼 보이는 형태가 다른 곡의 식별 정보일 수 있다"는 스킬의 경고에
따라, 새 정규식을 쓰기 전에 캐시에서 같은 형태(`및`이 포함된 아티스트, `(with …)`가 포함된
제목)를 가진 **다른 트랙**이 있는지부터 확인했다 (아래 회귀 검증 참고).

## 회귀 검증 — L1 (오프라인, Step 4)

`tune.py diff --baseline .tune/baseline.json --emit-changed .tune/changed.json` 실행 결과,
전체 192건 중 검색어가 바뀐 건 **딱 3건**이었다:

| track_id | 분류 | 검색어 변화 |
|---|---|---|
| `아이리 칸나 및 아카네 리제::hit on shot` | 기존 성공 | 아티스트 `아이리 칸나 및 아카네 리제` → `아이리 칸나` |
| `딘딘 (dindin) 및 송하영 (프로미스나인)::잠이 안와 (prod. 로코베리)` | 기존 성공 | 아티스트 `딘딘 (dindin) 및 송하영 (프로미스나인)` → `딘딘` (분리 후 `_ROMAN_SUFFIX_RE`도 추가로 적용돼 로마자 병기까지 정리됨) |
| `김경호 및 백청강::아버지 (with 김경호)` | 대상 실패 트랙 | 아티스트 `김경호 및 백청강` → `김경호`, 제목 `아버지 (with 김경호)` → `아버지` (의도한 수정이 정확히 반영됨) |

나머지 158건의 성공 트랙과 30건의 실패 트랙은 정규화 출력이 **한 글자도 바뀌지 않았다** —
즉 이 두 규칙은 캐시 전체에서 딱 이 3건에만 관여한다.

## 회귀 검증 — L2 (온라인, Step 5)

바뀐 3건에 대해 `tune.py probe --pairs .tune/changed.json`으로 old/new 검색어를 각각 실제
온라인 소스에 질의해 등급을 비교했다:

| 판정 | old 등급 | new 등급 | track_id |
|---|---|---|---|
| 동일 | synced | synced | `아이리 칸나 및 아카네 리제::hit on shot` |
| 동일 | synced | synced | `딘딘 (dindin) 및 송하영 (프로미스나인)::잠이 안와 (prod. 로코베리)` |
| **개선** | none | **synced** | `김경호 및 백청강::아버지 (with 김경호)` |

**회귀 0건 / 개선 1건 / 동일 2건.** 기존에 잘 찾던 두 곡은 검색어가 바뀌었어도 여전히
싱크 가사를 찾고, 대상 트랙은 `none → synced`로 개선됐다. (probe 중 Musixmatch가
`401`을 반환했는데, 이는 이 소스의 API 인증 만료 때문이며 다른 소스(netease/lrclib) 결과와
최종 등급 산정에는 영향을 주지 않는다.)

## 실패 목록 전체 재검증 (Step 6)

`tune.py probe --failures`로 실패 31건 전체를 캐시 우회 + 폴백 포함 **실제 파이프라인
그대로** 재현했다. 대상 트랙이 `synced (lrclib)`로 해결됨을 확인했다.

부수적으로 `하나코 나나::loveit? - biz×zera / 하나코 나나 cover`도 이번 재현에서
`synced`로 나왔으나, L1 diff에서 이 트랙의 정규화 출력은 변경 목록(3건)에 포함되지
않았다 — 즉 이번 수정과 무관하다. 기존 커버곡 원곡 추출 폴백(`extract_cover_source`)
경로나 소스 측 변동으로 우연히 해결된 것으로 판단해 이번 작업의 성과로 집계하지 않았다.

## 결과

해결 1건 / 회귀 0건 / 손대지 않음(C유형) 없음 — 이번 작업은 대상 트랙 1건에 한정된
좁은 범위 수정이었다.

### 해결된 트랙
| track_id | 원인 | 적용한 수정 | 결과 |
|---|---|---|---|
| `김경호 및 백청강::아버지 (with 김경호)` | 유형 A: `및` 다중 아티스트 미인식 + `(with …)` 협업 표기 미제거 | `normalizer.py`에 `및` 구분자 추가, `(with …)`/`[with …]` 노이즈 패턴 추가 | none → synced (lrclib) |

### 정규화 출력이 바뀐 기존 성공 트랙 (회귀 검사 통과)
| track_id | 옛 검색어 → 새 검색어 | old → new |
|---|---|---|
| `아이리 칸나 및 아카네 리제::hit on shot` | `아이리 칸나 및 아카네 리제` → `아이리 칸나` | synced → synced |
| `딘딘 (dindin) 및 송하영 (프로미스나인)::잠이 안와 (prod. 로코베리)` | `딘딘 (dindin) 및 송하영 (프로미스나인)` → `딘딘` | synced → synced |

### 변경 파일
- `src/lyrics/normalizer.py`:
  - `_NOISE_PATTERNS`에 `\(with\s+[^)]*\)` / `\[with\s+[^]]*\]` 추가 — `feat`/`ft`와 같은
    계열의 협업 표기 제거 규칙.
  - `_MULTI_ARTIST_RE`에 `및` 추가 — 기존 `;`/`&`/`x` 구분자 목록에 한국어 관용 접속사를
    보강.

## 후속 안내

실패는 10분 TTL로 캐시된다. 앱의 라이브러리 페이지에서 이 트랙의 "실패 항목 삭제"를
누르면 다음 재생 시 즉시 재검색되어 정상적으로 가사를 표시한다.

## 실행한 명령 (원문은 verification.log 참고)

```
python .claude/skills/lyrics-search-tuning/scripts/tune.py snapshot --out .tune/baseline.json --show-failures
python .claude/skills/lyrics-search-tuning/scripts/tune.py probe --query "김경호 및 백청강|아버지 (with 김경호)"
python .claude/skills/lyrics-search-tuning/scripts/tune.py probe --query "김경호|아버지"
python .claude/skills/lyrics-search-tuning/scripts/tune.py diff --baseline .tune/baseline.json --emit-changed .tune/changed.json
python .claude/skills/lyrics-search-tuning/scripts/tune.py probe --pairs .tune/changed.json
python .claude/skills/lyrics-search-tuning/scripts/tune.py probe --failures --baseline .tune/baseline.json
```
