"""File handoff so an interactive coding agent (Antigravity) can act as the supervisor.

The research process writes ``<id>.request.json`` into the inbox and waits. The agent
answers by writing ``<id>.response.json`` (the raw JSON decision). Invalid replies are
rejected with ``<id>.error.txt`` and the process keeps waiting. On timeout the run pauses;
a resumed run with the same context reuses the same request id and any reply written later.

CLI (run from the FuturesQuant root):
    python -m quantaalpha.llm.agent_inbox list
    python -m quantaalpha.llm.agent_inbox show <id>
    python -m quantaalpha.llm.agent_inbox reply <id> <file|->
    python -m quantaalpha.llm.agent_inbox wait [--timeout SECONDS]
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]


def inbox_dir() -> Path:
    path = Path(os.environ.get("FQ_AGENT_INBOX") or _ROOT / "data" / "agent_inbox")
    path.mkdir(parents=True, exist_ok=True)
    return path


def wait_seconds() -> float:
    try:
        return max(0.0, float(os.environ.get("FQ_AGENT_WAIT_SECONDS", "3600")))
    except ValueError:
        return 3600.0


def _write(path: Path, text: str):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _now():
    return datetime.now(timezone.utc).isoformat()


def complete(system, prompt, *, request_id, step, run_id, check, stopped=lambda: False,
             poll=1.0, timeout=None):
    """Publish a request and block until a reply passes ``check`` (raises ValueError if invalid)."""
    root = inbox_dir()
    request, response, error = (root / f"{request_id}.{s}" for s in ("request.json", "response.json", "error.txt"))
    if not request.exists():
        try:
            payload = json.loads(prompt)
        except ValueError:
            payload = prompt
        _write(request, json.dumps({
            "id": request_id, "step": step, "run_id": run_id, "created_at": _now(),
            "system": system, "prompt": payload,
        }, ensure_ascii=False, indent=2))
    deadline = time.monotonic() + (wait_seconds() if timeout is None else timeout)
    while True:
        if response.exists():
            text = response.read_text(encoding="utf-8-sig")
            try:
                check(text)
            except Exception as exc:  # keep waiting for a corrected reply
                _write(error, f"{_now()} 回复未通过结构校验：{type(exc).__name__} {exc}\n请按 request.json 中的格式重新写入 response.json。\n")
                response.replace(root / f"{request_id}.rejected-{int(time.time())}.json")
            else:
                done = root / "done"
                done.mkdir(exist_ok=True)
                for path in (request, response):
                    path.replace(done / path.name)
                error.unlink(missing_ok=True)
                return text
        if stopped():
            raise ValueError("已暂停研究")
        if time.monotonic() >= deadline:
            raise ValueError(f"等待主 Agent 回复超时（请求 {request_id}），回复后续跑")
        time.sleep(poll)


def pending():
    root = inbox_dir()
    items = []
    for path in sorted(root.glob("*.request.json"), key=lambda p: p.stat().st_mtime):
        data = json.loads(path.read_text(encoding="utf-8"))
        rid = data["id"]
        items.append(dict(id=rid, step=data.get("step"), run_id=data.get("run_id"),
                          created_at=data.get("created_at"),
                          answered=(root / f"{rid}.response.json").exists(),
                          error=(root / f"{rid}.error.txt").read_text(encoding="utf-8").strip()
                          if (root / f"{rid}.error.txt").exists() else None))
    return items


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="agent_inbox")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    show = sub.add_parser("show")
    show.add_argument("id")
    reply = sub.add_parser("reply")
    reply.add_argument("id")
    reply.add_argument("source", help="JSON file path, or - for stdin")
    wait = sub.add_parser("wait")
    wait.add_argument("--timeout", type=float, default=None)
    args = parser.parse_args(argv)
    root = inbox_dir()

    if args.cmd == "list":
        print(json.dumps(pending(), ensure_ascii=False, indent=2))
    elif args.cmd == "show":
        print((root / f"{args.id}.request.json").read_text(encoding="utf-8"))
    elif args.cmd == "reply":
        if not (root / f"{args.id}.request.json").exists():
            parser.error(f"no pending request {args.id}")
        text = sys.stdin.read() if args.source == "-" else Path(args.source).read_text(encoding="utf-8-sig")
        obj = json.loads(text)
        if not isinstance(obj, dict):
            parser.error("reply must be a JSON object")
        (root / f"{args.id}.error.txt").unlink(missing_ok=True)
        _write(root / f"{args.id}.response.json", json.dumps(obj, ensure_ascii=False))
        print(f"replied {args.id}")
    elif args.cmd == "wait":
        deadline = None if args.timeout is None else time.monotonic() + args.timeout
        while True:
            open_items = [i for i in pending() if not i["answered"]]
            if open_items:
                print(json.dumps(open_items, ensure_ascii=False, indent=2))
                return 0
            if deadline is not None and time.monotonic() >= deadline:
                print("[]")
                return 1
            time.sleep(2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
