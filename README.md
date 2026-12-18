# autoaigc — 文本流水线小核心

把一个想法变成可发布的 Markdown 内容，并保留人工审核环节。
本地小核心，**不对外发布、不自动推送**；导出仅生成本地 Markdown 文件。

设计借鉴自对 YouTube Automation Agent 的试跑结论（借设计、不照搬整套系统）：
阶段检查点 + 产物校验、三道人工门、claim 与 verified source 证据模型。

生成器三种，任选其一（默认 `template`）：

| 生成器 | 说明 | 需要配置 |
|---|---|---|
| `template` | 本地确定性模板，产出带占位标记，不可发布 | 无 |
| `openai` | OpenAI 兼容 Chat Completions 真实生成（`llm` 为别名） | 环境变量，见下 |
| `gemini` | Google AI Studio / Gemini API 原生 `generateContent` 真实生成 | 环境变量，见下 |

真实生成稿带 `[[AI-GENERATED]]` 标记并注明 provider 与模型，
**仍须三道人工门与证据校验才能导出**，未经人工确认不可直接发布。

## 快速开始

零第三方运行时依赖，只需要 Python 3.10+ 标准库。

```bash
cd autoaigc
export PYTHONPATH=src
# 或安装为命令：pip install .  （之后可直接用 autoaigc 命令）

python3 -m autoaigc doctor   # 配置自检（绝不回显密钥）

# 1. 初始化（输入：主题/受众/风格/渠道；--generator template|openai|gemini）
python3 -m autoaigc --project outputs/my-post init \
  --topic "我的主题" --audience "目标读者" --style "清晰务实" \
  --channel "Markdown" --generator template

# 2. 生成大纲，或导入自己的大纲
python3 -m autoaigc --project outputs/my-post run outline
# python3 -m autoaigc --project outputs/my-post run outline --import 我的大纲.md
# 真实生成：run outline --generator openai|gemini [--temperature 0.7] [--max-tokens 4096]

# 3. 人工门一：大纲批准
python3 -m autoaigc --project outputs/my-post approve outline

# 4. 成稿：导入自己写的真实成稿，或用真实生成器生成
python3 -m autoaigc --project outputs/my-post run draft --import 我的成稿.md
# python3 -m autoaigc --project outputs/my-post run draft --generator gemini

# 5. 证据：给事实性说法加来源与 claim（见“证据模型”）
python3 -m autoaigc --project outputs/my-post evidence status

# 6. 人工门二：事实与权利确认（必须显式确认）
python3 -m autoaigc --project outputs/my-post approve fact-rights \
  --confirm-facts --confirm-rights

# 7. 人工门三：导出/发布前批准，然后导出本地 Markdown
python3 -m autoaigc --project outputs/my-post approve export
python3 -m autoaigc --project outputs/my-post run export

# 随时查看状态 / 断点续跑
python3 -m autoaigc --project outputs/my-post status
python3 -m autoaigc --project outputs/my-post resume
```

## 真实生成器配置（生产运行）

配置**只从环境变量读取**，程序不会自动加载 `.env` 文件；
请在 shell 中 `export`，或用密钥管理服务注入。占位示例见 `.env.example`。
密钥绝不写入代码、日志、错误信息、产物或仓库；`doctor` 只报告
配置是否齐全与模型/端点，绝不回显密钥。

### OpenAI 兼容接口（`--generator openai`，`llm` 为别名）

调用 `POST {base_url}/chat/completions`，`Authorization: Bearer <key>`。

| 环境变量 | 必填 | 说明 |
|---|---|---|
| `AUTOAIGC_OPENAI_BASE_URL` | 否 | 默认 `https://api.openai.com/v1`；本地 Ollama 如 `http://127.0.0.1:11434/v1` |
| `AUTOAIGC_OPENAI_MODEL` | 是 | 模型名，按你的端点填写 |
| `AUTOAIGC_OPENAI_API_KEY` | 远程必填 | 仅 localhost/127.0.0.1 本地端点可无 key |

兼容别名：`AUTOAIGC_LLM_BASE_URL` / `AUTOAIGC_LLM_MODEL` /
`AUTOAIGC_LLM_API_KEY`（`AUTOAIGC_OPENAI_*` 优先）。

### Google AI Studio / Gemini API（`--generator gemini`）

调用原生接口
`POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent`，
密钥用 `x-goog-api-key` 请求头传递，**不放进 URL 查询串**。

| 环境变量 | 必填 | 说明 |
|---|---|---|
| `AUTOAIGC_GEMINI_API_KEY` | 是 | AI Studio API key；兼容读取 `GEMINI_API_KEY` / `GOOGLE_API_KEY` |
| `AUTOAIGC_GEMINI_MODEL` | 是 | 模型名，以 Google AI Studio 当前可用列表为准 |
| `AUTOAIGC_GEMINI_BASE_URL` | 否 | 覆盖 base URL（代理/本地 mock 时用） |

