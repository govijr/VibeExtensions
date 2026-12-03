# Vibe Extensions

The catalog for Vibe's Extensions panel. `index.json` is what the **Browse** tab of the Extensions panel lists. gx reads it from GitHub, so a merged pull request shows up for everyone without a release. A copy is built into gx for when GitHub can't be reached.

## GitHub

Uses your signed-in GitHub CLI account (`gh auth login`). Browse issues and pull requests across accessible repositories, search and filter each tab independently, and select a row to open its Summary and Changes views. Read checks, commits, reviews, comments, and file diffs without leaving the extension. **Open in GitHub** opens the item in your system browser.

Use **＋ New** to create an issue or a pull request against branches already pushed to GitHub (including draft PRs and fork branches). Detail views support comments, title/description editing, close/reopen, reviewer requests, and approval or request-changes reviews. **Merge** offers the repository’s allowed merge methods and asks for confirmation. Reviews and merges are bound to the displayed head commit; new commits require a refresh. GitHub enforces account permissions and branch protections. Successful writes invalidate cached lists and details. Tests mock all GitHub writes.

Each tab uses a single GraphQL search across the accessible repositories instead of issuing REST searches for each repository group. The panel keeps results and details in memory for two minutes, reuses repository discovery for ten minutes, and warms the other tab in the background. Returning to a tab shows saved results immediately while older results update. **Refresh** fetches new results and rediscovers repositories. Closing the panel clears these caches.

Run its regression checks with `python3 -m unittest discover -s extensions/github -p 'test_*.py'`.

## Adding an extension

Add an object to `extensions`:

```json
{
  "id": "my-tool",
  "name": "My Tool",
  "description": "One sentence on what it lets the agent do.",
  "author": "you",
  "needs": ["npx"],
  "homepage": "https://github.com/you/my-tool",
  "server": { "command": "npx", "args": ["-y", "my-tool-mcp"] }
}
```

| Field | Meaning |
| --- | --- |
| `id` | Letters, digits, `-` and `_`. It becomes the server's name in `~/.gx/mcp.json` and its folder name |
| `name`, `description` | Shown in the list |
| `author`, `homepage` | Optional. `homepage` shows as a "source" link |
| `needs` | Programs that must be on `PATH` (`npx`, `uvx`, `python3`…). Install stays off until they are |
| `server` | The `mcpServers` entry, in the same format as Claude Desktop, Cursor and Claude Code use (`command`/`args`/`env`, or `url`/`headers` for a remote server). `{dir}` stands for `~/.gx/extensions/<id>` |
| `files` | Optional. Paths in this repository to copy into `{dir}`, for extensions whose code lives here, under `extensions/<id>/` |
| `panel` | Optional. A page gx shows in a dock: `{"command": …, "args": ["{dir}/server.py", "--panel", "{port}"]}`. gx runs it when you press Open and shows what it serves on `127.0.0.1:{port}` (the port is also in `GX_PANEL_PORT`). Style the page with gx's `--gx-*` CSS variables (`--gx-bg`, `--gx-text`, `--gx-accent`, `--gx-font-size`, …; see gx's docs/extensions.md) so it matches the app's theme |
| `reviewed` | Set by maintainers only, after reading the code |

Leave secrets as empty strings in `env` or `headers` (`"API_KEY": ""`). gx tells the user to fill them in after installing.

Before opening the pull request, check that `index.json` is valid JSON (`python3 -m json.tool index.json`) and, for an extension with code here, that it answers `tools/list` over stdin:

```bash
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' | python3 extensions/<id>/server.py
```

Extensions run on people's Macs with their permissions. Keep the code readable, and don't download or run anything that isn't in the pull request.
