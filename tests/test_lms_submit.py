"""Tests for scv/promote/20261216-cameron-champ-lms-submit-approve (TESTS.md T1~T14)."""
import json
import time
from pathlib import Path

import pytest

from lms_review.models import BlogLink, Submission
from lms_review.store import load_processed_ids
from lms_review.collect import exclude_processed
from lms_review import submit as S

SECRET_PW = "s3cret-PW!"
SECRET_KEY = "AKIA-SECRET-123"


def sub(i):
    return Submission(str(i), "59", "블로그 과제", "2", f"수강생{i}",
                      (BlogLink(f"https://blog.naver.com/a/{i}", None),), "", "2026-12-16",
                      task_params=(("rider_id", "8"), ("task_id", "59")))


def rr(i, disp="auto_approve", msg="안녕하세요!\n\n- 첫째 <b> & 둘째\n파이팅 ✨"):
    return S.ReviewResult(sub(i), disp, msg)


class FakeLms:
    """제출 행 상태를 들고 있는 가짜 LMS. 모든 요청을 기록."""

    def __init__(self, rows=None, on_put=None, get_fail_after_put=False):
        self.rows = rows or {}
        self.calls = []
        self.on_put = on_put
        self.get_fail_after_put = get_fail_after_put
        self.put_done = False

    def get(self, path, params=None):
        self.calls.append(("GET", path, dict(params or {})))
        if self.put_done and self.get_fail_after_put:
            raise TimeoutError()
        return {"submissions": [dict(id=int(k), **v) for k, v in self.rows.items()]}

    def put_once(self, path, payload):
        self.calls.append(("PUT", path, payload))
        self.put_done = True
        if self.on_put:
            return self.on_put(self, payload)
        r = self.rows[str(payload["id"])]
        r.update(status=payload["status"], message=payload["message"], manager_id=payload["manager_id"])
        return 200, {"success": True}

    def puts(self):
        return [c for c in self.calls if c[0] == "PUT"]


ON = S.Settings(auto_approve=True, max_approvals_per_run=5, manager_id="m7")


def pending(msg=None):
    return {"status": "검토대기", "message": msg, "manager_id": None}


def run(client, actions, log, settings=ON, queue=None):
    return S.execute_actions(client, actions, settings, log, lambda: "2026-12-17T10:00:00+09:00",
                             queue.append if queue is not None else (lambda a: None))


# T1
def test_t1_only_auto_approve_becomes_approve():
    acts = S.select_actionable([rr(1), rr(2), rr(3, "needs_review"), rr(4, "hold")])
    assert [a.kind for a in acts] == ["approve", "approve", "queue", "queue"]


# T2
def test_t2_kill_switch_queues_everything():
    acts = S.apply_run_limits(S.select_actionable([rr(1), rr(2)]), S.Settings(auto_approve=False, manager_id="m"))
    assert all(a.kind == "queue" and a.reason == "auto_approve_off" for a in acts)
    assert S.Settings.from_env({}).auto_approve is False  # 기본값 꺼짐
    assert S.Settings.from_env({"AUTO_APPROVE": "true", "LMS_MANAGER_ID": "9"}).auto_approve is True


def test_t2_missing_manager_id_queues():
    acts = S.apply_run_limits(S.select_actionable([rr(1)]), S.Settings(auto_approve=True, manager_id=""))
    assert acts[0].kind == "queue" and acts[0].reason == "manager_id_missing"


# T3
def test_t3_run_limit():
    acts = S.apply_run_limits(S.select_actionable([rr(i) for i in range(7)]),
                              S.Settings(auto_approve=True, max_approvals_per_run=5, manager_id="m"))
    assert [a.kind for a in acts].count("approve") == 5
    assert [a.kind for a in acts].count("defer") == 2


def test_t3_deferred_not_logged(tmp_path):
    log = tmp_path / "p.jsonl"
    acts = S.apply_run_limits(S.select_actionable([rr(1), rr(2)]),
                              S.Settings(auto_approve=True, max_approvals_per_run=1, manager_id="m7"))
    lms = FakeLms({"1": pending(), "2": pending()})
    out = run(lms, acts, log)
    assert [o.result for o in out] == [S.DONE, S.DEFERRED]
    assert load_processed_ids(log) == {"1"}  # 2번은 다음 실행에서 다시 수집


# T4
def test_t4_already_processed(tmp_path):
    lms = FakeLms({"1": {"status": "승인", "message": "<p>다른 코치</p>", "manager_id": "x"}})
    out = run(lms, [S.Action("approve", rr(1))], tmp_path / "p.jsonl")
    assert out[0].result == S.SKIPPED and out[0].reason == "already_processed"
    assert lms.puts() == []


