"""지침 기반 피드백 생성 + 발송 전 자동 검사(게이트).

파이프라인: (본문 실패 단락) → classify_post_type → detect_hold_reasons → build_prompt → llm(부수효과)
→ parse_feedback → run_gate → decide_disposition. 규칙은 guidelines/rules.json, 지침은 guidelines/feedback_guideline.md.
"""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .apis import Evidence
from .blog import BlogPost, BodyFetchFailed, UnsupportedSource
from .models import BlogLink, Submission

ROOT = Path(__file__).resolve().parents[1]
RULES_FILE = ROOT / "guidelines" / "rules.json"
GUIDELINE_FILE = ROOT / "guidelines" / "feedback_guideline.md"
DIVIDER = "━━━━ 아래부터 복사해서 보내세요 ━━━━"
SEND_NOW = "바로 발송 가능"
HOMEFEED = "홈판형"


def load_rules(path: Path | None = None) -> dict:
    return json.loads(Path(path or RULES_FILE).read_text(encoding="utf-8"))


def load_guideline(path: Path | None = None) -> str:
    return Path(path or GUIDELINE_FILE).read_text(encoding="utf-8")


# ---------- 입력·출력 타입 ----------
@dataclass(frozen=True)
class PostResult:
    link: BlogLink
    result: "BlogPost | BodyFetchFailed | UnsupportedSource"


@dataclass(frozen=True)
class ReviewInput:
    submission: Submission
    posts: tuple[PostResult, ...]
    evidence: dict = field(default_factory=dict)  # url → Evidence

    @property
    def fetched(self) -> list[PostResult]:
        return [p for p in self.posts if isinstance(p.result, BlogPost)]

    @property
    def failed(self) -> list[PostResult]:
        return [p for p in self.posts if not isinstance(p.result, BlogPost)]


@dataclass(frozen=True)
class Feedback:
    verdict: str
    post_type: str
    check: str
    message: str
    parse_ok: bool = True


@dataclass(frozen=True)
class GateResult:
    passed: bool
    reasons: tuple[str, ...]
    details: tuple[str, ...] = ()  # 재시도 지시용 구체 내용(예: 본문에 없는 인용 문장)


@dataclass(frozen=True)
class ReviewOutcome:
    text_for_coach: str
    disposition: str  # auto_approve | needs_review | hold
    feedback: Feedback | None
    gate: GateResult | None
    holds: tuple[str, ...]
    llm_calls: int


# ---------- 파싱 (순수) ----------
def parse_feedback(text: str) -> Feedback:
    text = (text or "").replace("\r\n", "\n").strip()
    m = re.search(r"^.*아래부터 복사해서 보내세요.*$", text, re.M)
    if not m:
        return Feedback("", "", "", text, parse_ok=False)
    memo, message = text[: m.start()], text[m.end():].strip()

    def field_of(label):
        f = re.search(rf"{label}\s*[:：]\s*(.+)", memo)
        return f.group(1).strip() if f else ""

    return Feedback(field_of("발송 판정"), field_of("글 유형"), field_of("확인할 것"), message)


# ---------- 분류·보류 (순수) ----------
def classify_post_type(rin: ReviewInput) -> str | None:
    hints = [p.link.type_hint for p in rin.posts if p.link.type_hint]
    if not hints:
        return None
    uniq = list(dict.fromkeys(hints))
    return uniq[0] if len(uniq) == 1 else "/".join(uniq)


def detect_hold_reasons(rin: ReviewInput, rules: dict) -> list[str]:
    """수강생 말에서는 모든 보류 사유, 블로그 본문에서는 body 사유(부정 클릭·블랙햇)만.

    본문의 '환불'·'보상'은 상품·뉴스 정보일 뿐 수강생 요청이 아니다 (실측 2026-12-17).
    """
    req = rin.submission.request_text or ""
    body = "\n".join(p.result.body_text for p in rin.fetched if p.result.body_text)
    body_reasons = set(rules.get("hold_body_reasons", ()))
    out = []
    for reason, pats in rules["hold_keywords"].items():
        blob = req + ("\n" + body if reason in body_reasons else "")
        if any(re.search(p, blob) for p in pats):
            out.append(reason)
    return out


# ---------- 게이트 (순수) ----------
QUOTE_RE = re.compile(r"[「‘'“\"]([^「」‘’'“”\"\n]+)[」’'”\"]")
NUM_RE = re.compile(r"\d[\d,]*")
QUESTION_HINT = re.compile(r"\?|？|궁금|알고 ?싶|(까요|나요|가요|되나요|있나요|습니까|할지|일지)\s*$")


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?。])\s+|\n", text) if s.strip()]


