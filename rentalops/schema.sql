-- 가상 렌탈 플랫폼의 채권·정산 데이터 모델 (모든 데이터는 가짜입니다)

CREATE TABLE partners (
  id              INTEGER PRIMARY KEY,
  name            TEXT NOT NULL UNIQUE,
  commission_rate REAL NOT NULL          -- 위탁판매 수수료율(%)
);

CREATE TABLE products (
  id           INTEGER PRIMARY KEY,
  partner_id   INTEGER NOT NULL REFERENCES partners(id),
  model        TEXT NOT NULL UNIQUE,
  name         TEXT NOT NULL,
  category     TEXT NOT NULL,
  supply_price INTEGER NOT NULL           -- 파트너사가 등록한 공급가
);

CREATE TABLE customers (
  id    INTEGER PRIMARY KEY,
  name  TEXT NOT NULL,
  phone TEXT NOT NULL                     -- 가짜 번호(010-0000-xxxx)
);

CREATE TABLE contracts (
  id            INTEGER PRIMARY KEY,
  customer_id   INTEGER NOT NULL REFERENCES customers(id),
  product_id    INTEGER NOT NULL REFERENCES products(id),
  term_months   INTEGER NOT NULL,         -- 36 / 48 / 60
  monthly_fee   INTEGER NOT NULL,
  contracted_on TEXT NOT NULL,
  delivered_on  TEXT,                     -- 인수 완료일 (취소 건은 NULL)
  status        TEXT NOT NULL CHECK (status IN ('active', 'cancelled'))
);

CREATE TABLE billings (
  id          INTEGER PRIMARY KEY,
  contract_id INTEGER NOT NULL REFERENCES contracts(id),
  seq         INTEGER NOT NULL,           -- 회차
  due_on      TEXT NOT NULL,
  amount      INTEGER NOT NULL,
  paid_on     TEXT,                       -- NULL이면 아직 미납
  UNIQUE (contract_id, seq)
);

CREATE TABLE sms_logs (
  id          INTEGER PRIMARY KEY,
  contract_id INTEGER NOT NULL REFERENCES contracts(id),
  sent_on     TEXT NOT NULL,
  template    TEXT NOT NULL
);

CREATE INDEX idx_billings_contract ON billings(contract_id);
CREATE INDEX idx_billings_due ON billings(due_on);
CREATE INDEX idx_contracts_product ON contracts(product_id);
