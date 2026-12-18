"""Standalone line-oriented MCP bridge, run with the app interpreter in isolated mode."""

import json
import os
import subprocess
import sys
import threading
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

LIMIT = 8 * 1024 * 1024


def parse(line):
    try:
        value = json.loads(line) if len(line) <= LIMIT else None
        if isinstance(value, dict) and (type(value.get("id")) in (str, int) or
                                        ("id" not in value and isinstance(value.get("method"), str))):
            return value
    except (ValueError, RecursionError):
        pass
    return {}


def main():
    url, env, *command = sys.argv[1:]
    key = os.environ.pop(env)
    child_env = {k: v for k, v in os.environ.items() if not k.startswith("GUSNB_LINK_")}

    def send(payload=b""):
        req = Request(url, payload, {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        with build_opener(ProxyHandler({})).open(req, timeout=5) as response:
            return response.status == 204

    if not send():
        return
    child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=child_env)
    pending = {}
    output = threading.Lock()

    def emit(line):
        with output:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()

    def forward():
        try:
            for line in sys.stdin.buffer:
                msg = parse(line)
                # Check the live document before forwarding a request. Keep the
                # server connected when a data restriction blocks one call.
                check = msg.get("method") not in ("initialize", "notifications/initialized", "ping", "tools/list", "resources/list",
                                                  "prompts/list", "resources/templates/list")
                try:
                    if not send(b'{"authorize":true}' if check else b""):
                        break
                except HTTPError as exc:
                    if exc.code != 403 or not check:
                        raise
                    if "id" in msg:
                        error = dict(code=-32000, message="Connector access denied for this document or session.")
                        emit((json.dumps(dict(jsonrpc="2.0", id=msg["id"], error=error)) + "\n").encode())
                    continue
                if msg.get("method") == "tools/call":
                    if "id" in msg:
                        pending[msg["id"]] = msg
                child.stdin.write(line)
                child.stdin.flush()
        except OSError:
            pass
        finally:
            child.stdin.close()
            if child.poll() is None:
                child.terminate()

    threading.Thread(target=forward, daemon=True).start()
    try:
        for line in child.stdout:
            msg = parse(line)
            call = pending.pop(msg.get("id"), None) if "method" not in msg else None
            if call:
                try:
                    send(json.dumps({"call": call, "response": msg}).encode())
                except (ValueError, OSError):
                    pass
            emit(line)
    finally:
        if child.poll() is None:
            child.terminate()
        child.wait()


if __name__ == "__main__":
    main()
