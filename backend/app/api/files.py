import asyncio
import hashlib
import io
import logging
import re
import threading
import unicodedata
import uuid
from contextlib import suppress
from urllib.parse import quote

import pymupdf
from fastapi import APIRouter, Response, UploadFile
from PIL import Image

from app.api.deps import DbDep, ServicesDep, UserDep
from app.api.schemas import FileOut
from app.core.errors import AppError, not_found
from app.db.repositories import FileRepo
from app.storage import StorageError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/files", tags=["files"])

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 10
MAX_PIXELS = 50_000_000
EXTENSIONS = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}


# MuPDF is not thread-safe, and uploads are checked in worker threads.
_mupdf_lock = threading.Lock()


def detect_type(data: bytes) -> str | None:
    """From the bytes: neither the extension nor the declared type can be trusted."""
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def check_upload(data: bytes) -> str:
    """The MIME type of an acceptable upload; raises AppError otherwise."""
    if len(data) > MAX_BYTES:
        raise AppError(413, "file_too_large", "Fichier trop volumineux (10 Mo maximum).")
    mime_type = detect_type(data)
    if mime_type is None:
        raise AppError(
            415, "unsupported_file_type", "Format non accepté. Envoyez un PDF, un PNG ou un JPEG."
        )
    unreadable = AppError(422, "unreadable_file", "Ce fichier est endommagé ou protégé.")
    if mime_type == "application/pdf":
        try:
            with _mupdf_lock, pymupdf.open(stream=data, filetype="pdf") as document:
                protected, pages = document.needs_pass, document.page_count
        except (pymupdf.FileDataError, RuntimeError, ValueError):
            raise unreadable from None
        if protected or not pages:
            raise unreadable
        if pages > MAX_PAGES:
            raise AppError(422, "too_many_pages", f"Ce PDF a {pages} pages ({MAX_PAGES} maximum).")
    else:
        try:
            with Image.open(io.BytesIO(data)) as image:
                if image.width * image.height > MAX_PIXELS:
                    raise AppError(422, "image_too_large", "Image trop grande (50 Mpx maximum).")
                image.verify()
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            raise unreadable from None
    return mime_type


def clean_filename(name: str | None, mime_type: str) -> str:
    base = re.split(r"[\\/]", name or "")[-1]
    base = "".join(c for c in base if unicodedata.category(c)[0] != "C").strip(" .")
    stem = base.rsplit(".", 1)[0][:150] or "document"
    return f"{stem}.{EXTENSIONS[mime_type]}"


@router.post("", status_code=201)
async def upload_file(file: UploadFile, user: UserDep, services: ServicesDep, db: DbDep) -> FileOut:
    data = await file.read(MAX_BYTES + 1)
    mime_type = await asyncio.to_thread(check_upload, data)
    repo = FileRepo(db, user.id)
    allowed = services.settings.user_storage_mb
    # Not exact when several uploads arrive together; it bounds what one account can store.
    if await repo.stored_bytes() + len(data) > allowed * 1024 * 1024:
        raise AppError(
            413,
            "storage_quota_reached",
            f"Votre espace de stockage est plein ({allowed} Mo). Supprimez des conversations "
            "qui contiennent des fichiers pour en libérer.",
        )
    key = f"users/{user.id}/uploads/{uuid.uuid4()}.{EXTENSIONS[mime_type]}"
    await services.storage.put(key, data, mime_type)
    try:
        record = await repo.create(
            kind="upload",
            filename=clean_filename(file.filename, mime_type),
            mime_type=mime_type,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            storage_key=key,
        )
        await db.commit()
    except Exception:
        # Without its row the object could never be found again, nor deleted.
        with suppress(StorageError):
            await services.storage.delete(key)
        raise
    return FileOut.model_validate(record)


@router.get("/{file_id}")
async def read_file(file_id: uuid.UUID, user: UserDep, db: DbDep) -> FileOut:
    record = await FileRepo(db, user.id).get(file_id)
    if record is None:
        raise not_found("Fichier")
    return FileOut.model_validate(record)


@router.get("/{file_id}/download")
async def download_file(
    file_id: uuid.UUID, user: UserDep, services: ServicesDep, db: DbDep
) -> Response:
    record = await FileRepo(db, user.id).get(file_id)
    if record is None:
        raise not_found("Fichier")
    try:
        data = await services.storage.get(record.storage_key)
    except StorageError:
        logger.warning("stored_object_missing", extra={"file_id": str(file_id)})
        raise not_found("Fichier") from None
    disposition = f"attachment; filename*=UTF-8''{quote(record.filename)}"
    return Response(
        data,
        media_type=record.mime_type,
        headers={"Content-Disposition": disposition, "Cache-Control": "private, no-store"},
    )


@router.delete("/{file_id}", status_code=204)
async def delete_file(file_id: uuid.UUID, user: UserDep, services: ServicesDep, db: DbDep) -> None:
    repo = FileRepo(db, user.id)
    record = await repo.get(file_id)
    if record is None:
        raise not_found("Fichier")
    # Object first: if that fails the row remains, and the deletion can be tried again.
    await services.storage.delete(record.storage_key)
    await repo.delete(record)
    await db.commit()
