"""

Utilidades y Lógica Financiera para Parque Safari (Venta_safari).

Normativas Oficiales:

- Ley N° 20.956 (Regla de Redondeo en Efectivo del Banco Central de Chile).

- Subproceso de Cuadratura y Arqueo de Cajas (Protocolo Oficial de Cierre).

- Soporte para Eventos Promocionales con monedas de $1 y $5 pesos.

"""



import logging
import re

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.core.exceptions import ValidationError

from django.utils import timezone

from django.db import transaction


logger = logging.getLogger(__name__)

from django.db.models import Count, Sum

from .models import Caja, Jornada, Mesa, Producto, PrecioEspecial, DetalleVenta, RegistroPrecioEspecial, Venta





def calcular_redondeo_ley_20956(monto, metodo_pago='EFECTIVO', tiene_promo_moneda_fisica=False):

    """

    Aplica la Regla de Redondeo para operaciones en efectivo (1 al 5 hacia abajo, 6 al 9 hacia arriba):

    - Cantidades que terminen en 1, 2, 3, 4 o 5 se redondean hacia abajo a la decena inferior.

    - Cantidades que terminen en 6, 7, 8 o 9 se redondean hacia arriba a la decena superior.

    - Regla comercial del evento promocional: se conserva el cobro exacto configurado para monedas físicas.

      se cobran al valor exacto de la moneda promocional para permitir su recepción física y cuadratura en caja.

    - Operaciones con tarjetas o transferencias electrónicas no se redondean (pago al peso exacto).

    

    Retorna tupla: (monto_final, ajuste_redondeo)

    Ejemplos:

      $1 -> $1 (Evento promocional con moneda de $1 peso)

      $5 -> $5 (Evento promocional con moneda de $5 pesos)

      $1.994 -> $1.990 (ajuste: -4)

      $1.995 -> $1.990 (ajuste: -5)

      $2.000 -> $2.000 (ajuste: 0)

    """

    monto_dec = Decimal(str(monto))

    if metodo_pago.upper() != 'EFECTIVO':

        return monto_dec, Decimal('0')



    monto_int = int(round(float(monto_dec)))



    # Excepción para eventos promocionales con monedas físicas de $1 o $5 pesos

    if 0 < monto_int <= 5 or tiene_promo_moneda_fisica:

        return Decimal(str(monto_int)), Decimal('0')



    resto = monto_int % 10



    if resto == 0:

        ajuste = 0

        final = monto_int

    elif resto <= 5:

        ajuste = -resto

        final = monto_int - resto

    else:

        ajuste = 10 - resto

        final = monto_int + ajuste



    return Decimal(str(final)), Decimal(str(ajuste))





def calcular_resumen_caja(caja):

    """

    Calcula el balance y resumen consolidado de una sesión de Caja:

    - Fondo de sencillo inicial (apertura)

    - Desglose de ventas por método de pago (Efectivo, Débito, Crédito, Transferencia)

    - Total de efectivo esperado para cuadratura

    """

    agrupado = (
        caja.ventas.filter(estado='PAGADA')
        .values('metodo_pago')
        .annotate(total=Sum('total'), cnt=Count('id'))
    )
    totales_mp = {}
    total_transacciones = 0
    for row in agrupado:
        mp = (row['metodo_pago'] or '').upper()
        totales_mp[mp] = totales_mp.get(mp, Decimal('0')) + (row['total'] or Decimal('0'))
        total_transacciones += int(row['cnt'] or 0)

    ventas_efectivo = totales_mp.get('EFECTIVO', Decimal('0'))
    ventas_debito = totales_mp.get('DEBITO', Decimal('0'))
    ventas_credito = totales_mp.get('CREDITO', Decimal('0'))
    ventas_transferencia = totales_mp.get('TRANSFERENCIA', Decimal('0'))

    total_ventas = ventas_efectivo + ventas_debito + ventas_credito + ventas_transferencia
    total_efectivo_esperado = Decimal(str(caja.monto_apertura)) + ventas_efectivo



    return {

        'monto_apertura': caja.monto_apertura,

        'ventas_efectivo': ventas_efectivo,

        'ventas_debito': ventas_debito,

        'ventas_credito': ventas_credito,

        'ventas_transferencia': ventas_transferencia,

        'total_ventas': total_ventas,

        'total_efectivo_esperado': total_efectivo_esperado,

        'total_transacciones': total_transacciones,

    }





# ==============================================================================

# GESTIÓN Y AUDITORÍA DE PRECIOS DURANTE LA VENTA (RF07)

# ==============================================================================

def validar_y_calcular_precio_linea(

    producto,

    cantidad=1,

    precio_solicitado=None,

    convenio_id=None,

    usuario=None,

    motivo=None,

    permite_manual=True,

    peso_gramos=None,

):

    """

    RF07 - Validación y Cálculo de Precios para Línea de Venta / Comanda.

    

    Reglas de Negocio Oficiales:

    - RF07.1: El precio base SIEMPRE se toma de producto.precio_base en BD (nunca se confía en el frontend).

    - RF07.2: El precio especial o convenio aplica única y exclusivamente al detalle de la venta actual;

              NUNCA modifica permanentemente Producto.precio_base en el catálogo.

    - RF07.3: Autorización estricta por rol (ADMINISTRADOR o CAJERO) para precios especiales manuales.

    - RF07.4: Trazabilidad total de auditoría (precio base original, precio aplicado, descuento, motivo, autor).

    - RF07.5: Convenios comerciales e institucionales validados contra PrecioEspecial en BD con control de vigencia.

    

    Blindaje contra contingencias:

    - Rechaza precios <= 0 (precios 0 o negativos).

    - Rechaza valores no numéricos.

    - Rechaza productos inactivos o no encontrados.

    - Rechaza convenios inexistentes, inactivos o expirados por rango de fechas.

    - Rechaza cantidades menores a 1.

    - Rechaza intentos de descuento no autorizados.

    """

    if not producto:

        raise ValidationError("El producto especificado no existe.")



    # 1. Validar estado activo del producto

    if not producto.activo:

        raise ValidationError(f"El producto '{producto.nombre}' se encuentra inactivo y no puede ser comercializado.")



    # 2. Validar cantidad

    try:

        cant_int = int(cantidad)

        if cant_int < 1:

            raise ValidationError("La cantidad a vender debe ser de al menos 1 unidad.")

    except (ValueError, TypeError):

        raise ValidationError("La cantidad debe ser un valor numérico entero válido.")



    # RF07.1: El precio base oficial SIEMPRE proviene de la BD

    precio_base_bd = Decimal(str(producto.precio_base))

    if precio_base_bd < Decimal('0'):

        raise ValidationError(f"El producto '{producto.nombre}' tiene un precio base negativo no válido.")



    es_especial = False

    precio_final = producto.precio_actual

    motivo_final = ""

    convenio_obj = None

    autorizador = None



    # Caso A-Balanza: Pesaje en gramos calculado estrictamente en servidor sobre precio_base / kg
    es_pesado = peso_gramos is not None and str(peso_gramos).strip() != ''
    if es_pesado:
        if isinstance(peso_gramos, bool):
            raise ValidationError("El peso en gramos de la balanza es inválido.")
        try:
            gramos_int = int(peso_gramos)
        except (ValueError, TypeError):
            raise ValidationError("El peso en gramos de la balanza debe ser un entero válido.")
        if not (1 <= gramos_int <= 50000):
            raise ValidationError("El peso en gramos de la balanza debe estar entre 1 g y 50.000 g.")
        precio_calculado = (precio_base_bd * Decimal(str(gramos_int)) / Decimal('1000')).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        if precio_base_bd > Decimal('0') and precio_calculado < Decimal('1'):
            precio_calculado = Decimal('1')
        precio_final = precio_calculado
        es_especial = True
        motivo_final = f"Balanza: {gramos_int}g (base ${int(precio_base_bd):,}/kg)"[:200]
        autorizador = usuario if (usuario and usuario.is_authenticated) else None

    # Caso A: Se solicitó aplicación de Convenio / Precio Especial registrado (RF07.5)

    if convenio_id:

        try:

            conv = PrecioEspecial.objects.select_related('producto').filter(id=convenio_id, producto=producto).first()

            if not conv:

                raise ValidationError(f"El convenio o condición especial #{convenio_id} no existe para el producto '{producto.nombre}'.")

            

            hoy = timezone.localdate()

            if not conv.es_vigente(hoy):

                raise ValidationError(f"El convenio '{conv.nombre_condicion}' no se encuentra vigente para la fecha actual ({hoy.strftime('%d/%m/%Y')}).")



            if conv.precio <= Decimal('0'):

                raise ValidationError(f"El precio configurado en el convenio '{conv.nombre_condicion}' no es válido (debe ser mayor a $0).")



            precio_final = Decimal(str(conv.precio))
            if es_pesado:
                precio_final = max(Decimal('1'), (conv.precio * gramos_int / 1000).quantize(Decimal('1'), rounding=ROUND_HALF_UP))

            es_especial = True

            motivo_final = f"Convenio: {conv.nombre_condicion}"

            convenio_obj = conv

            autorizador = usuario if (usuario and usuario.is_authenticated) else None

        except ValidationError:

            raise

        except Exception:

            logger.exception("Error interno al validar convenio comercial seleccionado")

            raise ValidationError("No se pudo validar el convenio comercial seleccionado.")



    # Caso B: Se solicitó precio manual / condición comercial autorizada (RF07.3)

    elif not es_pesado and precio_solicitado is not None:

        try:

            precio_req_dec = Decimal(str(precio_solicitado))

        except (InvalidOperation, ValueError, TypeError):

            raise ValidationError("El precio solicitado contiene un formato no numérico inválido.")



        # Blindaje: rechazar precio <= 0

        if precio_req_dec <= Decimal('0'):

            raise ValidationError("El precio especial debe ser un valor monetario positivo mayor a $0.")



        # Si el precio solicitado difiere del precio base de catálogo:

        if precio_req_dec != precio_base_bd:

            if not permite_manual:

                raise ValidationError("No está permitida la modificación manual de precios en esta operación.")



            # RF07.3: Validar autorización de usuario

            es_autorizado = False

            if usuario and usuario.is_authenticated:

                if usuario.is_superuser or usuario.is_staff:

                    es_autorizado = True

                else:

                    perfil = getattr(usuario, 'perfil', None)

                    if perfil and perfil.rol in ['ADMINISTRADOR', 'CAJERO']:

                        es_autorizado = True



            if not es_autorizado:

                raise ValidationError("No tienes autorización para modificar precios de venta. Rol requerido: Cajero o Administrador.")



            # Validar motivo justificado

            motivo_limpio = str(motivo or '').strip()

            if not motivo_limpio:

                raise ValidationError("Debe ingresar un motivo o justificación comercial para aplicar un precio especial manual.")



            precio_final = precio_req_dec

            es_especial = True

            motivo_final = motivo_limpio[:200]

            autorizador = usuario
    # Cálculo final de subtotales
    if not es_especial and getattr(producto, 'en_oferta', False) and getattr(producto, 'tipo_oferta', 'NINGUNA') != 'NINGUNA':
        total_promo, ahorro_promo, texto_promo = producto.calcular_total_promocion(cant_int)
        if ahorro_promo > Decimal('0'):
            subtotal = total_promo
            precio_final = (subtotal / Decimal(str(cant_int))).quantize(Decimal('0.01'))
            descuento_unitario = (ahorro_promo / Decimal(str(cant_int))).quantize(Decimal('0.01'))
            es_especial = True
            motivo_final = texto_promo
        else:
            descuento_unitario = max(Decimal('0'), precio_base_bd - precio_final)
            subtotal = Decimal(str(cant_int)) * precio_final
    else:
        descuento_unitario = max(Decimal('0'), precio_base_bd - precio_final)
        subtotal = Decimal(str(cant_int)) * precio_final



    return {

        'producto': producto,

        'cantidad': cant_int,

        'precio_original': precio_base_bd,

        'precio_aplicado': precio_final,

        'descuento_unitario': descuento_unitario,

        'subtotal': subtotal,

        'es_precio_especial': es_especial,

        'motivo': motivo_final,

        'convenio_obj': convenio_obj,

        'autorizado_por': autorizador,

    }





def registrar_precio_especial_auditoria(venta, detalle_venta, calculo_dict):

    """

    RF07.4 - Trazabilidad e Inmutabilidad de Auditoría.

    Registra el evento de precio especial en RegistroPrecioEspecial y en los campos de DetalleVenta.

    """

    if not calculo_dict.get('es_precio_especial'):

        return None



    # 1. Asignar atributos en DetalleVenta

    if detalle_venta:

        detalle_venta.precio_original = calculo_dict['precio_original']

        detalle_venta.es_precio_especial = True

        detalle_venta.motivo_precio_especial = calculo_dict['motivo']

        detalle_venta.autorizado_por = calculo_dict['autorizado_por'] or venta.cajero

        detalle_venta.save()



    # 2. Registrar en tabla de auditoría inmutable

    registro = RegistroPrecioEspecial.objects.create(

        venta=venta,

        detalle_venta=detalle_venta,

        producto=calculo_dict['producto'],

        precio_original=calculo_dict['precio_original'],

        precio_aplicado=calculo_dict['precio_aplicado'],

        descuento_unitario=calculo_dict['descuento_unitario'],

        cantidad=calculo_dict['cantidad'],

        usuario=calculo_dict['autorizado_por'] or venta.cajero,

        motivo=calculo_dict['motivo'],

        convenio_origen=calculo_dict.get('convenio_obj')

    )

    return registro





# ==============================================================================

# MOTOR DE GENERACIÓN Y REIMPRESIÓN DE TICKETS (RF08 - Cocina, Barra, Comprobante)

# ==============================================================================

def _nota_automatica_de_mesa(nota):
    return 'Pedido Caja POS (Ronda #' in nota or (nota.startswith('Ronda #') and 'enviada por mesero' in nota)


def _generar_contenido_ticket_estacion(
    pedido,
    items,
    titulo_estacion,
    encabezado_items,
    etiqueta_total,
    local_default,
    incluir_obs_general=False,
    es_reimpresion=False,
    num_reimpresion=0,
    usuario_reimpresion=None,
):
    """Genera el formato de texto estructurado compartido para tickets de Cocina y Barra."""
    venta = pedido.venta
    local_nom = venta.punto_venta.nombre if venta.punto_venta else local_default
    if venta.modalidad == 'MESA' and venta.mesa:
        mesa_txt = f"Mesa: {venta.mesa.identificador} (Salón)"
    else:
        mesa_txt = "Retiro Rápido / Mostrador"

    pedido_ids = list(venta.pedidos.order_by('id').values_list('id', flat=True))
    rondas_total = len(pedido_ids)
    num_ronda = pedido_ids.index(pedido.id) + 1 if pedido.id and pedido.id in pedido_ids else rondas_total
    hora_str = (
        timezone.localtime(pedido.creado_en).strftime("%d/%m/%Y %H:%M:%S")
        if pedido.creado_en
        else timezone.localtime().strftime("%d/%m/%Y %H:%M:%S")
    )

    lineas = []
    if es_reimpresion:
        u_nom = usuario_reimpresion.get_full_name() or usuario_reimpresion.username if usuario_reimpresion else "Supervisión"
        lineas.append("****************************************")
        lineas.append(f"*** COPIA DE REIMPRESIÓN #{num_reimpresion} ***")
        lineas.append(f"*** {timezone.localtime().strftime('%d/%m/%Y %H:%M:%S')} | Por: {u_nom} ***")
        lineas.append("****************************************")

    lineas.append("========================================")
    lineas.append(titulo_estacion)
    lineas.append(f"Local: {local_nom}")
    lineas.append(f"Comanda #{pedido.id:04d} | Ronda #{num_ronda}")
    lineas.append(f"Ubicación: {mesa_txt}")
    lineas.append(f"Fecha/Hora: {hora_str}")
    lineas.append("========================================")
    lineas.append(encabezado_items)
    lineas.append("----------------------------------------")

    total_unidades = 0
    for d in items:
        p_nom = d.producto.nombre
        total_unidades += d.cantidad
        lineas.append(f" {d.cantidad:>2}x  {p_nom[:32]}")
        if d.observaciones and d.observaciones.strip():
            lineas.append(f"      Nota: {d.observaciones.strip()[:60]}")

    lineas.append("----------------------------------------")
    lineas.append(f"{etiqueta_total}: {total_unidades} unid.")
    if (incluir_obs_general and pedido.observaciones and pedido.observaciones.strip()
            and not _nota_automatica_de_mesa(pedido.observaciones)):
        lineas.append(f"Obs. General: {pedido.observaciones.strip()[:70]}")
    lineas.append("========================================")
    return "\n".join(lineas)


