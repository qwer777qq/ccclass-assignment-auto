"""처리 기록(JSONL, append-only)."""
import json
from pathlib import Path

DEFAULT_LOG = Path(__file__).resolve().parents[1] / "data" / "processed.jsonl"  # 실행 폴더와 무관


def load_processed_ids(path: Path = DEFAULT_LOG) -> set[str]:
    if not path.exists():
        return set()
    ids = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                ids.add(str(json.loads(line)["submission_id"]))
            except (ValueError, KeyError):
                continue
    return ids


def append_record(record: dict, path: Path = DEFAULT_LOG) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
