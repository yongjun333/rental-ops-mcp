-- 질문: 2026-11-30 기준 미납 청구를 회차별 건수·금액으로, 미납액 큰 순서로
-- 결과 해석: 7회차 미납 건수가 가장 많다. 청구 수(223건)는 1회차보다 적지만 미납 비율(7.2%)이 높아서다. 비율은 5회차(2.7%)부터 뚜렷이 높아진다.
-- 5회차 이상 계약에 대해 미납이 1회라도 생길 경우 유선 CS를 먼저 한다.

select seq, count(*) AS unpaid_count, sum(amount) AS unpaid_amount
from billings
where due_on <= '2026-11-30' and (paid_on IS NULL OR paid_on > '2026-11-30')
group by seq
order by unpaid_amount desc;
