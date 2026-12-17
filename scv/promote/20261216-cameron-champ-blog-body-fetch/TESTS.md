# Test Plan — 네이버 블로그 본문 확보

## Overview

URL 정규화, HTML 파싱, 성공/실패 판정을 fixture로 검증한다. 실제 네이버 접속은 `live` 표시.

## Test scenarios

### T1. PC 주소 → 모바일 주소

- **Setup**: `https://blog.naver.com/abc123/223456789012`
- **Run**: `normalizeBlogUrl(url)`
- **Expected**: `https://m.blog.naver.com/abc123/223456789012`
- **Pass criterion**: 문자열 일치.

### T2. PostView 쿼리형 주소

- **Setup**: `https://blog.naver.com/PostView.naver?blogId=abc123&logNo=223456789012&redirect=Dlog`
- **Run**: `normalizeBlogUrl(url)`
- **Expected**: T1과 같은 모바일 주소.
- **Pass criterion**: 추적 파라미터 제거, 일치.

### T3. 이미 모바일 주소 / 공백·대문자 섞임

- **Setup**: `  HTTPS://M.blog.naver.com/abc123/223456789012?referrerCode=0 `
- **Run**: `normalizeBlogUrl(url)`
- **Expected**: 표준 모바일 주소.
- **Pass criterion**: 일치.

### T4. 네이버 블로그 아닌 링크

- **Setup**: `https://www.youtube.com/watch?v=x`, `https://cafe.naver.com/...`, 블로그 홈 `https://blog.naver.com/abc123`(글 번호 없음)
- **Run**: `normalizeBlogUrl(url)`
- **Expected**: `UnsupportedSource(reason)` — 블로그 홈은 reason=`no_post_id`.
- **Pass criterion**: 타입·reason 일치.

### T5. 스마트에디터 ONE 본문 파싱

- **Setup**: `tests/fixtures/blog/se_one.html`
- **Run**: `parseBlogPost(html)`
- **Expected**: 제목, 문단 순서, 이미지 수, 외부 링크 목록, 첫 4줄.
- **Pass criterion**: fixture 기대값 JSON과 일치.

### T6. 구버전 에디터 본문 파싱

- **Setup**: `tests/fixtures/blog/legacy.html`
- **Run/Expected/Pass**: T5와 동일 방식.

### T7. 제목만 있고 본문 없음 → 실패

- **Setup**: 제목만 있는 HTML.
- **Run**: `judgeFetchSuccess(parseBlogPost(html), url)`
- **Expected**: `BodyFetchFailed(reason="body_missing")`
- **Pass criterion**: 실패 타입.

### T8. 다른 글이 열림 → 실패

- **Setup**: 요청 logNo=111, HTML의 logNo=222.
- **Run**: `judgeFetchSuccess`
- **Expected**: `BodyFetchFailed(reason="post_mismatch")`

### T9. 삭제·비공개 글 → 실패

- **Setup**: `tests/fixtures/blog/deleted.html`
- **Expected**: `BodyFetchFailed(reason="unavailable")`

### T10. HTTP 실패 시 Playwright fallback

- **Setup**: 가짜 HTTP 페처가 본문 빈 HTML, 가짜 브라우저 페처가 정상 HTML.
- **Run**: 본문 확보 어댑터.
- **Expected**: 브라우저 페처 1회 호출 후 성공.
- **Pass criterion**: 두 페처 호출 순서 HTTP → 브라우저.

### T10-1. 쇼핑커넥트 상품 카드 (실측 2026-12-17, 과제 7556·7564)

- **근거**: 쇼핑커넥트 글의 상품 카드(`se-component se-shopping-connect`)를 버려 본문 링크 0개로 보고됨 → 코치 메모가 "상품 링크 확인 못 함"으로 끝남.
- **Setup**: SE ONE 본문에 상품 카드 1개(affiliate 링크 brandconnect.naver.com, 상품명) + 텍스트.
- **Expected**: 블록 kind="product", text=상품명, src=affiliate 링크. links에 affiliate 링크 포함. `product_count`=1.

### T10-2. 네이버 자동 광고 안내 배너 (실측 2026-12-17, 과제 7564)

- **근거**: 네이버가 쇼핑커넥트 글 본문 위에 넣는 배너("이 글에는 쇼핑 커넥트 상품이 포함되어 있으며, 상품 판매 시 크리에이터는 수수료를 받습니다.")가 본문 컨테이너 밖이라 누락 → 피드백이 "수수료 안내 없음"으로 사실과 다르게 지적.
- **Setup**: `.se-main-container` 앞에 `.se-line-banner .se-shopping-connect-line-banner p` 배너.
- **Expected**: `post.notices`에 배너 문장. 프롬프트의 글 정보에 "네이버 자동 안내(글 맨 위)"로 그 문장이 들어감.

### T10-3. 단축 주소(naver.me) 목적지·링크 종류 (실측 2026-12-17, 과제 7459·7556)

- **근거**: 본문의 naver.me 단축 주소가 쇼핑커넥트인지 몰라 '확인 후 발송' 2건. 실제로는 둘 다 brandconnect.naver.com/affiliates(쇼핑커넥트)로 307 이동.
- **Run**: `classify_link(url)`, `resolve_short_links(post, head_fn)` (head_fn은 가짜).
- **Expected**: brandconnect.naver.com/affiliates → "쇼핑커넥트", smartstore.naver.com·brand.naver.com 상품 → "일반 스토어 상품", naver.me → 목적지로 분류. 목적지를 못 얻으면 "확인 못 함". 요청 실패가 본문 확보를 실패시키지 않음. 프롬프트 본문 링크에 "→ 쇼핑커넥트" 표시.

### T11. (live) 실제 과제 링크

- **Setup**: 공개 테스트 글 링크, `-m live`.
- **Run**: `python -m lms_review fetch-body <url>`
- **Expected**: 제목·본문 출력, 사람이 화면과 대조.

## How to run

```bash
python -m pytest tests/test_blog_body.py -v
```

## Pass criteria

- T1~T10 통과, T11 live 대조 확인.

## Related Documents

- `../../raw/stale/20261216-lms-auto-review-requirements.md`
