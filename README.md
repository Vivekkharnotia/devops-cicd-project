# Snippet API: a cloud-native Flask service with CI/CD to AWS EC2

A small REST API for saving code snippets and finding them by tag, packaged with Docker and deployed to **AWS EC2** through GitHub Actions CI/CD.

> **Status:** CI still builds the Docker image on every push. The original EC2 demo server has been retired, so the CD workflow now runs manually (**Actions → CD - Deploy to EC2 → Run workflow**) once its secrets point at a new server.

![CI](https://github.com/Vivekkharnotia/devops-cicd-project/actions/workflows/ci.yml/badge.svg)

---

## Pipeline

```mermaid
flowchart LR
    Dev[git push to main] --> GH[(GitHub)]
    GH --> CI[CI workflow<br/>checkout → Buildx →<br/>docker build snippet-api]
    GH --> CD[CD workflow<br/>appleboy/ssh-action]
    CD -->|SSH with key from<br/>GitHub Secrets| EC2[AWS EC2]
    EC2 --> DS[deploy.sh<br/>pull · rebuild · restart container]
    DS --> Live[Snippet API live<br/>:5000]
```

- **CI** (`.github/workflows/ci.yml`) builds the Docker image on every push, so a broken build is caught straight away.
- **CD** (`.github/workflows/cd.yml`) connects to the EC2 instance over SSH and runs `deploy.sh` there. It runs manually now that the demo server is retired.
- **Credentials** (`EC2_HOST`, `EC2_USER`, `EC2_KEY`) live only in **GitHub Secrets**. Nothing sensitive is in the repo.

![A real CI run: every build step passed](docs/ci-run.png)

## API

| Method | Endpoint | What it does |
|---|---|---|
| `GET` | `/health` | Liveness check, returns `OK - Deployed` |
| `POST` | `/snippet` | Save a snippet `{id, title, code, tags[]}` |
| `GET` | `/snippet/<id>` | Fetch one snippet (404 if missing) |
| `GET` | `/tag/<tag>` | All snippets with that tag (404 if none) |

Tags are indexed in a **hash map** (`tag → [snippet ids]`), so a tag lookup is O(1) to find the bucket and then linear in the number of matches, instead of scanning every snippet.

### Example session

These are real responses from running `app.py`:

```console
$ curl -X POST localhost:5000/snippet -H "Content-Type: application/json" \
    -d '{"id":1,"title":"Binary search","code":"def bs(a,x): ...","tags":["python","dsa"]}'
{"message":"Snippet added"}

$ curl localhost:5000/snippet/1
{"code":"def bs(a,x): ...","id":1,"tags":["python","dsa"],"title":"Binary search"}

$ curl localhost:5000/tag/python
[{"code":"def bs(a,x): ...","id":1,"tags":["python","dsa"],"title":"Binary search"}]

$ curl localhost:5000/tag/rust
{"message":"No snippets"}          # HTTP 404

$ curl localhost:5000/health
OK - Deployed
```

## Run it

**With Docker:**

```bash
docker build -t snippet-api .
docker run -p 5000:5000 snippet-api
```

**Without Docker:**

```bash
pip install -r app/requirements.txt
python app/app.py
```

## Deploy your own copy

1. Launch an EC2 instance with Docker installed, and open port 5000 in its security group.
2. Clone this repo on the instance as `~/devops-cicd-project` and add a `deploy.sh` there that pulls, rebuilds and restarts the container.
3. In the repo's **Settings → Secrets and variables → Actions**, add `EC2_HOST`, `EC2_USER` and `EC2_KEY` (your private key).
4. Run the **CD - Deploy to EC2** workflow from the Actions tab. To deploy on every push again, change its trigger back to `push: branches: ["main"]`.

## Project structure

```text
app/app.py              # Flask API with hash-map tag index
app/requirements.txt
Dockerfile              # python:3.10-slim, exposes 5000
.github/workflows/ci.yml  # build image on push
.github/workflows/cd.yml  # SSH deploy to EC2 on push
```

## Next steps

- Persist snippets in SQLite or DynamoDB (they currently live in memory and reset on restart)
- Add input validation and tests, and run them in CI
- Push images to a registry (ECR or GHCR) and deploy by image tag

---

**Author:** [Vivek Kharnotia](https://vivekkharnotia.github.io)
