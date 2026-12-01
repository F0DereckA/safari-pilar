# -*- coding: utf-8 -*-
import matplotlib.pyplot as plt
import matplotlib.patches as patches
from matplotlib.patches import Ellipse

def draw_stick_figure(ax, x, y, label, scale=1.0, color='#334155'):
    head_radius = 0.42 * scale
    head = patches.Circle((x, y + 0.95 * scale), radius=head_radius, 
                          edgecolor=color, facecolor='#FFFFFF', linewidth=2.0, zorder=4)
    ax.add_patch(head)
    
    # Body
    ax.plot([x, x], [y + 0.53 * scale, y - 0.60 * scale], color=color, linewidth=2.0, zorder=3)
    
    # Arms
    ax.plot([x - 0.75 * scale, x + 0.75 * scale], [y + 0.1 * scale, y + 0.1 * scale], color=color, linewidth=2.0, zorder=3)
    
    # Legs
    ax.plot([x, x - 0.65 * scale], [y - 0.60 * scale, y - 1.55 * scale], color=color, linewidth=2.0, zorder=3)
    ax.plot([x, x + 0.65 * scale], [y - 0.60 * scale, y - 1.55 * scale], color=color, linewidth=2.0, zorder=3)
    
    # Label
    ax.text(x, y - 2.05 * scale, label, ha='center', va='top', fontsize=13, fontweight='bold', color=color, zorder=5)

def draw_use_case(ax, cx, cy, text, w=3.7, h=1.35, facecolor='#FFFFFF', edgecolor='#334155', text_color='#1E293B', fontsize=10.5):
    ellipse = Ellipse((cx, cy), width=w, height=h, facecolor=facecolor, edgecolor=edgecolor, linewidth=1.8, zorder=3)
    ax.add_patch(ellipse)
    ax.text(cx, cy, text, ha='center', va='center', fontsize=fontsize, color=text_color, zorder=4)

def draw_solid_line(ax, x1, y1, x2, y2, color='#475569'):
    ax.plot([x1, x2], [y1, y2], color=color, linewidth=1.5, zorder=2)

def draw_relation_arrow(ax, x1, y1, x2, y2, label, label_pos=0.5, color='#334155', offset_y=0.15, offset_x=0.0):
    ax.annotate('', xy=(x2, y2), xytext=(x1, y1),
                arrowprops=dict(arrowstyle="->", color=color, linestyle="--", linewidth=1.5),
                zorder=2)
    lx = x1 + (x2 - x1) * label_pos + offset_x
    ly = y1 + (y2 - y1) * label_pos + offset_y
    ax.text(lx, ly, label, ha='center', va='bottom', fontsize=8.5, fontstyle='italic', 
            color='#64748B', bbox=dict(boxstyle="square,pad=0.15", fc='#FFFFFF', ec="none"), zorder=5)

