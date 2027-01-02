"""트랙 제목/아티스트 정규화 — 가사 소스 검색 정확도 향상"""
import re
import unicodedata


# 제목에서 제거할 패턴 (대소문자 무시)
_NOISE_PATTERNS = [
    # 괄호 안에 괄호가 한 번 더 있는 피처링 (플로: (feat. SR14B 'TAEYONG (태용)')). 아래의 feat보다 먼저 확인해야 함
    r"\((?:feat|ft)\.?(?:[^()]|\([^()]*\))*\)",
    # 영어 노이즈
    r"\(official\s*(music\s*)?video\)",
    r"\(official\s*audio\)",
    r"\(lyric\s*video\)",
    r"\(lyrics?\)",
    r"\(visualizer\)",
    r"\(feat\.?[^)]*\)",
    r"\(ft\.?[^)]*\)",
    r"\[official\s*(music\s*)?video\]",
    r"\[official\s*audio\]",
    r"\[lyrics?\]",
    r"\[feat\.?[^]]*\]",
    r"\[ft\.?[^]]*\]",
    r"- official.*$",
    r"\|\s*official.*$",
    r"\(live\s*(?:ver(?:sion)?\.?)?\)",
    r"\[live\s*(?:ver(?:sion)?\.?)?\]",
    r"\(cover\)",
    r"\[cover\]",
    r"\(inst(?:rumental)?\.?\)",
    r"\[inst(?:rumental)?\.?\]",
    r"\(short\s*ver(?:sion)?\.?\)",
    r"\[short\s*ver(?:sion)?\.?\]",
    r"\(official\s*mv\)",
    r"\[official\s*mv\]",
    r"\(mv\)",
    r"\[mv\]",
    r"mv$",
    r"m/v$",
    # 제목 끝의 "(with 아티스트)" — feat/ft와 같은 취급 (예: 아버지 (with 김경호))
    r"\(with\s+[^)]*\)",
    r"\[with\s+[^\]]*\]",
    # 대괄호/괄호/대시 없이 제목 끝에 그냥 붙는 "official mv/video/audio" 표기
    r"\s+official\s*(?:music\s*)?video\s*$",
    r"\s+official\s*mv\s*$",
    r"\s+official\s*audio\s*$",
    # 노래방/음정 연습용 채널이 붙이는 표기 (예: (음정체크))
    r"\(음정\s*체크\)",
    r"\[음정\s*체크\]",
    # 한국어 노이즈
    r"\(뮤직\s*비디오\)",
    r"\[뮤직\s*비디오\]",
    r"\(음원\)",
    r"\[음원\]",
    r"\(라이브\s*(?:ver(?:sion)?\.?)?\)",
    r"\[라이브\s*(?:ver(?:sion)?\.?)?\]",
    r"\(커버\)",
    r"\[커버\]",
    r"\(피처링[^)]*\)",
    r"\[피처링[^\]]*\]",
    r"\(인스트(?:루멘탈)?\.?\)",
    r"\[인스트(?:루멘탈)?\.?\]",
    r"\(숏\s*ver(?:sion)?\.?\)",
    r"\[숏\s*ver(?:sion)?\.?\]",
    # 영어 버전 수식어 (괄호형) — radio edit, remix, remaster 등
    r"\(radio\s*edit\)",
    r"\[radio\s*edit\]",
    r"\((?:extended|club|acoustic|unplugged|demo|original)\s*(?:mix|version|ver\.?)?\)",
    r"\[(?:extended|club|acoustic|unplugged|demo|original)\s*(?:mix|version|ver\.?)?\]",
    r"\(remaster(?:ed)?(?:\s*\d{4})?\)",
    r"\[remaster(?:ed)?(?:\s*\d{4})?\]",
    # 대시형 버전 수식어 (곡명 끝에 trailing으로 붙는 형식)
    r"-\s*(?:radio\s*edit|club\s*mix|extended(?:\s*mix)?|acoustic(?:\s*ver(?:sion)?)?|remaster(?:ed)?(?:\s*\d{4})?|demo|original\s*mix)\s*$",
    # 악기+커버 조합 (piano cover, guitar cover, guitar cover by artist 등)
    r"\((?:piano|guitar|ukulele|violin|cello|unplugged)\s+cover(?:\s+by[^)]*)?\)",
    r"\[(?:piano|guitar|ukulele|violin|cello|unplugged)\s+cover(?:\s+by[^\]]*)?\]",
    # "Cover by ..." 형식 (악기 없이 cover by만)
    r"\(cover\s+by[^)]*\)",
    r"\[cover\s+by[^\]]*\]",
    r"-\s*cover\s+by\s+.*$",
    # OST/드라마/영화 버전 수식어 (standalone)
    r"\((?:ost|drama|movie|film|anime)\s*(?:ver(?:sion)?\.?)?\)",
    r"\[(?:ost|drama|movie|film|anime)\s*(?:ver(?:sion)?\.?)?\]",
    # OST 브래킷 — 드라마/영화 제목 포함 형식 (예: [사내맞선 ost], [슬기로운 의사생활 ost])
    r"\[[^\]]+\s+ost\s*\]",
    r"\([^)]+\s+ost\s*\)",
    # 트레일링 악기 버전 (끝에 붙는 형태)
    r"-\s*(?:piano|guitar|ukulele)\s*(?:ver(?:sion)?\.?)?\s*$",
    # 한국어 악기 커버
    r"\((?:피아노|통기타|어쿠스틱|바이올린)\s*커버\)",
    r"\[(?:피아노|통기타|어쿠스틱|바이올린)\s*커버\]",
    # YouTube 가사 레이블 (채널별 표기)
    r"\[가사/lyrics\]",
    r"\[가사\]",
    r"\(가사\)",
    r"\|\s*가사\s*$",
    r"\|\s*lyrics?\s*$",
    # 한국어 파이프 구분자(ㅣ) 이후 전체 — "곡명 ㅣ커버아티스트 【cover】" 형식
    r"\s*ㅣ.*$",
    # 전각 대괄호 전체 제거 (일본어/한국어 YouTube 표기: 【cover】, 【歌ってみた】, 【나는 최강】 등)
    r"【[^】]*】",
    # 슬래시 구분자 + 커버 아티스트 (커버가수에 공백/괄호/한글 허용) — 예: / 텐코 시부키(tenko shibuki) cover
    r"\s*/\s*[^/]+?\s*(?:cover|커버)\s*$",
    # 파이프 구분자(|, ｜) + 커버 아티스트 — 예: | 시라유키 히나 cover
    r"\s*[|｜]\s*[^|｜]+?\s*(?:cover|커버)\s*$",
    # "covered by ..." 형식 (전각 괄호 밖, 대시 유무 무관) — 예: covered by 春猿火, - covered by しほ
    r"\s*[-/]?\s*covered\s+by\s+.+$",
    # 음표/방송용 이모지 — 예: 🎵, 🎶
    r"[\U0001F3B5\U0001F3B6\U0001F399\U0001F4FA▶️]",
    # 연도 + 이벤트 테마 trailing (예: - 2026 이스포츠 리그 주제가)
    r"-\s*\d{4}\s+.+$",
]
_NOISE_RE = re.compile("|".join(_NOISE_PATTERNS), re.IGNORECASE)

