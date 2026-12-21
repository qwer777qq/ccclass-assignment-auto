# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

챌린지클래스(cafe24 LMS) 블로그 과제 자동검사. 사람용 안내는 `HANDOFF.md`(한국어)에 있다.

## 처음 여는 PC

`.venv`가 없거나 설정 누락이 나오면 `.claude/skills/setup/SKILL.md`를 읽고 순서대로 진행한다. 과제 검사 요청은 `.claude/skills/check-assignments/SKILL.md`를 따른다. 사용자가 개발자가 아닐 수 있으니 쉬운 한국어로 안내하고 명령은 직접 실행한다. `.env.local`은 열지 않고 `.\lms.cmd doctor`로만 상태를 본다.

## Commands

`.venv`가 있으면 아래 `python` 대신 `.venv\Scripts\python.exe`를 쓴다. `.\lms.cmd <명령>`은 `python -m lms_review <명령>`과 같다.

```bash
pip install -e .[dev]
python -m pytest                          # 단위 테스트 (live 마커 제외가 기본)
python -m pytest tests/test_feedback_gate.py -k t25 -v   # 한 시나리오
python -m pytest -m live tests/test_blog_body.py         # 실제 LMS/네이버 접속 (읽기 전용)
python -m lms_review run --dry-run --limit 10            # 한 바퀴, LMS 쓰기·처리 기록 없음
python -m lms_review review --submission <id>            # 1건만
```

## Pipeline

`collect.py`(LMS JSON API로 검토대기 수집) → `blog.py`(m.blog HTML 파싱, SmartEditor ONE 셀렉터) → `keywords.py`+`apis.py`(검색 근거) → `feedback.py`(프롬프트·`claude -p` 호출·게이트·판정) → `submit.py`(사전 확인·PUT 승인·사후 확인·잠금·기록). `pipeline.py`가 연결, `__main__.py`가 CLI.

- 판단 로직은 순수 함수로 두고 I/O는 가장자리(`lms_client.py`, `requests_fetch`, `claude_cli`)에만 둔다.
- `post_type.py`: 글 유형 판정. 수강생 라벨 > 쇼핑커넥트 흔적 > 검색/홈판 점수(차 2 이상만 확정).
- LMS 승인: `PUT challenges/rider-task-submission {id, status:"승인", manager_id, message(HTML)}`. `submit_and_approve`는 `AUTO_APPROVE`가 꺼져 있으면 예외. '승인' 외 상태는 보낼 수 없다.
- 교안: `guidelines/curriculum.md`(16기 강의 PPT 정리)가 지침보다 우선. `load_guideline`이 지침 뒤에 붙인다. 교안과 어긋나는 조언 금지.
- 서식: 발송본의 섹션 제목·2번 소제목·`[[굵게]]`·`{{밑줄}}`을 `to_lms_html`이 나연님 실제 HTML(h2+strong, strong, u)로 바꾼다.
- 스타일: 나연님 실제 승인 피드백 기준(600~1,000자, 섹션 1·2·3, ①②③, 검색량 숫자 금지). 지침 문서의 2,000~3,000자 형식보다 `build_prompt`의 스타일 블록이 우선.

## Rules

- 명세는 `scv/promote/*/TESTS.md`. 시나리오는 추가만 하고 약하게 고치지 않는다. 실패 사례를 고칠 때는 TESTS.md에 실측 근거와 함께 시나리오를 먼저 추가한다.
- 키·비밀번호·쿠키를 코드, 로그, 커밋, 명령행 인수에 쓰지 않는다. 설정은 `.env.local`에서만 읽는다(Git 제외).
- 실제 LMS 쓰기(PUT)는 사람이 명시적으로 승인한 테스트 과제에서만. 확인은 `--dry-run`으로.
- API 오류·미반환을 0이나 성공으로 바꾸지 않는다.
- `data/`는 Git 제외(학생 개인정보).
