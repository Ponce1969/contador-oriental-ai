# Hoja de ruta: pagos y bancos

> **Estado:** documento de principios y posibilidades futuras. Nada de lo descrito aquí está implementado ni constituye una promesa, compromiso de entrega o fecha objetivo.

## 1. Propósito y estado

Este documento establece el principio que debe guiar cualquier evolución relacionada con pagos y bancos, y ordena posibles pasos futuros. La aplicación es un **libro de registro (ledger)** para llevar el control de ingresos, gastos y obligaciones; no es un procesador de pagos.

Al 2026-12-03, el estado informado es que la aplicación no tiene integraciones con bancos ni medios de pago. Cada estado **«pagada»** o **«cobrado»** es una declaración del usuario guardada en el ledger: no confirma por sí mismo que un banco haya ejecutado una operación ni sirve como comprobante bancario.

## 2. Principio rector (no negociable)

La aplicación registra información; no ejecuta movimientos de dinero. La interfaz nunca debe dar a entender que una transferencia, un pago o una acreditación real ocurrió si solo existe un registro o una declaración del usuario.

- Diferenciar de forma visible **«registrado/declarado por vos»** de **«ejecutado por el banco»**.
- Usar «ejecutado por el banco» únicamente cuando exista una confirmación atribuible a una fuente bancaria confiable; un vencimiento, una acción de registro o un saldo ingresado manualmente no son esa confirmación.
- Toda funcionalidad futura debe preservar esta distinción en sus textos, estados y reportes.

## 3. Fase 1 — Honestidad declarativa (prerrequisito)

Antes de ofrecer proyecciones o información bancaria, el estado de pago de una cuota debe representar una declaración explícita del usuario. La fecha de vencimiento puede indicar que una cuota está pendiente o vencida, pero **nunca debe marcarla automáticamente como pagada**.

La declaración debe quedar diferenciada de una ejecución confirmada por un banco y no debe presentarse como comprobante de pago. El ciclo y los estados de una cuota se especifican en [«Ciclo de vida de pago de una cuota»](INSTALLMENT_EXPENSES_SPEC.md#ciclo-de-vida-de-pago-de-una-cuota), en `AGENTS/INSTALLMENT_EXPENSES_SPEC.md`; esta hoja de ruta no duplica esa definición.

## 4. Fase 2 — «¿Cuánto puedo gastar?»

**Prioridad sugerida:** explorar primero una proyección de flujo de caja basada en los datos que la aplicación ya registra, sin depender de un banco. Es la opción con mayor valor potencial frente al esfuerzo de una integración bancaria, pero aquí se propone como dirección futura, no como funcionalidad disponible.

La proyección podría considerar:

- Ingresos declarados o esperados y su recurrencia.
- Cuotas pendientes y sus vencimientos.
- Obligaciones pendientes de hogares compartidos.
- Gastos recurrentes registrados, cuando correspondan.
- Metas de ahorro y aportes planificados, distinguiéndolos de dinero efectivamente apartado.

Una respuesta útil debería separar claramente:

1. **Disponible estimado hoy:** margen calculado con los datos registrados. Si falta un saldo inicial o una declaración de fondos disponibles, no afirmar que se conoce el efectivo real ni el saldo bancario; indicar esa limitación.
2. **Comprometido este mes:** obligaciones conocidas para el período, con sus vencimientos e importes registrados o estimados.
3. **Margen libre proyectado:** resultado estimado al comparar ingresos esperados con obligaciones y aportes planificados dentro de un horizonte explícito.

El resultado debe estar marcado como **ESTIMACIÓN**, mostrar el período y las premisas relevantes, y aclarar que puede no incluir movimientos no registrados. No equivale al saldo de una cuenta, al crédito disponible de una tarjeta ni a una garantía de que el dinero esté disponible.

## 5. Fase 3 — Saldo bancario de solo lectura

BROU no ofrece una API pública de consumo para consultar el saldo bancario desde una aplicación de terceros. Por tanto, no se presupone una conexión directa. Si se evalúa conocer un saldo bancario, estas son alternativas posibles y sus compromisos:

### a. Agregador de open banking

- **Qué aportaría:** consulta de solo lectura y potencial actualización de saldos o movimientos, únicamente para las instituciones y productos que cubra el proveedor.
- **Costo:** integración y mantenimiento; posibles tarifas del proveedor; además, revisión de consentimientos, términos y tratamiento de datos.
- **Riesgos:** cobertura incompleta, cambios de condiciones, interrupciones o datos desactualizados y dependencia de un tercero.
- **Por verificar antes de diseñar:** cobertura en Uruguay, términos y costos de opciones como Prometeo. Su mención es un candidato a investigar, no una integración confirmada.

### b. Importación de extracto OFX/CSV exportado por el usuario

- **Qué aportaría:** importar movimientos exportados por el usuario desde BROU en línea y asignarlos al modelo existente de gastos e ingresos; el saldo de cierre solo podría usarse si el archivo lo incluye.
- **Costo:** el usuario debe exportar y cargar el archivo; habría que diseñar la correspondencia de campos y tratar duplicados y correcciones.
- **Riesgos:** cambios o diferencias de formato, períodos incompletos, errores de importación y movimientos duplicados.
- **Por verificar antes de diseñar:** disponibilidad y formato real exportado por BROU en línea. No se asume que el formato OFX o CSV esté disponible ni que tenga una estructura determinada.

### c. Ingreso manual de saldo

- **Qué aportaría:** una captura puntual declarada por el usuario, acompañada por una etiqueta como **«Actualizado el …»** y su fuente (**«ingresado por vos»**).
- **Costo:** bajo en integración, pero requiere que el usuario ingrese y actualice el dato.
- **Riesgos:** errores de digitación y obsolescencia; el saldo no queda verificado por el banco y no debe parecer una consulta en tiempo real.

Ninguna de estas opciones debe presentarse como transferencia ni como confirmación de un pago ejecutado.

## 6. Fuera de alcance explícito

- Iniciar transferencias o pagos desde la aplicación: implicaría cargas legales, de seguridad y responsabilidad que no corresponden al propósito de ledger.
- Almacenar credenciales bancarias de los usuarios.
- Cualquier función o texto que sugiera que la aplicación mueve dinero, paga una cuota, acredita fondos o ejecuta una operación en nombre del usuario.

## 7. Preguntas abiertas a verificar antes de diseñar

- [ ] ¿BROU en línea permite exportar movimientos en OFX o CSV? ¿Cuál es el formato real y qué campos contiene?
- [ ] ¿Qué agregadores de open banking cubren instituciones de Uruguay y bajo qué términos, permisos y costos? Verificar en particular cualquier candidato antes de diseñar.
- [ ] ¿Una consulta de saldo de solo lectura necesita el número de cuenta, o basta otro mecanismo de autorización?
- [ ] ¿Qué requisitos de privacidad y seguridad aplican a guardar saldos bancarios frente a guardar credenciales? Las credenciales quedan fuera de alcance en cualquier caso.

## 8. Regla de honestidad para el futuro

Toda integración futura debe mostrar visiblemente **la fuente** del dato y **la hora o fecha de actualización**. Un saldo vencido o cuya actualización no pueda confirmarse nunca debe mostrarse como actual: debe identificarse como desactualizado, junto con su última actualización conocida, o dejar de presentarse como saldo vigente.
