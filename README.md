# Codex Antigravity Collab (`codex-collab`)

> **Gemini 负责全局理解与总控，GPT (Codex) 负责深度科研推导、硬核工程攻坚与独立对抗评审。**  
> A zero-dependency **Google Antigravity** plugin that orchestrates **OpenAI Codex CLI** (`>= 0.154.0`) through a hybrid sync/async MCP stdio bridge.

---

## 为什么需要这个插件？ (Why This Exists)

1. **兼容新版 Codex CLI (`>= 0.154.0`)**：OpenAI 已官方移除旧版 `codex mcp-server` 子命令。本插件基于 Python 3 标准库实现轻量 MCP Stdio 服务，直接桥接官方 `codex exec`、`codex exec resume` 与 `codex exec review`，**零第三方 Python 依赖**。
2. **同步优先 + 超时无缝转异步（Hybrid Auto-Handoff）**：在 `max` / `ultra` 最高推理强度下，科研证明或大型排错常耗时 3–10+ 分钟。常规 MCP 调用容易超时中断；本桥接器默认等待 `120s`——短任务**一次调用直接拿回完整答案 + `thread_id`**，长任务超时**不中断进程**，自动返回 `status: "running"` + `job_id` 与实时进度，由 `codex_wait` 无缝回收。
3. **跨机器开箱即用**：自动探测 macOS (Homebrew / Intel) 与 Linux (`npm-global` / `nvm` / `volta` / `~/.local/bin`) 上的 `codex` 可执行文件，无任何本机硬编码路径。
4. **规避 CLI 原生参数冲突**：自动处理 `codex exec review` 中 `--uncommitted` / `--base` / `--commit` 与自定义评审 Prompt 互斥的限制。

---

## 架构分工 (Architecture)

```text
User (Papers / Multimodal Docs / Large Codebase / Open Goal)
 │
 ▼
┌──────────────────────────────────────────────────────────────┐
│  Google Antigravity (Gemini: Primary Orchestrator & Owner)   │
│  - Reads full repo, PDFs, screenshots, and experiment logs   │
│  - Distills noise-free Context Briefs before delegating      │
│  - Audits Codex outputs, runs tests, and owns workspace edits│
└─────────────────────────────┬────────────────────────────────┘
                              │  MCP Stdio (Sync-first + Async Handoff)
                              ▼
┌──────────────────────────────────────────────────────────────┐
│  OpenAI Codex CLI (GPT-6.2-Astra: Invoked Specialist)        │
│  - `effort="max"`  : Deep math proofs, falsification, bugs   │
│  - `effort="ultra"`: Multi-module synthesis & task delegation│
│  - `codex_review`  : Isolated, ephemeral adversarial review  │
└──────────────────────────────────────────────────────────────┘
```

---

## 一键安装与版本同步 (Quick Install & Update)

