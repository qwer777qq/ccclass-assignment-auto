"""Tests for scv/promote/20261216-cameron-champ-blog-body-fetch (TESTS.md T1~T11)."""
from pathlib import Path

import pytest

from lms_review.blog import (
    BlogPost,
    BodyFetchFailed,
    UnsupportedSource,
    fetch_blog_post,
    judge_fetch_success,
    normalize_blog_url,
    parse_blog_post,
)

FIX = Path(__file__).parent / "fixtures" / "blog"
MOBILE = "https://m.blog.naver.com/abc123/223456789012"


def html(name):
    return (FIX / name).read_text(encoding="utf-8")


# ---------- T1~T4 URL ----------
def test_t1_pc_to_mobile():
    assert normalize_blog_url("https://blog.naver.com/abc123/223456789012") == MOBILE


def test_t2_postview_query():
    url = "https://blog.naver.com/PostView.naver?blogId=abc123&logNo=223456789012&redirect=Dlog"
    assert normalize_blog_url(url) == MOBILE
    assert normalize_blog_url("https://m.blog.naver.com/PostView.naver?blogId=abc123&logNo=223456789012") == MOBILE


def test_t3_mobile_whitespace_case():
    assert normalize_blog_url("  HTTPS://M.blog.naver.com/abc123/223456789012?referrerCode=0 ") == MOBILE
    assert normalize_blog_url("https://blog.naver.com/abc123/223456789012/") == MOBILE


def test_t4_unsupported():
    for u in ["https://www.youtube.com/watch?v=x", "https://cafe.naver.com/abc/1"]:
        r = normalize_blog_url(u)
        assert isinstance(r, UnsupportedSource) and r.reason == "not_naver_blog"
    r = normalize_blog_url("https://blog.naver.com/abc123")
    assert isinstance(r, UnsupportedSource) and r.reason == "no_post_id"


# ---------- T5, T6 parse ----------
def test_t5_se_one():
    p = parse_blog_post(html("se_one.html"))
    assert isinstance(p, BlogPost)
    assert p.title == "겨울 서랍 정리 방법 5가지"
    assert p.blog_id == "testblog" and p.log_no == "223456789012"
    texts = [b.text for b in p.blocks if b.kind in ("text", "heading", "quote")]
    assert texts == [
        "서랍을 열 때마다 한숨이 나왔습니다.",
        "오늘은 제가 직접 해본 정리 방법을 알려드릴게요.",
        "1. 칸막이 활용하기",
        "칸막이를 넣으면 물건이 섞이지 않습니다.",
        "다이소 칸막이를 사용했어요.",
        "버릴 물건부터 고르세요.",
        "여러분은 서랍 정리 어떻게 하시나요?",
    ]
    assert [b.kind for b in p.blocks if b.text == "1. 칸막이 활용하기"] == ["heading"]
    assert [b.kind for b in p.blocks if b.text == "버릴 물건부터 고르세요."] == ["quote"]
    assert p.image_count == 2
    assert p.images[0] == "https://postfiles.example/drawer1.jpg?type=w773"  # data-lazy-src 우선
    assert p.links == ("https://link.coupang.com/a/abc123",)
    assert p.first_lines == ("서랍을 열 때마다 한숨이 나왔습니다.", "오늘은 제가 직접 해본 정리 방법을 알려드릴게요.",
                             "1. 칸막이 활용하기", "칸막이를 넣으면 물건이 섞이지 않습니다.")
    assert "정리 전" in p.body_text and p.published == "2026. 12. 13. 10:00"


def test_t6_legacy():
    p = parse_blog_post(html("legacy.html"))
    assert p.title == "옛날 에디터로 쓴 김장 후기"
    assert p.blog_id == "oldblog" and p.log_no == "220000000001"
    assert [b.text for b in p.blocks if b.kind == "text"] == [
        "올해도 김장을 했습니다.", "배추 스무 포기를 절였어요.", "양념은 어머니 방식 그대로입니다.", "레시피 보기"]
    assert p.image_count == 1 and p.links == ("https://www.example.com/recipe",)


# ---------- T7~T9 judge ----------
def test_t7_title_only_fails():
    p = parse_blog_post(html("title_only.html"))
    r = judge_fetch_success(p, "https://m.blog.naver.com/testblog/223456789012")
    assert isinstance(r, BodyFetchFailed) and r.reason == "body_missing"


def test_t8_post_mismatch_fails():
    p = parse_blog_post(html("se_one.html"))  # log_no 223456789012
    r = judge_fetch_success(p, "https://m.blog.naver.com/testblog/111")
    assert isinstance(r, BodyFetchFailed) and r.reason == "post_mismatch"
    ok = judge_fetch_success(p, "https://m.blog.naver.com/testblog/223456789012")
    assert ok is p


def test_t9_deleted_unavailable():
    r = judge_fetch_success(parse_blog_post(html("deleted.html")), MOBILE, http_status=404)
    assert isinstance(r, BodyFetchFailed) and r.reason == "unavailable"
    r2 = judge_fetch_success(parse_blog_post(html("deleted.html")), MOBILE, http_status=200)
    assert isinstance(r2, BodyFetchFailed) and r2.reason in ("unavailable", "body_missing")


