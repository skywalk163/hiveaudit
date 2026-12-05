# 协查（hiveaudit）

给 hive 协调仓库中的 Agent 协作查账：核对任务卡、领取租约、执行结果与
Agent 授权配置，输出可追溯到具体文件字段的审计证据。

**不连 hive.py、不连 Git 远程、不连 Buzz、不联网。** 只读一个快照目录，跑完给结论。

[![契约](https://img.shields.io/badge/contract-hive--0.16.10-blue)](#字段契约)
[![python](https://img.shields.io/badge/python-3.8%2B%20stdlib-3776ab)](#运行条件)
[![tests](https://img.shields.io/badge/tests-28%20passed-brightgreen)](tests/run_audit.sh)

- 运行环境：Python 3.8+，**只用标准库**
- 交付形态：Agent Skill 目录（`SKILL.md` 为唯一必需文件）
- 字段契约锚定：hive **0.16.10**

## 安装

```bash
# 方式 A：装成 Skill（推荐，装完即生效）
unzip hiveaudit.zip -d ~/.box-agent/skills/
cd ~/.box-agent/skills/hiveaudit && bash tests/run_audit.sh

# 方式 B：只当命令行工具
python3 scripts/audit.py <快照目录> --html auto
```

## 快速开始

```bash
# 1) 从协调仓库导出快照（四类文件都要）
snap=/tmp/hive-snapshot && mkdir -p "$snap"/{tasks,claims,results,agents}
cd <协调仓库> && cp tasks/*.md "$snap/tasks/" && cp results/*.json "$snap/results/" \
  && cp agents/*.json "$snap/agents/"
git fetch origin '+refs/heads/claim/*:refs/remotes/origin/claim/*' \
                 '+refs/heads/res/*:refs/remotes/origin/res/*'
for ref in $(git for-each-ref --format='%(refname:short)' | grep -E '^origin/(claim|res)/'); do
  tid=${ref##*/}
  case "$ref" in
    */claim/*) git show "$ref:claims/$tid.json"  > "$snap/claims/$tid.json"  2>/dev/null ;;
    */res/*)   git show "$ref:results/$tid.json" > "$snap/results/$tid.json" 2>/dev/null ;;
  esac
done

# 2) 审计
python3 scripts/audit.py "$snap" --html auto
```

产物落在 `<snap>/_audit/`：`audit_result.json`（机器可读）、`audit_report.md`、`audit_report.html`。

## 能查什么

四条规则，全部是字段比对，不调用 LLM：

| 规则 | 查的问题 | 异常类型 |
| --- | --- | --- |
| 触发完整性 | 完成声称有没有凭据 | `missing_claim` `missing_result` `claim_owner_mismatch` `impossible_timestamp` `stale_lease` |
| 授权边界 | 领卡的人有没有资格 | `unauthorized_agent` `missing_agent_config` |
| 静默失败 | 有没有卡卡住了没人知道 | `orphaned_assignment` `ignored_dispatch` |
| 结构漂移 | 快照还是熟悉的 hive 吗 | `schema_mismatch` |

两个口径细节：

1. **`done` 缺租约默认不报**——hive 的 `cmd_close` 关闭时会删掉 `claim/<tid>` 分支
   （`hive.py:2609-2611`），已关闭的卡没有租约文件属正常终态。要用题面
   「done 就必须有 claim」的字面口径，加 `--profile strict`。
2. **「不报」不等于漏报**——按口径豁免的每一项都写进 `audit_result.json` 的
   `exemptions`，带理由与证据行号。

## 适用范围

**直接可用**：hive 协调仓库，契约从运行中的 0.16.10 源码逐字段核出。

**需改造**：数据模型同构的「Git 当任务总线」多 Agent 系统——任务卡有状态机、领取有租约、
执行有产物、领取者有授权范围。迁移成本约半天到一天：必改 `scripts/_contract.py` 的字段表，
要改 `scripts/rules.py` 中硬编码的字段名（约 55 处）与 `scripts/audit.py` 的目录约定；
判定逻辑与报告渲染不用改。

**不适用**：不落盘的纯内存编排器（无固化物可审）、数据库当唯一真相的系统
（本工具刻意只读文件快照）、以及评价「做得对不对」的场景（只查凭据不评质量）。

## 目录结构

```text
hiveaudit/
├── SKILL.md              # 必需：frontmatter + 契约正文（给 AI 读）
├── README.md             # 本文件（给人读）
├── scripts/
│   ├── audit.py          # 入口：读快照、编排规则、渲染报告
│   ├── _contract.py      # 字段契约与解析工具（换项目主要改这里）
│   ├── rules.py          # 四条判定规则
│   └── html_report.py    # 静态 HTML 渲染
├── references/design-notes.md   # 为什么是确定性规则而非 LLM 推断
├── examples/             # 五组快照：正常/伪造/越权/结构漂移/真实切片
├── tests/run_audit.sh    # 28 项断言，一键复现
└── assets/sample_report.html    # 审计报告成品
```

## 自验

```bash
bash tests/run_audit.sh     # 28 项断言，无需安装依赖
```

覆盖：正常链路零误报、三组对抗样本全部命中、真实切片 4 张问题卡各自命中、
缺 `claims/` 退出码 2 拒绝出结论、空任务集不崩溃、`--strict` 退出码语义。

`examples/real_hive_slice/` 摘自真实协调仓库，非构造样本：

| 任务卡 | 真实现象 | 期望 |
| --- | --- | --- |
| `T-0167` | `assigned` 直接改成 `done`，无结果、无关闭记录 | `missing_claim` |
| `T-0196` | 租约持有人 `deepseek-win`，卡面 owner 是 `workbuddyai-linux` | `claim_owner_mismatch` |
| `T-0196`/`T-0211` | 领取者没声明卡要求的 `python`/`pytest` | `unauthorized_agent` |
| `T-0318` | `close` 归档的结果被后续 `reopen` 删掉 | `missing_result` |
| `T-0001` | 正常关闭，claim 分支已按设计删除 | **豁免**，不报错 |

## 已知局限

- 字段契约绑 hive 0.16.10；hive 升级后字段变了，会以 `schema_mismatch` 明确报出，
  不静默错判。按报告更新 `scripts/_contract.py` 即可。
- 字段名未配置化，换项目要改代码而非改配置。
- 只审快照里有的东西：分支没导出、结果没归档，都会如实报成缺失。
