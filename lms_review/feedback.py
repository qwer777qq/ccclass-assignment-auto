"""지침 기반 피드백 생성 + 발송 전 자동 검사(게이트).

파이프라인: (본문 실패 단락) → classify_post_type → detect_hold_reasons → build_prompt → llm(부수효과)
→ parse_feedback → run_gate → decide_disposition. 규칙은 guidelines/rules.json, 지침은 guidelines/feedback_guideline.md.
"""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .apis import Evidence
from .blog import BlogPost, BodyFetchFailed, UnsupportedSource, classify_link
from .models import BlogLink, Submission
from .post_type import judge_blog_post

ROOT = Path(__file__).resolve().parents[1]
RULES_FILE = ROOT / "guidelines" / "rules.json"
GUIDELINE_FILE = ROOT / "guidelines" / "feedback_guideline.md"
CURRICULUM_FILE = ROOT / "guidelines" / "curriculum.md"
CURRICULUM_PRIORITY = ("## 교안 기준 (지수 대표님 강의, 최우선)\n"
                       "아래 교안 기준이 이 지침과 일반 블로그 상식보다 우선한다. 교안과 어긋나거나 교안에 없는 방식을 권하지 않는다. "
                       "지적과 제안은 해당 주차 교안의 기준·용어로 쓰고, 교안에 기준이 없는 부분은 지침을 따른다.\n")
DIVIDER = "━━━━ 아래부터 복사해서 보내세요 ━━━━"
SEND_NOW = "바로 발송 가능"
HOMEFEED = "홈판형"


def load_rules(path: Path | None = None) -> dict:
    return json.loads(Path(path or RULES_FILE).read_text(encoding="utf-8"))


def load_guideline(path: Path | None = None, curriculum: Path | None = None) -> str:
    """피드백 지침 + 교안 기준(guidelines/curriculum.md). 교안 파일이 없으면 지침만."""
    text = Path(path or GUIDELINE_FILE).read_text(encoding="utf-8")
    cur = Path(curriculum or CURRICULUM_FILE)
    if cur.exists():
        text += "\n\n" + CURRICULUM_PRIORITY + "\n" + cur.read_text(encoding="utf-8")
    return text


def load_style_examples(rules: dict) -> list[str]:
    out = []
    for rel in rules.get("style_examples", ()):
        f = RULES_FILE.parent / rel
        if f.exists():
            out.append(f.read_text(encoding="utf-8").strip())
    return out


def measure_length(msg: str) -> int:
    """공백 정리 후 글자 수(빈 줄·줄 앞뒤 공백 제외) — LMS 화면 문단 간격과 무관하게 잰다."""
    return len(re.sub(r"\s*\n\s*", "\n", msg or "").strip())


def length_limits(rules: dict, n_posts: int, n_questions: int) -> tuple[int, int]:
    L = rules["length"]
    hi = L["max"] + L["extra_per_additional_post"] * (max(1, n_posts) - 1) + L.get("extra_per_question", 0) * n_questions
    return L["min"], min(hi, L.get("max_total", hi))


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
    answers: tuple[str, ...] = ()  # 메모 "질문 답변:" — 질문 답을 담은 2번 섹션 소제목들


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
    # LLM이 구분선을 두 번 쓴 경우 발송본 맨 앞의 중복 구분선을 지운다 (실측 7459)
    message = re.sub(r"^(?:.*아래부터 복사해서 보내세요.*\n?\s*)+", "", message).strip()

    def field_of(label):
        f = re.search(rf"{label}\s*[:：]\s*(.+)", memo)
        return f.group(1).strip() if f else ""

    answers = tuple(a.strip() for a in re.split(r"\s*/\s*", field_of("질문 답변")) if a.strip())
    return Feedback(field_of("발송 판정"), field_of("글 유형"), field_of("확인할 것"), message, answers=answers)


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
# 본문 인용으로 보는 따옴표: 「」 “” "" ''. ‘’는 나연님처럼 제안 문구용이라 검사하지 않는다.
QUOTE_RE = re.compile(r"[「'“\"]([^「」'“”\"\n]+)[」'”\"]")
# 문장 속 빈칸처럼 쓰인 괄호: "(직접 느낀 수압) 같은", "(…상황)을"
SUGGESTION_RE = re.compile(r"‘([^‘’\n]+)’")
VAGUE_SUGGESTION_RE = re.compile(r"총정리|정리|흐름|완벽\s?가이드|A\s?to\s?Z|모든\s?것", re.I)
# ‘총정리’를 빼고 / ‘정리’ 대신 처럼 빼라고 가리키는 인용은 제안 문구가 아니다
REMOVAL_AFTER_RE = re.compile(r"^\s*(?:을|를|은|는|이|가|라는\s*말을|이라는\s*말을)?\s*(?:빼|지우|삭제|없애|대신)")
PLACEHOLDER_PAREN_RE = re.compile(r"(?:(?<=\s)|^)\([^()\n]*[가-힣][^()\n]*\)\s?(?:을|를|이|가|은|는|도|과|와|으로|로|같은|처럼|이라고|라고)(?![가-힣])")
NUM_RE = re.compile(r"\d[\d,]*")
QUESTION_HINT = re.compile(r"\?|？|궁금|알고 ?싶|(까요|나요|가요|되나요|있나요|습니까|할지|일지)\s*$")


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?。])\s+|\n", text) if s.strip()]


def count_questions(request_text: str) -> int:
    return sum(1 for s in _sentences(request_text or "") if QUESTION_HINT.search(s.strip()))


def _is_homefeed(fb: Feedback, rin: ReviewInput) -> bool:
    return HOMEFEED in (fb.post_type or "") or any(judge_blog_post(p.link.type_hint, p.result).post_type == HOMEFEED
                                                   for p in rin.fetched)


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


# ---------- 강조 표시 (순수) ----------
# 나연님 실제 피드백: 1건에 본문 굵게 약 3개, 밑줄 약 1개(72건 실측). 발송본에는 [[굵게]], {{밑줄}}로 표시하고
# LMS HTML에서 <strong>, <u>로 바꾼다. 코치용 글(.txt)과 검사에는 표시를 뺀 글을 쓴다.
BOLD_RE = re.compile(r"\[\[([^\[\]\n{}]+?)\]\]")
UNDERLINE_RE = re.compile(r"\{\{([^{}\n\[\]]+?)\}\}")
EMPH_MAX_BOLD = 5
EMPH_MAX_UNDERLINE = 2
EMPH_MAX_LEN = 25


def plain_message(msg: str) -> str:
    return UNDERLINE_RE.sub(r"\1", BOLD_RE.sub(r"\1", msg or ""))


def emphasis_problems(msg: str) -> list[str]:
    bolds, unders = BOLD_RE.findall(msg or ""), UNDERLINE_RE.findall(msg or "")
    rest = UNDERLINE_RE.sub("", BOLD_RE.sub("", msg or ""))
    out = []
    if any(t in rest for t in ("[[", "]]", "{{", "}}")):
        out.append("강조 표시 [[ ]] 또는 {{ }}가 짝이 맞지 않는다. 여는 표시와 닫는 표시를 한 줄 안에서 짝지을 것")
    if len(bolds) > EMPH_MAX_BOLD:
        out.append(f"굵게 [[ ]]가 {len(bolds)}개다. {EMPH_MAX_BOLD}개 이하로 줄일 것")
    if len(unders) > EMPH_MAX_UNDERLINE:
        out.append(f"밑줄 {{{{ }}}}이 {len(unders)}개다. {EMPH_MAX_UNDERLINE}개 이하로 줄일 것")
    for t in bolds + unders:
        if len(t) > EMPH_MAX_LEN:
            out.append(f"강조 구절이 너무 길다({len(t)}자): {t} — {EMPH_MAX_LEN}자 이하 핵심 구절만 감쌀 것")
    return out


def run_gate(fb: Feedback, rin: ReviewInput, rules: dict) -> GateResult:
    reasons: list[str] = []
    details: list[str] = []
    emph = emphasis_problems(fb.message)
    if emph:
        reasons.append("emphasis_markup")
        details.extend(emph)
    msg = plain_message(fb.message)
    if not fb.parse_ok:
        reasons.append("parse_failed")
    if re.search(r"아래부터 복사해서 보내세요|\[코치 메모\]|^\s*(발송 판정|확인할 것|질문 답변)\s*[:：]", msg, re.M):
        reasons.append("memo_leak")
        details.append("발송본 안에 코치 메모·구분선이 들어갔다. 발송본에는 학생에게 보낼 글만 쓸 것")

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

    nq = count_questions(rin.submission.request_text)
    lo, hi = length_limits(rules, len(rin.fetched), nq)
    n = measure_length(msg)
    if not (lo <= n <= hi):
        reasons.append(f"length:{n}(허용 {lo}~{hi})")
        details.append(f"발송본 분량 {n}자 → {lo}~{hi}자로 맞출 것")

    titles = rules["section_titles"]
    idx = [msg.find(k) for k in titles]
    if -1 in idx or idx != sorted(idx):
        reasons.append("section_order")
    sec3 = msg.find(titles[-1])
    marks = [msg.find(m, max(sec3, 0)) for m in rules["action_marks"]]
    if sec3 < 0 or -1 in marks or marks != sorted(marks):
        reasons.append("action_items")

    name = rin.submission.student_name
    if name and not msg.lstrip().startswith(f"{name}님,"):
        reasons.append("opening")

    if _is_homefeed(fb, rin):
        if "도입" not in msg:
            reasons.append("homefeed_intro_missing")
        if "대표 사진" not in msg:
            reasons.append("homefeed_photo_missing")

    for sm in SUGGESTION_RE.finditer(msg):
        sug = sm.group(1)
        if REMOVAL_AFTER_RE.match(msg[sm.end():sm.end() + 12]):
            continue
        if VAGUE_SUGGESTION_RE.search(sug):
            reasons.append("vague_suggestion")
            details.append(f"제안 문구에 목적이 안 보이는 말(총정리·정리·흐름 등)이 있다 — 비교형·행동유도형 등 목적이 보이게 다시 쓸 것: ‘{sug}’")
    for m in PLACEHOLDER_PAREN_RE.finditer(QUOTE_RE.sub("", msg)):
        reasons.append("placeholder_paren")
        details.append(f"괄호로 빈칸을 남기지 말 것 — ‘ ’로 감싼 예시 문장으로 바꿀 것: {m.group(0)}")
    missing = [q.strip() for q in QUOTE_RE.findall(msg)
               if len(q.strip()) >= rules["quote_min_chars"] and _squash(q) not in bodies]
    if missing:
        reasons.append("quote_not_in_body")
        details.extend(f"본문에 없는 인용(제안 문구면 ‘ ’로 바꾸고, 인용이면 본문 원문 그대로 고칠 것): {q}"
                       for q in dict.fromkeys(missing))

    allowed = _allowed_numbers(rin)
    for s in _sentences(msg):
        if "검색" not in s and "문서" not in s:
            continue
        for n in NUM_RE.findall(s):
            v = int(n.replace(",", ""))
            if v >= 10 and v not in allowed:
                reasons.append(f"unverified_number:{v}")

    if nq:
        lines = {l.strip() for l in msg.split("\n")}
        if len(fb.answers) < nq or any(a not in lines for a in fb.answers):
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


COACH_CHECK_REQUEST = re.compile(r"확인해\s*주세요|봐\s*주세요|확인이\s*필요|확인\s*부탁|확인\s*후\s*(발송|보내)")


