"""Inline local resources for a sandboxed preview over the authenticated app connection."""

import base64
import html
from html.parser import HTMLParser
import mimetypes
import re
from urllib.parse import urljoin, urlsplit

from .project_files import read_file
from .textfile import disk_version


def data_url(data, mime):
    return "data:" + mime + ";base64," + base64.b64encode(data).decode("ascii")


def chart_data(server, relative):
    """Read a local chart dataset through the same directory boundary as the desktop preview."""
    url = urlsplit(relative)
    if url.scheme or url.netloc or not url.path:
        raise ValueError("Expected a local dataset URL")
    path = server._resolve(url.path)
    if not path or path.suffix.lower() not in {".csv", ".tsv", ".json", ".geojson", ".jsonl", ".topojson"}:
        raise ValueError("Expected a CSV, TSV or JSON dataset in the preview folder")
    with server._lock:
        raw = read_file(path)
        server._observed[path] = disk_version(path)
    return {"text": raw.decode("utf-8-sig"), "mime": mimetypes.guess_type(str(path))[0] or "application/json"}


class PortablePreview(HTMLParser):
    """Patch resource tags only. Leave authored scripts, text and document structure intact."""

    attributes = {"img": "src", "image": "href", "script": "src", "link": "href",
                  "video": "poster", "source": "src", "audio": "src"}
    css_url = re.compile(r"""url\(\s*(['"]?)([^'")]+)\1\s*\)""", re.I)

    def __init__(self, server, source):
        super().__init__(convert_charrefs=False)
        self.server = server
        self.remaining = 24 * 1024 * 1024
        self.patches = []
        self.offsets = [0] + [m.end() for m in re.finditer("\n", source)]
        self.feed(source)
        self.close()
        chunks = []
        pos = 0
        for start, end, replacement in self.patches:
            chunks.extend((source[pos:start], replacement))
            pos = end
        chunks.append(source[pos:])
        self.document = "".join(chunks)

    def resource(self, value, base="/", stylesheet=False):
        if not value or value.startswith(("#", "//", "data:")) or self.remaining <= 0:
            return None
        try:
            url = urlsplit(urljoin(base, value))
            if url.scheme or url.netloc or not url.path:
                return None
            target = self.server._resolve(url.path)
            if not target or target == self.server.path:
                return None
            mime = mimetypes.guess_type(str(target))[0] or ""
            if not (mime.startswith(("image/", "audio/", "video/", "font/")) or
                    mime in ("text/css", "text/javascript", "application/javascript")):
                return None
            raw = read_file(target, self.remaining)
            self.remaining -= len(raw)
            self.server._observed[target] = disk_version(target)
            if stylesheet and mime == "text/css":
                def replace(match):
                    asset = self.resource(match[2], url.path)
                    return 'url("' + asset + '")' if asset else match[0]
                raw = self.css_url.sub(replace, raw.decode("utf-8")).encode()
            return data_url(raw, mime) + ("#" + url.fragment if url.fragment else "")
        except (ValueError, OSError, RuntimeError):
            return None

    def handle_starttag(self, tag, attrs):
        key = self.attributes.get(tag)
        if not key or (tag == "link" and dict(attrs).get("rel") != "stylesheet"):
            return
        value = dict(attrs).get(key)
        replacement = self.resource(value, stylesheet=tag == "link")
        if not replacement:
            return
        # Preserve the original URL for the editor's clean clone when saving.
        line, column = self.getpos()
        start = self.offsets[line - 1] + column
        raw = self.get_starttag_text()
        fields = [(k, replacement if k == key else v) for k, v in attrs]
        fields.append(("data-gusnb-original-" + key, value))
        params = "".join(" " + k + ('="' + html.escape(v, quote=True) + '"' if v is not None else "")
                         for k, v in fields)
        self.patches.append((start, start + len(raw), "<" + tag + params + ("/>" if raw.endswith("/>") else ">")))
