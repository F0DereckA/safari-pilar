# AI_CONTEXT

## 1. PROYECTO
- **nombre:** Venta_safari
- **tipo:** Web (Django)
- **stack actual:** Python 3.14.6, Django 6.1.3, Bootstrap 5.3, Bootstrap Icons 1.11, JavaScript (Vanilla), CSS3 modular, SQLite (entorno activo local) / PostgreSQL (soporte formal configurado en `.env` para despliegue).

---

## 2. ESTADO VIGENTE ÚNICO
- RF01–RF18: **COMPLETADOS AL 100%**.
- Suite oficial: **131 pruebas consolidadas** organizadas en `ventas/test_suites/` (incluyendo `admin_operacion`, `concurrencia_turno`, `impresion_turno`, `operacion_turno`, `pos_vivo`, `salon_movil`, `servicio_turno`, `regresiones_produccion`) y reexportadas por `ventas/tests.py` (**131/131 aprobadas** en la verificación vigente con `py -3.14 manage.py test ventas`).
- `py -3.14 manage.py check`: **0 incidencias**.
- Migraciones `ventas`: **36 aplicadas** (base histórica `0001_initial` a `0034_mesa_comensales_actuales_mesa_mesero_asignado`, `0035_desasignacion_local` y `0036_alter_jornada_fecha_and_more`; `makemigrations --check --dry-run` sin cambios pendientes).
- Motor activo actual: **SQLite**.
- Modelos Django explícitos en `ventas/models.py`: **28** (incluyendo `RegistroConsentimiento`, `LecturaPedidoListo` y `ConfiguracionBeneficioTrabajador`).
- Tablas físicas propias de `ventas`: **30** (28 directas de modelos + 2 tablas intermedias ManyToMany automáticas: `Producto.puntos_venta` y `Menu.productos`).
- Tablas Django del framework: **10** (`auth_*`, `django_*`).
- Total de tablas físicas en SQLite: **40**.
- Roles oficiales (**5**):
  - `ADMINISTRADOR`
  - `CAJERO`
  - `MESERO`
  - `COCINERO`
  - `BARRA`
- Mocks evaluables: **0%**.
- `.env`: protegido y fuera de Git.
- `db.sqlite3`: fuera del índice Git y preservado localmente.
- Benchmark histórico registrado:
  - 20 usuarios concurrentes;
  - 100 peticiones;
  - 100% éxito;
  - 166.59 RPS;
  - 70.84 ms promedio;
  - P95 524.29 ms.
- Bloqueantes funcionales conocidos: **NINGUNO**.
- Desarrollo funcional: **Mantenimiento y estabilización según requerimiento del usuario**.
- Recordatorios académicos: conservados en sección 8 como referencia documental.

---

## 3. ALCANCE OFICIAL
- **RF01–RF18:** Incluidos y cerrados al 100% con persistencia real y pruebas automatizadas.
- **RF19–RF24:** Excluidos del alcance oficial.
- **Módulos complementarios activos en el código:**
  - `ConvenioHuesped` y `ConsumoHuesped` (cabañas, pases QR y convenios de huéspedes): **ACTIVOS** en `ventas/models.py`, `ventas/views.py`, `ventas/urls.py` (`/administrador/convenios/`, `/api/convenios/verificar/`, `/api/convenios/aplicar/`), `ventas/admin.py` y `ventas/test_suites/`.
  - `OfertaTemporada` (promociones y campañas por temporada/medio de pago): **ACTIVO** en `ventas/models.py`, `ventas/views.py`, `ventas/urls.py` (`/administrador/ofertas-temporada/`), `ventas/admin.py` y `ventas/test_suites/`.
  - `RegistroConsentimiento` (cumplimiento de privacidad, consentimientos y derechos ARCO): **ACTIVO** en `ventas/models.py`, `ventas/privacy_views.py`, `ventas/security.py`, `ventas/urls.py` y `ventas/test_suites/`.
  - `LecturaPedidoListo` (acuse de lectura de avisos KDS por usuario y estación): **ACTIVO** en `ventas/models.py`, `ventas/views.py`, migración `0030_lectura_pedido_listo` y `ventas/test_suites/`.

---

## 4. RESUMEN RF01–RF18

