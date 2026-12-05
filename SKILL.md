---
name: hiveaudit
description: >-
  给 hive 协调仓库中的 Agent 协作查账：用确定性规则核对任务卡、领取租约、
  执行结果与 Agent 授权配置，输出可追溯到具体文件字段的审计证据。
  当需要验证 Agent 任务领取与执行的合规性时使用。
license: MIT
metadata:
  version: "1.0.0"
  contract: "hive-0.16.10"
  author: 协查（hiveaudit）
  keywords:
    - hive
    - 审计
    - 查账
    - Agent 协作
    - 任务卡
    - 租约
    - 越权
    - 静默失败
    - audit
    - compliance
---

# 协查（hiveaudit）

把 hive 协调仓库里的 raw 状态，翻译成一条条可验证的证据链。

hive 把 Agent 协作的全部证据留在 Git 里：任务卡、领取租约、执行结果、授权配置。
这些是**事后可查的事实**，但没人会把它们逐张比一遍。协查做的就是这件事——只用
字段比对，不猜、不推断、不调用 LLM，每条结论都指向具体文件的某个字段。

## 什么时候用这个 Skill

用户出现下面这类诉求时加载：

- 「查一下这些 Agent 任务是不是真的做完了」「有没有伪造的 done」
- 「谁越权领了不该领的卡」「有没有人领了自己没有的仓」
- 「哪些卡派出去没人接」「有任务卡住了但没人发现吗」
- 「hive 仓库的协作合规性检查」「Agent 执行审计」「出个查账报告」
- 交接、复盘、评审前，需要一份可复核的协作证据清单

不适用：需要推断意图、评价代码质量、判断实现方案好坏——那些不是字段事实。

## 输入契约

**只读快照目录，不连 hive.py、不连 Git 远程、不连 Buzz、不需要网络。**

```text
<snapshot>/
├── tasks/T-*.md          必需  任务卡（Markdown + YAML frontmatter）
├── claims/T-*.json       必需  领取租约（取自 claim/<task> 分支）
├── results/T-*.json      可选  执行结果（取自 res/<task> 分支或 main 的 results/）
└── agents/<agent>.json   可选  Agent 配置
```

`tasks/` 与 `claims/` 缺一不可：缺 `claims/` 时「没有租约」与「没导出租约」
无法区分，工具会以退出码 2 拒绝出结论，而不是静默判为合规。

### 怎么导出快照

在协调仓库根目录执行（三类分支都要拉下来，否则会误判成缺失）：

```bash
snap=/tmp/hive-snapshot && mkdir -p "$snap"/{tasks,claims,results,agents}
cp tasks/*.md          "$snap/tasks/"
cp results/*.json      "$snap/results/" 2>/dev/null
cp agents/*.json       "$snap/agents/"  2>/dev/null

git fetch origin '+refs/heads/claim/*:refs/remotes/origin/claim/*' \
                 '+refs/heads/res/*:refs/remotes/origin/res/*'
for ref in $(git for-each-ref --format='%(refname:short)' | grep -E '^origin/(claim|res)/'); do
  tid=${ref##*/}
  case "$ref" in
    */claim/*) git show "$ref:claims/$tid.json"  > "$snap/claims/$tid.json"  2>/dev/null ;;
    */res/*)   git show "$ref:results/$tid.json" > "$snap/results/$tid.json" 2>/dev/null ;;
  esac
done
```

**关键前提**：hive 的 `cmd_close` 在关闭任务时会删除 `claim/<tid>` 与
`res/<tid>` 分支，并把结果归档到 `results/<tid>.json`。所以已关闭的卡没有
租约文件是正常终态，不是伪造。协查按「归档感知」口径处理这一点，见下文。

### 字段契约（hive 0.16.10）

审计只认这些字段，多一个不猜、少一个就报：

| 类别 | 必需字段 | 参与判定的字段 |
| --- | --- | --- |
| 任务卡 | `id` `title` `repo` `state` `created` | `owner` `needs` `dispatched_to` `dispatched_at` `accepted_at` `lease_minutes` |
| 租约 | `task` `agent` `claimed_at` `lease_until` | `lease_id` `fence` |
| 结果 | `task` `status` `finished_at` | `started_at` `agent` |
| Agent 配置 | `name` `repos` | `abilities` `capabilities` |

三个容易踩错的地方，规则按 hive 源码对齐，不按直觉：

1. `repos` 是**字典**（仓库名 → 本地路径），不是数组。派发时 hive 判的是
   `repo not in (a.get("repos") or {})`。
2. 能力是 `abilities ∪ capabilities` 的并集。只看 `capabilities` 会把
   `abilities: [code]` 的机器误判成越权。
3. `state` 合法取值是 `ready / assigned / running / needs_review / conflict /
   blocked / done / closed / shelved`；`closed` 是 `cmd_close(done=False)` 写的。

## 处理逻辑

三条规则，与 `scripts/rules.py` 一一对应。

### 规则 1 · 触发完整性

回答「这张卡的完成声称，有没有凭据」：

| 检查 | 异常 | 判定 |
| --- | --- | --- |
| `state=done` 但没有 `results/T-*.json` | `missing_result` | error |
| `state=done`、无结果，但关闭记录写明「无结果（未提交 res 分支）」 | `missing_result` | warning（人工认定，仍报） |
| `state=done`、无结果、关闭记录却称 `结果 status=done` | `missing_result` | error（声称与归档不符） |
| `state=done`、无 `claims/`，且**没有任何关闭记录** | `missing_claim` | error |
| 租约 `agent` ≠ 卡面 `dispatched_to`/`owner` | `claim_owner_mismatch` | error |
| `accepted_at`/`claimed_at`/`started_at` 早于 `created` | `impossible_timestamp` | error |
| `lease_until` 早于 `claimed_at`，或 `finished_at` 早于 `started_at` | `impossible_timestamp` | error |
| `assigned`/`running` 的卡租约已过期 | `stale_lease` | error |

**为什么 `done` 缺 claim 不一律报错**：hive 关闭任务时会主动删除 claim 分支。
所以「done 且缺 claim」只有在**连关闭记录都没有**时才报——那才是凭空出现的
完成声称（真实现场：T-0167 由 `assigned` 直接改成 `done`，无结果、无关闭记录）。

按题面字面口径（done 就必须有 claim）复核时，加 `--profile strict`。
两条口径下「不报」的每一项都会写进 `exemptions`，带证据行号，不是静默放过。

时间比较默认留 **300 秒时钟容差**（不同机器的秒级偏差实测存在），
小于容差的「早于」不判矛盾，可用 `--skew-seconds` 调整。

### 规则 2 · 授权边界

回答「领这张卡的人，有没有资格」：

| 检查 | 异常 |
| --- | --- |
| 卡面 `repo` 不在领取者 `agents/<agent>.json` 的 `repos` 键里 | `unauthorized_agent`（字段 `repos`） |
| 卡面 `needs` 有一项不在 `abilities ∪ capabilities` 里 | `unauthorized_agent`（字段 `capabilities`） |
| 租约的 `agent` 找不到对应 `agents/<agent>.json` | `missing_agent_config` |

这条规则不是自造标准，是把 hive dispatch 的硬约束从「事前分派」延伸到
「事后验证」——派发时挡掉的人，事后也不该出现在租约里。

### 规则 3 · 静默失败

回答「有没有卡卡住了但没人知道」：

| 检查 | 异常 |
| --- | --- |
| `assigned`/`running` 超过 TTL，`claims/` 与 `results/` 均无记录 | `orphaned_assignment` |
| `dispatch-mark` 已写 `dispatched_to`，超过接单窗口仍无 `accepted_at`、无租约、无结果 | `ignored_dispatch` |

