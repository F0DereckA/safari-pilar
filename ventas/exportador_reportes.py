# -*- coding: utf-8 -*-
"""
Módulo de Generación y Exportación de Reportes de Ventas para Parque Safari
Formatos soportados: Excel (.xlsx con openpyxl), Word (.docx con python-docx) y HTML/PDF Imprimible.
Cubre: Día específico de los 15 meses, Semana, Mes individual o Comparativa completa de 15 meses.
"""
import io
import datetime
from decimal import Decimal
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


def obtener_datos_reporte(tipo_rango='15_meses', fecha_str=None, mes_str=None, local_id='todos'):
    """
    RF18: Consolida métricas y registros reales de la base de datos para la exportación de reportes.
    Eliminación absoluta de datos simulados y mocks; 100% gobernado por el ORM real.
    """
    from django.db.models import Sum, Count, Q
    from django.db.models.functions import TruncDate, TruncMonth

    locales_qs = PuntoVenta.objects.filter(activo=True).order_by('id')
    local_obj = None
    if local_id and local_id != 'todos':
        try:
            local_obj = PuntoVenta.objects.filter(id=int(local_id)).first()
        except (ValueError, TypeError):
            local_obj = None

    nombre_local = local_obj.nombre if local_obj else "Todos los Locales (Consolidado Parque Safari)"

    # Base de datos real: solo ventas pagadas completadas
    ventas_qs = Venta.objects.filter(estado='PAGADA')
    if local_obj:
        ventas_qs = ventas_qs.filter(punto_venta=local_obj)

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
            total_ventas += v.total
            if v.venta_origen_id is None:
                total_tickets += 1
            filas_detalle.append({
                "id": f"VTA-{v.id:04d}",
                "hora": timezone.localtime(v.fecha_hora).strftime('%H:%M'),
                "local": v.punto_venta.nombre if v.punto_venta else "Sin Local",
                "cajero": v.cajero.get_full_name() or v.cajero.username,
                "metodo": v.get_metodo_pago_display(),
                "total": float(v.total)
            })

    elif tipo_rango == 'semana':
        fecha_ref = timezone.localdate()
        if fecha_str:
            try:
                fecha_ref = datetime.datetime.strptime(fecha_str, '%Y-%m-%d').date()
            except Exception:
                fecha_ref = timezone.localdate()

        inicio_semana = fecha_ref - datetime.timedelta(days=fecha_ref.weekday())
        fin_semana = inicio_semana + datetime.timedelta(days=6)
        titulo_periodo = f"Semana del {inicio_semana.strftime('%d/%m/%Y')} al {fin_semana.strftime('%d/%m/%Y')}"

        inicio_dt, fin_dt = _rango_dt_local(inicio_semana, fin_semana)
        ventas_sem = ventas_qs.filter(fecha_hora__gte=inicio_dt, fecha_hora__lt=fin_dt)
        ventas_periodo_qs = ventas_sem

        dias_agrupados = {
            row['dia_trunc']: row
            for row in ventas_sem.annotate(dia_trunc=TruncDate('fecha_hora'))
            .values('dia_trunc')
            .annotate(
                total=Sum('total'),
                tickets=Count('id', filter=Q(venta_origen__isnull=True)),
            )
        }
        dias_nombre = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
        for idx, dia in enumerate(dias_nombre):
            f_d = inicio_semana + datetime.timedelta(days=idx)
            datos_dia = dias_agrupados.get(f_d, {})
            sub_total = datos_dia.get('total') or Decimal('0')
            tickets_dia = datos_dia.get('tickets') or 0
            total_ventas += sub_total
            total_tickets += tickets_dia
            filas_detalle.append({
                "dia": dia,
                "fecha": f_d.strftime('%d/%m/%Y'),
                "local": nombre_local,
                "tickets": tickets_dia,
                "total": int(sub_total)
            })

    elif tipo_rango == 'mes':
        mes_val = mes_str or timezone.localdate().strftime('%Y-%m')
        try:
            partes = mes_val.split('-')
            y, m = int(partes[0]), int(partes[1])
        except Exception:
            y, m = timezone.localdate().year, timezone.localdate().month

        import calendar
        dias_en_mes = calendar.monthrange(y, m)[1]
        inicio_mes = datetime.date(y, m, 1)
        fin_mes = datetime.date(y, m, dias_en_mes)
        meses_nombres = {
            1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril", 5: "Mayo", 6: "Junio",
            7: "Julio", 8: "Agosto", 9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre"
        }
        titulo_periodo = f"Mes de {meses_nombres.get(m, str(m))} {y}"

        inicio_dt, fin_dt = _rango_dt_local(inicio_mes, fin_mes)
        ventas_mes = ventas_qs.filter(fecha_hora__gte=inicio_dt, fecha_hora__lt=fin_dt)
        ventas_periodo_qs = ventas_mes

        dias_mes_agrupados = (
            ventas_mes.annotate(dia_trunc=TruncDate('fecha_hora'))
            .values('dia_trunc')
            .annotate(
                total=Sum('total'),
                tickets=Count('id', filter=Q(venta_origen__isnull=True)),
            )
        )
        semanas_acum = {i: {'total': Decimal('0'), 'tickets': 0} for i in range(1, 5)}
        for row in dias_mes_agrupados:
            dt_dia = row['dia_trunc']
            if dt_dia is None:
                continue
            sem_idx = min(4, ((dt_dia.day - 1) // 7) + 1)
            sub_tot = row['total'] or Decimal('0')
            sub_tkt = row['tickets'] or 0
            semanas_acum[sem_idx]['total'] += sub_tot
            semanas_acum[sem_idx]['tickets'] += sub_tkt
            total_ventas += sub_tot
            total_tickets += sub_tkt

        dias_por_semana = 7
        for sem_i in range(1, 5):
            d_ini = 1 + (sem_i - 1) * dias_por_semana
            d_fin = min(dias_en_mes, sem_i * dias_por_semana) if sem_i < 4 else dias_en_mes
            filas_detalle.append({
                "semana": f"Semana #{sem_i} ({d_ini} al {d_fin})",
                "local": nombre_local,
                "tickets": semanas_acum[sem_i]['tickets'],
                "total": int(semanas_acum[sem_i]['total']),
                "margen": "46.0%"
            })

    else:  # '15_meses' / comparativa histórica real (últimos 15 meses)
        tipo_rango = '15_meses'
        titulo_periodo = "Comparativa Histórica Real de Ventas y Rendimiento"
        hace_15_meses = _inicio_ultimos_15_meses()
        ventas_15m = ventas_qs.filter(fecha_hora__gte=hace_15_meses)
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
        for row in meses_agrupados:
            dt = row['mes_trunc']
            mes_label = f"{meses_nombres.get(dt.month, str(dt.month))} {dt.year}"
            row_ventas = row['ventas'] or Decimal('0')
            row_tickets = row['tickets'] or 0
            total_ventas += row_ventas
            total_tickets += row_tickets
            v_monto = float(row_ventas)
            # Margen estimado 46% aplicado sobre consumo neto sin IVA (excluyendo propinas e impuesto)
            ganancia = estimar_ganancia_neta_serie(row_ventas, row.get('propinas'), row.get('redondeos'))
            if venta_anterior and venta_anterior > 0:
                crecimiento = round(((v_monto - venta_anterior) / venta_anterior) * 100, 1)
            else:
                crecimiento = 0.0
            venta_anterior = v_monto

            filas_detalle.append({
                "mes": mes_label,
                "periodo": dt.strftime('%Y-%m'),
                "ventas": int(v_monto),
                "ganancia": int(ganancia),
                "margen": "46.0%",
                "crecimiento": f"{crecimiento:+.1f}%",
                "tickets": row_tickets
            })

    # Desglose contable real: separa venta neta sin IVA, IVA débito (19%) y propinas (Ley 20.918)
    desglose_tributario = calcular_desglose_tributario_ventas(ventas_periodo_qs)
    total_neto_sin_iva = int(desglose_tributario['total_neto_sin_iva'])
    total_iva_19 = int(desglose_tributario['total_iva_19'])
    total_propinas = int(desglose_tributario['total_propinas'])
    total_redondeo = int(desglose_tributario['total_redondeo'])
    ganancia_estimada = int(round(total_neto_sin_iva * 0.46))
    ticket_promedio = int(total_ventas / total_tickets) if total_tickets else 0

    # Medios de pago reales desde BD en el período consultado
    dict_metodos = dict(Venta.METODOS_PAGO)
    medios_pago = []
    if total_ventas > 0:
        mp_qs = ventas_periodo_qs.values('metodo_pago').annotate(total=Sum('total')).order_by('-total')
        for mp in mp_qs:
            tot_p = float(mp['total'])
            pct = round(tot_p / float(total_ventas) * 100, 1)
            medios_pago.append({
                "medio": dict_metodos.get(mp['metodo_pago'], mp['metodo_pago']),
                "monto": int(tot_p),
                "porcentaje": f"{pct}%"
            })
    else:
        for cod, nom in Venta.METODOS_PAGO:
            medios_pago.append({"medio": nom, "monto": 0, "porcentaje": "0%"})

    # Desglose por local real desde BD en el período consultado (agrupación en 1 consulta)
    totales_por_local = {}
    if total_ventas > 0:
        totales_por_local = {
            row['punto_venta_id']: row['tot'] or Decimal('0')
            for row in ventas_periodo_qs.values('punto_venta_id').annotate(tot=Sum('total'))
        }
    desglose_locales = []
    for loc in locales_qs:
        m_loc = totales_por_local.get(loc.id, Decimal('0'))
        pct_loc = round(float(m_loc) / float(total_ventas) * 100, 1) if total_ventas > 0 else 0.0
        desglose_locales.append({
            "local": loc.nombre,
            "monto": int(m_loc),
            "porcentaje": f"{pct_loc}%"
        })

    return {
        "tipo_rango": tipo_rango,
        "titulo_periodo": titulo_periodo,
        "nombre_local": nombre_local,
        "total_ventas": int(total_ventas),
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
    Si un texto comienza con =, +, -, @, \t, \r, antepone un apóstrofe para forzar interpretación como texto literal.
    """
    if isinstance(val, str) and val and val[0] in ('=', '+', '-', '@', '\t', '\r'):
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
    cell_title.value = "PARQUE SAFARI CHILE • REPORTE EJECUTIVO DE VENTAS"
    cell_title.font = font_title
    cell_title.fill = fill_red
    cell_title.alignment = Alignment(horizontal="center", vertical="center")

    # 2. METADATOS
    ws["A4"] = "Período Analizado:"
    ws["B4"] = datos["titulo_periodo"]
    ws["A5"] = "Punto de Venta:"
    ws["B5"] = datos["nombre_local"]
    ws["A6"] = "Desglose Tributario:"
    ws["B6"] = (
        f"Neto ${datos.get('total_neto_sin_iva', 0):,} | IVA 19% ${datos.get('total_iva_19', 0):,} | "
        f"Consumo ${datos['total_consumo']:,} | Propinas ${datos['total_propinas']:,}"
    ).replace(",", ".")
    ws["E4"] = "Fecha Emisión:"
    ws["F4"] = datos["fecha_emision"]
    ws["E5"] = "Sistema:"
    ws["F5"] = "Safari Pilar v2.0"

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
        ("Margen Estimado", datos["margen_promedio"], "F", "G"),
    ]
    for lbl, val, col1, col2 in kpis:
        cell_lbl = ws[f"{col1}7"]
        cell_val = ws[f"{col1}8"]
        if col1 != col2:
            ws.merge_cells(f"{col1}7:{col2}7")
            ws.merge_cells(f"{col1}8:{col2}8")
        cell_lbl.value = lbl
        cell_lbl.font = font_bold
        cell_lbl.fill = fill_cream
        cell_lbl.alignment = Alignment(horizontal="center")
        cell_val.value = val
        cell_val.font = font_kpi_num
        cell_val.fill = fill_cream
        cell_val.alignment = Alignment(horizontal="center")

    # 4. TABLA DETALLE SEGÚN RANGO
    start_row = 11
    ws[f"A{start_row}"] = "DETALLE DE OPERACIONES / HISTÓRICO"
    ws.merge_cells(f"A{start_row}:G{start_row}")
    ws[f"A{start_row}"].font = font_sub
    ws[f"A{start_row}"].fill = fill_gold
    ws[f"A{start_row}"].alignment = Alignment(horizontal="left", indent=1)

    start_row += 1
    if datos["tipo_rango"] == "15_meses":
        headers = ["Mes", "Período", "Ventas CLP", "Ganancia CLP", "Margen %", "Crecimiento", "Tickets"]
        for col_idx, h in enumerate(headers, start=1):
            c = ws.cell(row=start_row, column=col_idx, value=h)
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
            ws.cell(row=start_row, column=6, value=sanitizar_celda_excel(item["crecimiento"])).border = thin_border
            c_t = ws.cell(row=start_row, column=7, value=item["tickets"])
            c_t.number_format = '#,##0'
            c_t.border = thin_border

    elif datos["tipo_rango"] == "dia":
        headers = ["Código Venta", "Hora", "Local", "Cajero / Turno", "Medio de Pago", "Monto CLP", "Estado"]
        for col_idx, h in enumerate(headers, start=1):
            c = ws.cell(row=start_row, column=col_idx, value=h)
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
            ws.cell(row=start_row, column=7, value="COMPLETADA").border = thin_border

    else:  # semana o mes
        headers = ["Período / Subdivisión", "Local", "Tickets", "Ventas CLP", "Participación %", "", ""]
        for col_idx, h in enumerate(headers, start=1):
            c = ws.cell(row=start_row, column=col_idx, value=h)
            c.font = font_header
            c.fill = fill_red
            c.alignment = Alignment(horizontal="center")
            c.border = thin_border

        for item in datos["filas_detalle"]:
            start_row += 1
            nom = item.get("dia") or item.get("semana")
            ws.cell(row=start_row, column=1, value=sanitizar_celda_excel(nom)).border = thin_border
            ws.cell(row=start_row, column=2, value=sanitizar_celda_excel(item["local"])).border = thin_border
            c_t = ws.cell(row=start_row, column=3, value=item["tickets"])
            c_t.number_format = '#,##0'
            c_t.border = thin_border
            c_m = ws.cell(row=start_row, column=4, value=item["total"])
            c_m.number_format = '$#,##0'
            c_m.border = thin_border
            pct = f"{(item['total'] / max(1, datos['total_ventas']) * 100):.1f}%"
            ws.cell(row=start_row, column=5, value=pct).border = thin_border
            ws.cell(row=start_row, column=6, value="").border = thin_border
            ws.cell(row=start_row, column=7, value="").border = thin_border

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
    prop["A1"] = "Propinas · Ley 20.918"
    prop["A1"].font = font_title
    prop["A1"].fill = fill_red
    prop.row_dimensions[1].height = 32
    prop.merge_cells("A2:C2")
    prop["A2"] = sanitizar_celda_excel(f"{datos['titulo_periodo']} · {datos['nombre_local']}")
    prop["A2"].alignment = Alignment(wrap_text=True)
    prop.row_dimensions[2].height = 32
    for etiqueta, clave in (("Total Consumo", "total_consumo"), ("Total Propinas", "total_propinas"),
                            ("Redondeo", "total_redondeo"), ("Total Pagado", "total_ventas")):
        prop.append([etiqueta, None, datos[clave]])
    prop.append(["Tramo", "Tickets", "Propinas (CLP)"])
    for tramo in datos["desglose_propinas"]:
        prop.append([tramo["etiqueta"], tramo["cantidad"], tramo["monto"]])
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

    t_meta = doc.add_table(rows=9, cols=2)
    t_meta.alignment = WD_TABLE_ALIGNMENT.CENTER
    meta_rows = [
        ("Fecha y Hora de Emisión:", datos["fecha_emision"]),
        ("Punto Gastronómico:", datos["nombre_local"]),
        ("Total Ventas Recaudado:", f"${datos['total_ventas']:,} CLP".replace(",", ".")),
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
    p_det.add_run("4. DETALLE DE OPERACIONES / COMPARATIVA\n").bold = True
    p_det.runs[0].font.size = Pt(12)
    p_det.runs[0].font.color.rgb = RGBColor(139, 0, 0)

    if datos["tipo_rango"] == "15_meses":
        t_det = doc.add_table(rows=1, cols=5)
        t_det.alignment = WD_TABLE_ALIGNMENT.CENTER
        h_c = t_det.rows[0].cells
        h_c[0].paragraphs[0].add_run("Mes").bold = True
        h_c[1].paragraphs[0].add_run("Ventas CLP").bold = True
        h_c[2].paragraphs[0].add_run("Ganancia CLP").bold = True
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
        h_c[0].paragraphs[0].add_run("Identificador / Período").bold = True
        h_c[1].paragraphs[0].add_run("Local / Detalle").bold = True
        h_c[2].paragraphs[0].add_run("Información").bold = True
        h_c[3].paragraphs[0].add_run("Monto CLP").bold = True

        for it in datos["filas_detalle"]:
            r = t_det.add_row().cells
            ident = it.get("id") or it.get("dia") or it.get("semana") or "Item"
            r[0].paragraphs[0].add_run(ident)
            r[1].paragraphs[0].add_run(it.get("local", ""))
            extra = it.get("metodo") or f"{it.get('tickets', 0)} tickets"
            r[2].paragraphs[0].add_run(str(extra))
            monto_val = it.get("total", 0)
            r[3].paragraphs[0].add_run(f"${int(monto_val):,}".replace(",", "."))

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
                par.paragraph_format.space_before = Pt(4)
                par.paragraph_format.space_after = Pt(4)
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
