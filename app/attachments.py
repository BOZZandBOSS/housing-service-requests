"""Проверка и частное хранение файлов заявок."""

import logging
from collections.abc import AsyncGenerator, Iterable, Iterator
from contextlib import ExitStack, contextmanager
from functools import partial
from pathlib import Path
from shutil import copyfileobj
from urllib.parse import quote
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app.models import Attachment

MAX_ATTACHMENTS = 3
MAX_PHOTO_SIZE = 10_000_000
MAX_VIDEO_SIZE = 30_000_000
MAX_UPLOAD_BODY = MAX_VIDEO_SIZE + 65_536  # Допуск на поля и заголовки формы.
MP4_BRANDS = {b"isom", b"mp41", b"mp42", b"avc1", b"M4V ", b"MSNV", b"dash"} | {
    f"iso{version}".encode("ascii") for version in range(2, 10)
}
MEDIA_EXTENSIONS = {
    "image/jpeg": (".jpg", ".jpeg"),
    "image/png": (".png",),
    "video/mp4": (".mp4",),
}
logger = logging.getLogger(__name__)


class AttachmentError(ValueError):
    """Ошибка ввода, которую можно показать рядом с формой."""


class UploadTooLarge(MultiPartException):
    pass


async def limited_upload_body(request: Request) -> AsyncGenerator[bytes]:
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_UPLOAD_BODY:
            raise UploadTooLarge("Размер загрузки превышает 30 МБ")
        yield chunk


async def attachment_form(request: Request) -> AsyncGenerator[FormData]:
    content_type = request.headers.get("content-type", "").partition(";")[0]
    if content_type.strip().lower() != "multipart/form-data":
        raise HTTPException(status_code=400, detail="Ожидается форма с файлом")
    parser = MultiPartParser(
        request.headers, limited_upload_body(request), max_files=1, max_fields=1
    )
    try:
        form = await parser.parse()
    except UploadTooLarge as error:
        raise HTTPException(status_code=413, detail=error.message) from error
    except MultiPartException as error:
        raise HTTPException(
            status_code=400, detail="Не удалось прочитать форму"
        ) from error
    try:
        yield form
    finally:
        await form.close()


def detect_media_type(header: bytes) -> str:
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"):
        return "image/png"
    if header[4:8] == b"ftyp":
        box_size = int.from_bytes(header[:4], "big")
        if 16 <= box_size <= len(header) and box_size % 4 == 0:
            brands = [header[8:12]]
            brands.extend(header[i : i + 4] for i in range(16, box_size, 4))
            if MP4_BRANDS.intersection(brands):
                return "video/mp4"
    raise AttachmentError("Выберите фото JPEG, PNG или видео MP4.")


def validate_upload(upload: UploadFile) -> tuple[str, int, str]:
    if not upload.size:
        raise AttachmentError("Выберите непустой файл.")
    media_type = detect_media_type(upload.file.read(4096))
    upload.file.seek(0)
    if media_type == "video/mp4" and upload.size > MAX_VIDEO_SIZE:
        raise AttachmentError("Видео должно быть не больше 30 МБ.")
    if media_type != "video/mp4" and upload.size > MAX_PHOTO_SIZE:
        raise AttachmentError("Фото должно быть не больше 10 МБ.")

    filename = (upload.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    filename = "".join(char for char in filename if char.isprintable()).strip()[:255]
    return media_type, upload.size, filename or "Вложение"


def save_attachment(
    db: Session, directory: Path, item: Attachment, upload: UploadFile
) -> None:
    item.storage_key = uuid4().hex
    path = directory / item.storage_key
    db.add(item)
    db.flush()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with ExitStack() as cleanup:
        with path.open("xb") as output:
            cleanup.callback(path.unlink, missing_ok=True)
            copyfileobj(upload.file, output)
        db.commit()
        cleanup.pop_all()


@contextmanager
def stage_attachment_removal(
    directory: Path, items: Iterable[Attachment]
) -> Iterator[None]:
    pending_files = []
    with ExitStack() as undo:
        for item in items:
            path = directory / item.storage_key
            pending = directory / f".deleting-{item.storage_key}"
            try:
                path.rename(pending)
            except FileNotFoundError:
                # Запись о пропавшем файле всё равно можно удалить.
                continue
            undo.callback(pending.rename, path)
            pending_files.append(pending)
        yield
        undo.pop_all()
    for pending in pending_files:
        try:
            pending.unlink()
        except OSError:
            logger.exception("Не удалось удалить временный файл вложения")


def download_resources() -> Iterator[ExitStack]:
    with ExitStack() as resources:
        yield resources


def attachment_response(
    directory: Path, item: Attachment, resources: ExitStack
) -> StreamingResponse:
    try:
        file = resources.enter_context((directory / item.storage_key).open("rb"))
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="Вложение не найдено") from error
    filename = item.filename
    extensions = MEDIA_EXTENSIONS[item.media_type]
    if not filename.lower().endswith(extensions):
        filename = f"{Path(filename).stem}{extensions[0]}"
    encoded_filename = quote(filename, safe="")
    return StreamingResponse(
        iter(partial(file.read, 64 * 1024), b""),
        media_type=item.media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}",
            "Content-Length": str(item.size),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
