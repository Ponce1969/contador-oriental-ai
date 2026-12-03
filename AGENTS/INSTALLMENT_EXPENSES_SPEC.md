# INSTALLMENT_EXPENSES_SPEC.md - Pagos en Cuotas con Tarjeta

> **Change ID**: `feat/credit-card-installments`  
> **Status**: Proposed  
> **Created**: 2026-05-01  
> **Target**: v2.1

## Requirements

### User Story 1: Registrar compra en cuotas (Primary)

**As a** usuario familiar
**I want** registrar una compra hecha con tarjeta de crédito en cuotas
**So that** pueda hacer un seguimiento mes a mes de los pagos pendientes

**Acceptance Criteria:**
- `GIVEN` el usuario está en la vista de gastos
- `WHEN` selecciona "Tarjeta de crédito" como método de pago
- `THEN` se habilita un campo para ingresar:
  - Nombre de la tarjeta (texto libre, ej: "OCA", "Scotia", "Santander")
  - Número de cuotas (1-48)
  - Fecha de vencimiento de la primera cuota
  - **Mes de inicio del pago** (opcional): en Uruguay, la fecha de compra no determina cuándo se paga la primera cuota - depende del cierre de la tarjeta

- `GIVEN` el usuario ingresa una compra en cuotas
- `WHEN` guarda el gasto
- `THEN` el sistema calcula:
  - Monto por cuota: `monto_total / cantidad_cuotas`
  - Fechas de cada cuota: `mes_inicio + i * 30 días` (aproximado)
  - Crea un `InstallmentPurchase` con `total_pagos = cantidad_cuotas`
  - **Vectoriza la compra total** (no las cuotas individuales) con metadato `is_installment: true`
    para que Gemma2:2B pueda responder correctamente a consultas como "¿En qué gasté mucha plata?"

- `GIVEN` hay cuotas pendientes de pago
- `WHEN` el usuario inicia sesión en el mes correspondiente
- `THEN` aparece una notificación/badge con los pagos pendientes del mes

- `GIVEN` una compra en cuotas está registrada
- `WHEN` el usuario paga una cuota
- `THEN` se registra el pago individual como un gasto del mes
- `AND` se actualiza el contador de cuotas restantes

- `GIVEN` todas las cuotas fueron pagadas
- `WHEN` se registra el último pago
- `THEN` el gasto recurrente se marca como completado
- `AND` deja de aparecer en pendientes

### User Story 2: Ver resumen de cuotas pendientes (Secondary)

**As a** usuario familiar
**I want** ver un resumen de todas las compras en cuotas pendientes
**So that** pueda planificar los gastos del mes

**Acceptance Criteria:**
- `GIVEN` el usuario está en la vista principal
- `WHEN` hay compras en cuotas pendientes
- `THEN` se muestra un card con:
  - Total de cuotas a pagar este mes
  - Lista de compras con detalles: comercio, monto cuota, cuotas restantes
  - Tarjeta asociada a cada compra

- `GIVEN` no hay cuotas pendientes
- `WHEN` el usuario está en la vista principal
- `THEN` no se muestra el card de cuotas (o muestra "Sin cuotas pendientes")

### User Story 3: Gestión de tarjetas (Secondary)

**As a** usuario familiar
**I want** gestionar las tarjetas de crédito de la familia
**So that** pueda identificarlas fácilmente al registrar compras

**Acceptance Criteria:**
- `GIVEN` el usuario ingresa tarjetas usadas previamente
- `WHEN` escribe el nombre de la tarjeta en el campo
- `THEN` se sugieren tarjetas ya registradas (autocompletado)

- `GIVEN` no se requiere un catálogo predefinido
- `WHEN` el usuario necesita registrar una tarjeta
- `THEN` puede escribir cualquier nombre (texto libre)
- `AND` las tarjetas usadas se guardan para futuros autocompletados

**Uruguayan Cards (commonly entered):**
- OCA
- Scotia
- Santander
- Itaú
- BBVA
- Brou (BROU)
- BBVA
- Mi dinero (Prex, Mercado Pago)
- Anda
- Crédito de la casa

## Database Changes

### New Table: `installment_purchases`

```sql
CREATE TABLE installment_purchases (
    id SERIAL PRIMARY KEY,

    -- Relación con el gasto original (SET NULL para no perder historial)
    expense_id INTEGER REFERENCES expenses(id) ON DELETE SET NULL,

    -- Multi-tenant
    familia_id INTEGER NOT NULL REFERENCES familias(id),

    -- Datos de la compra
    nombre_tarjeta VARCHAR(50) NOT NULL,    -- ej: "OCA", "Scotia"
    monto_total DECIMAL(12,2) NOT NULL,
    numero_cuotas INTEGER NOT NULL CHECK (numero_cuotas > 0),
    cuotas_pagadas INTEGER NOT NULL DEFAULT 0,
    monto_por_cuota DECIMAL(12,2) NOT NULL,

    -- Fechas
    fecha_compra DATE NOT NULL,
    mes_inicio_pago DATE,                   -- Primer mes de pago (según cierre tarjeta)
    fecha_ultima_cuota DATE,

    -- Estado
    activo BOOLEAN NOT NULL DEFAULT TRUE,    -- FALSE cuando se pagaron todas
    completado BOOLEAN NOT NULL DEFAULT FALSE, -- TRUE cuando se pagaron todas

    -- Metadatos RAG
    vectorizado BOOLEAN NOT NULL DEFAULT FALSE, -- TRUE si ya se vectorizó

    -- Metadatos
    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP NOT NULL DEFAULT NOW(),

    -- Descripción original de la compra
    descripcion VARCHAR(200),

    CONSTRAINT chk_cuotas_valid CHECK (cuotas_pagadas <= numero_cuotas)
);

CREATE INDEX idx_installments_familia ON installment_purchases(familia_id);
CREATE INDEX idx_installments_activo ON installment_purchases(familia_id, activo)
    WHERE activo = TRUE;
```

### New Table: `installment_payments`

```sql
CREATE TABLE installment_payments (
    id SERIAL PRIMARY KEY,
    installment_purchase_id INTEGER NOT NULL
        REFERENCES installment_purchases(id) ON DELETE CASCADE,

    -- Relación con gasto del mes creado
    expense_id INTEGER REFERENCES expenses(id),

    -- Multi-tenant
    familia_id INTEGER NOT NULL REFERENCES familias(id),

    -- Datos del pago
    numero_cuota INTEGER NOT NULL,           -- 1, 2, 3, ...
    monto_pagado DECIMAL(12,2) NOT NULL,
    fecha_pago DATE NOT NULL,

    -- Metadatos
    created_at TIMESTAMP NOT NULL DEFAULT NOW(),

    CONSTRAINT uq_installment_number UNIQUE(installment_purchase_id, numero_cuota)
);

CREATE INDEX idx_installment_payments
    ON installment_payments(installment_purchase_id);
```

## Model Changes (models/categories.py)

### New Enum: `CreditCard`

```python
class CardType(str, Enum):
    """Tipos de tarjetas usadas en Uruguay"""
    OCA = "OCA"
    SCOTIA = "Scotia"
    SANTANDER = "Santander"
    ITAU = "Itaú"
    BBVA = "BBVA"
    BROU = "BROU"
    ANDA = "Anda"
    PREX = "Prex"
    MERCADO_PAGO = "Mercado Pago"
    OTRA = "Otra"
```

## Model Changes (Pydantic)

### New Model: `InstallmentPurchase`

```python
class InstallmentPurchase(BaseModel):
    id: int | None = None
    expense_id: int
    familia_id: int
    nombre_tarjeta: str
    monto_total: float = Field(gt=0)
    numero_cuotas: int = Field(ge=1, le=48)
    cuotas_pagadas: int = 0
    monto_por_cuota: float
    fecha_compra: date
    fecha_primera_cuota: date | None = None
    fecha_ultima_cuota: date | None = None
    activo: bool = True
    completado: bool = False
    descripcion: str
```

