-- 질문: 10월 유효 계약건이 렌탈개월수 별로 몇 건이고, 평균 월 렌탈료가 얼마인지. 건수 많은 순으로.
-- 결과 해석: 36개월이 32건으로 가장 많고, 평균 월 렌탈료 또한 가장 높다.

SELECT term_months, COUNT(*), AVG(monthly_fee)
FROM contracts
WHERE contracted_on LIKE '2026-10%'
  AND status = 'active'
GROUP BY term_months
ORDER BY COUNT(*) DESC;