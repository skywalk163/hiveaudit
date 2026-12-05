# -*- coding: utf-8 -*-
"""生成四组 mock 快照：happy_path / forged_trigger / unauthorized / schema_drift。

所有卡片字段名、状态取值、租约 payload、结果 JSON、Agent 配置形态都对齐
运行中的 hive 0.16.10（见 references/design-notes.md 的契约表）。
"""
import json
import os

ROOT = "/home/skywalk/dswork/hiveaudit/examples"


def card(tid, title, repo, state, owner=None, needs=None,
         created="2026-11-20T09:00:00+08:00", dispatched_to=None,
         dispatched_at=None, accepted_at=None, body="", extra=None,
         verify=None, paths=None):
    lines = ["---", "id: %s" % tid, "title: %s" % title, "repo: %s" % repo,
             "base: main", "state: %s" % state,
             "owner: %s" % (owner if owner else "null"), "agent: null",
             "priority: P1"]
    if needs:
        lines.append("needs:")
        for n in needs:
            lines.append("  - %s" % n)
    else:
        lines.append("needs: []")
    lines.append("paths:")
    for p in (paths or ["scripts/%s.py" % tid.lower()]):
        lines.append("  - %s" % p)
    lines.append("verify:")
    for v in (verify or ["python3 -m pytest -q tests/test_%s.py" % tid.lower()]):
        lines.append("  - %s" % v)
    lines.append("depends_on: []")
    lines.append("lease_minutes: 180")
    lines.append("timeout_minutes: 120")
    lines.append("created: %s" % created)
    if dispatched_to:
        lines.append("dispatched_to: %s" % dispatched_to)
    if dispatched_at:
        lines.append("dispatched_at: %s" % dispatched_at)
    if accepted_at:
        lines.append("accepted_at: %s" % accepted_at)
    for k, v in (extra or {}).items():
        lines.append("%s: %s" % (k, v))
    lines += ["---", "", "## 目的", "",
              body or "示例任务卡，用于 hiveaudit 的链路验证。"]
    return "\n".join(lines) + "\n"


def claim(tid, agent, claimed, until, fence=1):
    return {"task": tid, "agent": agent, "claimed_at": claimed,
            "lease_until": until, "lease_id": "%s-%s" % (tid.lower(), agent),
            "fence": fence, "backend": "git", "host": "%s-host" % agent}


def result(tid, agent, status="done", started="2026-11-20T09:10:00+08:00",
           finished="2026-11-20T10:05:00+08:00"):
    return {"task": tid, "agent": agent, "mode": "exec", "status": status,
            "branch": "task/%s" % tid, "base": "main", "head": "a" * 40,
            "exit_code": 0, "timed_out": False, "started_at": started,
            "finished_at": finished, "duration_s": 3300.0,
            "verify": [{"cmd": "python3 -m pytest -q tests/test_%s.py" % tid.lower(),
                        "code": 0, "tail": ["1 passed"]}],
            "summary": "verify 通过", "error": "",
            "declared_paths": ["scripts/%s.py" % tid.lower()],
            "changed_files": ["scripts/%s.py" % tid.lower()],
            "out_of_paths": []}


def agent(name, repos, abilities, caps):
    return {"name": name, "host": "%s-host" % name, "command": "", "mode": "exec",
            "manual": False, "abilities": abilities, "capabilities": caps,
            "repos": {r: "/work/%s" % r for r in repos}, "launch": "",
            "worktrees": "/work/.hive/wt/%s" % name, "max_concurrency": 1,
            "created": "2026-10-01T00:00:00+08:00"}


def write(snap, rel, obj, is_json=True):
    p = os.path.join(ROOT, snap, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
                 if is_json else obj)


for d in ("happy_path", "forged_trigger", "unauthorized", "schema_drift"):
    for sub in ("tasks", "claims", "results", "agents"):
        os.makedirs(os.path.join(ROOT, d, sub), exist_ok=True)
