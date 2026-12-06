"""렌탈 운영 MCP 서버.

Claude 같은 AI가 대화 중에 채권·정산·렌탈료 데이터를 직접 조회할 수 있게 도구로 공개합니다.
모든 도구는 읽기 전용입니다.

    python mcp_server.py            # stdio로 실행 (Claude Desktop / Claude Code에 연결)
"""
from __future__ import annotations

import functools

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from rentalops import pricepick, queries

server = MCPServer(
    "rental-ops",
    instructions=(
        "가상 렌탈 플랫폼의 채권(미납)·정산·경쟁사 렌탈료 데이터를 조회하는 도구입니다. "
        "월은 'YYYY-MM' 형식이며 데이터는 2026-01부터 2026-11까지 있습니다. "
        "정해진 도구로 답할 수 없는 질문은 get_schema로 구조를 확인한 뒤 run_readonly_sql을 쓰세요."
    ),
)


def tool(fn):
    """입력 오류(월 형식, 없는 고객, 쓰기 SQL 등)는 이유를 AI에게 그대로 돌려줘서 스스로 고쳐 다시 묻게 한다."""
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except (ValueError, LookupError, FileNotFoundError) as e:
            raise ToolError(str(e)) from e
    return server.tool()(wrapper)


@tool
def delinquency_summary(month: str) -> dict:
    """월말 기준 미납 현황 요약: 유효 계약 수, 미납 계약 수, 미납률(%), 미납 금액, 수납률(%), 단계별 인원."""
    return queries.summary(month)


@tool
def partner_delinquency_rates(month: str) -> list[dict]:
    """파트너사별 월말 미납률. 미납률이 높은 순으로 정렬해 돌려준다."""
    return queries.partner_delinquency(month)


@tool
def list_delinquent_customers(month: str, stage: str | None = None, partner: str | None = None,
                              limit: int = 20) -> list[dict]:
    """월말 기준 미납 계약 목록. stage(일반·주의·긴급·회수검토)와 partner로 거를 수 있다.
    위험 단계가 높고 금액이 큰 순서로 정렬된다."""
    rows = queries.delinquent_contracts(month)
    if stage:
        rows = [r for r in rows if r["stage"] == stage]
    if partner:
        rows = [r for r in rows if r["partner"] == partner]
    return rows[: max(1, min(limit, 200))]


@tool
def customer_detail(customer_id: int) -> dict:
    """고객 한 명의 계약, 회차별 청구·납부 내역, 안내 문자 기록."""
    return queries.customer_detail(customer_id)


@tool
def partner_settlement(month: str, partner: str | None = None) -> list[dict]:
    """파트너사 월 정산. 그 달에 인수 완료된 유효 계약만 포함하고(취소 제외),
    정산액 = 공급가 합계 + 위탁판매 수수료(계약 건별 올림 계산)."""
    return queries.settlement(month, partner)


@tool
def compare_rental_prices(model: str) -> dict:
    """우리 렌탈료와 가상 경쟁사 3곳의 36/48/60개월 렌탈료를 비교하고, 최저가와의 차이를 알려준다."""
    return pricepick.compare(model)


@tool
def get_schema() -> str:
    """데이터베이스 테이블 구조(CREATE TABLE 문)."""
    return queries.schema_text()


@tool
def run_readonly_sql(query: str, limit: int = 100) -> dict:
    """SELECT 문 한 개를 실행한다. 쓰기·변경 문장은 거부되고, DB 연결 자체도 읽기 전용이다."""
    return queries.run_sql(query, limit=max(1, min(limit, 500)))


if __name__ == "__main__":
    server.run()