### Updated Model: `Expense`

Add new optional field:
```python
installment_id: int | None = None  # FK to installment_purchases
```

## Controller Changes

### New Controller: `InstallmentController`

```python
class InstallmentController(BaseController):
    """Controller para gestión de compras en cuotas"""

    def crear_compra_cuotas(expense, installment_data) -> Result[...]
    def obtener_cuotas_pendientes(familia_id) -> list[InstallmentPurchase]
    def obtener_resumen_mes(familia_id, month, year) -> dict
    def pagar_cuota(installment_purchase_id) -> Result[...]
    def obtener_historial(installment_purchase_id) -> list[InstallmentPayment]
```

## View Changes

### Updated: `ExpensesView` (`views/pages/expenses_view.py`)

**New form fields when "Tarjeta de crédito" is selected:**
- Tarjeta (text input with autocomplete)
- Número de cuotas (dropdown/stepper)
- Fecha de primera cuota (date picker, default: next month)

### New View: `InstallmentsSummaryView` (`views/pages/installments_view.py`)

Displays in the main dashboard:
- Card showing "Cuotas del mes: $X (N compras pendientes)"
- List of each installment with: store, amount, remaining payments, card

## UI Flow

```
Expenses View → "Tarjeta de crédito" selected →
    ↓
    Show: Tarjeta, N° Cuotas, Fecha 1er pago
    ↓
    Save → Creates:
        1. Expense record
        2. InstallmentPurchase record
        3. Monthly Expense records (scheduled)
    ↓
Dashboard → Shows "Pagos del mes" card
    ↓
    User clicks → Pay → Creates payment record
```

## Implementation Tasks

- [x] **T1**: Add `installment_purchases` and `installment_payments` tables (migration via `fleting db make`)
- [x] **T2**: Create `InstallmentPurchase` and `InstallmentPayment` Pydantic models in `models/`
- [x] **T3**: Create `InstallmentRepository` and `InstallmentPaymentRepository` in `repositories/`
- [x] **T4**: Create `InstallmentService` in `services/domain/`
- [x] **T5**: Create `InstallmentController` in `controllers/`
- [ ] **T6**: Update `ExpensesView` to show installment fields when credit card selected
- [ ] **T7**: Create `InstallmentsSummaryView` for dashboard
- [ ] **T8**: Add endpoint for getting pending installments (use in dashboard)
- [ ] **T9**: Add monthly notification about pending payments
- [ ] **T10**: Update `AGENTS.md` and spec files to document new feature
- [x] **T11**: Write tests for installment creation, payment, and summary

## RAG Considerations for Gemma2:2B

### Vectorization Strategy

**Do NOT vectorize individual installments.** Only vectorize the parent purchase:

```python
# ✅ CORRECTO - Vectoriza la compra total
embedding_text = f"Compra en cuotas: {descripcion} - Total: ${monto_total} en {numero_cuotas} cuotas"
metadata = {"is_installment": True, "total_amount": monto_total}

# ❌ INCORRECTO - Esto genera 12 vectores pequeños que confunden al RAG
# for i in range(numero_cuotas):
#     embedding_text = f"Cuota {i+1}: ${monto_por_cuota}"
```

**Why:** When the user asks "¿En qué gasté mucha plata?", the RAG should find the original $12,000 purchase, not 12 small $1,000 entries.

### Gemma2:2B Limitations

1. **No math**: Gemma2 doesn't calculate anything - Python does all calculations
2. **Only receives total**: Receives the pre-computed summary, not raw installment data
3. **Embedding model**: Uses nomic-embed-text for vectorization, Gemma2 only for chat responses

### Metadata Filtering

When querying RAG for expenses:
- Filter out individual installment payments
- Only show parent purchases with `is_installment: True`
- Aggregate installment totals in Python before passing to Gemma2

