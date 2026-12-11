# 把 MCP 跑在服务器上

`tools/mlog_mcp.py` 说的是 stdin/stdout 上的 JSON-RPC —— 适合客户端和工具在同一台机器。
服务器上要的是另一种东西：一个常驻进程、很多客户端、一个别人能轮询的健康检查。
所以 `tools/mlog_mcp_http.py` 只加了**传输层**，没有第二份工具表：它 import `mlog_mcp.handle`，
同一个方法表回答两种传输。

## 传输形状

```
POST /mcp     JSON-RPC 请求或批次 → 200 带回包；通知（无 id）→ 202 空包
GET  /health  200 {"ok":true,"name","version","tools":16,"repo","uptime_s","pid"}
GET  /mcp     405 Allow: POST（这一版不提供服务端推送）
```

会话：`initialize` 的响应带 `Mcp-Session-Id`，之后的请求可以带回来，也可以不带
（这一版不做强制 —— 工具都是无状态的请求/响应）。

## 安全：先读这一段

**没有鉴权的 mlog 执行器就是一个远程代码执行入口。** `mlog_sim` 会执行调用方发来的程序，
`world_js` 会在游戏服务端里求值 JavaScript。所以：

- 默认只绑 `127.0.0.1`；
- 绑定非回环地址而没有 `--token` 时，进程**拒绝启动**（`--insecure` 才能绕过，别绕）；
- 容器里绑定 `0.0.0.0` 是必须的，所以 Dockerfile 自己加了 `--insecure`，但强制要求
  `MLOG_MCP_TOKEN`，没有就退出码 2。

```bash
TOKEN=$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')
python tools/mlog_mcp_http.py --port 8765 --token "$TOKEN"
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/health
```

## 三种部署方式

| 方式 | 文件 | 什么时候用 |
|---|---|---|
| systemd | `deploy/mlogent-mcp.service` | 一台常驻 Linux 机器，仓库在 `/opt/mlogent` |
| Docker | `deploy/Dockerfile` | 想连 JVM 一起隔离，或者多台同构部署 |
| 直接跑 | `python tools/mlog_mcp_http.py` | 局域网调试、ngrok 之类的临时隧道 |

三种都配 `deploy/README.md` 里的 Caddy / nginx 反代（TLS 由反代做，
长调用要把 `proxy_read_timeout` 放大、`proxy_buffering` 关掉）。

## 运行环境

镜像里**没有 JVM**，所以 `mlog_sim` / `mlog_validate` 的仿真段 / `mlog_diff` /
`mindcode_compile` 会回 `unsupported_environment`。要这些工具，挂一个运行时进去：

```bash
-e MLOG_JAR=/opt/mlogent/runtime/server-release.jar \
-e MLOG_JAVA=/opt/mlogent/runtime/jdk-21/bin/java \
-e MINDCODE_JAR=/opt/mlogent/runtime/mindcode-3.19.3.jar \
-e MINDCODE_JAVA=/opt/mlogent/runtime/jdk-25/bin/java
```

`mlogsim` 要 Java 21+，Mindcode 3.19.3 要 Java 22+（class 66）。
`mlog_extract` 的带标签 mlog 输出也可离线使用；选 `format: "mindcode"` 时需要 Mindcode 运行时。

找不到运行时时服务照常起、静态工具照常可用 —— 这是有意的降级，不是故障。

## 客户端接法

公开服务使用 `https://mcp.iliary.life/mcp`，OAuth issuer 为 `https://mcp.iliary.life`。
客户端填写正式接入地址，账号、令牌与权限配置沿用现有服务。
游戏内 `/mcp` 打开客户端原生链接确认，确认后前往介绍网站；服务端控制台 `mcpguide` 打印公开接入说明，不输出任何账号密码或实际令牌。

