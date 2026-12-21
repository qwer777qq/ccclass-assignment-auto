# Test Plan — LMS 피드백 입력 + 자동 승인 + 처리 기록 + 상시 실행

## Overview

자동 승인 대상 선정, 실행 상한, 사전/사후 확인, 중복 방지, 처리 기록, 킬스위치, 실행 잠금을 가짜 브라우저로 검증한다. 실제 승인은 `live` 표시 + 테스트 과제로만.

## Test scenarios

### T1. auto_approve만 승인 행동

- **Setup**: 결과 4건 — auto_approve 2, needs_review 1, hold 1.
- **Run**: `selectActionable(results)`
- **Expected**: approve 2건, queue 2건.
- **Pass criterion**: needs_review·hold는 입력 행동 없음.

### T2. 킬스위치 AUTO_APPROVE=false

- **Setup**: auto_approve 2건, Settings.auto_approve=False.
- **Run**: `applyRunLimits`
- **Expected**: approve 0건, 모두 queue(초안 저장).

### T3. 실행당 승인 상한

- **Setup**: auto_approve 7건, MAX_APPROVALS_PER_RUN=5.
- **Expected**: approve 5건, 나머지 2건 다음 실행으로(기록에 미처리).

### T4. 사전 확인 — 이미 처리됨

- **Setup**: 가짜 브라우저 상세 화면 상태=승인완료(다른 코치가 처리).
- **Run**: `preCheck(action)`
- **Expected**: Skip(reason="already_processed"), 쓰기 없음.

### T5. 사전 확인 — 기존 피드백 존재

- **Setup**: 상태=검토대기, 피드백 란에 이미 내용.
- **Expected**: Skip(reason="feedback_exists").

### T6. 정상 입력·승인·사후 확인

- **Setup**: 가짜 브라우저 — 입력·승인 후 새로고침하면 상태=승인완료, 피드백 본문 동일.
- **Run**: 전체 쓰기 흐름.
- **Expected**: Outcome=완료, 기록에 시각·LMS ID.
- **Pass criterion**: 입력 1회, 승인 클릭 1회.

### T7. 결과 불명확 → 재클릭 없음

- **Setup**: 승인 클릭 후 타임아웃, 새로고침 시 상태 판별 불가.
- **Expected**: Outcome=게시 확인 필요, 추가 click 0회.

### T8. 사후 확인 불일치

- **Setup**: 새로고침 후 저장된 피드백이 앞부분만 잘려 있음.
- **Expected**: Outcome=게시 확인 필요, 사유 `body_mismatch`.

### T9. PUT은 status "승인"만, 반려·가승인·삭제 없음

- **Setup**: 가짜 transport가 모든 요청 기록, 전체 run(가짜 결과 auto_approve·needs_review·hold 섞임).
- **Pass criterion**: PUT body의 status는 전부 "승인", DELETE 0회, needs_review·hold 건의 PUT 0회. `submit_and_approve`에 다른 status를 넘길 방법이 API에 없음.

### T9-1. 발송본 → LMS HTML 변환

- **Setup**: 발송본 텍스트 — 빈 줄로 나뉜 문단, "- " 목록 줄, `<`·`&` 포함 문장, 이모지.
- **Run**: `to_lms_html(text)`
- **Expected**: 줄마다 `<p>…</p>`, 빈 줄은 `<p>&nbsp;</p>`, `<`·`&` 이스케이프, 이모지 보존.
- **Pass criterion**: 결과에 `<script`·속성 있는 태그 없음.

### T10. 처리 기록 형식·덮어쓰기 방지

- **Setup**: 기존 기록에 ID=1 완료. 이번 실행에서 ID=1 다시 등장(오류 상황).
- **Expected**: 새 행동 생성 안 됨, 기존 완료 기록 유지(JSONL append-only).

### T11. 처리 기록 → 다음 수집에서 제외

