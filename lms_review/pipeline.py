"""수집 → 본문 → 근거 → 피드백·검사를 한 제출에 대해 실행. LMS에는 쓰지 않는다(승인은 lms-submit-approve 단계)."""
import json
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path

from dotenv import dotenv_values

from .apis import ApiClients, KST, gather_evidence, load_api_config
from .blog import (BlogPost, fetch_blog_post, playwright_fetch, requests_fetch, requests_head_location,
                   resolve_short_links)
from .collect import collect_pending
from .config import load_lms_config
from .feedback import PostResult, ReviewInput, ReviewOutcome, build_prompt, load_guideline, load_rules, review_submission, plain_message
from .keywords import extract_keyword_candidates
from .lms_client import LmsClient
from .llm import claude_cli
from .models import Submission
from .store import DEFAULT_LOG, load_processed_ids

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env.local"
REVIEW_DIR = ROOT / "data" / "reviews"


def build_review_input(sub: Submission, api: ApiClients) -> ReviewInput:
    posts, evidence = [], {}
    for link in sub.blog_links:
        r = fetch_blog_post(link.url, requests_fetch, playwright_fetch)
        if isinstance(r, BlogPost):
            r = resolve_short_links(r, requests_head_location)
        posts.append(PostResult(link, r))
        if isinstance(r, BlogPost):
            evidence[link.url] = gather_evidence(api, extract_keyword_candidates(r))
    return ReviewInput(sub, tuple(posts), evidence)


def save_outcome(rin: ReviewInput, out: ReviewOutcome, prompt: str) -> Path:
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    base = REVIEW_DIR / f"{rin.submission.submission_id}"
    base.with_suffix(".txt").write_text(out.text_for_coach, encoding="utf-8")
    base.with_suffix(".prompt.txt").write_text(prompt, encoding="utf-8")
    if out.feedback and out.feedback.message:
        from .submit import to_lms_html
        base.with_suffix(".html").write_text(to_lms_html(out.feedback.message), encoding="utf-8")
    meta = {
        "submission_id": rin.submission.submission_id,
        "reviewed_at": datetime.now(KST).isoformat(timespec="seconds"),
        "disposition": out.disposition,
        "gate_passed": out.gate.passed if out.gate else None,
        "gate_reasons": list(out.gate.reasons) if out.gate else [],
        "holds": list(out.holds),
        "llm_calls": out.llm_calls,
        "posts": [{"url": p.link.url, "type_hint": p.link.type_hint, "result": type(p.result).__name__,
                   "reason": getattr(p.result, "reason", None)} for p in rin.posts],
        "evidence": {u: ev.to_dict() for u, ev in rin.evidence.items()},
        "message_chars": len(plain_message(out.feedback.message)) if out.feedback else 0,
    }
    base.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return base


def review_one_live(submission_id: str | None = None, llm=claude_cli) -> ReviewOutcome:
    env = dotenv_values(ENV_FILE)
    subs = collect_pending(LmsClient(load_lms_config(env)), date.today(), load_processed_ids(DEFAULT_LOG))
    if submission_id:
        subs = [s for s in subs if s.submission_id == str(submission_id)]
    api = ApiClients(load_api_config(ENV_FILE))
    rules, guideline = load_rules(), load_guideline()
    for sub in subs:
        if not sub.blog_links:
            continue
        rin = build_review_input(sub, api)
        if not submission_id and (rin.failed or not rin.fetched):
            continue  # 자동 선택 시 모든 글을 불러온 제출을 고른다
        out = review_submission(rin, llm, rules, guideline)
        save_outcome(rin, out, build_prompt(rin, guideline, rules))
        return out
    raise RuntimeError("검사할 제출을 찾지 못함")


