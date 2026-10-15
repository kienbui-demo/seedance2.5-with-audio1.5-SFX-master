"""A shared request cap across stages/runs of one customer order."""
from contextlib import contextmanager
import json
from pathlib import Path

from .config import UserError


class RequestBudget:
    def __init__(self, path: Path, limit: int):
        self.path, self.limit = path, limit

    @contextmanager
    def locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock = self.path.with_suffix(self.path.suffix + ".lock")
        try:
            lock.mkdir()
        except FileExistsError:
            raise UserError("Order budget is locked by another worker; resume after it finishes.") from None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {
                "version": 1, "max_posts": self.limit, "reservations": {}}
            if data.get("version") != 1 or data.get("max_posts") != self.limit or not isinstance(data.get("reservations"), dict):
                raise UserError("Order budget configuration changed; do not reset it to hide previous spending.")
            yield data
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp.replace(self.path)
        except (OSError, ValueError, KeyError):
            raise UserError("Cannot read or persist the shared order budget; no new POST is permitted.") from None
        finally:
            lock.rmdir()

    def reserve(self, identity: str, provider: str, operation: str, attempt: int):
        with self.locked() as data:
            if identity in data["reservations"]:
                raise UserError("This request already reserved an order credit. Inspect/recover its checkpoint before resubmitting.")
            if len(data["reservations"]) >= self.limit:
                raise UserError("Shared order POST budget exhausted; no further API request was submitted.")
            data["reservations"][identity] = {"provider": provider, "operation": operation,
                                                "attempt": attempt, "status": "reserved"}

    def finish(self, identity: str, status: str):
        with self.locked() as data:
            data["reservations"][identity]["status"] = status

    def summary(self):
        if not self.path.exists():
            return {"max_posts": self.limit, "reserved_posts": 0, "remaining_posts": self.limit}
        with self.locked() as data:
            used = len(data["reservations"])
            return {"max_posts": self.limit, "reserved_posts": used, "remaining_posts": self.limit - used,
                    "by_provider": {p: sum(x["provider"] == p for x in data["reservations"].values())
                                    for p in sorted({x["provider"] for x in data["reservations"].values()})},
                    "note": "Includes reserved, rejected and uncertain calls; not invoice costs."}
