# Mlogent MCP Server (Third-Party Distribution Guide)

Mlogent is a Model Context Protocol (MCP) toolchain for **Mindustry (v160+) logic engineering (`mlog` and Mindcode)**. Through standard MCP tools, agents and developers can query the curated Mindustry knowledge base and structured entity tables, run static diagnostics, generate or compile logic programs, verify behavior in deterministic headless simulation, and interact with authorized Mindustry world sessions.

- **Source Repository**: `https://github.com/IliaryLS/Mlogent`
- **Remote Streamable HTTP Endpoint**: `https://mcp.iliary.life/mcp`
- **Authentication**: OAuth 2.1 Authorization Code + PKCE (`S256`), RFC 7591 Dynamic Client Registration, Refresh Token Rotation, and RFC 7009 Token Revocation (`/revoke`)
- **Default Public Access Profile**: `reader` (knowledge retrieval plus limited static analysis of user-provided Mlog; code generation, full analysis, compilation, simulation, and world mutation remain disabled by default)

---

## Core Capabilities & Consolidated Tool Surface (8 Tools)

To minimize tool-selection ambiguity and keep authorization boundaries explicit, Mlogent consolidates its MCP surface into **8 cohesive tools** (while retaining server-side backward-compatible routing aliases in `tools/call` for legacy v1 tool names):

| Tool Name | Primary Routing Argument (`kind` / `action` / `target`) | Purpose | Minimum ACL Profile |
| :--- | :--- | :--- | :--- |
| **`mlog_kb`** | `kind`: `search` \| `read` \| `data` \| `source` \| `context` \| `artifact` *(`code` requires `repo_code`)* | Search Mindustry v160 guides, exact `00-data/*.json` entity tables (blocks, units, turrets, status, rules, formulas), source anchors, and evidence lines | `reader` (public default) |
| **`mlog_analyze`** | `mode`: `check` \| `ir` \| `values` \| `doctor` *(full requires developer)* | Static analysis of user-provided `.mlog` or `.msch` processors: lint/rule diagnostics, control-flow IR, value propagation, and environment diagnostics | `reader` (limited modes) |
| **`mlog_code`** | `action`: `generate` \| `modify` \| `compile` | Generate `mlog` from templates/specs, apply structured patches to existing code, or compile Mindcode (`.mnd`) to `mlog` | `developer` |
| **`mlog_sim`** | `mode`: `simulate` \| `validate` | Execute deterministic headless Mindustry v160 simulations with processor state inspection, instruction traces, and scenario assertions | `developer` |
| **`mlog_schem`** | `action`: `decode` \| `encode` \| `inspect` | Decode `.msch` schematics (Base64 or workspace path) into blocks, links, and code, or encode validated layouts back to `.msch` | `developer` |
| **`mlog_sig_submit`** | `signature`, `evidence`, `version`, `notes` | Submit observed instruction or runtime behavior signatures for maintainer review | `contributor` |
| **`mlog_world_read`** | `target`: `status` \| `processors` \| `blocks` \| `units` \| `maps` | Read-only inspection of a connected Mindustry world session (bridge status, processor logic/variables, blocks, units, and maps) | `world_reader` |
| **`mlog_world_write`** | `action`: `patch_logic` \| `deploy_schem` \| `exec_cmd` \| `rollback` | Authorized world mutation: patch processor code (with automatic revision snapshots), deploy schematics, or run allowlisted commands | `world_admin` |

> **Fail-Closed Permission Boundary**: Public OAuth logins map to the `reader` profile with `repo_code=false` by default. Under `reader`, `tools/list` advertises `mlog_kb` and `mlog_analyze`; the latter exposes only `check`, `ir`, `values`, and `doctor`. Repository source access, full analysis, generation, compilation, simulation, and world operations require stronger grants. Direct calls outside the reader grant are rejected before handler execution.

---

## Typical Agent Workflow

1. **Verify Specs & Game Data (`mlog_kb`)**: Query instruction semantics (`kind="search"`) or exact block/turret/status stats (`kind="data"`) to obtain an `evidence_ref`, then inspect exact source lines via `kind="read"`.
2. **Generate, Compile & Lint (`mlog_code` + `mlog_analyze`)**: Produce or compile Mindcode/`mlog` and validate instruction budgets, jump targets, and static types before execution.
3. **Headless Simulation (`mlog_sim`)**: Run the program against virtual blocks and links for a bounded tick count to verify variable outputs and side effects.
4. **Package or Deploy (`mlog_schem` + `mlog_world_*`)**: Encode verified logic into a `.msch` schematic or apply an audited, rollback-capable update to an authorized world session.

---

## Remote Client Connection (Streamable HTTP + OAuth 2.1)

### 1. Endpoint & Metadata Discovery

MCP clients supporting `Streamable HTTP` and standard MCP OAuth discovery can connect using the remote endpoint URL alone:

- **MCP Endpoint**: `https://mcp.iliary.life/mcp`
- **Protected Resource Metadata**: `https://mcp.iliary.life/.well-known/oauth-protected-resource`
- **Authorization Server Metadata**: `https://mcp.iliary.life/.well-known/oauth-authorization-server`

### 2. Credential-Free Client Configuration Example

```json
{
  "mcpServers": {
    "mlogent": {
      "type": "streamable-http",
      "url": "https://mcp.iliary.life/mcp"
    }
  }
}
```

### 3. OAuth 2.1 + PKCE & Token Lifecycle

- **Authorization Flow**: Clients register dynamically (RFC 7591) or use a registered `client_id` and initiate Authorization Code + PKCE (`S256`). After user consent on Mlogent's OAuth consent endpoint, the client exchanges the code for an opaque `access_token` and rotating `refresh_token`.
- **Identity Isolation**: A ModelScope platform session or token does **not** substitute for Mlogent user authentication; authorization is enforced strictly from the Mlogent OAuth grant's bound server profile.
- **Rotation & Revocation**: Refresh tokens rotate on use (replaying a rotated token revokes the entire grant family). Clients may call RFC 7009 `/revoke` to immediately invalidate an active grant family, and maintainers can disable dynamic clients via server-side administrative controls.

---

## Local Stdio Mode (Local Development Only)

When developing locally from a repository clone, launch `tools/mlog_mcp.py` over stdio (local stdio does not enforce the remote HTTP OAuth or hosted ACL boundary):

```json
{
  "mcpServers": {
    "mlogent-local": {
      "command": "python",
      "args": ["tools/mlog_mcp.py"]
    }
  }
}
```

---

## License & Distribution Status

- **License**: MIT License (`LICENSE` in repository root).
- **Distribution Status**: Candidate third-party listing bundle for ModelScope MCP Square (tracked in `IliaryLS/Mlogent` Issues #12, #15, #16, #17, and #27). Public listing submission remains gated on maintainer review and end-to-end platform verification.
