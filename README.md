# CodePilot

CodePilot investigates Python and JavaScript bugs in public GitHub repositories. A LangGraph agent retrieves source, calls scoped repository tools through MCP, proposes a patch with Gemini, and runs pytest or the Node.js test runner in Docker. The dashboard streams progress and keeps task history in SQLite.

## Run privately in GitHub Codespaces

[Start a CodePilot codespace](https://codespaces.new/Balramsah108/_CodePilot_/tree/cloud-codespaces) or [resume an existing one](https://github.com/codespaces).

1. Use a personal GitHub account. To stay within the [included quota](https://docs.github.com/en/billing/concepts/product-billing/github-codespaces), keep paid usage blocked with a zero-dollar spending limit or leave the account without a payment method. Select the **2-core** machine.
2. Set `CODEPILOT_GEMINI_API_KEY` as a personal Codespaces secret restricted to this repository. Use a free-tier Gemini project with billing disabled. Never commit a key. Setup builds the dashboard and both Docker test runners automatically.
3. Open **Ports → CodePilot (8000) → Open in Browser** once setup finishes. Keep the port **Private**. GitHub sign-in protects this single-user app. Use trusted public repositories only. This build supports patch downloads and disables automatic GitHub pushes.
4. Stop the codespace from [your Codespaces list](https://github.com/codespaces) when finished. Resume the same workspace to keep history. Stopped workspaces still count against storage, and deleting the workspace erases its history. Download any patches you need first.

If startup fails, check the creation log and `.codepilot/server.log`. To retry setup and start the service, run `bash .devcontainer/setup.sh && bash .devcontainer/start.sh` in the codespace. After changing a secret, stop and resume the codespace.

## Run locally

Install Git, uv, Node.js 24, and Docker with its Linux engine running. `uv sync` can provision Python 3.12. Add a Gemini API key to a local `.env` by copying `.env.example`.

```powershell
Copy-Item .env.example .env
# Edit .env and set GEMINI_API_KEY.
uv sync --locked
docker build -t codepilot-pytest:local -f backend/Dockerfile.pytest backend
docker pull node:24-bookworm-slim
uv run --locked uvicorn backend.app.main:app --host 127.0.0.1 --port 8000
```

In a second terminal, run the dashboard from the same checkout.

```powershell
cd frontend
npm ci
npm run dev
```

Open `http://localhost:5173`. Enter a public GitHub repository URL and describe the bug, including the expected behavior. The agent makes up to three patch attempts by default. Once tests pass, inspect the diagnosis, diff, and test output. Select **Approve** to enable patch download or **Reject** to close the proposal. The patch is applied only in the isolated checkout during the run.

For a focused review, paste a GitHub file link from the current default branch into **Bug description** and name the function. CodePilot reads the linked file directly. A repository-wide review searches indexed source. **No finding** means the reviewed code yielded no confirmed defect. **Needs details** means the agent needs input to continue.

To publish passing fixes, set `CODEPILOT_GITHUB_TOKEN` in the backend’s local `.env` and restart the backend. Use a fine-grained GitHub personal access token limited to the destination repository with **Contents: Read and write**. In **New task**, enable **Push the fix to a new GitHub branch if tests pass**. A successful run shows **Pushed** and links to its `codepilot/fix-…` branch. Open a pull request from that branch to merge the fix. If the push fails, the patch stays available for manual review.

When a repository has no runnable tests, CodePilot can generate an isolated regression test. It checks that the same assertion fails on the original checkout and passes with the patch. Results include the test and the original output. **Unverified** means the agent could not demonstrate the fix. Approval requires passing tests.

For trusted examples, `sample_repositories/` contains two standalone intentionally buggy Python projects. To use one through the GitHub URL field, publish its contents to a public GitHub repository you control. The benchmark below uses local fixtures and requires no repository publication.

### Run the dashboard in Docker

Compose builds the pytest image and serves the frontend. The FastAPI process runs on the host because it creates sibling test containers and prepares their bind mounts. For this setup, bind the backend to an address the local Docker engine can reach.

```powershell
docker compose --profile tools build pytest-runner
uv run --locked uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
```

In the second terminal run `docker compose up --build dashboard` and open `http://localhost:5173`. Stop it with `docker compose down`.

## Tests and evaluation

```powershell
uv run --locked pytest
uv run --locked python -m evaluation.run --mode scripted
uv run --locked python -m evaluation.run --mode compare
```

The scripted run supplies known edits and local embeddings while exercising the real graph, Git operations, ChromaDB, MCP calls, Docker, and pytest. Its measurements describe workflow verification. The live comparison uses Gemini for a single patch attempt and for the full RAG-and-retry workflow across the same 12 fixtures and regression checks. Final test pass rate is the fraction of fixtures whose final test run passes. In this corpus, passing the regression checks defines resolution. Token totals cover chat responses that return usage metadata. The evaluation command writes measured results to `evaluation/results.json`, which the dashboard reads.

## Scope and limits

- Use this as a single-user local application with trusted repositories. Repository snippets and relevant test logs are sent to Gemini. Docker test runs use network isolation, a non-root user, a read-only repository copy, and resource limits. Docker is one layer of isolation for third-party code.
- CodePilot edits existing UTF-8 Python and JavaScript application files (`.py`, `.js`, `.cjs`, `.mjs`). It skips repository tests. Repositories with symlinks, submodules, or more than 5,000 tracked files are unsupported. The checkout is limited to 50 MB and the retrieval index to 400 chunks per task.
- For repository-wide reviews, CodePilot retries temporary Gemini embedding limits and falls back to local keyword search if the embedding quota is exhausted. Chat calls still require Gemini.
- Python verification uses Python 3.12 and pytest. JavaScript verification checks edited modules with `node --check` and runs `node --test`. The JavaScript runner supports native Node tests. Configure trusted images with preinstalled dependencies through `CODEPILOT_TEST_IMAGE` or `CODEPILOT_NODE_TEST_IMAGE`. Runtime networking and automatic pytest plugin loading are disabled.
- SQLite stores history and graph checkpoints under `.codepilot/`. After a service restart, interrupted jobs stay visible as failed and can be submitted again. Completed results and approved patch downloads remain available.
- The GitHub Actions workflow runs the API tests, verifies two scripted fixtures in Docker, and builds the frontend. The live benchmark requires `GEMINI_API_KEY` and is run separately.

The project uses the [MIT license](LICENSE).
