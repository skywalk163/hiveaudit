#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 audit_result.json 渲染成一张自包含的静态 HTML 审计表。

设计约束：
  · 单文件、无外部资源（评审双击即可打开，离线可看）
  · 颜色只承担一种含义：按异常类型着色，一眼看出问题集中在哪条规则
  · 主行只放「任务卡 / 类型 / 级别 / 结论 / 证据」，应有与实有另起一行左右并列——
    把键值对硬塞进窄列会让 `elapsed_minutes` 被拆成 `elapsed_minute`/`s`，
    视觉上等同乱码，也会破坏「证据可复制核对」这个核心价值
  · 顶部给出可复现命令，避免报告成为无出处的截图

模板用 str.format 之外的占位符替换（`{{KEY}}`），因为 CSS 里大量 `%` 会和
% 格式化互相干扰——这个坑踩过一次，不再踩第二次。
"""
from __future__ import annotations

import html
import json
import re
from typing import Any, Dict, List

# ISO 时间戳在正文里被连字符断成 `2026-11-` / `22T04:04:00Z` 很难读，
# 用不换行 span 锁住整串（只影响展示，不改任何数据）。
_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")

# 异常类型 → (主色, 底色)。同一类型在任何位置都用同一颜色，便于横向对照。
TYPE_COLOR = {
    "missing_claim": ("#b42318", "#fef3f2"),
    "claim_owner_mismatch": ("#b42318", "#fef3f2"),
    "stale_lease": ("#b54708", "#fffaeb"),
    "impossible_timestamp": ("#b42318", "#fef3f2"),
    "missing_result": ("#b42318", "#fef3f2"),
    "unauthorized_agent": ("#6941c6", "#f4f3ff"),
    "missing_agent_config": ("#6941c6", "#f4f3ff"),
    "orphaned_assignment": ("#175cd3", "#eff8ff"),
    "ignored_dispatch": ("#175cd3", "#eff8ff"),
    "schema_mismatch": ("#475467", "#f9fafb"),
}
RULE_ACCENT = {
    "触发完整性": "#b42318",
    "授权边界": "#6941c6",
    "静默失败": "#175cd3",
    "结构漂移": "#475467",
}


def _e(v: Any) -> str:
    return html.escape(str(v if v is not None else ""))


def _wbr(text: Any, sep: str) -> str:
    """按分隔符切开并插入 <wbr>，让长标识符只在自然边界换行。

    不用零宽空格：那会随复制进入剪贴板，破坏「证据路径可直接粘贴核对」。
    """
    parts = str(text if text is not None else "").split(sep)
    return (html.escape(sep) + "<wbr>").join(html.escape(p) for p in parts)


def _token(text: str) -> str:
    """按空格切成 token，每个 token 内只在 / 后给换行机会。

    窄列里 `claims/T-3004.json 或 results/T-3004.json` 若整体 break-all，
    会被切成 `clai`/`ms/T-3`/`004.js` 这类碎片；按 token 分行后每行至少完整。
    """
    chunks = [w for w in str(text).split(" ") if w]
    if not chunks:
        return "—"
    # 用 &#32; 而不是普通空格：flex/inline-block 上下文里普通空格可能被折叠。
    return "&#32;".join("<span class='tok'>%s</span>" % _wbr(w, "/")
                        for w in chunks)


def _json_block(obj: Dict[str, Any]) -> str:
    """每个键单独一行；列表逐项成行，长字符串按 token 分行。"""
    if not obj:
        return "<span class='muted'>—</span>"
    rows = []
    for k in sorted(obj):
        v = obj[k]
        if isinstance(v, list):
            inner = ("<span class='muted'>[]</span>" if not v else
                     "".join("<div class='item'>%s</div>" % _token(str(x))
                             for x in v))
        elif isinstance(v, dict):
            inner = ("<div class='item'>%s</div>" % _token(
                json.dumps(v, ensure_ascii=False, sort_keys=True)))
        elif v is None:
            inner = "<span class='muted'>null</span>"
        elif isinstance(v, bool):
            inner = "true" if v else "false"
        else:
            inner = _token(str(v))
        rows.append("<div class='kv'><span class='k'>%s</span>"
                    "<span class='v'>%s</span></div>" % (_e(k), inner))
    return "<div class='kvbox'>%s</div>" % "".join(rows)


CSS = """
  :root{--ink:#101828;--ink2:#344054;--muted:#667085;--line:#e4e7ec;
        --bg:#fcfcfd;--card:#ffffff}
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--ink);
       font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",
            "Hiragino Sans GB","Microsoft YaHei",sans-serif;
       -webkit-font-smoothing:antialiased}
  .wrap{max-width:1180px;margin:0 auto;padding:40px 28px 72px}
  header{border-bottom:1px solid var(--line);padding-bottom:22px;margin-bottom:26px}
  .kicker{font-size:12px;letter-spacing:.14em;text-transform:uppercase;
          color:var(--muted);font-weight:600}
  h1{font-size:27px;line-height:1.3;margin:10px 0 14px;letter-spacing:-.01em}
  .verdict{display:inline-flex;align-items:center;gap:8px;font-weight:650;
           font-size:13px;padding:5px 12px;border-radius:999px;
           color:{{accent}};background:{{accentbg}};
           border:1px solid {{accentline}}}
  .meta{display:flex;flex-wrap:wrap;gap:6px 26px;margin-top:14px;
        font-size:13px;color:var(--muted)}
  .meta b{color:var(--ink2);font-weight:600}
  .cmd{margin-top:14px;background:#0f172a;color:#e2e8f0;border-radius:8px;
       padding:10px 14px;font:12.5px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;
       overflow-x:auto}
  .cmd i{color:#7dd3fc;font-style:normal}
  .stats{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:24px 0}
  .stat{background:var(--card);border:1px solid var(--line);border-radius:12px;
        padding:15px 18px}
  .stat .n{font-size:26px;font-weight:680;letter-spacing:-.02em}
  .stat .l{font-size:12.5px;color:var(--muted);margin-top:2px}
  .rcard{background:var(--card);border:1px solid var(--line);border-radius:12px;
         padding:13px 16px}
  .rcard .rname{font-size:12.5px;font-weight:650}
  .rcard .rnum{font-size:23px;font-weight:680;line-height:1.25}
  .rcard .rsub{font-size:11.5px;color:var(--muted)}
  section{margin-top:34px}
  h2{font-size:17px;margin:0 0 4px;letter-spacing:-.01em}
  h2 .sub{font-size:12.5px;font-weight:400;color:var(--muted);margin-left:8px}
  .note{font-size:13px;color:var(--ink2);background:#f8fafc;
        border-left:3px solid #cbd5e1;padding:10px 14px;
        border-radius:0 8px 8px 0;margin:12px 0 16px}
  table{width:100%;border-collapse:collapse;background:var(--card);
        border:1px solid var(--line);border-radius:12px;overflow:hidden;
        table-layout:fixed}
  thead th{text-align:left;font-size:11.5px;letter-spacing:.06em;
           text-transform:uppercase;color:var(--muted);font-weight:650;
           padding:11px 12px;background:#f9fafb;border-bottom:1px solid var(--line);
           white-space:nowrap}
  tbody td{padding:11px 12px;vertical-align:top;font-size:13px}
  tr.main td{border-bottom:none;padding-bottom:6px}
  tr.sub td{padding-top:0;padding-bottom:14px;background:#fbfcfd;
            border-bottom:1px solid #f2f4f7}
  tbody tr.sub:hover td{background:#f9fafb}
  code{font:12px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;
       background:#f2f4f7;padding:1.5px 5px;border-radius:4px;color:#1d2939}
  .tid code{background:none;padding:0;font-weight:650;font-size:12.5px;
            white-space:nowrap}
  .tag{display:inline-block;font:10.5px/1.6 ui-monospace,Menlo,monospace;
       padding:2px 7px;border-radius:6px;white-space:nowrap;font-weight:600;
       word-break:keep-all;overflow-wrap:normal}
  .sev-error{font-size:10.5px;font-weight:650;color:#b42318;letter-spacing:.04em;
             white-space:nowrap}
  .sev-warning{font-size:10.5px;font-weight:650;color:#b54708;letter-spacing:.04em;
               white-space:nowrap}
  .detail{color:var(--ink2)}
  .ts{white-space:nowrap}
  .ev code{background:none;padding:0;color:#175cd3;font-size:11.5px}
  .pair{display:grid;grid-template-columns:1fr 1fr;gap:8px 26px}
  .pcol{min-width:0}
  .plabel{font-size:10px;letter-spacing:.1em;color:#98a2b3;font-weight:650;
          text-transform:uppercase;margin-bottom:3px}
  .kvbox{font:11px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace}
  .kv{display:flex;gap:0;align-items:flex-start}
  .kv .k{color:#667085;flex:0 0 auto;max-width:50%;overflow-wrap:anywhere}
  .kv .k:after{content:"";}
  .kv .v{color:#1d2939;min-width:0;flex:1 1 auto}
  .kv .v:before{content:":";margin:0 6px 0 0;color:#98a2b3}
  .kv .v .tok{display:inline-block;max-width:100%;overflow-wrap:anywhere;
              vertical-align:top}
  .kv .v .item{display:block}
  .kv .v .item:before{content:"\\00b7\\00a0";color:#98a2b3}
  .empty{text-align:center;color:var(--muted);padding:34px 12px}
  .banner{border-radius:10px;padding:12px 16px;margin:20px 0;font-size:13px}
  .banner.warn{background:#fffaeb;border:1px solid #fedf89;color:#7a2e0e}
  .banner ul{margin:6px 0 0;padding-left:20px}
  .muted{color:var(--muted);font-size:12px}
  footer{margin-top:50px;padding-top:18px;border-top:1px solid var(--line);
         font-size:12.5px;color:var(--muted);display:flex;justify-content:space-between;
         flex-wrap:wrap;gap:10px}
  @media(max-width:880px){
    .stats{grid-template-columns:repeat(2,1fr)}
    .pair{grid-template-columns:1fr}
    table{display:block;overflow-x:auto}
  }
"""

TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>协查 · 审计报告 · {{snap}}</title>
<style>{{css}}</style>
</head>
<body>
<div class="wrap">
<header>
  <div class="kicker">协查 · hiveaudit · 协作查账</div>
  <h1>hive 协调仓库审计：{{snap}}</h1>
  <div class="verdict">{{verdict_text}}</div>
  <div class="meta">
    <span>字段契约 <b>{{contract}}</b></span>
    <span>判定口径 <b>{{profile}}</b></span>
    <span>审计时刻 <b>{{as_of}}</b>（{{as_of_src}}）</span>
    <span>判定方式 <b>确定性字段比对，不调用 LLM</b></span>
  </div>
  {{cmd}}
</header>

{{warn}}

<div class="stats">
  <div class="stat"><div class="n">{{total}}</div><div class="l">异常总数</div></div>
  <div class="stat"><div class="n" style="color:#b42318">{{nerr}}</div>
       <div class="l">error（需处理）</div></div>
  <div class="stat"><div class="n" style="color:#b54708">{{nwarn}}</div>
       <div class="l">warning（需确认口径）</div></div>
  <div class="stat"><div class="n">{{ntask}}</div>
       <div class="l">任务卡（租约 {{nclaim}} / 结果 {{nres}} / 配置 {{nagent}}）</div></div>
</div>

<section>
  <h2>规则覆盖</h2>
  <div class="stats">{{rule_cards}}</div>
</section>

<section>
  <h2>异常明细 <span class="sub">每条都可追溯到具体文件与字段</span></h2>
  <table>
    <colgroup>
      <col style="width:11%"><col style="width:21%"><col style="width:7%">
      <col style="width:34%"><col style="width:27%">
    </colgroup>
    <thead><tr>
      <th>任务卡</th><th>异常类型</th><th>级别</th><th>结论</th><th>证据位置</th>
    </tr></thead>
    <tbody>{{rows}}</tbody>
  </table>
</section>

{{ex_block}}

<footer>
  <span>由 <b>hiveaudit {{version}}</b> 生成 · 快照 <code>{{snap}}</code></span>
  <span>机器可读结果：<code>audit_result.json</code></span>
</footer>
</div>
</body>
</html>
"""


def render(result: Dict[str, Any], snapshot_cmd: str = "") -> str:
    s = result["summary"]
    anomalies: List[Dict[str, Any]] = result["anomalies"]
    by_rule = result.get("by_rule", {})
    ok = result["verdict"] == "pass"
    accent = "#067647" if ok else "#b42318"

    # ---- 异常明细：主行 + 明细行 -------------------------------------------
    rows = []
    for a in anomalies:
        fg, bg = TYPE_COLOR.get(a["anomaly"], ("#475467", "#f9fafb"))
        # <wbr> 只提供换行机会、不产生字符，复制证据路径时仍干净。
        loc = (_wbr(a["evidence_path"], "/") + "<wbr>#"
               + _wbr(a["evidence_field"], "_"))
        if a.get("evidence_line"):
            loc += " (L%s)" % a["evidence_line"]
        rows.append(
            "<tr class='main'>"
            "<td class='tid'><code>%s</code></td>"
            "<td><span class='tag' style='color:%s;background:%s'>%s</span></td>"
            "<td><span class='sev-%s'>%s</span></td>"
            "<td class='detail'>%s</td>"
            "<td class='ev'><code>%s</code></td></tr>"
            "<tr class='sub'><td colspan='5'><div class='pair'>"
            "<div class='pcol'><div class='plabel'>应有</div>%s</div>"
            "<div class='pcol'><div class='plabel'>实有</div>%s</div>"
            "</div></td></tr>"
            % (_e(a["task_id"]), fg, bg, _e(a["anomaly"]),
               _e(a["severity"]), _e(a["severity"]),
               _TS_RE.sub(lambda m: "<span class='ts'>%s</span>" % m.group(0),
                          _e(a["detail"])), loc,
               _json_block(a.get("expected", {})),
               _json_block(a.get("actual", {}))))
    table_rows = "".join(rows) if rows else (
        "<tr><td colspan='5' class='empty'>零异常：所有完成声称都有结果凭据，"
        "所有租约持有人都在授权范围内，没有悬空分派。</td></tr>")

    # ---- 规则覆盖卡片 ------------------------------------------------------
    rule_cards = "".join(
        "<div class='rcard'><div class='rname' style='color:%s'>%s</div>"
        "<div class='rnum' style='color:%s'>%d</div>"
        "<div class='rsub'>%s</div></div>"
        % (c, _e(name), c if by_rule.get(name) else "#98a2b3",
           by_rule.get(name, 0), "命中" if by_rule.get(name) else "无异常")
        for name, c in RULE_ACCENT.items())

    # ---- 豁免清单 ----------------------------------------------------------
    exemptions = result.get("exemptions", [])
    ex_block = ""
    if exemptions:
        ex_rows = "".join(
            "<tr><td><code>%s</code></td><td><code>%s</code></td><td>%s</td>"
            "<td><code>%s%s</code></td></tr>"
            % (_e(x["task_id"]), _e(x["check"]), _e(x["reason"]),
               _e(x["evidence_path"]),
               (" (L%s)" % x["evidence_line"]) if x.get("evidence_line") else "")
            for x in exemptions[:60])
        more = ("" if len(exemptions) <= 60
                else "<p class='muted'>仅展示前 60 条，完整清单见 "
                     "<code>audit_result.json</code> 的 <code>exemptions</code>。</p>")
        ex_block = (
            "<section><h2>豁免清单 <span class='sub'>%d 项 · 按口径不报，但留痕可复核"
            "</span></h2><p class='note'>这些项并非漏报：hive 关闭任务时会删除 "
            "<code>claim/&lt;task&gt;</code> 分支，故已关闭的卡缺租约属正常终态。"
            "用 <code>--profile strict</code> 可切换为「done 就必须有 claim」的字面口径。"
            "</p><table><colgroup><col style='width:13%%'><col style='width:19%%'>"
            "<col style='width:44%%'><col style='width:24%%'></colgroup>"
            "<thead><tr><th>任务卡</th><th>检查项</th><th>豁免理由</th><th>证据</th>"
            "</tr></thead><tbody>%s</tbody></table>%s</section>"
            % (len(exemptions), ex_rows, more))

    warn_block = ""
    if result.get("input_warnings"):
        warn_block = ("<div class='banner warn'><b>输入提示</b><ul>%s</ul></div>"
                      % "".join("<li>%s</li>" % _e(w)
                                for w in result["input_warnings"]))

    replacements = {
        "css": CSS,
        "snap": _e(result["snapshot"]),
        "contract": _e(result["contract"]),
        "profile": _e(result.get("profile", "archive")),
        "as_of": _e(result["as_of"] or "快照内无可用时间戳"),
        "as_of_src": _e(result.get("as_of_source", "")),
        "version": _e(result["version"]),
        "accent": accent,
        "accentbg": "#ecfdf3" if ok else "#fef3f2",
        "accentline": "#abefc6" if ok else "#fecdca",
        "verdict_text": ("通过 · 零 error" if ok
                         else "不通过 · %d 条 error" % s["error"]),
        "cmd": ("<div class='cmd'><i>$</i> %s</div>" % _e(snapshot_cmd)
                if snapshot_cmd else ""),
        "warn": warn_block,
        "total": s["total"], "nerr": s["error"], "nwarn": s["warning"],
        "ntask": s["tasks"], "nclaim": s["claims"], "nres": s["results"],
        "nagent": s["agents"],
        "rule_cards": rule_cards,
        "rows": table_rows,
        "ex_block": ex_block,
    }
    out = TEMPLATE
    for key, val in replacements.items():
        out = out.replace("{{%s}}" % key, str(val))
    return out
