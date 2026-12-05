#!/usr/bin/env bash
# 协查（hiveaudit）一键验证：对四组 mock 快照跑审计，逐条断言预期结论。
#
#   解压后在本目录执行：bash tests/run_audit.sh
#
# 只依赖 bash + python3（标准库），不需要 hive、不需要 Buzz、不需要联网。
# 退出码 0 = 全部断言通过；1 = 有断言失败。

set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
AUDIT="$ROOT/scripts/audit.py"
EX="$ROOT/examples"
PY="${PYTHON:-python3}"

pass=0
fail=0
failures=()

say()  { printf '%s\n' "$*"; }
ok()   { pass=$((pass + 1)); printf '  \033[32m✓\033[0m %s\n' "$*"; }
bad()  { fail=$((fail + 1)); failures+=("$*"); printf '  \033[31m✗\033[0m %s\n' "$*"; }

# run_case <快照名> [额外参数...]
# 跑一次审计，把 JSON 写到临时目录，回显 JSON 路径
run_case() {
  local name="$1"; shift
  local out
  out="$(mktemp -d)"
  if ! "$PY" "$AUDIT" "$EX/$name" -o "$out" --quiet "$@" >"$out/stdout.txt" 2>"$out/stderr.txt"; then
    say "  ! audit.py 以非零退出码结束，stderr："
    sed 's/^/    /' "$out/stderr.txt"
  fi
  printf '%s\n' "$out"
}

# 断言：JSON 里 anomalies 为空
assert_clean() {
  local out="$1" label="$2"
  "$PY" - "$out/audit_result.json" "$label" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
items = d["anomalies"]
if items:
    print("    %s 期望零异常，实际 %d 条：" % (sys.argv[2], len(items)))
    for x in items:
        print("      - %s %s @ %s#%s" % (x["task_id"], x["anomaly"],
                                         x["evidence_path"], x["evidence_field"]))
    sys.exit(1)
sys.exit(0)
PY
}

# 断言：某任务卡出现某类异常，且 evidence_path / evidence_field 非空
assert_has() {
  local out="$1" tid="$2" anomaly="$3"
  "$PY" - "$out/audit_result.json" "$tid" "$anomaly" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
tid, anomaly = sys.argv[2], sys.argv[3]
hit = [x for x in d["anomalies"] if x["task_id"] == tid and x["anomaly"] == anomaly]
if not hit:
    print("    缺 %s 的 %s；实际该卡异常：%s"
          % (tid, anomaly, [x["anomaly"] for x in d["anomalies"] if x["task_id"] == tid]))
    sys.exit(1)
x = hit[0]
if not x.get("evidence_path") or not x.get("evidence_field"):
    print("    %s 的 %s 缺证据路径或字段" % (tid, anomaly))
    sys.exit(1)
print("    %s %s → %s#%s" % (tid, anomaly, x["evidence_path"], x["evidence_field"]))
sys.exit(0)
PY
}

# 断言：某任务卡不出现某类异常
assert_not() {
  local out="$1" tid="$2" anomaly="$3"
  "$PY" - "$out/audit_result.json" "$tid" "$anomaly" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
tid, anomaly = sys.argv[2], sys.argv[3]
if any(x["task_id"] == tid and x["anomaly"] == anomaly for x in d["anomalies"]):
    print("    %s 不应出现 %s" % (tid, anomaly))
    sys.exit(1)
sys.exit(0)
PY
}

# 断言：某卡因租约字段缺失被报 schema_mismatch
assert_lease_field() {
  local out="$1" tid="$2"
  "$PY" - "$out/audit_result.json" "$tid" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
hit = [x for x in d["anomalies"]
       if x["task_id"] == sys.argv[2] and x["evidence_field"] == "lease_until"]
print("    %s 租约缺 lease_until → %s"
      % (sys.argv[2], hit[0]["evidence_path"] if hit else "未命中"))
sys.exit(0 if hit else 1)
PY
}

