import math
from collections import defaultdict
from datetime import UTC, datetime

from app.core.config import settings
from app.models.billing import PricePlan, Wallet, WalletLedger
from app.models.identity import Clinic, new_id
from app.models.voice_calls import Call
from app.services.appointments import IST
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


async def ensure_default_plan(db: AsyncSession) -> PricePlan:
    plan = (
        await db.execute(
            select(PricePlan).where(PricePlan.is_default.is_(True)).limit(1)
        )
    ).scalar_one_or_none()
    if plan is not None:
        return plan
    plan = PricePlan(
        name="Standard India Voice",
        per_second_paise=settings.default_per_second_paise,
        whatsapp_paise=settings.default_whatsapp_paise,
        provider_cost_per_second_paise=settings.default_provider_cost_per_second_paise,
        is_default=True,
    )
    db.add(plan)
    await db.flush()
    return plan


async def update_default_plan(
    db: AsyncSession,
    *,
    per_second_paise: int,
    whatsapp_paise: int,
    provider_cost_per_second_paise: int,
    name: str | None = None,
) -> PricePlan:
    existing = (
        await db.execute(select(PricePlan).where(PricePlan.is_default.is_(True)))
    ).scalars().all()
    for p in existing:
        p.is_default = False
    plan = PricePlan(
        name=(name or "Standard India Voice").strip()[:120],
        per_second_paise=per_second_paise,
        whatsapp_paise=whatsapp_paise,
        provider_cost_per_second_paise=provider_cost_per_second_paise,
        is_default=True,
    )
    db.add(plan)
    await db.flush()
    return plan


async def ensure_wallet(db: AsyncSession, clinic_id: str) -> tuple[Wallet, PricePlan]:
    wallet = (
        await db.execute(select(Wallet).where(Wallet.clinic_id == clinic_id))
    ).scalar_one_or_none()
    plan = (
        await db.get(PricePlan, wallet.price_plan_id)
        if wallet is not None and wallet.price_plan_id
        else None
    )
    if plan is None:
        plan = await ensure_default_plan(db)
    if wallet is None:
        wallet = Wallet(clinic_id=clinic_id, price_plan_id=plan.id, balance_paise=0)
        db.add(wallet)
        await db.flush()
    elif wallet.price_plan_id is None:
        wallet.price_plan_id = plan.id
    return wallet, plan


async def has_sufficient_balance(db: AsyncSession, clinic_id: str) -> bool:
    wallet = (
        await db.execute(select(Wallet).where(Wallet.clinic_id == clinic_id))
    ).scalar_one_or_none()
    if wallet is None:
        return False
    plan = (
        await db.get(PricePlan, wallet.price_plan_id) if wallet.price_plan_id else None
    ) or await ensure_default_plan(db)
    min_reserve = max(1, plan.per_second_paise * 60)
    return wallet.balance_paise >= min_reserve


