"""Tests for scv/promote/20261216-cameron-champ-lms-collect-pending (TESTS.md T1~T15)."""
import json
from datetime import date
from pathlib import Path

import pytest

from lms_review.collect import (
    NoActiveRider,
    collect_pending,
    exclude_processed,
    filter_pending,
    normalize_submission,
    parse_submit_content,
    select_active_rider,
    select_blog_tasks,
)
from lms_review.config import LmsConfig, MissingConfig, load_lms_config
from lms_review.lms_client import LmsClient, LoginFailed
from lms_review.models import Rider, Submission, Task

FIX = Path(__file__).parent / "fixtures" / "lms"
SECRET_PW = "s3cret-PW!"
SECRET_ID = "coach@example.com"
ENV = {"LMS_LOGIN_ID": SECRET_ID, "LMS_PASSWORD": SECRET_PW}


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def riders():
    return [Rider.from_api(r) for p in load("challenges.json")["products"] for r in p["riders"]]


def tasks():
    return [Task.from_api(t) for t in load("rider_task_week2.json")["tasks"]]


def raw_subs():
    return load("submissions_task59.json")["submissions"]


def sc(text):
    return json.dumps({"text": text, "file": []}, ensure_ascii=False)


# ---------- fake HTTP ----------
class FakeResponse:
    def __init__(self, status=200, body=None, html=None):
        self.status_code = status
        if html is not None:
            self.text = html
            self.headers = {"content-type": "text/html; charset=UTF-8"}
        else:
            self.text = json.dumps(body, ensure_ascii=False)
            self.headers = {"content-type": "application/json"}

    def json(self):
        return json.loads(self.text)


