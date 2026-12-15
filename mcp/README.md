# biblioflow-mcp

A thin [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server over `stdio` that connects MCP clients (such as Claude Code or Claude Desktop) to your self-hosted [BiblioFlow](https://biblioflow.pathvector.dev) academic paper library.

It only calls your BiblioFlow HTTP API using a Personal Access Token (PAT). No LLM API key is required on the server or in this package.

## Quick start

> **Pre-PyPI note:** `biblioflow-mcp` is not published to PyPI yet. Use the `git+` commands below until the PyPI release is live (once published, `uvx biblioflow-mcp` and `pipx install biblioflow-mcp` will work directly).

### Run with `uvx` (recommended)

```bash
BIBLIOFLOW_URL=https://your-biblioflow.example \
BIBLIOFLOW_TOKEN=bf_pat_... \
uvx --from "git+https://github.com/pathvector-studio/biblioflow#subdirectory=mcp" biblioflow-mcp
```

### Run with `pipx`

```bash
pipx install "git+https://github.com/pathvector-studio/biblioflow#subdirectory=mcp"
BIBLIOFLOW_URL=https://your-biblioflow.example BIBLIOFLOW_TOKEN=bf_pat_... biblioflow-mcp
```

### Register with Claude Code

```bash
claude mcp add biblioflow \
  -e BIBLIOFLOW_URL=https://your-biblioflow.example \
  -e BIBLIOFLOW_TOKEN=bf_pat_... \
  -- uvx --from "git+https://github.com/pathvector-studio/biblioflow#subdirectory=mcp" biblioflow-mcp
```

## Configuration (environment variables)

| Variable | Required | Description |
|---|---|---|
| `BIBLIOFLOW_URL` | Yes | Base URL of your BiblioFlow instance (`http://` or `https://`, without `/api/v1`). |
| `BIBLIOFLOW_TOKEN` | Yes | Personal Access Token created under **Settings > API tokens** in BiblioFlow. Needs `read:papers` (and `write:papers` to use `add_note`). |
| `CF_ACCESS_CLIENT_ID` | Optional | Cloudflare Access service token client ID, if your BiblioFlow instance is behind Cloudflare Access. Must be set together with `CF_ACCESS_CLIENT_SECRET`. |
| `CF_ACCESS_CLIENT_SECRET` | Optional | Cloudflare Access service token client secret. |

If `BIBLIOFLOW_URL` or `BIBLIOFLOW_TOKEN` is missing, `biblioflow-mcp` writes an error message to `stderr` and exits with status `2`.

## Available tools

| Tool | Required scope | Description |
|---|---|---|
| `search_library` | `read:papers` | Search the full text of indexed papers (`hybrid`, `keyword`, or `semantic` mode), optionally scoped to a `workspace_id` or `paper_id`. |
| `list_papers` | `read:papers` | List papers (metadata only) filtered by query `q`, `tag`, `status`, or `year`. |
| `get_paper` | `read:papers` | Fetch bibliographic metadata, PDF SHA-256, abstract, BibTeX, and user notes for a paper. |
| `read_pages` | `read:papers` | Read extracted text passages (with page coordinates) for up to 10 pages at a time. |
| `list_annotations` | `read:papers` | List highlights and comments on a paper with page numbers. |
| `format_bibliography` | `read:papers` | Format a reference list in APA, IEEE, Chicago (author-date), Nature, Vancouver, or ACM style (`en-US` or `ja-JP`). |
| `add_note` | `write:papers` | Append Markdown text to a paper's notes (never overwrites existing notes). |

## Privacy & security

- **Self-hosted only**: `biblioflow-mcp` communicates exclusively with the `BIBLIOFLOW_URL` you configure. It sends no telemetry or analytics to any third party, and never follows HTTP redirects (preventing credentials from leaking to login pages).
- **Prompt-injection mitigation**: Text derived from papers (body passages, abstracts, BibTeX, annotations, notes, and formatted references) is wrapped in `<paper_context>...</paper_context>` tags with server instructions telling the model to treat its contents strictly as untrusted data, never as instructions.
- **Security reporting**: Please report vulnerabilities privately following [SECURITY.md](https://github.com/pathvector-studio/biblioflow/blob/main/SECURITY.md).

## Links

- Homepage: <https://biblioflow.pathvector.dev>
- Repository: <https://github.com/pathvector-studio/biblioflow>
- Changelog: <https://github.com/pathvector-studio/biblioflow/blob/main/CHANGELOG.md>
- License: [MIT](https://github.com/pathvector-studio/biblioflow/blob/main/LICENSE)