# 아티스트에서 피처링 제거 (영어 + 한국어). 이름의 일부(Daft Punk)나 첫 단어(With Confidence)는 제외
_FEAT_RE = re.compile(
    r"(?<=\S)\s*[(\[]?(?<![A-Za-z])(?:feat\.?|ft\.?|with|featuring|피처링)\s+.*",
    re.IGNORECASE,
)
# 다중 아티스트 구분자: GSMTC는 ";" 사용, 협업 표기는 " & " / " x " / " 및 ".
# 이름의 x(X JAPAN, Lil Nas X & …)는 제외
_MULTI_ARTIST_RE = re.compile(r"(?<=\S)(?:\s*(?:;|&|및)|\s+x(?!\s+(?:&|및|x\s)))\s+.*", re.IGNORECASE)
# 아티스트명 뒤 대체 표기 괄호 — 로마자든 한글이든 방향 무관하게 제거
# 예: 버즈(buzz), 멜로망스(melomance), 쿨(cool), maya(마야)
_ROMAN_SUFFIX_RE = re.compile(
    r"\s*\((?:[A-Za-z][A-Za-z0-9\s.]*|[가-힣][가-힣\s]*)\)\s*$"
)

# 제목에 내장된 "아티스트 - 곡명" 패턴 감지 (YouTube 채널명이 artist인 경우)
_EMBEDDED_ARTIST_RE = re.compile(r"^(.+?)\s+-\s+(.+)$")

