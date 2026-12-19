"""CLI: python -m lms_review collect --dry-run"""
import argparse
import sys
from collections import Counter
from datetime import date
from pathlib import Path

from dotenv import dotenv_values

from .collect import collect_pending
from .config import load_lms_config
from .lms_client import LmsClient
from .store import DEFAULT_LOG, load_processed_ids

ENV_FILE = Path(__file__).resolve().parents[1] / ".env.local"
RUN_LOCK = Path(__file__).resolve().parents[1] / "data" / "run.lock"


def _mask_name(name: str) -> str:
    return (name[:1] + "*" * (len(name) - 1)) if name else "?"


def cmd_collect(args) -> int:
    cfg = load_lms_config(dotenv_values(ENV_FILE))
    client = LmsClient(cfg)
    subs = collect_pending(client, today=date.today(), processed_ids=load_processed_ids(DEFAULT_LOG),
                           rider_override=args.rider or cfg.rider_override)
    by_task = Counter((s.week, s.task_title) for s in subs)
    print(f"검토대기 블로그 과제: {len(subs)}건")
    for (week, title), n in sorted(by_task.items()):
        print(f"  {week}주차 | {title} | {n}건")
    if args.verbose:
        for s in subs:
            kinds = ", ".join(l.type_hint or "유형?" for l in s.blog_links) or "링크 없음"
            print(f"  - #{s.submission_id} {_mask_name(s.student_name)} 링크 {len(s.blog_links)}개 ({kinds})"
                  f"{' +질문' if s.request_text else ''}")
    return 0


def cmd_fetch_body(args) -> int:
    from .blog import BlogPost, fetch_blog_post, playwright_fetch, requests_fetch

    r = fetch_blog_post(args.url, requests_fetch, playwright_fetch if args.browser_fallback else None)
    if not isinstance(r, BlogPost):
        print(f"실패: {type(r).__name__} reason={r.reason}")
        return 1
    print(f"제목: {r.title}")
    print(f"작성: {r.published} | 텍스트 블록 {len(r.text_blocks)}개 | 이미지 {r.image_count}개 | 링크 {len(r.links)}개 | 본문 {len(r.body_text)}자")
    print("첫 줄들:")
    for line in r.first_lines:
        print(f"  {line}")
    if args.full:
        print("---- 본문 ----")
        for b in r.blocks:
            print(f"[{b.kind}] {b.text or b.src}")
    return 0


def cmd_api_status(args) -> int:
    from .apis import load_api_config, live_status

    cfg = load_api_config(ENV_FILE)
    print("설정:", cfg.status())
    for prov, names in cfg.missing().items():
        print(f"  {prov} 누락: {', '.join(names)}")
    if not args.live:
        print("(--live 를 붙이면 공급자별 시험 호출 1회씩 — 할당량 소비)")
        return 0
    for r in live_status(cfg):
        print(f"  {r['provider']:9} | {r['checked_at']} | {r['feature']} | HTTP {r['http_status']} | {'성공' if r['ok'] else '실패'}")
    return 0


def cmd_run(args) -> int:
    from .submit import AlreadyRunning, acquire_lock, release_lock, summarize

    try:
        acquire_lock(RUN_LOCK)
    except AlreadyRunning:
        print("already running (다른 실행 진행 중) — 종료")
        return 0
    try:
        from .pipeline import run_live

        settings, outcomes = run_live(args.only, args.limit, args.dry_run)
        mode = "자동 승인 켜짐" if settings.auto_approve else "자동 승인 꺼짐(초안만)"
        print(f"[{mode}] 실행당 상한 {settings.max_approvals_per_run}")
        print(summarize(outcomes))
        return 0
    finally:
        release_lock(RUN_LOCK)


def cmd_review_batch(args) -> int:
    from .pipeline import review_batch_live

    rows = review_batch_live(args.limit, redo=args.redo)
    for sid, out in rows:
        if isinstance(out, str):
            print(f"{sid}\t{out}")
        else:
            reasons = ",".join(out.gate.reasons) if out.gate else ""
            print(f"{sid}\t{out.disposition}\tLLM {out.llm_calls}\t{reasons}")
    return 0


