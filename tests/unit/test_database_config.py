"""Production's connection budget (docs/deploying.md, "Production Scaling")
counts on each worker holding at most one database connection per thread."""

from server import config


def pool(options):
    return options.get("pool_size"), options.get("max_overflow")


def test_postgres_caps_each_worker_at_one_connection_per_thread(monkeypatch):
    monkeypatch.delenv("CLOUD_SQL_INSTANCE", raising=False)
    monkeypatch.delenv("GUNICORN_THREADS", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://db.example.edu/sections")
    assert pool(config._database_config(False)["SQLALCHEMY_ENGINE_OPTIONS"]) == (8, 0)
    monkeypatch.setenv("GUNICORN_THREADS", "4")
    assert pool(config._database_config(False)["SQLALCHEMY_ENGINE_OPTIONS"]) == (4, 0)


def test_cloud_sql_caps_each_worker_at_one_connection_per_thread(monkeypatch):
    monkeypatch.setattr(config, "_cloud_sql_creator", lambda *args: "creator")
    monkeypatch.setenv("CLOUD_SQL_INSTANCE", "project:region:instance")
    monkeypatch.setenv("DB_USER", "sections-app")
    monkeypatch.setenv("DB_NAME", "sections")
    monkeypatch.delenv("GUNICORN_THREADS", raising=False)
    assert pool(config._database_config(False)["SQLALCHEMY_ENGINE_OPTIONS"]) == (8, 0)


def test_sqlite_keeps_its_own_pool(monkeypatch):
    monkeypatch.delenv("CLOUD_SQL_INSTANCE", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert config._database_config(True)["SQLALCHEMY_ENGINE_OPTIONS"] == {"pool_pre_ping": True, "hide_parameters": True}
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    assert config._database_config(False)["SQLALCHEMY_ENGINE_OPTIONS"] == {"pool_pre_ping": True, "hide_parameters": True}
