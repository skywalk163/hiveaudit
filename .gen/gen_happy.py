# -*- coding: utf-8 -*-
"""happy_path：正常链路，审计应零异常。

覆盖三种真实形态：
  T-1001 在飞卡（assigned + 有效租约）
  T-1002 正常关闭（结果已归档、claim 分支已随 close 删除、正文有关闭记录）
  T-1003 待办卡（ready，从未派发）
"""
from base import agent, card, claim, result, write

S = "happy_path"

write(S, "agents/raccoon-win.json",
      agent("raccoon-win", ["light", "hive"], ["code", "docs", "verify"],
            ["windows", "gui"]))
write(S, "agents/fb98-verify.json",
      agent("fb98-verify", ["light"], ["verify"], ["freebsd", "posix"]))

# 1) 在飞卡：已领取，租约覆盖审计时刻
write(S, "tasks/T-1001.md", card(
    "T-1001", "把留言面板的搜索改成前缀匹配", "light", "assigned",
    owner="raccoon-win", needs=["code"], dispatched_to="raccoon-win",
    dispatched_at="2026-11-20T09:05:00+08:00",
    accepted_at="2026-11-20T09:06:00+08:00",
    body="接收自 dispatch 的正常在飞卡。"), False)
write(S, "claims/T-1001.json", claim(
    "T-1001", "raccoon-win", "2026-11-20T09:06:00+08:00",
    "2026-11-20T12:06:00+08:00"))

# 2) 正常关闭：claim 分支已删，结果归档留存，正文有关闭记录
write(S, "tasks/T-1002.md", card(
    "T-1002", "修复 CI 在 FreeBSD 上的时区依赖", "light", "done",
    owner="fb98-verify", needs=["verify"], created="2026-11-20T09:00:00+08:00",
    body="修复时区依赖。\n\n---\n\n"
         "**完成关闭（2026-11-20T10:40:00+08:00）**：已合入 main。\n\n"
         "> 现场：原状态 assigned；owner fb98-verify；结果 status=done"), False)
write(S, "results/T-1002.json", result(
    "T-1002", "fb98-verify", started="2026-11-20T09:10:00+08:00",
    finished="2026-11-20T10:30:00+08:00"))

# 3) 待办卡：从未派发，不构成静默失败
write(S, "tasks/T-1003.md", card(
    "T-1003", "给看板加一张异常分布图", "light", "ready", needs=["code"],
    created="2026-11-20T10:00:00+08:00", body="尚未派发的待办卡。"), False)

print("happy_path: 3 tasks / 1 claim / 1 result / 2 agents")
