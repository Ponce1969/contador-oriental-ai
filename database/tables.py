from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

try:
    from pgvector.sqlalchemy import Vector as _Vector

    _VECTOR_TYPE = _Vector(768)
except Exception:
    _VECTOR_TYPE = Text

from database.base import Base


class FamiliaTable(Base):
    """
    Tabla de familias (multi-tenant)
    """

    __tablename__ = "familias"

    id: Mapped[int] = mapped_column(primary_key=True)
    nombre: Mapped[str] = mapped_column(String(100), nullable=False)
    email: Mapped[str | None] = mapped_column(String(100), unique=True)
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    modo_finanzas: Mapped[str] = mapped_column(
        String(30), server_default="basic", default="basic"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class FamilyMemberTable(Base):
    """
    Tabla de miembros de la familia
    Representa a las personas que conforman el núcleo familiar
    """

    __tablename__ = "family_members"

    id: Mapped[int] = mapped_column(primary_key=True)

    # Relación con familia (multi-tenant)
    familia_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("familias.id"), nullable=False
    )

    # Datos básicos
    nombre: Mapped[str] = mapped_column(String(100), nullable=False)

    # Tipo de miembro
    tipo_miembro: Mapped[str] = mapped_column(String(20), default="persona")

    # Parentesco (solo para personas)
    parentesco: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Especie (solo para mascotas)
    especie: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Edad
    edad: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Estado laboral (solo para personas)
    estado_laboral: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Estado
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    unlinked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Notas
    notas: Mapped[str | None] = mapped_column(Text, nullable=True)


class EconomicActivityTable(Base):
    """
    Tabla de actividades económicas o relaciones laborales
    de integrantes familiares (1:N).
    """

    __tablename__ = "economic_activities"

    id: Mapped[int] = mapped_column(primary_key=True)

    # Relación con familia (multi-tenant)
    familia_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("familias.id"), nullable=False
    )

    # Relación con miembro de la familia
    family_member_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("family_members.id"), nullable=False, index=True
    )

    nature: Mapped[str] = mapped_column(
        String(50), nullable=False, default="dependiente"
    )
    title: Mapped[str] = mapped_column(
        String(100), nullable=False, default="Comercio / Servicios"
    )
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )

    __table_args__ = (
        Index("idx_economic_activities_member", "familia_id", "family_member_id"),
    )


class DependentDetailsTable(Base):
    """
    Detalle especializado para trabajadores dependientes
    """

    __tablename__ = "dependent_details"

    id: Mapped[int] = mapped_column(primary_key=True)
    economic_activity_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("economic_activities.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    remuneration_type: Mapped[str] = mapped_column(
        String(30), nullable=False, default="mensual"
    )
    weekly_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=40)
    estimated_monthly_nominal: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 2), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class IndependentDetailsTable(Base):
    """
    Detalle especializado para trabajadores independientes
    (Monotributo, Literal E, Servicios Personales).
    """

    __tablename__ = "independent_details"

    id: Mapped[int] = mapped_column(primary_key=True)
    economic_activity_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("economic_activities.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    regime: Mapped[str] = mapped_column(
        String(50), nullable=False, default="monotributo"
    )
    pension_fund: Mapped[str | None] = mapped_column(
        String(50), nullable=True, default="bps"
    )
    estimated_monthly_gross_sales: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 2), nullable=True
    )
    partner_count: Mapped[int | None] = mapped_column(Integer, nullable=True, default=1)
    employees_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    has_mides_certificate: Mapped[bool | None] = mapped_column(
        Boolean, nullable=True, default=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class IncomeTable(Base):
    """
    Tabla de ingresos familiares
    """

    __tablename__ = "incomes"

    id: Mapped[int] = mapped_column(primary_key=True)

    # Relación con familia (multi-tenant)
    familia_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("familias.id"), nullable=False
    )

    # Relación con miembro de la familia
    family_member_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("family_members.id"), nullable=False, index=True
    )

    # Relación opcional con actividad económica
    economic_activity_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("economic_activities.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Concepto laboral / financiero
    concept: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Datos básicos del ingreso
    monto: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, server_default="UYU"
    )
    fecha: Mapped[date] = mapped_column(Date, nullable=False)
    descripcion: Mapped[str] = mapped_column(String(200), nullable=False)

    # Categorización y Entorno
    categoria: Mapped[str] = mapped_column(String(50), nullable=False)
    entorno: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="hogar"
    )

    # Recurrencia
    es_recurrente: Mapped[bool] = mapped_column(Boolean, default=False)
    frecuencia: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Información adicional
    notas: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("idx_incomes_familia_fecha", "familia_id", "fecha"),
        Index("idx_incomes_familia_categoria", "familia_id", "categoria"),
        Index("idx_incomes_concept", "familia_id", "concept"),
    )


