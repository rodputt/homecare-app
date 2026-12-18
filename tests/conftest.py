"""Testes de API usam um Postgres real (o motor depende de EXCLUDE e de índices parciais).

Defina TEST_DATABASE_URL apontando para um banco descartável: o esquema public é apagado e recriado.
Sem a variável, os testes de API são pulados e só as regras puras rodam.
"""
from __future__ import annotations

import os

import pytest

TEST_DB = os.environ.get("TEST_DATABASE_URL")
os.environ.setdefault("GEOCODER", "off")  # nada de mapa de verdade nos testes


@pytest.fixture(scope="session")
def database():
    if not TEST_DB:
        pytest.skip("TEST_DATABASE_URL não definido")
    os.environ["DATABASE_URL"] = TEST_DB
    import psycopg

    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    from heroku_app import Database, run_migrations
    run_migrations("migrations", db=Database(TEST_DB, use_pool=False))
    return TEST_DB


@pytest.fixture()
def db(database):
    from heroku_app import Database
    d = Database(database, use_pool=False)
    tables = d.query("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'schema_migrations'")
    d.query("TRUNCATE " + ", ".join(t["tablename"] for t in tables) + " RESTART IDENTITY CASCADE")
    return d


@pytest.fixture()
def app(db):
    from heroku_app import Database
    from homecare import create_app, heroku
    application = create_app({"TESTING": True, "SECRET_KEY": "test", "S3_BACKEND": "memory", "MAIL_OUTBOX": []})
    heroku.db = Database(os.environ["DATABASE_URL"], use_pool=False)
    application.extensions["heroku_app"].db = heroku.db
    return application


class Api:
    def __init__(self, client):
        self.c = client

    def login(self, user_id: int):
        with self.c.session_transaction() as s:
            s.clear()
            s["uid"] = user_id
        return self

    def get(self, url, **kw):
        return self.c.get("/api/v1" + url, **kw)

    def post(self, url, json=None, **kw):
        return self.c.post("/api/v1" + url, json=json if json is not None else {}, **kw)

    def patch(self, url, json=None):
        return self.c.patch("/api/v1" + url, json=json or {})

    def put(self, url, json=None):
        return self.c.put("/api/v1" + url, json=json or {})


@pytest.fixture()
def agency(db):
    rows = db.query("INSERT INTO agencies (name) VALUES ('Teste') RETURNING id")
    agency_id = rows[0]["id"]
    admin = db.query("INSERT INTO users (agency_id, role, name, email, status) "
                     "VALUES (%s, 'admin', 'Ana Admin', 'ana@example.com', 'active') RETURNING id", (agency_id,))
    return {"id": agency_id, "admin_id": admin[0]["id"]}


@pytest.fixture()
def api(app, agency):
    return Api(app.test_client()).login(agency["admin_id"])
