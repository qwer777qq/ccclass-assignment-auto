---
title: LMS 피드백 입력 + 자동 승인 + 처리 기록 + 상시 실행
slug: 20261216-cameron-champ-lms-submit-approve
author: cameron-champ
created_at: 2026-12-16
status: in_progress
kind: feature
lang: korean
epic: 20261216-lms-auto-review
tags: [lms, playwright, automation, scheduler]
raw_sources:
  - scv/raw/stale/20261216-lms-auto-review-requirements.md
refs: []
invariants:
  - "disposition이 auto_approve인 과제만 승인 버튼을 누른다"
  - "같은 과제에 피드백을 두 번 입력하지 않는다"
  - "입력·승인 후 LMS 화면에서 저장 결과를 다시 읽어 확인한 뒤에만 완료로 기록한다"
---

# LMS 피드백 입력 + 자동 승인 + 처리 기록 + 상시 실행

## Summary

게이트를 통과한 피드백을 LMS 과제 상세의 피드백 란에 입력하고 승인까지 자동 처리한다. 보류·확인 필요 건은 입력하지 않고 코치 확인 큐(로컬 파일 + 알림)로 보낸다. 회사 PC에서 주기 실행(Windows 작업 스케줄러)하며, 실행마다 수집→본문→근거→피드백→입력·승인을 한 번 돈다.

## Goals / Non-Goals

- **Goals**
  - 입력 직전 해당 과제 제출 목록을 GET해 상태 재확인(여전히 검토대기인지, message가 비었는지).
  - 승인 = `PUT challenges/rider-task-submission` JSON `{id, status:"승인", manager_id, message}` 한 번. message는 HTML(관리자 화면 TinyMCE와 같은 형식) — 발송본 텍스트를 `<p>` 문단 HTML로 변환(이스케이프 포함).
  - PUT 후 다시 GET해 status=승인, manager_id, message 일치 검증.
  - 처리 기록(JSONL): LMS ID, 시각(KST), disposition, 결과(완료/초안/게시 확인 필요/보류), 실패 사유.
  - 클릭 후 결과 불명확하면 재입력하지 않고 "게시 확인 필요".
  - 설정 `AUTO_APPROVE=true|false` 킬스위치, `MAX_APPROVALS_PER_RUN` 상한.
  - 실행 잠금(lock 파일)으로 중복 실행 방지.
  - 오케스트레이터 CLI `python -m lms_review run` + 스케줄러 등록 스크립트.
- **Non-Goals**
  - 슬랙 자동 전송(보류 건은 로컬 큐 + 콘솔 알림만, 슬랙은 별도 결정).

## Approach Overview

브라우저 없이 lms-collect-pending의 `LmsClient`(HTTP)를 재사용한다(2026-12-16 실측: 관리자 화면 승인 버튼 = 위 PUT 한 번). 쓰기 직전 "사전 확인 GET → PUT → 사후 확인 GET" 3단계. 판정·기록·HTML 변환은 순수 함수, HTTP는 얇은 어댑터. 기본값은 AUTO_APPROVE=true(사용자 결정)지만 킬스위치로 즉시 끌 수 있다. 반려(`status:"반려"`)·가승인은 절대 보내지 않는다 — status 값은 코드 상수 "승인" 하나만 허용.

## 순수함수 · 파이프라인 (Pure functions & pipeline)

```
flow(
  selectActionable,     // list[ReviewResult] → list[Action] (auto_approve만 approve, 나머지 queue)
  applyRunLimits,       // (list[Action], Settings) → list[Action]
  preCheck,             // Action → Action | Skip(reason)      [부수효과: HTTP GET]
  toLmsHtml,            // 발송본 텍스트 → HTML message           (순수)
  submitAndApprove,     // Action → PutResult                  [부수효과: HTTP PUT]
  postVerify,           // (Action, PutResult, 재조회 제출) → Outcome
  buildLogRecord,       // Outcome → LogRecord
  appendLog,            // LogRecord → None                    [부수효과: 파일]
)
```