def cmd_review(args) -> int:
    from .pipeline import REVIEW_DIR, review_one_live

    out = review_one_live(args.submission)
    print(out.text_for_coach)
    print()
    print("==== 검사 결과 ====")
    print(f"처리 판정: {out.disposition} | 자동 검사 {'통과' if out.gate and out.gate.passed else '미통과'} | "
          f"LLM 호출 {out.llm_calls}회 | 보류 사유 {list(out.holds) or '없음'}")
    if out.gate and not out.gate.passed:
        print("미통과 사유:", ", ".join(out.gate.reasons))
    print(f"저장: {REVIEW_DIR} (LMS에는 쓰지 않음)")
    return 0


def cmd_setup(args) -> int:
    from .setup_wizard import run_setup

    code = run_setup(ENV_FILE)
    return code or cmd_doctor(args)


def cmd_doctor(args) -> int:
    from .setup_wizard import exit_code, format_checks, run_checks

    print("점검 중입니다. 1분쯤 걸릴 수 있습니다.", flush=True)
    checks = run_checks(ENV_FILE)
    print(format_checks(checks))
    return exit_code(checks)


def _use_utf8_output() -> None:
    """한글 Windows 기본(cp949) 출력에서 이모지 때문에 멈추지 않게 한다."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main(argv=None) -> int:
    _use_utf8_output()
    p = argparse.ArgumentParser(prog="lms_review")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect", help="검토대기 블로그 과제 수집 (읽기 전용)")
    c.add_argument("--dry-run", action="store_true", help="기록·쓰기 없이 출력만 (현재 collect는 항상 읽기 전용)")
    c.add_argument("--rider", help="기수 id 지정")
    c.add_argument("-v", "--verbose", action="store_true")
    c.set_defaults(fn=cmd_collect)
    f = sub.add_parser("fetch-body", help="네이버 블로그 글 본문 확보")
    f.add_argument("url")
    f.add_argument("--full", action="store_true", help="본문 블록 전체 출력")
    f.add_argument("--browser-fallback", action="store_true", help="HTTP로 본문 없으면 Playwright 재시도")
    f.set_defaults(fn=cmd_fetch_body)
    a = sub.add_parser("api-status", help="API 설정 확인 (--live: 시험 호출)")
    a.add_argument("--live", action="store_true")
    a.set_defaults(fn=cmd_api_status)
    r = sub.add_parser("review", help="검토대기 1건 피드백 생성·자동 검사 (LMS 쓰기 없음)")
    r.add_argument("--submission", help="제출 id (생략 시 모든 글을 불러온 첫 제출)")
    r.set_defaults(fn=cmd_review)
    u = sub.add_parser("run", help="수집→검토→(AUTO_APPROVE 시) 입력·승인→기록 한 바퀴")
    u.add_argument("--only", help="이 제출 id만")
    u.add_argument("--limit", type=int, default=10, help="이번 실행에서 검토할 최대 건수")
    u.add_argument("--dry-run", action="store_true", help="AUTO_APPROVE 설정과 무관하게 LMS에 쓰지 않음")
    u.set_defaults(fn=cmd_run)
    b = sub.add_parser("review-batch", help="검토대기 여러 건 검토 (LMS 쓰기 없음)")
    b.add_argument("--limit", type=int, default=5)
    b.add_argument("--redo", action="store_true", help="이미 검토한 건도 다시")
    b.set_defaults(fn=cmd_review_batch)
    sub.add_parser("setup", help="설정값 입력 (본인이 직접 입력하는 창에서)").set_defaults(fn=cmd_setup)
    sub.add_parser("doctor", help="설치·로그인·API 점검 (읽기 전용)").set_defaults(fn=cmd_doctor)
    args = p.parse_args(argv)
    from .config import MissingConfig
    try:
        return args.fn(args)
    except MissingConfig as e:
        print(f"{e}\n.env.local 파일에 위 값을 채워 주세요 (HANDOFF.md 3장 참고).", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
