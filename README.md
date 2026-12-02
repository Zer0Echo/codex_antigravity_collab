# Codex Antigravity Collab (`codex-collab`)

> **Gemini 负责全局理解与总控，GPT (Codex) 负责深度科研推导、跨模型家族独立审稿、硬核工程攻坚与对抗评审。**  
> A zero-dependency, security-hardened **Google Antigravity** plugin (`v1.5.0`) that orchestrates **OpenAI Codex CLI** (`>= 0.154.0`) through a hybrid sync/async MCP stdio bridge.

---

## 为什么需要这个插件？ (Why This Exists)

1. **兼容新版 Codex CLI (`>= 0.154.0`)**：OpenAI 已官方移除旧版 `codex mcp-server` 子命令。本插件基于 Python 3 标准库实现完整的 MCP Stdio 服务，直接桥接官方 `codex exec`、`codex exec resume` 与 `codex exec review`，**零第三方 Python 依赖、零编译门槛**。
2. **同步优先 + 单调时钟防超时转异步（Hybrid Auto-Handoff）**：在 `max` / `ultra` 最高推理强度下，科研证明或大型排错常耗时 3–15 分钟。本桥接器采用单调时钟预算（默认等待 `110s`、硬上限 `150s`，严格低于 Antigravity 的 `180s` MCP 超时红线）——短任务**一次调用直接拿回完整答案 + `thread_id`**；长任务超时**绝不中断进程**，自动返回 `status: "running"` + `job_id` 与实时进度，由 `codex_wait` 无缝回收。
3. **跨机器开箱即用（含 `nvm` / `fnm` / `volta` / Homebrew）**：自动探测 macOS 与 Linux 上的 `codex` 可执行文件，并自动将其同级 `node` 目录前置到子进程 `PATH`，无任何本机硬编码路径。
4. **工业级状态机与安全加固（`v1.3.0`）**：
   - 全私有权限（任务目录 `0700`、日志与元数据 `0600`）与严格 `job_id` 路径边界防穿越；
   - 跨进程 `flock` 文件锁 + 单向状态机（快照轮询纯只读，绝不覆盖终态结果）；
   - `worktree=true` 多轮续聊目录保真、Git `merge-base` 评审对齐、`HEAD` 基准快照返回与 `request_id` 幂等防重发。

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
│  - Verifies HEAD/math/tests and owns final workspace edits   │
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

安装后在 Antigravity 右上角 **Additional Options (`...`) > MCP Servers** 中即可看到 `codex_collab` 已连接。

### 升级同步 (Update)
```bash
git -C ~/.gemini/config/plugins/codex-collab pull
```
*(模型/档位等配置修改在下次工具调用时自动热生效；若更新了 `codex_mcp_bridge.py` 脚本代码，在 `... > MCP Servers` 点一次刷新或重开应用即可载入新进程。)*

---

## 配置与密钥管理 (Configuration & Secrets)

