import datetime
import hashlib
from itertools import islice
import json
import logging
import re
import secrets
import time
from functools import wraps

from django.shortcuts import render, redirect, get_object_or_404, Http404
from django.core.paginator import Paginator
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.http import FileResponse, JsonResponse, HttpResponse, HttpResponseNotAllowed
from django.utils.http import url_has_allowed_host_and_scheme
from django.contrib import messages
from django.db import IntegrityError, models, transaction
from django.db.models import Sum, Count, Max, Q, Prefetch

from django.utils import timezone
from django.views.decorators.cache import never_cache

from django.core.cache import cache

from django.core.exceptions import ValidationError

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.contrib.auth.models import User

from django.contrib.auth import authenticate, login, logout, update_session_auth_hash

from django.contrib.auth.password_validation import validate_password

from .validators import validar_complejidad_clave

from .security import (
    USUARIOS_DEMO_EVALUACION,
    VERSION_POLITICA_ACTUAL,
    VERSION_TERMINOS_ACTUAL,
    demo_mode_activo,
    enmascarar_rut,
    hash_alias_navegador,
    hash_dato_sensible,
    limpiar_texto_seguro,
    obtener_ip_segura,
    resolver_usuario_demo_eval,
    usuario_tiene_consentimiento_vigente,
    validar_acceso_rls_local,
    verificar_rate_limit_ip,
)


logger = logging.getLogger(__name__)

from .models import PuntoVenta, PerfilEmpleado, AlertaTraslado, Mesa, Jornada, Caja, Venta, DetalleVenta, Pedido, DetallePedido, Ticket, Categoria, Producto, Menu, Entrega, ConvenioHuesped, ConsumoHuesped, OfertaTemporada, ReasignacionMesa, PrecioEspecial, RegistroPrecioEspecial, ConsumoInterno, registrar_evento_consentimiento

from .models import LecturaPedidoListo, ConfiguracionBeneficioTrabajador

from .utils import (
    desglose_venta,

    validar_y_calcular_precio_linea, registrar_precio_especial_auditoria,

    validar_disponibilidad_producto, validar_modalidad_operativa,
    distribuir_consumo_por_linea, operar_mesa,
    _parsear_comensales_seguro, _validar_confirmacion_mesa_ajena,
    _parsear_decimal_finito, _parsear_monto_propina_seguro, _validar_jornada_y_caja_abierta_local,

    calcular_redondeo_ley_20956, emitir_tickets_comanda, emitir_comprobante_venta,

    despachar_impresiones_tickets, reimprimir_ticket, reintentar_despacho_impresion,
    actualizar_mesa_impresion,
    linea_moneda_fisica, cuenta_moneda_fisica,

    registrar_consumo_interno, liquidar_consumos_por_planilla,

    validar_transicion_estado_pedido, registrar_entrega_pedido,

    proteger_contingencia_operativa, cerrar_operaciones_de_jornada

)






def _despachar_y_responder(request, tickets, respuesta):
    """La operación ya se confirmó. Si falta papel, se reintenta solo el ticket."""
    resultados = despachar_impresiones_tickets(tickets, usuario_emisor=request.user)
    fallos = [r['ticket'].codigo for r in resultados if not r['exito']]
    if fallos:
        aviso = f"Falló la impresión de {', '.join(fallos)}. Reintenta solo la impresión, sin repetir la operación."
        if isinstance(respuesta, dict):
            respuesta['aviso_impresion'] = aviso
        else:
            messages.warning(request, aviso)
    return JsonResponse(respuesta) if isinstance(respuesta, dict) else respuesta


def _error_impresion(request, ticket, error, status):
    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
        return JsonResponse({'ok': False, 'error': error, 'mensaje': error, 'ticket_id': ticket.pk}, status=status)
    messages.error(request, error)
    return redirect('ver_imprimir_ticket_digital', ticket_id=ticket.pk)


def _parsear_id_positivo(raw_val):
    """Valida un entero ASCII positivo acotado para IDs de base de datos."""
    s = str(raw_val or '').strip()
    if not s or not s.isascii() or not s.isdigit() or len(s) > 18:
        return None
    val = int(s)
    return val if 0 < val < 2**63 else None


def _responder_operacion_mesa(request, accion, mesa_id, local, destino, caja=None, desde_caja=False):
    ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', '')
    try:
        datos, ticket = operar_mesa(accion, mesa_id, local, request.user, request.POST, caja, desde_caja)
    except ValidationError as exc:
        error = exc.messages[0]
        if ajax:
            return JsonResponse({'ok': False, 'error': error, 'mensaje': error}, status=400)
        messages.error(request, error)
        return redirect(destino)
    if ajax:
        respuesta = {'ok': True, **datos}
    else:
        messages.success(request, datos['mensaje'])
        respuesta = redirect(destino)
    return _despachar_y_responder(request, [ticket] if ticket else [], respuesta)


def _pedido_de_ocupacion_anterior():
    # Una mesa puede volver a ocuparse mientras cocina termina un pedido ya cobrado.
    return Q(venta__estado='PAGADA', creado_en__lt=models.F('venta__mesa__fecha_ocupacion'))


def _estaciones_listas(pedido):
    estaciones = pedido.get_estaciones_activas()
    listas = [e for e in ('COCINA', 'BARRA') if e in estaciones and getattr(pedido, 'estado_' + e.lower()) == 'LISTO']
    return listas or (['GENERAL'] if pedido.estado == 'LISTO' else [])


def _claves_avisos_leidos(usuario, pedidos):
    return {f"{pid}:{estacion}" for pid, estacion in LecturaPedidoListo.objects.filter(
        usuario=usuario, pedido_id__in=[p.id for p in pedidos]
    ).values_list('pedido_id', 'estacion')}


def _marcar_alertas_leidas(request, local_id=None):
    alertas = AlertaTraslado.objects.filter(leida=False)
    if local_id is not None:
        alertas = alertas.filter(Q(punto_venta_origen_id=local_id) | Q(punto_venta_destino_id=local_id))
    alerta_id = request.POST.get('alerta_id', '')
    if alerta_id != 'todas':
        if not alerta_id.isdigit():
            return JsonResponse({'ok': False, 'error': 'Identificador de alerta inválido.'}, status=400)
        seleccion = alertas.filter(pk=int(alerta_id))
    else:
        seleccion = alertas
    seleccion.update(leida=True)
    return JsonResponse({'ok': True, 'status': 'ok', 'pendientes': alertas.count()})


def _rango_dia(fecha=None):
    """Retorna el rango aware [inicio, fin) correspondiente al día calendario local."""
    fecha = fecha or timezone.localdate()
    tz_local = timezone.get_current_timezone()
    inicio = timezone.make_aware(datetime.datetime.combine(fecha, datetime.time.min), tz_local)
    return inicio, inicio + datetime.timedelta(days=1)


def _ticket_preferido(venta):
    tickets = list(venta.tickets_asociados.all())
    return next((t for t in tickets if t.tipo_destino in ('COMPROBANTE', 'CAJA')),
                tickets[0] if tickets else None)


def get_locales_data(local_id_filtro=None):

    """Retorna los datos operativos de los locales gastronómicos registrados en la BD de Parque Safari."""

    # Cargar puntos de venta reales registrados en la BD (cero métricas simuladas)
    locales_qs = PuntoVenta.objects.all().order_by('id')
    if local_id_filtro is not None:
        locales_qs = locales_qs.filter(pk=local_id_filtro)
    locales_bd = list(locales_qs)
    locales = {}

    hoy = timezone.localdate()
    inicio_hoy, fin_hoy = _rango_dia(hoy)
    ahora_dt = timezone.localtime()
    ahora_hora = ahora_dt.time()

    # Regla Operativa Oficial Parque Safari: Todos los locales abren a las 10:00 y cierran a las 18:00 (10:00 AM a 6:00 PM)
    hora_apertura = datetime.time(10, 0)
    hora_cierre = datetime.time(18, 0)
    en_horario = (hora_apertura <= ahora_hora < hora_cierre)

    # Batch load para evitar consultas N+1 por cada local en la vista administrativa
    ventas_qs = (
        Venta.objects.filter(fecha_hora__gte=inicio_hoy, fecha_hora__lt=fin_hoy)
        .exclude(estado__in=['ANULADA', 'CANCELADA'])
        .select_related('cajero', 'cajero__perfil', 'mesa', 'venta_origen')
        .prefetch_related(
            'tickets_asociados',
            *(Prefetch(ruta, queryset=DetalleVenta.objects.select_related('producto__categoria'))
              for ruta in ('detalles', 'venta_origen__detalles')),
        )
        .order_by('-fecha_hora')
    )
    cajas_qs = Caja.objects.filter(jornada__fecha=hoy).select_related('cajero').order_by('fecha_hora_apertura', 'id')
    perfiles_qs = PerfilEmpleado.objects.filter(punto_venta_actual__isnull=False, activo=True).select_related('usuario')
    if local_id_filtro is not None:
        ventas_qs = ventas_qs.filter(punto_venta_id=local_id_filtro)
        cajas_qs = cajas_qs.filter(punto_venta_id=local_id_filtro)
        perfiles_qs = perfiles_qs.filter(punto_venta_actual_id=local_id_filtro)

    ventas_por_local = {}
    for rv in ventas_qs:
        ventas_por_local.setdefault(rv.punto_venta_id, []).append(rv)

    cajas_por_local_list = {}
    for c in cajas_qs:
        cajas_por_local_list.setdefault(c.punto_venta_id, []).append(c)

    perfiles_por_local = {}
    for p in perfiles_qs:
        perfiles_por_local.setdefault(p.punto_venta_actual_id, []).append(p)

    cajas_por_local = {}
    paleta_cat = ["#ef4444", "#f59e0b", "#0284c7", "#9333ea", "#16a34a"]
    iconos_mp = {
        "Efectivo": "bi-cash-coin",
        "Tarjeta Débito": "bi-credit-card",
        "Tarjeta Crédito": "bi-credit-card-2-front",
        "Transferencia": "bi-bank",
    }
    for pv in locales_bd:
        real_ventas_hoy = ventas_por_local.get(pv.id, [])
        cajas_hoy = cajas_por_local_list.get(pv.id, [])
        cajeros_multi_jornada = {}
        for c in cajas_hoy:
            cajeros_multi_jornada.setdefault(c.cajero_id, set()).add(c.jornada_id)
        traspasado_mismo_dia = sum(
            int(c.total_efectivo_declarado or 0)
            for c in cajas_hoy
            if '[TRASPASO_APLICADO]' in (c.observaciones or '')
            and len(cajeros_multi_jornada.get(c.cajero_id, ())) > 1
        )
        caja_apertura = max(0, sum(int(c.monto_apertura or 0) for c in cajas_hoy) - traspasado_mismo_dia)
        cajas_por_local[pv.id] = {c.cajero_id: c for c in cajas_hoy}

        real_tickets = []
        suma_ventas_reales = 0
        tickets_pagados = 0
        comandas_abiertas = 0
        caja_efectivo = 0
        caja_tarjeta = 0
        categorias_monto = {}
        metodos_monto = {}

        for rv in real_ventas_hoy:
            rol_c = obtener_rol_usuario(rv.cajero) or "Mesero"
            v_items = []
            for d, monto_linea in distribuir_consumo_por_linea(rv):
                nom = d.producto.nombre
                cat_obj = d.producto.categoria if d.producto else None
                dest = d.producto.get_destino_operativo().title()
                v_items.append({
                    "nombre": nom,
                    "cantidad": d.cantidad,
                    "precio": int(d.precio_aplicado),
                    "subtotal": monto_linea,
                    "destino": dest,
                    "nota": ""
                })

                if rv.estado == 'PAGADA':
                    cat_nombre = cat_obj.nombre if cat_obj else "Otros Productos"
                    categorias_monto[cat_nombre] = categorias_monto.get(cat_nombre, 0) + monto_linea

            if rv.estado == 'PAGADA':
                monto_rv = int(rv.total or 0)
                suma_ventas_reales += monto_rv
                if not rv.venta_origen_id:
                    tickets_pagados += 1
                mp = (rv.metodo_pago or 'EFECTIVO').upper()
                if mp == 'EFECTIVO':
                    caja_efectivo += monto_rv
                elif mp in ['DEBITO', 'CREDITO']:
                    caja_tarjeta += monto_rv
                mp_label = {
                    'EFECTIVO': 'Efectivo',
                    'DEBITO': 'Tarjeta Débito',
                    'CREDITO': 'Tarjeta Crédito',
                    'TRANSFERENCIA': 'Transferencia',
                }.get(mp, rv.get_metodo_pago_display())
                metodos_monto[mp_label] = metodos_monto.get(mp_label, 0) + monto_rv
            elif rv.estado == 'ABIERTA':
                comandas_abiertas += 1

            if len(real_tickets) < 25:
                estado_ticket = "Pagado" if rv.estado == 'PAGADA' else ("En Cocina" if any(it["destino"] == "Cocina" for it in v_items) else "En Barra")
                comprobante = _ticket_preferido(rv)
                real_tickets.append({
                    "id": f"COM-{rv.id:04d}",
                    "ticket_id": comprobante.pk if comprobante else None,
                    **desglose_venta(rv),
                    "hora": timezone.localtime(rv.fecha_hora).strftime("%H:%M"),
                    "cliente": rv.mesa.identificador if rv.mesa else "Mostrador",
                    "total": int(rv.total),
                    "cajero": rv.cajero.get_full_name() or rv.cajero.username,
                    "creador_rol": "Mesero" if rol_c == 'MESERO' else "Cajero",
                    "estado": estado_ticket,
                    "items": v_items,
                    "items_json": json.dumps(v_items)
                })

        total_ventas_calc = suma_ventas_reales
        tickets_emitidos_calc = tickets_pagados
        ticket_prom_calc = round(total_ventas_calc / tickets_emitidos_calc) if tickets_emitidos_calc else 0

        total_cat = sum(categorias_monto.values())
        ventas_categoria = [
            {
                "nombre": c_nom,
                "monto": c_monto,
                "porcentaje": round((c_monto / total_cat) * 100) if total_cat else 0,
                "color": paleta_cat[idx % len(paleta_cat)],
            }
            for idx, (c_nom, c_monto) in enumerate(sorted(categorias_monto.items(), key=lambda x: -x[1]))
        ]

        total_met = sum(metodos_monto.values())
        metodos_pago = [
            {
                "metodo": m_nom,
                "monto": m_monto,
                "porcentaje": round((m_monto / total_met) * 100) if total_met else 0,
                "icono": iconos_mp.get(m_nom, "bi-wallet2"),
            }
            for m_nom, m_monto in sorted(metodos_monto.items(), key=lambda x: -x[1])
        ]

        turno_oficial = "Horario Oficial (10:00 - 18:00)"
        if pv.activo:
            estado_local = "Abierto (10:00 - 18:00)" if en_horario else "Cerrado (Horario 10:00 - 18:00)"
        else:
            estado_local = "Inactivo"

        locales[pv.id] = {
            "id": pv.id,
            "nombre": pv.nombre,
            "tipo": pv.tipo or "Punto de Venta",
            "descripcion": pv.descripcion or "Punto gastronómico operativo de Parque Safari.",
            "icono": getattr(pv, 'icono', None) or "bi-shop",
            "color": getattr(pv, 'color', None) or "#c62828",
            "estado": estado_local,
            "en_horario": en_horario,
            "horario_apertura": "10:00",
            "horario_cierre": "18:00",
            "turno": turno_oficial,
            "total_ventas": total_ventas_calc,
            "tickets_emitidos": tickets_emitidos_calc,
            "comandas_abiertas": comandas_abiertas,
            "ticket_promedio": ticket_prom_calc,
            "caja_apertura": caja_apertura,
            "caja_efectivo": caja_efectivo,
            "caja_tarjeta": caja_tarjeta,
            "saldo_actual": int(caja_apertura) + caja_efectivo,
            "personal": [],
            "ventas_categoria": ventas_categoria,
            "metodos_pago": metodos_pago,
            "tickets_recientes": real_tickets
        }

    # Sincronizar dotación de personal real desde la BD respetando el límite de 1 puesto de trabajo
    for loc_id, loc in locales.items():
        perfiles = perfiles_por_local.get(loc_id, [])
        if perfiles:
            cajas_local = cajas_por_local.get(loc_id, {})
            personal_list = []
            for p in perfiles:
                caja_asoc = cajas_local.get(p.usuario_id)
                if caja_asoc and caja_asoc.fecha_hora_apertura:
                    hora_login = timezone.localtime(caja_asoc.fecha_hora_apertura).strftime("%H:%M")
                elif p.usuario.last_login:
                    hora_login = timezone.localtime(p.usuario.last_login).strftime("%H:%M")
                else:
                    hora_login = "--:--"
                roles_estacion = {
                    'MESERO': f"Salón {loc['nombre'].split()[0]}",
                    'COCINERO': f"Cocina {loc['nombre'].split()[0]}",
                    'BARRA': f"Barra {loc['nombre'].split()[0]}",
                }
                caja_nombre = (
                    caja_asoc.nombre
                    if caja_asoc
                    else roles_estacion.get(p.rol, f"Caja {loc['nombre'].split()[0]} #1")
                )
                personal_list.append({
                    "perfil_id": p.id,
                    "nombre": p.usuario.get_full_name() or p.usuario.username,
                    "rut": enmascarar_rut(p.rut) if p.rut else "S/RUT",
                    "cargo": p.get_rol_display(),
                    "hora_login": hora_login,
                    "caja": caja_nombre,
                    "estado": "Activo",
                })
            loc["personal"] = personal_list

    return locales





def obtener_rol_usuario(user):

    """Retorna el rol oficial ('ADMINISTRADOR', 'CAJERO', 'MESERO', 'COCINERO', 'BARRA') del usuario autenticado"""

    if not user.is_authenticated:

        return None

    try:

        perfil = user.perfil

        return perfil.rol

    except (PerfilEmpleado.DoesNotExist, AttributeError):

        if user.is_superuser or user.is_staff:

            return 'ADMINISTRADOR'

        return None


RUTA_INICIO_POR_ROL = {
    'ADMINISTRADOR': 'administrador',
    'CAJERO': 'vendedor',
    'MESERO': 'mesero',
    'COCINERO': 'cocina',
    'BARRA': 'barra',
}





def requiere_rol(roles_permitidos):

    """

    Decorador para restringir el acceso a vistas según el rol de PerfilEmpleado.

    Si no está autenticado, redirige a index con advertencia.

    Si el usuario o su PerfilEmpleado está inactivo, revoca la sesión y redirige a index.

    Si el rol no está permitido, redirige al módulo autorizado según su propio rol.

    """

    def decorator(view_func):

        @wraps(view_func)

        def _wrapped_view(request, *args, **kwargs):

            es_api = (
                request.path.startswith('/api/')
                or (request.headers.get('x-requested-with') or '').lower() == 'xmlhttprequest'
                or 'application/json' in (request.headers.get('accept') or '').lower()
            )

            if not request.user.is_authenticated:

                if es_api:
                    return JsonResponse({
                        'ok': False,
                        'status': 'error',
                        'sesion_expirada': True,
                        'error': "Sesión expirada o no iniciada. Inicia sesión nuevamente."
                    }, status=401)

                messages.warning(request, "Acceso protegido: Debes iniciar sesión con tus credenciales para ingresar.")

                return redirect('index')



            # Verificar si el usuario o su PerfilEmpleado fue desactivado

            if not request.user.is_active:

                logout(request)

                if es_api:
                    return JsonResponse({
                        'ok': False,
                        'status': 'error',
                        'sesion_expirada': True,
                        'error': "Tu cuenta de colaborador ha sido desactivada. La sesión fue cerrada por seguridad."
                    }, status=401)

                messages.error(request, "Tu cuenta de colaborador ha sido desactivada. La sesión fue cerrada por seguridad.")

                return redirect('index')



            perfil = getattr(request.user, 'perfil', None)

            if perfil and not perfil.activo:

                logout(request)

                if es_api:
                    return JsonResponse({
                        'ok': False,
                        'status': 'error',
                        'sesion_expirada': True,
                        'error': "Tu cuenta de colaborador se encuentra inactiva. La sesión fue cerrada por seguridad."
                    }, status=401)

                messages.error(request, "Tu cuenta de colaborador se encuentra inactiva. La sesión fue cerrada por seguridad.")

                return redirect('index')



            # H19: Blindaje ISO/IEC 27400: Obligar cambio de clave expirada o de primer ingreso

            debe_rotar_clave = bool(
                request.session.get('requiere_cambio_clave')
                or (perfil and (perfil.debe_cambiar_clave or perfil.clave_expirada()))
            )
            if debe_rotar_clave:
                request.session['requiere_cambio_clave'] = True

                if es_api:
                    return JsonResponse({
                        'ok': False,
                        'status': 'error',
                        'requiere_cambio_clave': True,
                        'error': "Actualización obligatoria de clave requerida antes de operar."
                    }, status=403)

                messages.warning(

                    request,

                    "Actualización obligatoria de clave requerida (Norma ISO/IEC 27400). "

                    "Debes cambiar tu contraseña antes de operar en el sistema."

                )

                return redirect('cambiar_clave_expirada')



            rol = obtener_rol_usuario(request.user)

            if rol not in roles_permitidos:

                if es_api:

                    return JsonResponse({'ok': False, 'error': f"Acceso denegado: Tu perfil ({rol or 'Sin Rol'}) no tiene autorización para este recurso."}, status=403)

                messages.error(request, f"Acceso restringido: Tu perfil ({rol or 'Sin Rol'}) no tiene autorización para acceder a esta sección.")

                return redirect(RUTA_INICIO_POR_ROL.get(rol, 'index'))

            if rol in ('CAJERO', 'ADMINISTRADOR') and request.session.get('_safari_pos_bloqueado'):
                ruta_nombre = getattr(getattr(request, 'resolver_match', None), 'url_name', '') or ''
                path_low = (request.path or '').lower().rstrip('/')
                permitida_bloqueado = (
                    ruta_nombre == 'api_desbloquear_pin_pos'
                    or path_low == '/api/vendedor/desbloquear-pin'
                    or ((ruta_nombre in ('vendedor', 'administrador_pos') or path_low == '/vendedor') and request.method == 'GET')
                )
                if not permitida_bloqueado:
                    msg_bloq = "Terminal bloqueado por PIN de seguridad. Desbloquéalo en Monitor de Caja para operar."
                    if es_api:
                        return JsonResponse({'ok': False, 'pos_bloqueado': True, 'error': msg_bloq}, status=403)
                    messages.warning(request, msg_bloq)
                    return redirect(_ruta_monitor_pos(request))



            return view_func(request, *args, **kwargs)

        return _wrapped_view

    return decorator





def obtener_url_redireccion_segura(request, default_url):

    """H20: Mitigación de Redirección Abierta (CWE-601 / OWASP)"""

    next_url = request.POST.get('next') or request.GET.get('next')

    if next_url and url_has_allowed_host_and_scheme(

        url=next_url,

        allowed_hosts={request.get_host()},

        require_https=request.is_secure()

    ):

        return next_url

    return default_url





MAX_INTENTOS_LOGIN = 5

MAX_INTENTOS_LOGIN_IP = 5

TIEMPO_BLOQUEO_LOGIN = 900  # 15 minutos en segundos


def _segundos_restantes_cache(cache_val, default_segs=TIEMPO_BLOQUEO_LOGIN):
    if not cache_val:
        return 0
    if isinstance(cache_val, bool):
        return int(default_segs)
    try:
        rem = int(cache_val) - int(time.time())
        return rem if rem > 0 else 0
    except (TypeError, ValueError):
        return int(default_segs)


def _formatear_mm_ss(segundos):
    seg = max(0, int(segundos))
    return f"{seg // 60:02d}:{seg % 60:02d}"


def _obtener_guard_login_keys(request, create_session_guard=False):
    ip_cliente = obtener_ip_segura(request)
    guard_id = None
    if hasattr(request, 'session'):
        guard_id = request.session.get('safari_login_guard_id')
        if not guard_id and create_session_guard:
            guard_id = secrets.token_hex(12)
            request.session['safari_login_guard_id'] = guard_id
    return {
        'ip': ip_cliente,
        'ip_intentos': f"login_ip_intentos_{ip_cliente}",
        'ip_bloqueo': f"login_ip_bloqueado_{ip_cliente}",
        'sid_intentos': f"login_sid_intentos_{guard_id}" if guard_id else None,
        'sid_bloqueo': f"login_sid_bloqueado_{guard_id}" if guard_id else None,
    }


def _estado_bloqueo_login(request):
    keys = _obtener_guard_login_keys(request, create_session_guard=False)
    now_ts = int(time.time())
    expira_ts = 0
    seg_ip = _segundos_restantes_cache(cache.get(keys['ip_bloqueo']))
    if seg_ip > 0:
        expira_ts = max(expira_ts, now_ts + seg_ip)
    seg_sid = _segundos_restantes_cache(cache.get(keys['sid_bloqueo'])) if keys['sid_bloqueo'] else 0
    if seg_sid > 0:
        expira_ts = max(expira_ts, now_ts + seg_sid)
    seg_restantes = max(seg_ip, seg_sid)

    if seg_restantes > 0:
        return {
            'bloqueado': True,
            'segundos_restantes': seg_restantes,
            'expira_ts': expira_ts,
            'tiempo_fmt': _formatear_mm_ss(seg_restantes),
            'intentos_usados': MAX_INTENTOS_LOGIN_IP,
            'intentos_restantes': 0,
            'max_intentos': MAX_INTENTOS_LOGIN_IP,
            'minutos_bloqueo': TIEMPO_BLOQUEO_LOGIN // 60,
        }

    int_ip = int(cache.get(keys['ip_intentos'], 0) or 0)
    int_sid = int(cache.get(keys['sid_intentos'], 0) or 0) if keys['sid_intentos'] else 0
    usados = max(int_ip, int_sid)
    return {
        'bloqueado': False,
        'segundos_restantes': 0,
        'expira_ts': 0,
        'tiempo_fmt': '00:00',
        'intentos_usados': min(usados, MAX_INTENTOS_LOGIN_IP),
        'intentos_restantes': max(0, MAX_INTENTOS_LOGIN_IP - usados),
        'max_intentos': MAX_INTENTOS_LOGIN_IP,
        'minutos_bloqueo': TIEMPO_BLOQUEO_LOGIN // 60,
    }





def _leer_tokens_ack_cookie(request):
    from urllib.parse import unquote
    raw = request.COOKIES.get('safari_ack_users', '')
    if not raw:
        return []
    try:
        decodificado = unquote(raw)
        data = json.loads(decodificado)
        if isinstance(data, list):
            return [str(x)[:16] for x in data if isinstance(x, str) and len(x) <= 16][:25]
    except (ValueError, TypeError) as exc:
        logger.warning("Cookie safari_ack_users inválida descartada: %s", exc)
    return []


TOPE_DIARIO_DESCUENTO_FUNCIONARIO = 2


def _parsear_tarifa_trabajador_post(post_data, fallback_modo='GLOBAL', fallback_pct=Decimal('50.00'), fallback_fijo=None):
    """Parsea y valida regla de tarifa trabajador por producto desde POST."""
    if 'modo_descuento_trabajador' not in post_data and 'descuento_trabajador_pct' not in post_data and 'precio_trabajador_fijo' not in post_data:
        return fallback_modo, Decimal(fallback_pct), fallback_fijo, None

    modo = (post_data.get('modo_descuento_trabajador') or fallback_modo or 'GLOBAL').strip().upper()
    if modo not in {'GLOBAL', 'PORCENTAJE', 'PRECIO_FIJO', 'EXCLUIDO'}:
        return None, None, None, "Modo de descuento trabajador inválido."

    pct_raw = (post_data.get('descuento_trabajador_pct') or '').strip()
    if pct_raw == '':
        pct = Decimal(fallback_pct if fallback_pct is not None else '50.00').quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    else:
        pct_parsed = _parsear_decimal_finito(pct_raw.replace(',', '.'))
        if pct_parsed is None or pct_parsed < Decimal('0') or pct_parsed > Decimal('100'):
            return None, None, None, "El porcentaje específico de trabajador debe estar entre 0% y 100%."
        pct = pct_parsed.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    fijo_raw = (post_data.get('precio_trabajador_fijo') or '').strip()
    if fijo_raw == '':
        if modo == 'PRECIO_FIJO' and fallback_fijo is None:
            return None, None, None, "Debes indicar un Precio Fijo Trabajador ($) mayor o igual a $0 CLP."
        fijo = fallback_fijo if modo == 'PRECIO_FIJO' else None
    else:
        if ',' in fijo_raw:
            fijo_clean = fijo_raw.replace('.', '').replace(',', '.')
        elif '.' in fijo_raw and len(fijo_raw.rsplit('.', 1)[1]) == 3 and all(p.isdigit() and p.isascii() for p in fijo_raw.split('.')):
            fijo_clean = fijo_raw.replace('.', '')
        else:
            fijo_clean = fijo_raw
        fijo_dec = _parsear_decimal_finito(fijo_clean)
        if fijo_dec is None or fijo_dec < Decimal('0') or fijo_dec > Decimal('10000000'):
            return None, None, None, "El Precio Fijo Trabajador ($) debe ser un monto válido entre $0 y $10.000.000 CLP."
        fijo = int(fijo_dec.quantize(Decimal('1'), rounding=ROUND_HALF_UP))

    return modo, pct, fijo, None


def _autenticar_supervisor_autorizado(request, sup_user, sup_pass, namespace='anular_sup', accion_label='autorizar anulaciones'):
    """Valida credenciales de Administrador/Supervisor con control anti-fuerza bruta dual."""
    sup_intentos_key = f"{namespace}_intentos_{request.user.id}"
    sup_bloqueo_key = f"{namespace}_bloqueo_{request.user.id}"
    sup_target_key = f"{namespace}_target_{sup_user.lower()}"
    sup_target_bloq_key = f"{namespace}_target_bloq_{sup_user.lower()}"

    if cache.get(sup_bloqueo_key) or cache.get(sup_target_bloq_key):
        return None, f"Acceso bloqueado: Demasiados intentos fallidos de supervisor para {accion_label}. Espere 10 minutos."

    if not sup_user or not sup_pass:
        return None, f"Acción denegada: Se requiere usuario y contraseña de Supervisor/Administrador para {accion_label}."

    supervisor_candidato = User.objects.select_related('perfil').filter(username=sup_user).first()
    if supervisor_candidato and hasattr(supervisor_candidato, 'perfil') and supervisor_candidato.perfil.esta_bloqueado():
        return None, "Acceso bloqueado: La cuenta de supervisor se encuentra temporalmente bloqueada por seguridad."

    supervisor = authenticate(request, username=sup_user, password=sup_pass)
    perfil_sup = getattr(supervisor, 'perfil', None) if supervisor else None

    if (
        not supervisor
        or not supervisor.is_active
        or (perfil_sup is not None and (not perfil_sup.activo or perfil_sup.esta_bloqueado()))
        or obtener_rol_usuario(supervisor) != 'ADMINISTRADOR'
    ):
        if supervisor_candidato and hasattr(supervisor_candidato, 'perfil'):
            supervisor_candidato.perfil.registrar_intento_fallido()
        intentos = cache.get(sup_intentos_key, 0) + 1
        intentos_target = cache.get(sup_target_key, 0) + 1
        cache.set(sup_intentos_key, intentos, timeout=600)
        cache.set(sup_target_key, intentos_target, timeout=600)
        if intentos >= 5 or intentos_target >= 5:
            cache.set(sup_bloqueo_key, True, timeout=600)
            cache.set(sup_target_bloq_key, True, timeout=600)
            return None, f"Acceso bloqueado: Se superó el límite de 5 intentos de supervisor para {accion_label}."
        restantes = min(5 - intentos, 5 - intentos_target)
        return None, f"Acción denegada: Credenciales de Supervisor inválidas ({restantes} intentos restantes)."

    if perfil_sup is not None:
        perfil_sup.limpiar_intentos_fallidos()
    cache.delete(sup_intentos_key)
    cache.delete(sup_bloqueo_key)
    cache.delete(sup_target_key)
    cache.delete(sup_target_bloq_key)
    return supervisor, None


def _adjuntar_cookie_ack_usuario(request, response, user, perfil=None):
    from urllib.parse import quote
    tokens = _leer_tokens_ack_cookie(request)
    nuevos = [hash_alias_navegador(user.username)]
    if perfil and getattr(perfil, 'rut', ''):
        tok_rut = hash_alias_navegador(perfil.rut)
        if tok_rut:
            nuevos.append(tok_rut)
    for t in nuevos:
        if t and t not in tokens:
            tokens.append(t)
    tokens = tokens[-25:]
    payload = quote(json.dumps(tokens, separators=(',', ':')), safe='')
    response.set_cookie(
        'safari_ack_users',
        payload,
        max_age=180 * 86400,
        httponly=False,
        samesite='Lax',
        secure=request.is_secure(),
    )
    return response


def login_view(request):

    """RF01: Inicio de sesión real con django.contrib.auth, consentimiento 1 sola vez por usuario, protección de fuerza bruta y redirección por rol"""

    if request.method == 'POST':

        permitido_ip, retry_after, _ = verificar_rate_limit_ip(
            request,
            namespace='login_post_ip',
            max_requests=80,
            window_seconds=60,
        )
        if not permitido_ip:
            resp_429 = HttpResponse(
                "Demasiados intentos de inicio de sesión desde tu dirección IP. Espera unos segundos.",
                status=429,
                content_type='text/plain; charset=utf-8',
            )
            resp_429['Retry-After'] = str(retry_after)
            return resp_429

        # Control de Rate Limiting y Protección contra Ataques de Fuerza Bruta por IP y sesión (OWASP)

        keys_guard = _obtener_guard_login_keys(request, create_session_guard=True)

        ip_cliente = keys_guard['ip']

        key_ip_bloqueo = keys_guard['ip_bloqueo']

        key_ip_intentos = keys_guard['ip_intentos']

        estado_bloqueo_actual = _estado_bloqueo_login(request)

        if estado_bloqueo_actual['bloqueado']:

            seg_rest = estado_bloqueo_actual['segundos_restantes']

            min_rest = max(1, (seg_rest + 59) // 60)

            messages.error(

                request,

                "Acceso de red bloqueado temporalmente por acumulación de múltiples intentos fallidos. "

                f"Por motivos de seguridad institucional, espera {min_rest} minuto(s) ({_formatear_mm_ss(seg_rest)}) antes de volver a intentarlo."

            )

            return redirect('index')

        username = limpiar_texto_seguro(request.POST.get('username', ''), max_length=50)

        password_raw = request.POST.get('password', '')
        password_excede_limite = len(password_raw) > 30
        password = password_raw[:30]

        demo_rol_eval = limpiar_texto_seguro(request.POST.get('demo_rol_eval', ''), max_length=50).lower()

        acepto_politicas = request.POST.get('acepto_politicas', '') in ('1', 'on', 'true', 'yes')

        exigir_consentimiento = (
            request.POST.get('portal_consent_required') == '1'
            or 'mozilla' in (request.META.get('HTTP_USER_AGENT', '') or '').lower()
        )

        es_demo_autorizado = bool(demo_rol_eval and demo_mode_activo() and not password)

        if es_demo_autorizado and not username:
            username = demo_rol_eval

        # Validar campos requeridos obligatorios (Semana 10)

        if not username or (not password and not es_demo_autorizado):

            messages.warning(request, "Por favor completa todos los campos requeridos (nombre de usuario y contraseña).")

            return redirect('index')

        key_bloqueo = f"login_bloqueado_{ip_cliente}_{username.lower()}"

        key_intentos = f"login_intentos_{ip_cliente}_{username.lower()}"

        seg_user = _segundos_restantes_cache(cache.get(key_bloqueo))

        if seg_user > 0:

            min_u = max(1, (seg_user + 59) // 60)

            messages.error(

                request,

                f"Acceso temporalmente bloqueado por superar el límite de {MAX_INTENTOS_LOGIN} intentos fallidos. "

                f"Por motivos de seguridad, espera {min_u} minuto(s) ({_formatear_mm_ss(seg_user)}) antes de volver a intentarlo."

            )

            return redirect('index')



        # Permitir inicio de sesión tanto con nombre de usuario como con RUT institucional

        user_candidate = User.objects.filter(username__iexact=username).first()

        if not user_candidate:

            perfil_rut = PerfilEmpleado.objects.filter(rut__iexact=username).select_related('usuario').first()

            if perfil_rut and perfil_rut.usuario:

                user_candidate = perfil_rut.usuario

                username = user_candidate.username



        # Validación a nivel de Base de Datos para bloqueo persistente por fuerza bruta (Tarea 1)

        if user_candidate and hasattr(user_candidate, 'perfil') and user_candidate.perfil.esta_bloqueado():

            minutos_restantes = max(1, int((user_candidate.perfil.bloqueado_hasta - timezone.now()).total_seconds() // 60) + 1)

            messages.error(

                request,

                f"Cuenta bloqueada temporalmente por superar {MAX_INTENTOS_LOGIN} intentos fallidos. "

                f"Por seguridad institucional, espera {minutos_restantes} minuto(s) antes de volver a intentar."

            )

            return redirect('index')



        if password_excede_limite:
            user = None
        elif es_demo_autorizado and demo_rol_eval == username.lower():
            user = resolver_usuario_demo_eval(demo_rol_eval)
        else:
            user = authenticate(request, username=username, password=password)



        if user is not None:

            perfil = getattr(user, 'perfil', None)

            if not user.is_active or (perfil and not perfil.activo):

                messages.error(request, "Tu cuenta de colaborador se encuentra inactiva. Contacta al Administrador.")

                return redirect('index')

            ya_acepto_vigente = usuario_tiene_consentimiento_vigente(user)

            if exigir_consentimiento and not acepto_politicas and not ya_acepto_vigente:

                messages.error(
                    request,
                    "Debes marcar la casilla para aceptar la Política de Privacidad y los Términos y Condiciones antes de ingresar.",
                )

                return redirect('index')



            # Autenticación exitosa: Limpiar contadores de intentos fallidos en caché y BD

            cache.delete(key_bloqueo)

            cache.delete(key_intentos)

            cache.delete(key_ip_bloqueo)

            cache.delete(key_ip_intentos)

            if keys_guard['sid_bloqueo']:
                cache.delete(keys_guard['sid_bloqueo'])

            if keys_guard['sid_intentos']:
                cache.delete(keys_guard['sid_intentos'])

            if perfil:

                perfil.limpiar_intentos_fallidos()



            if hasattr(user, 'backend'):
                login(request, user)
            else:
                login(request, user, backend='django.contrib.auth.backends.ModelBackend')

            request.session['_safari_last_activity'] = time.time()
            ua_actual = request.META.get('HTTP_USER_AGENT', '')
            if ua_actual:
                request.session['_safari_ua_hash'] = hash_dato_sensible(ua_actual, contexto='session-ua')

            if acepto_politicas:
                acepto_cookies_analisis = request.POST.get('acepto_cookies_analisis', '') in ('1', 'on', 'true', 'yes')
                registrar_evento_consentimiento(
                    request=request,
                    usuario=user,
                    origen='LOGIN_PORTAL',
                    acepto_privacidad=True,
                    acepto_terminos=True,
                    acepto_cookies_analisis=acepto_cookies_analisis,
                )

            respuesta_login = None

            # Verificar cambio forzoso de contraseña en primer ingreso o expiración semestral de 6 meses (ISO/IEC 27400)

            if perfil and (perfil.debe_cambiar_clave or perfil.clave_expirada()):

                request.session['requiere_cambio_clave'] = True

                if perfil.debe_cambiar_clave:

                    messages.warning(

                        request,

                        "Primer inicio de sesión detectado: Conforme a la Norma ISO/IEC 27400, "

                        "debes cambiar tu contraseña temporal por una segura antes de ingresar a tu terminal."

                    )

                else:

                    messages.warning(

                        request,

                        "Tu contraseña ha superado el ciclo obligatorio de 6 meses (180 días). "

                        "Por seguridad institucional, debes actualizarla ahora."

                    )

                respuesta_login = redirect('cambiar_clave_expirada')

            if respuesta_login is None:

                # Redirección directa si se especificó un destino explícito autorizado (ej: KDS Cocina o BDS Barra)

                next_url = request.POST.get('next', '').strip()

                if next_url in ('/cocina/', '/barra/', '/mesero/', '/vendedor/', '/administrador/'):

                    respuesta_login = redirect(next_url)

            if respuesta_login is None:

                rol = obtener_rol_usuario(user)
                ruta_inicio = RUTA_INICIO_POR_ROL.get(rol)

                if ruta_inicio:

                    respuesta_login = redirect(ruta_inicio)

                else:

                    messages.warning(request, "Usuario autenticado sin rol asignado en el sistema.")

                    respuesta_login = redirect('index')

            if acepto_politicas or ya_acepto_vigente:
                _adjuntar_cookie_ack_usuario(request, respuesta_login, user, perfil)

            return respuesta_login

        else:

            # Registrar intento fallido tanto en BD como en caché global por IP/sesión (15 min / máx 5 errores totales)

            if user_candidate and hasattr(user_candidate, 'perfil'):

                user_candidate.perfil.registrar_intento_fallido(
                    max_intentos=MAX_INTENTOS_LOGIN,
                    minutos_bloqueo=TIEMPO_BLOQUEO_LOGIN // 60,
                )



            existing_user = User.objects.filter(username=username).first()

            if existing_user and existing_user.check_password(password):

                perfil = getattr(existing_user, 'perfil', None)

                if not existing_user.is_active or (perfil and not perfil.activo):

                    messages.error(request, "Tu cuenta de colaborador se encuentra inactiva. Contacta al Administrador.")

                    return redirect('index')



            intentos_actuales = int(cache.get(key_intentos, 0) or 0) + 1

            intentos_ip = int(cache.get(key_ip_intentos, 0) or 0) + 1

            intentos_sid = (int(cache.get(keys_guard['sid_intentos'], 0) or 0) + 1) if keys_guard['sid_intentos'] else 0

            intentos_globales = max(intentos_actuales, intentos_ip, intentos_sid)

            if intentos_globales >= MAX_INTENTOS_LOGIN_IP:

                expira_ts = int(time.time()) + TIEMPO_BLOQUEO_LOGIN

                cache.set(key_ip_bloqueo, expira_ts, timeout=TIEMPO_BLOQUEO_LOGIN)

                cache.delete(key_ip_intentos)

                if keys_guard['sid_bloqueo']:
                    cache.set(keys_guard['sid_bloqueo'], expira_ts, timeout=TIEMPO_BLOQUEO_LOGIN)
                    cache.delete(keys_guard['sid_intentos'])

                if intentos_actuales >= MAX_INTENTOS_LOGIN:
                    cache.set(key_bloqueo, expira_ts, timeout=TIEMPO_BLOQUEO_LOGIN)
                    cache.delete(key_intentos)

                messages.error(

                    request,

                    f"Credenciales incorrectas. Has superado el límite de {MAX_INTENTOS_LOGIN} intentos fallidos desde tu IP "

                    f"(aplica aunque cambies de usuario). Tu acceso ha sido bloqueado temporalmente por 15 minutos ({_formatear_mm_ss(TIEMPO_BLOQUEO_LOGIN)})."

                )

            else:

                cache.set(key_intentos, intentos_actuales, timeout=TIEMPO_BLOQUEO_LOGIN)

                cache.set(key_ip_intentos, intentos_globales, timeout=TIEMPO_BLOQUEO_LOGIN)

                if keys_guard['sid_intentos']:
                    cache.set(keys_guard['sid_intentos'], intentos_globales, timeout=TIEMPO_BLOQUEO_LOGIN)

                intentos_restantes = MAX_INTENTOS_LOGIN_IP - intentos_globales

                messages.error(

                    request,

                    f"Credenciales incorrectas. Verifica tu nombre de usuario y contraseña. "

                    f"Te quedan {intentos_restantes} intento(s) antes del bloqueo de seguridad por 15 minutos (el conteo continúa aunque cambies de usuario)."

                )



            return redirect('index')



    return redirect('index')





def logout_view(request):

    """H23: Cierre de sesión seguro con protección contra Cross-Site Request Forgery (CSRF)"""

    if request.method not in ['POST', 'GET']:

        return HttpResponseNotAllowed(['POST', 'GET'])

    referer = request.META.get('HTTP_REFERER')
    sec_fetch_site = (request.META.get('HTTP_SEC_FETCH_SITE') or '').strip().lower()
    host = request.get_host()

    if request.method == 'GET':
        if sec_fetch_site == 'cross-site':
            messages.warning(request, "Solicitud de cierre de sesión cancelada por origen externo no confiable.")
            return redirect('index')
        if referer and not url_has_allowed_host_and_scheme(
            url=referer,
            allowed_hosts={host},
            require_https=request.is_secure(),
        ):
            messages.warning(request, "Solicitud de cierre de sesión cancelada por origen no confiable.")
            return redirect('index')



    motivo = request.GET.get('motivo') or request.POST.get('motivo')

    logout(request)

    if motivo == 'inactividad':

        messages.warning(request, "Tu sesión fue cerrada automáticamente tras 15 minutos de inactividad por políticas de seguridad institucional.")

    else:

        messages.info(request, "Has cerrado tu sesión de forma segura. ¡Hasta pronto!")

    resp = redirect('index')
    resp['Clear-Site-Data'] = '"cache", "storage"'
    return resp





def error_404_view(request, exception=None):

    """

    Manejador personalizado de error HTTP 404 (Semana 10).

    Captura rutas inexistentes, URLs malformadas y llamadas get_object_or_404.

    Presenta interfaz amigable y coherente con Parque Safari sin exponer detalles técnicos.

    """

    rol = None

    if request.user.is_authenticated:

        rol = obtener_rol_usuario(request.user)

    return render(request, 'errores/400/404.html', {'rol_usuario': rol, 'path_solicitado': request.path}, status=404)





def error_403_view(request, exception=None):

    """

    Manejador personalizado de error HTTP 403 (Semana 10).

    Captura accesos no autorizados y permisos denegados.

    """

    rol = None

    if request.user.is_authenticated:

        rol = obtener_rol_usuario(request.user)

    return render(request, 'errores/400/403.html', {'rol_usuario': rol, 'path_solicitado': request.path}, status=403)


def error_403_csrf_view(request, reason=""):
    """Manejador corporativo para fallos CSRF (JSON en APIs/AJAX, plantilla 403 con CSP en navegador)."""
    path = (request.path or '').lower()
    espera_json = (
        path.startswith('/api/')
        or 'application/json' in (request.headers.get('Accept') or '').lower()
        or (request.headers.get('X-Requested-With') or '').lower() == 'xmlhttprequest'
    )
    if espera_json:
        resp = JsonResponse({'ok': False, 'error': 'Verificación de seguridad CSRF fallida o sesión expirada.'}, status=403)
    else:
        resp = error_403_view(request)
    resp._safari_error_rendered = True
    resp['Cache-Control'] = 'no-store'
    return resp





def error_400_view(request, exception=None):

    """

    Manejador personalizado de error HTTP 400 (Semana 10).

    Captura solicitudes inválidas y manipulación de parámetros.

    """

    rol = None

    if request.user.is_authenticated:

        rol = obtener_rol_usuario(request.user)

    return render(request, 'errores/400/400.html', {'rol_usuario': rol, 'path_solicitado': request.path}, status=400)







def error_401_view(request, exception=None):

    """Manejador personalizado de error HTTP 401: Autenticación Requerida"""

    return render(request, 'errores/400/401.html', {'path_solicitado': request.path}, status=401)





def error_502_view(request):

    """Manejador personalizado de error HTTP 502: Puerta de Enlace Incorrecta (Bad Gateway)"""

    return render(request, 'errores/500/502.html', {}, status=502)





def error_503_view(request):

    """Manejador personalizado de error HTTP 503: Servicio Temporalmente No Disponible / Mantenimiento"""

    return render(request, 'errores/500/503.html', {}, status=503)





def error_504_view(request):

    """Manejador personalizado de error HTTP 504: Tiempo de Espera Agotado (Gateway Timeout)"""

    return render(request, 'errores/500/504.html', {}, status=504)



def error_500_view(request):

    """

    Manejador personalizado de error HTTP 500 (Semana 10).

    Captura excepciones no controladas del servidor.

    Oculta trazas técnicas sensibles al usuario final (blindaje OWASP) y provee retorno seguro.

    """

    return render(request, 'errores/500/500.html', {}, status=500)







def qr_acceso_view(request):

    """Vista informativa con código QR de conexión dinámica sin exponer IPs ni cuentas fuera de evaluación."""

    url_acceso = request.build_absolute_uri(reverse('index'))

    return render(request, 'ventas/acceso/qr_acceso.html', {
        'url_acceso': url_acceso,
        'demo_mode_activo': demo_mode_activo(),
    })





def index(request):

    """Portal principal de acceso corporativo: detección automática de rol y redirección inmediata (Tarea 9)"""

    if request.user.is_authenticated:

        rol = obtener_rol_usuario(request.user)
        ruta_inicio = RUTA_INICIO_POR_ROL.get(rol)
        if ruta_inicio:
            return redirect(ruta_inicio)

    ack_tokens = _leer_tokens_ack_cookie(request)
    if demo_mode_activo():
        demo_users = User.objects.filter(username__in=USUARIOS_DEMO_EVALUACION, is_active=True).select_related('perfil')
        for u_demo in demo_users:
            if usuario_tiene_consentimiento_vigente(u_demo):
                tok = hash_alias_navegador(u_demo.username)
                if tok and tok not in ack_tokens:
                    ack_tokens.append(tok)

    ack_config = {
        'tokens': ack_tokens,
        'policy_version': VERSION_POLITICA_ACTUAL,
        'terms_version': VERSION_TERMINOS_ACTUAL,
    }
    return render(request, 'ventas/acceso/index.html', {
        'demo_mode_activo': demo_mode_activo(),
        'ack_config': ack_config,
        'lockout_info': _estado_bloqueo_login(request),
    })





def _ruta_monitor_pos(request):
    return 'administrador_pos' if obtener_rol_usuario(request.user) == 'ADMINISTRADOR' else 'vendedor'


@never_cache
@requiere_rol(['CAJERO'])
def vendedor(request):
    return _monitor_pos(request)


@never_cache
@requiere_rol(['ADMINISTRADOR'])
def administrador_pos(request):
    return _monitor_pos(request)


def _monitor_pos(request):

    """

    Pantalla intermedia del Cajero:

    RF02: Verificación y apertura de jornada diaria correspondiente a la fecha actual.

    RF03: Verificación y apertura de caja individual por cajero.

    Monitor en tiempo real conectado 100% a BD de comandas activas y mesas del salón.

    """

    proteger_contingencia_operativa(usuario=request.user)

    hoy = timezone.localdate()



    # RF02: Buscar si existe jornada operativa abierta para el día actual

    jornada_activa = Jornada.objects.select_related('usuario_apertura').filter(estado='ABIERTA', fecha=hoy).first()



    # RF03: Buscar la caja individual del cajero logueado para la jornada activa

    caja_activa = None

    if jornada_activa:

        caja_activa = Caja.objects.select_related('punto_venta', 'cajero').filter(

            jornada=jornada_activa,

            cajero=request.user,

            estado='ABIERTA'

        ).first()



    caja_cerrada_jornada = Caja.objects.filter(jornada=jornada_activa, cajero=request.user, estado='CERRADA').exists() if jornada_activa and not caja_activa else False

    perfil = getattr(request.user, 'perfil', None)

    local_operativo = caja_activa.punto_venta if caja_activa else getattr(perfil, 'punto_venta_actual', None)

    # Acciones operativas sobre mesas del salón desde Caja (ocupar, liberar o cobrar mesa)

    if request.method == 'POST':

        accion = request.POST.get('accion', '').strip()

        mesa_id = request.POST.get('mesa_id', '').strip()

        es_ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', '')



        if accion in ['ocupar_mesa', 'liberar_mesa', 'cobrar_cuenta_mesa']:

            if not local_operativo:

                if es_ajax:

                    return JsonResponse({'ok': False, 'error': 'No tienes un local asignado.'}, status=400)

                messages.error(request, "No tienes un Punto de Venta asignado.")

                return redirect(_ruta_monitor_pos(request))

            return _responder_operacion_mesa(request, accion, mesa_id, local_operativo, _ruta_monitor_pos(request), caja_activa, desde_caja=True)

    ahora_dt = timezone.localtime()

    ahora_hora = ahora_dt.time()

    hora_apertura = datetime.time(10, 0)

    hora_cierre = datetime.time(18, 0)

    en_horario = (hora_apertura <= ahora_hora < hora_cierre)



    pos_bloqueado = bool(request.session.get('_safari_pos_bloqueado'))
    inicio_hoy, fin_hoy = _rango_dia(hoy)

    resumen_caja = None
    ventas_recientes = []
    pedidos_cajero_data = []
    kpi_en_desarrollo = 0
    kpi_cocina = 0
    kpi_barra = 0
    kpi_listos = 0
    mesas_salon_info = []
    mesas_libres_count = 0
    mesas_ocupadas_count = 0

    if not pos_bloqueado:
        if caja_activa:
            from ventas.utils import calcular_resumen_caja
            resumen_caja = calcular_resumen_caja(caja_activa)

        if caja_activa:
            ventas_recientes = Venta.objects.filter(caja=caja_activa).select_related('mesa').prefetch_related('tickets_asociados').order_by('-fecha_hora')[:10]
        elif local_operativo:
            ventas_recientes = Venta.objects.filter(
                punto_venta=local_operativo,
                fecha_hora__gte=inicio_hoy,
                fecha_hora__lt=fin_hoy,
            ).select_related('mesa').prefetch_related('tickets_asociados').order_by('-fecha_hora')[:10]

        for reciente in ventas_recientes:
            reciente.ticket_preferido = _ticket_preferido(reciente)
            reciente.desglose = desglose_venta(reciente)

        # Consultar Pedidos reales del día en el local para el Monitor en Vivo del Cajero
        if local_operativo:
            pedidos_hoy = Pedido.objects.filter(
                venta__punto_venta=local_operativo,
                creado_en__gte=inicio_hoy,
                creado_en__lt=fin_hoy
            ).exclude(estado='CANCELADO').exclude(
                venta__estado__in=['ANULADA', 'CANCELADA']
            ).exclude(
                venta__caja__jornada__estado='CERRADA'
            ).select_related(
                'venta__mesa', 'venta__cajero', 'venta__caja'
            ).prefetch_related(
                Prefetch('detalles', queryset=DetallePedido.objects.select_related('producto__categoria')),
                Prefetch('venta__detalles', queryset=DetalleVenta.objects.order_by('-id')),
            ).order_by('-creado_en', '-pk')

            dv_cache = {}
            for ped in pedidos_hoy:
                if ped.venta_id and ped.venta_id not in dv_cache:
                    por_clave = {}
                    por_prod = {}
                    for dv in ped.venta.detalles.all():
                        por_clave.setdefault((dv.producto_id, dv.cantidad), []).append((dv.precio_aplicado, dv.subtotal))
                        por_prod.setdefault(dv.producto_id, []).append(dv.precio_aplicado)
                    dv_cache[ped.venta_id] = (por_clave, por_prod)

                por_clave, por_prod = dv_cache.get(ped.venta_id, ({}, {}))
                tiene_cocina = False
                tiene_barra = False
                items_serializados = []

                for det in ped.detalles.all():
                    dest = det.producto.get_destino_operativo()
                    if dest == 'BARRA':
                        tiene_barra = True
                        cat_slug = 'cafeteria'
                    else:
                        tiene_cocina = True
                        cat_slug = 'cocinar'

                    precio_det = getattr(det, 'precio_aplicado', None)
                    subtotal_det = getattr(det, 'subtotal', None)
                    if precio_det is None:
                        lista_clave = por_clave.get((det.producto_id, det.cantidad))
                        if lista_clave:
                            precio_det, subtotal_det = lista_clave.pop(0)
                        else:
                            lista_prod = por_prod.get(det.producto_id)
                            precio_det = lista_prod.pop(0) if lista_prod else det.producto.precio_actual
                    precio_dec = Decimal(str(precio_det))
                    precio_unit = int(precio_dec.quantize(Decimal('1'), rounding=ROUND_HALF_UP))
                    subtotal_dec = Decimal(str(subtotal_det)) if subtotal_det is not None else (precio_dec * det.cantidad)
                    subtotal_linea = int(subtotal_dec.quantize(Decimal('1'), rounding=ROUND_HALF_UP))

                    items_serializados.append({
                        'nombre': det.producto.nombre,
                        'cant': det.cantidad,
                        'cat': cat_slug,
                        'destino': dest,
                        'precio': precio_unit,
                        'subtotal': subtotal_linea,
                        'nota': det.observaciones or '',
                    })

                if not tiene_cocina and not tiene_barra:
                    tiene_cocina = True

                tiene_listo_parcial = (
                    ped.estado not in ('LISTO', 'ENTREGADO')
                    and (
                        (tiene_cocina and ped.estado_cocina == 'LISTO')
                        or (tiene_barra and ped.estado_barra == 'LISTO')
                    )
                )

                if ped.estado == 'ENTREGADO':
                    estado_ui = 'entregado'
                elif ped.estado == 'LISTO':
                    estado_ui = 'listo'
                    kpi_listos += 1
                    kpi_en_desarrollo += 1
                else:
                    kpi_en_desarrollo += 1
                    if tiene_listo_parcial:
                        kpi_listos += 1
                    if tiene_cocina:
                        kpi_cocina += 1
                    if tiene_barra:
                        kpi_barra += 1
                    estado_ui = 'cocina' if tiene_cocina else 'barra'

                if tiene_cocina and tiene_barra:
                    destino_txt = 'Cocina & Barra'
                elif tiene_cocina:
                    destino_txt = 'Cocina Caliente'
                else:
                    destino_txt = 'Barra & Cafetería'

                if ped.venta.mesa:
                    ident = ped.venta.mesa.identificador
                    tipo_entrega = ident if 'mesa' in ident.lower() else f"Mesa {ident}"
                else:
                    tipo_entrega = "Mostrador / Para Llevar"

                pedidos_cajero_data.append({
                    'pedido_id': ped.id,
                    'id': f"COM-{ped.id:04d}",
                    'venta_id': ped.venta_id,
                    'hora': timezone.localtime(ped.creado_en).strftime('%H:%M'),
                    'tipoEntrega': tipo_entrega,
                    'esMesa': bool(ped.venta.mesa),
                    'items': items_serializados,
                    'total': int(ped.venta.total),
                    'ventaEstado': ped.venta.estado,
                    'estado': estado_ui,
                    'estadoBd': ped.estado,
                    'estadoCocina': ped.estado_cocina,
                    'estadoBarra': ped.estado_barra,
                    'tieneListoParcial': tiene_listo_parcial,
                    'estadoDisplay': ped.get_estado_display(),
                    'tieneCocina': tiene_cocina,
                    'tieneBarra': tiene_barra,
                    'destino': destino_txt,
                    'cajero': ped.venta.cajero.get_full_name() or ped.venta.cajero.username,
                    'observacion': ped.observaciones or '',
                })

            # Estado en vivo de las mesas del salón para coordinación Cajero <-> Mesero
            mesas_qs = Mesa.objects.filter(punto_venta=local_operativo).order_by('id')
            ventas_abiertas_map = {
                va.mesa_id: va
                for va in Venta.objects.filter(punto_venta=local_operativo, estado='ABIERTA', mesa__isnull=False).prefetch_related('detalles')
            }
            pedidos_activos_por_mesa = {}
            for p_act in Pedido.objects.filter(
                venta__punto_venta=local_operativo,
                venta__mesa__isnull=False,
                creado_en__gte=inicio_hoy,
                creado_en__lt=fin_hoy,
                estado__in=['PENDIENTE', 'EN_PREPARACION', 'LISTO']
            ).select_related('venta'):
                m_id = p_act.venta.mesa_id
                pedidos_activos_por_mesa[m_id] = pedidos_activos_por_mesa.get(m_id, 0) + 1

            for m in mesas_qs:
                if m.estado == 'HABILITADA':
                    mesas_libres_count += 1
                elif m.estado == 'OCUPADA':
                    mesas_ocupadas_count += 1
                va = ventas_abiertas_map.get(m.id)
                mesas_salon_info.append({
                    'id': m.id,
                    'identificador': m.identificador,
                    'capacidad': m.capacidad,
                    'estado': m.estado,
                    'tiene_deuda_abierta': bool(va),
                    'total_abierto': int(va.total) if va else 0,
                    'venta_abierta_id': va.id if va else None,
                    'moneda_fisica': bool(va and cuenta_moneda_fisica(va)),
                    'pedidos_activos': pedidos_activos_por_mesa.get(m.id, 0),
                })

    context = {
        'caja_cerrada_jornada': caja_cerrada_jornada,
        "jornada_activa": jornada_activa,
        "caja_activa": None if pos_bloqueado else caja_activa,
        "puede_configurar_pin": perfil is not None,
        "resumen_caja": resumen_caja,
        "ventas_recientes": ventas_recientes,
        "punto_venta": local_operativo,
        "usuario": request.user,
        "hoy_str": hoy.strftime("%d/%m/%Y"),
        "ahora_hora_str": ahora_dt.strftime("%H:%M"),
        "en_horario": en_horario,
        "horario_oficial": "10:00 a 18:00",
        "pedidos_cajero_data": pedidos_cajero_data,
        "pedidos_cajero_json": json.dumps(pedidos_cajero_data),
        "kpi_en_desarrollo": kpi_en_desarrollo,
        "kpi_cocina": kpi_cocina,
        "kpi_barra": kpi_barra,
        "kpi_listos": kpi_listos,
        "mesas_salon_info": mesas_salon_info,
        "mesas_libres_count": mesas_libres_count,
        "mesas_ocupadas_count": mesas_ocupadas_count,
        "pos_bloqueado": pos_bloqueado,
    }

    context['ruta_monitor_pos'] = _ruta_monitor_pos(request)
    return render(request, 'ventas/cajero/vendedor.html', context)


@never_cache
@requiere_rol(['CAJERO', 'ADMINISTRADOR'])
def api_desbloquear_pin_pos(request):
    """Verifica, bloquea o configura en servidor el PIN operativo cifrado del cajero o su contraseña de turno."""
    if request.method != 'POST':
        return JsonResponse({'ok': False, 'error': 'Método no permitido.'}, status=405)

    perfil = getattr(request.user, 'perfil', None)
    if not perfil and not (request.user.is_superuser or request.user.is_staff):
        return JsonResponse({'ok': False, 'error': 'Perfil operativo no encontrado.'}, status=403)

    accion = (request.POST.get('accion') or 'desbloquear').strip().lower()
    if accion == 'bloquear':
        request.session['_safari_pos_bloqueado'] = True
        return JsonResponse({'ok': True, 'bloqueado': True, 'mensaje': 'Terminal de caja bloqueado en sesión.'})

    permitido_ip, retry_after, _ = verificar_rate_limit_ip(
        request,
        namespace='api_desbloquear_pin_pos',
        max_requests=8,
        window_seconds=60,
        key_extra=str(request.user.id),
    )
    if not permitido_ip:
        resp_429 = JsonResponse(
            {'ok': False, 'error': 'Demasiados intentos de desbloqueo. Espera unos segundos.'},
            status=429,
        )
        resp_429['Retry-After'] = str(retry_after)
        return resp_429

    if accion == 'configurar_pin':
        if not perfil:
            return JsonResponse(
                {'ok': False, 'error': 'No tienes un perfil de empleado asociado para configurar PIN numérico.'},
                status=403,
            )
        password = request.POST.get('password', '')
        nuevo_pin = (request.POST.get('nuevo_pin') or '').strip()
        if not password or not request.user.check_password(password):
            return JsonResponse({'ok': False, 'error': 'Contraseña actual incorrecta.'}, status=403)
        if not (len(nuevo_pin) == 4 and nuevo_pin.isascii() and nuevo_pin.isdigit()):
            return JsonResponse(
                {'ok': False, 'error': 'El PIN operativo debe tener exactamente 4 dígitos numéricos.'},
                status=400,
            )
        perfil.set_pin_operativo(nuevo_pin)
        return JsonResponse({'ok': True, 'mensaje': 'PIN operativo cifrado configurado correctamente.'})

    pin = (request.POST.get('pin') or '').strip()
    password = request.POST.get('password', '')

    if pin:
        if not (len(pin) == 4 and pin.isascii() and pin.isdigit()):
            return JsonResponse({'ok': False, 'error': 'El PIN debe tener 4 dígitos numéricos.'}, status=400)
        if not perfil or not perfil.pin_operativo_hash:
            return JsonResponse(
                {
                    'ok': False,
                    'error': 'Aún no has configurado un PIN cifrado. Usa "Configurar PIN" o desbloquea con tu contraseña de turno.',
                },
                status=403,
            )
        if not perfil.check_pin_operativo(pin):
            return JsonResponse({'ok': False, 'error': 'PIN operativo incorrecto.'}, status=403)
        request.session.pop('_safari_pos_bloqueado', None)
        return JsonResponse({'ok': True, 'bloqueado': False, 'mensaje': 'Terminal de caja desbloqueado exitosamente.'})

    if password:
        if not request.user.check_password(password):
            return JsonResponse({'ok': False, 'error': 'Contraseña de turno incorrecta.'}, status=403)
        request.session.pop('_safari_pos_bloqueado', None)
        return JsonResponse({'ok': True, 'bloqueado': False, 'mensaje': 'Terminal de caja desbloqueado exitosamente.'})

    return JsonResponse({'ok': False, 'error': 'Ingresa tu PIN operativo o contraseña de turno.'}, status=400)


def _parsear_monto_apertura_seguro(raw_val):
    """Valida monto de apertura finito en CLP [0..99999999.99]; vacío equivale a Decimal('0')."""
    txt = (raw_val or '').strip()
    if not txt:
        return Decimal('0'), None
    dec = _parsear_decimal_finito(txt)
    if dec is None or dec < Decimal('0') or dec > Decimal('99999999.99'):
        return None, "El monto de apertura debe ser un valor numérico finito entre $0 y $99.999.999 CLP."
    return dec, None


def _aplicar_traspaso_pendiente_cajero(user, punto_venta, monto_apertura):
    """Hereda el último [TRASPASO_PENDIENTE] cerrado del MISMO cajero y MISMO local cuando abre con $0."""
    if monto_apertura != Decimal('0') or not punto_venta:
        return None, Decimal('0')
    caja_pendiente = (
        Caja.objects.select_for_update()
        .filter(
            cajero=user,
            punto_venta=punto_venta,
            estado='CERRADA',
            total_efectivo_declarado__gt=0,
            observaciones__contains='[TRASPASO_PENDIENTE]',
        )
        .order_by('-fecha_hora_apertura', '-id')
        .first()
    )
    if not caja_pendiente:
        return None, Decimal('0')
    saldo_traspaso = Decimal(str(caja_pendiente.total_efectivo_declarado or 0))
    if saldo_traspaso <= Decimal('0'):
        return None, Decimal('0')
    caja_pendiente.observaciones = (caja_pendiente.observaciones or '').replace(
        '[TRASPASO_PENDIENTE]', '[TRASPASO_APLICADO]'
    )
    caja_pendiente.save(update_fields=['observaciones'])
    return caja_pendiente, saldo_traspaso


@requiere_rol(['CAJERO', 'ADMINISTRADOR'])
def abrir_jornada(request):
    """
    RF02: El primer cajero (o administrador) abre la jornada diaria de operaciones del parque.
    Simultáneamente se inicializa la caja individual del primer cajero (RF03).
    """
    if request.method == 'POST':
        perfil = getattr(request.user, 'perfil', None)
        if not perfil or not perfil.punto_venta_actual:
            messages.error(request, "No tienes un Punto de Venta asignado a tu perfil. Solicita al Administrador que te asigne un puesto de trabajo antes de abrir la jornada y la caja.")
            return redirect(_ruta_monitor_pos(request))

        monto_apertura, err_monto = _parsear_monto_apertura_seguro(request.POST.get('monto_apertura', ''))
        if err_monto:
            messages.error(request, err_monto)
            return redirect(_ruta_monitor_pos(request))

        try:
            with transaction.atomic():
                hoy = timezone.localdate()
                jornada_activa = Jornada.objects.select_for_update().filter(estado='ABIERTA', fecha=hoy).first()
                if jornada_activa:
                    messages.info(request, f"Ya existe una jornada operativa abierta hoy (Jornada #{jornada_activa.id}). Te incorporas a ella.")
                    return redirect(_ruta_monitor_pos(request))

                observaciones = limpiar_texto_seguro(request.POST.get('observaciones', ''), max_length=200)

                # Protección integral de contingencia: cierra jornadas/cajas/cuentas/pedidos/mesas pendientes de días previos
                proteger_contingencia_operativa(usuario=request.user, forzar=True)
                Mesa.objects.filter(estado='OCUPADA').exclude(
                    id__in=Venta.objects.filter(estado='ABIERTA', mesa__isnull=False).values_list('mesa_id', flat=True)
                ).update(estado='HABILITADA', fecha_ocupacion=None, mesero_asignado=None, comensales_actuales=0)

                # Recuperación de saldo protegido del mismo cajero si abre con fondo $0
                contingencia_msg = ""
                caja_pendiente, saldo_traspaso = _aplicar_traspaso_pendiente_cajero(
                    request.user, perfil.punto_venta_actual, monto_apertura
                )
                if caja_pendiente:
                    monto_apertura = saldo_traspaso
                    observaciones = f"Fondo traspasado por contingencia eléctrica previa: ${int(saldo_traspaso):,} CLP (Caja #{caja_pendiente.id})"
                    contingencia_msg = f" ⚡ Contingencia por corte de energía resuelta: Se traspasó el saldo en efectivo de ${int(saldo_traspaso):,} CLP de la jornada anterior como fondo inicial."

                # Crear la Jornada diaria oficial de hoy
                nueva_jornada = Jornada.objects.create(
                    usuario_apertura=request.user,
                    estado='ABIERTA',
                    observaciones=observaciones or f"Apertura de jornada por cajero {request.user.get_full_name() or request.user.username}"
                )

                # Crear la caja individual para este cajero (RF03)
                punto_venta = perfil.punto_venta_actual
                nombre_caja = f"Caja {punto_venta.nombre.split()[0]} - {request.user.first_name or request.user.username}"
                monto_entero = int(monto_apertura.quantize(Decimal('1'), rounding=ROUND_HALF_UP))
                obs_caja = f"Apertura inicial con fondo: ${monto_entero:,}" if monto_apertura > 0 else "Apertura inicial sin fondo"

                nueva_caja, _ = Caja.objects.get_or_create(
                    jornada=nueva_jornada,
                    cajero=request.user,
                    defaults={
                        "nombre": nombre_caja,
                        "punto_venta": punto_venta,
                        "monto_apertura": monto_apertura,
                        "estado": 'ABIERTA',
                        "observaciones": obs_caja
                    }
                )
        except IntegrityError:
            hoy = timezone.localdate()
            jornada_activa = Jornada.objects.filter(estado='ABIERTA', fecha=hoy).first()
            if jornada_activa:
                messages.info(request, f"Ya existe una jornada operativa abierta hoy (Jornada #{jornada_activa.id}). Te incorporas a ella.")
                return redirect(_ruta_monitor_pos(request))
            raise

        fondo_txt = f" con fondo inicial de ${int(monto_apertura.quantize(Decimal('1'), rounding=ROUND_HALF_UP)):,}" if monto_apertura > 0 else ""
        messages.success(request, f"¡Jornada #{nueva_jornada.id} abierta con éxito! Tu {nueva_caja.nombre} quedó habilitada{fondo_txt}.{contingencia_msg}")
        return redirect(_ruta_monitor_pos(request))

    return redirect(_ruta_monitor_pos(request))


@requiere_rol(['CAJERO', 'ADMINISTRADOR'])
def abrir_caja(request):
    """
    RF03: Cada cajero que ingresa a una jornada abierta habilita su propia caja individual.
    Si ya posee una caja abierta en esta jornada, la reutiliza y no crea duplicados.
    """
    if request.method == 'POST':
        perfil = getattr(request.user, 'perfil', None)
        if not perfil or not perfil.punto_venta_actual:
            messages.error(request, "No tienes un Punto de Venta asignado a tu perfil. Solicita al Administrador que te asigne un puesto de trabajo antes de abrir la caja.")
            return redirect(_ruta_monitor_pos(request))

        monto_apertura, err_monto = _parsear_monto_apertura_seguro(request.POST.get('monto_apertura', ''))
        if err_monto:
            messages.error(request, err_monto)
            return redirect(_ruta_monitor_pos(request))

        proteger_contingencia_operativa(usuario=request.user)
        with transaction.atomic():
            hoy = timezone.localdate()
            jornada_activa = Jornada.objects.select_for_update().filter(estado='ABIERTA', fecha=hoy).first()
            if not jornada_activa:
                messages.error(request, "No existe una jornada abierta para el día de hoy. Debe realizarse la apertura de jornada primero.")
                return redirect(_ruta_monitor_pos(request))

            # Reutilizar caja si ya existe una abierta para este cajero en esta jornada
            caja_existente = Caja.objects.select_for_update().filter(
                jornada=jornada_activa,
                cajero=request.user
            ).first()

            if caja_existente and caja_existente.estado != 'ABIERTA':
                messages.warning(request, "No puedes abrir una nueva caja en esta jornada. Solicita al Administrador que revise y valide el cierre anterior. Solo se permite una caja por cajero y jornada.")
                return redirect(_ruta_monitor_pos(request))

            if caja_existente:
                messages.info(request, f"Ya tienes una caja activa en esta jornada ({caja_existente.nombre}). Continuando turno.")
                return redirect(_ruta_monitor_pos(request))

            punto_venta = perfil.punto_venta_actual
            obs_post = limpiar_texto_seguro(request.POST.get('observaciones', ''), max_length=200)
            caja_pend, saldo_trasp = _aplicar_traspaso_pendiente_cajero(
                request.user, punto_venta, monto_apertura
            )
            if caja_pend:
                monto_apertura = saldo_trasp
                if not obs_post:
                    obs_post = f"Fondo traspasado por contingencia previa: ${int(saldo_trasp):,} CLP (Caja #{caja_pend.id})"

            nombre_caja = f"Caja {punto_venta.nombre.split()[0]} - {request.user.first_name or request.user.username}"
            monto_entero = int(monto_apertura.quantize(Decimal('1'), rounding=ROUND_HALF_UP))
            observaciones = obs_post or (f"Fondo inicial: ${monto_entero:,}" if monto_apertura > 0 else "Sin fondo inicial")

            nueva_caja, creada = Caja.objects.get_or_create(
                jornada=jornada_activa,
                cajero=request.user,
                defaults={
                    "nombre": nombre_caja,
                    "punto_venta": punto_venta,
                    "monto_apertura": monto_apertura,
                    "estado": 'ABIERTA',
                    "observaciones": observaciones
                }
            )

        if creada:
            fondo_txt = f" con fondo inicial de ${int(monto_apertura.quantize(Decimal('1'), rounding=ROUND_HALF_UP)):,}" if monto_apertura > 0 else ""
            messages.success(request, f"¡Tu {nueva_caja.nombre} ha sido habilitada en la Jornada #{jornada_activa.id}{fondo_txt}!")
        elif nueva_caja.estado == 'ABIERTA':
            messages.info(request, f"Ya tienes tu {nueva_caja.nombre} habilitada en la Jornada #{jornada_activa.id}.")
        else:
            messages.warning(request, "No se abrió una nueva caja: el Administrador debe revisar y validar el cierre anterior. Solo se permite una caja por cajero y jornada.")
        return redirect(_ruta_monitor_pos(request))

    return redirect(_ruta_monitor_pos(request))





@requiere_rol(['CAJERO', 'ADMINISTRADOR'])

def cerrar_caja(request):

    """

    Subproceso de Cuadratura y Arqueo al Cerrar Caja (Semana 12).

    Desglose obligatorio de billetes ($20.000, $10.000, $5.000, $2.000, $1.000)

    y monedas ($500, $100, $50, $10, $5, $1) según pauta y Ley N° 20.956.

    """

    if request.method == 'POST':

        caja_id = request.POST.get('caja_id')

        if (not caja_id or not caja_id.isascii() or not caja_id.isdigit()
                or len(caja_id) > 19 or not 0 < int(caja_id) <= 9223372036854775807):
            messages.error(request, "Debes indicar una caja válida para realizar el cierre.")
            return redirect(_ruta_monitor_pos(request))



        with transaction.atomic():

            # Serializar cierres simultáneos y nuevas rondas en el mismo orden Jornada -> Caja.
            jornada_id = get_object_or_404(Caja.objects.only('jornada_id'), id=caja_id).jornada_id
            Jornada.objects.select_for_update().get(pk=jornada_id)
            caja = get_object_or_404(Caja.objects.select_for_update(), id=caja_id, jornada_id=jornada_id)



            # Validación de permisos: cajero asignado o administrador

            es_admin = request.user.is_staff or request.user.is_superuser or (

                hasattr(request.user, 'perfil') and request.user.perfil.rol == 'ADMINISTRADOR'

            )

            if caja.cajero != request.user and not es_admin:

                messages.error(request, "No tienes permisos para cerrar la caja de otro colaborador.")

                return redirect(_ruta_monitor_pos(request))



            if caja.estado == 'CERRADA':

                messages.warning(request, f"La {caja.nombre} ya se encuentra cerrada.")

                return redirect(_ruta_monitor_pos(request))

            otra_caja_abierta = Caja.objects.select_for_update().filter(
                punto_venta=caja.punto_venta,
                jornada=caja.jornada,
                estado='ABIERTA',
            ).exclude(pk=caja.pk).order_by('id').first()
            hay_otra_caja_abierta = otra_caja_abierta is not None
            if not hay_otra_caja_abierta:
                hay_cuentas_abiertas = Venta.objects.filter(
                    punto_venta=caja.punto_venta,
                    estado='ABIERTA',
                ).filter(Q(caja=caja) | Q(caja__jornada=caja.jornada)).exists()
                hay_mesas_ocupadas = Mesa.objects.filter(punto_venta=caja.punto_venta, estado='OCUPADA').exists()
                if hay_cuentas_abiertas or hay_mesas_ocupadas:
                    messages.error(
                        request,
                        "No puedes cerrar la única caja abierta del local mientras existan cuentas abiertas o mesas ocupadas en atención. "
                        "Cobra o anula las cuentas pendientes y libera las mesas antes de cerrar caja.",
                    )
                    return redirect(_ruta_monitor_pos(request))



            # El servidor valida los mismos enteros y límites del formulario.
            campos_arqueo = (
                'billetes_20000', 'billetes_10000', 'billetes_5000',
                'billetes_2000', 'billetes_1000', 'monedas_500',
                'monedas_100', 'monedas_50', 'monedas_10', 'monedas_5', 'monedas_1',
            )
            cantidades = {}
            for campo in campos_arqueo:
                raw = request.POST.get(campo, '').strip() or '0'
                if not raw.isascii() or not raw.isdigit() or len(raw) > 4:
                    messages.error(request, "Las cantidades del arqueo deben ser enteros entre 0 y 9.999. Revisa el desglose antes de cerrar.")
                    return redirect(_ruta_monitor_pos(request))
                cantidades[campo] = int(raw)
            for campo, cantidad in cantidades.items():
                setattr(caja, campo, cantidad)
            if caja.calcular_total_arqueo() > Decimal('99999999.99'):
                messages.error(request, "El efectivo contado no puede superar $99.999.999. Revisa las cantidades antes de cerrar.")
                return redirect(_ruta_monitor_pos(request))

            if otra_caja_abierta:
                ventas_abiertas_ids = list(
                    Venta.objects.select_for_update()
                    .filter(caja=caja, estado='ABIERTA')
                    .order_by('id')
                    .values_list('id', flat=True)
                )
                if ventas_abiertas_ids:
                    Venta.objects.filter(id__in=ventas_abiertas_ids).update(caja=otra_caja_abierta)

            obs_cierre = limpiar_texto_seguro(request.POST.get('observaciones_cierre', ''), max_length=200)

            if obs_cierre:

                caja.observaciones = (caja.observaciones or '') + f"\n[Cierre por {request.user.username}]: {obs_cierre}"



            # Resumen financiero y comparación de cuadratura

            from ventas.utils import calcular_resumen_caja

            resumen = calcular_resumen_caja(caja)



            total_contado = caja.calcular_total_arqueo()

            total_esperado = resumen['total_efectivo_esperado']

            diferencia = Decimal(str(total_contado)) - total_esperado



            caja.total_efectivo_declarado = Decimal(str(total_contado))

            caja.total_efectivo_esperado = total_esperado

            caja.diferencia_cuadre = diferencia

            caja.monto_cierre = Decimal(str(total_contado))

            caja.fecha_hora_cierre = timezone.now()

            caja.estado = 'CERRADA'



            if diferencia == 0:

                caja.estado_cuadre = 'CUADRADA'

                msg_estado = "Cuadratura Exacta (Sin diferencias)"

                msg_func = messages.success

            elif diferencia > 0:

                caja.estado_cuadre = 'SOBRANTE'

                msg_estado = f"Sobrante de caja: +${int(diferencia):,} CLP".replace(',', '.')

                msg_func = messages.warning

            else:

                caja.estado_cuadre = 'FALTANTE'

                msg_estado = f"Faltante de caja: -${int(abs(diferencia)):,} CLP".replace(',', '.')

                msg_func = messages.error



            caja.save()



        msg_func(

            request,

            f"✅ ¡{caja.nombre} cerrada y arqueada exitosamente! "

            f"Efectivo contado: ${int(total_contado):,} CLP | "

            f"Esperado: ${int(total_esperado):,} CLP | "

            f"Resultado: {msg_estado}."

        )



        origen = request.POST.get('origen_redirect', '')

        if origen == 'administrador_local' and caja.punto_venta:

            return redirect('administrador_local', local_id=caja.punto_venta.id)

        elif origen == 'administrador':

            return redirect('administrador')

        return redirect(_ruta_monitor_pos(request))



    return redirect(_ruta_monitor_pos(request))





@requiere_rol(['ADMINISTRADOR'])

def cerrar_jornada(request):

    """

    Cierre de Jornada Operativa Diaria (Semana 12).

    Permite al supervisor/administrador finalizar la jornada diaria

    validando que todas las cajas del día estén cerradas y cuadradas.

    """

    if request.method == 'POST':

        jornada_id = request.POST.get('jornada_id')

        if not jornada_id:

            messages.error(request, "No se especificó la jornada a cerrar.")

            return redirect('administrador')



        jornada = get_object_or_404(Jornada, id=jornada_id)



        es_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

        if jornada.estado == 'CERRADA':
            msg = f"La Jornada #{jornada.id} ya se encuentra cerrada."
            if es_ajax:
                return JsonResponse({'ok': False, 'error': msg}, status=409)
            messages.warning(request, msg)
            return redirect('administrador')

        # Verificar si quedan cajas abiertas asociadas a esta jornada
        cajas_abiertas_list = list(jornada.cajas.filter(estado='ABIERTA'))
        forzar = request.POST.get('forzar_cierre') == '1'

        if cajas_abiertas_list and not forzar:
            nombres = ", ".join([c.nombre for c in cajas_abiertas_list])
            msg = (
                f"No es posible cerrar la jornada porque aún hay {len(cajas_abiertas_list)} caja(s) abierta(s): {nombres}. "
                f"Todas las cajas deben cerrarse y arquearse antes del cierre de jornada."
            )
            if es_ajax:
                return JsonResponse({'ok': False, 'error': msg}, status=400)
            messages.error(request, msg)
            return redirect('administrador')



        # Auditoría Forense Obligatoria si se fuerza el cierre con cajas abiertas

        if cajas_abiertas_list and forzar:

            nombres = ", ".join([c.nombre for c in cajas_abiertas_list])

            pv_ref = cajas_abiertas_list[0].punto_venta if cajas_abiertas_list[0].punto_venta else PuntoVenta.objects.first()

            AlertaTraslado.objects.create(

                empleado=request.user,

                punto_venta_origen=pv_ref,

                punto_venta_destino=pv_ref,

                autorizado_por=request.user,

                motivo=f"[ALERTA AUDITORÍA: CIERRE FORZADO DE JORNADA #{jornada.id}] Cajas forzadas sin arquear: {nombres}. Requiere arqueo físico urgente por supervisión."[:255]

            )



        obs = limpiar_texto_seguro(request.POST.get('observaciones_cierre', ''), max_length=200)

        if obs:

            jornada.observaciones = (jornada.observaciones or '') + f"\n[Cierre Jornada por {request.user.username}]: {obs}"



        # Cerrar y proteger cajas remanentes, cuentas sin cobrar, pedidos en cola y mesas al finalizar jornada

        cerrar_operaciones_de_jornada(

            jornada,

            usuario=request.user,

            motivo=obs or 'cierre oficial de jornada por supervisión'

        )



        jornada.estado = 'CERRADA'

        jornada.fecha_hora_cierre = timezone.now()

        jornada.usuario_cierre = request.user

        jornada.save()



        msg_ok = f"Jornada #{jornada.id} ({jornada.fecha.strftime('%d/%m/%Y')}) cerrada oficialmente con éxito por supervisión."
        if es_ajax:
            return JsonResponse({'ok': True, 'mensaje': msg_ok, 'jornada_id': jornada.id})

        messages.success(
            request,
            f"🔒 ¡{msg_ok}!"
        )
        return redirect('administrador')



    return redirect('administrador')





@never_cache
@requiere_rol(['CAJERO', 'ADMINISTRADOR'])

def crear_ticket(request):

    """Terminal POS de venta rápida y cobro con soporte para Precios Especiales y Convenios (RF07)"""

    proteger_contingencia_operativa(usuario=request.user)

    hoy = timezone.localdate()

    ahora_dt = timezone.localtime()

    ahora_hora = ahora_dt.time()

    hora_apertura = datetime.time(10, 0)

    hora_cierre = datetime.time(18, 0)

    en_horario = (hora_apertura <= ahora_hora < hora_cierre)



    jornada_activa = Jornada.objects.select_related('usuario_apertura').filter(estado='ABIERTA', fecha=hoy).first()

    caja_activa = None

    if jornada_activa:

        caja_activa = Caja.objects.select_related('punto_venta', 'cajero').filter(

            jornada=jornada_activa,

            cajero=request.user,

            estado='ABIERTA'

        ).first()



    if not jornada_activa or not caja_activa:

        if request.method == 'POST' and (request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', '')):

            return JsonResponse({'ok': False, 'error': 'Debes tener jornada y caja individual abierta antes de emitir tickets.'}, status=400)

        messages.warning(request, "Debes tener tu jornada del día y caja individual abierta antes de emitir tickets.")

        return redirect(_ruta_monitor_pos(request))



    # El catálogo debe corresponder al mismo local que se valida al cobrar.
    punto_venta = caja_activa.punto_venta

    # Procesar Venta POS real (RF07)

    if request.method == 'POST':

        items_raw = request.POST.get('items_json', '[]')

        metodo_pago = request.POST.get('metodo_pago', 'EFECTIVO').upper()

        if metodo_pago not in ['EFECTIVO', 'DEBITO', 'CREDITO', 'TRANSFERENCIA']:

            metodo_pago = 'EFECTIVO'



        try:

            items_lista = json.loads(items_raw)

        except Exception:

            items_lista = []

        if not isinstance(items_lista, list) or not all(isinstance(it, dict) for it in items_lista):
            items_lista = []



        if not items_lista:

            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                return JsonResponse({'ok': False, 'error': 'El pedido no contiene ítems para procesar.'}, status=400)

            messages.warning(request, "El pedido no contiene ítems para procesar.")

            return redirect('crear_ticket')



        tickets_pendientes_tcp = []
        respuesta_post_tx = None

        with transaction.atomic():

            caja = Caja.objects.select_for_update().filter(id=caja_activa.id).first()

            if not caja or caja.estado != 'ABIERTA':

                if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                    return JsonResponse({'ok': False, 'error': 'La caja individual no se encuentra abierta.'}, status=400)

                messages.error(request, "Tu caja individual no se encuentra abierta.")

                return redirect(_ruta_monitor_pos(request))



            lineas_calculadas = []

            subtotal_bruto = Decimal('0')



            for it in items_lista:

                p_id = it.get('producto_id') or it.get('id')

                p_nom = it.get('nombre')

                p_cant = it.get('cantidad', 1)

                p_peso_gramos = it.get('peso_gramos')

                p_precio_solicitado = it.get('precio_especial')

                p_conv_id = it.get('convenio_id')

                p_motivo = (it.get('motivo_precio_especial') or it.get('motivo') or '').strip()



                prod = None

                if p_id:

                    prod = Producto.objects.select_for_update().filter(id=p_id).first()

                if not prod and p_nom:

                    prod = Producto.objects.select_for_update().filter(nombre=p_nom).first()



                if not prod:

                    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                        return JsonResponse({'ok': False, 'error': f"El producto '{p_nom or p_id}' no existe en la base de datos."}, status=400)

                    messages.error(request, f"El producto '{p_nom or p_id}' no existe en el catálogo.")

                    return redirect('crear_ticket')



                # RF15: Validación estricta de disponibilidad del producto en el punto de venta de la caja

                pv_caja = caja.punto_venta if caja else punto_venta

                try:

                    validar_disponibilidad_producto(prod, pv_caja)

                except ValidationError as ve:

                    err_msg = ve.message if hasattr(ve, 'message') else str(ve)

                    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                        return JsonResponse({'ok': False, 'error': err_msg}, status=400)

                    messages.error(request, err_msg)

                    return redirect('crear_ticket')



                precio_req_val = None

                if p_precio_solicitado is not None and p_peso_gramos in (None, ''):

                    try:

                        p_dec = Decimal(str(p_precio_solicitado))

                        if p_dec != prod.precio_base:

                            precio_req_val = p_dec

                    except Exception:

                        pass



                if precio_req_val is not None and not p_motivo:

                    err_msg = "Debes especificar un motivo explícito para aplicar un precio especial manual."

                    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                        return JsonResponse({'ok': False, 'error': err_msg}, status=400)

                    messages.error(request, err_msg)

                    return redirect('crear_ticket')



                try:

                    calc = validar_y_calcular_precio_linea(

                        producto=prod,

                        cantidad=p_cant,

                        precio_solicitado=precio_req_val,

                        convenio_id=p_conv_id,

                        usuario=request.user,

                        motivo=p_motivo,

                        permite_manual=bool(precio_req_val is not None and p_motivo),

                        peso_gramos=p_peso_gramos,

                    )

                except Exception as ve:

                    err_msg = ve.message if hasattr(ve, 'message') else str(ve)

                    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                        return JsonResponse({'ok': False, 'error': err_msg}, status=400)

                    messages.error(request, f"Error en precio: {err_msg}")

                    return redirect('crear_ticket')



                subtotal_bruto += calc['subtotal']

                nota_item_pos = str(it.get('nota', '') or '').replace('\x00', '').strip()[:100]

                lineas_calculadas.append((prod, calc, nota_item_pos))



            modalidad = request.POST.get('modalidad', 'VENTA_RAPIDA').upper()
            if modalidad not in ['VENTA_RAPIDA', 'MESA', 'MOSTRADOR']:
                modalidad = 'VENTA_RAPIDA'
            mesa_id = request.POST.get('mesa_id')
            modo_cuenta = request.POST.get('modo_cuenta', 'PAGADA').upper()
            if modo_cuenta not in ['PAGADA', 'ABIERTA']:
                modo_cuenta = 'PAGADA'

            mesa_obj = None
            es_ajax_req = request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', '')
            if modalidad == 'MESA':
                if not mesa_id or not (str(mesa_id).strip().isascii() and str(mesa_id).strip().isdigit()) or int(mesa_id) <= 0:
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': 'Debe seleccionar una mesa válida para atención en salón (RF11.1).'}, status=400)
                    messages.error(request, 'Debe seleccionar una mesa válida para atención en salón.')
                    return redirect('crear_ticket')

                mesa_obj = Mesa.objects.select_for_update().filter(id=int(mesa_id), punto_venta=caja.punto_venta).first()
                if not mesa_obj:
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': 'La mesa seleccionada no existe o no pertenece a este local.'}, status=400)
                    messages.error(request, 'La mesa seleccionada no pertenece a este local.')
                    return redirect('crear_ticket')

                if mesa_obj.estado == 'INACTIVA':
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': f"La mesa {mesa_obj.identificador} se encuentra inactiva o en mantenimiento."}, status=400)
                    messages.error(request, f"La mesa {mesa_obj.identificador} se encuentra inactiva o en mantenimiento.")
                    return redirect('crear_ticket')

                if mesa_obj.estado == 'RESERVADA' and request.POST.get('confirmar_reserva') not in ('1', 'true', 'True', 'on'):
                    err_res = f"La mesa {mesa_obj.identificador} está RESERVADA. Confirma antes de ocuparla."
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': err_res}, status=400)
                    messages.warning(request, err_res)
                    return redirect('crear_ticket')

                if modo_cuenta == 'PAGADA' and Venta.objects.select_for_update().filter(mesa=mesa_obj, estado='ABIERTA').exists():
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': f"La mesa {mesa_obj.identificador} ya tiene una cuenta abierta en salón."}, status=400)
                    messages.error(request, f"La mesa {mesa_obj.identificador} ya tiene una cuenta abierta en salón.")
                    return redirect('crear_ticket')

            try:
                modalidad, mesa_obj = validar_modalidad_operativa(modalidad, mesa=mesa_obj, punto_venta=caja.punto_venta)
            except ValidationError as exc:
                err_mod = exc.messages[0]
                if es_ajax_req:
                    return JsonResponse({'ok': False, 'error': err_mod}, status=400)
                messages.error(request, err_mod)
                return redirect('crear_ticket')

            if modalidad != 'MESA':
                modo_cuenta = 'PAGADA'



            # Validación y cálculo servidor-autoritativo de convenio QR Huésped / Cabaña (HMAC-SHA256 + select_for_update)

            conv_huesped_aplicar = None

            monto_bonificado_dec = Decimal('0')

            codigo_conv_raw = limpiar_texto_seguro(

                request.POST.get('codigo_convenio') or request.POST.get('codigo_qr') or '',

                max_length=120

            )

            if codigo_conv_raw:

                if ':' in codigo_conv_raw:

                    partes_conv = codigo_conv_raw.split(':', 1)

                    codigo_conv = partes_conv[0].strip()

                    firma_conv = partes_conv[1].strip()

                else:

                    codigo_conv = codigo_conv_raw

                    firma_conv = limpiar_texto_seguro(

                        request.POST.get('firma_convenio') or request.POST.get('firma') or '',

                        max_length=64

                    )

                conv_obj = ConvenioHuesped.objects.select_for_update().filter(codigo_qr__iexact=codigo_conv).first() if codigo_conv else None
                if not conv_obj:
                    return JsonResponse({'ok': False, 'error': 'El código de convenio de huésped no existe.'}, status=400)

                from ventas.utils import verificar_firma_qr_convenio

                if not firma_conv or not verificar_firma_qr_convenio(conv_obj.codigo_qr, firma_conv):

                    err_hmac = 'Firma criptográfica HMAC-SHA256 del convenio QR faltante o inválida.'

                    if es_ajax_req:

                        return JsonResponse({'ok': False, 'tampered': True, 'error': err_hmac}, status=403)

                    messages.error(request, err_hmac)

                    return redirect('crear_ticket')

                if not conv_obj.puede_consumir_hoy():

                    err_lim = 'El convenio de cabaña no está vigente hoy o alcanzó su límite diario.'

                    if es_ajax_req:

                        return JsonResponse({'ok': False, 'error': err_lim}, status=400)

                    messages.error(request, err_lim)

                    return redirect('crear_ticket')

                if conv_obj.tipo_beneficio == 'DESAYUNO_INCLUIDO':

                    monto_bonificado_dec = subtotal_bruto

                elif conv_obj.tipo_beneficio == 'DESCUENTO_PORCENTAJE':

                    pct_desc = max(Decimal('0'), min(Decimal('100'), Decimal(str(conv_obj.valor_descuento or 0))))

                    monto_bonificado_dec = Decimal(str(int(round(subtotal_bruto * pct_desc / Decimal('100')))))

                elif conv_obj.tipo_beneficio == 'DESCUENTO_MONTO':

                    monto_bonificado_dec = min(subtotal_bruto, max(Decimal('0'), Decimal(str(conv_obj.valor_descuento or 0))))

                conv_huesped_aplicar = conv_obj

            # Tarifa Descuento Funcionario 50% en Caja (reemplaza Fiado con pago inmediato + tope diario + anti-autoaprobación)
            es_desc_funcionario = request.POST.get('descuento_funcionario') in ['1', 'true', 'True', 'on']
            funcionario_id_raw = (request.POST.get('funcionario_id') or '').strip()
            monto_desc_func_dec = Decimal('0')

            if es_desc_funcionario:
                config_trab = ConfiguracionBeneficioTrabajador.obtener_vigente()
                pct_trab_global = Decimal(config_trab.porcentaje_descuento or 0)
                tope_diario_trab = int(config_trab.tope_diario_pedidos or TOPE_DIARIO_DESCUENTO_FUNCIONARIO)

                if codigo_conv_raw or any(it.get('convenio_id') for it in items_lista):
                    err_df = "El Descuento Funcionario no es acumulable con convenios."
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': err_df}, status=400)
                    messages.error(request, err_df)
                    return redirect('crear_ticket')
                if modalidad == 'MESA' and modo_cuenta == 'ABIERTA':
                    err_df = "El Descuento Funcionario requiere pago inmediato en caja (sin cuentas abiertas ni fiado)."
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': err_df}, status=400)
                    messages.error(request, err_df)
                    return redirect('crear_ticket')
                if not funcionario_id_raw.isdigit() or int(funcionario_id_raw) <= 0:
                    err_df = "Debes seleccionar un colaborador activo para aplicar el Descuento Funcionario."
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': err_df}, status=400)
                    messages.error(request, err_df)
                    return redirect('crear_ticket')

                funcionario_benef = User.objects.select_for_update().select_related('perfil').filter(
                    pk=int(funcionario_id_raw)
                ).first()
                perfil_func = getattr(funcionario_benef, 'perfil', None) if funcionario_benef else None
                if not funcionario_benef or not funcionario_benef.is_active or not perfil_func or not perfil_func.activo:
                    err_df = "El colaborador seleccionado no existe o está inactivo."
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': err_df}, status=400)
                    messages.error(request, err_df)
                    return redirect('crear_ticket')

                autorizador_func = request.user
                es_admin_operador = request.user.is_superuser or obtener_rol_usuario(request.user) == 'ADMINISTRADOR'
                if funcionario_benef.id == request.user.id and not es_admin_operador:
                    sup_u = limpiar_texto_seguro(request.POST.get('supervisor_username', ''), max_length=50)
                    sup_p = (request.POST.get('supervisor_password', '') or '')[:50]
                    sup_ok, err_sup = _autenticar_supervisor_autorizado(
                        request,
                        sup_u,
                        sup_p,
                        namespace='desc_func_sup',
                        accion_label='aplicar tu propio Descuento Funcionario',
                    )
                    if not sup_ok:
                        if es_ajax_req:
                            return JsonResponse({'ok': False, 'error': err_sup}, status=403)
                        messages.error(request, err_sup)
                        return redirect('crear_ticket')
                    autorizador_func = sup_ok

                tz_local = timezone.get_current_timezone()
                hoy_loc = timezone.localdate()
                inicio_hoy = timezone.make_aware(datetime.datetime.combine(hoy_loc, datetime.time.min), tz_local)
                fin_hoy = inicio_hoy + datetime.timedelta(days=1)
                tag_func = f"[DESC_FUNCIONARIO:uid={funcionario_benef.id}]"
                usos_hoy = (
                    RegistroPrecioEspecial.objects.filter(
                        motivo__contains=tag_func,
                        venta__fecha_hora__gte=inicio_hoy,
                        venta__fecha_hora__lt=fin_hoy,
                    )
                    .exclude(venta__estado='ANULADA')
                    .values('venta_id')
                    .distinct()
                    .count()
                )
                if usos_hoy >= tope_diario_trab:
                    nombre_func = funcionario_benef.get_full_name() or funcionario_benef.username
                    err_tope = f"{nombre_func} ya alcanzó el tope diario de {tope_diario_trab} pedido(s) con Descuento Funcionario."
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': err_tope}, status=400)
                    messages.error(request, err_tope)
                    return redirect('crear_ticket')

                nombre_func = funcionario_benef.get_full_name() or funcionario_benef.username
                subtotal_base_lista = Decimal('0')
                subtotal_bruto = Decimal('0')
                algun_item_beneficiado = False
                for prod, calc, _nota in lineas_calculadas:
                    cant_dec = Decimal(str(calc['cantidad']))
                    motivo_previo = str(calc.get('motivo') or '')
                    es_balanza = motivo_previo.startswith('Balanza:')
                    # Para balanza, precio_original es tarifa/kg y precio_aplicado ya contiene el monto pesado real.
                    base_unit = Decimal(str(calc['precio_aplicado'])) if es_balanza else Decimal(str(prod.precio_base))
                    base_sub = (base_unit * cant_dec).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                    nuevo_unit, nuevo_sub, aplico_desc = prod.calcular_tarifa_trabajador(
                        base_unit,
                        base_sub,
                        cant_dec,
                        pct_global=pct_trab_global,
                        es_balanza=es_balanza,
                    )
                    if aplico_desc:
                        algun_item_beneficiado = True
                        modo_prod = (prod.modo_descuento_trabajador or 'GLOBAL').upper()
                        if modo_prod == 'PRECIO_FIJO' and prod.precio_trabajador_fijo is not None:
                            etiqueta_tarifa = (
                                f"Tarifa Balanza ${int(prod.precio_trabajador_fijo):,}/kg"
                                if es_balanza
                                else f"Tarifa Fija ${int(nuevo_unit):,}"
                            )
                        elif modo_prod == 'PORCENTAJE':
                            etiqueta_tarifa = f"Desc. Trabajador {int(prod.descuento_trabajador_pct or 0)}%"
                        else:
                            etiqueta_tarifa = f"Desc. Trabajador {int(pct_trab_global)}%"
                        motivo_linea = (
                            f"{tag_func} {motivo_previo} | {etiqueta_tarifa} ({nombre_func})"
                            if es_balanza
                            else f"{tag_func} {etiqueta_tarifa} ({nombre_func})"
                        )[:200]
                        calc['precio_original'] = base_unit
                        calc['precio_aplicado'] = nuevo_unit
                        calc['descuento_unitario'] = max(Decimal('0'), base_unit - nuevo_unit)
                        calc['subtotal'] = nuevo_sub
                        calc['es_precio_especial'] = True
                        calc['convenio_obj'] = None
                        calc['motivo'] = motivo_linea
                        calc['autorizado_por'] = autorizador_func
                    else:
                        # Producto excluido (100% público) o tarifa >= precio público; no apila oferta ni genera desc $0.
                        calc['precio_original'] = base_unit
                        calc['precio_aplicado'] = base_unit
                        calc['descuento_unitario'] = Decimal('0')
                        calc['subtotal'] = base_sub
                        calc['es_precio_especial'] = False
                        calc['convenio_obj'] = None
                        calc['motivo'] = motivo_previo if es_balanza else None
                        calc['autorizado_por'] = None
                    subtotal_base_lista += base_sub
                    subtotal_bruto += calc['subtotal']

                if not algun_item_beneficiado:
                    err_excl = "Ninguno de los productos del pedido tiene Descuento Trabajador habilitado."
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': err_excl}, status=400)
                    messages.error(request, err_excl)
                    return redirect('crear_ticket')

                monto_desc_func_dec = max(Decimal('0'), subtotal_base_lista - subtotal_bruto)

            subtotal_efectivo = max(Decimal('0'), subtotal_bruto - monto_bonificado_dec)

            # Descuento comercial por Medio de Pago (Tarjeta Débito, Crédito, Banco) o Campaña de Temporada
            descuento_medio_pago = Decimal('0')
            campana_promo_aplicada = None
            if not es_desc_funcionario:
                items_campana = [
                    {'producto': p, 'subtotal': calc['subtotal'], 'cantidad': calc['cantidad']}
                    for p, calc, _ in lineas_calculadas
                ]
                for camp in OfertaTemporada.objects.select_for_update().filter(activa=True):
                    if camp.es_vigente():
                        # Al enviar una ronda aún no existe un pago confirmado.
                        if camp.medio_pago_requerido == 'TODOS' or (
                            modo_cuenta == 'PAGADA' and camp.medio_pago_requerido == metodo_pago
                        ):
                            desc_cand = camp.calcular_descuento(subtotal_efectivo, medio_pago=metodo_pago, items=items_campana)
                            if desc_cand > descuento_medio_pago:
                                descuento_medio_pago = desc_cand
                                campana_promo_aplicada = camp

            if descuento_medio_pago > Decimal('0'):
                subtotal_efectivo = max(Decimal('0'), subtotal_efectivo - descuento_medio_pago)
                if campana_promo_aplicada:
                    OfertaTemporada.objects.filter(id=campana_promo_aplicada.id).update(usos_actuales=models.F('usos_actuales') + 1)



            es_ronda_adicional = False

            if modalidad == 'MESA' and modo_cuenta == 'ABIERTA':

                venta_existente = Venta.objects.select_for_update().filter(

                    mesa=mesa_obj,

                    punto_venta=caja.punto_venta,

                    estado='ABIERTA'

                ).first()

                if venta_existente:

                    venta = venta_existente

                    venta.total += subtotal_efectivo

                    venta.total_sin_redondeo = venta.total

                    venta.save()

                    es_ronda_adicional = True

                else:

                    venta = Venta.objects.create(

                        caja=caja,

                        cajero=request.user,

                        punto_venta=caja.punto_venta,

                        modalidad='MESA',

                        mesa=mesa_obj,

                        metodo_pago=metodo_pago,

                        total=subtotal_efectivo,

                        total_sin_redondeo=subtotal_efectivo,

                        redondeo_ley_20956=Decimal('0'),

                        estado='ABIERTA'

                    )

                if mesa_obj.estado in ('HABILITADA', 'RESERVADA') or (mesa_obj.estado == 'OCUPADA' and mesa_obj.fecha_ocupacion is None):
                    mesa_obj.ocupar(comensales=_parsear_comensales_seguro(request.POST.get('comensales')))

            else:

                tiene_promo_moneda = (not es_desc_funcionario) and any(
                    linea_moneda_fisica(calc['precio_aplicado'], calc['cantidad'], calc['motivo'])
                    for prod, calc, _ in lineas_calculadas
                )

                # Opciones Dinámicas de Propina (0%, 10%, 15%, 20% o personalizada - EXENTA DE IVA Ley 20.918)
                porcentaje_propina = 0
                monto_propina_calculada = Decimal('0')
                pct_raw = request.POST.get('porcentaje_propina')
                monto_propina_raw = request.POST.get('monto_propina')
                incluir_propina = request.POST.get('incluir_propina') in ['1', 'true', 'on', True]
                pct_norm = str(pct_raw).strip() if pct_raw is not None else ''

                if pct_norm and pct_norm.lower() != 'manual':
                    try:
                        porcentaje_propina = max(0, min(100, int(pct_norm)))
                        monto_propina_calculada = Decimal(str(int(round(subtotal_efectivo * Decimal(str(porcentaje_propina)) / Decimal('100')))))
                    except (ValueError, TypeError):
                        porcentaje_propina = 0
                elif monto_propina_raw is not None and str(monto_propina_raw).strip() != '':
                    monto_propina_calculada, porcentaje_propina = _parsear_monto_propina_seguro(monto_propina_raw, subtotal_efectivo)
                elif incluir_propina:
                    porcentaje_propina = 10
                    monto_propina_calculada = Decimal(str(int(round(subtotal_efectivo * Decimal('0.10')))))

                total_con_propina = subtotal_efectivo + monto_propina_calculada
                monto_final, ajuste_redondeo = calcular_redondeo_ley_20956(total_con_propina, metodo_pago, tiene_promo_moneda_fisica=tiene_promo_moneda)

                venta = Venta.objects.create(

                    caja=caja,

                    cajero=request.user,

                    punto_venta=caja.punto_venta,

                    modalidad=modalidad,

                    mesa=mesa_obj,

                    metodo_pago=metodo_pago,

                    propina=monto_propina_calculada,

                    porcentaje_propina=porcentaje_propina,

                    total=monto_final,

                    total_sin_redondeo=total_con_propina,

                    redondeo_ley_20956=ajuste_redondeo,

                    estado='PAGADA'

                )

                if modalidad == 'MESA' and mesa_obj:
                    if mesa_obj.estado in ('HABILITADA', 'RESERVADA') or (mesa_obj.estado == 'OCUPADA' and mesa_obj.fecha_ocupacion is None):
                        mesa_obj.ocupar(comensales=_parsear_comensales_seguro(request.POST.get('comensales')))



            if modalidad == 'MESA' and mesa_obj:

                num_ronda = venta.pedidos.count() + 1

                obs_pedido = f"Pedido Caja POS (Ronda #{num_ronda}) para {mesa_obj.identificador} por {request.user.get_full_name() or request.user.username}"

            else:

                obs_pedido = f"Venta rápida POS #{venta.id} atendida por {request.user.get_full_name() or request.user.username}"



            if campana_promo_aplicada:
                # Una cuenta puede recibir una campaña distinta en cada ronda.
                obs_pedido = f"[Campaña POS #{campana_promo_aplicada.pk}] {obs_pedido}"

            pedido = Pedido.objects.create(

                venta=venta,

                estado='PENDIENTE',

                observaciones=obs_pedido

            )



            tiene_cocina = False

            tiene_barra = False



            for prod, calc, nota in lineas_calculadas:

                det = DetalleVenta.objects.create(

                    venta=venta,

                    producto=prod,

                    cantidad=calc['cantidad'],

                    precio_aplicado=calc['precio_aplicado'],

                    subtotal=calc['subtotal'],

                    precio_original=calc['precio_original'],

                    es_precio_especial=calc['es_precio_especial'],

                    motivo_precio_especial=calc['motivo'],

                    autorizado_por=calc['autorizado_por']

                )

                if calc['es_precio_especial']:

                    registrar_precio_especial_auditoria(venta, det, calc)



                DetallePedido.objects.create(

                    pedido=pedido,

                    producto=prod,

                    cantidad=calc['cantidad'],

                    observaciones=nota

                )



                dest_op = prod.get_destino_operativo()

                if dest_op == 'BARRA':

                    tiene_barra = True

                else:

                    tiene_cocina = True



            if not tiene_cocina and not tiene_barra:

                tiene_cocina = True



            # RF08: Emisión clasificada por BD y comprobante de cliente (despacho TCP diferido post-commit)

            ticket_info = emitir_tickets_comanda(pedido, usuario_emisor=request.user, despachar_tcp=False)
            tickets_pendientes_tcp.extend(ticket_info.get('tickets') or [])

            comprobante = None

            if venta.estado == 'PAGADA':

                comprobante = emitir_comprobante_venta(venta, usuario_emisor=request.user, despachar_tcp=False)
                if comprobante:
                    tickets_pendientes_tcp.append(comprobante)



            convenio_aplicado_en_venta = False

            if conv_huesped_aplicar and monto_bonificado_dec > Decimal('0'):

                ticket_ref_conv = comprobante or next(iter(ticket_info.get('tickets', [])), None)

                ConsumoHuesped.objects.create(

                    convenio=conv_huesped_aplicar,
                    venta=venta,

                    ticket=ticket_ref_conv,

                    monto_original=subtotal_bruto,

                    monto_bonificado=monto_bonificado_dec,

                    monto_pagado=subtotal_efectivo,

                    registrado_por=request.user,

                    observaciones=f"Descuento aplicado atómico en POS: {conv_huesped_aplicar.get_tipo_beneficio_display()}"

                )

                convenio_aplicado_en_venta = True



            tickets_generados = [t.codigo for t in ticket_info['tickets']]

            if comprobante:

                tickets_generados.append(comprobante.codigo)



            zonas_despacho = []

            if ticket_info.get('tiene_cocina'):

                zonas_despacho.append('Cocina Caliente')

            if ticket_info.get('tiene_barra'):

                zonas_despacho.append('Barra & Cafetería')

            destino_resumen = ' y '.join(zonas_despacho) if zonas_despacho else 'Producción'



            if es_ajax_req:

                respuesta_post_tx = {

                    'ok': True,

                    'venta_id': venta.id,

                    'pedido_id': pedido.id,

                    'codigo_comanda': f"COM-{pedido.id:04d}",

                    'total': float(venta.total),

                    'total_sin_redondeo': float(venta.total_sin_redondeo or venta.total),

                    'propina': float(getattr(venta, 'propina', 0)),

                    'porcentaje_propina': int(getattr(venta, 'porcentaje_propina', 0)),

                    'redondeo': float(venta.redondeo_ley_20956 or 0),

                    'tickets': tickets_generados,
                    'ticket_comprobante_id': comprobante.pk if comprobante else None,

                    'modalidad': venta.modalidad,

                    'modo_cuenta': venta.estado,

                    'destino': destino_resumen,

                    'ubicacion': venta.get_ubicacion_despacho(),

                    'convenio_aplicado_en_venta': convenio_aplicado_en_venta,

                    'descuento_funcionario': float(monto_desc_func_dec),

                    'mensaje': (

                        f"¡Pedido enviado a {mesa_obj.identificador} y derivado a {destino_resumen}!"

                        if venta.estado == 'ABIERTA'

                        else f"¡Venta POS #{venta.id} registrada exitosamente por ${int(venta.total):,} CLP!"

                    )

                }

            else:

                messages.success(request, f"¡Venta #{venta.id} emitida exitosamente por ${int(venta.total):,} CLP! Comanda derivada a {destino_resumen}.")

                respuesta_post_tx = redirect('crear_ticket')

        return _despachar_y_responder(request, tickets_pendientes_tcp, respuesta_post_tx)



    perfil = getattr(request.user, 'perfil', None)

    punto_venta = perfil.punto_venta_actual if (perfil and perfil.punto_venta_actual) else PuntoVenta.objects.filter(activo=True).first()

    if caja_activa and caja_activa.punto_venta:

        punto_venta = caja_activa.punto_venta



    if punto_venta:

        productos_activos = punto_venta.get_productos_disponibles().select_related('categoria').prefetch_related('precios_especiales')

    else:

        productos_activos = Producto.objects.filter(activo=True).select_related('categoria').prefetch_related('precios_especiales')

    convenios_activos = PrecioEspecial.objects.filter(activo=True).select_related('producto')

    trabajadores_activos = list(
        User.objects.filter(is_active=True, perfil__activo=True)
        .select_related('perfil', 'perfil__punto_venta_actual')
        .annotate(
            fiado_pendiente_calc=Coalesce(
                Sum(
                    'consumos_internos__total',
                    filter=Q(consumos_internos__estado='REGISTRADO', consumos_internos__tipo_consumo='FIADO'),
                ),
                Decimal('0.00'),
            )
        )
        .order_by('first_name', 'username')
    )
    for t_trab in trabajadores_activos:
        if hasattr(t_trab, 'perfil') and t_trab.perfil:
            t_trab.perfil._fiado_pendiente_cache = t_trab.fiado_pendiente_calc
    ofertas_pos_list = [
        {
            'id': o.id,
            'nombre': o.nombre,
            'tipo_campana': o.tipo_campana,
            'precio_segunda_unidad': float(o.precio_segunda_unidad) if o.precio_segunda_unidad is not None else None,
            'medio_pago_requerido': o.medio_pago_requerido,
            'banco_convenio': o.banco_convenio or '',
            'descuento_porcentaje': float(o.descuento_porcentaje),
            'monto_minimo_compra': float(o.monto_minimo_compra),
            'tope_descuento_clp': float(o.tope_descuento_clp),
            'categoria_aplicable_id': o.categoria_aplicable_id,
            'producto_especifico_id': o.producto_especifico_id,
        } for o in OfertaTemporada.objects.filter(activa=True) if o.es_vigente()
    ]

    mesas_disponibles = Mesa.objects.filter(punto_venta=punto_venta, estado='HABILITADA').order_by('identificador') if punto_venta else Mesa.objects.none()



    # Mesas operativas del salón (libres y en atención) para vincular clientes/pedidos desde Caja

    mesas_salon_pos = []

    if punto_venta:

        ventas_abiertas_ids = set(

            Venta.objects.filter(punto_venta=punto_venta, estado='ABIERTA', mesa__isnull=False).values_list('mesa_id', flat=True)

        )

        for m in Mesa.objects.filter(punto_venta=punto_venta).exclude(estado='INACTIVA').order_by('id'):

            mesas_salon_pos.append({

                'id': m.id,

                'identificador': m.identificador,

                'capacidad': m.capacidad,

                'estado': m.estado,

                'tiene_deuda_abierta': m.id in ventas_abiertas_ids,

            })



    # Serializar catálogo real de BD para el terminal POS

    productos_pos_list = []

    for p in productos_activos:

        dest = p.get_destino_operativo()

        nom_l = (p.nombre or '').lower()

        cat_l = (p.categoria.nombre if p.categoria else '').lower()

        if dest == 'BARRA':

            if any(k in nom_l or k in cat_l for k in ['café', 'cafe', 'té', 'te', 'cappuccino', 'moka', 'espresso', 'jugo natural', 'limonada', 'frambuesa', 'infus', 'barista']):

                cat_slug = 'cafeteria'

                cat_badge = 'Barra: Preparado'

            else:

                cat_slug = 'envasada'

                cat_badge = 'Bebida / Barra'

        else:

            if any(k in cat_l or k in nom_l for k in ['preparada', 'empanada', 'medialuna', 'muffin', 'pan ', 'sandwich']):

                cat_slug = 'preparada'

                cat_badge = 'Comida Preparada'

            else:

                cat_slug = 'cocinar'

                cat_badge = 'Cocina Caliente'



        productos_pos_list.append({

            'id': p.id,

            'nombre': p.nombre,

            'categoria_id': p.categoria_id,

            'descripcion': p.descripcion or f"Especialidad disponible en {punto_venta.nombre if punto_venta else 'Parque Safari'}.",

            'cat': cat_slug,

            'cat_badge': cat_badge,

            'destino': dest,

            'precio': int(p.precio_actual),

            'precio_base': int(p.precio_base),

            'en_oferta': p.en_oferta,

            'tipo_oferta': p.tipo_oferta if p.en_oferta else 'NINGUNA',

            'precio_oferta': int(p.precio_oferta) if (p.en_oferta and p.precio_oferta is not None) else None,

            'descuento_pct': float(p.descuento_pct or 0) if p.en_oferta else 0,

            'desc_oferta': p.descripcion_oferta or '',
            'limite_oferta_por_ticket': getattr(p, 'limite_oferta_por_ticket', 0),
            'cantidad_minima_oferta': getattr(p, 'cantidad_minima_oferta', 2),
            'modo_desc_trab': getattr(p, 'modo_descuento_trabajador', 'GLOBAL'),
            'desc_trab_pct': float(getattr(p, 'descuento_trabajador_pct', 50) or 0),
            'precio_trab_fijo': int(p.precio_trabajador_fijo) if getattr(p, 'precio_trabajador_fijo', None) is not None else None,
        })

    config_trab_vigente = ConfiguracionBeneficioTrabajador.obtener_vigente()



    mesa_preseleccionada_id = request.GET.get('mesa_id', '').strip()
    productos_pos_data = {str(item['id']): item for item in productos_pos_list}

    context = {

        "mesas_disponibles": mesas_disponibles,

        "mesas_salon_pos": mesas_salon_pos,

        "mesa_preseleccionada_id": mesa_preseleccionada_id,

        "jornada_activa": jornada_activa,

        "caja_activa": caja_activa,

        "punto_venta": punto_venta,

        "usuario": request.user,

        "hoy_str": hoy.strftime("%d/%m/%Y"),

        "ahora_hora_str": ahora_dt.strftime("%H:%M"),

        "en_horario": en_horario,

        "horario_oficial": "10:00 a 18:00",

        "productos_activos": productos_activos,

        "productos_pos_list": productos_pos_list,

        "productos_pos_data": productos_pos_data,

        "productos_pos_json": json.dumps(productos_pos_data),

        "convenios_activos": convenios_activos,

        "trabajadores_activos": trabajadores_activos,
        "ofertas_pos_list": ofertas_pos_list,
        "ofertas_pos_json": json.dumps(ofertas_pos_list),
        "usuario_es_admin": bool(request.user.is_superuser or obtener_rol_usuario(request.user) == 'ADMINISTRADOR'),
        "tope_diario_desc_funcionario": int(config_trab_vigente.tope_diario_pedidos or TOPE_DIARIO_DESCUENTO_FUNCIONARIO),
        "porcentaje_desc_trab_global": float(config_trab_vigente.porcentaje_descuento or 0),
    }

    context['ruta_monitor_pos'] = _ruta_monitor_pos(request)
    return render(request, 'ventas/cajero/vendedor_crear_ticket.html', context)





def _contexto_header_admin(locales=None):
    """Contexto común para include_admin_header.html en todas las vistas administrativas."""
    ahora_hora = timezone.localtime().time()
    en_horario = (datetime.time(10, 0) <= ahora_hora < datetime.time(18, 0))
    alertas_qs = AlertaTraslado.objects.filter(leida=False).select_related(
        'empleado', 'punto_venta_origen', 'punto_venta_destino', 'autorizado_por'
    ).order_by('-fecha_hora')
    locales_activos = PuntoVenta.objects.filter(activo=True).order_by('id')
    if locales is None:
        locales = locales_activos
    return {
        'locales': locales,
        'locales_header': locales_activos,
        'alertas_traslado': alertas_qs[:5],
        'total_alertas_no_leidas': alertas_qs.count(),
        'en_horario': en_horario,
    }


@requiere_rol(['ADMINISTRADOR'])

def administrador(request):

    """Panel General de Administración y Supervisión de Locales"""

    proteger_contingencia_operativa(usuario=request.user)

    if request.method == 'POST':

        accion = request.POST.get('accion')

        if accion == 'marcar_leida_alerta':
            return _marcar_alertas_leidas(request)




        elif accion == 'crear_local':

            nombre = limpiar_texto_seguro(request.POST.get('nombre', ''), max_length=100)

            tipo = limpiar_texto_seguro(request.POST.get('tipo', ''), max_length=50)

            descripcion = limpiar_texto_seguro(request.POST.get('descripcion', ''), max_length=250)

            icono = limpiar_texto_seguro(request.POST.get('icono', ''), max_length=50) or 'bi-shop'

            color = limpiar_texto_seguro(request.POST.get('color', ''), max_length=20) or '#c62828'



            if not nombre:

                msg = "Debes ingresar un nombre para el nuevo local gastronómico."

                if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                    return JsonResponse({'status': 'error', 'mensaje': msg}, status=400)

                messages.error(request, msg)

                return redirect('administrador')



            if PuntoVenta.objects.filter(nombre__iexact=nombre).exists():

                msg = f"Ya existe un local gastronómico registrado con el nombre '{nombre}'."

                if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                    return JsonResponse({'status': 'error', 'mensaje': msg}, status=400)

                messages.error(request, msg)

                return redirect('administrador')



            nuevo_local = PuntoVenta.objects.create(

                nombre=nombre,

                tipo=tipo or "Punto de Venta",

                descripcion=descripcion or f"Local gastronómico operativo '{nombre}' en Parque Safari.",

                icono=icono,

                color=color,

                activo=True

            )

            msg_exito = f"¡Local gastronómico '{nuevo_local.nombre}' creado exitosamente! Ya se encuentra disponible para asignación de colaboradores y auditoría."

            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                return JsonResponse({'status': 'ok', 'mensaje': msg_exito, 'local_id': nuevo_local.id, 'nombre': nuevo_local.nombre})

            messages.success(request, msg_exito)

            return redirect('administrador')



        elif accion == 'modificar_local':

            local_id = request.POST.get('local_id')

            try:

                pv = PuntoVenta.objects.get(id=int(local_id))

            except (ValueError, TypeError, PuntoVenta.DoesNotExist):

                msg = "El local gastronómico especificado no existe."

                if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                    return JsonResponse({'status': 'error', 'mensaje': msg}, status=404)

                messages.error(request, msg)

                return redirect('administrador')



            nombre = limpiar_texto_seguro(request.POST.get('nombre', ''), max_length=100)

            tipo = limpiar_texto_seguro(request.POST.get('tipo', ''), max_length=50)

            descripcion = limpiar_texto_seguro(request.POST.get('descripcion', ''), max_length=250)

            icono = limpiar_texto_seguro(request.POST.get('icono', ''), max_length=50) or pv.icono or 'bi-shop'

            color = limpiar_texto_seguro(request.POST.get('color', ''), max_length=20) or pv.color or '#c62828'

            activo_raw = request.POST.get('activo', 'true')

            activo = activo_raw in ['true', 'True', '1', 'on']



            if not nombre:

                msg = "El nombre del local gastronómico no puede estar en blanco."

                if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                    return JsonResponse({'status': 'error', 'mensaje': msg}, status=400)

                messages.error(request, msg)

                return redirect('administrador')



            if PuntoVenta.objects.filter(nombre__iexact=nombre).exclude(id=pv.id).exists():

                msg = f"Ya existe otro local registrado con el nombre '{nombre}'."

                if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                    return JsonResponse({'status': 'error', 'mensaje': msg}, status=400)

                messages.error(request, msg)

                return redirect('administrador')



            # Blindaje RF14: No desactivar si tiene cajas o ventas abiertas

            if not activo and pv.activo:

                if pv.tiene_cajas_abiertas() or pv.tiene_ventas_abiertas():

                    msg = f"No es posible desactivar el local '{pv.nombre}' mientras tenga cajas abiertas o cuentas en consumo activas (RF14)."

                    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                        return JsonResponse({'status': 'error', 'mensaje': msg}, status=400)

                    messages.error(request, msg)

                    return redirect('administrador')



            pv.nombre = nombre

            pv.tipo = tipo or "Punto de Venta"

            pv.descripcion = descripcion or pv.descripcion

            pv.icono = icono

            pv.color = color

            pv.activo = activo

            pv.save()



            msg_exito = f"¡Local gastronómico '{pv.nombre}' actualizado correctamente!"

            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                return JsonResponse({'status': 'ok', 'mensaje': msg_exito, 'local_id': pv.id, 'activo': pv.activo})

            messages.success(request, msg_exito)

            return redirect('administrador')



        elif accion == 'eliminar_local':

            local_id = request.POST.get('local_id')

            try:

                pv = PuntoVenta.objects.get(id=int(local_id))

            except (ValueError, TypeError, PuntoVenta.DoesNotExist):

                msg = "El local gastronómico a eliminar no existe."

                if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                    return JsonResponse({'status': 'error', 'mensaje': msg}, status=404)

                messages.error(request, msg)

                return redirect('administrador')



            nombre_local = pv.nombre



            # Blindaje RF14: No permitir eliminar ni desactivar si hay cajas o ventas abiertas

            if pv.tiene_cajas_abiertas() or pv.tiene_ventas_abiertas():

                msg = f"No es posible eliminar o desactivar el local '{nombre_local}' porque tiene cajas abiertas o cuentas en consumo activas (RF14)."

                if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                    return JsonResponse({'status': 'error', 'mensaje': msg}, status=400)

                messages.error(request, msg)

                return redirect('administrador')



            # Desasignar colaboradores de este local

            PerfilEmpleado.objects.filter(punto_venta_actual=pv).update(punto_venta_actual=None)



            # Si tiene transacciones o registros históricos: SOFT-DELETE obligatorio

            if pv.tiene_historial_operativo():

                pv.activo = False

                pv.save(update_fields=['activo'])

                msg_adv = f"El local '{nombre_local}' contiene transacciones y ventas históricas en auditoría. Ha sido desactivado e inactivado del servicio (soft-delete) para proteger los datos (RF14)."

                if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                    return JsonResponse({'status': 'ok', 'modo': 'soft-delete', 'mensaje': msg_adv, 'local_id': pv.id, 'activo': False})

                messages.warning(request, msg_adv)

                return redirect('administrador')



            # Si no tiene historial: eliminación física limpia

            Mesa.objects.filter(punto_venta=pv).delete()

            pv.puntos_impresion.all().delete()

            pv.menus.all().delete()

            pv.delete()



            msg_exito = f"Local gastronómico '{nombre_local}' eliminado exitosamente del sistema."

            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                return JsonResponse({'status': 'ok', 'modo': 'hard-delete', 'mensaje': msg_exito})

            messages.success(request, msg_exito)

            return redirect('administrador')



    locales = get_locales_data()

    total_ventas = sum(l["total_ventas"] for l in locales.values())

    total_tickets = sum(l["tickets_emitidos"] for l in locales.values())

    total_personal = sum(len(l["personal"]) for l in locales.values())

    ticket_promedio_global = round(total_ventas / total_tickets) if total_tickets else 0



    # Lista consolidada de personal

    personal_completo = []

    for loc_id, loc in locales.items():

        for p in loc["personal"]:

            personal_completo.append({**p, "local_nombre": loc["nombre"], "local_id": loc_id})



    # Alertas recientes de traslado de personal y conteo de no leídas

    alertas_traslado = AlertaTraslado.objects.filter(leida=False).select_related('empleado', 'punto_venta_origen', 'punto_venta_destino', 'autorizado_por').order_by('-fecha_hora')[:5]

    total_alertas_no_leidas = AlertaTraslado.objects.filter(leida=False).count()



    hoy = timezone.localdate()

    ahora_dt = timezone.localtime()

    ahora_hora = ahora_dt.time()

    en_horario = (datetime.time(10, 0) <= ahora_hora < datetime.time(18, 0))



    # Semana 12: Jornada operativa y estado de cajas para supervisión

    jornada_activa = Jornada.objects.select_related('usuario_apertura', 'usuario_cierre').prefetch_related('cajas__cajero', 'cajas__punto_venta').filter(

        fecha=hoy

    ).order_by('-id').first()

    cajas_jornada = list(jornada_activa.cajas.all()) if jornada_activa else []

    cajas_abiertas_count = sum(1 for c in cajas_jornada if c.estado == 'ABIERTA')



    context = {
        **_contexto_header_admin(locales=locales.values()),
        "total_ventas": total_ventas,
        "total_tickets": total_tickets,
        "total_personal": total_personal,
        "ticket_promedio_global": ticket_promedio_global,
        "personal_completo": personal_completo,
        "jornada_activa": jornada_activa,
        "cajas_jornada": cajas_jornada,
        "cajas_abiertas_count": cajas_abiertas_count,
        "hoy_str": hoy.strftime("%d/%m/%Y"),
        "ahora_hora_str": ahora_dt.strftime("%H:%M"),
        "horario_oficial": "10:00 a 18:00",
    }

    return render(request, 'ventas/administrador/administrador.html', context)





@requiere_rol(['ADMINISTRADOR'])

def administrador_local(request, local_id):

    """Página detallada de la jornada y personal de un local específico"""

    proteger_contingencia_operativa(usuario=request.user)

    if request.method == 'POST':

        accion = request.POST.get('accion')

        if accion == 'marcar_leida_alerta':
            return _marcar_alertas_leidas(request, local_id=local_id)




    locales = get_locales_data(local_id_filtro=local_id)

    if local_id not in locales:

        raise Http404("El local gastronómico solicitado no existe.")

    local = locales[local_id]



    hoy = timezone.localdate()

    ahora_dt = timezone.localtime()

    ahora_hora = ahora_dt.time()

    hora_apertura = datetime.time(10, 0)

    hora_cierre = datetime.time(18, 0)

    en_horario = (hora_apertura <= ahora_hora < hora_cierre)



    # Alertas de traslado que involucran a este local (salientes o entrantes)

    alertas_local = AlertaTraslado.objects.filter(leida=False).filter(

        models.Q(punto_venta_origen_id=local_id) | models.Q(punto_venta_destino_id=local_id)

    ).select_related('empleado', 'punto_venta_origen', 'punto_venta_destino').order_by('-fecha_hora')[:10]

    total_alertas_no_leidas = AlertaTraslado.objects.filter(

        models.Q(punto_venta_origen_id=local_id) | models.Q(punto_venta_destino_id=local_id),

        leida=False

    ).count()



    local_obj = PuntoVenta.objects.filter(id=local_id).first()

    from ventas.utils import calcular_tiempos_promedio_local

    promedios_tiempos = calcular_tiempos_promedio_local(punto_venta=local_obj)



    context = {
        **_contexto_header_admin(),
        "local": local,
        "alertas_local": alertas_local,
        "hoy_str": hoy.strftime("%d/%m/%Y"),
        "ahora_hora_str": ahora_dt.strftime("%H:%M"),
        "horario_oficial": "10:00 a 18:00",
        "promedios_tiempos": promedios_tiempos,
    }

    return render(request, 'ventas/administrador/administrador_local.html', context)





def _validar_clave_colaborador(password, user_candidate=None):
    """Valida complejidad mínima (ISO/IEC 27400) y validadores oficiales de Django."""
    es_valida, msg_err = validar_complejidad_clave(password)
    if not es_valida:
        return msg_err
    try:
        validate_password(password, user=user_candidate)
    except ValidationError as exc:
        return exc.messages[0] if exc.messages else "La contraseña no cumple con los requisitos de seguridad institucional."
    return None


@never_cache
@requiere_rol(['ADMINISTRADOR'])

@transaction.atomic
def administrador_trabajadores(request):

    """Gestión de Trabajadores (CRUD, minimización de datos, límite de 1 puesto de trabajo y alertas de traslado)"""

    if request.method == 'POST':

        permitido_ip, retry_after, _ = verificar_rate_limit_ip(
            request,
            namespace='admin_trabajadores_ip',
            max_requests=45,
            window_seconds=60,
        )
        if not permitido_ip:
            resp_429 = HttpResponse("Demasiadas operaciones administrativas desde tu IP. Espera unos segundos.", status=429)
            resp_429['Retry-After'] = str(retry_after)
            return resp_429

        accion = request.POST.get('accion')



        if accion in ('modificar', 'trasladar', 'desactivar', 'activar', 'eliminar'):
            perfil_id = request.POST.get('perfil_id', '')
            if not (perfil_id.isascii() and perfil_id.isdigit() and len(perfil_id) <= 19
                    and 0 < int(perfil_id) < 2**63):
                mensaje = 'Vuelve a seleccionar al trabajador antes de continuar.'
                if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                    return JsonResponse({'status': 'error', 'mensaje': mensaje}, status=400)
                messages.error(request, mensaje)
                return redirect('administrador_trabajadores')

            if accion in ('modificar', 'desactivar', 'eliminar'):
                list(
                    PerfilEmpleado.objects.select_for_update()
                    .filter(rol='ADMINISTRADOR', activo=True)
                    .order_by('id')
                    .values_list('id', flat=True)
                )

            perfil = get_object_or_404(PerfilEmpleado.objects.select_for_update(), id=perfil_id)
            local_actual_id = str(perfil.punto_venta_actual_id or 'none')
            cambia_asignacion = (
                accion in ('desactivar', 'eliminar')
                or (accion == 'trasladar' and request.POST.get('nuevo_local_id') != local_actual_id)
                or (accion == 'modificar' and (
                    request.POST.get('rol', perfil.rol) != perfil.rol
                    or request.POST.get('local_id', local_actual_id) != local_actual_id
                ))
            )
            if cambia_asignacion:
                motivo_bloqueo = None
                if Caja.objects.filter(cajero=perfil.usuario, estado='ABIERTA').exists():
                    motivo_bloqueo = "Tiene una caja individual actualmente abierta. Debe cerrarla y arquearla antes del cambio."
                elif Mesa.objects.filter(mesero_asignado=perfil.usuario).exists():
                    motivo_bloqueo = "Tiene mesas asignadas. Debe liberarlas o reasignarlas antes del cambio."
                if motivo_bloqueo:
                    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
                        return JsonResponse({'status': 'error', 'mensaje': motivo_bloqueo}, status=409)
                    messages.error(request, motivo_bloqueo)
                    return redirect('administrador_trabajadores')

        if accion == 'crear':
            ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'

            def error_registro(mensaje):
                if ajax:
                    return JsonResponse({'ok': False, 'error': mensaje}, status=400)
                messages.error(request, mensaje)
                return redirect('administrador_trabajadores')

            nombre = limpiar_texto_seguro(request.POST.get('nombre', ''), max_length=100)

            apellido = limpiar_texto_seguro(request.POST.get('apellido', ''), max_length=100)

            username = limpiar_texto_seguro(request.POST.get('username', ''), max_length=50).lower()

            rut = limpiar_texto_seguro(request.POST.get('rut', ''), max_length=12)

            rol = request.POST.get('rol', 'CAJERO')

            roles_validos = {codigo for codigo, _ in PerfilEmpleado.ROLES}

            if rol not in roles_validos:

                return error_registro("Rol operativo inválido.")

            telefono = limpiar_texto_seguro(request.POST.get('telefono', ''), max_length=20)

            email_opcional = limpiar_texto_seguro(request.POST.get('email', ''), max_length=120)

            local_id = request.POST.get('local_id')

            if not nombre or not apellido:

                return error_registro("Nombre y apellido válidos son obligatorios (sin etiquetas HTML).")



            if not username:

                username = f"{nombre[:1].lower()}{apellido.replace(' ', '').lower()}" if nombre and apellido else f"safari_user_{User.objects.count()+1}"

            username = username[:50]

            if User.objects.filter(username=username).exists():

                sufijo = f"_{User.objects.count()+1}"
                username = f"{username[:max(1, 50 - len(sufijo))]}{sufijo}"



            password = request.POST.get('password', '').strip()

            if not password:

                return error_registro("Debes ingresar una contraseña para el nuevo colaborador.")



            msg_error_clave = _validar_clave_colaborador(
                password,
                user_candidate=User(username=username, first_name=nombre, last_name=apellido, email=email_opcional),
            )
            if msg_error_clave:
                return error_registro(msg_error_clave)



            local_obj = PuntoVenta.objects.filter(id=local_id).first() if local_id else None

            user = User.objects.create(

                username=username,

                first_name=nombre,

                last_name=apellido,

                email=email_opcional

            )

            user.set_password(password)

            user.save()



            perfil = PerfilEmpleado.objects.create(

                usuario=user,

                rol=rol,

                rut=rut,

                telefono=telefono,

                punto_venta_actual=local_obj,

                activo=True,

                debe_cambiar_clave=True

            )

            local_nom = local_obj.nombre if local_obj else "Sin Puesto Asignado"

            messages.success(request, f"¡Colaborador '{nombre} {apellido}' registrado con éxito con puesto único en: {local_nom}!")

            if ajax:
                return JsonResponse({'ok': True})
            return redirect('administrador_trabajadores')



        elif accion == 'modificar':

            user = perfil.usuario



            user.first_name = limpiar_texto_seguro(request.POST.get('nombre', user.first_name), max_length=100) or user.first_name

            user.last_name = limpiar_texto_seguro(request.POST.get('apellido', user.last_name), max_length=100) or user.last_name

            nueva_pass = request.POST.get('password', '').strip()

            if nueva_pass:

                msg_error_clave = _validar_clave_colaborador(nueva_pass, user_candidate=user)
                if msg_error_clave:
                    messages.error(request, msg_error_clave)
                    return redirect('administrador_trabajadores')

                user.set_password(nueva_pass)

            rut_post = request.POST.get('rut', '').strip()
            if rut_post:
                perfil.rut = limpiar_texto_seguro(rut_post, max_length=12)

            nuevo_rol = request.POST.get('rol', perfil.rol)

            roles_validos = {codigo for codigo, _ in PerfilEmpleado.ROLES}

            if nuevo_rol not in roles_validos:

                messages.error(request, "Rol operativo inválido.")

                return redirect('administrador_trabajadores')



            if perfil.rol != nuevo_rol:

                # Anti-Lockout: No revocar privilegios del propio administrador ni del único activo

                if user == request.user and nuevo_rol != 'ADMINISTRADOR':

                    messages.error(request, "Acción denegada por seguridad: No puedes revocar tus propios privilegios de administrador.")

                    return redirect('administrador_trabajadores')

                if perfil.rol == 'ADMINISTRADOR' and nuevo_rol != 'ADMINISTRADOR':

                    if PerfilEmpleado.objects.filter(rol='ADMINISTRADOR', activo=True).count() <= 1:

                        messages.error(request, "Acción denegada por seguridad: Este es el único administrador activo del sistema. No puede ser degradado.")

                        return redirect('administrador_trabajadores')



                perfil.rol = nuevo_rol



            tel_post = request.POST.get('telefono', '').strip()
            if tel_post:
                perfil.telefono = limpiar_texto_seguro(tel_post, max_length=20)



            nuevo_local_id = request.POST.get('local_id', local_actual_id)

            nuevo_local = None
            if nuevo_local_id != 'none':
                if nuevo_local_id.isascii() and nuevo_local_id.isdigit() and len(nuevo_local_id) <= 18:
                    nuevo_local = PuntoVenta.objects.filter(pk=nuevo_local_id).first()
                if not nuevo_local:
                    messages.error(request, "Selecciona un local válido o la opción sin asignar.")
                    return redirect('administrador_trabajadores')

            antiguo_local = perfil.punto_venta_actual



            user.save()
            # Si el administrador cambió el puesto de trabajo (local), se emite la Alerta de Traslado

            if nuevo_local != antiguo_local:

                motivo = limpiar_texto_seguro(request.POST.get('motivo_traslado', ''), max_length=200) or "Reasignación operativa de personal por administración"

                AlertaTraslado.objects.create(

                    empleado=user,

                    punto_venta_origen=antiguo_local,

                    punto_venta_destino=nuevo_local,
                    autorizado_por=request.user,

                    motivo=motivo

                )

                perfil.punto_venta_actual = nuevo_local

                perfil.save()

                origen_nom = antiguo_local.nombre if antiguo_local else "Sin Asignar"

                destino_nom = nuevo_local.nombre if nuevo_local else "Sin Asignar"

                messages.warning(request, f"Asignación de {user.get_full_name() or user.username} actualizada de «{origen_nom}» a «{destino_nom}».")

            else:

                perfil.save()

                messages.success(request, f"Datos del colaborador '{user.get_full_name()}' actualizados correctamente.")



            return redirect('administrador_trabajadores')



        elif accion == 'trasladar':

            user = perfil.usuario

            nuevo_local_id = request.POST.get('nuevo_local_id')

            nuevo_local = get_object_or_404(PuntoVenta, id=nuevo_local_id)

            antiguo_local = perfil.punto_venta_actual

            motivo = limpiar_texto_seguro(request.POST.get('motivo', ''), max_length=200) or "Reasignación inmediata por requerimiento operativo"



            if nuevo_local != antiguo_local:

                AlertaTraslado.objects.create(

                    empleado=user,

                    punto_venta_origen=antiguo_local,

                    punto_venta_destino=nuevo_local,

                    motivo=motivo

                )

                perfil.punto_venta_actual = nuevo_local

                perfil.save()

                origen_nom = antiguo_local.nombre if antiguo_local else "Sin Asignar"

                messages.warning(request, f"🚨 ALERTA DE TRASLADO EMITIDA: '{user.get_full_name()}' trasladado a '{nuevo_local.nombre}'. Se notificó al punto de venta.")

            else:

                messages.info(request, f"El colaborador ya se encontraba asignado a {nuevo_local.nombre}.")



            return redirect('administrador_trabajadores')



        elif accion == 'desactivar':

            msg_bloqueo_desact = None
            if perfil.usuario == request.user:
                msg_bloqueo_desact = "Acción denegada por seguridad: No puedes desactivar tu propia cuenta de administrador."
            elif perfil.rol == 'ADMINISTRADOR' and perfil.activo and PerfilEmpleado.objects.filter(rol='ADMINISTRADOR', activo=True).count() <= 1:
                msg_bloqueo_desact = "Acción denegada por seguridad: Este es el único administrador activo del sistema. No se puede desactivar para evitar la pérdida total de acceso administrativo."

            if msg_bloqueo_desact:
                if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
                    return JsonResponse({'status': 'error', 'mensaje': msg_bloqueo_desact}, status=409)
                messages.error(request, msg_bloqueo_desact)
                return redirect('administrador_trabajadores')

            perfil.activo = False

            perfil.save()

            perfil.usuario.is_active = False

            perfil.usuario.save()

            nombre = perfil.usuario.get_full_name() or perfil.usuario.username

            messages.info(request, f"Colaborador '{nombre}' desactivado.")



            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                total_activos = PerfilEmpleado.objects.filter(activo=True).count()

                total_trabajadores = PerfilEmpleado.objects.count()

                total_inactivos = total_trabajadores - total_activos

                return JsonResponse({

                    'status': 'ok',

                    'accion': 'desactivar',

                    'perfil_id': perfil.id,

                    'activo': False,

                    'nombre': nombre,

                    'total_activos': total_activos,

                    'total_inactivos': total_inactivos,

                    'total_trabajadores': total_trabajadores,

                    'mensaje': f"Colaborador '{nombre}' desactivado correctamente."

                })



            return redirect('administrador_trabajadores')



        elif accion == 'activar':

            perfil.activo = True

            perfil.save()

            perfil.usuario.is_active = True

            perfil.usuario.save()

            nombre = perfil.usuario.get_full_name() or perfil.usuario.username

            messages.success(request, f"Colaborador '{nombre}' reactivado.")



            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                total_activos = PerfilEmpleado.objects.filter(activo=True).count()

                total_trabajadores = PerfilEmpleado.objects.count()

                total_inactivos = total_trabajadores - total_activos

                return JsonResponse({

                    'status': 'ok',

                    'accion': 'activar',

                    'perfil_id': perfil.id,

                    'activo': True,

                    'nombre': nombre,

                    'total_activos': total_activos,

                    'total_inactivos': total_inactivos,

                    'total_trabajadores': total_trabajadores,

                    'mensaje': f"Colaborador '{nombre}' reactivado exitosamente."

                })



            return redirect('administrador_trabajadores')



        elif accion == 'eliminar':

            msg_bloqueo_elim = None
            if perfil.usuario == request.user:
                msg_bloqueo_elim = "Acción denegada: No puedes eliminar tu propia cuenta de administrador en uso."
            elif perfil.rol == 'ADMINISTRADOR' and perfil.activo and PerfilEmpleado.objects.filter(rol='ADMINISTRADOR', activo=True).count() <= 1:
                msg_bloqueo_elim = (
                    "Acción denegada por seguridad: Este es el único administrador activo del sistema. "
                    "No se puede eliminar para evitar la pérdida total de acceso administrativo."
                )

            if msg_bloqueo_elim:
                if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
                    return JsonResponse({'status': 'error', 'mensaje': msg_bloqueo_elim}, status=409)
                messages.error(request, msg_bloqueo_elim)
                return redirect('administrador_trabajadores')

            nom = perfil.usuario.get_full_name() or perfil.usuario.username

            from django.db.models import ProtectedError

            try:

                perfil.usuario.delete()

                messages.success(request, f"Colaborador '{nom}' eliminado del sistema.")

            except ProtectedError:

                perfil.activo = False

                perfil.save(update_fields=['activo'])

                perfil.usuario.is_active = False

                perfil.usuario.save(update_fields=['is_active'])

                messages.warning(

                    request,

                    f"Colaborador '{nom}' posee historial contable y operacional protegido en el sistema; "

                    "ha sido desactivado permanentemente para preservar la integridad de auditoría."

                )

            return redirect('administrador_trabajadores')



        elif accion == 'marcar_leida_alerta':
            return _marcar_alertas_leidas(request)



    # GET: Listado y datos de contexto

    trabajadores = PerfilEmpleado.objects.select_related('usuario', 'punto_venta_actual').all().order_by('usuario__first_name')

    locales = PuntoVenta.objects.filter(activo=True).order_by('id')

    alertas_recientes = AlertaTraslado.objects.select_related('empleado', 'punto_venta_origen', 'punto_venta_destino', 'autorizado_por').order_by('-fecha_hora')[:12]



    total_trabajadores = trabajadores.count()

    total_activos = trabajadores.filter(activo=True).count()

    total_inactivos = total_trabajadores - total_activos

    total_alertas = AlertaTraslado.objects.count()



    context = {
        **_contexto_header_admin(locales=locales),
        "trabajadores": trabajadores,
        "alertas_recientes": alertas_recientes,
        "total_trabajadores": total_trabajadores,
        "total_activos": total_activos,
        "total_inactivos": total_inactivos,
        "total_alertas": total_alertas,
    }

    return render(request, 'ventas/administrador/administrador_trabajadores.html', context)





@requiere_rol(['ADMINISTRADOR'])

@transaction.atomic
def administrador_mesas(request):

    """

    CRUD de Mesas para Administrador (Semana 11):

    Gestión integral de mesas por Punto de Venta: listar, crear, modificar, activar/desactivar y eliminar protegido.

    Garantiza unicidad de identificador por local y protección contra alteración de cuentas abiertas en consumo.

    """

    proteger_contingencia_operativa(usuario=request.user)

    locales = PuntoVenta.objects.filter(activo=True).order_by('id')



    # Filtro opcional por local

    local_id_filtro = request.GET.get('local_id', '')

    local_seleccionado = None

    local_id = _parsear_id_positivo(local_id_filtro)
    if local_id is not None:
        local_seleccionado = PuntoVenta.objects.filter(id=local_id).first()



    # Búsqueda por texto (ej: "Mesa 1", "Terraza")

    busqueda_q = request.POST.get('q', request.GET.get('q', '')).strip()



    if request.method == 'POST':

        accion = request.POST.get('accion')



        if accion == 'crear':

            identificador = limpiar_texto_seguro(request.POST.get('identificador', ''), max_length=20)

            punto_venta_id = request.POST.get('punto_venta_id')

            capacidad_raw = request.POST.get('capacidad', '4')

            estado = request.POST.get('estado', 'HABILITADA')
            estados_validos = dict(Mesa.ESTADOS)



            if not identificador:

                messages.error(request, "El identificador de la mesa es obligatorio (ej: Mesa 12, Terraza 5).")

                return redirect('administrador_mesas')

            if estado not in estados_validos:
                messages.error(request, "El estado indicado para la mesa no es válido.")
                return redirect('administrador_mesas')

            if estado == 'OCUPADA':
                messages.error(request, "No es posible crear una mesa manualmente en estado Ocupada sin una atención abierta.")
                return redirect('administrador_mesas')



            try:

                capacidad = max(1, min(9999, int(capacidad_raw)))

            except (ValueError, TypeError, OverflowError):

                capacidad = 4



            pv_id_int = _parsear_id_positivo(punto_venta_id)
            local_obj = PuntoVenta.objects.filter(id=pv_id_int, activo=True).first() if pv_id_int else None

            if not local_obj:

                messages.error(request, "Debes seleccionar un Punto de Venta válido para la mesa.")

                return redirect('administrador_mesas')



            # Validación de unicidad de identificador en el mismo Punto de Venta

            if Mesa.objects.filter(identificador__iexact=identificador, punto_venta=local_obj).exists():

                messages.error(request, f"Ya existe una mesa con el identificador '{identificador}' en {local_obj.nombre}.")

                return redirect(f"/administrador/mesas/?local_id={local_obj.id}")



            Mesa.objects.create(

                identificador=identificador,

                punto_venta=local_obj,

                capacidad=capacidad,

                estado=estado

            )

            messages.success(request, f"¡Mesa '{identificador}' creada exitosamente en {local_obj.nombre} (Capacidad: {capacidad} personas)!")

            return redirect(f"/administrador/mesas/?local_id={local_obj.id}")



        elif accion == 'modificar':

            mesa_id = _parsear_id_positivo(request.POST.get('mesa_id'))
            if mesa_id is None:
                messages.error(request, "Debes seleccionar una mesa válida.")
                return redirect('administrador_mesas')

            mesa_obj = get_object_or_404(Mesa.objects.select_for_update(), id=mesa_id)



            nuevo_identificador = limpiar_texto_seguro(request.POST.get('identificador', ''), max_length=20)

            nuevo_local_id = _parsear_id_positivo(request.POST.get('punto_venta_id'))

            nueva_capacidad_raw = request.POST.get('capacidad', '4')

            nuevo_estado = request.POST.get('estado', mesa_obj.estado)
            estados_validos = dict(Mesa.ESTADOS)



            if not nuevo_identificador:

                messages.error(request, "El identificador de la mesa no puede quedar vacío.")

                return redirect(f"/administrador/mesas/?local_id={mesa_obj.punto_venta_id}")

            if nuevo_estado not in estados_validos:
                messages.error(request, "El estado seleccionado para la mesa no es válido.")
                return redirect(f"/administrador/mesas/?local_id={mesa_obj.punto_venta_id}")



            try:

                nueva_capacidad = max(1, min(9999, int(nueva_capacidad_raw)))

            except (ValueError, TypeError, OverflowError):

                nueva_capacidad = mesa_obj.capacidad



            nuevo_local = (PuntoVenta.objects.filter(id=nuevo_local_id, activo=True).first() if nuevo_local_id else None) or mesa_obj.punto_venta



            # Validación de unicidad excluyendo la propia mesa

            if Mesa.objects.filter(identificador__iexact=nuevo_identificador, punto_venta=nuevo_local).exclude(id=mesa_obj.id).exists():

                messages.error(request, f"Ya existe otra mesa con el identificador '{nuevo_identificador}' en {nuevo_local.nombre}.")

                return redirect(f"/administrador/mesas/?local_id={mesa_obj.punto_venta_id}")



            # Regla de Integridad de Cuenta Abierta y Comensales en Salón

            cuenta_abierta = Venta.objects.filter(mesa=mesa_obj, estado='ABIERTA').exists()

            if nuevo_estado == 'OCUPADA' and mesa_obj.estado != 'OCUPADA' and not cuenta_abierta:
                messages.error(request, f"Acción denegada: No se puede asignar manualmente el estado 'Ocupada' a la mesa '{mesa_obj.identificador}' sin una atención abierta.")
                return redirect(f"/administrador/mesas/?local_id={mesa_obj.punto_venta_id}")

            if (cuenta_abierta or mesa_obj.estado == 'OCUPADA') and (
                nuevo_estado != 'OCUPADA' or nuevo_local.id != mesa_obj.punto_venta_id
            ):

                messages.error(request, f"Acción denegada: La mesa '{mesa_obj.identificador}' se encuentra actualmente en atención/consumo con comensales o cuenta abierta. Debe ser cobrada y liberada antes de cambiar su estado o local.")

                return redirect(f"/administrador/mesas/?local_id={mesa_obj.punto_venta_id}")



            mesa_obj.identificador = nuevo_identificador

            mesa_obj.punto_venta = nuevo_local

            mesa_obj.capacidad = nueva_capacidad

            mesa_obj.estado = nuevo_estado

            mesa_obj.save()



            messages.success(request, f"¡Mesa '{nuevo_identificador}' actualizada correctamente!")

            return redirect(f"/administrador/mesas/?local_id={nuevo_local.id}")



        elif accion == 'toggle_estado':

            mesa_id = _parsear_id_positivo(request.POST.get('mesa_id'))
            if mesa_id is None:
                messages.error(request, "Debes seleccionar una mesa válida.")
                return redirect('administrador_mesas')

            mesa_obj = get_object_or_404(Mesa.objects.select_for_update(), id=mesa_id)



            if mesa_obj.estado in ('OCUPADA', 'RESERVADA') or mesa_obj.ventas.filter(estado='ABIERTA').exists():
                messages.warning(request, f"No es posible desactivar la mesa '{mesa_obj.identificador}' ni cambiar su estado mientras esté en atención o reservada.")
                return redirect(f"/administrador/mesas/?local_id={mesa_obj.punto_venta_id}")

            if mesa_obj.estado == 'INACTIVA':

                mesa_obj.estado = 'HABILITADA'

                mesa_obj.save()

                messages.success(request, f"Mesa '{mesa_obj.identificador}' activada y habilitada para atención.")

            else:

                mesa_obj.estado = 'INACTIVA'

                mesa_obj.save()

                messages.info(request, f"Mesa '{mesa_obj.identificador}' desactivada (marcada en mantenimiento).")



            return redirect(f"/administrador/mesas/?local_id={mesa_obj.punto_venta_id}")



        elif accion == 'eliminar':

            mesa_id = _parsear_id_positivo(request.POST.get('mesa_id'))
            if mesa_id is None:
                messages.error(request, "Debes seleccionar una mesa válida.")
                return redirect('administrador_mesas')

            mesa_obj = get_object_or_404(Mesa.objects.select_for_update(), id=mesa_id)

            local_id = mesa_obj.punto_venta_id



            # Protección de Integridad Referencial

            tiene_ventas = mesa_obj.ventas.exists()

            tiene_cuenta_abierta = mesa_obj.ventas.filter(estado='ABIERTA').exists()



            if tiene_cuenta_abierta or mesa_obj.estado in ('OCUPADA', 'RESERVADA'):

                messages.error(request, f"Imposible eliminar la mesa '{mesa_obj.identificador}': Tiene una cuenta activa en consumo o reserva vigente.")

                return redirect(f"/administrador/mesas/?local_id={local_id}")



            if tiene_ventas:

                # Soft-delete o marcado como inactiva para no violar historial contable

                mesa_obj.estado = 'INACTIVA'

                mesa_obj.save()

                messages.warning(

                    request,

                    f"La mesa '{mesa_obj.identificador}' posee historial de ventas registradas. "

                    "Por motivos de auditoría e integridad tributaria, se ha desactivado y retirado del plano operativo sin eliminar sus registros históricos."

                )

            else:

                identificador_eliminado = mesa_obj.identificador

                mesa_obj.delete()

                messages.success(request, f"Mesa '{identificador_eliminado}' eliminada definitivamente del sistema.")



            return redirect(f"/administrador/mesas/?local_id={local_id}")



    # Queryset base de mesas

    mesas_qs = Mesa.objects.select_related('punto_venta').order_by('punto_venta__id', 'identificador')

    if local_seleccionado:

        mesas_qs = mesas_qs.filter(punto_venta=local_seleccionado)

    if busqueda_q:

        mesas_qs = mesas_qs.filter(models.Q(identificador__icontains=busqueda_q) | models.Q(punto_venta__nombre__icontains=busqueda_q))



    # Métricas de mesas

    total_mesas = mesas_qs.count()

    mesas_libres = mesas_qs.filter(estado='HABILITADA').count()

    mesas_ocupadas = mesas_qs.filter(estado='OCUPADA').count()

    mesas_inactivas = mesas_qs.filter(estado='INACTIVA').count()



    context = {
        **_contexto_header_admin(locales=locales),
        'mesas': mesas_qs,
        'local_seleccionado': local_seleccionado,
        'busqueda_q': busqueda_q,
        'total_mesas': total_mesas,
        'mesas_libres': mesas_libres,
        'mesas_ocupadas': mesas_ocupadas,
        'mesas_inactivas': mesas_inactivas,
    }

    return render(request, 'ventas/administrador/administrador_mesas.html', context)





@requiere_rol(['ADMINISTRADOR'])

def administrador_productos(request):

    """

    CRUD de Catálogo Centralizado de Productos Gastronómicos (Semana 11):

    Gestión administrativa conectada a la base de datos real (listar, crear, modificar, activar/desactivar y eliminar protegido).

    Permite asociar productos a categorías oficiales y a los puntos de venta donde se comercializan.

    """

    categorias = Categoria.objects.filter(activo=True).order_by('nombre')

    locales = PuntoVenta.objects.filter(activo=True).order_by('id')



    # Filtros GET

    cat_filtro_id = request.GET.get('categoria_id', '')

    local_filtro_id = request.GET.get('local_id', '')

    busqueda_q = request.POST.get('q', request.GET.get('q', '')).strip()



    if request.method == 'POST':

        accion = request.POST.get('accion')



        if accion == 'configurar_beneficio_trabajador':
            pct_global_raw = (request.POST.get('porcentaje_descuento') or '').strip().replace(',', '.')
            tope_raw = (request.POST.get('tope_diario_pedidos') or '').strip()
            pct_global = _parsear_decimal_finito(pct_global_raw)
            if pct_global is None or pct_global < Decimal('0') or pct_global > Decimal('100'):
                messages.error(request, "El porcentaje global de descuento trabajador debe estar entre 0% y 100%.")
                return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))
            if not (tope_raw.isascii() and tope_raw.isdigit()) or not (1 <= int(tope_raw) <= 50):
                messages.error(request, "El tope diario por trabajador debe ser un entero entre 1 y 50 pedidos.")
                return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))

            cfg = ConfiguracionBeneficioTrabajador.obtener_vigente()
            pct_ant = cfg.porcentaje_descuento
            tope_ant = cfg.tope_diario_pedidos
            cfg.porcentaje_descuento = pct_global.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            cfg.tope_diario_pedidos = int(tope_raw)
            cfg.actualizado_por = request.user
            cfg.save()

            pv_audit = PuntoVenta.objects.first()
            if pv_audit and (pct_ant != cfg.porcentaje_descuento or tope_ant != cfg.tope_diario_pedidos):
                AlertaTraslado.objects.create(
                    empleado=request.user,
                    punto_venta_origen=pv_audit,
                    punto_venta_destino=pv_audit,
                    autorizado_por=request.user,
                    motivo=f"[AUDITORÍA TARIFA TRABAJADOR] Global {pct_ant}% -> {cfg.porcentaje_descuento}% | Tope {tope_ant} -> {cfg.tope_diario_pedidos}/día por {request.user.username}"[:255],
                )
            messages.success(
                request,
                f"Tarifa global de trabajadores actualizada: {int(cfg.porcentaje_descuento)}% de descuento y tope de {cfg.tope_diario_pedidos} pedido(s)/día.",
            )
            return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))

        elif accion == 'crear':

            nombre = limpiar_texto_seguro(request.POST.get('nombre', ''), max_length=100)

            categoria_id = request.POST.get('categoria_id')

            precio_base_raw = request.POST.get('precio_base', '0').strip()

            descripcion = limpiar_texto_seguro(request.POST.get('descripcion', ''), max_length=250)

            puntos_venta_ids = request.POST.getlist('puntos_venta')

            activo = request.POST.get('activo') in ['on', 'true', 'True', '1']

            en_oferta = request.POST.get('en_oferta') in ['on', 'true', 'True', '1']

            precio_oferta_raw = request.POST.get('precio_oferta', '').strip()

            precio_oferta = None

            if en_oferta and precio_oferta_raw:
                dec_po = _parsear_decimal_finito(precio_oferta_raw.replace('.', '').replace(',', '.'))
                if dec_po is None or dec_po < Decimal('0') or dec_po > Decimal('99999999.99'):
                    messages.error(request, "El precio de oferta debe ser un valor numérico finito válido.")
                    return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))
                precio_oferta = dec_po

            descripcion_oferta = limpiar_texto_seguro(request.POST.get('descripcion_oferta', ''), max_length=120)



            if not nombre:

                messages.error(request, "El nombre del producto es obligatorio.")

                return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))



            precio_base = _parsear_decimal_finito(precio_base_raw.replace('.', '').replace(',', '.'))
            if precio_base is None:
                messages.error(request, "El precio base debe ser un valor numérico finito válido.")
                return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))

            if precio_base <= Decimal('0') or precio_base > Decimal('99999999.99'):

                messages.error(request, "El precio base del producto debe ser estrictamente mayor a $0 y hasta $99.999.999 CLP.")

                return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))



            cat_id_int = _parsear_id_positivo(categoria_id)
            if cat_id_int is None:
                messages.error(request, "Categoría inválida.")
                return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))
            cat_obj = get_object_or_404(Categoria, id=cat_id_int)



            tipo_oferta = request.POST.get('tipo_oferta', 'NINGUNA').strip()

            descuento_pct_raw = request.POST.get('descuento_pct', '0').strip().replace(',', '.')
            if descuento_pct_raw:
                descuento_pct = _parsear_decimal_finito(descuento_pct_raw)
                if descuento_pct is None or descuento_pct < Decimal('0') or descuento_pct > Decimal('100'):
                    messages.error(request, "El porcentaje de descuento debe ser un valor numérico finito entre 0% y 100%.")
                    return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))
            else:
                descuento_pct = Decimal('0')



            modo_trab, pct_trab, fijo_trab, err_trab = _parsear_tarifa_trabajador_post(request.POST)
            if err_trab:
                messages.error(request, err_trab)
                return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))

            prod = Producto.objects.create(

                nombre=nombre,

                categoria=cat_obj,

                precio_base=precio_base,

                descripcion=descripcion,

                activo=activo,

                en_oferta=en_oferta,

                tipo_oferta=tipo_oferta,

                precio_oferta=precio_oferta,

                descuento_pct=descuento_pct,

                descripcion_oferta=descripcion_oferta,

                modo_descuento_trabajador=modo_trab,

                descuento_trabajador_pct=pct_trab,

                precio_trabajador_fijo=fijo_trab,

            )

            pv_ids_validos = [pid for pid in (_parsear_id_positivo(p) for p in puntos_venta_ids) if pid]
            if pv_ids_validos:

                prod.puntos_venta.set(PuntoVenta.objects.filter(id__in=pv_ids_validos))



            precio_fmt = f"${int(precio_base):,}".replace(',', '.')

            messages.success(request, f"¡Producto '{nombre}' ({precio_fmt}) creado exitosamente en categoría '{cat_obj.nombre}'!")

            return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))



        elif accion == 'modificar':

            producto_id = _parsear_id_positivo(request.POST.get('producto_id'))
            if producto_id is None:
                messages.error(request, "Identificador de producto inválido.")
                return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))

            prod = get_object_or_404(Producto, id=producto_id)



            nombre = limpiar_texto_seguro(request.POST.get('nombre') or prod.nombre or '', max_length=100)

            categoria_id = request.POST.get('categoria_id')

            descripcion = limpiar_texto_seguro(request.POST.get('descripcion') or prod.descripcion or '', max_length=250)

            puntos_venta_ids = request.POST.getlist('puntos_venta')

            activo = request.POST.get('activo') in ['on', 'true', 'True', '1']

            en_oferta = request.POST.get('en_oferta') in ['on', 'true', 'True', '1']

            precio_oferta_raw = (request.POST.get('precio_oferta') or '').strip()

            precio_oferta = None

            if en_oferta and precio_oferta_raw:
                dec_po = _parsear_decimal_finito(precio_oferta_raw.replace('.', '').replace(',', '.'))
                if dec_po is None or dec_po < Decimal('0') or dec_po > Decimal('99999999.99'):
                    messages.error(request, "El precio de oferta debe ser un valor numérico finito válido.")
                    return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))
                precio_oferta = dec_po

            descripcion_oferta = limpiar_texto_seguro(request.POST.get('descripcion_oferta') or prod.descripcion_oferta or '', max_length=120)



            if not nombre:

                messages.error(request, "El nombre del producto no puede quedar vacío.")

                return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))



            if 'precio_base' in request.POST:
                precio_base_raw = (request.POST.get('precio_base') or '').strip()
                precio_base = _parsear_decimal_finito(precio_base_raw.replace('.', '').replace(',', '.'))
                if precio_base is None:
                    messages.error(request, "El precio base debe ser un valor numérico finito válido.")
                    return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))
                if precio_base <= Decimal('0') or precio_base > Decimal('99999999.99'):
                    messages.error(request, "El precio base del producto debe ser estrictamente mayor a $0 y hasta $99.999.999 CLP.")
                    return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))
            else:
                precio_base = prod.precio_base



            # Auditoría permanente e inmutable ante cambios de precios oficiales en catálogo

            if precio_base != prod.precio_base:

                pv_prod = prod.puntos_venta.first() or PuntoVenta.objects.first()

                AlertaTraslado.objects.create(

                    empleado=request.user,

                    punto_venta_origen=pv_prod,

                    punto_venta_destino=pv_prod,

                    autorizado_por=request.user,

                    motivo=f"[AUDITORÍA PRECIOS] Producto '{prod.nombre}': Precio base cambiado de ${int(prod.precio_base):,} a ${int(precio_base):,} CLP por Administrador {request.user.username}"[:255]

                )



            cat_id_int = _parsear_id_positivo(categoria_id)
            cat_obj = (Categoria.objects.filter(id=cat_id_int).first() if cat_id_int else None) or prod.categoria



            tipo_oferta = (request.POST.get('tipo_oferta') or prod.tipo_oferta or 'NINGUNA').strip()

            descuento_pct_raw = (request.POST.get('descuento_pct') or '').strip().replace(',', '.')
            if 'descuento_pct' in request.POST and descuento_pct_raw:
                descuento_pct = _parsear_decimal_finito(descuento_pct_raw)
                if descuento_pct is None or descuento_pct < Decimal('0') or descuento_pct > Decimal('100'):
                    messages.error(request, "El porcentaje de descuento debe ser un valor numérico finito entre 0% y 100%.")
                    return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))
            else:
                descuento_pct = prod.descuento_pct



            modo_trab, pct_trab, fijo_trab, err_trab = _parsear_tarifa_trabajador_post(
                request.POST,
                fallback_modo=prod.modo_descuento_trabajador,
                fallback_pct=prod.descuento_trabajador_pct,
                fallback_fijo=prod.precio_trabajador_fijo,
            )
            if err_trab:
                messages.error(request, err_trab)
                return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))

            tarifa_trab_cambio = (
                modo_trab != prod.modo_descuento_trabajador
                or pct_trab != prod.descuento_trabajador_pct
                or fijo_trab != prod.precio_trabajador_fijo
            )

            prod.nombre = nombre

            prod.categoria = cat_obj

            prod.precio_base = precio_base

            prod.descripcion = descripcion

            prod.activo = activo

            # El formulario de datos generales no incluye los controles de oferta.
            if 'en_oferta' in request.POST:
                prod.en_oferta = en_oferta
            if 'tipo_oferta' in request.POST:
                prod.tipo_oferta = tipo_oferta
            if 'precio_oferta' in request.POST:
                prod.precio_oferta = precio_oferta
            if 'descuento_pct' in request.POST:
                prod.descuento_pct = descuento_pct
            if 'descripcion_oferta' in request.POST:
                prod.descripcion_oferta = descripcion_oferta

            prod.modo_descuento_trabajador = modo_trab

            prod.descuento_trabajador_pct = pct_trab

            prod.precio_trabajador_fijo = fijo_trab

            prod.save()

            if tarifa_trab_cambio:
                pv_prod = prod.puntos_venta.first() or PuntoVenta.objects.first()
                if pv_prod:
                    AlertaTraslado.objects.create(
                        empleado=request.user,
                        punto_venta_origen=pv_prod,
                        punto_venta_destino=pv_prod,
                        autorizado_por=request.user,
                        motivo=f"[AUDITORÍA TARIFA TRABAJADOR] Producto '{prod.nombre}': modo={modo_trab}, pct={pct_trab}%, fijo={fijo_trab} por {request.user.username}"[:255],
                    )



            pv_ids_validos = [pid for pid in (_parsear_id_positivo(p) for p in puntos_venta_ids) if pid]
            if pv_ids_validos:

                prod.puntos_venta.set(PuntoVenta.objects.filter(id__in=pv_ids_validos))

            else:

                prod.puntos_venta.clear()



            messages.success(request, f"¡Producto '{nombre}' actualizado correctamente!")

            return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))



        elif accion == 'gestionar_oferta':

            producto_id = _parsear_id_positivo(request.POST.get('producto_id'))
            if producto_id is None:
                if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                    return JsonResponse({'status': 'error', 'mensaje': 'Identificador de producto inválido.'}, status=400)
                messages.error(request, "Identificador de producto inválido.")
                return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))

            prod = get_object_or_404(Producto, id=producto_id)

            en_oferta = request.POST.get('en_oferta') in ['on', 'true', 'True', '1']

            precio_oferta_raw = request.POST.get('precio_oferta', '').strip()

            precio_oferta = None if en_oferta else prod.precio_oferta

            if en_oferta and precio_oferta_raw:
                dec_po = _parsear_decimal_finito(precio_oferta_raw.replace('.', '').replace(',', '.'))
                if dec_po is None or dec_po < Decimal('0') or dec_po > Decimal('99999999.99'):
                    err_msg = "El precio de oferta debe ser un valor numérico finito válido."
                    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                        return JsonResponse({'status': 'error', 'mensaje': err_msg}, status=400)
                    messages.error(request, err_msg)
                    return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))
                precio_oferta = dec_po

            descripcion_oferta = limpiar_texto_seguro(request.POST.get('descripcion_oferta', ''), max_length=120)



            tipo_oferta = request.POST.get('tipo_oferta', getattr(prod, 'tipo_oferta', 'NINGUNA')).strip()

            descuento_pct_raw = request.POST.get('descuento_pct', '0').strip().replace(',', '.')
            if descuento_pct_raw:
                descuento_pct = _parsear_decimal_finito(descuento_pct_raw)
                if descuento_pct is None or descuento_pct < Decimal('0') or descuento_pct > Decimal('100'):
                    err_msg = "El porcentaje de descuento debe ser un valor numérico finito entre 0% y 100%."
                    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                        return JsonResponse({'status': 'error', 'mensaje': err_msg}, status=400)
                    messages.error(request, err_msg)
                    return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))
            else:
                descuento_pct = Decimal('0')



            if 'limite_oferta_por_ticket' in request.POST:
                try:
                    prod.limite_oferta_por_ticket = max(0, int(request.POST.get('limite_oferta_por_ticket') or '0'))
                except (ValueError, TypeError):
                    prod.limite_oferta_por_ticket = 0
            if 'cantidad_minima_oferta' in request.POST:
                try:
                    prod.cantidad_minima_oferta = max(2, int(request.POST.get('cantidad_minima_oferta') or '2'))
                except (ValueError, TypeError):
                    prod.cantidad_minima_oferta = 2

            prod.en_oferta = en_oferta
            prod.tipo_oferta = tipo_oferta
            prod.descuento_pct = descuento_pct
            prod.precio_oferta = precio_oferta
            prod.descripcion_oferta = descripcion_oferta
            prod.save()

            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({
                    'status': 'ok',
                    'producto_id': prod.id,
                    'en_oferta': prod.en_oferta,
                    'tipo_oferta': prod.tipo_oferta,
                    'tipo_oferta_display': prod.get_tipo_oferta_display(),
                    'precio_base': float(prod.precio_base),
                    'precio_oferta': float(prod.precio_oferta) if prod.precio_oferta is not None else None,
                    'precio_actual': float(prod.precio_actual),
                    'descuento_pct': float(prod.descuento_pct),
                    'limite_oferta_por_ticket': prod.limite_oferta_por_ticket,
                    'cantidad_minima_oferta': prod.cantidad_minima_oferta,
                    'descripcion_oferta': prod.descripcion_oferta or '',
                    'mensaje': f"¡Oferta para '{prod.nombre}' actualizada exitosamente en tiempo real!"
                })

            messages.success(request, f"¡Oferta para '{prod.nombre}' actualizada!")

            return redirect(obtener_url_redireccion_segura(request, 'administrador_productos'))

        elif accion == 'toggle_estado':

            producto_id = _parsear_id_positivo(request.POST.get('producto_id'))
            if producto_id is None:
                messages.error(request, "Identificador de producto inválido.")
                return redirect('administrador_productos')

            prod = get_object_or_404(Producto, id=producto_id)

            prod.activo = not prod.activo

            prod.save()

            estado_txt = "activado y disponible" if prod.activo else "desactivado del catálogo"

            messages.info(request, f"Producto '{prod.nombre}' {estado_txt}.")

            return redirect('administrador_productos')



        elif accion == 'eliminar':

            producto_id = _parsear_id_positivo(request.POST.get('producto_id'))
            if producto_id is None:
                messages.error(request, "Identificador de producto inválido.")
                return redirect('administrador_productos')

            prod = get_object_or_404(Producto, id=producto_id)

            tiene_ventas = DetalleVenta.objects.filter(producto=prod).exists() or DetallePedido.objects.filter(producto=prod).exists()

            if tiene_ventas:

                # Soft-delete para no quebrar integridad tributaria ni historial

                prod.activo = False

                prod.save()

                messages.warning(

                    request,

                    f"El producto '{prod.nombre}' registra ventas históricas en el sistema. "

                    "Por motivos de integridad contable y tributaria, se ha desactivado del catálogo sin eliminar sus registros históricos."

                )

            else:

                nom = prod.nombre

                prod.delete()

                messages.success(request, f"Producto '{nom}' eliminado definitivamente de la base de datos.")



            return redirect('administrador_productos')



    # Queryset base

    productos_qs = Producto.objects.select_related('categoria').prefetch_related('puntos_venta').order_by('categoria__nombre', 'nombre')

    cat_filtro_int = _parsear_id_positivo(cat_filtro_id)
    local_filtro_int = _parsear_id_positivo(local_filtro_id)
    if cat_filtro_int is not None:

        productos_qs = productos_qs.filter(categoria_id=cat_filtro_int)

    elif cat_filtro_id.strip():

        productos_qs = productos_qs.none()

    if local_filtro_int is not None:

        productos_qs = productos_qs.filter(puntos_venta__id=local_filtro_int)

    elif local_filtro_id.strip():

        productos_qs = productos_qs.none()

    if busqueda_q:

        productos_qs = productos_qs.filter(models.Q(nombre__icontains=busqueda_q) | models.Q(descripcion__icontains=busqueda_q))



    total_productos = productos_qs.count()

    activos_count = productos_qs.filter(activo=True).count()

    inactivos_count = total_productos - activos_count



    context = {
        **_contexto_header_admin(locales=locales),
        'productos': productos_qs,
        'categorias': categorias,
        'cat_filtro_id': cat_filtro_int,
        'local_filtro_id': local_filtro_int,
        'busqueda_q': busqueda_q,
        'total_productos': total_productos,
        'activos_count': activos_count,
        'inactivos_count': inactivos_count,
        'config_beneficio_trabajador': ConfiguracionBeneficioTrabajador.obtener_vigente(),
        'modos_descuento_trabajador': Producto.MODOS_DESCUENTO_TRABAJADOR,
    }

    return render(request, 'ventas/administrador/administrador_productos.html', context)





@requiere_rol(['ADMINISTRADOR'])

def administrador_menus(request):

    """

    CRUD de Menús de Carta por Punto de Venta (Semana 11):

    Gestión administrativa de cartas gastronómicas asociadas a cada local con sus productos vinculados.

    """

    locales = PuntoVenta.objects.filter(activo=True).order_by('id')

    productos_disponibles = Producto.objects.filter(activo=True).select_related('categoria').order_by('categoria__nombre', 'nombre')



    cartas = Menu.objects.exclude(nombre=Menu.PAUSA_KDS)
    if request.method == 'POST' and limpiar_texto_seguro(request.POST.get('nombre', ''), max_length=100) == Menu.PAUSA_KDS:
        return HttpResponse("Nombre reservado para el control de stock.", status=400)

    if request.method == 'POST':

        accion = request.POST.get('accion')



        if accion == 'crear':

            nombre = limpiar_texto_seguro(request.POST.get('nombre', ''), max_length=100)

            punto_venta_id = request.POST.get('punto_venta_id')

            productos_ids = request.POST.getlist('productos')

            activo = request.POST.get('activo') in ['on', 'true', 'True', '1']



            if not nombre:

                messages.error(request, "El nombre de la carta o menú es obligatorio.")

                return redirect('administrador_menus')



            local_obj = get_object_or_404(PuntoVenta, id=punto_venta_id)

            menu_obj = Menu.objects.create(

                nombre=nombre,

                punto_venta=local_obj,

                activo=activo

            )

            if productos_ids:

                menu_obj.productos.set(Producto.objects.filter(id__in=productos_ids))



            messages.success(request, f"¡Menú '{nombre}' asignado exitosamente a {local_obj.nombre} ({menu_obj.productos.count()} productos vinculados)!")

            return redirect('administrador_menus')



        elif accion == 'modificar':

            menu_id = request.POST.get('menu_id')

            menu_obj = get_object_or_404(cartas, id=menu_id)



            nombre = limpiar_texto_seguro(request.POST.get('nombre', menu_obj.nombre), max_length=100)

            punto_venta_id = request.POST.get('punto_venta_id')

            productos_ids = request.POST.getlist('productos')

            activo = request.POST.get('activo') in ['on', 'true', 'True', '1']



            if not nombre:

                if request.headers.get('x-requested-with') == 'XMLHttpRequest':

                    return JsonResponse({'status': 'error', 'mensaje': 'El nombre del menú no puede quedar vacío.'}, status=400)

                messages.error(request, "El nombre del menú no puede quedar vacío.")

                return redirect(obtener_url_redireccion_segura(request, 'administrador_menus'))



            local_obj = PuntoVenta.objects.filter(id=punto_venta_id).first() or menu_obj.punto_venta

            menu_obj.nombre = nombre

            menu_obj.punto_venta = local_obj

            menu_obj.activo = activo

            menu_obj.save()



            # Los productos pausados no aparecen entre las casillas editables.
            pausados = menu_obj.productos.filter(activo=False).values('pk')
            menu_obj.productos.set(Producto.objects.filter(
                Q(pk__in=productos_ids, activo=True) | Q(pk__in=pausados)
            ))



            if request.headers.get('x-requested-with') == 'XMLHttpRequest':

                prods_data = [

                    {'id': p.id, 'nombre': p.nombre, 'precio': float(p.precio_base)}

                    for p in menu_obj.productos.all()

                ]

                return JsonResponse({

                    'status': 'ok',

                    'menu_id': menu_obj.id,

                    'nombre': menu_obj.nombre,

                    'local_nombre': menu_obj.punto_venta.nombre,

                    'productos_count': menu_obj.productos.count(),

                    'productos': prods_data,

                    'activo': menu_obj.activo,

                    'mensaje': f"¡Carta '{nombre}' actualizada correctamente en tiempo real!"

                })



            messages.success(request, f"¡Menú '{nombre}' actualizado correctamente!")

            return redirect(obtener_url_redireccion_segura(request, 'administrador_menus'))

        elif accion == 'toggle_estado':

            menu_id = request.POST.get('menu_id')

            menu_obj = get_object_or_404(cartas, id=menu_id)

            menu_obj.activo = not menu_obj.activo

            menu_obj.save()

            estado_txt = "activado" if menu_obj.activo else "desactivado"

            messages.info(request, f"Menú '{menu_obj.nombre}' {estado_txt}.")

            return redirect('administrador_menus')



        elif accion == 'eliminar':

            menu_id = request.POST.get('menu_id')

            menu_obj = get_object_or_404(cartas, id=menu_id)

            nom = menu_obj.nombre

            menu_obj.delete()

            messages.success(request, f"Menú '{nom}' eliminado del sistema.")

            return redirect('administrador_menus')



    menus_qs = cartas.select_related('punto_venta').prefetch_related('productos__categoria').order_by('punto_venta__id', 'nombre')



    context = {
        **_contexto_header_admin(locales=locales),
        'menus': menus_qs,
        'productos_disponibles': productos_disponibles,
        'total_menus': menus_qs.count(),
    }

    return render(request, 'ventas/administrador/administrador_menus.html', context)







@requiere_rol(['ADMINISTRADOR'])

def administrador_gestion(request):

    """

    Centro de Gestión y Administración Integral (Categoría Madre):

    Unifica en una única página con pestañas y búsqueda reactiva por cada tecleo ('input'):

    1. Trabajadores y Dotación

    2. Mesas del Parque

    3. Catálogo de Productos

    4. Menús y Cartas

    """

    tab_activo = request.GET.get('tab', 'trabajadores').strip().lower()

    if tab_activo not in ['trabajadores', 'mesas', 'productos', 'menus']:

        tab_activo = 'trabajadores'



    locales = PuntoVenta.objects.filter(activo=True).order_by('id')

    categorias = Categoria.objects.filter(activo=True).order_by('nombre')



    # 1. Trabajadores

    trabajadores = list(User.objects.select_related('perfil', 'perfil__punto_venta_actual').all().order_by('username'))
    total_trabajadores = len(trabajadores)
    total_activos_trab = sum(1 for t in trabajadores if hasattr(t, 'perfil') and t.perfil.activo)
    total_inactivos_trab = total_trabajadores - total_activos_trab

    # 2. Mesas
    mesas_qs = list(Mesa.objects.select_related('punto_venta').all().order_by('punto_venta__id', 'identificador'))
    total_mesas = len(mesas_qs)
    mesas_habilitadas = sum(1 for m in mesas_qs if m.estado == 'HABILITADA')
    mesas_ocupadas = sum(1 for m in mesas_qs if m.estado == 'OCUPADA')
    mesas_mantenimiento = sum(1 for m in mesas_qs if m.estado == 'INACTIVA')

    # 3. Productos
    productos_qs = list(Producto.objects.select_related('categoria').prefetch_related('puntos_venta').all().order_by('categoria__nombre', 'nombre'))
    total_productos = len(productos_qs)
    activos_productos = sum(1 for p in productos_qs if p.activo)
    inactivos_productos = total_productos - activos_productos

    # 4. Menús
    menus_qs = list(Menu.objects.exclude(nombre=Menu.PAUSA_KDS).select_related('punto_venta').prefetch_related('productos').all().order_by('punto_venta__id', 'nombre'))
    total_menus = len(menus_qs)

    context = {

        'tab_activo': tab_activo,

        'locales': locales,

        'categorias': categorias,

        # Trabajadores

        'trabajadores': trabajadores,

        'total_trabajadores': total_trabajadores,

        'total_activos_trab': total_activos_trab,

        'total_inactivos_trab': total_inactivos_trab,

        # Mesas

        'mesas': mesas_qs,

        'total_mesas': total_mesas,

        'mesas_habilitadas': mesas_habilitadas,

        'mesas_ocupadas': mesas_ocupadas,

        'mesas_mantenimiento': mesas_mantenimiento,

        # Productos

        'productos': productos_qs,

        'total_productos': total_productos,

        'activos_productos': activos_productos,

        'inactivos_productos': inactivos_productos,

        # Menús

        'menus': menus_qs,

        'total_menus': total_menus,

        'productos_disponibles': [p for p in productos_qs if p.activo],
        **_contexto_header_admin(),
    }

    return render(request, 'ventas/administrador/administrador_gestion.html', context)





@requiere_rol(['ADMINISTRADOR'])
def administrador_historial(request):
    """
    Historial de Acciones y Trazabilidad Operativa (Semana 11).
    Consolida de manera unificada y cronológica los eventos reales registrados en la BD:
    - Aperturas y Cierres de Jornada (Jornada)
    - Aperturas y Cierres de Caja (Caja)
    - Traslados y reasignaciones de colaboradores (AlertaTraslado)
    - Ventas realizadas y cobradas (Venta)
    - Despachos y entregas de pedidos en Cocina KDS (Entrega)
    """
    tipo_filtro = request.GET.get('tipo', 'TODOS').strip().upper()
    local_filtro = request.GET.get('local', '').strip()
    busqueda = request.GET.get('q', '').strip().lower()
    fecha_desde_raw = request.GET.get('fecha_desde', '').strip()
    fecha_hasta_raw = request.GET.get('fecha_hasta', '').strip()

    tz_local = timezone.get_current_timezone()
    hoy = timezone.localdate()
    fecha_desde = None
    fecha_hasta = None
    if fecha_desde_raw:
        try:
            fecha_desde = datetime.date.fromisoformat(fecha_desde_raw)
        except ValueError:
            fecha_desde = None
    if fecha_hasta_raw:
        try:
            fecha_hasta = datetime.date.fromisoformat(fecha_hasta_raw)
        except ValueError:
            fecha_hasta = None
    if fecha_desde is None and fecha_hasta is None:
        fecha_desde = hoy - datetime.timedelta(days=30)

    inicio_rango = (
        timezone.make_aware(datetime.datetime.combine(fecha_desde, datetime.time.min), tz_local)
        if fecha_desde else None
    )
    fin_rango = (
        None
        if (not fecha_hasta or fecha_hasta >= datetime.date.max)
        else timezone.make_aware(datetime.datetime.combine(fecha_hasta + datetime.timedelta(days=1), datetime.time.min), tz_local)
    )
    local_id_int = _parsear_id_positivo(local_filtro)

    def _aplicar_rango(qs, campo):
        if inicio_rango is not None:
            qs = qs.filter(**{f"{campo}__gte": inicio_rango})
        if fin_rango is not None:
            qs = qs.filter(**{f"{campo}__lt": fin_rango})
        return qs

    limite_fuente = None if busqueda else 250
    cargar_todos = tipo_filtro in ('', 'TODOS')

    jornadas_base = _aplicar_rango(Jornada.objects.all(), 'fecha_hora_apertura') if local_id_int is None else Jornada.objects.none()
    cajas_base = _aplicar_rango(Caja.objects.all(), 'fecha_hora_apertura')
    traslados_base = _aplicar_rango(AlertaTraslado.objects.all(), 'fecha_hora')
    ventas_base = _aplicar_rango(Venta.objects.all(), 'fecha_hora')
    entregas_base = _aplicar_rango(Entrega.objects.all(), 'fecha_hora_entrega')
    reasignaciones_base = _aplicar_rango(ReasignacionMesa.objects.all(), 'fecha_hora')
    precios_esp_base = _aplicar_rango(RegistroPrecioEspecial.objects.all(), 'fecha_hora')
    consumos_base = _aplicar_rango(ConsumoInterno.objects.all(), 'fecha_hora')

    reimpresiones_base = Ticket.objects.filter(Q(es_reimpresion=True) | Q(numero_reimpresiones__gt=0))
    if inicio_rango is not None:
        reimpresiones_base = reimpresiones_base.filter(
            Q(fecha_hora_reimpresion__gte=inicio_rango)
            | Q(fecha_hora_reimpresion__isnull=True, fecha_hora__gte=inicio_rango)
        )
    if fin_rango is not None:
        reimpresiones_base = reimpresiones_base.filter(
            Q(fecha_hora_reimpresion__lt=fin_rango)
            | Q(fecha_hora_reimpresion__isnull=True, fecha_hora__lt=fin_rango)
        )

    if local_id_int is not None:
        cajas_base = cajas_base.filter(punto_venta_id=local_id_int)
        traslados_base = traslados_base.filter(
            Q(punto_venta_destino_id=local_id_int) |
            Q(punto_venta_destino__isnull=True, punto_venta_origen_id=local_id_int)
        )
        ventas_base = ventas_base.filter(punto_venta_id=local_id_int)
        entregas_base = entregas_base.filter(
            Q(ticket__punto_venta_id=local_id_int)
            | Q(pedido__venta__punto_venta_id=local_id_int)
            | Q(pedido__venta__mesa__punto_venta_id=local_id_int)
        )
        reasignaciones_base = reasignaciones_base.filter(mesa_origen__punto_venta_id=local_id_int)
        precios_esp_base = precios_esp_base.filter(venta__punto_venta_id=local_id_int)
        reimpresiones_base = reimpresiones_base.filter(
            Q(venta__punto_venta_id=local_id_int)
            | Q(punto_venta_id=local_id_int)
            | Q(pedido__venta__punto_venta_id=local_id_int)
        )
        consumos_base = consumos_base.filter(punto_venta_id=local_id_int)
    elif local_filtro:
        jornadas_base = Jornada.objects.none()
        cajas_base = Caja.objects.none()
        traslados_base = AlertaTraslado.objects.none()
        ventas_base = Venta.objects.none()
        entregas_base = Entrega.objects.none()
        reasignaciones_base = ReasignacionMesa.objects.none()
        precios_esp_base = RegistroPrecioEspecial.objects.none()
        reimpresiones_base = Ticket.objects.none()
        consumos_base = ConsumoInterno.objects.none()

    eventos = []

    # 1. Eventos de Jornada
    if (cargar_todos or tipo_filtro == 'JORNADA') and local_id_int is None:
        jornadas_qs = jornadas_base.select_related('usuario_apertura', 'usuario_cierre').order_by('-fecha_hora_apertura')[:limite_fuente]
        for j in jornadas_qs:
            eventos.append({
                'id_ref': f"JOR-A-{j.id}",
                'tipo': 'JORNADA',
                'subtipo': 'Apertura de Jornada',
                'badge_clase': 'badge-status-success',
                'icono': 'bi-calendar-check-fill text-success',
                'titulo': f"Apertura de Jornada #{j.id}",
                'descripcion': f"Jornada operativa iniciada ({j.fecha}). Observaciones: {j.observaciones or 'Sin observaciones'}",
                'usuario': j.usuario_apertura.get_full_name() or j.usuario_apertura.username,
                'local': 'Parque Safari General',
                'local_id': None,
                'fecha_hora': j.fecha_hora_apertura,
                'monto': None,
                'estado': j.estado,
            })
            if j.fecha_hora_cierre and j.usuario_cierre:
                eventos.append({
                    'id_ref': f"JOR-C-{j.id}",
                    'tipo': 'JORNADA',
                    'subtipo': 'Cierre de Jornada',
                    'badge_clase': 'badge-status-danger',
                    'icono': 'bi-calendar-x-fill text-danger',
                    'titulo': f"Cierre de Jornada #{j.id}",
                    'descripcion': "Jornada operativa finalizada y cuadrada por supervisión.",
                    'usuario': j.usuario_cierre.get_full_name() or j.usuario_cierre.username,
                    'local': 'Parque Safari General',
                    'local_id': None,
                    'fecha_hora': j.fecha_hora_cierre,
                    'monto': None,
                    'estado': 'CERRADA',
                })

    # 2. Eventos de Caja
    if cargar_todos or tipo_filtro == 'CAJA':
        cajas_qs = cajas_base.select_related('cajero', 'punto_venta', 'jornada').order_by('-fecha_hora_apertura')[:limite_fuente]
        for c in cajas_qs:
            eventos.append({
                'id_ref': f"CAJ-A-{c.id}",
                'tipo': 'CAJA',
                'subtipo': 'Apertura de Caja',
                'badge_clase': 'badge-status-success',
                'icono': 'bi-cash-coin text-success',
                'titulo': f"Apertura {c.nombre}",
                'descripcion': f"Caja habilitada en {c.punto_venta.nombre} con fondo de ${c.monto_apertura:,.0f} CLP.",
                'usuario': c.cajero.get_full_name() or c.cajero.username,
                'local': c.punto_venta.nombre,
                'local_id': str(c.punto_venta.id),
                'fecha_hora': c.fecha_hora_apertura,
                'monto': c.monto_apertura,
                'estado': c.estado,
            })
            if c.fecha_hora_cierre and c.monto_cierre is not None:
                cuadre_txt = ""
                if c.total_efectivo_declarado is not None:
                    diff_val = c.diferencia_cuadre or 0
                    if diff_val == 0:
                        badge_c = 'badge-status-success'
                        diff_tag = "Cuadratura Exacta ($0)"
                    elif diff_val > 0:
                        badge_c = 'badge-status-warning'
                        diff_tag = f"Sobrante (+${int(diff_val):,} CLP)".replace(',', '.')
                    else:
                        badge_c = 'badge-status-danger'
                        diff_tag = f"Faltante (-${int(abs(diff_val)):,} CLP)".replace(',', '.')
                    cuadre_txt = f" | Arqueo: ${int(c.total_efectivo_declarado):,} contado vs ${int(c.total_efectivo_esperado or 0):,} esperado ({diff_tag})"
                else:
                    badge_c = 'badge-status-danger'

                eventos.append({
                    'id_ref': f"CAJ-C-{c.id}",
                    'tipo': 'CAJA',
                    'subtipo': 'Cierre y Cuadre de Caja',
                    'badge_clase': badge_c,
                    'icono': 'bi-lock-fill text-danger',
                    'titulo': f"Cierre {c.nombre}",
                    'descripcion': f"Caja cerrada en {c.punto_venta.nombre} con saldo final de ${c.monto_cierre:,.0f} CLP.{cuadre_txt}",
                    'usuario': c.cajero.get_full_name() or c.cajero.username,
                    'local': c.punto_venta.nombre,
                    'local_id': str(c.punto_venta.id),
                    'fecha_hora': c.fecha_hora_cierre,
                    'monto': c.monto_cierre,
                    'estado': 'CERRADA',
                })

    # 3. Eventos de Traslado de Personal, Anulaciones y Auditoría Operativa
    prefijos_no_traslado = ('[ANULACIÓN', '[KDS STOCK]', '[AUDITORÍA ', '[ALERTA AUDITORÍA:', '[RELEVO MESA]')
    q_no_traslado = Q()
    for _pref in prefijos_no_traslado:
        q_no_traslado |= Q(motivo__startswith=_pref)
    q_traslado_real = Q(motivo__isnull=True) | ~q_no_traslado

    if cargar_todos or tipo_filtro in ('TRASLADO', 'VENTA', 'STOCK', 'PRECIOS', 'MESAS', 'JORNADA'):
        traslados_qs = traslados_base
        if tipo_filtro == 'TRASLADO':
            traslados_qs = traslados_qs.filter(q_traslado_real)
        elif tipo_filtro == 'VENTA':
            traslados_qs = traslados_qs.filter(motivo__startswith='[ANULACIÓN')
        elif tipo_filtro == 'STOCK':
            traslados_qs = traslados_qs.filter(motivo__startswith='[KDS STOCK]')
        elif tipo_filtro == 'PRECIOS':
            traslados_qs = traslados_qs.filter(motivo__startswith='[AUDITORÍA ')
        elif tipo_filtro == 'MESAS':
            traslados_qs = traslados_qs.filter(motivo__startswith='[RELEVO MESA]')
        elif tipo_filtro == 'JORNADA':
            traslados_qs = traslados_qs.filter(motivo__startswith='[ALERTA AUDITORÍA:')
        traslados_qs = traslados_qs.select_related(
            'empleado', 'punto_venta_origen', 'punto_venta_destino', 'autorizado_por'
        ).order_by('-fecha_hora')[:limite_fuente]
        for t in traslados_qs:
            origen_nom = t.punto_venta_origen.nombre if t.punto_venta_origen else "Sin Asignar"
            local_ev = t.punto_venta_destino.nombre if t.punto_venta_destino_id else origen_nom
            local_ev_id = (
                str(t.punto_venta_destino_id or t.punto_venta_origen_id)
                if (t.punto_venta_destino_id or t.punto_venta_origen_id)
                else None
            )
            autor_nom = (t.autorizado_por.get_full_name() or t.autorizado_por.username) if t.autorizado_por else "Administración"
            emp_nom = t.empleado.get_full_name() or t.empleado.username
            motivo_txt = t.motivo or ''
            if motivo_txt.startswith("[ANULACIÓN"):
                eventos.append({
                    'id_ref': f"ANUL-{t.id}",
                    'tipo': 'VENTA',
                    'subtipo': 'Anulación Autorizada (Anti-Fraude)',
                    'badge_clase': 'badge-status-danger',
                    'icono': 'bi-shield-x text-danger',
                    'titulo': f"Anulación: {emp_nom}",
                    'descripcion': motivo_txt,
                    'usuario': autor_nom,
                    'local': t.punto_venta_destino.nombre if t.punto_venta_destino else "Parque Safari General",
                    'local_id': str(t.punto_venta_destino.id) if t.punto_venta_destino else None,
                    'fecha_hora': t.fecha_hora,
                    'monto': None,
                    'estado': 'ANULADA',
                })
            elif motivo_txt.startswith("[KDS STOCK]"):
                es_disponible = 'DISPONIBLE' in motivo_txt
                eventos.append({
                    'id_ref': f"STK-{t.id}",
                    'tipo': 'STOCK',
                    'subtipo': 'Disponibilidad de Producto',
                    'badge_clase': 'badge-status-success' if es_disponible else 'badge-status-danger',
                    'icono': 'bi-box-seam text-primary',
                    'titulo': f"Stock en {local_ev}",
                    'descripcion': motivo_txt.replace("[KDS STOCK] ", ""),
                    'usuario': emp_nom,
                    'local': local_ev,
                    'local_id': local_ev_id,
                    'fecha_hora': t.fecha_hora,
                    'monto': None,
                    'estado': 'DISPONIBLE' if es_disponible else 'AGOTADO',
                })
            elif motivo_txt.startswith("[AUDITORÍA "):
                es_tarifa = 'TARIFA TRABAJADOR' in motivo_txt
                eventos.append({
                    'id_ref': f"AUD-{t.id}",
                    'tipo': 'PRECIOS',
                    'subtipo': 'Tarifa Trabajador' if es_tarifa else 'Cambio de Precio',
                    'badge_clase': 'badge-status-warning',
                    'icono': 'bi-tags-fill text-warning',
                    'titulo': f"{'Tarifa Trabajador' if es_tarifa else 'Cambio de Precio'}: {autor_nom}",
                    'descripcion': motivo_txt,
                    'usuario': autor_nom,
                    'local': local_ev,
                    'local_id': local_ev_id,
                    'fecha_hora': t.fecha_hora,
                    'monto': None,
                    'estado': 'REGISTRADA',
                })
            elif motivo_txt.startswith("[RELEVO MESA]"):
                eventos.append({
                    'id_ref': f"REL-{t.id}",
                    'tipo': 'MESAS',
                    'subtipo': 'Relevo de Mesa',
                    'badge_clase': 'badge-status-warning',
                    'icono': 'bi-arrow-repeat text-primary',
                    'titulo': f"Relevo de Mesa: {emp_nom}",
                    'descripcion': motivo_txt.replace("[RELEVO MESA] ", ""),
                    'usuario': autor_nom,
                    'local': local_ev,
                    'local_id': local_ev_id,
                    'fecha_hora': t.fecha_hora,
                    'monto': None,
                    'estado': 'LEÍDA' if t.leida else 'PENDIENTE',
                })
            elif motivo_txt.startswith("[ALERTA AUDITORÍA:"):
                eventos.append({
                    'id_ref': f"JRN-{t.id}",
                    'tipo': 'JORNADA',
                    'subtipo': 'Cierre Forzado de Jornada',
                    'badge_clase': 'badge-status-danger',
                    'icono': 'bi-exclamation-triangle-fill text-danger',
                    'titulo': 'Cierre Forzado de Jornada',
                    'descripcion': motivo_txt,
                    'usuario': autor_nom,
                    'local': local_ev,
                    'local_id': local_ev_id,
                    'fecha_hora': t.fecha_hora,
                    'monto': None,
                    'estado': 'ALERTA',
                })
            else:
                eventos.append({
                    'id_ref': f"TRA-{t.id}",
                    'tipo': 'TRASLADO',
                    'subtipo': 'Reasignación de Personal',
                    'badge_clase': 'badge-status-warning',
                    'icono': 'bi-arrow-left-right text-warning',
                    'titulo': f"Reasignación: {emp_nom}",
                    'descripcion': f"Traslado desde '{origen_nom}' hacia '{t.punto_venta_destino.nombre if t.punto_venta_destino_id else 'Sin Asignar'}'. Motivo: {t.motivo or 'Operativo'}",
                    'usuario': autor_nom,
                    'local': local_ev,
                    'local_id': local_ev_id,
                    'fecha_hora': t.fecha_hora,
                    'monto': None,
                    'estado': 'LEÍDA' if t.leida else 'PENDIENTE',
                })

    # 4. Eventos de Venta
    if cargar_todos or tipo_filtro == 'VENTA':
        ventas_qs = ventas_base.select_related('cajero', 'punto_venta', 'mesa').order_by('-fecha_hora')[:limite_fuente]
        for v in ventas_qs:
            modalidad_txt = f"Consumo en Mesa {v.mesa.identificador}" if (v.modalidad == 'MESA' and v.mesa) else "Venta Rápida / Mostrador"
            if v.estado == 'PAGADA':
                v_badge = 'badge-status-success'
                v_icono = 'bi-receipt text-success'
            elif v.estado == 'ANULADA':
                v_badge = 'badge-status-danger'
                v_icono = 'bi-receipt text-danger'
            else:
                v_badge = 'badge-status-warning'
                v_icono = 'bi-receipt text-warning'
            eventos.append({
                'id_ref': f"VEN-{v.id}",
                'desglose': desglose_venta(v) if v.propina else None,
                'tipo': 'VENTA',
                'subtipo': f"Venta {v.get_modalidad_display()}",
                'badge_clase': v_badge,
                'icono': v_icono,
                'titulo': f"Venta #{v.id} (${v.total:,.0f} CLP)",
                'descripcion': f"{modalidad_txt} • Pago: {v.get_metodo_pago_display()} • Estado: {v.get_estado_display()}",
                'usuario': v.cajero.get_full_name() or v.cajero.username,
                'local': v.punto_venta.nombre,
                'local_id': str(v.punto_venta.id),
                'fecha_hora': v.fecha_hora,
                'monto': v.total,
                'estado': v.estado,
            })

    # 5. Eventos de Entrega / Cocina KDS (RF13)
    if cargar_todos or tipo_filtro == 'COCINA':
        entregas_qs = entregas_base.select_related(
            'pedido__venta__punto_venta',
            'pedido__venta__mesa',
            'pedido__venta__mesa__punto_venta',
            'ticket__punto_venta',
            'usuario_entrega',
        ).order_by('-fecha_hora_entrega')[:limite_fuente]
        for e in entregas_qs:
            local_e = e.get_punto_venta()
            usu_ent = (e.usuario_entrega.get_full_name() or e.usuario_entrega.username) if e.usuario_entrega else "Cocina KDS"
            tiempo_despacho = e.get_tiempo_desde_creacion_minutos()
            tiempo_prep = e.pedido.get_tiempo_preparacion_minutos() if e.pedido else None
            prep_txt = f" • Prep: {tiempo_prep:.1f} min" if tiempo_prep is not None else ""
            eventos.append({
                'id_ref': f"ENT-{e.id}",
                'tipo': 'COCINA',
                'subtipo': 'Entrega de Pedido',
                'badge_clase': 'badge-status-success',
                'icono': 'bi-check-circle-fill text-success',
                'titulo': f"Entrega Pedido #{e.pedido.id}",
                'descripcion': f"Comanda despachada ({e.get_ubicacion()}) en {tiempo_despacho:.1f} min total{prep_txt}. Obs: {e.observaciones or 'Completado'}",
                'usuario': usu_ent,
                'local': local_e.nombre if local_e else 'Cocina Central',
                'local_id': str(local_e.id) if local_e else None,
                'fecha_hora': e.fecha_hora_entrega,
                'monto': None,
                'estado': 'ENTREGADO',
                'ticket_id': e.ticket_id,
            })

    # 6. Eventos de Reasignación de Mesas (RF05)
    if cargar_todos or tipo_filtro == 'MESAS':
        reasignaciones_qs = reasignaciones_base.select_related(
            'venta', 'mesa_origen', 'mesa_destino', 'mesero', 'mesa_origen__punto_venta'
        ).order_by('-fecha_hora')[:limite_fuente]
        for r in reasignaciones_qs:
            eventos.append({
                'id_ref': f"TRASM-{r.id}",
                'tipo': 'MESAS',
                'subtipo': 'Reasignación de Mesa',
                'badge_clase': 'badge-status-warning',
                'icono': 'bi-arrow-left-right text-primary',
                'titulo': f"Reasignación {r.mesa_origen.identificador} -> {r.mesa_destino.identificador}",
                'descripcion': f"Traslado de cuenta abierta (Venta #{r.venta.id}, ${int(r.venta.total):,} CLP). Motivo: {r.motivo or 'Cambio por comensal'}",
                'usuario': r.mesero.get_full_name() or r.mesero.username,
                'local': r.mesa_origen.punto_venta.nombre,
                'local_id': str(r.mesa_origen.punto_venta.id),
                'fecha_hora': r.fecha_hora,
                'monto': r.venta.total,
                'estado': 'TRASLADADA',
            })

    # 7. Eventos de Precios Especiales y Convenios Autorizados (RF07)
    if cargar_todos or tipo_filtro == 'PRECIOS':
        precios_esp_qs = precios_esp_base.select_related(
            'venta', 'producto', 'usuario', 'convenio_origen', 'venta__punto_venta'
        ).order_by('-fecha_hora')[:limite_fuente]
        for pe in precios_esp_qs:
            local_p = pe.venta.punto_venta if (pe.venta and pe.venta.punto_venta) else None
            eventos.append({
                'id_ref': f"PRESP-{pe.id}",
                'tipo': 'PRECIOS',
                'subtipo': 'Precio Especial Autorizado',
                'badge_clase': 'badge-status-info',
                'icono': 'bi-tags-fill text-info',
                'titulo': f"Precio Especial: {pe.producto.nombre}",
                'descripcion': f"${int(pe.precio_original):,} -> ${int(pe.precio_aplicado):,} (Ahorro unit: ${int(pe.descuento_unitario):,}). Motivo: {pe.motivo} (Venta #{pe.venta.id})",
                'usuario': pe.usuario.get_full_name() or pe.usuario.username,
                'local': local_p.nombre if local_p else "Parque Safari General",
                'local_id': str(local_p.id) if local_p else None,
                'fecha_hora': pe.fecha_hora,
                'monto': pe.precio_aplicado * pe.cantidad,
                'estado': 'APLICADO',
            })

    # 8. Eventos de Reimpresión de Tickets (RF08.6)
    if cargar_todos or tipo_filtro == 'TICKETS':
        reimpresiones_qs = (
            reimpresiones_base.select_related(
                'venta', 'pedido', 'pedido__venta', 'ultima_reimpresion_por',
                'venta__punto_venta', 'punto_venta', 'pedido__venta__punto_venta',
            )
            .annotate(fecha_reimp_ord=Coalesce('fecha_hora_reimpresion', 'fecha_hora'))
            .order_by('-fecha_reimp_ord')[:limite_fuente]
        )
        for tr in reimpresiones_qs:
            local_t = tr.get_punto_venta()
            usu_r = (tr.ultima_reimpresion_por.get_full_name() or tr.ultima_reimpresion_por.username) if tr.ultima_reimpresion_por else "Supervisión"
            eventos.append({
                'id_ref': f"REIMP-{tr.codigo}",
                'tipo': 'TICKETS',
                'subtipo': f"Reimpresión de Ticket ({tr.get_tipo_destino_display()})",
                'badge_clase': 'badge-status-warning',
                'icono': 'bi-printer-fill text-warning',
                'titulo': f"Reimpresión {tr.codigo} (Copia #{tr.numero_reimpresiones})",
                'descripcion': f"Reimpresión de ticket {tr.get_tipo_destino_display()} ({'Venta #' + str(tr.venta.id) if tr.venta else 'Pedido #' + str(tr.pedido_id)}).",
                'usuario': usu_r,
                'local': local_t.nombre if local_t else "Parque Safari General",
                'local_id': str(local_t.id) if local_t else None,
                'fecha_hora': tr.fecha_hora_reimpresion or tr.fecha_hora,
                'monto': tr.venta.total if tr.venta else None,
                'estado': 'REIMPRESO',
                'ticket_id': tr.id,
            })

    # 9. Eventos de Consumo Interno y Fiados del Personal (RF10)
    if cargar_todos or tipo_filtro == 'CONSUMO_INTERNO':
        consumos_qs = consumos_base.select_related(
            'empleado', 'punto_venta', 'registrado_por', 'descontado_por'
        ).order_by('-fecha_hora')[:limite_fuente]
        for ci in consumos_qs:
            emp_nom = ci.empleado.get_full_name() or ci.empleado.username
            reg_nom = ci.registrado_por.get_full_name() or ci.registrado_por.username if ci.registrado_por else "Cajero"
            if ci.estado == 'REGISTRADO':
                badge_ci = 'badge-status-warning'
                icono_ci = 'bi-wallet2 text-warning'
            elif ci.estado == 'DESCONTADO':
                badge_ci = 'badge-status-success'
                icono_ci = 'bi-check-all text-success'
            else:
                badge_ci = 'badge-status-danger'
                icono_ci = 'bi-x-circle text-danger'

            desc_txt = f"{ci.get_tipo_consumo_display()} para {emp_nom} (${int(ci.total):,} CLP). Registrado por: {reg_nom}."
            if ci.observaciones:
                desc_txt += f" Obs: {ci.observaciones}"
            if ci.estado == 'DESCONTADO' and ci.descontado_por:
                desc_txt += f" (Liquidado por {ci.descontado_por.username})"

            eventos.append({
                'id_ref': f"FIA-{ci.id:04d}",
                'tipo': 'CONSUMO_INTERNO',
                'subtipo': f"Consumo {ci.get_tipo_consumo_display()}",
                'badge_clase': badge_ci,
                'icono': icono_ci,
                'titulo': f"Consumo Personal: {emp_nom} (${int(ci.total):,} CLP)",
                'descripcion': desc_txt,
                'usuario': reg_nom,
                'local': ci.punto_venta.nombre if ci.punto_venta else "Parque Safari General",
                'local_id': str(ci.punto_venta.id) if ci.punto_venta else None,
                'fecha_hora': ci.fecha_hora,
                'monto': ci.total,
                'estado': ci.get_estado_display(),
            })

    # Ordenar cronológicamente descendente (lo más reciente primero)
    eventos.sort(key=lambda x: x['fecha_hora'], reverse=True)

    if local_filtro:
        local_filtro_cmp = str(local_id_int) if local_id_int is not None else local_filtro
        eventos = [e for e in eventos if e['local_id'] == local_filtro_cmp]

    # Conteo de KPIs globales consistente en SQL sobre la ventana filtrada (independiente de tipo_filtro y límite 250)
    total_jornadas = (
        jornadas_base.count()
        + jornadas_base.filter(fecha_hora_cierre__isnull=False, usuario_cierre__isnull=False).count()
    )
    total_cajas = (
        cajas_base.count()
        + cajas_base.filter(fecha_hora_cierre__isnull=False, monto_cierre__isnull=False).count()
    )
    total_traslados = traslados_base.filter(q_traslado_real).count()
    total_ventas = ventas_base.count() + traslados_base.filter(motivo__startswith='[ANULACIÓN').count()
    total_cocina = entregas_base.count()
    total_eventos = (
        total_jornadas
        + total_cajas
        + traslados_base.count()
        + ventas_base.count()
        + total_cocina
        + reasignaciones_base.count()
        + precios_esp_base.count()
        + reimpresiones_base.count()
        + consumos_base.count()
    )

    if tipo_filtro and not cargar_todos:
        eventos = [e for e in eventos if e['tipo'] == tipo_filtro]

    # Búsqueda libre
    if busqueda:
        eventos = [
            e for e in eventos
            if busqueda in e['titulo'].lower()
            or busqueda in e['descripcion'].lower()
            or busqueda in e['usuario'].lower()
            or busqueda in e['local'].lower()
            or busqueda in e['id_ref'].lower()
        ]

    locales_disponibles = PuntoVenta.objects.filter(activo=True).order_by('nombre')
    total_eventos_filtrados = len(eventos)
    paginator = Paginator(eventos, 50)
    eventos_pagina = paginator.get_page(request.GET.get('page', 1))

    context = {
        **_contexto_header_admin(locales=locales_disponibles),
        'eventos': eventos_pagina,
        'page_obj': eventos_pagina,
        'total_eventos_filtrados': total_eventos_filtrados,
        'total_eventos': total_eventos,
        'total_jornadas': total_jornadas,
        'total_cajas': total_cajas,
        'total_traslados': total_traslados,
        'total_ventas': total_ventas,
        'total_cocina': total_cocina,
        'locales_disponibles': locales_disponibles,
        'tipo_filtro': tipo_filtro,
        'local_filtro': local_filtro,
        'busqueda': busqueda,
        'fecha_desde': fecha_desde_raw,
        'fecha_hasta': fecha_hasta_raw,
    }

    return render(request, 'ventas/administrador/administrador_historial.html', context)





@requiere_rol(['ADMINISTRADOR'])

def administrador_dashboard(request):

    """

    Página de Dashboard Analítico y Estadístico Oficial Parque Safari (RF18):

    - 100% gobernado por datos reales de BD (cero mocks).

    - Filtros por rango de fechas (fecha_inicio, fecha_fin), local gastronómico y usuario.

    - Ventas reales, ticket promedio y desglose por medio de pago / modalidad.

    - Ranking real de productos más vendidos.

    - Métricas reales de tiempos de atención (cola, preparación y despacho).

    - Métricas reales de rotación y ocupación de mesas (RF17).

    """

    from ventas.utils import generar_reporte_estadistico_integral



    fecha_inicio = request.GET.get('fecha_inicio')

    fecha_fin = request.GET.get('fecha_fin')

    local_id = request.GET.get('local_id')

    usuario_id = request.GET.get('usuario_id')

    modalidad = request.GET.get('modalidad')



    reporte = generar_reporte_estadistico_integral(

        fecha_inicio=fecha_inicio,

        fecha_fin=fecha_fin,

        punto_venta=local_id,

        usuario=usuario_id,

        modalidad=modalidad

    )



    locales = PuntoVenta.objects.filter(activo=True).order_by('nombre')

    usuarios = User.objects.filter(perfil__isnull=False).select_related('perfil').order_by('first_name', 'last_name')



    historico_mensual = reporte['historico_mensual']

    ultimo_mes = historico_mensual[-1] if historico_mensual else {

        'mes': timezone.localdate().strftime('%b %Y'),

        'ventas': reporte['ventas']['total_recaudado'],

        'ganancia': int(round(reporte['ventas'].get('total_neto_sin_iva', 0) * 0.46)),

        'margen': 46.0,

        'crecimiento': 0.0,

        'tickets': reporte['ventas']['cantidad_ventas']

    }



    hoy_local = timezone.localdate()
    hoy_iso = hoy_local.isoformat()
    _meses_es = {
        1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio",
        7: "Julio", 8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre",
    }
    meses_exportacion = []
    anio_m, mes_m = hoy_local.year, hoy_local.month
    for idx_m in range(18):
        meses_exportacion.append({
            "valor": f"{anio_m:04d}-{mes_m:02d}",
            "etiqueta": f"{_meses_es[mes_m]} {anio_m}" + (" (Actual)" if idx_m == 0 else ""),
        })
        mes_m -= 1
        if mes_m == 0:
            mes_m = 12
            anio_m -= 1

    import json

    context = {
        **_contexto_header_admin(locales=locales),
        "reporte": reporte,
        "filtros": reporte['filtros'],
        "ventas": reporte['ventas'],
        "ranking_productos": reporte['ranking_productos'],
        "tiempos": reporte['tiempos_atencion'],
        "ocupacion": reporte['ocupacion_mesas'],
        "historico_15_meses": historico_mensual,
        "chart_data": reporte['chart_data'],
        "chart_data_json": json.dumps(reporte['chart_data']),
        "ganancia_mes_actual": ultimo_mes.get('ganancia', 0),
        "ventas_mes_actual": ultimo_mes.get('ventas', 0),
        "crecimiento_mes": ultimo_mes.get('crecimiento', 0.0),
        "crecimiento_interanual": 0.0,
        "usuarios": usuarios,
        "hoy_iso": hoy_iso,
        "meses_exportacion": meses_exportacion,
    }

    return render(request, 'ventas/administrador/administrador_dashboard.html', context)





def _resolver_local_operativo(request, locales_qs, predeterminar_id=None):
    """
    Resuelve el PuntoVenta operativo aplicando Row-Level Security estricto:
    - Colaborador con punto_venta_actual asignado queda bloqueado en su local.
    - ADMINISTRADOR o superusuario sin local fijo puede filtrar vía ?local_id=.
    - Colaborador sin local asignado no puede seleccionar otro local por ?local_id=.
    """
    perfil = getattr(request.user, 'perfil', None)
    if perfil and perfil.punto_venta_actual:
        return perfil.punto_venta_actual, False

    es_admin = bool(request.user.is_superuser or (perfil and perfil.rol == 'ADMINISTRADOR'))
    if not es_admin:
        return None, True

    local_id_raw = request.GET.get('local_id')
    if local_id_raw:
        return get_object_or_404(PuntoVenta, id=int(local_id_raw)) if str(local_id_raw).isdigit() else locales_qs.first(), False
    if predeterminar_id is not None:
        return PuntoVenta.objects.filter(id=predeterminar_id).first() or locales_qs.first(), False
    return locales_qs.first(), False


@requiere_rol(['MESERO'])

def mesero(request):

    """Módulo Dinámico para Meseros: Asignación de Mesas, Pedidos en Vivo y Desglose de Comandas por Zona (Cocina / Barra)"""

    proteger_contingencia_operativa(usuario=request.user)

    perfil_usuario = getattr(request.user, 'perfil', None)

    locales = PuntoVenta.objects.filter(activo=True).order_by('id')



    # Regla de Negocio + RLS: El mesero no puede cambiarse de local ni acceder sin puesto asignado

    local_actual, bloqueado_rls = _resolver_local_operativo(request, locales, predeterminar_id=1)

    if bloqueado_rls:

        return HttpResponse("Acceso denegado (RLS): no tienes un punto de venta asignado.", status=403)



    # Mesero activo es el colaborador autenticado en sesión

    mesero_activo = perfil_usuario

    meseros = PerfilEmpleado.objects.filter(rol='MESERO', activo=True).select_related('usuario', 'punto_venta_actual')



    # Procesar acciones POST

    if request.method == 'POST':

        accion = request.POST.get('accion')

        mesa_id = request.POST.get('mesa_id')



        if accion in ('ocupar_mesa', 'liberar_mesa', 'cerrar_cuenta_mesa'):
            destino = f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}"
            return _responder_operacion_mesa(request, accion, mesa_id, local_actual, destino)

        elif accion == 'tomar_relevo_mesa':
            es_ajax_rel = (
                request.headers.get('x-requested-with') == 'XMLHttpRequest'
                or 'application/json' in request.headers.get('accept', '')
            )
            destino_rel = f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}"
            if not str(mesa_id or '').isascii() or not str(mesa_id or '').isdigit() or len(str(mesa_id)) > 18:
                err_msg = "Debes seleccionar una mesa válida para tomar el relevo."
                if es_ajax_rel:
                    return JsonResponse({'ok': False, 'error': err_msg}, status=400)
                messages.error(request, err_msg)
                return redirect(destino_rel)
            with transaction.atomic():
                _, caja_rel, error_caja = _validar_jornada_y_caja_abierta_local(local_actual, lock=True)
                if not caja_rel:
                    if es_ajax_rel:
                        return JsonResponse({'ok': False, 'error': error_caja}, status=400)
                    messages.error(request, error_caja)
                    return redirect(destino_rel)
                mesa_rel = Mesa.objects.select_for_update().filter(id=int(mesa_id), punto_venta=local_actual).first()
                if not mesa_rel:
                    err_msg = "La mesa solicitada no existe o no pertenece a este local."
                    if es_ajax_rel:
                        return JsonResponse({'ok': False, 'error': err_msg}, status=404)
                    messages.error(request, err_msg)
                    return redirect(destino_rel)
                if mesa_rel.estado == 'INACTIVA':
                    err_msg = f"La mesa {mesa_rel.identificador} se encuentra inactiva o en mantenimiento."
                    if es_ajax_rel:
                        return JsonResponse({'ok': False, 'error': err_msg}, status=400)
                    messages.error(request, err_msg)
                    return redirect(destino_rel)
                if mesa_rel.estado == 'RESERVADA' and request.POST.get('confirmar_reserva') not in ('1', 'true', 'True', 'on'):
                    err_msg = f"La mesa {mesa_rel.identificador} está RESERVADA. Confirma antes de ocuparla."
                    if es_ajax_rel:
                        return JsonResponse({'ok': False, 'error': err_msg}, status=400)
                    messages.warning(request, err_msg)
                    return redirect(destino_rel)
                anterior = mesa_rel.mesero_asignado
                comensales_rel = _parsear_comensales_seguro(request.POST.get('comensales'))
                if mesa_rel.estado in ('HABILITADA', 'RESERVADA'):
                    mesa_rel.ocupar(usuario=request.user, comensales=comensales_rel)
                else:
                    mesa_rel.mesero_asignado = request.user
                    if comensales_rel and not mesa_rel.comensales_actuales:
                        mesa_rel.comensales_actuales = comensales_rel
                    if not mesa_rel.fecha_ocupacion:
                        mesa_rel.fecha_ocupacion = timezone.now()
                    mesa_rel.save(update_fields=['mesero_asignado', 'comensales_actuales', 'fecha_ocupacion'])
                if anterior and anterior.id != request.user.id:
                    ant_nom = anterior.get_full_name() or anterior.username
                    nvo_nom = request.user.get_full_name() or request.user.username
                    AlertaTraslado.objects.create(
                        empleado=request.user,
                        punto_venta_origen=local_actual,
                        punto_venta_destino=local_actual,
                        autorizado_por=request.user,
                        motivo=f"[RELEVO MESA] {mesa_rel.identificador}: {ant_nom} -> {nvo_nom}"[:255],
                    )
            msg_rel = f"Ahora estás a cargo de {mesa_rel.identificador}."
            if es_ajax_rel:
                return JsonResponse({
                    'ok': True,
                    'mesa_id': mesa_rel.id,
                    'mesero_asignado_id': mesa_rel.mesero_asignado_id,
                    'mesero_asignado_nombre': request.user.get_full_name() or request.user.username,
                    'mensaje': msg_rel,
                })
            messages.success(request, msg_rel)
            return redirect(destino_rel)

        elif accion == 'reasignar_mesa':

            mesa_origen_id = request.POST.get('mesa_origen_id') or mesa_id

            mesa_destino_id = request.POST.get('mesa_destino_id')

            motivo = request.POST.get('motivo', '').strip()[:200]



            if not mesa_origen_id:

                messages.error(request, "Debe especificar la mesa de origen para realizar la reasignación.")

                return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



            if not mesa_destino_id:

                messages.error(request, "Debe seleccionar una mesa de destino válida para trasladar la atención.")

                return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



            try:

                mesa_origen_id = int(mesa_origen_id)

                mesa_destino_id = int(mesa_destino_id)

            except (ValueError, TypeError):

                messages.error(request, "Los identificadores de mesa deben ser valores numéricos válidos.")

                return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



            if mesa_origen_id == mesa_destino_id:

                messages.warning(request, "La mesa de destino no puede ser la misma mesa de origen.")

                return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



            with transaction.atomic():

                mesa_origen = Mesa.objects.select_for_update().filter(id=mesa_origen_id).first()

                mesa_destino = Mesa.objects.select_for_update().filter(id=mesa_destino_id).first()



                if not mesa_origen:

                    messages.error(request, "La mesa de origen no existe en el sistema.")

                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



                if not mesa_destino:

                    messages.error(request, "La mesa de destino no existe en el sistema.")

                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



                # Validación de aislamiento: no permitir traslados entre Puntos de Venta distintos

                if mesa_origen.punto_venta_id != local_actual.id or mesa_destino.punto_venta_id != local_actual.id:

                    messages.error(request, "Operación denegada: No se permite reasignar cuentas entre mesas de distintos Puntos de Venta o locales.")

                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



                try:
                    _validar_confirmacion_mesa_ajena(mesa_origen, request.user, request.POST, desde_caja=False)
                except ValidationError as exc_ajena:
                    messages.warning(request, exc_ajena.messages[0])
                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")

                # Buscar la venta abierta en la mesa de origen

                venta_abierta = Venta.objects.select_for_update().filter(

                    mesa=mesa_origen,

                    punto_venta=local_actual,

                    estado='ABIERTA'

                ).first()



                if not venta_abierta:

                    messages.error(request, f"La {mesa_origen.identificador} no posee una cuenta abierta para trasladar (la mesa pudo haber sido cerrada o liberada por otro colaborador).")

                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



                # Validar estado inactivo o reservado de la mesa destino

                if mesa_destino.estado == 'INACTIVA':

                    messages.error(request, f"No es posible reasignar a {mesa_destino.identificador} porque se encuentra deshabilitada o en mantenimiento.")

                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")

                if mesa_destino.estado == 'RESERVADA':

                    messages.error(request, f"No es posible el traslado: {mesa_destino.identificador} se encuentra RESERVADA.")

                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")

                comensales_traslado = mesa_origen.comensales_actuales or _parsear_comensales_seguro(request.POST.get('comensales')) or 0
                if (
                    comensales_traslado
                    and mesa_destino.capacidad
                    and comensales_traslado > mesa_destino.capacidad
                    and request.POST.get('confirmar_capacidad') not in ('1', 'true', 'True', 'on')
                ):
                    messages.warning(
                        request,
                        f"Capacidad insuficiente en {mesa_destino.identificador} ({mesa_destino.capacidad} pers. vs {comensales_traslado} comensales). Elige una mesa acorde o confirma el traslado.",
                    )
                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



                # Validar si mesa destino ya está ocupada o tiene cuenta abierta

                cuenta_destino_abierta = Venta.objects.filter(

                    mesa=mesa_destino,

                    punto_venta=local_actual,

                    estado='ABIERTA'

                ).exists()



                if mesa_destino.estado == 'OCUPADA' or cuenta_destino_abierta:

                    messages.error(request, f"No es posible el traslado: {mesa_destino.identificador} ya se encuentra ocupada con otra atención activa.")

                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



                # Reasignar la venta a la mesa destino (manteniendo intactos pedidos, rondas, productos y tickets)

                venta_abierta.mesa = mesa_destino

                venta_abierta.save()
                actualizar_mesa_impresion(venta_abierta)



                # Actualizar estado de mesa destino a OCUPADA conservando responsable, comensales y timestamp de inicio (RF17)

                mesa_destino.fecha_ocupacion = mesa_origen.fecha_ocupacion or venta_abierta.fecha_hora

                mesa_destino.estado = 'OCUPADA'

                mesa_destino.mesero_asignado = mesa_origen.mesero_asignado or request.user

                mesa_destino.comensales_actuales = comensales_traslado

                mesa_destino.save(update_fields=['estado', 'fecha_ocupacion', 'mesero_asignado', 'comensales_actuales'])



                # Liberar mesa origen si no posee otras cuentas abiertas (RF17)

                otras_abiertas_origen = Venta.objects.filter(

                    mesa=mesa_origen,

                    punto_venta=local_actual,

                    estado='ABIERTA'

                ).exclude(id=venta_abierta.id).exists()



                if not otras_abiertas_origen:

                    mesa_origen.liberar(forzar=True)



                # Registrar auditoría histórica permanente (RF05)

                motivo_limpio = motivo or "Solicitud de cambio de mesa por comensal"

                ReasignacionMesa.objects.create(

                    venta=venta_abierta,

                    mesa_origen=mesa_origen,

                    mesa_destino=mesa_destino,

                    mesero=request.user,

                    motivo=motivo_limpio

                )



                rondas_count = venta_abierta.pedidos.count()

                total_fmt = f"${int(venta_abierta.total):,}".replace(",", ".")

                messages.success(

                    request,

                    f"¡Mesa reasignada exitosamente (RF05)! La cuenta de {mesa_origen.identificador} "

                    f"({total_fmt} en {rondas_count} {'ronda' if rondas_count == 1 else 'rondas'}) "

                    f"fue trasladada a {mesa_destino.identificador}. {mesa_origen.identificador} ha quedado libre."

                )



            return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



        elif accion == 'enviar_comanda':

            es_ajax_req = (
                request.headers.get('x-requested-with') == 'XMLHttpRequest'
                or 'application/json' in request.headers.get('accept', '')
            )

            if not mesa_id:

                err_msg = "Debe seleccionar una mesa válida para emitir pedidos en salón (RF11.1)."

                if es_ajax_req:

                    return JsonResponse({'ok': False, 'error': err_msg}, status=400)

                messages.error(request, err_msg)

                return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



            mesa_obj = Mesa.objects.filter(id=mesa_id).first()

            if not mesa_obj or mesa_obj.punto_venta_id != local_actual.id:

                err_msg = "La mesa seleccionada no existe o no pertenece al local gastronómico actual."

                if es_ajax_req:

                    return JsonResponse({'ok': False, 'error': err_msg}, status=400)

                messages.error(request, err_msg)

                return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



            if mesa_obj.estado == 'INACTIVA':

                err_msg = f"No es posible emitir pedidos en la mesa {mesa_obj.identificador} porque se encuentra inactiva o en mantenimiento (RF17)."

                if es_ajax_req:

                    return JsonResponse({'ok': False, 'error': err_msg}, status=400)

                messages.error(request, err_msg)

                return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



            items_raw = request.POST.get('items_json', '[]')

            try:

                items_lista = json.loads(items_raw)

            except Exception:

                items_lista = []



            # Sanitización de ítems: filtrar datos malformados y asegurar cantidades válidas (OWASP)

            items_validos = []

            for it in items_lista:

                try:

                    cant = max(1, int(it.get('cantidad', 1)))

                    raw_id = it.get('id') or it.get('producto_id')

                    p_id_int = int(raw_id) if raw_id and str(raw_id).isdigit() else None

                    items_validos.append({

                        'id': p_id_int,

                        'nombre': str(it.get('nombre', '')).strip()[:120],

                        'precio_especial': it.get('precio_especial'),

                        'cantidad': cant,

                        'nota': str(it.get('nota', '') or '').replace('\x00', '').strip()[:100],

                        'destino': 'BARRA' if it.get('destino') == 'BARRA' else 'COCINA',

                        'convenio_id': it.get('convenio_id'),

                        'motivo': (it.get('motivo_precio_especial') or it.get('motivo') or '').strip()

                    })

                except (ValueError, TypeError):

                    continue



            if not items_validos:

                err_msg = "La comanda debe contener al menos un producto válido."

                if es_ajax_req:

                    return JsonResponse({'ok': False, 'error': err_msg}, status=400)

                messages.error(request, err_msg)

                return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



            hoy = timezone.localdate()
            inicio_hoy, fin_hoy = _rango_dia(hoy)
            tickets_pendientes_tcp = []
            respuesta_post_tx = None

            with transaction.atomic():
                # Orden homogéneo de locks: Jornada -> Caja -> Mesa -> Venta
                jornada, caja, err_caja = _validar_jornada_y_caja_abierta_local(local_actual, lock=True)
                if err_caja or not caja:
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': err_caja}, status=400)
                    messages.error(request, err_caja)
                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")

                mesa_obj = Mesa.objects.select_for_update().filter(id=mesa_obj.id, punto_venta=local_actual).first()
                if not mesa_obj:
                    err_mesa = "La mesa solicitada no existe o no pertenece a este local."
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': err_mesa}, status=400)
                    messages.error(request, err_mesa)
                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")
                if mesa_obj.estado == 'INACTIVA':
                    err_mesa = f"No es posible emitir pedidos en la mesa {mesa_obj.identificador} porque se encuentra inactiva o en mantenimiento (RF17)."
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': err_mesa}, status=400)
                    messages.error(request, err_mesa)
                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")

                # Comprobar el borrador tras bloquear la mesa y antes de procesar precios o stock.
                venta_abierta = Venta.objects.select_for_update().filter(
                    mesa=mesa_obj, punto_venta=local_actual, estado='ABIERTA',
                    fecha_hora__gte=inicio_hoy, fecha_hora__lt=fin_hoy,
                ).first()
                venta_esperada = request.POST.get('venta_id')
                if not venta_esperada:
                    aviso = "Falta la referencia de la cuenta. Actualiza la pantalla de Mesero y revisa la mesa antes de enviar la comanda."
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': aviso, 'cuenta_cambiada': True}, status=409)
                    return HttpResponse(aviso, status=409, content_type='text/plain; charset=utf-8')
                if venta_esperada != str(venta_abierta.pk if venta_abierta else 0):
                    error_cuenta = "La cuenta de la mesa cambió o ya se cerró. No se envió la comanda. Revisa la mesa antes de volver a pedir."
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': error_cuenta, 'cuenta_cambiada': True}, status=409)
                    messages.error(request, error_cuenta)
                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")

                if mesa_obj.estado == 'RESERVADA' and request.POST.get('confirmar_reserva') not in ('1', 'true', 'True', 'on'):
                    err_res = f"La mesa {mesa_obj.identificador} figura como RESERVADA. Confirma si deseas sentar a los comensales de la reserva."
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': err_res, 'requiere_confirmacion': 'reserva'}, status=409)
                    messages.warning(request, err_res)
                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")

                try:
                    _validar_confirmacion_mesa_ajena(mesa_obj, request.user, request.POST, desde_caja=False)
                except ValidationError as exc_ajena:
                    err_ajena = exc_ajena.messages[0]
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': err_ajena, 'requiere_confirmacion': 'otro_mesero'}, status=409)
                    messages.warning(request, err_ajena)
                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")

                comensales_req = _parsear_comensales_seguro(request.POST.get('comensales'))
                if (
                    comensales_req
                    and mesa_obj.capacidad
                    and comensales_req > mesa_obj.capacidad
                    and mesa_obj.estado in ('HABILITADA', 'RESERVADA')
                    and request.POST.get('confirmar_capacidad') not in ('1', 'true', 'True', 'on')
                ):
                    err_cap = f"La {mesa_obj.identificador} tiene capacidad para {mesa_obj.capacidad} personas (seleccionaste {comensales_req}). Elige una mesa acorde o confirma."
                    if es_ajax_req:
                        return JsonResponse({'ok': False, 'error': err_cap, 'requiere_confirmacion': 'capacidad'}, status=409)
                    messages.warning(request, err_cap)
                    return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



                es_autorizado_precio = (

                    request.user.is_superuser or request.user.is_staff or

                    (hasattr(request.user, 'perfil') and request.user.perfil.rol in ['ADMINISTRADOR', 'CAJERO'])

                )

                lineas_procesadas = []

                subtotal_acumulado_ronda = Decimal('0')



                for it in items_validos:

                    p_id = it.get('id')

                    p_nom = it['nombre']

                    p_precio_esp = it.get('precio_especial')

                    p_cant = it['cantidad']

                    p_conv_id = it.get('convenio_id')

                    p_motivo = it.get('motivo')



                    prod_obj = None

                    if p_id:

                        prod_obj = Producto.objects.select_for_update().filter(id=p_id).first()

                    if not prod_obj and p_nom:

                        prod_obj = Producto.objects.select_for_update().filter(nombre__iexact=p_nom).first()

                    if not prod_obj and p_nom:

                        prod_obj = Producto.objects.select_for_update().filter(nombre=p_nom).first()



                    if not prod_obj:

                        err_msg = f"El producto '{p_nom or p_id}' no existe en el catálogo."

                        if es_ajax_req:

                            return JsonResponse({'ok': False, 'error': err_msg}, status=400)

                        messages.error(request, err_msg)

                        return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



                    try:

                        validar_disponibilidad_producto(prod_obj, local_actual)

                    except ValidationError as ve:

                        err_msg = ve.message if hasattr(ve, 'message') else str(ve)

                        if es_ajax_req:

                            return JsonResponse({'ok': False, 'error': err_msg}, status=400)

                        messages.error(request, err_msg)

                        return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



                    # RF07: Validación y cálculo servidor-autoritativo (ignora precio genérico del cliente; exige precio_especial + motivo)

                    precio_req = None

                    if es_autorizado_precio and p_precio_esp is not None:

                        try:

                            p_dec = Decimal(str(p_precio_esp))

                            if p_dec != prod_obj.precio_base:

                                precio_req = p_dec

                        except Exception:

                            precio_req = None



                    if precio_req is not None and not p_motivo:

                        err_msg = "Debes ingresar un motivo explícito para aplicar un precio especial."

                        if es_ajax_req:

                            return JsonResponse({'ok': False, 'error': err_msg}, status=400)

                        messages.error(request, err_msg)

                        return redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")



                    try:

                        calc = validar_y_calcular_precio_linea(

                            producto=prod_obj,

                            cantidad=p_cant,

                            precio_solicitado=precio_req,

                            convenio_id=p_conv_id,

                            usuario=request.user,

                            motivo=p_motivo,

                            permite_manual=bool(es_autorizado_precio and precio_req is not None and p_motivo)

                        )

                    except ValidationError as exc:
                        if es_ajax_req:
                            return JsonResponse({'ok': False, 'error': exc.messages[0]}, status=400)
                        messages.error(request, exc.messages[0])
                        return redirect('mesero')

                    subtotal_acumulado_ronda += calc['subtotal']

                    lineas_procesadas.append((it, prod_obj, calc))



                # Regla de Cuenta Abierta: Si la mesa ya tiene una venta ABIERTA hoy, acumular preservando abonos parciales

                if venta_abierta:

                    if not venta_abierta.caja or venta_abierta.caja.estado != 'ABIERTA':

                        venta_abierta.caja = caja

                    venta = venta_abierta

                    venta.total = (venta.total or Decimal('0')) + subtotal_acumulado_ronda

                    venta.total_sin_redondeo = venta.total

                    venta.save()

                    es_ronda_adicional = True

                else:

                    venta = Venta.objects.create(

                        caja=caja,

                        cajero=request.user,

                        punto_venta=local_actual,

                        modalidad='MESA',

                        mesa=mesa_obj,

                        metodo_pago='EFECTIVO',

                        total=subtotal_acumulado_ronda,

                        total_sin_redondeo=subtotal_acumulado_ronda,

                        estado='ABIERTA'

                    )

                    es_ronda_adicional = False



                if mesa_obj:

                    modo_atencion = request.POST.get('modo_atencion', '')
                    anterior_mesero = mesa_obj.mesero_asignado
                    nuevo_mesero = (
                        request.user
                        if (mesa_obj.mesero_asignado is None or modo_atencion == 'relevo')
                        else mesa_obj.mesero_asignado
                    )

                    if mesa_obj.estado in ('HABILITADA', 'RESERVADA'):

                        mesa_obj.ocupar(usuario=nuevo_mesero, comensales=comensales_req)

                    else:

                        campos_mesa = []
                        if mesa_obj.estado != 'OCUPADA':
                            mesa_obj.estado = 'OCUPADA'
                            campos_mesa.append('estado')
                        if not mesa_obj.fecha_ocupacion:
                            mesa_obj.fecha_ocupacion = timezone.now()
                            campos_mesa.append('fecha_ocupacion')
                        if nuevo_mesero != mesa_obj.mesero_asignado:
                            mesa_obj.mesero_asignado = nuevo_mesero
                            campos_mesa.append('mesero_asignado')
                        if comensales_req and not mesa_obj.comensales_actuales:
                            mesa_obj.comensales_actuales = comensales_req
                            campos_mesa.append('comensales_actuales')
                        if campos_mesa:
                            mesa_obj.save(update_fields=campos_mesa)

                    if modo_atencion == 'relevo' and anterior_mesero and anterior_mesero.id != request.user.id:
                        ant_nom = anterior_mesero.get_full_name() or anterior_mesero.username
                        nvo_nom = request.user.get_full_name() or request.user.username
                        AlertaTraslado.objects.create(
                            empleado=request.user,
                            punto_venta_origen=local_actual,
                            punto_venta_destino=local_actual,
                            autorizado_por=request.user,
                            motivo=f"[RELEVO MESA] {mesa_obj.identificador}: {ant_nom} -> {nvo_nom}"[:255],
                        )



                num_ronda = venta.pedidos.count() + 1

                nuevo_pedido = Pedido.objects.create(

                    venta=venta,

                    estado='PENDIENTE',

                    observaciones=f"Ronda #{num_ronda} enviada por mesero {request.user.get_full_name() or request.user.username} para {mesa_obj.identificador if mesa_obj else 'Mesa'}"

                )



                for it, prod_obj, calc in lineas_procesadas:

                    det = DetalleVenta.objects.create(

                        venta=venta,

                        producto=prod_obj,

                        cantidad=calc['cantidad'],

                        precio_aplicado=calc['precio_aplicado'],

                        subtotal=calc['subtotal'],

                        precio_original=calc['precio_original'],

                        es_precio_especial=calc['es_precio_especial'],

                        motivo_precio_especial=calc['motivo'],

                        autorizado_por=calc['autorizado_por']

                    )



                    if calc['es_precio_especial']:

                        registrar_precio_especial_auditoria(venta, det, calc)



                    DetallePedido.objects.create(

                        pedido=nuevo_pedido,

                        producto=prod_obj,

                        cantidad=calc['cantidad'],

                        observaciones=it['nota']

                    )



                # RF08: Clasificación por BD e incrementalidad de tickets (despacho TCP diferido post-commit)

                ticket_info = emitir_tickets_comanda(nuevo_pedido, usuario_emisor=request.user, despachar_tcp=False)
                tickets_pendientes_tcp.extend(ticket_info.get('tickets') or [])

                zonas_despachadas = []

                if ticket_info['tiene_cocina']:

                    zonas_despachadas.append("Cocina")

                if ticket_info['tiene_barra']:

                    zonas_despachadas.append("Barra")

                if not zonas_despachadas:

                    zonas_despachadas.append("Producción")



                zonas_txt = " y ".join(zonas_despachadas)



            if es_ronda_adicional:

                total_acumulado_txt = f"${int(venta.total):,}".replace(",", ".")

                msg_ok = f"¡Ronda #{num_ronda} agregada a la cuenta de {mesa_obj.identificador}! Despachada con éxito a {zonas_txt}. Total acumulado: {total_acumulado_txt}"

            else:

                msg_ok = f"¡Cuenta abierta para {mesa_obj.identificador}! Comanda #{nuevo_pedido.id:04d} despachada con éxito a {zonas_txt}. Mesa marcada en atención."



            if es_ajax_req:

                respuesta_post_tx = {

                    'ok': True,

                    'status': 'ok',

                    'venta_id': venta.id,

                    'pedido_id': nuevo_pedido.id,

                    'num_ronda': num_ronda,

                    'total': float(venta.total),

                    'es_ronda_adicional': es_ronda_adicional,

                    'zonas': zonas_txt,

                    'mensaje': msg_ok,

                }

            else:

                messages.success(request, msg_ok)

                respuesta_post_tx = redirect(f"/mesero/?local_id={local_actual.id}&mesero_id={mesero_activo.id if mesero_activo else ''}")

            return _despachar_y_responder(request, tickets_pendientes_tcp, respuesta_post_tx)



    # Mesas del local

    mesas = list(Mesa.objects.filter(punto_venta=local_actual).select_related('mesero_asignado').order_by('id'))
    mesas_data = {}
    for m in mesas:
        m_asignado_nom = (m.mesero_asignado.get_full_name() or m.mesero_asignado.username) if m.mesero_asignado else ''
        m.es_mia = bool(m.mesero_asignado_id and m.mesero_asignado_id == request.user.id)
        m.mesero_asignado_nombre = m_asignado_nom
        mesas_data[str(m.id)] = {
            'id': m.id,
            'identificador': m.identificador,
            'capacidad': m.capacidad,
            'estado': m.estado,
            'mesero_asignado_id': m.mesero_asignado_id,
            'mesero_asignado_nombre': m_asignado_nom,
            'es_mia': m.es_mia,
            'comensales_actuales': m.comensales_actuales or 0,
        }

    total_mesas = len(mesas)

    mesas_libres = sum(m.estado == 'HABILITADA' for m in mesas)

    mesas_ocupadas = sum(m.estado == 'OCUPADA' for m in mesas)



    # Catálogo de alimentos y bebidas clasificados con destino operativo de comandas (RF15: Fuente de verdad BD)

    if local_actual:

        prods_local = local_actual.get_productos_disponibles().select_related('categoria')

        catalogo_productos = []
        for producto in prods_local:
            item = producto.to_mesero_dict()
            if producto.en_oferta and producto.tipo_oferta != 'NINGUNA':
                item['precio'] = int(producto.calcular_total_promocion(1)[0])
            catalogo_productos.append(item)

    else:

        catalogo_productos = []



    hoy = timezone.localdate()
    inicio_hoy, fin_hoy = _rango_dia(hoy)

    ahora_dt = timezone.localtime()

    ahora_hora = ahora_dt.time()

    hora_apertura = datetime.time(10, 0)

    hora_cierre = datetime.time(18, 0)

    en_horario = (hora_apertura <= ahora_hora < hora_cierre)



    # Cuentas abiertas activas por mesa en este punto de venta (estrictamente del día actual hoy)

    ventas_abiertas = Venta.objects.filter(

        punto_venta=local_actual,

        estado='ABIERTA',

        mesa__isnull=False,

        fecha_hora__gte=inicio_hoy,

        fecha_hora__lt=fin_hoy

    ).select_related('mesa', 'cajero').prefetch_related(Prefetch('detalles', queryset=DetalleVenta.objects.select_related('producto')), 'pedidos')



    cuentas_abiertas_data = {}

    for va in ventas_abiertas:
        rondas_count = len(va.pedidos.all())
        detalles_list = []
        for d in va.detalles.all():
            detalles_list.append({
                'nombre': d.producto.nombre,
                'cantidad': d.cantidad,
                'precio': int(d.precio_aplicado),
                'subtotal': int(d.subtotal)
            })
        inicio_mesa = va.mesa.fecha_ocupacion or va.fecha_hora
        duracion_min = 0.0
        if inicio_mesa:
            delta_seg = (ahora_dt - timezone.localtime(inicio_mesa)).total_seconds()
            duracion_min = max(0.0, round(delta_seg / 60.0, 1))
        cuentas_abiertas_data[str(va.mesa.id)] = {
            'venta_id': va.id,
            'moneda_fisica': cuenta_moneda_fisica(va),
            'mesa_id': va.mesa.id,
            'mesa_identificador': va.mesa.identificador,
            'cajero_nombre': va.cajero.get_full_name() or va.cajero.username,
            'total': int(va.total),
            'rondas': rondas_count,
            'hora_apertura': timezone.localtime(va.fecha_hora).strftime('%H:%M'),
            'duracion_minutos': duracion_min,
            'items': detalles_list
        }



    pedidos_listos = Pedido.objects.filter(

        venta__punto_venta=local_actual,

        creado_en__gte=inicio_hoy,

        creado_en__lt=fin_hoy

    ).filter(

        Q(estado='LISTO') | Q(estado_cocina='LISTO') | Q(estado_barra='LISTO')

    ).exclude(

        estado__in=['ENTREGADO', 'CANCELADO']

    ).exclude(

        venta__estado__in=['ANULADA', 'CANCELADA']

    ).exclude(

        venta__caja__jornada__estado='CERRADA'

    ).select_related('venta__mesa').prefetch_related(Prefetch('detalles', queryset=DetallePedido.objects.select_related('producto__categoria')))
    pedidos_listos = list(pedidos_listos.exclude(_pedido_de_ocupacion_anterior()))
    claves_leidas = _claves_avisos_leidos(request.user, pedidos_listos)
    pedidos_listos_filtrados = []
    for p in pedidos_listos:
        estaciones = _estaciones_listas(p)
        p.estaciones_pendientes = [e for e in estaciones if f"{p.id}:{e}" not in claves_leidas]
        if p.estaciones_pendientes:
            p.avisos_listos_keys = ",".join(f"{p.id}:{e}" for e in p.estaciones_pendientes)
            pedidos_listos_filtrados.append(p)
    pedidos_listos = pedidos_listos_filtrados

    # Pedidos activos hoy por mesa (incluyendo pedidos pagados en Caja y derivados a mesa del salón)

    pedidos_mesa_activos_data = {}

    pedidos_activos_salon = Pedido.objects.filter(

        venta__punto_venta=local_actual,

        venta__mesa__isnull=False,

        creado_en__gte=inicio_hoy,

        creado_en__lt=fin_hoy,

        estado__in=['PENDIENTE', 'EN_PREPARACION', 'LISTO']

    ).exclude(

        venta__estado__in=['ANULADA', 'CANCELADA']

    ).exclude(

        venta__caja__jornada__estado='CERRADA'

    ).select_related('venta__mesa', 'venta__cajero').prefetch_related(Prefetch('detalles', queryset=DetallePedido.objects.select_related('producto__categoria'))).order_by('-creado_en')



    for pa in pedidos_activos_salon.exclude(_pedido_de_ocupacion_anterior()):

        m_key = str(pa.venta.mesa_id)

        if m_key not in pedidos_mesa_activos_data:

            pedidos_mesa_activos_data[m_key] = []

        pedidos_mesa_activos_data[m_key].append({

            'pedido_id': pa.id,

            'codigo': f"COM-{pa.id:04d}",

            'estado': pa.estado,
            'estaciones_listas': _estaciones_listas(pa),

            'estado_display': pa.get_estado_display(),

            'venta_estado': pa.venta.estado,

            'total': int(pa.venta.total),

            'hora': timezone.localtime(pa.creado_en).strftime('%H:%M'),

            'cajero': pa.venta.cajero.get_full_name() or pa.venta.cajero.username,

            'items': [

                {'nombre': d.producto.nombre, 'cantidad': d.cantidad, 'nota': d.observaciones or ''}

                for d in pa.detalles.all()

            ]

        })



    jornada_activa, caja_abierta_local, motivo_bloqueo_atencion = _validar_jornada_y_caja_abierta_local(
        local_actual, lock=False
    )
    puede_atender_salon = bool(jornada_activa and caja_abierta_local)

    context = {

        "local_actual": local_actual,

        "locales": locales,

        "meseros": meseros,

        "mesero_activo": mesero_activo,

        "mesas": mesas,

        "total_mesas": total_mesas,

        "mesas_libres": mesas_libres,

        "mesas_ocupadas": mesas_ocupadas,

        "catalogo_productos": catalogo_productos,

        "cuentas_abiertas_data": cuentas_abiertas_data,
        "cuentas_abiertas_json": json.dumps(cuentas_abiertas_data),
        "mesas_data": mesas_data,
        "pedidos_mesa_activos_data": pedidos_mesa_activos_data,
        "pedidos_mesa_activos_json": json.dumps(pedidos_mesa_activos_data),

        "pedidos_listos": pedidos_listos,

        "total_pedidos_listos": len(pedidos_listos),

        "hoy_str": hoy.strftime("%d/%m/%Y"),

        "ahora_hora_str": ahora_dt.strftime("%H:%M"),

        "en_horario": en_horario,

        "jornada_activa": jornada_activa,

        "caja_abierta_local": caja_abierta_local,

        "puede_atender_salon": puede_atender_salon,

        "motivo_bloqueo_atencion": motivo_bloqueo_atencion or "",

        "horario_oficial": "10:00 a 18:00",

    }

    return render(request, 'ventas/mesero/mesero.html', context)





def _obtener_catalogo_stock_estacion(local_actual, estacion):
    """Retorna productos del local filtrados por su destino operativo efectivo (COCINA o BARRA)."""
    if not local_actual:
        return []
    qs = (
        Producto.objects.filter(Q(puntos_venta=local_actual) | Q(menus__punto_venta=local_actual, menus__activo=True))
        .distinct().select_related('categoria').order_by('categoria__nombre', 'nombre')
    )
    pausados = set(local_actual.productos_pausados_kds())
    catalogo = [p for p in qs if p.get_destino_operativo() == estacion]
    for producto in catalogo:
        # Estado efectivo del botón; no se persiste en Producto.
        producto.activo = producto.activo and producto.pk not in pausados
    return catalogo


def _preparar_datos_kds_estacion(request, estacion):
    """Prepara el contexto compartido para las pantallas táctiles KDS de Cocina y Barra."""
    proteger_contingencia_operativa(usuario=request.user)
    hoy = timezone.localdate()
    inicio_hoy, fin_hoy = _rango_dia(hoy)
    ahora_dt = timezone.localtime()
    en_horario = (datetime.time(10, 0) <= ahora_dt.time() < datetime.time(18, 0))

    locales = PuntoVenta.objects.filter(activo=True).order_by('id')
    local_actual, bloqueado_rls = _resolver_local_operativo(request, locales)
    if bloqueado_rls:
        return None, HttpResponse("Acceso denegado (RLS): no tienes un punto de venta asignado.", status=403)

    hace_4_horas = ahora_dt - datetime.timedelta(hours=4)
    es_cocina = (estacion == 'COCINA')
    estado_field = 'estado_cocina' if es_cocina else 'estado_barra'
    prefijo_ticket = 'COM' if es_cocina else 'BAR'

    pedidos_qs = (
        Pedido.objects.filter(
            venta__punto_venta=local_actual,
            creado_en__gte=max(inicio_hoy, hace_4_horas),
            creado_en__lt=fin_hoy,
            estado__in=['PENDIENTE', 'EN_PREPARACION', 'LISTO'],
            **{f'{estado_field}__in': ['PENDIENTE', 'EN_PREPARACION', 'LISTO']},
        )
        .exclude(venta__estado__in=['ANULADA', 'CANCELADA'])
        .exclude(venta__caja__jornada__estado='CERRADA')
        .select_related('venta__mesa', 'venta__cajero')
        .prefetch_related(Prefetch('detalles', queryset=DetallePedido.objects.select_related('producto__categoria')))
        .order_by('creado_en')
    )

    pedidos_data = []
    total_pendientes = 0
    total_en_preparacion = 0
    total_listos = 0

    for ped in pedidos_qs:
        tiempo_creacion = timezone.localtime(ped.creado_en)
        minutos = int((ahora_dt - tiempo_creacion).total_seconds() // 60)

        items_estacion = []
        tiene_cocina = False
        tiene_barra = False

        for det in ped.detalles.all():
            destino_item = det.producto.get_destino_operativo()
            if destino_item == 'BARRA':
                tiene_barra = True
            else:
                tiene_cocina = True
            if destino_item == estacion:
                items_estacion.append({
                    'nombre': det.producto.nombre,
                    'cantidad': det.cantidad,
                    'observaciones': det.observaciones or '',
                    'destino': destino_item,
                })

        if not items_estacion:
            continue

        estado_estacion = getattr(ped, estado_field) or ped.estado
        if estado_estacion == 'PENDIENTE':
            total_pendientes += 1
        elif estado_estacion == 'EN_PREPARACION':
            total_en_preparacion += 1
        elif estado_estacion == 'LISTO':
            total_listos += 1

        total_estacion = sum(it['cantidad'] for it in items_estacion)
        estado_display = ped.get_estado_cocina_display() if es_cocina else ped.get_estado_barra_display()

        pedidos_data.append({
            'id': ped.id,
            'codigo_ticket': f"{prefijo_ticket}-{ped.id:04d}",
            'estado': estado_estacion,
            'estado_display': estado_display,
            'estado_global': ped.estado,
            'mesa': ped.venta.mesa.identificador if ped.venta.mesa else 'Mostrador / Para Llevar',
            'es_mesa': bool(ped.venta.mesa),
            'cajero': ped.venta.cajero.get_full_name() or ped.venta.cajero.username,
            'hora_creacion': tiempo_creacion.strftime('%H:%M'),
            'creado_iso': tiempo_creacion.isoformat(),
            'minutos_transcurridos': minutos,
            'es_demorado': minutos >= 15,
            'observaciones': ped.observaciones or '',
            'items': items_estacion,
            'total_unidades': total_estacion,
            'total_items': total_estacion,
            'tiene_cocina': tiene_cocina,
            'tiene_barra': tiene_barra,
        })

    entregados_qs = Pedido.objects.filter(
        venta__punto_venta=local_actual,
        creado_en__gte=inicio_hoy,
        creado_en__lt=fin_hoy,
        **{estado_field: 'ENTREGADO'},
    ).select_related('venta__mesa').prefetch_related('detalles__producto__categoria').order_by('-actualizado_en')

    # Una tarjeta también puede desaparecer por entrega, antigüedad o cambio de local.
    # Solo una cancelación confirmada debe detener la preparación.
    anulados_ids = Pedido.objects.filter(
        venta__punto_venta=local_actual,
        actualizado_en__gte=hace_4_horas,
        **{estado_field: 'CANCELADO'},
    ).values_list('pk', flat=True)

    ultimos_entregados = list(islice((
        p for p in entregados_qs.iterator(chunk_size=32)
        if estacion in p.get_estaciones_activas()
    ), 5))

    context = {
        'local_actual': local_actual,
        'locales': locales,
        'pedidos': pedidos_data,
        'total_pendientes': total_pendientes,
        'total_en_preparacion': total_en_preparacion,
        'total_listos': total_listos,
        'total_cola': len(pedidos_data),
        'ultimos_entregados': ultimos_entregados,
        'anulados_ids': list(anulados_ids),
        'catalogo_stock': _obtener_catalogo_stock_estacion(local_actual, estacion),
        'hoy_str': hoy.strftime("%d/%m/%Y"),
        'ahora_hora_str': ahora_dt.strftime("%H:%M"),
        'ahora_iso': ahora_dt.isoformat(),
        'en_horario': en_horario,
    }
    return context, None


@requiere_rol(['COCINERO', 'ADMINISTRADOR'])
def cocina(request):
    """
    KDS (Kitchen Display System) - Módulo Operativo de Cocina y Barra.
    Permite al personal de cocina ver los pedidos en cola, gestionar su estado
    de preparación y avisar al personal de salón cuando los platos están listos.
    """
    context, error_resp = _preparar_datos_kds_estacion(request, 'COCINA')
    if error_resp:
        return error_resp
    context['zona_filtro'] = 'COCINA'
    context['horario_oficial'] = "10:00 a 18:00"
    return render(request, 'ventas/kds/cocina.html', context)


@requiere_rol(['COCINERO', 'BARRA', 'ADMINISTRADOR', 'MESERO', 'CAJERO'])
def barra(request):
    """
    BDS (Bar Display System) - Módulo Operativo de Barra & Cafetería (KDS Barra).
    Pantalla táctil dedicada para personal de barra, baristas y bartender.
    """
    context, error_resp = _preparar_datos_kds_estacion(request, 'BARRA')
    if error_resp:
        return error_resp
    context['puede_ir_cocina'] = obtener_rol_usuario(request.user) in ('COCINERO', 'ADMINISTRADOR')
    return render(request, 'ventas/kds/barra.html', context)



@requiere_rol(['COCINERO', 'BARRA', 'ADMINISTRADOR', 'MESERO', 'CAJERO'])

def cambiar_estado_pedido(request):

    """

    Endpoint para cambiar el estado de preparación de un pedido en cocina/barra:

    PENDIENTE -> EN_PREPARACION -> LISTO -> ENTREGADO

    Garantiza concurrencia con select_for_update y validación estricta de máquina de estados (RF13).

    """

    if request.method == 'POST':

        pedido_raw = request.POST.get('pedido_id', '')

        try:

            pedido_id = int(pedido_raw)

        except (ValueError, TypeError):

            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                return JsonResponse({'ok': False, 'status': 'error', 'mensaje': 'Identificador de pedido inválido'}, status=400)

            messages.error(request, "Identificador de pedido inválido.")

            return redirect(RUTA_INICIO_POR_ROL.get(obtener_rol_usuario(request.user), 'index'))



        nuevo_estado = request.POST.get('nuevo_estado', '').upper()



        estados_validos = ['PENDIENTE', 'EN_PREPARACION', 'LISTO', 'ENTREGADO', 'CANCELADO']

        if nuevo_estado not in estados_validos:

            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                return JsonResponse({'ok': False, 'status': 'error', 'mensaje': 'Estado inválido'}, status=400)

            messages.error(request, "Estado de pedido inválido.")

            return redirect(RUTA_INICIO_POR_ROL.get(obtener_rol_usuario(request.user), 'index'))



        rol_usuario = obtener_rol_usuario(request.user)

        if rol_usuario in ['CAJERO', 'MESERO'] and nuevo_estado in ['PENDIENTE', 'EN_PREPARACION', 'LISTO']:

            err_kds = "Acción denegada por seguridad: Solo Cocina, Barra o Administración pueden gestionar etapas de preparación en KDS."

            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                return JsonResponse({'ok': False, 'status': 'error', 'mensaje': err_kds}, status=403)

            messages.error(request, err_kds)

            return redirect(RUTA_INICIO_POR_ROL.get(rol_usuario, 'index'))

        if nuevo_estado == 'CANCELADO':

            if rol_usuario in ['CAJERO', 'MESERO']:

                err_perm = "Acción denegada por seguridad: Un cajero o mesero no puede cancelar pedidos en curso directamente. La cancelación de ventas o comandas debe gestionarse a través del módulo de anulación con autorización formal de supervisión (Control Anti-Fraude)."

                if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                    return JsonResponse({'ok': False, 'status': 'error', 'mensaje': err_perm}, status=403)

                messages.error(request, err_perm)

                return redirect(RUTA_INICIO_POR_ROL.get(rol_usuario, 'index'))



        ticket_id = request.POST.get('ticket_id')

        ticket_obj = None

        if ticket_id:

            try:

                ticket_obj = Ticket.objects.filter(id=int(ticket_id)).first()

            except (ValueError, TypeError):

                ticket_obj = None



        observaciones_entrega = request.POST.get('observaciones_entrega') or request.POST.get('observaciones')



        estacion = (request.POST.get('estacion') or '').strip().upper()

        if estacion not in ('COCINA', 'BARRA'):

            referer_hdr = (request.META.get('HTTP_REFERER') or '').lower()

            if '/barra/' in referer_hdr:

                estacion = 'BARRA'

            elif '/cocina/' in referer_hdr:

                estacion = 'COCINA'

            elif ticket_obj and ticket_obj.tipo_destino in ('COCINA', 'BARRA'):

                estacion = ticket_obj.tipo_destino



        usa_estacion = False

        try:

            with transaction.atomic():

                pedido = Pedido.objects.select_for_update().filter(id=pedido_id).first()

                if not pedido:

                    raise ValidationError(f"El pedido #{pedido_id} no existe.")

                if not validar_acceso_rls_local(request, pedido.venta.punto_venta):
                    err_rls = "Acceso denegado (RLS): El pedido no corresponde a tu local asignado."
                    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
                        return JsonResponse({'ok': False, 'status': 'error', 'mensaje': err_rls}, status=403)
                    return error_403_view(request)

                if ticket_obj is not None:
                    ticket_obj = Ticket.objects.select_for_update().filter(id=ticket_obj.id).first()
                    if ticket_obj and (
                        ticket_obj.pedido_id != pedido.id
                        or not validar_acceso_rls_local(request, ticket_obj.get_punto_venta())
                    ):
                        err_tck = "Acceso denegado (RLS/IDOR): El ticket no pertenece al pedido o local autorizado."
                        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
                            return JsonResponse({'ok': False, 'status': 'error', 'mensaje': err_tck}, status=403)
                        return error_403_view(request)



                estaciones_activas = pedido.get_estaciones_activas()

                usa_estacion = estacion in ('COCINA', 'BARRA') and estacion in estaciones_activas
                if nuevo_estado == 'ENTREGADO' and request.POST.get('estacion') and not usa_estacion:
                    raise ValidationError("La estación indicada no corresponde a esta comanda.")

                ahora = timezone.now()



                if usa_estacion:

                    campo_est = 'estado_cocina' if estacion == 'COCINA' else 'estado_barra'

                    estado_actual_est = getattr(pedido, campo_est)

                    validar_transicion_estado_pedido(pedido, nuevo_estado, estado_actual_override=estado_actual_est)

                    setattr(pedido, campo_est, nuevo_estado)



                    if nuevo_estado == 'EN_PREPARACION':

                        if not pedido.fecha_inicio_preparacion:

                            pedido.fecha_inicio_preparacion = ahora

                        if ticket_obj:

                            ticket_obj.estado = 'EN_PROCESO'

                            ticket_obj.save(update_fields=['estado'])

                        else:

                            pedido.tickets.filter(tipo_destino=estacion, estado='EMITIDO').update(estado='EN_PROCESO')

                    elif nuevo_estado in ('CANCELADO', 'ENTREGADO'):

                        if ticket_obj:

                            ticket_obj.estado = 'FINALIZADO'

                            ticket_obj.save(update_fields=['estado'])

                        else:

                            pedido.tickets.filter(tipo_destino=estacion).exclude(estado='FINALIZADO').update(estado='FINALIZADO')



                    estados_est = [pedido.estado_cocina if e == 'COCINA' else pedido.estado_barra for e in estaciones_activas]

                    if all(es == 'CANCELADO' for es in estados_est):

                        pedido.estado = 'CANCELADO'

                        pedido.save()

                    elif all(es in ('CANCELADO', 'ENTREGADO') for es in estados_est):

                        if pedido.estado != 'LISTO':

                            pedido.estado = 'LISTO'

                            if not pedido.fecha_listo:

                                pedido.fecha_listo = ahora

                        pedido.save(update_fields=['estado', 'fecha_listo', 'estado_cocina', 'estado_barra', 'actualizado_en'])

                        entrega = registrar_entrega_pedido(

                            pedido_or_id=pedido,

                            usuario_entrega=request.user if request.user.is_authenticated else None,

                            ticket=ticket_obj,

                            observaciones=observaciones_entrega

                        )
                        pedido = entrega.pedido

                    else:

                        activos_no_cancel = [es for es in estados_est if es != 'CANCELADO'] or estados_est

                        if all(es in ('LISTO', 'ENTREGADO') for es in activos_no_cancel):

                            nuevo_global = 'LISTO'

                            if not pedido.fecha_inicio_preparacion:

                                pedido.fecha_inicio_preparacion = ahora

                            if not pedido.fecha_listo:

                                pedido.fecha_listo = ahora

                        elif any(es in ('EN_PREPARACION', 'LISTO', 'ENTREGADO') for es in activos_no_cancel):

                            nuevo_global = 'EN_PREPARACION'

                            if not pedido.fecha_inicio_preparacion:

                                pedido.fecha_inicio_preparacion = ahora

                        else:

                            nuevo_global = 'PENDIENTE'

                        pedido.estado = nuevo_global

                        pedido.save()

                else:

                    if nuevo_estado == 'ENTREGADO':

                        entrega = registrar_entrega_pedido(

                            pedido_or_id=pedido,

                            usuario_entrega=request.user if request.user.is_authenticated else None,

                            ticket=ticket_obj,

                            observaciones=observaciones_entrega

                        )
                        pedido = entrega.pedido

                    else:

                        validar_transicion_estado_pedido(pedido, nuevo_estado)

                        if nuevo_estado != pedido.estado:

                            pedido.estado = nuevo_estado

                            pedido.estado_cocina = nuevo_estado

                            pedido.estado_barra = nuevo_estado

                            if nuevo_estado == 'EN_PREPARACION':

                                if not pedido.fecha_inicio_preparacion:

                                    pedido.fecha_inicio_preparacion = ahora

                                if ticket_obj:

                                    ticket_obj.estado = 'EN_PROCESO'

                                    ticket_obj.save(update_fields=['estado'])

                                else:

                                    pedido.tickets.filter(estado='EMITIDO').update(estado='EN_PROCESO')

                            elif nuevo_estado == 'LISTO':

                                if not pedido.fecha_listo:

                                    pedido.fecha_listo = ahora

                            pedido.save()
                if pedido.estado == 'CANCELADO':
                    pedido.tickets.exclude(estado='FINALIZADO').update(estado='FINALIZADO')

        except ValidationError as ve:

            msg_err = ve.message if hasattr(ve, 'message') else str(ve)

            if isinstance(msg_err, list):

                msg_err = "; ".join(msg_err)

            elif isinstance(msg_err, dict):

                msg_err = str(msg_err)

            if msg_err.startswith("['") and msg_err.endswith("']"):

                msg_err = msg_err[2:-2]



            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

                return JsonResponse({'ok': False, 'status': 'error', 'mensaje': msg_err}, status=400)

            messages.error(request, msg_err)
            referer = request.META.get('HTTP_REFERER')
            if referer and url_has_allowed_host_and_scheme(referer, allowed_hosts={request.get_host()}, require_https=request.is_secure()) and any(r in referer for r in ['/cocina/', '/mesero/', '/barra/', '/vendedor/']):
                return redirect(referer)
            return redirect(RUTA_INICIO_POR_ROL.get(rol_usuario, 'index'))



        if usa_estacion:

            disp_est = pedido.get_estado_cocina_display() if estacion == 'COCINA' else pedido.get_estado_barra_display()

            label_est = 'Cocina' if estacion == 'COCINA' else 'Barra'

            mensaje_exito = f"Pedido #{pedido.id:04d} ({label_est}) actualizado a '{disp_est}' exitosamente."

        else:

            disp_est = pedido.get_estado_display()

            mensaje_exito = f"Pedido #{pedido.id:04d} actualizado a '{disp_est}' exitosamente."



        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

            return JsonResponse({

                'ok': True,

                'status': 'ok',

                'pedido_id': pedido.id,

                'estacion': estacion if usa_estacion else 'TODAS',
                'estado_global': pedido.estado,

                'nuevo_estado': nuevo_estado,

                'estado_cocina': pedido.estado_cocina,

                'estado_barra': pedido.estado_barra,

                'estado_display': disp_est,

                'mensaje': mensaje_exito

            })



        messages.success(request, mensaje_exito)
        referer = request.META.get('HTTP_REFERER')
        if referer and url_has_allowed_host_and_scheme(referer, allowed_hosts={request.get_host()}, require_https=request.is_secure()) and any(r in referer for r in ['/cocina/', '/mesero/', '/barra/', '/vendedor/']):
            return redirect(referer)
        return redirect(RUTA_INICIO_POR_ROL.get(rol_usuario, 'index'))



    return redirect(RUTA_INICIO_POR_ROL.get(obtener_rol_usuario(request.user), 'index'))











@requiere_rol(['CAJERO', 'ADMINISTRADOR'])

def anular_venta(request, venta_id):

    """

    Control Anti-Fraude en Ventas:

    Permite anular una venta previa garantizando trazabilidad y autorización de supervisión.

    - Si el usuario es ADMINISTRADOR: puede anular indicando motivo.

    - Si el usuario es CAJERO: debe suministrar credenciales válidas (username y password) de un ADMINISTRADOR / Supervisor.

    - Requiere motivo explicativo obligatorio (mínimo 5 caracteres).

    - Aplica transaction.atomic() y select_for_update() para evitar condiciones de carrera.

    - Restaura el estado de la mesa si estaba en consumo y registra auditoría en el historial.

    """

    if request.method == 'POST':

        permitido_ip, retry_after, _ = verificar_rate_limit_ip(
            request,
            namespace='anular_venta_ip',
            max_requests=25,
            window_seconds=60,
        )
        if not permitido_ip:
            resp_429 = HttpResponse("Demasiadas solicitudes de anulación desde tu IP. Espera unos segundos.", status=429)
            resp_429['Retry-After'] = str(retry_after)
            return resp_429

        motivo = limpiar_texto_seguro(request.POST.get('motivo_anulacion', ''), max_length=200)

        if not motivo or len(motivo) < 5:

            messages.error(request, "Debe especificar un motivo detallado para la anulación (mínimo 5 caracteres).")

            return redirect(obtener_url_redireccion_segura(request, _ruta_monitor_pos(request)))



        rol_actual = obtener_rol_usuario(request.user)

        autorizado_por = None



        if rol_actual == 'ADMINISTRADOR':

            autorizado_por = request.user

        else:
            sup_user = limpiar_texto_seguro(request.POST.get('supervisor_username', ''), max_length=50)
            sup_pass = (request.POST.get('supervisor_password', '') or '')[:30]
            sup_ok, err_sup = _autenticar_supervisor_autorizado(
                request, sup_user, sup_pass,
                namespace='anular_sup',
                accion_label='autorizar anulaciones',
            )
            if not sup_ok:
                messages.error(request, err_sup)
                return redirect(obtener_url_redireccion_segura(request, _ruta_monitor_pos(request)))
            autorizado_por = sup_ok



        with transaction.atomic():
            meta_venta = (
                Venta.objects.filter(id=venta_id)
                .values('id', 'caja_id', 'caja__jornada_id', 'mesa_id', 'venta_origen_id')
                .first()
            )
            if not meta_venta:
                messages.error(request, f"La venta #{venta_id} no fue encontrada en el sistema.")
                return redirect(obtener_url_redireccion_segura(request, _ruta_monitor_pos(request)))

            if meta_venta['caja__jornada_id']:
                Jornada.objects.select_for_update().filter(pk=meta_venta['caja__jornada_id']).first()
            if meta_venta['caja_id']:
                Caja.objects.select_for_update().filter(pk=meta_venta['caja_id']).first()
            mesa_locked = None
            if meta_venta['mesa_id']:
                mesa_locked = Mesa.objects.select_for_update().filter(pk=meta_venta['mesa_id']).first()
            if meta_venta['venta_origen_id'] and meta_venta['venta_origen_id'] != meta_venta['id']:
                for vid in sorted({meta_venta['id'], meta_venta['venta_origen_id']}):
                    Venta.objects.select_for_update().filter(pk=vid).first()

            venta = Venta.objects.select_for_update().filter(id=venta_id).first()

            if not venta:

                messages.error(request, f"La venta #{venta_id} no fue encontrada en el sistema.")

                return redirect(obtener_url_redireccion_segura(request, _ruta_monitor_pos(request)))

            if not validar_acceso_rls_local(request, venta.punto_venta):

                return error_403_view(request)



            if venta.estado == 'ANULADA':

                messages.warning(request, f"La venta #{venta.id} ya se encontraba anulada.")

                return redirect(obtener_url_redireccion_segura(request, _ruta_monitor_pos(request)))



            estado_esperado = request.POST.get('estado_esperado')
            if estado_esperado and venta.estado != estado_esperado:
                messages.error(request, "La cuenta cambió de estado. Revísala antes de anular.")
                return redirect(_ruta_monitor_pos(request))

            # Blindaje Anti-Fraude: Cajas cerradas (para ventas ya pagadas) y Jornadas cerradas son inmutables

            if venta.estado != 'ABIERTA' and venta.caja and venta.caja.estado == 'CERRADA':

                messages.error(

                    request,

                    f"Acción denegada por seguridad contable: La venta #{venta.id} pertenece a la caja '{venta.caja.nombre}', "

                    "la cual ya fue cerrada y arqueada formalmente. Los registros de cajas cerradas son legalmente inmutables."

                )

                return redirect(obtener_url_redireccion_segura(request, _ruta_monitor_pos(request)))



            if venta.caja and venta.caja.jornada and venta.caja.jornada.estado == 'CERRADA':

                messages.error(

                    request,

                    f"Acción denegada por seguridad contable: La venta #{venta.id} corresponde a la Jornada #{venta.caja.jornada.id}, "

                    "la cual ya fue finalizada y auditada por la supervisión."

                )

                return redirect(obtener_url_redireccion_segura(request, _ruta_monitor_pos(request)))

            # En una mesa abierta se revierte cada abono para restaurar el saldo.
            # Una vez liquidada se anula primero el saldo final y después los abonos.
            abonos_vigentes = list(venta.abonos_parciales.filter(estado='PAGADA').values_list('pk', flat=True))
            if venta.estado == 'ABIERTA' and abonos_vigentes:
                messages.error(
                    request,
                    f"Acción denegada: La cuenta #{venta.id} tiene abonos parciales pagados asociados. Anule primero los abonos parciales vigentes."
                )
                return redirect(obtener_url_redireccion_segura(request, _ruta_monitor_pos(request)))

            # Si se anula un abono parcial, bloquear si su cuenta origen ya fue liquidada; si sigue ABIERTA, restaurar saldo
            if venta.venta_origen_id:
                venta_origen = Venta.objects.select_for_update().filter(id=venta.venta_origen_id).first()
                if venta_origen and venta_origen.estado == 'PAGADA':
                    messages.error(
                        request,
                        f"Acción denegada: La cuenta origen #{venta_origen.id} ya fue liquidada y cerrada. Anule primero la cuenta origen si la caja continúa abierta."
                    )
                    return redirect(obtener_url_redireccion_segura(request, _ruta_monitor_pos(request)))
                if venta_origen and venta_origen.estado == 'ABIERTA':
                    monto_abono_consumo = min(venta.get_subtotal_consumo(), venta_origen.monto_abonado_parcial)
                    saldo = venta_origen.get_subtotal_consumo() + monto_abono_consumo
                    venta_origen.monto_abonado_parcial -= monto_abono_consumo
                    venta_origen.total = venta_origen.total_sin_redondeo = saldo
                    venta_origen.save(update_fields=['monto_abonado_parcial', 'total', 'total_sin_redondeo'])



            tiene_entregados = (
                venta.pedidos.filter(
                    Q(estado='ENTREGADO') | Q(estado_cocina='ENTREGADO') | Q(estado_barra='ENTREGADO')
                ).exists()
                or Entrega.objects.filter(pedido__venta=venta).exists()
            )

            alerta_merma_tag = " [ALERTA DE MERMA/FRAUDE: ALIMENTOS YA ENTREGADOS AL CLIENTE]" if tiene_entregados else ""



            monto_previo = venta.total
            era_abierta = venta.estado == 'ABIERTA'

            venta.estado = 'ANULADA'

            venta.save()
            if abonos_vigentes:
                referencias = ', '.join(f'#{pk}' for pk in abonos_vigentes)
                messages.warning(request, f'Se anuló el saldo final. Aún debe anular los abonos {referencias}.')
            ConsumoHuesped.objects.filter(
                Q(venta=venta) | Q(venta__isnull=True, ticket__venta=venta)
                | Q(venta__isnull=True, ticket__pedido__venta=venta)
            ).delete()
            for nota in venta.pedidos.values_list('observaciones', flat=True):
                marca = re.match(r'^\[Campaña POS #(\d+)\]', nota or '')
                if marca:
                    OfertaTemporada.objects.filter(pk=marca[1], usos_actuales__gt=0).update(
                        usos_actuales=models.F('usos_actuales') - 1
                    )



            # Cancelar comandas activas asociadas para retirarlas inmediatamente de Cocina/Barra

            pedidos_asociados = venta.pedidos.filter(estado__in=['PENDIENTE', 'EN_PREPARACION', 'LISTO'])

            for ped_an in pedidos_asociados:

                ped_an.estado = 'CANCELADO'
                campos_estacion = [
                    'estado_' + e.lower()
                    for e in ped_an.get_estaciones_activas()
                    if getattr(ped_an, 'estado_' + e.lower()) != 'ENTREGADO'
                ]
                for campo in campos_estacion:
                    setattr(ped_an, campo, 'CANCELADO')

                ped_an.observaciones = ((ped_an.observaciones or '') + f' [Venta anulada: {motivo}]').strip()

                ped_an.save(update_fields=['estado', 'observaciones', 'actualizado_en', *campos_estacion])

                ped_an.tickets.exclude(estado='FINALIZADO').update(estado='FINALIZADO')



            # Si estaba ligada a una mesa, liberar mesa si no quedan otras ventas abiertas

            if venta.mesa_id and not venta.venta_origen_id:
                mesa = mesa_locked if (mesa_locked and mesa_locked.id == venta.mesa_id) else Mesa.objects.select_for_update().get(id=venta.mesa_id)
                ocupacion_posterior = not era_abierta and mesa.fecha_ocupacion and mesa.fecha_ocupacion > venta.fecha_hora
                if (mesa.estado == 'OCUPADA' and not ocupacion_posterior
                        and not Venta.objects.filter(mesa=mesa, estado='ABIERTA').exists()):
                    mesa.estado = 'HABILITADA'
                    mesa.fecha_ocupacion = None
                    mesa.mesero_asignado = None
                    mesa.comensales_actuales = 0
                    mesa.save(update_fields=['estado', 'fecha_ocupacion', 'mesero_asignado', 'comensales_actuales'])



            # Trazabilidad en AlertaTraslado / Bitácora

            audit_msg = (

                f"[ANULACIÓN #{venta.id}]{alerta_merma_tag} ${int(monto_previo):,} CLP. "

                f"Solicitado por {request.user.username}. "

                f"Autorizado por {autorizado_por.username}. Motivo: {motivo}"

            )

            AlertaTraslado.objects.create(

                empleado=request.user,

                punto_venta_origen=venta.punto_venta,

                punto_venta_destino=venta.punto_venta,

                autorizado_por=autorizado_por,

                fecha_hora=timezone.now(),

                motivo=audit_msg[:255]

            )



            messages.success(

                request,

                f"¡Venta #{venta.id} anulada exitosamente! Autorizado por supervisor '{autorizado_por.get_full_name() or autorizado_por.username}'. Registro guardado en auditoría."

            )

            return redirect(obtener_url_redireccion_segura(request, _ruta_monitor_pos(request)))



    return redirect(_ruta_monitor_pos(request))





@requiere_rol(['ADMINISTRADOR'])

def administrador_backup(request):

    """

    Generación manual/inmediata de Copia de Seguridad de la Base de Datos (Disaster Recovery).

    Crea un snapshot íntegro, comprimido y con verificación SHA-256 en la carpeta /backups/.

    """

    if request.method == 'POST':

        from django.core.management import call_command

        from io import StringIO

        out = StringIO()

        try:

            call_command('backup_safari', stdout=out)

            messages.success(request, "Copia de seguridad física generada con éxito en caliente, comprimida en GZIP y verificada con SHA-256.")

        except Exception:

            logger.exception("Error interno generando respaldo de base de datos")

            messages.error(request, "No fue posible generar la copia de seguridad. Revisa los registros del servidor.")

        return redirect('administrador')

    return redirect('administrador')





@never_cache
@requiere_rol(['ADMINISTRADOR'])

def exportar_reporte_ventas(request):

    """

    Exportacion de Reporte de Ventas en multiples formatos:

    - Excel (.xlsx) con openpyxl

    - Word (.docx) con python-docx

    - PDF / Vista imprimible oficial

    Soporta temporalidad: Dia especifico (de los 15 meses), Semana, Mes o Comparativa 15 meses.

    """

    from ventas.exportador_reportes import obtener_datos_reporte, generar_excel_ventas, generar_word_ventas



    tipo_rango_raw = request.GET.get('tipo_rango', '15_meses').strip()
    tipo_rango = tipo_rango_raw if tipo_rango_raw in {'dia', 'semana', 'mes', '15_meses'} else '15_meses'

    fecha_str = request.GET.get('fecha', '').strip()

    mes_str = request.GET.get('mes', '').strip()

    local_id = request.GET.get('local_id', 'todos').strip()

    formato = request.GET.get('formato', 'excel').strip().lower()



    datos = obtener_datos_reporte(tipo_rango=tipo_rango, fecha_str=fecha_str, mes_str=mes_str, local_id=local_id)

    timestamp = timezone.localtime().strftime('%Y%m%d_%H%M')



    if formato in ['pdf', 'imprimir']:
        return render(request, 'ventas/impresion/reporte_ventas_impresion.html', {'datos': datos})

    if formato in ['word', 'docx']:
        archivo_io = generar_word_ventas(datos)
        extension = 'docx'
        content_type = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    else:
        archivo_io = generar_excel_ventas(datos)
        extension = 'xlsx'
        content_type = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

    nombre_archivo = f"Reporte_Ventas_Parque_Safari_{tipo_rango}_{timestamp}.{extension}"
    archivo_io.seek(0)
    return FileResponse(archivo_io, as_attachment=True, filename=nombre_archivo, content_type=content_type)



# ==============================================================================

# CAMBIO OBLIGATORIO DE CONTRASEÑA CADA 6 MESES (ISO/IEC 27400 - Tarea 1)

# ==============================================================================

@never_cache
def cambiar_clave_expirada(request):

    """Permite renovar una contraseña expirada o forzar rotación semestral de clave"""

    if not request.user.is_authenticated:

        messages.error(request, "Debes iniciar sesión para actualizar tu contraseña.")

        return redirect('index')

    perfil = getattr(request.user, 'perfil', None)

    if not request.user.is_active or (perfil and not perfil.activo):

        logout(request)

        messages.error(request, "Tu cuenta de colaborador se encuentra inactiva. La sesión fue cerrada por seguridad.")

        return redirect('index')



    if request.method == 'POST':

        permitido_ip, retry_after, _ = verificar_rate_limit_ip(
            request,
            namespace='cambiar_clave_ip',
            max_requests=20,
            window_seconds=300,
        )
        if not permitido_ip:
            resp_429 = HttpResponse("Demasiados intentos de cambio de clave desde tu IP. Espera unos minutos.", status=429)
            resp_429['Retry-After'] = str(retry_after)
            return resp_429

        clave_actual = (request.POST.get('clave_actual', '') or '')[:30]

        nueva_clave = request.POST.get('nueva_clave', '')

        confirmar_clave = request.POST.get('confirmar_clave', '')



        if not request.user.check_password(clave_actual):

            messages.error(request, "La contraseña actual ingresada es incorrecta.")

            return render(request, 'ventas/acceso/cambiar_clave_expirada.html')



        if nueva_clave != confirmar_clave:

            messages.error(request, "La nueva contraseña y la confirmación no coinciden.")

            return render(request, 'ventas/acceso/cambiar_clave_expirada.html')



        if clave_actual == nueva_clave:

            messages.error(request, "La nueva contraseña no puede ser idéntica a la actual.")

            return render(request, 'ventas/acceso/cambiar_clave_expirada.html')



        mensaje_err = _validar_clave_colaborador(nueva_clave, user_candidate=request.user)
        if mensaje_err:
            messages.error(request, mensaje_err)
            return render(request, 'ventas/acceso/cambiar_clave_expirada.html')



        # Cifrar/hashear inmediatamente con PBKDF2/SHA-256 (Norma ISO/IEC 27400)

        request.user.set_password(nueva_clave)

        request.user.save()



        if perfil:

            perfil.debe_cambiar_clave = False

            perfil.fecha_cambio_clave = timezone.now()

            perfil.limpiar_intentos_fallidos()

            perfil.save(update_fields=['debe_cambiar_clave', 'fecha_cambio_clave', 'intentos_fallidos', 'bloqueado_hasta'])



        update_session_auth_hash(request, request.user)

        request.session.pop('requiere_cambio_clave', None)



        messages.success(request, "¡Contraseña actualizada exitosamente! Tu cuenta cumple con la política de seguridad semestral.")

        rol = obtener_rol_usuario(request.user)

        return redirect(RUTA_INICIO_POR_ROL.get(rol, 'index'))



    return render(request, 'ventas/acceso/cambiar_clave_expirada.html')





# ==============================================================================

# API VERIFICACIÓN QR Y CONVENIOS CABAÑAS (RF13 - Tarea 7)

# ==============================================================================

@never_cache
@requiere_rol(['CAJERO', 'ADMINISTRADOR', 'MESERO'])

def api_verificar_convenio_qr(request):

    """Verifica código QR o de barras con firma HMAC-SHA256 anti-fraude para cabañas y convenios"""

    permitido_ip, retry_after, _ = verificar_rate_limit_ip(
        request,
        namespace='api_verificar_convenio_qr',
        max_requests=40,
        window_seconds=60,
    )
    if not permitido_ip:
        resp_429 = JsonResponse({'ok': False, 'mensaje': 'Límite de verificaciones por IP alcanzado. Espera unos segundos.'}, status=429)
        resp_429['Retry-After'] = str(retry_after)
        return resp_429

    from ventas.utils import generar_firma_qr_convenio, verificar_firma_qr_convenio

    raw_codigo = limpiar_texto_seguro(request.GET.get('codigo', ''), max_length=120)
    firma_param = limpiar_texto_seguro(request.GET.get('firma', ''), max_length=64)

    if not raw_codigo:

        return JsonResponse({'ok': False, 'mensaje': 'Por favor ingresa o escanea un código QR o de barra.'}, status=400)

    # Detección de token criptográfico HMAC integrado (formato: CODIGO:FIRMA)
    if ':' in raw_codigo:
        partes_qr = raw_codigo.split(':', 1)
        codigo = partes_qr[0].strip()
        firma_qr = partes_qr[1].strip()
    else:
        codigo = raw_codigo
        firma_qr = firma_param

    # Si se suministró firma, verificar autenticidad matemática estricta
    if firma_qr:
        if not verificar_firma_qr_convenio(codigo, firma_qr):
            return JsonResponse({
                'ok': False,
                'encontrado': False,
                'tampered': True,
                'error_criptografico': True,
                'mensaje': 'ALERTA ANTI-FRAUDE: La firma criptográfica HMAC-SHA256 del código QR es inválida o ha sido adulterada.'
            }, status=403)



    # 1. Búsqueda prioritaria en Convenios Comerciales y Precios Especiales (RF07.5)

    conv_especial = PrecioEspecial.objects.filter(

        Q(codigo_convenio__iexact=codigo) | Q(nombre_condicion__iexact=codigo),

        activo=True

    ).select_related('producto').first()



    if conv_especial:

        hoy = timezone.localdate()

        vigente = conv_especial.es_vigente(hoy)

        return JsonResponse({

            'ok': True,

            'encontrado': True,

            'valido_hoy': vigente,

            'puede_consumir': vigente,

            'tipo': 'CONVENIO_INSTITUCIONAL',

            'codigo': conv_especial.codigo_convenio or str(conv_especial.id),

            'convenio_id': conv_especial.id,

            'nombre_condicion': conv_especial.nombre_condicion,

            'producto_id': conv_especial.producto.id,

            'producto_nombre': conv_especial.producto.nombre,

            'precio_base': float(conv_especial.producto.precio_base),

            'precio_convenio': float(conv_especial.precio),

            'ahorro_unitario': float(max(Decimal('0'), conv_especial.producto.precio_base - conv_especial.precio)),

            'mensaje': f"Convenio comercial '{conv_especial.nombre_condicion}' verificado para {conv_especial.producto.nombre}: ${conv_especial.precio:,.0f} CLP." if vigente else f"Convenio '{conv_especial.nombre_condicion}' fuera de vigencia."

        })



    convenio = ConvenioHuesped.objects.filter(codigo_qr__iexact=codigo).first()

    if not convenio:

        return JsonResponse({

            'ok': False,

            'encontrado': False,

            'mensaje': f'El código "{codigo}" no corresponde a ningún huésped o convenio registrado.'

        }, status=404)



    # Para convenios de huéspedes (ConvenioHuesped), la firma HMAC-SHA256 es estrictamente obligatoria
    if not firma_qr or not verificar_firma_qr_convenio(convenio.codigo_qr, firma_qr):
        return JsonResponse({
            'ok': False,
            'encontrado': False,
            'tampered': True,
            'error_criptografico': True,
            'mensaje': 'Código QR rechazado: se requiere firma criptográfica HMAC-SHA256 válida.'
        }, status=403)



    valido_hoy = convenio.es_valido_hoy()

    consumos_hoy = convenio.consumos_hoy_count()

    puede_consumir = convenio.puede_consumir_hoy()



    mensaje = "Pase válido y activo."

    if not convenio.activo:

        mensaje = "El convenio se encuentra desactivado administrativamente."

    elif not valido_hoy:

        mensaje = f"El pase no está vigente hoy (Estadía: {convenio.fecha_checkin.strftime('%d/%m/%Y')} al {convenio.fecha_checkout.strftime('%d/%m/%Y')})."

    elif not puede_consumir:

        mensaje = f"Límite diario alcanzado: ya se han utilizado {consumos_hoy} de {convenio.limite_diario} consumos permitidos hoy."



    partes_titular = [p for p in (convenio.nombre_titular or '').split() if p]

    titular_enmascarado = ' '.join((p[:2] + '***') if len(p) > 2 else (p[0] + '***') for p in partes_titular) or 'Huésped'



    return JsonResponse({

        'ok': True,

        'encontrado': True,

        'valido_hoy': valido_hoy,

        'puede_consumir': puede_consumir,

        'codigo': convenio.codigo_qr,

        'cabana': convenio.numero_cabana,

        'titular': titular_enmascarado,

        'tipo_beneficio': convenio.tipo_beneficio,

        'tipo_display': convenio.get_tipo_beneficio_display(),

        'valor_descuento': float(convenio.valor_descuento),

        'limite_diario': convenio.limite_diario,

        'consumos_hoy': consumos_hoy,

        'mensaje': mensaje

    })





@requiere_rol(['CAJERO', 'ADMINISTRADOR', 'MESERO'])

def api_aplicar_consumo_convenio(request):

    """Registra el consumo del beneficio (desayuno o descuento) asociado a un huésped de cabaña de forma atómica"""

    if request.method != 'POST':

        return JsonResponse({'ok': False, 'mensaje': 'Método no permitido'}, status=405)

    permitido_ip, retry_after, _ = verificar_rate_limit_ip(
        request,
        namespace='api_aplicar_consumo_convenio',
        max_requests=30,
        window_seconds=60,
    )
    if not permitido_ip:
        resp_429 = JsonResponse({'ok': False, 'mensaje': 'Límite de solicitudes por IP alcanzado.'}, status=429)
        resp_429['Retry-After'] = str(retry_after)
        return resp_429

    from decimal import InvalidOperation
    from ventas.utils import verificar_firma_qr_convenio

    raw_codigo = limpiar_texto_seguro(request.POST.get('codigo', ''), max_length=120)
    firma_param = limpiar_texto_seguro(request.POST.get('firma', ''), max_length=64)

    if ':' in raw_codigo:
        partes_qr = raw_codigo.split(':', 1)
        codigo = partes_qr[0].strip()
        firma_qr = partes_qr[1].strip()
    else:
        codigo = raw_codigo
        firma_qr = firma_param

    if not codigo:
        return JsonResponse({'ok': False, 'mensaje': 'Código de convenio requerido.'}, status=400)

    if not firma_qr or not verificar_firma_qr_convenio(codigo, firma_qr):
        return JsonResponse({
            'ok': False,
            'tampered': True,
            'error_criptografico': True,
            'mensaje': 'Firma criptográfica HMAC-SHA256 faltante o inválida.'
        }, status=403)

    ticket_id = request.POST.get('ticket_id')

    try:

        dec_orig = max(Decimal('0'), Decimal(str(request.POST.get('monto_original', '0'))))

    except (InvalidOperation, TypeError, ValueError):

        return JsonResponse({'ok': False, 'mensaje': 'Valores numéricos de montos inválidos.'}, status=400)

    with transaction.atomic():

        convenio = ConvenioHuesped.objects.select_for_update().filter(codigo_qr__iexact=codigo).first()

        if not convenio:

            return JsonResponse({'ok': False, 'mensaje': 'Convenio no encontrado.'}, status=404)

        if not convenio.puede_consumir_hoy():

            return JsonResponse({'ok': False, 'mensaje': 'El huésped ya alcanzó su límite de consumos de hoy o pase fuera de vigencia.'}, status=400)

        ticket = Ticket.objects.select_for_update().select_related('venta', 'punto_venta', 'pedido__venta').filter(id=ticket_id).first() if ticket_id else None

        if ticket_id and not ticket:

            return JsonResponse({'ok': False, 'mensaje': 'Ticket asociado no encontrado.'}, status=404)

        perfil_op = getattr(request.user, 'perfil', None)

        pv_validar = ticket.get_punto_venta() if ticket else (perfil_op.punto_venta_actual if perfil_op else None)

        if not pv_validar and obtener_rol_usuario(request.user) != 'ADMINISTRADOR':

            return JsonResponse({'ok': False, 'mensaje': 'Acceso denegado (RLS): no tienes un local operativo asignado.'}, status=403)

        if pv_validar and not validar_acceso_rls_local(request, pv_validar):

            return JsonResponse({'ok': False, 'mensaje': 'Acceso denegado (RLS): el recurso pertenece a otro local.'}, status=403)

        if ticket and ConsumoHuesped.objects.filter(ticket=ticket).exists():

            return JsonResponse({'ok': False, 'mensaje': 'Este ticket ya registró un consumo de convenio.'}, status=400)

        venta_ref = None
        if ticket:

            venta_ref = ticket.venta or (ticket.pedido.venta if ticket.pedido else None)

            if venta_ref:

                subtotal_det = sum(d.subtotal for d in venta_ref.detalles.all())

                if subtotal_det > Decimal('0'):

                    dec_orig = subtotal_det

                elif venta_ref.total and venta_ref.total > Decimal('0'):

                    dec_orig = venta_ref.total

        if convenio.tipo_beneficio == 'DESAYUNO_INCLUIDO':

            dec_bon = dec_orig

        elif convenio.tipo_beneficio == 'DESCUENTO_PORCENTAJE':

            pct_desc = max(Decimal('0'), min(Decimal('100'), Decimal(str(convenio.valor_descuento or 0))))

            dec_bon = Decimal(str(int(round(dec_orig * pct_desc / Decimal('100')))))

        elif convenio.tipo_beneficio == 'DESCUENTO_MONTO':

            dec_bon = min(dec_orig, max(Decimal('0'), Decimal(str(convenio.valor_descuento or 0))))

        else:

            dec_bon = Decimal('0')

        dec_pag = max(Decimal('0'), dec_orig - dec_bon)

        ConsumoHuesped.objects.create(

            convenio=convenio,

            ticket=ticket,
            venta=venta_ref,

            monto_original=dec_orig,

            monto_bonificado=dec_bon,

            monto_pagado=dec_pag,

            registrado_por=request.user,

            observaciones=f"Descuento aplicado en local: {convenio.get_tipo_beneficio_display()}"

        )

        consumos_actuales = convenio.consumos_hoy_count()

    partes_titular = [p for p in (convenio.nombre_titular or '').split() if p]

    titular_enmascarado = ' '.join((p[:2] + '***') if len(p) > 2 else (p[0] + '***') for p in partes_titular) or 'Huésped'

    return JsonResponse({

        'ok': True,

        'monto_original': float(dec_orig),

        'monto_bonificado': float(dec_bon),

        'monto_pagado': float(dec_pag),

        'mensaje': f"Beneficio aplicado exitosamente para {convenio.numero_cabana} ({titular_enmascarado}).",

        'consumos_hoy': consumos_actuales

    })





# ==============================================================================

# GESTIÓN ADMINISTRATIVA DE CONVENIOS CABAÑAS (Tarea 7)

# ==============================================================================

@never_cache
@requiere_rol(['ADMINISTRADOR'])

def administrador_convenios(request):
    """Panel de administración para dar de alta pases de cabañas y auditar desayunos consumidos"""
    if request.method == 'POST':

        accion = request.POST.get('accion')

        if accion == 'crear':

            numero_cabana = limpiar_texto_seguro(request.POST.get('numero_cabana', ''), max_length=50)

            nombre_titular = limpiar_texto_seguro(request.POST.get('nombre_titular', ''), max_length=100)

            rut_titular = limpiar_texto_seguro(request.POST.get('rut_titular', ''), max_length=15)

            tipo_beneficio = (request.POST.get('tipo_beneficio') or 'DESAYUNO_INCLUIDO').strip()
            tipos_validos = {cod for cod, _ in ConvenioHuesped.TIPOS_BENEFICIO}
            if tipo_beneficio not in tipos_validos:
                messages.error(request, "Tipo de beneficio de convenio inválido.")
                return redirect('administrador_convenios')

            valor_raw = (request.POST.get('valor_descuento', '100') or '').strip().replace(',', '.')
            valor_descuento = _parsear_decimal_finito(valor_raw)
            if valor_descuento is None or valor_descuento < Decimal('0') or valor_descuento > Decimal('99999999.99'):
                messages.error(request, "El valor de descuento del convenio debe estar entre $0 y $99.999.999 CLP.")
                return redirect('administrador_convenios')
            if tipo_beneficio == 'DESCUENTO_PORCENTAJE' and valor_descuento > Decimal('100'):
                messages.error(request, "El porcentaje de descuento del convenio debe estar entre 0% y 100%.")
                return redirect('administrador_convenios')

            limite_raw = (request.POST.get('limite_diario', '1') or '1').strip()
            try:
                limite_diario = min(10, max(1, int(limite_raw)))
            except (ValueError, TypeError):
                messages.error(request, "El límite diario del convenio debe ser un número entero entre 1 y 10.")
                return redirect('administrador_convenios')

            checkin_raw = (request.POST.get('fecha_checkin') or '').strip()
            checkout_raw = (request.POST.get('fecha_checkout') or '').strip()
            try:
                fecha_checkin = datetime.date.fromisoformat(checkin_raw) if checkin_raw else timezone.localdate()
                fecha_checkout = datetime.date.fromisoformat(checkout_raw)
            except (ValueError, TypeError):
                messages.error(request, "Las fechas de check-in y check-out deben tener formato válido (AAAA-MM-DD).")
                return redirect('administrador_convenios')

            if not numero_cabana or not nombre_titular:
                messages.error(request, "El número de cabaña y el nombre del titular son obligatorios.")
                return redirect('administrador_convenios')
            if fecha_checkout < fecha_checkin:
                messages.error(request, "La fecha de check-out no puede ser anterior al check-in.")
                return redirect('administrador_convenios')

            codigo_qr = limpiar_texto_seguro(request.POST.get('codigo_qr', ''), max_length=64)



            if not codigo_qr:

                import secrets

                codigo_qr = f"CAB-{numero_cabana.replace(' ', '')}-{secrets.token_hex(4).upper()}"

            if ConvenioHuesped.objects.filter(codigo_qr__iexact=codigo_qr).exists():
                messages.error(request, f"El código QR '{codigo_qr}' ya se encuentra registrado en otro convenio.")
                return redirect('administrador_convenios')



            ConvenioHuesped.objects.create(

                codigo_qr=codigo_qr,

                numero_cabana=numero_cabana,

                nombre_titular=nombre_titular,

                rut_titular=rut_titular,

                tipo_beneficio=tipo_beneficio,

                valor_descuento=valor_descuento,

                limite_diario=limite_diario,

                fecha_checkin=fecha_checkin,

                fecha_checkout=fecha_checkout,

                activo=True

            )

            messages.success(request, f"Pase para {numero_cabana} ({nombre_titular}) creado con éxito. Código QR: {codigo_qr}")

            return redirect('administrador_convenios')



        elif accion == 'toggle':

            convenio_id = (request.POST.get('convenio_id') or '').strip()
            if not (convenio_id.isascii() and convenio_id.isdigit()) or int(convenio_id) <= 0:
                messages.error(request, "Identificador de convenio inválido.")
                return redirect('administrador_convenios')

            c = get_object_or_404(ConvenioHuesped, id=int(convenio_id))

            c.activo = not c.activo

            c.save(update_fields=['activo'])

            estado_txt = "activado" if c.activo else "desactivado"

            messages.success(request, f"Pase de {c.numero_cabana} {estado_txt} correctamente.")

            return redirect('administrador_convenios')



    convenios = ConvenioHuesped.objects.all().order_by('-creado_en')

    consumos_hoy = ConsumoHuesped.objects.filter(fecha_hora__date=timezone.localdate()).select_related('convenio', 'registrado_por').order_by('-fecha_hora')



    context = {
        **_contexto_header_admin(),
        'convenios': convenios,
        'consumos_hoy': consumos_hoy,
        'total_convenios': convenios.count(),
        'activos_count': convenios.filter(activo=True).count(),
        'consumos_count': consumos_hoy.count(),
    }

    return render(request, 'ventas/administrador/administrador_convenios.html', context)





# ==============================================================================

# GESTIÓN DE OFERTAS DE TEMPORADA (Tarea 7)

# ==============================================================================

def _guardar_campana(datos, oferta):
    oferta.nombre = limpiar_texto_seguro(datos.get('nombre', oferta.nombre), max_length=100)
    oferta.descripcion = limpiar_texto_seguro(datos.get('descripcion', ''), max_length=250)
    oferta.banco_convenio = limpiar_texto_seguro(datos.get('banco_convenio', ''), max_length=100)
    oferta.tipo_campana = datos.get('tipo_campana', oferta.tipo_campana)
    oferta.medio_pago_requerido = datos.get('medio_pago_requerido', oferta.medio_pago_requerido)
    oferta.activa = datos.get('activa') == 'on'
    for campo in ('categoria_aplicable', 'producto_especifico'):
        if campo in datos:
            raw_fk = (datos.get(campo) or '').strip()
            if not raw_fk:
                setattr(oferta, campo + '_id', None)
            else:
                fk_id = _parsear_id_positivo(raw_fk)
                if fk_id is None:
                    raise ValidationError("Categoría o producto de campaña inválido.")
                setattr(oferta, campo + '_id', fk_id)
    for campo in ('fecha_inicio', 'fecha_fin', 'hora_inicio', 'hora_fin'):
        if campo in datos:
            setattr(oferta, campo, datos[campo] or None)
    dias = datos.get('dias_aplicables', oferta.dias_aplicables).upper().replace(';', ',')
    dias = list(dict.fromkeys(d.strip() for d in dias.split(',') if d.strip()))
    if dias != ['TODOS'] and not set(dias) <= {'LUN', 'MAR', 'MIE', 'JUE', 'VIE', 'SAB', 'DOM'}:
        raise ValidationError("Días de campaña inválidos.")
    oferta.dias_aplicables = ','.join(dias) or 'TODOS'
    for campo in ('descuento_porcentaje', 'monto_minimo_compra', 'tope_descuento_clp', 'precio_segunda_unidad'):
        if campo in datos and datos[campo]:
            valor = _parsear_decimal_finito(datos[campo])
            if valor is None or valor < 0 or valor > 99999999:
                raise ValidationError("Monto o porcentaje de campaña inválido.")
            setattr(oferta, campo, valor)
        elif campo in datos:
            setattr(oferta, campo, None if campo == 'precio_segunda_unidad' else Decimal('0'))
    limite_raw = str(datos.get('limite_usos', oferta.limite_usos) or '0').strip()
    if not (limite_raw.isascii() and limite_raw.isdigit() and len(limite_raw) <= 9):
        raise ValidationError("El límite de usos debe ser un entero positivo válido.")
    oferta.limite_usos = int(limite_raw)
    if oferta.tipo_campana == 'SEGUNDA_UNIDAD':
        if oferta.precio_segunda_unidad is None:
            raise ValidationError("Ingresa el precio de la segunda unidad.")
        oferta.descuento_porcentaje = Decimal('0')
    else:
        oferta.precio_segunda_unidad = None
        if not 0 < oferta.descuento_porcentaje <= 100:
            raise ValidationError("El descuento debe ser mayor que cero y hasta 100%.")
    oferta.full_clean()
    if oferta.fecha_inicio > oferta.fecha_fin:
        raise ValidationError("El término de la campaña debe ser posterior o igual a su inicio.")
    if oferta.tipo_campana == 'HAPPY_HOUR' and (
        not oferta.hora_inicio or not oferta.hora_fin or oferta.hora_inicio == oferta.hora_fin
    ):
        raise ValidationError("Happy Hour requiere hora de inicio y término diferentes.")
    oferta.save()


@requiere_rol(['ADMINISTRADOR'])

def administrador_ofertas_temporada(request):
    """
    Panel integral de Administración de Promociones, Descuentos por Tarjetas/Bancos
    y Campañas de Temporada (Parque Safari).
    Permite:
    - Crear, editar, pausar/activar y eliminar campañas de temporada y convenios con tarjetas.
    - Configurar límites comerciales: tope de descuento CLP, compra mínima, límite de usos.
    - Administrar promociones por producto (2da unidad a $1/$5/$500 o precio custom, 2x1, 3x2, % dto).
    - Asignar límites de promociones por comanda/ticket para control de costos.
    """
    if request.method == 'POST':
        accion = request.POST.get('accion')

        if accion in ('crear', 'editar_campana'):
            if accion == 'crear':
                oferta = OfertaTemporada(fecha_inicio=timezone.localdate())
            else:
                oferta_id = _parsear_id_positivo(request.POST.get('oferta_id'))
                if oferta_id is None:
                    messages.error(request, "Identificador de campaña inválido.")
                    return redirect('administrador_ofertas_temporada')
                oferta = get_object_or_404(OfertaTemporada, id=oferta_id)
            try:
                _guardar_campana(request.POST, oferta)
            except ValidationError as exc:
                messages.error(request, ' '.join(exc.messages))
            except (InvalidOperation, ValueError, TypeError, OverflowError):
                messages.error(request, "Los valores numéricos de la campaña son inválidos.")
            else:
                messages.success(request, f"Campaña '{oferta.nombre}' guardada correctamente.")
            return redirect('administrador_ofertas_temporada')

        # 3. Eliminar Campaña Permanentemente
        elif accion == 'eliminar_campana':
            oferta_id = _parsear_id_positivo(request.POST.get('oferta_id'))
            if oferta_id is None:
                messages.error(request, "Identificador de campaña inválido.")
                return redirect('administrador_ofertas_temporada')
            o = get_object_or_404(OfertaTemporada, id=oferta_id)
            nom = o.nombre
            o.delete()
            messages.success(request, f"Campaña '{nom}' eliminada permanentemente del sistema.")
            return redirect('administrador_ofertas_temporada')

        # 4. Toggle Pausar/Activar Campaña
        elif accion == 'toggle':
            oferta_id = _parsear_id_positivo(request.POST.get('oferta_id'))
            if oferta_id is None:
                messages.error(request, "Identificador de campaña inválido.")
                return redirect('administrador_ofertas_temporada')
            o = get_object_or_404(OfertaTemporada, id=oferta_id)
            o.activa = not o.activa
            o.save(update_fields=['activa'])
            estado = "activada" if o.activa else "pausada"
            messages.success(request, f"Campaña '{o.nombre}' {estado} correctamente.")
            return redirect('administrador_ofertas_temporada')

        # 5. Guardar / Editar Promoción de Producto (2da Unidad $X, 2x1, 3x2, % Dto)
        elif accion == 'guardar_promo_producto':
            producto_id = _parsear_id_positivo(request.POST.get('producto_id'))
            if producto_id is None:
                messages.error(request, "Identificador de producto inválido.")
                return redirect('administrador_ofertas_temporada')
            prod = get_object_or_404(Producto, id=producto_id)
            tipo_oferta = request.POST.get('tipo_oferta', 'SEGUNDA_1')
            precio_oferta_raw = (request.POST.get('precio_oferta') or '').strip()
            descuento_pct_raw = (request.POST.get('descuento_pct') or '').strip()
            limite_ticket_raw = (request.POST.get('limite_oferta_por_ticket') or '0').strip() or '0'
            descripcion_oferta = limpiar_texto_seguro(request.POST.get('descripcion_oferta', ''), max_length=120)

            precio_oferta_dec = None
            if precio_oferta_raw:
                precio_oferta_dec = _parsear_decimal_finito(precio_oferta_raw)
                if precio_oferta_dec is None or precio_oferta_dec < 0 or precio_oferta_dec > 99999999:
                    messages.error(request, "Precio o porcentaje de promoción inválido.")
                    return redirect('administrador_ofertas_temporada')

            descuento_pct_dec = None
            if descuento_pct_raw:
                descuento_pct_dec = _parsear_decimal_finito(descuento_pct_raw)
                if descuento_pct_dec is None or descuento_pct_dec < 0 or descuento_pct_dec > 100:
                    messages.error(request, "Precio o porcentaje de promoción inválido.")
                    return redirect('administrador_ofertas_temporada')

            prod.en_oferta = True
            prod.tipo_oferta = tipo_oferta
            if limite_ticket_raw.isascii() and limite_ticket_raw.isdigit() and len(limite_ticket_raw) <= 6:
                prod.limite_oferta_por_ticket = int(limite_ticket_raw)
            else:
                prod.limite_oferta_por_ticket = 0

            if tipo_oferta == 'SEGUNDA_1':
                val_segunda = precio_oferta_dec if precio_oferta_dec is not None else Decimal('1')
                prod.precio_oferta = val_segunda
                if not descripcion_oferta:
                    descripcion_oferta = f"Segunda unidad a ${val_segunda:,.0f} CLP"
            elif tipo_oferta == '2X1':
                prod.precio_oferta = None
                if not descripcion_oferta:
                    descripcion_oferta = "Promoción 2x1 (Lleva 2 y Paga 1)"
            elif tipo_oferta == '3X2':
                prod.precio_oferta = None
                if not descripcion_oferta:
                    descripcion_oferta = "Promoción 3x2 (Lleva 3 y Paga 2)"
            elif tipo_oferta == 'PRECIO_FIJO':
                val_fijo = precio_oferta_dec if precio_oferta_dec is not None else prod.precio_base
                prod.precio_oferta = val_fijo
                if not descripcion_oferta:
                    descripcion_oferta = f"Precio Especial: ${val_fijo:,.0f} CLP"
            elif tipo_oferta == 'DESCUENTO_PCT':
                val_pct = min(max(descuento_pct_dec if descuento_pct_dec is not None else Decimal('10'), Decimal('0')), Decimal('100'))
                prod.descuento_pct = val_pct
                if not descripcion_oferta:
                    descripcion_oferta = f"{val_pct}% Descuento Especial"
            elif tipo_oferta == 'SEGUNDA_PCT':
                val_pct = min(max(descuento_pct_dec if descuento_pct_dec is not None else Decimal('50'), Decimal('0')), Decimal('100'))
                prod.descuento_pct = val_pct
                if not descripcion_oferta:
                    descripcion_oferta = f"Segunda unidad con {val_pct:,.0f}% de descuento"
            elif tipo_oferta == 'LLEVA_2_POR':
                val_pack = precio_oferta_dec if precio_oferta_dec is not None else (prod.precio_base * Decimal('1.5'))
                prod.precio_oferta = val_pack
                if not descripcion_oferta:
                    descripcion_oferta = f"Pack 2 por ${val_pack:,.0f} CLP"
            elif tipo_oferta == 'CANTIDAD_MINIMA':
                val_unit = precio_oferta_dec if precio_oferta_dec is not None else prod.precio_base
                min_cant_raw = (request.POST.get('cantidad_minima_oferta') or '2').strip() or '2'
                if min_cant_raw.isascii() and min_cant_raw.isdigit() and len(min_cant_raw) <= 6:
                    min_cant = max(2, int(min_cant_raw))
                else:
                    min_cant = 2
                prod.precio_oferta = val_unit
                prod.cantidad_minima_oferta = min_cant
                if not descripcion_oferta:
                    descripcion_oferta = f"Desde {min_cant} un. a ${val_unit:,.0f} c/u"

            prod.descripcion_oferta = descripcion_oferta
            prod.save()
            messages.success(request, f"¡Promoción configurada exitosamente para '{prod.nombre}'!")
            return redirect('administrador_ofertas_temporada')

        # 6. Toggle Activar/Pausar Promoción de Producto
        elif accion == 'toggle_promo_producto':
            producto_id = _parsear_id_positivo(request.POST.get('producto_id'))
            if producto_id is None:
                messages.error(request, "Identificador de producto inválido.")
                return redirect('administrador_ofertas_temporada')
            prod = get_object_or_404(Producto, id=producto_id)
            prod.en_oferta = not prod.en_oferta
            prod.save(update_fields=['en_oferta'])
            estado = "activada" if prod.en_oferta else "pausada"
            messages.success(request, f"Promoción para '{prod.nombre}' {estado}.")
            return redirect('administrador_ofertas_temporada')

        # 7. Eliminar Promoción de Producto (quitar oferta)
        elif accion == 'eliminar_promo_producto':
            producto_id = _parsear_id_positivo(request.POST.get('producto_id'))
            if producto_id is None:
                messages.error(request, "Identificador de producto inválido.")
                return redirect('administrador_ofertas_temporada')
            prod = get_object_or_404(Producto, id=producto_id)
            prod.en_oferta = False
            prod.tipo_oferta = 'NINGUNA'
            prod.precio_oferta = None
            prod.descuento_pct = Decimal('0')
            prod.limite_oferta_por_ticket = 0
            prod.descripcion_oferta = None
            prod.save()
            messages.info(request, f"Promoción eliminada para '{prod.nombre}'. El producto vuelve a su tarifa estándar.")
            return redirect('administrador_ofertas_temporada')

        # 8. Compatibilidad histórica: activar/desactivar promo moneda 1
        elif accion == 'activar_promo_moneda_1':
            producto_id = _parsear_id_positivo(request.POST.get('producto_id'))
            if producto_id is None:
                messages.error(request, "Identificador de producto inválido.")
                return redirect('administrador_ofertas_temporada')
            prod = get_object_or_404(Producto, id=producto_id)
            prod.en_oferta = True
            prod.tipo_oferta = 'SEGUNDA_1'
            prod.precio_oferta = Decimal('1')
            prod.descripcion_oferta = 'Segunda unidad a $1 peso con moneda física (Ley 20.956)'
            prod.save()
            messages.success(request, f"¡Promoción oficial activada para '{prod.nombre}': 2da unidad a $1 peso con moneda física!")
            return redirect('administrador_ofertas_temporada')

        elif accion == 'desactivar_promo_moneda_1':
            producto_id = _parsear_id_positivo(request.POST.get('producto_id'))
            if producto_id is None:
                messages.error(request, "Identificador de producto inválido.")
                return redirect('administrador_ofertas_temporada')
            prod = get_object_or_404(Producto, id=producto_id)
            prod.en_oferta = False
            prod.tipo_oferta = 'NINGUNA'
            prod.precio_oferta = None
            prod.descripcion_oferta = None
            prod.save()
            messages.info(request, f"Promoción de moneda física desactivada para '{prod.nombre}'.")
            return redirect('administrador_ofertas_temporada')

    ofertas = OfertaTemporada.objects.all().order_by('-fecha_inicio')
    productos_en_oferta = Producto.objects.filter(
        Q(en_oferta=True) | ~Q(tipo_oferta='NINGUNA')
    ).order_by('nombre')
    todos_productos = Producto.objects.filter(activo=True).order_by('nombre')
    categorias = Categoria.objects.filter(activo=True)

    context = {
        **_contexto_header_admin(),
        'ofertas': ofertas,
        'activas_count': ofertas.filter(activa=True).count(),
        'productos_en_oferta': productos_en_oferta,
        'productos_oferta_count': productos_en_oferta.filter(en_oferta=True).count(),
        'todos_productos': todos_productos,
        'categorias': categorias,
        'tipos_campana_choices': OfertaTemporada.TIPOS_CAMPANA,
        'medios_pago_choices': OfertaTemporada.MEDIOS_PAGO_CHOICES,
        'tipos_oferta_producto_choices': Producto.TIPOS_OFERTA,
    }
    return render(request, 'ventas/administrador/administrador_ofertas_temporada.html', context)



# ==============================================================================

# REIMPRESIÓN TRAZABLE DE TICKETS (RF08.6)

# ==============================================================================

@requiere_rol(['ADMINISTRADOR', 'CAJERO', 'MESERO', 'COCINERO', 'BARRA'])

def reimprimir_ticket_view(request, ticket_id):

    """Reimprime un ticket de producción o comprobante de forma trazable (RF08.6)"""

    ticket = get_object_or_404(Ticket, id=ticket_id)

    if not validar_acceso_rls_local(request, ticket.get_punto_venta()):
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
            return JsonResponse({'ok': False, 'mensaje': 'Acceso denegado (RLS): ticket de otro local.'}, status=403)
        return error_403_view(request)

    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    try:
        reimprimir_ticket(ticket, usuario_solicitante=request.user)
    except ValidationError as exc:
        return _error_impresion(request, ticket, exc.messages[0], 409)
    if ticket.estado_impresion != 'IMPRESO':
        return _error_impresion(request, ticket, f'Falló la reimpresión de {ticket.codigo}. {ticket.error_impresion}', 503)



    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

        return JsonResponse({

            'ok': True,

            'ticket_id': ticket.id,

            'ticket_codigo': ticket.codigo,

            'tipo_destino': ticket.tipo_destino,

            'numero_reimpresiones': ticket.numero_reimpresiones,

            'contenido': ticket.contenido_impresion,

            'mensaje': f"Ticket #{ticket.codigo} reimpreso exitosamente (Copia #{ticket.numero_reimpresiones})."

        })



    messages.success(request, f"Ticket #{ticket.codigo} reimpreso exitosamente (Copia #{ticket.numero_reimpresiones}).")

    return redirect(obtener_url_redireccion_segura(request, 'vendedor'))



@never_cache
@requiere_rol(['ADMINISTRADOR', 'CAJERO', 'MESERO', 'COCINERO', 'BARRA'])

def ver_imprimir_ticket_digital(request, ticket_id):

    """

    Previsualización e impresión digital térmica de ticket (RF09.3).

    Permite abrir la ventana de impresión térmica o del navegador con formato 80mm/58mm.

    """

    ticket = get_object_or_404(Ticket.objects.select_related('punto_impresion', 'punto_venta', 'pedido', 'venta'), id=ticket_id)

    if not validar_acceso_rls_local(request, ticket.get_punto_venta()):

        return error_403_view(request)

    punto_imp = ticket.punto_impresion

    if not punto_imp and ticket.get_punto_venta():

        punto_imp = ticket.get_punto_venta().puntos_impresion.filter(tipo_destino=ticket.tipo_destino).first()



    venta_obj = ticket.venta or (ticket.pedido.venta if ticket.pedido else None)

    if (
        ticket.tipo_destino in ('CAJA', 'COMPROBANTE')
        and venta_obj
        and '[DESC_FUNCIONARIO' in (ticket.contenido_impresion or '')
    ):
        ticket.contenido_impresion = generar_contenido_comprobante_venta(
            venta_obj,
            es_reimpresion=ticket.es_reimpresion,
            num_reimpresion=ticket.numero_reimpresiones,
            usuario_reimpresion=ticket.ultima_reimpresion_por,
        )
        ticket.save(update_fields=['contenido_impresion'])

    subtotal_consumo = venta_obj.get_subtotal_consumo() if venta_obj else Decimal('0')

    propina_10 = int(round(Decimal(str(subtotal_consumo)) * Decimal('0.10')))

    propina_15 = int(round(Decimal(str(subtotal_consumo)) * Decimal('0.15')))

    propina_20 = int(round(Decimal(str(subtotal_consumo)) * Decimal('0.20')))

    monto_neto = venta_obj.get_monto_neto() if venta_obj else Decimal('0')

    monto_iva = venta_obj.get_monto_iva() if venta_obj else Decimal('0')



    return render(request, 'ventas/impresion/ticket_impresion_digital.html', {

        'ticket': ticket,

        'venta': venta_obj,

        'punto_impresion': punto_imp,

        'subtotal_consumo': subtotal_consumo,
        'desglose': desglose_venta(venta_obj) if venta_obj else None,
        'sugerir_propina': bool(venta_obj and venta_obj.estado != 'PAGADA' and not venta_obj.propina and
                                (venta_obj.modalidad == 'MESA' or venta_obj.mesa_id)),

        'monto_neto': monto_neto,

        'monto_iva': monto_iva,

        'propina_10': propina_10,

        'propina_15': propina_15,

        'propina_20': propina_20,

        'propina_sugerida': propina_10,

        'total_con_propina': int(subtotal_consumo) + propina_10

    })





@requiere_rol(['ADMINISTRADOR', 'CAJERO', 'MESERO', 'COCINERO', 'BARRA'])

def reintentar_impresion_view(request, ticket_id):

    """

    Reintenta el despacho de impresión de un ticket fallido o pendiente (RF09.4).

    Si el punto de impresión volvió a estar online, despacha sin alterar la venta.

    """

    ticket = get_object_or_404(Ticket, id=ticket_id)

    if not validar_acceso_rls_local(request, ticket.get_punto_venta()):
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
            return JsonResponse({'ok': False, 'error': 'Acceso denegado (RLS): ticket de otro local.'}, status=403)
        return error_403_view(request)

    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])

    resultado = reintentar_despacho_impresion(ticket, usuario=request.user if request.user.is_authenticated else None)
    if resultado.get('anulado'):
        return _error_impresion(request, ticket, resultado['error'], 409)



    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

        return JsonResponse({

            'ok': resultado.get('exito', False),

            'ticket_id': ticket.id,

            'ticket_codigo': ticket.codigo,

            'estado_impresion': ticket.estado_impresion,

            'intentos': ticket.intentos_impresion,

            'error': ticket.error_impresion,

            'mensaje': "Despacho a impresora completado con éxito." if resultado.get('exito') else f"Fallo al reintentar: {ticket.error_impresion}"

        })



    if resultado.get('exito'):

        messages.success(request, f"¡Ticket #{ticket.codigo} reenviado exitosamente a {ticket.punto_impresion.nombre if ticket.punto_impresion else 'la impresora'}!")

    else:

        messages.error(request, f"No se pudo completar el reintento de impresión de #{ticket.codigo}: {ticket.error_impresion}")



    return redirect(obtener_url_redireccion_segura(request, reverse('ver_imprimir_ticket_digital', args=[ticket.id])))





# ==============================================================================

# CONSUMO INTERNO DEL PERSONAL / FIADOS POR PLANILLA (RF10)

# ==============================================================================



@requiere_rol(['ADMINISTRADOR', 'CAJERO'])

def registrar_consumo_interno_view(request):

    """

    Endpoint y vista para registrar consumos de colaboradores o fiados por planilla (RF10).

    - Valida que el colaborador seleccionado esté activo (RF10.1).

    - Aplica precios oficiales tomados de la BD en Producto.precio_base (RF10.2).

    - Separación Contable Estricta (RF10.4): No crea registro en Venta ni suma a caja.total_recaudado.

    - Integridad y Atomicidad (RF10.5).

    """

    if request.method != 'POST':

        return JsonResponse({'ok': False, 'error': 'Método no permitido. Se requiere POST.'}, status=405)

    permitido_ip, retry_after, _ = verificar_rate_limit_ip(
        request,
        namespace='consumo_interno_ip',
        max_requests=35,
        window_seconds=60,
    )
    if not permitido_ip:
        resp_429 = JsonResponse({'ok': False, 'error': 'Límite de solicitudes alcanzado para este control.'}, status=429)
        resp_429['Retry-After'] = str(retry_after)
        return resp_429



    empleado_id = request.POST.get('empleado_id')

    tipo_consumo = request.POST.get('tipo_consumo', 'FIADO').upper()

    observaciones = limpiar_texto_seguro(request.POST.get('observaciones', ''), max_length=200)

    items_raw = request.POST.get('items_json', '[]')



    try:

        items = json.loads(items_raw) if isinstance(items_raw, str) else items_raw

    except Exception:

        items = []



    if not items:

        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

            return JsonResponse({'ok': False, 'error': 'Debes incluir al menos un producto para registrar consumo interno.'}, status=400)

        messages.error(request, 'Debes incluir al menos un producto para registrar consumo interno.')

        return redirect('crear_ticket')



    # Determinar punto de venta y caja

    perfil = getattr(request.user, 'perfil', None)

    punto_venta = perfil.punto_venta_actual if (perfil and perfil.punto_venta_actual) else None



    # Si es cajero, verificar caja activa

    hoy = timezone.localdate()

    jornada_activa = Jornada.objects.filter(estado='ABIERTA', fecha=hoy).first()

    caja_activa = None

    if jornada_activa:

        caja_activa = Caja.objects.filter(jornada=jornada_activa, cajero=request.user, estado='ABIERTA').first()



    es_admin = request.user.is_superuser or (perfil and perfil.rol == 'ADMINISTRADOR')
    if not es_admin and (not caja_activa or not punto_venta or caja_activa.punto_venta_id != punto_venta.id):
        return JsonResponse({'ok': False, 'error': 'Debes tener una caja abierta en tu local y en la jornada actual para registrar consumo interno.'}, status=400)
    if not punto_venta and es_admin:
        punto_venta = PuntoVenta.objects.filter(activo=True).first()

    try:

        consumo = registrar_consumo_interno(

            empleado=empleado_id,

            punto_venta=punto_venta,

            items=items,

            usuario_registro=request.user,

            tipo_consumo=tipo_consumo,

            observaciones=observaciones,

            caja=caja_activa

        )

    except (ValidationError, ValueError, TypeError) as e:

        err_msg = ' '.join(e.messages) if isinstance(e, ValidationError) else 'Datos de consumo interno inválidos.'

        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

            return JsonResponse({'ok': False, 'error': err_msg}, status=400)

        messages.error(request, f"Error al registrar consumo: {err_msg}")

        return redirect('crear_ticket')



    nombre_emp = consumo.empleado.get_full_name() or consumo.empleado.username

    msg_exito = f"¡Consumo #{consumo.id:04d} registrado con éxito para {nombre_emp} por ${int(consumo.total):,} CLP! (RF10 - Descuento por Planilla)."



    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):

        return JsonResponse({

            'ok': True,

            'consumo_id': consumo.id,

            'codigo_consumo': f"FIA-{consumo.id:04d}",

            'empleado': nombre_emp,

            'total': float(consumo.total),

            'tipo_consumo': consumo.get_tipo_consumo_display(),

            'mensaje': msg_exito

        })



    messages.success(request, msg_exito)

    return redirect('crear_ticket')





@requiere_rol(['ADMINISTRADOR'])

def administrador_consumos(request):

    """

    Panel Administrativo para Gestión y Liquidación de Consumos Internos y Fiados (RF10.3).

    - Monitorea saldos por colaborador y pendientes de descuento en nómina.

    - Permite liquidar por planilla o anular consumos erróneos.

    """

    if request.method == 'POST':
        with transaction.atomic():

            accion = request.POST.get('accion')
            campo_id = 'empleado_id' if accion == 'descontar_empleado' else 'consumo_id'
            valor_id_int = _parsear_id_positivo(request.POST.get(campo_id, ''))
            if accion not in ('descontar_empleado', 'descontar_individual', 'anular_individual') or valor_id_int is None:
                messages.error(request, 'La acción o el identificador del consumo no son válidos.')
                return redirect('administrador_consumos')



            if accion == 'descontar_empleado':

                emp = get_object_or_404(User.objects.select_for_update(), id=valor_id_int)

                consumos_pendientes = list(ConsumoInterno.objects.select_for_update().filter(empleado=emp, estado='REGISTRADO', tipo_consumo='FIADO').values_list('id', flat=True))

                total_liquidado = ConsumoInterno.objects.filter(id__in=consumos_pendientes).aggregate(total=Sum('total'))['total'] or 0



                liquidar_consumos_por_planilla(consumos_pendientes, supervisor=request.user)

                nombre_emp = emp.get_full_name() or emp.username

                messages.success(request, f"Se liquidaron exitosamente {len(consumos_pendientes)} consumos por un total de ${int(total_liquidado):,} CLP para {nombre_emp}.")



            elif accion == 'descontar_individual':

                consumo_id = request.POST.get('consumo_id')

                consumo = get_object_or_404(ConsumoInterno.objects.select_for_update(), id=consumo_id)

                if consumo.tipo_consumo != 'FIADO':

                    messages.warning(request, f"El consumo #{consumo.id:04d} ({consumo.get_tipo_consumo_display()}) no corresponde a descuento por planilla.")

                elif consumo.estado == 'REGISTRADO':

                    liquidar_consumos_por_planilla([consumo.id], supervisor=request.user)

                    messages.success(request, f"Consumo #{consumo.id:04d} liquidado y marcado como descontado por planilla.")

                else:

                    messages.warning(request, f"El consumo #{consumo.id:04d} ya se encuentra en estado {consumo.get_estado_display()}.")



            elif accion == 'anular_individual':

                consumo_id = request.POST.get('consumo_id')

                motivo_post = request.POST.get('motivo_anulacion')
                if motivo_post is not None:
                    motivo_anul = motivo_post.strip()
                    if len(motivo_anul) < 5:
                        messages.error(request, "Debe ingresar un motivo detallado de anulación (mínimo 5 caracteres) para auditoría.")
                        return redirect('administrador_consumos')
                else:
                    motivo_anul = "Anulación administrativa autorizada por supervisión"

                consumo = get_object_or_404(ConsumoInterno.objects.select_for_update(), id=consumo_id)

                if consumo.estado != 'REGISTRADO':

                    messages.warning(request, f"Acción denegada: El consumo #{consumo.id:04d} ya está {consumo.get_estado_display().lower()}.")

                    return redirect('administrador_consumos')

                consumo.estado = 'ANULADO'

                consumo.observaciones = f"{(consumo.observaciones or '')} [Anulado por {request.user.username}: {motivo_anul}]".strip()

                consumo.save(update_fields=['estado', 'observaciones'])

                AlertaTraslado.objects.create(

                    empleado=consumo.empleado,

                    punto_venta_origen=consumo.punto_venta,

                    punto_venta_destino=consumo.punto_venta,

                    autorizado_por=request.user,

                    motivo=f"[ANULACIÓN CONSUMO INTERNO #{consumo.id}] Empleado: {consumo.empleado.username}, Total: ${consumo.total}. Motivo: {motivo_anul}"[:255]

                )

                messages.warning(request, f"El consumo #{consumo.id:04d} ha sido anulado y registrado en auditoría inmutable.")



            return redirect('administrador_consumos')




    # Filtros GET

    filtro_estado = request.GET.get('estado', '').strip()

    filtro_local = request.GET.get('local_id', '').strip()



    consumos_qs = ConsumoInterno.objects.select_related('empleado', 'empleado__perfil', 'punto_venta', 'registrado_por', 'descontado_por').prefetch_related('detalles__producto').all()



    if filtro_estado:

        consumos_qs = consumos_qs.filter(estado=filtro_estado)



    filtro_local_int = _parsear_id_positivo(filtro_local)
    if filtro_local_int is not None:

        consumos_qs = consumos_qs.filter(punto_venta_id=filtro_local_int)



    # KPIs Globales (solo FIADO compromete descuento por planilla)

    total_pendiente = ConsumoInterno.objects.filter(estado='REGISTRADO', tipo_consumo='FIADO').aggregate(t=Sum('total'))['t'] or Decimal('0.00')

    total_descontado = ConsumoInterno.objects.filter(estado='DESCONTADO', tipo_consumo='FIADO').aggregate(t=Sum('total'))['t'] or Decimal('0.00')

    empleados_con_deuda = ConsumoInterno.objects.filter(estado='REGISTRADO', tipo_consumo='FIADO').values('empleado').distinct().count()



    # Resumen por Colaborador con Indicadores de Riesgo Crediticio Anti-Fraude

    deudas = dict(ConsumoInterno.objects.filter(estado='REGISTRADO', tipo_consumo='FIADO').values('empleado_id').annotate(deuda=Sum('total')).values_list('empleado_id', 'deuda'))
    colaboradores_perfiles = PerfilEmpleado.objects.filter(
        Q(usuario__is_active=True) | Q(usuario_id__in=deudas)
    ).select_related('usuario', 'punto_venta_actual').order_by('usuario__first_name', 'usuario__username')

    resumen_colaboradores = []

    colaboradores_alto_riesgo = 0

    for p in colaboradores_perfiles:

        deuda = deudas.get(p.usuario_id, Decimal('0.00'))

        if deuda >= Decimal('60000'):

            nivel_riesgo = 'ALTO'

            colaboradores_alto_riesgo += 1

        elif deuda >= Decimal('30000'):

            nivel_riesgo = 'MODERADO'

        elif deuda > Decimal('0'):

            nivel_riesgo = 'BAJO'

        else:

            nivel_riesgo = 'AL_DIA'



        resumen_colaboradores.append({

            'usuario': p.usuario,

            'rut': getattr(p, 'rut', '') or 'Sin registrar',

            'rol': p.get_rol_display(),

            'local_nombre': p.punto_venta_actual.nombre if p.punto_venta_actual else 'Sin Asignar',

            'total_pendiente': deuda,

            'nivel_riesgo': nivel_riesgo

        })



    # Ordenar: primero los que tienen deuda pendiente descendente

    resumen_colaboradores.sort(key=lambda x: (x['total_pendiente'] <= 0, -x['total_pendiente'], x['usuario'].username))



    locales = PuntoVenta.objects.filter(activo=True).order_by('id')



    context = {
        **_contexto_header_admin(locales=locales),
        'total_pendiente': total_pendiente,
        'total_descontado': total_descontado,
        'empleados_con_deuda': empleados_con_deuda,
        'colaboradores_alto_riesgo': colaboradores_alto_riesgo,
        'consumos': consumos_qs,
        'resumen_colaboradores': resumen_colaboradores,
    }

    return render(request, 'ventas/administrador/administrador_consumos.html', context)







@never_cache
@requiere_rol(['COCINERO', 'BARRA', 'ADMINISTRADOR', 'MESERO', 'CAJERO'])
def api_sincronizacion_estado(request):
    """Delta consistente entre workers, con lecturas escalares de BD y sin caché HTTP."""
    hoy = timezone.localdate()
    zona = request.GET.get('zona', 'TODAS').upper()
    local_id = request.GET.get('local_id')
    perfil = getattr(request.user, 'perfil', None)
    es_admin = request.user.is_superuser or (perfil and perfil.rol == 'ADMINISTRADOR')
    if zona == 'ADMIN':
        if not es_admin:
            return JsonResponse({'ok': False, 'error': 'Acceso denegado (RLS): exclusivo de administración.'}, status=403)
        alertas = AlertaTraslado.objects.filter(leida=False).aggregate(cantidad=Count('id'), ultimo=Max('id'))
        resumen = {}
        firma = _firma_estado_bd(hoy, resumen=resumen)
        version = hashlib.sha256(f"{firma}:{alertas}".encode()).hexdigest()[:16]
        response = JsonResponse({'ok': True, 'es_admin': es_admin, 'version': version, 'alertas_no_leidas': alertas['cantidad'], **resumen})
    else:
        local = None
        if local_id:
            local_id_int = _parsear_id_positivo(local_id)
            if local_id_int is None:
                return JsonResponse({'ok': False, 'error': 'Local inválido.'}, status=400)
            local = PuntoVenta.objects.filter(pk=local_id_int, activo=True).first()
            if not local:
                return JsonResponse({'ok': False, 'error': 'Local no disponible.'}, status=404)
            if not validar_acceso_rls_local(request, local):
                return JsonResponse({'ok': False, 'error': 'Acceso denegado (RLS): no puedes consultar estados de otro local.'}, status=403)
        elif perfil and perfil.punto_venta_actual_id:
            local = perfil.punto_venta_actual
        elif es_admin:
            local = PuntoVenta.objects.filter(activo=True).first()
        if not local:
            return JsonResponse({'ok': False, 'error': 'Acceso denegado (RLS): trabajador sin punto de venta asignado.'}, status=403)
        inicio, fin = _rango_dia(hoy)
        es_kds = zona in ('COCINA', 'BARRA')
        qs_pedidos = Pedido.objects.filter(
            venta__punto_venta=local, creado_en__gte=max(inicio, timezone.now() - datetime.timedelta(hours=4)),
            creado_en__lt=fin, estado__in=['PENDIENTE', 'EN_PREPARACION', 'LISTO'],
        ).exclude(venta__estado__in=['ANULADA', 'CANCELADA']).exclude(venta__caja__jornada__estado='CERRADA')
        if not es_kds:
            qs_pedidos = qs_pedidos.select_related('venta__mesa')
            if obtener_rol_usuario(request.user) == 'MESERO':
                qs_pedidos = qs_pedidos.exclude(_pedido_de_ocupacion_anterior())
        pedidos = list(qs_pedidos.prefetch_related(Prefetch('detalles', queryset=DetallePedido.objects.select_related('producto__categoria').only(
              'id', 'pedido_id', 'producto_id', 'producto__nombre', 'producto__destino_operativo', 'producto__categoria_id', 'producto__categoria__nombre', 'producto__categoria__destino_defecto'
          ))).order_by('id'))
        leidas = set() if es_kds else _claves_avisos_leidos(request.user, pedidos)
        pendientes = preparacion = listos = 0
        activos = []
        detalle = []
        for pedido in pedidos:
            estaciones = pedido.get_estaciones_activas()
            if zona in ('COCINA', 'BARRA'):
                estado = getattr(pedido, 'estado_' + zona.lower())
                if zona not in estaciones or estado not in ('PENDIENTE', 'EN_PREPARACION', 'LISTO'):
                    continue
            else:
                estado = pedido.estado
            activos.append(pedido.id)
            pendientes += estado == 'PENDIENTE'
            preparacion += estado == 'EN_PREPARACION'
            if zona in ('COCINA', 'BARRA'):
                listos += estado == 'LISTO'
                continue
            listos += pedido.estado == 'LISTO' or pedido.estado_cocina == 'LISTO' or pedido.estado_barra == 'LISTO'
            for estacion in _estaciones_listas(pedido):
                key = f"{pedido.id}:{estacion}"
                if key not in leidas:
                    detalle.append({'key': key, 'pedido_id': pedido.id, 'codigo': f"COM-{pedido.id:04d}",
                                    'estacion': {'COCINA': 'Cocina', 'BARRA': 'Barra', 'GENERAL': 'Cocina/Barra'}[estacion],
                                    'mesa': pedido.venta.mesa.identificador if pedido.venta.mesa_id else 'Mostrador', 'es_mesa': bool(pedido.venta.mesa_id)})
        resumen = {}
        firma = _firma_estado_bd(hoy, local.id, resumen=resumen)
        version = hashlib.sha256(json.dumps([firma, zona, activos, [i['key'] for i in detalle]], separators=(',', ':')).encode()).hexdigest()[:16]
        extra_local = {'local_id': local.id, 'local_nombre': local.nombre, 'es_admin': es_admin}
        if es_admin and local_id is not None and str(local_id).strip() != '':
            extra_local['perfil_local_id'] = local.id
            extra_local['perfil_local_nombre'] = local.nombre
        elif perfil and perfil.punto_venta_actual_id:
            extra_local['perfil_local_id'] = perfil.punto_venta_actual_id
            extra_local['perfil_local_nombre'] = perfil.punto_venta_actual.nombre
        response = JsonResponse({'ok': True, 'version': version, 'cola_total': pendientes + preparacion + listos,
                                 'pendientes': pendientes, 'preparacion': preparacion, 'listos': listos,
                                 'pedidos_listos': listos, 'activos_ids': activos, 'listos_detalle': detalle,
                                 'notificaciones_no_leidas': len({i['pedido_id'] for i in detalle}), **extra_local, **resumen})
    response['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response['Pragma'] = 'no-cache'
    return response





@requiere_rol(['COCINERO', 'BARRA', 'ADMINISTRADOR'])

def api_toggle_stock_producto(request):

    """

    Permite al personal de cocina/barra pausar o habilitar un plato en tiempo real con 1 clic (RF15).

    Cuando un insumo se agota en cocina, se desactiva inmediatamente para que meseros y cajeros

    vean el aviso 'Agotado en cocina' y no puedan ingresarlo en comandas ni tickets.

    """

    if request.method != 'POST':

        return JsonResponse({'ok': False, 'error': 'Método no permitido. Se requiere POST.'}, status=405)

    permitido_ip, retry_after, _ = verificar_rate_limit_ip(
        request,
        namespace='api_toggle_stock_ip',
        max_requests=45,
        window_seconds=60,
    )
    if not permitido_ip:
        resp_429 = JsonResponse({'ok': False, 'error': 'Límite de solicitudes alcanzado para este control.'}, status=429)
        resp_429['Retry-After'] = str(retry_after)
        return resp_429



    body = {}
    if 'application/json' in (request.content_type or '').lower() and request.body:
        try:
            decoded = json.loads(request.body.decode('utf-8'))
            if isinstance(decoded, dict):
                body = decoded
        except Exception as exc:
            logger.warning("Payload JSON inválido en api_toggle_stock_producto: %s", exc)

    prod_id = request.POST.get('producto_id') or body.get('producto_id')



    if not prod_id:

        return JsonResponse({'ok': False, 'error': 'Identificador de producto no especificado.'}, status=400)



    prod_id = _parsear_id_positivo(prod_id)
    if prod_id is None:

        return JsonResponse({'ok': False, 'error': 'Identificador numérico inválido.'}, status=400)



    with transaction.atomic():

        prod = Producto.objects.select_for_update().filter(id=prod_id).first()

        if not prod:

            return JsonResponse({'ok': False, 'error': f"El producto #{prod_id} no existe."}, status=404)

        asignados = PuntoVenta.objects.filter(Q(productos_disponibles=prod) | Q(menus__productos=prod, menus__activo=True)).distinct()
        perfil = getattr(request.user, 'perfil', None)
        local_id = request.POST.get('local_id') or body.get('local_id') or getattr(perfil, 'punto_venta_actual_id', None)
        if not local_id and asignados.count() == 1:
            local_id = asignados.first().pk
        local_id_int = _parsear_id_positivo(local_id)
        pv_prod = PuntoVenta.objects.select_for_update().filter(pk=local_id_int, id__in=asignados.values('id')).first() if local_id_int else None
        if not pv_prod or not validar_acceso_rls_local(request, pv_prod):
            return JsonResponse({'ok': False, 'error': 'El producto no pertenece al local operativo autorizado.'}, status=403)
        pausado = pv_prod.productos_pausados_kds().filter(pk=prod.pk).exists()
        compartido = asignados.exclude(pk=pv_prod.pk).exists() or prod.menus.exclude(punto_venta=pv_prod).exists()
        if pausado:
            if not prod.activo:
                return JsonResponse({'ok': False, 'error': 'El producto está desactivado globalmente en el catálogo.'}, status=400)
            for lista in pv_prod.menus.filter(nombre=Menu.PAUSA_KDS, activo=False):
                lista.productos.remove(prod)
            disponible = prod.activo
        elif compartido:
            if not prod.activo:
                return JsonResponse({'ok': False, 'error': 'El producto compartido está desactivado en el catálogo general.'}, status=400)
            pausa, _ = pv_prod.menus.get_or_create(nombre=Menu.PAUSA_KDS, activo=False)
            pausa.productos.add(prod)
            disponible = False
        else:
            prod.activo = not prod.activo
            prod.save(update_fields=['activo'])
            disponible = prod.activo
        es_barra_prod = prod.get_destino_operativo() == 'BARRA'
        area_agotado = 'AGOTADO EN BARRA' if es_barra_prod else 'AGOTADO EN COCINA'
        etiqueta_item = 'Producto' if es_barra_prod else 'Plato'
        estado_txt = 'DISPONIBLE' if disponible else area_agotado
        usuario_nom = request.user.get_full_name() or request.user.username
        AlertaTraslado.objects.create(

            empleado=request.user,

            punto_venta_origen=pv_prod,

            punto_venta_destino=pv_prod,

            autorizado_por=request.user,

            motivo=f"[KDS STOCK] {etiqueta_item} '{prod.nombre}' marcado como {estado_txt} por {usuario_nom}"[:255]

        )



    return JsonResponse({

        'ok': True,

        'producto_id': prod.id,

        'nombre': prod.nombre,

        'activo': disponible,
        'local_id': pv_prod.pk,

        'mensaje': f"{etiqueta_item} '{prod.nombre}' actualizado a {estado_txt}."

    })



@never_cache
@requiere_rol(['CAJERO', 'MESERO', 'ADMINISTRADOR'])
def api_marcar_pedido_leido(request):
    if request.method != 'POST':
        response = JsonResponse({'ok': False, 'error': 'Se requiere POST.'}, status=405)
        response['Allow'] = 'POST'
        return response
    pedido_id = request.POST.get('pedido_id', '')
    estacion = request.POST.get('estacion', 'TODAS').upper()
    if not pedido_id.isdigit() or estacion not in ('TODAS', 'COCINA', 'BARRA', 'GENERAL'):
        return JsonResponse({'ok': False, 'error': 'Pedido o estación inválidos.'}, status=400)
    pedido = get_object_or_404(Pedido.objects.select_related('venta__punto_venta').prefetch_related('detalles__producto__categoria'), pk=int(pedido_id))
    if not validar_acceso_rls_local(request, pedido.venta.punto_venta):
        return JsonResponse({'ok': False, 'error': 'No puedes leer avisos de otro local.'}, status=403)
    if pedido.estado in ('ENTREGADO', 'CANCELADO'):
        return JsonResponse({'ok': True})
    listas = _estaciones_listas(pedido)
    if estacion != 'TODAS':
        listas = [e for e in listas if e == estacion]
    if not listas:
        return JsonResponse({'ok': False, 'error': 'El pedido todavía no está listo en esa estación.'}, status=409)
    with transaction.atomic():
        for e in listas:
            LecturaPedidoListo.objects.get_or_create(usuario=request.user, pedido=pedido, estacion=e)
    return JsonResponse({'ok': True, 'claves_leidas': [f"{pedido.id}:{e}" for e in listas]})




def _firma_estado_bd(hoy, local_id=None, resumen=None):
    """Agregados escalares directos a BD, compartidos por todos los workers WSGI."""
    inicio, fin = _rango_dia(hoy)
    ventas = Venta.objects.filter(fecha_hora__gte=inicio, fecha_hora__lt=fin)
    pedidos = Pedido.objects.filter(creado_en__gte=inicio, creado_en__lt=fin)
    mesas = Mesa.objects.all()
    cajas = Caja.objects.filter(jornada__fecha=hoy)
    menus = Menu.objects.all()
    pv_through = Producto.puntos_venta.through.objects.all()
    menu_through = Menu.productos.through.objects.all()
    if local_id is not None:
        ventas = ventas.filter(punto_venta_id=local_id)
        pedidos = pedidos.filter(venta__punto_venta_id=local_id)
        mesas = mesas.filter(punto_venta_id=local_id)
        cajas = cajas.filter(punto_venta_id=local_id)
        menus = menus.filter(punto_venta_id=local_id)
        pv_through = pv_through.filter(puntoventa_id=local_id)
        menu_through = menu_through.filter(menu__punto_venta_id=local_id)

    ventas_agg = ventas.aggregate(
        cant_ventas=Count('id'),
        max_id=Max('id'),
        max_fecha=Max('fecha_hora'),
        ventas_hoy=Count('id', filter=~Q(estado__in=['ANULADA', 'CANCELADA'])),
        pagadas=Count('id', filter=Q(estado='PAGADA')),
        abiertas=Count('id', filter=Q(estado='ABIERTA')),
        anuladas=Count('id', filter=Q(estado='ANULADA')),
        suma_total=Sum('total'),
        suma_abonos=Sum('monto_abonado_parcial'),
        suma_mesa=Sum('mesa_id'),
        mp_ef=Count('id', filter=Q(metodo_pago='EFECTIVO')),
        mp_deb=Count('id', filter=Q(metodo_pago='DEBITO')),
        mp_cre=Count('id', filter=Q(metodo_pago='CREDITO')),
        mp_trf=Count('id', filter=Q(metodo_pago='TRANSFERENCIA')),
    )
    pedidos_agg = pedidos.aggregate(
        cant_pedidos=Count('id'),
        max_id=Max('id'),
        max_actualizado=Max('actualizado_en'),
        pendientes=Count('id', filter=Q(estado='PENDIENTE')),
        en_prep=Count('id', filter=Q(estado='EN_PREPARACION')),
        listos=Count('id', filter=Q(estado='LISTO')),
        entregados=Count('id', filter=Q(estado='ENTREGADO')),
        coc_pend=Count('id', filter=Q(estado_cocina='PENDIENTE')),
        coc_prep=Count('id', filter=Q(estado_cocina='EN_PREPARACION')),
        coc_listo=Count('id', filter=Q(estado_cocina='LISTO')),
        bar_pend=Count('id', filter=Q(estado_barra='PENDIENTE')),
        bar_prep=Count('id', filter=Q(estado_barra='EN_PREPARACION')),
        bar_listo=Count('id', filter=Q(estado_barra='LISTO')),
    )
    mesas_agg = mesas.aggregate(
        total=Count('id'),
        max_id=Max('id'),
        ocupadas=Count('id', filter=Q(estado='OCUPADA')),
        habilitadas=Count('id', filter=Q(estado='HABILITADA')),
        reservadas=Count('id', filter=Q(estado='RESERVADA')),
        inactivas=Count('id', filter=Q(estado='INACTIVA')),
        max_ocupacion=Max('fecha_ocupacion'),
        cant_asignadas=Count('mesero_asignado_id'),
        suma_mesero=Sum('mesero_asignado_id'),
        suma_comensales=Sum('comensales_actuales'),
    )
    cajas_agg = cajas.aggregate(
        total=Count('id'),
        max_id=Max('id'),
        abiertas=Count('id', filter=Q(estado='ABIERTA')),
        cerradas=Count('id', filter=Q(estado='CERRADA')),
        suma_apertura=Sum('monto_apertura'),
        max_cierre=Max('fecha_hora_cierre'),
    )
    productos_agg = Producto.objects.aggregate(
        total=Count('id'),
        max_id=Max('id'),
        activos=Count('id', filter=Q(activo=True)),
        en_oferta=Count('id', filter=Q(en_oferta=True)),
        suma_precio=Sum('precio_base'),
        suma_oferta=Sum('precio_oferta'),
        suma_desc_pct=Sum('descuento_pct'),
        suma_limite_of=Sum('limite_oferta_por_ticket'),
        suma_min_of=Sum('cantidad_minima_oferta'),
        max_desc_trab=Max('descuento_trabajador_pct'),
        suma_trab_fijo=Sum('precio_trabajador_fijo'),
    )
    menus_agg = menus.aggregate(
        total=Count('id'),
        max_id=Max('id'),
        activos=Count('id', filter=Q(activo=True)),
    )
    jornadas_agg = Jornada.objects.filter(fecha=hoy).aggregate(
        total=Count('id'),
        max_id=Max('id'),
        abiertas=Count('id', filter=Q(estado='ABIERTA')),
    )
    pv_through_cnt = pv_through.aggregate(total=Count('id'), max_id=Max('id'))
    menu_through_cnt = menu_through.aggregate(total=Count('id'), max_id=Max('id'))

    if resumen is not None:
        resumen['ventas_hoy'] = ventas_agg['ventas_hoy'] or 0
        max_act = pedidos_agg['max_actualizado']
        resumen['ts'] = int(max_act.timestamp()) if max_act else 0
        resumen['mesas_ocupadas'] = mesas_agg['ocupadas'] or 0
        resumen['cajas_abiertas'] = cajas_agg['abiertas'] or 0

    payload = [
        ventas_agg,
        pedidos_agg,
        mesas_agg,
        cajas_agg,
        productos_agg,
        menus_agg,
        jornadas_agg,
        pv_through_cnt,
        menu_through_cnt,
    ]
    return hashlib.sha256(
        json.dumps(payload, default=str, sort_keys=True, separators=(',', ':')).encode('utf-8')
    ).hexdigest()[:16]
