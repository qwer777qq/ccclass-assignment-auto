---
title: 네이버 블로그 본문 확보 (m.blog 변환 + 성공 판정)
slug: 20261216-cameron-champ-blog-body-fetch
author: cameron-champ
created_at: 2026-12-16
status: testing
kind: feature
lang: korean
epic: 20261216-lms-auto-review
tags: [naver-blog, scraping, playwright]
raw_sources:
  - scv/raw/stale/20261216-lms-auto-review-requirements.md
refs: []
invariants:
  - "제목과 본문 문장이 모두 확보되지 않으면 피드백 생성으로 넘기지 않는다"
  - "주소·제목만으로 본문을 추측해 채우지 않는다"
---

# 네이버 블로그 본문 확보 (m.blog 변환 + 성공 판정)

## Summary

과제 링크(blog.naver.com 등 여러 형태)를 m.blog.naver.com 글 주소로 바꾸고, 제목·본문 텍스트·이미지 목록·광고 고지 위치를 가져온다. 확보 실패면 `BodyFetchFailed`를 돌려 이후 단계가 코치용 안내 문장만 남기도록 한다.

## Goals / Non-Goals

- **Goals**
  - URL 정규화: `blog.naver.com/{id}/{logNo}`, `blog.naver.com/PostView.naver?blogId=..&logNo=..`, `m.blog.naver.com/...`, `naver.me` 단축 링크 → `https://m.blog.naver.com/{id}/{logNo}`.
  - 본문 파싱: 제목, 문단 목록(순서 유지), 대표 이미지/이미지 개수, 링크 목록, 첫 3~4줄.
  - 성공 판정: 제목 존재 + 본문 문장 최소 기준(예: 문단 3개 이상 또는 200자 이상) + 요청한 logNo와 열린 글 일치.
  - 네이버 블로그가 아닌 링크는 `UnsupportedSource`로 표시.
- **Non-Goals**
  - 영상·카드뉴스 검사.
  - 비공개·삭제 글 우회.

## Approach Overview

먼저 단순 HTTP GET(m.blog는 서버 렌더 본문 포함 가능성)으로 시도, 본문 미확보면 Playwright 렌더 fallback. 파싱은 HTML → `BlogPost` 순수 함수. 스마트에디터 ONE(`se-main-container`) 및 구버전 에디터 둘 다 지원.

## 순수함수 · 파이프라인 (Pure functions & pipeline)

```
flow(
  normalizeBlogUrl,   // str → MobileUrl | UnsupportedSource
  fetchHtml,          // MobileUrl → html               [부수효과: 네트워크]
  parseBlogPost,      // html → BlogPost (빈 필드 허용)
  judgeFetchSuccess,  // (BlogPost, MobileUrl) → BlogPost | BodyFetchFailed(reason)
)
```

| # | 단계 | 받는 값 → 돌려주는 값 | 순수/부수효과 |
|---|---|---|---|
| 1 | normalizeBlogUrl | 원본 링크 → 모바일 URL | 순수 (naver.me 해석만 입구 어댑터) |
| 2 | fetchHtml | 모바일 URL → html | 부수효과 (네트워크/브라우저) |
| 3 | parseBlogPost | html → BlogPost | 순수 |
| 4 | judgeFetchSuccess | BlogPost → 성공/실패 | 순수 |

- 부수효과 위치: 2번, naver.me 리다이렉트 해석.
- 재사용: 1번 lms-collect-pending의 `Submission.blog_urls` 입력.

## Guardrails

- Web Search 결과·검색 요약으로 본문 대체 금지.
- 다른 글(logNo 불일치)이 열리면 실패.
- 요청 간격 두기(초당 1회 이하), 차단 우회 시도 금지.

## Exit criteria

- All TESTS.md scenarios pass
- 실제 과제 링크 5개 이상으로 live 실행해 제목·본문이 화면과 일치.

## Suggested path

1. URL 정규화 TDD.
2. 실제 m.blog 페이지 HTML fixture 2~3종(SE ONE, 구에디터, 삭제 글) 저장.
3. 파서 + 성공 판정 TDD.
4. HTTP → Playwright fallback 어댑터.
5. 쇼핑커넥트 상품 카드·네이버 자동 수수료 배너 읽기 (T10-1, T10-2)
6. naver.me 단축 주소 목적지·링크 종류 표시 (T10-3)

## Risks / Open Questions

- 네이버가 headless 요청을 막거나 본문을 iframe/JS로만 렌더할 수 있음 → Playwright fallback.
- 성공 판정 최소 기준(문단 수·글자 수) 값은 실제 과제로 조정.

## 변경 이력

- **2026-12-17 추가** — 4단계 뒤에 새 단계
  - 새 단계: 쇼핑커넥트 상품 카드·네이버 자동 수수료 배너 읽기 (T10-1, T10-2)
  - 이유: 실검토 5건에서 상품 링크 0개·수수료 안내 없음으로 사실과 다른 피드백
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 88897056)

- **2026-12-17 추가** — 5단계 뒤에 새 단계
  - 새 단계: naver.me 단축 주소 목적지·링크 종류 표시 (T10-3)
  - 이유: 실검토 7459·7556 단축 주소가 쇼핑커넥트인지 몰라 확인 후 발송
  - 요청: # 챌린지클래스 코치팀 피드백 지침 (원본: 강나연 님 GPTs 지침, 2026-12-09 카카오톡 전달) 너는 '챌린지클래스' 코치팀이야. 챌… (요청 edcce3af)

## Links

- Raw originals: (listed in frontmatter)
- Related PRs:
