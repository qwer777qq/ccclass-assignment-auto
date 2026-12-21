"""Tests for scv/promote/20261216-cameron-champ-feedback-generate-gate (TESTS.md T1~T18)."""
import json
import re
from pathlib import Path

import pytest

from lms_review.apis import Evidence, EvidenceRow
from lms_review.blog import Block, BlogPost, BodyFetchFailed
from lms_review.feedback import (
    build_prompt,
    PostResult,
    ReviewInput,
    classify_post_type,
    decide_disposition,
    detect_hold_reasons,
    load_rules,
    parse_feedback,
    review_submission,
    run_gate,
)
from lms_review.models import BlogLink, Submission

RULES = load_rules()
QUOTE = "서랍을 열 때마다 한숨이 나왔습니다."
POST = BlogPost("b", "1", "겨울 서랍 정리 방법 5가지",
                (Block("text", QUOTE), Block("text", "오늘은 제가 직접 해본 정리 방법을 알려드릴게요."),
                 Block("text", "칸막이를 넣으면 물건이 섞이지 않습니다.")), (), ())
LINK = BlogLink("https://blog.naver.com/b/1", "검색형")
EVID = Evidence((EvidenceRow("서랍 정리", 10000, 1200, 8800, "ok", "중간", 5000, None),), ())


def make_input(request_text="", hint="검색형", post=POST, name="홍길동"):
    sub = Submission("1001", "59", "1️⃣ 검색형 블로그", "2", name, (BlogLink(LINK.url, hint),), request_text, "")
    return ReviewInput(sub, (PostResult(BlogLink(LINK.url, hint), post),), {LINK.url: EVID})


MEMO = "[코치 메모]\n발송 판정: {verdict}\n글 유형: {ptype}\n확인할 것: 없음\n{answers}\n━━━━ 아래부터 복사해서 보내세요 ━━━━\n\n"
FILL = "칸막이처럼 직접 써 본 방법을 한 줄 더하면 읽는 분이 따라 하기 쉽습니다.\n"


def _measure(text):
    return len(re.sub(r"\s*\n\s*", "\n", text).strip())


def message(name="홍길동", extra="", target=800, questions=(), closing_name=None, homefeed=False, drop_action=None):
    """나연님 실제 발송 형식 (2026-12-17 사용자 결정)."""
    head = (f"{name}님, 서랍 정리를 직접 해 본 장면으로 글을 여셨네요. 읽는 분이 공감하기 좋습니다.\n\n"
            "1. 총평 및 현재 상태 진단\n"
            f"첫 문장 「{QUOTE}」처럼 직접 겪은 장면으로 시작해 공감이 잘 됩니다.\n\n"
            "2. 핵심 부문별 상세 진단\n제목과 검색 의도\n\n"
            "서랍 정리라는 핵심어가 제목 앞쪽에 있어 무엇을 다루는 글인지 분명합니다.\n")
    if homefeed:
        head += "도입부는 직접 겪은 장면 한 줄로 시작해 보세요. 대표 사진은 정리 전후가 한눈에 보이는 사진이 좋습니다.\n"
    head += extra
    qpart = "".join(f"\n{q}\n\n{q}은 한 가지씩 적용해 보시면 됩니다.\n" for q in questions)
    acts = [a for a in ("①", "②", "③") if a != drop_action]
    tail = (qpart + "\n3. 지금 해야 할 일\n" + "".join(f"{a} 소제목 아래 첫 문장에서 답을 먼저 알려주세요.\n\n" for a in acts)
            + f"직접 겪은 장면으로 여는 강점을 다음 글에도 이어가 보세요, {closing_name or name}님.\n")
    body = head
    while _measure(body + tail) < target:
        body += FILL
    return body + tail


def fb_text(verdict="바로 발송 가능", ptype="검색형", questions=(), answers=None, **kw):
    ans = answers if answers is not None else questions
    line = f"질문 답변: {' / '.join(ans)}\n" if ans else ""
    return MEMO.format(verdict=verdict, ptype=ptype, answers=line) + message(questions=questions, **kw)


