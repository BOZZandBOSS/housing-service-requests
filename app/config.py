from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parent.parent / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Заявки в жилищную службу"
    app_debug: bool = False
    session_cookie_secure: bool = False
    attachments_dir: Path = APP_DIR.parent / "uploads"
    ollama_model: str = Field(default="qwen3:4b-instruct", min_length=1)
    ollama_timeout: float = Field(default=30, gt=0, allow_inf_nan=False)

    @field_validator("app_name")
    @classmethod
    def name_must_not_be_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("APP_NAME не может быть пустым")
        return value

    @field_validator("attachments_dir")
    @classmethod
    def private_attachments_directory(cls, value: Path) -> Path:
        directory = value.resolve()
        if directory.is_relative_to(STATIC_DIR.resolve()):
            raise ValueError("Хранилище вложений должно быть вне каталога static")
        return directory


class DatabaseSettings(BaseSettings):
    """Настройки БД проверяются только при обращении к ней."""

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parent.parent / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    postgres_db: str = "housing_requests"
    postgres_user: str = "housing_user"
    postgres_password: SecretStr = SecretStr("")

    @field_validator("postgres_host", "postgres_db", "postgres_user")
    @classmethod
    def database_text_must_not_be_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Настройка подключения к БД не может быть пустой")
        return value

    @field_validator("postgres_port")
    @classmethod
    def port_must_be_valid(cls, value: int) -> int:
        if not 1 <= value <= 65535:
            raise ValueError("Порт БД должен быть от 1 до 65535")
        return value


class DemoSettings(BaseSettings):
    """Пароли требуются только при явном создании демо-пользователей."""

    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parent.parent / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )
    demo_resident_password: SecretStr = SecretStr("")
    demo_dispatcher_password: SecretStr = SecretStr("")
