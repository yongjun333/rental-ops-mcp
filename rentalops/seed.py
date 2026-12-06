"""가짜 데이터 생성기.

실제 회사·고객 데이터는 한 줄도 쓰지 않습니다. 파트너사, 상품, 고객 이름은 모두
지어낸 것이고, 시드를 고정해 실행할 때마다 같은 데이터가 만들어집니다.

    python -m rentalops.seed            # data/rental.db 생성
    python -m rentalops.seed --customers 800
"""
from __future__ import annotations

import argparse
import calendar
import random
from datetime import date, timedelta
from pathlib import Path

from .db import connect_rw, db_path, init_schema

AS_OF = date(2026, 11, 30)   # 데이터 기준일
START = date(2026, 1, 1)

# (이름, 수수료율 %, 미납 성향 배수) — 성향 배수가 클수록 미납이 잦은 파트너사
PARTNERS = [
    ("하늘가전", 8.0, 0.7),
    ("바람모빌리티", 10.0, 1.6),
    ("소나무헬스", 7.5, 1.0),
    ("달빛가구", 9.0, 1.2),
    ("파도정수", 6.5, 0.8),
]

# (파트너 인덱스, 모델, 상품명, 카테고리, 공급가, 월 렌탈료(36/48/60))
PRODUCTS = [
    (0, "SKY-RF800", "하늘 4도어 냉장고 800L", "냉장고", 1_450_000, (52_900, 41_900, 35_900)),
    (0, "SKY-WM24", "하늘 드럼세탁기 24kg", "세탁기", 980_000, (36_900, 29_900, 25_900)),
    (0, "SKY-TV75", "하늘 75인치 QLED TV", "TV", 1_620_000, (58_900, 46_900, 39_900)),
    (1, "WIND-E1", "바람 전기자전거 E1", "전기자전거", 890_000, (34_900, 27_900, 23_900)),
    (1, "WIND-E3PRO", "바람 전기자전거 E3 Pro", "전기자전거", 1_380_000, (49_900, 39_900, 33_900)),
    (2, "PINE-MC500", "소나무 안마의자 MC500", "안마의자", 2_100_000, (79_900, 62_900, 53_900)),
    (2, "PINE-RW10", "소나무 로잉머신 RW10", "운동기구", 640_000, (25_900, 20_900, 17_900)),
    (3, "MOON-BED-Q", "달빛 모션베드 Q", "가구", 1_750_000, (64_900, 51_900, 44_900)),
    (3, "MOON-SOFA4", "달빛 리클라이너 소파 4인", "가구", 1_290_000, (47_900, 38_900, 32_900)),
    (4, "WAVE-PW7", "파도 냉온정수기 PW7", "정수기", 520_000, (29_900, 24_900, 21_900)),
    (4, "WAVE-AP3", "파도 공기청정기 AP3", "공기청정기", 430_000, (19_900, 16_900, 14_900)),
]

SURNAMES = "김이박최정강조윤장임한오서신권황안송류홍"
GIVEN = ["민준", "서연", "도윤", "하은", "지호", "수아", "예준", "지유", "현우", "채원",
         "건우", "다은", "우진", "소윤", "선우", "예린", "유준", "하린", "시우", "지민"]

SMS_TEMPLATES = ["납부 안내", "미납 1차 안내", "미납 2차 안내", "미납 최종 안내"]


def add_months(d: date, n: int, day: int | None = None) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    day = day or d.day
    return date(y, m, min(day, calendar.monthrange(y, m)[1]))


def build(path: Path | None = None, customers: int = 600, seed: int = 42) -> Path:
    rng = random.Random(seed)
    path = Path(path or db_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()

    conn = connect_rw(path)
    init_schema(conn)

    conn.executemany("INSERT INTO partners(id, name, commission_rate) VALUES (?,?,?)",
                     [(i + 1, n, r) for i, (n, r, _) in enumerate(PARTNERS)])
    conn.executemany(
        "INSERT INTO products(id, partner_id, model, name, category, supply_price) VALUES (?,?,?,?,?,?)",
        [(i + 1, p + 1, m, n, c, s) for i, (p, m, n, c, s, _) in enumerate(PRODUCTS)])

    contract_id = billing_id = sms_id = 0
    span_days = (AS_OF - START).days

    for cid in range(1, customers + 1):
        name = rng.choice(SURNAMES) + rng.choice(GIVEN)
        conn.execute("INSERT INTO customers VALUES (?,?,?)", (cid, name, f"010-0000-{cid:04d}"))

        # 고객 성향: 대부분 정상 납부, 일부는 지연, 소수는 어느 시점부터 납부 중단
        roll = rng.random()
        kind = "good" if roll < 0.78 else ("late" if roll < 0.92 else "stopper")

        for _ in range(1 if rng.random() < 0.9 else 2):
            contract_id += 1
            pidx = rng.randrange(len(PRODUCTS))
            partner_idx, _, _, _, _, fees = PRODUCTS[pidx]
            risk = PARTNERS[partner_idx][2]
            term_idx = rng.choice([0, 0, 1, 2])
            term = (36, 48, 60)[term_idx]
            fee = fees[term_idx]

            contracted = START + timedelta(days=rng.randrange(span_days - 10))
            cancelled = rng.random() < 0.07
            delivered = None if cancelled else contracted + timedelta(days=rng.randint(2, 12))
            if delivered and delivered > AS_OF:
                delivered = None
                cancelled = True
            conn.execute("INSERT INTO contracts VALUES (?,?,?,?,?,?,?,?)",
                         (contract_id, cid, pidx + 1, term, fee, contracted.isoformat(),
                          delivered.isoformat() if delivered else None,
                          "cancelled" if cancelled else "active"))
            if cancelled:
                continue

            billing_day = rng.choice([5, 10, 15, 20, 25])
            stop_after = rng.randint(1, 8) if kind == "stopper" else None
            seq = 0
            due = add_months(delivered, 1, billing_day)
            while due <= AS_OF:
                seq += 1
                billing_id += 1
                paid = due
                p_late = {"good": 0.03, "late": 0.35, "stopper": 0.2}[kind] * risk
                if stop_after is not None and seq > stop_after:
                    paid = None
                elif rng.random() < p_late:
                    paid = due + timedelta(days=rng.randint(5, 45))
                if paid and paid > AS_OF:
                    paid = None
                conn.execute("INSERT INTO billings VALUES (?,?,?,?,?,?)",
                             (billing_id, contract_id, seq, due.isoformat(), fee,
                              paid.isoformat() if paid else None))

                # 미납이 생긴 회차에는 안내 문자를 남긴다
                if paid is None or paid > due + timedelta(days=3):
                    end = min(paid or AS_OF, AS_OF)
                    for k, offset in enumerate((3, 10, 20, 30)):
                        sent = due + timedelta(days=offset)
                        if sent > end:
                            break
                        sms_id += 1
                        conn.execute("INSERT INTO sms_logs VALUES (?,?,?,?)",
                                     (sms_id, contract_id, sent.isoformat(), SMS_TEMPLATES[k]))
                due = add_months(due, 1, billing_day)

    conn.commit()
    conn.close()
    return path


def main() -> None:
    ap = argparse.ArgumentParser(description="가짜 렌탈 채권 데이터 생성")
    ap.add_argument("--db", type=Path, default=None)
    ap.add_argument("--customers", type=int, default=600)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    p = build(a.db, a.customers, a.seed)
    print(f"생성 완료: {p}")


if __name__ == "__main__":
    main()
