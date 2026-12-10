"""An alta charged through the POS lands in the open caja and its corte.

This is the desktop app's new path for "+ Nuevo Socio" (it used to call
createMemberEnrollment, whose payment never reached the corte). The fixed class
and the bike chosen in the alta form must still produce the standing booking.
"""
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.core.timezones import local_date, local_datetime
from app.crud.pos.cash_sessions import compute_expected_cash, get_open_cash_session, open_cash_session
from app.crud.pos.sales import SaleLineInput, SalePaymentInput, create_sale
from app.models import MembershipPlan, Payment, People, Reservation, StandingBooking
from tests.special_event_factories import make_account, make_class_type, make_template, make_venue


async def _fixed_schedule(db):
    venue, seats = await make_venue(db)
    ctype = await make_class_type(db)
    templates = [await make_template(db, venue, ctype, at=time(20), weekday=d % 7) for d in range(1, 6)]
    plan = MembershipPlan(name="Paquete alta POS", price=Decimal("650"), duration_value=1, duration_unit="week",
                          fixed_time_slot=True, plan_type="fixed_schedule", class_limit=14, is_active=True)
    db.add(plan)
    await db.flush()
    day = local_date(datetime.now(timezone.utc)) + timedelta(days=20)
    day += timedelta(days=(-day.weekday()) % 7)
    start = local_datetime(day, time(8)).astimezone(timezone.utc)
    return plan, templates, seats, start


def _alta(plan, template, seat, start):
    return SaleLineInput(
        line_type="membership_new", full_name="Ana Alta POS", phone_number="5512345678",
        plan_id=plan.id, template_id=template.id, seat_id=seat.id, start_at=start, unit_price=650,
    )


async def test_cash_alta_with_class_and_bike_lands_in_the_open_caja_corte(db):
    plan, templates, seats, start = await _fixed_schedule(db)
    cashier = await make_account(db)
    caja = await open_cash_session(db, opened_by=cashier.id, opening_float=200, commit=False)

    sale = await create_sale(
        db, line_items=[_alta(plan, templates[2], seats[3], start)],
        tenders=[SalePaymentInput("cash", 700)], sold_by=cashier.id, commit=False,
    )

    assert sale.cash_session_id == caja.id and sale.status == "completed"
    item = sale.line_items[0]
    person = await db.get(People, sale.person_id)
    assert person.full_name == "Ana Alta POS" and item.meta["person_id"] == person.id
    payment = await db.get(Payment, item.payment_id)
    assert payment.method == "cash" and payment.amount == Decimal("650")
    booking = await db.get(StandingBooking, item.meta["standing_booking_id"])
    assert booking.person_id == person.id and booking.seat_id == seats[3].id
    assert await db.scalar(select(func.count(Reservation.id)).where(
        Reservation.subscription_id == item.subscription_id)) > 0
    # Fondo 200 + 650 kept in the drawer (700 tendered, 50 change handed back).
    assert await compute_expected_cash(db, caja) == Decimal("850")


async def test_cash_alta_without_open_caja_is_refused_and_creates_nobody(db):
    plan, templates, seats, start = await _fixed_schedule(db)
    assert await get_open_cash_session(db) is None

    with pytest.raises(ValueError, match="Abre la caja"):
        await create_sale(db, line_items=[_alta(plan, templates[2], seats[3], start)],
                          tenders=[SalePaymentInput("cash", 650)], commit=False)

    assert await db.scalar(select(func.count(People.id)).where(People.full_name == "Ana Alta POS")) == 0