```json
{
  "mcpServers": {
    "mlog": {
      "type": "http",
      "url": "https://mcp.example.com/mcp",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

只支持 stdio 的客户端如果就在本机，直接用 stdio 版（`python tools/mlog_mcp.py`）更省事：
没端口、没令牌、没反代。

## 多用户权限档

默认的 `mlog_mcp_http.py` 使用单个 Bearer 令牌。需要给不同用户分配权限和限流时，
可以改用 `mlog_mcp_http_profiles.py`，监听参数、静态令牌和 `/mcp` 协议保持相同：

```bash
python tools/mlog_mcp_http_profiles.py --bind 127.0.0.1 --port 8765 --token "$MLOG_MCP_TOKEN"
```

它会合并 `mlog_mcp` 与可用的 `world_mcp` 工具，再按 `MLOG_USERS_FILE` 指向的 JSON 配置
过滤工具并限流。未设置该变量时读取 `/etc/mlogent/users.json`。配置包含 `profiles`、`users`
和可选的 `static_profile`；用户项用 `password_sha256` 保存授权口令的 SHA-256 摘要：

```json
{
  "static_profile": "runner",
  "profiles": {
    "reader": {"label": "只读", "rpm": 30, "repo_code": false, "tools": ["mlog_doctor", "mlog_check"]},
    "runner": {"label": "全权", "rpm": 120, "repo_code": true, "tools": ["*"]}
  },
  "users": [
    {"name": "guest", "profile": "reader", "password_sha256": "<sha256>"}
  ]
}
```

`repo_code` 是单独的工作树 Python 源码权限：默认 `reader=false`、`runner=true`，自定义 profile 默认关闭。只有同时允许调用 `mlog_kb` 且设置 `repo_code=true` 的 profile 才能使用 `kind=code` 或读取 `repo_python_ast` 证据；Reader 默认仍可搜索知识库并读取知识证据。Reader 的 `tools/list` 会隐藏 `kind=code`，服务端也会再次校验搜索和证据读取权限。

设置 `MLOG_OAUTH_PASSWORD` 后会启用 OAuth 2.1 授权码 + PKCE、动态客户端注册和刷新令牌。
OAuth 登录口令通过 `users` 表匹配，环境变量中的 `MLOG_OAUTH_PASSWORD` 对应 `runner` 档。
`MLOG_OAUTH_BASE` 指定发布的 issuer URL，`MLOG_OAUTH_STORE` 指定持久化状态文件；默认写入
仓库 `out/oauth_state.json`，文件权限为 `0600`。备份和迁移时保留该文件与 `out/` 数据。

`/revoke` 实现 RFC 7009 撤销端点；公开客户端需提交自己的 `client_id`。撤销一个 access
或 refresh token 会撤销它所属的 grant family。Refresh Token 轮换后重放旧令牌会撤销整个
family，包括该 family 已签发的 access token。GitHub 登录默认使用 `reader` 档；设置
`MLOG_GITHUB_PROFILE` 可指定 `MLOG_USERS_FILE` 中已定义的精确权限档。配置为空、拼错或
不存在时 GitHub 登录失败关闭，不会静默切换到其他档位。

停用动态客户端只能由管理员在服务器本地执行；命令会停用客户端并撤销它的授权码和令牌：

```bash
MLOG_OAUTH_STORE=/var/lib/mlogent/oauth_state.json \
  python tools/mlog_oauth_admin.py disable-client CLIENT_ID
