from io import StringIO

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from app.models import Base


def test_migration_upgrade_downgrade_and_metadata():
    engine = create_engine("sqlite://")
    config = Config("alembic.ini")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        assert (
            compare_metadata(MigrationContext.configure(connection), Base.metadata)
            == []
        )
        assert "service_requests" in inspect(connection).get_table_names()
        assert "attachments" in inspect(connection).get_table_names()
        command.downgrade(config, "0002")
        assert "attachments" not in inspect(connection).get_table_names()
        assert "auth_sessions" in inspect(connection).get_table_names()
        command.downgrade(config, "0001")
        assert "auth_sessions" not in inspect(connection).get_table_names()
        assert "users" in inspect(connection).get_table_names()
        command.upgrade(config, "head")
        assert (
            compare_metadata(MigrationContext.configure(connection), Base.metadata)
            == []
        )
        command.downgrade(config, "base")
        assert "service_requests" not in inspect(connection).get_table_names()
        command.upgrade(config, "head")
        assert (
            compare_metadata(MigrationContext.configure(connection), Base.metadata)
            == []
        )
    engine.dispose()


def test_map_migration_preserves_legacy_location_and_keeps_address_on_downgrade():
    engine = create_engine("sqlite://")
    config = Config("alembic.ini")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0003")
        connection.exec_driver_sql(
            "INSERT INTO users (id, login, password_hash, role) "
            "VALUES (1, 'resident', 'unused', 'resident')"
        )
        connection.exec_driver_sql(
            "INSERT INTO service_requests (resident_id, location, description) "
            "VALUES (1, 'Старое место', 'Протечка')"
        )
        command.upgrade(config, "0004")
        row = connection.exec_driver_sql(
            "SELECT location, map_address_id, map_address, latitude, longitude "
            "FROM service_requests"
        ).one()
        assert row == ("Старое место", None, None, None, None)
        connection.exec_driver_sql(
            "INSERT INTO service_requests (resident_id, location, description, "
            "map_address_id, map_address, latitude, longitude) VALUES "
            "(1, '', 'Протечка', 'first', 'Первый адрес', 59.8, 30.3), "
            "(1, 'Подъезд 2', 'Протечка', 'second', 'Второй адрес', 59.8, 30.3)"
        )
        command.downgrade(config, "0003")
        assert connection.exec_driver_sql(
            "SELECT location FROM service_requests ORDER BY id"
        ).scalars().all() == ["Старое место", "Первый адрес", "Второй адрес, Подъезд 2"]
    engine.dispose()


def test_offline_sql_with_special_password(monkeypatch, capsys):
    monkeypatch.setenv("POSTGRES_PASSWORD", "fictional%40@/:password")
    output = StringIO()
    config = Config("alembic.ini", output_buffer=output)
    command.upgrade(config, "head", sql=True)
    sql = output.getvalue()
    assert "CREATE TABLE service_requests" in sql
    assert "CREATE TABLE attachments" in sql
    assert "TIMESTAMP WITH TIME ZONE" in sql
    assert "CONSTRAINT request_status CHECK" in sql
    assert "fictional" not in sql
    captured = capsys.readouterr()
    assert "fictional" not in captured.out + captured.err


def test_online_constructs_url_without_interpolation(monkeypatch, tmp_path):
    password = "fictional%40@/:password"
    monkeypatch.setenv("POSTGRES_PASSWORD", password)
    sqlite_url = f"sqlite:///{tmp_path / 'migration.db'}"
    sqlite_engine = create_engine(sqlite_url)
    captured_urls = []

    def isolated_engine(url):
        captured_urls.append(url)
        assert url.drivername == "postgresql+psycopg"
        assert url.password == password
        return sqlite_engine

    monkeypatch.setattr("sqlalchemy.create_engine", isolated_engine)
    command.upgrade(Config("alembic.ini"), "head")
    assert len(captured_urls) == 1
    verification_engine = create_engine(sqlite_url)
    assert "service_requests" in inspect(verification_engine).get_table_names()
    verification_engine.dispose()
