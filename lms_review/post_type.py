"""글 유형(검색형·홈판형·쇼핑커넥트형) 판정 — 순수 함수.

우선순위: 수강생이 적은 유형 → 쇼핑커넥트 흔적(상품 카드·제휴 링크·네이버 수수료 안내)
→ 제목·도입·소제목 신호 점수로 검색형/홈판형. 점수 차가 작으면 None(모델이 본문 보고 정함).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

SEARCH, HOMEFEED, SHOPPING = "검색형", "홈판형", "쇼핑커넥트형"

SHOP_LINK = re.compile(r"brandconnect\.naver\.com/affiliates", re.I)
SHOP_NOTICE = re.compile(r"쇼핑\s*커넥트|수수료를\s*받")

# 검색형: 정보를 찾는 사람이 쓰는 말
SEARCH_TITLE = re.compile(
    r"방법|신청|기간|일정|조건|대상|가격|비교|총정리|정리|종류|차이|예약|할인|마감|지역|순위|뜻|"
    r"기준|금액|요금|시간|위치|주차|준비물|체크리스트|리스트|확인|조회|사용처|지원금|혜택|"
    r"원인|증상|해결|사용법|하는\s?법|가능\s?여부|지급일|프로필|"
    r"\(\+|\d+가지|TOP|top")
ANSWER_FIRST = re.compile(r"결론부터|정리하면|한눈에|요약하면|핵심만|먼저 말씀|알려드릴게요|정리해\s*드릴")

# 홈판형: 장면·감정·궁금증으로 멈추게 하는 말
HOME_TITLE = re.compile(
    r"제가|저는|나는|우리\s?집|했더니|해봤|봤더니|더라|던\s|었던|ㅠ|ㅋ|!|…|\.\.\.|결국|충격|논란|근황|"
    r"사연|반전|소름|화제|난리|왜\s|이유는|알고\s?보니|못\s?참|웃음|울컥|후회|"
    r"정체|길래|어땠|이\s사람|그\s사람|방불|총출동|민낯")
QUOTE_OPEN = re.compile(r"^\s*[\"“'‘]")
GREETING = re.compile(r"^(안녕하세요|반갑습니다|오늘은|이번\s?포스팅)")


@dataclass(frozen=True)
class TypeJudgement:
    post_type: str | None   # None = 코드로 확신 못 함
    basis: str              # 코치 메모·프롬프트에 그대로 쓰는 근거
    search_score: int = 0
    home_score: int = 0


def shopping_signals(products: int, links, notices, link_kinds=()) -> list[str]:
    sig = []
    if products:
        sig.append(f"상품 카드 {products}개")
    if any(SHOP_LINK.search(l or "") for l in links) or "쇼핑커넥트" in link_kinds:
        sig.append("제휴 링크")
    if any(SHOP_NOTICE.search(n or "") for n in notices):
        sig.append("네이버 수수료 안내")
    return sig


def search_home_scores(title: str, first_lines, headings) -> tuple[int, int, list[str]]:
    s = h = 0
    why = []
    hits = SEARCH_TITLE.findall(title or "")
    if hits:
        s += min(len(hits), 3)
        why.append("제목에 정보어(" + "·".join(dict.fromkeys(hits[:3])) + ")")
    if QUOTE_OPEN.search(title or ""):
        h += 2
        why.append("제목이 대사·속마음으로 시작")
    hh = HOME_TITLE.findall(title or "")
    if hh:
        h += min(len(hh), 3)
        why.append("제목에 장면·감정어(" + "·".join(dict.fromkeys(hh[:3])) + ")")
    lead = " ".join(first_lines or ())
    if ANSWER_FIRST.search(lead):
        s += 2
        why.append("첫 부분에 바로 답")
    if len(headings or ()) >= 3:
        s += 1
        why.append(f"소제목 {len(headings)}개")
    if lead and not GREETING.search(lead.strip()) and HOME_TITLE.search(lead[:120]):
        h += 1
        why.append("도입이 장면·감정으로 시작")
    return s, h, why


def judge_post_type(label: str | None, title: str, first_lines=(), headings=(),
                    products: int = 0, links=(), notices=(), link_kinds=(), margin: int = 2) -> TypeJudgement:
    if label:
        return TypeJudgement(label, "수강생 입력")
    shop = shopping_signals(products, links, notices, link_kinds)
    if shop:
        return TypeJudgement(SHOPPING, "코드 판정: " + ", ".join(shop))
    s, h, why = search_home_scores(title, first_lines, headings)
    basis = ", ".join(why) or "뚜렷한 신호 없음"
    if s - h >= margin:
        return TypeJudgement(SEARCH, "코드 판정: " + basis, s, h)
    if h - s >= margin:
        return TypeJudgement(HOMEFEED, "코드 판정: " + basis, s, h)
    return TypeJudgement(None, "코드로 확신 못 함(" + basis + ") — 본문을 보고 정하고 근거를 메모에 적을 것", s, h)


def judge_blog_post(label: str | None, post) -> TypeJudgement:
    """BlogPost 하나의 유형 판정 (수강생 라벨 우선)."""
    return judge_post_type(
        label, post.title, post.first_lines,
        [b.text for b in post.blocks if b.kind == "heading"],
        post.product_count, post.links, getattr(post, "notices", ()),
        tuple(k for _, k in getattr(post, "link_targets", ())))
