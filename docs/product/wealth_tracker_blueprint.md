# Wealth Tracker Local-First para macOS

## 1. Resumen ejecutivo

Este producto evoluciona la app actual hacia un **wealth tracker personal local-first** orientado a macOS, con capacidad de operar completamente **offline**, persistencia en **SQLite** y estrategia de **backup automático** hacia carpetas sincronizadas con iCloud Drive, Google Drive u otro proveedor local.

La premisa central del producto es tratar el patrimonio personal como un **fondo privado** con lógica de cuotas/unidades, separando estrictamente:

- **Movimientos de capital:** aportes y retiros.
- **Resultados:** valorización, intereses, dividendos, rentas, resultados realizados y no realizados.
- **Pasivos:** deudas y obligaciones.
- **Patrimonio neto:** activos menos pasivos.

El objetivo es construir una base seria para wealth management personal con:

- dashboard ejecutivo;
- valorización multi-activo;
- soporte multi-moneda;
- P&L por periodo;
- balance personal;
- flujo de movimientos;
- trazabilidad/auditoría;
- reportes PDF;
- preparación para futuras integraciones con brokers, bancos y APIs de mercado.

## 2. Objetivo del sistema

### Objetivo principal

Permitir el seguimiento integral, auditable y preciso del patrimonio personal como si fuese un fondo de inversión privado de un solo partícipe, dejando lista la base para múltiples perfiles en el futuro.

### Objetivos específicos

- Consolidar activos y pasivos en una sola vista patrimonial.
- Separar correctamente capital aportado/retiros de resultados financieros.
- Calcular patrimonio neto y valor cuota/NAV por unidad.
- Medir rendimiento real por activo, categoría, moneda y total.
- Mantener histórico de valuaciones y movimientos.
- Generar reportes claros, exportables y auditables.
- Operar offline con backups confiables y restauración guiada.

## 3. Principios del modelo financiero

1. **Aportes y retiros nunca deben afectar P&L.**
2. **El valor cuota cambia por NAV, no por aportes/retiros.**
3. **Toda valorización debe quedar historizada.**
4. **Todo monto en divisa debe conservar moneda original y tipo de cambio trazable.**
5. **Los pasivos se registran por saldo pendiente, no solo por principal original.**
6. **No se deben borrar físicamente registros financieros clave en operación normal.**
7. **Las ventas parciales deben usar FIFO en el MVP.**

## 4. Alcance del MVP

### Incluye

- Gestión de activos, cuentas y pasivos.
- Registro de aportes y retiros.
- Registro de compras, ventas, ingresos y gastos financieros.
- Histórico de valorización manual.
- Multi-moneda básica con moneda base configurable.
- Cálculo de patrimonio neto, valor cuota, P&L y rendimiento absoluto.
- Dashboard principal.
- Balance personal.
- Estado de resultados.
- Flujo de movimientos.
- Estado de cuenta PDF.
- Auditoría básica.
- Backup automático local + carpeta cloud sincronizada.

### No incluye en MVP

- Integración en tiempo real con brokers o bancos.
- Open banking.
- Sincronización multi-dispositivo transaccional.
- Scraping complejo.
- Reconciliación bancaria avanzada.
- Tax reporting sofisticado por jurisdicción.
- Multiusuario colaborativo en tiempo real.

## 5. Arquitectura objetivo

### Recomendación de largo plazo

- **Desktop shell:** Tauri.
- **Frontend:** React + TypeScript.
- **Persistencia:** SQLite.
- **Lógica crítica y filesystem:** Rust.
- **Gráficos:** Recharts o Apache ECharts.
- **Reportes:** HTML/CSS renderizado a PDF.
- **Backups:** snapshots cifrados + metadatos + hashes.

### Estrategia de transición desde la base actual

La app actual ya ofrece una base útil en Streamlit para:

- perfil patrimonial;
- cuentas y pasivos manuales;
- tasas FX manuales;
- backups portables.

La siguiente evolución recomendada es una arquitectura modular por dominio para desacoplar UI y lógica financiera:

- `portfolio`
- `assets`
- `liabilities`
- `transactions`
- `valuations`
- `capital`
- `pnl`
- `reporting`
- `audit`
- `backups`

## 6. Diseño de datos v1 recomendado

### Entidades principales

- `users`
- `profiles`
- `portfolios`
- `accounts`
- `assets`
- `asset_positions`
- `asset_lots`
- `liabilities`
- `transactions`
- `transaction_lines`
- `valuations`
- `fx_rates`
- `capital_unit_ledger`
- `portfolio_daily_snapshots`
- `audit_log`
- `backup_log`
- `report_runs`

### Reglas estructurales clave

- Mantener una **moneda base única** por perfil/portafolio.
- Guardar siempre:
  - monto original;
  - moneda original;
  - FX aplicado;
  - monto convertido a moneda base.
- Separar:
  - fecha de transacción;
  - fecha de liquidación;
  - fecha de valorización.
- Registrar valuaciones con:
  - fuente;
  - criterio;
  - fecha;
  - observación;
  - confianza.

## 7. Fórmulas clave

### Patrimonio neto

`Patrimonio Neto = Σ Activos en moneda base - Σ Pasivos en moneda base`

### Valor cuota

`Valor Cuota_t = Patrimonio Neto_t / Cuotas en Circulación_t`

### Cuotas emitidas en un aporte

- Si ya existe valor cuota:
  - `Cuotas Emitidas = Monto Aporte Base / Valor Cuota Vigente`
- Si es el primer aporte:
  - definir `valor_cuota_inicial` por convención;
  - `Cuotas Iniciales = Monto Inicial / Valor Cuota Inicial`

### Cuotas rescatadas en un retiro