### 前置条件 (Prerequisites)
1. 已安装 [Google Antigravity](https://antigravity.google) 与 Python `>= 3.9`。
2. 已安装并登录 OpenAI Codex CLI：
   ```bash
   npm install -g @openai/codex
   codex login
   ```

### 安装 (Install)
直接克隆到 Antigravity 全局插件目录（推荐目录名为 `codex-collab`）：

```bash
git clone https://github.com/Zer0Echo/codex_antigravity_collab.git ~/.gemini/config/plugins/codex-collab
```

安装后在 Antigravity 右上角 **Additional Options (`...`) > MCP Servers** 中即可看到 `codex_collab` 已连接（或在 Customizations 插件页一键开关）。

### 升级同步 (Update)
后续拉取更新只需一行命令（配置支持热读取，脚本更新后在 `MCP Servers` 点一次刷新或重启应用即可）：

```bash
git -C ~/.gemini/config/plugins/codex-collab pull
```

---

## 配置说明 (`mcp_config.json`)

所有核心策略集中在 `mcp_config.json` 的 `env` 字段中，**修改后下一次工具调用自动热生效（无需重启 MCP）**：

```json
{
  "mcpServers": {
    "codex_collab": {
      "command": "python3",
      "type": "stdio",
      "args": ["scripts/codex_mcp_bridge.py"],
      "env": {
        "CODEX_DEFAULT_MODEL": "gpt-6.2-astra",
        "CODEX_DEFAULT_EFFORT": "max",
        "CODEX_MAX_JOBS": "100",
        "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
      }
    }
  }
}
```

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `CODEX_DEFAULT_MODEL` | `gpt-6.2-astra` | 默认调用的 Codex 模型（未来升级新旗舰模型改此一行即可） |
| `CODEX_DEFAULT_EFFORT` | `max` | 默认思考强度（支持 `low`, `medium`, `high`, `xhigh`, `max`, `ultra`） |
| `CODEX_MAX_JOBS` | `100` | `~/.gemini/codex-collab-jobs/` 自动滚动保留的最近已完成任务数 |
| `CODEX_BIN` *(可选)* | 自动探测 | 若 `codex` 安装在非常规目录，可显式指定绝对路径 |
| `OPENAI_API_KEY` *(可选)* | 沿用 `codex login` | 若需运行大批量自动化流水线，可在此单独配置按量付费 API Key |

---

## MCP 工具列表 (Exposed Tools)

| 工具名 | 用途 | 关键特性 |
| :--- | :--- | :--- |
| `codex_run` | 发起新任务 (`codex exec`) | 默认 `read-only` + `gpt-6.2-astra` + `max`；支持 `worktree=true` 隔离写、`images` 多模态附图、`output_schema` 结构化输出、`wait_seconds=0` 并行后台启动 |
| `codex_reply` | 多轮追问 (`codex exec resume`) | 基于 `thread_id` 续接推理上下文，自动继承上一轮 `cwd` / `model` / `effort`，并统计 `turn_index` |
| `codex_review` | 独立对抗式 Code Review | 支持 `uncommitted` / `base` / `commit` / `custom`，且支持在 Git diff 范围上叠加自定义审查重点；默认 `--ephemeral` 无痕 |
| `codex_wait` | 等待后台长任务 | 阻塞等待指定 `job_id`（最长每次 `180s`），完成后立刻返回全文 |
| `codex_status` | 查看进度或历史列表 | 传 `job_id` 查看实时 JSONL 事件摘要；不传则列出最近任务 |
| `codex_cancel` | 终止后台任务 | 安全向整个子进程组发送 `SIGTERM` -> `SIGKILL` |

---

## 内置会话管理与协作准则 (Session & Collaboration Policy)

本插件通过 `rules/AGENTS.md`（常驻轻量守则）与 `skills/codex-collab/SKILL.md`（按需加载 SOP）固化了以下工程纪律：

1. **`max` vs `ultra` 分工**：追求单点极致思考深度（定理推导、反例挑刺、疑难 Bug、对抗评审）用 **`max`**；追求跨模块架构综合与 Codex 内部自动子任务拆解协同用 **`ultra`**。
2. **按专题隔离会话（`<= 4` 轮护栏）**：同一具体子问题追问走 `codex_reply`（达到第 4 轮自动返回 `session_notice` 预警以防上下文滚雪球消耗配额）；换子问题、代码大改后、或做独立评审一律新开会话。
3. **折中留痕策略**：`codex_run` 默认保留会话（支持多轮 `reply` 及在 Codex Desktop 客户端查看）；`codex_review` 默认开启 `--ephemeral` 无痕运行，既杜绝“自己审自己”的确认偏误，又不会把 Codex Desktop 侧边栏刷屏。
4. **单写者原则（Single-Writer Default）**：默认 `sandbox="read-only"`，由 Gemini 审查补丁并统一修改与跑单测；需要让 Codex 直接改多文件时配合 `worktree=true` 在独立 Git worktree 中隔离执行。

---

## 合规与使用建议 (Compliance Note)

- 使用个人 ChatGPT 订阅账号（`codex login`）时，请保持**个人本机、人在回路（human-in-the-loop）的按需交互调用**，不要用于无人值守死循环、高并发刷量或多人共享代理。
- 如需用于 CI/CD、无人值守批处理或团队自动化流水线，请使用 `codex login --with-api-key` 或在 `mcp_config.json` 中配置 `OPENAI_API_KEY` 按量计费。

---

## 目录结构 (Repository Layout)

```text
codex-collab/
├── plugin.json                 # Antigravity 插件清单
├── mcp_config.json             # MCP 服务与默认模型/档位配置
├── scripts/
│   └── codex_mcp_bridge.py     # 零依赖 Python 3 混合同步/异步 MCP 桥接服务
├── rules/
│   └── AGENTS.md               # 常驻轻量路由规则与安全护栏
├── skills/
│   └── codex-collab/
│       └── SKILL.md            # 按需加载协作 SOP 与 Context Brief 模板
├── LICENSE                     # MIT License
└── README.md
```

## License

[MIT](./LICENSE)
