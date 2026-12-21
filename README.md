# FS-MCP 1.6.0

Standalone, restricted local filesystem MCP server for Linux. Python 3 standard library only. No dependency on a particular MCP client or control panel.

## Start

Create an existing workspace and copy [config.example.json](config.example.json) to a configuration file outside both the workspace and source checkout.

```bash
python3 fs_mcp.py /absolute/workspace /absolute/config/fs-ro.json 9999
```

Endpoint: `http://127.0.0.1:9999/mcp`. The final positional port (1024–65535) overrides any configuration port. Each process has its own workspace, configuration and port.

## Configuration

The supplied example is read-only. Tools not explicitly enabled are disabled when loading a configuration. Enable individual write tools only where needed.

| Section | Purpose |
|---|---|
| instance | Instance label |
| tools | Boolean allowlist of tools |
| paths.include | Relative file glob allowlist; default ** |
| paths.exclude | Relative glob exclusions, including directory ancestors |
| limits | Positive integer resource limits |
| logging | Boolean requests, operations and errors switches |

Glob patterns support recursive ** segments. Directory traversal and listing are not restricted by include patterns in the same way as file access; use exclusions to hide directories.

Default limits: file_bytes 2097152, directory_entries 2000, search_files 5000, search_results 200, request_bytes 16777216, timeout_seconds 10 (socket timeout, not an overall operation deadline).

## Tools

| Tool | Arguments | Purpose |
|---|---|---|
| list_files | path, offset, limit (optional) | Paginated immediate directory listing |
| read_file | path; optional line_start, line_end | UTF-8 read, inclusive 1-based lines |
| search_files | query; optional path, pattern | Recursive literal search |
| write_file | path, content | Create or overwrite |
| edit_file | path, old_text, new_text | Replace exactly one literal occurrence |
| create_file | path, content | Create without overwriting |
| replace_file | path, content, expected_sha256 | Conditional replacement using original UTF-8 content hash |
| create_directory | path | Create one directory |

Writes use temporary files and atomic publication. Conditional replacement detects conflicts but does not provide a general lock against external writers. Inspect state after UNCERTAIN_WRITE rather than blindly retrying.

## Control panel

Compatible with [MCP-ControlPanel](https://github.com/Th3Hypn0tist/MCP-ControlPanel) through mcp.json (source ID FS). Install once and create independent instances with workspace, config and port parameters. For read-only backups, combine the read-only configuration with an OS read-only mount.

## Security and protocol

- Loopback-only HTTP JSON-RPC at /mcp, restricted Host and Origin checks.
- Relative paths; use . for root. Protected .git components, symlink traversal and hardlinked files are rejected.
- Descriptor-relative filesystem access with O_NOFOLLOW.
- No shell execution, Git operations, arbitrary deletion or process control.
- initialize, ping, tools/list and tools/call; JSON responses, no SSE.
- No HTTP authentication. Do not expose directly over a network.
- Run under a restricted OS account. Application restrictions are not an OS sandbox; no comprehensive independent security audit is claimed.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

MIT license; see [LICENSE](LICENSE).
