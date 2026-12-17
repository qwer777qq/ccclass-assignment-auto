---
title: 검색 API 기반 키워드·제목 검수 근거 수집
slug: 20261216-cameron-champ-api-fact-title-check
author: cameron-champ
created_at: 2026-12-16
status: testing
kind: feature
lang: korean
epic: 20261216-lms-auto-review
tags: [searchad, naver-api-hub, youtube, metrics]
raw_sources:
  - scv/raw/stale/20261216-lms-auto-review-requirements.md
refs:
  - type: link
    url: https://naver.github.io/searchad-apidoc/
  - type: link
    url: https://api.ncloud-docs.com/docs/naver-api-hub-overview
  - type: link
    url: https://developers.google.com/youtube/data/getting-started
invariants:
  - "API 실패·미반환을 검색량 0으로 바꾸지 않는다"
  - "<10 같은 범위값은 원래 값 그대로 유지한다"
  - "키·서명·키 포함 URL·응답 원문을 로그에 남기지 않는다"
---

# 검색 API 기반 키워드·제목 검수 근거 수집

## Summary

블로그 제목·본문에서 후보 키워드를 뽑고, 네이버 검색광고(월간 검색량·광고 경쟁도), NAVER API HUB(블로그 검색 결과 수·검색어 추이), YouTube(필요 시)로 근거를 모아 `Evidence` 묶음을 만든다. 피드백 생성 단계는 이 근거만 수치로 인용한다(환각 방지).

## Goals / Non-Goals

- **Goals**
  - `.env.local`에서만 6개 키를 명시적으로 읽는 설정 로더.
  - 검색광고 `/keywordstool` 호출: X-Timestamp, X-API-KEY, X-Customer, X-Signature(HMAC-SHA256 `timestamp.METHOD.path`, Base64).
  - 같은 의도의 완성 검색어 3~5개 비교.
  - 지표별 상태: ok / range(<10) / zero / missing / auth_failed / rate_limited / error.
  - 근거 레코드: 공급자, 조회 시각(KST), 검색어, 원래 값, 상태.
  - 제목 후보 비교용 데이터(다음 과제 제목 추천 근거).
- **Non-Goals**
  - 블로그 노출 확률·순위 예측.
  - Google Ads·소셜 API.

## Approach Overview

공급자별 클라이언트는 얇은 HTTP 어댑터, 응답 해석은 순수 함수. API HUB의 현재 호스트·인증 헤더는 공식 문서로 확인 후 구현(옛 openapi.naver.com 헤더와 혼용 금지). 호출 결과는 날짜·검색어 기준 로컬 캐시(같은 날 같은 검색어 재호출 방지, 할당량 보호).

## 순수함수 · 파이프라인 (Pure functions & pipeline)

```
flow(
  extractKeywordCandidates, // BlogPost → list[str] (제목 핵심어 + 본문 반복어)
  buildQueryPlan,           // list[str] → QueryPlan (공급자별 요청, 최대 5개)
  runQueries,               // QueryPlan → list[RawResponse]   [부수효과: 네트워크·시각]
  interpretResponses,       // list[RawResponse] → list[Metric] (상태 포함)
  buildEvidence,            // list[Metric] → Evidence (비교표·경고)
)
```

| # | 단계 | 받는 값 → 돌려주는 값 | 순수/부수효과 |
|---|---|---|---|
| 1 | extractKeywordCandidates | BlogPost → 키워드 후보 | 순수 |
| 2 | buildQueryPlan | 후보 → 요청 계획 | 순수 |
| 3 | runQueries | 계획 → 원응답 | 부수효과 (네트워크, 시각, 캐시) |
| 4 | interpretResponses | 원응답 → Metric | 순수 |
| 5 | buildEvidence | Metric → Evidence | 순수 |

- 부수효과 위치: 3번만. 서명 생성은 timestamp를 인자로 받는 순수 함수 `signSearchAd(ts, method, path, secret)`.
- 재사용: BlogPost(blog-body-fetch), Evidence → feedback-generate-gate.

## Guardrails

- 다른 사람·다른 프로젝트·프로세스 환경변수의 키 자동 사용 금지 — `.env.local` 경로를 명시적으로 로드.
- 광고 경쟁도(compIdx)를 "블로그 경쟁도"라 부르지 않음. 추이 상대지수를 검색량이라 부르지 않음.
- 유료 과금 기능 기본 꺼짐.

## Exit criteria

- All TESTS.md scenarios pass
- live 시험 호출로 공급자별 HTTP 상태·성공 여부 표 출력(키 일부도 비노출).

## Suggested path

1. 설정 로더 + 비밀값 마스킹 TDD.
2. SearchAd 서명 함수 TDD(고정 timestamp 벡터).
3. 응답 해석기(<10, 0, null, 401, 429) TDD.
4. API HUB 공식 규격 확인 후 어댑터.
5. 캐시 + `python -m lms_review api-status` 시험 호출 CLI.

## Risks / Open Questions

- 현재 `.env.local` 키는 채팅에 노출됐던 키 — 재발급 권장. 누구 계정 키인지(고니 vs 챌린지클래스) 운영 결정 필요.
- API HUB 검색 API 구독 범위(블로그·이미지·추이) 미확인.

## 변경 이력

- **2026-12-16 진행** — 1단계 끝: 설정로더·서명·응답해석·HUB어댑터·캐시+api-status CLI 구현, 연관어 선택·조사 제거 추가, 테스트 47 통과·live 3사 성공
  - 요청: 3단계 계속 진행해 (도중에 온 말) <agent-message from="aac8d2c93705c6f75"> [Subagent hand-bac… (요청 3328ed91)

- **2026-12-16 진행** — 2단계 끝: 설정로더·서명·응답해석·HUB어댑터·캐시+api-status CLI 구현, 연관어 선택·조사 제거 추가, 테스트 47 통과·live 3사 성공
  - 요청: 3단계 계속 진행해 (도중에 온 말) <agent-message from="aac8d2c93705c6f75"> [Subagent hand-bac… (요청 3328ed91)

- **2026-12-16 진행** — 3단계 끝: 설정로더·서명·응답해석·HUB어댑터·캐시+api-status CLI 구현, 연관어 선택·조사 제거 추가, 테스트 47 통과·live 3사 성공
  - 요청: 3단계 계속 진행해 (도중에 온 말) <agent-message from="aac8d2c93705c6f75"> [Subagent hand-bac… (요청 3328ed91)

- **2026-12-16 진행** — 4단계 끝: 설정로더·서명·응답해석·HUB어댑터·캐시+api-status CLI 구현, 연관어 선택·조사 제거 추가, 테스트 47 통과·live 3사 성공
  - 요청: 3단계 계속 진행해 (도중에 온 말) <agent-message from="aac8d2c93705c6f75"> [Subagent hand-bac… (요청 3328ed91)

- **2026-12-16 진행** — 5단계 끝: 설정로더·서명·응답해석·HUB어댑터·캐시+api-status CLI 구현, 연관어 선택·조사 제거 추가, 테스트 47 통과·live 3사 성공
  - 요청: 3단계 계속 진행해 (도중에 온 말) <agent-message from="aac8d2c93705c6f75"> [Subagent hand-bac… (요청 3328ed91)

- **2026-12-17 진행** — 5단계 끝: T10-4 추가: 조사처럼 끝나는 낱말 보존(둠스데이), 79 tests pass
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 20fafd05)

## Links

- Raw originals: (listed in frontmatter)
- Related PRs:
