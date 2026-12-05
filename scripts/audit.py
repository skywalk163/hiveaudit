#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hiveaudit —— 对 hive 协调仓库快照做确定性审计。

只读快照目录里的四类文件，不 import hive.py、不连 Git 远程、不连 Buzz、不联网：

    <snapshot>/tasks/T-*.md        任务卡（Markdown + frontmatter）
    <snapshot>/claims/T-*.json     领取租约（来自 claim/<task> 分支）
    <snapshot>/results/T-*.json    执行结果（来自 res/<task> 分支）
    <snapshot>/agents/<agent>.json Agent 配置（repos / abilities / capabilities）

同一条输入永远得到同一份结论：判定只用字段比较，不调用 LLM，不含随机数；
as-of 时刻默认取快照内最大时间戳（可用 --now 覆盖），不读当前时钟。

用法：
    python3 scripts/audit.py <snapshot> [-o out_dir] [--now ISO]
                            [--ttl-minutes 60] [--offer-minutes 60]
                            [--strict] [--quiet]

退出码：
    0  审计完成（默认口径：有异常也返回 0，结论写在报告里）
    1  审计完成且 --strict 下发现 error 级异常
    2  输入不可用（缺 tasks/ 或 claims/、路径不存在、参数非法）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

from _contract import (  # noqa: F401
    AGENT_KNOWN, AGENT_REQUIRED, CLAIM_KNOWN, CLAIM_REQUIRED, CONTRACT,
    HEDGE_WORDS, KNOWN_STATES, RESULT_KNOWN, RESULT_REQUIRED, TASK_EXTENSION,
    TASK_KNOWN, TASK_REQUIRED, VERSION, WARNING_TYPES, Findings, InputError,
    as_str, fmt_time, load_json, parse_frontmatter, parse_time, rel,
)
from html_report import render as render_html
from rules import (
    DEFAULT_OFFER_MINUTES, DEFAULT_SKEW_SECONDS, DEFAULT_TTL_MINUTES, PROFILES,
    PROFILE_ARCHIVE,
    Exemptions, collect_timestamps, rule_authorization, rule_silent_failure,
    rule_trigger_integrity,
)

RULE_LABELS = (
    ("触发完整性", ("missing_claim", "claim_owner_mismatch", "stale_lease",
                   "impossible_timestamp", "missing_result")),
    ("授权边界", ("unauthorized_agent", "missing_agent_config")),
    ("静默失败", ("orphaned_assignment", "ignored_dispatch")),
    ("结构漂移", ("schema_mismatch",)),
)


# ------------------------------------------------------------------ 快照读取 --

class Snapshot:
    def __init__(self, root: str) -> None:
        self.root = os.path.abspath(root)
        if not os.path.isdir(self.root):
            raise InputError("快照目录不存在: %s" % root)
        # tasks/ 与 claims/ 缺一不可：claims/ 缺失时「没有租约」与「没导出租约」
        # 无法区分，任何结论都不可信，必须退出码 2 而不是静默通过。
        for must in ("tasks", "claims"):
            if not os.path.isdir(os.path.join(self.root, must)):
                raise InputError(
                    "快照缺少必需目录 %s/ —— 无法区分『没有租约』与『未导出租约』，"
                    "拒绝出结论。导出方法见 SKILL.md『输入契约』。" % must)
        self.warnings: List[str] = []
        for opt in ("results", "agents"):
            if not os.path.isdir(os.path.join(self.root, opt)):
                self.warnings.append(
                    "缺少 %s/ 目录：相关规则无法执行，『零异常』结论不成立" % opt)

    def glob(self, sub: str, suffix: str) -> List[str]:
        d = os.path.join(self.root, sub)
        if not os.path.isdir(d):
            return []
        return [os.path.join(d, f) for f in sorted(os.listdir(d))
                if f.endswith(suffix) and os.path.isfile(os.path.join(d, f))]


def _tid(path: str) -> str:
    return os.path.basename(path).rsplit(".", 1)[0]


