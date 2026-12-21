"""LMS 피드백 입력 + 승인 (lms-submit-approve).

흐름: select_actionable → apply_run_limits → pre_check(GET) → to_lms_html → submit_and_approve(PUT 1회)
      → post_verify(GET) → build_log_record → append_record.
판정·제한·변환·확인·기록은 순수 함수. HTTP는 LmsClient 어댑터만 쓴다.
보내는 status는 상수 APPROVE_STATUS 하나뿐 — 반려·가승인·삭제는 이 모듈로 보낼 방법이 없다.
"""
import html
import json
import os
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Iterable

from .models import Submission

APPROVE_STATUS = "승인"
PENDING_STATUS = "검토대기"
SUBMISSION_PATH = "challenges/rider-task-submission"

# 처리 결과
DONE = "완료"
QUEUED = "초안"          # 코치 확인 대기(LMS에 쓰지 않음)
NEEDS_CHECK = "게시 확인 필요"
SKIPPED = "건너뜀"
DEFERRED = "다음 실행"


@dataclass(frozen=True)
class Settings:
    auto_approve: bool = False
    max_approvals_per_run: int = 5
    manager_id: str = ""

    @classmethod
    def from_env(cls, env: dict) -> "Settings":
        def _int(v, d):
            try:
                return max(0, int(v))
            except (TypeError, ValueError):
                return d
        return cls(
            auto_approve=str(env.get("AUTO_APPROVE", "false")).strip().lower() in ("1", "true", "yes", "on"),
            max_approvals_per_run=_int(env.get("MAX_APPROVALS_PER_RUN"), 5),
            manager_id=str(env.get("LMS_MANAGER_ID") or "").strip(),
        )


@dataclass(frozen=True)
class ReviewResult:
    """검토 단계 결과 중 승인 단계가 쓰는 부분."""
    submission: Submission
    disposition: str          # auto_approve | needs_review | hold
    message_text: str         # 수강생 발송본(복사 구간)
    gate_reasons: tuple = ()
    holds: tuple = ()


@dataclass(frozen=True)
class Action:
    kind: str                 # approve | queue
    result: ReviewResult
    reason: str = ""

    @property
    def submission_id(self) -> str:
        return self.result.submission.submission_id


@dataclass(frozen=True)
class Skip:
    action: Action
    reason: str               # already_processed | feedback_exists | not_found | check_failed


@dataclass(frozen=True)
class PutResult:
    http_status: int
    body: object
    sent_html: str

    @property
    def clear_success(self) -> bool:
        return self.http_status == 200 and isinstance(self.body, dict) and self.body.get("success") is not False


@dataclass(frozen=True)
class Outcome:
    submission_id: str
    result: str               # 완료 | 초안 | 게시 확인 필요 | 건너뜀 | 다음 실행
    disposition: str
    reason: str = ""


# ---------- 1·2. 대상 선정과 상한 (순수) ----------
def select_actionable(results: Iterable[ReviewResult]) -> list[Action]:
    out = []
    for r in results:
        if r.disposition == "auto_approve":
            out.append(Action("approve", r))
        else:
            out.append(Action("queue", r, r.disposition))
    return out


def apply_run_limits(actions: list[Action], settings: Settings) -> list[Action]:
    """킬스위치·관리자 ID 없음 → 승인 대신 초안. 상한 초과 → 다음 실행(defer)."""
    out, approved = [], 0
    for a in actions:
        if a.kind != "approve":
            out.append(a)
        elif not settings.auto_approve:
            out.append(replace(a, kind="queue", reason="auto_approve_off"))
        elif not settings.manager_id:
            out.append(replace(a, kind="queue", reason="manager_id_missing"))
        elif approved >= settings.max_approvals_per_run:
            out.append(replace(a, kind="defer", reason="run_limit"))
        else:
            approved += 1
            out.append(a)
    return out


# ---------- 3. 사전 확인 ----------
def _plain(message) -> str:
    text = re.sub(r"<[^>]+>", " ", message or "")
    return re.sub(r"\s+", " ", html.unescape(text).replace("\xa0", " ")).strip()


