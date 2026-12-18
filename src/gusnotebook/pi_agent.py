"""Local and LAN model configuration for the optional Pi CLI."""

from http.client import HTTPException
import json
from pathlib import Path
import shutil
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from . import paths
from .persistence import atomic_write


DEFAULTS = {"pi_base_url": "http://127.0.0.1:11434/v1", "pi_model": "", "pi_context_window": 16384}


class SetupRequired(ValueError):
    """The Pi settings panel can resolve this launch error."""


def base_url(value):
    error = "Enter a Pi server URL like http://localhost:11434/v1 without credentials, query or fragment."
    if (not isinstance(value, str) or len(value) > 2048 or
            any(c.isspace() or not c.isprintable() or c in "\\?#" for c in value)):
        raise ValueError(error)
    try:
        url = urlsplit(value)
        if (url.scheme not in ("http", "https") or not url.hostname or
                url.username is not None or url.port == 0):
            raise ValueError(error)
    except ValueError:
        raise ValueError(error) from None
    return value.rstrip("/") + ("/v1" if not url.path.strip("/") else "")


def valid_model(model):
    return (isinstance(model, str) and 0 < len(model) <= 256 and model[0] not in "-@" and
            all(c.isprintable() and not c.isspace() and c not in ",*?[]" for c in model))


def validate(settings):
    settings["pi_base_url"] = base_url(settings["pi_base_url"])
    model = settings["pi_model"]
    if model != "" and not valid_model(model):
        raise ValueError("Enter one exact Pi model ID without spaces or wildcards.")
    window = settings["pi_context_window"]
    if not isinstance(window, int) or not 4096 <= window <= 2097152:
        raise ValueError("Set the Pi context window between 4096 and 2097152 tokens.")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def list_models(url, key):
    """Only contact the server explicitly requested by the settings dialog."""
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    request = Request(base_url(url) + "/models", headers=headers)
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=5) as response:
            payload = json.loads(response.read(1024 * 1024))
    except HTTPError as exc:
        exc.close()
        raise ValueError(f"Pi server returned HTTP {exc.code}. Check the base URL and API key.") from None
    except (OSError, HTTPException, UnicodeError):
        raise ValueError("Cannot reach the Pi server from GusNotebook. Check the address and port.") from None
    except (ValueError, RecursionError):
        raise ValueError("Pi server did not return a JSON model list. Check the base URL.") from None
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise ValueError("Expected an OpenAI-compatible /models response.")
    return sorted({r["id"] for r in rows if isinstance(r, dict) and valid_model(r.get("id"))})


def command(settings, resume, *, servers=None, scope=None):
    validate(settings)
    model = settings["pi_model"]
    if not model:
        raise SetupRequired("Choose a model in Settings → Pi first.")
    if not shutil.which("pi"):
        raise SetupRequired("Pi CLI is missing from PATH. See Settings → Pi for installation.")
    # Keep Pi's auth, settings, and conversations separate from ~/.pi/agent.
    root = paths.state("pi")
    settings_path = root / "settings.json"
    if not settings_path.exists():
        # Pi's usual compaction reserve alone can fill a local model's context.
        atomic_write(settings_path, json.dumps({
            "quietStartup": "header",
            "compaction": {"reserveTokens": 1536, "keepRecentTokens": 1536},
            "branchSummary": {"reserveTokens": 1536},
        }), mode=0o600)
    args = ["pi", "--agent-dir", str(root), "--offline", "--no-approve", "--no-extensions"]
    if servers:
        # Pi reads its agent directory at startup. Never swap another workspace's
        # MCP configuration underneath an agent that is still launching.
        private = root / "workspaces" / scope
        atomic_write(private / "settings.json", settings_path.read_text(encoding="utf-8"), mode=0o600)
        atomic_write(private / "mcp.json", json.dumps({"mcpServers": servers}, indent=2), mode=0o600)
        args[2] = str(private)
        args.extend(["--session-dir", str(root / "sessions")])
        # --no-extensions also suppresses Pi's built-ins. Load just these two
        # so MCP tools are discoverable without adding their schemas up front.
        args.extend(["--extension", "builtin:mcp", "--extension", "builtin:tool-search"])
    else:
        args.append("--no-mcp")
    args.extend(["--extension", str(Path(__file__).with_name("pi_extension.js")),
                 "--no-skills", "--no-prompt-templates", "--no-context-files",
                 "--no-themes", "--thinking", "off", "--tools",
                 "read,bash,edit,write" + (",tool_search" if servers else ""),
                 "--provider", "gus-local", "--model", model, "--models", f"gus-local/{model}"])
    if resume:
        args += ["--session", resume]
    return args


def environment(settings, key, hook):
    """Snapshot the provider per process so changing settings won't reroute a live conversation."""
    if not hook:
        raise ValueError("Cannot create the Pi notebook context hook.")
    return {"GUSNB_PI_CONFIG": json.dumps({k: settings[k] for k in DEFAULTS}),
            "GUSNB_PI_KEY": key or "local", "GUSNB_PI_HOOK": hook}