class ExpenseTable(Base):
    """
    Tabla de gastos familiares
    Evolución de ShoppingItemTable para soportar todos los tipos de gastos
    """

    __tablename__ = "expenses"

    id: Mapped[int] = mapped_column(primary_key=True)

    # Relación con familia (multi-tenant)
    familia_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("familias.id"), nullable=False
    )

    # Datos básicos del gasto
    monto: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, server_default="UYU"
    )
    fecha: Mapped[date] = mapped_column(Date, nullable=False)
    descripcion: Mapped[str] = mapped_column(String(200), nullable=False)

    # Categorización y Entorno
    categoria: Mapped[str] = mapped_column(String(50), nullable=False)
    subcategoria: Mapped[str | None] = mapped_column(String(100), nullable=True)
    entorno: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="hogar"
    )

    # Información de pago
    metodo_pago: Mapped[str] = mapped_column(String(50), nullable=False)

    # Recurrencia
    es_recurrente: Mapped[bool] = mapped_column(Boolean, default=False)
    frecuencia: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Información adicional
    notas: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Estado de pago
    pendiente: Mapped[bool] = mapped_column(Boolean, default=False)

    # Compra en cuotas
    installment_purchase_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("installment_purchases.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    installment_number: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Embedding semántico para búsqueda cosine via pgvector
    # (Vector en PG, Text en otros)
    embedding = Column(_VECTOR_TYPE, nullable=True)

    # Campos OCR de ticket
    ticket_image_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    ocr_texto_crudo: Mapped[str | None] = mapped_column(Text, nullable=True)
    ocr_confianza: Mapped[float | None] = mapped_column(Float, nullable=True)

    __table_args__ = (
        Index("idx_expenses_familia_fecha", "familia_id", "fecha"),
        Index("idx_expenses_familia_categoria", "familia_id", "categoria"),
    )


# Alias para compatibilidad con código existente
ShoppingItemTable = ExpenseTable


class InstallmentPurchaseTable(Base):
    """
    Tabla de compras en cuotas con tarjeta de crédito
    """

    __tablename__ = "installment_purchases"

    id: Mapped[int] = mapped_column(primary_key=True)
    expense_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("expenses.id"), nullable=True, index=True
    )
    familia_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("familias.id"), nullable=False
    )

    nombre_tarjeta: Mapped[str] = mapped_column(String(50), nullable=False)
    monto_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, server_default="UYU"
    )
    numero_cuotas: Mapped[int] = mapped_column(Integer, nullable=False)
    cuotas_pagadas: Mapped[int] = mapped_column(Integer, default=0)
    monto_por_cuota: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    fecha_compra: Mapped[date] = mapped_column(Date, nullable=False)
    mes_inicio_pago: Mapped[date | None] = mapped_column(Date, nullable=True)
    fecha_ultima_cuota: Mapped[date | None] = mapped_column(Date, nullable=True)

    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    completado: Mapped[bool] = mapped_column(Boolean, default=False)
    vectorizado: Mapped[bool] = mapped_column(Boolean, default=False)

    descripcion: Mapped[str | None] = mapped_column(String(200), nullable=True)
    categoria: Mapped[str] = mapped_column(
        String(50), nullable=False, server_default="📦 Otros"
    )
    subcategoria: Mapped[str | None] = mapped_column(String(100), nullable=True)
    entorno: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="hogar"
    )
    notas: Mapped[str | None] = mapped_column(Text, nullable=True)
    ticket_image_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    ocr_texto_crudo: Mapped[str | None] = mapped_column(Text, nullable=True)
    ocr_confianza: Mapped[float | None] = mapped_column(Float, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )

    __table_args__ = (Index("idx_installments_activo", "familia_id", "activo"),)


class ExchangeRateTable(Base):
    """
    Tabla de cotizaciones de divisas (USD/UYU)
    """

    __tablename__ = "exchange_rates"

    id: Mapped[int] = mapped_column(primary_key=True)
    currency_pair: Mapped[str] = mapped_column(String(10), default="USD/UYU")
    compra: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    venta: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class InstallmentPaymentTable(Base):
    """
    Tabla de pagos individuales de cada cuota
    """

    __tablename__ = "installment_payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    installment_purchase_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("installment_purchases.id", ondelete="CASCADE"),
        nullable=False,
    )
    expense_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("expenses.id"), nullable=True, index=True
    )
    familia_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("familias.id"), nullable=False, index=True
    )

    numero_cuota: Mapped[int] = mapped_column(Integer, nullable=False)
    monto_pagado: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    fecha_pago: Mapped[date] = mapped_column(Date, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    __table_args__ = (
        UniqueConstraint(
            "installment_purchase_id", "numero_cuota", name="uq_installment_number"
        ),
    )


class AiUsageTable(Base):
    """
    Tabla de uso de IA por familia y día.
    Controla la cuota diaria de consultas a modelos cloud (Llama 3).
    """

    __tablename__ = "ai_usage"

    id: Mapped[int] = mapped_column(primary_key=True)
    familia_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("familias.id"), nullable=False
    )
    date: Mapped[date] = mapped_column(Date, nullable=False)
    model: Mapped[str] = mapped_column(String(20), nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    requests_count: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    __table_args__ = (
        UniqueConstraint("familia_id", "date", "model", name="uq_ai_usage_daily"),
    )


class PasswordResetTokensTable(Base):
    """Tabla de tokens para reseteo de contraseña"""

    __tablename__ = "password_reset_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False
    )
    token: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    __table_args__ = (Index("idx_password_reset_tokens_user_id", "user_id"),)