class FakeTransport:
    """Routes by API path suffix. `routes[path]` = list of responses (popped) or one response."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def request(self, method, url, **kw):
        path = url.split("/api/qrssaw002/1/")[1].split("?")[0]
        self.calls.append({"method": method, "path": path, **kw})
        r = self.routes[path]
        if callable(r):
            return r(kw)
        if isinstance(r, list):
            return r.pop(0) if len(r) > 1 else r[0]
        return r


LOGIN_OK = FakeResponse(body={"success": "관리자(님) 환영합니다.", "code": "sess-abc"})


def full_routes():
    tasks_empty = {"tasks": []}
    return {
        "login": LOGIN_OK,
        "challenges": FakeResponse(body=load("challenges.json")),
        "challenges/rider-task": [FakeResponse(body=tasks_empty), FakeResponse(body=tasks_empty),
                                  FakeResponse(body=load("rider_task_week2.json")),
                                  FakeResponse(body=tasks_empty), FakeResponse(body=tasks_empty),
                                  FakeResponse(body=tasks_empty)],
        "challenges/rider-task-submission": lambda kw: FakeResponse(
            body=load("submissions_task59.json") if kw["params"]["task_id"] == "59"
            else {"students": [], "submissions": [], "statistics": {}}),
    }


def cfg():
    return load_lms_config(ENV)


# ---------- T1, T2 ----------
def test_t1_missing_config_names_only():
    with pytest.raises(MissingConfig) as e:
        load_lms_config({"LMS_LOGIN_ID": SECRET_ID})
    assert "LMS_PASSWORD" in str(e.value)
    assert SECRET_ID not in str(e.value)


def test_t2_config_repr_hides_password():
    c = cfg()
    assert isinstance(c, LmsConfig)
    assert SECRET_PW not in repr(c) and SECRET_PW not in str(c)


# ---------- T3 ----------
def test_t3_select_active_rider():
    assert select_active_rider(riders(), date(2026, 12, 16)).title == "16기"
    assert select_active_rider(riders(), date(2026, 12, 16), override="9").title == "17기"
    with pytest.raises(NoActiveRider):
        select_active_rider(riders(), date(2026, 11, 1))


# ---------- T4 ----------
def test_t4_select_blog_tasks():
    got = [t.id for t in select_blog_tasks(tasks(), required_only=False)]
    assert got == ["59", "61"]


def test_t4_1_required_only_by_default():
    assert [t.id for t in select_blog_tasks(tasks())] == ["59"]


def test_t4_2_url_stops_at_non_url_chars():
    links, _ = parse_submit_content(sc("https://blog.naver.com/abc(쇼핑커넥트) https://blog.naver.com/abc/123)"))
    assert [l.url for l in links] == ["https://blog.naver.com/abc", "https://blog.naver.com/abc/123"]


# ---------- T5 ----------
def test_t5_filter_pending():
    subs = [{"id": str(i), "status": s} for i, s in enumerate(
        ["검토대기", "가승인", "승인", "승인", "승인", "반려", "검토대기"])]
    assert [x["id"] for x in filter_pending(subs)] == ["0", "6"]


# ---------- T6, T7, T8 ----------
def test_t6_labeled_links_prefix():
    links, req = parse_submit_content(sc(
        "검색형 : https://blog.naver.com/aaa/111\r\n쇼핑커넥트형 : https://blog.naver.com/aaa/222"))
    assert [(l.url, l.type_hint) for l in links] == [
        ("https://blog.naver.com/aaa/111", "검색형"),
        ("https://blog.naver.com/aaa/222", "쇼핑커넥트형"),
    ]
    assert req == ""


def test_t7_labels_after_link_and_request_text():
    links, req = parse_submit_content(sc(
        "https://blog.naver.com/bbb/333 쇼핑커넥트 블로그\r\n"
        "https://m.blog.naver.com/bbb/444 검색형 블로그\r\n\r\n상품 링크 개수가 궁금합니다."))
    assert [(l.url, l.type_hint) for l in links] == [
        ("https://blog.naver.com/bbb/333", "쇼핑커넥트형"),
        ("https://m.blog.naver.com/bbb/444", "검색형"),
    ]
    assert req == "상품 링크 개수가 궁금합니다."
    links2, _ = parse_submit_content(sc("쇼핑 커넥트 https://blog.naver.com/x/1\n홈판 https://blog.naver.com/x/2"))
    assert [l.type_hint for l in links2] == ["쇼핑커넥트형", "홈판형"]


def test_t8_edge_cases():
    links, _ = parse_submit_content(sc("https://blog.naver.com/ddd/666"))
    assert links[0].type_hint is None
    links, req = parse_submit_content(sc("링크 없이 질문만 있어요"))
    assert links == [] and req == "링크 없이 질문만 있어요"
    links, req = parse_submit_content("not json https://blog.naver.com/eee/777")
    assert [l.url for l in links] == ["https://blog.naver.com/eee/777"]
    assert parse_submit_content(None) == ([], "")


# ---------- T9 ----------
def test_t9_normalize_submission():
    t = tasks()[0]
    s = normalize_submission(raw_subs()[1], t)
    assert isinstance(s, Submission)
    assert s.submission_id == "1002" and s.task_id == "59" and s.week == "2"
    assert s.task_title == t.title and s.student_name == "나수강"
    assert len(s.blog_links) == 2 and s.request_text == "상품 링크 개수가 궁금합니다."
    assert s.created_at == "2026-12-13 11:00:00"
    assert "b@example.com" not in repr(s) and not hasattr(s, "user_email")


# ---------- T9-1, T9-2 ----------
def test_t9_1_link_field_merged_and_deduped():
    raw = json.dumps({"text": "질문입니다", "link": "https://blog.naver.com/fff/888", "file": []})
    links, req = parse_submit_content(raw)
    assert [l.url for l in links] == ["https://blog.naver.com/fff/888"]
    assert req == "질문입니다"
    raw2 = json.dumps({"text": "검색형 https://m.blog.naver.com/fff/888/", "link": "https://blog.naver.com/fff/888"})
    links2, _ = parse_submit_content(raw2)
    assert len(links2) == 1 and links2[0].type_hint == "검색형"


def _task(title):
    return Task.from_api({"id": "1", "rider_id": "8", "week": "1", "title": title,
                          "task_type": "선택", "task_item": "[\"text\",\"link\"]", "deadline": ""})


def test_t9_2_task_title_type_fallback():
    raw = {"id": "9", "submit_content": json.dumps({"text": "", "link": "https://blog.naver.com/g/1"})}
    assert normalize_submission(raw, _task("3️⃣ 홈판형 블로그 (선택)")).blog_links[0].type_hint == "홈판형"
    assert normalize_submission(raw, _task("1️⃣ 검색형&홈판형&쇼핑커넥트형 블로그")).blog_links[0].type_hint is None
    raw2 = {"id": "9", "submit_content": json.dumps({"text": "검색형 https://blog.naver.com/g/1"})}
    assert normalize_submission(raw2, _task("3️⃣ 홈판형 블로그 (선택)")).blog_links[0].type_hint == "검색형"


# ---------- T10 ----------
def test_t10_exclude_processed():
    t = tasks()[0]
    subs = [normalize_submission(r, t) for r in raw_subs()]
    left = exclude_processed(subs, {"1002"})
    assert [s.submission_id for s in left] == ["1001", "1003"]


# ---------- T11, T12, T13 ----------
def test_t11_login_sets_session_and_auth():
    tr = FakeTransport({"login": LOGIN_OK, "challenges": FakeResponse(body={"products": []})})
    c = LmsClient(cfg(), transport=tr)
    c.login()
    c.get("challenges")
    get = tr.calls[-1]
    assert "PHPSESSID=sess-abc" in get["headers"]["Cookie"]
    assert all(call["headers"].get("Authorization") for call in tr.calls)


def test_t12_login_failed_hides_secrets():
    tr = FakeTransport({"login": FakeResponse(body={"success": False})})
    c = LmsClient(cfg(), transport=tr)
    with pytest.raises(LoginFailed) as e:
        c.login()
    assert SECRET_PW not in str(e.value) and SECRET_ID not in str(e.value)
    assert SECRET_PW not in repr(c)


def test_t13_relogin_once_on_expired_session():
    login_page = FakeResponse(html="<html>로그인</html>")
    tr = FakeTransport({"login": LOGIN_OK,
                        "challenges": [login_page, FakeResponse(body={"products": []})]})
    c = LmsClient(cfg(), transport=tr)
    c.login()
    assert c.get("challenges") == {"products": []}
    assert sum(1 for x in tr.calls if x["path"] == "login") == 2

    tr2 = FakeTransport({"login": LOGIN_OK, "challenges": [FakeResponse(status=401, body={}),
                                                         FakeResponse(status=401, body={})]})
    c2 = LmsClient(cfg(), transport=tr2)
    c2.login()
    with pytest.raises(LoginFailed):
        c2.get("challenges")


# ---------- T14 ----------
def test_t14_collect_uses_get_only():
    tr = FakeTransport(full_routes())
    client = LmsClient(cfg(), transport=tr)
    result = collect_pending(client, today=date(2026, 12, 16), processed_ids=set(), weeks=range(0, 6))
    methods = [(x["method"], x["path"]) for x in tr.calls]
    assert [m for m in methods if m[0] != "GET"] == [("POST", "login")]
    assert [s.submission_id for s in result] == ["1001", "1002"]  # task 59 pending only


# ---------- T14-1 ----------
def test_t14_1_week0_excluded_by_default():
    week_tasks = load("rider_task_week2.json")
    tr = FakeTransport({
        "login": LOGIN_OK,
        "challenges": FakeResponse(body=load("challenges.json")),
        "challenges/rider-task": lambda kw: FakeResponse(
            body=week_tasks if kw["params"]["week"] in (0, 1) else {"tasks": []}),
        "challenges/rider-task-submission": lambda kw: FakeResponse(
            body=load("submissions_task59.json") if kw["params"]["task_id"] == "59"
            else {"submissions": []}),
    })
    result = collect_pending(LmsClient(cfg(), transport=tr), today=date(2026, 12, 16), processed_ids=set())
    weeks_asked = [x["params"]["week"] for x in tr.calls if x["path"] == "challenges/rider-task"]
    assert 0 not in weeks_asked and 1 in weeks_asked
    assert [s.submission_id for s in result] == ["1001", "1002"]


# ---------- T15 (live) ----------
@pytest.mark.live
def test_t15_live_dry_run():
    from dotenv import dotenv_values

    env = dotenv_values(Path(__file__).parents[1] / ".env.local")
    client = LmsClient(load_lms_config(env))
    subs = collect_pending(client, today=date.today(), processed_ids=set())
    assert isinstance(subs, list)
    print(f"live pending blog submissions: {len(subs)}")
