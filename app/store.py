"""상태 저장소 — /tmp JSON에 원자적(atomic)으로 저장하고 최대 100건을 유지한다.

삭제 우선순위: 오래된 '완료 + 확인(acked)' 항목부터 버린다.
pending(대기)과 미확인(done이지만 acked=false) 항목은 보존한다.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

KST = timezone(timedelta(hours=7))  # 표시용이 아니라 저장은 UTC, 이 상수는 외부 참조용으로 남긴다.


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class Store:
    def __init__(self, path: str, max_items: int = 100):
        self.path = path
        self.max_items = max_items
        self._lock = threading.RLock()
        self._state: dict[str, Any] = {"items": [], "meetings": {}}
        self._load()

    # ---------- persistence ----------
    def _load(self) -> None:
        with self._lock:
            try:
                with open(self.path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                if isinstance(data, dict) and isinstance(data.get("items"), list):
                    data.setdefault("meetings", {})
                    self._state = data
            except FileNotFoundError:
                self._state = {"items": [], "meetings": {}}
            except (json.JSONDecodeError, OSError):
                # 깨진 파일은 버리지 않고 옆으로 옮겨 둔 뒤 빈 상태로 시작한다.
                try:
                    os.replace(self.path, f"{self.path}.corrupt")
                except OSError:
                    pass
                self._state = {"items": [], "meetings": {}}

    def _save_locked(self) -> None:
        directory = os.path.dirname(self.path) or "."
        os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=directory, prefix=".state-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self._state, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.path)
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def _trim_locked(self) -> None:
        items: list[dict[str, Any]] = self._state["items"]
        excess = len(items) - self.max_items
        if excess <= 0:
            return
        kept: list[dict[str, Any]] = []
        # 오래된 것부터 훑으며 '완료 + 확인' 항목만 버린다.
        for item in items:
            if excess > 0 and item.get("status") == "done" and item.get("acked") is True:
                excess -= 1
                continue
            kept.append(item)
        self._state["items"] = kept

    # ---------- reading ----------
    def all_items(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._state["items"]]

    def get(self, item_id: str) -> dict[str, Any] | None:
        with self._lock:
            for item in self._state["items"]:
                if item["id"] == item_id:
                    return dict(item)
        return None

    def meeting(self, meeting_id: str) -> dict[str, Any] | None:
        with self._lock:
            meeting = self._state["meetings"].get(meeting_id)
            return dict(meeting) if meeting else None

    def pending(self, sources: Iterable[str] | None = None, limit: int | None = None) -> list[dict[str, Any]]:
        wanted = {s for s in (sources or []) if s}
        with self._lock:
            items = [
                dict(item)
                for item in self._state["items"]
                if item.get("status") == "pending" and (not wanted or item.get("source") in wanted)
            ]
        items.sort(key=lambda item: item.get("created_at") or "")
        return items[: limit or len(items)]

    def done(self, limit: int | None = None, include_acked: bool = True) -> list[dict[str, Any]]:
        with self._lock:
            items = [
                dict(item)
                for item in self._state["items"]
                if item.get("status") == "done" and (include_acked or not item.get("acked"))
            ]
        items.sort(key=lambda item: item.get("replied_at") or item.get("created_at") or "")
        if limit:
            items = items[-limit:]
        return items

    def feed(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            items = [dict(item) for item in self._state["items"]]
        items.sort(key=lambda item: item.get("created_at") or "")
        return items[-limit:] if limit else items

    def signal(self) -> dict[str, Any]:
        with self._lock:
            counters: dict[str, int] = {}
            for item in self._state["items"]:
                if item.get("status") == "pending":
                    counters[item.get("source", "unknown")] = counters.get(item.get("source", "unknown"), 0) + 1
        return {
            "has_pending": sum(counters.values()) > 0,
            "pending_count": sum(counters.values()),
            "by_source": counters,
        }

    # ---------- writing ----------
    def add_item(
        self,
        *,
        message: str,
        source: str,
        meeting_id: str | None = None,
        topic: str | None = None,
        turn_index: int | None = None,
        max_turns: int = 1,
        turns_left: int = 0,
    ) -> dict[str, Any]:
        with self._lock:
            item = {
                "id": new_id("itm"),
                "message": message,
                "source": source,
                "status": "pending",
                "reply": None,
                "created_at": now_iso(),
                "replied_at": None,
                "acked": False,
                "meeting_id": meeting_id,
                "topic": topic,
                "turn_index": turn_index,
                "max_turns": max_turns,
                "turns_left": turns_left,
            }
            self._state["items"].append(item)
            self._trim_locked()
            self._save_locked()
            return dict(item)

    def add_meeting(self, *, topic: str, max_turns: int) -> dict[str, Any]:
        with self._lock:
            meeting = {
                "id": new_id("mtg"),
                "topic": topic,
                "max_turns": max_turns,
                "created_at": now_iso(),
            }
            self._state["meetings"][meeting["id"]] = meeting
            self._save_locked()
            return dict(meeting)

    def mark_done(
        self, item_id: str, reply: str, *, planner=None
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None, bool]:
        """pending → done.

        이미 done인 항목이면 그대로 돌려주고 다음 턴을 만들지 않는다(중복 reply 차단).
        planner(항목)는 잠금 안에서 호출되어 다음 턴 내용을 돌려준다(없으면 None).
        반환: (갱신된 항목, 새로 만든 다음 턴 또는 None, 실제로 새로 완료 처리했는지)
        """
        with self._lock:
            for index, item in enumerate(self._state["items"]):
                if item["id"] != item_id:
                    continue
                if item.get("status") == "done":
                    return dict(item), None, False
                updated = dict(item)
                updated["status"] = "done"
                updated["reply"] = reply
                updated["replied_at"] = now_iso()
                self._state["items"][index] = updated
                created: dict[str, Any] | None = None
                planned = planner(updated) if planner is not None else None
                if planned is not None:
                    created = {
                        "id": new_id("itm"),
                        "message": planned["message"],
                        "source": planned["source"],
                        "status": "pending",
                        "reply": None,
                        "created_at": now_iso(),
                        "replied_at": None,
                        "acked": False,
                        "meeting_id": updated.get("meeting_id"),
                        "topic": updated.get("topic"),
                        "turn_index": planned["turn_index"],
                        "max_turns": updated.get("max_turns", 1),
                        "turns_left": planned["turns_left"],
                    }
                    self._state["items"].append(created)
                self._trim_locked()
                self._save_locked()
                return dict(updated), (dict(created) if created else None), True
        return None, None, False

    def ack(self, item_ids: Iterable[str]) -> list[str]:
        wanted = {i for i in item_ids if i}
        with self._lock:
            changed: list[str] = []
            for item in self._state["items"]:
                if item["id"] in wanted and item.get("acked") is not True:
                    item["acked"] = True
                    changed.append(item["id"])
            if changed:
                self._save_locked()
            return changed