| Requerimiento | Nombre Oficial | Estado | Evidencia Técnica Principal | Cierre Suite |
| :--- | :--- | :---: | :--- | :---: |
| **RF01** | Gestión de Usuarios y Roles | **CERRADO** | Login por perfil, aislamiento RBAC de los 5 roles (`ADMINISTRADOR`, `CAJERO`, `MESERO`, `COCINERO`, `BARRA`), expiración/cambio obligatorio de clave y bloqueo por fuerza bruta | OK |
| **RF02** | Apertura y Cierre de Jornada | **CERRADO** | Jornada operativa con validación de fecha local de hoy y bloqueo de días anteriores | OK |
| **RF03** | Apertura y Arqueo de Caja | **CERRADO** | Caja individual por cajero, fondo inicial opcional ($0) y arqueo en efectivo por denominación | OK |
| **RF04** | Gestión de Mesas por Local | **CERRADO** | CRUD de mesas por Punto de Venta con estados Libre, Ocupada e Inactiva | OK |
| **RF05** | Reasignación de Mesas | **CERRADO** | Traslado transaccional de venta entre mesas sin duplicación de comandas ni tickets | OK |
| **RF06** | Registro de Ventas y Cobro POS | **CERRADO** | Registro de ventas, cálculo de IVA y regla de redondeo oficial Ley N° 20.956 | OK |
| **RF07** | Precios Especiales y Convenios | **CERRADO** | Aplicación de convenios, promociones (`OfertaTemporada`) y beneficios autorizados (`ConvenioHuesped`) con trazabilidad en auditoría | OK |
| **RF08** | Generación de Tickets con Código Único| **CERRADO** | Tickets térmicos digitales con código único, QR, desglose CLP y control de reimpresiones | OK |
| **RF09** | Gestión de Impresión Descentralizada | **CERRADO** | Enrutamiento automático a puntos de impresión (KDS Cocina y KDS Barra) con log de emisión | OK |
| **RF10** | Consumo Interno / Fiado del Personal| **CERRADO** | Registro de consumos a colaboradores con saldo acumulado, historial y liquidación por planilla | OK |
| **RF11** | Asignación de Mesa o Venta Rápida | **CERRADO** | Modalidad `MESA` o `VENTA_RAPIDA`, con alias operativos de mostrador/retiro cuando corresponda | OK |
| **RF12** | Comentarios Asociados a Productos | **CERRADO** | Notas libres de preparación reflejadas en comandas y tickets de cocina/barra | OK |
| **RF13** | Registro de Entrega de Productos | **CERRADO** | Registro trazable de entrega de pedidos/productos, usuario responsable, ticket asociado y hora exacta | OK |
| **RF14** | Gestión de Puntos de Venta (Locales)| **CERRADO** | CRUD de locales gastronómicos, métricas individuales por punto de venta y alertas de traslado | OK |
| **RF15** | Posicionamiento de Menús por Local | **CERRADO** | Productos y menús diferenciados por Punto de Venta, con disponibilidad gobernada por BD | OK |
| **RF16** | Control de Tiempos de Atención | **CERRADO** | Medición de tiempos de espera, cola y preparación culinaria en KDS | OK |
| **RF17** | Gestión de Ocupación de Mesas | **CERRADO** | Monitoreo en vivo de ocupación de mesas, cronómetro comensal y tasa de rotación | OK |
| **RF18** | Reportes y Estadísticas Reales | **CERRADO** | Dashboard con 0% mocks, filtros por fecha/local, Top 10 y exportación Word/Excel | OK |

---

## 5. MODELO DE DATOS VIGENTE
El modelo de persistencia cuenta exactamente con **28 modelos Django explícitos** en `ventas/models.py`, los cuales se materializan en **30 tablas físicas propias** en SQLite (28 tablas directas de modelos más 2 tablas intermedias generadas automáticamente para relaciones ManyToMany), más 10 tablas del framework Django (**40 tablas físicas totales en SQLite**):

