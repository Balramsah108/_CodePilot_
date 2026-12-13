# CodePilot implementation plan

CodePilot takes a public GitHub URL for a Python repository and a plain-language bug report. It finds the relevant code, proposes a minimal patch, runs pytest in Docker, and revises the patch when test feedback points to a fix. The dashboard shows the diagnosis, diff, and test evidence so the user can approve or reject the patch.

## Architecture

- Use one FastAPI backend with Pydantic request and tool schemas, GitPython for repository operations, and SQLite for task history, progress events, and LangGraph checkpoints.
- Use a single LangGraph agent with LangChain, a centrally configured Gemini client, and structured tool calls. Keep provider-specific configuration in one module.
- Use Python AST extraction, embeddings, and a per-task ChromaDB collection to retrieve functions, classes, and relevant module code. Store paths, symbol names, and line ranges. Use keyword matches to supplement semantic retrieval and bound the context sent to Gemini.
- Use the official Python MCP SDK to expose `list_files`, `read_file`, `search_code`, and `get_git_diff` over a local transport. The agent discovers and invokes these tools through an MCP client. Validate `retrieve_relevant_code`, `apply_patch`, and `run_tests` as local agent tools.
- Use React, Vite, Tailwind CSS, Lucide React, and Axios for a responsive dark dashboard. Stream progress with Server-Sent Events and use the REST API to load task history, results, and review actions.

## Build order

| Phase | Implementation | Verification |
| --- | --- | --- |
| 1. Bootstrap | Create `backend/`, `frontend/`, `evaluation/`, and `sample_repositories/`. Set up dependency files, centralized settings, `.env.example`, and `.gitignore`. Pin compatible versions after verifying they install together. | Load settings and run a backend smoke test. |
| 2. Repository tools | Validate public GitHub HTTPS URLs, clone into task-specific workspaces, and build file listing, search, safe reads, patch application, and diff generation. Skip irrelevant directories, binary files, and oversized files. | Use trusted fixtures to check URL validation, path containment, patch failures, and expected diffs. |
| 3. Code retrieval | Extract AST-based chunks, embed and index Python code in ChromaDB, and return bounded, ranked results with source locations. | Confirm that representative bug reports retrieve the expected code. Cover syntax errors and files without functions or classes. |
| 4. Agent workflow | Add LangGraph nodes for preparation, retrieval, diagnosis, planning, editing, testing, evaluation, and final review. Persist task ID, repository and workspace references, bug report, retrieved context, diagnosis, plan, patch, changed files, logs, test outcomes, attempts, and status. | Drive the graph with deterministic model responses and check its success, failure, and checkpoint paths. |
| 5. Docker and retries | Add a fixed pytest runner and feed relevant failure output back into the revision node. Cap each task at three patch-and-test attempts, including the initial attempt. Report exhausted retries and infrastructure failures clearly. | Exercise passing tests, failing tests, timeouts, cleanup, and the attempt limit with trusted fixtures. |
| 6. MCP | Expose the four read-only repository tools and connect the agent to the MCP server. Reuse the repository tool implementations. | Verify discovery and calls through the MCP client, including rejection of an invalid path. |
| 7. API and persistence | Add task creation, history, details, event streaming, approval, rejection, and patch download. Persist timestamps, duration, attempt count, test results, plan, and the exact diff shown for review. | Check persisted history, event replay after reconnect, and review transitions. Bind approval and download to the stored patch. |
| 8. Dashboard | Build inputs, task history, live stages and logs, retry counters, a results screen with original and updated code, and an evaluation screen. Show the diagnosis, plan, changed files, diff, test output, and duration. | Check loading, empty, error, running, review, and completed states on desktop and mobile widths. |
| 9. Integration | Connect the dashboard to the backend. Enable Approve and Reject after a successful run and Download Patch after approval. Retain diagnostics for failed tasks. | Complete a trusted sample run through the UI, review the diff, then verify download and rejection in separate runs. |
| 10. Evaluation | Prepare 10–20 reproducible Python fixtures covering conditionals, off-by-one errors, return values, validation, exception handling, and data processing. Where practical, compare one-shot Gemini patch generation with CodePilot using the same fixtures and test criteria. | Record observed resolution rate, test pass rate, average attempts, duration, failed tasks, and token usage where available. Display only executed results. |
| 11. Full verification | Run backend tests, the frontend production build, and the Gemini-backed Docker workflow. Exercise retry, failure, cleanup, and history alongside the successful path. | Record what ran and document any checks blocked by missing credentials, Docker, or dependencies. |
| 12. GitHub-ready packaging | Finalize Docker configuration, Compose setup, GitHub Actions CI, a license, and a README with setup, usage, and limitations. | Follow the README from a clean checkout and verify the commands and CI configuration. |

## Repository and execution boundaries

- Keep fixes local. Approval authorizes download of the stored diff. The core workflow has no GitHub write operation.
- Treat repository files, README text, and test logs as untrusted input. Enforce tool permissions in code, validate path containment and patch targets, and limit clone time, repository size, tool output, and model context. Keep evaluation cases focused on ordinary application correctness.
- Run only the predefined pytest command in a non-privileged Docker container with CPU, memory, process, and time limits. Disable networking during tests, use a bounded temporary copy of the checkout, and clean up resources after each run. Keep credentials, sensitive host directories, and the Docker socket outside the test container.
- Use a trusted pytest runner image with the dependencies required by the supported samples. Report an unsupported dependency setup as an execution limitation. Document the isolation limits for public repository code.
