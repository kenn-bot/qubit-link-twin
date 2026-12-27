"""Render report text and local figures inside the privileged desktop window."""
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

import markdown


class _Report(HTMLParser):
    # Rebuild a small set of formatting tags. Never inherit attributes, controls,
    # embedded documents, navigation or inline styling from a report.
    tags = frozenset(("h1 h2 h3 h4 h5 h6 p blockquote ul ol li hr br pre code em strong "
                      "table thead tbody tr th td sup sub").split())

    def __init__(self, root, folder):
        super().__init__()
        self.root = root
        self.folder = folder
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.tags:
            if tag == "table":
                self.parts.append('<div class="md-table">')
            self.parts.append(f"<{tag}>")
        elif tag == "img":
            attr = dict(attrs)
            src = attr.get("src") or ""
            if not src or "\\" in src or ":" in src or Path(src).anchor:
                return
            try:
                target = (self.folder / src).resolve()
                rel = target.relative_to(self.root)
                if (target.suffix.lower() not in {".png", ".jpg", ".jpeg"}
                        or target.is_relative_to(self.root / "station") or not target.is_file()):
                    return
            except (OSError, ValueError, RuntimeError):
                return
            alt = escape(attr.get("alt") or "", quote=True)
            self.parts.append(f'<img src="/files/{quote(rel.as_posix())}" alt="{alt}">')

    def handle_endtag(self, tag):
        if tag in self.tags and tag not in {"hr", "br"}:
            self.parts.append(f"</{tag}>")
            if tag == "table":
                self.parts.append("</div>")

    def handle_data(self, data):
        self.parts.append(escape(data, quote=False))


def render_report(root, path):
    """Keep report viewing passive even if another program edits a local report."""
    parser = _Report(root, path.parent)
    text = path.read_text(encoding="utf-8")
    parser.feed(markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists"]))
    parser.close()
    return "".join(parser.parts)