def gate(text, rinput=None):
    return run_gate(parse_feedback(text), rinput or make_input(), RULES)


# ---------- T1 ----------
def test_t1_fetch_fail_short_circuits():
    calls = []
    rin = make_input(post=BodyFetchFailed(LINK.url, "body_missing"))
    out = review_submission(rin, lambda p: calls.append(p) or "", RULES, guideline="지침")
    assert out.text_for_coach == RULES["fetch_fail_notice"]
    assert calls == [] and out.disposition == "needs_review"


# ---------- T2 ----------
def test_t2_parse_memo_and_message():
    fb = parse_feedback(fb_text())
    assert (fb.verdict, fb.post_type, fb.check) == ("바로 발송 가능", "검색형", "없음")
    assert fb.message.startswith("홍길동님,")
    assert "[코치 메모]" not in fb.message and "━━━━" not in fb.message


def test_good_sample_passes():
    g = gate(fb_text())
    assert g.passed, g.reasons


# ---------- T3 ----------
@pytest.mark.parametrize("phrase", ["분석 결과", "WebPilot", "정리하자면", "도움이 되시길 바랍니다", "제공된 내용만으로는", "Action Item"])
def test_t3_banned_phrases(phrase):
    g = gate(fb_text(extra=f"{phrase} 이렇게 해보세요.\n"))
    assert not g.passed and any(phrase in r for r in g.reasons)


# ---------- T4 ----------
def test_t4_ai_only_in_disclosure_context():
    assert gate(fb_text(extra="AI 활용 사실을 글에 표시해 보세요.\n")).passed
    g = gate(fb_text(extra="AI가 판단하기로는 좋습니다.\n"))
    assert not g.passed and "ai_mention" in g.reasons


# ---------- T5 ----------
@pytest.mark.parametrize("bad", ["**굵게** 써보세요.", "# 제목", "| 표 | 칸 |", "> 인용문"])
def test_t5_banned_symbols(bad):
    g = gate(fb_text(extra=bad + "\n"))
    assert not g.passed and any(r.startswith("banned_symbol") for r in g.reasons)


def test_t5_emoji_and_dash_ok():
    assert gate(fb_text(extra="- 이모지 ✅ 와 대시 목록은 괜찮습니다.\n")).passed


# ---------- T6 ----------
def test_t6_length():
    assert not gate(fb_text(target=400)).passed
    assert gate(fb_text(target=800)).passed
    g = gate(fb_text(target=1300))
    assert not g.passed and any(r.startswith("length") for r in g.reasons)
    sub = Submission("1001", "59", "블로그", "2", "홍길동", (LINK, LINK, LINK), "", "")
    rin3 = ReviewInput(sub, tuple(PostResult(LINK, POST) for _ in range(3)), {LINK.url: EVID})
    assert run_gate(parse_feedback(fb_text(target=1250)), rin3, RULES).passed


# ---------- T7 ----------
def test_t7_section_order():
    t = fb_text()
    swapped = t.replace("1. 총평 및 현재 상태 진단", "@@").replace("3. 지금 해야 할 일", "1. 총평 및 현재 상태 진단").replace("@@", "3. 지금 해야 할 일")
    g = gate(swapped)
    assert not g.passed and "section_order" in g.reasons
    g = gate(fb_text(drop_action="③"))
    assert not g.passed and "action_items" in g.reasons
    assert "🎯" not in t and "코치팀입니다" not in t and gate(t).passed


# ---------- T8 ----------
def test_t8_homefeed_required_elements():
    rin = make_input(hint="홈판형")
    ok = fb_text(ptype="홈판형", homefeed=True)
    assert run_gate(parse_feedback(ok), rin, RULES).passed
    for marker, reason in (("도입부", "homefeed_intro_missing"), ("대표 사진", "homefeed_photo_missing")):
        g = run_gate(parse_feedback(ok.replace(marker, "다른말")), rin, RULES)
        assert reason in g.reasons


