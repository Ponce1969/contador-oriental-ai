# Especificación de producto e ingeniería — Margen disponible hasta el próximo ingreso

> **Estado:** diseño aprobado para la Fase 2 de [ROADMAP_PAGOS_Y_BANCOS.md](ROADMAP_PAGOS_Y_BANCOS.md). No está implementado ni constituye una promesa de entrega.
>
> **Principio:** usar únicamente información que la familia registró en Contador Oriental. Ninguna cifra representa un saldo bancario ni una confirmación externa.

## 1. Propósito, pregunta y límites

La funcionalidad responde dos preguntas relacionadas:

1. **¿Cuál es mi margen estimado para gastar desde ahora hasta el próximo ingreso recurrente?** El horizonte se mueve con la fecha de ese ingreso; no es un cálculo mensual por defecto.
2. **¿A cuánto equivale ese margen por día del horizonte?** Es una referencia aritmética para ese período, no un presupuesto diario ni una autorización de gasto.

El resultado se calcula por moneda y muestra los recursos registrados, los gastos ya registrados y los compromisos que se descuentan. No se debe llamar «saldo», «efectivo disponible» ni «dinero asegurado».

### Fuera de alcance explícito

- Conectar con bancos, tarjetas, agregadores u otras fuentes externas, ni consultar o afirmar saldos bancarios.
- Predicción estadística, inteligencia artificial o aprendizaje automático. Las recurrencias se proyectan determinísticamente a partir de los datos registrados.
- Bloquear, autorizar o ejecutar compras, transferencias o pagos.
- Crear un presupuesto tradicional, comparar contra un presupuesto ni presentar un «margen libre hasta fin de mes» como pregunta o producto alternativo. Fin de mes solo es el fallback de horizonte descrito en §3.
- Combinar UYU y USD en la cifra principal.

## 2. Definiciones y contrato de cálculo

### 2.1 Unidad de cálculo

El cálculo es una función pura que recibe `hoy`, el entorno seleccionado, ingresos, gastos, cuotas y estados de pago, saldo del hogar, metas/aportes y cotización opcional. No consulta el reloj ni la base de datos por su cuenta. Todos los importes usan `Decimal` y se calculan separadamente por moneda.

Para «gastado ya» se toma desde el primer día del mes calendario actual hasta `hoy`, inclusive. No se agrega un saldo inicial ni dinero arrastrado de meses anteriores: el sistema no tiene una declaración de fondos iniciales. Por eso el resultado es una estimación de flujo basada en el registro del mes, no una reconstrucción de efectivo real.

### 2.2 Ingresos conservadores y horizonte

**Ingreso no recurrente elegible:** una entrada no recurrente guardada en el ledger, en la moneda y entorno aplicables, con `fecha` entre el inicio del mes actual y `hoy`, inclusive. Se interpreta como una declaración del usuario de que el ingreso fue percibido. Se excluyen todos los ingresos no recurrentes con fecha futura: no definen el horizonte ni se cuentan como recursos.

**Ingreso recurrente elegible:** una recurrencia cuya `fecha` de inicio ya llegó (`fecha <= hoy`) y cuya `frecuencia` permite calcular ocurrencias. Se cuentan sus ocurrencias desde el inicio del mes actual hasta el horizonte inclusive. Una recurrencia cuya fecha de inicio todavía es futura no se cuenta. La aplicación no verifica la acreditación: es una proyección declarativa basada en la recurrencia registrada.

**Regla de horizonte:**