### 1. 常规配置（`mcp_config.json`，每次调用自动热读取）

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
        "CODEX_MAX_JOBS": "100"
      }
    }
  }
}
```

桥接器在每次调用时动态热读取以下 4 项配置（无需重启 MCP）：
- `CODEX_DEFAULT_MODEL`：默认调用的 Codex 模型（当前默认 `gpt-6.2-astra`，未来升级新模型只改这一处即可）
- `CODEX_DEFAULT_EFFORT`：默认思考强度（`low` / `medium` / `high` / `xhigh` / `max` / `ultra`，默认 `max`）
- `CODEX_MAX_JOBS`：`~/.gemini/codex-collab-jobs/` 自动滚动保留的最近**已完成**任务数（默认 `100`）
- `CODEX_BIN` *(可选)*：仅在 `codex` 安装于非常规路径时指定绝对路径

### 2. API Key 安全配置（切勿写入 Git 跟踪文件！）

> **安全提示**：由于插件目录本身是 Git 仓库，**请勿将 `CODEX_API_KEY` 或 `OPENAI_API_KEY` 写入 `mcp_config.json`**，以免误提交泄露。

如需使用按量计费 API Key（替代 `codex login` 订阅登录），请写入不受 Git 跟踪的 `~/.gemini/codex-collab.env`（或插件目录下已被 `.gitignore` 忽略的 `.env`）：

```bash
install -m 600 /dev/null ~/.gemini/codex-collab.env
cat > ~/.gemini/codex-collab.env <<'EOF'
CODEX_API_KEY=sk-...
EOF
```

---

## MCP 工具列表 (Exposed Tools)

| 工具名 | 用途 | 关键特性 |
| :--- | :--- | :--- |
| `codex_run` | 发起新任务 (`codex exec`) | 默认 `read-only` + 热读取默认模型/档位；支持 `worktree=true` 隔离写、`images` 多模态附图、`output_schema`、`request_id` 幂等键、`wait_seconds=0` 立即异步启动 |
| `codex_reply` | 多轮追问 (`codex exec resume`) | 基于 `thread_id` 续接推理上下文与托管 worktree（默认不传 `-C` 防止逃逸回原仓库），通过 `threads.json` 串行化同会话并发并持久追踪 `turn_index` |
| `codex_review` | 独立对抗式 Code Review | 严格白名单参数校验；支持 `uncommitted` / `base`（`git merge-base` 完整工作区差异对齐） / `commit` / `custom` 及自定义审查焦点；默认 `--ephemeral` 无痕 |
| `codex_wait` | 等待后台长任务 | 单调时钟预算阻塞等待指定 `job_id`（单次上限 `150s`），支持 MCP 取消信号提前唤醒 |
| `codex_status` | 查看进度或历史列表 | 传 `job_id` 只读查看实时 JSONL 事件摘要；不传则从元数据快速列出最近任务 |
| `codex_cancel` | 安全终止后台任务 | 已完成任务直接幂等返回；活跃任务校验进程归属后发送进程组 `SIGTERM` -> `SIGKILL` |

---

## 内置科研全周期剧本 (`references/research-playbooks.md`)

遵循 **`Builder != Referee`（跨模型家族独立盲审）** 原则，插件内置了渐进式按需加载的 6 套科研标准剧本（平时纯写工程代码零额外 Token 开销，进入科研任务时自动激活）：

| 编号 | 科研场景 | 默认模式 | 核心审查内容 |
| :--- | :--- | :--- | :--- |
| **R1** | 瓶颈假设证伪与消融方案挑刺 | `max`, 可追问 | 开跑 GPU 前设计 Oracle 上界、平凡下界（Trivial Floors）、破坏性负对照与算力对齐矩阵，排查旧方法换皮重命名 |
| **R2** | 定理证明查错 & `LaTeX <-> 代码` 对齐 | `max`, 可追问 | 逐行抓隐含数学假设与构造最小反例；逐符号核对 `.tex` 公式与 PyTorch/JAX 实现（缩放系数、`detach`、`mean/sum`、掩码与数值稳定性） |
| **R3** | 全链路防泄漏 & 基线公平性盲审 | `ultra`, 无痕盲审 | 排查跨切分样本/预训练权重/统计量泄漏、评测期误读标签或在线调阈值，核验开源基线预处理与搜参预算是否对等 |
| **R4** | 原始实验结果溯源 & 统计显著性核验 | `max`, 无痕盲审 | 直接从磁盘原始 JSON/CSV 日志核验主表数字、多随机种子方差、配对 Bootstrap 置信区间与互补指标/子集完整性 |
| **R5a/b** | 模拟顶会 Reviewer #2 挑刺 & Rebuttal 演练 | `max`, 盲审 / 迭代 | 投稿前专抓 Abstract/Intro 主张越界（Overclaiming）与替代解释；Rebuttal 阶段以挑剔审稿人视角压测回复说服力 |
| **R6** | Camera-Ready 开源复现与隐私审查 | `ultra`, 无痕盲审 | 检查硬编码个人路径、密钥残留、随机种子固定，以及 `README` 命令参数与真实训练/评测入口的一致性 |

---

## 内置会话管理与协作准则 (Session & Collaboration Policy)

1. **`max` vs `ultra` 分工**：追求单点极致思考深度（定理推导、反例挑刺、疑难 Bug、对抗评审）用 **`max`**；追求跨模块架构综合与 Codex 内部自动子任务拆解协同用 **`ultra`**。
2. **按专题隔离会话（`<= 4` 轮护栏）**：同一具体子问题追问走 `codex_reply`（持久化记录于 `threads.json`，达到第 4 轮自动返回 `session_notice` 预警）；换子问题、代码大改后、或做独立评审一律新开会话。
3. **折中留痕策略**：`codex_run` 默认保留会话（支持多轮 `reply` 及在 Codex Desktop 查看）；`codex_review` 默认开启 `--ephemeral` 无痕运行，不刷屏客户端侧边栏。
4. **单写者与基准核验**：默认 `sandbox="read-only"`，返回结果自带 `git_context`（`head` SHA），方便 Gemini 应用补丁前校验代码基准未漂移。
5. **实证复现优先（`Proven-by-Run`）**：对抗式审查强制区分已跑通复现/反例命令的真故障（`[PROVEN]`）与静态推断（`[STATIC]`），由 Gemini 本地复跑核实后过滤误报噪音。
6. **双核同题竞技与择优嫁接（`Bakeoff & Graft`）**：面对关键算法或架构路线分叉时，Gemini 与 Codex 无锚定背靠背独立出方案，按预设量化标准选出最佳底座（Base），再将另一方案最强的 1–2 个设计点手工融合验证。

---

## 合规与使用建议 (Compliance Note)

- 使用个人 ChatGPT 订阅账号（`codex login`）时，请保持**个人本机、人在回路（human-in-the-loop）的按需交互调用**，不要用于无人值守死循环、高并发刷量或多人共享代理。
- 如需用于 CI/CD、无人值守批处理或团队自动化流水线，请配置 `CODEX_API_KEY`（写入 `~/.gemini/codex-collab.env` 或执行 `codex login --with-api-key`）走官方 API 按量计费。

## License

[MIT](./LICENSE)
