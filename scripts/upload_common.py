#!/usr/bin/env python3
"""Shared helpers for upload processing scripts."""

from __future__ import annotations

import html as html_module
import json
import re
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POSTS_PATH = ROOT / "src" / "data" / "posts.json"
CONTENT_DIR = ROOT / "src" / "content" / "posts"
PUBLIC_GALLERIES = ROOT / "public" / "galleries"
STAGING_DIR = ROOT / ".upload-staging"


def slugify(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_text.lower()).strip("-")
    return slug or "clanek"


def paragraphs_to_html(text: str) -> str:
    blocks = [block.strip() for block in re.split(r"\n\s*\n", text) if block.strip()]
    if not blocks:
        blocks = [text.strip()] if text.strip() else []
    return "\n\n".join(f"<p>{block.replace(chr(10), '<br>')}</p>" for block in blocks)


def html_to_paragraphs(html_content: str) -> str:
    """Reverse of paragraphs_to_html for upload edit prefill (plain paragraphs for textarea)."""
    source = html_content.strip()
    if not source:
        return ""

    paragraphs: list[str] = []
    for match in re.finditer(r"<p\b[^>]*>(.*?)</p>", source, flags=re.IGNORECASE | re.DOTALL):
        inner = match.group(1)
        inner = re.sub(r"<br\s*/?>", "\n", inner, flags=re.IGNORECASE)
        inner = re.sub(r"<[^>]+>", "", inner)
        inner = html_module.unescape(inner.replace("\r\n", "\n").replace("\r", "\n"))
        inner = inner.replace("\u00a0", " ").strip()
        if inner:
            paragraphs.append(inner)

    if paragraphs:
        return "\n\n".join(paragraphs)

    plain = strip_html(source)
    return html_module.unescape(plain)


def strip_html(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def make_excerpt(text: str, max_len: int = 160) -> str:
    plain = re.sub(r"\s+", " ", text).strip()
    if len(plain) <= max_len:
        return plain
    return f"{plain[:max_len].rstrip()}…"


def make_excerpt_from_html(html: str, max_len: int = 160) -> str:
    return make_excerpt(strip_html(html), max_len)


def normalize_prefix(prefix: str) -> str:
    return prefix.strip().strip("/")


def normalize_upload_id(raw: str) -> str:
    value = raw.strip().strip("/")
    if not value:
        raise SystemExit("Upload ID is empty.")
    if "/" in value:
        parts = [part for part in value.split("/") if part]
        if len(parts) >= 2 and parts[0] == "uploads-staging":
            return parts[1]
        return parts[-1]
    return value


def staging_object_key(prefix: str, upload_id: str, *parts: str) -> str:
    segments = [normalize_prefix(prefix), normalize_upload_id(upload_id), *parts]
    return "/".join(segment.strip("/") for segment in segments if segment.strip("/"))


def resolve_meta_key(s3, bucket: str, prefix: str, upload_id: str) -> str:
    import botocore

    normalized_id = normalize_upload_id(upload_id)
    normalized_prefix = normalize_prefix(prefix)
    permission_errors: list[str] = []
    candidates = [
        staging_object_key(prefix, upload_id, "meta.json"),
        f"{normalized_prefix}/{normalized_id}/meta.json",
        f"{normalized_prefix}//{normalized_id}/meta.json",
    ]
    seen = set()
    for meta_key in candidates:
        if meta_key in seen:
            continue
        seen.add(meta_key)
        try:
            s3.head_object(Bucket=bucket, Key=meta_key)
            return meta_key
        except botocore.exceptions.ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            if code in {"403", "AccessDenied"}:
                permission_errors.append(meta_key)
                continue
            if code not in {"404", "NoSuchKey", "NotFound"}:
                raise

    response = s3.list_objects_v2(
        Bucket=bucket,
        Prefix=f"{normalized_prefix}/",
        Delimiter="/",
    )
    for common_prefix in response.get("CommonPrefixes", []):
        folder = common_prefix.get("Prefix", "")
        folder_id = folder.rstrip("/").split("/")[-1]
        if folder_id != normalized_id:
            continue
        meta_key = f"{folder}meta.json"
        try:
            s3.head_object(Bucket=bucket, Key=meta_key)
            return meta_key
        except botocore.exceptions.ClientError as error:
            code = error.response.get("Error", {}).get("Code")
            if code in {"403", "AccessDenied"}:
                permission_errors.append(meta_key)
                continue
            if code not in {"404", "NoSuchKey", "NotFound"}:
                raise

    search_prefixes = []
    for candidate in [normalized_prefix, "uploads-staging", "upload-staging"]:
        if candidate and candidate not in search_prefixes:
            search_prefixes.append(candidate)

    for search_prefix in search_prefixes:
        scan_prefix = f"{search_prefix}/"
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket, Prefix=scan_prefix):
            for item in page.get("Contents", []):
                key = item.get("Key", "")
                if not key.endswith("/meta.json"):
                    continue
                if f"/{normalized_id}/" not in key and not key.endswith(f"/{normalized_id}/meta.json"):
                    continue
                try:
                    s3.head_object(Bucket=bucket, Key=key)
                    return key
                except botocore.exceptions.ClientError as error:
                    code = error.response.get("Error", {}).get("Code")
                    if code in {"403", "AccessDenied"}:
                        permission_errors.append(key)
                        continue
                    if code not in {"404", "NoSuchKey", "NotFound"}:
                        raise

    listing_prefix = staging_object_key(prefix, upload_id)
    response = s3.list_objects_v2(Bucket=bucket, Prefix=f"{listing_prefix}/", MaxKeys=5)
    found_keys = [item["Key"] for item in response.get("Contents", []) if item.get("Key")]

    folder_response = s3.list_objects_v2(
        Bucket=bucket,
        Prefix=f"{normalized_prefix}/",
        Delimiter="/",
    )
    visible_folders = [
        entry.get("Prefix", "").rstrip("/").split("/")[-1]
        for entry in folder_response.get("CommonPrefixes", [])
        if entry.get("Prefix")
    ]

    hint = ""
    if found_keys:
        hint = f" Found objects under s3://{bucket}/{listing_prefix}/: {', '.join(found_keys[:5])}."
    else:
        hint = f" No objects found under s3://{bucket}/{listing_prefix}/."
    if visible_folders:
        hint += f" Visible folders under {normalized_prefix}/: {', '.join(visible_folders[:10])}."
    else:
        hint += f" No folders visible under s3://{bucket}/{normalized_prefix}/."

    if permission_errors:
        raise SystemExit(
            "Cannot read upload bundle from S3 (AccessDenied). "
            f"Bucket {bucket}, tried keys including {permission_errors[0]}. "
            "Use AWS credentials for the same account as the upload API, or rerun Bootstrap AWS."
        )

    raise SystemExit(
        "Upload bundle not found in S3. "
        f"Tried keys: {', '.join(seen)} in bucket {bucket}.{hint} "
        "Verify the upload ID from S3 and that UPLOAD_S3_BUCKET / UPLOAD_S3_PREFIX match the upload API."
    )