1. Para cada ingreso recurrente elegible, calcular la primera ocurrencia programada en o después de `hoy`; elegir la fecha más temprana entre ellas. Una ocurrencia de hoy se considera el próximo ingreso para este cálculo.
2. **DECIDIDO — día de cobro de las recurrencias:** hoy no existe un campo independiente de día de cobro y la lógica existente no usa `fecha.day` para calcular recurrencias. Se usa el `fecha.day` ya registrado como día de cobro/ocurrencia, sin agregar una columna ni requerir una migración. Para `Diaria`, `Semanal` y `Quincenal`, avanzar 1, 7 y 14 días desde `fecha`; para las frecuencias mensual, bimestral, trimestral, semestral y anual avanzar uno, dos, tres, seis y doce meses conservando `fecha.day`. Si el mes de destino tiene menos días que ese valor, usar su último día. La fecha es estimada, no confirma acreditación, y esta suposición debe mostrarse visiblemente en la UI.
3. Si una ocurrencia calculada quedó antes de `hoy`, avanzar por la frecuencia hasta encontrar una fecha `>= hoy`; nunca dividir por un horizonte pasado.
4. **DECIDIDO — no hay ingreso recurrente iniciado:** usar como horizonte el último día del mes calendario actual y mostrar el aviso de fallback. No sustituirlo por un ingreso no recurrente esperado. Si existe una recurrencia iniciada pero sin frecuencia utilizable, tratarla como dato incompleto según §3; no aplicar este fallback.

Sea `m0` el primer día del mes actual, `H` el horizonte y `c` una moneda:

```text
I(c) = suma de ingresos no recurrentes registrados con fecha en [m0, hoy]
     + suma de ocurrencias de ingresos recurrentes iniciados con fecha en [m0, H]
```

La suma conserva moneda y entorno. Los datos históricos de ingresos de meses anteriores no se convierten en saldo inicial.

### 2.3 Disponible, gastos realizados y margen

**Disponible estimado antes de compromisos (`D`):** recursos elegibles del período menos salidas del mes que ya están registradas como realizadas:

```text
E(c) = gastos registrados en [m0, hoy] que no están pendientes,
       no son filas generadas de cuotas, y pertenecen a la moneda/entorno
     + cuotas declaradas pagadas con fecha_pago en [m0, hoy]
     + aportes a metas registrados en [m0, hoy]
D(c) = I(c) - E(c)
```

Las filas de cuotas se excluyen del primer sumando para no descontarlas dos veces: el movimiento pagado se reconoce por su declaración de pago; la cuota impaga se reconoce en los compromisos. Un gasto marcado `pendiente` que no pueda identificarse como cuota o recurrencia conocida deja el conjunto incompleto: no se lo debe tratar silenciosamente como pagado ni como cero.

**Comprometido (`C`):** suma de las cuatro fuentes obligatorias, calculada por moneda:

```text
C(c) = C_cuotas(c) + C_recurrentes(c) + C_hogar(c) + C_metas(c)
```

1. **Cuotas de tarjeta (`C_cuotas`)**: suma de `monto_cuota` para cada cuota de un plan activo cuya declaración no sea `PAGADA` y cuyo vencimiento sea anterior o igual a `H`. Incluye vencidas sin confirmar como compromiso inmediato; el vencimiento nunca se transforma por sí solo en pago. Las cuotas ya declaradas pagadas no entran aquí.
2. **Gastos recurrentes (`C_recurrentes`)**: suma de las ocurrencias de gastos con `es_recurrente == True`, `fecha <= hoy`, frecuencia utilizable y entorno elegido, en `[hoy, H]`, excepto ocurrencias ya registradas como realizadas en `E`. Una ocurrencia registrada se cuenta una sola vez. Las recurrencias se generan desde `fecha` como ancla y con la misma regla de frecuencia declarada en §2.2. Si hay una recurrencia marcada como tal pero sin frecuencia utilizable, los datos están incompletos y no se debe ocultar la incertidumbre.
3. **Hogar compartido (`C_hogar`) — DECIDIDO:** descontar solo lo que la familia consultante debe, por moneda y período, según el saldo neto; no usar el gasto bruto compartido. La fuente `compute_balance` entrega `net_balance` positivo cuando la familia debe al hogar y negativo cuando el hogar debe a la familia. Para expresar el neto desde la perspectiva de la familia consultante, definir `B0(c)` y `B1(c)` como el opuesto de ese `net_balance`; así, un neto negativo para la familia representa lo que debe y un neto positivo representa lo que le deben:

   ```text
   B0(c) = -net_balance de la familia consultante en compute_balance(start_date=None, end_date=hoy)
   B1(c) = -net_balance de la familia consultante en compute_balance(start_date=hoy + 1 día, end_date=H), si H > hoy
   B1(c) = 0, si H == hoy
   C_hogar(c) = max(0, -B0(c)) + max(0, -B1(c))
   ```

   Solo el neto negativo desde la perspectiva de la familia se descuenta. Un neto positivo —el hogar debe a la familia— **nunca se suma como dinero disponible**: aún no se transfirió y contarlo inflaría el margen. No usar el gasto bruto, porque volvería a contar gastos que la persona ya registró en `E`. Al no haber una fecha de vencimiento para la deuda neta actual, se considera compromiso inmediato. Los settlements son declaraciones registradas, no pagos bancarios confirmados.
4. **Aportes a metas (`C_metas`)**: solo descontar un aporte futuro si existe un importe mensual periódico explícito configurado para esa meta. Para el intervalo parcial, prorratear el importe mensual por los días calendario del intervalo `[hoy, H]` que caen en cada mes:

   ```text
   C_metas(c) = Σ por meta g en moneda c, activa y con aporte mensual A_g
                Σ por mes q [ A_g × días([hoy, H] ∩ q) / días_del_mes(q) ]
   ```

   No inferir el aporte de `current_amount`, del objetivo, del plazo ni de aportes históricos. Si no hay aporte periódico definido, su descuento es cero y debe indicarse como «sin aporte periódico configurado»; no se inventa una contribución. Los aportes ya registrados se descuentan en `E`, no otra vez en `C_metas`.

**Margen estimado por moneda:**

```text
M(c) = D(c) - C(c)
```

El margen negativo se conserva como negativo; nunca se recorta a cero ni se esconde. No se suman monedas para formar `D`, `C` o `M`.

### 2.4 Equivalente por día

Contar días calendario inclusivos desde hoy hasta el horizonte:

```text
N = (H - hoy).days + 1
M_diario(c) = M(c) / N
```

Hoy siempre se incluye. Si el próximo ingreso es hoy, `H = hoy` y `N = 1`. Si una fecha candidata ya pasó, se avanza a la próxima ocurrencia o se usa el fallback; jamás se usa `N <= 0`. El equivalente diario conserva el signo del margen y no es una recomendación de gasto diario.

## 3. Fallbacks, falta de datos y margen negativo

- **DECIDIDO — no hay ingreso recurrente iniciado:** `H = fin del mes actual`; mostrar el aviso de fallback junto a la fecha. Esto no cambia la pregunta principal a un cálculo mensual. Una recurrencia iniciada sin frecuencia utilizable es dato incompleto, no motivo para aplicar el fallback.
- **No hay ingresos elegibles para el período:** no interpretar ausencia de filas como ingreso cero conocido ni como saldo inicial cero. Mostrar estado vacío y no mostrar un margen numérico. Informar que faltan ingresos percibidos registrados y que no se conoce el saldo inicial.
- **Fuente necesaria no responde, hay recurrencia sin frecuencia, un importe/moneda requerido no puede interpretarse o queda un gasto pendiente sin clasificar:** no mostrar un número parcial como si fuera completo. Explicar exactamente qué dato falta. No sustituir errores por cero ni reutilizar una cifra anterior como vigente.
- **Metas sin aporte mensual explícito:** mostrar el supuesto «sin aporte periódico configurado» y no descontar una cantidad inventada. La estimación puede mostrarse si las demás fuentes necesarias están completas, pero debe dejar claro que no contempla un compromiso de ahorro no configurado.
- **Margen negativo:** mostrar el valor con signo y texto de déficit (por ejemplo, «El margen estimado es negativo: faltan 1.200 UYU para cubrir los compromisos hasta el 15/04»). El equivalente diario también conserva el signo; no presentar el déficit como cero disponible.

## 4. Multi-moneda

UYU y USD se calculan en columnas independientes. Nunca se suman entre sí ni se convierten para formar el margen principal. La interfaz muestra el resultado y desglose para cada moneda que tenga recursos o movimientos.

Puede mostrarse una equivalencia informativa total en UYU, separada del resultado principal:

```text
mid = (compra + venta) / 2
M_equivalente_UYU = M(UYU) + M(USD) × mid
```