# ---------- T10 fallback ----------
def test_t10_http_then_browser_fallback():
    calls = []

    def http_fetch(url):
        calls.append("http")
        return 200, html("title_only.html")

    def browser_fetch(url):
        calls.append("browser")
        return 200, html("se_one.html")

    r = fetch_blog_post("https://blog.naver.com/testblog/223456789012", http_fetch, browser_fetch)
    assert isinstance(r, BlogPost) and r.title == "겨울 서랍 정리 방법 5가지"
    assert calls == ["http", "browser"]

    calls.clear()
    r404 = fetch_blog_post("https://blog.naver.com/testblog/223456789012",
                           lambda u: (calls.append("http") or (404, "")), browser_fetch)
    assert isinstance(r404, BodyFetchFailed) and r404.reason == "unavailable" and calls == ["http"]

    r_unsup = fetch_blog_post("https://cafe.naver.com/x/1", http_fetch, browser_fetch)
    assert isinstance(r_unsup, UnsupportedSource)


# ---------- T11 live ----------
def test_t10_1_shopping_connect_card():
    from lms_review.blog import parse_blog_post
    texts = "".join(f'<div class="se-component se-text"><p class="se-text-paragraph">문장 {i} 입니다. 충분히 긴 본문 내용.</p></div>' for i in range(4))
    html = ('<meta property="og:url" content="https://m.blog.naver.com/a/123"/>'
            '<div class="se-title-text">청소기 추천</div><div class="se-main-container">' + texts +
            '<div class="se-component se-shopping-connect se-l-default"><div class="se-component-content"><div class="se-section se-section-shopping-connect"><a class="__se_link" data-linktype="shoppingConnect" href="https://brandconnect.naver.com/affiliates/1?channelProductNo=2&amp;ac=b_ed"><div class="se-shopping-connect-content"><img alt="캐치웰 무선 청소기" class="se-shopping-connect-thumbnail-resource" src="https://shop-phinf.pstatic.net/x.jpg"/><h2 class="se-shopping-connect-title">\n  캐치웰 무선 청소기 CX PRO\n</h2><p class="se-shopping-connect-link">naver.me</p></div></a></div></div></div>' + '</div>')
    post = parse_blog_post(html)
    prods = [b for b in post.blocks if b.kind == "product"]
    assert len(prods) == 1 and prods[0].text == "캐치웰 무선 청소기 CX PRO"
    assert prods[0].src.startswith("https://brandconnect.naver.com/affiliates/1")
    assert prods[0].src in post.links
    assert post.product_count == 1
    assert post.image_count == 0  # 상품 썸네일은 본문 사진으로 세지 않음


def test_t10_2_naver_disclosure_banner():
    from lms_review.blog import parse_blog_post
    banner = "이 글에는 쇼핑 커넥트 상품이 포함되어 있으며, 상품 판매 시 크리에이터는 수수료를 받습니다."
    texts = "".join(f'<div class="se-component se-text"><p class="se-text-paragraph">문장 {i} 입니다. 충분히 긴 본문.</p></div>' for i in range(4))
    html = ('<meta property="og:url" content="https://m.blog.naver.com/a/123"/><div class="se-title-text">청소기</div>'
            f'<div class="se-line-banner"><div class="se-shopping-connect-line-banner"><p>{banner}</p></div></div>'
            '<div class="se-main-container">' + texts + '</div>')
    post = parse_blog_post(html)
    assert post.notices == (banner,)


def test_t10_3_short_link_targets():
    from lms_review.blog import BlogPost, classify_link, resolve_short_links
    assert classify_link("https://brandconnect.naver.com/affiliates/1?channelProductNo=2") == "쇼핑커넥트"
    assert classify_link("https://smartstore.naver.com/shop/products/1?x=1") == "일반 스토어 상품"
    assert classify_link("https://brand.naver.com/b/products/1") == "일반 스토어 상품"
    assert classify_link("https://www.cgv.co.kr/") == "기타"
    post = BlogPost("b", "1", "t", (), (), ("https://naver.me/AAA", "https://naver.me/BBB", "https://www.cgv.co.kr/"))
    dest = {"https://naver.me/AAA": "https://brandconnect.naver.com/affiliates/9?channelProductNo=1"}

    def head(u):
        if u == "https://naver.me/BBB":
            raise TimeoutError()
        return dest.get(u)
    out = resolve_short_links(post, head)
    targets = dict(out.link_targets)
    assert targets["https://naver.me/AAA"] == "쇼핑커넥트"
    assert targets["https://naver.me/BBB"] == "확인 못 함"
    assert "https://www.cgv.co.kr/" not in targets
    assert out.links == post.links


@pytest.mark.live
def test_t11_live_real_submissions():
    """실제 검토대기 과제 링크 5개로 본문 확보. 제목·본문은 사람이 CLI 출력으로 대조."""
    from datetime import date

    from dotenv import dotenv_values

    from lms_review.blog import requests_fetch
    from lms_review.collect import collect_pending
    from lms_review.config import load_lms_config
    from lms_review.lms_client import LmsClient

    env = dotenv_values(Path(__file__).parents[1] / ".env.local")
    subs = collect_pending(LmsClient(load_lms_config(env)), date.today(), set())
    urls = [l.url for s in subs for l in s.blog_links][:5]
    results = [fetch_blog_post(u, requests_fetch) for u in urls]
    for r in results:
        print(type(r).__name__, getattr(r, "reason", ""), len(getattr(r, "body_text", "")))
    assert len(urls) == 5
    assert sum(isinstance(r, BlogPost) for r in results) >= 4
