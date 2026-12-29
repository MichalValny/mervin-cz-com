#!/usr/bin/env python3
"""Overwrite post HTML and metadata from an edit-text (Upravit článek) upload bundle."""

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


def apply_post_date(post: dict, date: str) -> None:
    parts = date.split("-")
    if len(parts) != 3:
        raise SystemExit(f"Invalid date: {date}")
    year, month, day = int(parts[0]), int(parts[1]), int(parts[2])
    slug = post["slug"]
    post["date"] = date
    post["year"] = year
    post["month"] = month
    post["day"] = day
    post["path"] = f"/{year}/{month:02d}/{day:02d}/{slug}/"
    post["link"] = f"https://www.mervin-cz.com/{year}/{month:02d}/{day:02d}/{slug}/"


def process_edit(meta: dict) -> dict:
    if meta.get("mode") != "edit-text":
        raise SystemExit("Upload bundle is not edit-text mode.")

    post_slug = str(meta.get("postSlug") or "").strip()
    text = str(meta.get("text") or "").strip()
    if not post_slug:
        raise SystemExit("Missing postSlug in metadata.")
    if not text:
        raise SystemExit("Missing text in metadata.")

    date = str(meta.get("date") or "").strip()
    if not date:
        raise SystemExit("Missing date in metadata.")

    author = str(meta.get("author") or "").strip()

    posts = json.loads(POSTS_PATH.read_text(encoding="utf-8"))
    post = next((item for item in posts if item.get("slug") == post_slug), None)
    if not post:
        raise SystemExit(f"Unknown post slug: {post_slug}")

    content_path = CONTENT_DIR / f"{post_slug}.html"
    if not content_path.exists():
        raise SystemExit(f"Post content file missing: {content_path}")

    content_path.write_text(paragraphs_to_html(text) + "\n", encoding="utf-8")

    post["excerpt"] = make_excerpt(text)
    post["author"] = author
    apply_post_date(post, date)

    POSTS_PATH.write_text(json.dumps(posts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    title = str(meta.get("title") or "").strip() or decode_post_title(post.get("title", post_slug))
    return {
        "slug": post_slug,
        "title": title,
        "mode": "edit-text",
        "path": post["path"],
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