"""Приём multipart-форм и потоковая выдача вложений."""

from collections.abc import AsyncGenerator, Iterator
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import StreamingResponse
from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app import attachments
from app.attachments import MAX_VIDEO_SIZE, AttachmentError, Upload
from app.models import Attachment, Role
from app.web.access import DB, RequestID, require_account
from app.web.views import detail_response, resident_redirect

router = APIRouter()
MAX_UPLOAD_BODY = MAX_VIDEO_SIZE + 65_536  # Допуск на поля и заголовки формы.


MEDIA_EXTENSIONS = {
    "image/jpeg": (".jpg", ".jpeg"),
    "image/png": (".png",),
    "video/mp4": (".mp4",),
}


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


@router.post("/resident/requests/{request_id}/attachments")
def upload_attachment(
    request: Request,
    request_id: RequestID,
    db: DB,
    form: Annotated[FormData, Depends(attachment_form)],
):
    csrf = form.get("csrf_token")
    account = require_account(
        request, db, Role.RESIDENT, csrf if isinstance(csrf, str) else ""
    )
    file = form.get("file")
    upload = (
        Upload(file.file, file.filename, file.size)
        if isinstance(file, UploadFile)
        else None
    )
    try:
        attachments.add_attachment(
            db,
            account.user,
            request_id,
            request.app.state.settings.attachments_dir,
            upload,
        )
    except AttachmentError as error:
        return detail_response(
            request,
            db,
            account,
            request_id,
            attachment_error=str(error),
            status_code=422,
        )
    return resident_redirect(request_id)


@router.post("/resident/requests/{request_id}/attachments/{attachment_id}/delete")
def delete_attachment(
    request: Request,
    request_id: RequestID,
    attachment_id: RequestID,
    db: DB,
    csrf_token: Annotated[str, Form()] = "",
):
    account = require_account(request, db, Role.RESIDENT, csrf_token)
    attachments.delete_attachment(
        db,
        account.user,
        request_id,
        attachment_id,
        request.app.state.settings.attachments_dir,
    )
    return resident_redirect(request_id)


@router.get("/requests/{request_id}/attachments/{attachment_id}")
def download_attachment(
    request: Request,
    request_id: RequestID,
    attachment_id: RequestID,
    db: DB,
    resources: Annotated[ExitStack, Depends(download_resources)],
):
    account = require_account(request, db)
    item = attachments.get_download(db, account.user, request_id, attachment_id)
    return attachment_response(
        request.app.state.settings.attachments_dir, item, resources
    )
