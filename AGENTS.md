# Reglas Obligatorias de Orden y Arquitectura Modular — Venta Safari

Estas instrucciones son **obligatorias y permanentes** para todas las futuras interacciones sobre este proyecto. Ningún cambio debe romper este orden estructural.

## 1. Mapa Oficial de Carpetas del Proyecto

- `Venta_safari/`: Configuración núcleo de Django (`settings.py`, `urls.py`, `wsgi.py`, `asgi.py`).
- `ventas/`: Lógica backend de la aplicación (`models.py`, `views.py`, `urls.py`, `utils.py`, `middleware.py`, `validators.py`, `exportador_reportes.py`, `tests.py`, `migrations/`, `management/commands/`, `templatetags/`).
- `ventas/templates/ventas/<zona>/`: Plantillas HTML operativas clasificadas **estrictamente por zona** (prohibido dejar `.html` sueltos en la raíz de `ventas/templates/ventas/`):
  - `acceso/`: Login, cambio de clave expirada y acceso QR (`index.html`, `cambiar_clave_expirada.html`, `qr_acceso.html`).
  - `administrador/`: Panel general y submódulos administrativos (`administrador*.html`).
  - `cajero/`: Monitor de caja y punto de venta POS (`vendedor.html`, `vendedor_crear_ticket.html`).
  - `mesero/`: Mapa de mesas y comandas de salón (`mesero.html`).
  - `kds/`: Pantallas táctiles de producción (`cocina.html`, `barra.html`).
  - `impresion/`: Tickets térmicos digitales y reportes imprimibles (`ticket_impresion_digital.html`, `reporte_ventas_impresion.html`).
- `templates/errores/<familia>/`: Plantillas corporativas de errores HTTP divididas por código (prohibido dejar `.html` sueltos en `templates/`):
  - `400/`: `400.html`, `401.html`, `403.html`, `404.html`.
  - `500/`: `500.html`, `502.html`, `503.html`, `504.html`.
- `static/`: Todos los recursos estáticos separados por tipo (`css/`, `js/`, `img/`) y subdivididos simétricamente en las mismas zonas:
  - `static/css/<zona>/` (`global`, `acceso`, `administrador`, `cajero`, `mesero`, `kds`, `impresion`, `errores/400`, `errores/500`).
  - `static/js/<zona>/` (`global`, `acceso`, `administrador`, `cajero`, `mesero`, `kds`, `impresion`, `errores/400`, `errores/500`).
  - `static/img/<zona>/` (`global`, `acceso`, `administrador`, `cajero`, `mesero`, `kds`, `impresion`, `errores/400`, `errores/500`).
- `scripts/`: Scripts auxiliares de diagnóstico o verificación reproducible (ej. `scripts/verificar_rf18.py`).
- `backups/`: Respaldos comprimidos de base de datos generados por `backup_safari` (excluido de Git).
- `cosas para entregas futuras/`: Archivo separado para documentos Word/Excel o entregables fuera del núcleo activo (excluido de Git).

## 2. Reglas Estrictas para Nuevos Archivos y Modificaciones

1. **Cero CSS o JS incrustado en HTML:**
   - Está **prohibido** agregar bloques `<style>...</style>` o bloques `<script>...</script>` ejecutables dentro de archivos `.html`.
   - Todo estilo nuevo debe ubicarse en `static/css/<zona>/<modulo>.css` y enlazarse con `{% static %}`.
   - Toda lógica JavaScript nueva debe ubicarse en `static/js/<zona>/<modulo>.js` y enlazarse con `{% static %}`. Para pasar datos desde Django a JS, usar únicamente bloques declarativos `<script id="..." type="application/json">` o atributos `data-*`.
   - Toda imagen nueva debe guardarse en `static/img/<zona>/` y referenciarse con `{% static %}`.
2. **Raíz del proyecto limpia:**
   - Está **prohibido** crear archivos sueltos en la raíz del proyecto (ni `.html`, ni `.docx`, ni `.xlsx`, ni `.png`, ni scripts temporales).
   - Scripts de prueba puntuales van en el directorio de artefactos del agente o en `scripts/` si son permanentes. Documentos no esenciales van en `cosas para entregas futuras/`.