TTL 默认 60 分钟（对齐 `HIVE_DISPATCH_TTL_MINUTES`），接单窗口默认 60 分钟
（对齐 `DEFAULT_MANUAL_OFFER_MINUTES`）。可见 `--ttl-minutes` / `--offer-minutes`。

`ignored_dispatch` 必须覆盖 `state=ready`：hive 的 `dispatch-mark` 只写
`dispatched_to` 和 `dispatched_at`，**不改 state**，只盯 `assigned` 会漏掉这类。

### 规则 4 · 结构漂移

回答「这份快照还是我认识的那个 hive 吗」：

| 检查 | 异常 | 级别 |
| --- | --- | --- |
| 缺必需字段（如没有 `repo`） | `schema_mismatch` | error |
| `state` 取值不在合法集合内 | `schema_mismatch` | error |
| `repos` 不是字典 / 能力不是列表 | `schema_mismatch` | error |
| 出现契约外字段 | `schema_mismatch` | warning |
| 用了已知扩展字段（如 `allow_empty_diff`） | `schema_mismatch` | warning，措辞说明其真实语义 |

hive 在活跃开发中，字段会变。协查不对未知字段做猜测，而是把「不认识」本身
报出来：**宁可多报一个不认识，不能少报一个有问题**。这是审计工具最重要的品质。

## 输出契约

默认写到 `<snapshot>/_audit/`，可用 `-o` 改。

### `audit_result.json`

```json
{
  "tool": "hiveaudit",
  "version": "1.0.0",
  "contract": "hive-0.16.10",
  "profile": "archive",
  "snapshot": "forged_trigger",
  "as_of": "2026-11-21T12:00:00Z",
  "as_of_source": "snapshot_max",
  "thresholds": {"ttl_minutes": 60, "offer_minutes": 60, "skew_seconds": 300},
  "summary": {
    "tasks": 4, "claims": 2, "results": 2, "agents": 2,
    "total": 5, "error": 5, "warning": 0,
    "by_type": {"missing_claim": 1, "missing_result": 2},
    "by_rule": {"触发完整性": 5}
  },
  "verdict": "fail",
  "input_warnings": [],
  "exemptions": [
    {"task_id": "T-2003", "check": "missing_claim",
     "reason": "hive cmd_close 关闭时删除 claim/<task> 分支；卡面有关闭记录，缺租约属正常终态",
     "evidence_path": "tasks/T-2003.md", "evidence_line": 17}
  ],
  "rules": [{"rule": "触发完整性", "types": ["missing_claim"], "hits": 5}],
  "anomalies": [
    {
      "task_id": "T-2001",
      "anomaly": "missing_claim",
      "rule": "触发完整性",
      "severity": "error",
      "evidence_path": "tasks/T-2001.md",
      "evidence_field": "state",
      "detail": "任务卡 state=done，但 claims/T-2001.json 不存在，卡面也没有可识别的关闭记录：完成声称没有任何领取凭据，且无法归因于 hive 的关闭清理",
      "expected": {"claim": "claims/T-2001.json"},
      "actual": {"state": "done", "claim": null, "close_record": null}
    }
  ]
}
```

字段含义：

- `evidence_path` 相对快照根，`evidence_field` 是**具体字段名或 `body:<区块>`**，
  两者合起来能直接定位到那一行，评审不需要猜。
- `severity` 只有 `error` / `warning`；`verdict` 为 `pass` 当且仅当 error 为 0。
- `exemptions` 是「按口径不报」的清单。它不是漏报——每项都有理由和证据行号。
- `as_of` 默认取快照内最大时间戳，因此同一份快照永远得到同一结论，不随运行日漂移。

### `audit_report.md`

按异常类型分组，每条含结论、证据路径与字段、应有值与实有值。真实片段：