# T5
def test_t5_feedback_exists(tmp_path):
    lms = FakeLms({"1": pending("<p>임시 저장된 피드백</p>")})
    out = run(lms, [S.Action("approve", rr(1))], tmp_path / "p.jsonl")
    assert out[0].reason == "feedback_exists" and lms.puts() == []


def test_t5_empty_html_is_not_feedback():
    assert S.judge_pre_check(S.Action("approve", rr(1)), pending("<p>&nbsp;</p>")).kind == "approve"


# T6
def test_t6_normal_flow(tmp_path):
    log = tmp_path / "p.jsonl"
    lms = FakeLms({"1": pending()})
    out = run(lms, [S.Action("approve", rr(1))], log)
    assert out[0].result == S.DONE
    assert len(lms.puts()) == 1
    rec = json.loads(log.read_text(encoding="utf-8"))
    assert rec["submission_id"] == "1" and rec["at"].startswith("2026-12-17") and rec["result"] == "완료"
    # 사전 GET → PUT → 사후 GET
    assert [c[0] for c in lms.calls] == ["GET", "PUT", "GET"]
    assert lms.calls[0][2] == {"rider_id": "8", "task_id": "59"}


# T7
def test_t7_unclear_result_no_retry(tmp_path):
    lms = FakeLms({"1": pending()}, on_put=lambda self, p: (0, None), get_fail_after_put=True)
    out = run(lms, [S.Action("approve", rr(1))], tmp_path / "p.jsonl")
    assert out[0].result == S.NEEDS_CHECK
    assert len(lms.puts()) == 1


# T8
def test_t8_body_mismatch(tmp_path):
    def trunc(self, p):
        self.rows["1"].update(status="승인", message=p["message"][:20], manager_id=p["manager_id"])
        return 200, {"success": True}
    lms = FakeLms({"1": pending()}, on_put=trunc)
    out = run(lms, [S.Action("approve", rr(1))], tmp_path / "p.jsonl")
    assert out[0].result == S.NEEDS_CHECK and out[0].reason == "body_mismatch"


# T9
def test_t9_put_only_approve_status(tmp_path):
    lms = FakeLms({str(i): pending() for i in range(1, 5)})
    results = [rr(1), rr(2, "needs_review"), rr(3, "hold"), rr(4)]
    out = S.run_cycle([r.submission for r in results], lambda sb: {r.submission.submission_id: r for r in results}[sb.submission_id],
                      lms, ON, tmp_path / "p.jsonl", lambda: "t")
    puts = lms.puts()
    assert {p[2]["id"] for p in puts} == {1, 4}
    assert all(p[2]["status"] == "승인" for p in puts)
    assert not any(c[0] == "DELETE" for c in lms.calls)
    with pytest.raises(ValueError):
        S.submit_and_approve(lms, S.Action("approve", rr(9, "needs_review")), "m7")
    import inspect
    assert "status" not in inspect.signature(S.submit_and_approve).parameters


# T9-1
def test_t9_1_html_conversion():
    h = S.to_lms_html("첫 문단 😃\n\n- 목록 <script>alert(1)</script> & 기호\n끝")
    assert h == ("<p>첫 문단 😃</p><p>&nbsp;</p><p>- 목록 &lt;script&gt;alert(1)&lt;/script&gt; &amp; 기호</p>"
                 "<p>끝</p>")
    assert "<script" not in h
    import re
    assert not re.search(r"<\w+\s+[^>]*=", h)  # 속성 있는 태그 없음


# T10
def test_t10_no_overwrite_of_completed(tmp_path):
    log = tmp_path / "p.jsonl"
    log.write_text(json.dumps({"submission_id": "1", "result": "완료"}, ensure_ascii=False) + "\n", encoding="utf-8")
    lms = FakeLms({"1": pending()})
    out = run(lms, [S.Action("approve", rr(1))], log)
    assert out[0].result == S.SKIPPED and lms.puts() == []
    assert log.read_text(encoding="utf-8").count("\n") == 1  # append-only, 새 행 없음


# T11
def test_t11_log_excludes_from_next_collect(tmp_path):
    log = tmp_path / "p.jsonl"
    lms = FakeLms({"1": pending(), "2": pending()})
    run(lms, [S.Action("approve", rr(1)), S.Action("approve", rr(2))], log)
    left = exclude_processed([sub(1), sub(2), sub(3)], load_processed_ids(log))
    assert [s.submission_id for s in left] == ["3"]


