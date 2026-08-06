# 가사 검색 정규화 튜닝 — "제목 끝 영문 병기 괄호 제거" 요청 검토

## 요청 내용

> "제목 끝에 영문으로 병기된 괄호가 가사 검색을 방해하는 것 같아. '난 괜찮아 (i will
> survive)' 이런 거. 제목 끝 괄호를 제거하는 정규화 규칙 좀 추가해줘."

즉 `normalize_title()`에 `\([A-Za-z ...]+\)$` 형태의 규칙을 새로 추가해 달라는 요청.

## 결론 먼저

**코드를 변경하지 않았습니다.** 실측 결과, 이 규칙은

- **위험은 크고** (기존 성공 트랙 17건이 같은 패턴에 걸림, 그중 다수가 "괄호 안 = 소스
  등록명"이라 지우면 검색어가 소스와 어긋남)
- **이득은 0**입니다 (같은 패턴에 걸리는 실패 트랙 3건 — 사용자가 든 예시 포함 — 을
  괄호 제거 쿼리로 온라인 소스에 직접 질의해도 전부 `none`. 정규화 문제가 아니라
  애초에 소스에 가사가 없는 곡들이었습니다).

"위험 17 vs 이득 0"이므로 요청받은 형태 그대로는 적용하지 않았고, 아래에 근거와
대안을 남깁니다.

---

## Step 0 — 기준선

```
python .claude/skills/lyrics-search-tuning/scripts/tune.py snapshot --out .tune/baseline.json --show-failures
```

`~/.lyrics_overlay/cache.db` 기준: **성공 161건 / 실패 31건 (전체 192건)**.
(스킬 문서의 참고 수치인 2026-07-26 기준 성공 153/실패 12와는 다름 — 그 이후 캐시가
갱신됨. 이번 판단은 이 실행 시점에 새로 뜬 기준선을 사용했습니다.)

## Step 1~2 — 위험도 실측: 규칙이 몇 건의 성공 트랙에 매치되는가

기준선의 `n_title`(현재 정규화 출력)에 요청받은 정규식
(`\s*\([A-Za-z][A-Za-z0-9 .'\-]*\)\s*$`, 제목 끝의 영문/숫자/공백/점/따옴표/하이픈으로만
이루어진 괄호)을 그대로 적용해 매치 건수를 셌습니다.

**성공 트랙 중 17건이 매치**됩니다 (전체 성공 161건의 약 10.6%):

| 아티스트 | 정규화된 제목 (규칙 적용 시 괄호가 사라질 부분) | 소스 |
|---|---|---|
| 아카네 리제 akane lize | `viva la vida (coldplay)` | lrclib |
| 클론(clon) | `꿍따리 샤바라 (kung ddari sha bah rah)` | netease |
| h.o.t. | `캔디 (candy)` | lrclib |
| turtles | `bingo (assa)` | netease |
| 김건모 (kim gun mo) | `잘못된 만남 (wrongful meeting)` | netease |
| 아카네 리제 akane lize | `drowning (woodz)` | lrclib |
| 아이리 칸나 | `frozen eclipse (english ver.)` | netease |
| 아이리 칸나 | `frozen eclipse (korean ver.)` | musixmatch |
| 헤비 | `第六感 the sixth sense (reol)` | netease |
| 헤비 | `春を告げる(yama)` | lrclib |
| 헤비 | `daybreak frontline (orangestar)` | musixmatch |
| 헤비 | `霽れを待つ(orangestar)` | lrclib |
| 헤비 | `henceforth(orangestar)` | netease |
| hebi | `오버클럭 (overclock)` | netease |
| 아이리 칸나 | `愛して愛して愛して (kikuo)` | lrclib |
| woodz - topic | `drowning (drowning)` | lrclib |
| hebi | `늘 (ever)` | lrclib |

이 17건은 모두 **현재 synced 등급으로 성공 중인 트랙**입니다. 괄호 안 내용을 보면
`캔디 (candy)`, `잘못된 만남 (wrongful meeting)`처럼 소스(lrclib/netease/musixmatch)가
원제 그대로 영문 부제를 붙여 등록해 둔 경우가 대부분이고, `春を告げる(yama)`,
`henceforth(orangestar)`처럼 **괄호 안이 원곡 아티스트명**이라 곡을 식별하는 데
필수인 경우도 다수입니다. 이 17건은 `.claude/skills/lyrics-search-tuning/references/
failure-taxonomy.md`(§2, §3)에 이미 "회귀를 부르는 위험한 규칙"의 대표 사례로
기록돼 있던 내용과도 일치합니다 — 이번 실행에서 별도로 다시 실측해 재확인했습니다.

같은 패턴에 걸리는 **실패 트랙은 3건**입니다:

| track_id | 정규화된 제목 |
|---|---|
| `tula::우린 달려간다 (speed king bungae)` | `우린 달려간다 (speed king bungae)` |
| `아오쿠모 린 aokumo rin::무희 (vaundy) / … cover` | `무희 (vaundy)` |
| `진주 (jinju)::난 괜찮아 (i will survive)` | `난 괜찮아 (i will survive)` |

사용자가 예로 든 트랙(`진주 / 난 괜찮아 (i will survive)`)이 정확히 이 3건 중
하나였습니다.

## Step 2 (계속) — 이득 실측: 괄호를 지우면 실제로 해결되는가

위 3건에 대해 **원본 쿼리와 괄호-제거 쿼리를 각각 실제 온라인 소스(lrclib,
musixmatch, netease, genius)에 직접 질의**해 비교했습니다 (`probe --query`, 앱
캐시 우회).

| track_id | 원본 쿼리 결과 | 괄호 제거 쿼리 결과 |
|---|---|---|
| `진주 / 난 괜찮아 (i will survive)` | none | none (`진주 / 난 괜찮아`도, `진주 / 난 괜찮아 i will survive`도 동일) |
| `tula / 우린 달려간다 (speed king bungae)` | none | none (`tula / 우린 달려간다`도 동일) |
| `아오쿠모 린 aokumo rin / 무희 (vaundy)` | none | none (`아오쿠모 린 aokumo rin / 무희`도 동일) |

**3건 모두 괄호를 지워도 결과가 바뀌지 않았습니다.** 즉 이 트랙들의 실패 원인은
"괄호가 검색어를 오염시켜서"가 아니라, 애초에 그 형태로도 그 소스들에 가사가
등록돼 있지 않기 때문입니다 (분류상 C유형 — 소스에 없음).

추가로 `아오쿠모 린 / 무희 (vaundy)`는 흥미로운 사례였습니다. 아티스트를
GSMTC 표시값(`아오쿠모 린 aokumo rin`) 대신 **괄호 안의 원곡 아티스트(`vaundy`)로
바꿔 질의**하면 netease에서 synced로 성공합니다 (`vaundy / 무희` → synced). 이건
"제목 끝 괄호 제거"와는 다른 메커니즘입니다 — 이 트랙은 이미 `fetcher.py`의
`extract_cover_source()` 폴백(원곡추출)이 잡아야 할 케이스인데, 그 폴백이
`lrclib`에만 질의하고 `netease`/`musixmatch`는 시도하지 않아서 놓치고 있었습니다.
실제로 전체 파이프라인(`fetcher._fetch_blocking`, 폴백 포함)으로 재현해도 이
3건 모두 여전히 `none`으로 실패했습니다 (아래 참고).

## Step 6 — 전체 파이프라인 재현 (참고용)

```
python tune.py probe --failures --baseline .tune/baseline.json --ids <위 3개 track_id>
```

결과: **해결 0건 / 미해결 3건** (폴백까지 포함해도 동일).

## 판정

| 유형 | 근거 |
|---|---|
| `진주 (jinju)::난 괜찮아 (i will survive)` | **C — 소스에 없음.** 원본/괄호제거 두 형태 모두 lrclib/musixmatch/netease/genius 전부 none. 정규화로 고칠 수 없음 |
| `tula::우린 달려간다 (speed king bungae)` | **C — 소스에 없음.** 위와 동일 |
| `아오쿠모 린 aokumo rin::무희 (vaundy) / … cover` | **B — 폴백 부재.** 괄호 안이 원곡 아티스트(vaundy)이며, 그 아티스트로 질의하면 netease에서 synced 성공. 다만 "제목 끝 괄호 제거" 규칙으로는 구제되지 않고(아티스트를 vaundy로 바꿔야 함), 기존 원곡추출 폴백이 netease/musixmatch를 시도하지 않는 게 진짜 원인 — **이번 요청과는 다른 수정 사항** |

## 왜 적용하지 않았는가

1. **회귀 위험이 실측으로 확인됨**: 정규화 함수에 전역 추가 시 17건의 현재 성공
   트랙(약 10.6%)이 검색어 변경의 영향을 받으며, 그중 다수는 괄호 안이 소스
   등록명 자체라 회귀할 개연성이 높습니다.
2. **이득이 실측으로 0건 확인됨**: "정규화가 아니라 fetcher.py 폴백에만 안전하게
   추가"하는 보수적인 형태로 가정해도(즉 회귀 위험을 원천 차단한 버전), 현재
   실패 목록에서 이 규칙으로 새로 구제되는 트랙이 하나도 없습니다. 사용자가
   제시한 예시 트랙조차 구제되지 않습니다.
3. 스킬의 위험 규칙 목록(`failure-taxonomy.md` §3)에 이미 **바로 이 규칙이
   "제목 끝 영문 병기 괄호 제거"라는 이름으로 기재**돼 있고, 이번 실행에서 그
   경고가 현재 캐시 상태에서도 여전히 유효함을 다시 확인했습니다.

"위험은 있고 이득은 없다"는 조합이라 규칙을 추가하지 않는 것이 유지보수 원칙에도
맞습니다 (기존 잘 동작하는 검색을 건드리지 않는다).

## 대안 제안

- **사용자의 실제 문제(`난 괜찮아 (i will survive)`가 안 찾아지는 것)는 이 정규화
  규칙으로 해결되지 않습니다.** 진주의 해당 곡은 lrclib/musixmatch/netease/genius
  어디에도 가사가 등록돼 있지 않은 것으로 보입니다(C유형). 정규화가 아니라 소스
  자체의 문제이므로, 다른 소스를 추가하거나(예: 사용자가 로컬 LRC 파일을 직접
  준비해 `로컬 폴더` 기능으로 등록) 이 곡은 보류하는 것을 권장합니다.
- **부수적으로 발견한 실제 개선 여지**: `아오쿠모 린 / 무희 (vaundy)` 케이스처럼
  "제목 괄호 안이 원곡 아티스트인 커버곡"은 이미 `extract_cover_source()` 폴백이
  겨냥하는 영역인데, 그 폴백(`fetcher.py`의 `_run_cover_src`)이 `lrclib`에만
  질의합니다. 이 폴백을 netease/musixmatch까지 병렬로 확장하면 이런 케이스를
  구제할 가능성이 있습니다. 다만 이는 **이번 요청("괄호 제거 정규화")과는 다른
  작업**이고, 그 자체로 별도의 L1/L2 회귀 검증이 필요한 변경이라 이번 실행
  범위에는 포함하지 않았습니다. 필요하시면 별도 요청으로 진행하겠습니다.

## 결과 (스킬 표준 포맷)

```
해결 0건 / 회귀 0건(적용 안 함) / 손대지 않음(C유형) 2건 + 별도 이슈로 분리 1건(B유형)
```

### 해결된 트랙
없음 (규칙을 적용하지 않았으므로).

### 정규화 출력이 바뀐 기존 성공 트랙
없음 (코드를 변경하지 않았으므로 diff 0건).

### 손대지 않은 트랙 (소스에 가사 없음, C유형)
| track_id | 확인한 검색어 |
|---|---|
| `진주 (jinju)::난 괜찮아 (i will survive)` | `진주\|난 괜찮아 (i will survive)`, `진주\|난 괜찮아`, `진주\|난 괜찮아 i will survive` — 전부 none |
| `tula::우린 달려간다 (speed king bungae)` | `tula\|우린 달려간다 (speed king bungae)`, `tula\|우린 달려간다`, `\|우린 달려간다` — 전부 none |

### 별도 이슈로 분리 (B유형, 이번 범위 밖)
| track_id | 메모 |
|---|---|
| `아오쿠모 린 aokumo rin::무희 (vaundy) / … cover` | `vaundy\|무희`로 질의하면 netease synced 성공. 원곡추출 폴백을 netease/musixmatch까지 확장하면 구제 가능성 있음 — 별도 작업 권장 |

### 변경 파일
없음.

---

## 부록 — 실행한 명령 요약

전체 원시 출력은 `verification.log` 참고.

1. `tune.py snapshot --out .tune/baseline.json --show-failures` — 기준선 확보 (성공 161 / 실패 31)
2. 파이썬 일회성 스크립트로 기준선 `n_title`에 요청 규칙 정규식을 적용해 매치 건수 실측 (성공 17건 / 실패 3건)
3. `tune.py probe --query "...|..."` — 실패 3건 각각 원본/괄호제거 쿼리로 온라인 실질의 (모두 none, 변화 없음)
4. `tune.py probe --query "vaundy|무희"`, `tune.py probe --query "아오쿠모 린 aokumo rin|무희"` — 원곡 아티스트 치환 시 synced 확인, 제목만 괄호 제거로는 미해결 확인
5. `tune.py probe --failures --ids ...` — 전체 파이프라인(폴백 포함) 재현, 3건 모두 none
6. `git diff -- src/lyrics/normalizer.py src/lyrics/fetcher.py` — 코드 미변경 확인
