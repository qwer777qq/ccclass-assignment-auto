import io
import sys

from dotenv import dotenv_values

from lms_review import __main__ as cli
from lms_review.setup_wizard import (
    FIELDS, Check, check_python, check_settings, exit_code, format_checks, plan_updates, run_setup, save_settings,
)

PW = "p'a\"s #1$ \\x=한글"


def _run(path, values):
    lines = []
    ask = lambda prompt: next(values)
    code = run_setup(path, ask=ask, ask_secret=ask, out=lines.append)
    return code, "\n".join(lines)


def test_t17_saves_and_never_prints_values(tmp_path):
    p = tmp_path / ".env.local"
    code, out = _run(p, iter(["coach", PW] + [""] * (len(FIELDS) - 2)))
    env = dotenv_values(p)
    assert code == 0 and env["LMS_LOGIN_ID"] == "coach" and env["LMS_PASSWORD"] == PW
    assert env["AUTO_APPROVE"] == "false" and env["LMS_MANAGER_ID"] == ""
    assert PW not in out and "coach" not in out


def test_t17_blank_keeps_existing(tmp_path):
    p = tmp_path / ".env.local"
    save_settings(p, {"LMS_LOGIN_ID": "old", "LMS_PASSWORD": "oldpw", "AUTO_APPROVE": "true"})
    code, _ = _run(p, iter([""] * len(FIELDS)))
    env = dotenv_values(p)
    assert code == 0 and env["LMS_LOGIN_ID"] == "old" and env["LMS_PASSWORD"] == "oldpw"
    assert env["AUTO_APPROVE"] == "true"  # 사람이 정한 값은 바꾸지 않음
    assert "AUTO_APPROVE" not in plan_updates({"AUTO_APPROVE": "true"}, {})


def test_t17_reports_value_changed_by_file_format(tmp_path):
    assert save_settings(tmp_path / ".env.local", {"LMS_PASSWORD": "a${NOPE}b"}) == ["LMS_PASSWORD"]


def test_t18_checks():
    assert check_python((3, 13)).ok and not check_python((3, 10)).ok
    c = check_settings({"LMS_LOGIN_ID": "coach-id"})
    assert not c.ok and "LMS_PASSWORD" in c.detail and "coach-id" not in c.detail
    optional = [Check("a", True, "x"), Check("b", False, "y", required=False)]
    assert exit_code(optional) == 0 and "준비 완료" in format_checks(optional)
    assert exit_code([c]) == 1 and "아직" in format_checks([c])


def test_t19_cp949_console_does_not_crash(monkeypatch):
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp949")
    monkeypatch.setattr(sys, "stdout", stream)
    cli._use_utf8_output()
    print("1\ufe0f\u20e3 검색형")
    stream.flush()
    assert "검색형" in raw.getvalue().decode("utf-8")