class HogarTable(Base):
    __tablename__ = "hogares"

    id: Mapped[int] = mapped_column(primary_key=True)
    nombre: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    # status: "active" | "disbanded"
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )

    __table_args__ = (Index("idx_hogares_status", "status"),)


class HouseholdMemberTable(Base):
    __tablename__ = "household_members"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("hogares.id", ondelete="CASCADE"), nullable=False
    )
    familia_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("familias.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    # role: "admin" | "member"
    joined_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    __table_args__ = (
        UniqueConstraint("household_id", "familia_id", name="uq_household_member"),
        Index("idx_household_members_familia", "familia_id"),
    )


class HouseholdInvitationTable(Base):
    __tablename__ = "household_invitations"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("hogares.id", ondelete="CASCADE"), nullable=False
    )
    token: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    # status: "pending" | "accepted" | "revoked" | "expired"
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    accepted_by_familia_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("familias.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    __table_args__ = (
        Index("idx_invitations_household_status", "household_id", "status"),
    )


class SharedExpenseLinkTable(Base):
    __tablename__ = "shared_expense_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("hogares.id", ondelete="CASCADE"), nullable=False
    )
    gasto_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("expenses.id", ondelete="CASCADE"), nullable=False
    )
    familia_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("familias.id", ondelete="CASCADE"), nullable=False
    )
    linked_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    __table_args__ = (
        UniqueConstraint("household_id", "gasto_id", name="uq_household_gasto_link"),
        Index("idx_shared_links_familia", "familia_id"),
        Index("idx_shared_links_gasto", "gasto_id"),
    )


class HouseholdSettlementTable(Base):
    __tablename__ = "household_settlements"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("hogares.id", ondelete="RESTRICT"), nullable=False
    )
    payer_familia_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("familias.id", ondelete="RESTRICT"), nullable=False
    )
    recipient_familia_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("familias.id", ondelete="RESTRICT"), nullable=False
    )
    monto: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    # S2: moneda del pago; default 'UYU' para filas legacy (migración 030)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="UYU")
    fecha: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    __table_args__ = (
        Index("idx_settlements_payer", "payer_familia_id"),
        Index("idx_settlements_recipient", "recipient_familia_id"),
        Index("idx_settlements_fecha", "household_id", "fecha"),
    )


class HouseholdAuditLogTable(Base):
    __tablename__ = "household_audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    household_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("hogares.id", ondelete="CASCADE"), nullable=False
    )
    familia_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("familias.id", ondelete="CASCADE"), nullable=False
    )
    gasto_id: Mapped[int] = mapped_column(Integer, nullable=False)
    # gasto_id is stored as plain int — if the expense is deleted,
    # the audit record remains
    action: Mapped[str] = mapped_column(String(20), nullable=False)

    # action: "created" | "deleted"
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    __table_args__ = (
        Index("idx_audit_log_household", "household_id"),
        Index("idx_audit_log_familia", "familia_id"),
    )


class SavingsGoalTable(Base):
    """Tabla de metas de ahorro familiares."""

    __tablename__ = "savings_goals"

    id: Mapped[int] = mapped_column(primary_key=True)
    familia_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("familias.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    target_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="UYU", nullable=False)
    current_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), default=Decimal("0.00"), nullable=False
    )
    deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    category: Mapped[str] = mapped_column(String(50), default="general", nullable=False)
    icon: Mapped[str] = mapped_column(String(50), default="savings", nullable=False)
    color: Mapped[str] = mapped_column(String(30), default="#6200EE", nullable=False)
    is_completed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )

    __table_args__ = (Index("idx_savings_goals_familia", "familia_id"),)


class SavingsGoalContributionTable(Base):
    """Tabla de aportes / transacciones a las metas de ahorro."""

    __tablename__ = "savings_goal_contributions"

    id: Mapped[int] = mapped_column(primary_key=True)
    savings_goal_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("savings_goals.id", ondelete="CASCADE"), nullable=False
    )
    family_member_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("family_members.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="UYU", nullable=False)
    source_type: Mapped[str] = mapped_column(
        String(50), default="regular_income", nullable=False
    )
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    fecha: Mapped[date] = mapped_column(Date, default=date.today, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    __table_args__ = (Index("idx_goal_contributions_goal", "savings_goal_id"),)