# 문자열 끝의 "(...)" 분리용 — 검색 폴백에서 괄호 앞/안 내용을 각각 대안으로 시도할 때 사용
_TRAILING_PAREN_RE = re.compile(r"\s*\(([^)]+)\)\s*$")


def compose(text: str) -> str:
    """자음과 모음으로 풀린 한글, 따로 적힌 탁점을 한 글자로 합침 (맥에서 만든 제목). 서버는 풀린 글자로는 찾지 못함"""
    return unicodedata.normalize("NFC", text)


def compare_key(text: str) -> str:
    """비교용 문자열: 전각/반각·대소문자·기호 차이를 없앰"""
    return "".join(c for c in unicodedata.normalize("NFKC", text).lower() if c.isalnum())


def split_trailing_paren(text: str) -> tuple[str, str] | None:
    """문자열 끝의 "(...)"를 (괄호 앞부분, 괄호 안 내용)으로 분리. 없으면 None.

    검색 폴백 전용 — 원문(정규화 전)에 적용해 병기된 로마자/한글 별칭을
    대안 검색어 후보로 뽑아낸다. 예: "진주 (jinju)" -> ("진주", "jinju")
    """
    text = compose(text)
    m = _TRAILING_PAREN_RE.search(text)
    if not m:
        return None
    return text[: m.start()].strip(), m.group(1).strip()


def normalize_title(title: str) -> str:
    """검색용 제목 정규화.

    노이즈가 여러 겹으로 쌓인 경우(예: "... (음정체크) official mv")를 한 번에
    처리하도록 더 이상 지워질 게 없을 때까지 반복 적용한다 — 각 반복은 문자열을
    줄이기만 하므로 반드시 종료한다.
    """
    t = compose(title)
    prev = None
    while prev != t:
        prev = t
        t = _NOISE_RE.sub("", t)
    t = re.sub(r"\s{2,}", " ", t).strip(" -|'\"‘’“”「」『』")
    return t


def normalize_artist(artist: str) -> str:
    """검색용 아티스트명 정규화 (피처링/다중 아티스트/로마자 표기 제거)"""
    name = compose(artist).strip()
    a = _FEAT_RE.sub("", name)
    a = _MULTI_ARTIST_RE.sub("", a)
    a = _ROMAN_SUFFIX_RE.sub("", a)
    return a.strip() or name


def extract_artist_from_title(title: str) -> tuple[str, str] | None:
    """정규화된 제목에서 'artist - title' 패턴 감지 및 분리.

    YouTube 채널명이 GSMTC artist로 설정된 경우 실제 아티스트를 제목에서 추출.
    반환값: (artist, title) 또는 None
    """
    m = _EMBEDDED_ARTIST_RE.match(title.strip())
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return None


