from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.identity import new_id


class PricePlan(Base):
    __tablename__ = "price_plans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    per_second_paise: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    whatsapp_paise: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    provider_cost_per_second_paise: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Wallet(Base):
    __tablename__ = "wallets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    clinic_id: Mapped[str] = mapped_column(
        ForeignKey("clinics.id"), unique=True, nullable=False, index=True
    )
    price_plan_id: Mapped[str | None] = mapped_column(ForeignKey("price_plans.id"))
    balance_paise: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    low_balance_threshold_paise: Mapped[int] = mapped_column(Integer, default=50000, nullable=False)
    low_balance_alerted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WalletLedger(Base):
    __tablename__ = "wallet_ledger"
    __table_args__ = (
        CheckConstraint(
            "entry_type IN ('credit','debit','adjustment')",
            name="ck_wallet_ledger_type",
        ),
        UniqueConstraint("clinic_id", "idempotency_key", name="uq_wallet_ledger_clinic_idem"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    clinic_id: Mapped[str] = mapped_column(ForeignKey("clinics.id"), nullable=False, index=True)
    wallet_id: Mapped[str] = mapped_column(ForeignKey("wallets.id"), nullable=False, index=True)
    entry_type: Mapped[str] = mapped_column(String(24), nullable=False)
    amount_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    balance_after_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    call_id: Mapped[str | None] = mapped_column(ForeignKey("calls.id"))
    idempotency_key: Mapped[str] = mapped_column(String(120), nullable=False)
    note: Mapped[str | None] = mapped_column(String(250))
    created_by_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
