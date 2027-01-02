# Quickstart for new users

A checklist from nothing to your first saved paper and your first backup. Every step links to the part of the [README](../README.md) that explains it in full. If a step fails, see [When something goes wrong](#when-something-goes-wrong) at the end.

## 1. Before you start

- [ ] **Docker with Compose v2** on Linux or macOS: `docker compose version` prints a version. On macOS, Docker Desktop (or OrbStack) must be running. On Linux, your user must be able to run `docker` without `sudo` (be in the `docker` group). Windows and WSL2 are not currently tested host environments, though you can open the web UI from a Windows browser when Biblitide runs on Linux or macOS.
- [ ] **git**, **curl**, and **rsync** (for backups): `git --version`, `curl --version`, `rsync --version`.
- [ ] **Disk**: a few GB for the images, plus your PDFs. Semantic search (optional, asked during install) needs about 2 GB of RAM and 3 GB of disk more.
- [ ] **Port 3000** is free on this machine, or pick another one with `BIBLIOFLOW_PORT` (below).

## 2. Install

- [ ] Run the installer ([Setup](../README.md#setup)):

  ```bash
  curl -sSL https://biblitide.storydrift.dev/install.sh | bash
  # another port or directory:
  # curl -sSL https://biblitide.storydrift.dev/install.sh | BIBLIOFLOW_PORT=3100 BIBLIOFLOW_DIR=~/papers-app bash
  ```

  It clones the latest release to `~/biblioflow`, writes `.env` with generated secrets, asks whether to download the semantic-search model (no is fine; you can turn it on later), builds the images (a few minutes the first time) and waits until every service is healthy. It ends with `BiblioFlow is running: http://localhost:3000`.

- [ ] Create your account ([Create a user](../README.md#create-a-user)). The password must be 12 to 128 characters long, and you type it twice:

  ```bash
  cd ~/biblioflow && docker compose exec biblioflow-api python -m app.cli create-user --email you@example.com --admin
  ```

- [ ] Open http://localhost:3000 and sign in.

**Installed on a server and opening it from your laptop?** By default the app listens on `127.0.0.1` only. In `~/biblioflow/.env` set `BIND_ADDRESS=0.0.0.0` and add the exact address you will type in the browser to `CORS_ALLOWED_ORIGINS` (comma-separated, no trailing slash, for example `http://localhost:3000,http://192.168.1.10:3000`), then run `docker compose up -d`. For access from outside your network, use Tailscale or Cloudflare Tunnel rather than opening the port ([Deployment modes](../README.md#deployment-modes)).

## 3. Save your first paper

Pick whichever is easiest:

- [ ] **Upload a PDF**: Add > "Upload PDFs", drop one or more files. Title, authors and year are looked up from the arXiv ID or DOI in the PDF; the file is stored as `data/library/{Year}/{Identifier}_{SlugTitle}.pdf`.
- [ ] **No PDF yet**: Add > "Add to Wishlist from DOI / arXiv ID / title". Upload the PDF later and it attaches to the same paper.
- [ ] **Coming from Zotero, Mendeley or a `.bib` file**: Add > "Import from a bibliography file" ([Export and import](../README.md#export-and-import)).
- [ ] **From the publisher's page in your browser**: the browser extension ([Browser extension](../README.md#browser-extension)) saves the paper you are reading, with its PDF when your browser can download it.
  1. Install it: the Chrome Web Store and Firefox Add-ons listings are in review. Until they appear, load it from the source: in the install directory run `node extension/build.mjs` (needs Node.js). Then in Chrome open `chrome://extensions`, turn on Developer mode, "Load unpacked" and pick the folder `extension/dist/chrome` (not `extension/`). In Firefox open `about:debugging#/runtime/this-firefox`, "Load Temporary Add-on" and pick `extension/dist/firefox/manifest.json` (it is removed when Firefox restarts).
  2. In Biblitide, Settings > "API tokens": create a token with `read:papers` and `write:papers`. It is shown once; copy it.
  3. In the extension's settings, enter your Biblitide URL (the address you open in the browser, for example `http://localhost:3000`) and the token, then press "Test connection" and allow the browser to contact that server. When it says "Connected and saved", the settings are kept.
  4. On a paper's page (arXiv, a journal article), press the toolbar button.

## 3b. Find your papers again

- [ ] The search box on the library page filters the list by **title, authors, identifier (DOI / arXiv ID) and citekey**, and below the list "Matches in PDF text" shows passages from the **text inside your PDFs**; each page badge opens the PDF at that passage.
- [ ] The same text search is also available from:
  - the **AI** page in the top bar, once you have chosen an AI provider ([AI chat](../README.md#ai-chat-and-figure-explanations)); its answers link to the page they quote;
  - the **MCP server** (`uvx biblitide-mcp`) from Claude Code or another MCP client ([Search, embeddings and MCP](../README.md#search-embeddings-and-mcp));
  - the **API** with a token that has `read:papers`:

    ```bash
    curl -sS -H "Authorization: Bearer bf_pat_..." "http://localhost:3000/api/v1/search?q=bgp+convergence"
    ```

  A new PDF becomes searchable shortly after upload, once the worker has extracted its text (`index_status` is `ready` in `GET /api/v1/papers/{id}`). Scanned PDFs without a text layer have no text to search.

Optional, any time later: AI chat with your papers ([AI chat](../README.md#ai-chat-and-figure-explanations), off until you choose a provider) and the MCP server for Claude Code and other MCP clients (`uvx biblitide-mcp`, see [Search, embeddings and MCP](../README.md#search-embeddings-and-mcp)).

## 4. Know where your data is, and back it up

Everything lives in the install directory (`~/biblioflow` unless you changed it):

| What | Where | In the backup? |
|---|---|---|
| Your PDFs, as plain files | `data/library/` | Yes |
| Papers, notes, annotations, users (database) | Docker volume | Yes (`pg_dump`) |
| Secrets (database and session keys) | `.env` | **No**: copy it to a password manager or another safe place yourself |
| Watch Folder, import input, auto-export files | `data/watch/`, `data/import/`, `data/exports/` | No (input, or regenerated) |

- [ ] Take a backup and check it ([Backup and restore](../README.md#backup-and-restore)):

  ```bash
  cd ~/biblioflow
  BACKUP_DIR=/path/on/another/disk scripts/backup.sh       # default: ./backups
  scripts/restore.sh --check /path/on/another/disk/<timestamp>   # restores into a throwaway database and compares; live data untouched
  ```

- [ ] Keep a copy of `.env` somewhere safe (a password manager, not next to the backup on a shared disk): the backup does not contain it.
- [ ] Schedule it (daily backup, weekly check): [Scheduled backups](../README.md#scheduled-backups).

To update later, read the release's upgrade notes, take a backup and run the installer again ([Updating](../README.md#updating)).

## 5. Where to ask

- **Questions, "how do I…", ideas**: [GitHub Discussions](https://github.com/storydrift/biblitide/discussions) (Q&A category).
- **Something does not work as described**: [open a bug report](https://github.com/storydrift/biblitide/issues/new/choose). Include the version (`cat VERSION` in the install directory), how you reach the app, and logs. Never paste `.env` values, tokens or cookies.
- **Security problems**: privately, as in [SECURITY.md](../SECURITY.md), never in a public issue.

Support is best-effort by one maintainer ([SUPPORT.md](../SUPPORT.md)).

## When something goes wrong

| You see | What to do |
|---|---|
| `Docker is not installed` | Install Docker: https://docs.docker.com/get-docker/ |
| `Cannot reach the Docker daemon` | Docker is installed but not running. Start Docker Desktop (macOS / Windows), or on Linux `sudo systemctl start docker`. Rerun once `docker info` works. |
| `permission denied on the Docker socket` | Linux: `sudo usermod -aG docker $USER`, then log out and in again (or `newgrp docker`). Rerun once `docker info` works without `sudo`. |
| `Port 3000 is already in use` | Rerun with `BIBLIOFLOW_PORT=<free port>`, or change both `FRONTEND_PORT` and the port in `CORS_ALLOWED_ORIGINS` in `.env`. |
| `Another BiblioFlow (compose project 'biblioflow') runs from …` | You already have an instance. Use that one, or give the new one its own names ([A second instance](../README.md#a-second-instance-on-the-same-machine)). |
| `Some services did not become healthy` | `cd ~/biblioflow && docker compose ps` shows which one; `docker compose logs --tail 100 <service>` shows why. Post both in Discussions if it is not clear. |
| The sign-in page says *"No account exists yet"* | No user has been created on this install. Run the `create-user` command shown there (also in step 2) in the install directory, then sign in. |
| `Error: password must be 12-128 characters` | Run `create-user` again with a longer password. |
| `Error: a user with this email already exists` | The account is there: sign in, or ask an admin to reset it. |
| Sign-in works, but saving anything says *"This server does not accept changes from http://…"* | The address in your browser is not in `CORS_ALLOWED_ORIGINS`. Add it exactly as shown, then `docker compose up -d`. |
| Uploading a PDF says *"This paper is already in your library"* or *"This paper is in the trash"* | It was added before (perhaps from the Wishlist or the extension). Use the link next to the message to open it, or restore it from the trash. |
| Uploading a PDF says *"The file is too large"* | The limit is 50 MB by default. Raise `MAX_UPLOAD_MB` in `.env`, then `docker compose up -d`. |
| `data/ is not owned by APP_UID=…; uploads will fail` (Linux) | Run the `sudo chown` command the installer printed. |
| The extension's "Test connection" fails | Check the URL (no trailing path), that the token has both scopes, and that the browser can open that URL. Behind Cloudflare Access, sign in to Access in the same browser first. |
