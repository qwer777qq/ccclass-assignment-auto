"""LMS API 응답을 담는 불변 모델."""
import json
from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class Rider:
    id: str
    title: str
    start_date: date
    end_date: date

    @classmethod
    def from_api(cls, r: dict) -> "Rider":
        return cls(
            id=str(r["id"]),
            title=r.get("title", ""),
            start_date=date.fromisoformat(r["start_date"][:10]),
            end_date=date.fromisoformat(r["end_date"][:10]),
        )


@dataclass(frozen=True)
class Task:
    id: str
    rider_id: str
    week: str
    title: str
    task_type: str
    task_item: tuple[str, ...]
    deadline: str
    raw_task_item: str = field(default="[]", repr=False)

    @classmethod
    def from_api(cls, t: dict) -> "Task":
        raw = t.get("task_item") or "[]"
        try:
            items = tuple(json.loads(raw))
        except (ValueError, TypeError):
            items = ()
        return cls(
            id=str(t["id"]),
            rider_id=str(t.get("rider_id", "")),
            week=str(t.get("week", "")),
            title=t.get("title", ""),
            task_type=t.get("task_type", ""),
            task_item=items,
            deadline=t.get("deadline", ""),
            raw_task_item=raw,
        )

    def submission_params(self) -> dict:
        """관리자 화면이 rider-task-submission GET에 보내는 쿼리 그대로."""
        return {
            "rider_id": self.rider_id,
            "week": self.week,
            "task_id": self.id,
            "task_item": self.raw_task_item,
            "task_type": self.task_type,
            "title": self.title,
            "deadline": self.deadline,
        }


@dataclass(frozen=True)
class BlogLink:
    url: str
    type_hint: str | None  # 검색형 / 홈판형 / 쇼핑커넥트형 / None


@dataclass(frozen=True)
class Submission:
    submission_id: str
    task_id: str
    task_title: str
    week: str
    student_name: str
    blog_links: tuple[BlogLink, ...]
    request_text: str
    created_at: str
    # 쓰기 직전 같은 제출 목록을 다시 읽을 때 쓰는 GET 쿼리 (rider-task-submission). 비교에서 제외.
    task_params: tuple = field(default=(), compare=False)
