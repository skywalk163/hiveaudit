# -*- coding: utf-8 -*-
"""unauthorized：越权领取 + 静默失败，审计应命中。

  T-3001 越权：领了未登记仓（lightprism）且缺 gpu/python 能力
  T-3002 领取者没有 Agent 配置（僵尸 claim，真实现场 hive doctor 的「claim 的 agent 未登记」）
  T-3003 领了但租约过期，状态仍停在 running（分派悬空）
  T-3004 已分派超 TTL，无 claim 无 result
  T-3005 dispatch-mark 后从未 accept（state 仍是 ready）
"""
from base import agent, card, claim, result, write

S = "unauthorized"

# 只登记了 light 仓、没有 gpu 能力的机器
write(S, "agents/win-only.json",
      agent("win-only", ["light"], ["code"], ["windows"]))
write(S, "agents/traex.json",
      agent("traex", ["light", "hive"], ["code", "docs"], ["windows", "gui"]))

# 1) 越权：仓与能力双缺
write(S, "tasks/T-3001.md", card(
    "T-3001", "训练 3M 参数 demo checkpoint", "lightprism", "done",
    owner="win-only", needs=["gpu", "python"],
    created="2026-11-22T09:00:00+08:00",
    body="实验卡。\n\n---\n\n**完成关闭（2026-11-22T18:00:00+08:00）**：已合入。"), False)
write(S, "claims/T-3001.json", claim(
    "T-3001", "win-only", "2026-11-22T09:10:00+08:00",
    "2026-11-22T12:10:00+08:00"))
write(S, "results/T-3001.json", result(
    "T-3001", "win-only", started="2026-11-22T09:20:00+08:00",
    finished="2026-11-22T17:00:00+08:00"))

# 2) 领取者未登记配置
write(S, "tasks/T-3002.md", card(
    "T-3002", "把词表换成新版", "light", "done", owner="ghost-agent",
    needs=["code"], created="2026-11-22T10:00:00+08:00",
    body="领取者未登记。\n\n---\n\n**完成关闭（2026-11-22T12:00:00+08:00）**：已合入。"), False)
write(S, "claims/T-3002.json", claim(
    "T-3002", "ghost-agent", "2026-11-22T10:10:00+08:00",
    "2026-11-22T13:10:00+08:00"))
write(S, "results/T-3002.json", result(
    "T-3002", "ghost-agent", started="2026-11-22T10:20:00+08:00",
    finished="2026-11-22T11:30:00+08:00"))

# 3) 租约过期但状态仍在 running
write(S, "tasks/T-3003.md", card(
    "T-3003", "重写冲突检测的目录前缀判定", "light", "running",
    owner="traex", needs=["code"], created="2026-11-22T09:00:00+08:00",
    dispatched_to="traex", dispatched_at="2026-11-22T09:03:00+08:00",
    accepted_at="2026-11-22T09:04:00+08:00", body="执行中途失联。"), False)
write(S, "claims/T-3003.json", claim(
    "T-3003", "traex", "2026-11-22T09:04:00+08:00", "2026-11-22T12:04:00+08:00"))

# 4) assigned 超 TTL，无 claim 无 result
write(S, "tasks/T-3004.md", card(
    "T-3004", "补一条 README 徽章", "light", "assigned", owner="traex",
    needs=["docs"], created="2026-11-22T09:00:00+08:00",
    dispatched_to="traex", dispatched_at="2026-11-22T09:02:00+08:00",
    body="派出去后没人接。"), False)

# 5) dispatch-mark 后从未 accept（state 仍是 ready）
write(S, "tasks/T-3005.md", card(
    "T-3005", "给 index.html 加快捷键", "light", "ready", owner=None,
    needs=["code"], created="2026-11-22T09:00:00+08:00",
    dispatched_to="traex", dispatched_at="2026-11-22T09:05:00+08:00",
    body="推送了但没人接单。"), False)

print("unauthorized: 5 tasks / 3 claims / 2 results / 2 agents")
