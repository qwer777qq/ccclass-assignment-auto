# 챌린지클래스 과제 자동검사

cafe24 LMS 검토대기 블로그 과제를 모아 네이버 블로그 본문·검색 근거를 확인하고, 코치 지침대로 피드백을 만들어 자동 검사한 뒤 (설정 시) LMS에 입력·승인한다.

> 처음 쓰시는 분은 **[HANDOFF.md](HANDOFF.md)** (인수인계 문서)부터 읽으세요.

## 설치

```bash
pip install -e .[dev]
python -m playwright install chromium   # 본문을 HTTP로 못 읽을 때만 사용
```

`.env.example`을 `.env.local`로 복사해 값을 채운다. 이 파일은 Git에 올리지 않는다.
LLM은 로컬 `claude` CLI(`claude -p`)를 쓴다.

## 명령

```bash
python -m lms_review collect -v                 # 검토대기 목록 (읽기 전용)
python -m lms_review fetch-body <블로그URL> --full
python -m lms_review api-status --live          # 검색 API 연결 확인
python -m lms_review review --submission <id>   # 1건 피드백 생성·검사 (LMS 쓰기 없음)
python -m lms_review review-batch --limit 5     # 여러 건 (LMS 쓰기 없음)
python -m lms_review run --dry-run              # 수집→검토→판정→기록 한 바퀴 (LMS 쓰기 없음)
python -m lms_review run                        # AUTO_APPROVE=true 일 때만 입력·승인
python -m pytest                                # 단위 테스트 (live 표시는 제외)
```

결과는 `data/` 아래(`reviews/`, `processed.jsonl`, `queue.jsonl`)에 쌓이며 Git에 올리지 않는다.

## 자동 승인 설정 (.env.local)

- `AUTO_APPROVE` — 기본 꺼짐. `true`일 때만 LMS에 쓴다.
- `MAX_APPROVALS_PER_RUN` — 실행당 승인 상한(기본 5).
- `LMS_MANAGER_ID` — 승인자로 기록될 관리자 ID. 비어 있으면 승인하지 않고 코치 확인 대기로 보낸다.

주기 실행: `powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Minutes 30`

## 개발 계획

`scv/promote/` 아래 단계별 PLAN.md·TESTS.md가 명세다.