def log_aws_identity(s3) -> None:
    import boto3

    sts = boto3.client("sts", region_name=s3.meta.region_name)
    identity = sts.get_caller_identity()
    print(
        f"AWS identity: account={identity.get('Account')} arn={identity.get('Arn')}",
        file=sys.stderr,
    )


def fetch_meta(upload_id: str, bucket: str, prefix: str) -> dict:
    import boto3

    region = __import__("os").environ.get("AWS_REGION", "us-east-1")
    normalized_id = normalize_upload_id(upload_id)
    normalized_prefix = normalize_prefix(prefix)
    s3 = boto3.client("s3", region_name=region)
    log_aws_identity(s3)
    print(
        f"Reading upload meta from s3://{bucket}/{normalized_prefix}/{normalized_id}/ "
        f"(region={region})",
        file=sys.stderr,
    )
    meta_key = resolve_meta_key(s3, bucket, normalized_prefix, normalized_id)
    meta_obj = s3.get_object(Bucket=bucket, Key=meta_key)
    return json.loads(meta_obj["Body"].read().decode("utf-8"))


def download_staging_from_s3(upload_id: str, bucket: str, prefix: str) -> tuple[Path, dict]:
    import boto3

    region = __import__("os").environ.get("AWS_REGION", "us-east-1")
    normalized_id = normalize_upload_id(upload_id)
    s3 = boto3.client("s3", region_name=region)
    meta = fetch_meta(upload_id, bucket, prefix)
    staging_path = STAGING_DIR / normalized_id
    effective_bucket = meta.get("storageBucket", bucket)

    galleries = meta.get("galleries")
    if galleries:
        for gallery_index, gallery in enumerate(galleries, start=1):
            gallery_path = staging_path / f"g{gallery_index}"
            gallery_path.mkdir(parents=True, exist_ok=True)
            for photo_index, key in enumerate(gallery.get("photoKeys", []), start=1):
                obj = s3.get_object(Bucket=effective_bucket, Key=key)
                suffix = Path(key).suffix or ".jpg"
                target = gallery_path / f"{photo_index:03d}{suffix}"
                target.write_bytes(obj["Body"].read())
    elif meta.get("photoKeys"):
        photos_path = staging_path / "photos"
        photos_path.mkdir(parents=True, exist_ok=True)
        for index, key in enumerate(meta.get("photoKeys", []), start=1):
            obj = s3.get_object(Bucket=effective_bucket, Key=key)
            suffix = Path(key).suffix or ".jpg"
            target = photos_path / f"{index:03d}{suffix}"
            target.write_bytes(obj["Body"].read())

    return staging_path, meta


def unique_post_slug(base: str, posts: list[dict]) -> str:
    existing = {post["slug"] for post in posts}
    if base not in existing:
        return base
    index = 2
    while f"{base}-{index}" in existing:
        index += 1
    return f"{base}-{index}"


def unique_gallery_slug(base: str, reserved: set[str]) -> str:
    slug = slugify(base) if base else "galerie"
    if slug not in reserved and not (PUBLIC_GALLERIES / slug).exists():
        reserved.add(slug)
        return slug
    index = 2
    while True:
        candidate = f"{slug}-{index}"
        if candidate not in reserved and not (PUBLIC_GALLERIES / candidate).exists():
            reserved.add(candidate)
            return candidate
        index += 1


def normalize_galleries_meta(meta: dict) -> list[dict]:
    if meta.get("galleries"):
        return meta["galleries"]
    if meta.get("photoKeys"):
        return [
            {
                "galleryTitle": meta.get("galleryTitle") or meta.get("title") or "Galerie",
                "gallerySlug": None,
                "photoKeys": meta["photoKeys"],
            }
        ]
    return []