| # | 단계 | 받는 값 → 돌려주는 값 | 순수/부수효과 |
|---|---|---|---|
| 1 | selectActionable | 검토 결과 → 행동 목록 | 순수 |
| 2 | applyRunLimits | 행동 + 설정 → 제한된 행동 | 순수 |
| 3 | preCheck | 행동 → 진행/건너뜀 | 부수효과 (읽기) |
| 4 | submitAndApprove | 행동 → 클릭 결과 | 부수효과 (쓰기) |
| 5 | postVerify | 결과+화면 상태 → 최종 결과 | 순수 (화면 읽기는 어댑터) |
| 6 | buildLogRecord | 결과 → 기록 | 순수 |
| 7 | appendLog | 기록 → 파일 | 부수효과 (출구) |

- 부수효과 위치: 3, 4, 7 및 5의 화면 읽기.
- 재사용: Submission(lms-collect-pending), Disposition(feedback-generate-gate), 처리 기록 = lms-collect-pending의 excludeProcessed 입력.

## Guardrails

- auto_approve 아닌 건은 피드백 란에 입력조차 하지 않음.
- 반려·삭제 버튼 절대 클릭 금지(셀렉터 금지 목록).
- 결과 불명확 시 재클릭 금지.
- 실패한 실행이 처리 기록을 "완료"로 덮어쓰지 않음.

## Exit criteria

- All TESTS.md scenarios pass
- 실제 LMS에서 테스트 과제 1건(코치 협조) 자동 입력·승인 후 수강생 화면에 피드백 표시 확인.
- 스케줄러로 24시간 무인 실행, 중복·오승인 0건.

## Suggested path

1. 판정·제한·기록 순수 함수 TDD.
2. 가짜 브라우저로 사전/사후 확인 흐름 TDD.
3. 실제 셀렉터 확인(테스트 과제로) → 설정 파일.
4. 오케스트레이터 + lock + 킬스위치.
5. Windows 작업 스케줄러 등록 스크립트.
6. 인수인계: HANDOFF.md·CLAUDE.md, 새 PC 설치 검증(pyproject 패키지 지정)

## Risks / Open Questions

- 실제 수강생 과제로 첫 승인 전 테스트 과제 필요 — 나연님께 요청.
- 승인과 피드백 저장이 한 버튼인지 별도인지 미확인.
- 실행 주기(예: 10분) 결정 필요.

## 변경 이력

- **2026-12-17 진행** — 1단계 끝: select/limit/html/verify/log 순수함수 TDD
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 f411518b)

- **2026-12-17 진행** — 2단계 끝: 가짜 LMS로 사전/사후 확인 T4-T8
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 f411518b)

- **2026-12-17 진행** — 3단계 막힘: 실제 PUT 검증은 테스트 과제·LMS_MANAGER_ID 필요
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 f411518b)

- **2026-12-17 진행** — 4단계 끝: run CLI + lock + AUTO_APPROVE(기본 꺼짐)
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 f411518b)

- **2026-12-17 진행** — 5단계 시작: scripts/register_task.ps1 작성, 등록은 사용자 승인 후
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 f411518b)

- **2026-12-17 진행** — 5단계 시작: 실검토 3회차·코치 피드백 비교·드라이런 run 진행 중
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 b9a031b4)

- **2026-12-17 기록 없음** — 파일 78개를 바꾼 턴이 계획 기록 없이 끝남
  - 요청: /goal "최종 과제 검토까지 할 수 있도록 자가개선을 통해 작�… (요청 222983a5)

- **2026-12-17 진행** — 5단계 확인 기다림: scripts/register_task.ps1 — 등록은 사용자 결정
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 7c0ff0c2)

- **2026-12-18 추가** — 5단계 뒤에 새 단계
  - 새 단계: 인수인계: HANDOFF.md·CLAUDE.md, 새 PC 설치 검증(pyproject 패키지 지정)
  - 이유: 사용자 요청: 강나연 대표님이 git clone 받아 쓸 수 있게 문서 정리
  - 요청: 지금 이거 그대로 git clone 받아서 강나연 대표님이 쓰실수있게 해야되거든 모두 준비되었니? 문서에 잘 정리해서 인수인계받아서 할수있게끔 … (요청 11bf8f25)

## Links

- Raw originals: (listed in frontmatter)
- Related PRs:
