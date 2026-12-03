# books-mcp

MCP server for searching my ITU textbooks (PDF/EPUB). Runs on `mb-server` in Docker, reachable only over Tailscale.

Retrieval is SQLite FTS5 (BM25, English stemming) over page-sized, overlapping chunks, plus a `read_pages`
tool for whole pages. There is no embedding model: the calling LLM does the understanding by searching with
the book's own terms and several phrasings. That keeps the server light (no vector DB, no model in RAM, no API key).

## Tools

| Tool | What it does |
| --- | --- |
| `search_books(query, book?, semester?, limit?)` | BM25 search; hits carry title, pdf/printed page and the excerpt with matches in **bold** |
| `read_pages(book, start_page, end_page?)` | Full text of up to 10 pages |
| `list_books(semester?, search?)` | Titles, `book_id`s, page counts; flags scanned PDFs without text |
| `index_status()` | Index size and the last reindex result |
| `reindex()` | Index new/changed books on the server in the background |

Plain queries are OR-ed words; FTS5 syntax works too: `"binary search tree"`, `hash*`, `NEAR(induction strong, 10)`.

## Layout

```
data/books/   the books, synced from the Mac (not in git); first folder level = semester
data/index/   books.db (built on the server)
```

Byte-identical copies are indexed once. Books with little extractable text (scans) are listed as such;
they need OCR before they are searchable.

## Deploy

From the Mac, with the code committed and pushed:

```bash
./scripts/deploy.sh             # push code to the server, sync books, rebuild, update the index
./scripts/deploy.sh --no-books  # skip the book sync
```

`BOOKS_SRC` (default `~/Developer/itu/Bøger`) and `DEPLOY_HOST` (default `mb-server@mb-server`) can be overridden.

GitHub is the main remote. The server has no GitHub access: the Mac pushes to a second remote, `server`, a
plain repo at `~/books-mcp` on mb-server that checks out on push (`receive.denyCurrentBranch updateInstead`).

First-time setup:

```bash
# on mb-server
git init -b main ~/books-mcp && git -C ~/books-mcp config receive.denyCurrentBranch updateInstead
cd ~/books-mcp && echo "TAILSCALE_IP=$(tailscale ip -4)" > .env && mkdir -p data/books data/index

# in the local clone
git remote add server mb-server@mb-server:books-mcp
git config core.sshCommand "tailscale ssh" && git config ssh.variant simple
```

## Client

```json
{ "mcpServers": { "books": { "type": "http", "url": "http://<tailscale-ip>:8766/mcp" } } }
```

or `claude mcp add --scope user --transport http books http://<tailscale-ip>:8766/mcp`.

## Local use

```bash
uv venv --python 3.12 && uv pip install -e ".[dev]"
books-mcp --books ~/Developer/itu/Bøger --db data/index/books.db index
books-mcp --db data/index/books.db search "dynamic programming knapsack"
books-mcp --db data/index/books.db read "epp" 220 222
```
