"""Проверка файлов, доступ к вложениям и согласованное хранение с БД."""

import logging
from collections.abc import Iterable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from shutil import copyfileobj
from typing import BinaryIO
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.errors import NotFound
from app.models import Attachment, User
from app.requests import get_own_draft, get_request, lock_own_draft

MAX_ATTACHMENTS = 3
MAX_PHOTO_SIZE = 10_000_000
MAX_VIDEO_SIZE = 30_000_000
MP4_BRANDS = {b"isom", b"mp41", b"mp42", b"avc1", b"M4V ", b"MSNV", b"dash"} | {
    f"iso{version}".encode("ascii") for version in range(2, 10)
}
logger = logging.getLogger(__name__)


class AttachmentError(ValueError):
    """Ошибка ввода, которую можно показать рядом с формой."""


@dataclass(frozen=True)
class Upload:
    file: BinaryIO
    filename: str | None
    size: int | None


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


def validate_upload(upload: Upload) -> tuple[str, int, str]:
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


def _save_attachment(
    db: Session, directory: Path, item: Attachment, upload: Upload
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


def _get_attachment(db: Session, request_id: int, attachment_id: int) -> Attachment:
    attachment = db.scalar(
        select(Attachment).where(
            Attachment.id == attachment_id, Attachment.request_id == request_id
        )
    )
    if attachment is None:
        raise NotFound("Вложение не найдено")
    return attachment


def get_download(
    db: Session, user: User, request_id: int, attachment_id: int
) -> Attachment:
    get_request(db, user, request_id)
    return _get_attachment(db, request_id, attachment_id)


def add_attachment(
    db: Session, user: User, request_id: int, directory: Path, upload: Upload | None
) -> None:
    get_own_draft(db, user, request_id)
    if upload is None:
        raise AttachmentError("Выберите файл.")
    media_type, size, filename = validate_upload(upload)
    lock_own_draft(db, user, request_id)
    # Считаем после блокировки, даже если список вложений уже загружали.
    count = db.scalar(
        select(func.count(Attachment.id)).where(Attachment.request_id == request_id)
    )
    if count >= MAX_ATTACHMENTS:
        db.rollback()
        raise AttachmentError(f"К заявке можно приложить до {MAX_ATTACHMENTS} файлов.")
    item = Attachment(
        request_id=request_id, filename=filename, media_type=media_type, size=size
    )
    _save_attachment(db, directory, item, upload)


def delete_attachment(
    db: Session, user: User, request_id: int, attachment_id: int, directory: Path
) -> None:
    lock_own_draft(db, user, request_id)
    attachment = _get_attachment(db, request_id, attachment_id)
    with stage_attachment_removal(directory, [attachment]):
        db.delete(attachment)
        db.commit()