# ---------- T9 ----------
def test_t9_quote_must_exist_in_body():
    g = gate(fb_text(extra="'무릎에 좋은 운동 정리를 꼭 해보세요'라는 문장은 바꿔 주세요.\n"))
    assert not g.passed and "quote_not_in_body" in g.reasons
    assert gate(fb_text(extra="'서랍을   열 때마다 한숨이 나왔습니다.'는 좋은 시작입니다.\n")).passed  # 공백 정규화


def test_t9_2_retry_names_failed_quote():
    fake = "망설임 → 결정 이유 → 맞는 사람 흐름"
    prompts = []

    def llm(p):
        prompts.append(p)
        return fb_text(extra=f"고데기 글에 '{fake}' 만들기\n")
    rin = make_input()
    out = review_submission(rin, llm, RULES, guideline="지침")
    assert "quote_not_in_body" in out.gate.reasons
    assert len(prompts) >= 2 and fake in prompts[1]
    assert "‘ ’로 감싼다" in prompts[0]


# ---------- T10 ----------
def test_t10_numbers_must_come_from_evidence():
    g = gate(fb_text(extra="'서랍 정리'는 월간 검색량 12,000회입니다.\n"))
    assert not g.passed and "unverified_number:12000" in g.reasons


# ---------- T11 ----------
@pytest.mark.parametrize("s", ["상위 노출이 보장됩니다.", "수익이 반드시 늘어납니다."])
def test_t11_no_guarantees(s):
    assert not gate(fb_text(extra=s + "\n")).passed


# ---------- T12 ----------
def test_t12_every_question_answered():
    rin = make_input(request_text="상품 링크는 몇 개가 좋을까요?\n제목에 숫자를 넣어도 되나요?")
    ok = fb_text(questions=("상품 링크 개수", "제목 숫자"))
    assert run_gate(parse_feedback(ok), rin, RULES).passed
    g = run_gate(parse_feedback(fb_text(questions=("상품 링크 개수",))), rin, RULES)
    assert "question_unanswered" in g.reasons
    g = run_gate(parse_feedback(fb_text(questions=("상품 링크 개수",), answers=("상품 링크 개수", "없는 소제목"))), rin, RULES)
    assert "question_unanswered" in g.reasons


# ---------- T13 ----------
def test_t13_name_consistency():
    g = gate(fb_text(closing_name="홍길순"))
    assert not g.passed and "name_mismatch" in g.reasons


# ---------- T14 ----------
@pytest.mark.parametrize("req,body_line", [("환불하고 싶어요", ""), ("", "광고 눌러주세요"), ("노출이 갑자기 사라졌어요", "")])
def test_t14_hold_reasons(req, body_line):
    post = POST if not body_line else BlogPost("b", "1", POST.title, POST.blocks + (Block("text", body_line),), (), ())
    rin = make_input(request_text=req, post=post)
    holds = detect_hold_reasons(rin, RULES)
    assert holds
    fb = parse_feedback(fb_text())
    assert decide_disposition(fb, run_gate(fb, rin, RULES), holds) == "hold"
    out = review_submission(rin, lambda p: fb_text(), RULES, guideline="지침")
    assert out.disposition == "hold" and RULES["hold_banner"] in out.text_for_coach


def test_t14_1_body_words_do_not_hold():
    post = BlogPost("b", "1", POST.title, POST.blocks + (Block("text", "교환·환불은 구매처 정책을 따릅니다. 피해 보상 기준도 확인하세요."),), (), ())
    assert detect_hold_reasons(make_input(request_text="", post=post), RULES) == []
    assert "refund_policy" in detect_hold_reasons(make_input(request_text="환불하고 싶어요", post=POST), RULES)
    bad = BlogPost("b", "1", POST.title, POST.blocks + (Block("text", "광고 눌러주세요"),), (), ())
    assert "invalid_click" in detect_hold_reasons(make_input(request_text="", post=bad), RULES)


def test_prompt_shows_naver_disclosure_banner():
    from dataclasses import replace as _r
    banner = "이 글에는 쇼핑 커넥트 상품이 포함되어 있으며, 상품 판매 시 크리에이터는 수수료를 받습니다."
    rin = make_input(post=_r(POST, notices=(banner,)))
    p = build_prompt(rin, "지침", RULES)
    assert "네이버 자동 안내(글 맨 위)" in p and banner in p