```

请以 MCP 服务账号运行，并将 `MLOG_OAUTH_STORE` 指向服务实际使用的状态文件。该操作没有
对应的匿名 HTTP 管理接口。

### Server Runtime 运维诊断

Ops 工具只对同时满足以下条件的 OAuth access token 开放：token 明确包含
`ops:diagnostics` scope，服务端 OAuth 状态中存在管理员授予的身份映射，授权代次仍然有效，
并且当前服务实例加载了启用的本地 Gateway 配置。scope 请求本身、Reader 或 Runner ACL、
游戏玩家身份、静态 MCP 密码及旧 token 都不会授予此权限。动态 OAuth access token 的 audience
必须匹配当前 `MLOG_OAUTH_BASE`。

仓库内的 Linux HTTP MCP → UDS 集成验收固定使用 Mlogent-Ops PR #2 已审查的 V1 Runtime
提交 `2b69ab9b64ac31678ae73a681fd3192d308aea51`。该契约要求 capabilities 包含
`degraded` 与 `accepting_tasks`，并保留 `cleanup_failed` 终态；不要用旧 Runtime 版本绕开这些字段校验。

管理员先从已验证的 GitHub 数字用户 ID 或 Google OpenID subject 派生 Ops Runtime 使用的主体 ID，
并把该 ID 加入 Runtime 的 root 所有策略配置。主体 ID 以 issuer 和 subject 的有界 JSON 编码计算
SHA-256，前缀为 `mlogent_ops_`，不会把邮箱或显示名称传给 Runtime：

```bash
python tools/mlog_oauth_admin.py ops-subject https://github.com GITHUB_NUMERIC_USER_ID
python tools/mlog_oauth_admin.py ops-subject https://accounts.google.com GOOGLE_OPENID_SUBJECT
```

在 OAuth 状态文件中显式授予或撤销诊断 scope。撤销会递增授权代次，旧 access token 和 refresh
token 即使在授权再次授予后也不会恢复运维权限。生产 OAuth 状态文件应由 MCP 服务账号安全读写：

```bash
sudo -u mlog env MLOG_OAUTH_STORE=/opt/mlogent/out/oauth_state.json \
  python tools/mlog_oauth_admin.py grant-ops https://github.com GITHUB_NUMERIC_USER_ID
sudo -u mlog env MLOG_OAUTH_STORE=/opt/mlogent/out/oauth_state.json \
  python tools/mlog_oauth_admin.py revoke-ops https://github.com GITHUB_NUMERIC_USER_ID
```

### 正式 HTTP 部署入口

本仓库的 systemd 模板 `deploy/mlogent-mcp.service` 使用 `tools/mlog_mcp_http_profiles.py`，
它同时提供 OAuth/profile dispatcher 和 Ops gateway。`tools/mlog_mcp_http.py` 仍是旧的单
Bearer 入口；Dockerfile 和直接运行示例仍使用该入口，默认不提供 OAuth Profiles 或 Ops。
不要只替换其中一个二进制而保留旧的 systemd `ExecStart`。

首次安装或升级到 Profiles/Ops 入口时，先按 `deploy/README.md` 安装或切换已校验的代码到
`/opt/mlogent`，再安装与该版本配套的 unit 并重启。基准 unit 保持 Ops 关闭：

```bash
sudo install -D -o root -g root -m 0644 /opt/mlogent/deploy/mlogent-mcp.service \
  /etc/systemd/system/mlogent-mcp.service
sudo systemctl daemon-reload
sudo systemctl restart mlogent-mcp
```

升级前记录 `systemctl cat mlogent-mcp` 和当前发布目录；回滚时恢复上一份已验证代码及对应
unit，再执行 `daemon-reload` 和 `restart`。不要回滚或覆盖 OAuth 状态文件。

基准 unit 默认设置保留字 `MLOG_OPS_SERVICE_INSTANCE=disabled`，Gateway 会拒绝此实例名，且不读取工作目录里的 Ops 配置。
Ops 只通过单独的 systemd drop-in 选择加入。公开服务和 DP 服务应分别设置不同的
`MLOG_OPS_SERVICE_INSTANCE`（例如 `public`、`dp`），不安装 Ops drop-in，也不传入
`MLOG_OPS_GATEWAY_CONFIG`。即使它们共用仓库目录中的旧 `out/ops_gateway.json`，Gateway 也不会
读取该默认路径。若服务继承了 Ops 配置路径，配置中的 `service_instance` 还必须与进程环境中的
实例名完全一致。

仅为获准运行 Ops 的服务安装下面的只读示例配置。Gateway 要求配置路径是绝对规范路径；文件和
直接父目录必须由 root 或服务 UID 所有，且不能被组或其他用户写入。文件通过 `O_NOFOLLOW`
打开并限制为 4 KiB。配置不是 OAuth 凭据：

```json
{
  "enabled": true,
  "socket_path": "/run/mlogent-server-runtime/ops.sock",
  "service_instance": "main"
}
```

在 Ops-enabled instance 上安装配置和可选 drop-in：

```bash
install -o root -g mlog -m 0640 deploy/ops-gateway.example.json /etc/mlogent/ops-gateway.json
install -o root -g root -m 0644 deploy/ops-gateway.env.example /etc/mlogent/ops-gateway.env
install -D -o root -g root -m 0644 deploy/ops-enabled-instance.conf \
  /etc/systemd/system/mlogent-mcp.service.d/ops.conf