def generar_diagrama():
    fig, ax = plt.subplots(figsize=(26, 21), dpi=300)
    ax.set_xlim(-1, 24)
    ax.set_ylim(-6, 18)
    ax.axis('off')

    LINE_COLOR = '#475569'

    # =========================================================
    # 1. ACTOR ADMINISTRADOR (Izquierda Arriba)
    # =========================================================
    admin_x, admin_y = 5.3, 13.5
    draw_stick_figure(ax, admin_x, admin_y, "Administrador")
    
    cu_admin = [
        (1.9, 16.2, "Gestionar\nUsuarios y Roles"),
        (1.9, 14.4, "Administrar\nPuntos de Venta"),
        (1.9, 12.6, "Mantenedor de\nProductos y Precios"),
        (1.9, 10.8, "Consultar Reportes y\nCierre Diario")
    ]
    for cx, cy, txt in cu_admin:
        draw_use_case(ax, cx, cy, txt, w=3.7, h=1.35)
        draw_solid_line(ax, admin_x - 0.75, admin_y + 0.1, cx + 1.85, cy, color=LINE_COLOR)

    # =========================================================
    # 2. ACTOR CAJERO (Izquierda Centro)
    # =========================================================
    cajero_x, cajero_y = 5.8, 5.5
    draw_stick_figure(ax, cajero_x, cajero_y, "Cajero")

    # Iniciar Sesión (Y=12.2) y sus extends
    draw_use_case(ax, 10.4, 12.2, "Iniciar Sesión", w=3.6, h=1.35)
    draw_solid_line(ax, cajero_x + 0.75, cajero_y + 0.8, 10.4 - 1.8, 12.2, color=LINE_COLOR)
    
    draw_use_case(ax, 15.6, 13.5, "Apertura de Jornada", w=3.6, h=1.25)
    draw_use_case(ax, 15.6, 11.6, "Apertura de Caja", w=3.6, h=1.25)
    draw_relation_arrow(ax, 15.6 - 1.7, 13.5, 10.4 + 1.4, 12.5, "«extend»")
    draw_relation_arrow(ax, 15.6 - 1.7, 11.6, 10.4 + 1.6, 12.0, "«extend»")

    # Registrar Venta POS (Y=6.8) y sus includes / extends
    draw_use_case(ax, 10.4, 6.8, "Registrar Venta POS", w=3.8, h=1.45)
    draw_solid_line(ax, cajero_x + 0.75, cajero_y + 0.2, 10.4 - 1.8, 6.8, color=LINE_COLOR)

    draw_use_case(ax, 15.6, 9.6, "Validar Stock\ny Precio", w=3.5, h=1.25)
    draw_use_case(ax, 15.6, 7.8, "Emitir Comprobante\ny Tickets", w=3.7, h=1.3)
    draw_use_case(ax, 15.6, 5.9, "Aplicar Precio\nEspecial", w=3.5, h=1.25)
    draw_use_case(ax, 15.6, 4.1, "Asignar Mesa", w=3.5, h=1.25)

    draw_relation_arrow(ax, 10.4 + 1.6, 7.3, 15.6 - 1.6, 9.3, "«include»")
    draw_relation_arrow(ax, 10.4 + 1.8, 7.0, 15.6 - 1.7, 7.8, "«include»")
    draw_relation_arrow(ax, 15.6 - 1.6, 5.9, 10.4 + 1.8, 6.6, "«extend»")
    draw_relation_arrow(ax, 15.6 - 1.6, 4.3, 10.4 + 1.6, 6.3, "«extend»")

    # Gestionar Mesas (Y=1.8) y Reasignar Mesa
    draw_use_case(ax, 10.4, 1.8, "Gestionar Mesas", w=3.6, h=1.35)
    draw_solid_line(ax, cajero_x + 0.75, cajero_y - 0.7, 10.4 - 1.7, 1.9, color=LINE_COLOR)

    draw_use_case(ax, 15.6, 1.8, "Reasignar Mesa", w=3.5, h=1.25)
    draw_relation_arrow(ax, 15.6 - 1.6, 1.8, 10.4 + 1.7, 1.8, "«extend»")

    # =========================================================
    # 3. ACTOR MESERO (Derecha Arriba)
    # =========================================================
    mesero_x, mesero_y = 20.8, 11.0
    draw_stick_figure(ax, mesero_x, mesero_y, "Mesero")

    # Consultar Comandas (Y=15.8)
    draw_use_case(ax, 15.6, 15.8, "Consultar Comandas", w=3.6, h=1.35)
    draw_solid_line(ax, mesero_x - 0.75, mesero_y + 0.5, 15.6 + 1.7, 15.8, color=LINE_COLOR)

    # Conexión Mesero a Gestionar Mesas (pasa limpiamente por la derecha)
    ax.plot([mesero_x - 0.65, 18.8, 18.8, 10.4 + 1.6], 
            [mesero_y - 0.9, 6.0, 2.3, 1.8], 
            color=LINE_COLOR, linewidth=1.5, zorder=2)

    # =========================================================
    # 4. ACTOR COCINERO / BARRA (NUEVO - Derecha Abajo)
    # =========================================================
    kds_x, kds_y = 20.8, -1.2
    draw_stick_figure(ax, kds_x, kds_y, "Cocinero / Barra")

    # Casos de uso específicos de Producción KDS
    # Y = -0.5: Visualizar Comandas en KDS
    draw_use_case(ax, 15.6, -0.5, "Visualizar Comandas\nen KDS (Cocina/Barra)", w=3.9, h=1.35)
    
    # Y = -2.5: Gestionar Preparación
    draw_use_case(ax, 15.6, -2.5, "Gestionar Preparación\nde Pedidos", w=3.9, h=1.35)
    
    # Y = -4.5: Marcar Pedido Listo
    draw_use_case(ax, 15.6, -4.5, "Marcar Pedido Listo\ny Notificar", w=3.9, h=1.35)
    draw_relation_arrow(ax, 15.6, -3.8, 15.6, -3.2, "«include»", offset_x=0.45, offset_y=0.0)

    # Casos a la izquierda de KDS
    # Y = -0.5 en X=10.4: Controlar Stock
    draw_use_case(ax, 10.4, -0.5, "Controlar Stock y\nPlatos Agotados", w=3.7, h=1.35)
    
    # Y = -2.5 en X=10.4: Registrar Entrega
    draw_use_case(ax, 10.4, -2.5, "Registrar Entrega\ny Despacho", w=3.7, h=1.35)

    # Conexiones sólidas del actor Cocinero / Barra
    draw_solid_line(ax, kds_x - 0.75, kds_y + 0.3, 15.6 + 1.9, -0.5, color=LINE_COLOR)
    draw_solid_line(ax, kds_x - 0.75, kds_y - 0.4, 15.6 + 1.9, -2.5, color=LINE_COLOR)
    draw_solid_line(ax, kds_x - 0.75, kds_y - 1.1, 15.6 + 1.9, -4.5, color=LINE_COLOR)

    # Conectar Cocinero a Controlar Stock y Registrar Entrega por debajo
    ax.plot([kds_x - 0.75, 18.2, 10.4 + 1.8], [kds_y + 0.1, 0.4, -0.5], color=LINE_COLOR, linewidth=1.5, zorder=2)
    ax.plot([kds_x - 0.75, 18.5, 10.4 + 1.8], [kds_y - 0.8, -2.5, -2.5], color=LINE_COLOR, linewidth=1.5, zorder=2)

    # Flujo entre Emitir Tickets (Caja) y Visualizar Comandas (KDS)
    # Va por el lado derecho sin cruzar ningún óvalo:
    ax.annotate('', xy=(15.6 + 1.5, -0.1), xytext=(15.6 + 1.7, 7.3),
                arrowprops=dict(arrowstyle="->", color='#D97706', linestyle="--", linewidth=1.5,
                                connectionstyle="arc3,rad=-0.35"),
                zorder=2)
    ax.text(18.4, 3.6, "«despacho KDS»", ha='center', va='center', fontsize=9, fontstyle='italic', 
            color='#D97706', bbox=dict(boxstyle="square,pad=0.15", fc='#FFFFFF', ec="none"), zorder=5)

    # Enlace reactivo: Marcar Pedido Listo notifica al Mesero (curva por la derecha)
    ax.annotate('', xy=(mesero_x - 0.4, mesero_y - 1.5), xytext=(15.6 + 1.9, -4.5),
                arrowprops=dict(arrowstyle="->", color='#2563EB', linestyle="--", linewidth=1.5,
                                connectionstyle="arc3,rad=-0.25"),
                zorder=2)
    ax.text(19.8, 3.0, "«notifica listo»", ha='center', va='center', fontsize=9, fontstyle='italic', 
            color='#2563EB', bbox=dict(boxstyle="square,pad=0.15", fc='#FFFFFF', ec="none"), zorder=5)

    # Watermark discreto
    ax.text(22.8, -5.7, "Venta Safari • Proyecto Integrado", ha='right', va='bottom', fontsize=11, fontstyle='italic', color='#94A3B8')

    plt.tight_layout()
    out_png = r"C:\Users\pc\Desktop\safari Pilar\cosas para entregas futuras\evidencias_para_chatgpt\diagrama_casos_uso_completo_con_cocinero.png"
    plt.savefig(out_png, dpi=300, bbox_inches='tight', facecolor='#FFFFFF')
    print("Diagrama guardado exitosamente en:", out_png)

if __name__ == "__main__":
    generar_diagrama()