## Uruguayan Card Billing Cycles

### Cierre de Tarjeta

In Uruguay, purchases are billed according to the card's closing date:

- **Purchase date**: The day you buy
- **Closing date**: The day the card statement closes (varies by bank)
- **Payment date**: Usually 10-15 days after closing

**Example:**
- Buy on May 15 with Scotia card (closes on day 10)
- First installment: July payment (closes June 10, pays July)

**Implementation:** `mes_inicio_pago` field allows user to specify which month the first payment is due, rather than assuming the next month automatically.

## Ciclo de vida de pago de una cuota (PROPUESTA — PENDIENTE DE APROBACIÓN)

> Esta sección propone cambiar el significado de «pagada». No modifica el comportamiento existente ni se considera aprobada hasta que el dueño confirme las decisiones abiertas al final.

### Problema

Hoy una cuota se muestra como pagada por haber llegado a su fecha de vencimiento, aunque nadie haya declarado que la pagó. Esto contradice el propósito de un libro contable: sin conexión bancaria ni comprobante, «pagada» solo puede significar que el usuario lo declaró.

La implementación vigente lo evidencia en estos lugares:

- `models/installment_model.py:126-128`: `cuotas_pagadas_calculada` se define como «Cuotas pagadas automáticamente según fecha de vencimiento <= hoy» y delega en `cuotas_pagadas_a_fecha()` (`:102-107`).
- `controllers/installment_controller.py:217`: el campo `pagada` se construye como `fecha_venc <= hoy`.
- `views/pages/planes_view.py:95,277-281,333`: el texto «x/y cuotas», el cálculo del progreso y la barra usan `cuotas_pagadas_calculada`.

La fecha de vencimiento informa cuándo vence la obligación; no demuestra que haya ocurrido un pago. Como el sistema no recibe confirmación de un banco, la fecha por sí sola no debe cambiar una cuota a `PAGADA`.

### Estados propuestos

El estado de cada cuota se deriva de la fecha de vencimiento y de la existencia de una declaración explícita:

| Estado | Regla propuesta |
|---|---|
| `PENDIENTE` | No existe declaración y la fecha de vencimiento todavía no llegó (`fecha_vencimiento > hoy`). |
| `VENCIDA_SIN_CONFIRMAR` | No existe declaración y la fecha de vencimiento llegó o pasó (`fecha_vencimiento <= hoy`). |
| `PAGADA` | El usuario declaró expresamente esta cuota como pagada. La declaración tiene `fecha_declaracion`; este estado prevalece sobre la fecha de vencimiento. |

Una cuota vencida puede declararse pagada después: se registra el instante real en que el usuario hizo la declaración, no se sustituye por la fecha de vencimiento. La declaración se puede deshacer («desmarcar»); al hacerlo, el estado vuelve a derivarse de la fecha de vencimiento (`PENDIENTE` o `VENCIDA_SIN_CONFIRMAR`).

**Invariante:** ninguna cuota puede mostrarse como `PAGADA` sin una declaración explícita del usuario. Haber llegado la fecha de vencimiento nunca es suficiente.

### Modelo de datos propuesto

La tabla `installment_payments` ya existe y debe reutilizarse; no se propone una tabla paralela. Está declarada en `database/tables.py:380-402` y creada por `migrations/010_add_installment_system.py:33-65`. El código la usa mediante `InstallmentPaymentRepository` (`repositories/installment_repository.py:124-172`) y `InstallmentService.pagar_cuota()` (`services/domain/installment_service.py:236-265`), además del controller (`controllers/installment_controller.py:171-179`). Cada fila identifica una cuota por `installment_purchase_id` y `numero_cuota`; la restricción `uq_installment_number` ya impide duplicar esa pareja.