def count_questions(request_text: str) -> int:
    return sum(1 for s in _sentences(request_text or "") if QUESTION_HINT.search(s.strip()))


def _is_homefeed(fb: Feedback, rin: ReviewInput) -> bool:
    return HOMEFEED in (fb.post_type or "") or any(p.link.type_hint == HOMEFEED for p in rin.fetched)


def _allowed_numbers(rin: ReviewInput) -> set[int]:
    nums: set[int] = set()
    for ev in rin.evidence.values():
        if not isinstance(ev, Evidence):
            continue
        for r in ev.rows:
            for v in (r.monthly_total, r.pc_raw, r.mobile_raw, r.blog_total):
                if isinstance(v, int):
                    nums.add(v)
            if r.status == "range":
                nums.add(10)  # "<10" → "10회 미만"
    for p in rin.fetched:
        for n in NUM_RE.findall(p.result.title + "\n" + p.result.body_text):
            nums.add(int(n.replace(",", "")))
    return nums


def run_gate(fb: Feedback, rin: ReviewInput, rules: dict) -> GateResult:
    reasons: list[str] = []
    details: list[str] = []
    msg = fb.message
    if not fb.parse_ok:
        reasons.append("parse_failed")

    for ph in rules["banned_phrases"]:
        if ph.lower() in msg.lower():
            reasons.append(f"banned_phrase:{ph}")
    for s in _sentences(msg):
        if re.search(r"(?<![A-Za-z])AI(?![A-Za-z])|인공지능", s) and not any(c in s for c in rules["ai_allowed_context"]):
            reasons.append("ai_mention")
            details.append(f"'AI' 언급 금지(AI 활용 표시 안내만 예외) — 이 문장을 AI 없이 다시 쓸 것: {s.strip()}")
            break
    if "**" in msg:
        reasons.append("banned_symbol:**")
    for line in msg.split("\n"):
        t = line.strip()
        if t.startswith("#"):
            reasons.append("banned_symbol:#")
        if t.startswith(">"):
            reasons.append("banned_symbol:>")
        if t.count("|") >= 2:
            reasons.append("banned_symbol:|")
    bodies = "".join(_squash(p.result.title + p.result.body_text + "".join(p.result.links)) for p in rin.fetched)
    # 본문 원문을 그대로 옮긴 인용 안의 표현은 코치의 말이 아니므로 보장 표현 검사에서 뺀다
    own_words = QUOTE_RE.sub(lambda m: "" if _squash(m.group(1)) in bodies else m.group(0), msg)
    for pat in rules["guarantee_patterns"]:
        m = re.search(pat, own_words)
        if m:
            reasons.append(f"guarantee:{m.group(0)}")

    L = rules["length"]
    n_posts = max(1, len(rin.fetched))
    hi = (L["max_homefeed"] if _is_homefeed(fb, rin) else L["max"]) + L["extra_per_additional_post"] * (n_posts - 1)
    if not (L["min"] <= len(msg) <= hi):
        reasons.append(f"length:{len(msg)}(허용 {L['min']}~{hi})")

    idx = [msg.find(k) for k in ("🎯 1.", "🔍 2.", "🚀 3.")]
    if -1 in idx or idx != sorted(idx):
        reasons.append("section_order")

    if _is_homefeed(fb, rin):
        if not all(k in msg for k in ("공감형", "궁금증형", "경험형")):
            reasons.append("homefeed_titles_missing")
        if "새 도입부" not in msg:
            reasons.append("homefeed_intro_missing")
        if "이탈" not in msg:
            reasons.append("homefeed_exit_missing")
        if "대표 사진" not in msg:
            reasons.append("homefeed_photo_missing")

    missing = [q.strip() for q in QUOTE_RE.findall(msg)
               if len(q.strip()) >= rules["quote_min_chars"] and _squash(q) not in bodies]
    if missing:
        reasons.append("quote_not_in_body")
        details.extend(f"본문에 없는 인용(따옴표를 빼거나 『』로 바꾸거나 본문 원문 그대로 고칠 것): {q}"
                       for q in dict.fromkeys(missing))

    allowed = _allowed_numbers(rin)
    for s in _sentences(msg):
        if "검색" not in s and "문서" not in s:
            continue
        for n in NUM_RE.findall(s):
            v = int(n.replace(",", ""))
            if v >= 10 and v not in allowed:
                reasons.append(f"unverified_number:{v}")

    nq = count_questions(rin.submission.request_text)
    if nq:
        answers = len(re.findall(r"^\s*Q\d+\s*[.)]", msg, re.M))
        if "말씀해주신 질문" not in msg or answers < nq:
            reasons.append("question_unanswered")

    name = rin.submission.student_name
    if name:
        rest = msg.replace(f"{name}님", "")
        others = [x for x in re.findall(r"([가-힣]{2,4})님", rest)
                  if not any(x.endswith(e) or x == e for e in rules["name_exclusions"])]
        if others or f"{name}님" not in msg:
            reasons.append("name_mismatch")

    reasons = list(dict.fromkeys(reasons))
    return GateResult(not reasons, tuple(reasons), tuple(details))


