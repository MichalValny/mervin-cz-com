#!/usr/bin/env python3
"""Add or remove galleries on an existing post from an upload bundle."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import importlib.util

_process_upload_spec = importlib.util.spec_from_file_location(
    "process_upload_module",
    SCRIPT_DIR / "process-upload.py",
)
if _process_upload_spec is None or _process_upload_spec.loader is None:
    raise SystemExit("Cannot load process-upload.py")
_process_upload = importlib.util.module_from_spec(_process_upload_spec)
_process_upload_spec.loader.exec_module(_process_upload)
build_gallery_from_folder = _process_upload.build_gallery_from_folder

from upload_common import (  # noqa: E402
    POSTS_PATH,
    PUBLIC_GALLERIES,
    download_staging_from_s3,
    fetch_meta,
    normalize_galleries_meta,
    slugify,
    unique_gallery_slug,
)


def process_edit_galleries(staging_path: Path, meta: dict) -> dict:
    if meta.get("mode") != "edit-galleries":
        raise SystemExit("Upload bundle is not edit-galleries mode.")

    post_slug = str(meta.get("postSlug") or "").strip()
    if not post_slug:
        raise SystemExit("Missing postSlug in metadata.")

    delete_slugs = [
        str(slug).strip()
        for slug in (meta.get("deleteGallerySlugs") or [])
        if str(slug).strip()
    ]
    new_galleries_meta = normalize_galleries_meta(meta)

    if not delete_slugs and not new_galleries_meta:
        raise SystemExit("No gallery changes in metadata (nothing to add or remove).")

    posts = json.loads(POSTS_PATH.read_text(encoding="utf-8"))
    post = next((item for item in posts if item.get("slug") == post_slug), None)
    if not post:
        raise SystemExit(f"Unknown post slug: {post_slug}")

    local_galleries = list(post.get("localGalleries") or [])
    if not local_galleries:
        raise SystemExit(f"Post {post_slug} has no local galleries to edit.")

    existing_slugs = {str(g.get("slug") or "").strip() for g in local_galleries if g.get("slug")}
    for slug in delete_slugs:
        if slug not in existing_slugs:
            raise SystemExit(f"Gallery {slug} is not attached to post {post_slug}.")

    remaining = [g for g in local_galleries if str(g.get("slug") or "").strip() not in set(delete_slugs)]
    if not remaining and not new_galleries_meta:
        raise SystemExit("Cannot remove all galleries without adding at least one new gallery.")

    removed_dirs: list[str] = []
    for slug in delete_slugs:
        gallery_dir = PUBLIC_GALLERIES / slug
        if gallery_dir.is_dir():
            shutil.rmtree(gallery_dir)
            removed_dirs.append(slug)

    reserved_slugs: set[str] = {str(g.get("slug") or "").strip() for g in remaining if g.get("slug")}
    added: list[dict] = []
    total_new_photos = 0

    for gallery_index, gallery in enumerate(new_galleries_meta, start=1):
        gallery_title = str(gallery.get("galleryTitle") or "").strip()
        if not gallery_title:
            raise SystemExit(f"New gallery #{gallery_index} is missing galleryTitle.")

        requested_slug = str(gallery.get("gallerySlug") or "").strip()
        base_gallery_slug = requested_slug or slugify(gallery_title)
        gallery_slug = unique_gallery_slug(base_gallery_slug, reserved_slugs)

        photo_dir = staging_path / f"g{gallery_index}"
        if not photo_dir.is_dir():
            raise SystemExit(f"Missing staging photos for new gallery {gallery_index} ({gallery_slug}).")

        build_gallery_from_folder(photo_dir, gallery_slug, gallery_title)
        manifest_path = PUBLIC_GALLERIES / gallery_slug / "manifest.json"
        count = json.loads(manifest_path.read_text(encoding="utf-8")).get("count", 0)
        total_new_photos += count
        entry = {"slug": gallery_slug, "title": gallery_title}
        remaining.append(entry)
        added.append(entry)

    if not remaining:
        raise SystemExit("Post would have no galleries after edit.")

    post["localGalleries"] = remaining

    first_slug = remaining[0].get("slug")
    if first_slug:
        featured = PUBLIC_GALLERIES / str(first_slug) / "featured.jpg"
        if featured.is_file():
            post["featuredImage"] = f"/galleries/{first_slug}/featured.jpg"

    POSTS_PATH.write_text(json.dumps(posts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    title = str(meta.get("title") or "").strip() or post_slug
    return {
        "slug": post_slug,
        "title": title,
        "mode": "edit-galleries",
        "removedGalleries": delete_slugs,
        "addedGalleries": [g["slug"] for g in added],
        "photoCount": total_new_photos,
        "galleryCount": len(remaining),
    }


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: process-edit-galleries.py <upload-id>")

    upload_id = sys.argv[1]
    bucket = __import__("os").environ.get("UPLOAD_S3_BUCKET", "web-mervin-cz-com")
    prefix = __import__("os").environ.get("UPLOAD_S3_PREFIX", "uploads-staging")

    staging_path, meta = download_staging_from_s3(upload_id, bucket, prefix)
    result = process_edit_galleries(staging_path, meta)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()