La presencia de una fila de pago/declaración expresa el estado `PAGADA`; su ausencia, junto con la fecha de vencimiento, determina los otros dos estados. No se propone guardar además un booleano `pagada` o un estado redundante por cuota. La fila existente ya contiene `numero_cuota`, `monto_pagado`, `fecha_pago`, `expense_id` y `familia_id`, y tiene `created_at`; se propone agregar `fecha_declaracion TIMESTAMP` y exponerla también en el modelo `InstallmentPayment`, para distinguir claramente cuándo se lo comunicó el usuario de `fecha_pago` (que podría representar una fecha informada por el usuario).

**Esquema orientativo — no crear todavía:** seguir el estilo de las migraciones planas de `migrations/`, con `up(db)` / `down(db)` y SQL por `db.execute` (como `migrations/010_add_installment_system.py`). En `up`, agregar la columna de forma aditiva, completar solo las filas ya registradas usando su `created_at` (o `fecha_pago` como respaldo si faltara) y luego aplicar `DEFAULT NOW()` y `NOT NULL` para declaraciones nuevas. No crear filas a partir de fechas de vencimiento. En `down`, retirar únicamente la columna agregada. El número de migración se decidiría al implementar. La decisión histórica (a/b) también debe definir cómo se recalculan los campos legados `cuotas_pagadas`, `completado` y `activo`; no deben copiarse a declaraciones a partir de fechas sin aprobación.

La acción futura debe crear la declaración para la cuota seleccionada, no inferir que se pagó la siguiente cuota por el contador del plan. Al deshacerla se retiraría la declaración activa; la operación no debe borrar ni modificar el gasto programado de esa cuota. Las filas ya presentes en `installment_payments` se preservarían como registros explícitos existentes; su interpretación y fecha se deben confirmar como parte de la migración.

### Migración de datos históricos — decisión abierta para el dueño

Hay dos alternativas para las cuotas vencidas que no tienen un registro en `installment_payments`:

1. **(a) Marcar como declaradas todas las cuotas ya vencidas.** Evita mostrar una gran cantidad de cuotas sin confirmar y reduce preguntas iniciales, pero convierte una inferencia por fecha en una declaración que el usuario quizá nunca hizo. Esta alternativa no es compatible con el invariante propuesto de no mostrar como pagada una cuota sin declaración explícita, salvo que el dueño apruebe esa excepción histórica.
2. **(b) No inferir declaraciones por vencimiento.** Las cuotas pasadas sin registro aparecerían como `VENCIDA_SIN_CONFIRMAR`. Es la opción recomendada: conserva la verdad del libro y no perpetúa un historial potencialmente falso, aunque puede presentar muchas cuotas para revisar.

Si se elige (b), ofrecer una revisión en lote de las cuotas vencidas sin confirmar: el usuario puede seleccionar una o varias y responder «¿Ya la pagaste?». Solo las seleccionadas se declaran pagadas y reciben su `fecha_declaracion` del momento de la confirmación; no se inventa una fecha anterior. Esta revisión no equivale a una transacción bancaria.

### Impacto en cálculos