Debe llevar la fecha de la última cotización guardada y la etiqueta «equivalencia informativa». Si falta la cotización, es cero o no es válida, omitir la equivalencia y decirlo; nunca mostrar cero como tipo de cambio ni ocultar la vista separada por moneda. Una cotización antigua debe identificarse como tal, no como actual.

## 5. Entorno: hogar, campo y consolidado

Aplicar el entorno activo, sin reinterpretar los datos:

- **`hogar`:** filtrar ingresos, gastos recurrentes, gastos realizados y planes de cuotas por `entorno == "hogar"`. Incluir el saldo del hogar compartido y aportes de metas familiares porque son compromisos del hogar.
- **`campo`:** filtrar ingresos, gastos y cuotas por `entorno == "campo"`. Excluir el saldo del hogar compartido y los aportes a metas familiares: esos modelos no identifican un entorno propio y asignarlos al campo inventaría una imputación.
- **`consolidado`:** incluir ingresos, gastos y cuotas de ambos entornos, además de obligaciones compartidas y metas familiares.

La regla mantiene hogar/campo como centros de costo para los registros que tienen ese campo y trata los objetos familiares sin entorno como pertenecientes al hogar. En la pantalla siempre se muestra el entorno seleccionado; no se mezclan vistas sin indicarlo.

## 6. Honestidad y supuestos visibles

En toda carga correcta se muestra **ESTIMACIÓN** y una aclaración de que la aplicación usa declaraciones del ledger. «Pagada» o «cobrado» no significa confirmado por un banco. La cifra no representa efectivo, saldo de cuenta ni crédito disponible; puede omitir operaciones no registradas y saldos que vienen de meses anteriores.

El desglose debe estar disponible junto al número y presentar, como mínimo:

- Disponible estimado y gastos/aportes ya registrados que lo componen.
- Cuotas pendientes, gastos recurrentes, hogar compartido y metas, cada uno por separado y por moneda.
- Fecha del próximo ingreso o la fecha de fin de mes usada como fallback.
- Moneda, entorno, días incluidos y supuestos de recurrencia/aporte periódico, incluido el uso de `fecha.day` como día de cobro estimado y el ajuste al último día en meses cortos.
- En hogar compartido, el criterio aplicado: solo se descuenta el neto negativo desde la perspectiva de la familia; un neto positivo a su favor no se agrega al disponible.
- Fecha de cotización si se ofrece equivalencia.

Si algún importe no se conoce, se muestra como desconocido/no configurado y no se sustituye por cero sin explicarlo. Una cifra parcial nunca se etiqueta como margen completo.

## 7. UI responsive, estados y textos

### Regla responsive

- **Móvil (ancho <= 600 px):** el acceso vive en el menú hamburger/drawer. No agregar otra tarjeta al dashboard móvil.
- **Tablet/escritorio (ancho > 600 px):** puede tener un acceso o resumen más visible, además del acceso de navegación. La prominencia es una regla adaptable, no un mockup ni un requisito de duplicar la superficie.
- En todos los tamaños se ofrece la misma cifra, moneda, horizonte, aviso y desglose. La decisión de ubicación no altera el cálculo.

### Contenido mínimo y cadenas de interfaz

