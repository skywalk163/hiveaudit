# -*- coding: utf-8 -*-
"""forged_trigger：伪造触发样本，审计应命中。

每条都对应真实仓库里出现过的形态：
  T-2001 凭空 done：无 claim、无 result、无关闭记录（真实现场 T-0211 / T-0327 / T-0328）
  T-2002 领取早于建卡：时间线不可能（impossible_timestamp）
  T-2003 关闭记录声称结果 done，但归档结果缺失（真实现场 T-0318）
  T-2004 租约持有人与卡面执行者不是同一条链（真实现场 T-0196）
"""
from base import agent, card, claim, result, write

S = "forged_trigger"

write(S, "agents/raccoon-win.json",
      agent("raccoon-win", ["light"], ["code"], ["windows"]))
write(S, "agents/fb98-verify.json",
      agent("fb98-verify", ["light"], ["code"], ["freebsd"]))

# 1) 凭空 done：卡面被直接改成 done，没有任何执行痕迹
write(S, "tasks/T-2001.md", card(
    "T-2001", "把导入提示改成中文", "light", "done", owner="raccoon-win",
    needs=["code"], created="2026-11-21T09:00:00+08:00",
    body="卡面被直接改成 done，正文没有任何关闭记录。"), False)

# 2) 领取时间早于建卡时间
write(S, "tasks/T-2002.md", card(
    "T-2002", "回填历史任务卡的 needs 字段", "light", "done",
    owner="raccoon-win", needs=["code"], created="2026-11-21T10:00:00+08:00",
    body="领取时间早于建卡时间，时间线不成立。"), False)
write(S, "claims/T-2002.json", claim(
    "T-2002", "raccoon-win", "2026-11-20T08:00:00+08:00",
    "2026-11-20T11:00:00+08:00"))
write(S, "results/T-2002.json", result(
    "T-2002", "raccoon-win", started="2026-11-21T10:10:00+08:00",
    finished="2026-11-21T11:00:00+08:00"))

# 3) 关闭记录声称结果 done，归档结果却不存在
write(S, "tasks/T-2003.md", card(
    "T-2003", "把超时参数抽到配置", "light", "done", owner="raccoon-win",
    needs=["code"], created="2026-11-21T11:00:00+08:00",
    body="收口说明。\n\n---\n\n"
         "**完成关闭（2026-11-21T12:00:00+08:00）**：主控 ratify。\n\n"
         "> 现场：原状态 ready；owner （无主）；结果 status=done"), False)

# 4) 租约持有人与卡面执行者不一致
write(S, "tasks/T-2004.md", card(
    "T-2004", "补齐 doctor 的零改动告警", "light", "done",
    owner="fb98-verify", needs=["code"], created="2026-11-21T12:00:00+08:00",
    body="卡面 owner 与租约 agent 不一致。"), False)
write(S, "claims/T-2004.json", claim(
    "T-2004", "raccoon-win", "2026-11-21T12:10:00+08:00",
    "2026-11-21T15:10:00+08:00"))
write(S, "results/T-2004.json", result(
    "T-2004", "raccoon-win", started="2026-11-21T12:20:00+08:00",
    finished="2026-11-21T13:00:00+08:00"))

print("forged_trigger: 4 tasks / 2 claims / 2 results / 2 agents")
