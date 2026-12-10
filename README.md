# Snippet API: Flask service with a gated CI/CD pipeline to Render

A REST API for saving code snippets and finding them by tag or text. Every push to `main` goes through lint, tests, an image build, a container smoke test and a vulnerability scan. Only then is it deployed, and the pipeline checks that the live site is serving the new commit.

**Live:** [snippet-api-vivek.onrender.com](https://snippet-api-vivek.onrender.com) · [`/health`](https://snippet-api-vivek.onrender.com/health) shows the deployed commit. It runs on Render's free tier, so the first request after 15 idle minutes takes about 50 s to wake the service.

![CI/CD](https://github.com/Vivekkharnotia/devops-cicd-project/actions/workflows/ci-cd.yml/badge.svg)

---

## Pipeline

```mermaid
flowchart LR
    P[push / PR to main] --> T[Lint + test<br/>ruff · pytest<br/>coverage ≥ 90%]
    T --> B[Build image<br/>Buildx + layer cache]
    B --> S[Smoke-test container<br/>health · create · search ·<br/>400 on bad input · non-root]
    S --> V[Trivy scan<br/>fail on HIGH/CRITICAL]
    V -->|main only| R[Push to GHCR<br/>:sha and :latest]
    R --> D[Render deploy hook]
    D --> W[Wait until /health<br/>reports this commit]
    W --> L[Live smoke test]
```

| Stage | What it proves | Where |
|---|---|---|
| Lint and test | Code style plus 19 tests (validation, CRUD, search, persistence across restarts). Fails under 90% coverage; currently 98%. | `test` job |
| Build | The Dockerfile builds; layers are cached between runs. | `image` job |
| Container smoke test | The real image starts, serves `/health` with the right commit, creates and finds a snippet, rejects bad input with 400, and runs as a non-root user. | `image` job |
| Vulnerability scan | No fixable HIGH or CRITICAL CVEs in the image. The first scan found 9 in the Python base image (glibc, OpenSSL, zstd); the Dockerfile now applies Debian security updates. | `image` job |
| Publish | Image pushed to `ghcr.io/vivekkharnotia/snippet-api` tagged with the commit SHA. | `image` job |
| Deploy | Calls Render's deploy hook, then polls `/health` until it reports this commit, then runs a live smoke test. A deploy that never goes live fails the pipeline. | `deploy` job |

Pull requests run everything except publish and deploy. The deploy hook URL lives only in GitHub Secrets (`RENDER_DEPLOY_HOOK`), and Render's own auto-deploy is off ([`render.yaml`](render.yaml)), so nothing reaches production without passing CI.

## API

| Method | Endpoint | What it does |
|---|---|---|
| `GET` | `/health` | Liveness, deployed version, uptime |
| `GET` | `/snippets` | List; filter with `?tag=python`, search with `?q=docker`, `?limit=` (max 100) |
| `POST` | `/snippets` | Create `{title, code, language?, tags?}` → `201` with `Location` |
| `GET` | `/snippets/<id>` | One snippet, or `404` |
| `PATCH` | `/snippets/<id>` | Update any field; `tags` replaces the set |
| `DELETE` | `/snippets/<id>` | Delete → `204` |
| `GET` | `/tags` | Tag counts |

Input is validated: required fields, types, length limits, and at most 10 tags. Tags are lower-cased and de-duplicated. Errors are JSON (`{"error": "..."}`) with `400`, `404` or `405`.

```console
$ curl -X POST https://snippet-api-vivek.onrender.com/snippets -H "Content-Type: application/json" \
    -d '{"title":"Hello","code":"print(1)","tags":["python"]}'
{"id":4,"title":"Hello","language":"","tags":["python"],"code":"print(1)","created_at":"..."}

$ curl "https://snippet-api-vivek.onrender.com/snippets?tag=python"
$ curl -X POST https://snippet-api-vivek.onrender.com/snippets -d 'nope'
{"error":"Body must be a JSON object"}     # HTTP 400
```

## Design notes

- **Storage:** SQLite, with tags in their own table (`snippet_tags`) and an index on `tag`. A tag filter is an indexed join instead of a scan over every snippet, and data survives process restarts. On Render's free tier the disk is ephemeral, so data resets on each deploy and three sample snippets are seeded. Mounting a volume at `/data` makes it permanent.
- **Image:** `python:3.12-slim` with security updates, dependencies installed before the code is copied (better layer caching), a non-root user (`uid 10001`), a `HEALTHCHECK`, and gunicorn with 2 workers. `.dockerignore` keeps tests and git history out.
- **Versioning:** CI bakes the commit into the image (`APP_VERSION`); on Render, `/health` reports `RENDER_GIT_COMMIT`. That is what lets the pipeline verify which commit is actually live.

## Run locally

```bash
pip install -r requirements-dev.txt
ruff check . && pytest              # lint + tests with coverage
docker build -t snippet-api . && docker run -p 5000:5000 snippet-api
# or without Docker:
cd app && gunicorn 'app:create_app()' --bind 0.0.0.0:5000
```

## History

The first version deployed to AWS EC2 over SSH (`appleboy/ssh-action`) and stored snippets in memory. That server was retired, and the project was rebuilt with persistent storage, tests, a hardened image and the gated pipeline above.
