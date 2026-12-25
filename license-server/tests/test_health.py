from fastapi.testclient import TestClient
from app import auth, db
from app.main import create_app


def test_health_ok():
    client = TestClient(create_app())
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}

def test_a_new_server_creates_its_tables(tmp_path, monkeypatch):
    engine = db.make_engine(f"sqlite+aiosqlite:///{tmp_path / 'new.db'}")
    monkeypatch.setattr(auth, "_engine", engine)
    monkeypatch.setattr(auth, "_Session", db.make_session_factory(engine))
    with TestClient(create_app()) as client:
        resp = client.post("/auth/start", json={"email": "new@x.com"})
    assert resp.status_code == 200
