"""Точка входа Uvicorn. Сборка веб-приложения."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import api_auth, api_requests
from app.config import STATIC_DIR, Settings
from app.errors import AccessDenied, Conflict, NotFound
from app.web import attachments, auth, dispatcher, resident, views
from app.web.access import LoginRequired

settings = Settings()
app = FastAPI(title=settings.app_name, debug=settings.app_debug)
app.state.settings = settings
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.add_exception_handler(LoginRequired, views.login_redirect)
app.add_exception_handler(StarletteHTTPException, views.show_http_error)
app.add_exception_handler(RequestValidationError, views.show_http_error)
for error in (AccessDenied, Conflict, NotFound):
    app.add_exception_handler(error, views.operation_error)


@app.get("/api/health")
def health() -> dict[str, str]:
    """Проверка связи с приложением без обращения к БД и Ollama."""
    return {"service": "housing-service-requests", "status": "ok"}


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    return views.templates.TemplateResponse(
        request=request, name="index.html", context={"title": app.title}
    )


app.include_router(api_auth.router)
app.include_router(api_requests.router)
app.include_router(auth.router)
app.include_router(resident.router)
app.include_router(dispatcher.router)
app.include_router(attachments.router)