def decide_disposition(fb: Feedback | None, gate: GateResult | None, holds) -> str:
    if holds or (fb and "보류" in fb.verdict):
        return "hold"
    if fb is None or gate is None or not gate.passed or fb.verdict != SEND_NOW:
        return "needs_review"
    return "auto_approve"


# ---------- 프롬프트 (순수) ----------
def _post_section(i: int, pr: PostResult, ev: Evidence | None) -> str:
    p: BlogPost = pr.result
    lines = [f"[글 {i}] 수강생이 적은 유형: {pr.link.type_hint or '없음'} | 주소: {pr.link.url}",
             f"제목: {p.title}", f"작성일: {p.published} | 이미지 {p.image_count}장 | 쇼핑커넥트 상품 카드 {p.product_count}개 | 본문 링크 {len(p.links)}개"]
    for n in getattr(p, "notices", ()):
        lines.append(f"네이버 자동 안내(글 맨 위): {n}")
    if p.links:
        lines.append("본문 링크: " + ", ".join(p.links[:10]))
    lines.append("본문:")
    body, used = [], 0
    for b in p.blocks:
        t = {"image": f"(사진) {b.text}", "product": f"(쇼핑커넥트 상품 카드) {b.text} → {b.src}"}.get(b.kind, f"({b.kind}) {b.text}")
        used += len(t)
        if used > 7000:
            body.append("(이하 생략)")
            break
        body.append(t)
    lines += body
    if ev is not None:
        lines.append("검색 근거표 (조회 시각 " + (ev.checked_at or "?") + "):")
        for r in ev.rows:
            vol = r.monthly_total if r.monthly_total is not None else f"PC {r.pc_raw} / 모바일 {r.mobile_raw}"
            src = "제목에서 만든 후보" if r.source == "title_ngram" else "검색광고가 반환한 실제 연관 검색어"
            lines.append(f"- {r.keyword}: 월간 검색량 {vol} ({r.status}), 광고 경쟁도 {r.ad_competition}, "
                         f"블로그 문서 수 {r.blog_total}, 출처 {src}")
        if ev.warnings:
            lines.append("근거 경고: " + ", ".join(ev.warnings))
    return "\n".join(lines)


