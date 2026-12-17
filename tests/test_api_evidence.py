"""Tests for scv/promote/20261216-cameron-champ-api-fact-title-check (TESTS.md T1~T13)."""
import base64
import hashlib
import hmac
import json
import logging
from pathlib import Path

import pytest

from lms_review.apis import (
    ApiClients,
    build_evidence,
    build_query_plan,
    interpret_blog_search,
    interpret_searchad,
    load_api_config,
    sign_searchad,
)
from lms_review.blog import BlogPost, Block
from lms_review.keywords import extract_keyword_candidates

KEYS = {
    "NAVER_AD_API_KEY": "AD-KEY-1234567890",
    "NAVER_AD_SECRET_KEY": "AD-SECRET-abcdefgh",
    "NAVER_AD_CUSTOMER_ID": "7777777",
    "NAVER_HUB_CLIENT_ID": "HUB-ID-xyz987",
    "NAVER_HUB_CLIENT_SECRET": "HUB-SECRET-qwerty",
    "YOUTUBE_API_KEY": "YT-KEY-zzz555",
}


def write_env(tmp_path, d):
    p = tmp_path / ".env.local"
    p.write_text("\n".join(f"{k}={v}" for k, v in d.items()), encoding="utf-8")
    return p


# ---------- fake HTTP ----------
class Resp:
    def __init__(self, status, body):
        self.status_code = status
        self.text = json.dumps(body, ensure_ascii=False)
        self.headers = {"content-type": "application/json"}

    def json(self):
        return json.loads(self.text)


class FakeHttp:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def request(self, method, url, **kw):
        self.calls.append({"method": method, "url": url, **kw})
        return self.handler(method, url, kw)


# ---------- T1~T3 config ----------
def test_t1_reads_only_given_env_file(tmp_path, monkeypatch):
    monkeypatch.setenv("NAVER_AD_API_KEY", "FROM_PROCESS_ENV")
    cfg = load_api_config(write_env(tmp_path, KEYS))
    assert cfg.searchad.api_key == "AD-KEY-1234567890"


def test_t2_missing_provider_only_held(tmp_path):
    d = {k: v for k, v in KEYS.items() if k != "YOUTUBE_API_KEY"}
    cfg = load_api_config(write_env(tmp_path, d))
    assert cfg.status() == {"searchad": "configured", "hub": "configured", "youtube": "not_configured"}
    assert cfg.missing() == {"youtube": ["YOUTUBE_API_KEY"]}


def test_t3_repr_masks_all_values(tmp_path):
    cfg = load_api_config(write_env(tmp_path, KEYS))
    text = repr(cfg) + str(cfg) + repr(cfg.searchad) + repr(cfg.hub)
    for v in KEYS.values():
        assert v not in text and v[-4:] not in text


# ---------- T4 signature ----------
def test_t4_searchad_signature_vector():
    expected = base64.b64encode(
        hmac.new(b"test-secret", b"1700000000000.GET./keywordstool", hashlib.sha256).digest()).decode()
    assert sign_searchad("1700000000000", "GET", "/keywordstool", "test-secret") == expected


# ---------- T5~T7 interpret ----------
def test_t5_exact_numbers():
    body = {"keywordList": [{"relKeyword": "서랍정리", "monthlyPcQcCnt": 1200,
                             "monthlyMobileQcCnt": 8800, "compIdx": "중간"}]}
    [m] = interpret_searchad(200, body, ["서랍 정리"])
    assert (m.keyword, m.pc, m.mobile, m.total, m.status, m.ad_competition) == ("서랍 정리", 1200, 8800, 10000, "ok", "중간")
    assert not hasattr(m, "blog_competition")


def test_t6_range_value_kept():
    body = {"keywordList": [{"relKeyword": "희귀단어", "monthlyPcQcCnt": "< 10", "monthlyMobileQcCnt": 50}]}
    [m] = interpret_searchad(200, body, ["희귀단어"])
    assert m.pc_raw == "< 10" and m.pc is None and m.mobile == 50
    assert m.status == "range" and m.total is None


