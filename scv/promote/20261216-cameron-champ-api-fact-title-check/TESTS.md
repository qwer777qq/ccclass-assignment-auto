# Test Plan — 검색 API 기반 키워드·제목 검수 근거 수집

## Overview

설정 로딩·서명·응답 해석·근거 생성을 네트워크 없이 검증한다. 실제 호출은 `live` 표시이며 할당량을 소비한다.

## Test scenarios

### T1. .env.local만 명시적으로 읽음

- **Setup**: 프로세스 환경변수에 `NAVER_AD_API_KEY=FROM_ENV`, 임시 `.env.local`에 다른 값.
- **Run**: `loadApiConfig(path=tmp/.env.local)`
- **Expected**: `.env.local` 값 사용, 프로세스 값 무시.
- **Pass criterion**: 결과 값 == 파일 값.

### T2. 누락 공급자만 보류

- **Setup**: YouTube 키 없음, 나머지 있음.
- **Run**: `loadApiConfig`
- **Expected**: youtube 상태 `not_configured`, 다른 공급자 정상.
- **Pass criterion**: 오류로 전체 중단 안 함, 누락 이름만 표시.

### T3. 설정 객체 repr 마스킹

- **Run**: `repr(cfg)`, 로그 포매터 통과 문자열.
- **Pass criterion**: 6개 값 중 어떤 값도, 끝 4자리도 포함 안 됨.

### T4. SearchAd 서명 벡터

- **Setup**: 고정 ts=`1700000000000`, method=`GET`, path=`/keywordstool`, secret=`test-secret`.
- **Run**: `signSearchAd(ts, method, path, secret)`
- **Expected**: `base64(hmac_sha256(secret, "1700000000000.GET./keywordstool"))`와 일치.
- **Pass criterion**: 문자열 일치.

### T5. 검색량 해석 — 정확한 숫자

- **Setup**: `{"relKeyword":"서랍정리","monthlyPcQcCnt":1200,"monthlyMobileQcCnt":8800,"compIdx":"중간"}`
- **Run**: `interpretSearchAd(resp)`
- **Expected**: pc=1200, mobile=8800, total=10000, status=ok, ad_competition="중간".
- **Pass criterion**: 필드 일치, 필드 이름이 `ad_competition`(블로그 경쟁도 아님).

### T6. "< 10" 범위값 유지

- **Setup**: monthlyPcQcCnt=`"< 10"`, mobile=50.
- **Expected**: pc_raw=`"< 10"`, status=range, total=None.
- **Pass criterion**: 0·5·9로 대체 안 됨, total 미계산.

### T7. 명시적 0 vs 미반환 vs 오류 구분

- **Setup**: (a) 0 반환 (b) 해당 키워드 없음 (c) HTTP 401 (d) HTTP 429 (e) 타임아웃.
- **Expected**: zero / missing / auth_failed / rate_limited / error.
- **Pass criterion**: (b)~(e) 어느 것도 검색량 0으로 기록 안 됨.

### T7-1. API HUB 블로그 검색 해석 + text/plain JSON (2026-12-16 실측 추가)

- **근거**: 공식 규격 `GET https://naverapihub.apigw.ntruss.com/search/v1/blog`, 헤더 `X-NCP-APIGW-API-KEY-ID`/`X-NCP-APIGW-API-KEY`. 실호출 응답이 JSON인데 content-type은 `text/plain;charset=UTF-8`.
- **Setup**: (a) `{"total":56692992}` 200 (b) 401 (c) 429 (d) content-type text/plain인 JSON 200.
- **Expected**: (a) total=56692992 ok (b) auth_failed (c) total None (d) ok, total 파싱.

### T8. 같은 의도 검색어 비교는 3~5개

- **Setup**: 후보 8개.
- **Run**: `buildQueryPlan(candidates)`
- **Expected**: 검색광고 요청 키워드 최대 5개, 중복·공백 정규화.

### T9. 상대 비교는 유효값 3개 이상일 때만