### 通用生成参数与可靠性

优先级：CLI 参数 > provider 前缀环境变量 > 通用环境变量 > 默认值。

| 参数 | CLI | 环境变量示例 | 默认 |
|---|---|---|---|
| temperature | `--temperature` | `AUTOAIGC_OPENAI_TEMPERATURE` / `AUTOAIGC_GENERATOR_TEMPERATURE` | 0.7（校验 0–2） |
| max tokens | `--max-tokens` | `AUTOAIGC_GEMINI_MAX_TOKENS` / `AUTOAIGC_GENERATOR_MAX_TOKENS` | 4096（正整数） |
| 超时秒 | — | `AUTOAIGC_GENERATOR_TIMEOUT_SECONDS` | 120 |
| 最大重试 | — | `AUTOAIGC_GENERATOR_MAX_RETRIES` | 2（校验 0–5） |
| 退避基数秒 | — | `AUTOAIGC_GENERATOR_RETRY_BACKOFF_SECONDS` | 0.5 |

- 仅 429 / 5xx / 网络瞬时错误有限重试并指数退避，尊重 `Retry-After`
  （上限 30 秒）；401/403/400 等 4xx 不重试，直接明确报错。
- 远程端点必须 https；http 仅允许 localhost/127.0.0.1。
  远程无 key、缺模型、非法 URL 都会在发请求前明确报错。
- 空响应、格式异常、OpenAI `finish_reason=length/content_filter`、
  Gemini `promptFeedback` 安全拦截 / 空 candidates /
  `finishReason=SAFETY/MAX_TOKENS` 等都会明确报错，
  阶段记录为 `failed` 并失效下游批准，不产生半成品检查点污染。
- 大纲与成稿提示词来自 `prompts/outline.md`、`prompts/draft.md`，
  可按你的风格修改；提示词要求模型标注待核实 claim、不编造来源。

### 成本与密钥安全

- 真实生成按 provider 计费：大纲 + 成稿至少两次调用，重试与重跑会
  增加调用次数。先用 `doctor` 确认配置，用小 `max_tokens` 试跑，
  并在 provider 后台设置用量/预算上限与告警。
- 密钥最小权限：为 autoaigc 单独建 key、只给所需模型权限；
  定期轮换；怀疑泄露立即在 provider 后台吊销并换新。
- 不要把真实密钥写进 `.env.example`、代码、文章或 Git 历史；
  真实 `.env` 已被 `.gitignore` 忽略。部署时用环境变量或密钥管理服务注入，
  不要把密钥烤进镜像或提交到仓库。

## 流水线与检查点

阶段：`outline -> draft -> export`。每阶段记录状态
（pending/running/completed/failed/awaiting_approval）、开始/完成时间、
attempt 次数、产物路径与 SHA-256、来源（origin）与是否 AI 生成。

- `resume`：先校验已完成产物，跳过校验通过的阶段，推进到下一个
  可执行步骤；遇到人工门停下报告，不会替你批准。
- `rerun --from outline|draft|export [--import 文件] [--generator ...]`：
  从指定阶段重跑，该阶段之后的人工门自动失效。
- 产物被改动或缺失（哈希不匹配）时，该阶段及后续阶段与相关人工门
  全部失效，必须重跑；不会拿坏产物继续。注意：不要直接编辑
  `artifacts/` 里的产物文件——改好后重新 `--import` 才是正确姿势。
- 生成失败（配置、网络、HTTP、响应异常）时该阶段记录 `failed`
  并失效下游批准，不会留下半成品产物冒充完成。

## 三道人工门（都必须显式批准）

1. **大纲批准** `approve outline`：未批准不能进入成稿。
2. **事实与权利确认** `approve fact-rights --confirm-facts --confirm-rights`：
   两个显式标志缺一不可，表示你已核对事实、确认素材权利。
3. **导出/发布前批准** `approve export`：证据 blocked 或成稿为模拟内容时
   不能批准；AI 生成稿同样必须先过前两道门与证据校验。

批准绑定当时产物哈希；产物变化后对应门自动失效。

## 模拟产物不可发布（fail-closed）

`template` 生成器产出带 `[[PLACEHOLDER-SIMULATED]]` 标记，
只是结构占位，**不是真实成稿**。模拟成稿默认不能批准导出门、
不能导出为可发布产物，`confirm-draft` 在占位标记还在时直接拒绝。

要走通导出：导入自己写的真实成稿（`run draft --import`）、用
`openai`/`gemini` 真实生成后逐项审核，或把模板稿改写成真实成稿、
删掉标记后重新导入，再 `confirm-draft --note "..."` 留痕确认。
导出只生成本地 Markdown 文件，不做任何对外发布。

## 证据模型