def test_t7_zero_missing_errors_distinct():
    zero = {"keywordList": [{"relKeyword": "영", "monthlyPcQcCnt": 0, "monthlyMobileQcCnt": 0}]}
    assert interpret_searchad(200, zero, ["영"])[0].status == "zero"
    missing = {"keywordList": [{"relKeyword": "다른말", "monthlyPcQcCnt": 5, "monthlyMobileQcCnt": 5}]}
    assert interpret_searchad(200, missing, ["없는말"])[0].status == "missing"
    assert interpret_searchad(401, {}, ["a"])[0].status == "auth_failed"
    assert interpret_searchad(403, {}, ["a"])[0].status == "auth_failed"
    assert interpret_searchad(429, {}, ["a"])[0].status == "rate_limited"
    assert interpret_searchad(None, None, ["a"])[0].status == "error"  # timeout
    for m in [interpret_searchad(s, b, ["a"])[0] for s, b in ((401, {}), (429, {}), (None, None))]:
        assert m.total is None and m.pc is None and m.mobile is None


def test_hub_blog_interpret():
    ok = interpret_blog_search(200, {"total": 56692992, "items": []}, "커피")
    assert (ok.query, ok.total, ok.status) == ("커피", 56692992, "ok")
    assert interpret_blog_search(401, {"error": {"errorCode": "200"}}, "커피").status == "auth_failed"
    assert interpret_blog_search(429, {}, "커피").total is None


def test_hub_text_plain_json_body(tmp_path):
    """실측 2026-12-16: API HUB 게이트웨이는 JSON 본문을 content-type text/plain 으로 보낸다."""
    class TextPlain(Resp):
        def __init__(self, status, body):
            super().__init__(status, body)
            self.headers = {"content-type": "text/plain;charset=UTF-8"}

    http = FakeHttp(lambda m, u, kw: TextPlain(200, {"total": 42, "items": []}))
    clients = ApiClients(load_api_config(write_env(tmp_path, KEYS)), http=http, cache_dir=tmp_path / "c",
                         today="2026-12-16")
    r = clients.blog_search("서랍 정리")
    assert (r.total, r.status) == (42, "ok")


# ---------- T8 plan ----------
def test_t8_plan_max_five_normalized():
    cands = ["서랍 정리", "서랍  정리", " 서랍정리 ", "수납 방법", "a", "b", "c", "d", "e"]
    plan = build_query_plan(cands)
    assert len(plan.keywords) <= 5
    assert plan.keywords[0] == "서랍 정리"
    assert sum(1 for k in plan.keywords if k.replace(" ", "") == "서랍정리") == 1


# ---------- T9 evidence ----------
def test_t9_relative_only_with_three_valid():
    two_ok = interpret_searchad(200, {"keywordList": [
        {"relKeyword": "가", "monthlyPcQcCnt": 10, "monthlyMobileQcCnt": 90},
        {"relKeyword": "나", "monthlyPcQcCnt": 100, "monthlyMobileQcCnt": 900},
        {"relKeyword": "다", "monthlyPcQcCnt": "< 10", "monthlyMobileQcCnt": 20}]}, ["가", "나", "다"])
    ev = build_evidence(two_ok, [])
    assert "insufficient_data" in ev.warnings and all(r.level is None for r in ev.rows)
    three = interpret_searchad(200, {"keywordList": [
        {"relKeyword": k, "monthlyPcQcCnt": n, "monthlyMobileQcCnt": n} for k, n in (("가", 10), ("나", 100), ("라", 1000))]},
        ["가", "나", "라"])
    ev3 = build_evidence(three, [])
    assert [r.level for r in ev3.rows] == ["낮음", "중간", "높음"]