async def credit_wallet(
    db: AsyncSession,
    *,
    clinic_id: str,
    amount_paise: int,
    note: str,
    actor_user_id: str | None,
    entry_type: str = "credit",
    idempotency_key: str | None = None,
) -> tuple[Wallet, WalletLedger, bool]:
    if entry_type == "credit" and amount_paise <= 0:
        raise ValueError("Credit amount must be positive")
    if entry_type not in ("credit", "adjustment"):
        raise ValueError("entry_type must be credit or adjustment")

    wallet, _ = await ensure_wallet(db, clinic_id)
    wallet = (
        await db.execute(select(Wallet).where(Wallet.id == wallet.id).with_for_update())
    ).scalar_one()
    idem = idempotency_key or f"{entry_type}:{new_id()}"
    existing = (
        await db.execute(
            select(WalletLedger).where(
                WalletLedger.clinic_id == clinic_id, WalletLedger.idempotency_key == idem
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return wallet, existing, False

    now = datetime.now(UTC)
    wallet.balance_paise += amount_paise
    wallet.updated_at = now
    if wallet.balance_paise > wallet.low_balance_threshold_paise:
        wallet.low_balance_alerted_at = None
    elif wallet.low_balance_alerted_at is None:
        wallet.low_balance_alerted_at = now

    row = WalletLedger(
        clinic_id=clinic_id,
        wallet_id=wallet.id,
        entry_type=entry_type,
        amount_paise=amount_paise,
        balance_after_paise=wallet.balance_paise,
        idempotency_key=idem,
        note=note.strip()[:250],
        created_by_user_id=actor_user_id,
    )
    db.add(row)
    await db.flush()
    return wallet, row, True


async def bill_call_end(
    db: AsyncSession, *, call_id: str, measured_provider_cost_paise: int | None = None
) -> WalletLedger | None:
    call = await db.get(Call, call_id)
    if call is None:
        return None
    idem = f"call:{call.id}"
    existing = (
        await db.execute(
            select(WalletLedger).where(
                WalletLedger.clinic_id == call.clinic_id, WalletLedger.idempotency_key == idem
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    seconds = math.ceil(max(0, call.duration_sec or 0))
    if seconds <= 0:
        return None

    wallet, plan = await ensure_wallet(db, call.clinic_id)
    wallet = (
        await db.execute(select(Wallet).where(Wallet.id == wallet.id).with_for_update())
    ).scalar_one()
    charge = seconds * plan.per_second_paise
    if measured_provider_cost_paise is not None:
        provider_cost = max(0, int(measured_provider_cost_paise))
    elif (call.provider_cost_paise or 0) > 0:
        provider_cost = int(call.provider_cost_paise)
    else:
        provider_cost = seconds * plan.provider_cost_per_second_paise
    now = datetime.now(UTC)

    wallet.balance_paise -= charge
    wallet.updated_at = now
    if wallet.balance_paise <= wallet.low_balance_threshold_paise and wallet.low_balance_alerted_at is None:
        wallet.low_balance_alerted_at = now

    call.billed_paise = charge
    call.provider_cost_paise = provider_cost

    row = WalletLedger(
        clinic_id=call.clinic_id,
        wallet_id=wallet.id,
        entry_type="debit",
        amount_paise=-charge,
        balance_after_paise=wallet.balance_paise,
        call_id=call.id,
        idempotency_key=idem,
        note=f"Call {call.direction}/{call.call_type} ({seconds}s @ {plan.per_second_paise}p/s)",
    )
    db.add(row)
    await db.flush()
    return row


async def get_clinic_billing_summary(db: AsyncSession, clinic_id: str) -> dict:
    wallet, plan = await ensure_wallet(db, clinic_id)
    per_min_paise = max(1, plan.per_second_paise * 60)
    available_minutes = max(0, wallet.balance_paise) // per_min_paise

    ledger_rows = list(
        (
            await db.execute(
                select(WalletLedger)
                .where(WalletLedger.clinic_id == clinic_id)
                .order_by(WalletLedger.created_at.desc())
                .limit(100)
            )
        ).scalars()
    )

    calls = list(
        (
            await db.execute(
                select(Call)
                .where(Call.clinic_id == clinic_id, Call.duration_sec > 0)
                .order_by(Call.created_at.desc())
                .limit(500)
            )
        ).scalars()
    )
    by_day: dict[str, dict] = defaultdict(
        lambda: {"calls": 0, "duration_sec": 0, "billed_paise": 0}
    )
    for c in calls:
        dt = c.created_at if c.created_at.tzinfo else c.created_at.replace(tzinfo=UTC)
        day_key = dt.astimezone(IST).date().isoformat()
        by_day[day_key]["calls"] += 1
        by_day[day_key]["duration_sec"] += int(c.duration_sec or 0)
        by_day[day_key]["billed_paise"] += int(c.billed_paise or 0)

    usage_by_day = [
        {"date": d, **by_day[d]} for d in sorted(by_day.keys(), reverse=True)[:30]
    ]

    return {
        "clinic_id": clinic_id,
        "balance_paise": wallet.balance_paise,
        "available_minutes": available_minutes,
        "low_balance_threshold_paise": wallet.low_balance_threshold_paise,
        "low_balance": wallet.balance_paise <= wallet.low_balance_threshold_paise,
        "price_plan": {
            "id": plan.id,
            "name": plan.name,
            "per_second_paise": plan.per_second_paise,
            "whatsapp_paise": plan.whatsapp_paise,
        },
        "ledger": [
            {
                "id": r.id,
                "entry_type": r.entry_type,
                "amount_paise": r.amount_paise,
                "balance_after_paise": r.balance_after_paise,
                "call_id": r.call_id,
                "note": r.note,
                "created_at": r.created_at.isoformat(),
            }
            for r in ledger_rows
        ],
        "usage_by_day": usage_by_day,
    }


async def get_owner_cost_report(db: AsyncSession) -> dict:
    clinics = list((await db.execute(select(Clinic).order_by(Clinic.name))).scalars())
    rows = []
    totals = {"calls": 0, "duration_sec": 0, "clinic_billed_paise": 0, "provider_cost_paise": 0, "margin_paise": 0}
    for clinic in clinics:
        agg = (
            await db.execute(
                select(
                    func.count(Call.id),
                    func.coalesce(func.sum(Call.duration_sec), 0),
                    func.coalesce(func.sum(Call.billed_paise), 0),
                    func.coalesce(func.sum(Call.provider_cost_paise), 0),
                ).where(Call.clinic_id == clinic.id, Call.duration_sec > 0)
            )
        ).one()
        calls_count, dur_sec, billed, prov = int(agg[0]), int(agg[1]), int(agg[2]), int(agg[3])
        margin = billed - prov
        rows.append(
            {
                "clinic_id": clinic.id,
                "clinic_name": clinic.name,
                "calls": calls_count,
                "duration_sec": dur_sec,
                "clinic_billed_paise": billed,
                "provider_cost_paise": prov,
                "margin_paise": margin,
            }
        )
        totals["calls"] += calls_count
        totals["duration_sec"] += dur_sec
        totals["clinic_billed_paise"] += billed
        totals["provider_cost_paise"] += prov
        totals["margin_paise"] += margin
    return {"items": rows, "totals": totals}
