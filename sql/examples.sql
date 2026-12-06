-- 실무에서 자주 받던 질문을 SQL로 푼 예시입니다. (SQLite)
-- 실행: sqlite3 data/rental.db < sql/examples.sql

-- 1) 월별 신규 인수 계약 수와 누적 유효 계약 수 (윈도 함수)
SELECT substr(delivered_on, 1, 7) AS month,
       COUNT(*) AS new_contracts,
       SUM(COUNT(*)) OVER (ORDER BY substr(delivered_on, 1, 7)) AS cumulative
FROM contracts
WHERE status = 'active'
GROUP BY month
ORDER BY month;

-- 2) 파트너사별 "첫 회차부터 미납" 비율 — 계약 단계에서 걸러야 할 위험 신호
SELECT pa.name AS partner,
       COUNT(*) AS contracts_with_first_bill,
       SUM(b.paid_on IS NULL OR b.paid_on > b.due_on) AS first_bill_late,
       ROUND(100.0 * SUM(b.paid_on IS NULL OR b.paid_on > b.due_on) / COUNT(*), 1) AS late_rate_pct
FROM billings b
JOIN contracts c ON c.id = b.contract_id
JOIN products pr ON pr.id = c.product_id
JOIN partners pa ON pa.id = pr.partner_id
WHERE b.seq = 1
GROUP BY pa.name
ORDER BY late_rate_pct DESC;

-- 3) 안내 문자 이후 실제로 납부까지 걸린 일수 (문자 효과 확인)
WITH first_sms AS (
  SELECT b.id AS billing_id, MIN(s.sent_on) AS first_sms_on, b.paid_on
  FROM billings b
  JOIN sms_logs s ON s.contract_id = b.contract_id AND s.sent_on >= b.due_on
  WHERE b.paid_on IS NOT NULL AND b.paid_on > b.due_on
    AND s.sent_on <= b.paid_on
  GROUP BY b.id
)
SELECT CASE
         WHEN julianday(paid_on) - julianday(first_sms_on) <= 3  THEN '3일 이내'
         WHEN julianday(paid_on) - julianday(first_sms_on) <= 10 THEN '4~10일'
         ELSE '11일 이상'
       END AS paid_within,
       COUNT(*) AS billings
FROM first_sms
GROUP BY paid_within
ORDER BY MIN(julianday(paid_on) - julianday(first_sms_on));

-- 4) 2026-11 말 기준 미납액 상위 고객 10명 (유선 연락 우선순위)
SELECT cu.id, cu.name, COUNT(DISTINCT c.id) AS delinquent_contracts,
       COUNT(*) AS unpaid_bills, SUM(b.amount) AS unpaid_amount
FROM billings b
JOIN contracts c  ON c.id = b.contract_id
JOIN customers cu ON cu.id = c.customer_id
WHERE b.due_on <= '2026-11-30' AND (b.paid_on IS NULL OR b.paid_on > '2026-11-30')
GROUP BY cu.id
ORDER BY unpaid_amount DESC
LIMIT 10;