def generar_contenido_ticket_cocina(pedido, items_cocina, es_reimpresion=False, num_reimpresion=0, usuario_reimpresion=None):
    """
    Genera el formato de texto estructurado para el Ticket de Cocina Caliente (RF08.2).
    Incluye código, modalidad (Mesa / Venta Rápida), fecha/hora, ronda, productos de elaboración,
    cantidades y observaciones individuales (RF12).
    """
    return _generar_contenido_ticket_estacion(
        pedido=pedido,
        items=items_cocina,
        titulo_estacion="     PARQUE SAFARI - COMANDA COCINA     ",
        encabezado_items="CANT  PRODUCTO / ELABORACIÓN",
        etiqueta_total="TOTAL PRODUCTOS COCINA",
        local_default="Restaurante Parque Safari",
        incluir_obs_general=True,
        es_reimpresion=es_reimpresion,
        num_reimpresion=num_reimpresion,
        usuario_reimpresion=usuario_reimpresion,
    )


def generar_contenido_ticket_barra(pedido, items_barra, es_reimpresion=False, num_reimpresion=0, usuario_reimpresion=None):
    """
    Genera el formato de texto estructurado para el Ticket de Barra / Cafetería / Snacks (RF08.3).
    Incluye productos terminados, bebidas, cafés, snacks o tickets de juegos.
    """
    return _generar_contenido_ticket_estacion(
        pedido=pedido,
        items=items_barra,
        titulo_estacion="      PARQUE SAFARI - COMANDA BARRA     ",
        encabezado_items="CANT  BEBIDA / CAFETERÍA / SNACK",
        etiqueta_total="TOTAL PRODUCTOS BARRA",
        local_default="Barra Parque Safari",
        incluir_obs_general=False,
        es_reimpresion=es_reimpresion,
        num_reimpresion=num_reimpresion,
        usuario_reimpresion=usuario_reimpresion,
    )





def desglose_venta(venta):
    propina = int(venta.propina or 0)
    porcentaje = int(venta.porcentaje_propina or 0)
    return {
        'consumo': int(venta.get_subtotal_consumo()),
        'propina': propina,
        'porcentaje_propina': porcentaje,
        'etiqueta_propina': (f'{porcentaje}%' if porcentaje else 'Manual') if propina else 'Sin propina',
        'redondeo': int(venta.redondeo_ley_20956 or 0),
    }


def generar_contenido_comprobante_venta(venta, es_reimpresion=False, num_reimpresion=0, usuario_reimpresion=None, contenido_original=''):

    """

    Genera el comprobante de cliente / boleta fiscal de venta (RF08.4).

    Incluye detalle consolidado de venta, precios aplicados, descuentos, redondeo Ley 20.956 y método de pago.

    """

    local_nom = venta.punto_venta.nombre if venta.punto_venta else "Parque Safari General"

    cajero_nom = venta.cajero.get_full_name() or venta.cajero.username if venta.cajero else "Cajero Autorizado"

    caja_nom = venta.caja.nombre if venta.caja else "Caja Operativa"

    mesa_txt = f"Consumo en Mesa {venta.mesa.identificador}" if (venta.modalidad == 'MESA' and venta.mesa) else "Venta Rápida Mostrador"

    hora_str = timezone.localtime(venta.fecha_hora).strftime("%d/%m/%Y %H:%M:%S") if venta.fecha_hora else timezone.localtime().strftime("%d/%m/%Y %H:%M:%S")



    lineas = []

    if es_reimpresion:

        u_nom = usuario_reimpresion.get_full_name() or usuario_reimpresion.username if usuario_reimpresion else "Supervisión"

        lineas.append("****************************************")

        lineas.append(f"*** COPIA DE REIMPRESIÓN #{num_reimpresion} ***")

        lineas.append(f"*** {timezone.localtime().strftime('%d/%m/%Y %H:%M:%S')} | Por: {u_nom} ***")

        lineas.append("****************************************")



    lineas.append("========================================")

    lineas.append("          PARQUE SAFARI CHILE           ")

    lineas.append("      RUT: 76.842.109-5 | Rancagua      ")

    lineas.append(f"Local: {local_nom}")

    lineas.append(f"Boleta / Comprobante: TKT-VEN-{venta.id:05d}")

    lineas.append(f"Fecha: {hora_str}")

    lineas.append(f"Cajero: {cajero_nom}")

    lineas.append(f"Caja: {caja_nom}")

    lineas.append(f"Modalidad: {mesa_txt}")

    lineas.append("========================================")

    if venta.venta_origen_id:
        lineas.append(f"ABONO PARCIAL - Cuenta #{venta.venta_origen_id}")
        # Una copia conserva el saldo de ese abono, aunque haya nuevas rondas.
        saldo = next((linea for linea in (contenido_original or '').splitlines()
                      if linea.startswith('Saldo tras este abono:')), None)
        if not saldo and not es_reimpresion:
            saldo = f"Saldo tras este abono: ${int(venta.venta_origen.total):,}".replace(',', '.')
        if saldo:
            lineas.append(saldo)
        lineas.append(f"  1x  Abono a cuenta      ${int(venta.get_subtotal_consumo()):,}".replace(',', '.'))
    else:
        lineas.append("CANT  DESCRIPCIÓN              TOTAL   ")

    lineas.append("----------------------------------------")



    subtotal_items = Decimal('0')

    descuento_total = Decimal('0')



    detalles = venta.detalles.select_related('producto').all()

    for d in detalles:

        subtotal_items += d.subtotal

        if d.precio_original and d.precio_original > d.precio_aplicado:

            ahorro_linea = (d.precio_original - d.precio_aplicado) * d.cantidad

            descuento_total += ahorro_linea



        precio_txt = f"${int(d.subtotal):,}".replace(",", ".")

        lineas.append(f" {d.cantidad:>2}x  {d.producto.nombre[:22]:<22} {precio_txt:>9}")

        if d.es_precio_especial and d.motivo_precio_especial:
            motivo_visible = re.sub(r'^\[DESC_FUNCIONARIO:[^\]]*\]\s*', '', str(d.motivo_precio_especial)).strip()
            if motivo_visible:
                lineas.append(f"      ({motivo_visible[:32]})")



    lineas.append("----------------------------------------")

    subtotal_consumo = venta.get_subtotal_consumo() if hasattr(venta, 'get_subtotal_consumo') else (subtotal_items or venta.total)
    subtotal_entero = int(round(Decimal(str(subtotal_consumo))))
    _, iva_entero = desglosar_consumo_con_iva(subtotal_consumo)
    neto_entero = subtotal_entero - int(iva_entero)
    abonado = venta.monto_abonado_parcial
    bonificacion = subtotal_items - subtotal_consumo - abonado
    if bonificacion > 0:
        lineas.append(f"Bonificación de boleta: -${int(bonificacion):,}".replace(",", "."))
    if abonado:
        lineas.append(f"Abonos parciales previos: -${int(abonado):,}".replace(",", "."))
        lineas.append("Saldo liquidado en este comprobante:")

    if descuento_total > 0:
        descuento_entero = int(round(Decimal(str(descuento_total))))
        lista_entero = subtotal_entero + descuento_entero
        lista_str = f"${lista_entero:,}".replace(",", ".")
        desc_str = f"-${descuento_entero:,}".replace(",", ".")
        lineas.append(f"Subtotal Lista:             {lista_str:>16}")
        lineas.append(f"Descuentos / Convenios:     {desc_str:>16}")
        lineas.append("----------------------------------------")

    sub_str = f"${subtotal_entero:,}".replace(",", ".")

    lineas.append(f"Subtotal Consumo:           {sub_str:>16}")

    neto_str = f"${neto_entero:,}".replace(",", ".")

    lineas.append(f"Neto Afecto (19% IVA):      {neto_str:>16}")

    iva_str = f"${iva_entero:,}".replace(",", ".")

    lineas.append(f"IVA 19% (Gastronomía):      {iva_str:>16}")



    if getattr(venta, 'propina', 0) and venta.propina > 0:

        pct_txt = desglose_venta(venta)['etiqueta_propina']

        prop_val_str = f"+${int(venta.propina):,}".replace(",", ".")

        lineas.append(f"Propina {pct_txt} (Exenta IVA): {prop_val_str:>12}")
    elif venta.estado == 'PAGADA':
        lineas.append("Propina: $0 (No incluida)")



    if venta.redondeo_ley_20956 and venta.redondeo_ley_20956 != 0:

        signo = "+" if venta.redondeo_ley_20956 > 0 else ""

        red_str = f"{signo}${int(venta.redondeo_ley_20956):,}".replace(",", ".")

        lineas.append(f"Redondeo Ley 20.956:        {red_str:>16}")



    lineas.append("========================================")

    total_str = f"${int(venta.total):,}".replace(",", ".")

    lineas.append(f"TOTAL PAGADO:               {total_str:>16}")

    lineas.append(f"Método de Pago:             {venta.get_metodo_pago_display():>12}")

    lineas.append(f"Estado de Operación:        {venta.get_estado_display():>12}")



    # Cumplimiento Ley N° 20.918: Sugerencias dinámicas (10%, 15%, 20%) si no tiene propina pagada

    if (venta.modalidad == 'MESA' or (venta.mesa is not None)) and (not getattr(venta, 'propina', 0) or venta.propina == 0):

        p10 = int(round(Decimal(str(subtotal_consumo)) * Decimal('0.10')))

        p15 = int(round(Decimal(str(subtotal_consumo)) * Decimal('0.15')))

        p20 = int(round(Decimal(str(subtotal_consumo)) * Decimal('0.20')))

        lineas.append("----------------------------------------")

        lineas.append("   OPCIONES DE PROPINA (LEY N° 20.918)  ")

        lineas.append("   (100% voluntaria • Exenta de IVA)    ")

        lineas.append(f"Propina Sugerida 10% (Ley 20.918): +${p10:,}".replace(",", "."))

        lineas.append(f"Total Sugerido c/Propina: ${int(subtotal_consumo) + p10:,}".replace(",", "."))

        lineas.append(f" [10%] +${p10:,} -> Total: ${int(subtotal_consumo) + p10:,}".replace(",", "."))

        lineas.append(f" [15%] +${p15:,} -> Total: ${int(subtotal_consumo) + p15:,}".replace(",", "."))

        lineas.append(f" [20%] +${p20:,} -> Total: ${int(subtotal_consumo) + p20:,}".replace(",", "."))

    lineas.append("========================================")

    lineas.append("    ¡Gracias por visitar Parque Safari! ")

    lineas.append("========================================")

    return "\n".join(lineas)





# ==============================================================================

# SERVICIO LÓGICO DE IMPRESIÓN Y DESPACHO (RF09 - Cocina, Barra, Comprobante)

# ==============================================================================



def obtener_o_crear_punto_impresion(tipo_destino, punto_venta=None):

    """

    Obtiene o inicializa el Punto de Impresión (Cocina, Barra, Comprobante)

    asignado a un Local/Punto de Venta específico (RF09.1, RF09.2).

    """

    from .models import PuntoImpresion, PuntoVenta



    if not punto_venta:

        punto_venta = PuntoVenta.objects.filter(activo=True).order_by('id').first()



    if not punto_venta:

        return None



    punto_imp = PuntoImpresion.objects.filter(

        punto_venta=punto_venta,

        tipo_destino=tipo_destino,

        activo=True

    ).first()



    if not punto_imp:

        nombre_defecto = {

            'COCINA': f"Impresora Térmica Cocina - {punto_venta.nombre}",

            'BARRA': f"Impresora Térmica Barra - {punto_venta.nombre}",

            'COMPROBANTE': f"Impresora Boleta / Caja - {punto_venta.nombre}",

        }.get(tipo_destino, f"Impresora {tipo_destino} - {punto_venta.nombre}")



        punto_imp, _ = PuntoImpresion.objects.get_or_create(

            punto_venta=punto_venta,

            tipo_destino=tipo_destino,

            defaults={

                'nombre': nombre_defecto,

                'tipo_conexion': 'DIGITAL',

                'estado_operativo': 'ONLINE',

                'ancho_papel_mm': 80,

                'activo': True

            }

        )



    return punto_imp





def ticket_anulado(ticket):
    from django.db.models import Q
    from .models import Ticket

    return Ticket.objects.filter(pk=ticket.pk).filter(
        Q(venta__estado='ANULADA') | Q(pedido__estado='CANCELADO') | Q(pedido__venta__estado='ANULADA')
    ).exists()


def actualizar_mesa_impresion(venta):
    """Conservar importes y detalle original al trasladar la cuenta."""
    from django.db.models import Q
    from .models import Ticket

    venta.abonos_parciales.filter(estado='PAGADA').update(mesa=venta.mesa)
    ids = Ticket.objects.filter(
        Q(venta=venta) | Q(pedido__venta=venta) | Q(venta__venta_origen=venta, venta__estado='PAGADA')
    ).values('pk')
    for ticket in Ticket.objects.select_for_update().filter(pk__in=ids):
        if ticket.tipo_destino == 'COMPROBANTE':
            prefijo = 'Modalidad: '
            ubicacion = f'Consumo en Mesa {venta.mesa.identificador}'
        else:
            prefijo = 'Ubicación: '
            ubicacion = f'Mesa: {venta.mesa.identificador} (Salón)'
        lineas = (ticket.contenido_impresion or '').splitlines()
        for i, linea in enumerate(lineas):
            if linea.startswith(prefijo):
                lineas[i] = prefijo + ubicacion
                # En tickets antiguos la nota automática repite la mesa inicial.
                ticket.contenido_impresion = '\n'.join(
                    texto for texto in lineas
                    if not (texto.startswith('Obs. General: ') and _nota_automatica_de_mesa(texto.removeprefix('Obs. General: ')))
                )
                ticket.save(update_fields=['contenido_impresion'])
                break


