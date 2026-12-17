"""블로그 제목에서 검색량 비교용 키워드 후보 추출 (순수).

형태소 분석기 없이 단순 규칙을 쓴다. 의미 판단은 검색광고가 돌려주는 실제 연관어(apis.pick_related)로 보완한다.
- 제목을 구분 기호(｜ , · : 괄호 등)로 구간을 나눈다. n-그램은 구간을 넘지 않는다.
- 조사로 끝나는 낱말은 조사를 떼고, 그 뒤에서 n-그램을 끊는다("건강을 위한" → "겨울 건강").
- 불용어·개수 표현·'~는' 수식어는 경계로 처리한다.
"""
import re

from .blog import BlogPost

COUNT_TOKEN = re.compile(r"^\d{1,3}(가지|개|단계|탄|편|위|곳|선|분|초|일|번|종|명|년|세|살|배|%)?$")
STOP_TOKENS = {
    "및", "등", "그리고", "feat", "ft", "vs", "총정리", "위한", "위해", "꼭", "전에", "전", "후", "알아야", "할", "것",
    "하는", "하기", "있는", "없는", "모든", "이런", "그", "이", "저", "더", "다", "진짜", "정말", "너무", "완벽",
}
SEGMENT_SPLIT = re.compile(r"[｜|,，·/:：()\[\]{}<>「」『』\"“”'‘’!?~…]+")
# (조사, 떼어낼 최소 낱말 길이). 긴 것부터.
PARTICLES = (("에서는", 4), ("으로는", 4), ("에서", 3), ("으로", 3), ("에게", 3), ("까지", 3), ("부터", 3),
             ("처럼", 3), ("보다", 3), ("을", 2), ("를", 2), ("와", 3), ("과", 3), ("의", 3), ("에", 3),
             ("로", 3), ("도", 3), ("만", 3), ("은", 3), ("가", 3), ("이", 4))
MAX_CANDIDATES = 8
BOUNDARY = None


def _body_keeps_whole(word: str, stem: str, body: str) -> bool:
    """본문이 낱말 전체를 주로 쓰면 조사가 아니라 낱말의 일부로 본다 (둠스데이 ≠ 둠스데+이)."""
    whole = body.count(word)
    return whole >= 2 and whole * 2 >= body.count(stem)


def _clean_token(tok: str, body: str = ""):
    """→ (정리된 낱말 | None, 뒤에서 끊을지)."""
    t = tok.strip(".-_#*")
    if not t or t.lower() in STOP_TOKENS or COUNT_TOKEN.match(t) or re.fullmatch(r"[\W_]+", t):
        return None, True
    if t.endswith("는") and len(t) >= 2:  # 수식어(~하는, 알려주는)·주제 조사 → 경계
        return None, True
    for p, min_len in PARTICLES:
        if t.endswith(p) and len(t) >= min_len and len(t) - len(p) >= 2:
            stem = t[: -len(p)]
            if _body_keeps_whole(t, stem, body):
                return t, False
            return stem, True
    return t, False


def _runs(title: str, body: str = "") -> list[list[str]]:
    runs: list[list[str]] = []
    for seg in SEGMENT_SPLIT.split(title or ""):
        cur: list[str] = []
        for tok in seg.split():
            word, cut_after = _clean_token(tok, body)
            if word is None:
                if cur:
                    runs.append(cur)
                cur = []
                continue
            cur.append(word)
            if cut_after:
                runs.append(cur)
                cur = []
        if cur:
            runs.append(cur)
    return runs


def _count(haystack: str, phrase: str) -> int:
    return haystack.count(phrase.replace(" ", ""))


GRAM_ORDER = {2: 0, 3: 1, 1: 2}  # 2어절 검색어 우선


def extract_keyword_candidates(post: BlogPost) -> list[str]:
    body = re.sub(r"\s+", "", post.body_text)
    grams: list[tuple[int, str]] = []
    for run in _runs(post.title, body):
        if len(run) == 1:
            if len(run[0]) >= 2:
                grams.append((1, run[0]))
            continue
        for n in (2, 3):
            for i in range(len(run) - n + 1):
                grams.append((n, " ".join(run[i:i + n])))
    seen, uniq = set(), []
    for n, g in grams:
        if g not in seen:
            seen.add(g)
            uniq.append((n, g))
    scored = sorted(enumerate(uniq), key=lambda x: (-_count(body, x[1][1]), GRAM_ORDER[x[1][0]], x[0]))
    return [g for _, (_, g) in scored][:MAX_CANDIDATES]
