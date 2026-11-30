"""
Tests comprehensivos para Opción B de cuotas:
- Fuente única de verdad en `expenses`
- Estado automático por fecha (<= hoy Pagada, > hoy Pendiente)
- Inclusión presupuestaria total (pagadas y pendientes)
- Creación atómica, redondeo exacto, eliminación de plan, hogar compartido
- Migración 028 idempotente, sin pérdida de datos y reversible
"""

from __future__ import annotations

import importlib
from datetime import date
from decimal import Decimal

import pytest
from result import Err, Ok
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from controllers.expense_controller import ExpenseController
from controllers.history_controller import HistoryController
from controllers.household_controller import HouseholdController
from controllers.installment_controller import InstallmentController
from database.tables import ExpenseTable
from models.categories import ExpenseCategory, PaymentMethod
from models.errors import DatabaseError
from models.expense_model import Expense
from models.installment_model import add_months
from repositories.expense_repository import ExpenseRepository
from repositories.household.link_repository import SharedExpenseLinkRepository
from repositories.monthly_snapshot_repository import MonthlySnapshotRepository
from services.infrastructure.csv_export_service import CsvExportService


class TestOptionBInstallments:
    """Reglas contables y consistencia de Opción B."""

    def test_atomic_creation_no_parent_expense_and_inherits_metadata(
        self, db_session, setup_test_data
    ):
        """No crea gasto padre y las N cuotas heredan metadatos."""
        fid = setup_test_data["familia_id_1"]
        inst_ctrl = InstallmentController(session=db_session, familia_id=fid)
        exp_ctrl = ExpenseController(session=db_session, familia_id=fid)

        compra = Expense(
            monto=Decimal("15600"),
            currency="UYU",
            fecha=date(2026, 4, 29),
            descripcion="Heladera Carlos Gutierrez",
            categoria=ExpenseCategory.HOGAR,
            subcategoria="Electrodomésticos",
            entorno="campo",
            metodo_pago=PaymentMethod.TARJETA_CREDITO,
            notas="Garantía 1 año",
        )

        res = inst_ctrl.crear_compra_cuotas(
            expense=compra,
            nombre_tarjeta="OCA",
            numero_cuotas=6,
            mes_inicio_pago=date(2026, 5, 1),
            ref_date=date(2026, 7, 15),
        )
        assert isinstance(res, Ok)
        plan = res.ok()
        assert plan.expense_id is None
        assert plan.categoria == ExpenseCategory.HOGAR
        assert plan.subcategoria == "Electrodomésticos"
        assert plan.entorno == "campo"
        assert plan.cuotas_pagadas == 3  # May, Jun, Jul <= 2026-07-15

        # Mes de compra (abril): cero impacto
        assert exp_ctrl.get_total_by_month(2026, 4) == {}

        # Meses de cuotas (mayo..octubre): $2.600 cada uno
        total_generado = Decimal("0")
        for idx, mes in enumerate(range(5, 11), start=1):
            gastos = exp_ctrl.list_expenses_by_month(2026, mes)
            assert len(gastos) == 1
            g = gastos[0]
            assert g.monto == Decimal("2600.00")
            assert g.installment_purchase_id == plan.id
            assert g.installment_number == idx
            assert g.categoria == ExpenseCategory.HOGAR
            assert g.subcategoria == "Electrodomésticos"
            assert g.entorno == "campo"
            assert g.notas == "Garantía 1 año"
            assert f"(Cuota {idx}/6)" in g.descripcion
            assert g.pendiente is (mes > 7)
            total_generado += g.monto

        assert total_generado == Decimal("15600")

    @pytest.mark.parametrize(
        (
            "monto",
            "currency",
            "cuotas",
            "manual_cuota",
            "expected_amounts",
            "expected_total",
        ),
        [
            (
                Decimal("10000"),
                "UYU",
                3,
                None,
                [Decimal("3333.00"), Decimal("3333.00"), Decimal("3334.00")],
                Decimal("10000.00"),
            ),
            (
                Decimal("100.00"),
                "USD",
                3,
                None,
                [Decimal("33.33"), Decimal("33.33"), Decimal("33.34")],
                Decimal("100.00"),
            ),
            (
                Decimal("10000"),
                "UYU",
                3,
                Decimal("4000"),
                [Decimal("4000.00"), Decimal("4000.00"), Decimal("4000.00")],
                Decimal("12000.00"),
            ),
        ],
    )
    def test_exact_installment_amounts_and_remainder(
        self,
        db_session,
        setup_test_data,
        monto,
        currency,
        cuotas,
        manual_cuota,
        expected_amounts,
        expected_total,
    ):
        """La suma de las cuotas coincide exactamente con el total del plan."""
        fid = setup_test_data["familia_id_1"]
        inst_ctrl = InstallmentController(session=db_session, familia_id=fid)
        repo = ExpenseRepository(db_session, fid)

        compra = Expense(
            monto=monto,
            currency=currency,
            fecha=date(2026, 6, 10),
            descripcion="Compra exacta",
            categoria=ExpenseCategory.ROPA,
            metodo_pago=PaymentMethod.TARJETA_CREDITO,
        )
        res = inst_ctrl.crear_compra_cuotas(
            expense=compra,
            nombre_tarjeta="Itaú",
            numero_cuotas=cuotas,
            mes_inicio_pago=date(2026, 7, 1),
            monto_por_cuota=manual_cuota,
        )
        assert isinstance(res, Ok)
        plan = res.ok()
        assert plan.monto_total == expected_total

        generados = repo.get_by_installment_purchase(plan.id)
        assert [g.monto for g in generados] == expected_amounts
        assert sum((g.monto for g in generados), Decimal("0")) == expected_total

    def test_auto_status_by_date_and_full_budget_inclusion(
        self, db_session, setup_test_data
    ):
        """Cuotas <= hoy son Pagada, > hoy Pendiente, y todas impactan presupuesto."""
        fid = setup_test_data["familia_id_1"]
        inst_ctrl = InstallmentController(session=db_session, familia_id=fid)
        exp_ctrl = ExpenseController(session=db_session, familia_id=fid)
        hist_ctrl = HistoryController(session=db_session, familia_id=fid)

        today = date.today()
        # Inicio en mes anterior con día=today.day (tope 28) para probar <, ==, >
        safe_day = min(today.day, 28)
        if today.month == 1:
            prev_month = date(today.year - 1, 12, safe_day)
        else:
            prev_month = date(today.year, today.month - 1, safe_day)

        compra = Expense(
            monto=Decimal("9000"),
            currency="UYU",
            fecha=prev_month,
            descripcion="Zapatillas",
            categoria=ExpenseCategory.ROPA,
            metodo_pago=PaymentMethod.TARJETA_CREDITO,
        )
        res = inst_ctrl.crear_compra_cuotas(
            expense=compra,
            nombre_tarjeta="Santander",
            numero_cuotas=3,
            mes_inicio_pago=prev_month,
            ref_date=today,
        )
        assert isinstance(res, Ok)
        plan = res.ok()

        # Cuota 1 (mes anterior): fecha <= today -> Pagada
        # Cuota 2 (mes actual, día <= today.day): fecha <= today -> Pagada
        # Cuota 3 (mes siguiente): fecha > today -> Pendiente
        cuotas = ExpenseRepository(db_session, fid).get_by_installment_purchase(plan.id)
        assert len(cuotas) == 3
        assert cuotas[0].esta_pendiente is False
        assert cuotas[1].esta_pendiente is False
        assert cuotas[2].esta_pendiente is True

        # Todas (pagadas y pendientes) suman $3.000 en su mes en todos los módulos
        for cuota in cuotas:
            y, m = cuota.fecha.year, cuota.fecha.month
            assert exp_ctrl.get_total_by_month(y, m)["UYU"] == Decimal("3000.00")
            cat_summary = exp_ctrl.get_summary_by_categories(year=y, month=m)
            assert cat_summary[(ExpenseCategory.ROPA.value, "UYU")] == Decimal(
                "3000.00"
            )
            tx = hist_ctrl.get_month_transactions(y, m)
            assert tx.total_gastos["UYU"] == Decimal("3000.00")

        csv_text = CsvExportService.generate_csv_string([cuotas[2]])
        assert "3000.00" in csv_text
        assert "Zapatillas (Cuota 3/3)" in csv_text

    def test_proyectar_meses_excludes_past_and_uses_exact_last_cuota(
        self, db_session, setup_test_data
    ):
        """proyectar_meses proyecta desde ref_date con monto exacto en última cuota."""
        fid = setup_test_data["familia_id_1"]
        inst_ctrl = InstallmentController(session=db_session, familia_id=fid)

        compra = Expense(
            monto=Decimal("10000"),
            currency="UYU",
            fecha=date(2026, 10, 15),
            descripcion="TV",
            categoria=ExpenseCategory.HOGAR,
            metodo_pago=PaymentMethod.TARJETA_CREDITO,
        )
        res = inst_ctrl.crear_compra_cuotas(
            expense=compra,
            nombre_tarjeta="BBVA",
            numero_cuotas=3,
            mes_inicio_pago=date(2026, 11, 1),
            ref_date=date(2026, 12, 10),
        )
        assert isinstance(res, Ok)

        proy = inst_ctrl.proyectar_meses(meses=4, ref_date=date(2026, 12, 10))
        assert "UYU-2026-11" not in proy
        assert proy == {
            "UYU-2026-12": Decimal("3333"),
            "UYU-2027-01": Decimal("3334"),
        }

    def test_db_partial_unique_index_prevents_duplicate_slot(
        self, db_session, setup_test_data
    ):
        """Índice único parcial impide duplicar el mismo (plan, cuota)."""
        fid = setup_test_data["familia_id_1"]
        inst_ctrl = InstallmentController(session=db_session, familia_id=fid)

        res = inst_ctrl.crear_compra_cuotas(
            expense=Expense(
                monto=Decimal("4000"),
                currency="UYU",
                fecha=date(2026, 8, 1),
                descripcion="Silla",
                categoria=ExpenseCategory.HOGAR,
                metodo_pago=PaymentMethod.TARJETA_CREDITO,
            ),
            nombre_tarjeta="OCA",
            numero_cuotas=2,
            mes_inicio_pago=date(2026, 9, 1),
        )
        assert isinstance(res, Ok)
        plan = res.ok()

        dup = ExpenseTable(
            familia_id=fid,
            monto=Decimal("2000"),
            currency="UYU",
            fecha=date(2026, 9, 1),
            descripcion="Duplicada",
            categoria=ExpenseCategory.HOGAR.value,
            metodo_pago=PaymentMethod.TARJETA_CREDITO.value,
            installment_purchase_id=plan.id,
            installment_number=1,
            pendiente=False,
        )
        with pytest.raises(IntegrityError), db_session.begin_nested():
            db_session.add(dup)
            db_session.flush()

    def test_atomic_rollback_on_failure(self, db_session, setup_test_data, monkeypatch):
        """Si falla una cuota intermedia, no queda ni el plan ni cuotas parciales."""
        fid = setup_test_data["familia_id_1"]
        inst_ctrl = InstallmentController(session=db_session, familia_id=fid)

        orig_add = ExpenseRepository.add
        calls = {"count": 0}

        def failing_add(self, entity):
            calls["count"] += 1
            if calls["count"] == 2:
                return Err(DatabaseError("Fallo simulado en cuota 2"))
            return orig_add(self, entity)

        monkeypatch.setattr(ExpenseRepository, "add", failing_add)

        res = inst_ctrl.crear_compra_cuotas(
            expense=Expense(
                monto=Decimal("6000"),
                currency="UYU",
                fecha=date(2026, 8, 1),
                descripcion="Mesa",
                categoria=ExpenseCategory.HOGAR,
                metodo_pago=PaymentMethod.TARJETA_CREDITO,
            ),
            nombre_tarjeta="OCA",
            numero_cuotas=3,
            mes_inicio_pago=date(2026, 9, 1),
        )
        assert isinstance(res, Err)

        assert inst_ctrl.obtener_todos_los_planes() == []
        remaining = (
            db_session.query(ExpenseTable)
            .filter(ExpenseTable.familia_id == fid)
            .count()
        )
        assert remaining == 0

    def test_delete_plan_removes_all_cuotas_and_clears_snapshots(
        self, db_session, setup_test_data
    ):
        """Eliminar el plan borra sus N cuotas y limpia monthly_expense_snapshots."""
        fid = setup_test_data["familia_id_1"]
        inst_ctrl = InstallmentController(session=db_session, familia_id=fid)
        exp_ctrl = ExpenseController(session=db_session, familia_id=fid)

        res = inst_ctrl.crear_compra_cuotas(
            expense=Expense(
                monto=Decimal("9000"),
                currency="UYU",
                fecha=date(2026, 10, 1),
                descripcion="Bicicleta",
                categoria=ExpenseCategory.OTROS,
                metodo_pago=PaymentMethod.TARJETA_CREDITO,
            ),
            nombre_tarjeta="BROU",
            numero_cuotas=3,
            mes_inicio_pago=date(2026, 11, 1),
        )
        assert isinstance(res, Ok)
        plan = res.ok()

        del_res = inst_ctrl.eliminar_plan(plan.id)
        assert isinstance(del_res, Ok)

        assert inst_ctrl.obtener_todos_los_planes() == []
        for anio, mes in ((2026, 11), (2026, 12), (2027, 1)):
            assert exp_ctrl.list_expenses_by_month(anio, mes) == []
            snap_count = db_session.execute(
                text(
                    "SELECT COUNT(*) FROM monthly_expense_snapshots "
                    "WHERE familia_id = :fid AND anio = :anio AND mes = :mes"
                ),
                {"fid": fid, "anio": anio, "mes": mes},
            ).scalar_one()
            assert snap_count == 0

    def test_shared_household_installment_links_all_cuotas(
        self, db_session, setup_test_data
    ):
        """Una compra compartida vincula las N cuotas y mantiene balance exacto."""
        fid_1 = setup_test_data["familia_id_1"]
        fid_2 = setup_test_data["familia_id_2"]

        hh_ctrl_1 = HouseholdController(session=db_session, familia_id=fid_1)
        hh_res = hh_ctrl_1.create_household("Hogar Prueba Cuotas")
        assert isinstance(hh_res, Ok)
        household = hh_res.ok()

        inv_res = hh_ctrl_1.create_invitation()
        assert isinstance(inv_res, Ok)
        hh_ctrl_2 = HouseholdController(session=db_session, familia_id=fid_2)
        join_res = hh_ctrl_2.accept_invitation(inv_res.ok().token)
        assert isinstance(join_res, Ok)

        inst_ctrl = InstallmentController(session=db_session, familia_id=fid_1)
        res = inst_ctrl.crear_compra_cuotas(
            expense=Expense(
                monto=Decimal("9000"),
                currency="UYU",
                fecha=date(2026, 9, 5),
                descripcion="Sillón compartido",
                categoria=ExpenseCategory.HOGAR,
                metodo_pago=PaymentMethod.TARJETA_CREDITO,
            ),
            nombre_tarjeta="Scotia",
            numero_cuotas=3,
            mes_inicio_pago=date(2026, 10, 1),
            share_with_household=True,
        )
        assert isinstance(res, Ok)
        plan = res.ok()

        cuotas = ExpenseRepository(db_session, fid_1).get_by_installment_purchase(
            plan.id
        )
        assert len(cuotas) == 3

        link_repo = SharedExpenseLinkRepository(db_session)
        for cuota in cuotas:
            assert (
                link_repo.get_by_gasto_and_household(cuota.id, household.id) is not None
            )

        balances = hh_ctrl_1.get_balance().ok()
        by_fam = {b.familia_id: b for b in balances}
        assert by_fam[fid_1].total_contributed == Decimal("9000.00")
        assert by_fam[fid_1].net_balance == Decimal("-4500.00")
        assert by_fam[fid_2].net_balance == Decimal("4500.00")


