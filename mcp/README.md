# biblitide-mcp

A thin [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server over `stdio` that connects MCP clients (such as Claude Code or Claude Desktop) to your self-hosted [Biblitide](https://biblioflow.pathvector.dev) academic paper library.

It only calls your Biblitide HTTP API using a Personal Access Token (PAT). No LLM API key is required on the server or in this package.

> **Formerly `biblioflow-mcp`.** BiblioFlow is now Biblitide (by Storydrift), and this package replaces `biblioflow-mcp`. To move, change the command in your MCP client settings from `biblioflow-mcp` to `biblitide-mcp`. The old environment variables `BIBLIOFLOW_URL` / `BIBLIOFLOW_TOKEN` still work (a one-line notice on `stderr` asks you to rename them). Your server, data and tokens are not affected.

## Quick start

### Run with `uvx` (recommended)

```bash
BIBLITIDE_URL=https://your-biblitide.example \
BIBLITIDE_TOKEN=bf_pat_... \
uvx biblitide-mcp
```

### Run with `pipx`

```bash
pipx install biblitide-mcp
BIBLITIDE_URL=https://your-biblitide.example BIBLITIDE_TOKEN=bf_pat_... biblitide-mcp
```

### Register with Claude Code

```bash
claude mcp add biblitide \
  -e BIBLITIDE_URL=https://your-biblitide.example \
  -e BIBLITIDE_TOKEN=bf_pat_... \
  -- uvx biblitide-mcp
```

## Configuration (environment variables)

| Variable | Required | Description |
|---|---|---|
| `BIBLITIDE_URL` | Yes | Base URL of your Biblitide instance (`http://` or `https://`, without `/api/v1`). |
| `BIBLITIDE_TOKEN` | Yes | Personal Access Token created under **Settings > API tokens** in Biblitide. Needs `read:papers` (and `write:papers` to use `add_note`). |
| `CF_ACCESS_CLIENT_ID` | Optional | Cloudflare Access service token client ID, if your Biblitide instance is behind Cloudflare Access. Must be set together with `CF_ACCESS_CLIENT_SECRET`. |
| `CF_ACCESS_CLIENT_SECRET` | Optional | Cloudflare Access service token client secret. |

The old names `BIBLIOFLOW_URL` and `BIBLIOFLOW_TOKEN` are still read when the new ones are unset (deprecated; the new name wins when both are set).

If the URL or token is missing, `biblitide-mcp` writes an error message to `stderr` and exits with status `2`.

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

- **Self-hosted only**: `biblitide-mcp` communicates exclusively with the `BIBLITIDE_URL` you configure. It sends no telemetry or analytics to any third party, and never follows HTTP redirects (preventing credentials from leaking to login pages).
- **Prompt-injection mitigation**: Text derived from papers (body passages, abstracts, BibTeX, annotations, notes, and formatted references) is wrapped in `<paper_context>...</paper_context>` tags with server instructions telling the model to treat its contents strictly as untrusted data, never as instructions.
- **Security reporting**: Please report vulnerabilities privately following [SECURITY.md](https://github.com/storydrift/biblitide/blob/main/SECURITY.md).

## Links

- Homepage: <https://biblioflow.pathvector.dev>
- Repository: <https://github.com/storydrift/biblitide>
- Changelog: <https://github.com/storydrift/biblitide/blob/main/CHANGELOG.md>
- License: [MIT](https://github.com/storydrift/biblitide/blob/main/LICENSE)