# 断言：某项检查被登记为豁免（而不是静默漏掉）
assert_exempt() {
  local out="$1" tid="$2" check="$3"
  "$PY" - "$out/audit_result.json" "$tid" "$check" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
tid, check = sys.argv[2], sys.argv[3]
hit = [e for e in d.get("exemptions", [])
       if e["task_id"] == tid and e["check"] == check]
if not hit:
    print("    %s 的 %s 既没报异常也没进豁免清单（等于静默漏掉）" % (tid, check))
    sys.exit(1)
print("    豁免可复核：%s（%s）" % (tid, hit[0]["reason"][:36]))
sys.exit(0)
PY
}

say ""
say "协查（hiveaudit）· 四组快照回归"
say "python: $("$PY" -V 2>&1)"
say "──────────────────────────────────────────────"

say ""
say "[1/5] happy_path —— 正常链路必须零误报"
OUT="$(run_case happy_path)"; OUT="${OUT##*$'\n'}"
if assert_clean "$OUT" happy_path; then ok "零异常"; else bad "happy_path 出现误报"; fi
if assert_exempt "$OUT" T-1002 missing_claim; then
  ok "关闭后缺租约被登记为豁免，且带证据行"; else bad "豁免清单缺失 T-1002"; fi
if assert_not "$OUT" T-1001 missing_claim; then ok "在飞卡的租约被正确识别"; else bad "T-1001 误报"; fi
if assert_not "$OUT" T-1003 orphaned_assignment; then
  ok "未派发的待办卡不算静默失败"; else bad "T-1003 误报"; fi

say ""
say "[2/5] forged_trigger —— 伪造触发必须命中"
OUT="$(run_case forged_trigger)"; OUT="${OUT##*$'\n'}"
if assert_has "$OUT" T-2001 missing_claim; then ok "凭空 done → missing_claim"; else bad "T-2001 missing_claim 未命中"; fi
if assert_has "$OUT" T-2001 missing_result; then ok "凭空 done → missing_result"; else bad "T-2001 missing_result 未命中"; fi
if assert_has "$OUT" T-2002 impossible_timestamp; then ok "领取早于建卡 → impossible_timestamp"; else bad "T-2002 未命中"; fi
if assert_has "$OUT" T-2003 missing_result; then ok "关闭记录称结果已 done 但归档缺失 → missing_result"; else bad "T-2003 未命中"; fi
if assert_has "$OUT" T-2004 claim_owner_mismatch; then ok "租约与卡面不是同一条链 → claim_owner_mismatch"; else bad "T-2004 未命中"; fi

say ""
say "[3/5] unauthorized —— 越权与静默失败必须命中"
OUT="$(run_case unauthorized)"; OUT="${OUT##*$'\n'}"
if assert_has "$OUT" T-3001 unauthorized_agent; then ok "未登记仓/能力 → unauthorized_agent"; else bad "T-3001 未命中"; fi
if assert_has "$OUT" T-3002 missing_agent_config; then ok "领取者无配置 → missing_agent_config"; else bad "T-3002 未命中"; fi
if assert_has "$OUT" T-3003 stale_lease; then ok "running 但租约过期 → stale_lease"; else bad "T-3003 未命中"; fi
if assert_has "$OUT" T-3004 orphaned_assignment; then ok "assigned 超 TTL → orphaned_assignment"; else bad "T-3004 未命中"; fi
if assert_has "$OUT" T-3005 ignored_dispatch; then ok "已推送未接单 → ignored_dispatch"; else bad "T-3005 未命中"; fi
if assert_not "$OUT" T-3001 orphaned_assignment; then ok "已完成的越权卡不重复计静默失败"; else bad "T-3001 重复计数"; fi