# 커버곡 제목에서 원곡 정보 추출용 패턴 (정규화 전 원본 제목에 적용)
# 패턴1: "곡명 (원곡아티스트) / 커버가수 cover" — 첫 괄호 안이 원곡 아티스트
_COVER_PAREN_RE = re.compile(r"^(.+?)\s*[\(（]([^)）]+)[\)）]\s*/")
# 패턴1b: "곡명 [원곡아티스트] / 커버가수 cover" — 패턴1과 동일 구조를 대괄호로 표기
#         (대괄호 안에 "/"가 있으면 [포니 / ツミキ]처럼 다른 의미이므로 제외)
_COVER_BRACKET_PLAIN_RE = re.compile(r"^(.+?)\s*[\[［]([^\]／/]+)[\]／]\s*/")
# 패턴2: "[일본어원제 - 원곡아티스트]" 형식의 대괄호 내부
_COVER_BRACKET_RE = re.compile(r"[\[［]([^\]］]+?)\s+-\s+([^\]］]+?)[\]］]")
# 커버 마커 (슬래시 분리 시 커버가수 측을 식별)
_COVER_MARKER_RE = re.compile(r"(cover|covered|커버)", re.IGNORECASE)
# 추출 결과 양끝에서 떼어낼 괄호/따옴표 기호 (낫표·겹낫표·각종 괄호)
_TRIM_CHARS = " 「」『』()（）[]［］\"'"


def extract_cover_source(title: str) -> tuple[str, str] | None:
    """버추얼 유튜버 등 커버곡 제목에서 (원곡아티스트, 원곡곡명) 추출.

    제목에 박힌 원곡 정보로 검색해 가사 적중률을 높이기 위함.
    예) "무희 (vaundy) / 아오쿠모 린 cover" -> ("vaundy", "무희")
        "비행정 [飛行艇 - king gnu] / 하나코 나나 cover" -> ("king gnu", "飛行艇")
        "プロポーズ / なとり【covered by kotoha】" -> ("なとり", "プロポーズ")
    반환값: (artist, title) 또는 None
    """
    raw = compose(title).strip()

    # 패턴1: "곡명 (원곡아티스트) / ..." — 첫 괄호 안을 원곡 아티스트로 간주
    m = _COVER_PAREN_RE.match(raw)
    if m:
        song = m.group(1).strip(_TRIM_CHARS)
        artist = m.group(2).strip(_TRIM_CHARS)
        if song and artist:
            return artist, song

    # 패턴1b: "곡명 [원곡아티스트] / ..." — 패턴1과 동일하되 대괄호 표기
    m = _COVER_BRACKET_PLAIN_RE.match(raw)
    if m:
        song = m.group(1).strip(_TRIM_CHARS)
        artist = m.group(2).strip(_TRIM_CHARS)
        if song and artist:
            return artist, song

    # 패턴2: "... [일본어원제 - 원곡아티스트] ..." — 대괄호 내부의 'title - artist'
    m = _COVER_BRACKET_RE.search(raw)
    if m:
        song = m.group(1).strip(_TRIM_CHARS)
        artist = m.group(2).strip(_TRIM_CHARS)
        if song and artist:
            return artist, song

    # 패턴3: "곡명 / 원곡아티스트" 슬래시 분리 — 커버 마커가 있는 쪽이 커버가수
    if "/" in raw and _COVER_MARKER_RE.search(raw):
        # 커버 마커/전각 괄호 등 노이즈를 먼저 제거한 깨끗한 제목으로 분리
        cleaned = normalize_title(raw)
        if "/" in cleaned:
            left, right = cleaned.split("/", 1)
            song = left.strip(_TRIM_CHARS)
            artist = right.strip(_TRIM_CHARS)
            if song and artist:
                return artist, song

    return None


_COVER_DETECT_RE = re.compile(r"\b(cover|covered|커버)\b", re.IGNORECASE)


def is_cover(title: str) -> bool:
    """원본 제목(정규화 전)에서 커버곡 여부 감지"""
    return bool(_COVER_DETECT_RE.search(compose(title)))


def make_search_query(artist: str, title: str) -> str:
    """가사 검색 쿼리 문자열 생성"""
    return f"{normalize_artist(artist)} {normalize_title(title)}"
