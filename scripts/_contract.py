#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hiveaudit 字段契约与共用工具。

契约来源：**运行中的 hive 0.16.10**（release.json commit 1d6202d2）hive.py：
    TASK_FIELDS           任务卡 frontmatter 白名单（含 project / series /
                          verify_requires / machine_requirements / manual）
    STATES                状态常量；cmd_close 另写入 closed
    cmd_take              租约 payload 字段
    cmd_result            结果 JSON 字段
    cmd_agent_add         Agent 配置字段
    dispatch 匹配          `repo not in (a.get("repos") or {})` 与 `needs - have`，
                          have = abilities ∪ capabilities
    cmd_close             **关闭时删除 claim/<tid> 与 res/<tid> 分支**，并把结果
                          归档到 results/<tid>.json，正文追加关闭记录

最后一条决定了审计口径：`done` 卡没有 claims/ 文件是 hive 的正常终态，不是伪造。
详见 references/design-notes.md「为什么不是『done 就必须有 claim』」。

这里只声明字段名与取值，不含业务判定；判定在 rules.py。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

VERSION = "1.0.0"
CONTRACT = "hive-0.16.10"

# ------------------------------------------------------------------ 字段契约 --

TASK_REQUIRED = ("id", "title", "repo", "state", "created")
TASK_KNOWN = (
    "id", "title", "repo", "base", "project", "series", "series_role",
    "state", "owner", "agent", "fresh", "manual",
    "priority", "needs", "paths", "locks", "verify", "depends_on",
    "lease_minutes", "timeout_minutes", "created", "retries", "max_retries",
    "dispatched_to", "dispatched_at", "accepted_at", "fence", "dispatch_miss",
    "archived", "archived_at", "shelved_at", "shelved_from", "shelve_reason",
    "complexity", "verify_requires", "machine_requirements",
)
# 不在 TASK_FIELDS 白名单、但 hive 代码里确实读取/写入的扩展字段。
# write_card 会保留所有非 TASK_FIELDS 且非下划线的键（hive.py:3546-3550），
# 所以这些字段能存活；单独列为「扩展字段」是为了不和真正的未知字段混为一谈。
TASK_EXTENSION = {
    "allow_empty_diff": "guard_result_head 据此放行零改动结果（hive.py:3233）",
    "exclusive": "hive.py 中未实现；T-0372 正文明确记录该字段没有被读取",
}

KNOWN_STATES = (
    "ready", "assigned", "running", "needs_review",
    "conflict", "blocked", "done", "closed", "shelved",
)
TERMINAL_STATES = ("done", "closed", "shelved", "needs_review", "conflict", "blocked")
IN_FLIGHT_STATES = ("assigned", "running")

CLAIM_REQUIRED = ("task", "agent", "claimed_at", "lease_until")
CLAIM_KNOWN = ("task", "agent", "claimed_at", "lease_until", "lease_id", "fence",
               "backend", "host")
RESULT_REQUIRED = ("task", "status", "finished_at")
# cmd_result 写出的主字段 + 后续补写/归档时追加的派生字段（hive 0.16.10 实测）。
RESULT_KNOWN = (
    "task", "agent", "status", "branch", "base", "mode", "head",
    "exit_code", "timed_out", "started_at", "finished_at", "duration_s",
    "verify", "summary", "error",
    "declared_paths", "changed_files", "out_of_paths",
    "lease_id", "fence", "lease", "pr",
    "failure_kind", "verify_env_errors",
    "note", "previous_attempt", "backfilled", "backfill_source",
    "adjudication", "human_verdict", "controller_review",
    "store_write_error", "store_write_repaired_at", "store_write_repaired_note",
)
AGENT_REQUIRED = ("name", "repos")
AGENT_KNOWN = ("name", "host", "command", "mode", "manual", "abilities",
               "capabilities", "repos", "launch", "worktrees", "max_concurrency",
               "created", "dispatchable", "accept_window_minutes")

# cmd_close 追加到卡面正文的关闭记录头。hive 0.16.10 实际出现过三种写法：
#   `**完成关闭（2026-11-30T00:20:00+08:00）**：…`     cmd_close(done=True)
#   `**关闭作废（2026-10-31T19:40:25+08:00）**：…`     cmd_close(done=False)
#   `**完成备注（2026-10-23T11:08:07+08:00）**：…`     早期版本/人工收尾
# 括号内不一定是标准 ISO（`2026-11-30，主控 ratify` 也出现过），所以不校验括号内容。
CLOSE_HEAD_RE = r"\*\*(?:完成关闭|关闭作废|完成备注)（[^）]*）\*\*"
# 关闭记录里「无结果」的原文措辞：
#   facts.append("无结果（未提交 res 分支）")            —— cmd_close 自动写入
CLOSE_NO_RESULT_RE = r"无结果（未提交 res 分支）"
# 关闭记录里写明结果状态的措辞：`结果 status=done` / `结果 verify 全绿`
CLOSE_RESULT_OK_RE = r"结果\s*(?:status=done|verify\s*全绿|已\s*done)"

# 固定顺序：同一输入必须得到逐字节相同的排序。
ANOMALY_ORDER = (
    "missing_claim", "claim_owner_mismatch", "stale_lease", "impossible_timestamp",
    "missing_result",
    "unauthorized_agent", "missing_agent_config",
    "orphaned_assignment", "ignored_dispatch",
    "schema_mismatch",
)
ANOMALY_TITLE = {
    "missing_claim": "声称完成但无任何领取凭据",
    "claim_owner_mismatch": "租约持有人与卡面执行者不一致",
    "stale_lease": "租约已失效仍挂在在飞卡上",
    "impossible_timestamp": "时间戳顺序自相矛盾",
    "missing_result": "声称完成但无执行结果",
    "unauthorized_agent": "领取者未声明任务卡要求的 repo / 能力",
    "missing_agent_config": "领取者没有 Agent 配置",
    "orphaned_assignment": "已分派超时且无租约、无结果",
    "ignored_dispatch": "已推送但从未接单",
    "schema_mismatch": "字段缺失、未知或状态取值不认识",
}
RULE_OF = {
    "missing_claim": "触发完整性",
    "claim_owner_mismatch": "触发完整性",
    "stale_lease": "触发完整性",
    "impossible_timestamp": "触发完整性",
    "missing_result": "触发完整性",
    "unauthorized_agent": "授权边界",
    "missing_agent_config": "授权边界",
    "orphaned_assignment": "静默失败",
    "ignored_dispatch": "静默失败",
    "schema_mismatch": "结构漂移",
}
# 结构漂移默认 warning：需要人确认字段口径；其余默认 error。
WARNING_TYPES = ("schema_mismatch",)
# 报告里禁止出现的模糊措辞；测试会扫描产物，保证「不写可能/疑似」可验证。
HEDGE_WORDS = ("可能", "疑似", "也许", "或许", "大概", "似乎", "推测")


class InputError(Exception):
    """输入不可用：退出码 2，绝不静默放行。"""


# ------------------------------------------------------------------ 解析工具 --

def unquote(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def scalar(v: str) -> Any:
    v = v.strip()
    if v in ("null", "~", "None"):
        return None
    if v == "true":
        return True
    if v == "false":
        return False
    return unquote(v)


def parse_frontmatter(path: str) -> Tuple[Dict[str, Any], Dict[str, int], str]:
    """按 hive parse_card 的口径解析 frontmatter，并记录每个字段的行号。

    返回 (字段字典, 字段->行号, 正文)。结构不合法抛 ValueError，由调用方转成
    schema_mismatch —— 一张坏卡不能打断整轮审计，也不能被静默跳过。
    """
    with open(path, "r", encoding="utf-8-sig") as fh:
        text = fh.read()
    if not text.startswith("---\n"):
        raise ValueError("缺少 frontmatter 起始标记 '---'")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise ValueError("frontmatter 没有结束标记 '---'")
    head, body = text[4:end], text[end + 5:]

    data: Dict[str, Any] = {}
    lines: Dict[str, int] = {}
    body_offset = text[:end + 5].count("\n") + 1
    key: Optional[str] = None
    for lineno, line in enumerate(head.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith("  - ") or line.startswith("- "):
            if key is None or not isinstance(data.get(key), list):
                raise ValueError("第 %d 行列表项没有归属: %r" % (lineno, line))
            data[key].append(unquote(line.split("- ", 1)[1]))
            continue
        if ":" not in line:
            raise ValueError("第 %d 行无法解析: %r" % (lineno, line))
        k, v = line.split(":", 1)
        k, v = k.strip(), v.strip()
        if not v:
            data[k], key = [], k
        elif v == "[]":
            data[k], key = [], None
        else:
            data[k], key = scalar(v), None
        lines[k] = lineno
    return data, lines, body


def body_line_of(text_path: str, pattern: str) -> Optional[int]:
    """在文件正文里找第一条匹配行的绝对行号，用于把证据指到关闭记录那一行。"""
    import re
    try:
        with open(text_path, "r", encoding="utf-8-sig") as fh:
            for i, line in enumerate(fh, 1):
                if re.search(pattern, line):
                    return i
    except OSError:
        return None
    return None


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def parse_time(value: Any) -> Optional[datetime]:
    """宽松解析 ISO8601；无时区按 UTC 处理，不猜本地时区。"""
    if not isinstance(value, str) or not value.strip():
        return None
    v = value.strip()
    if v.endswith("Z"):
        v = v[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def fmt_time(dt: Optional[datetime]) -> str:
    if dt is None:
        return ""
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def as_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def as_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).strip()


def rel(root: str, path: str) -> str:
    """证据路径一律相对快照根，评审可逐条点回具体文件。"""
    return os.path.relpath(path, root).replace(os.sep, "/")


# -------------------------------------------------------------------- 异常集 --

class Findings:
    """收集异常。同一 (task_id, anomaly, evidence_path, field) 只记一次。"""

    def __init__(self) -> None:
        self.items: List[Dict[str, Any]] = []
        self._seen = set()

    def add(self, task_id: str, anomaly: str, evidence_path: str,
            evidence_field: str, detail: str,
            expected: Optional[Dict[str, Any]] = None,
            actual: Optional[Dict[str, Any]] = None,
            severity: Optional[str] = None,
            evidence_line: Optional[int] = None) -> None:
        if anomaly not in ANOMALY_TITLE:
            raise AssertionError("未登记的异常类型: %r" % anomaly)
        key = (task_id, anomaly, evidence_path, evidence_field)
        if key in self._seen:
            return
        self._seen.add(key)
        sev = severity or ("warning" if anomaly in WARNING_TYPES else "error")
        item = {
            "task_id": task_id,
            "anomaly": anomaly,
            "rule": RULE_OF[anomaly],
            "severity": sev,
            "evidence_path": evidence_path,
            "evidence_field": evidence_field,
            "detail": detail,
            "expected": expected or {},
            "actual": actual or {},
        }
        if evidence_line:
            item["evidence_line"] = evidence_line
        self.items.append(item)

    def sorted(self) -> List[Dict[str, Any]]:
        rank = {name: i for i, name in enumerate(ANOMALY_ORDER)}
        return sorted(self.items, key=lambda a: (a["task_id"],
                                                 rank.get(a["anomaly"], 99),
                                                 a["evidence_path"],
                                                 a["evidence_field"]))
