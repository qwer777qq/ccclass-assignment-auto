# Test Plan — LMS 관리자 로그인 + 검토대기 과제 수집

## Overview

설정 로딩, 기수 선택, 블로그 과제 판정, 검토대기 필터, `submit_content` 파싱, 중복 제외를 실제 API 구조를 본뜬 가짜 JSON fixture로 검증한다. HTTP는 가짜 transport로 대체한다. 실제 LMS 접속은 `@pytest.mark.live`로 분리해 기본 실행에서 제외한다.

## Test scenarios

### T1. 설정 누락 시 이름만 알려주는 오류

- **Setup**: env에 `LMS_LOGIN_ID`만 있고 `LMS_PASSWORD` 없음.
- **Run**: `load_lms_config(env)`
- **Expected**: `MissingConfig` 오류, 메시지에 `LMS_PASSWORD` 이름 포함.
- **Pass criterion**: 오류 메시지에 env의 어떤 값도 없음.

### T2. LmsConfig repr에 비밀번호 비노출

- **Run**: `repr(cfg)`, `str(cfg)`
- **Pass criterion**: 비밀번호 문자열 미포함.

### T3. 진행 중 기수 자동 선택

- **Setup**: `tests/fixtures/lms/challenges.json`(11·12·15·16·17기), today=2026-12-16.
- **Run**: `select_active_rider(riders, today)`
- **Expected**: 16기(2026-11-23~2026-12-28).
- **Pass criterion**: 기수 id 일치. 지정값(override) 주면 그 기수. 진행 중 기수 0개면 `NoActiveRider`.

### T4. 블로그 과제만 선택

- **Setup**: 과제 — "1️⃣ 검색형 블로그&쇼핑커넥트 블로그 (필수⭕)"[text], "2️⃣ 홈판형 블로그 (선택)"[text,link], "피드백 요청 및 질문 내용 (선택)"[text], "쓰레드 프로필 주소 (선택)"[text,link], "과제 체크리스트"[checklist].
- **Run**: `select_blog_tasks(tasks)`
- **Expected**: 앞 2개만.

### T4-1. 기본은 필수 블로그 과제만 (2026-12-16 실측 근거)

- **근거**: 16기 선택 블로그 과제 설명 — "해당 과제는 피드백 되지 않습니다. 수강생 개인 체크용", "확인용 과제로, 주 피드백 대상이 아닙니다".
- **Setup**: T4와 같은 과제 목록.
- **Run**: `select_blog_tasks(tasks)` (기본값) / `select_blog_tasks(tasks, required_only=False)`
- **Expected**: ["59"] / ["59", "61"].

### T4-2. URL 추출이 괄호·한글에서 멈춤

- **Setup**: `https://blog.naver.com/abc(쇼핑커넥트) https://blog.naver.com/abc/123)`
- **Expected**: `…/abc`, `…/abc/123` (괄호·한글 미포함).

### T5. 검토대기만 남김

- **Setup**: 상태 검토대기 2, 가승인 1, 승인 3, 반려 1.
- **Run**: `filter_pending(subs)`
- **Expected**: 2건.

### T6. submit_content — 라벨 있는 링크 2개

- **Setup**: `{"text":"검색형 : https:\/\/blog.naver.com\/aaa\/111\r\n쇼핑커넥트형 : https:\/\/blog.naver.com\/aaa\/222","file":[]}`
- **Run**: `parse_submit_content(s)`
- **Expected**: links=[(…/aaa/111, 검색형), (…/aaa/222, 쇼핑커넥트형)], request_text 빈 문자열.

### T7. submit_content — 링크 뒤 라벨 + 질문 문장

- **Setup**: `{"text":"https:\/\/blog.naver.com\/bbb\/333 쇼핑커넥트 블로그\r\nhttps:\/\/m.blog.naver.com\/bbb\/444 검색형 블로그\r\n\r\n상품 링크 개수가 궁금합니다.","file":[]}`
- **Expected**: (333, 쇼핑커넥트형), (444, 검색형), request_text="상품 링크 개수가 궁금합니다."
- **Pass criterion**: "쇼핑커넥트", "쇼핑 커넥트" 등 변형도 쇼핑커넥트형으로 인식.

