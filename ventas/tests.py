"""
Punto de entrada oficial de la suite de pruebas de Venta Safari.

La suite monolítica heredada fue refactorizada modularmente en `ventas/test_suites/`
utilizando fixtures compartidos en `setUpTestData`, pruebas parametrizadas con `subTest()`,
hasher rápido exclusivo para entorno de tests (`FastTestPBKDF2PasswordHasher`),
y matriz de Contraste Positivo vs Negativo (`ContrasteAssertMixin`).

Los módulos internos de `ventas/test_suites/` no usan el prefijo `test_` para evitar
doble descubrimiento al ejecutar `py manage.py test ventas`.
"""

from ventas.test_suites.arquitectura_ui import (  # noqa: F401
    ArquitecturaEstaticosSimpleTests,
    ArquitecturaRenderCspYContrastTests,
)
from ventas.test_suites.autenticacion_seguridad_arco import (  # noqa: F401
    AutenticacionAccesoYSeguridadTests,
    PrivacidadConsentimientoYArcoTests,
)
from ventas.test_suites.catalogo_precios_promos_consumos import (  # noqa: F401
    CatalogoPosicionamientoYPromocionesTests,
    PreciosEspecialesConveniosPropinasYConsumosTests,
)
from ventas.test_suites.kds_impresion_reportes import (  # noqa: F401
    KdsCocinaBarraYComentariosTests,
    ReportesEstadisticasYGestionAdminTests,
    TicketsImpresionYTiemposAtencionTests,
)
from ventas.test_suites.pos_caja_mesas import (  # noqa: F401
    LocalesMesasReasignacionYOcupacionTests,
    OperacionJornadaCajaYAnulacionesTests,
)

from ventas.test_suites.operacion_turno import (
    AuditoriaPersonalTests,
    AperturaYAnulacionTests,
    DineroPosTests,
    SeguridadTurnoTests,
)

from ventas.test_suites.concurrencia_turno import ConcurrenciaTurnoTests
from ventas.test_suites.impresion_turno import ImpresionTurnoTests
from ventas.test_suites.servicio_turno import ServicioPorEstacionTests

from ventas.test_suites.admin_operacion import AdminOperacionTests
from ventas.test_suites.pos_vivo import PosVivoTests
from ventas.test_suites.salon_movil import SalonMovilTests

__all__ = [
    'AdminOperacionTests',
    'PosVivoTests',
    'SalonMovilTests',
    'AuditoriaPersonalTests',
    'ConcurrenciaTurnoTests',
    'ImpresionTurnoTests',
    'ServicioPorEstacionTests',
    'AperturaYAnulacionTests',
    'DineroPosTests',
    'SeguridadTurnoTests',
    'ArquitecturaEstaticosSimpleTests',
    'ArquitecturaRenderCspYContrastTests',
    'AutenticacionAccesoYSeguridadTests',
    'PrivacidadConsentimientoYArcoTests',
    'OperacionJornadaCajaYAnulacionesTests',
    'LocalesMesasReasignacionYOcupacionTests',
    'CatalogoPosicionamientoYPromocionesTests',
    'PreciosEspecialesConveniosPropinasYConsumosTests',
    'KdsCocinaBarraYComentariosTests',
    'TicketsImpresionYTiemposAtencionTests',
    'ReportesEstadisticasYGestionAdminTests',
]

from ventas.test_suites.regresiones_produccion import RegresionesProduccionTests  # noqa: F401