- **Setup**: ok 상태 2개 + range 1개.
- **Run**: `buildEvidence(metrics)`
- **Expected**: 낮음/중간/높음 판정 없음, `insufficient_data` 경고.

### T10. 키워드 후보 추출

- **Setup**: BlogPost(제목 "겨울 서랍 정리 방법 5가지", 본문에 "서랍 정리" 6회).
- **Run**: `extractKeywordCandidates(post)`
- **Expected**: "서랍 정리", "서랍 정리 방법" 포함, 조사·숫자만 있는 토큰 제외.

### T10-1. 조사·불용어 제거, 구간 경계 유지 (실측 품질 개선 2026-12-16)

- **근거**: 실제 제목 3개 실행 결과 "만들기 40년", "건강을 위한", "전에 꼭" 같은 의미 없는 후보가 월간 <10으로 다수 나옴.
- **Setup**: 제목 "겨울 건강을 위한 가습기 추천 전에 꼭 알아야 할 것｜초음파식·가열식·기화식 차이와 올바른 사용법", "감바스 만들기, 40년 경력 호텔 셰프가 알려주는 … 감바스 레시피".
- **Expected**: "가습기 추천", "겨울 건강", "감바스 만들기", "감바스 레시피" 포함. "건강을 위한", "전에 꼭", "꼭 알아야", "만들기 40년" 없음. 조사로 끝나는 후보 없음.

### T10-4. 조사처럼 끝나는 고유명사 보존 (실측 2026-12-16, 과제 7376)

- **근거**: 제목 "어벤저스 둠스데이 개봉일 …"에서 '이'를 조사로 떼어 "어벤저스 둠스데"를 조회함. 글의 핵심 키워드 근거가 빠짐.
- **Setup**: 제목 "어벤저스 둠스데이 개봉일 한국 예매", 본문에 "둠스데이"가 여러 번 나옴. 별도로 제목 "블로그를 시작하는 방법"·본문에 "블로그"만 나옴.
- **Expected**: "어벤저스 둠스데이" 포함, "어벤저스 둠스데" 없음. 본문이 낱말 전체를 쓰지 않으면 조사는 그대로 뗌(T10-1 유지: 본문 없을 때 "셰프가" → "셰프").

### T10-2. 검색광고가 반환한 실제 연관어 선택

- **Setup**: keywordList에 감바스레시피(씨앗 자신), 감바스 45000, 감바스만들기, 감바스소스(<10), 새우요리(씨앗 핵심어 미포함).
- **Run**: `pick_related(200, body, ["감바스 레시피"], limit=3)`
- **Expected**: ["감바스", "감바스만들기", "감바스소스"] — 씨앗 첫 단어 포함, 씨앗 자신 제외, 정확한 값 큰 순, 범위값은 뒤. 오류 응답이면 빈 목록.

### T10-3. 근거 행에 출처 표시

- **Expected**: 제목에서 만든 후보는 `title_ngram`, 검색광고 반환 연관어는 `verified_related_expression`.

### T11. 같은 날 같은 검색어 캐시

- **Setup**: 가짜 HTTP 클라이언트, 같은 검색어 2회 요청.
- **Expected**: HTTP 호출 1회.

### T12. 로그에 키·서명·키 포함 URL 없음

- **Setup**: 로깅 캡처, 가짜 클라이언트로 3개 공급자 호출(YouTube는 key 쿼리 포함 URL).
- **Pass criterion**: 캡처 로그에 키 값·서명·`key=` 쿼리 없음.

### T13. (live) 공급자별 시험 호출

- **Setup**: `.env.local` 실제 키, `-m live`. 할당량 소비 안내.
- **Run**: `python -m lms_review api-status --live`
- **Expected**: 공급자, 확인 시각, 기능, HTTP 상태, 성공 여부 표.
- **Pass criterion**: 키 일부도 출력 없음.

## How to run

```bash
python -m pytest tests/test_api_evidence.py -v
```

## Pass criteria

- T1~T12 통과, T13 live 실행 결과 사람이 확인.

## Related Documents

- `../../raw/stale/20261216-lms-auto-review-requirements.md`
