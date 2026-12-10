import pytest

from app import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(db_path=str(tmp_path / "test.db"), seed=False)
    app.testing = True
    return app.test_client()


@pytest.fixture
def made(client):
    r = client.post("/snippets", json={"title": "Binary search", "code": "def bs(): ...", "language": "Python",
                                       "tags": ["Python", "dsa", "dsa", " "]})
    assert r.status_code == 201
    return r.get_json()


def test_health_reports_status_and_version(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.get_json()
    assert body["status"] == "ok" and "version" in body


def test_home_page_lists_endpoints(client):
    r = client.get("/")
    assert r.status_code == 200 and b"/snippets" in r.data


def test_create_normalises_tags_and_sets_location(client):
    r = client.post("/snippets", json={"title": "  T  ", "code": "x", "tags": ["B", "a", "a"]})
    assert r.status_code == 201
    body = r.get_json()
    assert body["title"] == "T" and body["tags"] == ["a", "b"]
    assert r.headers["Location"] == f"/snippets/{body['id']}"


def test_get_by_id(client, made):
    r = client.get(f"/snippets/{made['id']}")
    assert r.status_code == 200
    assert r.get_json()["language"] == "python"


def test_missing_snippet_is_404_json(client):
    r = client.get("/snippets/999")
    assert r.status_code == 404 and r.get_json() == {"error": "Not found"}


@pytest.mark.parametrize("body, message", [
    (None, "JSON object"),
    ({"code": "x"}, "'title' is required"),
    ({"title": "t"}, "'code' is required"),
    ({"title": "", "code": "x"}, "non-empty"),
    ({"title": "t", "code": "x", "tags": "python"}, "list of strings"),
    ({"title": "t", "code": "x", "tags": [f"t{i}" for i in range(11)]}, "At most"),
    ({"title": "t" * 121, "code": "x"}, "longer than"),
])
def test_validation_errors_are_400(client, body, message):
    r = client.post("/snippets", json=body) if body is not None else client.post("/snippets", data="nope")
    assert r.status_code == 400
    assert message in r.get_json()["error"]


def test_filter_by_tag_and_text(client, made):
    client.post("/snippets", json={"title": "Dockerfile", "code": "FROM python", "tags": ["docker"]})
    assert [s["title"] for s in client.get("/snippets?tag=dsa").get_json()] == ["Binary search"]
    assert [s["title"] for s in client.get("/snippets?tag=DOCKER").get_json()] == ["Dockerfile"]
    assert [s["title"] for s in client.get("/snippets?q=FROM").get_json()] == ["Dockerfile"]
    assert client.get("/snippets?tag=rust").get_json() == []
    assert len(client.get("/snippets?limit=1").get_json()) == 1
    assert client.get("/snippets?limit=abc").status_code == 400


def test_patch_updates_fields_and_tags(client, made):
    r = client.patch(f"/snippets/{made['id']}", json={"title": "Binary search (iterative)", "tags": ["algo"]})
    assert r.status_code == 200
    body = r.get_json()
    assert body["title"] == "Binary search (iterative)" and body["tags"] == ["algo"]
    assert body["code"] == "def bs(): ..."
    assert client.get("/snippets?tag=dsa").get_json() == []
    assert client.patch("/snippets/999", json={"title": "x"}).status_code == 404
    assert client.patch(f"/snippets/{made['id']}", json={"code": ""}).status_code == 400


def test_delete_removes_snippet_and_its_tags(client, made):
    assert client.delete(f"/snippets/{made['id']}").status_code == 204
    assert client.get(f"/snippets/{made['id']}").status_code == 404
    assert client.get("/tags").get_json() == {}
    assert client.delete(f"/snippets/{made['id']}").status_code == 404


def test_tag_counts(client, made):
    client.post("/snippets", json={"title": "Two", "code": "y", "tags": ["dsa"]})
    assert client.get("/tags").get_json() == {"dsa": 2, "python": 1}


def test_data_survives_restart(tmp_path):
    path = str(tmp_path / "persist.db")
    first = create_app(db_path=path, seed=False).test_client()
    sid = first.post("/snippets", json={"title": "Keep me", "code": "x"}).get_json()["id"]
    second = create_app(db_path=path, seed=False).test_client()
    assert second.get(f"/snippets/{sid}").get_json()["title"] == "Keep me"


def test_samples_seeded_once(tmp_path):
    path = str(tmp_path / "seed.db")
    create_app(db_path=path, seed=True)
    client = create_app(db_path=path, seed=True).test_client()
    assert len(client.get("/snippets").get_json()) == 3


def test_wrong_method_is_405_json(client):
    r = client.put("/snippets")
    assert r.status_code == 405 and "error" in r.get_json()
