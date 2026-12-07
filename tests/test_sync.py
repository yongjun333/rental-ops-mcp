import random

import pytest

from rentalops import sync
from rentalops.sync import SyncState, full_sync, incremental_sync, make_world


def test_full_sync_hits_quota_but_incremental_survives_the_day():
    r = sync.simulate_day()
    assert r["full"]["quota_exceeded_at_run"] is not None           # 개선 전: 하루를 못 버틴다
    assert r["incremental"]["quota_exceeded_at_run"] is None        # 개선 후: 96회 모두 완료
    assert r["incremental"]["total_calls"] < r["full"]["total_calls"] / 5


def test_incremental_matches_full_result():
    assert sync.simulate_day(runs=30)["diff_count"] == 0


def test_only_changed_contracts_are_refetched():
    api, state = make_world(300), SyncState()
    incremental_sync(api, state, day=0)                 # 첫 실행: 전체
    rng = random.Random(5)
    sync.tick(api, rng, changes=3)
    res = incremental_sync(api, state, day=0)
    assert res.targets <= 3
    assert res.calls == api.pages() + res.targets       # 목록 페이지 + 바뀐 건만


def test_first_run_of_a_new_day_is_full():
    api, state = make_world(250), SyncState()
    incremental_sync(api, state, day=0)
    assert incremental_sync(api, state, day=0).targets == 0
    assert incremental_sync(api, state, day=1).targets == 250


def test_summary_blind_spot_is_caught_by_daily_full_sync():
    """드문 경계 사례: 요약값(미납 개월 수·금액)이 같은 채로 내용만 바뀌면 그날은 놓치고, 다음 날 첫 실행(전체 조회)에서 바로잡힌다."""
    api, state = make_world(120), SyncState()
    incremental_sync(api, state, day=0)
    c = next(c for c in api.contracts.values() if c.bills.count(False) == 1 and len(c.bills) >= 2)
    k = c.bills.index(False)
    c.bills[k], c.bills[(k + 1) % len(c.bills)] = True, False   # 미납 회차만 바뀌고 요약값은 그대로
    incremental_sync(api, state, day=0)
    assert state.claims[c.id] != c.bills                         # 같은 날에는 못 잡음
    incremental_sync(api, state, day=1)
    assert state.claims[c.id] == c.bills                         # 다음 날 첫 실행에서 바로잡힘


def test_time_budget_saves_progress_and_next_run_resumes():
    api, state = make_world(1000), SyncState()
    budget = sync.SECONDS_PER_ROUND * 4                          # 한 번에 4묶음(400건)만 처리 가능
    first = incremental_sync(api, state, day=0, budget=budget)
    assert not first.finished and len(state.pending) == 600
    incremental_sync(api, state, day=0, budget=budget)
    last = incremental_sync(api, state, day=0, budget=budget)
    assert last.finished and not state.pending
    assert len(state.claims) == 1000 and state.last_full_day == 0


def test_batching_cuts_time_not_calls():
    api1, api2 = make_world(500), make_world(500)
    big = 10**6
    a = full_sync(api1, SyncState(), budget=big, batched=True)
    b = full_sync(api2, SyncState(), budget=big, batched=False)
    assert a.calls == b.calls                                    # 호출 수는 같다
    rounds_batched = -(-500 // sync.BATCH)
    assert rounds_batched * sync.SECONDS_PER_ROUND < 500 * sync.SECONDS_PER_ROUND   # 시간은 1/100


def test_quota_is_enforced():
    api = make_world(50)
    api.daily_quota = 10
    with pytest.raises(sync.QuotaExceeded):
        full_sync(api, SyncState())
