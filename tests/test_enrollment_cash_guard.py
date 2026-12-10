"""createMemberEnrollment must not record cash outside the caja.

The corte de caja only counts cash tenders of POS sales, so a cash alta through
this mutation would leave money in the drawer that the corte never expects (even
with the caja open). The desktop app charges altas with createSale; this guards
outdated clients. Non-cash and pending payments keep working.
"""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.graphql.memberships import mutations as membership_mutations
from app.graphql.memberships.mutations import CASH_ENROLLMENT_REQUIRES_POS, MembershipMutation
from app.graphql.memberships.types import CreateMemberEnrollmentInput


class _Db:
    def __init__(self):
        self.rolled_back = 0

    async def rollback(self):
        self.rolled_back += 1


def _input(**overrides):
    data = dict(full_name="Ana López", plan_id=2, payment_amount=650,
                start_at=datetime(2026, 12, 10, tzinfo=timezone.utc), template_id=12, seat_id=3)
    data.update(overrides)
    return CreateMemberEnrollmentInput(**data)


@pytest.fixture
def enrollment_calls(monkeypatch):
    calls = []

    async def permitted(*_args, **_kwargs):
        return None

    async def fake_enrollment(**kwargs):
        calls.append(kwargs)
        raise RuntimeError("stop after the guard")  # the write path itself is covered elsewhere

    monkeypatch.setattr(membership_mutations, "require_capability", permitted)
    monkeypatch.setattr(membership_mutations, "create_member_enrollment_with_standing_booking", fake_enrollment)
    return calls


@pytest.mark.asyncio
@pytest.mark.parametrize("method,status", [("cash", "COMPLETED"), ("Efectivo", "completed"), ("cash", None)])
async def test_cash_alta_is_refused_before_writing_anything(enrollment_calls, method, status):
    db = _Db()
    info = SimpleNamespace(context=SimpleNamespace(db=db, account_id=8))

    result = await MembershipMutation().create_member_enrollment(
        info, _input(payment_method=method, payment_status=status),
    )

    assert result.member is None and result.subscription is None and result.payment is None
    assert result.message == CASH_ENROLLMENT_REQUIRES_POS
    assert enrollment_calls == [] and db.rolled_back == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("method,status", [("card", "COMPLETED"), ("transfer", "COMPLETED"), ("cash", "PENDING")])
async def test_alta_that_does_not_put_cash_in_the_drawer_still_goes_through(enrollment_calls, method, status):
    info = SimpleNamespace(context=SimpleNamespace(db=_Db(), account_id=8))

    result = await MembershipMutation().create_member_enrollment(
        info, _input(payment_method=method, payment_status=status),
    )

    assert len(enrollment_calls) == 1
    assert enrollment_calls[0]["payment_method"] == method
    assert result.message != CASH_ENROLLMENT_REQUIRES_POS


def test_default_payment_method_of_the_input_is_treated_as_cash():
    assert membership_mutations._is_completed_cash_enrollment(_input().payment_method, _input().payment_status)