def decide_disposition(fb: Feedback | None, gate: GateResult | None, holds) -> str:
    if holds or (fb and "보류" in fb.verdict):
        return "hold"
    if fb is None or gate is None or not gate.passed or fb.verdict != SEND_NOW:
        return "needs_review"
    if COACH_CHECK_REQUEST.search(fb.check or ""):  # 메모에서 코치 확인을 요청했으면 사람이 본다 (실측 7459)
        return "needs_review"
    return "auto_approve"


# ---------- 프롬프트 (순수) ----------
def _post_section(i: int, pr: PostResult, ev: Evidence | None) -> str:
    p: BlogPost = pr.result
    tj = judge_blog_post(pr.link.type_hint, p)
    lines = [f"[글 {i}] 수강생이 적은 유형: {pr.link.type_hint or '없음'} | 주소: {pr.link.url}",
             f"유형 판정: {tj.post_type or '판단 보류'} — {tj.basis}",
             f"제목: {p.title}", f"작성일: {p.published} | 이미지 {p.image_count}장 | 쇼핑커넥트 상품 카드 {p.product_count}개 | 본문 링크 {len(p.links)}개"]
    for n in getattr(p, "notices", ()):
        lines.append(f"네이버 자동 안내(글 맨 위): {n}")
    if p.links:
        kinds = dict(getattr(p, "link_targets", ()))
        for l in p.links:
            if l not in kinds and classify_link(l) != "기타":
                kinds[l] = classify_link(l)
        lines.append("본문 링크: " + ", ".join(f"{l} (→ {kinds[l]})" if l in kinds else l for l in p.links[:10]))
    lines.append("본문:")
    lines += render_body(p.blocks)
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


BODY_PROMPT_LIMIT = 12000


def _block_line(b) -> str:
    return {"image": f"(사진) {b.text}", "product": f"(쇼핑커넥트 상품 카드) {b.text} → {b.src}"}.get(b.kind, f"({b.kind}) {b.text}")


def render_body(blocks, limit: int = BODY_PROMPT_LIMIT) -> list[str]:
    """본문 블록을 프롬프트 줄로. 한도를 넘으면 글자 수를 밝혀 생략하되 상품 카드는 끝까지 남긴다."""
    out, used, cut = [], 0, 0
    for b in blocks:
        t = _block_line(b)
        if cut or used + len(t) > limit:
            if b.kind == "product":
                out.append(t)
            else:
                cut += len(b.text)
            continue
        used += len(t)
        out.append(t)
    if cut:
        out.append(f"(프롬프트 분량 때문에 본문 약 {cut}자를 여기서 줄였다. 수강생 글은 끝까지 정상 수집됐고 상품 카드는 모두 위에 있다. 본문이 빠졌다고 판단하지 말 것)")
    return out