- **Setup**: 이번 실행 완료 기록 2건.
- **Run**: lms-collect-pending의 `excludeProcessed`에 기록 전달.
- **Expected**: 2건 제외.

### T12. 실행 잠금

- **Setup**: lock 파일 존재(다른 실행 진행 중, 생성 10분 이내).
- **Run**: `python -m lms_review run`
- **Expected**: 즉시 종료, 코드 0, 로그 "already running". 오래된 lock(예: 2시간)은 정리 후 실행.

### T13. 오케스트레이터 끝까지 흐름(가짜 전체)

- **Setup**: 가짜 수집(3건: 정상/본문 실패/보류 사유), 가짜 본문·API·LLM·브라우저.
- **Run**: `run()`
- **Expected**: 정상 1건 완료, 본문 실패 1건 queue(코치 안내), 보류 1건 hold queue. 콘솔 요약에 3건 상태.

### T14. 비밀값 비노출

- **Setup**: 로그·처리 기록·queue 파일 전체 검사.
- **Pass criterion**: LMS 비밀번호·API 키 문자열 없음.

### T15. (live) 테스트 과제 1건 자동 승인

- **Setup**: 코치가 만든 테스트 과제, `-m live`, AUTO_APPROVE=true, MAX_APPROVALS_PER_RUN=1.
- **Run**: `python -m lms_review run --only <테스트과제ID>`
- **Expected**: 피드백 입력·승인, 수강생 화면 표시를 사람이 확인.

### T17. 새 PC 설정 입력 (사용자 요청 2026-12-19)

- **근거**: 강나연 대표님 PC의 Claude가 셋업을 진행하되 비밀번호·키는 채팅에 남지 않아야 함.
- **Expected**: `setup`이 별도 창에서 값을 받아 `.env.local`에 저장. 입력값은 출력 안 함, 빈 입력은 기존 값 유지, AUTO_APPROVE는 없을 때만 false. 저장 후 다시 읽어 값이 달라지면 항목 이름을 알리고 실패.

### T18. 점검(doctor)

- **Expected**: Python·Claude·LMS 로그인(읽기)·API를 확인하고 값 없이 상태만 출력. 필수 항목이 안 되면 종료 코드 1, 선택 항목(API 키)은 없어도 0.

### T19. 한글 Windows 기본 출력에서 멈추지 않음 (실측 2026-12-19)

- **근거**: cp949 출력에서 과제 제목의 이모지 때문에 `collect -v`가 UnicodeEncodeError로 중단.
- **Expected**: 출력 인코딩과 무관하게 이모지가 든 제목을 출력.

### T20. 발송본 서식 = 나연님 실제 승인 피드백 (실측 2026-12-21)

- **근거**: 나연님 승인 피드백 72건(1·2주차) 모두 섹션 제목 `<h2><strong>`, 2번 섹션 소제목 `<p><strong>`. 대표님 요청 "수강생 가독성을 위해 서식 유지". 기존 `to_lms_html`은 모두 `<p>`라 서식이 사라졌음.
- **Expected**: "1.·2.·3." 섹션 제목 줄 → `<h2><strong>`. 2번 섹션 안에서 30자 이하이고 문장부호·'다/요'로 끝나지 않으며 ①·인용부호·'-'로 시작하지 않는 줄 → `<p><strong>`. 나머지(인용, ①②③, 2번 밖의 짧은 줄)는 `<p>`. HTML 이스케이프와 속성 없는 태그 규칙(T9-1)은 유지. 검토 결과에 `<번호>.html`도 저장. 본문의 `[[ ]]`→`<strong>`, `{{ }}`→`<u>`(이스케이프 뒤 변환, 짝 없는 표시는 삭제).

## How to run

```bash
python -m pytest tests/test_lms_submit.py tests/test_setup_wizard.py -v
```

## Pass criteria

- T1~T14, T17~T19 통과, T15 사람이 확인.

## Related Documents

- `../../raw/stale/20261216-lms-auto-review-requirements.md`
