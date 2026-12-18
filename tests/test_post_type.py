from lms_review.blog import Block, BlogPost
from lms_review.post_type import HOMEFEED, SEARCH, SHOPPING, judge_blog_post, judge_post_type


def post(title, first=(), headings=0, products=0, links=(), notices=(), targets=()):
    blocks = tuple(Block("text", t) for t in first) + tuple(Block("heading", f"소제목{i}") for i in range(headings)) \
        + tuple(Block("product", f"상품{i}", "https://brandconnect.naver.com/affiliates/x") for i in range(products))
    return BlogPost("b", "1", title, blocks, (), tuple(links), "", tuple(notices), tuple(targets))


def test_t25_label_wins():
    j = judge_blog_post("홈판형", post("2027 근로장려금 신청 방법 총정리", headings=6))
    assert j.post_type == HOMEFEED and j.basis == "수강생 입력"


def test_t25_shopping_signals():
    assert judge_blog_post(None, post("원룸 가습기", products=2)).post_type == SHOPPING
    assert judge_blog_post(None, post("가습기", notices=["이 글에는 쇼핑 커넥트 상품이 포함되어 있으며, 상품 판매 시 크리에이터는 수수료를 받습니다."])).post_type == SHOPPING
    assert judge_blog_post(None, post("가습기", links=["https://naver.me/x"], targets=[("https://naver.me/x", "쇼핑커넥트")])).post_type == SHOPPING
    assert judge_blog_post(None, post("가습기 고르는 법", links=["https://naver.me/x"], targets=[("https://naver.me/x", "기타")])).post_type != SHOPPING


def test_t25_search_vs_home():
    s = judge_blog_post(None, post("2027년 실업급여, 퇴사일에 따라 상한·하한액 확인하는 법", ["결론부터 말씀드리면 상한액은 바뀝니다."], headings=9))
    assert s.post_type == SEARCH and "코드 판정" in s.basis
    h = judge_blog_post(None, post("연말 시상식 방불케 한 결혼식… 미녀 톱스타 총출동, 하객룩 어땠길래?"))
    assert h.post_type == HOMEFEED
    q = judge_blog_post(None, post("\"카니발 계약 취소합니다\" 결국 이걸 샀더니"))
    assert q.post_type == HOMEFEED


def test_t25_unsure_and_medical_tears():
    u = judge_blog_post(None, post("하정우 결혼식 고현정 하객룩 총 1억 원 육박? 김태리 올블랙 패션과 비교해 보니"))
    assert u.post_type is None and "본문을 보고 정하고" in u.basis
    assert judge_blog_post(None, post("겨울철 찬바람 눈물 원인, 안구건조증 증상 및 해결 방법")).post_type != HOMEFEED