```markdown
## 授权边界（3 条）

### `T-3001` · `unauthorized_agent` · error

- 结论：租约持有人 win-only 未声明任务卡 needs 中的能力 gpu, python：越权领取
- 证据：`agents/win-only.json` 字段 `capabilities`
- 应有：`{"needs": ["gpu", "python"]}`
- 实有：`{"abilities": ["code", "windows"]}`
```

报告里不出现「可能」「疑似」「也许」这类措辞——要么有证据，要么不写。

## 运行条件

- Python 3.8+，**只用标准库**，无需 pip install。
- 无网络、无 hive 运行时、无 Buzz、无外部服务。
- 只读取快照目录，只写入输出目录（默认 `<snapshot>/_audit/`）。

```bash
python3 scripts/audit.py <snapshot>              # 审计并打印摘要
python3 scripts/audit.py <snapshot> -o out/      # 指定输出目录
python3 scripts/audit.py <snapshot> --strict     # 有 error 时退出码 1
python3 scripts/audit.py <snapshot> --profile strict   # 按 done 必须有 claim 的字面口径
python3 scripts/audit.py <snapshot> --now 2026-11-22T09:00:00+08:00
```

退出码：`0` 审计完成（有异常也是 0，结论在报告里）；`1` `--strict` 且有 error；
`2` 输入不可用（缺 `tasks/`/`claims/`、路径不存在、参数非法）。

## 自验

```bash
bash tests/run_audit.sh
```

对四组 mock 快照（`happy_path` / `forged_trigger` / `unauthorized` /
`schema_drift`）加一组**真实 hive 仓库切片** `real_hive_slice` 跑 28 项断言：
正常链路零误报、三组对抗样本全部命中、真实切片里 4 张问题卡各自命中预期异常、
缺 `claims/` 以退出码 2 拒绝、空任务集不崩溃。解压即可复现。

`real_hive_slice` 摘自真实协调仓库（hive 0.16.10），不是为跑通而构造的样本：

| 任务卡 | 真实现象 | 期望异常 |
| --- | --- | --- |
| `T-0167` | 卡面从 `assigned` 直接改成 `done`，无结果、无关闭记录 | `missing_claim` |
| `T-0196` | 租约持有人 `deepseek-win`，卡面 owner 是 `workbuddyai-linux` | `claim_owner_mismatch` |
| `T-0196` / `T-0211` | 领取者只声明了 `code/docs/verify`，卡要求 `python`/`pytest` | `unauthorized_agent` |
| `T-0318` | `close` 归档了结果，后续 `reopen` 把它删了 | `missing_result` |
| `T-0001` | 正常关闭，claim 分支已按设计删除 | **豁免**，不报错 |

## 边界与失败处理

| 情况 | 行为 |
| --- | --- |
| 缺 `tasks/` 或 `claims/` | 退出码 2，明确说明「无法区分没有租约与未导出租约」，**不出结论** |
| 缺 `results/` 或 `agents/` | 正常出报告，但在 `input_warnings` 声明「零异常」结论不成立 |
| 空任务集 | 空报告 + 退出码 0，不崩溃 |
| 单张卡 frontmatter 坏了 | 该卡记 `schema_mismatch`，其余卡照常审计 |
| 未知字段 / 未知状态 | 报 `schema_mismatch`，不猜语义、不静默丢 |
| 时间戳无法解析 | 该条时间检查跳过，不臆造顺序 |
| 快照内无任何时间戳 | 跳过规则 3（TTL 判定无依据），不硬判 |

## 已知局限

- 只审「快照里有的东西」。分支没导出、结果没归档，都会被如实报成缺失——
  这是设计选择：审计工具应当暴露证据缺口，而不是替它补全。
- 不判断代码质量、不评价实现方案，也不推断 Agent 的主观意图。
- 字段契约锚定 hive 0.16.10。hive 升级后若字段变化，会以 `schema_mismatch`
  明确报出，而不是静默错判——届时按报告里的「不认识」清单更新
  `scripts/_contract.py` 的白名单即可。
