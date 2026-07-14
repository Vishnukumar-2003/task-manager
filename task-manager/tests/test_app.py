import pytest

from app import create_app, db, Task


@pytest.fixture
def client():
    app = create_app(test_config={"SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:", "TESTING": True})
    with app.test_client() as client:
        with app.app_context():
            db.create_all()
        yield client
        with app.app_context():
            db.drop_all()


def test_index_returns_200(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"Task Manager" in resp.data


def test_healthz(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "ok"


def test_create_task_via_form(client):
    resp = client.post("/tasks", data={"title": "Buy milk", "description": "2%"}, follow_redirects=True)
    assert resp.status_code == 200
    assert b"Buy milk" in resp.data
    with client.application.app_context():
        assert Task.query.count() == 1
        assert Task.query.first().title == "Buy milk"


def test_create_task_empty_title_redirects(client):
    resp = client.post("/tasks", data={"title": "", "description": ""}, follow_redirects=True)
    assert resp.status_code == 200
    with client.application.app_context():
        assert Task.query.count() == 0


def test_toggle_task(client):
    with client.application.app_context():
        t = Task(title="Test toggle")
        db.session.add(t)
        db.session.commit()
        tid = t.id

    resp = client.post(f"/tasks/{tid}/toggle", follow_redirects=True)
    assert resp.status_code == 200
    with client.application.app_context():
        assert Task.query.get(tid).done is True

    resp = client.post(f"/tasks/{tid}/toggle", follow_redirects=True)
    with client.application.app_context():
        assert Task.query.get(tid).done is False


def test_delete_task(client):
    with client.application.app_context():
        t = Task(title="Delete me")
        db.session.add(t)
        db.session.commit()
        tid = t.id

    resp = client.post(f"/tasks/{tid}/delete", follow_redirects=True)
    assert resp.status_code == 200
    with client.application.app_context():
        assert Task.query.get(tid) is None


def test_api_list_tasks(client):
    resp = client.get("/api/tasks")
    assert resp.status_code == 200
    assert resp.get_json() == []


def test_api_create_task(client):
    resp = client.post("/api/tasks", json={"title": "API task", "description": "desc"})
    assert resp.status_code == 201
    data = resp.get_json()
    assert data["title"] == "API task"
    assert data["done"] is False


def test_api_create_task_no_title(client):
    resp = client.post("/api/tasks", json={"title": ""})
    assert resp.status_code == 400


def test_api_delete_task(client):
    resp = client.post("/api/tasks", json={"title": "To delete"})
    tid = resp.get_json()["id"]
    resp = client.delete(f"/api/tasks/{tid}")
    assert resp.status_code == 200
    assert resp.get_json()["deleted"] is True


def test_api_delete_nonexistent_task(client):
    resp = client.delete("/api/tasks/9999")
    assert resp.status_code == 404