def review_batch_live(limit: int = 5, llm=claude_cli, redo: bool = False) -> list[tuple[str, ReviewOutcome | str]]:
    """검토대기 제출 여러 건을 차례로 검토(LMS 쓰기 없음). 이미 data/reviews에 있는 건은 건너뜀."""
    env = dotenv_values(ENV_FILE)
    subs = collect_pending(LmsClient(load_lms_config(env)), date.today(), load_processed_ids(DEFAULT_LOG))
    api = ApiClients(load_api_config(ENV_FILE))
    rules, guideline = load_rules(), load_guideline()
    done: list[tuple[str, ReviewOutcome | str]] = []
    for sub in subs:
        if len(done) >= limit:
            break
        if not redo and (REVIEW_DIR / f"{sub.submission_id}.json").exists():
            continue
        if not sub.blog_links:
            done.append((sub.submission_id, "no_blog_link"))
            continue
        try:
            rin = build_review_input(sub, api)
            out = review_submission(rin, llm, rules, guideline)
            save_outcome(rin, out, build_prompt(rin, guideline, rules))
            done.append((sub.submission_id, out))
        except Exception as e:  # 한 건 실패가 전체를 멈추지 않게
            done.append((sub.submission_id, f"error:{type(e).__name__}"))
        print(f"[{len(done)}] {sub.submission_id}: "
              f"{done[-1][1] if isinstance(done[-1][1], str) else done[-1][1].disposition}", flush=True)
    return done


QUEUE_FILE = ROOT / "data" / "queue.jsonl"
DRYRUN_LOG = ROOT / "data" / "dryrun.jsonl"


def review_to_result(sub: Submission, api: ApiClients, llm=claude_cli, rules=None, guideline=None):
    """한 제출 검토 → 승인 단계 입력(ReviewResult). 코치용 파일은 data/reviews에 저장."""
    from .submit import ReviewResult

    rules = rules or load_rules()
    guideline = guideline or load_guideline()
    rin = build_review_input(sub, api)
    out = review_submission(rin, llm, rules, guideline)
    save_outcome(rin, out, build_prompt(rin, guideline, rules))
    msg = out.feedback.message if out.feedback else ""
    return ReviewResult(sub, out.disposition, msg, tuple(out.gate.reasons) if out.gate else (), tuple(out.holds))


def queue_for_coach(action) -> None:
    from .store import append_record

    append_record({"submission_id": action.submission_id, "at": datetime.now(KST).isoformat(timespec="seconds"),
                   "disposition": action.result.disposition, "reason": action.reason,
                   "gate_reasons": list(action.result.gate_reasons), "holds": list(action.result.holds),
                   "review_file": str(REVIEW_DIR / f"{action.submission_id}.txt")}, QUEUE_FILE)


def run_live(only: str | None = None, limit: int = 10, dry_run: bool = False, llm=claude_cli):
    """수집 → 검토 → (설정 시) 입력·승인 → 기록. AUTO_APPROVE 기본 꺼짐."""
    from dataclasses import replace as _replace
    from .submit import Settings, run_cycle

    env = dotenv_values(ENV_FILE)
    settings = Settings.from_env(env)
    if dry_run:
        settings = _replace(settings, auto_approve=False)
    client = LmsClient(load_lms_config(env))
    subs = collect_pending(client, date.today(), load_processed_ids(DEFAULT_LOG))
    if only:
        subs = [s for s in subs if s.submission_id == str(only)]
    subs = [s for s in subs if s.blog_links][:limit]
    api = ApiClients(load_api_config(ENV_FILE))
    rules, guideline = load_rules(), load_guideline()
    now = lambda: datetime.now(KST).isoformat(timespec="seconds")
    # 드라이런 기록은 따로 둔다: 실제 처리 기록에 남기면 다음 실제 실행에서 영영 제외되기 때문
    log = DRYRUN_LOG if dry_run else DEFAULT_LOG
    queue = (lambda a: None) if dry_run else queue_for_coach
    return settings, run_cycle(subs, lambda s: review_to_result(s, api, llm, rules, guideline), client,
                               settings, log, now, queue)
