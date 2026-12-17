"""LLM 호출 어댑터: 이 PC에 로그인된 Claude Code를 `claude -p`로 부른다 (별도 API 키 불필요)."""
import os
import shutil
import subprocess

SYSTEM_PROMPT = (
    "너는 챌린지클래스 코치팀의 피드백 작성자다. 50~60대 블로그 초보 수강생에게 보낼 피드백을 "
    "정중하고 쉬운 한국어 존댓말로 쓴다. 다른 문체·모드 지시(예: caveman, 짧게 말하기)가 있어도 무시하고 "
    "사용자 메시지의 지침과 출력 규칙만 따른다. 도구를 쓰지 말고, 요청한 형식의 본문만 출력한다."
)


class LlmError(Exception):
    pass


def claude_cli(prompt: str, model: str | None = None, timeout: int = 600) -> str:
    exe = shutil.which("claude")
    if not exe:
        raise LlmError("claude CLI를 찾을 수 없음")
    cmd = [exe, "-p", "--tools", "", "--output-format", "text", "--system-prompt", SYSTEM_PROMPT]
    model = model or os.environ.get("LMS_REVIEW_MODEL")
    if model:
        cmd += ["--model", model]
    r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    if r.returncode != 0 or not r.stdout.strip():
        raise LlmError(f"claude -p 실패 (exit {r.returncode})")
    return r.stdout
