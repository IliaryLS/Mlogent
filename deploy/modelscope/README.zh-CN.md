# Mlogent MCP 服务（第三方分发说明）

Mlogent 是面向 **Mindustry（v160+）逻辑开发（`mlog` / Mindcode）与自动化工程** 的 Model Context Protocol（MCP）工具服务。通过标准 MCP 接口，Agent 与开发者可以直接检索权威游戏与逻辑知识库、执行静态语法与数值流诊断、生成或编译逻辑代码、在无头仿真环境中验证行为，并在明确授权的前提下与 Mindustry 世界会话交互。

- **源码仓库**：`https://github.com/IliaryLS/Mlogent`
- **远程 Streamable HTTP 端点**：`https://mcp.iliary.life/mcp`
- **认证协议**：OAuth 2.1 Authorization Code + PKCE（`S256`）、RFC 7591 动态客户端注册、Refresh Token 轮换与 RFC 7009 令牌撤销（`/revoke`）
- **默认第三方权限档**：`reader`（开放知识检索和受限的用户代码静态分析；代码生成、完整分析、编译、模拟和世界写入默认关闭）

---

## 核心能力与工具目录（8 个聚合工具）

为降低模型调用决策成本并保持清晰的权限边界，Mlogent 将能力收敛为 **8 个核心 MCP 工具**（同时在 `tools/call` 服务端保留旧版细分工具名的向后兼容路由）：

| 工具名称 | 主要参数 / 子动作 (`kind` / `action` / `target`) | 功能说明 | 默认最低权限档 |
| :--- | :--- | :--- | :--- |
| **`mlog_kb`** | `kind`: `search` \| `read` \| `data` \| `source` \| `context` \| `artifact` *(含 `code` 需额外授权)* | 检索 Mindustry v160 专题文档、方块/单位/炮塔/状态/规则结构化数据表、源码锚点与证据片段 | `reader`（公共默认） |
| **`mlog_analyze`** | `mode`: `check` \| `ir` \| `values` \| `doctor`（`full` 需 `developer`） | 对用户提供的 `.mlog` 或 `.msch` 执行静态规则检查、控制流 IR、值传播和环境诊断 | `reader`（受限子动作） |
| **`mlog_code`** | `action`: `generate` \| `modify` \| `compile` | 基于模板/规范生成 `mlog`、对现有代码做结构化补丁，或将 Mindcode（`.mnd`）编译为 `mlog` | `developer` |
| **`mlog_sim`** | `mode`: `simulate` \| `validate` | 运行确定性无头 Mindustry v160 仿真，输出处理器状态、指令轨迹与场景断言结果 | `developer` |
| **`mlog_schem`** | `action`: `decode` \| `encode` \| `inspect` | 解析 `.msch` 蓝图（Base64/文件）中的方块、连线与逻辑代码，或将布局编码为已校验蓝图 | `developer` |
| **`mlog_sig_submit`** | `signature`, `evidence`, `version`, `notes` | 提交新发现的指令行为或运行时特征签名以供审阅 | `contributor` |
| **`mlog_world_read`** | `target`: `status` \| `processors` \| `blocks` \| `units` \| `maps` | 只读查询已连接 Mindustry 世界会话的连接状态、处理器代码/变量、建筑与单位信息 | `world_reader` |
| **`mlog_world_write`** | `action`: `patch_logic` \| `deploy_schem` \| `exec_cmd` \| `rollback` | 在显式授权下修改世界处理器逻辑（自动保存快照修订）、放置蓝图或执行白名单指令 | `world_admin` |

> **权限与可见性说明（Fail-Closed）**：公共第三方 OAuth 登录默认映射至 `reader` 权限档（且 `repo_code=false`）。在此权限档下，`tools/list` 暴露 `mlog_kb` 和 `mlog_analyze`；分析工具只开放 `check`、`ir`、`values`、`doctor` 子动作。仓库源码、完整分析、生成、编译、模拟和世界操作需要更高权限，未授权调用会在服务端拒绝。如需更高权限，需由服务维护者显式配置对应账户 profile。

---

## 典型工作流

1. **规范与数值核验（`mlog_kb`）**：先用 `kind="search"` 或 `kind="data"` 查询指令语义、方块/炮塔精确属性及版本限制，获取可溯源的 `evidence_ref`，再通过 `kind="read"` 按行读取原文证据。
2. **编写、编译与静态检查（`mlog_code` + `mlog_analyze`）**：使用 `mlog_code` 生成或编译 Mindcode / `mlog`，并通过 `mlog_analyze` 检查指令上限、死循环风险与类型/常量错误。
3. **无头仿真验证（`mlog_sim`）**：在连接真实游戏世界前，使用 `mlog_sim` 挂载虚拟方块与连线运行指定 tick，验证输出变量与副作用断言。
4. **蓝图打包与世界部署（`mlog_schem` + `mlog_world_*`）**：将验证通过的代码打包为 `.msch`，或在获得世界写入授权后通过 `mlog_world_write` 写入并保留可回滚修订。

---

## 远程客户端接入（Streamable HTTP + OAuth 2.1）

### 1. 端点与元数据发现

支持 MCP `Streamable HTTP` 与标准 MCP OAuth 发现机制的客户端（如 Claude Code、Cursor、兼容 MCP SDK v2 的客户端）只需配置远程 URL，客户端会自动通过以下端点完成发现与授权：

- **MCP Endpoint**：`https://mcp.iliary.life/mcp`
- **Protected Resource Metadata**：`https://mcp.iliary.life/.well-known/oauth-protected-resource`
- **Authorization Server Metadata**：`https://mcp.iliary.life/.well-known/oauth-authorization-server`

### 2. 客户端配置示例（不含任何凭据）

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

### 3. OAuth 2.1 + PKCE 授权与令牌生命周期

- **授权流程**：客户端通过动态客户端注册（或预配置 `client_id`）发起带 `code_challenge_method=S256` 的授权请求；用户在 Mlogent 同意页完成身份验证（支持 GitHub / Google / 账号授权）后，客户端换取 `access_token` 与 `refresh_token`。
- **身份边界**：ModelScope 平台登录态或平台 Token **不等同于** Mlogent 用户身份；所有 MCP 请求均依据 Mlogent 签发的 OAuth Token 所绑定的服务端 profile 执行 ACL 校验。
- **刷新与撤销**：`refresh_token` 采用单次轮换机制（重放已轮换令牌会触发整条令牌族吊销）；客户端或用户可调用 RFC 7009 `/revoke` 端点立即吊销当前令牌族，维护者亦可通过本地管理命令停用特定动态客户端。

---

## 本地 Stdio 模式（仅限本地源码开发）

若从 GitHub 克隆仓库在本地运行，可使用 stdio 传输启动（此模式不经过远程 OAuth 网关与 hosted ACL 边界，仅用于本地开发与自测）：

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

## 许可证与分发状态

- **开源协议**：MIT License（见仓库根目录 `LICENSE`）
- **当前分发状态**：本目录文件为 ModelScope MCP 广场第三方分发候选资料（跟踪于 `IliaryLS/Mlogent` Issue #12 / #15 / #16 / #17 / #27）；最终公开上架前须在维护者授权下完成平台字段与端到端兼容核验。