| # | Modelo Django | Tabla Física en BD | PK | Claves Foráneas (FK) | Restricciones / Relaciones |
| :---: | :--- | :--- | :---: | :--- | :--- |
| 1 | `PerfilEmpleado` | `ventas_perfilempleado` | `id` | `punto_venta_actual -> PuntoVenta` | `OneToOne -> User`, 5 roles (`ADMINISTRADOR`, `CAJERO`, `MESERO`, `COCINERO`, `BARRA`) |
| 2 | `Jornada` | `ventas_jornada` | `id` | `usuario_apertura, usuario_cierre -> User` | `UniqueConstraint(fecha, condition=ABIERTA)` |
| 3 | `PuntoVenta` | `ventas_puntoventa` | `id` | Ninguna | `nombre` único |
| 4 | `Caja` | `ventas_caja` | `id` | `punto_venta, jornada, cajero` | `UniqueConstraint(jornada, cajero)` |
| 5 | `Categoria` | `ventas_categoria` | `id` | Ninguna | Destino por defecto Cocina/Barra |
| 6 | `Producto` | `ventas_producto` | `id` | `categoria -> Categoria` | M2M `puntos_venta` (tabla intermedia: `ventas_producto_puntos_venta`) |
| 7 | `Menu` | `ventas_menu` | `id` | `punto_venta -> PuntoVenta` | M2M `productos` (tabla intermedia: `ventas_menu_productos`) |
| 8 | `PrecioEspecial` | `ventas_precioespecial` | `id` | `producto -> Producto` | Convenios y condiciones de descuento |
| 9 | `Mesa` | `ventas_mesa` | `id` | `punto_venta -> PuntoVenta`, `mesero_asignado -> User` | `unique_together(identificador, punto_venta)`, `comensales_actuales` |
| 10 | `Venta` | `ventas_venta` | `id` | `caja, cajero, punto_venta, mesa` | Modalidad (`MESA`, `VENTA_RAPIDA`), estado, redondeo Ley 20.956 |
| 11 | `ReasignacionMesa` | `ventas_reasignacionmesa` | `id` | `venta, mesa_origen, mesa_destino, mesero` | RF05 Trazabilidad traslado de mesa |
| 12 | `DetalleVenta` | `ventas_detalleventa` | `id` | `venta, producto, autorizado_por` | Subtotal, precio aplicado, convenio |
| 13 | `RegistroPrecioEspecial`| `ventas_registroprecioespecial`| `id` | `venta, detalle_venta, producto, usuario, convenio_origen` | RF07 Auditoría de convenios |
| 14 | `Pedido` | `ventas_pedido` | `id` | `venta -> Venta` | RF16 Timestamps inicio y preparación |
| 15 | `DetallePedido` | `ventas_detallepedido` | `id` | `pedido, producto` | RF12 Notas libres de preparación |
| 16 | `Ticket` | `ventas_ticket` | `id` | `pedido, venta, ultima_reimpresion_por, punto_venta, punto_impresion` | RF08/RF09 Código único y reimpresión |
| 17 | `PuntoImpresion` | `ventas_puntoimpresion` | `id` | `punto_venta -> PuntoVenta` | `unique_together(punto_venta, tipo_destino)` |
| 18 | `RegistroImpresion` | `ventas_registroimpresion` | `id` | `ticket, punto_impresion, usuario` | RF09 Log de impresiones físicas/KDS |
| 19 | `Entrega` | `ventas_entrega` | `id` | `pedido, ticket, usuario_entrega` | RF13/RF16 Trazabilidad de despacho |
| 20 | `ConsumoInterno` | `ventas_consumointerno` | `id` | `empleado, punto_venta, registrado_por, caja, descontado_por` | RF10 Fiado / consumo personal |
| 21 | `DetalleConsumoInterno`| `ventas_detalleconsumointerno`| `id` | `consumo, producto` | RF10 Ítems fiados |
| 22 | `AlertaTraslado` | `ventas_alertatraslado` | `id` | `empleado, punto_venta_origen, punto_venta_destino (nullable), autorizado_por` | RF14 Trazabilidad de colaboradores y relevos de mesa |
| 23 | `ConvenioHuesped` | `ventas_conveniohuesped` | `id` | Ninguna | Módulo activo: cabañas, pases QR y beneficios |
| 24 | `ConsumoHuesped` | `ventas_consumohuesped` | `id` | `convenio, ticket, venta, registrado_por` | Módulo activo: canje y trazabilidad de huéspedes |
| 25 | `OfertaTemporada` | `ventas_ofertatemporada` | `id` | `categoria_aplicable -> Categoria` | Módulo activo: campañas promocionales y temporadas |
| 26 | `RegistroConsentimiento`| `ventas_registroconsentimiento`| `id` | `usuario -> User` | Módulo activo: consentimiento ARCO/Cookies y firma HMAC-SHA256 |
| 27 | `LecturaPedidoListo` | `ventas_lecturapedidolisto` | `id` | `usuario -> User`, `pedido -> Pedido` | Módulo activo: `UniqueConstraint(usuario, pedido, estacion)` acuses KDS |
| 28 | `ConfiguracionBeneficioTrabajador` | `ventas_configuracionbeneficiotrabajador` | `id` | `actualizado_por -> User` | Tarifa global vigente (%) y tope diario de Descuento Trabajador en POS |