def judge_pre_check(action: Action, row: dict | None) -> Action | Skip:
    """재조회한 제출 행으로 쓰기 가능 여부 판단 (순수)."""
    if row is None:
        return Skip(action, "not_found")
    if row.get("status") != PENDING_STATUS:
        return Skip(action, "already_processed")
    if _plain(row.get("message")):
        return Skip(action, "feedback_exists")
    return action


def fetch_row(client, sub: Submission) -> dict | None:
    """같은 과제의 제출 목록을 다시 읽어 해당 제출 행을 찾는다 (읽기)."""
    body = client.get(SUBMISSION_PATH, dict(sub.task_params))
    for r in body.get("submissions", []):
        if str(r.get("id")) == sub.submission_id:
            return r
    return None


# ---------- 4. 발송본 → HTML (순수) ----------
# 나연님 실제 승인 피드백(72건) 서식: 섹션 제목 <h2><strong>, 2번 섹션 소제목 <p><strong>, 나머지 <p>.
SECTION_TITLE_RE = re.compile(r"^\s*[1-3]\.\s+\S")
_NOT_SUBHEADING_RE = re.compile(r"^\s*[①-⑨\-•·'‘“\"(]|[.!?…。:：]\s*$|[다요죠]\s*$")
SUBHEADING_MAX = 30


_BOLD = re.compile(r"\[\[([^\[\]\n{}]+?)\]\]")
_UNDER = re.compile(r"\{\{([^{}\n\[\]]+?)\}\}")


def _strip_marks(s: str) -> str:
    return _UNDER.sub(r"\1", _BOLD.sub(r"\1", s))


def _inline_marks(esc: str) -> str:
    """[[굵게]] → <strong>, {{밑줄}} → <u>. 짝이 안 맞는 표시는 지운다."""
    out = _UNDER.sub(r"<u>\1</u>", _BOLD.sub(r"<strong>\1</strong>", esc))
    for t in ("[[", "]]", "{{", "}}"):
        out = out.replace(t, "")
    return out


def _is_subheading(s: str) -> bool:
    t = s.strip()
    return 0 < len(t) <= SUBHEADING_MAX and not _NOT_SUBHEADING_RE.search(t)


def to_lms_html(text: str) -> str:
    lines = (text or "").strip("\n").split("\n")
    parts = []
    section = 0
    for line in lines:
        s = line.rstrip()
        bare = _strip_marks(s).strip()
        esc = html.escape(bare, quote=False)
        if not s.strip():
            parts.append("<p>&nbsp;</p>")
        elif SECTION_TITLE_RE.match(s):
            section = int(s.strip()[0])
            parts.append(f"<h2><strong>{esc}</strong></h2>")
        elif section == 2 and _is_subheading(bare):
            parts.append(f"<p><strong>{esc}</strong></p>")
        else:
            parts.append(f"<p>{_inline_marks(html.escape(s, quote=False))}</p>")
    return "".join(parts)


# ---------- 5. 승인 (쓰기 1회) ----------
def approve_payload(submission_id: str, manager_id: str, message_html: str) -> dict:
    return {"id": int(submission_id) if submission_id.isdigit() else submission_id,
            "status": APPROVE_STATUS, "manager_id": manager_id, "message": message_html}


def submit_and_approve(client, action: Action, manager_id: str) -> PutResult:
    if action.kind != "approve" or action.result.disposition != "auto_approve":
        raise ValueError("auto_approve 승인 행동만 쓸 수 있음")
    msg = to_lms_html(action.result.message_text)
    status, body = client.put_once(SUBMISSION_PATH, approve_payload(action.submission_id, manager_id, msg))
    return PutResult(status, body, msg)


# ---------- 6. 사후 확인 (순수) ----------
def post_verify(action: Action, put: PutResult, row: dict | None, manager_id: str) -> Outcome:
    sid, disp = action.submission_id, action.result.disposition
    if row is None:
        return Outcome(sid, NEEDS_CHECK, disp, "row_unreadable" if put.clear_success else f"put_http_{put.http_status}")
    if row.get("status") != APPROVE_STATUS:
        if row.get("status") == PENDING_STATUS and put.http_status in (400, 401, 403, 422):
            return Outcome(sid, NEEDS_CHECK, disp, f"put_rejected_{put.http_status}")
        return Outcome(sid, NEEDS_CHECK, disp, f"status_{row.get('status')}")
    if _plain(row.get("message")) != _plain(put.sent_html):
        return Outcome(sid, NEEDS_CHECK, disp, "body_mismatch")
    if manager_id and str(row.get("manager_id") or "") not in ("", str(manager_id)):
        return Outcome(sid, NEEDS_CHECK, disp, "manager_mismatch")
    return Outcome(sid, DONE, disp)


