"""렌탈픽: 경쟁사 렌탈료 비교.

실제 렌탈사 사이트에 접속하지 않습니다. `data/competitors/`의 가상 렌탈사 3곳은
실무에서 만나는 세 가지 데이터 형태를 흉내 냅니다.

- 알파렌탈: JSON API 응답 (개월 수가 숫자, 요금이 숫자)
- 베타몰: HTML 페이지 안 스크립트에 박힌 가격 문자열 ("월 53,500원")
- 감마스토어: CSV 요금표 (주석 줄 포함)

사이트마다 어댑터 하나를 두고, 모두 같은 모양 {model: {months: fee}}으로 정규화한 뒤 비교합니다.
"""
from __future__ import annotations

import csv
import json
import re
from html.parser import HTMLParser
from pathlib import Path

from .db import ROOT, connect_ro

COMP_DIR = ROOT / "data" / "competitors"
TERMS = (36, 48, 60)

Prices = dict[str, dict[int, int]]


def parse_won(text: str) -> int:
    """'월 53,500원' → 53500"""
    digits = re.sub(r"[^\d]", "", text)
    if not digits:
        raise ValueError(f"가격을 읽을 수 없습니다: {text!r}")
    return int(digits)


def load_alpha(path: Path) -> Prices:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {it["modelCode"]: {int(p["months"]): int(p["fee"]) for p in it["plans"]} for it in data["items"]}


class _BetaParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.model: str | None = None
        self.in_price = False
        self.out: Prices = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "div" and "data-model" in a:
            self.model = a["data-model"]
        elif tag == "script" and a.get("class") == "price-data":
            self.in_price = True

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_price = False

    def handle_data(self, data):
        if self.in_price and self.model and data.strip():
            raw = json.loads(data)
            self.out[self.model] = {int(k): parse_won(v) for k, v in raw.items()}


def load_beta(path: Path) -> Prices:
    p = _BetaParser()
    p.feed(path.read_text(encoding="utf-8"))
    return p.out


def load_gamma(path: Path) -> Prices:
    lines = [l for l in path.read_text(encoding="utf-8").splitlines() if l and not l.startswith("#")]
    out: Prices = {}
    for row in csv.DictReader(lines):
        out.setdefault(row["model"], {})[int(row["term"])] = int(row["monthly_price"])
    return out


SOURCES = {
    "알파렌탈": ("alpha_rental.json", load_alpha),
    "베타몰": ("beta_mall.html", load_beta),
    "감마스토어": ("gamma_store.csv", load_gamma),
}


def load_all(comp_dir: Path = COMP_DIR) -> dict[str, Prices]:
    """한 곳이 깨져도 나머지는 비교되도록 소스별로 오류를 따로 잡는다."""
    result: dict[str, Prices] = {}
    for name, (fname, loader) in SOURCES.items():
        try:
            result[name] = loader(comp_dir / fname)
        except Exception as e:  # noqa: BLE001
            result[name] = {"_error": str(e)}  # type: ignore[dict-item]
    return result


# 우리 렌탈료는 seed.py의 상품표와 같은 값을 쓴다
def our_prices() -> Prices:
    from .seed import PRODUCTS
    return {m: dict(zip(TERMS, fees)) for _, m, _, _, _, fees in PRODUCTS}


def compare(model: str, comp_dir: Path = COMP_DIR) -> dict:
    ours = our_prices()
    if model not in ours:
        raise LookupError(f"모델 {model}은 우리 상품에 없습니다. 예: {', '.join(list(ours)[:4])}")
    sources = load_all(comp_dir)
    rows = []
    for term in TERMS:
        competitors = {n: p.get(model, {}).get(term) for n, p in sources.items() if "_error" not in p}
        found = {n: v for n, v in competitors.items() if v is not None}
        cheapest = min(found.items(), key=lambda kv: kv[1]) if found else None
        our = ours[model].get(term)
        rows.append({
            "term": term,
            "ours": our,
            "competitors": competitors,
            "cheapest": {"name": cheapest[0], "fee": cheapest[1]} if cheapest else None,
            "gap_vs_cheapest": (our - cheapest[1]) if (cheapest and our) else None,
        })
    errors = {n: p["_error"] for n, p in sources.items() if "_error" in p}
    return {"model": model, "rows": rows, "errors": errors}


def product_name(model: str) -> str | None:
    try:
        r = connect_ro().execute("SELECT name FROM products WHERE model = ?", (model,)).fetchone()
        return r[0] if r else None
    except FileNotFoundError:
        return None