def _check_schema(f: Findings, tid: str, data: Dict[str, Any], required,
                  known, rp: str, what: str,
                  extension: Optional[Dict[str, str]] = None) -> None:
    """必需字段缺失与契约外字段都报 schema_mismatch，绝不猜测语义。

    `extension` 是「不在白名单但 hive 代码确实读取」的已知扩展字段：命中也报，
    但措辞说明它的真实语义，不把已知行为说成未知漂移。
    """
    missing = [k for k in required if k not in data or data[k] in ("", [])]
    if missing:
        # 缺必需字段是硬失败：hive doctor 同样把「没填 repo」判 error，
        # 这种卡连派发都无法完成，不能降级成提示。
        f.add(tid, "schema_mismatch", rp, missing[0], severity="error",
              detail="%s缺必需字段：%s（契约 %s 的白名单字段）。缺这些字段的卡"
                     "无法参与派发与审计比对" % (what, ", ".join(missing), CONTRACT),
              expected={"required": list(required)})
    ext = extension or {}
    for key in sorted(data):
        if key in known:
            continue
        if key in ext:
            f.add(tid, "schema_mismatch", rp, key, severity="warning",
                  detail="%s使用了未进 TASK_FIELDS 白名单的扩展字段 %s（%s）："
                         "hive 会原样保留，但字段语义不在任务卡契约内"
                         % (what, key, ext[key]),
                  expected={"known": list(known),
                            "extension": {key: ext[key]}},
                  actual={"unknown": [key]})
        else:
            f.add(tid, "schema_mismatch", rp, key, severity="warning",
                  detail="%s出现契约外字段 %s：hive 会原样保留该键，但审计不猜测其"
                         "语义，请核对它是否属于更新版本的 hive" % (what, key),
                  expected={"known": list(known)}, actual={"unknown": [key]})


def load_tasks(snap: Snapshot, f: Findings) -> Dict[str, Dict[str, Any]]:
    tasks: Dict[str, Dict[str, Any]] = {}
    for path in snap.glob("tasks", ".md"):
        rp, tid = rel(snap.root, path), _tid(path)
        try:
            data, lines, _body = parse_frontmatter(path)
        except (ValueError, OSError, UnicodeDecodeError) as exc:
            f.add(tid, "schema_mismatch", rp, "frontmatter",
                  "任务卡无法解析：%s" % exc)
            continue
        _check_schema(f, tid, data, TASK_REQUIRED, TASK_KNOWN, rp, "任务卡",
                      TASK_EXTENSION)
        if as_str(data.get("id")) and as_str(data["id"]) != tid:
            f.add(tid, "schema_mismatch", rp, "id",
                  "frontmatter id 与文件名不一致",
                  expected={"id": tid}, actual={"id": as_str(data["id"])})
        state = as_str(data.get("state"))
        if state and state not in KNOWN_STATES:
            # 状态决定这张卡该被哪条规则处理；取值不认识就无法归类，按 error 报。
            f.add(tid, "schema_mismatch", rp, "state", severity="error",
                  detail="状态取值 %r 不在 hive STATES 内，无法判定该走哪条审计规则"
                         % state,
                  expected={"known": list(KNOWN_STATES)}, actual={"state": state})
        data["_path"], data["_file"], data["_lines"] = rp, path, lines
        tasks[tid] = data
    return tasks


def load_claims(snap: Snapshot, f: Findings) -> Dict[str, Dict[str, Any]]:
    claims: Dict[str, Dict[str, Any]] = {}
    for path in snap.glob("claims", ".json"):
        rp, tid = rel(snap.root, path), _tid(path)
        try:
            data = load_json(path)
        except (ValueError, OSError, UnicodeDecodeError) as exc:
            f.add(tid, "schema_mismatch", rp, "json", "租约不是合法 JSON：%s" % exc)
            continue
        if not isinstance(data, dict):
            f.add(tid, "schema_mismatch", rp, "json", "租约顶层不是对象")
            continue
        _check_schema(f, tid, data, CLAIM_REQUIRED, CLAIM_KNOWN, rp, "租约")
        if as_str(data.get("task")) and as_str(data["task"]) != tid:
            f.add(tid, "schema_mismatch", rp, "task",
                  "租约 task 字段与文件名不一致",
                  expected={"task": tid}, actual={"task": as_str(data["task"])})
        data["_path"] = rp
        claims[tid] = data
    return claims