> [!NOTE]
> **Tablas intermedias ManyToMany (M2M) automáticas en SQLite:**
> 1. `ventas_producto_puntos_venta`: Vincula `Producto` (`puntos_venta`) con `PuntoVenta`.
> 2. `ventas_menu_productos`: Vincula `Menu` (`productos`) con `Producto`.  
> Por tanto, existen **28 modelos explícitos** y **30 tablas físicas propias de `ventas`**. Sumando las **10 tablas del framework Django** (`auth_*`, `django_*`), SQLite registra **40 tablas físicas**.

---

## 6. ARCHIVOS IMPORTANTES
1. `AI_CONTEXT.md`: Contexto operativo vigente, conciso y fuente única de verdad para el desarrollo y revisión.
2. `AI_CONTEXT_ARCHIVE.md`: Repositorio formal de trazabilidad histórica, auditorías previas y planes de desarrollo anteriores.
3. `ventas/models.py`: Modelo de persistencia y dominio (28 modelos explícitos, relaciones, integridad e índices).
4. `ventas/views.py`: Vistas operativas, autenticación, control de jornada/caja, KDS, convenios, ofertas y seguridad por roles con RBAC.
5. `ventas/privacy_views.py` y `ventas/security.py`: Portal ARCO, política de privacidad, términos, consentimientos y cifrado/hashing PII.
6. `ventas/utils.py`: Servicios de negocio centralizados (cálculos monetarios, tickets térmicos, puntos de impresión, tiempos y reportes ORM reales).
7. `ventas/tests.py` y `ventas/test_suites/`: Suite modular oficial (**131 pruebas automatizadas** consolidadas con `subTest()` y contraste positivo/negativo) + verificadores JS en `scripts/verificar_polling_produccion.cjs`, `scripts/verificar_pos_vivo.cjs` y `scripts/verificar_servicio_turno.cjs`.
8. `Venta_safari/settings.py`: Configuración Django (`America/Santiago`, cookies seguras, carga dinámica de BD y `SECRET_KEY` protegida).
9. `Venta_safari/urls.py` y `ventas/urls.py`: Enrutamiento y control de acceso del sistema por rol.
10. `ventas/management/commands/poblar_safari.py`: Comando administrativo idempotente de población inicial de datos.
11. `static/js/global/anti_doble_envio.js`: Prevención de doble clic en botones de envío en formularios POST tradicionales.
12. `static/js/global/safari_alerts.js`: Alertas y modales SweetAlert2 nativos estilizados con Bootstrap 5.
13. `scripts/verificar_rf18.py`: Script de regresión funcional automatizada de los roles operativos.
14. `AGENTS.md`: Reglas obligatorias de orden modular y arquitectura por zonas cargadas automáticamente en toda interacción futura.
15. `.agents/rules/orden_arquitectura_safari.md`: Regla persistente de workspace que refuerza la separación de estáticos, plantillas e higiene de la raíz.

---