- Ítem de navegación: **«¿Cuánto puedo gastar?»**
- Título: **«Margen estimado hasta tu próximo ingreso»**
- Aviso permanente: **«ESTIMACIÓN · Basada en tus registros; no es tu saldo bancario ni garantiza efectivo disponible.»**
- Horizonte normal: **«Próximo ingreso estimado: {fecha}»**
- Fallback — **DECIDIDO:** **«No hay un ingreso recurrente activo registrado. Usamos el fin de este mes como horizonte.»**
- Supuesto de cobro recurrente, visible en el desglose: **«Día de cobro estimado: usamos el día {día} de la fecha de inicio registrada; si el mes tiene menos días, usamos su último día. Esto no confirma que el ingreso se acredite ese día.»**
- Resumen: **«Disponible estimado: {importe} {moneda}»**, **«Comprometido: {importe} {moneda}»**, **«Margen hasta {fecha}: {importe} {moneda}»**.
- Equivalente diario: **«Promedio diario estimado (incluye hoy; {N} días): {importe} {moneda}/día»**.
- Desglose siempre visible en su resumen: **«Cuotas pendientes»**, **«Gastos recurrentes»**, **«Hogar compartido: solo el neto que debés; lo que te deben no se suma al disponible»**, **«Aportes periódicos a metas»** y **«Gastos/aportes ya registrados»**. Acción para ampliar el detalle: **«Ver movimientos y supuestos»**. El total no se renderiza sin estas líneas y sus valores/estados.
- Margen negativo: **«El margen estimado es negativo: faltan {importe} {moneda} para cubrir los compromisos hasta {fecha}.»**
- Sin ingresos suficientes: **«No hay ingresos registrados para calcular el margen. Registrá los ingresos ya percibidos; no vamos a asumir un saldo inicial.»**
- Datos incompletos: **«No podemos calcular una estimación confiable. Falta: {dato}. No mostraremos un número.»**
- Error de actualización: **«No se pudo actualizar la estimación. No mostraremos un valor anterior como si fuera actual.»**
- Metas sin configuración: **«Metas de ahorro: sin aporte periódico configurado; no se descuenta un monto supuesto.»**
- Sin cotización: **«Equivalencia informativa no disponible: no hay una cotización guardada.»**

Los ceros solo se muestran cuando la fuente se consultó correctamente y no hay importe aplicable. Un fallo de consulta se representa como error, no como `0`.

## 8. Fuentes de datos y trabajo requerido