本地 `evidence.json` 存 sources 与 claims：

```bash
python3 -m autoaigc --project outputs/my-post evidence add-source \
  --url "https://example.com/article" --title "来源标题" --publisher "发布者"
python3 -m autoaigc --project outputs/my-post evidence verify-source src-1
python3 -m autoaigc --project outputs/my-post evidence add-claim \
  --text "文中的事实性说法" --risk medium --source src-1
python3 -m autoaigc --project outputs/my-post evidence resolve-claim clm-1 \
  --status supported
python3 -m autoaigc --project outputs/my-post evidence list
```

硬规则（代码层强制）：

- `supported` claim 必须至少关联一个 **verified** source；来源事后被
  拒绝会重新变为 blocked。
- `waived`（豁免，如观点性内容）必须有审核备注 `--note`。
- 有未决（pending）或 unsupported claim 时证据状态为 `blocked`，导出被阻止；
  无 claim 时 `not_required`；全部解决才 `verified`，并记录 `reviewed_at`。
- 上限：sources 50、claims 100。

### 数字宣称预检（scan-claims）

大纲/成稿进人工门前，先列出所有带数字的宣称逐条对照证据登记
（弱模型曾编造整组百分比，靠人逐行找容易漏）：

```bash
PYTHONPATH=src python3 -m autoaigc scan-claims outputs/my-post/artifacts/outline.md
PYTHONPATH=src python3 -m autoaigc scan-claims --json --fail-on-claims draft.md
```

默认只警告不硬拦（退出码 0）；`--fail-on-claims` 发现宣称时退出码 2，
供脚本 gate 使用。不需项目目录。只找带数字的宣称、不判真假；
中文数字暂未覆盖。实现：`src/autoaigc/numeric_claims.py`。

## 示例（已实际跑通）

- `examples/first-real-post.md`：第一篇真实主题导出稿。
- 三篇真实主题验证见 `examples/VALIDATION.md`：
  `week-planner-post.md`、`evidence-model-post.md`、
  `checkpoint-resume-post.md`，均为完整流水线导出、证据 verified。
  三道人工门为演示代行批准记录，正式发布前仍需作者本人审阅。
- `examples/sample-draft.md` + `examples/example-export.md`：
  早期流程示例；其中示例来源是 `https://example.com/...` 占位 URL，
  **仅演示证据关联流程，不是真实事实来源**。

真实生成器示例（先按上文配置环境变量，再 `doctor` 自检）：

```bash
export PYTHONPATH=src
python3 -m autoaigc doctor
python3 -m autoaigc --project outputs/ai-post init \
  --topic "我的主题" --generator gemini
python3 -m autoaigc --project outputs/ai-post run outline
python3 -m autoaigc --project outputs/ai-post approve outline
python3 -m autoaigc --project outputs/ai-post run draft
# 之后仍须证据登记 + 事实权利门 + 导出门，才能 run export
```

## 测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

覆盖：检查点续跑、产物篡改/缺失失效、三道人工门顺序、证据硬规则、
模拟产物不可发布、CLI 完整流程；以及双 provider 本地 mock 测试
（请求构造、鉴权头、响应解析、429/5xx 重试、4xx 不重试、超时/格式异常、
远程无 key 拒绝、Gemini 安全拦截/空响应、密钥不落盘、doctor 不回显密钥）。
测试不调用任何真实/付费 API。

## 目录结构

```text
autoaigc/
├── README.md / LICENSE（MIT）/ pyproject.toml / .env.example
├── src/autoaigc/
│   ├── core.py            # 流水线/检查点/人工门/证据模型
│   ├── cli.py             # 命令行（含 doctor 配置自检）
│   └── generators/        # template / openai_compat / gemini + 共用基础设施
├── prompts/               # 大纲与成稿提示词模板
├── examples/              # 示例与真实主题验证导出稿
├── tests/                 # unittest（含双 provider mock 测试）
└── outputs/               # 本地运行数据（.gitignore 忽略，不提交）
```

依赖：核心零运行时依赖（Python 标准库）；`pyproject.toml` 提供
包元数据与 `autoaigc` console script，`pip install .` 后可直接使用。

## 已知限制

- `template` 只拼结构不产真实内容；真实生成需自备 OpenAI 兼容或
  Gemini 端点与密钥，并承担 provider 费用与内容责任。
- AI 生成可能有事实错误；证据模型只记录与校验关联关系，
  不自动抓取或核实来源真伪，verified 是人工判定。
- 单机单项目 JSON 状态，无并发锁；不要同时跑两个进程写同一项目。
- 导出仅本地 Markdown；没有发布、排期、图文/视频流水线。
- 重试只覆盖单次请求层面的瞬时错误，不做跨进程任务队列；
  长时间生成请调大超时并留意 provider 限流与计费。

## 许可证

MIT，见 `LICENSE`。
