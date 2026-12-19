"""처음 쓰는 PC 준비: 설정값 입력(setup)과 점검(doctor). 설정값은 어디에도 출력하지 않는다."""
from __future__ import annotations

import getpass
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values, set_key

from .apis import PROVIDER_VARS, load_api_config
from .config import REQUIRED, load_lms_config


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    secret: bool = True


FIELDS = (
    Field("LMS_LOGIN_ID", "LMS 관리자 아이디", secret=False),
    Field("LMS_PASSWORD", "LMS 관리자 비밀번호"),
    Field("NAVER_AD_API_KEY", "네이버 검색광고 API 키 (액세스라이선스)"),
    Field("NAVER_AD_SECRET_KEY", "네이버 검색광고 비밀키"),
    Field("NAVER_AD_CUSTOMER_ID", "네이버 검색광고 CUSTOMER_ID"),
    Field("NAVER_HUB_CLIENT_ID", "NAVER API HUB Client ID"),
    Field("NAVER_HUB_CLIENT_SECRET", "NAVER API HUB Client Secret"),
    Field("YOUTUBE_API_KEY", "유튜브 API 키"),
)
SAFE_DEFAULTS = {"AUTO_APPROVE": "false", "MAX_APPROVALS_PER_RUN": "5", "LMS_MANAGER_ID": ""}


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str
    required: bool = True


# ---------- 순수 ----------
def plan_updates(current: dict, answers: dict) -> dict:
    """저장할 값. 빈 입력은 기존 값을 지우지 않고, 안전 기본값은 없을 때만 넣는다."""
    out = {k: v.strip() for k, v in answers.items() if (v or "").strip()}
    out.update({k: v for k, v in SAFE_DEFAULTS.items() if k not in current})
    return out


def check_python(version) -> Check:
    return Check("Python", tuple(version[:2]) >= (3, 11), f"{version[0]}.{version[1]} (3.11 이상 필요)")


def check_settings(env: dict) -> Check:
    missing = [k for k in REQUIRED if not (env.get(k) or "").strip()]
    return Check("LMS 설정", not missing, "입력됨" if not missing else "비어 있음: " + ", ".join(missing))


def format_checks(checks) -> str:
    mark = lambda c: "[정상]" if c.ok else ("[필수]" if c.required else "[선택]")
    lines = [f"{mark(c)} {c.name}: {c.detail}" for c in checks]
    ready = all(c.ok for c in checks if c.required)
    lines.append("결과: 사용 준비 완료" if ready else "결과: 아직 준비 안 됨 - [필수] 항목을 해결해 주세요")
    return "\n".join(lines)


def exit_code(checks) -> int:
    return 0 if all(c.ok for c in checks if c.required) else 1


# ---------- 입출력 ----------
def save_settings(path: Path, updates: dict) -> list[str]:
    """설정 파일에 저장하고, 다시 읽었을 때 값이 달라진 항목 이름을 돌려준다."""
    path.touch(exist_ok=True)
    for k, v in updates.items():
        set_key(str(path), k, v, quote_mode="always", encoding="utf-8")
    saved = dotenv_values(path)
    return [k for k, v in updates.items() if saved.get(k) != v]


def run_setup(path: Path, ask=input, ask_secret=getpass.getpass, out=print) -> int:
    current = dotenv_values(path) if path.exists() else {}
    out("값을 입력하고 Enter를 누르세요. 비밀번호와 키는 화면에 보이지 않는 것이 정상입니다.")
    out("이미 저장된 값을 그대로 두거나 나중에 넣으려면 그냥 Enter를 누르세요.")
    answers = {}
    for f in FIELDS:
        need = "필수" if f.name in REQUIRED else "선택"
        state = ", 저장된 값 있음" if (current.get(f.name) or "").strip() else ""
        answers[f.name] = (ask_secret if f.secret else ask)(f"[{need}{state}] {f.label}: ")
    bad = save_settings(path, plan_updates(current, answers))
    if bad:
        out("저장 후 확인에 실패한 항목: " + ", ".join(bad))
        return 1
    out("저장했습니다. 이 파일은 이 PC에만 있고 Git에 올라가지 않습니다.")
    return 0


def _attempt(name: str, fn, required: bool = True) -> Check:
    try:
        ok, detail = fn()
    except Exception as e:  # 예외 원문에는 요청 주소 등이 섞일 수 있어 종류만 보여 준다
        ok, detail = False, f"실패 ({type(e).__name__})"
    return Check(name, ok, detail, required)


def _claude_reply():
    from .llm import claude_cli
    return bool(claude_cli("'준비됨'이라고만 답해 주세요.", timeout=180).strip()), "응답 확인"


def _lms_login(env: dict):
    from .lms_client import LmsClient
    LmsClient(load_lms_config(env)).login()
    return True, "로그인 성공 (읽기만 확인, 쓰기 없음)"


def run_checks(path: Path) -> list[Check]:
    env = dotenv_values(path) if path.exists() else {}
    checks = [check_python(sys.version_info)]
    if shutil.which("claude"):
        checks.append(_attempt("Claude Code", _claude_reply))
    else:
        checks.append(Check("Claude Code", False, "claude 명령을 찾을 수 없음 - 설치와 로그인 필요"))
    settings = check_settings(env)
    checks.append(settings)
    if settings.ok:
        checks.append(_attempt("LMS 로그인", lambda: _lms_login(env)))
    cfg = load_api_config(path)
    names = {"searchad": "검색광고 API", "hub": "API HUB", "youtube": "유튜브 API"}
    live = {}
    if len(cfg.missing()) < len(PROVIDER_VARS):
        try:
            from .apis import live_status
            live = {r["provider"].replace("hub_blog", "hub"): r["ok"] for r in live_status(cfg)}
        except Exception:
            live = {}
    for p, label in names.items():
        if p in cfg.missing():
            checks.append(Check(label, False, "키 없음 - 없어도 피드백은 만들어짐", required=False))
        else:
            ok = bool(live.get(p))
            checks.append(Check(label, ok, "호출 성공" if ok else "호출 실패 - 키를 확인", required=False))
    on = str(env.get("AUTO_APPROVE") or "false").strip().lower() in ("1", "true", "yes", "on")
    checks.append(Check("자동 승인", not on, "켜져 있음 - LMS에 실제로 씀" if on else "꺼짐 (초안만 만듦)", required=False))
    return checks