## 7. VERIFICACIONES VIGENTES
- **Suite consolidada (`131` pruebas):** 131/131 pruebas aprobadas en verde (`py -3.14 manage.py test ventas` sin fallos ni errores), organizadas en `ventas/test_suites/` y reexportadas por `ventas/tests.py`, más scripts JS `verificar_polling_produccion.cjs`, `verificar_pos_vivo.cjs` y `verificar_servicio_turno.cjs`.
- **Check Django:** `py -3.14 manage.py check` con 0 incidencias.
- **Migraciones:** 36 migraciones de la app `ventas` (`0001` a `0036`) aplicadas al 100% en base de datos (`makemigrations --check --dry-run` sin cambios).
- **5 Roles Operativos:** Verificados y protegidos con RBAC (`ADMINISTRADOR`, `CAJERO`, `MESERO`, `COCINERO`, `BARRA`).
- **Seguridad y repositorio:** `.env` protegido y fuera de Git; contraseñas con hashing PBKDF2/SHA-256; `db.sqlite3` fuera del índice de Git (untracked) y preservado localmente.
- **Mocks evaluables 0%:** KPIs, rankings y reportes gobernados exclusivamente por ORM real agrupado.
- **Modelos y tablas verificados:** 28 modelos Django explícitos en `ventas`, 30 tablas físicas propias de `ventas` (28 directas + 2 M2M automáticas) y 40 tablas totales en SQLite.

---

## 8. RECORDATORIOS ACADÉMICOS — NO PRIORIDAD ACTUAL
Conservados exclusivamente como referencia para la futura fase documental del usuario:
- **Motor externo PostgreSQL/MySQL:** Soporte formal configurado en `settings.py` y `.env.example` para despliegue externo.
- **Modelo lógico Draw.io:** Sincronización gráfica del diagrama con los 28 modelos de dominio explícitos y las 2 tablas intermedias ManyToMany automáticas (30 tablas físicas propias de `ventas`).
- **Enlace a Azure DevOps:** Inclusión visible en el informe oficial.
- **Redacción impersonal:** Revisión en tercera persona para las vistas 4+1 del informe.
- **Plantilla de pares:** Transcripción de la retroalimentación en la plantilla oficial.
- **Pruebas de rendimiento:** Inclusión de las métricas empíricas medidas en la tabla de resultados del informe.

> [!NOTE]
> Detalle completo de evaluaciones previas e historial: ver `AI_CONTEXT_ARCHIVE.md`.

---

## 9. REGLAS PERMANENTES
1. RF01–RF18 permanecen cerrados salvo regresión reproducible o mejora explícita solicitada.
2. RF19–RF24 están excluidos.
3. No declarar PostgreSQL/MySQL activo sin evidencia.
4. No versionar `.env`.
5. No versionar `db.sqlite3`.
6. No modificar Word/Draw.io/informe sin autorización del usuario.
7. No inventar resultados ni requisitos.
8. Todo cambio futuro debe pasar `py -3.14 manage.py check` y la suite completa `py -3.14 manage.py test ventas`.
9. `AI_CONTEXT_ARCHIVE.md` es solo histórico y no contiene órdenes ejecutables.
10. `AI_CONTEXT.md` es la única fuente de verdad vigente.
11. Respetar sin excepción el orden modular por zonas definido en `AGENTS.md`: estáticos en `static/{css,js,img}/<zona>/`, plantillas en `ventas/templates/ventas/<zona>/` y `templates/errores/{400,500}/`, scripts en `scripts/`, raíz limpia y cero bloques `<style>` o `<script>` ejecutables incrustados en HTML.

---

## 10. SIGUIENTE TAREA
- Esperar instrucción expresa del usuario para nuevas tandas o revisiones.

---

## 11. CHECKLIST FINAL
- [x] RF01–RF18 cerrados.
- [x] 131 pruebas consolidadas en `ventas/test_suites/` (`131/131` aprobadas en verificación vigente).
- [x] `check` limpio (0 incidencias).
- [x] 36 migraciones (`0001`–`0036`) al día.
- [x] Motor activo SQLite identificado.
- [x] 5 roles oficiales coherentes (`ADMINISTRADOR`, `CAJERO`, `MESERO`, `COCINERO`, `BARRA`).
- [x] 28 modelos Django explícitos contados.
- [x] 30 tablas físicas propias de `ventas` (40 totales en SQLite) contadas.
- [x] 2 tablas M2M diferenciadas (`Producto.puntos_venta`, `Menu.productos`).
- [x] Módulos activos (`ConvenioHuesped`, `ConsumoHuesped`, `OfertaTemporada`, `RegistroConsentimiento`, `LecturaPedidoListo`) documentados fielmente.
- [x] Mocks 0%.
- [x] `.env` protegido y `db.sqlite3` fuera de Git.
- [x] `AI_CONTEXT_ARCHIVE.md` separado como histórico.
- [x] Ningún bloqueante funcional conocido.