# ---------- 7. 기록 ----------
def build_log_record(o: Outcome, now_iso: str) -> dict:
    return {"submission_id": o.submission_id, "at": now_iso, "disposition": o.disposition,
            "result": o.result, "reason": o.reason}


def completed_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    ids = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec.get("result") in (DONE, NEEDS_CHECK):
            ids.add(str(rec.get("submission_id")))
    return ids


# ---------- 실행 잠금 ----------
class AlreadyRunning(Exception):
    pass


def acquire_lock(path: Path, now: float | None = None, stale_seconds: int = 7200) -> None:
    now = time.time() if now is None else now
    if path.exists():
        try:
            age = now - float(path.read_text(encoding="utf-8").strip() or 0)
        except ValueError:
            age = stale_seconds + 1
        if age <= stale_seconds:
            raise AlreadyRunning(str(path))
        path.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(str(now))


def release_lock(path: Path) -> None:
    try:
        path.unlink()
    except FileNotFoundError:
        pass


# ---------- 오케스트레이터 ----------
def execute_actions(client, actions: list[Action], settings: Settings, log_path: Path,
                    now_iso: Callable[[], str], queue_fn: Callable[[Action], None] = lambda a: None) -> list[Outcome]:
    done_before = completed_ids(log_path)
    from .store import append_record

    outcomes = []
    for a in actions:
        disp = a.result.disposition
        if a.submission_id in done_before:
            outcomes.append(Outcome(a.submission_id, SKIPPED, disp, "already_logged"))
            continue  # 기존 완료 기록 유지, 새 기록도 쓰지 않음
        if a.kind == "defer":
            outcomes.append(Outcome(a.submission_id, DEFERRED, disp, a.reason))
            continue
        if a.kind == "queue":
            queue_fn(a)
            o = Outcome(a.submission_id, QUEUED, disp, a.reason)
        else:
            try:
                checked = judge_pre_check(a, fetch_row(client, a.result.submission))
            except Exception as e:
                checked = Skip(a, f"check_failed:{type(e).__name__}")
            if isinstance(checked, Skip):
                o = Outcome(a.submission_id, SKIPPED, disp, checked.reason)
            else:
                put = submit_and_approve(client, a, settings.manager_id)
                try:
                    row = fetch_row(client, a.result.submission)
                except Exception:
                    row = None
                o = post_verify(a, put, row, settings.manager_id)
        if not o.reason.startswith("check_failed"):  # 일시 오류는 기록하지 않아 다음 실행에서 다시 시도
            append_record(build_log_record(o, now_iso()), log_path)
        outcomes.append(o)
    return outcomes


def run_cycle(subs: Iterable[Submission], review_fn: Callable[[Submission], ReviewResult], client,
              settings: Settings, log_path: Path, now_iso: Callable[[], str],
              queue_fn: Callable[[Action], None] = lambda a: None) -> list[Outcome]:
    """수집된 제출 → 검토 → 대상 선정 → 상한 → 입력·승인·기록."""
    results = []
    for s in subs:
        try:
            results.append(review_fn(s))
        except Exception as e:  # 한 건 검토 실패 → 코치 확인
            results.append(ReviewResult(s, "needs_review", "", (f"review_error:{type(e).__name__}",)))
    actions = apply_run_limits(select_actionable(results), settings)
    return execute_actions(client, actions, settings, log_path, now_iso, queue_fn)


def summarize(outcomes: list[Outcome]) -> str:
    lines = [f"{o.submission_id}\t{o.result}\t{o.disposition}\t{o.reason}" for o in outcomes]
    counts = {}
    for o in outcomes:
        counts[o.result] = counts.get(o.result, 0) + 1
    lines.append("요약: " + ", ".join(f"{k} {v}" for k, v in counts.items()) if counts else "요약: 처리할 과제 없음")
    return "\n".join(lines)