| Número o dato | Fuente actual verificada (archivo:líneas) | Estado para esta especificación |
|---|---|---|
| Ingresos del mes, recurrencia y moneda | `IncomeService.list_for_month(year, month, entorno=None) -> list[Income]` y `get_total_by_month(year, month, currency=None, entorno=None) -> dict[str, Decimal]` (`services/domain/income_service.py:67-88,107-123`); campos `fecha`, `currency`, `entorno`, `es_recurrente`, `frecuencia` (`models/income_model.py:122-143`); frecuencias (`models/categories.py:215-225`). | **Directamente usable** para listas mensuales, filtro por entorno y totales por moneda. **Trabajo nuevo:** enumerar ocurrencias en un intervalo móvil y elegir el próximo día; `list_for_month` aplica el límite de inicio de la recurrencia, pero no genera sus fechas futuras ni un rango arbitrario. **Brecha:** `Income` no tiene un estado `cobrado`; se necesita mantener la convención explícita de que una fila no recurrente guardada es declaración del usuario, y excluir las fechadas después de hoy. No hay verificación bancaria. |
| Gastos realizados, moneda y recurrencia | `ExpenseRepository.get_by_month(year, month, entorno=None) -> Sequence[Expense]` (`repositories/expense_repository.py:107-121`); `ExpenseService.list_by_month(year, month, entorno=None) -> list[Expense]` y `get_total_by_month(year, month, currency=None, entorno=None) -> dict[str, Decimal]` (`services/domain/expense_service.py:60-65,100-116`); campos (`models/expense_model.py:24-69`). | **Directamente usable** para consultar gastos guardados de un mes, filtrar entorno y agrupar por moneda. **Trabajo nuevo:** consulta/proyección por fechas de recurrencias dentro del horizonte, deduplicación con registros ya realizados y separación de cuotas/pending. `get_by_month` solo filtra filas guardadas por mes; no expande recurrencias. |
| Cuotas de tarjeta impagas | `InstallmentController.obtener_resumen_mes(anio, mes, ref_date=None) -> dict[str, Any]` (`controllers/installment_controller.py:250-294`); `obtener_estado_cuotas(purchase_id, ref_date=None) -> Result[list[InstallmentCuotaEstado], AppError]` (`:223-232`); `proyectar_meses(meses=6, ref_date=None) -> dict[str, Decimal]` (`:366-386`); calendario y declaraciones (`models/installment_model.py:25-90,115-145,163-170`). | **Directamente usable** para detalle de vencimiento y declaración de pago, importe y moneda. `obtener_resumen_mes` devuelve `pagada`, `estado` y `fecha_pago`, pero `totales_por_moneda` suma también las pagadas; filtrar los `items`. `proyectar_meses` suma cuotas por mes sin filtrar declaraciones. **Trabajo nuevo:** orquestar estados de todos los planes y limitar las cuotas impagas al intervalo `[hoy, H]`, manteniendo las vencidas sin confirmar como pendientes. Los planes tienen `entorno` (`models/installment_model.py:60-65`) pero el resumen no recibe filtro: filtrar por el plan. |
| Obligación de hogar compartido | `HouseholdController.get_balance(start_date=None, end_date=None) -> Result[list[MemberBalance], Exception]` (`controllers/household_controller.py:342-365`); `HouseholdBalanceService.compute_balance(household_id, caller_familia_id, start_date=None, end_date=None) -> list[MemberBalance]` (`services/domain/household/balance_service.py:121-127`); detalle de fórmula/moneda (`:150-157,239-255`; `models/household_model.py:59-81`). | **Directamente usable** por moneda, familia, límites de período y settlements. El neto se calcula como `parte igual - aportado - settlements pagados + settlements recibidos`; positivo significa que la familia debe al hogar. **Trabajo nuevo:** seleccionar la familia consultante, tomar su saldo por moneda y convertir únicamente saldos positivos en compromiso; resolver el corte actual/ventana sin duplicar movimientos. No expone un filtro `entorno`, por lo que la política de §5 lo asigna a hogar/consolidado. |
| Aportes y compromiso de metas | `SavingsGoalService.list_goals(active_only=False) -> list[SavingsGoal]` (`services/savings_goal_service.py:111-115`); `list_contributions(goal_id) -> list[GoalContribution]` (`:162-164`); `simulate_goal(goal_id, monthly_savings, labor_boost_amount=Decimal("0.00"), labor_boost_desc="") -> GoalSimulationResult` (`:166-175`); campos/fechas (`models/savings_goal_model.py:36-67,78-96,154-166`); controller (`controllers/savings_goal_controller.py:94-126,128-184`). | **Directamente usable** para metas, aportes realizados con fecha y simulación. `simulate_goal` recibe `monthly_savings` como argumento; no lo persiste como compromiso de la meta. **Faltante:** importe periódico planificado por meta y una consulta por intervalo; el modelo actual no define un aporte recurrente. Hasta existir configuración explícita, no inferirlo y mostrar «sin aporte periódico configurado». Las metas no tienen `entorno`; se asignan a hogar/consolidado según §5. |
| Cotización y equivalencia informativa | `ExchangeRateService.fetch_rate() -> Result[tuple[Decimal, Decimal], AppError]` (`services/infrastructure/exchange_rate_service.py:36-61`); `ExchangeRateRepository.get_latest() -> ExchangeRate | None` (`repositories/exchange_rate_repository.py:55-62`); `ExchangeRateController.get_display_rate() -> tuple[Decimal, Decimal, bool]` (`controllers/exchange_rate_controller.py:18-38`); fórmula mid (`services/domain/household/balance_service.py:93-106`). | **Directamente usable**: `get_latest` devuelve última cotización guardada o `None`; se puede calcular `mid` con compra/venta. **Trabajo nuevo:** integrar la cotización opcional y mostrar su fecha/frescura. Si no hay dato, omitir la equivalencia; el controller de visualización devuelve ceros cuando falta cotización, que no deben usarse como importe. |
| Entorno seleccionado | `core/state.py:1-10`; `services/domain/income_service.py:67-88`; `repositories/expense_repository.py:107-121`; entorno del plan en `models/installment_model.py:60-65` | **Directamente usable** para hogar/campo/consolidado en ingresos y gastos; el modelo de cuota también tiene entorno. **Trabajo nuevo:** aplicar una política única a fuentes que no tienen ese atributo: hogar compartido y metas son familiares, se incluyen en hogar/consolidado y se excluyen de campo. |
| Navegación y responsive | `MainLayout._top_bar()` y `_build()` (`views/layouts/main_layout.py:126-170,279-348`); registro de rutas (`configs/routes.py:15-23,73-111,228-247`); `get_device_type(width)` (`core/responsive.py:1-6`); `AppState.device`/`active_entorno` (`core/state.py:1-10`); `page.width` en `main.py:224-238` y `core/app.py:56-64`; enrutado (`core/router.py:41-73`). | **Directamente usable** como infraestructura: el layout usa `AppState.device`, el botón `MENU` muestra rutas y la barra inferior se omite en móvil; `get_device_type` define móvil <=600, tablet <=1024 y escritorio >1024; `page.width` actualiza el estado. **Trabajo nuevo:** registrar una ruta/página y el acceso al drawer, y decidir la superficie ancha. No se crea ninguna en esta especificación. |

