# rental-ops-mcp

렌탈 플랫폼의 **미납(채권) 관리, 파트너사 정산, 경쟁사 렌탈료 비교**를 하나로 묶은 운영 도구입니다. 같은 데이터를 두 가지 방식으로 씁니다.

- **웹 대시보드**: 운영자가 화면으로 봅니다.
- **MCP 서버**: Claude 같은 AI가 대화 중에 직접 조회합니다. 예를 들어 "이번 달 미납률이 제일 높은 파트너사는?"이라고 물으면 AI가 도구를 호출해 실제 데이터로 답합니다.

> **모든 데이터는 가짜입니다.** 실제 렌탈 플랫폼에서 미납 관리와 정산을 맡으며 만들었던 도구의 구조를, 회사 코드와 데이터 없이 처음부터 다시 만든 데모입니다. 파트너사, 상품, 고객, 경쟁사 이름은 모두 지어낸 것입니다.

![대시보드](docs/dashboard.png)

## 왜 만들었나

실무에서 미납 관리를 혼자 맡았는데, 고객이 늘수록 매일 화면 데이터를 엑셀로 옮기는 일만으로 하루가 갔습니다. 그래서 데이터를 자동으로 모아 미납 단계를 판정하고, 정산과 경쟁사 가격 조사까지 도구로 만들었습니다. 이 저장소는 그 경험을 공개 가능한 형태로 재현하고, 여기에 **AI가 직접 쓸 수 있는 MCP 인터페이스**를 더한 버전입니다.

## 구성

```
rentalops/
  schema.sql     파트너사·상품·고객·계약·청구·문자 기록 테이블
  seed.py        가짜 데이터 생성 (시드 고정, 실행마다 같은 결과)
  queries.py     미납·수납률·정산 집계 (SQL), 미납 단계 판정
  pricepick.py   렌탈픽: 형식이 다른 경쟁사 데이터 3종을 정규화해 비교
  web.py         FastAPI 대시보드 API, static/index.html 화면
mcp_server.py    MCP 서버 (도구 8개, 모두 읽기 전용)
sql/examples.sql 실무 질문을 SQL로 푼 예시 (윈도 함수, CTE)
tests/           pytest 25개
```

## 핵심 로직

**미납 단계 판정**: 미납 회차 수로 기본 단계(일반, 주의, 긴급, 회수검토)를 정합니다. 미납액이 30만 원 이상이거나, 안내 문자를 3번 이상 받고도 미납이면 한 단계 올립니다. 기준이 코드 한 곳(`queries.classify`)에 모여 있어서, 운영 기준이 바뀌면 그곳만 고치면 됩니다.

**미납률과 수납률**: 미납률은 월말 기준 "미납 회차가 있는 계약 수 ÷ 유효 계약 수"입니다. 수납률은 "그 달 청구분과 이월 미납분을 합친 금액 중 월말까지 받은 비율"입니다. 이월분을 넣지 않으면 수납률이 실제보다 좋아 보이기 때문에 포함했습니다.

**정산**: 그 달에 인수 완료된 유효 계약만 넣고, 취소 계약은 뺍니다. 정산액은 공급가에 위탁판매 수수료를 더한 금액입니다. 수수료는 **계약 건별로 올림한 뒤 합산**합니다. 총액에 한 번만 올림하면 파트너사 정산서와 원 단위가 어긋나기 때문입니다.

**렌탈픽**: 경쟁사마다 데이터 형태가 다른 상황을 재현했습니다. JSON API, HTML 안에 박힌 "월 53,500원" 문자열, 주석이 섞인 CSV입니다. 사이트마다 어댑터 하나를 두고 같은 형태로 맞춘 뒤 비교합니다. 한 곳이 깨져도 나머지는 계속 비교되고, 깨진 곳은 따로 표시됩니다. 실제 사이트에는 접속하지 않습니다.

## MCP 도구

| 도구 | 하는 일 |
|---|---|
| `delinquency_summary` | 월말 미납 현황 요약 (미납률, 수납률, 단계별 인원) |
| `partner_delinquency_rates` | 파트너사별 미납률 |
| `list_delinquent_customers` | 미납 고객 목록 (단계·파트너사로 거르기) |
| `customer_detail` | 고객의 계약, 회차별 납부, 문자 기록 |
| `partner_settlement` | 파트너사 월 정산 |
| `compare_rental_prices` | 우리 렌탈료와 경쟁사 비교 |
| `get_schema` | 테이블 구조 |
| `run_readonly_sql` | 위 도구로 답이 안 되는 질문을 SQL로 직접 조회 |

**안전장치**: AI가 데이터를 바꿀 수 없도록 두 겹으로 막았습니다. 먼저 `run_readonly_sql`은 SELECT 한 문장만 받습니다. 그리고 DB 연결 자체가 읽기 전용(`mode=ro`)이라, 검사를 통과하는 쓰기 문장이 있더라도 실행되지 않습니다. 잘못된 입력에는 이유를 그대로 돌려줘서 AI가 스스로 고쳐 다시 물을 수 있게 했습니다.

## 실행

```bash
pip install -r requirements.txt
python -m rentalops.seed                 # 가짜 데이터 생성 → data/rental.db

uvicorn rentalops.web:app --reload       # 대시보드: http://localhost:8000
python mcp_server.py                     # MCP 서버 (stdio)

pip install -r requirements-dev.txt && pytest
```

**Claude Desktop에 연결하기**: `claude_desktop_config.json`에 아래 내용을 추가합니다.

```json
{
  "mcpServers": {
    "rental-ops": {
      "command": "python",
      "args": ["/절대경로/rental-ops-mcp/mcp_server.py"]
    }
  }
}
```

**Claude Code에 연결하기**: `claude mcp add rental-ops -- python /절대경로/rental-ops-mcp/mcp_server.py`

연결한 뒤 이렇게 물어보면 됩니다. "2026-11 기준 미납률이 가장 높은 파트너사와, 그 파트너사의 긴급 단계 고객을 알려줘." "SKY-RF800은 경쟁사보다 비싸?"

## 기술

Python, SQLite, SQL(CTE, 윈도 함수), FastAPI, MCP Python SDK, pytest, HTML/JavaScript. Claude Code로 구현했고, 데이터 모델과 판정 기준, 정산 규칙은 실무 경험을 바탕으로 직접 정했습니다.