- `cuotas_pagadas_calculada` debe contar las declaraciones explícitas, no las fechas de vencimiento. `cuotas_restantes` debe ser `numero_cuotas` menos esa cuenta. `cuotas_pagadas_a_fecha()` puede seguir ayudando a identificar cuotas vencidas, pero no puede alimentar el contador de pagadas. El campo persistido `cuotas_pagadas`, si se conserva, no puede ser una verdad paralela: deberá derivarse de las declaraciones o mantenerse sincronizado con ellas.
- La propiedad actual `monto_restante` (`models/installment_model.py:130-136`) debe sumar los importes de todas las cuotas sin declarar, no únicamente las cuotas posteriores a un corte por fecha. **En el modelo actual no existe una propiedad `monto_pendiente`; el nombre vigente es `monto_restante`.**
- `completado` / `activo`, si continúan representando el avance del pago, deben depender de si todas las cuotas tienen declaración explícita.
- El progreso y el texto «x/y cuotas» de `views/pages/planes_view.py:95,277-281,333` deben contar solo declaraciones.
- El flag `pagada` del resumen mensual en `controllers/installment_controller.py:195-218` debe representar una declaración, no una comparación de fechas; si hace falta, el resumen puede exponer también el estado `PENDIENTE` / `VENCIDA_SIN_CONFIRMAR` / `PAGADA`.
- **No deben cambiar los totales mensuales de gastos:** una declaración o su deshacer no crea, modifica ni elimina filas de `expenses` ni altera sus snapshots. Los totales de gastos siguen basándose en `expenses`; el resumen de cuotas puede seguir mostrando el importe programado del mes independientemente del estado.
- **Debe preservarse el invariante de espacios de cuota de la migración 028:** una fila de `expenses` por cada espacio `(installment_purchase_id, installment_number)` y ninguna duplicación, protegido por `uq_expenses_installment_slot` (`migrations/028_installments_single_source_of_truth.py:164-179`). La cantidad de filas y la suma de sus importes deben seguir correspondiendo a `numero_cuotas` y `monto_total` (`:774-788`). Declarar o deshacer un pago no altera esos gastos programados.

### UI propuesta

- Una cuota futura sin declaración muestra `Pendiente` y su vencimiento.
- Una cuota cuyo vencimiento llegó o pasó y no tiene declaración muestra **«Vencida — ¿la pagaste?»** con una acción de un toque para declararla.
- Una cuota declarada muestra **«Pagada — declarada el [fecha/hora]»** y permite deshacer la declaración.
- La revisión en lote para el historial vencido debe dejar claro qué cuotas se van a confirmar y registrar el momento de esa confirmación.
- Estos controles solo registran lo que informa el usuario. Nada en el estado, el botón o el historial implica que la aplicación ejecutó, verificó o recibió una transacción bancaria.

### Invariantes y tests requeridos (para implementar más adelante)

- Una cuota sin declaración nunca se muestra como `PAGADA`, aunque su fecha de vencimiento haya pasado.
- La misma cuota no puede declararse dos veces; la unicidad de `installment_purchase_id` + `numero_cuota` debe protegerse también en persistencia.
- Deshacer una declaración devuelve la cuota al estado derivado de su vencimiento: `PENDIENTE` si aún no venció o `VENCIDA_SIN_CONFIRMAR` si ya venció.
- Declarar o deshacer una cuota no modifica los totales mensuales de gastos ni los gastos/snapshots asociados.

### Fuera de alcance

La ejecución real de pagos, la integración bancaria, la conciliación y la importación de movimientos bancarios quedan fuera de esta propuesta. Se remite a `AGENTS/ROADMAP_PAGOS_Y_BANCOS.md` para el roadmap correspondiente; ese documento no forma parte de este cambio.

### Preguntas abiertas para el dueño

1. ¿Se aprueba el invariante de que solo una declaración explícita puede mostrar una cuota como pagada?
2. ¿Qué opción se elige para las cuotas históricas vencidas sin registro: (a) marcarlas como declaradas por vencimiento, aceptando la excepción descrita, o (b) dejarlas `VENCIDA_SIN_CONFIRMAR` y ofrecer la revisión en lote? La recomendación de esta propuesta es (b).
3. ¿Las filas existentes de `installment_payments`, creadas por el flujo `pagar_cuota`, se aceptan como declaraciones explícitas y deben conservarse con su `created_at` como fecha inicial de declaración?
4. ¿`fecha_pago` debe seguir representando la fecha de pago que informa el usuario, separada de `fecha_declaracion`, o se quiere registrar únicamente el momento de la declaración?
5. Al deshacer, ¿se elimina la declaración activa o se conserva un historial de declaraciones y desmarcados? En ambos casos, el gasto mensual debe permanecer intacto.
6. ¿Se permitirá declarar pagada una cuota antes de su vencimiento, y la acción en lote debe aplicarse solo a cuotas seleccionadas o a todas las vencidas de un plan?