`Cuotas Rescatadas = Monto Retiro Base / Valor Cuota Vigente`

### P&L del periodo

`P&L = Resultado Realizado + Resultado No Realizado + Ingresos - Gastos`

### Rendimiento absoluto del portafolio

`Rendimiento Absoluto = Patrimonio Neto Final - Patrimonio Neto Inicial - Aportes Netos del Periodo`

## 8. Módulos funcionales

1. Configuración patrimonial.
2. Activos.
3. Cuentas.
4. Pasivos.
5. Transacciones.
6. Valorización.
7. Motor financiero.
8. Reportes.
9. Dashboard.
10. Auditoría.
11. Backup y restore.

## 9. Flujos críticos del dominio

### Aporte de capital

- Validar moneda y FX.
- Leer valor cuota vigente.
- Calcular cuotas emitidas.
- Registrar transacción de capital + entrada de efectivo + ledger de cuotas.
- No afectar P&L.

### Retiro de capital

- Calcular cuotas rescatadas.
- Registrar salida de efectivo + rescate en ledger.
- No afectar P&L.

### Compra de activo

- Sale efectivo.
- Entra posición del activo.
- Se crean lotes.
- Solo gastos/comisiones definidos como tales afectan resultado.

### Venta de activo

- Seleccionar lotes FIFO.
- Reconocer caja recibida.
- Calcular P&L realizado.
- Registrar comisiones e impuestos.

### Revalorización

- Registrar valuación histórica.
- Recalcular NAV.
- Actualizar resultado no realizado.
- No cambiar cuotas.

### Pago de deuda

- Separar amortización de capital vs interés.
- Solo el interés debe impactar P&L.

## 10. Dashboard y KPIs

### KPIs prioritarios

- Patrimonio neto actual.
- Variación mensual.
- Variación YTD.
- Valor cuota actual.
- Retorno del portafolio (%).
- Aportes netos acumulados.
- Resultado acumulado.
- Pasivos totales.
- Cash disponible.

### Visualizaciones prioritarias

- evolución patrimonial;
- composición por categoría;
- composición por moneda;
- top ganadores/perdedores;
- resultado realizado vs no realizado;
- pasivos y leverage;
- liquidez;
- concentración por activo.

## 11. Reportes del MVP

1. **Estado de cuenta patrimonial** con resumen ejecutivo y evolución.
2. **Estado de resultados (P&L)** con ingresos, resultados y gastos.
3. **Balance personal** con activos, pasivos y patrimonio neto.
4. **Reporte por activo** con posición, costo, valorización y lotes.

Todos los reportes deberían generarse desde plantillas HTML/CSS convertidas a PDF.

## 12. Seguridad y backup

### Requisitos mínimos

- backups automáticos diarios;
- backup al cierre;
- backup antes de migraciones;
- snapshots versionados;
- hash SHA-256;
- restore guiado;
- cifrado de backups;
- secretos protegidos con Keychain cuando la app migre a entorno macOS nativo.

### Ubicaciones sugeridas en macOS

- DB principal: `~/Library/Application Support/TuApp/`
- backup local: `~/Documents/TuApp/Backups/`
- backup iCloud Drive: `~/Library/Mobile Documents/com~apple~CloudDocs/TuAppBackups/`
- backup Google Drive: carpeta local sincronizada elegida por el usuario.

## 13. Roadmap sugerido

### Fase 0 - Descubrimiento y diseño

- cerrar decisiones fundacionales;
- definir UX flows;
- cerrar esquema DB v1;
- diseñar KPIs y reportes.

### Fase 1 - Core patrimonial

- portfolios;
- cuentas;
- activos;
- pasivos;
- transacciones básicas;
- ledger de cuotas;
- snapshots diarios.

### Fase 2 - Motor financiero y dashboard

- NAV;
- valor cuota;
- P&L;
- resultados realizados/no realizados;
- dashboard.

### Fase 3 - Reportes y exportación

- balance;
- estado de resultados;
- flujo de movimientos;
- PDF;
- CSV/Excel.

### Fase 4 - Seguridad, auditoría y backup

- cifrado;
- keychain;
- audit log;
- backup automático;
- restore.

### Fase 5 - Hardenización

- pruebas de dominio;
- pruebas de migración;
- performance local;
- empaquetado macOS;
- documentación operativa.

## 14. Decisiones fundacionales a cerrar antes de construir más

1. Moneda base del patrimonio.
2. Convención inicial de valor cuota.
3. Método de costeo de lotes: FIFO.
4. Frecuencia de snapshots: diaria.
5. Estrategia de valorización por tipo de activo.
6. Ubicación y política de backups.

## 15. Riesgos principales y mitigación

- **Mezclar capital con rendimiento:** resolver con ledger de capital separado.
- **Ediciones manuales inconsistentes:** resolver con estados `DRAFT/POSTED/VOID` + auditoría.
- **Mala valuación de activos ilíquidos:** registrar método, fecha, fuente y confianza.
- **Errores multi-moneda:** usar tabla FX histórica y conversión trazable.
- **Corrupción de la base local:** backups versionados y restore probado.
- **Complejidad excesiva del MVP:** mantener enfoque manual-first.

## 16. Próximo entregable recomendado para este repositorio

Dado el estado actual del proyecto, el siguiente paso de mayor impacto es implementar una **segunda iteración del módulo Patrimonio** con:

1. catálogo separado de activos y pasivos;
2. transacciones patrimoniales tipificadas;
3. ledger de capital/cuotas;
4. snapshots diarios;
5. dashboard patrimonial inicial;
6. auditoría básica por cambios manuales.

Ese alcance mantiene el proyecto útil hoy, pero alinea la base con la arquitectura objetivo de largo plazo.
