#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hiveaudit 规则引擎：三条硬规则，逐条对应 SKILL.md「处理逻辑」。

    规则 1  触发完整性   done 的完成声称必须有结果凭据；租约持有人与卡面指定执行者
                        一致；时间戳顺序不得自相矛盾
    规则 2  授权边界     租约持有人必须在 agents/<agent>.json 里声明了卡面 repo，
                        且 needs 的每一项都在 abilities ∪ capabilities 内
                        （与 hive dispatch 的硬规则同源）
    规则 3  静默失败     assigned/running 超 TTL 无租约无结果；ready 已 dispatch-mark
                        但超过接单窗口仍无 accepted_at

**为什么 done 卡缺 claim 不一律算异常（归档感知）**

hive 的 cmd_close（hive.py:2609-2611）在关闭任务时**主动删除** claim/<tid> 与
res/<tid> 两个分支，只把结果归档到 results/<tid>.json，并在卡面正文追加一条
`**完成关闭（…）**：… > 现场：…`。所以在真实快照里，done 卡没有 claims/ 文件
是 hive 的正常终态（本机仓库 498 张 done 卡只剩 3 个 claim 分支）。

因此默认 profile=archive 这样判：

    · 结果 关闭后仍归档在 results/  → done 卡缺结果，是真缺凭据（报 error）
    · 租约 关闭后被删除             → 有关闭记录即豁免，并**列进豁免清单**备查
    · 都没有、连关闭记录也没有      → 报 error（真正的无凭据完成声称）

profile=strict 放弃豁免，按「done 就必须有 claim」的字面口径判定。
豁免不是静默放行：每一条都写进 audit_result.json 的 exemptions，带证据行号。

规则只读已解析数据，不含随机数与当前时钟读取，同一份快照永远得到同一结论。
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from _contract import (
    CLOSE_HEAD_RE, CLOSE_NO_RESULT_RE, CLOSE_RESULT_OK_RE, IN_FLIGHT_STATES,
    Findings, as_str, body_line_of, fmt_time, parse_time,
)

# 与 hive 的 HIVE_DISPATCH_TTL_MINUTES 默认值一致。
DEFAULT_TTL_MINUTES = 60
# 与 hive 的 DEFAULT_MANUAL_OFFER_MINUTES 一致：非 exec 执行者的接单窗口。
DEFAULT_OFFER_MINUTES = 60
# 时钟容差：不同机器写卡与执行之间存在秒级偏差（实测有 46 秒的正例），
# 小于该阈值的「早于」不判为矛盾，避免把时钟漂移说成伪造。
DEFAULT_SKEW_SECONDS = 300

PROFILE_ARCHIVE = "archive"
PROFILE_STRICT = "strict"
PROFILES = (PROFILE_ARCHIVE, PROFILE_STRICT)


class Exemptions:
    """记录「按口径不报」的项，附带理由与证据。审计工具必须让豁免可复核。"""

    def __init__(self) -> None:
        self.items: List[Dict[str, Any]] = []

    def add(self, task_id: str, check: str, reason: str,
            evidence_path: str, evidence_line: Optional[int] = None) -> None:
        item = {"task_id": task_id, "check": check, "reason": reason,
                "evidence_path": evidence_path}
        if evidence_line:
            item["evidence_line"] = evidence_line
        self.items.append(item)

    def sorted(self) -> List[Dict[str, Any]]:
        return sorted(self.items, key=lambda x: (x["task_id"], x["check"]))


def collect_timestamps(tasks, claims, results) -> List[datetime]:
    """快照内所有可用时间戳，用于推导可复现的 as-of 时刻。"""
    out: List[datetime] = []
    for group in (tasks, claims, results):
        for data in group.values():
            for key in ("created", "dispatched_at", "accepted_at", "claimed_at",
                        "lease_until", "started_at", "finished_at"):
                dt = parse_time(data.get(key))
                if dt is not None:
                    out.append(dt)
    return out


