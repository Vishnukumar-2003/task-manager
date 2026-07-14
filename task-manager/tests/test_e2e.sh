#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${BASE_URL:-http://localhost}"
FAILURES=0

pass() { echo "  PASS: $1"; }
fail() { echo "  FAIL: $1"; FAILURES=$((FAILURES + 1)); }

echo "=== E2E Smoke Tests ==="

echo ""
echo "[1] Health check"
STATUS=$(curl -s -o /dev/null -w "%{http_code}" "$BASE_URL/healthz")
[ "$STATUS" = "200" ] && pass "GET /healthz returns 200" || fail "GET /healthz returned $STATUS"

BODY=$(curl -s "$BASE_URL/healthz")
echo "$BODY" | python3 -c "import sys,json; d=json.load(sys.stdin); assert d['status']=='ok' and d['checks']['database']=='ok' and d['checks']['redis']=='ok'" 2>/dev/null \
    && pass "Health checks: db=ok, redis=ok" || fail "Health checks failed"

echo ""
echo "[2] HTML frontend"
STATUS=$(curl -s -o /dev/null -w "%{http_code}" "$BASE_URL/")
[ "$STATUS" = "200" ] && pass "GET / returns 200" || fail "GET / returned $STATUS"

echo ""
echo "[3] API - create task"
RESP=$(curl -s -X POST "$BASE_URL/api/tasks" \
    -H "Content-Type: application/json" \
    -d '{"title":"E2E task","description":"Created by smoke test"}')
TASK_ID=$(echo "$RESP" | python3 -c "import sys,json; print(json.load(sys.stdin)['id'])")
[ -n "$TASK_ID" ] && pass "POST /api/tasks created task $TASK_ID" || fail "POST /api/tasks failed"

echo ""
echo "[4] API - list tasks"
COUNT=$(curl -s "$BASE_URL/api/tasks" | python3 -c "import sys,json; print(len(json.load(sys.stdin)))")
[ "$COUNT" -ge 1 ] && pass "GET /api/tasks returns $COUNT tasks" || fail "GET /api/tasks returned 0 tasks"

echo ""
echo "[5] API - delete task"
STATUS=$(curl -s -o /dev/null -w "%{http_code}" -X DELETE "$BASE_URL/api/tasks/$TASK_ID")
[ "$STATUS" = "200" ] && pass "DELETE /api/tasks/$TASK_ID returns 200" || fail "DELETE returned $STATUS"

echo ""
echo "[6] Prometheus metrics"
STATUS=$(curl -s -o /dev/null -w "%{http_code}" "$BASE_URL/metrics")
[ "$STATUS" = "200" ] && pass "GET /metrics returns 200" || fail "GET /metrics returned $STATUS"

echo ""
echo "[7] Prometheus scraping"
PROM_TARGETS=$(curl -s http://localhost:9091/api/v1/targets | python3 -c "import sys,json; print(json.load(sys.stdin)['data']['activeTargets'][0]['health'])")
[ "$PROM_TARGETS" = "up" ] && pass "Prometheus target is UP" || fail "Prometheus target is $PROM_TARGETS"

echo ""
echo "[8] Loki"
LOKI=$(curl -s http://localhost:3101/ready)
[ "$LOKI" = "ready" ] && pass "Loki is ready" || fail "Loki is not ready"

echo ""
echo "[9] Grafana"
GRAFANA=$(curl -s -u admin:admin http://localhost:3001/api/health | python3 -c "import sys,json; print(json.load(sys.stdin)['database'])")
[ "$GRAFANA" = "ok" ] && pass "Grafana database ok" || fail "Grafana health failed"

echo ""
echo "[10] Redis"
REDIS=$(docker compose exec -T redis redis-cli ping 2>/dev/null)
[ "$REDIS" = "PONG" ] && pass "Redis responds PONG" || fail "Redis not responding"

echo ""
echo "=== Results: $((10 - FAILURES))/10 passed ==="
[ "$FAILURES" -eq 0 ] && echo "All tests passed!" || { echo "$FAILURES test(s) failed"; exit 1; }
