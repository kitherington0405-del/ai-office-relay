#!/usr/bin/env python3
"""메타 뮤즈(또는 피클)가 릴레이와 대화할 때 쓰는 클라이언트.

키는 환경변수 RELAY_SHARED_KEY 에서만 읽는다. 채팅·코드에 키를 쓰지 않는다.

    export RELAY_BASE_URL="https://<render 주소>"
    export RELAY_SHARED_KEY="..."        # 금고에서 주입, 평문 저장 금지

    python muse_relay.py signal
    python muse_relay.py pending --source web,agent-room
    python muse_relay.py reply --id itm_ab12cd34ef56 --text "답변 내용"
    python muse_relay.py reply --id itm_ab12cd34ef56 --text-file answer.txt
    python muse_relay.py feed --limit 30
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def base_url() -> str:
    value = os.environ.get("RELAY_BASE_URL", "").strip().rstrip("/")
    if not value:
        sys.exit("RELAY_BASE_URL 이 설정되지 않았습니다.")
    return value


def shared_key() -> str:
    value = os.environ.get("RELAY_SHARED_KEY", "").strip()
    if not value:
        sys.exit("RELAY_SHARED_KEY 이 설정되지 않았습니다(금고에서 주입).")
    return value


def call(method: str, path: str, payload: dict | None = None) -> dict:
    url = f"{base_url()}{path}"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("X-API-Key", shared_key())
    request.add_header("Accept", "application/json")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        retry_after = exc.headers.get("Retry-After")
        if exc.code == 429:
            print(f"429 요청 제한. Retry-After={retry_after}초 뒤에 다시 시도하세요.", file=sys.stderr)
        else:
            print(f"HTTP {exc.code}: {body}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"연결 실패: {exc.reason}", file=sys.stderr)
        sys.exit(1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AI 비서실 릴레이 클라이언트")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("signal", help="대기 항목이 있는지 확인")

    pending = sub.add_parser("pending", help="대기 중인 지시 읽기")
    pending.add_argument("--source", default="web,agent-room", help="쉼표 구분(기본 web,agent-room)")
    pending.add_argument("--limit", type=int, default=20)

    reply = sub.add_parser("reply", help="대기 항목에 답 달기")
    reply.add_argument("--id", required=True)
    reply.add_argument("--text")
    reply.add_argument("--text-file")

    feed = sub.add_parser("feed", help="대화 전체 시간순 보기(읽기 전용)")
    feed.add_argument("--limit", type=int, default=50)

    args = parser.parse_args(argv)

    if args.command == "signal":
        result = call("GET", "/api/muse-chat/signal")
    elif args.command == "pending":
        result = call("GET", f"/api/muse-chat/pending?source={args.source}&limit={args.limit}")
    elif args.command == "reply":
        text = args.text
        if args.text_file:
            with open(args.text_file, "r", encoding="utf-8") as handle:
                text = handle.read()
        if not text:
            sys.exit("--text 또는 --text-file 로 답변을 넘겨 주세요.")
        result = call("POST", "/api/muse-chat/reply", {"id": args.id, "reply": text})
    else:
        result = call("GET", f"/api/agent-chat/feed?limit={args.limit}")

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
