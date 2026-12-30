#!/usr/bin/env python3
"""Generate public/upload/posts-list.json for the Upravit článek / galerie UI."""

from __future__ import annotations

import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POSTS_PATH = ROOT / "src" / "data" / "posts.json"
OUTPUT_PATH = ROOT / "public" / "upload" / "posts-list.json"


def decode_title(raw: str) -> str:
    return html.unescape(str(raw or "").strip())


def main() -> None:
    posts = json.loads(POSTS_PATH.read_text(encoding="utf-8"))
    items = [
        {
            "slug": post["slug"],
            "title": decode_title(post.get("title", post["slug"])),
            "date": post.get("date", ""),
            "author": str(post.get("author") or "").strip(),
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