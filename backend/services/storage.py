from __future__ import annotations

import uuid
from pathlib import Path

import httpx
from fastapi import HTTPException, UploadFile, status

from backend.config import MAX_PHOTO_BYTES, UPLOADS_DIR, settings

ALLOWED_IMAGE_TYPES: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/heic": ".heic",
    "image/heif": ".heif",
}


def _looks_like_valid_raster_image(data: bytes) -> bool:
    if len(data) < 12:
        return False
    # JPEG
    if data.startswith(b"\xff\xd8\xff"):
        return True
    # PNG
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return True
    # GIF
    if data.startswith((b"GIF87a", b"GIF89a")):
        return True
    # WEBP (RIFF....WEBP)
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True
    # HEIC / HEIF ISO BMFF (....ftyp)
    if data[4:8] == b"ftyp":
        return True
    return False


_storage_client: httpx.AsyncClient | None = None


def _get_storage_client() -> httpx.AsyncClient:
    """Persistent keep-alive AsyncClient to avoid repeated TCP/TLS handshakes to Supabase Storage."""
    global _storage_client
    if _storage_client is None or _storage_client.is_closed:
        _storage_client = httpx.AsyncClient(
            timeout=20.0,
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )
    return _storage_client


async def prepare_request_photo(photo: UploadFile) -> tuple[bytes, str, str, str]:
    """
    Reads and validates an uploaded photo and returns
    (raw_bytes, content_type, filename, public_photo_url).
    Allows the caller to run the storage upload concurrently with database writes.
    """
    content_type = (photo.content_type or "").split(";")[0].strip().lower()
    if content_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported photo format. Upload a JPEG, PNG, WEBP, GIF, or HEIC image.",
        )

    raw_bytes = await photo.read()
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded photo file is empty.",
        )
    if len(raw_bytes) > MAX_PHOTO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Photo exceeds the 10 MB maximum file size.",
        )
    if not _looks_like_valid_raster_image(raw_bytes):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid image file. Please attach a genuine camera photo or raster image.",
        )

    ext = ALLOWED_IMAGE_TYPES[content_type]
    filename = f"wr_{uuid.uuid4().hex}{ext}"

    if settings.uses_supabase_storage:
        bucket = settings.SUPABASE_STORAGE_BUCKET
        public_url = f"{settings.SUPABASE_URL}/storage/v1/object/public/{bucket}/{filename}"
    else:
        public_url = f"/uploads/{filename}"

    return raw_bytes, content_type, filename, public_url


async def store_request_photo_bytes(raw_bytes: bytes, content_type: str, filename: str) -> str:
    """Uploads already-validated photo bytes to Supabase Storage (or local fallback)."""
    if settings.uses_supabase_storage:
        bucket = settings.SUPABASE_STORAGE_BUCKET
        upload_url = f"{settings.SUPABASE_URL}/storage/v1/object/{bucket}/{filename}"
        headers = {
            "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
            "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
            "Content-Type": content_type,
            "x-upsert": "true",
        }
        try:
            client = _get_storage_client()
            resp = await client.post(upload_url, content=raw_bytes, headers=headers)
            if resp.status_code not in (200, 201):
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"Supabase Storage upload failed ({resp.status_code}). Verify bucket '{bucket}' exists.",
                )
        except httpx.HTTPError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Unable to reach Supabase Storage: {exc}",
            ) from exc

        return f"{settings.SUPABASE_URL}/storage/v1/object/public/{bucket}/{filename}"

    # Local fallback storage (for offline / local demo)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    target_path: Path = UPLOADS_DIR / filename
    target_path.write_bytes(raw_bytes)
    return f"/uploads/{filename}"


async def upload_request_photo(photo: UploadFile) -> str:
    """Validates and uploads a work request photo, returning its accessible URL."""
    raw_bytes, content_type, filename, _ = await prepare_request_photo(photo)
    return await store_request_photo_bytes(raw_bytes, content_type, filename)
