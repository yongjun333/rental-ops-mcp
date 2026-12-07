"""외부 API 호출량 최적화: 전체 조회 vs 변경분 조회.

실무 배경
- 운영 데이터는 외부 관리자 API에서 가져와야 했고, 계정 전체가 하루 호출 한도(2만 회)를 공유했다.
- 계약마다 상세(청구 내역)를 따로 불러야 해서, 15분마다 전부 다시 부르면 한도를 넘겼다.
- 한 번 실행할 수 있는 시간도 정해져 있어서(6분), 대상이 많으면 중간에 끊겼다.

해결 방식 (이 모듈이 재현하는 것)
1. 목록 API의 요약값(미납 개월 수, 미납 금액)을 직전 스냅샷과 비교해, 바뀐 계약만 상세를 다시 부른다.
2. 요약값만으로 놓치는 변화가 있을 수 있으니, 그날 첫 실행은 전체를 다시 조회해 기준을 새로 맞춘다.
3. 상세 호출은 100건씩 묶어 병렬로 보낸다(호출 수는 같지만 실행 시간이 줄어든다).
4. 실행 시간 예산을 넘기면 진행 위치를 저장하고 멈췄다가, 다음 실행에서 이어받는다.
5. 바꾸기 전에 전체 조회 결과와 변경분 조회 결과를 대조해 차이가 0건인지 확인한다.

여기의 API, 데이터, 수치는 모두 시뮬레이션입니다.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field


class QuotaExceeded(RuntimeError):
    pass


# ---------------------------------------------------------------- 가짜 외부 API

@dataclass
class Contract:
    id: int
    monthly_fee: int
    bills: list[bool]          # 회차별 납부 여부 (True = 납부)

    def summary(self) -> tuple[int, int]:
        unpaid = sum(1 for b in self.bills if not b)
        return unpaid, unpaid * self.monthly_fee


@dataclass
class FakeRentalAPI:
    """호출 한도가 있는 외부 API. 목록은 페이지 단위, 상세는 계약 단위로만 줄 수 있다."""
    contracts: dict[int, Contract]
    daily_quota: int = 20_000
    page_size: int = 100
    calls: int = 0

    def _spend(self, n: int = 1) -> None:
        if self.calls + n > self.daily_quota:
            raise QuotaExceeded(f"하루 호출 한도 {self.daily_quota:,}회를 넘었습니다")
        self.calls += n

    def list_page(self, page: int) -> list[dict]:
        """목록 API: 계약 id와 요약값(미납 개월 수, 미납 금액)만 준다."""
        self._spend()
        ids = sorted(self.contracts)[page * self.page_size:(page + 1) * self.page_size]
        return [{"id": i, "unpaid_months": self.contracts[i].summary()[0],
                 "unpaid_amount": self.contracts[i].summary()[1]} for i in ids]

    def pages(self) -> int:
        return -(-len(self.contracts) // self.page_size)

    def fetch_claims(self, ids: list[int]) -> dict[int, list[bool]]:
        """상세 API를 여러 건 한꺼번에 보낸다(fetchAll). 호출 수는 건수만큼 든다."""
        self._spend(len(ids))
        return {i: list(self.contracts[i].bills) for i in ids}

    def reset_day(self) -> None:
        self.calls = 0


def make_world(n: int = 700, seed: int = 1) -> FakeRentalAPI:
    rng = random.Random(seed)
    cs = {}
    for i in range(1, n + 1):
        months = rng.randint(1, 12)
        bills = [rng.random() > 0.06 for _ in range(months)]
        cs[i] = Contract(i, rng.choice([19_900, 29_900, 39_900, 52_900]), bills)
    return FakeRentalAPI(cs)


def tick(api: FakeRentalAPI, rng: random.Random, changes: int = 4) -> None:
    """실행 사이에 일어나는 일: 일부 고객이 밀린 회차를 납부하거나, 새로 미납이 생긴다."""
    for c in rng.sample(list(api.contracts.values()), changes):
        unpaid = [k for k, b in enumerate(c.bills) if not b]
        if unpaid and rng.random() < 0.7:
            c.bills[unpaid[0]] = True
        else:
            c.bills[rng.randrange(len(c.bills))] = False


# ---------------------------------------------------------------- 동기화 로직

BATCH = 100              # fetchAll 한 번에 묶는 건수
SECONDS_PER_ROUND = 2.0  # 묶음 하나(병렬 요청) 왕복에 걸리는 시간(가정)
RUN_BUDGET = 360.0       # 실행 1회 시간 예산(초) = 6분


@dataclass
class SyncState:
    """실행 사이에 남겨 두는 상태 (실무에서는 PropertiesService/시트에 저장)."""
    snapshot: dict[int, tuple[int, int]] = field(default_factory=dict)   # id → 요약값
    claims: dict[int, list[bool]] = field(default_factory=dict)          # id → 상세
    last_full_day: int = -1
    pending: list[int] = field(default_factory=list)                     # 시간 초과로 못 끝낸 대상
    pending_summary: dict[int, tuple[int, int]] = field(default_factory=dict)


@dataclass
class RunResult:
    calls: int
    targets: int
    finished: bool
    full: bool


def _fetch_in_batches(api: FakeRentalAPI, ids: list[int], budget: float, batched: bool):
    """시간 예산 안에서 상세를 가져온다. 다 못 하면 남은 id를 돌려준다."""
    got: dict[int, list[bool]] = {}
    size = BATCH if batched else 1
    spent = 0.0
    i = 0
    while i < len(ids):
        if spent + SECONDS_PER_ROUND > budget:
            break
        chunk = ids[i:i + size]
        got.update(api.fetch_claims(chunk))
        spent += SECONDS_PER_ROUND
        i += size
    return got, ids[i:]


def full_sync(api: FakeRentalAPI, state: SyncState, budget: float = RUN_BUDGET,
              batched: bool = True) -> RunResult:
    """매번 전체 상세를 다시 부르는 방식 (개선 전)."""
    before = api.calls
    summaries = {r["id"]: (r["unpaid_months"], r["unpaid_amount"])
                 for p in range(api.pages()) for r in api.list_page(p)}
    got, left = _fetch_in_batches(api, sorted(summaries), budget, batched)
    state.claims.update(got)
    state.snapshot.update({i: summaries[i] for i in got})
    return RunResult(api.calls - before, len(summaries), not left, True)


def incremental_sync(api: FakeRentalAPI, state: SyncState, day: int,
                     budget: float = RUN_BUDGET) -> RunResult:
    """변경분만 다시 부르는 방식 (개선 후)."""
    before = api.calls
    summaries = {r["id"]: (r["unpaid_months"], r["unpaid_amount"])
                 for p in range(api.pages()) for r in api.list_page(p)}

    first_of_day = state.last_full_day != day
    if state.pending:                       # 지난 실행에서 못 끝낸 것부터 이어받는다
        targets = list(state.pending)
        targets += [i for i, s in summaries.items() if i not in state.pending and state.snapshot.get(i) != s]
    elif first_of_day:                      # 그날 첫 실행은 전체를 다시 맞춘다
        targets = sorted(summaries)
    else:                                   # 요약값이 바뀐 계약과 새 계약만
        targets = [i for i, s in summaries.items() if state.snapshot.get(i) != s]

    got, left = _fetch_in_batches(api, targets, budget, batched=True)
    state.claims.update(got)
    state.snapshot.update({i: summaries[i] for i in got})
    state.pending = left
    if first_of_day and not left:
        state.last_full_day = day
    return RunResult(api.calls - before, len(targets), not left, first_of_day)


def diff(a: dict[int, list[bool]], b: dict[int, list[bool]]) -> list[int]:
    """두 방식의 결과가 다른 계약 id. 0건이어야 운영에 반영한다."""
    return sorted(i for i in set(a) | set(b) if a.get(i) != b.get(i))


# ---------------------------------------------------------------- 하루 시뮬레이션

def simulate_day(n_contracts: int = 700, runs: int = 96, changes: int = 4, seed: int = 1) -> dict:
    """15분 주기(하루 96회)로 같은 세상을 두 방식으로 동기화해 호출 수와 결과를 비교한다."""
    out = {}
    for mode in ("full", "incremental"):
        api, rng, state = make_world(n_contracts, seed), random.Random(seed + 100), SyncState()
        calls, failed_at = [], None
        for r in range(runs):
            try:
                res = full_sync(api, state) if mode == "full" else incremental_sync(api, state, day=0)
                calls.append(res.calls)
            except QuotaExceeded:
                failed_at = r
                break
            tick(api, rng, changes)
        truth = {i: list(c.bills) for i, c in api.contracts.items()}
        out[mode] = {"total_calls": api.calls, "runs_completed": len(calls),
                     "quota_exceeded_at_run": failed_at, "state": state, "truth": truth}

    # 마지막 실행 직후 시점 기준으로, 두 방식이 본 결과를 대조한다
    api = make_world(n_contracts, seed)
    rng = random.Random(seed + 100)
    full_state, inc_state = SyncState(), SyncState()
    api.daily_quota = 10**9                      # 대조용이라 한도는 끈다
    for _ in range(runs):
        full_sync(api, full_state)
        incremental_sync(api, inc_state, day=0)
        tick(api, rng, changes)
    full_sync(api, full_state)
    incremental_sync(api, inc_state, day=0)
    out["diff_count"] = len(diff(full_state.claims, inc_state.claims))
    for mode in ("full", "incremental"):
        out[mode].pop("state"), out[mode].pop("truth")
    return out


def main() -> None:
    r = simulate_day()
    f, i = r["full"], r["incremental"]
    print("하루 96회(15분 주기), 계약 700건, 실행 사이 변경 4건 가정 — 한도 20,000회")
    print(f"  전체 조회 : {f['total_calls']:>6,}회 사용", end="")
    print(f" → {f['quota_exceeded_at_run'] + 1}번째 실행에서 한도 초과" if f["quota_exceeded_at_run"] is not None else "")
    print(f"  변경분 조회: {i['total_calls']:>6,}회 사용, {i['runs_completed']}회 모두 완료")
    print(f"  결과 대조 : 차이 {r['diff_count']}건")


if __name__ == "__main__":
    main()
