"""cafe24 LMS 내부 JSON API 얇은 HTTP 어댑터.

실측(2026-12-16): POST login(multipart email/password) → {success, code}; code = PHPSESSID.
모든 요청에 고정 Authorization 헤더.
"""
from typing import Any

from .config import LmsConfig


class LoginFailed(Exception):
    """로그인 실패 또는 재로그인 후에도 세션 무효. 메시지에 계정 정보 없음."""


class LmsApiError(Exception):
    pass


def _is_json(resp) -> bool:
    return "application/json" in (resp.headers.get("content-type") or "")


def _session_expired(resp) -> bool:
    return resp.status_code in (401, 403) or not _is_json(resp)


class LmsClient:
    def __init__(self, config: LmsConfig, transport=None, timeout: float = 30):
        if transport is None:
            import requests

            transport = requests.Session()
        self._cfg = config
        self._tr = transport
        self._timeout = timeout
        self._session_code: str | None = None

    def __repr__(self) -> str:
        return f"LmsClient(api_root={self._cfg.api_root!r}, logged_in={self._session_code is not None})"

    # -- internals --
    def _headers(self) -> dict:
        h = {"Authorization": self._cfg.auth_header}
        if self._session_code:
            h["Cookie"] = f"PHPSESSID={self._session_code}"
        return h

    def _url(self, path: str) -> str:
        return f"{self._cfg.api_root}/{path}"

    # -- public --
    def login(self) -> None:
        resp = self._tr.request(
            "POST",
            self._url("login"),
            headers={"Authorization": self._cfg.auth_header},
            files={"email": (None, self._cfg.login_id), "password": (None, self._cfg.password)},
            timeout=self._timeout,
        )
        body = resp.json() if _is_json(resp) else {}
        if resp.status_code != 200 or not body.get("success") or not body.get("code"):
            self._session_code = None
            raise LoginFailed(f"LMS 로그인 실패 (HTTP {resp.status_code})")
        self._session_code = str(body["code"])

    def get(self, path: str, params: dict | None = None) -> Any:
        if self._session_code is None:
            self.login()
        for attempt in (1, 2):
            resp = self._tr.request(
                "GET", self._url(path), headers=self._headers(), params=params or {}, timeout=self._timeout
            )
            if not _session_expired(resp):
                if resp.status_code >= 400:
                    raise LmsApiError(f"GET {path} HTTP {resp.status_code}")
                return resp.json()
            if attempt == 1:
                self.login()
        raise LoginFailed(f"LMS 세션 재로그인 후에도 만료 응답 (GET {path})")

    def put_once(self, path: str, payload: dict) -> tuple[int, Any]:
        """쓰기 요청 1회. 재시도·재로그인 없음(결과가 불명확하면 호출부가 '게시 확인 필요'로 처리).

        → (HTTP 상태, JSON 본문 | None). 네트워크 예외는 (0, None).
        """
        if self._session_code is None:
            self.login()
        try:
            resp = self._tr.request(
                "PUT", self._url(path), headers=self._headers(), json=payload, timeout=self._timeout
            )
        except Exception:
            return 0, None
        return resp.status_code, (resp.json() if _is_json(resp) else None)