# T12
def test_t12_lock(tmp_path):
    lock = tmp_path / "run.lock"
    S.acquire_lock(lock, now=1000.0)
    with pytest.raises(S.AlreadyRunning):
        S.acquire_lock(lock, now=1000.0 + 600)
    S.acquire_lock(lock, now=1000.0 + 7201)  # 오래된 lock 정리 후 실행
    S.release_lock(lock)
    assert not lock.exists()


def test_t12_cli_exits_zero_when_locked(tmp_path, monkeypatch, capsys):
    from lms_review import __main__ as M
    lock = tmp_path / "run.lock"
    lock.write_text(str(time.time()), encoding="utf-8")
    monkeypatch.setattr(M, "RUN_LOCK", lock)
    assert M.main(["run"]) == 0
    assert "already running" in capsys.readouterr().out


# T13
def test_t13_orchestrator_end_to_end(tmp_path):
    subs = [sub(1), sub(2), sub(3)]
    res = {"1": rr(1), "2": rr(2, "needs_review", ""), "3": rr(3, "hold")}
    queue = []
    lms = FakeLms({"1": pending(), "2": pending(), "3": pending()})
    out = S.run_cycle(subs, lambda s: res[s.submission_id], lms, ON, tmp_path / "p.jsonl", lambda: "t", queue.append)
    assert [o.result for o in out] == [S.DONE, S.QUEUED, S.QUEUED]
    assert [a.submission_id for a in queue] == ["2", "3"]
    text = S.summarize(out)
    assert "완료 1" in text and "초안 2" in text


def test_t13_review_error_goes_to_queue(tmp_path):
    def boom(s):
        raise RuntimeError("llm down")
    out = S.run_cycle([sub(1)], boom, FakeLms({"1": pending()}), ON, tmp_path / "p.jsonl", lambda: "t")
    assert out[0].result == S.QUEUED and out[0].disposition == "needs_review"


# T14
def test_t14_no_secrets_in_records(tmp_path):
    log = tmp_path / "p.jsonl"
    lms = FakeLms({"1": pending(), "2": pending()})
    S.run_cycle([sub(1), sub(2)], lambda sb: {"1": rr(1), "2": rr(2, "hold")}[sb.submission_id], lms, ON, log, lambda: "t")
    blob = log.read_text(encoding="utf-8") + S.summarize([]) + repr(ON)
    assert SECRET_PW not in blob and SECRET_KEY not in blob


# T20 — 나연님 실제 서식: 섹션 제목 h2+strong, 2번 소제목 strong
def test_t20_coach_formatting():
    text = ("김지혜님, 두 글 모두 좋습니다.\n\n"
            "1. 총평 및 현재 상태 진단\n검색형은 환급 조회 방법을 중심으로 썼습니다.\n\n"
            "2. 핵심 부문별 상세 진단\n검색형: 제목과 가독성\n‘2027 연말정산’ 제목은 좋습니다.\n"
            "쇼핑형 키워드와 상품 연결\n상품 카드 앞에 가격을 적어 주세요.\n\n"
            "3. 지금 해야 할 일\n① 표를 넣어 보세요.\n짧게\n\n끝까지 응원합니다.")
    h = S.to_lms_html(text)
    assert "<h2><strong>1. 총평 및 현재 상태 진단</strong></h2>" in h
    assert "<h2><strong>2. 핵심 부문별 상세 진단</strong></h2>" in h
    assert "<h2><strong>3. 지금 해야 할 일</strong></h2>" in h
    assert "<p><strong>검색형: 제목과 가독성</strong></p>" in h
    assert "<p><strong>쇼핑형 키워드와 상품 연결</strong></p>" in h
    # 문장·인용·①·2번 밖의 짧은 줄은 굵게 하지 않음
    assert "<p>‘2027 연말정산’ 제목은 좋습니다.</p>" in h
    assert "<p>상품 카드 앞에 가격을 적어 주세요.</p>" in h
    assert "<p>① 표를 넣어 보세요.</p>" in h
    assert "<p>짧게</p>" in h
    assert "<p>김지혜님, 두 글 모두 좋습니다.</p>" in h
    assert h.count("<strong>") == 5


# T20-2 — 본문 강조 [[ ]] → strong, {{ }} → u, 이스케이프 유지
def test_t20_inline_emphasis():
    h = S.to_lms_html("1. 총평 및 현재 상태 진단\n검색형은 [[환급금 조회 <방법>]]을, {{표를 먼저}} 두세요. [[짝없음")
    assert "<p>검색형은 <strong>환급금 조회 &lt;방법&gt;</strong>을, <u>표를 먼저</u> 두세요. 짝없음</p>" in h
    h2 = S.to_lms_html("2. 핵심 부문별 상세 진단\n[[검색형: 제목]]")
    assert "<p><strong>검색형: 제목</strong></p>" in h2
