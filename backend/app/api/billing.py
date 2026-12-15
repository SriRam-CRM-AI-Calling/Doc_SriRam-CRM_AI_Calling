from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import require_csrf
from app.core.database import get_session
from app.core.tenancy import CurrentIdentity, require_clinic, require_role
from app.models.identity import AuditLog, Clinic
from app.services.billing import (
    credit_wallet,
    ensure_wallet,
    get_clinic_billing_summary,
    get_owner_cost_report,
    update_default_plan,
)

router = APIRouter(tags=["billing"])
Db = Annotated[AsyncSession, Depends(get_session)]


class CreditBody(BaseModel):
    amount_paise: int = Field(ge=-10_000_000, le=100_000_000)
    entry_type: Literal["credit", "adjustment"] = "credit"
    note: str = Field(min_length=2, max_length=250)
    idempotency_key: str | None = Field(default=None, max_length=120)


@router.get("/clinic/wallet")
async def clinic_wallet(identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "clinic_admin")
    clinic = require_clinic(identity)
    res = await get_clinic_billing_summary(db, clinic.id)
    await db.commit()
    return res


@router.get("/owner/wallets")
async def owner_list_wallets(identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "platform_owner")
    clinics = list((await db.execute(select(Clinic).order_by(Clinic.name))).scalars())
    items = []
    for c in clinics:
        wallet, plan = await ensure_wallet(db, c.id)
        items.append(
            {
                "clinic_id": c.id,
                "clinic_name": c.name,
                "balance_paise": wallet.balance_paise,
                "low_balance": wallet.balance_paise <= wallet.low_balance_threshold_paise,
                "per_second_paise": plan.per_second_paise,
                "plan_name": plan.name,
            }
        )
    await db.commit()
    return {"items": items}


@router.post("/owner/clinics/{clinic_id}/wallet/credit", dependencies=[Depends(require_csrf)])
async def owner_credit_wallet(
    clinic_id: str, body: CreditBody, identity: CurrentIdentity, db: Db
) -> dict:
    require_role(identity, "platform_owner")
    clinic = await db.get(Clinic, clinic_id)
    if clinic is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Clinic not found")
    try:
        wallet, ledger, created = await credit_wallet(
            db,
            clinic_id=clinic_id,
            amount_paise=body.amount_paise,
            entry_type=body.entry_type,
            note=body.note,
            actor_user_id=identity.user.id,
            idempotency_key=body.idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    db.add(
        AuditLog(
            actor_user_id=identity.user.id,
            clinic_id=clinic_id,
            action="wallet_credit",
            target_id=ledger.id,
        )
    )
    await db.commit()
    return {
        "clinic_id": clinic_id,
        "balance_paise": wallet.balance_paise,
        "ledger_id": ledger.id,
        "created": created,
    }


@router.get("/owner/cost-report")
async def owner_cost_report(identity: CurrentIdentity, db: Db) -> dict:
    require_role(identity, "platform_owner")
    return await get_owner_cost_report(db)


class PricePlanBody(BaseModel):
    name: str = Field(default="Standard India Voice", min_length=2, max_length=120)
    per_second_paise: int = Field(ge=1, le=10_000)
    whatsapp_paise: int = Field(ge=0, le=10_000)
    provider_cost_per_second_paise: int = Field(ge=0, le=10_000)


@router.put("/owner/default-price-plan", dependencies=[Depends(require_csrf)])
async def owner_update_default_price_plan(
    body: PricePlanBody, identity: CurrentIdentity, db: Db
) -> dict:
    require_role(identity, "platform_owner")
    plan = await update_default_plan(
        db,
        name=body.name,
        per_second_paise=body.per_second_paise,
        whatsapp_paise=body.whatsapp_paise,
        provider_cost_per_second_paise=body.provider_cost_per_second_paise,
    )
    await db.commit()
    return {
        "id": plan.id,
        "name": plan.name,
        "per_second_paise": plan.per_second_paise,
        "whatsapp_paise": plan.whatsapp_paise,
        "provider_cost_per_second_paise": plan.provider_cost_per_second_paise,
        "is_default": plan.is_default,
    }
