"""자동 회의 오케스트레이션.

규칙
- meeting_turns 1~10 (기본 1). 1이면 1회 질문, 2 이상이면 자동 회의.
- 회의 첫 턴은 source="agent-room" (메타 뮤즈).
- /reply로 pending → done이 될 때만 다음 턴을 큐에 넣는다.
- 순서: 뮤즈(web·agent-room) → pickle(피클 AI) → claude(김대리) → 다시 뮤즈.
- turns_left=0이면 종료(다음 턴 없음).
- 무한루프 방지 3중: 턴 상한 / 중복 reply / 같은 회의에 pending 턴이 있으면 추가 생성 금지.
"""

from __future__ import annotations

from typing import Any

TURN_CAP_MIN = 1
TURN_CAP_MAX = 10
MUSE_SOURCES = ("web", "agent-room")
SPEAKER_LABELS = {"web": "메타 뮤즈", "agent-room": "메타 뮤즈", "pickle": "피클 AI", "claude": "김대리"}


def speaker_label(source: str | None) -> str:
    return SPEAKER_LABELS.get(source or "", "메타 뮤즈")


def derive_topic(message: str, topic: str | None = None) -> str:
    if topic and topic.strip():
        return topic.strip()[:120]
    first_line = (message or "").strip().splitlines()[0] if (message or "").strip() else "자동 회의"
    return first_line[:120]


def header(turn_index: int, max_turns: int, topic: str) -> str:
    return f"[자동 회의 {turn_index}/{max_turns}] 주제: {topic}"


def next_source(current_source: str) -> str:
    if current_source in MUSE_SOURCES:
        return "pickle"
    if current_source == "pickle":
        return "claude"
    return "agent-room"


def start(
    store,
    *,
    message: str,
    source: str = "agent-room",
    meeting_turns: int = 1,
    topic: str | None = None,
) -> dict[str, Any]:
    """새 질문 또는 새 회의의 첫 턴을 큐에 넣는다."""
    cleaned = (message or "").strip()
    if meeting_turns <= TURN_CAP_MIN:
        return store.add_item(
            message=cleaned,
            source=source,
            meeting_id=None,
            topic=None,
            turn_index=1,
            max_turns=1,
            turns_left=0,
        )

    meeting_topic = derive_topic(cleaned, topic)
    meeting = store.add_meeting(topic=meeting_topic, max_turns=meeting_turns)
    body = f"{header(1, meeting_turns, meeting_topic)}\n\n{cleaned}"
    return store.add_item(
        message=body,
        source="agent-room",
        meeting_id=meeting["id"],
        topic=meeting_topic,
        turn_index=1,
        max_turns=meeting_turns,
        turns_left=meeting_turns - 1,
    )


def pending_turn_exists(store, meeting_id: str, exclude_id: str | None = None) -> bool:
    for item in store.all_items():
        if item.get("meeting_id") != meeting_id:
            continue
        if exclude_id and item["id"] == exclude_id:
            continue
        if item.get("status") == "pending":
            return True
    return False


def plan_next_turn(store, item: dict[str, Any], reply: str) -> dict[str, Any] | None:
    """다음 턴을 만들 조건을 모두 확인하고, 만들 항목 내용을 돌려준다(생성은 store가)."""
    meeting_id = item.get("meeting_id")
    max_turns = int(item.get("max_turns") or 1)
    if not meeting_id or max_turns < 2:
        return None
    if int(item.get("turns_left") or 0) <= 0:
        return None
    next_index = int(item.get("turn_index") or 1) + 1
    if next_index > max_turns or next_index > TURN_CAP_MAX:
        return None
    # 같은 회의에 이미 대기 중인 턴이 있으면 추가 생성 금지
    if pending_turn_exists(store, meeting_id, exclude_id=item["id"]):
        return None

    topic = item.get("topic") or "자동 회의"
    source = next_source(item.get("source") or "")
    quoted = "\n".join(f"> {line}" for line in (reply or "").strip().splitlines() if line.strip())
    body = (
        f"{header(next_index, max_turns, topic)}\n\n"
        f"직전 답변({speaker_label(item.get('source'))}):\n{quoted}\n\n"
        f"위 흐름을 이어받아 {speaker_label(source)}로서 {next_index}번째 발언을 해 주세요."
        + (" 마지막 턴이니 정리하며 마무리하세요." if next_index >= max_turns else "")
    )
    return {
        "message": body,
        "source": source,
        "turn_index": next_index,
        "turns_left": max_turns - next_index,
    }
