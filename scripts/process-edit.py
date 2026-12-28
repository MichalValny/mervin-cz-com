#!/usr/bin/env python3
"""Overwrite post HTML from an edit-text upload bundle."""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from upload_common import (  # noqa: E402
    CONTENT_DIR,
    POSTS_PATH,
    fetch_meta,
    make_excerpt,
    paragraphs_to_html,
)


def decode_post_title(raw: str) -> str:
    """posts.json titles may contain HTML entities."""
    return html.unescape(raw)


def process_edit(meta: dict) -> dict:
    if meta.get("mode") != "edit-text":
        raise SystemExit("Upload bundle is not edit-text mode.")

    post_slug = str(meta.get("postSlug") or "").strip()
    text = str(meta.get("text") or "").strip()
    if not post_slug:
        raise SystemExit("Missing postSlug in metadata.")
    if not text:
        raise SystemExit("Missing text in metadata.")

    posts = json.loads(POSTS_PATH.read_text(encoding="utf-8"))
    post = next((item for item in posts if item.get("slug") == post_slug), None)
    if not post:
        raise SystemExit(f"Unknown post slug: {post_slug}")

    content_path = CONTENT_DIR / f"{post_slug}.html"
    if not content_path.exists():
        raise SystemExit(f"Post content file missing: {content_path}")

    content_path.write_text(paragraphs_to_html(text) + "\n", encoding="utf-8")

    post["excerpt"] = make_excerpt(text)
    POSTS_PATH.write_text(json.dumps(posts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    title = str(meta.get("title") or "").strip() or decode_post_title(post.get("title", post_slug))
    return {
        "slug": post_slug,
        "title": title,
        "mode": "edit-text",
    }


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: process-edit.py <upload-id>")

    upload_id = sys.argv[1]
    bucket = __import__("os").environ.get("UPLOAD_S3_BUCKET", "web-mervin-cz-com")
    prefix = __import__("os").environ.get("UPLOAD_S3_PREFIX", "uploads-staging")

    meta = fetch_meta(upload_id, bucket, prefix)
    result = process_edit(meta)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()