# -*- coding: utf-8 -*-
"""
Módulo de Generación y Exportación de Reportes de Ventas para Parque Safari
Formatos soportados: Excel (.xlsx con openpyxl), Word (.docx con python-docx) y HTML/PDF Imprimible.
Cubre: Día específico de los 15 meses, Semana, Mes individual o Comparativa completa de 15 meses.
"""
import io
import math
import re
import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
import docx
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT

from ventas.models import Venta, DetalleVenta, PuntoVenta
from ventas.utils import (
    _inicio_ultimos_15_meses,
    _rango_dt_local,
    calcular_desglose_tributario_ventas,
    estimar_ganancia_neta_serie,
)


def _decimal_finito(val):
    if val is None or isinstance(val, bool):
        return Decimal('0')
    try:
        d = val if isinstance(val, Decimal) else Decimal(str(val))
        return d if d.is_finite() else Decimal('0')
    except (InvalidOperation, ValueError, TypeError):
        return Decimal('0')


def _entero_clp(val):
    return int(_decimal_finito(val).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def obtener_datos_reporte(tipo_rango='15_meses', fecha_str=None, mes_str=None, local_id='todos'):
    """
    RF18: Consolida métricas y registros reales de la base de datos para la exportación de reportes.
    Eliminación absoluta de datos simulados y mocks; 100% gobernado por el ORM real.
    """
    from django.db.models import Sum, Count, Q
    from django.db.models.functions import TruncDate, TruncMonth

    es_consolidado = local_id is None or (
        isinstance(local_id, str) and local_id.strip().lower() in ('', 'todos')
    )
    local_obj = None
    local_invalido = False
    local_pk = None

    if not es_consolidado:
        if isinstance(local_id, bool):
            local_invalido = True
        else:
            try:
                local_str = str(local_id).strip()
                if not (local_str.isascii() and local_str.isdigit()):
                    local_invalido = True
                else:
                    local_pk = int(local_str)
                    if 0 < local_pk <= 9_223_372_036_854_775_807:
                        local_obj = PuntoVenta.objects.filter(id=local_pk).first()
                        if local_obj is None:
                            local_invalido = True
                    else:
                        local_pk = None
                        local_invalido = True
            except (ValueError, TypeError):
                local_invalido = True

    if local_obj is not None:
        nombre_local = local_obj.nombre
        ventas_qs = Venta.objects.filter(estado='PAGADA', punto_venta=local_obj)
    elif local_invalido:
        nombre_local = (
            f"Local #{local_pk} no encontrado"
            if (local_pk is not None and local_pk > 0)
            else "Local no encontrado (ID inválido)"
        )
        ventas_qs = Venta.objects.none()
    else:
        nombre_local = "Todos los Locales (Consolidado Parque Safari)"
        # Base de datos real: solo ventas pagadas completadas
        ventas_qs = Venta.objects.filter(estado='PAGADA')

    titulo_periodo = ""
    filas_detalle = []
    ventas_periodo_qs = ventas_qs.none()
    total_ventas = Decimal('0')
    total_tickets = 0

    if tipo_rango == 'dia':
        fecha_target = None
        if fecha_str:
            try:
                fecha_target = datetime.datetime.strptime(fecha_str, '%Y-%m-%d').date()
            except Exception:
                fecha_target = timezone.localdate()
        else:
            fecha_target = timezone.localdate()

        titulo_periodo = f"Día {fecha_target.strftime('%d/%m/%Y')}"
        inicio_dt, fin_dt = _rango_dt_local(fecha_target, fecha_target)
        ventas_dia = ventas_qs.filter(fecha_hora__gte=inicio_dt, fecha_hora__lt=fin_dt)
        ventas_periodo_qs = ventas_dia

        for v in ventas_dia.select_related('punto_venta', 'cajero').order_by('fecha_hora'):
            total_v = _decimal_finito(v.total)
            total_ventas += total_v
            if v.venta_origen_id is None:
                total_tickets += 1
            filas_detalle.append({
                "id": f"VTA-{v.id:04d}",
                "hora": timezone.localtime(v.fecha_hora).strftime('%H:%M'),
                "local": v.punto_venta.nombre if v.punto_venta else "Sin Local",
                "cajero": v.cajero.get_full_name() or v.cajero.username,
                "metodo": v.get_metodo_pago_display(),
                "total": _entero_clp(total_v),
            })

    elif tipo_rango in ('semana', 'mes'):
        import calendar

        if tipo_rango == 'semana':
            try:
                referencia = datetime.date.fromisoformat(fecha_str or '')
            except ValueError:
                referencia = timezone.localdate()
            inicio = referencia - datetime.timedelta(days=referencia.weekday())
            fin = inicio + datetime.timedelta(days=6)
            titulo_periodo = f"Semana del {inicio:%d/%m/%Y} al {fin:%d/%m/%Y}"
        else:
            try:
                inicio = datetime.datetime.strptime(mes_str or '', '%Y-%m').date()
            except ValueError:
                inicio = timezone.localdate().replace(day=1)
            fin = inicio.replace(day=calendar.monthrange(inicio.year, inicio.month)[1])
            titulo_periodo = f"Mes completo del {inicio:%d/%m/%Y} al {fin:%d/%m/%Y}"

        inicio_dt, fin_dt = _rango_dt_local(inicio, fin)
        ventas_periodo_qs = ventas_qs.filter(fecha_hora__gte=inicio_dt, fecha_hora__lt=fin_dt)
        por_dia = {
            fila['fecha']: fila
            for fila in ventas_periodo_qs.annotate(fecha=TruncDate('fecha_hora'))
            .values('fecha').annotate(
                recaudado=Sum('total'), propinas=Sum('propina'), redondeo=Sum('redondeo_ley_20956'),
                tickets=Count('id', filter=Q(venta_origen__isnull=True)),
            )
        }
        nombres = ('Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo')
        for indice in range((fin - inicio).days + 1):
            fecha = inicio + datetime.timedelta(days=indice)
            fila = por_dia.get(fecha, {})
            total_dec = _decimal_finito(fila.get('recaudado'))
            propinas_dec = _decimal_finito(fila.get('propinas'))
            redondeo_dec = _decimal_finito(fila.get('redondeo'))
            tickets = fila.get('tickets', 0)
            total_ventas += total_dec
            total_tickets += tickets
            filas_detalle.append({
                'fecha': fecha.strftime('%d/%m/%Y'),
                'dia': nombres[fecha.weekday()],
                'tickets': tickets,
                'total': _entero_clp(total_dec),
                'consumo': _entero_clp(max(Decimal('0'), total_dec - propinas_dec - redondeo_dec)),
                'propinas': _entero_clp(propinas_dec),
                'redondeo': _entero_clp(redondeo_dec),
                'local': nombre_local,
            })

    else:  # '15_meses' / comparativa histórica real (últimos 15 meses)
        tipo_rango = '15_meses'
        hoy = timezone.localdate()
        hace_15_meses = _inicio_ultimos_15_meses(hoy)
        _, fin_dt = _rango_dt_local(hoy, hoy)
        titulo_periodo = f"Histórico de 15 meses · {hace_15_meses:%m/%Y} a {hoy:%m/%Y}"
        ventas_15m = ventas_qs.filter(fecha_hora__gte=hace_15_meses, fecha_hora__lt=fin_dt)
        ventas_periodo_qs = ventas_15m

        meses_agrupados = (
            ventas_15m.annotate(mes_trunc=TruncMonth('fecha_hora'))
            .values('mes_trunc')
            .annotate(
                ventas=Sum('total'),
                propinas=Sum('propina'),
                redondeos=Sum('redondeo_ley_20956'),
                tickets=Count('id', filter=Q(venta_origen__isnull=True)),
            )
            .order_by('mes_trunc')
        )

        meses_nombres = {
            1: "Ene", 2: "Feb", 3: "Mar", 4: "Abr", 5: "May", 6: "Jun",
            7: "Jul", 8: "Ago", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dic"
        }
        venta_anterior = None
        por_mes = {fila['mes_trunc'].date(): fila for fila in meses_agrupados if fila['mes_trunc']}
        for indice in range(15):
            anio, mes = divmod(hace_15_meses.month - 1 + indice, 12)
            dt = datetime.date(hace_15_meses.year + anio, mes + 1, 1)
            row = por_mes.get(dt, {})
            mes_label = f"{meses_nombres.get(dt.month, str(dt.month))} {dt.year}"
            row_ventas = _decimal_finito(row.get('ventas'))
            row_tickets = row.get('tickets') or 0
            total_ventas += row_ventas
            total_tickets += row_tickets
            # Margen estimado 46% aplicado sobre consumo neto sin IVA (excluyendo propinas e impuesto)
            ganancia = estimar_ganancia_neta_serie(row_ventas, row.get('propinas'), row.get('redondeos'))
            if venta_anterior is not None and venta_anterior > 0:
                crecimiento_dec = (((row_ventas - venta_anterior) / venta_anterior) * Decimal('100')).quantize(
                    Decimal('0.1'), rounding=ROUND_HALF_UP
                )
                crecimiento_str = f"{crecimiento_dec:+.1f}%"
            else:
                crecimiento_str = "—"
            venta_anterior = row_ventas

            filas_detalle.append({
                "mes": mes_label,
                "periodo": dt.strftime('%Y-%m'),
                "ventas": _entero_clp(row_ventas),
                "ganancia": _entero_clp(ganancia),
                "margen": "46% neto" if row_ventas else "—",
                "crecimiento": crecimiento_str,
                "tickets": row_tickets
            })

    # Desglose contable real: separa venta neta sin IVA, IVA débito (19%) y propinas (Ley 20.918)
    desglose_tributario = calcular_desglose_tributario_ventas(ventas_periodo_qs)
    neto_dec = _decimal_finito(desglose_tributario['total_neto_sin_iva'])
    total_neto_sin_iva = _entero_clp(neto_dec)
    total_iva_19 = _entero_clp(desglose_tributario['total_iva_19'])
    total_propinas = _entero_clp(desglose_tributario['total_propinas'])
    total_redondeo = _entero_clp(desglose_tributario['total_redondeo'])
    ganancia_estimada = _entero_clp(neto_dec * Decimal('0.46'))
    ticket_promedio = _entero_clp(total_ventas / Decimal(total_tickets)) if total_tickets else 0

    # Medios de pago reales desde BD en el período consultado
    dict_metodos = dict(Venta.METODOS_PAGO)
    medios_pago = []
    if total_ventas > 0:
        mp_qs = ventas_periodo_qs.values('metodo_pago').annotate(total=Sum('total')).order_by('-total')
        for mp in mp_qs:
            tot_p = _decimal_finito(mp['total'])
            pct = ((tot_p * Decimal('100')) / total_ventas).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
            medios_pago.append({
                "medio": dict_metodos.get(mp['metodo_pago'], mp['metodo_pago']),
                "monto": _entero_clp(tot_p),
                "porcentaje": f"{pct}%"
            })
    else:
        for cod, nom in Venta.METODOS_PAGO:
            medios_pago.append({"medio": nom, "monto": 0, "porcentaje": "0%"})

    # Desglose por local real desde BD en el período consultado (incluye locales inactivos con ventas en el rango)
    desglose_locales = []
    if not local_invalido:
        totales_por_local = {
            row['punto_venta_id']: _decimal_finito(row['tot'])
            for row in ventas_periodo_qs.values('punto_venta_id').annotate(tot=Sum('total'))
        }
        ids_locales_con_ventas = [pid for pid in totales_por_local if pid is not None]
        filtro_locales = Q(activo=True) | Q(id__in=ids_locales_con_ventas)
        if local_obj is not None:
            filtro_locales = filtro_locales | Q(id=local_obj.id)
        locales_qs = PuntoVenta.objects.filter(filtro_locales).order_by('id')

        for loc in locales_qs:
            m_loc = totales_por_local.get(loc.id, Decimal('0'))
            if total_ventas > 0:
                pct_loc = ((m_loc * Decimal('100')) / total_ventas).quantize(
                    Decimal('0.1'), rounding=ROUND_HALF_UP
                )
            else:
                pct_loc = Decimal('0.0')
            desglose_locales.append({
                "local": loc.nombre,
                "monto": _entero_clp(m_loc),
                "porcentaje": f"{pct_loc}%"
            })

    return {
        "tipo_rango": tipo_rango,
        "titulo_periodo": titulo_periodo,
        "titulo_detalle": {
            "dia": "Ventas pagadas por hora de emisión",
            "semana": "Recaudación diaria de lunes a domingo",
            "mes": "Recaudación por día del mes",
            "15_meses": "Ventas y ganancia estimada por mes",
        }[tipo_rango],
        "nombre_local": nombre_local,
        "total_ventas": _entero_clp(total_ventas),
        "total_neto_sin_iva": total_neto_sin_iva,
        "total_iva_19": total_iva_19,
        "total_propinas": total_propinas,
        "total_consumo": desglose_tributario['total_consumo'],
        "desglose_propinas": desglose_tributario['desglose_propinas'],
        "total_redondeo": total_redondeo,
        "total_tickets": total_tickets,
        "ticket_promedio": ticket_promedio,
        "ganancia_estimada": ganancia_estimada,
        "margen_promedio": "46.0% (s/Neto)",
        "filas_detalle": filas_detalle,
        "medios_pago": medios_pago,
        "desglose_locales": desglose_locales,
        "fecha_emision": timezone.localtime().strftime('%d/%m/%Y %H:%M:%S'),
        "anio_actual": timezone.localtime().year
    }


def sanitizar_celda_excel(val):
    """
    Mitigación de Inyección de Fórmulas CSV/Excel (CWE-1236 / OWASP).
    Si un texto comienza con =, +, -, @, \t, \r o \n (incluso tras espacios iniciales),
    antepone un apóstrofe para forzar interpretación como texto literal.
    """
    if isinstance(val, str) and val:
        prefijos = ('=', '+', '-', '@', '\t', '\r', '\n')
        stripped = val.lstrip()
        if val[0] in prefijos or (stripped and stripped[0] in prefijos):
            return f"'{val}"
    return val


def generar_excel_ventas(datos):
    """
    Genera un libro Excel (.xlsx) estructurado, con estilos corporativos Safari
    y fórmulas de resumen.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Reporte de Ventas"
    ws.views.sheetView[0].showGridLines = False
    ws.freeze_panes = "A13"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = "11:12"
    ws.oddFooter.right.text = "Safari Pilar   |   &P / &N"

    # Paleta Safari
    safari_red = "8B0000"
    safari_gold = "D97706"
    safari_cream = "FFFBEB"
    safari_gray = "F3F4F6"
    border_color = "D1D5DB"

    font_title = Font(name="Calibri", size=16, bold=True, color="FFFFFF")
    font_sub = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    font_header = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    font_bold = Font(name="Calibri", size=10, bold=True)
    font_normal = Font(name="Calibri", size=10)
    font_kpi_num = Font(name="Calibri", size=14, bold=True, color=safari_red)

    fill_red = PatternFill(start_color=safari_red, end_color=safari_red, fill_type="solid")
    fill_gold = PatternFill(start_color=safari_gold, end_color=safari_gold, fill_type="solid")
    fill_cream = PatternFill(start_color=safari_cream, end_color=safari_cream, fill_type="solid")
    fill_gray = PatternFill(start_color=safari_gray, end_color=safari_gray, fill_type="solid")

    thin_border = Border(
        left=Side(style='thin', color=border_color),
        right=Side(style='thin', color=border_color),
        top=Side(style='thin', color=border_color),
        bottom=Side(style='thin', color=border_color)
    )

    # 1. TÍTULO PRINCIPAL
    ws.merge_cells("A1:G2")
    cell_title = ws["A1"]
    cell_title.value = sanitizar_celda_excel("PARQUE SAFARI CHILE • REPORTE EJECUTIVO DE VENTAS")
    cell_title.font = font_title
    cell_title.fill = fill_red
    cell_title.alignment = Alignment(horizontal="center", vertical="center")

    # 2. METADATOS
    ws["A4"] = sanitizar_celda_excel("Período Analizado:")
    ws["B4"] = sanitizar_celda_excel(datos["titulo_periodo"])
    ws["A5"] = sanitizar_celda_excel("Punto de Venta:")
    ws["B5"] = sanitizar_celda_excel(datos["nombre_local"])
    ws["A6"] = sanitizar_celda_excel("Desglose Tributario:")
    ws["B6"] = sanitizar_celda_excel((
        f"Neto ${datos.get('total_neto_sin_iva', 0):,} | IVA 19% ${datos.get('total_iva_19', 0):,} | "
        f"Consumo ${datos['total_consumo']:,} | Propinas ${datos['total_propinas']:,}"
    ).replace(",", "."))
    ws["E4"] = sanitizar_celda_excel("Fecha Emisión:")
    ws["F4"] = sanitizar_celda_excel(datos["fecha_emision"])
    ws["E5"] = sanitizar_celda_excel("Sistema:")
    ws["F5"] = sanitizar_celda_excel("Safari Pilar v2.0")

    for row in range(4, 7):
        ws[f"A{row}"].font = font_bold
        ws[f"E{row}"].font = font_bold
        ws[f"B{row}"].font = font_normal
        ws[f"F{row}"].font = font_normal

    for rango in ("B4:D4", "B5:D5", "B6:G6", "F4:G4", "F5:G5"):
        ws.merge_cells(rango)
    for indice in range(4, 7):
        ws.row_dimensions[indice].height = 21

    # 3. TARJETAS KPI
    kpis = [
        ("Total Ventas (CLP)", f"${datos['total_ventas']:,}".replace(",", "."), "A", "B"),
        ("Tickets Emitidos", f"{datos['total_tickets']:,}".replace(",", "."), "C", "D"),
        ("Ticket Promedio", f"${datos['ticket_promedio']:,}".replace(",", "."), "E", "E"),
        ("Ganancia est. (46% neto)", f"${datos['ganancia_estimada']:,}".replace(",", "."), "F", "G"),
    ]
    for lbl, val, col1, col2 in kpis:
        cell_lbl = ws[f"{col1}7"]
        cell_val = ws[f"{col1}8"]
        if col1 != col2:
            ws.merge_cells(f"{col1}7:{col2}7")
            ws.merge_cells(f"{col1}8:{col2}8")
        cell_lbl.value = sanitizar_celda_excel(lbl)
        cell_lbl.font = font_bold
        cell_lbl.fill = fill_cream
        cell_lbl.alignment = Alignment(horizontal="center")
        cell_val.value = sanitizar_celda_excel(val)
        cell_val.font = font_kpi_num
        cell_val.fill = fill_cream
        cell_val.alignment = Alignment(horizontal="center")

    # 4. TABLA DETALLE SEGÚN RANGO
    start_row = 11
    ws[f"A{start_row}"] = sanitizar_celda_excel(str(datos["titulo_detalle"]).upper())
    ws.merge_cells(f"A{start_row}:G{start_row}")
    ws[f"A{start_row}"].font = font_sub
    ws[f"A{start_row}"].fill = fill_gold
    ws[f"A{start_row}"].alignment = Alignment(horizontal="left", indent=1)

    start_row += 1
    if datos["tipo_rango"] == "15_meses":
        headers = ["Mes", "Período", "Ventas CLP", "Ganancia est. CLP", "Margen %", "Crecimiento", "Tickets"]
        for col_idx, h in enumerate(headers, start=1):
            c = ws.cell(row=start_row, column=col_idx, value=sanitizar_celda_excel(h))
            c.font = font_header
            c.fill = fill_red
            c.alignment = Alignment(horizontal="center")
            c.border = thin_border

        for item in datos["filas_detalle"]:
            start_row += 1
            ws.cell(row=start_row, column=1, value=sanitizar_celda_excel(item["mes"])).border = thin_border
            ws.cell(row=start_row, column=2, value=sanitizar_celda_excel(item["periodo"])).border = thin_border
            c_v = ws.cell(row=start_row, column=3, value=item["ventas"])
            c_v.number_format = '$#,##0'
            c_v.border = thin_border
            c_g = ws.cell(row=start_row, column=4, value=item["ganancia"])
            c_g.number_format = '$#,##0'
            c_g.border = thin_border
            ws.cell(row=start_row, column=5, value=sanitizar_celda_excel(item["margen"])).border = thin_border
            crec_raw = item["crecimiento"]
            if isinstance(crec_raw, str) and re.fullmatch(r'[+-]?\d+(?:\.\d+)?%', crec_raw.strip()):
                crec_num = float(crec_raw.strip()[:-1]) / 100.0
                if math.isfinite(crec_num):
                    c_crec = ws.cell(row=start_row, column=6, value=crec_num)
                    c_crec.number_format = '+0.0%;-0.0%;0.0%'
                else:
                    c_crec = ws.cell(row=start_row, column=6, value="—")
            elif isinstance(crec_raw, (int, float)) and not isinstance(crec_raw, bool) and math.isfinite(crec_raw):
                c_crec = ws.cell(row=start_row, column=6, value=crec_raw)
                c_crec.number_format = '+0.0%;-0.0%;0.0%'
            else:
                c_crec = ws.cell(row=start_row, column=6, value=sanitizar_celda_excel(crec_raw))
            c_crec.border = thin_border
            c_t = ws.cell(row=start_row, column=7, value=item["tickets"])
            c_t.number_format = '#,##0'
            c_t.border = thin_border

    elif datos["tipo_rango"] == "dia":
        headers = ["Código Venta", "Hora", "Local", "Cajero / Turno", "Medio de Pago", "Monto CLP", "Estado"]
        for col_idx, h in enumerate(headers, start=1):
            c = ws.cell(row=start_row, column=col_idx, value=sanitizar_celda_excel(h))
            c.font = font_header
            c.fill = fill_red
            c.alignment = Alignment(horizontal="center")
            c.border = thin_border

        for item in datos["filas_detalle"]:
            start_row += 1
            ws.cell(row=start_row, column=1, value=sanitizar_celda_excel(item["id"])).border = thin_border
            ws.cell(row=start_row, column=2, value=sanitizar_celda_excel(item["hora"])).border = thin_border
            ws.cell(row=start_row, column=3, value=sanitizar_celda_excel(item["local"])).border = thin_border
            ws.cell(row=start_row, column=4, value=sanitizar_celda_excel(item["cajero"])).border = thin_border
            ws.cell(row=start_row, column=5, value=sanitizar_celda_excel(item["metodo"])).border = thin_border
            c_m = ws.cell(row=start_row, column=6, value=item["total"])
            c_m.number_format = '$#,##0'
            c_m.border = thin_border
            ws.cell(row=start_row, column=7, value=sanitizar_celda_excel("COMPLETADA")).border = thin_border

    else:  # semana o mes
        headers = ["Fecha", "Día", "Tickets", "Total pagado", "Consumo", "Propinas", "Redondeo"]
        for col_idx, h in enumerate(headers, start=1):
            c = ws.cell(row=start_row, column=col_idx, value=sanitizar_celda_excel(h))
            c.font = font_header
            c.fill = fill_red
            c.alignment = Alignment(horizontal="center")
            c.border = thin_border

        for item in datos["filas_detalle"]:
            start_row += 1
            for col, clave in enumerate(("fecha", "dia", "tickets", "total", "consumo", "propinas", "redondeo"), 1):
                valor = sanitizar_celda_excel(item[clave]) if col in (1, 2) else item[clave]
                celda = ws.cell(row=start_row, column=col, value=valor)
                celda.border = thin_border
                if col >= 4:
                    celda.number_format = '$#,##0'

    if not datos["filas_detalle"]:
        start_row += 1
        ws.merge_cells(f"A{start_row}:G{start_row}")
        ws[f"A{start_row}"] = sanitizar_celda_excel("Sin ventas pagadas en esta fecha.")

    # Fila de Total
    start_row += 1
    if datos["tipo_rango"] == "dia":
        total_col = 6
    elif datos["tipo_rango"] == "15_meses":
        total_col = 3
    else:
        total_col = 4

    ws.merge_cells(f"A{start_row}:{get_column_letter(total_col - 1)}{start_row}")
    cell_tot_lbl = ws[f"A{start_row}"]
    cell_tot_lbl.value = "TOTAL RECAUDADO:"
    cell_tot_lbl.font = font_bold
    cell_tot_lbl.fill = fill_gray
    cell_tot_lbl.alignment = Alignment(horizontal="right")

    cell_tot_val = ws.cell(row=start_row, column=total_col, value=datos["total_ventas"])
    cell_tot_val.font = font_bold
    cell_tot_val.number_format = '$#,##0'
    cell_tot_val.fill = fill_gray

    # Ajuste automático del ancho de columnas
    for col in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            val_str = str(cell.value or '')
            if len(val_str) > max_len and not cell.coordinate in ws.merged_cells:
                max_len = len(val_str)
        ws.column_dimensions[col_letter].width = max(max_len + 4, 18)

    for idx, height in {1: 20, 2: 20, 7: 22, 8: 30, 11: 24, 12: 24, start_row: 25}.items():
        ws.row_dimensions[idx].height = height
    banda = PatternFill("solid", fgColor="F1F5F9")
    for fila in ws.iter_rows(min_row=13, max_row=start_row - 1):
        ws.row_dimensions[fila[0].row].height = 20
        for celda in fila:
            if celda.row % 2:
                celda.fill = banda
            celda.alignment = Alignment(vertical="center", horizontal="right" if celda.data_type == "n" else "left", indent=1)

    out = io.BytesIO()
    prop = wb.create_sheet("Propinas")
    prop.sheet_view.showGridLines = False
    for letra, ancho in (("A", 32), ("B", 18), ("C", 24)):
        prop.column_dimensions[letra].width = ancho
    prop.merge_cells("A1:C1")
    prop["A1"] = sanitizar_celda_excel("Propinas · Ley 20.918")
    prop["A1"].font = font_title
    prop["A1"].fill = fill_red
    prop.row_dimensions[1].height = 32
    prop.merge_cells("A2:C2")
    prop["A2"] = sanitizar_celda_excel(f"{datos['titulo_periodo']} · {datos['nombre_local']}")
    prop["A2"].alignment = Alignment(wrap_text=True)
    prop.row_dimensions[2].height = 32
    for etiqueta, clave in (("Total Consumo", "total_consumo"), ("Total Propinas", "total_propinas"),
                            ("Redondeo", "total_redondeo"), ("Total Pagado", "total_ventas")):
        prop.append([sanitizar_celda_excel(etiqueta), None, datos[clave]])
    prop.append([sanitizar_celda_excel("Tramo"), sanitizar_celda_excel("Tickets"), sanitizar_celda_excel("Propinas (CLP)")])
    for tramo in datos["desglose_propinas"]:
        prop.append([sanitizar_celda_excel(tramo["etiqueta"]), tramo["cantidad"], tramo["monto"]])
    for fila in prop.iter_rows(min_row=3):
        n = fila[0].row
        prop.row_dimensions[n].height = 23
        fila[2].number_format = '$#,##0'
        for celda in fila:
            celda.font = font_header if n == 7 else font_bold if n == 6 else font_normal
            celda.fill = fill_red if n == 7 else fill_cream if n == 6 else banda if n % 2 else fill_gray
            celda.alignment = Alignment(vertical="center", horizontal="left" if celda.column == 1 else "right", indent=1)
    wb.save(out)
    out.seek(0)
    return out


def generar_word_ventas(datos):
    """
    Genera un informe formal en Microsoft Word (.docx) con membrete institucional,
    tablas estilizadas y firmas ejecutivas.
    """
    doc = docx.Document()

    # Márgenes de 2.0 cm
    for section in doc.sections:
        section.top_margin = Inches(0.8)
        section.bottom_margin = Inches(0.8)
        section.left_margin = Inches(0.8)
        section.right_margin = Inches(0.8)

    # ENCABEZADO
    header_para = doc.add_paragraph()
    header_para.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run_h = header_para.add_run("SAFARI PILAR • GESTIÓN GASTRONÓMICA INTEGRAL\nParque Safari Rancagua – Chile")
    run_h.font.size = Pt(8.5)
    run_h.font.color.rgb = RGBColor(120, 120, 120)

    # TÍTULO
    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_t = title.add_run("INFORME EJECUTIVO DE VENTAS Y RECAUDACIÓN")
    run_t.font.name = "Calibri"
    run_t.font.size = Pt(18)
    run_t.font.bold = True
    run_t.font.color.rgb = RGBColor(139, 0, 0)  # Safari red

    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_s = sub.add_run(f"Período: {datos['titulo_periodo']} • {datos['nombre_local']}")
    run_s.font.size = Pt(11)
    run_s.font.italic = True

    doc.add_paragraph().paragraph_format.space_after = Pt(6)

    # RESUMEN EJECUTIVO (METADATOS)
    p_meta = doc.add_paragraph()
    p_meta.add_run("1. METADATOS Y RESUMEN EJECUTIVO\n").bold = True
    p_meta.runs[0].font.size = Pt(12)
    p_meta.runs[0].font.color.rgb = RGBColor(139, 0, 0)

    t_meta = doc.add_table(rows=10, cols=2)
    t_meta.alignment = WD_TABLE_ALIGNMENT.CENTER
    meta_rows = [
        ("Fecha y Hora de Emisión:", datos["fecha_emision"]),
        ("Punto Gastronómico:", datos["nombre_local"]),
        ("Total Ventas Recaudado:", f"${datos['total_ventas']:,} CLP".replace(",", ".")),
        ("Ganancia estimada (46% del neto):", f"${datos['ganancia_estimada']:,} CLP".replace(",", ".")),
        ("Total Consumo:", f"${datos['total_consumo']:,} CLP".replace(",", ".")),
        ("Redondeo:", f"${datos['total_redondeo']:,} CLP".replace(",", ".")),
        ("Consumo Neto Afecto (sin IVA):", f"${datos.get('total_neto_sin_iva', 0):,} CLP".replace(",", ".")),
        ("IVA Débito Fiscal (19%):", f"${datos.get('total_iva_19', 0):,} CLP".replace(",", ".")),
        ("Propinas Ley 20.918 (Exentas):", f"${datos.get('total_propinas', 0):,} CLP".replace(",", ".")),
        ("Total de Tickets / Clientes Atendidos:", f"{datos['total_tickets']:,}".replace(",", ".")),
    ]
    for idx, (k, v) in enumerate(meta_rows):
        r = t_meta.rows[idx]
        r.cells[0].paragraphs[0].add_run(k).bold = True
        r.cells[1].paragraphs[0].add_run(v)
        r.cells[0].width = Inches(2.5)
        r.cells[1].width = Inches(4.2)

    doc.add_paragraph().paragraph_format.space_after = Pt(10)

    # TABLA DE INDICADORES / MEDIOS DE PAGO
    titulo_propinas = doc.add_paragraph()
    titulo_propinas.add_run("2. PROPINAS · LEY 20.918").bold = True
    titulo_propinas.runs[0].font.color.rgb = RGBColor(139, 0, 0)
    t_propinas = doc.add_table(rows=1, cols=3)
    for celda, texto in zip(t_propinas.rows[0].cells, ("Tramo", "Tickets", "Propinas (CLP)")):
        celda.paragraphs[0].add_run(texto).bold = True
    for tramo in datos["desglose_propinas"]:
        celdas = t_propinas.add_row().cells
        celdas[0].text = tramo["etiqueta"]
        celdas[1].text = str(tramo["cantidad"])
        celdas[2].text = f"${tramo['monto']:,}".replace(",", ".")

    p_pagos = doc.add_paragraph()
    p_pagos.add_run("3. RECAUDACIÓN POR MEDIO DE PAGO\n").bold = True
    p_pagos.runs[0].font.size = Pt(12)
    p_pagos.runs[0].font.color.rgb = RGBColor(139, 0, 0)

    t_pagos = doc.add_table(rows=1, cols=3)
    t_pagos.alignment = WD_TABLE_ALIGNMENT.CENTER
    hdr = t_pagos.rows[0].cells
    hdr[0].paragraphs[0].add_run("Medio de Pago").bold = True
    hdr[1].paragraphs[0].add_run("Monto Recaudado").bold = True
    hdr[2].paragraphs[0].add_run("Participación %").bold = True

    for mp in datos["medios_pago"]:
        row = t_pagos.add_row().cells
        row[0].paragraphs[0].add_run(mp["medio"])
        row[1].paragraphs[0].add_run(f"${mp['monto']:,} CLP".replace(",", "."))
        row[2].paragraphs[0].add_run(mp["porcentaje"])

    doc.add_paragraph().paragraph_format.space_after = Pt(10)

    # DETALLE DE FILAS
    p_det = doc.add_paragraph()
    if datos["tipo_rango"] in ("mes", "15_meses"):
        p_det.paragraph_format.page_break_before = True
    p_det.add_run("4. " + datos["titulo_detalle"].upper()).bold = True
    p_det.runs[0].font.size = Pt(12)
    p_det.runs[0].font.color.rgb = RGBColor(139, 0, 0)

    doc.add_paragraph(f"{datos['titulo_periodo']} · {datos['nombre_local']}")
    if datos["tipo_rango"] == "15_meses":
        t_det = doc.add_table(rows=1, cols=5)
        t_det.alignment = WD_TABLE_ALIGNMENT.CENTER
        h_c = t_det.rows[0].cells
        h_c[0].paragraphs[0].add_run("Mes").bold = True
        h_c[1].paragraphs[0].add_run("Ventas CLP").bold = True
        h_c[2].paragraphs[0].add_run("Ganancia est. CLP").bold = True
        h_c[3].paragraphs[0].add_run("Margen").bold = True
        h_c[4].paragraphs[0].add_run("Tickets").bold = True

        for it in datos["filas_detalle"]:
            r = t_det.add_row().cells
            r[0].paragraphs[0].add_run(it["mes"])
            r[1].paragraphs[0].add_run(f"${it['ventas']:,}".replace(",", "."))
            r[2].paragraphs[0].add_run(f"${it['ganancia']:,}".replace(",", "."))
            r[3].paragraphs[0].add_run(it["margen"])
            r[4].paragraphs[0].add_run(f"{it['tickets']:,}".replace(",", "."))

    else:
        t_det = doc.add_table(rows=1, cols=4)
        t_det.alignment = WD_TABLE_ALIGNMENT.CENTER
        h_c = t_det.rows[0].cells
        diario = datos["tipo_rango"] == "dia"
        columnas = (("Venta y hora", "Local y cajero", "Medio de pago", "Total CLP") if diario else
                    ("Fecha y día", "Tickets", "Consumo y propina", "Total CLP"))
        for celda, titulo in zip(h_c, columnas):
            celda.paragraphs[0].add_run(titulo).bold = True

        for it in datos["filas_detalle"]:
            r = t_det.add_row().cells
            if diario:
                r[0].text = f"{it['id']}\n{it['hora']}"
                r[1].text = f"{it['local']}\n{it['cajero']}"
                r[2].text = it['metodo']
            else:
                r[0].text = f"{it['fecha']} · {it['dia']}"
                r[1].text = str(it['tickets'])
                r[2].text = f"${it['consumo']:,} + ${it['propinas']:,}".replace(",", ".")
                if it['redondeo']:
                    r[2].text += f"\nRedondeo {it['redondeo']:+d}"
            r[3].text = f"${int(it['total']):,}".replace(",", ".")
        if not datos["filas_detalle"]:
            celdas = t_det.add_row().cells
            celdas[0].merge(celdas[-1]).text = "Sin ventas pagadas en esta fecha."

    if datos["tipo_rango"] == "mes":
        for columna, ancho in zip(t_det.columns, (1.9, 0.75, 2.25, 1.7)):
            columna.width = Inches(ancho)
            for celda in columna.cells:
                celda.width = Inches(ancho)

    # FIRMAS DE AUDITORÍA
    doc.add_paragraph().paragraph_format.space_after = Pt(25)
    t_firmas = doc.add_table(rows=2, cols=2)
    t_firmas.alignment = WD_TABLE_ALIGNMENT.CENTER
    c1, c2 = t_firmas.rows[0].cells
    c1.paragraphs[0].add_run("_____________________________________\nJefe de Operaciones Gastronómicas\nParque Safari").font.size = Pt(9)
    c1.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
    c2.paragraphs[0].add_run("_____________________________________\nAuditoría Interna y Finanzas\nSafari Pilar").font.size = Pt(9)
    c2.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER

    out = io.BytesIO()
    for parrafo in doc.paragraphs:
        if parrafo.text.strip():
            parrafo.paragraph_format.keep_with_next = True
    for tabla in (t_meta, t_propinas, t_pagos, t_det):
        tabla.alignment = WD_TABLE_ALIGNMENT.CENTER
        if tabla is not t_meta:
            tabla.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for i, fila in enumerate(tabla.rows):
            fila._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
            for j, celda in enumerate(fila.cells):
                destacado = (j == 0 if tabla is t_meta else i == 0)
                fondo = OxmlElement("w:shd")
                fondo.set(qn("w:fill"), "782332" if destacado else ("F1F5F9" if i % 2 else "FFFFFF"))
                celda._tc.get_or_add_tcPr().append(fondo)
                par = celda.paragraphs[0]
                espacio = Pt(2 if tabla is t_det else 4)
                par.paragraph_format.space_before = espacio
                par.paragraph_format.space_after = espacio
                if tabla is t_det and len(fila.cells) == 4 and j < 3:
                    par.alignment = WD_ALIGN_PARAGRAPH.LEFT
                elif j:
                    par.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                for run in par.runs:
                    run.font.size = Pt(9)
                    if destacado:
                        run.font.color.rgb = RGBColor(255, 255, 255)
    doc.save(out)
    out.seek(0)
    return out