def build_prompt(rin: ReviewInput, guideline: str, rules: dict, retry_reasons=()) -> str:
    s = rin.submission
    L = rules["length"]
    n = max(1, len(rin.fetched))
    homefeed = any(p.link.type_hint == HOMEFEED for p in rin.fetched)
    hi = (L["max_homefeed"] if homefeed else L["max"]) + L["extra_per_additional_post"] * (n - 1)
    nq = count_questions(s.request_text)
    posts = "\n\n".join(_post_section(i + 1, pr, rin.evidence.get(pr.link.url)) for i, pr in enumerate(rin.fetched))
    failed = "\n".join(f"- {p.link.url} ({getattr(p.result, 'reason', '')})" for p in rin.failed) or "없음"
    contract = f"""
## 출력 규칙 (자동 검사 기준 — 반드시 지킬 것)
- 출력은 아래 형식만. 앞뒤 설명·인사말·코드블록 금지.
[코치 메모]
발송 판정: 바로 발송 가능 / 확인 후 발송 / 발송 보류 중 하나
글 유형: (글마다 판단한 유형)
확인할 것: (없으면 없음)

{DIVIDER}

(발송본)
- 발송본 이름 표기는 반드시 "{s.student_name}님" 하나만. 다른 사람 이름+님 금지.
- 발송본 섹션 제목은 정확히 "🎯 1. 총평 및 현재 상태 진단", "🔍 2. 핵심 부문별 상세 진단", "🚀 3. 지금 해야 할 일" 순서.
- 수강생 질문이 {nq}개 있다. {"'말씀해주신 질문' 문단을 두고 각 답을 Q1. Q2. 처럼 줄 맨 앞에 번호를 붙여 모두 답할 것." if nq else "질문 문단은 생략."}
- 따옴표(「」 '' "" ‘’ “”)는 글 속 원문을 그대로 옮길 때만 쓴다. 인용은 「 」로 감싸고 한 글자도 바꾸지 말 것.
- 강조할 낱말, 권장 문구(예: 수수료 안내 문구), 고친 예시, 흐름 이름은 따옴표 대신 『』로 감싸거나 따옴표 없이 쓸 것. 고친 예시 문장은 "수정 후:" 뒤에 쓸 것.
- 검색량·문서 수 숫자는 아래 '검색 근거표'에 있는 값만 그대로 쓸 것. 근거표에 없는 수치·정책·효과를 만들지 말 것. "< 10"은 "10회 미만"으로.
- 월간 검색량과 광고 경쟁도, 블로그 문서 수는 서로 다른 지표다. 광고 경쟁도를 블로그 경쟁이라 부르지 말 것.
- 홈판형 글이 있으면 그 글에 다음 라벨을 그대로 쓸 것: "공감형:", "궁금증형:", "경험형:", "새 도입부:", "이탈 지점:", "대표 사진:".
- 발송본 분량: 공백 포함 {L['min']}~{hi}자.
- 별표(**), 우물정(#), 표(|), 인용 기호(>) 금지. 줄바꿈과 "-", 이모지만.
- 사진은 볼 수 없다. 사진 내용을 평가하지 말고 필요하면 코치 메모 '확인할 것'에만 적는다. 사진을 보지 못한 것만으로 '확인 후 발송'으로 정하지 말 것(홈판형 글은 대표 사진이 핵심이므로 예외).
- '확인 후 발송'은 코치가 실제로 확인해야 바뀌는 사안(다른 사람 블로그 의심, 노출 급감 호소, 불러오지 못한 글, 링크 종류 판단 불가 등)에만 쓴다.
- 불러오지 못한 글은 발송본에서 언급하지 말고 코치 메모 '확인할 것'에만 적을 것. 이 경우 발송 판정은 "확인 후 발송".
"""
    retry = ""
    if retry_reasons:
        retry = ("\n## 직전 출력이 자동 검사에서 실패했다. 아래 사유를 모두 고쳐 처음부터 다시 쓸 것\n"
                 + "\n".join(f"- {r}" for r in retry_reasons) + "\n")
    return f"""{guideline}
{contract}
## 이번 과제
- 수강생 이름: {s.student_name}
- 과제: {s.week}주차 {s.task_title}
- 수강생이 남긴 요청·질문:
{s.request_text or '(없음)'}
- 불러오지 못한 글:
{failed}

{posts}
{retry}"""


# ---------- 오케스트레이터 ----------
def compose_for_coach(fb: Feedback, disposition: str, gate: GateResult, holds, rin: ReviewInput, rules: dict) -> str:
    checks = [] if fb.check in ("", "없음") else [fb.check]
    checks += [f"자동 검사 미통과: {', '.join(gate.reasons)}"] if not gate.passed else []
    checks += [f"불러오지 못한 글: {p.link.url} ({getattr(p.result, 'reason', '')})" for p in rin.failed]
    checks += [f"보류 사유 감지: {', '.join(holds)}"] if holds else []
    verdict = {"auto_approve": SEND_NOW, "needs_review": "확인 후 발송", "hold": "발송 보류"}[disposition]
    memo = [ "[코치 메모]", f"발송 판정: {verdict}", f"글 유형: {fb.post_type or '미확인'}",
             f"확인할 것: {' / '.join(checks) if checks else '없음'}"]
    if disposition == "hold":
        memo.append(rules["hold_banner"])
    return "\n".join(memo) + f"\n\n{DIVIDER}\n\n" + fb.message


def review_submission(rin: ReviewInput, llm, rules: dict, guideline: str, max_retries: int = 2) -> ReviewOutcome:
    if not rin.fetched:
        return ReviewOutcome(rules["fetch_fail_notice"], "needs_review", None, None, (), 0)
    holds = tuple(detect_hold_reasons(rin, rules))
    reasons: tuple[str, ...] = ()
    fb = gate = None
    calls = 0
    for _ in range(max_retries + 1):
        text = llm(build_prompt(rin, guideline, rules, reasons))
        calls += 1
        fb = parse_feedback(text)
        gate = run_gate(fb, rin, rules)
        if gate.passed:
            break
        reasons = gate.reasons + gate.details
    disposition = decide_disposition(fb, gate, holds)
    if disposition == "auto_approve" and rin.failed:
        disposition = "needs_review"
    return ReviewOutcome(compose_for_coach(fb, disposition, gate, holds, rin, rules), disposition, fb, gate, holds, calls)