systemctl daemon-reload
systemctl restart mlogent-mcp
```

MCP 服务身份为 `mlog:mlog`。经审查的 Ops unit 使用 `mlogent-ops-runtime` 用户、
`mlogent-ops-gateway` 组、0750 RuntimeDirectory 和 0660 socket；只有可选 drop-in 把
MCP 进程加入该连接组。Ops Runtime 的 `gateway_uid` 必须设置为 `id -u mlog` 的实际值；
它通过 peer credentials 再次校验 UID。部署后对照活动配置检查 `ExecStart`、有效 UID/组、
drop-in、OAuth 状态文件和 UDS：

```bash
systemctl show mlogent-mcp -p ExecStart -p User -p Group -p SupplementaryGroups -p EnvironmentFiles
id -u mlog
stat -c '%U:%G %a %n' /etc/mlogent/ops-gateway.json \
  /run/mlogent-server-runtime /run/mlogent-server-runtime/ops.sock
```

`/etc/mlogent/mcp.env` 持有 OAuth issuer、provider 与静态 MCP 凭据；保持 root 所有、权限
`0600`，由 systemd 在降权前读取。`MLOG_OAUTH_STORE` 应指向 unit 允许写入的
`/opt/mlogent/out/oauth_state.json`。
不要把真实 client secret、密码或 Token 放入仓库示例。修改外部 ECS unit、Compose 或其他实际
启动配置前，应先从运行主机读取其生效的 `ExecStart`、用户、组、环境文件和 UDS ACL；本仓库
模板本身不能证明某个生产实例已经采用了这个入口。

缺少 `MLOG_OPS_GATEWAY_CONFIG`、实例名不匹配、文件不可信或 Runtime 不可用时，已授权用户的
Ops 工具不会出现在 `tools/list`，直接调用安全失败。在 Runtime 的 `subjects` 映射中仅启用经
审查的只读动作。Gateway 当前允许 uptime、cpu、memory、disk、processes、network 和经 Runtime
策略限定的 service_status。service_logs 不会通过 Gateway 暴露。

MCP 每次工具发现和调用都会重新检查 live OAuth token 与管理员授权。调用开始后发生撤销时，
Gateway 隐去调用结果；已提交的同步命令无法回滚，结果按未知处理且不会自动重试。异步启动在
撤销后会尝试取消已创建的任务。授权撤销不影响 Runtime 已完成的任务清理。

Ops 诊断内容通过 `structuredContent` 返回。stdout 和 stderr 仍是不可信数据，分页响应保留
`untrusted`、`truncated`、`eof` 和 cursor 标记。Runtime 非零退出作为任务状态返回，不作为
MCP 协议故障。request_id 的去重承诺为 15 分钟，终态结果保留 5 分钟，Runtime 重启会清空内存
中的任务和去重记录。遇到请求结果未知、`result_expired` 或 `cleanup_failed` 时不要重放命令。

停用 Ops 时先移除 `/etc/systemd/system/mlogent-mcp.service.d/ops.conf`，再 `daemon-reload`
并重启 MCP 服务；保留 OAuth 状态文件以免丢失动态客户端和管理员授权记录。需要回滚整个
MCP 版本时，恢复上一份已验证的发布目录和对应 unit；旧 `tools/mlog_mcp_http.py` 入口只提供
原有单 Bearer 路径，必须确认客户端兼容后再切回。回滚不应修改 Reader/Runner ACL 或 Ops
Runtime 命令策略。

### 架构与授权边界

OAuth 基线支持动态客户端注册、Authorization Code + PKCE、refresh token 轮换、`/revoke` 令牌族
撤销和管理员停用动态客户端（Issue #17）。Ops entitlement 是单独存储的 issuer/subject 授权代次，
不复用 profile 字段或 ACL 通配符。授权码签发时记录当前代次，access token 签发和每次 MCP 请求
都重新核对当前授权；撤销会推进代次，所以已有 access token、refresh token、会话复用以及撤销后
再次授予，都不会让旧令牌恢复 Ops 权限。OAuth `/revoke` 仍按原有机制立即撤销整个 token family。

HTTP Handler 先解析 bearer token，再把 OAuth access token 传入 dispatcher。静态 MCP 密码不会作为
OAuth token 传递。`tools/list` 对 Ops catalog 单独检查授权并向 Runtime 查询 capabilities；`tools/call`
在 profile ACL 和游戏世界分发之前独立拦截七个 Ops 名称，且从已验证 issuer/subject 派生主体 ID，
不接受工具参数中的主体或 scope。Reader ACL、Runner 的 `*`、Player 身份和 Issue #16 的
Knowledge Runtime 授权仍由原路径管理，对 Ops entitlement 没有继承关系。

HTTP 服务使用 `ThreadingHTTPServer`，每个连接在线程内处理。Ops UDS 客户端对执行请求最多并发 4 个，
控制请求另留 2 个受限槽位；不排队、不自动重试，并分别限制连接、响应读取及整体截止时间。
Ops 分支在调度游戏世界任务之前返回，因此 Runtime 离线或异常时不会唤醒游戏服务，其他 MCP 请求
仍走原来的 ACL、资源调度和处理路径。

`MLOG_USERS_FILE`、`MLOG_GITHUB_PROFILE`、`MLOG_OAUTH_BASE`、`MLOG_OAUTH_STORE` 和 `MLOG_OAUTH_PASSWORD` 都应配置在
服务环境文件中，不要写入仓库。`/health` 的 `tools` 数量只统计 `mlog_mcp` 工具，完整权限过滤
结果以 MCP `tools/list` 为准。

## 运维

- 健康检查：`GET /health` 是**廉价**的（不探 JVM、不跑 doctor），可以每 10 秒打一次；
  要看执行器就调 MCP 工具 `mlog_doctor`。
- 日志：一行一请求，写 stderr；`--quiet` 关掉。systemd 下 `journalctl -u mlogent-mcp -f`。
- 并发：`mlog_sim` 在独立进程中执行，每次最多 45 秒。同一服务进程同时执行一个模拟，
  新的并发模拟请求返回 `simulation_busy`。其余 RPC 串行处理，模拟期间可继续调用。
- 电网：`mlog_sim` 的 `power=grid` 使用原版电网。`power_profile` 接收有限个
  `tick` 和 `power_per_second` 数值点，更新当前模拟中的沙盒电源。用法见 [工具说明](../tools/README.md)。
- 发布与回滚：记录部署包的 Git 提交或镜像摘要，并保留上一份已验证产物。MCP 的接口版本可通过
  `GET /health` 的 `version` 或 `initialize` 的 `serverInfo.version` 查询，部署包的来源可查
  `PACKAGE.txt`。升级后检查 `/health` 和 `tools/list`；需要回退时切回上一份产物。
- 蓝图历史：`mlog_inject` 的版本记录默认写到 `out/_mlog_revisions/`，格式为 `mlog-revision/v1`。
  部署容器时将此目录放在持久卷，或用 `MLOG_REVISION_DIR` 指向服务用户可写的持久路径。
  记录包含原蓝图和检查结果，服务切换版本时应保留并备份这份数据。记录当前由运维按需清理。
- 限额与隔离：反代可用 nginx `limit_req` 限制请求速率。profiles 入口按用户过滤工具并限流，
  但所有档位仍共享一个进程和 `out/` 目录，不提供文件系统租户隔离；需要隔离时按租户部署独立实例。

## 与 stdio 版的差别

| | stdio (`mlog_mcp.py`) | HTTP (`mlog_mcp_http.py`) |
|---|---|---|
| 客户端位置 | 同机 | 任意 |
| 鉴权 | 由启动它的进程决定 | Bearer token |
| 并发 | 单流 | 多连接，模拟与其他 RPC 分开执行 |
| 健康检查 | 无 | `GET /health` |
| 代码 | 当前 MCP 工具表 | 同一份 `handle()`，同一份工具表 |

测试在 `tests/mcphttp/`（不需要 JVM），覆盖传输、鉴权、模拟输入检查、超时和并发。
