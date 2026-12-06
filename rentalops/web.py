"""채권관리 대시보드 웹앱.

    uvicorn rentalops.web:app --reload     # http://localhost:8000
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from . import pricepick, queries

app = FastAPI(title="렌탈 운영 대시보드 (데모)")
STATIC = Path(__file__).resolve().parent / "static"


def _wrap(fn, *a):
    try:
        return fn(*a)
    except (ValueError, LookupError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/summary/{month}")
def summary(month: str):
    return _wrap(queries.summary, month)


@app.get("/api/partners/{month}")
def partners(month: str):
    return _wrap(queries.partner_delinquency, month)


@app.get("/api/delinquent/{month}")
def delinquent(month: str, stage: str | None = None):
    rows = _wrap(queries.delinquent_contracts, month)
    return [r for r in rows if not stage or r["stage"] == stage]


@app.get("/api/customer/{customer_id}")
def customer(customer_id: int):
    return _wrap(queries.customer_detail, customer_id)


@app.get("/api/settlement/{month}")
def settlement(month: str):
    return _wrap(queries.settlement, month)


@app.get("/api/models")
def models():
    return list(pricepick.our_prices())


@app.get("/api/prices/{model}")
def prices(model: str):
    return _wrap(pricepick.compare, model)