class TestMigration028Lossless:
    """Pruebas integradas de migración 028 sobre escenarios legacy reales."""

    def test_migration_028_up_idempotent_and_down_lossless(
        self, db_session, setup_test_data
    ):
        """Migra datos legacy sin pérdida, replica hogar y revierte con down()."""
        mig028 = importlib.import_module(
            "migrations.028_installments_single_source_of_truth"
        )
        fid_1 = setup_test_data["familia_id_1"]
        fid_2 = setup_test_data["familia_id_2"]

        # Hogar compartido para probar preservación de shared_expense_links
        hh_ctrl_1 = HouseholdController(session=db_session, familia_id=fid_1)
        household = hh_ctrl_1.create_household("Hogar Legacy").ok()
        token = hh_ctrl_1.create_invitation().ok().token
        HouseholdController(session=db_session, familia_id=fid_2).accept_invitation(
            token
        )

        # Escenario A: compra legacy compartida sin cuotas y residuo ($10000 / 3)
        parent_a_id = db_session.execute(
            text(
                "INSERT INTO expenses (familia_id, monto, currency, fecha, "
                "descripcion, categoria, subcategoria, entorno, metodo_pago, "
                "notas, pendiente) "
                "VALUES (:fid, 10000.00, 'UYU', DATE '2026-06-15', 'Heladera Legacy', "
                "'🏠 Hogar', 'Cocina', 'campo', 'Tarjeta crédito', "
                "'Nota original', FALSE) RETURNING id"
            ),
            {"fid": fid_1},
        ).scalar_one()
        ip_a_id = db_session.execute(
            text(
                "INSERT INTO installment_purchases "
                "(expense_id, familia_id, nombre_tarjeta, monto_total, currency, "
                "numero_cuotas, cuotas_pagadas, monto_por_cuota, fecha_compra, "
                "mes_inicio_pago, activo, completado, descripcion) "
                "VALUES (:eid, :fid, 'OCA', 10000.00, 'UYU', 3, 0, 3333.00, "
                "DATE '2026-06-15', DATE '2026-07-01', TRUE, FALSE, 'Heladera Legacy') "
                "RETURNING id"
            ),
            {"eid": parent_a_id, "fid": fid_1},
        ).scalar_one()
        hh_ctrl_1.share_expense(parent_a_id)

        # Snapshot viejo contaminado en junio por el padre
        MonthlySnapshotRepository(db_session, fid_1).upsert_mes_actual(2026, 6)

        # Escenario B: compra legacy con 1 cuota vieja (categoría '📦 Otros' mal puesta)
        curr_m = date.today().replace(day=1)
        prev_m = add_months(curr_m, -1)
        buy_b = add_months(curr_m, -2)
        parent_b_id = db_session.execute(
            text(
                "INSERT INTO expenses (familia_id, monto, currency, fecha, "
                "descripcion, categoria, entorno, metodo_pago, pendiente) "
                "VALUES (:fid, 8000.00, 'UYU', :fecha_compra, 'Notebook Legacy', "
                "'🏠 Hogar', 'hogar', 'Tarjeta crédito', FALSE) RETURNING id"
            ),
            {"fid": fid_1, "fecha_compra": buy_b},
        ).scalar_one()
        ip_b_id = db_session.execute(
            text(
                "INSERT INTO installment_purchases "
                "(expense_id, familia_id, nombre_tarjeta, monto_total, currency, "
                "numero_cuotas, cuotas_pagadas, monto_por_cuota, fecha_compra, "
                "mes_inicio_pago, activo, completado, descripcion) "
                "VALUES (:eid, :fid, 'Scotia', 8000.00, 'UYU', 4, 0, 2000.00, "
                ":fecha_compra, :mes_inicio, TRUE, FALSE, 'Notebook Legacy') "
                "RETURNING id"
            ),
            {
                "eid": parent_b_id,
                "fid": fid_1,
                "fecha_compra": buy_b,
                "mes_inicio": prev_m,
            },
        ).scalar_one()
        old_child_b_id = db_session.execute(
            text(
                "INSERT INTO expenses (familia_id, monto, currency, fecha, "
                "descripcion, categoria, entorno, metodo_pago, pendiente, "
                "installment_purchase_id) "
                "VALUES (:fid, 2000.00, 'UYU', :mes_inicio, "
                "'Notebook Legacy (Cuota 1/4)', '📦 Otros', 'hogar', "
                "'Tarjeta crédito', TRUE, :ip_id) RETURNING id"
            ),
            {"fid": fid_1, "mes_inicio": prev_m, "ip_id": ip_b_id},
        ).scalar_one()

        # Escenario C: compra vieja ya terminada (2 cuotas en el pasado)
        past_buy = add_months(curr_m, -10)
        past_start = add_months(curr_m, -9)
        parent_c_id = db_session.execute(
            text(
                "INSERT INTO expenses (familia_id, monto, currency, fecha, "
                "descripcion, categoria, entorno, metodo_pago, pendiente) "
                "VALUES (:fid, 2000.00, 'UYU', :fecha_compra, 'Compra Antigua', "
                "'🛒 Almacén', 'hogar', 'Tarjeta crédito', FALSE) RETURNING id"
            ),
            {"fid": fid_1, "fecha_compra": past_buy},
        ).scalar_one()
        ip_c_id = db_session.execute(
            text(
                "INSERT INTO installment_purchases "
                "(expense_id, familia_id, nombre_tarjeta, monto_total, currency, "
                "numero_cuotas, cuotas_pagadas, monto_por_cuota, fecha_compra, "
                "mes_inicio_pago, activo, completado, descripcion) "
                "VALUES (:eid, :fid, 'Itaú', 2000.00, 'UYU', 2, 0, 1000.00, "
                ":fecha_compra, :mes_inicio, TRUE, FALSE, 'Compra Antigua') "
                "RETURNING id"
            ),
            {
                "eid": parent_c_id,
                "fid": fid_1,
                "fecha_compra": past_buy,
                "mes_inicio": past_start,
            },
        ).scalar_one()

        # Escenario D: plan huérfano sin expense_id
        ip_d_id = db_session.execute(
            text(
                "INSERT INTO installment_purchases "
                "(expense_id, familia_id, nombre_tarjeta, monto_total, currency, "
                "numero_cuotas, cuotas_pagadas, monto_por_cuota, fecha_compra, "
                "mes_inicio_pago, activo, completado, descripcion) "
                "VALUES (NULL, :fid, 'BBVA', 300.00, 'USD', 2, 0, 150.00, "
                "DATE '2026-10-01', DATE '2026-11-01', TRUE, FALSE, 'Huérfana USD') "
                "RETURNING id"
            ),
            {"fid": fid_1},
        ).scalar_one()

        # Ejecutar up() dos veces para validar idempotencia
        mig028.up(db_session)
        mig028.up(db_session)

        # Padres removidos de expenses y respaldados
        parent_count = db_session.execute(
            text("SELECT COUNT(*) FROM expenses WHERE id IN (:a, :b, :c)"),
            {"a": parent_a_id, "b": parent_b_id, "c": parent_c_id},
        ).scalar_one()
        assert parent_count == 0

        backup_count = db_session.execute(
            text(
                "SELECT COUNT(*) FROM legacy_installment_parent_expenses "
                "WHERE original_expense_id IN (:a, :b, :c)"
            ),
            {"a": parent_a_id, "b": parent_b_id, "c": parent_c_id},
        ).scalar_one()
        assert backup_count == 3

        # Escenario A: 3 cuotas exactas + hogar compartido preservado (total 10000)
        cuotas_a = ExpenseRepository(db_session, fid_1).get_by_installment_purchase(
            ip_a_id
        )
        assert [c.monto for c in cuotas_a] == [
            Decimal("3333.00"),
            Decimal("3333.00"),
            Decimal("3334.00"),
        ]
        assert all(c.categoria == ExpenseCategory.HOGAR for c in cuotas_a)
        assert all(c.entorno == "campo" for c in cuotas_a)
        assert all(c.notas == "Nota original" for c in cuotas_a)
        shared_sum = db_session.execute(
            text(
                "SELECT COALESCE(SUM(e.monto), 0) "
                "FROM shared_expense_links l "
                "JOIN expenses e ON e.id = l.gasto_id "
                "WHERE l.household_id = :hid"
            ),
            {"hid": household.id},
        ).scalar_one()
        assert Decimal(str(shared_sum)) == Decimal("10000.00")

        # Snapshot de junio limpio (sin el gasto padre de $10.000)
        jun_snap = db_session.execute(
            text(
                "SELECT COUNT(*) FROM monthly_expense_snapshots "
                "WHERE familia_id = :fid AND anio = 2026 AND mes = 6"
            ),
            {"fid": fid_1},
        ).scalar_one()
        assert jun_snap == 0

        # Escenario B: cuota 1/4 conservó ID, corrigió categoría y completó cuotas 2..4
        cuotas_b = ExpenseRepository(db_session, fid_1).get_by_installment_purchase(
            ip_b_id
        )
        assert len(cuotas_b) == 4
        assert cuotas_b[0].id == old_child_b_id
        assert cuotas_b[0].categoria == ExpenseCategory.HOGAR
        assert cuotas_b[0].pendiente is False  # oct 2026 <= hoy
        assert cuotas_b[1].pendiente is False  # nov 2026 <= hoy
        assert cuotas_b[2].pendiente is True  # dic 2026 > hoy
        assert cuotas_b[3].pendiente is True  # ene 2027 > hoy

        # Escenario C: completada automáticamente
        ip_c_state = db_session.execute(
            text(
                "SELECT cuotas_pagadas, activo, completado "
                "FROM installment_purchases WHERE id = :id"
            ),
            {"id": ip_c_id},
        ).fetchone()
        assert ip_c_state == (2, False, True)

        # Escenario D: plan huérfano USD también backfilleado
        cuotas_d = ExpenseRepository(db_session, fid_1).get_by_installment_purchase(
            ip_d_id
        )
        assert [c.monto for c in cuotas_d] == [Decimal("150.00"), Decimal("150.00")]
        assert all(c.currency == "USD" for c in cuotas_d)

        # Reversión con down() dentro de la misma transacción de test
        mig028.down(db_session)

        restored_parents = db_session.execute(
            text("SELECT COUNT(*) FROM expenses WHERE id IN (:a, :b, :c)"),
            {"a": parent_a_id, "b": parent_b_id, "c": parent_c_id},
        ).scalar_one()
        assert restored_parents == 3

        restored_link = db_session.execute(
            text(
                "SELECT COUNT(*) FROM shared_expense_links "
                "WHERE household_id = :hid AND gasto_id = :gid"
            ),
            {"hid": household.id, "gid": parent_a_id},
        ).scalar_one()
        assert restored_link == 1
