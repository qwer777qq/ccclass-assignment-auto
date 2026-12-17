---
title: 지침 기반 피드백 생성 + 발송 전 자동 검사(게이트)
slug: 20261216-cameron-champ-feedback-generate-gate
author: cameron-champ
created_at: 2026-12-16
status: testing
kind: feature
lang: korean
epic: 20261216-lms-auto-review
tags: [feedback, llm, guideline, gate]
raw_sources:
  - scv/raw/stale/20261216-lms-auto-review-requirements.md
refs: []
invariants:
  - "본문 확보 실패면 피드백 없이 코치용 안내 문장만 낸다"
  - "발송본에 금지 표현·금지 기호·성과 보장 문구가 있으면 자동 승인 대상이 될 수 없다"
  - "발송 보류 판정은 자동 승인 대상이 될 수 없다"
---

# 지침 기반 피드백 생성 + 발송 전 자동 검사(게이트)

## Summary

`Submission + BlogPost + Evidence`를 받아 통합문서 지침대로 [코치 메모] + 발송본을 생성하고, 규칙 기반 게이트로 형식·금지 표현·분량·필수 항목·인용 실재 여부를 검사한다. 게이트 통과 + "바로 발송 가능" 판정만 다음 단계의 자동 승인 대상이 된다. 나연님이 지적한 "기존보다 아쉬운 품질"을 게이트와 실제 피드백 사례 비교로 보완한다.

## Goals / Non-Goals

- **Goals**
  - 프롬프트 빌더: 지침 전문 + 글 유형 기준 + 본문 + 근거(Evidence) + 수강생 질문.
  - LLM 호출 어댑터(Claude). 모델·호출 방식은 설정값.
  - 출력 파서: 코치 메모(발송 판정·글 유형·확인할 것)와 발송본 분리.
  - 게이트 규칙: 금지 표현 목록, 금지 기호(별표·우물정·표·인용>), "Action Item", 분량(2,000~3,000자 / 홈판형 ~3,000자 허용폭), 필수 섹션 순서, 홈판형 필수 4요소, 쇼핑커넥트형 광고 고지 점검 언급, 인용문이 실제 본문에 존재, 수치는 Evidence에 있는 값만, 질문마다 답 존재, 이름 일관성, 보장 문구 금지.
  - 보류 사유 감지 시 경고 문장 부착 + 판정 "발송 보류".
  - 게이트 실패 시 사유를 넣어 최대 N회 재생성, 그래도 실패면 "확인 후 발송".
- **Non-Goals**
  - LMS 입력·승인.
  - 지침 내용 자체 변경(지침 파일은 설정 데이터로 교체 가능하게만).

## Approach Overview

지침 텍스트는 `guidelines/` 폴더 파일로 두고 코드에 박지 않는다(나연님이 지침 수정 가능). 게이트는 전부 순수 함수, 실패 사유 목록 반환. LLM 출력은 비결정적이므로 테스트는 고정 샘플 출력(좋은 예/나쁜 예)으로 게이트를 검증하고, 생성기는 가짜 LLM으로 흐름만 검증.

## 순수함수 · 파이프라인 (Pure functions & pipeline)

```
flow(
  shortCircuitOnFetchFail, // ReviewInput → ReviewInput | CoachNotice
  classifyPostType,        // ReviewInput → PostType (코치 지정 우선)
  detectHoldReasons,       // ReviewInput → list[HoldReason]
  buildPrompt,             // (ReviewInput, PostType, Guideline, Evidence) → Prompt
  callLlm,                 // Prompt → str                        [부수효과: 네트워크]
  parseFeedback,           // str → Feedback(coach_memo, message)
  runGate,                 // (Feedback, ReviewInput, Evidence) → GateResult
  decideDisposition,       // (Feedback, GateResult, HoldReasons) → Disposition
)
```

| # | 단계 | 받는 값 → 돌려주는 값 | 순수/부수효과 |
|---|---|---|---|
| 1 | shortCircuitOnFetchFail | 입력 → 입력 또는 코치 안내 | 순수 |
| 2 | classifyPostType | 입력 → 글 유형 | 순수 (규칙) |
| 3 | detectHoldReasons | 입력 → 보류 사유 | 순수 |
| 4 | buildPrompt | 입력+지침+근거 → 프롬프트 | 순수 |
| 5 | callLlm | 프롬프트 → 텍스트 | 부수효과 |
| 6 | parseFeedback | 텍스트 → Feedback | 순수 |
| 7 | runGate | Feedback → 통과/사유 | 순수 |
| 8 | decideDisposition | → auto_approve / needs_review / hold | 순수 |