def load_results(snap: Snapshot, f: Findings) -> Dict[str, Dict[str, Any]]:
    results: Dict[str, Dict[str, Any]] = {}
    for path in snap.glob("results", ".json"):
        rp, tid = rel(snap.root, path), _tid(path)
        try:
            data = load_json(path)
        except (ValueError, OSError, UnicodeDecodeError) as exc:
            f.add(tid, "schema_mismatch", rp, "json", "结果不是合法 JSON：%s" % exc)
            continue
        if not isinstance(data, dict):
            f.add(tid, "schema_mismatch", rp, "json", "结果顶层不是对象")
            continue
        _check_schema(f, tid, data, RESULT_REQUIRED, RESULT_KNOWN, rp, "结果")
        data["_path"] = rp
        results[tid] = data
    return results


def load_agents(snap: Snapshot, f: Findings) -> Dict[str, Dict[str, Any]]:
    agents: Dict[str, Dict[str, Any]] = {}
    for path in snap.glob("agents", ".json"):
        rp, name = rel(snap.root, path), _tid(path)
        try:
            data = load_json(path)
        except (ValueError, OSError, UnicodeDecodeError) as exc:
            f.add(name, "schema_mismatch", rp, "json", "Agent 配置不是合法 JSON：%s" % exc)
            continue
        if not isinstance(data, dict):
            f.add(name, "schema_mismatch", rp, "json", "Agent 配置顶层不是对象")
            continue
        _check_schema(f, name, data, AGENT_REQUIRED, AGENT_KNOWN, rp, "Agent 配置")
        repos = data.get("repos")
        if repos is not None and not isinstance(repos, dict):
            f.add(name, "schema_mismatch", rp, "repos", severity="error",
                  detail="repos 不是字典：hive dispatch 按 `repo not in "
                         "(a.repos or {})` 判定，数组形态会让授权校验恒不成立",
                  expected={"type": "object"},
                  actual={"type": type(repos).__name__})
        for key in ("abilities", "capabilities"):
            if key in data and not isinstance(data[key], list):
                f.add(name, "schema_mismatch", rp, key, severity="error",
                      detail="%s 不是列表，无法参与能力比对" % key,
                      expected={"type": "array"},
                      actual={"type": type(data[key]).__name__})
        data["_path"] = rp
        agents[name] = data
    return agents


# ------------------------------------------------------------------ 报告渲染 --

def _cell(v: Any) -> str:
    s = as_str(v).replace("|", "\\|").replace("\n", " ")
    return s or "—"


def render_markdown(result: Dict[str, Any]) -> str:
    lines: List[str] = []
    a = lines.append
    s = result["summary"]
    a("# 协查（hiveaudit）审计报告")
    a("")
    a("- 快照：`%s`" % result["snapshot"])
    a("- 字段契约：`%s`（任务卡 / 租约 / 结果 / Agent 配置四类字段白名单）"
      % result["contract"])
    a("- 审计时刻（as-of）：`%s`（来源 %s）"
      % (result["as_of"] or "快照内无可用时间戳", result["as_of_source"]))
    a("- 判定方式：确定性字段比对，不调用 LLM，不读当前时钟")
    a("- 结论：**%s** —— %d 条异常（error %d / warning %d）；"
      "扫描任务卡 %d 张、租约 %d 份、结果 %d 份、Agent 配置 %d 份"
      % (result["verdict"], s["total"], s["error"], s["warning"],
         s["tasks"], s["claims"], s["results"], s["agents"]))
    a("")
    a("## 规则覆盖")
    a("")
    a("| 规则 | 异常类型 | 命中数 |")
    a("| --- | --- | --- |")
    for rule, enums in RULE_LABELS:
        a("| %s | %s | %d |"
          % (rule, " ".join("`%s`" % e for e in enums),
             result["by_rule"].get(rule, 0)))
    a("")

    if result["input_warnings"]:
        a("## 输入提示")
        a("")
        for w in result["input_warnings"]:
            a("- %s" % w)
        a("")

    if not result["anomalies"]:
        a("## 结论")
        a("")
        a("本次快照未发现任何异常：所有 `state=done` 的任务卡都有对应租约与结果；"
          "每份租约的持有人都在 `agents/` 中登记了任务卡要求的仓与全部能力；"
          "没有超时未领取的分派。")
        a("")
        return "\n".join(lines)

    for rule, _enums in RULE_LABELS:
        group = [x for x in result["anomalies"] if x["rule"] == rule]
        if not group:
            continue
        a("## %s（%d 条）" % (rule, len(group)))
        a("")
        for x in group:
            a("### `%s` · `%s` · %s" % (x["task_id"], x["anomaly"], x["severity"]))
            a("")
            a("- 结论：%s" % x["detail"])
            a("- 证据：`%s` 字段 `%s`" % (x["evidence_path"], x["evidence_field"]))
            if x["expected"]:
                a("- 应有：`%s`" % json.dumps(x["expected"], ensure_ascii=False,
                                              sort_keys=True))
            if x["actual"]:
                a("- 实有：`%s`" % json.dumps(x["actual"], ensure_ascii=False,
                                              sort_keys=True))
            a("")

    a("## 证据清单")
    a("")
    a("| 任务卡 | 异常 | 级别 | 证据文件 | 字段 |")
    a("| --- | --- | --- | --- | --- |")
    for x in result["anomalies"]:
        a("| %s | `%s` | %s | `%s` | `%s` |"
          % (_cell(x["task_id"]), x["anomaly"], x["severity"],
             x["evidence_path"], x["evidence_field"]))
    a("")
    return "\n".join(lines)


