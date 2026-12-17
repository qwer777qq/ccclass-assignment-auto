"""LMS 접속 설정. 값은 호출자가 넘긴 env dict(.env.local)에서만 읽는다."""
from dataclasses import dataclass, field

# 관리자 사이트 JS(helper-request.min.js)에 공개로 박혀 있는 고정 헤더 값. 비밀 아님.
DEFAULT_AUTH_HEADER = "sgfAJwHDMSCcDkAfYgRSIG"
DEFAULT_BASE_URL = "https://qrssaw0002.mycafe24.com/lms-service/public/api"


class MissingConfig(Exception):
    """필수 설정 누락. 메시지에는 설정 이름만 담는다."""


@dataclass(frozen=True)
class LmsConfig:
    login_id: str = field(repr=False)
    password: str = field(repr=False)
    base_url: str = DEFAULT_BASE_URL
    mall_id: str = "qrssaw002"
    shop_no: str = "1"
    auth_header: str = field(default=DEFAULT_AUTH_HEADER, repr=False)
    rider_override: str | None = None

    @property
    def api_root(self) -> str:
        return f"{self.base_url}/{self.mall_id}/{self.shop_no}"


REQUIRED = ("LMS_LOGIN_ID", "LMS_PASSWORD")


def load_lms_config(env: dict) -> LmsConfig:
    missing = [k for k in REQUIRED if not (env.get(k) or "").strip()]
    if missing:
        raise MissingConfig("설정 누락: " + ", ".join(missing))
    return LmsConfig(
        login_id=env["LMS_LOGIN_ID"].strip(),
        password=env["LMS_PASSWORD"],
        base_url=env.get("LMS_BASE_URL") or DEFAULT_BASE_URL,
        mall_id=env.get("LMS_MALL_ID") or "qrssaw002",
        shop_no=env.get("LMS_SHOP_NO") or "1",
        auth_header=env.get("LMS_AUTH_HEADER") or DEFAULT_AUTH_HEADER,
        rider_override=env.get("LMS_RIDER_ID") or None,
    )
