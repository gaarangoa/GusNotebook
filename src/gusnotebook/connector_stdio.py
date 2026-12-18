"""Standalone line-oriented MCP bridge, run with the app interpreter in isolated mode."""

import json
import os
import subprocess
import sys
import threading
from urllib.request import ProxyHandler, Request, build_opener

LIMIT = 8 * 1024 * 1024


def parse(line):
    try:
        value = json.loads(line) if len(line) <= LIMIT else None
        if isinstance(value, dict) and type(value.get("id")) in (str, int):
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

    def forward():
        try:
            for line in sys.stdin.buffer:
                if not send():
                    break
                msg = parse(line)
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
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
    finally:
        if child.poll() is None:
            child.terminate()
        child.wait()


if __name__ == "__main__":
    main()