def enviar_a_impresora(ticket, usuario=None, forzar_reintento=False, contenido_override=None):

    """

    Servicio lógico de impresión física y digital (RF09.1, RF09.3, RF09.4).

    - Desacoplamiento Total: Si la impresora falla o está offline, la venta y el pedido

      permanecen intactos en la base de datos (RF09.4).

    - Soporta 3 destinos físicos/lógicos: COCINA, BARRA, COMPROBANTE (RF09.2).

    - Registra auditoría inmutable en RegistroImpresion.

    """

    from .models import RegistroImpresion

    from contextlib import closing
    import socket



    if not ticket:

        return {'exito': False, 'error': 'Ticket inválido o nulo'}



    if ticket_anulado(ticket):
        return {'exito': False, 'ticket': ticket, 'anulado': True, 'error': 'Ticket anulado. Impresión bloqueada.'}
    ticket.refresh_from_db()
    pv = ticket.get_punto_venta()

    if pv and not ticket.punto_venta:

        ticket.punto_venta = pv



    punto_imp = ticket.punto_impresion or obtener_o_crear_punto_impresion(ticket.tipo_destino, pv)

    if punto_imp and punto_imp.id:

        punto_imp.refresh_from_db()

    ticket.punto_impresion = punto_imp



    if forzar_reintento:

        ticket.intentos_impresion += 1



    # 1. Comprobación de fallo simulado o estado fuera de línea (RF09.4)

    if punto_imp and (punto_imp.simular_fallo or punto_imp.estado_operativo != 'ONLINE'):

        motivo = f"Impresora '{punto_imp.nombre}' en estado {punto_imp.get_estado_operativo_display()}"

        if punto_imp.simular_fallo:

            motivo += " [Fallo simulado de hardware]"

        ticket.estado_impresion = 'FALLO'

        ticket.error_impresion = motivo

        ticket.save()



        RegistroImpresion.objects.create(

            ticket=ticket,

            punto_impresion=punto_imp,

            exitoso=False,

            modo=punto_imp.tipo_conexion if punto_imp else 'DESCONOCIDO',

            mensaje_error=motivo,

            es_reintento=forzar_reintento,

            usuario=usuario

        )

        return {

            'exito': False,

            'ticket': ticket,

            'punto_impresion': punto_imp,

            'error': motivo

        }



    # 2. Conexión a Impresora de Red (Ethernet / WiFi RAW 9100)

    if punto_imp and punto_imp.tipo_conexion == 'RED':

        if not punto_imp.direccion_ip:

            ticket.estado_impresion = 'FALLO'

            ticket.error_impresion = "Impresora de red sin dirección IP configurada"

            ticket.save()

            RegistroImpresion.objects.create(

                ticket=ticket,

                punto_impresion=punto_imp,

                exitoso=False,

                modo='RED',

                mensaje_error=ticket.error_impresion,

                es_reintento=forzar_reintento,

                usuario=usuario

            )

            return {'exito': False, 'ticket': ticket, 'punto_impresion': punto_imp, 'error': ticket.error_impresion}



        try:

            with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:

                sock.settimeout(1.0)

                sock.connect((punto_imp.direccion_ip, punto_imp.puerto or 9100))

                contenido_enviar = contenido_override if contenido_override is not None else (ticket.contenido_impresion or '')

                payload = b'\x1b@' + contenido_enviar.encode('latin-1', errors='replace') + b'\n\n\n\x1dV1'

                sock.sendall(payload)



            ticket.estado_impresion = 'IMPRESO'

            ticket.error_impresion = None

            ticket.save()



            RegistroImpresion.objects.create(

                ticket=ticket,

                punto_impresion=punto_imp,

                exitoso=True,

                modo='RED',

                es_reintento=forzar_reintento,

                usuario=usuario

            )

            return {'exito': True, 'ticket': ticket, 'punto_impresion': punto_imp, 'modo': 'RED'}

        except Exception as e:

            logger.warning(
                "Error de conexión RAW con impresora '%s' (%s:%s): %s",
                getattr(punto_imp, 'nombre', 'N/D'),
                getattr(punto_imp, 'direccion_ip', 'N/D'),
                getattr(punto_imp, 'puerto', 'N/D'),
                e,
            )

            ticket.estado_impresion = 'FALLO'

            ticket.error_impresion = "Error de conexión con impresora térmica de red. Verifica el equipo y la red local."

            ticket.save()



            RegistroImpresion.objects.create(

                ticket=ticket,

                punto_impresion=punto_imp,

                exitoso=False,

                modo='RED',

                mensaje_error=ticket.error_impresion,

                es_reintento=forzar_reintento,

                usuario=usuario

            )

            return {'exito': False, 'ticket': ticket, 'punto_impresion': punto_imp, 'error': ticket.error_impresion}



    # 3. Modo Digital Provisional (RF09.3 - Previsualización y Spooler de Navegador)

    ticket.estado_impresion = 'IMPRESO'

    ticket.error_impresion = None

    ticket.save()



    RegistroImpresion.objects.create(

        ticket=ticket,

        punto_impresion=punto_imp,

        exitoso=True,

        modo='DIGITAL',

        es_reintento=forzar_reintento,

        usuario=usuario

    )

    return {'exito': True, 'ticket': ticket, 'punto_impresion': punto_imp, 'modo': 'DIGITAL'}





def reintentar_despacho_impresion(ticket, usuario=None):

    """

    Reintenta el despacho de impresión de un ticket previamente fallido o pendiente (RF09.4).

    - Preserva la venta y los detalles contables.

    - Incrementa el contador de intentos y actualiza la auditoría.

    """

    if not ticket:

        raise ValidationError("El ticket para reintento no existe.")

    return enviar_a_impresora(ticket, usuario=usuario, forzar_reintento=True)





def despachar_impresiones_tickets(tickets, usuario_emisor=None):

    """

    Despacha una lista de tickets a sus impresoras respectivas fuera de transacciones atómicas.

    Tolera None o listas vacías retornando siempre una lista de resultados.

    """

    if not tickets:

        return []

    resultados = []

    for ticket in tickets:

        if ticket:

            resultados.append(enviar_a_impresora(ticket, usuario=usuario_emisor))

    return resultados





def emitir_tickets_comanda(pedido, usuario_emisor=None, despachar_tcp=True):

    """

    Clasifica, persiste y despacha tickets de producción (Cocina y Barra) para una comanda (RF08, RF09).

    - Cero Desperdicio de Papel: Solo genera ticket si hay productos asignados a ese destino.

    - Incrementalidad (RF08.5): Solo toma en cuenta los productos del pedido en curso.

    - Desacoplamiento (RF09.1): Persiste primero en BD y despacha al servicio de impresión.

    """

    from .models import Ticket



    detalles = list(pedido.detalles.select_related('producto', 'producto__categoria').all())

    if not detalles:

        raise ValidationError("El pedido no contiene productos para emitir comanda.")



    items_cocina = [d for d in detalles if d.producto.get_destino_operativo() == 'COCINA']

    items_barra = [d for d in detalles if d.producto.get_destino_operativo() == 'BARRA']



    tickets_creados = []

    despachos = []



    pv = None

    if pedido.venta:

        pv = pedido.venta.punto_venta or (pedido.venta.mesa.punto_venta if pedido.venta.mesa else None)



    # 1. Ticket Cocina Caliente (solo si hay ítems de cocina)

    if items_cocina:

        contenido_coc = generar_contenido_ticket_cocina(pedido, items_cocina)

        ticket_coc, _ = Ticket.objects.update_or_create(

            pedido=pedido,

            tipo_destino='COCINA',

            defaults={

                'venta': pedido.venta,

                'punto_venta': pv,

                'codigo': f"COM-COC-{pedido.id:04d}",

                'estado': 'EMITIDO',

                'contenido_impresion': contenido_coc

            }

        )

        tickets_creados.append(ticket_coc)

        if despachar_tcp:

            res_coc = enviar_a_impresora(ticket_coc, usuario=usuario_emisor)

            despachos.append(res_coc)



    # 2. Ticket Barra / Cafetería (solo si hay ítems de barra)

    if items_barra:

        contenido_bar = generar_contenido_ticket_barra(pedido, items_barra)

        ticket_bar, _ = Ticket.objects.update_or_create(

            pedido=pedido,

            tipo_destino='BARRA',

            defaults={

                'venta': pedido.venta,

                'punto_venta': pv,

                'codigo': f"COM-BAR-{pedido.id:04d}",

                'estado': 'EMITIDO',

                'contenido_impresion': contenido_bar

            }

        )

        tickets_creados.append(ticket_bar)

        if despachar_tcp:

            res_bar = enviar_a_impresora(ticket_bar, usuario=usuario_emisor)

            despachos.append(res_bar)



    return {

        'tickets': tickets_creados,

        'despachos': despachos,

        'tiene_cocina': bool(items_cocina),

        'tiene_barra': bool(items_barra),

        'total_tickets': len(tickets_creados)

    }





def emitir_comprobante_venta(venta, usuario_emisor=None, despachar_tcp=True):

    """

    Genera, persiste y despacha el comprobante de cliente / boleta de venta (RF08.4, RF09.1, RF09.2).

    """

    from .models import Ticket



    contenido = generar_contenido_comprobante_venta(venta)

    pedido_asoc = venta.pedidos.order_by('id').first()



    ticket_comp, _ = Ticket.objects.update_or_create(

        venta=venta,

        tipo_destino='COMPROBANTE',

        defaults={

            'pedido': pedido_asoc,

            'punto_venta': venta.punto_venta,

            'codigo': f"TKT-VEN-{venta.id:05d}",

            'estado': 'FINALIZADO',

            'contenido_impresion': contenido

        }

    )

    if despachar_tcp:

        enviar_a_impresora(ticket_comp, usuario=usuario_emisor)

    return ticket_comp





def reimprimir_ticket(ticket, usuario_solicitante=None):

    """

    Reimprime un ticket existente de forma trazable (RF08.6, RF09.4).

    - Marca es_reimpresion=True e incrementa numero_reimpresiones.

    - Registra usuario_solicitante y marca de tiempo.

    - NO genera una venta nueva ni duplica detalles contables.

    - Vuelve a despachar el ticket a su punto de impresión registrado.

    """

    if not ticket:

        raise ValidationError("El ticket a reimprimir no existe.")



    if ticket_anulado(ticket):
        raise ValidationError('Ticket anulado. Reimpresión bloqueada.')
    ticket.refresh_from_db()
    num_reimpresion = ticket.numero_reimpresiones + 1
    ahora_reimpresion = timezone.now()
    contenido_preparado = ticket.contenido_impresion

    # Preparar contenido con banner de reimpresión sin persistir hasta confirmar despacho
    if ticket.tipo_destino == 'COCINA' and ticket.pedido:
        items_cocina = [d for d in ticket.pedido.detalles.select_related('producto').all() if d.producto.get_destino_operativo() == 'COCINA']
        contenido_preparado = generar_contenido_ticket_cocina(
            ticket.pedido, items_cocina, es_reimpresion=True,
            num_reimpresion=num_reimpresion, usuario_reimpresion=usuario_solicitante
        )
    elif ticket.tipo_destino == 'BARRA' and ticket.pedido:
        items_barra = [d for d in ticket.pedido.detalles.select_related('producto').all() if d.producto.get_destino_operativo() == 'BARRA']
        contenido_preparado = generar_contenido_ticket_barra(
            ticket.pedido, items_barra, es_reimpresion=True,
            num_reimpresion=num_reimpresion, usuario_reimpresion=usuario_solicitante
        )
    elif ticket.tipo_destino == 'COMPROBANTE' and ticket.venta:
        contenido_preparado = generar_contenido_comprobante_venta(
            ticket.venta, es_reimpresion=True,
            contenido_original=ticket.contenido_impresion,
            num_reimpresion=num_reimpresion, usuario_reimpresion=usuario_solicitante
        )

    resultado = enviar_a_impresora(
        ticket,
        usuario=usuario_solicitante,
        forzar_reintento=True,
        contenido_override=contenido_preparado,
    )
    if not resultado['exito']:
        if ticket.estado_impresion != 'FALLO':
            raise ValidationError(resultado['error'])
        return ticket

    ticket.numero_reimpresiones = num_reimpresion
    ticket.es_reimpresion = True
    ticket.ultima_reimpresion_por = usuario_solicitante
    ticket.fecha_hora_reimpresion = ahora_reimpresion
    ticket.contenido_impresion = contenido_preparado
    ticket.save(update_fields=[
        'numero_reimpresiones', 'es_reimpresion',
        'ultima_reimpresion_por', 'fecha_hora_reimpresion', 'contenido_impresion',
    ])

    return ticket



# ==============================================================================

# GESTIÓN DE CONSUMO INTERNO DEL PERSONAL / FIADO (RF10)

# ==============================================================================



def registrar_consumo_interno(empleado, punto_venta, items, usuario_registro=None, tipo_consumo='FIADO', observaciones='', caja=None):
    """RF10: valida referencias y precios de BD, sin crear ventas ni recaudar efectivo."""
    from django.contrib.auth.models import User
    from django.db.models import Q
    from .models import AlertaTraslado, Caja, ConsumoInterno, DetalleConsumoInterno, Producto, PuntoVenta

    def id_valido(ref):
        ref = getattr(ref, 'pk', ref)
        if isinstance(ref, bool) or not str(ref).isdigit() or int(ref) <= 0:
            raise ValidationError('Identificador de colaborador, local o producto inválido.')
        return int(ref)

    tipo_consumo = str(tipo_consumo).upper()
    if tipo_consumo not in dict(ConsumoInterno.TIPOS_CONSUMO):
        raise ValidationError('Tipo de consumo interno inválido.')
    if not isinstance(items, (list, tuple)) or not items or len(items) > 200:
        raise ValidationError('Debe incluir entre 1 y 200 productos en el consumo interno.')
    referencias = []
    for item in items:
        if not isinstance(item, dict):
            raise ValidationError('Cada producto debe incluir un identificador y una cantidad.')
        ref = item.get('producto') or item.get('producto_id') or item.get('id')
        referencias.append((id_valido(ref) if ref else None, item.get('nombre')))

    with transaction.atomic():
        # Serializa el límite de crédito del mismo colaborador entre workers.
        empleado_obj = User.objects.select_for_update().filter(pk=id_valido(empleado)).first()
        if not empleado_obj or not empleado_obj.is_active:
            raise ValidationError('El trabajador seleccionado no existe o se encuentra inactivo.')
        perfil = getattr(empleado_obj, 'perfil', None)
        if not perfil or not perfil.activo:
            raise ValidationError('El perfil del colaborador se encuentra desactivado en el sistema.')
        pv_obj = PuntoVenta.objects.filter(pk=id_valido(punto_venta), activo=True).first()
        if not pv_obj:
            raise ValidationError('Punto de venta o local no válido.')
        if caja is not None:
            caja = Caja.objects.select_for_update().filter(pk=id_valido(caja), punto_venta=pv_obj, estado='ABIERTA', jornada__estado='ABIERTA', jornada__fecha=timezone.localdate()).first()
            if not caja or (usuario_registro and caja.cajero_id != usuario_registro.id):
                raise ValidationError('La caja del consumo debe estar abierta y pertenecer al cajero y local actuales.')
        ids = [pid for pid, nombre in referencias if pid]
        nombres = [nombre for pid, nombre in referencias if not pid and isinstance(nombre, str)]
        productos = list(Producto.objects.filter(Q(pk__in=ids) | Q(nombre__in=nombres)).only('id', 'nombre', 'precio_base', 'activo'))
        por_id = {p.id: p for p in productos}
        por_nombre = {p.nombre: p for p in productos}
        disponibles = set(Producto.objects.filter(Q(puntos_venta=pv_obj) | Q(menus__punto_venta=pv_obj, menus__activo=True), pk__in=[p.id for p in productos]).values_list('id', flat=True))
        preparados = []
        for item, (pid, nombre) in zip(items, referencias):
            prod = por_id.get(pid) if pid else por_nombre.get(nombre)
            if not prod or not prod.activo:
                raise ValidationError('Uno de los productos solicitados no existe o está inactivo.')
            if prod.id not in disponibles:
                raise ValidationError(f"El producto '{prod.nombre}' no está disponible en este local.")
            cantidad = item.get('cantidad', 1)
            if isinstance(cantidad, bool) or not str(cantidad).isdigit() or not 1 <= int(cantidad) <= 999:
                raise ValidationError(f"La cantidad para '{prod.nombre}' debe ser un entero entre 1 y 999.")
            cantidad = int(cantidad)
            subtotal = prod.precio_base * cantidad
            preparados.append((prod, cantidad, subtotal))
        total = sum((subtotal for prod, cantidad, subtotal in preparados), Decimal('0'))
        if total <= 0 or total > Decimal('99999999.99'):
            raise ValidationError('El total del consumo está fuera del rango permitido.')
        es_admin = bool(usuario_registro and (usuario_registro.is_superuser or getattr(getattr(usuario_registro, 'perfil', None), 'rol', '') == 'ADMINISTRADOR'))
        if usuario_registro and usuario_registro.pk == empleado_obj.pk and not es_admin:
            raise ValidationError('Control interno anti-fraude: no está permitido auto-otorgarse consumos internos sin Administración.')
        saldo = Decimal('0')
        if tipo_consumo == 'FIADO':
            saldo = ConsumoInterno.objects.filter(empleado=empleado_obj, estado='REGISTRADO', tipo_consumo='FIADO').aggregate(s=Sum('total'))['s'] or Decimal('0')
            if saldo + total > Decimal('100000') and not es_admin:
                raise ValidationError('El consumo supera el límite de crédito de $100.000 CLP. Requiere autorización de Administración.')
        consumo = ConsumoInterno.objects.create(empleado=empleado_obj, punto_venta=pv_obj, caja=caja, registrado_por=usuario_registro, tipo_consumo=tipo_consumo, total=total, observaciones=str(observaciones or '').strip()[:500])
        DetalleConsumoInterno.objects.bulk_create([DetalleConsumoInterno(consumo=consumo, producto=prod, cantidad=cantidad, precio_unitario=prod.precio_base, subtotal=subtotal) for prod, cantidad, subtotal in preparados])
        if tipo_consumo == 'FIADO' and (total >= Decimal('15000') or saldo + total >= Decimal('40000')):
            AlertaTraslado.objects.create(empleado=usuario_registro or empleado_obj, punto_venta_origen=pv_obj, punto_venta_destino=pv_obj, autorizado_por=usuario_registro or empleado_obj, motivo=f"[AUDITORÍA FIADOS / CRÉDITO] Colaborador '{empleado_obj.get_full_name() or empleado_obj.username}': Fiado por ${int(total):,} CLP. Saldo total: ${int(saldo + total):,} CLP."[:255])
    return consumo





def liquidar_consumos_por_planilla(consumos_ids, supervisor=None):

    """

    Marca como DESCONTADO un conjunto de consumos internos (RF10.3).

    """

    from .models import ConsumoInterno



    if not consumos_ids:

        return 0



    actualizados = ConsumoInterno.objects.filter(

        id__in=consumos_ids,

        estado='REGISTRADO',

        tipo_consumo='FIADO',

    ).update(

        estado='DESCONTADO',

        descontado_por=supervisor,

        fecha_hora_descuento=timezone.now()

    )

    return actualizados



def validar_modalidad_operativa(modalidad, mesa=None, punto_venta=None):

    """

    Valida la coherencia de modalidad de atención según requerimiento RF11:

    - MESA exige obligatoriamente una mesa física asignada y perteneciente al mismo local.

    - VENTA_RAPIDA / MOSTRADOR / LLEVAR / RETIRO no debe ocupar mesa (mesa=None).

    """

    if modalidad == 'MESA':

        if not mesa:

            raise ValidationError("La modalidad de consumo en salón requiere obligatoriamente una mesa asignada (RF11.1).")

        if punto_venta and hasattr(punto_venta, 'id') and mesa.punto_venta_id != punto_venta.id:

            raise ValidationError("La mesa seleccionada no pertenece al local gastronómico de la operación.")

    elif modalidad in ['VENTA_RAPIDA', 'MOSTRADOR', 'LLEVAR', 'RETIRO']:

        return 'VENTA_RAPIDA', None

    return modalidad, mesa





def sanitizar_observacion(texto, max_length=100):
    """
    Sanitiza y normaliza comentarios/observaciones de productos para comandas (RF12 / OWASP ASVS):
    - Elimina espacios en blanco superfluos al inicio y final.
    - Neutraliza inyecciones XSS escapando entidades HTML (<, >, &, ", ').
    - Trunca con seguridad a longitud máxima (por defecto 100 caracteres para notas de comida).
    - Retorna None si el texto queda vacío o solo contenía espacios o caracteres nulos.
    """

    if not texto:

        return None

    texto_str = str(texto).replace('\x00', '').strip()

    if not texto_str:

        return None

    import html

    texto_escapado = html.escape(texto_str)

    return texto_escapado[:max_length]



# ==============================================================================

# 9. GESTIÓN Y TRAZABILIDAD DE ENTREGA DE PEDIDOS (RF13)

# ==============================================================================



TRANSICIONES_PERMITIDAS_PEDIDO = {

    'PENDIENTE': ['EN_PREPARACION', 'LISTO', 'CANCELADO'],

    'EN_PREPARACION': ['LISTO', 'CANCELADO'],

    'LISTO': ['ENTREGADO', 'CANCELADO'],

    'ENTREGADO': [],

    'CANCELADO': [],

}



def validar_transicion_estado_pedido(pedido, nuevo_estado, estado_actual_override=None):

    """

    Valida las transiciones de estado permitidas en la máquina de estados de Pedidos (RF13.1).

    Flujo: PENDIENTE -> EN_PREPARACION -> LISTO -> ENTREGADO.

    Terminales: ENTREGADO, CANCELADO.

    """

    estado_actual = estado_actual_override or pedido.estado

    if estado_actual == nuevo_estado:

        if estado_actual == 'ENTREGADO':

            raise ValidationError("El pedido ya fue entregado previamente y no puede entregarse nuevamente (RF13.4).")

        return True



    permitidos = TRANSICIONES_PERMITIDAS_PEDIDO.get(estado_actual, [])

    if nuevo_estado not in permitidos:

        if nuevo_estado == 'ENTREGADO':

            raise ValidationError(

                f"No se puede entregar un pedido que no ha sido marcado como LISTO previamente "

                f"(estado actual: {estado_actual}) (RF13.1)."

            )

        if estado_actual == 'CANCELADO':

            raise ValidationError("Un pedido cancelado no puede cambiar de estado ni ser entregado (RF13).")

        if estado_actual == 'ENTREGADO':

            raise ValidationError("El pedido ya fue entregado previamente y no admite modificaciones posteriores (RF13.4).")

        raise ValidationError(

            f"Transición de estado inválida: no se puede cambiar de {estado_actual} a {nuevo_estado}."

        )

    return True





def registrar_entrega_pedido(pedido_or_id, usuario_entrega=None, ticket=None, observaciones=None):

    """

    Servicio centralizado y blindado para registrar la entrega de un pedido al comensal (RF13).

    Aplica:

    - Transacción atómica y bloqueo por fila (select_for_update) para concurrencia (RF13.4).

    - Validación estricta: sólo pedidos en estado 'LISTO' pueden ser entregados (RF13.1).

    - Prevención de doble entrega: rechazo si ya está ENTREGADO o si existe registro de Entrega (RF13.4).

    - Rechazo de pedidos CANCELADOS.

    - Registro de trazabilidad con timestamp, usuario responsable, ticket y ubicación (RF13.2).

    - Cierre automático de tickets asociados a estado 'FINALIZADO'.

    """

    from .models import Pedido, Entrega, Ticket



    with transaction.atomic():

        if isinstance(pedido_or_id, Pedido):

            pedido_id = pedido_or_id.id

        else:

            pedido_id = int(pedido_or_id)



        pedido = Pedido.objects.select_for_update().filter(id=pedido_id).first()

        if not pedido:

            raise ValidationError(f"El pedido #{pedido_id} no existe.")



        if pedido.estado == 'CANCELADO':

            raise ValidationError(f"El pedido #{pedido.id} está cancelado y no puede ser entregado.")



        if pedido.estado == 'ENTREGADO' or Entrega.objects.filter(pedido=pedido).exists():

            raise ValidationError(f"El pedido #{pedido.id} ya ha sido entregado previamente (RF13.4).")



        if pedido.estado != 'LISTO':

            raise ValidationError(

                f"El pedido #{pedido.id} debe estar en estado 'LISTO' antes de registrar su entrega "

                f"(estado actual: {pedido.get_estado_display()}) (RF13.1)."

            )



        ticket_obj = ticket

        if not ticket_obj:

            ticket_obj = pedido.tickets.first()



        obs_texto = observaciones

        if not obs_texto:

            nombre_u = usuario_entrega.get_full_name() or usuario_entrega.username if usuario_entrega else "Personal de Servicio"

            obs_texto = f"Entregado al comensal por {nombre_u}"

        else:

            obs_texto = sanitizar_observacion(obs_texto, max_length=200)



        entrega = Entrega.objects.create(

            pedido=pedido,

            ticket=ticket_obj,

            usuario_entrega=usuario_entrega,

            observaciones=obs_texto

        )



        pedido.estado = 'ENTREGADO'
        if pedido.estado_cocina != 'CANCELADO':
            pedido.estado_cocina = 'ENTREGADO'
        if pedido.estado_barra != 'CANCELADO':
            pedido.estado_barra = 'ENTREGADO'

        pedido.save(update_fields=['estado', 'estado_cocina', 'estado_barra', 'actualizado_en'])



        # Finalizar tickets de producción

        pedido.tickets.exclude(estado='FINALIZADO').update(estado='FINALIZADO')



        return entrega





def validar_disponibilidad_producto(producto, punto_venta=None):

    """

    RF15: Valida estrictamente que el producto se encuentre activo y habilitado

    para su comercialización en el punto de venta especificado.

    Lanza ValidationError si no cumple las condiciones de disponibilidad.

    """

    if not producto:

        raise ValidationError("El producto especificado no existe.")

    if not producto.activo:

        raise ValidationError(f"El producto '{producto.nombre}' se encuentra desactivado del catálogo.")

    if punto_venta:

        if not producto.esta_disponible_en(punto_venta):

            raise ValidationError(

                f"El producto '{producto.nombre}' no se encuentra disponible para venta en el local '{punto_venta.nombre}' (RF15)."

            )

    return True



# ==============================================================================

# CONTROL DE TIEMPOS DE ATENCIÓN (RF16)

# ==============================================================================



def formatear_fecha_hora_chile(dt, formato="%d/%m/%Y %H:%M:%S"):

    """

    Formatea un datetime en la zona horaria oficial de Chile ('America/Santiago').

    Maneja datetimes naive y aware de forma segura sin excepciones (RF16).

    """

    if dt is None:

        return None

    try:

        import zoneinfo

        chile_tz = zoneinfo.ZoneInfo("America/Santiago")

    except Exception:

        chile_tz = timezone.get_current_timezone()



    if timezone.is_naive(dt):

        dt_aware = timezone.make_aware(dt, timezone.get_current_timezone())

    else:

        dt_aware = dt



    dt_chile = dt_aware.astimezone(chile_tz)

    return dt_chile.strftime(formato)





def calcular_metricas_tiempos_pedido(pedido, en_curso=False):

    """

    RF16: Calcula y estructura las métricas completas de tiempos de atención de un pedido:

    - marcas temporales (creado, inicio preparación, listo, entregado)

    - marcas temporales localizadas para Chile (America/Santiago)

    - duraciones calculadas (tiempo en cola, tiempo preparación, tiempo despacho, espera total)

    - validación de orden cronológico

    - control de incompletos no inventados

    """

    from ventas.models import Pedido

    if isinstance(pedido, (int, str)):

        pedido = Pedido.objects.select_related('venta', 'venta__punto_venta', 'venta__mesa').prefetch_related('entregas').get(id=int(pedido))



    metricas = pedido.get_metricas_tiempos(en_curso=en_curso)



    # Agregar representación en horario local de Chile

    metricas['creado_en_chile'] = formatear_fecha_hora_chile(metricas['creado_en'])

    metricas['fecha_inicio_preparacion_chile'] = formatear_fecha_hora_chile(metricas['fecha_inicio_preparacion'])

    metricas['fecha_listo_chile'] = formatear_fecha_hora_chile(metricas['fecha_listo'])

    metricas['fecha_entregado_chile'] = formatear_fecha_hora_chile(metricas['fecha_entregado'])



    # Metadata de comanda y mesa

    if pedido.venta:

        metricas['venta_id'] = pedido.venta.id

        metricas['mesa_identificador'] = pedido.venta.mesa.identificador if pedido.venta.mesa else None

        metricas['punto_venta_nombre'] = pedido.venta.punto_venta.nombre if pedido.venta.punto_venta else None

    else:

        metricas['venta_id'] = None

        metricas['mesa_identificador'] = None

        metricas['punto_venta_nombre'] = None



    return metricas





def calcular_tiempos_promedio_local(punto_venta=None, fecha=None, pedidos_qs=None):

    """

    RF16: Calcula promedios reales de tiempos de atención por local gastronómico o general.

    Garantiza:

    - Tiempos de pedidos incompletos o cancelados NO se inventan ni sesgan el promedio de entregados.

    - Soporte multi-ronda independiente.

    - Cálculo robusto de tiempos de cola, preparación, despacho y espera total.

    """

    from django.db import models

    from ventas.models import Pedido



    if pedidos_qs is not None:
        qs = pedidos_qs.exclude(venta__estado='ANULADA') if hasattr(pedidos_qs, 'exclude') else pedidos_qs
        if hasattr(qs, '_prefetch_related_lookups') and hasattr(qs, 'prefetch_related'):
            lookups = getattr(qs, '_prefetch_related_lookups', ()) or ()
            tiene_entregas = any(
                (lk == 'entregas') or (getattr(lk, 'prefetch_to', None) == 'entregas')
                for lk in lookups
            )
            if not tiene_entregas:
                qs = qs.prefetch_related('entregas')
    else:
        qs = Pedido.objects.exclude(venta__estado='ANULADA').prefetch_related('entregas')
        if punto_venta:
            qs = qs.filter(models.Q(venta__punto_venta=punto_venta) | models.Q(venta__mesa__punto_venta=punto_venta))
        if fecha:
            inicio_dt, fin_dt = _rango_dt_local(fecha, fecha)
            qs = qs.filter(creado_en__gte=inicio_dt, creado_en__lt=fin_dt)



    total_pedidos = 0

    total_pendientes = 0

    total_en_preparacion = 0

    total_listos = 0

    total_cancelados = 0



    colas = []

    preparaciones = []

    despachos = []

    esperas = []



    for p in qs:

        total_pedidos += 1

        if p.estado == 'CANCELADO':

            total_cancelados += 1

            continue

        elif p.estado == 'PENDIENTE':

            total_pendientes += 1

        elif p.estado == 'EN_PREPARACION':

            total_en_preparacion += 1

        elif p.estado == 'LISTO':

            total_listos += 1



        # Solo pedidos efectivamente entregados se consideran en promedios de atención finalizada

        if p.estado == 'ENTREGADO' or p.fecha_entregado is not None:

            c = p.get_tiempo_cola_minutos(en_curso=False)

            if c is not None:

                colas.append(c)



            pr = p.get_tiempo_preparacion_minutos(en_curso=False)

            if pr is not None:

                preparaciones.append(pr)



            d = p.get_tiempo_despacho_minutos(en_curso=False)

            if d is not None:

                despachos.append(d)



            e = p.get_tiempo_espera_total_minutos(en_curso=False)

            if e is not None:

                esperas.append(e)



    total_entregados = len(esperas)



    return {

        'total_pedidos': total_pedidos,

        'total_entregados': total_entregados,

        'total_pendientes': total_pendientes,

        'total_en_preparacion': total_en_preparacion,

        'total_listos': total_listos,

        'total_cancelados': total_cancelados,

        'promedio_tiempo_cola_minutos': round(sum(colas) / len(colas), 1) if colas else 0.0,

        'promedio_tiempo_preparacion_minutos': round(sum(preparaciones) / len(preparaciones), 1) if preparaciones else 0.0,

        'promedio_tiempo_despacho_minutos': round(sum(despachos) / len(despachos), 1) if despachos else 0.0,

        'promedio_tiempo_espera_total_minutos': round(sum(esperas) / len(esperas), 1) if esperas else 0.0,

        'min_tiempo_espera_total_minutos': min(esperas) if esperas else 0.0,

        'max_tiempo_espera_total_minutos': max(esperas) if esperas else 0.0,

    }