## 9. Criterios de aceptación y plan de tests (describir, no implementar)

1. El motor de cálculo es puro, recibe `hoy` inyectable y usa `Decimal`; repetir una entrada idéntica produce el mismo resultado sin depender del reloj, base de datos o cotización de red.
2. Verificar ocurrencia de ingreso recurrente desde ancla/frecuencia, fecha de inicio futura, frecuencia faltante, recurrencia mensual en meses cortos y próximo ingreso exactamente hoy. Para hoy, el horizonte tiene un día; las fechas candidatas pasadas se avanzan y nunca generan denominador cero.
3. Verificar ausencia de recurrencias iniciadas: fin de mes con aviso; una recurrencia iniciada sin frecuencia utilizable produce datos incompletos, no fallback. Ausencia total de ingresos: estado vacío sin margen numérico. Un ingreso único futuro no se cuenta ni elige horizonte.
4. Verificar moneda única UYU, moneda única USD y presencia de ambas; nunca sumar UYU+USD en el margen. Cotización válida usa mid solo para la equivalencia; cotización ausente/no válida omite equivalencia sin afectar los resultados separados.
5. Verificar gastos ya realizados frente a pendientes; recurrencia dentro/fuera del horizonte; que una ocurrencia registrada no se descuente dos veces; y que un gasto pendiente sin clasificación impida presentar un total como completo.
6. Verificar cuota pagada (con fecha de pago), pendiente futura y vencida sin confirmar; solo las impagas con vencimiento hasta `H` se comprometen, las pagadas no, y los totales mensuales que incluyen pagadas no se reutilizan como total pendiente.
7. Verificar neto negativo desde la perspectiva de la familia consultante (deuda a descontar), neto positivo a su favor (no se suma al disponible), settlements, monedas distintas, períodos y hogar inexistente; un saldo positivo a favor de la familia nunca se convierte en efectivo disponible.
8. Verificar metas con aporte mensual explícito (prorrateo por días), aporte ya registrado y metas sin aporte definido. En el último caso no inferir un monto de la meta, historial o `simulate_goal`; mostrar la nota de configuración y descontar únicamente cero conocido.
9. Verificar `hogar`, `campo` y `consolidado`: filtro de ingresos/gastos/cuotas; hogar y metas solo en hogar/consolidado; el mismo dato no aparece dos veces al consolidar.
10. Verificar margen negativo y equivalente diario firmado, inclusividad de hoy, fin de mes como único fallback sin recurrente, errores/fuentes incompletas sin cifra parcial ni valor anterior.
11. Verificar que todo número visible viene acompañado por moneda, entorno, horizonte, aviso ESTIMACIÓN y las líneas de `Disponible`, las cuatro fuentes de comprometido y gastos/aportes realizados. El desglose muestra el supuesto del día de cobro basado en `fecha.day` y deja claro que los saldos netos positivos del hogar no se agregan al disponible. El detalle de movimientos se puede ampliar con un toque, pero nunca es el único lugar donde se explica el total.

## 10. Estado de preguntas del dueño

No hay preguntas abiertas. Las decisiones sobre el fallback de fin de mes (§2.2 y §3), el uso visible de `fecha.day` como día de cobro con ajuste al último día del mes (§2.2 y §6) y el descuento exclusivo de la deuda neta del hogar (§2.3 y §6) están cerradas. La implementación puede comenzar conforme a esta especificación aprobada.
