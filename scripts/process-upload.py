#!/usr/bin/env python3
"""Build post + gallery files from a staged S3 upload bundle."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from PIL import Image

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:
    pass

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from upload_common import (  # noqa: E402
    CONTENT_DIR,
    POSTS_PATH,
    PUBLIC_GALLERIES,
    download_staging_from_s3,
    normalize_galleries_meta,
    paragraphs_to_html,
    slugify,
    unique_gallery_slug,
    unique_post_slug,
)

ROOT = Path(__file__).resolve().parent.parent
CATEGORIES_PATH = ROOT / "src" / "data" / "categories.json"


def make_excerpt(text: str, max_len: int = 160) -> str:
    plain = re.sub(r"\s+", " ", text).strip()
    if len(plain) <= max_len:
        return plain
    return f"{plain[:max_len].rstrip()}…"


def make_thumb(src: Path, dest: Path, size: int = 320) -> None:
    with Image.open(src) as img:
        img = img.convert("RGB")
        img.thumbnail((size, size), Image.Resampling.LANCZOS)
        dest.parent.mkdir(parents=True, exist_ok=True)
        img.save(dest, "WEBP", quality=82, method=6)


def load_category(category_slug: str) -> dict:
    categories = json.loads(CATEGORIES_PATH.read_text(encoding="utf-8"))
    for category in categories:
        if category["slug"] == category_slug:
            return {
                "id": category["id"],
                "name": category["name"],
                "slug": category["slug"],
            }
    raise SystemExit(f"Unknown category slug: {category_slug}")


def next_post_id(posts: list[dict]) -> int:
    return max((post["id"] for post in posts), default=5000) + 1


def build_gallery_from_folder(
    photo_dir: Path,
    gallery_slug: str,
    gallery_title: str,
) -> tuple[dict, str | None]:
    photo_files = sorted(photo for photo in photo_dir.glob("*") if photo.is_file())
    if not photo_files:
        raise SystemExit(f"No photos found for gallery {gallery_slug}.")

    gallery_dir = PUBLIC_GALLERIES / gallery_slug
    thumbs_dir = gallery_dir / "thumbs"
    gallery_dir.mkdir(parents=True, exist_ok=True)
    thumbs_dir.mkdir(parents=True, exist_ok=True)

    images = []
    for index, src in enumerate(photo_files, start=1):
        ext = src.suffix.lower().lstrip(".") or "jpg"
        if ext in {"heic", "heif"}:
            ext = "jpg"
        dest_name = f"{index:03d}.{ext if ext in {'jpg', 'jpeg', 'png', 'webp'} else 'jpg'}"
        dest = gallery_dir / dest_name
        thumb_dest = thumbs_dir / f"{index:03d}.webp"

        with Image.open(src) as img:
            rgb = img.convert("RGB")
            if dest.suffix.lower() in {".jpg", ".jpeg"}:
                rgb.save(dest, "JPEG", quality=90, optimize=True)
            elif dest.suffix.lower() == ".png":
                rgb.save(dest, "PNG", optimize=True)
            else:
                rgb.save(dest.with_suffix(".jpg"), "JPEG", quality=90, optimize=True)
                dest = dest.with_suffix(".jpg")

        make_thumb(dest, thumb_dest)
        alt = f"{gallery_title} – fotografie {index}"
        images.append({
            "src": f"/galleries/{gallery_slug}/{dest.name}",
            "thumb": f"/galleries/{gallery_slug}/thumbs/{thumb_dest.name}",
            "alt": alt,
        })

    featured_rel = None
    featured = gallery_dir / "featured.jpg"
    if not featured.exists():
        first = gallery_dir / Path(images[0]["src"]).name
        with Image.open(first) as img:
            img.convert("RGB").save(featured, "JPEG", quality=90, optimize=True)
        featured_rel = f"/galleries/{gallery_slug}/featured.jpg"

    manifest = {
        "slug": gallery_slug,
        "title": gallery_title,
        "count": len(images),
        "images": images,
    }
    (gallery_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    if featured_rel is None and featured.exists():
        featured_rel = f"/galleries/{gallery_slug}/featured.jpg"
    return manifest, featured_rel


def process_upload(staging_path: Path, meta: dict) -> dict:
    posts = json.loads(POSTS_PATH.read_text(encoding="utf-8"))
    category = load_category(meta["categorySlug"])
    date_parts = meta["date"].split("-")
    year, month, day = int(date_parts[0]), int(date_parts[1]), int(date_parts[2])
    base_slug = slugify(meta["title"])
    slug = unique_post_slug(base_slug, posts)
    post_id = next_post_id(posts)

    galleries_meta = normalize_galleries_meta(meta)
    if not galleries_meta:
        raise SystemExit("No galleries found in upload metadata.")

    reserved_slugs: set[str] = set()
    local_galleries = []
    featured_image = None
    total_photos = 0

    for gallery_index, gallery in enumerate(galleries_meta, start=1):
        gallery_title = gallery.get("galleryTitle") or meta["title"]
        requested_slug = str(gallery.get("gallerySlug") or "").strip()
        base_gallery_slug = requested_slug or slugify(gallery_title)
        gallery_slug = unique_gallery_slug(base_gallery_slug, reserved_slugs)

        photo_dir = staging_path / f"g{gallery_index}"
        if not photo_dir.is_dir():
            photo_dir = staging_path / "photos"
        if gallery_index > 1 and photo_dir == staging_path / "photos":
            raise SystemExit("Multi-gallery upload missing per-gallery staging folders.")

        _, featured_rel = build_gallery_from_folder(photo_dir, gallery_slug, gallery_title)
        if featured_image is None and featured_rel:
            featured_image = featured_rel

        manifest_path = PUBLIC_GALLERIES / gallery_slug / "manifest.json"
        count = json.loads(manifest_path.read_text(encoding="utf-8")).get("count", 0)
        total_photos += count
        local_galleries.append({"slug": gallery_slug, "title": gallery_title})

    if featured_image is None:
        featured_image = f"/galleries/{local_galleries[0]['slug']}/featured.jpg"

    html = paragraphs_to_html(meta["text"])
    CONTENT_DIR.mkdir(parents=True, exist_ok=True)
    (CONTENT_DIR / f"{slug}.html").write_text(html + "\n", encoding="utf-8")

    post = {
        "id": post_id,
        "title": meta["title"],
        "slug": slug,
        "path": f"/{year}/{month:02d}/{day:02d}/{slug}/",
        "date": meta["date"],
        "year": year,
        "month": month,
        "day": day,
        "link": f"https://www.mervin-cz.com/{year}/{month:02d}/{day:02d}/{slug}/",
        "excerpt": make_excerpt(meta["text"]),
        "galleries": [],
        "featuredImage": featured_image,
        "categories": [category],
        "categoryIds": [category["id"]],
        "localGalleries": local_galleries,
    }

    posts.insert(0, post)
    POSTS_PATH.write_text(json.dumps(posts, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "slug": slug,
        "path": post["path"],
        "title": post["title"],
        "photoCount": total_photos,
        "galleryCount": len(local_galleries),
        "mode": "new-post",
    }


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: process-upload.py <upload-id>")

    upload_id = sys.argv[1]
    bucket = __import__("os").environ.get("UPLOAD_S3_BUCKET", "web-mervin-cz-com")
    prefix = __import__("os").environ.get("UPLOAD_S3_PREFIX", "uploads-staging")

    staging_path, meta = download_staging_from_s3(upload_id, bucket, prefix)
    if meta.get("mode") == "edit-text":
        raise SystemExit("Upload bundle is edit-text mode; use process-edit.py instead.")
    result = process_upload(staging_path, meta)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()