# ---------- T10 keyword candidates ----------
def test_t10_keyword_candidates():
    body = tuple(Block("text", "서랍 정리 할 때는 서랍 정리 순서가 중요합니다.") for _ in range(3))
    post = BlogPost("b", "1", "겨울 서랍 정리 방법 5가지", body, (), ())
    c = extract_keyword_candidates(post)
    assert "서랍 정리" in c and "서랍 정리 방법" in c
    assert all(t not in c for t in ("5가지", "가지", "5"))
    assert c.index("서랍 정리") < c.index("서랍 정리 방법") or c[0] in ("서랍 정리", "서랍 정리 방법")


def test_t10_1_particles_stopwords_segments():
    post = BlogPost("b", "1", "겨울 건강을 위한 가습기 추천 전에 꼭 알아야 할 것｜초음파식·가열식·기화식 차이와 올바른 사용법",
                    (), (), ())
    c = extract_keyword_candidates(post)
    assert "가습기 추천" in c
    for junk in ("건강을 위한", "전에 꼭", "꼭 알아야", "위한 가습기", "추천 전에"):
        assert junk not in c
    assert not any("것" in x.split() or "할" in x.split() for x in c)
    assert "겨울 건강" in c  # 조사 '을' 제거
    post2 = BlogPost("b", "1", "감바스 만들기, 40년 경력 호텔 셰프가 알려주는 냉동새우가 질겨지지 않는 감바스 레시피", (), (), ())
    c2 = extract_keyword_candidates(post2)
    assert "감바스 만들기" in c2 and "감바스 레시피" in c2
    assert "만들기 40년" not in c2  # 쉼표 구간을 넘지 않음
    assert not any(x.endswith(("가", "는")) for x in c2)


def test_t10_4_keep_word_body_uses_whole():
    body = tuple(Block("text", "어벤저스 둠스데이 개봉일은 12월입니다. 둠스데이 예매는 앱에서.") for _ in range(3))
    c = extract_keyword_candidates(BlogPost("b", "1", "어벤저스 둠스데이 개봉일 한국 예매", body, (), ()))
    assert "어벤저스 둠스데이" in c
    assert not any(x.endswith("둠스데") or "둠스데 " in x for x in c)
    body2 = tuple(Block("text", "블로그 시작은 쉽습니다. 블로그 주제부터 정하세요.") for _ in range(3))
    c2 = extract_keyword_candidates(BlogPost("b", "1", "블로그를 시작하는 방법", body2, (), ()))
    assert "블로그" in c2 and "블로그를" not in c2


def test_t10_2_pick_related_keywords():
    from lms_review.apis import pick_related

    body = {"keywordList": [
        {"relKeyword": "감바스레시피", "monthlyPcQcCnt": 1230, "monthlyMobileQcCnt": 17800, "compIdx": "중간"},
        {"relKeyword": "감바스", "monthlyPcQcCnt": 5000, "monthlyMobileQcCnt": 40000, "compIdx": "높음"},
        {"relKeyword": "새우요리", "monthlyPcQcCnt": 900, "monthlyMobileQcCnt": 9000, "compIdx": "낮음"},
        {"relKeyword": "감바스소스", "monthlyPcQcCnt": "< 10", "monthlyMobileQcCnt": 30, "compIdx": "낮음"},
        {"relKeyword": "감바스만들기", "monthlyPcQcCnt": 320, "monthlyMobileQcCnt": 2510, "compIdx": "중간"},
    ]}
    rel = pick_related(200, body, ["감바스 레시피"], limit=3)
    assert [r.keyword for r in rel] == ["감바스", "감바스만들기", "감바스소스"]
    assert rel[0].total == 45000 and rel[2].status == "range"
    assert pick_related(429, {}, ["감바스 레시피"]) == []


