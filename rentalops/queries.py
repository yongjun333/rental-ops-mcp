"""채권·정산 조회 로직. 집계는 전부 SQL로 하고, 파이썬은 단계 판정과 형식 정리만 합니다.

용어
- 미납 회차: 기준일까지 청구일이 지났는데, 기준일까지 납부되지 않은 청구 건
- 미납률: 기준일에 미납 회차가 1건 이상 있는 계약 수 / 기준일에 유효한 계약 수
- 수납률: 기준 월에 받아야 했던 금액(그 달 청구 + 이월 미납) 중 월말까지 받은 비율
"""
from __future__ import annotations

import calendar
import math
import re
import sqlite3
from datetime import date

from .db import connect_ro

STAGES = ["정상", "일반", "주의", "긴급", "회수검토"]
HIGH_AMOUNT = 300_000   # 이 금액 이상 밀리면 한 단계 올림
IGNORED_SMS = 3         # 안내 문자를 이만큼 받고도 미납이면 한 단계 올림


def month_end(month: str) -> str:
    y, m = map(int, month.split("-"))
    return date(y, m, calendar.monthrange(y, m)[1]).isoformat()


def _check_month(month: str) -> str:
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month or ""):
        raise ValueError("month는 'YYYY-MM' 형식이어야 합니다. 예: 2026-11")
    return month


def classify(unpaid_count: int, unpaid_amount: int, sms_count: int) -> str:
    """미납 회차 수로 기본 단계를 정하고, 금액이 크거나 안내를 무시하면 한 단계 올린다."""
    if unpaid_count <= 0:
        return "정상"
    level = min(unpaid_count, 4)                 # 1→일반, 2→주의, 3→긴급, 4+→회수검토
    if unpaid_amount >= HIGH_AMOUNT or sms_count >= IGNORED_SMS:
        level = min(level + 1, 4)
    return STAGES[level]


# 기준일(:asof)에 계약별 미납 현황
UNPAID_SQL = """
WITH unpaid AS (
  SELECT b.contract_id,
         COUNT(*)      AS unpaid_count,
         SUM(b.amount) AS unpaid_amount,
         MIN(b.due_on) AS oldest_due
  FROM billings b
  WHERE b.due_on <= :asof
    AND (b.paid_on IS NULL OR b.paid_on > :asof)
  GROUP BY b.contract_id
),
sms AS (
  SELECT s.contract_id, COUNT(*) AS sms_count
  FROM sms_logs s JOIN unpaid u ON u.contract_id = s.contract_id
  WHERE s.sent_on >= u.oldest_due AND s.sent_on <= :asof
  GROUP BY s.contract_id
)
SELECT c.id AS contract_id, cu.id AS customer_id, cu.name AS customer, cu.phone,
       pa.name AS partner, pr.model, pr.name AS product,
       u.unpaid_count, u.unpaid_amount, u.oldest_due,
       COALESCE(s.sms_count, 0) AS sms_count
FROM unpaid u
JOIN contracts c  ON c.id = u.contract_id
JOIN customers cu ON cu.id = c.customer_id
JOIN products pr  ON pr.id = c.product_id
JOIN partners pa  ON pa.id = pr.partner_id
LEFT JOIN sms s   ON s.contract_id = u.contract_id
"""

# 기준일에 유효한 계약 수(인수 완료, 취소 아님)를 파트너사별로
ACTIVE_SQL = """
SELECT pa.name AS partner, COUNT(*) AS active
FROM contracts c
JOIN products pr ON pr.id = c.product_id
JOIN partners pa ON pa.id = pr.partner_id
WHERE c.status = 'active' AND c.delivered_on <= :asof
GROUP BY pa.name
"""


def delinquent_contracts(month: str, conn: sqlite3.Connection | None = None) -> list[dict]:
    asof = month_end(_check_month(month))
    conn = conn or connect_ro()
    rows = [dict(r) for r in conn.execute(UNPAID_SQL, {"asof": asof})]
    for r in rows:
        r["stage"] = classify(r["unpaid_count"], r["unpaid_amount"], r["sms_count"])
    rows.sort(key=lambda r: (-STAGES.index(r["stage"]), -r["unpaid_amount"]))
    return rows


def partner_delinquency(month: str, conn: sqlite3.Connection | None = None) -> list[dict]:
    asof = month_end(_check_month(month))
    conn = conn or connect_ro()
    active = {r["partner"]: r["active"] for r in conn.execute(ACTIVE_SQL, {"asof": asof})}
    delinquent: dict[str, dict] = {}
    for r in delinquent_contracts(month, conn):
        d = delinquent.setdefault(r["partner"], {"count": 0, "amount": 0})
        d["count"] += 1
        d["amount"] += r["unpaid_amount"]
    out = []
    for partner, n in sorted(active.items()):
        d = delinquent.get(partner, {"count": 0, "amount": 0})
        out.append({
            "partner": partner,
            "active_contracts": n,
            "delinquent_contracts": d["count"],
            "delinquency_rate": round(d["count"] / n * 100, 1) if n else 0.0,
            "unpaid_amount": d["amount"],
        })
    out.sort(key=lambda r: -r["delinquency_rate"])
    return out