def _line(path: Optional[str], pattern: str) -> Optional[int]:
    return body_line_of(path, pattern) if path else None


# ------------------------------------------------------------ 规则 1 触发完整性 --

def rule_trigger_integrity(tasks, claims, results, f: Findings,
                           as_of: Optional[datetime], ex: Exemptions,
                           profile: str = PROFILE_ARCHIVE,
                           skew_seconds: int = DEFAULT_SKEW_SECONDS) -> None:
    for tid in sorted(tasks):
        card = tasks[tid]
        state = as_str(card.get("state"))
        claim = claims.get(tid)
        res = results.get(tid)
        card_path = card["_path"]
        created = parse_time(card.get("created"))
        close_line = _line(card.get("_file"), CLOSE_HEAD_RE)

        if state == "done":
            _check_done_result(tid, card, res, f, ex, close_line)
            _check_done_claim(tid, card, claim, f, ex, close_line, profile)
        if claim is not None:
            _check_claim_owner(tid, card, claim, f)
        _check_ordering(tid, card, claim, res, f, created, skew_seconds)
        _check_stale_lease(tid, state, claim, f, as_of)


def _check_done_result(tid, card, res, f, ex, close_line) -> None:
    """done 必须有结果。结果在关闭后仍归档，所以这里不存在「正常缺失」。"""
    card_path = card["_path"]
    if res is not None:
        return
    file_ = card.get("_file")
    no_result_line = _line(file_, CLOSE_NO_RESULT_RE)
    asserts_result_line = _line(file_, CLOSE_RESULT_OK_RE)

    if close_line and no_result_line:
        # hive 自己写明「无结果（未提交 res 分支）」：有痕迹的人工认定。
        ex.add(tid, "missing_result",
               "关闭记录写明『无结果（未提交 res 分支）』，属人工认定的完成，"
               "无执行结果可核", card_path, no_result_line)
        return
    if close_line and asserts_result_line:
        f.add(tid, "missing_result", card_path, "body:关闭记录",
              evidence_line=asserts_result_line,
              detail="关闭记录声称结果已完成（`结果 status=done` / `verify 全绿`），"
                     "但 results/%s.json 不存在：完成声称与归档产物不符" % tid,
              expected={"result": "results/%s.json" % tid},
              actual={"state": "done", "result": None,
                      "close_record_line": asserts_result_line})
        return
    f.add(tid, "missing_result", card_path, "state",
          "任务卡 state=done，但 results/%s.json 不存在，卡面也没有关闭记录或"
          "关闭记录未说明结果：完成声称没有任何执行结果支撑" % tid,
          expected={"result": "results/%s.json" % tid},
          actual={"state": "done", "result": None,
                  "close_record": close_line})


def _check_done_claim(tid, card, claim, f, ex, close_line, profile) -> None:
    """done 缺 claim：archive 口径下有关闭记录即豁免，但仍列进豁免清单。"""
    if claim is not None:
        return
    card_path = card["_path"]
    if profile == PROFILE_ARCHIVE and close_line:
        ex.add(tid, "missing_claim",
               "hive cmd_close 关闭时删除 claim/<task> 分支；卡面有关闭记录，"
               "缺租约属正常终态", card_path, close_line)
        return
    f.add(tid, "missing_claim", card_path, "state",
          "任务卡 state=done，但 claims/%s.json 不存在，卡面也没有可识别的关闭记录："
          "完成声称没有任何领取凭据，且无法归因于 hive 的关闭清理" % tid,
          expected={"claim": "claims/%s.json" % tid},
          actual={"state": "done", "claim": None, "close_record": close_line})


def _check_claim_owner(tid, card, claim, f) -> None:
    holder = as_str(claim.get("agent"))
    declared = as_str(card.get("dispatched_to")) or as_str(card.get("owner"))
    if declared and holder and holder != declared:
        f.add(tid, "claim_owner_mismatch", claim["_path"], "agent",
              "租约持有人与卡面指定执行者不一致：卡面 dispatched_to/owner 为 %s，"
              "租约 agent 为 %s，claims/ 与 tasks/ 不是同一条链" % (declared, holder),
              expected={"agent": declared},
              actual={"agent": holder,
                      "dispatched_to": as_str(card.get("dispatched_to")),
                      "owner": as_str(card.get("owner"))})


def _check_ordering(tid, card, claim, res, f, created,
                    skew_seconds: int = DEFAULT_SKEW_SECONDS) -> None:
    """时间戳顺序检查。每条都单独取证据文件，不合并成一句含糊结论。"""
    claimed_at = parse_time(claim.get("claimed_at")) if claim else None
    lease_until = parse_time(claim.get("lease_until")) if claim else None
    accepted_at = parse_time(card.get("accepted_at"))
    started_at = parse_time(res.get("started_at")) if res else None
    finished_at = parse_time(res.get("finished_at")) if res else None
    claim_path = claim["_path"] if claim else ""
    res_path = res["_path"] if res else ""

    checks = (
        (created, accepted_at, card["_path"], "accepted_at",
         "accepted_at 早于任务卡 created：接单发生在卡存在之前"),
        (created, claimed_at, claim_path, "claimed_at",
         "claimed_at 早于任务卡 created：领取发生在卡存在之前"),
        (claimed_at, lease_until, claim_path, "lease_until",
         "lease_until 早于 claimed_at：租约在签出时就已过期"),
        (created, started_at, res_path, "started_at",
         "started_at 早于任务卡 created：执行开始于卡存在之前"),
        (created, finished_at, res_path, "finished_at",
         "finished_at 早于任务卡 created：结果产生于卡存在之前"),
        (claimed_at, finished_at, res_path, "finished_at",
         "finished_at 早于 claimed_at：结果早于领取，产出不可能来自这次租约"),
        (started_at, finished_at, res_path, "finished_at",
         "finished_at 早于 started_at：执行耗时为负"),
    )
    skew = timedelta(seconds=max(0, skew_seconds))
    for earlier, later, path, field, why in checks:
        if not (earlier and later and path) or later >= earlier - skew:
            continue
        f.add(tid, "impossible_timestamp", path, field,
              "%s（%s < %s）" % (why, fmt_time(later), fmt_time(earlier)),
              expected={field: ">= " + fmt_time(earlier)},
              actual={field: fmt_time(later)})


def _check_stale_lease(tid, state, claim, f, as_of) -> None:
    """只有「在飞」的卡才需要有效租约；终态卡的过期租约没有判定意义。"""
    if claim is None or as_of is None or state not in IN_FLIGHT_STATES:
        return
    lease_until = parse_time(claim.get("lease_until"))
    if lease_until and lease_until < as_of:
        f.add(tid, "stale_lease", claim["_path"], "lease_until",
              "任务卡处于 %s，租约在审计时刻已过期（%s < %s）：该卡仍被计为在飞，"
              "但没有任何有效租约覆盖它"
              % (state, fmt_time(lease_until), fmt_time(as_of)),
              expected={"lease_until": ">= " + fmt_time(as_of)},
              actual={"lease_until": fmt_time(lease_until), "state": state})


# ------------------------------------------------------------ 规则 2 授权边界 --

def agent_capabilities(agent: Dict[str, Any]) -> set:
    """与 hive dispatch 一致：abilities ∪ capabilities 合并成能力集合。"""
    out = set()
    for key in ("abilities", "capabilities"):
        val = agent.get(key) or []
        if isinstance(val, list):
            out |= {as_str(x) for x in val if as_str(x)}
    return out