3. **Seguridad de contraseñas y datos sensibles:**
   - Cumplir sin excepción el hashing obligatorio de contraseñas y ocultamiento visual (`type="password"`), sin almacenar, comparar ni mostrar claves en texto plano en código, plantillas ni respuestas.
   - Nunca versionar `.env` ni `db.sqlite3`.
4. **Verificación obligatoria antes de finalizar cualquier tarea:**
   - Ejecutar `py manage.py check` (0 incidencias) y `py manage.py test ventas` (100% de la suite aprobada, incluyendo la prueba automática `test_migracion_estaticos_css_js_img_por_zonas`).

<!-- gitnexus:start -->
# GitNexus — Code Intelligence

This project is indexed by GitNexus as **safari-pilar** (2955 symbols, 7857 relationships, 252 execution flows).

> Index stale? Run `node .gitnexus/run.cjs analyze --index-only` from the project root — it auto-selects an available runner. No `.gitnexus/run.cjs` yet? Bootstrap with `npx`, `bunx`, or `pnpm dlx` — e.g. `bunx gitnexus@latest analyze` (npm 11 npx crash; #1939).

## Always Do

- **MUST run impact before editing.** Use `impact({target: "symbolName", direction: "upstream"})` or `node .gitnexus/run.cjs impact "symbolName" --direction upstream --repo .`; report callers, processes, and risk. Never substitute grep for graph analysis.
- **MUST analyze graph changes before committing.** Use `detect_changes({scope: "all"})` (MCP) or `node .gitnexus/run.cjs detect-changes --scope all --repo .` (CLI fallback). `partial: true` or `truncated: true` is not a clean check — a zero means unseen, not unaffected; re-run it. For regression review: `detect_changes({scope: "compare", base_ref: "main"})` or `node .gitnexus/run.cjs detect-changes --scope compare --base-ref "main" --repo .`.
- MUST warn on HIGH/CRITICAL `risk` pre-edit; never use `riskSharedAxes` to waive a HIGH/CRITICAL `risk` warning. Compare File/symbol: MCP File omits axes; Graph-RAG expands File.
- **MUST treat `risk: UNKNOWN` as unresolved, not as low.** An empty caller set is not evidence the symbol is unused — it can also mean the callers are not resolvable by the index (plain-object property access, dynamic dispatch, cross-language calls). `impact` pairs `UNKNOWN` with a `riskNote` saying so. Confirm with a text search before treating the symbol as safe to change or delete; do not proceed on the strength of a zero.
- **MUST use `query({search_query: "concept"})` for concepts/flows, `context({name: "symbolName"})` for a named symbol, or `impact` for blast radius, on read-only callers, dependencies, imports, or execution flow.** Graph first; text search only for empty/`UNKNOWN`/literals.
- For security review, `explain({target: "fileOrSymbol"})` lists taint findings (source→sink flows; needs `analyze --pdg`).

## Never Do

- NEVER edit a function, class, or method before MCP/CLI impact analysis.
- NEVER ignore HIGH or CRITICAL risk warnings from impact analysis, and never read `UNKNOWN` as an all-clear — it means the walk could not answer, which is the one verdict that requires confirming by other means.
- NEVER rename symbols with find-and-replace — use `rename` which understands the call graph.
- NEVER commit before MCP/CLI graph change analysis.

## Resources

| Resource | Use for |
| --- | --- |
| `gitnexus://repo/safari-pilar/context` | Codebase overview, check index freshness |
| `gitnexus://repo/safari-pilar/clusters` | All functional areas |
| `gitnexus://repo/safari-pilar/processes` | All execution flows |
| `gitnexus://repo/safari-pilar/process/{name}` | Step-by-step execution trace |

## CLI

| Task | Read this skill file |
| --- | --- |
| Understand architecture / "How does X work?" | `.claude/skills/gitnexus-exploring/SKILL.md` |
| Blast radius / "What breaks if I change X?" | `.claude/skills/gitnexus-impact-analysis/SKILL.md` |
| Trace bugs / "Why is X failing?" | `.claude/skills/gitnexus-debugging/SKILL.md` |
| Rename / extract / split / refactor | `.claude/skills/gitnexus-refactoring/SKILL.md` |
| Tools, resources, schema reference | `.claude/skills/gitnexus-guide/SKILL.md` |
| Index, status, clean, wiki CLI commands | `.claude/skills/gitnexus-cli/SKILL.md` |

<!-- gitnexus:end -->
