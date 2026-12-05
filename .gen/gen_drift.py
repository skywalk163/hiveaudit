# -*- coding: utf-8 -*-
"""schema_drift：结构漂移样本，验证「宁可多报一个不认识」的失败模式。

  T-4001 状态取值不在 hive STATES 内
  T-4002 缺必需字段 repo + 带完全未知的字段
  broken-agent.json  repos 写成数组（hive 按字典判定，数组会让授权校验失效）
  T-4003 合法扩展字段 allow_empty_diff（hive 代码读取但不在 TASK_FIELDS）
"""
from base import agent, card, result, write

S = "schema_drift"

write(S, "agents/raccoon-win.json",
      agent("raccoon-win", ["light"], ["code"], ["windows"]))

# 1) 未登记状态
write(S, "tasks/T-4001.md", card(
    "T-4001", "状态被写成契约外的值", "light", "partially_done",
    owner="raccoon-win", needs=["code"], created="2026-11-23T09:00:00+08:00",
    body="状态取值不在 hive STATES 内。"), False)

# 2) 缺必需字段 + 未知字段
write(S, "tasks/T-4002.md",
      "---\n"
      "id: T-4002\n"
      "title: 缺 repo 且带未知字段\n"
      "state: ready\n"
      "created: 2026-11-23T10:00:00+08:00\n"
      "needs: []\n"
      "gpu_budget: 8\n"
      "---\n\n"
      "## 目的\n\n结构漂移样本：没有 repo 字段，且带了契约外的 gpu_budget。\n", False)

# 3) Agent 配置的 repos 写成数组
write(S, "agents/broken-agent.json",
      {"name": "broken-agent", "mode": "exec", "abilities": ["code"],
       "repos": ["light", "hive"]})

# 4) 合法扩展字段：不在 TASK_FIELDS，但 hive 的 guard_result_head 确实读取
write(S, "tasks/T-4003.md", card(
    "T-4003", "纯台账类卡，允许零改动", "light", "done",
    owner="raccoon-win", needs=["code"], created="2026-11-23T11:00:00+08:00",
    extra={"allow_empty_diff": "true"},
    body="登记项。\n\n---\n\n"
         "**完成关闭（2026-11-23T12:00:00+08:00）**：已登记。"), False)
write(S, "results/T-4003.json", result(
    "T-4003", "raccoon-win", started="2026-11-23T11:10:00+08:00",
    finished="2026-11-23T11:50:00+08:00"))

print("schema_drift: 3 tasks / 0 claims / 1 result / 2 agents")
