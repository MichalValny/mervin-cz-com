#!/usr/bin/env python3
"""Generate public/upload/posts-list.json for the Upravit článek / galerie UI."""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from upload_common import html_to_paragraphs  # noqa: E402

ROOT = SCRIPT_DIR.parent
POSTS_PATH = ROOT / "src" / "data" / "posts.json"
CONTENT_DIR = ROOT / "src" / "content" / "posts"
OUTPUT_PATH = ROOT / "public" / "upload" / "posts-list.json"


def decode_title(raw: str) -> str:
    return html.unescape(str(raw or "").strip())


def post_edit_text(slug: str) -> str:
    content_path = CONTENT_DIR / f"{slug}.html"
    if not content_path.is_file():
        return ""
    return html_to_paragraphs(content_path.read_text(encoding="utf-8"))


def main() -> None:
    posts = json.loads(POSTS_PATH.read_text(encoding="utf-8"))
    items = [
        {
            "slug": post["slug"],
            "title": decode_title(post.get("title", post["slug"])),
            "date": post.get("date", ""),
            "author": str(post.get("author") or "").strip(),
            "text": post_edit_text(post["slug"]),
            "localGalleries": [
                {
                    "slug": str(gallery.get("slug") or "").strip(),
                    "title": decode_title(gallery.get("title", gallery.get("slug", ""))),
                }
                for gallery in (post.get("localGalleries") or [])
                if gallery.get("slug")
            ],
        }
        for post in posts
        if post.get("slug")
    ]
    items.sort(key=lambda item: (item.get("date") or "", item.get("title") or ""), reverse=True)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(items)} posts to {OUTPUT_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()