# ==============================================================================

# GESTIÓN DE OCUPACIÓN DE MESAS (RF17)

# ==============================================================================



def validar_ocupacion_mesa(mesa, permitir_si_misma_venta=None, confirmar_reserva=False):

    """

    RF17: Valida que la mesa se encuentre apta para ser ocupada o recibir comanda.

    Lanza ValidationError si:

    - La mesa está INACTIVA o en mantenimiento.

    - La mesa está RESERVADA sin confirmación explícita de reserva.

    - La mesa ya se encuentra ocupada por otra atención activa (doble ocupación).

    - La mesa tiene una cuenta abierta distinta a permitir_si_misma_venta.

    """

    from django.core.exceptions import ValidationError

    if not mesa:

        raise ValidationError("La mesa especificada no existe.")



    if mesa.estado == 'INACTIVA':

        raise ValidationError(f"La mesa '{mesa.identificador}' está inactiva o en mantenimiento y no puede ser ocupada (RF17).")



    if mesa.estado == 'RESERVADA' and not confirmar_reserva:

        raise ValidationError(f"La mesa '{mesa.identificador}' figura como RESERVADA. Confirma si deseas sentar a los comensales de la reserva.")



    venta_activa = mesa.get_venta_activa()

    if venta_activa:

        if permitir_si_misma_venta and venta_activa.pk == getattr(permitir_si_misma_venta, 'pk', permitir_si_misma_venta):

            return True

        raise ValidationError(

            f"La mesa '{mesa.identificador}' ya tiene una cuenta abierta activa (#{venta_activa.id}) y no puede ser ocupada nuevamente (RF17)."

        )



    if mesa.estado == 'OCUPADA' and not venta_activa:

        raise ValidationError(f"La mesa '{mesa.identificador}' ya se encuentra marcada como ocupada (RF17).")



    return True





def _parsear_decimal_finito(raw_val):
    """Parsea un Decimal finito y retorna None si el valor es vacío, NaN o Infinity."""
    if raw_val is None or str(raw_val).strip() == '':
        return None
    try:
        dec = Decimal(str(raw_val).strip())
        return dec if dec.is_finite() else None
    except Exception:
        return None


def _parsear_monto_propina_seguro(monto_propina_raw, base_consumo):
    """Parsea monto manual de propina rechazando NaN, Infinity o valores negativos."""
    try:
        dec = Decimal(str(monto_propina_raw).strip())
        if not dec.is_finite() or dec < Decimal('0'):
            return Decimal('0'), 0
        tope = max(Decimal('1000000'), Decimal(str(base_consumo or 0)) * Decimal('10'))
        dec = min(dec, tope)
        # El monto manual no representa un porcentaje seleccionado.
        return dec, 0
    except Exception:
        return Decimal('0'), 0


def _validar_jornada_y_caja_abierta_local(punto_venta, caja_asignada=None, exigir_caja_asignada=False, lock=False):
    """
    Valida de forma uniforme si el local posee una Jornada operativa ABIERTA hoy y una Caja ABIERTA.
    Nunca autocrea jornadas; devuelve `(jornada, caja, error_msg)` para bloquear atención sin apertura.
    """
    hoy = timezone.localdate()
    jornada_qs = Jornada.objects.select_for_update() if lock else Jornada.objects
    jornada = jornada_qs.filter(estado='ABIERTA', fecha=hoy).first()
    if not jornada:
        return (
            None,
            None,
            "No hay una jornada operativa abierta hoy. Solicita al cajero o administrador abrir jornada y caja antes de atender.",
        )

    if exigir_caja_asignada:
        if lock and caja_asignada is not None:
            caja_asignada = Caja.objects.select_for_update().filter(pk=caja_asignada.pk).first()
        if (
            caja_asignada is not None
            and caja_asignada.jornada_id == jornada.id
            and caja_asignada.estado == 'ABIERTA'
            and (not punto_venta or caja_asignada.punto_venta_id == punto_venta.id)
        ):
            return jornada, caja_asignada, None
        return (
            jornada,
            None,
            "Debes abrir tu caja operativa antes de atender clientes, asignar mesas o emitir tickets.",
        )

    if lock:
        cajas_abiertas = list(
            Caja.objects.select_for_update()
            .filter(punto_venta=punto_venta, jornada=jornada, estado='ABIERTA')
            .order_by('id')
        )
        caja = max(cajas_abiertas, key=lambda c: (c.fecha_hora_apertura or timezone.now(), c.id)) if cajas_abiertas else None
    else:
        caja = Caja.objects.filter(punto_venta=punto_venta, jornada=jornada, estado='ABIERTA').first()
    if not caja:
        caja_cerrada = Caja.objects.filter(punto_venta=punto_venta, jornada=jornada, estado='CERRADA').exists()
        if caja_cerrada:
            return (
                jornada,
                None,
                "La caja del local está cerrada. Solicita al cajero abrir caja antes de atender mesas o emitir comandas.",
            )
        return (
            jornada,
            None,
            "No hay ninguna caja abierta en este local. Solicita al cajero abrir caja antes de atender mesas o emitir comandas.",
        )
    return jornada, caja, None


def _parsear_comensales_seguro(raw_val):
    """Parsea cantidad de comensales en rango 1..99 o retorna None si viene vacío/inválido."""
    if raw_val is None or str(raw_val).strip() == '':
        return None
    try:
        num = int(str(raw_val).strip())
        return max(1, min(99, num)) if num > 0 else None
    except (TypeError, ValueError):
        return None


def _validar_confirmacion_mesa_ajena(mesa, usuario, datos, desde_caja=False):
    """Exige confirmación explícita si otro mesero interviene en una mesa con responsable asignado."""
    if desde_caja or not mesa or not mesa.mesero_asignado_id or not usuario:
        return
    if mesa.mesero_asignado_id == usuario.id:
        return
    perfil = getattr(usuario, 'perfil', None)
    if getattr(usuario, 'is_superuser', False) or getattr(usuario, 'is_staff', False):
        return
    if getattr(perfil, 'rol', '') in ('ADMINISTRADOR', 'CAJERO'):
        return
    confirmado = (
        datos.get('confirmar_otro_mesero') in ('1', 'true', 'True', 'on')
        or datos.get('modo_atencion') in ('colaborar', 'relevo')
    )
    if not confirmado:
        nom = mesa.mesero_asignado.get_full_name() or mesa.mesero_asignado.username
        raise ValidationError(
            f"La mesa '{mesa.identificador}' está siendo atendida por {nom}. Confirma si deseas colaborar o tomar el relevo."
        )


@transaction.atomic
def operar_mesa(accion, mesa_id, local, usuario, datos, caja_asignada=None, desde_caja=False):
    mesa_id_str = '' if mesa_id is None else str(mesa_id).strip()
    if isinstance(mesa_id, bool) or not (mesa_id_str.isascii() and mesa_id_str.isdigit()):
        raise ValidationError("Debes especificar una mesa válida para operar.")
    mesa_pk = int(mesa_id_str)
    if mesa_pk <= 0 or mesa_pk > 9_223_372_036_854_775_807:
        raise ValidationError("Debes especificar una mesa válida para operar.")
    if not Mesa.objects.filter(pk=mesa_pk, punto_venta=local).exists():
        raise ValidationError("La mesa solicitada no existe o no pertenece a este local.")
    if accion == 'liberar_mesa':
        mesa = Mesa.objects.select_for_update().filter(pk=mesa_pk, punto_venta=local).first()
        if not mesa:
            raise ValidationError("La mesa solicitada no existe o no pertenece a este local.")
        _validar_confirmacion_mesa_ajena(mesa, usuario, datos, desde_caja=desde_caja)
        exito, mensaje = liberar_mesa_operativa(mesa, usuario=usuario)
        if not exito:
            raise ValidationError(mensaje)
        return {'mensaje': mensaje, 'error': None}, None

    # Orden canónico de locks para evitar deadlocks: Jornada -> Caja -> Mesa -> Venta.
    jornada, caja, error = _validar_jornada_y_caja_abierta_local(local, caja_asignada, desde_caja, lock=True)
    if error:
        raise ValidationError(error)
    mesa = Mesa.objects.select_for_update().filter(pk=mesa_pk, punto_venta=local).first()
    if not mesa:
        raise ValidationError("La mesa solicitada no existe o no pertenece a este local.")
    if accion == 'ocupar_mesa':
        confirmar_reserva = datos.get('confirmar_reserva') in ('1', 'true', 'True', 'on')
        validar_ocupacion_mesa(mesa, confirmar_reserva=confirmar_reserva)
        comensales = _parsear_comensales_seguro(datos.get('comensales'))
        if (
            comensales
            and mesa.capacidad
            and comensales > mesa.capacidad
            and datos.get('confirmar_capacidad') not in ('1', 'true', 'True', 'on')
        ):
            raise ValidationError(
                f"La {mesa.identificador} tiene capacidad para {mesa.capacidad} personas (seleccionaste {comensales}). Confirma si deseas ocuparla igual."
            )
        mesa.ocupar(usuario=(usuario if not desde_caja else None), comensales=comensales)
        return {
            'mesa_id': mesa.pk,
            'estado': mesa.estado,
            'mesero_asignado_id': mesa.mesero_asignado_id,
            'comensales_actuales': mesa.comensales_actuales,
            'mensaje': f"Mesa {mesa.identificador} asignada y ocupada.",
        }, None

    _validar_confirmacion_mesa_ajena(mesa, usuario, datos, desde_caja=desde_caja)
    venta = Venta.objects.select_for_update().filter(
        mesa=mesa, punto_venta=local, estado='ABIERTA', fecha_hora__date=jornada.fecha
    ).first()
    if not venta:
        raise ValidationError(f"La {mesa.identificador} no tiene consumos pendientes por cobrar hoy.")
    if not desde_caja and caja.pk != venta.caja_id:
        caja = Caja.objects.filter(
            pk=venta.caja_id, punto_venta=local, jornada=jornada, estado='ABIERTA'
        ).first() or caja
    metodo = (datos.get('metodo_pago') or datos.get('pos_metodo_pago') or 'EFECTIVO').upper()
    if metodo not in dict(Venta.METODOS_PAGO):
        if not desde_caja:
            raise ValidationError(f"Método de pago '{metodo}' no permitido.")
        metodo = 'EFECTIVO'
    return _liquidar_cuenta_mesa(venta, mesa, caja, usuario, datos, metodo)


def linea_moneda_fisica(precio, cantidad, motivo):
    # Usar la promoción aplicada a la ronda, incluso si después cambió el catálogo.
    return precio in (1, 5) or (cantidad >= 2 and motivo in (
        'Promo 2da unidad a $1 aplicada', 'Promo 2da unidad a $5 aplicada',
    ))


def cuenta_moneda_fisica(venta):
    import re
    from .models import OfertaTemporada

    detalles = list(venta.detalles.select_related('producto').all())
    if any(linea_moneda_fisica(d.precio_aplicado, d.cantidad, d.motivo_precio_especial) for d in detalles):
        return True

    if any(
        reg.precio_aplicado in (1, 5)
        or reg.motivo in ('Promo 2da unidad a $1 aplicada', 'Promo 2da unidad a $5 aplicada')
        for reg in venta.registros_precios_especiales.all()
    ):
        return True

    camp_ids = []
    for nota in venta.pedidos.values_list('observaciones', flat=True):
        for cid in re.findall(r'\[Campaña POS #(\d+)\]', nota or ''):
            camp_ids.append(int(cid))
    if camp_ids and OfertaTemporada.objects.filter(
        pk__in=camp_ids,
        tipo_campana='SEGUNDA_UNIDAD',
        precio_segunda_unidad__in=(Decimal('1'), Decimal('5')),
    ).exists():
        return True

    if detalles:
        suma_detalles = sum((Decimal(str(d.subtotal or 0)) for d in detalles), Decimal('0'))
        total_antes_abonos = Decimal(str(venta.total or 0)) + Decimal(str(venta.monto_abonado_parcial or 0))
        if total_antes_abonos < suma_detalles:
            for camp in OfertaTemporada.objects.filter(
                activa=True,
                tipo_campana='SEGUNDA_UNIDAD',
                precio_segunda_unidad__in=(Decimal('1'), Decimal('5')),
            ):
                if camp.es_vigente() and camp.calcular_descuento(suma_detalles, items=detalles) > Decimal('0'):
                    return True

    return False