def test_t14_2_photo_unseen_rule_in_prompt():
    p = build_prompt(make_input(), "지침", RULES)
    assert "사진을 보지 못한 것만으로 '확인 후 발송'으로 정하지 말 것" in p


def test_t9_3_link_quote_and_ai_retry_detail():
    from dataclasses import replace as _r
    post = _r(POST, links=("https://cgv.co.kr/x?utm_source=chatgpt.com",))
    rin = make_input(post=post)
    g = run_gate(parse_feedback(fb_text(extra="링크 끝 「utm_source=chatgpt.com」을 지워 주세요.\n")), rin, RULES)
    assert "quote_not_in_body" not in g.reasons
    bad = "AI 도구로 찾은 주소를 그대로 붙인 흔적입니다."
    prompts = []

    def llm(p):
        prompts.append(p)
        return fb_text(extra=bad + "\n")
    out = review_submission(make_input(), llm, RULES, guideline="지침")
    assert "ai_mention" in out.gate.reasons and bad in prompts[1]


def test_t9_4_words_inside_body_quote_and_honorifics():
    from dataclasses import replace as _r
    line = "무조건 저렴한 가습기를 찾는 분이라면 부담스러울 수 있습니다."
    post = _r(POST, blocks=POST.blocks + (Block("text", line),))
    rin = make_input(post=post)
    g = run_gate(parse_feedback(fb_text(extra=f"「{line}」 문장이 좋습니다. 부모님께 드릴 선물로도 좋아요.\n")), rin, RULES)
    assert not any(r.startswith("guarantee") for r in g.reasons)
    assert "name_mismatch" not in g.reasons
    g2 = run_gate(parse_feedback(fb_text(extra="이렇게 하면 무조건 오릅니다.\n")), rin, RULES)
    assert any(r.startswith("guarantee") for r in g2.reasons)


def test_t19_nayeon_style_prompt_and_opening():
    p = build_prompt(make_input(), "지침", RULES)
    for k in ("1. 총평 및 현재 상태 진단", "2. 핵심 부문별 상세 진단", "3. 지금 해야 할 일", "①", "②", "③",
              "홍길동님,", "검색량", "나연님 실제 피드백 예시"):
        assert k in p
    assert "🎯" not in p
    bad = fb_text().replace("홍길동님, 서랍", "안녕하세요 홍길동님! 서랍", 1)
    assert "opening" in gate(bad).reasons


def test_t20_memo_leak_blocked():
    dup = fb_text().replace("━━━━ 아래부터 복사해서 보내세요 ━━━━\n\n", "━━━━ 아래부터 복사해서 보내세요 ━━━━\n\n━━━━ 아래부터 복사해서 보내세요 ━━━━\n", 1)
    fb = parse_feedback(dup)
    assert fb.message.startswith("홍길동님,")
    assert gate(dup).passed
    leak = fb_text(extra="발송 판정: 바로 발송 가능\n")
    assert "memo_leak" in gate(leak).reasons


def test_t21_target_length_and_multi_blog_rule():
    p = build_prompt(make_input(), "지침", RULES)
    assert "목표 분량 약 800자" in p
    assert "블로그 주소가 서로 다른 것만으로 '확인 후 발송'으로 정하지 말 것" in p
    rin_q = make_input(request_text="링크는 몇 개가 좋을까요?\n제목에 숫자를 넣어도 되나요?")
    assert "목표 분량 약 1100자" in build_prompt(rin_q, "지침", RULES)


def test_prompt_shows_link_kind():
    from dataclasses import replace as _r
    post = _r(POST, links=("https://naver.me/AAA",), link_targets=(("https://naver.me/AAA", "쇼핑커넥트"),))
    p = build_prompt(make_input(post=post), "지침", RULES)
    assert "https://naver.me/AAA (→ 쇼핑커넥트)" in p


def test_t22_coach_check_request_blocks_auto_and_caps():
    from lms_review.feedback import length_limits
    rin = make_input()
    ask = parse_feedback(fb_text().replace("확인할 것: 없음", "확인할 것: 글3 맨 위 수수료 안내가 보이는지 확인해 주세요."))
    assert decide_disposition(ask, run_gate(ask, rin, RULES), []) == "needs_review"
    info = parse_feedback(fb_text().replace("확인할 것: 없음", "확인할 것: 사진은 볼 수 없어 출처를 확인하지 못했습니다."))
    assert decide_disposition(info, run_gate(info, rin, RULES), []) == "auto_approve"
    assert length_limits(RULES, 10, 0)[1] == 1600
    sub = Submission("1001", "59", "블로그", "2", "홍길동", (LINK,) * 10, "", "")
    p = build_prompt(ReviewInput(sub, tuple(PostResult(LINK, POST) for _ in range(10)), {LINK.url: EVID}), "지침", RULES)
    assert "목표 분량 약 1100자" in p


# ---------- T15 ----------
def test_t15_disposition_table():
    rin = make_input()
    ok = parse_feedback(fb_text())
    g_ok = run_gate(ok, rin, RULES)
    assert decide_disposition(ok, g_ok, []) == "auto_approve"
    check = parse_feedback(fb_text(verdict="확인 후 발송"))
    assert decide_disposition(check, run_gate(check, rin, RULES), []) == "needs_review"
    bad = parse_feedback(fb_text(extra="분석 결과\n"))
    assert decide_disposition(bad, run_gate(bad, rin, RULES), []) == "needs_review"
    assert decide_disposition(ok, g_ok, ["refund_policy"]) == "hold"


# ---------- T16 ----------
def test_t16_retry_limit_with_reasons():
    prompts = []

    def llm(p):
        prompts.append(p)
        return fb_text(extra="분석 결과 이렇습니다.\n")

    out = review_submission(make_input(), llm, RULES, guideline="지침", max_retries=2)
    assert len(prompts) == 3 and out.disposition == "needs_review"
    assert "banned_phrase:분석 결과" in prompts[-1]


# ---------- T17 ----------
def test_t17_coach_hint_wins():
    assert classify_post_type(make_input(hint="홈판형")) == "홈판형"


# ---------- T18 ----------
def test_t18_rules_file_swap(tmp_path):
    r = json.loads(json.dumps(RULES))
    r["banned_phrases"].append("테스트금지어")
    p = tmp_path / "rules.json"
    p.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    rules2 = load_rules(p)
    g = run_gate(parse_feedback(fb_text(extra="테스트금지어\n")), make_input(), rules2)
    assert not g.passed


# ---------- live: 실제 과제 1건 (LMS 쓰기 없음) ----------
@pytest.mark.live
def test_live_one_real_submission():
    from lms_review.pipeline import review_one_live

    out = review_one_live()
    print(out.text_for_coach[:400])
    assert out.disposition in ("auto_approve", "needs_review", "hold")


def test_t23_long_body_keeps_products_and_says_not_missing():
    from lms_review.feedback import render_body
    blocks = [Block("text", "가" * 100) for _ in range(5)] + [Block("product", "상품A", "https://brandconnect.naver.com/affiliates/1")] \
        + [Block("text", "나" * 100)] + [Block("product", "상품B", "https://brandconnect.naver.com/affiliates/2")]
    out = render_body(blocks, limit=350)
    joined = "\n".join(out)
    assert "상품A" in joined and "상품B" in joined
    assert "본문이 빠졌다고 판단하지 말 것" in out[-1] and "이하 생략" not in joined
    assert "약 300자" in out[-1]
    assert not any("판단하지 말 것" in l for l in render_body(blocks[:2], limit=350))


@pytest.mark.parametrize("text,bad", [
    ("직접 써보셨다면 (착용감이나 소음이 줄어든 걸 느낀 상황)을 한두 줄 더해 주세요.", True),
    ("설치하면서 겪은 점이나 (직접 느낀 수압) 같은 경험을 넣어 주세요.", True),
    ("글 2(팰리세이드)는 홈판형이라 대표 사진이 중요합니다.", False),
    ("제목의 「(+코스트코 압축비상식량)」은 다르게 읽힙니다.", False),
    ("예를 들어 ‘샤워기 수압이 약해 처음엔 아쉬웠다’처럼 적어 주세요.", False),
])
def test_t24_placeholder_paren(text, bad):
    from lms_review.feedback import PLACEHOLDER_PAREN_RE, QUOTE_RE
    assert bool(PLACEHOLDER_PAREN_RE.search(QUOTE_RE.sub("", text))) is bad