- 부수효과 위치: 5번만(재시도 루프는 5~7을 감싸는 얇은 오케스트레이터).
- 재사용: Evidence(api-fact-title-check), BlogPost(blog-body-fetch).

## Guardrails

- 게이트를 통과시키려 금지 규칙을 완화하지 않는다.
- 발송본에 내부 경로·API 이름·"분석 결과" 등 노출 금지.
- 수강생 개인정보를 LLM 외 외부로 보내지 않는다.

## Exit criteria

- All TESTS.md scenarios pass
- 실제 과제 3건(검색형·홈판형·쇼핑커넥트형 각 1)으로 생성 → 코치(나연님)가 기존 GPTs 피드백과 비교해 동등 이상 판정.

## Suggested path

1. Feedback 모델 + 파서 TDD.
2. 게이트 규칙별 TDD(좋은/나쁜 샘플 fixture).
3. 보류 사유 감지·판정 결정 TDD.
4. 프롬프트 빌더 + 가짜 LLM 오케스트레이터.
5. 실제 Claude 어댑터, 품질 비교 세션.
6. 다시 하기: 실제 Claude 어댑터, 품질 비교 세션. — 5단계를 바뀐 요건으로 다시 함
7. 다시 하기: 실제 Claude 어댑터, 품질 비교 세션. — 5단계를 바뀐 요건으로 다시 함
8. 다시 하기: 실제 Claude 어댑터, 품질 비교 세션. — 5단계를 바뀐 요건으로 다시 함
9. 다시 하기: 실제 Claude 어댑터, 품질 비교 세션. — 5단계를 바뀐 요건으로 다시 함

## Risks / Open Questions

- LLM 호출 방식: Anthropic API(키 필요) vs Claude Code 헤드리스(`claude -p`) — 운영 PC 결정 필요.
- 글 유형 자동 판별 규칙의 정확도. 애매하면 "확인 후 발송".
- 기존 우수 피드백 사례(지식 파일, 2.1GB ZIP 중 일부) 확보 범위.

## 변경 이력

- **2026-12-16 진행** — 1단계 끝: unit tests pass (31)
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 20fafd05)

- **2026-12-16 진행** — 2단계 끝: unit tests pass (31)
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 20fafd05)

- **2026-12-16 진행** — 3단계 끝: unit tests pass (31)
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 20fafd05)

- **2026-12-16 진행** — 4단계 끝: unit tests pass (31)
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 20fafd05)

- **2026-12-16 진행** — 5단계 끝: real review submission 7376: gate passed, claims verified against post; data/reviews/7376.txt
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 20fafd05)

- **2026-12-17 진행** — 5단계 끝: 진행상황 보고: 테스트 79개 통과, 실과제 7376 검토 결과 정리
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 20fafd05)

- **2026-12-17 다시 하기** — 5단계를 바뀐 요건으로 다시 함
  - 새 단계: 다시 하기: 실제 Claude 어댑터, 품질 비교 세션.
  - 이유: 실검토 5건 중 보류 오탐 2건, 인용 검사 실패 3건
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 88897056)

- **2026-12-17 다시 하기** — 5단계를 바뀐 요건으로 다시 함
  - 새 단계: 다시 하기: 실제 Claude 어댑터, 품질 비교 세션.
  - 이유: 실검토 7552·7566·7573 오탐/들쭉날쭉 판정
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 367fba17)

- **2026-12-17 진행** — 7단계 끝: T9-3/T9-4 반영, 7552 자동검사 통과, 107 tests pass
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 7c0ff0c2)

- **2026-12-17 다시 하기** — 5단계를 바뀐 요건으로 다시 함
  - 새 단계: 다시 하기: 실제 Claude 어댑터, 품질 비교 세션.
  - 이유: 사용자 결정 2026-12-17: 나연님 승인 피드백 69건(중앙값 775자) 형식에 맞춤
  - 요청: 나연님 실제 스타일로 맞춰줘 (도중에 온 말) 이거 이제 작업한거 모두 다른 클로드세션에서 깃 클론해서 받을수있도록 git push 해줘 (요청 b42df7f4)

- **2026-12-17 다시 하기** — 5단계를 바뀐 요건으로 다시 함
  - 새 단계: 다시 하기: 실제 Claude 어댑터, 품질 비교 세션.
  - 이유: 새 스타일 비교 5건: 구분선 중복, 7459 과다 분량, 블로그 주소 차이로 확인 후 발송
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 edcce3af)

## Links

- Raw originals: (listed in frontmatter)
- Related PRs:
