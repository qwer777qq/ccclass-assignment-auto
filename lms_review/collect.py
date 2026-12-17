"""검토대기 블로그 과제 수집 파이프라인.

순수 단계: select_active_rider → select_blog_tasks → filter_pending → parse_submit_content
→ normalize_submission → exclude_processed. 부수효과(HTTP)는 collect_pending 입구에만.
"""
import json
import re
from datetime import date
from typing import Iterable

from .models import BlogLink, Rider, Submission, Task

PENDING = "검토대기"
BLOG_TITLE_KEYWORD = "블로그"
BLOG_ITEMS = {"text", "link"}

NAVER_BLOG_URL = re.compile(r"https?://(?:m\.)?blog\.naver\.com/[A-Za-z0-9_./?=&%#-]*", re.I)

# 변형 표기 → 표준 유형. 순서 중요(쇼핑커넥트가 '검색'보다 먼저 와도 무관하지만 명시적으로).
TYPE_PATTERNS = (
    (re.compile(r"쇼핑\s*커넥트"), "쇼핑커넥트형"),
    (re.compile(r"홈\s*판"), "홈판형"),
    (re.compile(r"검색\s*형|검색\s*블로그|검색용"), "검색형"),
)


class NoActiveRider(Exception):
    pass


# ---------- 순수 단계 ----------
def select_active_rider(riders: Iterable[Rider], today: date, override: str | None = None) -> Rider:
    riders = list(riders)
    if override:
        for r in riders:
            if r.id == str(override):
                return r
        raise NoActiveRider(f"지정한 기수 id={override} 없음")
    active = [r for r in riders if r.start_date <= today <= r.end_date]
    if not active:
        raise NoActiveRider(f"{today} 진행 중 기수 없음")
    return max(active, key=lambda r: r.start_date)


REQUIRED_TYPE = "필수"


def select_blog_tasks(tasks: Iterable[Task], required_only: bool = True) -> list[Task]:
    """블로그 과제만. 기본은 필수 과제만 — 선택 블로그 과제 설명에 '피드백 되지 않습니다',
    '주 피드백 대상이 아닙니다'라고 명시됨(16기 실측 2026-12-16)."""
    return [t for t in tasks if BLOG_TITLE_KEYWORD in t.title and BLOG_ITEMS & set(t.task_item)
            and (not required_only or t.task_type == REQUIRED_TYPE)]


def filter_pending(submissions: Iterable[dict]) -> list[dict]:
    return [s for s in submissions if s.get("status") == PENDING]


def _type_of(text: str) -> str | None:
    for pat, name in TYPE_PATTERNS:
        if pat.search(text):
            return name
    return None


def _clean_url(url: str) -> str:
    return url.rstrip(".,);]")


_POST_KEY = re.compile(r"blog\.naver\.com/([^/?#\s]+)/(\d+)", re.I)


def _post_key(url: str) -> str:
    """같은 글 판정용 키: (블로그 id, 글 번호). m. 유무·뒤 슬래시·쿼리 무시."""
    m = _POST_KEY.search(url)
    return f"{m.group(1).lower()}/{m.group(2)}" if m else url.lower().rstrip("/")


def _dedupe(links: list[BlogLink]) -> list[BlogLink]:
    seen: dict[str, int] = {}
    out: list[BlogLink] = []
    for l in links:
        k = _post_key(l.url)
        if k in seen:  # 라벨 있는 쪽을 남김
            i = seen[k]
            if out[i].type_hint is None and l.type_hint:
                out[i] = l
            continue
        seen[k] = len(out)
        out.append(l)
    return out


def parse_submit_content(raw: str | None) -> tuple[list[BlogLink], str]:
    """submit_content(JSON 문자열 {"text","link"?,"file"}) → (블로그 링크 목록, 링크 외 요청문)."""
    if not raw:
        return [], ""
    link_field = ""
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            text = data.get("text") or ""
            link_field = data.get("link") or ""
        else:
            text = str(data)
    except (ValueError, TypeError):
        text = raw
    if isinstance(link_field, list):
        link_field = "\n".join(map(str, link_field))
    links: list[BlogLink] = []
    rest: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        urls = NAVER_BLOG_URL.findall(line)
        if not urls:
            if line.strip():
                rest.append(line.strip())
            continue
        if len(urls) == 1:
            label = NAVER_BLOG_URL.sub(" ", line)
            links.append(BlogLink(_clean_url(urls[0]), _type_of(label)))
        else:  # 한 줄에 여러 링크: 각 링크 앞 구간을 라벨로
            parts = NAVER_BLOG_URL.split(line)
            for i, u in enumerate(urls):
                links.append(BlogLink(_clean_url(u), _type_of(parts[i] + " " + parts[i + 1] if i + 1 < len(parts) else parts[i])))
    links += [BlogLink(_clean_url(u), None) for u in NAVER_BLOG_URL.findall(str(link_field))]
    return _dedupe(links), "\n".join(rest)


def _task_single_type(title: str) -> str | None:
    found = {name for pat, name in TYPE_PATTERNS if pat.search(title)}
    return found.pop() if len(found) == 1 else None


def normalize_submission(raw: dict, task: Task) -> Submission:
    links, request_text = parse_submit_content(raw.get("submit_content"))
    fallback = _task_single_type(task.title)
    if fallback:
        links = [l if l.type_hint else BlogLink(l.url, fallback) for l in links]
    return Submission(
        submission_id=str(raw["id"]),
        task_id=str(raw.get("task_id") or task.id),
        task_title=task.title,
        week=str(raw.get("week") or task.week),
        student_name=raw.get("user_name") or "",
        blog_links=tuple(links),
        request_text=request_text,
        created_at=raw.get("created_at") or "",
        task_params=tuple(task.submission_params().items()),
    )


def exclude_processed(subs: Iterable[Submission], processed_ids: set[str]) -> list[Submission]:
    return [s for s in subs if s.submission_id not in processed_ids]


# ---------- 입구 어댑터 ----------
# 0주차(OT: 애드포스트 승인용 블로그 만들기 등)는 검사 대상 아님 — 2026-12-16 사용자 결정.
DEFAULT_WEEKS = range(1, 8)


def collect_pending(client, today: date, processed_ids: set[str], weeks: Iterable[int] = DEFAULT_WEEKS,
                    rider_override: str | None = None) -> list[Submission]:
    challenges = client.get("challenges")
    riders = [Rider.from_api(r) for p in challenges.get("products", []) for r in p.get("riders", [])]
    rider = select_active_rider(riders, today, rider_override)
    result: list[Submission] = []
    for week in weeks:
        body = client.get("challenges/rider-task", {"rider_id": rider.id, "week": week})
        for task in select_blog_tasks(Task.from_api(t) for t in body.get("tasks", [])):
            subs = client.get("challenges/rider-task-submission", task.submission_params())
            result.extend(normalize_submission(r, task) for r in filter_pending(subs.get("submissions", [])))
    return exclude_processed(result, processed_ids)