@pytest.mark.parametrize("text,bad", [
    ("‘2027 근로장려금 총정리’처럼 바꿔 보세요.", True),
    ("‘신청 전 꼭 확인할 3가지, 근로장려금 지급일’처럼 바꿔 보세요.", False),
    ("제목 「근로장려금 신청 방법 총정리」는 넓습니다.", False),
])
def test_t26_vague_suggestion(text, bad):
    from lms_review.feedback import SUGGESTION_RE, VAGUE_SUGGESTION_RE
    assert any(VAGUE_SUGGESTION_RE.search(x) for x in SUGGESTION_RE.findall(text)) is bad


def test_t26_prompt_has_purpose_rules():
    from lms_review.feedback import build_prompt, load_rules
    p = build_prompt(make_input(), "지침", RULES)
    assert "비교형" in p and "행동유도형" in p and "유형 판정:" in p


# ---------- T27 강조 표시 [[굵게]] {{밑줄}} ----------
def test_t27_emphasis_markup_ok_and_stripped():
    from lms_review.feedback import plain_message, emphasis_problems
    m = "검색형은 [[환급금 조회 방법]]을 중심으로, {{조회 시기별 확인 방법}}을 요약해 주세요."
    assert plain_message(m) == "검색형은 환급금 조회 방법을 중심으로, 조회 시기별 확인 방법을 요약해 주세요."
    assert emphasis_problems(m) == []
    assert gate(fb_text(extra="[[핵심 구절]]을 지켜 주세요.\n")).passed


@pytest.mark.parametrize("bad", [
    "[[짝이 안 맞음 강조를 썼습니다.",
    "[[" + "가" * 26 + "]] 너무 긴 강조입니다.",
    " ".join(f"[[강조{i}]]" for i in range(6)) + " 입니다.",
    "{{밑줄1}} {{밑줄2}} {{밑줄3}} 입니다.",
])
def test_t27_emphasis_markup_bad(bad):
    g = gate(fb_text(extra=bad + "\n"))
    assert not g.passed and "emphasis_markup" in g.reasons


# ---------- T28 교안 기준을 지침에 붙이고 최우선으로 둔다 ----------
def test_t28_curriculum_loaded_with_priority(tmp_path):
    from lms_review.feedback import load_guideline
    g = tmp_path / "g.md"; g.write_text("지침 본문", encoding="utf-8")
    c = tmp_path / "c.md"; c.write_text("# 2주차\n- 제목 앞쪽에 메인 키워드 (슬라이드 12)", encoding="utf-8")
    text = load_guideline(g, c)
    assert text.startswith("지침 본문")
    assert "교안 기준" in text and "최우선" in text and "어긋나" in text
    assert "제목 앞쪽에 메인 키워드 (슬라이드 12)" in text
    assert load_guideline(g, tmp_path / "none.md") == "지침 본문"


# ---------- T29 교안 반영 후 오탐 (실측 2026-12-21: 7551, 7596) ----------
def test_t29_ai_image_allowed_and_removal_quote_not_suggestion():
    assert gate(fb_text(extra="대표 사진은 직접 찍은 사진이나 AI 이미지로 바꿔 주세요.\n")).passed
    assert gate(fb_text(extra="제목은 ‘총정리’를 빼고 ‘무료 발급, 신청 전 확인할 3가지’로 바꿔 보세요.\n")).passed
    g = gate(fb_text(extra="제목을 ‘자격득실 총정리’로 바꿔 보세요.\n"))
    assert not g.passed and "vague_suggestion" in g.reasons
    g2 = gate(fb_text(extra="AI가 판단하기로는 좋습니다.\n"))
    assert not g2.passed and "ai_mention" in g2.reasons