def rule_authorization(tasks, claims, agents, f: Findings) -> None:
    for tid in sorted(claims):
        claim = claims[tid]
        card = tasks.get(tid)
        if card is None:
            continue  # 卡不在快照里：交给字段规则，不在这里猜测
        holder = as_str(claim.get("agent"))
        if not holder:
            continue
        agent = agents.get(holder)
        if agent is None:
            f.add(tid, "missing_agent_config", claim["_path"], "agent",
                  "租约持有人 %s 没有对应的 agents/%s.json：授权范围无法核对"
                  % (holder, holder),
                  expected={"config": "agents/%s.json" % holder},
                  actual={"agent": holder})
            continue

        repo = as_str(card.get("repo"))
        repos = agent.get("repos") if isinstance(agent.get("repos"), dict) else {}
        if repo and repo not in repos:
            f.add(tid, "unauthorized_agent", agent["_path"], "repos",
                  "租约持有人 %s 未在 repos 中登记任务卡所需的仓 %s：越权领取"
                  % (holder, repo),
                  expected={"repos": [repo]},
                  actual={"repos": sorted(repos.keys())})

        needs = card.get("needs") or []
        if isinstance(needs, str):
            needs = [needs]
        need_set = {as_str(n) for n in needs if as_str(n)}
        lack = sorted(need_set - agent_capabilities(agent))
        if lack:
            f.add(tid, "unauthorized_agent", agent["_path"], "capabilities",
                  "租约持有人 %s 未声明任务卡 needs 中的能力 %s：越权领取"
                  % (holder, ", ".join(lack)),
                  expected={"needs": sorted(need_set)},
                  actual={"abilities": sorted(agent_capabilities(agent))})


# ------------------------------------------------------------ 规则 3 静默失败 --

def rule_silent_failure(tasks, claims, results, f: Findings,
                        as_of: Optional[datetime],
                        ttl_minutes: int = DEFAULT_TTL_MINUTES,
                        offer_minutes: int = DEFAULT_OFFER_MINUTES) -> None:
    if as_of is None:
        return  # 快照内没有任何时间戳，TTL 结论一律不可靠
    ttl = timedelta(minutes=ttl_minutes)
    offer = timedelta(minutes=offer_minutes)

    for tid in sorted(tasks):
        card = tasks[tid]
        state = as_str(card.get("state"))
        if state not in ("ready", "assigned", "running"):
            continue
        if tid in claims or tid in results:
            continue
        created = parse_time(card.get("created"))
        dispatched_at = parse_time(card.get("dispatched_at"))
        start = max([d for d in (dispatched_at, created) if d], default=None)
        if start is None:
            continue

        if state in IN_FLIGHT_STATES:
            if as_of - start > ttl:
                f.add(tid, "orphaned_assignment", card["_path"], "state",
                      "任务卡处于 %s 超过 TTL(%d 分钟)，claims/ 与 results/ 均无记录："
                      "分派悬空，执行者既未领取也未交回" % (state, ttl_minutes),
                      expected={"claim_or_result":
                                "claims/%s.json 或 results/%s.json" % (tid, tid)},
                      actual={"state": state, "ttl_minutes": ttl_minutes,
                              "elapsed_minutes":
                                  int((as_of - start).total_seconds() // 60)})
            continue

        # state=ready 且已 dispatch-mark：hive 的 dispatch-mark 只写 dispatched_to、
        # 不改 state，所以「推送了没人接」只能靠 dispatched_at + accepted_at 判。
        dispatched_to = as_str(card.get("dispatched_to"))
        if dispatched_to and parse_time(card.get("accepted_at")) is None and dispatched_at:
            if as_of - dispatched_at > offer:
                f.add(tid, "ignored_dispatch", card["_path"], "dispatched_at",
                      "任务卡已推送给 %s，超过接单窗口(%d 分钟)仍无 accepted_at、"
                      "无租约、无结果：派单被忽略" % (dispatched_to, offer_minutes),
                      expected={"accepted_at": "set"},
                      actual={"dispatched_to": dispatched_to, "accepted_at": None,
                              "elapsed_minutes":
                                  int((as_of - dispatched_at).total_seconds() // 60)})
