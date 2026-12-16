"""회의 흐름·중복 reply·턴 범위·상태 저장 테스트."""

from app.store import Store


def _send(client, headers, **payload):
    response = client.post("/api/muse-chat/send", json=payload, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _reply(client, headers, item_id, reply_text="좋습니다"):
    response = client.post(
        "/api/muse-chat/reply", json={"id": item_id, "reply": reply_text}, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_single_question_has_no_follow_up(client, key_headers):
    body = _send(client, key_headers, message="오늘 일정 알려줘", source="agent-room")
    item = body["item"]
    assert item["source"] == "agent-room"
    assert item["meeting_id"] is None
    assert item["max_turns"] == 1
    assert item["turns_left"] == 0
    assert item["status"] == "pending"

    replied = _reply(client, key_headers, item["id"], "일정은 없습니다.")
    assert replied["next_turn"] is None
    assert replied["item"]["status"] == "done"


def test_four_turn_meeting_runs_to_end(client, key_headers):
    body = _send(client, key_headers, message="캄보디아 아동복 판매를 어떻게 시작할까?", meeting_turns=4)
    first = body["item"]
    assert first["source"] == "agent-room"
    assert first["turn_index"] == 1
    assert first["max_turns"] == 4
    assert first["turns_left"] == 3
    assert first["message"].startswith("[자동 회의 1/4] 주제:")
    assert first["meeting_id"]

    sources = [first["source"]]
    current = first
    for turn in range(2, 5):
        replied = _reply(client, key_headers, current["id"], f"{turn - 1}번째 답변입니다.")
        assert replied["duplicate"] is False
        nxt = replied["next_turn"]
        assert nxt is not None, f"turn {turn} should exist"
        assert nxt["turn_index"] == turn
        assert nxt["turns_left"] == 4 - turn
        assert f"[자동 회의 {turn}/4] 주제:" in nxt["message"]
        assert "직전 답변" in nxt["message"]
        sources.append(nxt["source"])
        current = nxt

    # 뮤즈 → 피클 → 김대리 → 뮤즈 순환
    assert sources == ["agent-room", "pickle", "claude", "agent-room"]

    # 마지막 턴 reply 뒤에는 다음 턴이 없다
    final = _reply(client, key_headers, current["id"], "정리하고 마칩니다.")
    assert final["next_turn"] is None
    assert final["turns_left"] == 0

    feed = client.get("/api/agent-chat/feed", headers=key_headers).json()
    assert feed["count"] == 4
    assert [item["turn_index"] for item in feed["items"]] == [1, 2, 3, 4]
    assert all(item["status"] == "done" for item in feed["items"])


def test_duplicate_reply_does_not_regenerate_next_turn(client, key_headers):
    body = _send(client, key_headers, message="반복 테스트", meeting_turns=4)
    first = body["item"]
    first_reply = _reply(client, key_headers, first["id"], "첫 답변")
    assert first_reply["next_turn"] is not None

    again = _reply(client, key_headers, first["id"], "두 번째로 보낸 같은 reply")
    assert again["duplicate"] is True
    assert again["next_turn"] is None
    assert again["item"]["reply"] == "첫 답변"

    feed = client.get("/api/agent-chat/feed", headers=key_headers).json()
    assert feed["count"] == 2  # 첫 턴 + 다음 턴 하나뿐


def test_meeting_turns_out_of_range_is_422(client, key_headers):
    for value in (0, -1, 11, 99):
        response = client.post(
            "/api/muse-chat/send",
            json={"message": "범위 밖", "meeting_turns": value},
            headers=key_headers,
        )
        assert response.status_code == 422, value


def test_reply_unknown_id_is_404(client, key_headers):
    response = client.post("/api/muse-chat/reply", json={"id": "itm_missing", "reply": "x"}, headers=key_headers)
    assert response.status_code == 404


def test_pending_filter_by_source(client, key_headers):
    _send(client, key_headers, message="피클에게", source="pickle")
    _send(client, key_headers, message="뮤즈에게", source="agent-room")

    pickles = client.get("/api/muse-chat/pending?source=pickle", headers=key_headers).json()
    assert pickles["count"] == 1
    assert pickles["items"][0]["source"] == "pickle"

    muese = client.get("/api/muse-chat/pending?source=web,agent-room", headers=key_headers).json()
    assert muese["count"] == 1
    assert muese["items"][0]["source"] == "agent-room"

    signal = client.get("/api/muse-chat/signal", headers=key_headers).json()
    assert signal["has_pending"] is True
    assert signal["pending_count"] == 2
    assert signal["by_source"] == {"pickle": 1, "agent-room": 1}


def test_claude_seat_single_question(client, key_headers):
    body = _send(client, key_headers, message="김대리에게", source="claude")
    assert body["item"]["source"] == "claude"
    mine = client.get("/api/muse-chat/pending?source=claude", headers=key_headers).json()
    assert mine["count"] == 1
    replied = _reply(client, key_headers, body["item"]["id"], "네, 확인했습니다.")
    assert replied["next_turn"] is None


def test_ack_and_replies(client, key_headers):
    item = _send(client, key_headers, message="확인 테스트")["item"]
    _reply(client, key_headers, item["id"], "답변입니다")

    unacked = client.get("/api/muse-chat/replies?include_acked=false", headers=key_headers).json()
    assert unacked["count"] == 1

    acked = client.post("/api/muse-chat/ack", json={"ids": [item["id"]]}, headers=key_headers).json()
    assert acked["acked"] == [item["id"]]

    unacked = client.get("/api/muse-chat/replies?include_acked=false", headers=key_headers).json()
    assert unacked["count"] == 0


def test_ack_requires_id(client, key_headers):
    response = client.post("/api/muse-chat/ack", json={}, headers=key_headers)
    assert response.status_code == 422


def test_feed_is_read_only_and_chronological(client, key_headers, session_headers):
    first = _send(client, key_headers, message="1번")["item"]
    second = _send(client, key_headers, message="2번")["item"]
    _reply(client, key_headers, first["id"], "1번 답변")

    feed = client.get("/api/agent-chat/feed", headers=session_headers).json()
    assert [item["id"] for item in feed["items"]] == [first["id"], second["id"]]
    # 피드를 읽어도 ack 상태는 그대로다
    assert all(item["acked"] is False for item in feed["items"])


def test_state_persists_across_restart(settings):
    path = settings.state_path
    store = Store(path)
    store.add_item(message="남아야 하는 항목", source="pickle")

    reopened = Store(path)
    items = reopened.all_items()
    assert len(items) == 1
    assert items[0]["message"] == "남아야 하는 항목"


def test_store_caps_at_100_but_keeps_pending(tmp_path):
    store = Store(str(tmp_path / "state.json"), max_items=5)
    pending = store.add_item(message="대기 항목", source="pickle")
    for index in range(6):
        item = store.add_item(message=f"완료 {index}", source="web")
        store.mark_done(item["id"], "답변")
        store.ack([item["id"]])

    items = store.all_items()
    assert len(items) == 5
    assert any(item["id"] == pending["id"] for item in items)
    assert pending["id"] in [item["id"] for item in store.pending()]


def test_meeting_pending_guard_blocks_parallel_turns(client, key_headers):
    first = _send(client, key_headers, message="동시 생성 방지", meeting_turns=4)["item"]
    _reply(client, key_headers, first["id"], "첫 답변")
    # 회의에 이미 pending 턴(2턴)이 있다 → 어떤 경로로도 다음 턴이 추가되지 않아야 한다
    store_snapshot = client.get("/api/agent-chat/feed", headers=key_headers).json()
    assert store_snapshot["count"] == 2

    from app.meeting import plan_next_turn
    from app.store import Store as _Store

    store = _Store(client.app.state.settings.state_path)
    second = [item for item in store.all_items() if item["turn_index"] == 2][0]
    assert plan_next_turn(store, second, "새 답변") is not None
    pending_turns = [item for item in store.all_items() if item["meeting_id"] == first["meeting_id"] and item["status"] == "pending"]
    assert len(pending_turns) == 1


def test_ten_turn_meeting_stops_at_cap(client, key_headers):
    first = _send(client, key_headers, message="긴 회의 상한", meeting_turns=10)["item"]
    current = first
    turns = 1
    while True:
        replied = _reply(client, key_headers, current["id"], f"{turns}번째 답변")
        if replied["next_turn"] is None:
            break
        current = replied["next_turn"]
        turns = current["turn_index"]
        assert turns <= 10
    assert turns == 10
    feed = client.get("/api/agent-chat/feed?limit=100", headers=key_headers).json()
    assert feed["count"] == 10
    assert feed["items"][-1]["turns_left"] == 0


def test_two_turn_meeting_is_minimum_meeting(client, key_headers):
    first = _send(client, key_headers, message="두 턴 회의", meeting_turns=2)["item"]
    assert first["turns_left"] == 1
    replied = _reply(client, key_headers, first["id"], "답변")
    assert replied["next_turn"]["source"] == "pickle"
    assert replied["next_turn"]["turns_left"] == 0
    end = _reply(client, key_headers, replied["next_turn"]["id"], "마지막")
    assert end["next_turn"] is None


def test_invalid_source_is_422(client, key_headers):
    response = client.post(
        "/api/muse-chat/send", json={"message": "x", "source": "nobody"}, headers=key_headers
    )
    assert response.status_code == 422