# ---------------------------------------------------------------------- 主流程 --

def run(snapshot_arg: str, out_dir: Optional[str] = None, now: Optional[str] = None,
        ttl_minutes: int = DEFAULT_TTL_MINUTES,
        offer_minutes: int = DEFAULT_OFFER_MINUTES,
        quiet: bool = False,
        profile: str = PROFILE_ARCHIVE,
        skew_seconds: int = DEFAULT_SKEW_SECONDS,
        html_path: Optional[str] = None,
        html_cmd: str = "") -> Tuple[int, Dict[str, Any]]:
    """执行一次审计，返回 (退出码, 结果字典)。供 CLI 与测试共用。

    profile=archive（默认）认 hive 关闭时的分支清理，缺少租约但卡面有关闭记录的
    done 卡不报；profile=strict 按「done 就必须有 claim」的字面口径一律报出。
    """
    if profile not in PROFILES:
        sys.stderr.write("[hiveaudit] 未知 profile：%s（可选 %s）\n"
                         % (profile, " / ".join(PROFILES)))
        return 2, {"error": "bad profile"}
    f = Findings()
    try:
        snap = Snapshot(snapshot_arg)
        tasks = load_tasks(snap, f)
        claims = load_claims(snap, f)
        results = load_results(snap, f)
        agents = load_agents(snap, f)
    except InputError as exc:
        sys.stderr.write("[hiveaudit] 输入不可用：%s\n" % exc)
        return 2, {"error": str(exc)}

    if now:
        as_of = parse_time(now)
        if as_of is None:
            sys.stderr.write("[hiveaudit] --now 不是合法 ISO8601：%s\n" % now)
            return 2, {"error": "bad --now"}
        now_source = "cli"
    else:
        stamps = collect_timestamps(tasks, claims, results)
        as_of = max(stamps) if stamps else None
        now_source = "snapshot_max" if as_of else "none"

    ex = Exemptions()
    rule_trigger_integrity(tasks, claims, results, f, as_of, ex, profile,
                           skew_seconds)
    rule_authorization(tasks, claims, agents, f)
    rule_silent_failure(tasks, claims, results, f, as_of,
                        ttl_minutes, offer_minutes)

    anomalies = f.sorted()
    by_type: Dict[str, int] = {}
    by_rule: Dict[str, int] = {}
    for x in anomalies:
        by_type[x["anomaly"]] = by_type.get(x["anomaly"], 0) + 1
        by_rule[x["rule"]] = by_rule.get(x["rule"], 0) + 1
    error = sum(1 for x in anomalies if x["severity"] == "error")

    result: Dict[str, Any] = {
        "tool": "hiveaudit",
        "version": VERSION,
        "contract": CONTRACT,
        "profile": profile,
        "snapshot": os.path.basename(os.path.abspath(snapshot_arg).rstrip(os.sep)),
        "as_of": fmt_time(as_of),
        "as_of_source": now_source,
        "thresholds": {"ttl_minutes": ttl_minutes, "offer_minutes": offer_minutes,
                       "skew_seconds": skew_seconds},
        "summary": {
            "tasks": len(tasks), "claims": len(claims),
            "results": len(results), "agents": len(agents),
            "total": len(anomalies), "error": error,
            "warning": len(anomalies) - error,
            "by_type": dict(sorted(by_type.items())),
            "by_rule": dict(sorted(by_rule.items())),
        },
        "verdict": "pass" if error == 0 else "fail",
        "input_warnings": list(snap.warnings),
        "exemptions": ex.sorted(),
        "by_rule": by_rule,
        "anomalies": anomalies,
    }
    result["rules"] = [{"rule": r, "types": list(t), "hits": by_rule.get(r, 0)}
                       for r, t in RULE_LABELS]

    html_written = ""
    out = out_dir or os.path.join(snap.root, "_audit")
    os.makedirs(out, exist_ok=True)
    json_path = os.path.join(out, "audit_result.json")
    md_path = os.path.join(out, "audit_report.md")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(render_markdown(result))
    # HTML 报告按需生成：--html 指定路径，或 --html auto 写到输出目录。
    if html_path:
        target = (os.path.join(out, "audit_report.html")
                  if html_path == "auto" else html_path)
        parent = os.path.dirname(os.path.abspath(target))
        os.makedirs(parent, exist_ok=True)
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(render_html(result, html_cmd))
        html_written = target

    if not quiet:
        print("[hiveaudit] %s | 快照 %s | 异常 %d（error %d / warning %d）| 卡 %d"
              % (result["verdict"], result["snapshot"], len(anomalies),
                 error, len(anomalies) - error, len(tasks)))
        for x in anomalies:
            print("  - [%s] %s %s @ %s#%s"
                  % (x["severity"], x["task_id"], x["anomaly"],
                     x["evidence_path"], x["evidence_field"]))
        for w in snap.warnings:
            print("  ! %s" % w)
        print("  机器可读：%s" % json_path)
        print("  人类可读：%s" % md_path)
        if html_written:
            print("  可视化：%s" % html_written)
    return 0, result


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="audit.py",
        description="对 hive 协调仓库快照做确定性审计（只读，不联网）。")
    ap.add_argument("snapshot", help="快照根目录，必须含 tasks/ 与 claims/")
    ap.add_argument("-o", "--out", default=None,
                    help="输出目录（默认 <snapshot>/_audit/）")
    ap.add_argument("--now", default=None,
                    help="审计时刻 ISO8601；默认取快照内最大时间戳以保证可复现")
    ap.add_argument("--ttl-minutes", type=int, default=DEFAULT_TTL_MINUTES,
                    help="assigned/running 悬空阈值，默认 %d" % DEFAULT_TTL_MINUTES)
    ap.add_argument("--offer-minutes", type=int, default=DEFAULT_OFFER_MINUTES,
                    help="dispatched 未接单阈值，默认 %d" % DEFAULT_OFFER_MINUTES)
    ap.add_argument("--skew-seconds", type=int, default=DEFAULT_SKEW_SECONDS,
                    help="时钟容差秒数，默认 %d；小于该值的『早于』不判矛盾"
                         % DEFAULT_SKEW_SECONDS)
    ap.add_argument("--profile", default=PROFILE_ARCHIVE, choices=list(PROFILES),
                    help="archive（默认）认 hive close 的分支清理；"
                         "strict 按 done 就必须有 claim 的字面口径")
    ap.add_argument("--strict", action="store_true",
                    help="存在 error 级异常时以退出码 1 结束")
    ap.add_argument("--html", default=None, metavar="PATH",
                    help="同时输出 HTML 报告；传 auto 写到输出目录的 "
                         "audit_report.html")
    ap.add_argument("--quiet", action="store_true", help="不打印摘要")
    args = ap.parse_args(argv)

    cmd_line = "python3 scripts/audit.py %s%s%s" % (
        args.snapshot,
        "" if args.profile == PROFILE_ARCHIVE else " --profile " + args.profile,
        "" if args.now is None else " --now " + args.now)
    code, result = run(args.snapshot, args.out, args.now,
                       args.ttl_minutes, args.offer_minutes, args.quiet,
                       args.profile, args.skew_seconds,
                       args.html, cmd_line)
    if code == 2:
        return code
    if args.strict and result["summary"]["error"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