def build_prompt(rin: ReviewInput, guideline: str, rules: dict, retry_reasons=()) -> str:
    s = rin.submission
    nq = count_questions(s.request_text)
    lo, hi = length_limits(rules, len(rin.fetched), nq)
    L = rules["length"]
    target = L.get("target", 800) + L.get("target_per_additional_post", 100) * (max(1, len(rin.fetched)) - 1) \
        + L.get("target_per_question", 150) * nq
    target = min(target, L.get("target_max", target))
    homefeed = any(judge_blog_post(p.link.type_hint, p.result).post_type == HOMEFEED for p in rin.fetched)
    t1, t2, t3 = rules["section_titles"]
    m1, m2, m3 = rules["action_marks"]
    posts = "\n\n".join(_post_section(i + 1, pr, rin.evidence.get(pr.link.url)) for i, pr in enumerate(rin.fetched))
    failed = "\n".join(f"- {p.link.url} ({getattr(p.result, 'reason', '')})" for p in rin.failed) or "없음"
    examples = "\n\n".join(f"### 예시 {i + 1}\n{e}" for i, e in enumerate(load_style_examples(rules)))
    q_rule = (f"- 수강생 질문이 {nq}개 있다. 첫 문장 다음에 '문의하신 ○○도 함께 안내드립니다'처럼 짧게 알리고, "
              f"2번 섹션 안에 질문마다 짧은 소제목 한 줄을 두어 답할 것. 그 소제목들을 코치 메모 '질문 답변:'에 / 로 나눠 그대로 적을 것."
              if nq else "- 수강생 질문이 없다. 코치 메모 '질문 답변:' 줄은 쓰지 말 것.")
    contract = f"""
## 문체·형식 — 나연님 실제 발송 스타일 (위 지침보다 이 규칙이 우선)
아래 '나연님 실제 피드백 예시'와 같은 길이·말투·구성으로 쓴다. 지침의 분량(2,000~3,000자)·이모지 섹션 제목·수정 전/후 표 형식은 쓰지 않는다.
- 첫 줄은 "{s.student_name}님," 으로 시작해 글 주제와 잘한 점을 한두 문장으로 말한다. '안녕하세요'·'코치팀입니다' 인사 없음.
- 섹션 제목은 정확히 이 순서로 한 줄씩: "{t1}" → "{t2}" → "{t3}". 이모지 붙이지 말 것.
- 1번: 두세 문장 총평.
- 2번: 짧은 소제목(명사구 한 줄) 2~3개, 소제목마다 짧은 문단 1~2개. 글이 여러 편이면 묶어서 말한다.
- 3번: "{m1}", "{m2}", "{m3}" 세 줄. 한 줄에 한 문장, 바로 할 수 있는 행동.
- 마지막 한 문장으로 강점을 짚어 응원한다.
{q_rule}
- 검색량·문서 수 숫자는 쓰지 않는다. 아래 검색 근거는 키워드 판단에만 쓴다. 근거 없는 수치·정책·효과를 만들지 말 것.
- 글 속 원문을 그대로 옮길 때만 「 」 또는 “ ”를 쓰고 한 글자도 바꾸지 말 것. 제안하는 제목·문구 예시는 ‘ ’로 감싼다. 학생이 채울 내용을 괄호 빈칸으로 남기지 말고(예: '(직접 느낀 수압) 같은 경험' 금지) ‘샤워기 수압이 약해 처음엔 아쉬웠다’처럼 예시 문장으로 적고, 실제 겪은 대로 바꿔 쓰라고 덧붙인다(수강생 경험을 사실처럼 지어내지 말 것).
- 'AI'는 'AI가 정리했어도 발행 전 공식 안내를 확인해 주세요'처럼 발행 전 확인이나 AI 활용 표시 안내에만 쓴다.
{"- 홈판형 글이 있다: 도입(첫 부분)과 대표 사진에 대해 각각 한 문장씩 꼭 말할 것." if homefeed else ""}
- 글마다 '유형 판정'을 따르고 그 유형의 기준으로만 평가한다. '판단 보류'면 본문을 보고 정하고, 코치 메모 '글 유형'에 근거를 짧게 적는다.
  · 검색형: 메인키워드가 제목 앞쪽에 있는지(메인키워드+서브키워드+후킹문구), 검색하는 사람이 있는 키워드인지(근거표의 검색량을 보되 숫자는 쓰지 말 것), 도입부에 결론이 먼저 있는지, 소제목으로 답을 찾기 쉬운지, 내부링크(함께 보면 좋은 글).
  · 홈판형: 소재의 시의성(지금 올릴 이유), 제목이 사실에 2차 해석(결과+감정+궁금증)을 붙였는지, 첫 화면에서 무슨 이야기인지 바로 보이는지, 대표 사진(썸네일), 사실 확인과 사진 저작권, 댓글을 부르는 마무리. 검색 키워드·검색량 잣대로 평가하지 말 것.
  · 쇼핑커넥트형: 반드시 검색형으로 썼는지, 공정위 안내(상단 이미지 또는 네이버 자동 안내), 누구에게 필요한 상품인지, 비교·장단점, 직접 써 본 경험, 상품 카드 위치(10개 이하, 관련 상품만).
- 제목·문구를 제안할 때는 목적을 하나 정해 그 목적이 바로 보이게 쓴다. 검색형은 비교형(‘A와 B, 무엇이 다를까’)·문제해결형·행동유도형(‘신청 전 꼭 확인할 3가지’), 홈판형은 반전형·의외성형·변화형·공감형(교안, 결과+감정+궁금증의 2차 해석), 쇼핑커넥트형은 추천대상형·비교형·행동유도형 중에서 고른다. ‘총정리’, ‘정리’, ‘흐름’, ‘완벽 가이드’처럼 목적이 안 보이는 말은 제안에 넣지 말 것.
- 교안 기준을 모두 나열하지 말고, 이 글에서 가장 중요한 것 2~3개만 골라 짚는다(분량 한도 유지).
- 지적과 제안은 위 '교안 기준'의 기준과 용어(예: 메인키워드·서브키워드·후킹문구, 도입부 결론 먼저, 내부링크, 2차 해석)로 쓰고, 교안과 다른 방법을 권하지 않는다. 교안 출처 표기(슬라이드 번호)는 쓰지 않는다.
- 칭찬도 '흐름이 좋다', '잘 정리했다'처럼 뭉뚱그리지 말고 무엇이 어떻게 좋은지 구체적으로 쓴다.
- 쇼핑커넥트 글은 '네이버 자동 안내(글 맨 위)'가 있으면 수수료 안내가 된 것으로 본다.
- 발송본 분량: 빈 줄을 뺀 글자 수 {lo}~{hi}자. 목표 분량 약 {target}자(나연님 실제 피드백 길이).
- 별표(**), 우물정(#), 표(|), 인용 기호(>), 이모지 섹션 제목 금지.
- 강조(나연님 실제 피드백처럼): 2번 섹션 문단마다 가장 중요한 구절 하나를 [[ ]]로 감싼다(굵게, 전체 2~5개). 꼭 해야 할 행동 하나를 {{ }}로 감싼다(밑줄, 0~2개). 한 구절은 25자 이하. 소제목·섹션 제목·‘ ’ 인용 안에는 쓰지 않는다. 예: 검색형은 [[환급금 조회 방법]]을 중심으로 구성하셨습니다. 앞부분에 {{조회 시기별 확인 방법}}을 두세 줄로 요약해 주세요.
- 사진은 볼 수 없다. 사진 내용을 평가하지 말고 필요하면 코치 메모 '확인할 것'에만 적는다. 사진을 보지 못한 것만으로 '확인 후 발송'으로 정하지 말 것(홈판형 글은 대표 사진이 핵심이므로 예외).
- 수강생은 블로그를 여러 개 운영할 수 있다. 블로그 주소가 서로 다른 것만으로 '확인 후 발송'으로 정하지 말 것.
- '확인 후 발송'은 코치가 실제로 확인해야 바뀌는 사안(노출 급감 호소, 불러오지 못한 글, 링크 종류 판단 불가 등)에만 쓴다.
- 불러오지 못한 글은 발송본에서 언급하지 말고 코치 메모 '확인할 것'에만 적을 것. 이 경우 발송 판정은 "확인 후 발송".

## 출력 형식 (이것만 출력. 앞뒤 설명·코드블록 금지)
[코치 메모]
발송 판정: 바로 발송 가능 / 확인 후 발송 / 발송 보류 중 하나
글 유형: (글마다 판단한 유형)
확인할 것: (없으면 없음)
{"질문 답변: (질문 답을 담은 소제목들을 / 로)" if nq else ""}

{DIVIDER}

(발송본)

## 나연님 실제 피드백 예시 (형식·길이·말투만 참고. 내용은 이번 글에 맞게 새로 쓸 것)
{examples}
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
    return "\n".join(memo) + f"\n\n{DIVIDER}\n\n" + plain_message(fb.message)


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
