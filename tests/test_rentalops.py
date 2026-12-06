import asyncio
import math
import sqlite3

import pytest

from rentalops import pricepick, queries, seed
from rentalops.db import connect_ro


@pytest.fixture(scope="session")
def db(tmp_path_factory, monkeypatch_session):
    path = tmp_path_factory.mktemp("db") / "rental.db"
    seed.build(path, customers=300, seed=7)
    monkeypatch_session.setenv("RENTAL_DB", str(path))
    return path


@pytest.fixture(scope="session")
def monkeypatch_session():
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


@pytest.fixture
def conn(db):
    return connect_ro(db)


# ---------- 단계 판정 ----------

@pytest.mark.parametrize("count,amount,sms,expected", [
    (0, 0, 0, "정상"),
    (1, 30_000, 0, "일반"),
    (1, 30_000, 3, "주의"),        # 안내를 3번 받고도 미납이면 한 단계 위
    (2, 60_000, 1, "주의"),
    (3, 90_000, 0, "긴급"),
    (2, 300_000, 0, "긴급"),       # 금액이 크면 한 단계 위
    (6, 500_000, 9, "회수검토"),   # 최고 단계에서 더 올라가지 않음
])
def test_classify(count, amount, sms, expected):
    assert queries.classify(count, amount, sms) == expected


# ---------- 데이터 생성 ----------

def test_seed_is_deterministic(tmp_path):
    a, b = tmp_path / "a.db", tmp_path / "b.db"
    seed.build(a, customers=50, seed=1)
    seed.build(b, customers=50, seed=1)
    q = "SELECT COUNT(*), SUM(amount), SUM(paid_on IS NULL) FROM billings"
    assert sqlite3.connect(a).execute(q).fetchone() == sqlite3.connect(b).execute(q).fetchone()


def test_cancelled_contracts_have_no_billings(conn):
    n = conn.execute("""SELECT COUNT(*) FROM billings b JOIN contracts c ON c.id = b.contract_id
                        WHERE c.status = 'cancelled'""").fetchone()[0]
    assert n == 0


# ---------- 미납 집계: SQL 결과를 파이썬으로 다시 계산해 대조 ----------

def test_delinquent_matches_python_recount(conn):
    asof = queries.month_end("2026-10")
    expected = {}
    for r in conn.execute("SELECT contract_id, due_on, amount, paid_on FROM billings"):
        if r["due_on"] <= asof and (r["paid_on"] is None or r["paid_on"] > asof):
            c, a = expected.get(r["contract_id"], (0, 0))
            expected[r["contract_id"]] = (c + 1, a + r["amount"])
    got = {r["contract_id"]: (r["unpaid_count"], r["unpaid_amount"])
           for r in queries.delinquent_contracts("2026-10", conn)}
    assert got == expected


def test_partner_rates_add_up_to_summary(conn):
    s = queries.summary("2026-11", conn)
    p = queries.partner_delinquency("2026-11", conn)
    assert sum(r["active_contracts"] for r in p) == s["active_contracts"]
    assert sum(r["delinquent_contracts"] for r in p) == s["delinquent_contracts"]
    assert sum(s["by_stage"].values()) == s["delinquent_contracts"]
    assert 0 <= s["collection_rate"] <= 100


def test_bad_month_rejected():
    with pytest.raises(ValueError):
        queries.summary("2026-13")


# ---------- 정산 ----------

def test_settlement_excludes_cancelled_and_rounds_per_contract(conn):
    month = "2026-08"
    rows = queries.settlement(month, conn=conn)
    start, end = f"{month}-01", queries.month_end(month)
    for r in rows:
        contracts = conn.execute("""
            SELECT c.monthly_fee * c.term_months AS total, pr.supply_price FROM contracts c
            JOIN products pr ON pr.id = c.product_id JOIN partners pa ON pa.id = pr.partner_id
            WHERE c.status = 'active' AND c.delivered_on BETWEEN ? AND ? AND pa.name = ?""",
            (start, end, r["partner"])).fetchall()
        assert r["contracts"] == len(contracts)
        assert r["commission"] == sum(math.ceil(c["total"] * r["commission_rate"] / 100) for c in contracts)
        assert r["settlement_amount"] == sum(c["supply_price"] for c in contracts) + r["commission"]


# ---------- 읽기 전용 SQL ----------

@pytest.mark.parametrize("bad", [
    "DELETE FROM billings",
    "UPDATE billings SET paid_on = NULL",
    "SELECT 1; DROP TABLE billings",
    "PRAGMA table_info(billings)",
    "ATTACH DATABASE 'x.db' AS x",
])
def test_run_sql_rejects_writes(bad, conn):
    with pytest.raises(ValueError):
        queries.run_sql(bad, conn=conn)


def test_readonly_connection_blocks_writes_even_if_guard_bypassed(conn):
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM billings")


def test_run_sql_select_and_limit(conn):
    r = queries.run_sql("SELECT id FROM customers ORDER BY id", limit=5, conn=conn)
    assert r["columns"] == ["id"] and len(r["rows"]) == 5 and r["truncated"]


# ---------- 렌탈픽 ----------

def test_parse_won():
    assert pricepick.parse_won("월 53,500원") == 53500
    with pytest.raises(ValueError):
        pricepick.parse_won("문의")


def test_three_formats_normalize_to_same_shape():
    data = pricepick.load_all()
    assert data["알파렌탈"]["SKY-RF800"][36] == 54900          # JSON
    assert data["베타몰"]["SKY-RF800"][60] == 34900            # HTML 안 스크립트 문자열
    assert data["감마스토어"]["SKY-TV75"][48] == 45900         # CSV


def test_compare_finds_cheapest():
    r = pricepick.compare("SKY-RF800")
    row60 = next(x for x in r["rows"] if x["term"] == 60)
    assert row60["cheapest"] == {"name": "베타몰", "fee": 34900}
    assert row60["gap_vs_cheapest"] == 35900 - 34900


def test_one_broken_source_does_not_stop_comparison(tmp_path):
    for name in ("alpha_rental.json", "gamma_store.csv"):
        (tmp_path / name).write_text((pricepick.COMP_DIR / name).read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "beta_mall.html").write_text('<div data-model="X"><script class="price-data">{깨짐</script></div>',
                                             encoding="utf-8")
    r = pricepick.compare("SKY-RF800", comp_dir=tmp_path)
    assert "베타몰" in r["errors"]
    assert r["rows"][0]["cheapest"]["name"] == "알파렌탈"


# ---------- MCP 서버 ----------

def test_mcp_tools_registered_and_callable(db):
    import mcp_server

    async def run():
        names = {t.name for t in await mcp_server.server.list_tools()}
        assert {"delinquency_summary", "partner_delinquency_rates", "list_delinquent_customers",
                "customer_detail", "partner_settlement", "compare_rental_prices",
                "get_schema", "run_readonly_sql"} <= names
        return await mcp_server.server.call_tool("partner_delinquency_rates", {"month": "2026-11"})

    result = asyncio.run(run())
    assert result is not None