def _liquidar_cuenta_mesa(venta, mesa, caja, usuario, datos, metodo):

    monto = _parsear_decimal_finito(datos.get('monto_pago'))
    parcial = monto is not None and 0 < monto < venta.total
    consumo = monto if parcial else venta.total
    pct_raw = datos.get('porcentaje_propina')
    monto_propina_raw = datos.get('monto_propina')
    pct_str = '' if pct_raw is None else str(pct_raw).strip()
    monto_propina_str = '' if monto_propina_raw is None else str(monto_propina_raw).strip()
    if pct_str and pct_str.lower() != 'manual':
        try:
            porcentaje = max(0, min(100, int(pct_str)))
        except ValueError:
            porcentaje = 0
        propina = Decimal(round(consumo * porcentaje / 100))
    elif monto_propina_str:
        propina, porcentaje = _parsear_monto_propina_seguro(monto_propina_str, consumo)
    else:
        porcentaje = 10 if datos.get('incluir_propina') in ('1', 'true', 'on') else 0
        propina = Decimal(round(consumo * porcentaje / 100))
    promo_moneda = cuenta_moneda_fisica(venta)
    total, ajuste = calcular_redondeo_ley_20956(consumo + propina, metodo, tiene_promo_moneda_fisica=promo_moneda)
    cobro = Venta(venta_origen=venta, punto_venta=mesa.punto_venta, modalidad='MESA', mesa=mesa) if parcial else venta
    cobro.caja = caja
    cobro.cajero_id = caja.cajero_id
    cobro.propina = propina
    cobro.porcentaje_propina = porcentaje
    cobro.total_sin_redondeo = consumo + propina
    cobro.redondeo_ley_20956 = ajuste
    cobro.total = total
    cobro.metodo_pago = metodo
    cobro.estado = 'PAGADA'
    cobro.save()
    if parcial:
        venta.total -= consumo
        venta.total_sin_redondeo = venta.total
        venta.monto_abonado_parcial += consumo
        venta.save(update_fields=['total', 'total_sin_redondeo', 'monto_abonado_parcial'])
        mesa.estado = 'OCUPADA'
        mesa.save(update_fields=['estado'])
        respuesta = {'es_parcial': True, 'saldo_restante': float(venta.total), 'propina': float(propina),
                     'mensaje': f"Abono parcial de ${int(total):,} CLP registrado para {mesa.identificador}. Saldo pendiente: ${int(venta.total):,} CLP."}
    else:
        mesa.liberar()
        respuesta = {'total': float(total), 'mensaje': f"¡Mesa {mesa.identificador} cobrada exitosamente (${int(total):,} CLP - {metodo}) y liberada!"}
    respuesta['venta_id'] = cobro.pk
    return respuesta, emitir_comprobante_venta(cobro, usuario_emisor=usuario, despachar_tcp=False)


def liberar_mesa_operativa(mesa, usuario=None, forzar=False):

    """

    RF17: Servicio centralizado para liberar una mesa operativa.

    Garantiza:

    - Rechazo si mantiene una cuenta abierta con consumos pendientes (blindaje contra liberar con cuenta abierta).

    - Reseteo atómico de estado a 'HABILITADA' y fecha_ocupacion a None.

    - Retorna tupla: (exito, mensaje).

    """

    if not mesa:

        return False, "Mesa inválida o inexistente."



    from django.db import transaction

    with transaction.atomic():

        from ventas.models import Mesa

        mesa_lock = Mesa.objects.select_for_update().get(pk=mesa.pk)



        if not forzar:

            va = mesa_lock.get_venta_activa()

            if va is not None:

                return False, f"No se puede liberar la mesa '{mesa_lock.identificador}' porque mantiene la cuenta abierta #{va.id} con consumos pendientes de cobro (RF17)."



        mesa_lock.estado = 'HABILITADA'

        mesa_lock.fecha_ocupacion = None

        mesa_lock.mesero_asignado = None

        mesa_lock.comensales_actuales = 0

        mesa_lock.save(update_fields=['estado', 'fecha_ocupacion', 'mesero_asignado', 'comensales_actuales'])



        return True, f"Mesa '{mesa_lock.identificador}' liberada exitosamente para nuevos comensales."





def calcular_metricas_ocupacion_local(punto_venta=None):

    """

    RF17: Retorna estadísticas de ocupación y rotación de mesas en un local o parque general.

    """

    from ventas.models import Mesa, Venta

    qs = Mesa.objects.all()

    if punto_venta:

        qs = qs.filter(punto_venta=punto_venta)



    mesas = list(qs)

    total_mesas = len(mesas)

    mesas_libres = 0

    mesas_ocupadas = 0

    mesas_inactivas = 0

    mesas_reservadas = 0

    duraciones_min = []



    ventas_abiertas = {}

    if mesas:

        for v in (

            Venta.objects.filter(estado='ABIERTA', mesa_id__in=[m.id for m in mesas])

            .order_by('-fecha_hora')

            .values('mesa_id', 'fecha_hora')

        ):

            ventas_abiertas.setdefault(v['mesa_id'], v['fecha_hora'])



    ahora = timezone.now()

    tz_actual = timezone.get_current_timezone()



    for m in mesas:

        if m.estado == 'INACTIVA':

            mesas_inactivas += 1

        elif m.estado == 'RESERVADA':

            mesas_reservadas += 1

        elif m.estado == 'OCUPADA' or m.id in ventas_abiertas:

            mesas_ocupadas += 1

            inicio = m.fecha_ocupacion or ventas_abiertas.get(m.id)

            if inicio:

                ahora_cmp = ahora

                if timezone.is_naive(ahora_cmp) and timezone.is_aware(inicio):

                    ahora_cmp = timezone.make_aware(ahora_cmp, tz_actual)

                elif timezone.is_aware(ahora_cmp) and timezone.is_naive(inicio):

                    inicio = timezone.make_aware(inicio, tz_actual)

                delta = ahora_cmp - inicio

                duraciones_min.append(max(0.0, round(delta.total_seconds() / 60.0, 1)))

        else:

            mesas_libres += 1



    tasa_ocupacion = round((mesas_ocupadas / total_mesas * 100), 1) if total_mesas > 0 else 0.0

    prom_duracion = round(sum(duraciones_min) / len(duraciones_min), 1) if duraciones_min else 0.0



    return {

        'total_mesas': total_mesas,

        'mesas_libres': mesas_libres,

        'mesas_ocupadas': mesas_ocupadas,

        'mesas_inactivas': mesas_inactivas,

        'mesas_reservadas': mesas_reservadas,

        'tasa_ocupacion_porcentaje': tasa_ocupacion,

        'promedio_duracion_ocupacion_minutos': prom_duracion,

    }



# ==============================================================================

# REPORTES Y ESTADÍSTICAS OFICIALES PARQUE SAFARI (RF18)

# ==============================================================================



def _rango_dt_local(fecha_inicio, fecha_fin):
    """Retorna límites [inicio_dt, fin_dt) en zona horaria local para filtros DateTimeField."""
    import datetime
    tz_local = timezone.get_current_timezone()
    inicio_dt = timezone.make_aware(datetime.datetime.combine(fecha_inicio, datetime.time.min), tz_local)
    fin_dt = timezone.make_aware(
        datetime.datetime.combine(fecha_fin + datetime.timedelta(days=1), datetime.time.min),
        tz_local,
    )
    return inicio_dt, fin_dt


def _inicio_ultimos_15_meses(hoy=None):
    """Retorna el inicio del mes calendario ubicado 14 meses atrás (15 meses inclusive)."""
    import datetime
    hoy = hoy or timezone.localdate()
    mes_idx = (hoy.year * 12 + (hoy.month - 1)) - 14
    anio, mes0 = divmod(mes_idx, 12)
    return timezone.make_aware(
        datetime.datetime(anio, mes0 + 1, 1, 0, 0, 0),
        timezone.get_current_timezone(),
    )


def _totales_efectivo_por_caja(cajas):
    """Agrupa totales de ventas pagadas en efectivo por caja en una sola consulta SQL."""
    if not cajas:
        return {}
    return {
        row['caja_id']: row['total'] or Decimal('0')
        for row in Venta.objects.filter(
            caja__in=cajas,
            estado='PAGADA',
            metodo_pago='EFECTIVO',
        ).values('caja_id').annotate(total=Sum('total'))
    }


def desglosar_consumo_con_iva(consumo):
    """Neto con centavos para el modelo e IVA al peso para la boleta CLP."""
    iva = consumo * Decimal('19') / Decimal('119')
    return round(consumo - iva, 2), round(iva)


def distribuir_consumo_por_linea(venta):
    """Distribye el cobro sobre las líneas auditadas, sin perder pesos por redondeo."""
    origen = venta.venta_origen if venta.venta_origen_id else venta
    detalles = sorted(origen.detalles.all(), key=lambda d: d.pk)
    bruto = sum(d.subtotal for d in detalles)
    consumo = venta.get_subtotal_consumo()
    acumulado = asignado = 0
    for d in detalles:
        acumulado += d.subtotal
        hasta = round(consumo * acumulado / bruto) if bruto else 0
        yield d, hasta - asignado
        asignado = hasta


def calcular_desglose_tributario_ventas(ventas_qs):
    """
    Separa el total cobrado en consumo afecto bruto, neto sin IVA (19%), IVA débito fiscal,
    propinas exentas (Ley 20.918) y ajuste de redondeo (Ley 20.956).
    """
    from django.db.models import Q

    con_propina = Q(propina__gt=0)
    tramos = {
        '10%': con_propina & Q(porcentaje_propina=10),
        '15%': con_propina & Q(porcentaje_propina=15),
        '20%': con_propina & Q(porcentaje_propina=20),
        'Personalizada': con_propina & ~Q(porcentaje_propina__in=(10, 15, 20)),
        'Sin propina': Q(propina=0),
    }
    campos = {}
    for i, filtro in enumerate(tramos.values()):
        campos[f'cantidad_{i}'] = Count('pk', filter=filtro)
        campos[f'monto_{i}'] = Sum('propina', filter=filtro)
    agg = ventas_qs.aggregate(
        **campos,
        total_ventas=Sum('total'),
        total_propinas=Sum('propina'),
        total_red=Sum('redondeo_ley_20956'),
        total_sin_red=Sum('total_sin_redondeo'),
    )
    tot_recaudado = agg['total_ventas'] or Decimal('0')
    tot_propinas = agg['total_propinas'] or Decimal('0')
    tot_redondeo = agg['total_red'] or Decimal('0')
    tot_sin_red = agg['total_sin_red'] or Decimal('0')
    consumo_bruto = max(Decimal('0'), tot_recaudado - tot_propinas - tot_redondeo)
    _, iva_debito = desglosar_consumo_con_iva(consumo_bruto)
    neto_sin_iva = consumo_bruto - iva_debito
    return {
        'total_recaudado': tot_recaudado,
        'total_consumo_bruto': consumo_bruto,
        'total_consumo': int(consumo_bruto),
        'desglose_propinas': [
            {'etiqueta': etiqueta, 'cantidad': agg[f'cantidad_{i}'], 'monto': int(agg[f'monto_{i}'] or 0)}
            for i, etiqueta in enumerate(tramos)
        ],
        'total_neto_sin_iva': neto_sin_iva,
        'total_iva_19': iva_debito,
        'total_propinas': tot_propinas,
        'total_redondeo': tot_redondeo,
        'total_sin_redondeo': tot_sin_red,
    }


def estimar_ganancia_neta_serie(total, propinas=0, redondeo=0, factor_margen=0.46):
    """Estima ganancia sobre consumo neto sin IVA, excluyendo propinas y redondeo legal."""
    consumo_bruto = max(Decimal('0'), Decimal(str(total or 0)) - Decimal(str(propinas or 0)) - Decimal(str(redondeo or 0)))
    _, iva = desglosar_consumo_con_iva(consumo_bruto)
    return round((consumo_bruto - iva) * Decimal(str(factor_margen)))


def generar_reporte_estadistico_integral(

    fecha_inicio=None,

    fecha_fin=None,

    punto_venta=None,

    usuario=None,

    modalidad=None

):

    """

    RF18: Motor centralizado de reportes analíticos y estadísticas 100% gobernado por la base de datos real:

    - RF18.1: Cero mocks / eliminación total de datos inventados.

    - RF18.2: Filtros dinámicos por rango de fechas (inicio/fin), Punto de Venta y Colaborador.

    - RF18.3: Ventas realizadas (totales recaudados, redondeo Ley 20.956, desglose por medio de pago, modalidad y precios especiales).

    - RF18.4: Ranking de productos más vendidos (volumen de unidades y recaudación, considerando históricos y productos desactivados).

    - RF18.5: Tiempos de atención, despacho y preparación culinaria (solo sobre órdenes válidas entregadas).

    - RF18.6: Métricas de ocupación y rotación de mesas (integrado con RF17).

    - Blindaje contra rangos invertidos, días sin ventas y división por cero.

    """

    import datetime

    from django.contrib.auth.models import User

    from django.db import models

    from django.db.models import Count, Sum, Count, Q

    from django.db.models.functions import TruncMonth, TruncDate, TruncHour

    from ventas.models import Venta, DetalleVenta, Pedido, PuntoVenta, Mesa



    # 1. Normalización y sanitización de rango de fechas

    hoy = timezone.localdate()



    if isinstance(fecha_fin, str) and fecha_fin.strip():

        try:

            fecha_fin = datetime.datetime.strptime(fecha_fin.strip(), '%Y-%m-%d').date()

        except Exception:

            fecha_fin = hoy

    elif not isinstance(fecha_fin, datetime.date):

        fecha_fin = hoy



    if isinstance(fecha_inicio, str) and fecha_inicio.strip():

        try:

            fecha_inicio = datetime.datetime.strptime(fecha_inicio.strip(), '%Y-%m-%d').date()

        except Exception:

            fecha_inicio = fecha_fin.replace(day=1)

    elif not isinstance(fecha_inicio, datetime.date):

        # Por defecto, mes en curso desde el día 1

        fecha_inicio = fecha_fin.replace(day=1)



    # Blindaje contra rango inválido (fecha_inicio posterior a fecha_fin)

    if fecha_inicio > fecha_fin:

        fecha_inicio, fecha_fin = fecha_fin, fecha_inicio



    # 2. Resolución de PuntoVenta y Usuario
    def _resolver_filtro_entidad(valor, modelo_cls):
        es_consolidado = valor is None or (
            isinstance(valor, str) and valor.strip().lower() in ('', 'todos')
        )
        if isinstance(valor, modelo_cls):
            return valor, False, valor.pk
        if es_consolidado:
            return None, False, None
        if isinstance(valor, bool) or not isinstance(valor, (int, str)):
            return None, True, None
        val_str = str(valor).strip()
        if not (val_str.isascii() and val_str.isdigit()):
            return None, True, None
        pk_val = int(val_str)
        if pk_val <= 0 or pk_val > 9_223_372_036_854_775_807:
            return None, True, None
        obj = modelo_cls.objects.filter(id=pk_val).first()
        return (obj, obj is None, pk_val)

    pv_obj, pv_invalido, pv_pk = _resolver_filtro_entidad(punto_venta, PuntoVenta)
    user_obj, user_invalido, user_pk = _resolver_filtro_entidad(usuario, User)
    filtro_invalido = pv_invalido or user_invalido

    # 3. Base QuerySet de Ventas Pagadas (excluye estrictamente ventas anuladas)
    inicio_dt, fin_dt = _rango_dt_local(fecha_inicio, fecha_fin)
    ventas_base = Venta.objects.filter(
        estado='PAGADA',
        fecha_hora__gte=inicio_dt,
        fecha_hora__lt=fin_dt,
    )
    anuladas_base = Venta.objects.filter(
        estado='ANULADA',
        fecha_hora__gte=inicio_dt,
        fecha_hora__lt=fin_dt,
    )

    if filtro_invalido:
        ventas_base = ventas_base.none()
        anuladas_base = anuladas_base.none()
    else:
        if pv_obj:
            ventas_base = ventas_base.filter(punto_venta=pv_obj)
            anuladas_base = anuladas_base.filter(punto_venta=pv_obj)

        if user_obj:
            ventas_base = ventas_base.filter(cajero=user_obj)
            anuladas_base = anuladas_base.filter(cajero=user_obj)



    if modalidad in ['MESA', 'VENTA_RAPIDA', 'MOSTRADOR']:

        ventas_base = ventas_base.filter(modalidad=modalidad)



    # 4. Agregación financiera de ventas (RF18.3) con separación tributaria real

    desglose_trib = calcular_desglose_tributario_ventas(ventas_base)

    total_recaudado = desglose_trib['total_recaudado']

    total_consumo_bruto = desglose_trib['total_consumo_bruto']

    total_neto_sin_iva = desglose_trib['total_neto_sin_iva']

    total_iva_19 = desglose_trib['total_iva_19']

    total_propinas = desglose_trib['total_propinas']

    total_sin_redondeo = desglose_trib['total_sin_redondeo']

    total_redondeo = desglose_trib['total_redondeo']

    cantidad_ventas = ventas_base.filter(venta_origen__isnull=True).count()

    cantidad_anuladas = anuladas_base.count()

    ticket_promedio = round(float(total_recaudado) / cantidad_ventas, 0) if cantidad_ventas > 0 else 0.0



    # Desglose por método de pago

    ventas_por_metodo = []

    dict_metodos = dict(Venta.METODOS_PAGO)

    metodos_qs = ventas_base.values('metodo_pago').annotate(total=Sum('total'), cantidad=Count('id')).order_by('-total')

    for row in metodos_qs:

        tot_m = float(row['total'])

        pct = round(tot_m / float(total_recaudado) * 100, 1) if total_recaudado > 0 else 0.0

        ventas_por_metodo.append({

            'metodo_pago': row['metodo_pago'],

            'nombre': dict_metodos.get(row['metodo_pago'], row['metodo_pago']),

            'total': int(tot_m),

            'cantidad': row['cantidad'],

            'porcentaje': pct

        })



    # Desglose por modalidad de atención

    ventas_por_modalidad = []

    dict_modalidades = dict(Venta.MODALIDADES)

    modalidad_qs = ventas_base.values('modalidad').annotate(total=Sum('total'), cantidad=Count('id')).order_by('-total')

    for row in modalidad_qs:

        tot_mod = float(row['total'])

        pct = round(tot_mod / float(total_recaudado) * 100, 1) if total_recaudado > 0 else 0.0

        ventas_por_modalidad.append({

            'modalidad': row['modalidad'],

            'nombre': dict_modalidades.get(row['modalidad'], row['modalidad']),

            'total': int(tot_mod),

            'cantidad': row['cantidad'],

            'porcentaje': pct

        })



    # Precios especiales y convenios (RF07)
    from django.db.models import DecimalField, ExpressionWrapper, F
    agg_esp = DetalleVenta.objects.filter(
        venta__in=ventas_base,
        es_precio_especial=True,
    ).aggregate(
        total_items=Count('id'),
        ahorro=Sum(
            ExpressionWrapper(
                (F('precio_original') - F('precio_aplicado')) * F('cantidad'),
                output_field=DecimalField(max_digits=14, decimal_places=2),
            ),
            filter=Q(precio_original__isnull=False, precio_original__gt=F('precio_aplicado')),
        ),
    )
    total_items_precio_especial = agg_esp['total_items'] or 0
    ahorro_descuentos = agg_esp['ahorro'] or Decimal('0')



    # 5. Ranking de productos más vendidos (RF18.4)

    # Incluye históricos y productos desactivados para no alterar la contabilidad histórica

    from django.db.models import Prefetch
    ranking = {}
    detalles_reporte = DetalleVenta.objects.select_related('producto__categoria')
    for cobro in ventas_base.select_related('venta_origen').prefetch_related(
        Prefetch('detalles', queryset=detalles_reporte),
        Prefetch('venta_origen__detalles', queryset=detalles_reporte),
    ).iterator(chunk_size=250):
        for detalle, monto in distribuir_consumo_por_linea(cobro):
            producto = detalle.producto
            fila = ranking.setdefault(producto.pk, {
                'producto_id': producto.pk, 'nombre': producto.nombre,
                'categoria': producto.categoria.nombre if producto.categoria_id else "Sin Categoría",
                'activo': producto.activo, 'total_unidades': 0, 'total_recaudado': 0,
            })
            if not cobro.venta_origen_id:
                fila['total_unidades'] += detalle.cantidad
            fila['total_recaudado'] += monto
    ranking_productos = sorted(ranking.values(), key=lambda r: (-r['total_unidades'], -r['total_recaudado'], r['producto_id']))[:10]

    # 6. Tiempos de atención (RF18.5)
    pedidos_qs = Pedido.objects.filter(
        creado_en__gte=inicio_dt,
        creado_en__lt=fin_dt,
    ).select_related('venta', 'venta__punto_venta', 'venta__mesa').prefetch_related('entregas')

    if filtro_invalido:
        pedidos_qs = pedidos_qs.none()
    else:
        if pv_obj:
            pedidos_qs = pedidos_qs.filter(Q(venta__punto_venta=pv_obj) | Q(venta__mesa__punto_venta=pv_obj))
        if user_obj:
            pedidos_qs = pedidos_qs.filter(venta__cajero=user_obj)

    tiempos_metricas = calcular_tiempos_promedio_local(pedidos_qs=pedidos_qs)

    # 7. Ocupación de mesas (RF18.6)
    if pv_invalido:
        ocupacion_metricas = {
            'total_mesas': 0,
            'mesas_libres': 0,
            'mesas_ocupadas': 0,
            'mesas_inactivas': 0,
            'mesas_reservadas': 0,
            'tasa_ocupacion_porcentaje': 0.0,
            'promedio_duracion_ocupacion_minutos': 0.0,
        }
    else:
        ocupacion_metricas = calcular_metricas_ocupacion_local(pv_obj)

    # 8. Serie mensual histórica real para gráficos y tablas
    meses_nombres = {
        1: "Ene", 2: "Feb", 3: "Mar", 4: "Abr", 5: "May", 6: "Jun",
        7: "Jul", 8: "Ago", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dic"
    }

    hace_15_meses = _inicio_ultimos_15_meses(hoy)
    ventas_totales_chart = Venta.objects.filter(estado='PAGADA', fecha_hora__gte=hace_15_meses)
    if filtro_invalido:
        ventas_totales_chart = ventas_totales_chart.none()
    else:
        if pv_obj:
            ventas_totales_chart = ventas_totales_chart.filter(punto_venta=pv_obj)
        if user_obj:
            ventas_totales_chart = ventas_totales_chart.filter(cajero=user_obj)



    meses_agrupados = (

        ventas_totales_chart.annotate(mes_trunc=TruncMonth('fecha_hora'))

        .values('mes_trunc')

        .annotate(
            ventas=Sum('total'),
            propinas=Sum('propina'),
            redondeos=Sum('redondeo_ley_20956'),
            tickets=Count('id', filter=Q(venta_origen__isnull=True)),
        )

        .order_by('mes_trunc')

    )



    historico_meses = []

    venta_anterior = None

    for row in meses_agrupados:

        dt = row['mes_trunc']

        mes_label = f"{meses_nombres.get(dt.month, str(dt.month))} {dt.year}"

        v_monto = float(row['ventas'])

        ganancia = estimar_ganancia_neta_serie(row['ventas'], row.get('propinas'), row.get('redondeos'))

        margen = 46.0

        if venta_anterior and venta_anterior > 0:

            crecimiento = round(((v_monto - venta_anterior) / venta_anterior) * 100, 1)

        else:

            crecimiento = 0.0

        venta_anterior = v_monto



        historico_meses.append({

            'mes': mes_label,

            'periodo': dt.strftime('%Y-%m'),

            'ventas': int(v_monto),

            'ganancia': int(ganancia),

            'margen': margen,

            'crecimiento': crecimiento,

            'tickets': row['tickets'],

        })



    # 9. Generación de series reales para gráficos dinámicos (Horas, Días, Meses)

    dias_agrupados = (

        ventas_base.annotate(dia_trunc=TruncDate('fecha_hora'))

        .values('dia_trunc')

        .annotate(
            ventas=Sum('total'),
            propinas=Sum('propina'),
            redondeos=Sum('redondeo_ley_20956'),
            tickets=Count('id', filter=Q(venta_origen__isnull=True)),
        )

        .order_by('dia_trunc')

    )

    chart_dias_labels = []

    chart_dias_ventas = []

    chart_dias_ganancias = []

    for d in dias_agrupados:

        dt = d['dia_trunc']

        chart_dias_labels.append(dt.strftime('%d/%m'))

        v = int(d['ventas'] or 0)

        chart_dias_ventas.append(v)

        chart_dias_ganancias.append(estimar_ganancia_neta_serie(d['ventas'], d.get('propinas'), d.get('redondeos')))



    horas_agrupadas = (

        ventas_base.annotate(hora_trunc=TruncHour('fecha_hora'))

        .values('hora_trunc')

        .annotate(
            ventas=Sum('total'),
            propinas=Sum('propina'),
            redondeos=Sum('redondeo_ley_20956'),
            tickets=Count('id', filter=Q(venta_origen__isnull=True)),
        )

        .order_by('hora_trunc')

    )

    chart_horas_labels = []

    chart_horas_ventas = []

    chart_horas_ganancias = []

    for h in horas_agrupadas:

        dt = h['hora_trunc']

        chart_horas_labels.append(dt.strftime('%H:00'))

        v = int(h['ventas'] or 0)

        chart_horas_ventas.append(v)

        chart_horas_ganancias.append(estimar_ganancia_neta_serie(h['ventas'], h.get('propinas'), h.get('redondeos')))



    chart_data = {

        'meses': {

            'labels': [m['mes'] for m in historico_meses],

            'ventas': [m['ventas'] for m in historico_meses],

            'ganancias': [m['ganancia'] for m in historico_meses],

        },

        'dias': {

            'labels': chart_dias_labels,

            'ventas': chart_dias_ventas,

            'ganancias': chart_dias_ganancias,

        },

        'horas': {

            'labels': chart_horas_labels,

            'ventas': chart_horas_ventas,

            'ganancias': chart_horas_ganancias,

        },

        'medios_pago': {

            'labels': [m['nombre'] for m in ventas_por_metodo] if ventas_por_metodo else ['Sin ventas'],

            'totales': [m['total'] for m in ventas_por_metodo] if ventas_por_metodo else [0],

            'cantidades': [m['cantidad'] for m in ventas_por_metodo] if ventas_por_metodo else [0],

            'porcentajes': [m['porcentaje'] for m in ventas_por_metodo] if ventas_por_metodo else [0],

        }

    }



    return {

        'chart_data': chart_data,

        'filtros': {

            'fecha_inicio': fecha_inicio,

            'fecha_fin': fecha_fin,

            'fecha_inicio_str': fecha_inicio.strftime('%Y-%m-%d'),

            'fecha_fin_str': fecha_fin.strftime('%Y-%m-%d'),

            'punto_venta': pv_obj,
            'punto_venta_id': pv_obj.id if pv_obj else None,
            'punto_venta_nombre': (
                pv_obj.nombre if pv_obj else (
                    (f"Local #{pv_pk} no encontrado" if (pv_pk is not None and pv_pk > 0) else "Local no encontrado (ID inválido)")
                    if pv_invalido else "Todos los Locales (Consolidado General)"
                )
            ),
            'usuario': user_obj,
            'usuario_id': user_obj.id if user_obj else None,
            'usuario_nombre': (
                (user_obj.get_full_name() or user_obj.username) if user_obj else (
                    (f"Usuario #{user_pk} no encontrado" if (user_pk is not None and user_pk > 0) else "Usuario no encontrado (ID inválido)")
                    if user_invalido else "Todos los Colaboradores"
                )
            ),

            'modalidad': modalidad or 'TODAS',

        },

        'ventas': {

            'total_recaudado': int(total_recaudado),

            'total_consumo_bruto': int(total_consumo_bruto),

            'total_neto_sin_iva': int(total_neto_sin_iva),

            'total_iva_19': int(total_iva_19),

            'total_propinas': int(total_propinas),
            'total_consumo': desglose_trib['total_consumo'],
            'desglose_propinas': desglose_trib['desglose_propinas'],

            'total_sin_redondeo': int(total_sin_redondeo),

            'total_redondeo_ley': int(total_redondeo),

            'cantidad_ventas': cantidad_ventas,

            'cantidad_anuladas': cantidad_anuladas,

            'ticket_promedio': int(ticket_promedio),

            'ventas_por_metodo': ventas_por_metodo,

            'ventas_por_modalidad': ventas_por_modalidad,

            'total_items_precio_especial': total_items_precio_especial,

            'ahorro_descuentos': int(ahorro_descuentos),

        },

        'ranking_productos': ranking_productos,

        'tiempos_atencion': tiempos_metricas,

        'ocupacion_mesas': ocupacion_metricas,

        'historico_mensual': historico_meses,

    }







# ==============================================================================

# PROTECCIÓN AUTOMÁTICA ANTE APAGONES, CORTES ELÉCTRICOS Y TURNOS NO CERRADOS

# ==============================================================================

MAX_MINUTOS_ABANDONO_CONTINGENCIA = 720  # 12 horas de inactividad máxima para evitar cierre prematuro de mesas/pedidos durante el día





def _regularizar_pedido_contingencia(pedido, ahora, usuario=None, motivo_cierre="contingencia operativa"):

    """

    Cierra de forma segura y auditable un pedido huérfano:

    - Si su venta ya fue PAGADA: lo pasa a ENTREGADO preservando orden cronológico válido (RF16)

      sin distorsionar métricas de espera con horas/días de corte eléctrico.

    - Si su venta estaba ABIERTA, ANULADA o CANCELADA: lo pasa a CANCELADO.

    """

    from .models import Entrega



    usuario_valido = usuario if (usuario and getattr(usuario, 'is_authenticated', False)) else None



    if pedido.venta and pedido.venta.estado == 'PAGADA':

        ts_base = pedido.creado_en or ahora

        if not pedido.fecha_inicio_preparacion:

            pedido.fecha_inicio_preparacion = ts_base

        if not pedido.fecha_listo:

            pedido.fecha_listo = max(ts_base, pedido.fecha_inicio_preparacion)

        ts_entrega = max(ts_base, pedido.fecha_listo)



        pedido.estado = 'ENTREGADO'

        estaciones_act = pedido.get_estaciones_activas()
        campos_ped = ['estado', 'fecha_inicio_preparacion', 'fecha_listo', 'actualizado_en']
        if 'COCINA' in estaciones_act and pedido.estado_cocina != 'ENTREGADO':
            pedido.estado_cocina = 'ENTREGADO'
            campos_ped.append('estado_cocina')
        if 'BARRA' in estaciones_act and pedido.estado_barra != 'ENTREGADO':
            pedido.estado_barra = 'ENTREGADO'
            campos_ped.append('estado_barra')
        pedido.save(update_fields=campos_ped)



        if not Entrega.objects.filter(pedido=pedido).exists():

            ent = Entrega.objects.create(

                pedido=pedido,

                ticket=pedido.tickets.first(),

                usuario_entrega=usuario_valido,

                observaciones=f"Regularización automática por {motivo_cierre}"[:200],

            )

            Entrega.objects.filter(pk=ent.pk).update(fecha_hora_entrega=ts_entrega)



        pedido.tickets.exclude(estado='FINALIZADO').update(estado='FINALIZADO')

    else:

        etiqueta = f"[Cerrado automáticamente por {motivo_cierre}]"

        obs_actual = (pedido.observaciones or '').strip()

        if etiqueta not in obs_actual:

            obs_actual = f"{obs_actual} {etiqueta}".strip()

        pedido.estado = 'CANCELADO'

        pedido.observaciones = obs_actual

        estaciones_act = pedido.get_estaciones_activas()
        campos_ped = ['estado', 'observaciones', 'actualizado_en']
        if 'COCINA' in estaciones_act and pedido.estado_cocina != 'CANCELADO':
            pedido.estado_cocina = 'CANCELADO'
            campos_ped.append('estado_cocina')
        if 'BARRA' in estaciones_act and pedido.estado_barra != 'CANCELADO':
            pedido.estado_barra = 'CANCELADO'
            campos_ped.append('estado_barra')
        pedido.save(update_fields=campos_ped)

        pedido.tickets.exclude(estado='FINALIZADO').update(estado='FINALIZADO')





def cerrar_operaciones_de_jornada(jornada, usuario=None, motivo="cierre de jornada"):

    """

    Garantiza que al cerrar una Jornada (normal o por contingencia):

    1. Cualquier Caja remanente ABIERTA quede resguardada con su efectivo real (estado_cuadre='PENDIENTE').

    2. Toda cuenta ABIERTA sin pagar de esa jornada pase a ANULADA.

    3. Todo Pedido activo (PENDIENTE, EN_PREPARACION, LISTO) vinculado se regularice/cierre.

    4. Todas las mesas ocupadas sin cuenta vigente queden HABILITADAS y con fecha_ocupacion limpia.

    """

    from .models import Caja, Venta, Pedido, Mesa



    ahora = timezone.now()

    hoy_str = timezone.localdate().strftime('%d/%m/%Y')

    usuario_valido = usuario if (usuario and getattr(usuario, 'is_authenticated', False)) else None



    with transaction.atomic():

        # 1. Cajas abiertas de esta jornada
        cajas_abiertas = list(Caja.objects.select_for_update().filter(jornada=jornada, estado='ABIERTA'))
        efectivo_por_caja = _totales_efectivo_por_caja(cajas_abiertas)

        for caja in cajas_abiertas:
            ventas_efectivo = efectivo_por_caja.get(caja.id, Decimal('0'))

            fondo_ant = Decimal(str(caja.monto_apertura or 0))

            saldo_protegido = fondo_ant + Decimal(str(ventas_efectivo))



            caja.estado = 'CERRADA'

            caja.fecha_hora_cierre = ahora

            caja.monto_cierre = saldo_protegido

            caja.total_efectivo_declarado = saldo_protegido

            caja.total_efectivo_esperado = saldo_protegido

            caja.diferencia_cuadre = Decimal('0')

            caja.estado_cuadre = 'PENDIENTE'

            caja.observaciones = ((caja.observaciones or '') + (

                f"\n[CIERRE DE CONTINGENCIA ({hoy_str})]: Caja resguardada automáticamente por {motivo}. "

                f"Saldo efectivo protegido: ${int(saldo_protegido):,} CLP (Arqueo físico pendiente). [TRASPASO_PENDIENTE]"

            )).strip()

            caja.save()



        # 2. Ventas abiertas sin cobrar de esta jornada

        ventas_abiertas = list(Venta.objects.select_for_update().filter(caja__jornada=jornada, estado='ABIERTA'))

        for va in ventas_abiertas:

            va.estado = 'ANULADA'

            va.save(update_fields=['estado'])



        # 3. Pedidos activos de esta jornada

        pedidos_activos = Pedido.objects.select_for_update().select_related('venta').filter(

            venta__caja__jornada=jornada,

            estado__in=['PENDIENTE', 'EN_PREPARACION', 'LISTO'],

        )

        for ped in pedidos_activos:

            _regularizar_pedido_contingencia(ped, ahora, usuario=usuario_valido, motivo_cierre=motivo)



        # 4. Liberar mesas del parque al cerrar jornada

        Mesa.objects.filter(estado='OCUPADA').update(estado='HABILITADA', fecha_ocupacion=None)





def proteger_contingencia_operativa(usuario=None, max_minutos_abandono=MAX_MINUTOS_ABANDONO_CONTINGENCIA, forzar=False):

    """

    Motor automático de protección ante apagones, cortes de energía o turnos/pedidos olvidados:

    Se ejecuta de forma idempotente y con cache throttling (1 minuto) para evitar sobrecarga en BD.

    Protege:

    1. Jornadas y Cajas de días anteriores que quedaron ABIERTAS (resguardando saldo en efectivo).

    2. Ventas ABIERTAS de días anteriores o de jornadas cerradas (respetando sobremesas del día actual).

    3. Pedidos en PENDIENTE / EN_PREPARACION / LISTO de días anteriores, de ventas anuladas/canceladas,

       o abandonados >= max_minutos_abandono (12h).

    4. Mesas OCUPADAS huérfanas de días anteriores.

    """

    from django.core.cache import cache

    ahora = timezone.now()
    ahora_local = timezone.localtime(ahora)
    hoy = ahora_local.date()
    lock_key = f'contingencia_lock_60s_{hoy.isoformat()}'
    if forzar:
        cache.set(lock_key, True, timeout=60)
    elif not cache.add(lock_key, True, timeout=60):
        return {'cached': True}

    import datetime as dt_mod
    from django.db.models import Max, Q

    from .models import Jornada, Caja, Venta, Pedido, Mesa

    inicio_hoy_local = timezone.make_aware(

        dt_mod.datetime.combine(hoy, dt_mod.time.min),

        timezone.get_current_timezone(),

    )

    umbral_abandono = ahora - dt_mod.timedelta(minutes=max_minutos_abandono)

    usuario_valido = usuario if (usuario and getattr(usuario, 'is_authenticated', False)) else None



    resumen = {

        'jornadas_cerradas': 0,

        'cajas_protegidas': 0,

        'ventas_cerradas': 0,

        'pedidos_regularizados': 0,

        'mesas_liberadas': 0,

    }



    with transaction.atomic():

        # 1. Proteger y cerrar todas las Cajas ABIERTAS de días anteriores

        cajas_previas = list(
            Caja.objects.select_for_update()
            .select_related('jornada')
            .filter(estado='ABIERTA')
            .filter(Q(jornada__fecha__lt=hoy) | Q(fecha_hora_apertura__lt=inicio_hoy_local))
        )
        efectivo_por_caja = _totales_efectivo_por_caja(cajas_previas)

        for ch in cajas_previas:
            ventas_ef = efectivo_por_caja.get(ch.id, Decimal('0'))

            fondo_ant = Decimal(str(ch.monto_apertura or 0))

            saldo_prot = fondo_ant + Decimal(str(ventas_ef))



            ch.estado = 'CERRADA'

            ch.fecha_hora_cierre = ahora

            ch.monto_cierre = saldo_prot

            ch.total_efectivo_declarado = saldo_prot

            ch.total_efectivo_esperado = saldo_prot

            ch.diferencia_cuadre = Decimal('0')

            ch.estado_cuadre = 'PENDIENTE'

            ch.observaciones = ((ch.observaciones or '') + (

                f"\n[CIERRE AUTOMÁTICO DE CONTINGENCIA - APAGÓN/CAMBIO DE DÍA ({hoy.strftime('%d/%m/%Y')})]: "

                f"Saldo en efectivo protegido (${int(saldo_prot):,} CLP, Arqueo físico pendiente). [TRASPASO_PENDIENTE]"

            )).strip()

            ch.save()

            resumen['cajas_protegidas'] += 1



        # 2. Cerrar todas las Jornadas ABIERTAS de días anteriores

        jornadas_previas = list(

            Jornada.objects.select_for_update().filter(estado='ABIERTA', fecha__lt=hoy)

        )

        for jh in jornadas_previas:

            jh.estado = 'CERRADA'

            jh.fecha_hora_cierre = ahora

            if usuario_valido and not jh.usuario_cierre_id:

                jh.usuario_cierre = usuario_valido

            jh.observaciones = ((jh.observaciones or '') + (

                f"\n[Cierre automático por contingencia / cambio de día ({hoy.strftime('%d/%m/%Y')})]"

            )).strip()

            jh.save()

            resumen['jornadas_cerradas'] += 1



        # 3. Cerrar cuentas ABIERTAS huérfanas (estrictamente día anterior, jornada cerrada o inactividad >= 12h)

        ventas_huerfanas = list(
            Venta.objects.select_for_update()
            .select_related('caja__jornada')
            .prefetch_related('pedidos')
            .filter(estado='ABIERTA')
            .filter(
                Q(fecha_hora__lt=inicio_hoy_local)
                | Q(caja__jornada__estado='CERRADA')
                | Q(fecha_hora__lt=umbral_abandono)
            )
        )
        mesas_a_evaluar = set()
        ventas_a_anular_ids = []
        for vh in ventas_huerfanas:
            if vh.fecha_hora >= inicio_hoy_local and vh.caja and vh.caja.jornada and vh.caja.jornada.estado == 'ABIERTA':
                # Resguardar cuentas de hoy con abonos parciales ya cobrados o actividad reciente en cocina/barra
                if (vh.monto_abonado_parcial or Decimal('0')) > 0:
                    continue
                # Si fue creada hoy y la jornada sigue abierta, solo cerrar si excede umbral extremo (12h) sin actividad
                tiene_actividad_reciente = any(
                    p.actualizado_en and p.actualizado_en >= umbral_abandono
                    for p in vh.pedidos.all()
                )
                if tiene_actividad_reciente:
                    continue
            if vh.mesa_id:
                mesas_a_evaluar.add(vh.mesa_id)
            ventas_a_anular_ids.append(vh.id)
        if ventas_a_anular_ids:
            Venta.objects.filter(id__in=ventas_a_anular_ids).update(estado='ANULADA')
            resumen['ventas_cerradas'] = len(ventas_a_anular_ids)

        # 4. Regularizar Pedidos huérfanos (día anterior, venta anulada/cancelada, jornada cerrada o abandono >= 12h)
        pedidos_huerfanos = list(
            Pedido.objects.select_for_update()
            .select_related('venta', 'venta__caja__jornada')
            .prefetch_related('venta__pedidos')
            .filter(estado__in=['PENDIENTE', 'EN_PREPARACION', 'LISTO'])
            .filter(
                Q(creado_en__lt=inicio_hoy_local)
                | Q(venta__estado__in=['ANULADA', 'CANCELADA'])
                | Q(venta__caja__jornada__estado='CERRADA')
                | Q(creado_en__lt=umbral_abandono)
                | Q(actualizado_en__lt=umbral_abandono)
            )
        )
        for ph in pedidos_huerfanos:
            if (
                ph.venta
                and ph.venta.estado == 'ABIERTA'
                and ph.venta.fecha_hora >= inicio_hoy_local
                and ph.venta.caja
                and ph.venta.caja.jornada
                and ph.venta.caja.jornada.estado == 'ABIERTA'
                and (
                    (ph.venta.monto_abonado_parcial or Decimal('0')) > 0
                    or any(
                        p.actualizado_en and p.actualizado_en >= umbral_abandono
                        for p in ph.venta.pedidos.all()
                    )
                )
            ):
                continue

            if ph.venta and ph.venta.mesa_id:

                mesas_a_evaluar.add(ph.venta.mesa_id)

            if ph.creado_en < inicio_hoy_local:

                motivo_ped = "cambio de día / corte previo"

            elif ph.venta and ph.venta.estado in ['ANULADA', 'CANCELADA']:

                motivo_ped = "anulación de cuenta asociada"

            elif ph.venta and ph.venta.caja and ph.venta.caja.jornada and ph.venta.caja.jornada.estado == 'CERRADA':

                motivo_ped = "cierre de jornada"

            else:

                motivo_ped = f"inactividad extrema mayor a {max_minutos_abandono // 60}h sin cierre"

            _regularizar_pedido_contingencia(ph, ahora, usuario=usuario_valido, motivo_cierre=motivo_ped)

            resumen['pedidos_regularizados'] += 1



        # 5. Liberar Mesas OCUPADAS huérfanas (de días anteriores o de ventas recién cerradas)
        mesas_ocupadas = list(Mesa.objects.select_for_update().filter(estado='OCUPADA'))
        if mesas_ocupadas:
            mesa_ids_ocupadas = [m.id for m in mesas_ocupadas]
            mesas_con_venta_vigente = set(
                Venta.objects.filter(
                    mesa_id__in=mesa_ids_ocupadas,
                    estado='ABIERTA',
                    fecha_hora__gte=inicio_hoy_local,
                ).values_list('mesa_id', flat=True)
            )
            mesas_con_pedido_vigente = set(
                Pedido.objects.filter(
                    venta__mesa_id__in=mesa_ids_ocupadas,
                    creado_en__gte=inicio_hoy_local,
                    estado__in=['PENDIENTE', 'EN_PREPARACION', 'LISTO'],
                ).values_list('venta__mesa_id', flat=True)
            )
            mesas_sin_fecha_ids = [
                m.id for m in mesas_ocupadas
                if m.id not in mesas_con_venta_vigente
                and m.id not in mesas_con_pedido_vigente
                and m.id not in mesas_a_evaluar
                and m.fecha_ocupacion is None
            ]
            ultima_venta_por_mesa = {}
            if mesas_sin_fecha_ids:
                ultima_venta_por_mesa = {
                    row['mesa_id']: row['ultima_fecha']
                    for row in Venta.objects.filter(mesa_id__in=mesas_sin_fecha_ids)
                    .values('mesa_id')
                    .annotate(ultima_fecha=Max('fecha_hora'))
                }

            mesas_a_liberar_ids = []
            for mesa in mesas_ocupadas:
                if mesa.id in mesas_con_venta_vigente or mesa.id in mesas_con_pedido_vigente:
                    continue

                liberar = False
                if mesa.id in mesas_a_evaluar:
                    liberar = True
                elif mesa.fecha_ocupacion is not None:
                    if mesa.fecha_ocupacion < inicio_hoy_local or mesa.fecha_ocupacion < umbral_abandono:
                        liberar = True
                else:
                    ultima_fecha = ultima_venta_por_mesa.get(mesa.id)
                    if ultima_fecha and ultima_fecha < inicio_hoy_local:
                        liberar = True

                if liberar:
                    mesas_a_liberar_ids.append(mesa.id)

            if mesas_a_liberar_ids:
                Mesa.objects.filter(id__in=mesas_a_liberar_ids).update(estado='HABILITADA', fecha_ocupacion=None)
                resumen['mesas_liberadas'] = len(mesas_a_liberar_ids)



    return resumen



# ==============================================================================
# Ezio & Chronos - Firma Criptográfica HMAC-SHA256 para Pases QR Anti-Fraude
# ==============================================================================
import hmac
import hashlib
from django.conf import settings

def generar_firma_qr_convenio(codigo_qr):
    """
    Genera una firma criptográfica HMAC-SHA256 (16 hex) para blindar pases QR
    de cabañas y convenios institucionales contra falsificación y predicción matemática.
    """
    from ventas.security import obtener_clave_maestra_entorno
    clave = obtener_clave_maestra_entorno().encode('utf-8')
    codigo_norm = str(codigo_qr).strip().upper().encode('utf-8')
    return hmac.new(clave, codigo_norm, hashlib.sha256).hexdigest()[:16]

def verificar_firma_qr_convenio(codigo_qr, firma_suministrada):
    """
    Verifica mediante comparación en tiempo constante (anti timing-attack)
    si la firma HMAC-SHA256 coincide con el código QR.
    """
    if not firma_suministrada:
        return False
    firma_esperada = generar_firma_qr_convenio(codigo_qr)
    return hmac.compare_digest(firma_esperada.lower(), str(firma_suministrada).strip().lower())