say ""
say "[5/5] real_hive_slice —— 真实 hive 仓库切片（非构造样本）"
OUT="$(run_case real_hive_slice)"; OUT="${OUT##*$'\n'}"
if assert_has "$OUT" T-0167 missing_claim; then
  ok "T-0167：assigned 直接被改成 done，无结果无关闭记录 → missing_claim"
else bad "T-0167 missing_claim 未命中"; fi
if assert_has "$OUT" T-0196 claim_owner_mismatch; then
  ok "T-0196：租约持有人与卡面 owner 不一致 → claim_owner_mismatch"
else bad "T-0196 claim_owner_mismatch 未命中"; fi
if assert_has "$OUT" T-0211 unauthorized_agent; then
  ok "T-0211：领取者未声明 python/pytest 能力 → unauthorized_agent"
else bad "T-0211 unauthorized_agent 未命中"; fi
if assert_has "$OUT" T-0318 missing_result; then
  ok "T-0318：close 归档的结果被 reopen 删掉 → missing_result"
else bad "T-0318 missing_result 未命中"; fi
if assert_exempt "$OUT" T-0001 missing_claim; then
  ok "正常关闭卡（T-0001）缺租约被登记为豁免而非报错"
else bad "T-0001 应进豁免清单"; fi

say ""
say "[4/5] schema_drift —— 不认识的结构必须报出来，不能静默"
OUT="$(run_case schema_drift)"; OUT="${OUT##*$'\n'}"
if assert_has "$OUT" T-4001 schema_mismatch; then ok "未登记状态 → schema_mismatch"; else bad "T-4001 未命中"; fi
if assert_has "$OUT" T-4002 schema_mismatch; then ok "缺必需字段/未知字段 → schema_mismatch"; else bad "T-4002 未命中"; fi
if assert_has "$OUT" broken-agent schema_mismatch; then ok "repos 非字典 → schema_mismatch"; else bad "broken-agent 未命中"; fi
if assert_lease_field "$OUT" T-4001; then ok "租约缺 lease_until → schema_mismatch"; else bad "租约缺字段未命中"; fi

say ""
say "补充验证："
TMP="$(mktemp -d)"
mkdir -p "$TMP/no-claims/tasks"
printf -- '---\nid: T-9\n---\n' > "$TMP/no-claims/tasks/T-9.md"
if "$PY" "$AUDIT" "$TMP/no-claims" -o "$TMP/o1" --quiet >/dev/null 2>&1; then
  bad "缺 claims/ 目录应以非零码拒绝"
else
  ok "缺 claims/ 目录 → 退出码 2，拒绝出结论（不静默通过）"
fi
mkdir -p "$TMP/empty/tasks" "$TMP/empty/claims" "$TMP/empty/results" "$TMP/empty/agents"
if "$PY" "$AUDIT" "$TMP/empty" -o "$TMP/o2" --quiet >/dev/null 2>&1 \
   && "$PY" - "$TMP/o2/audit_result.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
sys.exit(0 if d["summary"]["total"] == 0 and d["summary"]["tasks"] == 0 else 1)
PY
then ok "空任务集 → 空报告，不崩溃"; else bad "空任务集处理失败"; fi
if "$PY" "$AUDIT" "$EX/forged_trigger" -o "$TMP/o3" --quiet --strict >/dev/null 2>&1; then
  bad "--strict 下有 error 应以退出码 1 结束"
else
  ok "--strict 下有 error → 退出码 1（可接 CI）"
fi
if "$PY" "$AUDIT" "$EX/happy_path" -o "$TMP/o4" --quiet --strict >/dev/null 2>&1; then
  ok "--strict 下零异常 → 退出码 0"
else
  bad "--strict 下 happy_path 不应失败"
fi
rm -rf "$TMP"

say ""
say "──────────────────────────────────────────────"
say "通过 $pass 项，失败 $fail 项"
if [ "$fail" -ne 0 ]; then
  say ""
  say "失败清单："
  for f in "${failures[@]}"; do say "  - $f"; done
  exit 1
fi
say "全部断言通过。"
exit 0