### T8. submit_content — 라벨 없음·링크 없음·깨진 JSON

- **Setup**: (a) 라벨 없는 링크 1개 (b) 링크 없이 글만 (c) JSON 아닌 문자열 (d) null
- **Expected**: (a) type_hint None (b) links 빈 목록, request_text 유지 (c) text 전체를 원문으로 취급 (d) 빈 결과
- **Pass criterion**: 예외 없음.

### T9. normalize — Submission 필드

- **Setup**: 검토대기 원 제출 1건 + 과제.
- **Run**: `normalize_submission(raw, task)`
- **Expected**: submission_id, task_id, task_title, week, student_name, blog_links, request_text, created_at.
- **Pass criterion**: 이메일은 Submission에 담지 않음(불필요한 개인정보 최소화).

### T9-1. submit_content의 `link` 필드 병합 (2026-12-16 실측 추가)

- **Setup**: `{"text":"질문입니다","link":"https:\/\/blog.naver.com\/fff\/888","file":[]}` / text에도 같은 링크가 있는 경우.
- **Run**: `parse_submit_content(s)`
- **Expected**: link 필드 URL이 links에 포함, text 링크와 같으면 1개로 중복 제거(m. 유무·뒤 슬래시 차이도 같은 글로 취급), request_text="질문입니다".
- **Pass criterion**: 실측 16기 검토대기 중 161건이 `link` 필드 사용 — 누락 0.

### T9-2. 과제 제목의 단일 유형을 라벨 없는 링크에 적용

- **Setup**: 과제 "3️⃣ 홈판형 블로그 (선택)" + 라벨 없는 링크 / 과제 "1️⃣ 검색형&홈판형&쇼핑커넥트형 블로그" + 라벨 없는 링크 / 라벨 "검색형" 있는 링크 + 홈판형 과제.
- **Run**: `normalize_submission(raw, task)`
- **Expected**: 홈판형 / None(제목에 유형 여러 개) / 검색형(수강생 라벨 우선).

### T10. 이미 처리한 제출 제외

- **Setup**: Submission 3건, 처리 기록에 1건 id.
- **Expected**: 2건, 순서 유지.

### T11. 로그인 — 성공 시 PHPSESSID 설정

- **Setup**: 가짜 transport: `POST login` → `{"success":"환영","code":"abc"}`.
- **Run**: `LmsClient.login()`
- **Expected**: 이후 요청 쿠키 `PHPSESSID=abc`, 모든 요청에 Authorization 헤더.

### T12. 로그인 실패 → LoginFailed, 비밀값 비노출

- **Setup**: `{"success":false}`
- **Expected**: `LoginFailed`, 메시지·repr에 이메일·비밀번호 없음.

### T13. 세션 만료 시 1회 재로그인

- **Setup**: 첫 GET이 로그인 페이지 HTML(또는 401), 재로그인 후 정상 JSON.
- **Expected**: 로그인 2회, 결과 정상. 두 번 연속 만료면 `LoginFailed`.

### T14. 수집 단계는 GET만

- **Setup**: 가짜 transport가 모든 요청 method 기록, 전체 collect 실행.
- **Pass criterion**: login POST 1회 외 POST/PUT/DELETE 0회.

### T14-1. 0주차 기본 제외 (2026-12-16 사용자 결정)

- **Setup**: 가짜 transport — 0주차에 블로그 과제 + 검토대기 1건, 1주차에 1건.
- **Run**: `collect_pending(client, today, processed_ids=set())` (weeks 인자 생략)
- **Expected**: 1주차 1건만. 0주차 rider-task 요청 자체를 보내지 않음.

### T15. (live) 실제 LMS dry-run

- **Setup**: `.env.local`, `-m live`.
- **Run**: `python -m lms_review collect --dry-run`
- **Expected**: 블로그 과제별 검토대기 수 + Submission 요약(이름 일부 마스킹).
- **Pass criterion**: 관리자 화면 숫자와 일치(사람 확인).

## How to run

```bash
python -m pytest tests/test_lms_collect.py -v
```

## Pass criteria

- T1~T14 통과(기본 실행), T15는 live 실행 후 사람이 대조.

## Related Documents

- `../../raw/stale/20261216-lms-auto-review-requirements.md`
