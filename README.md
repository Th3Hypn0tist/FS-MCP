# FS-MCP 1.2.0

A minimal, dependency-free **local filesystem MCP server** for Linux. Provides six narrowly scoped tools over HTTP JSON-RPC for use by a separate client (such as [Code-Runner](https://github.com/Th3Hypn0tist/Code-Runner)).

FS-MCP is a **standalone project**. It does not import, depend on, or execute Code-Runner.

## Requirements

- Linux
- Python 3 standard library
- A dedicated, restricted workspace directory

## Start

```bash
python3 fs_mcp.py /absolute/path/to/workspace 9999
```

The service binds to **127.0.0.1 only** and serves `http://127.0.0.1:9999/mcp`. The workspace must exist before startup.

Run it under an OS account with access only to the intended workspace. The server's filesystem restrictions are **additional safeguards**, not a substitute for OS permissions.

## Tools

| Tool | Purpose |
| --- | --- |
| `list_files` | List immediate children of a relative directory |
| `read_file` | Read a UTF-8 file; optionally select a 1-based inclusive line range |
| `write_file` | Create or overwrite a UTF-8 file |
| `edit_file` | Replace one uniquely matching literal text fragment |
| `search_files` | Search UTF-8 files for a literal substring |
| `create_directory` | Create a single directory |

Paths are relative to the configured workspace. Use `.` for the workspace root; `..`, protected `.git` components, symlink traversal, and hardlinked files are rejected. The maximum file size for reads/writes is **2 MiB**. Directory listings and searches have additional limits.

## Security scope

- Loopback HTTP only; exact `/mcp` path and restricted Host/Origin checks.
- No shell execution, Git operations, arbitrary deletion, or process control exposed.
- Filesystem access uses descriptor-relative operations with `O_NOFOLLOW`.
- Text-based MCP tool API; only six explicitly defined tools.
- Write operations print basic audit events to stderr.

**Current limitations:** HTTP is not authenticated; do not expose this service over a network or through a reverse proxy without an appropriate security design. Writes are **not atomic**: interruption during `write_file` can leave a partially written or empty file. This implementation has not received a comprehensive security audit. Run against disposable or backed-up workspaces until independently validated.

## Notes

The server is compatible with MCP-style `initialize`, `ping`, `tools/list`, and `tools/call` JSON-RPC requests. It is not a full general-purpose MCP transport implementation (for example, streaming/SSE is not implemented).

There are no third-party dependencies.

## Licensing

No license has been assigned in this repository. Publication makes the code viewable but does not grant an open-source reuse license.