COLLECTION_SQL = """
SELECT
  SUM(b.amount) AS due_amount,
  SUM(CASE WHEN b.paid_on IS NOT NULL AND b.paid_on <= :end THEN b.amount ELSE 0 END) AS collected
FROM billings b
WHERE b.due_on <= :end
  AND (b.due_on >= :start                                  -- 이번 달 청구분
       OR b.paid_on IS NULL OR b.paid_on >= :start)        -- 또는 월초까지 못 받은 이월분
"""


def summary(month: str, conn: sqlite3.Connection | None = None) -> dict:
    _check_month(month)
    conn = conn or connect_ro()
    start, end = f"{month}-01", month_end(month)
    rows = delinquent_contracts(month, conn)
    active = sum(r["active"] for r in conn.execute(ACTIVE_SQL, {"asof": end}))
    col = conn.execute(COLLECTION_SQL, {"start": start, "end": end}).fetchone()
    by_stage = {s: 0 for s in STAGES[1:]}
    for r in rows:
        by_stage[r["stage"]] += 1
    return {
        "month": month,
        "as_of": end,
        "active_contracts": active,
        "delinquent_contracts": len(rows),
        "delinquency_rate": round(len(rows) / active * 100, 1) if active else 0.0,
        "unpaid_amount": sum(r["unpaid_amount"] for r in rows),
        "collection_rate": round(col["collected"] / col["due_amount"] * 100, 1) if col["due_amount"] else 0.0,
        "by_stage": by_stage,
    }


def customer_detail(customer_id: int, conn: sqlite3.Connection | None = None) -> dict:
    conn = conn or connect_ro()
    cu = conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
    if not cu:
        raise LookupError(f"고객 {customer_id}번이 없습니다.")
    contracts = [dict(r) for r in conn.execute("""
        SELECT c.id, c.status, c.term_months, c.monthly_fee, c.contracted_on, c.delivered_on,
               pr.model, pr.name AS product, pa.name AS partner
        FROM contracts c JOIN products pr ON pr.id = c.product_id
        JOIN partners pa ON pa.id = pr.partner_id
        WHERE c.customer_id = ? ORDER BY c.id""", (customer_id,))]
    for c in contracts:
        c["billings"] = [dict(r) for r in conn.execute(
            "SELECT seq, due_on, amount, paid_on FROM billings WHERE contract_id = ? ORDER BY seq", (c["id"],))]
        c["sms"] = [dict(r) for r in conn.execute(
            "SELECT sent_on, template FROM sms_logs WHERE contract_id = ? ORDER BY sent_on", (c["id"],))]
    return {**dict(cu), "contracts": contracts}


SETTLEMENT_SQL = """
SELECT pa.name AS partner, pa.commission_rate,
       COUNT(*)                     AS contracts,
       SUM(pr.supply_price)         AS supply_amount,
       SUM(c.monthly_fee * c.term_months) AS total_rental
FROM contracts c
JOIN products pr ON pr.id = c.product_id
JOIN partners pa ON pa.id = pr.partner_id
WHERE c.status = 'active'                          -- 취소 계약 제외
  AND c.delivered_on BETWEEN :start AND :end       -- 인수 완료 월 기준으로 귀속
  AND (:partner IS NULL OR pa.name = :partner)
GROUP BY pa.name, pa.commission_rate
ORDER BY pa.name
"""


def settlement(month: str, partner: str | None = None, conn: sqlite3.Connection | None = None) -> list[dict]:
    _check_month(month)
    conn = conn or connect_ro()
    rows = conn.execute(SETTLEMENT_SQL, {"start": f"{month}-01", "end": month_end(month), "partner": partner})
    out = []
    for r in rows:
        r = dict(r)
        # 수수료는 계약 건별로 올림 계산한 뒤 합산 (총액에 한 번 올림하면 원 단위가 어긋남)
        per_contract = conn.execute("""
            SELECT c.monthly_fee * c.term_months AS total FROM contracts c
            JOIN products pr ON pr.id = c.product_id JOIN partners pa ON pa.id = pr.partner_id
            WHERE c.status = 'active' AND c.delivered_on BETWEEN :start AND :end AND pa.name = :p""",
            {"start": f"{month}-01", "end": month_end(month), "p": r["partner"]})
        r["commission"] = sum(math.ceil(x["total"] * r["commission_rate"] / 100) for x in per_contract)
        r["settlement_amount"] = r["supply_amount"] + r["commission"]
        out.append(r)
    return out


READ_ONLY = re.compile(r"^\s*(WITH|SELECT)\b", re.I)
FORBIDDEN = re.compile(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|PRAGMA|VACUUM)\b", re.I)


def run_sql(query: str, limit: int = 200, conn: sqlite3.Connection | None = None) -> dict:
    """SELECT 문만 실행한다. 연결 자체도 읽기 전용이라 이중으로 막혀 있다."""
    q = query.strip().rstrip(";")
    if ";" in q or not READ_ONLY.match(q) or FORBIDDEN.search(q):
        raise ValueError("SELECT(또는 WITH로 시작하는 조회) 한 문장만 실행할 수 있습니다.")
    conn = conn or connect_ro()
    cur = conn.execute(q)
    cols = [d[0] for d in cur.description]
    rows = cur.fetchmany(limit + 1)
    return {"columns": cols, "rows": [list(r) for r in rows[:limit]], "truncated": len(rows) > limit}


def schema_text(conn: sqlite3.Connection | None = None) -> str:
    conn = conn or connect_ro()
    return "\n\n".join(r[0] for r in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"))
