---
title: LMS 관리자 로그인 + 검토대기 과제 수집
slug: 20261216-cameron-champ-lms-collect-pending
author: cameron-champ
created_at: 2026-12-16
status: testing
kind: feature
lang: korean
epic: 20261216-lms-auto-review
tags: [lms, cafe24, http-api, collector]
raw_sources:
  - scv/raw/stale/20261216-lms-auto-review-requirements.md
refs:
  - type: link
    url: https://qrssaw0002.mycafe24.com/lms-service/public/challenges?mall_id=qrssaw002&shop_no=1
invariants:
  - "LMS 계정·비밀번호·세션 코드는 .env.local/메모리에서만 다루고 로그·예외 메시지에 남기지 않는다"
  - "수집 단계는 LMS에 GET(및 로그인 POST) 외 요청을 보내지 않는다"
---

# LMS 관리자 로그인 + 검토대기 과제 수집

## Summary

챌린지클래스 cafe24 LMS의 내부 JSON API에 HTTP로 로그인해, 현재 진행 중 기수의 **블로그 과제** 중 상태가 "검토대기"인 제출만 가져온다. 제출 본문(`submit_content.text`)에서 블로그 링크·유형 라벨·질문을 분리해 표준 `Submission` 레코드를 만든다.

## 실측 API (2026-12-16 확인, 읽기 전용 조사)

- 베이스: `https://qrssaw0002.mycafe24.com/lms-service/public/api/qrssaw002/1/`
- 모든 요청 헤더 `Authorization: <사이트 JS에 박힌 고정값>` (비밀 아님, 설정값으로 둠)
- `POST login` multipart(email, password) → `{success, code}` → 쿠키 `PHPSESSID=code`
- `GET challenges` → `products[].riders[]` (기수: id, title, start_date, end_date, count_student)
- `GET challenges/rider-task?rider_id&week` → `tasks[]` (id, title, week, task_type 필수/선택, task_item JSON 배열 text/link/checklist, deadline, statistics)
- `GET challenges/rider-task-submission?rider_id&week&task_id&task_item&task_type&title&deadline` → `students[]`, `submissions[]`(id, task_id, student_id, member_id, user_name, user_email, submit_content(JSON 문자열 `{"text","file"}`), message(HTML|null), status 검토대기/가승인/승인/반려, manager_id, manager_name, created_at), `statistics`
- 관리자 식별: 관리자 페이지 `<meta name="manager-id">`, `manager-name` (승인 PUT에 필요)

## Goals / Non-Goals

- **Goals**
  - `.env.local`의 `LMS_LOGIN_ID`, `LMS_PASSWORD`로 로그인, 세션 만료(로그인 페이지 응답·401) 시 1회 재로그인.
  - 진행 중 기수 자동 선택(오늘 날짜가 start_date~end_date 사이), 설정으로 기수 지정 가능.
  - 블로그 과제만 대상: 제목에 "블로그" 포함 AND task_item에 text 또는 link. 질문·쓰레드·인스타·체크리스트·성과 과제 제외(설정으로 목록 조정).
  - `submit_content.text`에서 네이버 블로그 링크 여러 개 + 링크별 유형 라벨(검색형/홈판형/쇼핑커넥트형) + 나머지 문장(질문·요청) 분리.
  - 처리 기록과 대조해 이미 처리한 submission id 제외.
- **Non-Goals**
  - 피드백 입력·승인(→ lms-submit-approve).
  - 블로그 본문 읽기(→ blog-body-fetch).
  - 브라우저 자동화(필요 없음 — API로 충분).

## 순수함수 · 파이프라인 (Pure functions & pipeline)

```
flow(
  loadLmsConfig,          // env dict → LmsConfig (없으면 MissingConfig)
  fetchSnapshot,          // LmsConfig → Snapshot(riders, tasks, submissions JSON)   [부수효과: HTTP]
  selectActiveRider,      // (riders, today, override) → Rider
  selectBlogTasks,        // tasks → list[Task]
  filterPending,          // submissions → 검토대기만
  parseSubmitContent,     // submit_content 문자열 → (list[BlogLink(url, type_hint)], request_text)
  normalizeSubmission,    // (raw, Task) → Submission
  excludeProcessed,       // (list[Submission], processedIds) → list[Submission]
)
```

| # | 단계 | 받는 값 → 돌려주는 값 | 순수/부수효과 |
|---|---|---|---|
| 1 | loadLmsConfig | env → LmsConfig | 순수 |
| 2 | fetchSnapshot | 설정 → API 응답 묶음 | 부수효과 (입구: HTTP) |
| 3 | selectActiveRider | 기수 목록 + 오늘 → 기수 | 순수 (오늘은 인자) |
| 4 | selectBlogTasks | 과제 목록 → 블로그 과제 | 순수 |
| 5 | filterPending | 제출 목록 → 검토대기 | 순수 |
| 6 | parseSubmitContent | JSON 문자열 → 링크·라벨·요청문 | 순수 |
| 7 | normalizeSubmission | 원 제출 + 과제 → Submission | 순수 |
| 8 | excludeProcessed | Submission + 처리 ID → 미처리 | 순수 |

- 부수효과 위치: 2번(HTTP), 처리 기록 파일 읽기(입구 어댑터).
- 재사용: `Submission`은 이후 4개 계획이 공유. `LmsClient`는 lms-submit-approve가 PUT에 재사용.

## Guardrails

- 수집 중 PUT/POST(로그인 제외)/DELETE 금지.
- 비밀번호·세션 코드를 로그·예외·repr에 넣지 않음.
- 테스트 fixture는 실제 구조를 따르되 이름·이메일·member_id·블로그 ID는 가짜 값.
- 요청 간격 두기(과제당 순차, 동시 요청 금지).

## Exit criteria

- All TESTS.md scenarios pass
- `python -m lms_review collect --dry-run`이 실제 LMS 16기 블로그 과제의 검토대기 수를 출력하고, 관리자 화면 숫자와 일치.

## Suggested path

1. 모델(`Rider`, `Task`, `BlogLink`, `Submission`) + 순수 함수 TDD.
2. `LmsClient`(requests 세션, 로그인·재로그인·GET) — 가짜 transport로 TDD.
3. 처리 기록 store(JSONL) + 중복 제외.
4. `collect --dry-run` CLI + live 확인.

## Risks / Open Questions

- 고정 Authorization 값·API 경로는 개발사가 바꿀 수 있음 → 설정값 + 오류 시 명확한 실패.
- 로그인 계정은 나연님 개인 계정. 운영용 코치 계정 발급 여부.
- 블로그 과제 판정 규칙(제목 "블로그")이 다음 기수 과제 이름과 맞는지 — 설정으로 덮어쓰기 가능하게.
- `submit_content.text`가 자유 서술이라 라벨 없는 링크 다수 → type_hint None, 이후 단계에서 판별.

## Links

- Raw originals: (listed in frontmatter)
- Related PRs:
