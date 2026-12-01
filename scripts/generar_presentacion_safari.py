# -*- coding: utf-8 -*-
"""
Generador de Presentación PPTX Profesional para Proyecto Integrado — Safari Pilar
Cumple estrictamente con la pauta de INACAP y las instrucciones del usuario:
- Sin footers repetitivos innecesarios ("INACAP • Tecnologías de Información...").
- Diagrama de Casos de Uso completo incluyendo COCINERO / BARRA (KDS).
- Diagrama de Secuencia nítido y en alta resolución.
- Objetivos Específicos detallando explícitamente "A QUÉ AFECTA" cada uno.
- Formato panorámico 16:9 con diseño limpio, tarjetas ejecutivas y datos reales del proyecto.
"""

import os
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE

def generar_presentacion_mejorada():
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank_layout = prs.slide_layouts[6]

    # Paleta de Colores Corporativa
    ROJO_INACAP  = RGBColor(198, 40, 40)      # #C62828 (Rojo institucional)
    ROJO_ACCENTO = RGBColor(220, 38, 38)      # #DC2626
    AZUL_OSCURO  = RGBColor(15, 23, 42)       # #0F172A (Slate 900)
    AZUL_HEADER  = RGBColor(30, 41, 59)       # #1E293B
    GRIS_FONDO   = RGBColor(248, 250, 252)    # #F8FAFC
    BLANCO       = RGBColor(255, 255, 255)    # #FFFFFF
    TEXTO_OSCURO = RGBColor(30, 41, 59)       # #1E293B
    TEXTO_MUTED  = RGBColor(71, 85, 105)      # #475569
    GRIS_BORDE   = RGBColor(226, 232, 240)    # #E2E8F0
    VERDE_TAG    = RGBColor(16, 185, 129)     # #10B981

    # Rutas de imágenes
    base_img = r"C:\Users\pc\Desktop\safari Pilar\cosas para entregas futuras\evidencias_para_chatgpt"
    logo_path = os.path.join(base_img, "logo_inacap_portada.png")
    fig2_cu_path = os.path.join(base_img, "diagrama_casos_uso_completo_con_cocinero.png")
    fig3_sec_path = os.path.join(base_img, "fig3_uml_secuencia_pos_kds.png")

    img_ext = os.path.join(base_img, "extracted_images_inf2")
    img_admin = os.path.join(img_ext, "image15.png")
    img_mesero = os.path.join(base_img, "extracted_images", "image7.png")
    if not os.path.exists(img_mesero):
        img_mesero = os.path.join(img_ext, "image9.png")
    img_caja = os.path.join(img_ext, "image21.png")

    def aplicar_cabecera_limpia(slide, titulo, subtitulo=None):
        # Fondo limpio
        bg = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(13.333), Inches(7.5))
        bg.fill.solid()
        bg.fill.fore_color.rgb = GRIS_FONDO
        bg.line.fill.background()

        # Línea superior de acento rojo fino
        top_line = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(13.333), Inches(0.1))
        top_line.fill.solid()
        top_line.fill.fore_color.rgb = ROJO_INACAP
        top_line.line.fill.background()

        # Logo INACAP en la esquina superior derecha
        if os.path.exists(logo_path):
            slide.shapes.add_picture(logo_path, Inches(12.1), Inches(0.25), width=Inches(0.95))

        # Título y subtítulo
        tbox = slide.shapes.add_textbox(Inches(0.8), Inches(0.3), Inches(11.0), Inches(1.1))
        tf = tbox.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_top = tf.margin_right = tf.margin_bottom = 0

        p1 = tf.paragraphs[0]
        p1.text = titulo
        p1.font.size = Pt(25)
        p1.font.bold = True
        p1.font.name = "Calibri"
        p1.font.color.rgb = ROJO_INACAP

        if subtitulo:
            p2 = tf.add_paragraph()
            p2.text = subtitulo
            p2.font.size = Pt(12.5)
            p2.font.name = "Calibri"
            p2.font.color.rgb = TEXTO_MUTED

    # =========================================================================
    # DIAPOSITIVA 1: PORTADA PROFESIONAL
    # =========================================================================
    s1 = prs.slides.add_slide(blank_layout)
    bg1 = s1.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(13.333), Inches(7.5))
    bg1.fill.solid()
    bg1.fill.fore_color.rgb = BLANCO
    bg1.line.fill.background()

    # Barra lateral roja
    b_lat = s1.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(0.35), Inches(7.5))
    b_lat.fill.solid()
    b_lat.fill.fore_color.rgb = ROJO_INACAP
    b_lat.line.fill.background()

    # Logo INACAP
    if os.path.exists(logo_path):
        s1.shapes.add_picture(logo_path, Inches(1.0), Inches(0.8), width=Inches(1.8))

    # Título institucional
    ins_box = s1.shapes.add_textbox(Inches(3.1), Inches(0.95), Inches(9.2), Inches(0.8))
    itf = ins_box.text_frame
    itf.margin_left = itf.margin_top = itf.margin_right = itf.margin_bottom = 0
    ip1 = itf.paragraphs[0]
    ip1.text = "TECNOLOGÍAS DE INFORMACIÓN Y CIBERSEGURIDAD"
    ip1.font.size = Pt(13)
    ip1.font.bold = True
    ip1.font.name = "Calibri"
    ip1.font.color.rgb = ROJO_INACAP
    ip2 = itf.add_paragraph()
    ip2.text = "UNIVERSIDAD TECNOLÓGICA DE CHILE — INSTITUTO PROFESIONAL INACAP"
    ip2.font.size = Pt(11)
    ip2.font.name = "Calibri"
    ip2.font.color.rgb = RGBColor(100, 116, 139)

    # Bloque de Título Principal
    card_t = s1.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(1.0), Inches(2.0), Inches(11.3), Inches(1.85))
    card_t.fill.solid()
    card_t.fill.fore_color.rgb = GRIS_FONDO
    card_t.line.color.rgb = GRIS_BORDE
    ctf = card_t.text_frame
    ctf.vertical_anchor = MSO_ANCHOR.MIDDLE
    ctf.margin_left = Inches(0.5)

    cp1 = ctf.paragraphs[0]
    cp1.text = "VENTA SAFARI"
    cp1.font.size = Pt(36)
    cp1.font.bold = True
    cp1.font.name = "Calibri"
    cp1.font.color.rgb = ROJO_INACAP

    cp2 = ctf.add_paragraph()
    cp2.text = "Sistema Web de Gestión Gastronómica y Punto de Venta (POS) en Tiempo Real — Parque Safari"
    cp2.font.size = Pt(15.5)
    cp2.font.bold = True
    cp2.font.name = "Calibri"
    cp2.font.color.rgb = AZUL_OSCURO

    # Ficha Técnica
    card_f = s1.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(1.0), Inches(4.15), Inches(11.3), Inches(2.65))
    card_f.fill.solid()
    card_f.fill.fore_color.rgb = BLANCO
    card_f.line.color.rgb = GRIS_BORDE
    ftf = card_f.text_frame
    ftf.margin_left = Inches(0.5)
    ftf.margin_top = Inches(0.25)

    datos_portada = [
        ("NOMBRE DEL PROYECTO", "Venta Safari (Safari Pilar)"),
        ("INTEGRANTES", "Francis Alzate, Jorge González, Bastián Uribe"),
        ("CARRERA", "Analista Programador / Ingeniería en Informática"),
        ("ASIGNATURA", "Proyecto Integrado"),
        ("PROFESOR GUÍA", "Miguel Ángel López Jerez"),
        ("FECHA", "01 de diciembre de 2026"),
    ]
    for i, (k, v) in enumerate(datos_portada):
        p = ftf.paragraphs[0] if i == 0 else ftf.add_paragraph()
        r1 = p.add_run()
        r1.text = f"{k.ljust(24)}:  "
        r1.font.bold = True
        r1.font.size = Pt(12)
        r1.font.name = "Calibri"
        r1.font.color.rgb = ROJO_INACAP
        r2 = p.add_run()
        r2.text = v
        r2.font.size = Pt(12)
        r2.font.name = "Calibri"
        r2.font.color.rgb = TEXTO_OSCURO

    # =========================================================================
    # DIAPOSITIVA 2: TEMARIO
    # =========================================================================
    s2 = prs.slides.add_slide(blank_layout)
    aplicar_cabecera_limpia(s2, "Temario", "Contenidos de la presentación oficial")

    temario_items = [
        ("1", "Problemática", "Diagnóstico operacional, cuellos de botella y justificación en Parque Safari."),
        ("2", "Objetivo General", "Estructura formal de 4 componentes: ¿Qué?, ¿Cómo?, ¿Dónde? y ¿Para qué?"),
        ("3", "Objetivos Específicos", "5 metas técnicas medibles, detallando a qué área o proceso afecta cada una."),
        ("4", "Diagramas de Casos de Uso", "Interacción con los 4 actores del sistema: Admin, Cajero, Mesero y Cocinero/Barra."),
        ("5", "Diagrama de Secuencia", "Secuencia transaccional segura del flujo principal (POS, Mesero y KDS)."),
        ("6", "Programación Segura", "Mecanismos aplicados: Hashing PBKDF2, RBAC, .env, anti-SQLi/XSS, CSRF y ARCO."),
        ("7", "Presentación de Aplicación Web", "Demostración en vivo de los 3 módulos del sistema en producción."),
        ("8", "Conclusión", "Resultados obtenidos, verificación de calidad e impacto real en el negocio."),
    ]

    for idx, (num, tit, desc) in enumerate(temario_items):
        c = idx // 4
        r = idx % 4
        left = Inches(0.8) + c * Inches(6.0)
        top = Inches(1.6) + r * Inches(1.3)

        card = s2.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, Inches(5.7), Inches(1.15))
        card.fill.solid()
        card.fill.fore_color.rgb = BLANCO
        card.line.color.rgb = GRIS_BORDE
        ctf = card.text_frame
        ctf.margin_left = Inches(0.25)
        ctf.margin_top = Inches(0.12)
        ctf.margin_right = Inches(0.2)

        p = ctf.paragraphs[0]
        r1 = p.add_run()
        r1.text = f"{num}. {tit}  "
        r1.font.bold = True
        r1.font.size = Pt(13)
        r1.font.name = "Calibri"
        r1.font.color.rgb = ROJO_INACAP

        p2 = ctf.add_paragraph()
        r2 = p2.add_run()
        r2.text = desc
        r2.font.size = Pt(10.5)
        r2.font.name = "Calibri"
        r2.font.color.rgb = TEXTO_MUTED

    # =========================================================================
    # DIAPOSITIVA 3: PROBLEMÁTICA (CON DATOS REALES)
    # =========================================================================
    s3 = prs.slides.add_slide(blank_layout)
    aplicar_cabecera_limpia(s3, "Problemática", "Ineficiencia en el proceso de ventas gastronómicas de Parque Safari")

    # Caja izquierda: Contexto
    c_ctx = s3.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.8), Inches(1.6), Inches(3.6), Inches(5.2))
    c_ctx.fill.solid()
    c_ctx.fill.fore_color.rgb = BLANCO
    c_ctx.line.color.rgb = GRIS_BORDE
    ctf_ctx = c_ctx.text_frame
    ctf_ctx.margin_left = ctf_ctx.margin_right = Inches(0.25)
    ctf_ctx.margin_top = Inches(0.2)

    p = ctf_ctx.paragraphs[0]
    p.text = "Contexto en Parque Safari\n"
    p.font.bold = True
    p.font.size = Pt(14)
    p.font.color.rgb = ROJO_INACAP

    puntos_ctx = [
        "500 a 1.000 visitantes diarios en fines de semana y temporada alta.",
        "3 locales gastronómicos activos y distantes en el parque (Restaurante Central, Cafetería La Selva, Kiosco Oasis).",
        "Sistema anterior genérico: exceso de clics y pasos innecesarios por venta.",
        "Sin conexión en vivo entre Garzones, Cajas y Cocina/Barra."
    ]
    for pt in puntos_ctx:
        p_pt = ctf_ctx.add_paragraph()
        p_pt.text = f"• {pt}\n"
        p_pt.font.size = Pt(10.5)
        p_pt.font.name = "Calibri"
        p_pt.font.color.rgb = TEXTO_OSCURO

    # Tarjetas derechas: Causa, Efecto, Impacto
    filas_prob = [
        ("1. CAUSA: Sistema Genérico y Lento", [
            "Interfaz no táctil que requería múltiples pasos y menús desplegables para registrar un solo pedido.",
            "Toma de comandas manual en papel sin separación automática entre Cocina Caliente y Barra Fría."
        ], RGBColor(239, 68, 68)),
        ("2. EFECTO: Cuello de Botella en Horas Punta", [
            "Retrasos severos en caja, salón y preparación de alimentos durante horas de almuerzo.",
            "Pérdida habitual de notas y observaciones culinarias ('sin mayonesa', 'sin queso') y descontrol en mesas."
        ], RGBColor(245, 158, 11)),
        ("3. IMPACTO: Filas y Pérdida de Control Financiero", [
            "Filas extensas de visitantes, insatisfacción del cliente y rotación lenta de mesas.",
            "Descuadres diarios en arqueos de caja al aplicar manualmente la Ley N° 20.956 de redondeo y ausencia de métricas en vivo."
        ], ROJO_INACAP)
    ]

    for idx, (tit, bullets, col_dot) in enumerate(filas_prob):
        top_pos = Inches(1.6) + idx * Inches(1.75)
        card = s3.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(4.7), top_pos, Inches(7.8), Inches(1.6))
        card.fill.solid()
        card.fill.fore_color.rgb = BLANCO
        card.line.color.rgb = GRIS_BORDE
        ctf_row = card.text_frame
        ctf_row.margin_left = ctf_row.margin_right = Inches(0.25)
        ctf_row.margin_top = Inches(0.12)

        p = ctf_row.paragraphs[0]
        r1 = p.add_run()
        r1.text = tit
        r1.font.bold = True
        r1.font.size = Pt(12.5)
        r1.font.name = "Calibri"
        r1.font.color.rgb = col_dot

        for b in bullets:
            pb = ctf_row.add_paragraph()
            pb.text = f"• {b}"
            pb.font.size = Pt(10.5)
            pb.font.name = "Calibri"
            pb.font.color.rgb = TEXTO_MUTED

    # =========================================================================
    # DIAPOSITIVA 4: OBJETIVO GENERAL
    # =========================================================================
    s4 = prs.slides.add_slide(blank_layout)
    aplicar_cabecera_limpia(s4, "Objetivo General", "Estructura formal de 4 componentes esenciales")

    partes_og = [
        ("¿Qué se realizará?", "Desarrollar un sistema informático web transaccional de gestión gastronómica."),
        ("¿Cómo se realizará?", "Mediante la automatización de ventas táctiles, control de jornadas, cajas individuales, cuenta abierta en mesas y despacho de comandas en Django."),
        ("¿Dónde se aplicará?", "En los puntos de venta gastronómicos de Parque Safari Chile (Restaurante Central, Cafetería La Selva y Kiosco Oasis)."),
        ("¿Para qué se realizará?", "Para agilizar el proceso de venta, disminuir los tiempos de espera de los clientes y garantizar la cuadratura exacta de los ingresos."),
    ]

    for idx, (preg, resp) in enumerate(partes_og):
        top_pos = Inches(1.6) + idx * Inches(1.08)
        card = s4.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.8), top_pos, Inches(11.7), Inches(0.98))
        card.fill.solid()
        card.fill.fore_color.rgb = BLANCO
        card.line.color.rgb = GRIS_BORDE
        ctf = card.text_frame
        ctf.margin_left = ctf.margin_right = Inches(0.3)
        ctf.margin_top = Inches(0.12)

        p = ctf.paragraphs[0]
        r1 = p.add_run()
        r1.text = f"{preg}  "
        r1.font.bold = True
        r1.font.size = Pt(13)
        r1.font.name = "Calibri"
        r1.font.color.rgb = ROJO_INACAP

        r2 = p.add_run()
        r2.text = resp
        r2.font.size = Pt(11.5)
        r2.font.name = "Calibri"
        r2.font.color.rgb = TEXTO_OSCURO

    # Tarjeta destacada consolidada
    c_box = s4.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.8), Inches(6.05), Inches(11.7), Inches(0.95))
    c_box.fill.solid()
    c_box.fill.fore_color.rgb = AZUL_OSCURO
    c_box.line.fill.background()
    ctf2 = c_box.text_frame
    ctf2.vertical_anchor = MSO_ANCHOR.MIDDLE
    ctf2.margin_left = Inches(0.3)
    cp = ctf2.paragraphs[0]
    cr1 = cp.add_run()
    cr1.text = "DECLARACIÓN FORMAL CONSOLIDADA:\n"
    cr1.font.bold = True
    cr1.font.size = Pt(9.5)
    cr1.font.color.rgb = RGBColor(248, 113, 113)
    cr2 = cp.add_run()
    cr2.text = "“Desarrollar un sistema informático web de gestión gastronómica, mediante la automatización de las ventas táctiles, control de jornadas, cajas individuales, mesas y despacho de comandas en Django, en los puntos de atención de Parque Safari, para agilizar el proceso de venta, disminuir los tiempos de espera y mejorar la experiencia de los visitantes.”"
    cr2.font.italic = True
    cr2.font.size = Pt(10.5)
    cr2.font.color.rgb = BLANCO

    # =========================================================================
    # DIAPOSITIVA 5: OBJETIVOS ESPECÍFICOS (CON "A QUÉ AFECTA")
    # =========================================================================
    s5 = prs.slides.add_slide(blank_layout)
    aplicar_cabecera_limpia(s5, "Objetivos Específicos", "Estructura formal: Verbo Infinitivo + ¿Qué? + ¿Cómo? + ¿Para qué? + Impacto Operacional")

    objs_especificos = [
        ("1. Analizar", 
         "los procesos actuales de venta, cajas y pedidos, ", 
         "mediante entrevistas al personal y levantamiento de requerimientos funcionales en Scrum, ", 
         "para identificar problemáticas y establecer el alcance del sistema.",
         "Afecta a: Proceso inicial de atención, definición de alcance y mitigación temprana de riesgos de desarrollo."),
        
        ("2. Diseñar", 
         "la arquitectura del software y el modelo de datos relacional, ", 
         "mediante el paradigma 4+1 vistas en UML y normalización en Tercera Forma Normal (3FN), ", 
         "para asegurar la integridad referencial y trazabilidad de las operaciones.",
         "Afecta a: Rendimiento de consultas ORM, escalabilidad de base de datos y coherencia estructural."),
        
        ("3. Desarrollar", 
         "los módulos de usuarios por rol (RBAC), locales, jornada diaria y cajas individuales, ", 
         "mediante mantenedores CRUD y control de acceso estricto en Django, ", 
         "para centralizar y resguardar cada turno operativo.",
         "Afecta a: Seguridad de accesos, rendición individual de cuentas por cajero y separación contable."),
        
        ("4. Implementar", 
         "el módulo táctil de ventas POS, cuenta abierta en mesas y pantallas táctiles KDS, ", 
         "mediante separación automática de comandas hacia Cocina Caliente y Barra Fría, ", 
         "para reducir los pasos de venta y tiempos de preparación.",
         "Afecta a: Tiempos de espera de visitantes, erradicación de comandas perdidas y coordinación salón-cocina."),
        
        ("5. Validar", 
         "la seguridad, concurrencia, reportería y cuadratura de caja del sistema, ", 
         "mediante 55 pruebas automatizadas, controles OWASP Top 10 y arqueo ciego bajo la Ley N° 20.956, ", 
         "para garantizar estabilidad operativa y métricas financieras confiables.",
         "Afecta a: Cumplimiento tributario chileno, prevención de fraudes y disponibilidad en hora punta.")
    ]

    for idx, (verbo, que, como, para_que, afecta) in enumerate(objs_especificos):
        top_pos = Inches(1.5) + idx * Inches(1.1)
        card = s5.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.8), top_pos, Inches(11.7), Inches(1.02))
        card.fill.solid()
        card.fill.fore_color.rgb = BLANCO
        card.line.color.rgb = GRIS_BORDE
        ctf = card.text_frame
        ctf.margin_left = Inches(0.25)
        ctf.margin_top = Inches(0.08)
        ctf.margin_right = Inches(0.2)

        p = ctf.paragraphs[0]
        r1 = p.add_run()
        r1.text = f"{verbo} "
        r1.font.bold = True
        r1.font.size = Pt(11.5)
        r1.font.name = "Calibri"
        r1.font.color.rgb = ROJO_INACAP

        r2 = p.add_run()
        r2.text = f"{que}"
        r2.font.bold = True
        r2.font.size = Pt(10.5)
        r2.font.name = "Calibri"
        r2.font.color.rgb = AZUL_OSCURO

        r3 = p.add_run()
        r3.text = f"{como}"
        r3.font.size = Pt(10)
        r3.font.name = "Calibri"
        r3.font.color.rgb = TEXTO_MUTED

        r4 = p.add_run()
        r4.text = f"{para_que}"
        r4.font.size = Pt(10)
        r4.font.italic = True
        r4.font.name = "Calibri"
        r4.font.color.rgb = RGBColor(100, 116, 139)

        # Línea de "Afecta a" destacada
        p_afecta = ctf.add_paragraph()
        raf1 = p_afecta.add_run()
        raf1.text = "🎯 " + afecta
        raf1.font.bold = True
        raf1.font.size = Pt(9.5)
        raf1.font.name = "Calibri"
        raf1.font.color.rgb = RGBColor(180, 83, 9) # Ámbar oscuro

    # =========================================================================
    # DIAPOSITIVA 6: DIAGRAMAS DE CASOS DE USO (CON COCINERO / BARRA)
    # =========================================================================
    s6 = prs.slides.add_slide(blank_layout)
    aplicar_cabecera_limpia(s6, "Diagramas de Casos de Uso", "Interacción de los 4 actores del sistema bajo fronteras estrictas de control RBAC")

    # Imagen del diagrama con COCINERO / BARRA incluido en alta definición
    if os.path.exists(fig2_cu_path):
        s6.shapes.add_picture(fig2_cu_path, Inches(0.8), Inches(1.5), width=Inches(7.3))

    # Panel derecho con los 4 actores (incluyendo Cocinero / Barra)
    p_cu = s6.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(8.3), Inches(1.5), Inches(4.2), Inches(5.4))
    p_cu.fill.solid()
    p_cu.fill.fore_color.rgb = BLANCO
    p_cu.line.color.rgb = GRIS_BORDE
    cutf = p_cu.text_frame
    cutf.margin_left = cutf.margin_right = Inches(0.25)
    cutf.margin_top = Inches(0.2)

    p = cutf.paragraphs[0]
    p.text = "4 Actores y Fronteras RBAC"
    p.font.bold = True
    p.font.size = Pt(13)
    p.font.color.rgb = ROJO_INACAP

    roles_detalle = [
        ("👤 Administrador", [
            "Gestionar usuarios, roles y traslados de personal.",
            "Administrar locales, mesas, productos y menús.",
            "Consultar reportes consolidados y backup SHA-256."
        ], AZUL_OSCURO),
        ("👤 Cajero (POS)", [
            "Apertura de jornada y caja individual con fondo.",
            "Registrar ventas rápidas y cobro de mesas.",
            "Redondeo Ley N° 20.956 y arqueo ciego al cierre."
        ], RGBColor(37, 99, 235)),
        ("👤 Mesero / Garzón", [
            "Mapa semafórico de mesas y asignación ágil.",
            "Comandas por rondas con notas culinarias (RF12).",
            "Reasignación y traslado seguro de mesas (RF05)."
        ], RGBColor(5, 150, 105)),
        ("👤 Cocinero / Barra (KDS)", [
            "Cola en vivo de comandas pendientes por estación.",
            "Temporizador cromático y alerta sonora (880 Hz).",
            "Toggle de stock agotado y notificación de 'Listo'."
        ], ROJO_ACCENTO)
    ]

    for r_tit, bullets, col_tit in roles_detalle:
        pr = cutf.add_paragraph()
        pr.text = f"\n{r_tit}"
        pr.font.bold = True
        pr.font.size = Pt(10.5)
        pr.font.color.rgb = col_tit

        for b in bullets:
            pb = cutf.add_paragraph()
            pb.text = f"• {b}"
            pb.font.size = Pt(9.2)
            pb.font.color.rgb = TEXTO_MUTED

    # =========================================================================
    # DIAPOSITIVA 7: DIAGRAMA DE SECUENCIA
    # =========================================================================
    s7 = prs.slides.add_slide(blank_layout)
    aplicar_cabecera_limpia(s7, "Diagrama de Secuencia", "Proceso principal: Flujo transaccional seguro desde POS/Mesa hacia Producción KDS")

    if os.path.exists(fig3_sec_path):
        s7.shapes.add_picture(fig3_sec_path, Inches(0.8), Inches(1.5), width=Inches(7.3))

    p_sec = s7.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(8.3), Inches(1.5), Inches(4.2), Inches(5.4))
    p_sec.fill.solid()
    p_sec.fill.fore_color.rgb = BLANCO
    p_sec.line.color.rgb = GRIS_BORDE
    sectf = p_sec.text_frame
    sectf.margin_left = sectf.margin_right = Inches(0.25)
    sectf.margin_top = Inches(0.2)

    p = sectf.paragraphs[0]
    p.text = "4 Fases del Flujo Transaccional"
    p.font.bold = True
    p.font.size = Pt(13)
    p.font.color.rgb = ROJO_INACAP

    fases_sec = [
        ("1. Selección y Validación (1-5)", 
         "El operador elige productos (+/-) y notas culinarias. Django valida precios oficiales en BD en servidor."),
        ("2. Control de Mesa [alt] (6-10)", 
         "Verifica que la mesa esté libre o enlaza con su Cuenta Abierta activa sin duplicar comensales."),
        ("3. Transacción Atómica ACID (11-17)", 
         "transaction.atomic() + select_for_update(). Persiste Venta, Pedido y Detalles de forma atómica y bloquea mesa."),
        ("4. Despacho y KDS Delta (18-22)", 
         "Emisión independiente de Ticket Cocina y Ticket Barra (cero papel desperdiciado). Sincronización asíncrona KDS.")
    ]

    for f_tit, f_desc in fases_sec:
        pf = sectf.add_paragraph()
        r1 = pf.add_run()
        r1.text = f"\n{f_tit}\n"
        r1.font.bold = True
        r1.font.size = Pt(10.5)
        r1.font.color.rgb = AZUL_OSCURO

        r2 = pf.add_run()
        r2.text = f_desc
        r2.font.size = Pt(9.5)
        r2.font.color.rgb = TEXTO_MUTED

    # =========================================================================
    # DIAPOSITIVA 8: PROGRAMACIÓN SEGURA
    # =========================================================================
    s8 = prs.slides.add_slide(blank_layout)
    aplicar_cabecera_limpia(s8, "Programación Segura y Ciberseguridad", "Mecanismos técnicos aplicados a nivel de código fuente, librerías y base de datos")

    cards_seg = [
        ("1. Cifrado PBKDF2 y PIN POS", 
         "• Contraseñas hasheadas con PBKDF2-SHA256 (390.000 iteraciones).\n• Cero contraseñas en texto plano.\n• PIN operativo encriptado en pin_operativo_hash.\n• Bloqueo automático al 5° intento fallido (15 min)."),
        
        ("2. Decorador @requiere_rol y RLS", 
         "• Control de acceso basado en roles en servidor por cada vista.\n• Aislamiento estricto por local (validar_acceso_rls_local).\n• Bloquea manipulación de URLs y expulsa sesiones inactivas."),
        
        ("3. Variables de Entorno (.env)", 
         "• SECRET_KEY, SAFARI_PII_KEY y claves de BD en .env fuera de Git.\n• Producción con DEBUG=False y parada con ImproperlyConfigured.\n• Conexión forzada HTTPS / HSTS y cookies HttpOnly."),
        
        ("4. Anti-SQLi, XSS y CSRF", 
         "• Consultas 100% parametrizadas con el ORM de Django.\n• Sanitización de notas culinarias con limpiar_texto_seguro().\n• Token CsrfViewMiddleware obligatorio en cada mutación POST."),
        
        ("5. Transacciones Atómicas ACID", 
         "• transaction.atomic() + select_for_update() anti-carreras.\n• UniqueConstraint en (jornada, cajero) y tickets únicos.\n• Script anti_doble_envio.js para prevenir doble clic en POS."),
        
        ("6. Resguardo Fiscal y Ley ARCO", 
         "• models.PROTECT impide borrado de datos con ventas.\n• Portal /mi-privacidad/ con consentimientos HMAC-SHA256.\n• Purga programada de huellas IP/UA (30, 180 y 365 días).")
    ]

    for idx, (tit, desc) in enumerate(cards_seg):
        c = idx % 3
        r = idx // 3
        left = Inches(0.8) + c * Inches(4.0)
        top = Inches(1.6) + r * Inches(2.7)

        card = s8.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, Inches(3.75), Inches(2.45))
        card.fill.solid()
        card.fill.fore_color.rgb = BLANCO
        card.line.color.rgb = GRIS_BORDE
        ctf = card.text_frame
        ctf.margin_left = ctf.margin_right = Inches(0.2)
        ctf.margin_top = Inches(0.18)

        p = ctf.paragraphs[0]
        r1 = p.add_run()
        r1.text = tit + "\n\n"
        r1.font.bold = True
        r1.font.size = Pt(12)
        r1.font.name = "Calibri"
        r1.font.color.rgb = ROJO_INACAP

        r2 = p.add_run()
        r2.text = desc
        r2.font.size = Pt(10)
        r2.font.name = "Calibri"
        r2.font.color.rgb = TEXTO_MUTED

    # =========================================================================
    # DIAPOSITIVA 9: PRESENTACIÓN DE APLICACIÓN WEB (CON CAPTURAS NÍTIDAS)
    # =========================================================================
    s9 = prs.slides.add_slide(blank_layout)
    aplicar_cabecera_limpia(s9, "Presentación de Aplicación Web", "Demostración en vivo: 1. Mantenedores -> 2. Proceso Principal (Mesero, KDS y POS) -> 3. Reportes")

    # 3 Columnas con capturas reales nítidas
    anch_col = Inches(3.75)
    alt_img = Inches(2.3)

    modulos_demo = [
        ("1. Administración y Locales", img_admin, "Supervisión de los 3 locales en vivo, dotación activa, turnos y catálogo de productos con protección de baja lógica (ProtectedError)."),
        ("2. Salón de Mesas y Comandas", img_mesero, "Mapa semafórico interactivo (libres/ocupadas), Cuenta Abierta por rondas, notas de cocina (+/-) y reasignación atómica."),
        ("3. Monitor de Caja y Producción", img_caja, "Apertura con fondo inicial, monitor de comandas activas, tickets de Cocina/Barra y cuadratura ciega bajo Ley N° 20.956.")
    ]

    for idx, (tit, img_f, desc) in enumerate(modulos_demo):
        left_pos = Inches(0.8) + idx * Inches(4.0)

        # Tarjeta contenedor
        card = s9.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left_pos, Inches(1.5), anch_col, Inches(5.4))
        card.fill.solid()
        card.fill.fore_color.rgb = BLANCO
        card.line.color.rgb = GRIS_BORDE

        # Título módulo
        tbox = s9.shapes.add_textbox(left_pos + Inches(0.15), Inches(1.6), anch_col - Inches(0.3), Inches(0.5))
        tf = tbox.text_frame
        tf.margin_left = tf.margin_top = tf.margin_right = tf.margin_bottom = 0
        p = tf.paragraphs[0]
        p.text = tit
        p.font.bold = True
        p.font.size = Pt(12)
        p.font.color.rgb = ROJO_INACAP

        # Imagen
        if os.path.exists(img_f):
            s9.shapes.add_picture(img_f, left_pos + Inches(0.15), Inches(2.2), width=anch_col - Inches(0.3))

        # Texto explicativo abajo
        desc_box = s9.shapes.add_textbox(left_pos + Inches(0.15), Inches(4.8), anch_col - Inches(0.3), Inches(1.9))
        dtf = desc_box.text_frame
        dtf.word_wrap = True
        dtf.margin_left = dtf.margin_top = dtf.margin_right = dtf.margin_bottom = 0
        dp = dtf.paragraphs[0]
        dp.text = desc
        dp.font.size = Pt(9.5)
        dp.font.name = "Calibri"
        dp.font.color.rgb = TEXTO_MUTED

    # =========================================================================
    # DIAPOSITIVA 10: CONCLUSIÓN
    # =========================================================================
    s10 = prs.slides.add_slide(blank_layout)
    aplicar_cabecera_limpia(s10, "Conclusión y Resultados del Proyecto", "Síntesis del cumplimiento de objetivos, resultados empíricos e impacto en Parque Safari")

    # Columna izquierda: Cumplimiento y métricas
    c_izq = s10.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.8), Inches(1.6), Inches(5.7), Inches(5.3))
    c_izq.fill.solid()
    c_izq.fill.fore_color.rgb = BLANCO
    c_izq.line.color.rgb = GRIS_BORDE
    itf = c_izq.text_frame
    itf.margin_left = itf.margin_right = Inches(0.3)
    itf.margin_top = Inches(0.25)

    p = itf.paragraphs[0]
    p.text = "Cumplimiento de Objetivos y Calidad"
    p.font.bold = True
    p.font.size = Pt(13.5)
    p.font.color.rgb = ROJO_INACAP

    metricas_conclusion = [
        "100% de cumplimiento del Objetivo General y los 5 Objetivos Específicos.",
        "55 métodos de prueba automatizados ejecutados y aprobados (100% OK).",
        "0 incidencias en verificación estática de Django (python manage.py check).",
        "26 modelos normalizados en 3FN y script DDL físico completo de 28 tablas.",
        "Catálogo técnico exhaustivo de las 65 funciones de views.py documentadas.",
        "Sistema en producción Cloud HTTPS activo en PythonAnywhere."
    ]
    for m in metricas_conclusion:
        pm = itf.add_paragraph()
        pm.text = f"✔  {m}\n"
        pm.font.size = Pt(10.5)
        pm.font.name = "Calibri"
        pm.font.color.rgb = TEXTO_OSCURO

    # Columna derecha: Impacto en el negocio
    c_der = s10.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(6.8), Inches(1.6), Inches(5.7), Inches(5.3))
    c_der.fill.solid()
    c_der.fill.fore_color.rgb = BLANCO
    c_der.line.color.rgb = GRIS_BORDE
    dtf = c_der.text_frame
    dtf.margin_left = dtf.margin_right = Inches(0.3)
    dtf.margin_top = Inches(0.25)

    p2 = dtf.paragraphs[0]
    p2.text = "Resolución de la Problemática e Impacto"
    p2.font.bold = True
    p2.font.size = Pt(13.5)
    p2.font.color.rgb = AZUL_OSCURO

    impactos = [
        ("Menos pasos por venta", "Reducción directa de tiempos de atención y filas extensas en horas punta."),
        ("Conexión en vivo Mesero <-> KDS", "Sincronización instantánea de comandas hacia Cocina Caliente y Barra Fría sin notas perdidas."),
        ("Cero desperdicio de papel térmico", "Supresión de tickets vacíos mediante filtrado inteligente por estación operativa."),
        ("Cuadratura exacta por cajero", "Arqueo ciego automatizado con la Ley N° 20.956 y resguardo fiscal de ventas con models.PROTECT."),
        ("Métricas y toma de decisiones", "Dashboard analítico en tiempo real y exportación de reportes limpios a Excel y Word.")
    ]
    for tit_imp, desc_imp in impactos:
        pi = dtf.add_paragraph()
        r1 = pi.add_run()
        r1.text = f"🚀 {tit_imp}: "
        r1.font.bold = True
        r1.font.size = Pt(10.5)
        r1.font.color.rgb = ROJO_ACCENTO
        r2 = pi.add_run()
        r2.text = f"{desc_imp}\n"
        r2.font.size = Pt(10)
        r2.font.color.rgb = TEXTO_MUTED

    # =========================================================================
    # DIAPOSITIVA 11: FIN DE LA PRESENTACIÓN
    # =========================================================================
    s11 = prs.slides.add_slide(blank_layout)
    bg11 = s11.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(13.333), Inches(7.5))
    bg11.fill.solid()
    bg11.fill.fore_color.rgb = BLANCO
    bg11.line.fill.background()

    top_line11 = s11.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(13.333), Inches(0.15))
    top_line11.fill.solid()
    top_line11.fill.fore_color.rgb = ROJO_INACAP
    top_line11.line.fill.background()

    if os.path.exists(logo_path):
        s11.shapes.add_picture(logo_path, Inches(1.0), Inches(0.8), width=Inches(1.8))

    # Título central
    end_box = s11.shapes.add_textbox(Inches(1.0), Inches(2.0), Inches(11.3), Inches(1.8))
    etf = end_box.text_frame
    ep1 = etf.paragraphs[0]
    er1 = ep1.add_run()
    er1.text = "¡Muchas Gracias por su Atención!"
    er1.font.bold = True
    er1.font.size = Pt(36)
    er1.font.name = "Calibri"
    er1.font.color.rgb = ROJO_INACAP

    ep2 = etf.add_paragraph()
    er2 = ep2.add_run()
    er2.text = "Espacio para Preguntas, Consultas y Retroalimentación Docente"
    er2.font.size = Pt(17)
    er2.font.bold = True
    er2.font.name = "Calibri"
    er2.font.color.rgb = AZUL_OSCURO

    # Tarjeta de enlaces
    c_links = s11.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(1.0), Inches(4.2), Inches(11.3), Inches(2.6))
    c_links.fill.solid()
    c_links.fill.fore_color.rgb = GRIS_FONDO
    c_links.line.color.rgb = GRIS_BORDE
    ltf = c_links.text_frame
    ltf.margin_left = Inches(0.4)
    ltf.margin_top = Inches(0.2)

    lp = ltf.paragraphs[0]
    lp.text = "Ficha de Enlaces y Recursos Oficiales del Proyecto"
    lp.font.bold = True
    lp.font.size = Pt(13)
    lp.font.color.rgb = ROJO_INACAP

    recursos = [
        ("Servidor Web en Producción (Cloud HTTPS)", "https://f0dereck.pythonanywhere.com/"),
        ("Repositorio Oficial en GitHub", "https://github.com/F0DereckA/safari-pilar"),
        ("Proyecto y Backlog en Azure DevOps", "https://dev.azure.com/FUNDACION-JALD/SAFARI"),
        ("Video Oficial de Defensa Técnica", "https://drive.google.com/file/d/18ujMb3HSJuzu7oLgS_IfA9A2rV1UC_GA/view?usp=drivesdk")
    ]
    for l_tit, l_url in recursos:
        p_l = ltf.add_paragraph()
        r1 = p_l.add_run()
        r1.text = f"• {l_tit}:  "
        r1.font.bold = True
        r1.font.size = Pt(10.5)
        r1.font.name = "Calibri"
        r1.font.color.rgb = AZUL_OSCURO

        r2 = p_l.add_run()
        r2.text = l_url
        r2.font.size = Pt(10.5)
        r2.font.name = "Calibri"
        r2.font.color.rgb = RGBColor(37, 99, 235)

    # Integrantes abajo
    p_int = ltf.add_paragraph()
    r_int = p_int.add_run()
    r_int.text = "\nEquipo: Francis Alzate • Jorge González • Bastián Uribe"
    r_int.font.bold = True
    r_int.font.size = Pt(11)
    r_int.font.color.rgb = TEXTO_MUTED

    # Guardar
    out1 = r"C:\Users\pc\Desktop\safari Pilar\Safari_Pilar_Presentacion_Final.pptx"
    out2 = r"C:\Users\pc\Desktop\para hacer informe 4 grande\Safari_Pilar_Presentacion_Final.pptx"
    prs.save(out1)
    prs.save(out2)
    print(f"PPTX mejorado guardado exitosamente en:\n1. {out1}\n2. {out2}")

if __name__ == "__main__":
    generar_presentacion_mejorada()