def test_t10_3_evidence_rows_carry_source(tmp_path):
    def handler(m, u, kw):
        if "keywordstool" in u:
            return Resp(200, {"keywordList": [
                {"relKeyword": "감바스레시피", "monthlyPcQcCnt": 1230, "monthlyMobileQcCnt": 17800},
                {"relKeyword": "감바스", "monthlyPcQcCnt": 5000, "monthlyMobileQcCnt": 40000}]})
        return Resp(200, {"total": 10, "items": []})

    from lms_review.apis import gather_evidence

    clients = ApiClients(load_api_config(write_env(tmp_path, KEYS)), http=FakeHttp(handler),
                         cache_dir=tmp_path / "c", today="2026-12-16")
    ev = gather_evidence(clients, ["감바스 레시피"])
    src = {r.keyword: r.source for r in ev.rows}
    assert src == {"감바스 레시피": "title_ngram", "감바스": "verified_related_expression"}


# ---------- T11 cache ----------
def test_t11_same_day_same_keyword_cached(tmp_path):
    http = FakeHttp(lambda m, u, kw: Resp(200, {"keywordList": [
        {"relKeyword": "서랍정리", "monthlyPcQcCnt": 1, "monthlyMobileQcCnt": 2}]}))
    cfg = load_api_config(write_env(tmp_path, KEYS))
    clients = ApiClients(cfg, http=http, cache_dir=tmp_path / "cache", today="2026-12-16")
    clients.searchad(["서랍 정리"])
    clients.searchad(["서랍 정리"])
    assert len(http.calls) == 1
    clients2 = ApiClients(cfg, http=http, cache_dir=tmp_path / "cache", today="2026-12-17")
    clients2.searchad(["서랍 정리"])
    assert len(http.calls) == 2


def test_t11_errors_not_cached(tmp_path):
    http = FakeHttp(lambda m, u, kw: Resp(429, {}))
    clients = ApiClients(load_api_config(write_env(tmp_path, KEYS)), http=http, cache_dir=tmp_path / "c",
                         today="2026-12-16")
    clients.searchad(["x"])
    clients.searchad(["x"])
    assert len(http.calls) == 2


# ---------- T12 no secrets in logs ----------
def test_t12_logs_without_secrets(tmp_path, caplog):
    def handler(m, u, kw):
        if "keywordstool" in u:
            return Resp(200, {"keywordList": []})
        if "search/v1/blog" in u:
            return Resp(200, {"total": 3, "items": []})
        return Resp(200, {"items": [{"statistics": {"viewCount": "10"}}]})

    http = FakeHttp(handler)
    clients = ApiClients(load_api_config(write_env(tmp_path, KEYS)), http=http, cache_dir=tmp_path / "c",
                         today="2026-12-16")
    with caplog.at_level(logging.DEBUG):
        clients.searchad(["서랍 정리"])
        clients.blog_search("서랍 정리")
        clients.youtube_video("dQw4w9WgXcQ")
    log = caplog.text
    assert log  # 상태는 기록됨
    for v in KEYS.values():
        assert v not in log
    assert "key=" not in log and "X-Signature" not in log
    # 헤더 이름 규격 확인 (값은 로그 아님, 요청에만)
    hub = next(c for c in http.calls if "search/v1/blog" in c["url"])
    assert hub["url"].startswith("https://naverapihub.apigw.ntruss.com/search/v1/blog")
    assert hub["headers"]["X-NCP-APIGW-API-KEY-ID"] == KEYS["NAVER_HUB_CLIENT_ID"]
    sa = next(c for c in http.calls if "keywordstool" in c["url"])
    assert sa["params"]["hintKeywords"] == "서랍정리"  # SearchAd는 공백 없는 키워드
    assert {"X-Timestamp", "X-API-KEY", "X-Customer", "X-Signature"} <= set(sa["headers"])


# ---------- T13 live ----------
@pytest.mark.live
def test_t13_live_status():
    from lms_review.apis import live_status

    rows = live_status(load_api_config(Path(__file__).parents[1] / ".env.local"))
    for r in rows:
        print(r)
    assert {r["provider"] for r in rows} == {"searchad", "hub_blog", "youtube"}
    joined = json.dumps(rows, ensure_ascii=False)
    from dotenv import dotenv_values

    for v in dotenv_values(Path(__file__).parents[1] / ".env.local").values():
        if v and len(v) > 6:
            assert v not in joined and v[-4:] not in joined
