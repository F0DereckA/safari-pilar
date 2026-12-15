import datetime
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from django.utils import timezone
from django.db import models
from django.db.models import Q
from django.contrib.auth.models import User

# ==============================================================================
# 1. PERFIL DE EMPLEADO Y ROLES (RF01 - Autenticación y Perfiles)
# ==============================================================================
class PerfilEmpleado(models.Model):
    """Extensión de User para roles oficiales del Proyecto Integrado (Administrador, Cajero, Mesero, Cocinero, Barra)"""
    ROLES = [
        ('ADMINISTRADOR', 'Administrador'),
        ('CAJERO', 'Cajero'),
        ('MESERO', 'Mesero'),
        ('COCINERO', 'Cocinero'),
        ('BARRA', 'Puesto de Barra'),
    ]
    usuario = models.OneToOneField(User, on_delete=models.CASCADE, related_name='perfil')
    rol = models.CharField(max_length=20, choices=ROLES, default='CAJERO')
    rut = models.CharField(max_length=12, blank=True, null=True, help_text="Formato: 12.345.678-9")
    telefono = models.CharField(max_length=20, blank=True, null=True)
    punto_venta_actual = models.ForeignKey(
        'PuntoVenta',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='empleados_asignados',
        help_text="Punto de venta o local actual asignado (solo uno por trabajador)"
    )
    activo = models.BooleanField(default=True)
    # Seguridad de Contrasenas y Defensa contra Fuerza Bruta (ISO/IEC 27400 y Tarea 1)
    fecha_cambio_clave = models.DateTimeField(default=timezone.now, help_text="Fecha de ultima actualizacion de contrasena")
    dias_expiracion_clave = models.PositiveIntegerField(default=180, help_text="Vigencia maxima de clave en dias (180 dias = 6 meses)")
    debe_cambiar_clave = models.BooleanField(default=True, help_text="Exige cambio forzoso de contrasena en primer ingreso")
    intentos_fallidos = models.PositiveIntegerField(default=0, help_text="Contador de intentos fallidos consecutivos")
    bloqueado_hasta = models.DateTimeField(null=True, blank=True, help_text="Fecha y hora hasta cuando el acceso esta bloqueado")
    pin_operativo_hash = models.CharField(
        max_length=128,
        blank=True,
        default='',
        help_text="Hash PBKDF2/Argon2 del PIN numérico rápido para desbloqueo de terminal POS"
    )

    def set_pin_operativo(self, raw_pin):
        """Almacena el PIN de desbloqueo rápido únicamente cifrado/hasheado."""
        from django.contrib.auth.hashers import make_password
        self.pin_operativo_hash = make_password(str(raw_pin).strip())
        self.save(update_fields=['pin_operativo_hash'])

    def check_pin_operativo(self, raw_pin):
        """Valida un PIN numérico ingresado contra su hash almacenado en BD."""
        from django.contrib.auth.hashers import check_password
        if not self.pin_operativo_hash or not raw_pin:
            return False
        return check_password(str(raw_pin).strip(), self.pin_operativo_hash)

    def clave_expirada(self):
        """Verifica si han transcurrido 6 meses (180 dias) desde el ultimo cambio de contrasena"""
        if not self.fecha_cambio_clave:
            return False
        return (timezone.now() - self.fecha_cambio_clave).days >= self.dias_expiracion_clave

    def esta_bloqueado(self):
        """Determina si la cuenta esta temporalmente bloqueada por acumulacion de intentos fallidos"""
        if self.bloqueado_hasta and self.bloqueado_hasta > timezone.now():
            return True
        return False

    def registrar_intento_fallido(self, max_intentos=5, minutos_bloqueo=15):
        """Registra un intento fallido y bloquea la cuenta si supera el umbral"""
        self.intentos_fallidos += 1
        if self.intentos_fallidos >= max_intentos:
            self.bloqueado_hasta = timezone.now() + timedelta(minutes=minutos_bloqueo)
            self.intentos_fallidos = 0
        self.save(update_fields=['intentos_fallidos', 'bloqueado_hasta'])

    def limpiar_intentos_fallidos(self):
        """Restaura los intentos fallidos tras un login exitoso"""
        if self.intentos_fallidos > 0 or self.bloqueado_hasta is not None:
            self.intentos_fallidos = 0
            self.bloqueado_hasta = None
            self.save(update_fields=['intentos_fallidos', 'bloqueado_hasta'])

    def total_fiado_pendiente(self):
        """Calcula el total acumulado de FIADO pendiente de descuento por planilla (RF10.3)"""
        if getattr(self, '_fiado_pendiente_cache', None) is not None:
            return self._fiado_pendiente_cache
        from django.db.models import Sum
        from decimal import Decimal, ROUND_HALF_UP
        res = self.usuario.consumos_internos.filter(
            estado='REGISTRADO',
            tipo_consumo='FIADO',
        ).aggregate(total=Sum('total'))['total']
        return res or Decimal('0.00')

    def consentimiento_vigente(self):
        """Retorna el último consentimiento válido de privacidad/términos registrado para el usuario."""
        from ventas.security import VERSION_POLITICA_ACTUAL, VERSION_TERMINOS_ACTUAL
        return self.usuario.consentimientos.filter(
            acepto_privacidad=True,
            acepto_terminos=True,
            version_politica=VERSION_POLITICA_ACTUAL,
            version_terminos=VERSION_TERMINOS_ACTUAL,
        ).order_by('-aceptado_en').first()

    def datos_minimizados_resumen(self):
        """Devuelve una vista enmascarada de datos personales para paneles administrativos."""
        from ventas.security import enmascarar_email, enmascarar_rut
        return {
            'username': self.usuario.username,
            'nombre_completo': self.usuario.get_full_name() or self.usuario.username,
            'rut_enmascarado': enmascarar_rut(self.rut),
            'email_enmascarado': enmascarar_email(self.usuario.email),
            'tiene_telefono': bool(self.telefono),
        }

    def __str__(self):
        nombre = self.usuario.get_full_name() or self.usuario.username
        local = f" - {self.punto_venta_actual.nombre}" if self.punto_venta_actual else " (Sin Local)"
        return f"{nombre} ({self.get_rol_display()}){local}"

    class Meta:
        verbose_name = "Perfil de Empleado"
        verbose_name_plural = "Perfiles de Empleados"


# ==============================================================================
# 2. JORNADA Y OPERACIÓN DIARIA (RF02 - Apertura/Cierre de Jornada)
# ==============================================================================
class Jornada(models.Model):
    """Representa el ciclo diario del parque; permite que el primer cajero o administrador abra la jornada"""
    ESTADOS = [
        ('ABIERTA', 'Abierta'),
        ('CERRADA', 'Cerrada'),
    ]
    fecha = models.DateField(default=timezone.localdate)
    fecha_hora_apertura = models.DateTimeField(auto_now_add=True)
    fecha_hora_cierre = models.DateTimeField(null=True, blank=True)
    estado = models.CharField(max_length=15, choices=ESTADOS, default='ABIERTA')
    usuario_apertura = models.ForeignKey(User, on_delete=models.PROTECT, related_name='jornadas_abiertas')
    usuario_cierre = models.ForeignKey(User, on_delete=models.PROTECT, related_name='jornadas_cerradas', null=True, blank=True)
    observaciones = models.TextField(blank=True, null=True)

    def __str__(self):
        return f"Jornada #{self.id} ({self.fecha}) - {self.get_estado_display()}"

    class Meta:
        verbose_name = "Jornada"
        verbose_name_plural = "Jornadas"
        ordering = ['-fecha_hora_apertura']
        constraints = [
            models.UniqueConstraint(
                fields=['fecha'],
                condition=Q(estado='ABIERTA'),
                name='uniq_jornada_abierta_por_fecha',
            ),
        ]
        indexes = [
            models.Index(fields=['estado', 'fecha']),
        ]


# ==============================================================================
# 3. PUNTOS DE VENTA (RF03 - Locales / Restaurantes / Barras)
# ==============================================================================
class PuntoVenta(models.Model):
    """Locales o puntos de venta físicos dentro del parque (genérico, sin límite fijo de registros)"""
    nombre = models.CharField(max_length=100, unique=True)
    tipo = models.CharField(max_length=50, blank=True, null=True, help_text="Ej: Restaurante, Cafetería, Kiosco")
    descripcion = models.TextField(blank=True, null=True)
    icono = models.CharField(max_length=50, default='bi-shop', blank=True, help_text="Ícono Bootstrap")
    color = models.CharField(max_length=20, default='#c62828', blank=True, help_text="Color distintivo hex")
    activo = models.BooleanField(default=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    def tiene_cajas_abiertas(self):
        """Indica si el local tiene alguna caja operativa en estado ABIERTA (RF14)"""
        return self.cajas.filter(estado='ABIERTA').exists()

    def tiene_ventas_abiertas(self):
        """Indica si el local tiene alguna comanda o cuenta en salón en estado ABIERTA (RF14)"""
        return self.ventas.filter(estado='ABIERTA').exists()

    def tiene_historial_operativo(self):
        """Indica si el local tiene transacciones históricas que exigen soft-delete para auditoría (RF14)"""
        return (
            self.ventas.exists() or
            self.cajas.exists() or
            self.consumos_internos.exists() or
            self.mesas.filter(ventas__isnull=False).exists()
        )

    def get_productos_disponibles(self):
        """
        Retorna el QuerySet de productos activos habilitados para este punto de venta (RF15),
        combinando los asignados directamente y los presentes en sus menús activos.
        """
        from django.db.models import Q
        ProductoModel = self.productos_disponibles.model
        return ProductoModel.objects.exclude(pk__in=self.productos_pausados_kds()).filter(
            activo=True
        ).filter(
            Q(puntos_venta=self) | Q(menus__punto_venta=self, menus__activo=True)
        ).distinct()

    def productos_pausados_kds(self):
        return Producto.objects.filter(menus__punto_venta=self, menus__activo=False, menus__nombre=Menu.PAUSA_KDS).values_list('pk', flat=True)

    def __str__(self):
        return self.nombre

    class Meta:
        verbose_name = "Punto de Venta"
        verbose_name_plural = "Puntos de Venta"
        ordering = ['nombre']


# ==============================================================================
# 4. CAJAS POR TURNO (RF04 - Apertura y Cuadre de Caja Individual)
# ==============================================================================
class Caja(models.Model):
    """Caja individual asociada a un cajero, a un punto de venta y a una jornada operativa"""
    ESTADOS = [
        ('ABIERTA', 'Abierta'),
        ('CERRADA', 'Cerrada'),
    ]
    nombre = models.CharField(max_length=50, help_text="Ej: Caja 1, Terminal Mostrador")
    punto_venta = models.ForeignKey(PuntoVenta, on_delete=models.PROTECT, related_name='cajas')
    jornada = models.ForeignKey(Jornada, on_delete=models.PROTECT, related_name='cajas')
    cajero = models.ForeignKey(User, on_delete=models.PROTECT, related_name='cajas_asignadas')
    monto_apertura = models.DecimalField(max_digits=10, decimal_places=2, default=0, help_text="Fondo inicial de sencillo")
    monto_cierre = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    fecha_hora_apertura = models.DateTimeField(auto_now_add=True)
    fecha_hora_cierre = models.DateTimeField(null=True, blank=True)
    estado = models.CharField(max_length=15, choices=ESTADOS, default='ABIERTA')
    observaciones = models.TextField(blank=True, null=True)

    # ==========================================================================
    # Subproceso de Cuadratura y Arqueo por Denominación (Semana 12 / Ley 20.956)
    # ==========================================================================
    billetes_20000 = models.PositiveIntegerField(default=0, help_text="Billetes $20.000")
    billetes_10000 = models.PositiveIntegerField(default=0, help_text="Billetes $10.000")
    billetes_5000 = models.PositiveIntegerField(default=0, help_text="Billetes $5.000")
    billetes_2000 = models.PositiveIntegerField(default=0, help_text="Billetes $2.000")
    billetes_1000 = models.PositiveIntegerField(default=0, help_text="Billetes $1.000")

    monedas_500 = models.PositiveIntegerField(default=0, help_text="Monedas $500")
    monedas_100 = models.PositiveIntegerField(default=0, help_text="Monedas $100")
    monedas_50 = models.PositiveIntegerField(default=0, help_text="Monedas $50")
    monedas_10 = models.PositiveIntegerField(default=0, help_text="Monedas $10")
    monedas_5 = models.PositiveIntegerField(default=0, help_text="Monedas $5 (Pauta / Ley 20.956)")
    monedas_1 = models.PositiveIntegerField(default=0, help_text="Monedas $1 (Pauta / Ley 20.956)")

    total_efectivo_declarado = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_efectivo_esperado = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    diferencia_cuadre = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    ESTADOS_CUADRE = [
        ('PENDIENTE', 'Pendiente de Cierre'),
        ('CUADRADA', 'Cuadrada Exacta'),
        ('SOBRANTE', 'Sobrante en Caja'),
        ('FALTANTE', 'Faltante en Caja'),
    ]
    estado_cuadre = models.CharField(max_length=20, choices=ESTADOS_CUADRE, default='PENDIENTE')

    def calcular_total_arqueo(self):
        """Calcula el total físico contado por el cajero"""
        return (
            self.billetes_20000 * 20000 +
            self.billetes_10000 * 10000 +
            self.billetes_5000 * 5000 +
            self.billetes_2000 * 2000 +
            self.billetes_1000 * 1000 +
            self.monedas_500 * 500 +
            self.monedas_100 * 100 +
            self.monedas_50 * 50 +
            self.monedas_10 * 10 +
            self.monedas_5 * 5 +
            self.monedas_1 * 1
        )

    def __str__(self):
        return f"{self.nombre} - {self.punto_venta.nombre} [{self.get_estado_display()}]"

    class Meta:
        verbose_name = "Caja"
        verbose_name_plural = "Cajas"
        ordering = ['-fecha_hora_apertura']
        constraints = [
            models.UniqueConstraint(fields=['jornada', 'cajero'], name='unique_caja_por_cajero_jornada')
        ]
        indexes = [
            models.Index(fields=['punto_venta', 'estado']),
            models.Index(fields=['jornada', 'estado']),
        ]


# ==============================================================================
# 5. CATEGORÍAS GASTRONÓMICAS
# ==============================================================================
class Categoria(models.Model):
    """Categorías de productos (Comida Preparada, Comida por Cocinar, Bebidas Envasadas, Cafetería)"""
    DESTINOS = [
        ('COCINA', 'Cocina Caliente / Elaboración'),
        ('BARRA', 'Barra / Cafetería / Snacks'),
    ]
    nombre = models.CharField(max_length=100, unique=True)
    descripcion = models.TextField(blank=True, null=True)
    destino_defecto = models.CharField(max_length=20, choices=DESTINOS, default='COCINA', help_text="Destino operativo por defecto para productos de esta categoría (RF08)")
    activo = models.BooleanField(default=True)

    def __str__(self):
        return self.nombre

    class Meta:
        verbose_name = "Categoría"
        verbose_name_plural = "Categorías"
        ordering = ['nombre']


# ==============================================================================
# 6. PRODUCTOS GASTRONÓMICOS
# ==============================================================================
class Producto(models.Model):
    """Alimentos y bebidas disponibles en el parque con precio base, disponibilidad por local y motor de promociones por volumen"""
    TIPOS_OFERTA = [
        ('NINGUNA', 'Sin Oferta'),
        ('3X2', 'Lleva 3 y Paga 2 (3x2)'),
        ('2X1', 'Lleva 2 y Paga 1 (2x1)'),
        ('SEGUNDA_1', 'Segunda Unidad a Precio Especial ($1, $5, $500, etc.)'),
        ('SEGUNDA_PCT', 'Segunda Unidad con % de Descuento (ej. 2da al 50%)'),
        ('LLEVA_2_POR', 'Pack Lleva 2 por Precio Total Fijo (ej. 2 por $12.000)'),
        ('CANTIDAD_MINIMA', 'Precio Rebajado por Volumen (desde X unidades)'),
        ('PRECIO_FIJO', 'Precio de Oferta Fijo'),
        ('DESCUENTO_PCT', 'Descuento Porcentual'),
    ]

    nombre = models.CharField(max_length=150)
    categoria = models.ForeignKey(Categoria, on_delete=models.PROTECT, related_name='productos')
    precio_base = models.DecimalField(max_digits=10, decimal_places=2)
    descripcion = models.TextField(blank=True, null=True)
    puntos_venta = models.ManyToManyField(PuntoVenta, blank=True, related_name='productos_disponibles')
    activo = models.BooleanField(default=True, db_index=True)
    en_oferta = models.BooleanField(default=False, help_text="Indica si el producto tiene promoción u oferta activa")
    tipo_oferta = models.CharField(max_length=20, choices=TIPOS_OFERTA, default='NINGUNA', help_text="Tipo de promoción (3x2, 2da a $1 peso, etc.)")
    precio_oferta = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, help_text="Precio promocional fijo o precio de la 2da unidad (ej. $1, $5, $500)")
    descuento_pct = models.DecimalField(max_digits=5, decimal_places=2, default=0, help_text="Porcentaje de descuento para tipo DESCUENTO_PCT")
    descripcion_oferta = models.CharField(max_length=120, blank=True, null=True, help_text="Etiqueta visible: Ej: ¡Lleva 3 y paga 2!, ¡Segunda hamburguesa a $1!")
    limite_oferta_por_ticket = models.PositiveIntegerField(default=0, help_text="Límite de unidades en promoción por comanda (0 = sin límite)")
    cantidad_minima_oferta = models.PositiveIntegerField(default=2, help_text="Cantidad mínima requerida para activar la oferta de volumen (ej. 2 unidades)")
    destino_operativo = models.CharField(
        max_length=20,
        choices=[
            ('COCINA', 'Cocina Caliente / Elaboración'),
            ('BARRA', 'Barra / Cafetería / Bebidas / Snacks'),
            ('COMPROBANTE', 'Solo Comprobante'),
        ],
        default='COCINA',
        help_text="Destino operativo del producto para despacho y tickets de comanda (RF08.1)"
    )
    creado_en = models.DateTimeField(auto_now_add=True)

    def get_destino_operativo(self):
        """Determina el destino operativo real gobernado por la BD (RF08.1)"""
        nom = (self.nombre or '').lower()
        if any(k in nom for k in ['coca', 'sprite', 'fanta', 'bebida', 'jugo', 'café', 'cafe', 'té', 'infus', 'agua', 'moka', 'espresso', 'cappuccino', 'croissant', 'torta', 'snack']):
            return 'BARRA'
        if self.destino_operativo and self.destino_operativo in ['COCINA', 'BARRA']:
            return self.destino_operativo
        if self.categoria and hasattr(self.categoria, 'destino_defecto') and self.categoria.destino_defecto:
            return self.categoria.destino_defecto
        cat_nom = (self.categoria.nombre if self.categoria else '').lower()
        if any(k in cat_nom for k in ['cafeter', 'barra', 'jugo', 'bebida', 'snack', 'envasada']):
            return 'BARRA'
        return 'COCINA'

    def esta_disponible_en(self, punto_venta):
        """
        Indica si el producto está activo y habilitado para comercialización
        en el punto de venta especificado (RF15).
        """
        if not self.activo:
            return False
        if not punto_venta:
            return True
        return punto_venta.get_productos_disponibles().filter(pk=self.pk).exists()

    def to_mesero_dict(self):
        """
        Serializa el producto al formato esperado por la interfaz táctil de meseros (RF15),
        eliminando datos hardcodeados y gobernando la información desde la base de datos real.
        """
        destino = self.get_destino_operativo()
        if destino == 'COCINA':
            destino_badge = 'Impresora Cocina'
            categoria_slug = 'cocinar'
        elif destino == 'BARRA':
            destino_badge = 'Impresora Barra'
            nom_lower = (self.nombre or '').lower()
            cat_lower = (self.categoria.nombre if self.categoria else '').lower()
            if any(k in nom_lower or k in cat_lower for k in ['café', 'cafe', 'té', 'te', 'cappuccino', 'jugo', 'frutilla', 'naranja', 'limonada', 'infus']):
                categoria_slug = 'cafeteria'
            else:
                categoria_slug = 'envasada'
        else:
            destino_badge = 'Despacho Inmediato'
            categoria_slug = 'preparada'

        return {
            "id": self.id,
            "nombre": self.nombre,
            "categoria": categoria_slug,
            "categoria_nombre": self.categoria.nombre if self.categoria else "General",
            "destino": destino,
            "destino_badge": destino_badge,
            "precio": int(self.precio_actual),
            "precio_base": int(self.precio_base),
            "activo": self.activo,
            "en_oferta": self.en_oferta,
            "descripcion_oferta": self.descripcion_oferta or '',
            "descripcion": self.descripcion or '',
        }

    @property
    def precio_actual(self):
        """Retorna el precio unitario base o el precio de oferta fijo si aplica"""
        if self.en_oferta and self.tipo_oferta in ['PRECIO_FIJO', 'NINGUNA'] and self.precio_oferta is not None and self.precio_oferta > 0:
            return self.precio_oferta
        return self.precio_base

    def calcular_total_promocion(self, cantidad):
        """
        Calcula el total a cobrar aplicando la promoción de volumen/oferta:
        - 3x2: Cada grupo de 3 paga 2 (1 gratis)
        - 2x1: Cada grupo de 2 paga 1
        - SEGUNDA_1: Cada par paga 1 precio base + 1 peso (o precio_oferta)
        - PRECIO_FIJO: cantidad * precio_oferta
        - DESCUENTO_PCT: cantidad * (precio_base * (1 - pct/100))
        Retorna: (total_a_cobrar, ahorro, texto_detalle)
        """
        cant = max(1, int(cantidad))
        p_base = self.precio_base
        total_sin_promo = cant * p_base

        if not self.en_oferta or self.tipo_oferta == 'NINGUNA':
            return total_sin_promo, Decimal('0'), ""

        if self.tipo_oferta == '3X2':
            grupos_3 = cant // 3
            resto = cant % 3
            grupos_promo = min(grupos_3, self.limite_oferta_por_ticket) if self.limite_oferta_por_ticket > 0 else grupos_3
            grupos_normal = grupos_3 - grupos_promo
            unidades_a_cobrar = (grupos_promo * 2) + (grupos_normal * 3) + resto
            total = unidades_a_cobrar * p_base
            ahorro = max(Decimal('0'), total_sin_promo - total)
            texto = f"Promo 3x2 aplicada ({grupos_promo} gratis)" if grupos_promo > 0 else "Promo 3x2 activa"
            return total, ahorro, texto

        elif self.tipo_oferta == '2X1':
            grupos_2 = cant // 2
            resto = cant % 2
            grupos_promo = min(grupos_2, self.limite_oferta_por_ticket) if self.limite_oferta_por_ticket > 0 else grupos_2
            grupos_normal = grupos_2 - grupos_promo
            unidades_a_cobrar = grupos_promo + (grupos_normal * 2) + resto
            total = unidades_a_cobrar * p_base
            ahorro = max(Decimal('0'), total_sin_promo - total)
            texto = f"Promo 2x1 aplicada ({grupos_promo} gratis)" if grupos_promo > 0 else "Promo 2x1 activa"
            return total, ahorro, texto

        elif self.tipo_oferta == 'SEGUNDA_PCT':
            pct_raw = Decimal(str(self.descuento_pct or 0))
            pct = min(max(pct_raw, Decimal('0')), Decimal('100')) if pct_raw > 0 else Decimal('50')
            precio_segunda = (p_base * (Decimal('100') - pct) / Decimal('100')).quantize(Decimal('1'))
            pares = cant // 2
            sobrante = cant % 2
            if self.limite_oferta_por_ticket > 0:
                pares_promo = min(pares, self.limite_oferta_por_ticket)
                pares_normal = pares - pares_promo
                total = (pares_promo * (p_base + precio_segunda)) + (pares_normal * 2 * p_base) + (sobrante * p_base)
            else:
                total = (pares * (p_base + precio_segunda)) + (sobrante * p_base)
            ahorro = max(Decimal('0'), total_sin_promo - total)
            texto = f"Promo 2da al {pct:,.0f}% aplicada" if pares > 0 else f"2da al {pct:,.0f}%"
            return total, ahorro, texto

        elif self.tipo_oferta == 'LLEVA_2_POR':
            precio_par = self.precio_oferta if (self.precio_oferta is not None and self.precio_oferta > 0) else (p_base * Decimal('1.5')).quantize(Decimal('1'))
            pares = cant // 2
            sobrante = cant % 2
            if self.limite_oferta_por_ticket > 0:
                pares_promo = min(pares, self.limite_oferta_por_ticket)
                pares_normal = pares - pares_promo
                total = (pares_promo * precio_par) + (pares_normal * 2 * p_base) + (sobrante * p_base)
            else:
                total = (pares * precio_par) + (sobrante * p_base)
            ahorro = max(Decimal('0'), total_sin_promo - total)
            texto = f"Pack 2 por ${precio_par:,.0f} aplicado" if pares > 0 else f"Lleva 2 por ${precio_par:,.0f}"
            return total, ahorro, texto

        elif self.tipo_oferta == 'CANTIDAD_MINIMA':
            min_cant = self.cantidad_minima_oferta if self.cantidad_minima_oferta > 0 else 2
            precio_unit = self.precio_oferta if (self.precio_oferta is not None and self.precio_oferta > 0) else p_base
            if cant >= min_cant:
                total = cant * precio_unit
                ahorro = max(Decimal('0'), total_sin_promo - total)
                texto = f"Promo {cant} un. x ${precio_unit:,.0f} c/u"
                return total, ahorro, texto
            else:
                return total_sin_promo, Decimal('0'), f"Promo activa desde {min_cant} un."

        elif self.tipo_oferta == 'SEGUNDA_1':
            precio_segunda = self.precio_oferta if (self.precio_oferta is not None and self.precio_oferta >= 0) else Decimal('1')
            pares = cant // 2
            sobrante = cant % 2
            if self.limite_oferta_por_ticket > 0:
                pares_promo = min(pares, self.limite_oferta_por_ticket)
                pares_normal = pares - pares_promo
                total = (pares_promo * (p_base + precio_segunda)) + (pares_normal * 2 * p_base) + (sobrante * p_base)
            else:
                total = (pares * (p_base + precio_segunda)) + (sobrante * p_base)
            ahorro = max(Decimal('0'), total_sin_promo - total)
            texto = f"Promo 2da unidad a ${precio_segunda:,.0f} aplicada" if pares > 0 else f"2da unidad a ${precio_segunda:,.0f}"
            return total, ahorro, texto

        elif self.tipo_oferta == 'PRECIO_FIJO' and self.precio_oferta is not None and self.precio_oferta > 0:
            total = cant * self.precio_oferta
            ahorro = max(Decimal('0'), total_sin_promo - total)
            texto = f"Precio Oferta: ${self.precio_oferta:,.0f}"
            return total, ahorro, texto

        elif self.tipo_oferta == 'DESCUENTO_PCT' and self.descuento_pct > 0:
            pct = min(max(Decimal(str(self.descuento_pct)), Decimal('0')), Decimal('100'))
            factor = (Decimal('100') - pct) / Decimal('100')
            total = max(Decimal('0'), (cant * (p_base * factor)).quantize(Decimal('1')))
            ahorro = max(Decimal('0'), total_sin_promo - total)
            texto = f"{pct}% Descuento"
            return total, ahorro, texto

        return total_sin_promo, Decimal('0'), ""

    MODOS_DESCUENTO_TRABAJADOR = [
        ('GLOBAL', 'Porcentaje Global Admin'),
        ('PORCENTAJE', 'Porcentaje Específico (%)'),
        ('PRECIO_FIJO', 'Precio Fijo Trabajador ($)'),
        ('EXCLUIDO', 'Sin Descuento (100% Público)'),
    ]
    modo_descuento_trabajador = models.CharField(
        max_length=15,
        choices=MODOS_DESCUENTO_TRABAJADOR,
        default='GLOBAL',
        help_text="Regla de descuento para trabajadores en POS para este producto.",
    )
    descuento_trabajador_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('50.00'),
        help_text="Porcentaje específico de descuento trabajador (0-100%) cuando modo es PORCENTAJE.",
    )
    precio_trabajador_fijo = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Precio trabajador fijo CLP (o por kilo en balanza) cuando modo es PRECIO_FIJO.",
    )

    def calcular_tarifa_trabajador(self, base_unit, base_sub, cant_dec, pct_global=Decimal('50.00'), es_balanza=False):
        """Calcula (unitario_trab, subtotal_trab, aplico_descuento) sin superar nunca el precio público de la línea."""
        modo = (self.modo_descuento_trabajador or 'GLOBAL').upper()
        base_unit_dec = Decimal(base_unit)
        base_sub_dec = Decimal(base_sub)
        cant_d = Decimal(cant_dec) if Decimal(cant_dec) > 0 else Decimal('1')

        if modo == 'EXCLUIDO':
            return base_unit_dec, base_sub_dec, False

        if modo == 'PRECIO_FIJO':
            if self.precio_trabajador_fijo is None:
                return base_unit_dec, base_sub_dec, False
            fijo = Decimal(int(self.precio_trabajador_fijo))
            if es_balanza:
                precio_pub_kilo = Decimal(self.precio_base or 0)
                if precio_pub_kilo > 0 and fijo < precio_pub_kilo:
                    nuevo_sub = (base_sub_dec * (fijo / precio_pub_kilo)).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
                else:
                    nuevo_sub = base_sub_dec
            else:
                nuevo_unit = min(base_unit_dec, fijo)
                nuevo_sub = (nuevo_unit * cant_d).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            nuevo_unit = (nuevo_sub / cant_d).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            return nuevo_unit, nuevo_sub, nuevo_sub < base_sub_dec

        pct = Decimal(self.descuento_trabajador_pct if self.descuento_trabajador_pct is not None else 0) if modo == 'PORCENTAJE' else Decimal(pct_global)
        pct = max(Decimal('0'), min(Decimal('100'), pct))
        factor = (Decimal('100') - pct) / Decimal('100')
        nuevo_sub = (base_sub_dec * factor).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        nuevo_unit = (nuevo_sub / cant_d).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        return nuevo_unit, nuevo_sub, nuevo_sub < base_sub_dec

    def clean(self):
        from django.core.exceptions import ValidationError
        super().clean()
        if self.descuento_trabajador_pct is not None and (self.descuento_trabajador_pct < Decimal('0') or self.descuento_trabajador_pct > Decimal('100')):
            raise ValidationError({'descuento_trabajador_pct': 'El porcentaje específico de trabajador debe estar entre 0 y 100.'})
        if self.modo_descuento_trabajador == 'PRECIO_FIJO' and self.precio_trabajador_fijo is None:
            raise ValidationError({'precio_trabajador_fijo': 'Debes indicar un precio fijo trabajador cuando el modo es PRECIO_FIJO.'})

    def __str__(self):
        if self.en_oferta:
            return f"{self.nombre} [OFERTA {self.get_tipo_oferta_display()}] (${self.precio_base:,.0f})"
        return f"{self.nombre} (${self.precio_base:,.0f})"

    class Meta:
        verbose_name = "Producto"
        verbose_name_plural = "Productos"
        ordering = ['categoria', 'nombre']
        indexes = [
            models.Index(fields=['activo', 'categoria']),
        ]


# ==============================================================================
# 7. MENÚ POR PUNTO DE VENTA (RF05 - Menú por local sin duplicar productos)
# ==============================================================================
class Menu(models.Model):
    """Menú asignado a un punto de venta que agrupa productos disponibles para la carta"""
    # Lista inactiva por local: conserva las asignaciones de carta y venta directa.
    PAUSA_KDS = '[KDS] Productos compartidos agotados'
    nombre = models.CharField(max_length=100)
    punto_venta = models.ForeignKey(PuntoVenta, on_delete=models.CASCADE, related_name='menus')
    productos = models.ManyToManyField(Producto, related_name='menus', blank=True)
    activo = models.BooleanField(default=True)

    def productos_activos(self):
        """Retorna únicamente los productos activos vinculados a este menú (RF15)"""
        return self.productos.filter(activo=True)

    def esta_vacio(self):
        """Indica si el menú no posee productos activos asignados (RF15)"""
        return not self.productos_activos().exists()

    def __str__(self):
        return f"{self.nombre} ({self.punto_venta.nombre})"

    class Meta:
        verbose_name = "Menú"
        verbose_name_plural = "Menús"
        indexes = [
            models.Index(fields=['punto_venta', 'activo']),
        ]


# ==============================================================================
# 8. PRECIOS ESPECIALES (Estructura separada para promociones/convenios)
# ==============================================================================
class PrecioEspecial(models.Model):
    """Precios diferenciados para productos (ej. funcionarios, convenios institucionales o descuentos)"""
    producto = models.ForeignKey(Producto, on_delete=models.CASCADE, related_name='precios_especiales')
    nombre_condicion = models.CharField(max_length=100, help_text="Motivo o convenio")
    codigo_convenio = models.CharField(max_length=50, blank=True, null=True, db_index=True, help_text="Código alfanumérico o QR de convenio institucional (RF07)")
    precio = models.DecimalField(max_digits=10, decimal_places=2)
    fecha_inicio = models.DateField(null=True, blank=True)
    fecha_fin = models.DateField(null=True, blank=True)
    activo = models.BooleanField(default=True)

    def es_vigente(self, fecha=None):
        """Valida si el convenio o precio especial se encuentra activo y dentro del rango de fechas (RF07)"""
        if not self.activo:
            return False
        if not fecha:
            from django.utils import timezone
            fecha = timezone.localdate()
        if self.fecha_inicio and fecha < self.fecha_inicio:
            return False
        if self.fecha_fin and fecha > self.fecha_fin:
            return False
        return True

    def __str__(self):
        return f"{self.producto.nombre} - ${self.precio:,.0f} ({self.nombre_condicion})"

    class Meta:
        verbose_name = "Precio Especial"
        verbose_name_plural = "Precios Especiales"


# ==============================================================================
# 9. MESAS (RF06 - Gestión y estado de mesas)
# ==============================================================================
class Mesa(models.Model):
    """Mesas de atención para comensales en restaurantes o terrazas"""
    ESTADOS = [
        ('HABILITADA', 'Habilitada / Libre'),
        ('OCUPADA', 'Ocupada'),
        ('RESERVADA', 'Reservada'),
        ('INACTIVA', 'Inactiva / Mantenimiento'),
    ]
    identificador = models.CharField(max_length=20, help_text="Ej: Mesa 1, Terraza 3")
    punto_venta = models.ForeignKey(PuntoVenta, on_delete=models.PROTECT, related_name='mesas')
    capacidad = models.PositiveIntegerField(default=4)
    estado = models.CharField(max_length=20, choices=ESTADOS, default='HABILITADA', db_index=True)
    fecha_ocupacion = models.DateTimeField(null=True, blank=True, help_text="Timestamp de inicio de ocupación actual de la mesa (RF17)")
    mesero_asignado = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='mesas_asignadas',
        help_text="Mesero o colaborador responsable de la atención actual en esta mesa",
    )
    comensales_actuales = models.PositiveSmallIntegerField(
        default=0,
        help_text="Cantidad de comensales sentados en la atención actual",
    )

    def get_venta_activa(self):
        """Retorna la cuenta abierta activa en esta mesa o None (RF17)"""
        if not self.pk:
            return None
        return self.ventas.filter(estado='ABIERTA').first()

    def get_inicio_ocupacion(self):
        """
        Retorna el timestamp de inicio de ocupación de la mesa (RF17).
        Prioriza fecha_ocupacion explícita; si no está definida pero existe cuenta abierta,
        utiliza fecha_hora de la Venta abierta (100% reconstruible desde BD).
        """
        if self.fecha_ocupacion:
            return self.fecha_ocupacion
        va = self.get_venta_activa()
        if va and va.fecha_hora:
            return va.fecha_hora
        return None

    def esta_ocupada(self):
        """Indica si la mesa está actualmente ocupada o con comanda/cuenta abierta (RF17)"""
        return self.estado == 'OCUPADA' or self.get_venta_activa() is not None

    def esta_disponible(self):
        """Indica si la mesa está formalmente habilitada y libre para nuevos comensales (RF17)"""
        return self.estado == 'HABILITADA' and not self.esta_ocupada()

    def get_duracion_ocupacion_minutos(self, ahora=None):
        """
        Retorna los minutos transcurridos desde el inicio de ocupación hasta ahora (RF17).
        Retorna None si la mesa no está ocupada. Nunca retorna valores negativos.
        """
        if not self.esta_ocupada():
            return None
        inicio = self.get_inicio_ocupacion()
        if not inicio:
            return None
        ahora = ahora or timezone.now()
        if timezone.is_naive(ahora) and timezone.is_aware(inicio):
            ahora = timezone.make_aware(ahora, timezone.get_current_timezone())
        elif timezone.is_aware(ahora) and timezone.is_naive(inicio):
            inicio = timezone.make_aware(inicio, timezone.get_current_timezone())
        delta = ahora - inicio
        return max(0.0, round(delta.total_seconds() / 60.0, 1))

    def get_duracion_ocupacion_segundos(self, ahora=None):
        """Retorna los segundos transcurridos de ocupación actual (RF17)"""
        minutos = self.get_duracion_ocupacion_minutos(ahora=ahora)
        return int(minutos * 60) if minutos is not None else None

    def ocupar(self, timestamp=None, guardar=True, usuario=None, comensales=None):
        """
        Marca la mesa como ocupada registrando el inicio de ocupación (RF17).
        Lanza ValidationError si la mesa está INACTIVA o ya se encuentra ocupada.
        """
        from django.core.exceptions import ValidationError
        if self.estado == 'INACTIVA':
            raise ValidationError(f"La mesa {self.identificador} está inactiva o en mantenimiento y no puede ser ocupada (RF17).")
        if self.estado == 'OCUPADA' and self.fecha_ocupacion is not None:
            raise ValidationError(f"La mesa {self.identificador} ya se encuentra ocupada.")
        self.estado = 'OCUPADA'
        self.fecha_ocupacion = timestamp or timezone.now()
        if usuario is not None:
            self.mesero_asignado = usuario
        if comensales is not None:
            try:
                self.comensales_actuales = max(0, min(99, int(comensales)))
            except (TypeError, ValueError):
                pass
        if guardar and self.pk:
            self.save(update_fields=['estado', 'fecha_ocupacion', 'mesero_asignado', 'comensales_actuales'])
        return self

    def liberar(self, forzar=False, guardar=True):
        """
        Libera la mesa marcándola como HABILITADA y reseteando fecha_ocupacion (RF17).
        Si forzar=False y existe una cuenta abierta pendiente, lanza ValidationError (blindaje contra liberar con cuenta abierta).
        """
        from django.core.exceptions import ValidationError
        if not forzar:
            va = self.get_venta_activa()
            if va is not None:
                raise ValidationError(
                    f"No se puede liberar la mesa {self.identificador} porque tiene la cuenta abierta #{va.id} pendiente de cobro (RF17)."
                )
        self.estado = 'HABILITADA'
        self.fecha_ocupacion = None
        self.mesero_asignado = None
        self.comensales_actuales = 0
        if guardar and self.pk:
            self.save(update_fields=['estado', 'fecha_ocupacion', 'mesero_asignado', 'comensales_actuales'])
        return self

    def get_resumen_ocupacion(self):
        """Retorna un diccionario completo con las métricas de estado y ocupación de la mesa (RF17)"""
        from ventas.utils import formatear_fecha_hora_chile
        va = self.get_venta_activa()
        inicio = self.get_inicio_ocupacion()
        mesero_nom = None
        if self.mesero_asignado_id and self.mesero_asignado:
            mesero_nom = self.mesero_asignado.get_full_name() or self.mesero_asignado.username
        return {
            'mesa_id': self.id,
            'identificador': self.identificador,
            'punto_venta_id': self.punto_venta_id,
            'punto_venta_nombre': self.punto_venta.nombre if self.punto_venta else None,
            'capacidad': self.capacidad,
            'estado': self.estado,
            'mesero_asignado_id': self.mesero_asignado_id,
            'mesero_asignado_nombre': mesero_nom,
            'comensales_actuales': self.comensales_actuales,
            'esta_ocupada': self.esta_ocupada(),
            'esta_disponible': self.esta_disponible(),
            'inicio_ocupacion': inicio,
            'inicio_ocupacion_chile': formatear_fecha_hora_chile(inicio),
            'duracion_ocupacion_minutos': self.get_duracion_ocupacion_minutos(),
            'duracion_ocupacion_segundos': self.get_duracion_ocupacion_segundos(),
            'tiene_cuenta_abierta': va is not None,
            'venta_abierta_id': va.id if va else None,
            'total_cuenta_abierta': int(va.total) if va else 0,
            'rondas_comanda': va.pedidos.count() if va else 0,
        }

    def __str__(self):
        return f"{self.identificador} ({self.punto_venta.nombre}) - {self.get_estado_display()}"

    class Meta:
        verbose_name = "Mesa"
        verbose_name_plural = "Mesas"
        unique_together = ('identificador', 'punto_venta')
        indexes = [
            models.Index(fields=['punto_venta', 'estado']),
        ]


# ==============================================================================
# 10. VENTAS (RF07/RF08 - Registro y Cobro de Ventas)
# ==============================================================================
class Venta(models.Model):
    """Venta gastronómica asociada a una caja, cajero y modalidad (Mesa o Venta Rápida)"""
    MODALIDADES = [
        ('VENTA_RAPIDA', 'Venta Rápida / Retiro en Mostrador'),
        ('MOSTRADOR', 'Venta Rápida / Mostrador'),
        ('MESA', 'Consumo en Mesa (Salón)'),
    ]
    METODOS_PAGO = [
        ('EFECTIVO', 'Efectivo'),
        ('DEBITO', 'Tarjeta Débito'),
        ('CREDITO', 'Tarjeta Crédito'),
        ('TRANSFERENCIA', 'Transferencia'),
    ]
    ESTADOS = [
        ('ABIERTA', 'Abierta / En Consumo'),
        ('PAGADA', 'Pagada / Completada'),
        ('ANULADA', 'Anulada'),
    ]
    caja = models.ForeignKey(Caja, on_delete=models.PROTECT, related_name='ventas')
    cajero = models.ForeignKey(User, on_delete=models.PROTECT, related_name='ventas_realizadas')
    punto_venta = models.ForeignKey(PuntoVenta, on_delete=models.PROTECT, related_name='ventas')
    modalidad = models.CharField(max_length=20, choices=MODALIDADES, default='VENTA_RAPIDA')
    mesa = models.ForeignKey(Mesa, on_delete=models.SET_NULL, null=True, blank=True, related_name='ventas')
    metodo_pago = models.CharField(max_length=20, choices=METODOS_PAGO, default='EFECTIVO')
    total_sin_redondeo = models.DecimalField(max_digits=12, decimal_places=2, default=0, help_text="Monto antes de redondeo de ley")
    redondeo_ley_20956 = models.DecimalField(max_digits=8, decimal_places=2, default=0, help_text="Ajuste Ley 20.956 para efectivo")
    propina = models.DecimalField(max_digits=10, decimal_places=2, default=0, help_text="Propina voluntaria Ley N° 20.918 (Exenta de IVA)")
    porcentaje_propina = models.PositiveSmallIntegerField(default=0, help_text="Porcentaje de propina voluntaria seleccionado (0, 10, 15, 20 o personalizado)")
    monto_abonado_parcial = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), help_text="Total de abonos parciales previos aplicados sobre esta venta (Split Bill)")
    venta_origen = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='abonos_parciales', help_text="Venta abierta original si este registro es un abono parcial")
    total = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    estado = models.CharField(max_length=20, choices=ESTADOS, default='PAGADA', db_index=True)
    fecha_hora = models.DateTimeField(auto_now_add=True, db_index=True)

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError

        # Normalizar alias de venta rápida
        if self.modalidad in ['MOSTRADOR', 'LLEVAR', 'RETIRO']:
            self.modalidad = 'VENTA_RAPIDA'

        if self.modalidad == 'MESA':
            if not self.mesa:
                raise ValidationError("Una venta con modalidad 'MESA' requiere obligatoriamente una mesa asignada (RF11.1).")
            if self.punto_venta and self.mesa.punto_venta_id != self.punto_venta_id:
                raise ValidationError("La mesa asignada debe pertenecer al mismo punto de venta de la operación.")
            # Si la cuenta está abierta, validar que no haya otra cuenta abierta distinta en la misma mesa
            if self.estado == 'ABIERTA' and self.mesa_id:
                otra_abierta = Venta.objects.filter(
                    mesa_id=self.mesa_id,
                    estado='ABIERTA'
                ).exclude(pk=self.pk).first()
                if otra_abierta:
                    raise ValidationError(f"La mesa {self.mesa.identificador} ya tiene una cuenta abierta en curso (Venta #{otra_abierta.id}).")
        elif self.modalidad == 'VENTA_RAPIDA':
            # Venta rápida / retiro no bloquea ni ocupa mesa física (RF11.3)
            if self.mesa is not None:
                self.mesa = None

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def es_consumo_en_mesa(self):
        """Indica si la comanda corresponde a servicio en salón con mesa asignada (RF11.1)"""
        return self.modalidad == 'MESA' and self.mesa is not None

    def es_venta_rapida(self):
        """Indica si la comanda corresponde a retiro rápido / mostrador (RF11.3)"""
        return self.modalidad in ['VENTA_RAPIDA', 'MOSTRADOR']

    def get_ubicacion_despacho(self):
        """Retorna la ubicación operativa formal para comandas y despacho KDS/BDS (RF11)"""
        if self.es_consumo_en_mesa():
            return f"Mesa {self.mesa.identificador} (Salón)"
        return "Retiro Rápido / Mostrador"

    def get_subtotal_consumo(self):
        """Retorna el subtotal de consumo en alimentos y bebidas (base imponible para IVA, sin propina y excluyendo abonos parciales ya emitidos)"""
        # Los registros antiguos pueden tener total_sin_redondeo en su valor por defecto (0).
        antes_de_redondeo = self.total_sin_redondeo or (self.total - self.redondeo_ley_20956)
        return max(Decimal('0'), antes_de_redondeo - self.propina)

    def get_monto_neto(self):
        """Retorna el monto neto (afecto a IVA 19%) derivado estrictamente de los productos consumidos"""
        from .utils import desglosar_consumo_con_iva
        return desglosar_consumo_con_iva(self.get_subtotal_consumo())[0]

    def get_monto_iva(self):
        """Retorna el IVA 19% calculado exclusivamente sobre el consumo gastronómico (la propina está 100% exenta)"""
        from .utils import desglosar_consumo_con_iva
        return desglosar_consumo_con_iva(self.get_subtotal_consumo())[1]

    def __str__(self):
        return f"Venta #{self.id} (${self.total:,.0f}) - {self.get_modalidad_display()}"

    class Meta:
        verbose_name = "Venta"
        verbose_name_plural = "Ventas"
        ordering = ['-fecha_hora']
        indexes = [
            models.Index(fields=['punto_venta', 'estado']),
            models.Index(fields=['caja', 'estado']),
            models.Index(fields=['fecha_hora', 'estado']),
        ]


# ==============================================================================
# 10.1 REASIGNACIÓN DE MESAS (RF05 - Reasignación y Trazabilidad de Cuentas)
# ==============================================================================
class ReasignacionMesa(models.Model):
    """Auditoría histórica de traslados de comensales y cuentas abiertas entre mesas (RF05)"""
    venta = models.ForeignKey('Venta', on_delete=models.CASCADE, related_name='reasignaciones_mesa')
    mesa_origen = models.ForeignKey(Mesa, on_delete=models.PROTECT, related_name='traslados_origen')
    mesa_destino = models.ForeignKey(Mesa, on_delete=models.PROTECT, related_name='traslados_destino')
    mesero = models.ForeignKey(User, on_delete=models.PROTECT, related_name='reasignaciones_realizadas')
    motivo = models.CharField(max_length=200, blank=True, null=True, default="Solicitud de cambio de mesa por comensal")
    fecha_hora = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Traslado Venta #{self.venta.id}: {self.mesa_origen.identificador} -> {self.mesa_destino.identificador} ({self.mesero.username})"

    class Meta:
        verbose_name = "Reasignación de Mesa"
        verbose_name_plural = "Reasignaciones de Mesas"
        ordering = ['-fecha_hora']


# ==============================================================================
# 11. DETALLE DE VENTA
# ==============================================================================
class DetalleVenta(models.Model):
    """Línea de ítem vendido con producto, cantidad, precio aplicado y subtotal"""
    venta = models.ForeignKey(Venta, on_delete=models.CASCADE, related_name='detalles')
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name='detalles_venta')
    cantidad = models.PositiveIntegerField(default=1)
    precio_aplicado = models.DecimalField(max_digits=10, decimal_places=2)
    subtotal = models.DecimalField(max_digits=10, decimal_places=2)
    # Campos RF07 - Trazabilidad de Precios Especiales y Convenios
    precio_original = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, help_text="Precio base oficial de Producto en BD")
    es_precio_especial = models.BooleanField(default=False, help_text="Indica si se aplicó precio especial o convenio (RF07)")
    motivo_precio_especial = models.CharField(max_length=200, blank=True, null=True, help_text="Motivo o convenio comercial (RF07)")
    autorizado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='precios_especiales_autorizados')

    def __str__(self):
        return f"{self.cantidad}x {self.producto.nombre} en Venta #{self.venta.id}"

    class Meta:
        verbose_name = "Detalle de Venta"
        verbose_name_plural = "Detalles de Venta"
        indexes = [
            models.Index(fields=['es_precio_especial']),
        ]


# ==============================================================================
# 11.1 REGISTRO DE PRECIOS ESPECIALES Y CONVENIOS (RF07 - Trazabilidad de Precios)
# ==============================================================================
class RegistroPrecioEspecial(models.Model):
    """Auditoría de precios especiales, convenios y descuentos autorizados durante la venta (RF07)"""
    venta = models.ForeignKey(Venta, on_delete=models.CASCADE, related_name='registros_precios_especiales')
    detalle_venta = models.ForeignKey(DetalleVenta, on_delete=models.CASCADE, related_name='registros_precio_especial', null=True, blank=True)
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name='historial_precios_especiales')
    precio_original = models.DecimalField(max_digits=10, decimal_places=2, help_text="Precio base del producto al momento de la venta")
    precio_aplicado = models.DecimalField(max_digits=10, decimal_places=2, help_text="Precio especial efectivamente cobrado")
    descuento_unitario = models.DecimalField(max_digits=10, decimal_places=2, default=0, help_text="Diferencia unitaria entre precio base y precio aplicado")
    cantidad = models.PositiveIntegerField(default=1)
    usuario = models.ForeignKey(User, on_delete=models.PROTECT, related_name='precios_especiales_aplicados', help_text="Usuario que aplicó o autorizó la modificación")
    motivo = models.CharField(max_length=200, help_text="Motivo comercial, convenio o condición autorizada")
    convenio_origen = models.ForeignKey(PrecioEspecial, on_delete=models.SET_NULL, null=True, blank=True, related_name='aplicaciones', help_text="Convenio institucional si proviene de PrecioEspecial")
    fecha_hora = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"RF07 Venta #{self.venta.id} - {self.producto.nombre}: ${self.precio_original:,.0f} -> ${self.precio_aplicado:,.0f} ({self.motivo})"

    class Meta:
        verbose_name = "Registro de Precio Especial"
        verbose_name_plural = "Registros de Precios Especiales"
        ordering = ['-fecha_hora']

# ==============================================================================
# 12. PEDIDOS / COMANDAS OPERATIVAS (RF09 - Derivación a Cocina y Barra)
# ==============================================================================
class Pedido(models.Model):
    """Comanda de producción gastronómica derivada de una venta"""
    ESTADOS = [
        ('PENDIENTE', 'Pendiente'),
        ('EN_PREPARACION', 'En Preparación'),
        ('LISTO', 'Listo para Entrega'),
        ('ENTREGADO', 'Entregado'),
        ('CANCELADO', 'Cancelado'),
    ]
    venta = models.ForeignKey(Venta, on_delete=models.CASCADE, related_name='pedidos')
    estado = models.CharField(max_length=20, choices=ESTADOS, default='PENDIENTE', db_index=True)
    estado_cocina = models.CharField(max_length=20, choices=ESTADOS, default='PENDIENTE', db_index=True)
    estado_barra = models.CharField(max_length=20, choices=ESTADOS, default='PENDIENTE', db_index=True)
    observaciones = models.TextField(blank=True, null=True, help_text="Instrucciones especiales para cocina/barra")

    def save(self, *args, **kwargs):
        if not self.pk and self.estado != 'PENDIENTE':
            if self.estado_cocina == 'PENDIENTE':
                self.estado_cocina = self.estado
            if self.estado_barra == 'PENDIENTE':
                self.estado_barra = self.estado
        super().save(*args, **kwargs)

    def get_estaciones_activas(self):
        """Determina qué estaciones (COCINA, BARRA) tienen productos reales asignados en este pedido."""
        estaciones = set()
        cache_pref = getattr(self, '_prefetched_objects_cache', None) or {}
        detalles_qs = (
            self.detalles.all()
            if 'detalles' in cache_pref
            else self.detalles.select_related('producto__categoria').all()
        )
        for det in detalles_qs:
            estaciones.add('BARRA' if det.producto.get_destino_operativo() == 'BARRA' else 'COCINA')
        return estaciones or {'COCINA'}
    creado_en = models.DateTimeField(auto_now_add=True, db_index=True)
    actualizado_en = models.DateTimeField(auto_now=True, db_index=True)
    fecha_inicio_preparacion = models.DateTimeField(null=True, blank=True, help_text="Timestamp de inicio de preparación en cocina/barra (RF13/RF16)")
    fecha_listo = models.DateTimeField(null=True, blank=True, help_text="Timestamp de marcado como listo para servir (RF13/RF16)")

    @property
    def fecha_entregado(self):
        """Retorna el timestamp de la primera entrega registrada o el valor asignado manualmente (RF16)"""
        if hasattr(self, '_fecha_entregado_override'):
            return self._fecha_entregado_override
        if not self.pk:
            return None
        try:
            entregas_cache = getattr(self, '_prefetched_objects_cache', None)
            if entregas_cache and 'entregas' in entregas_cache:
                entrega = min(entregas_cache['entregas'], key=lambda e: e.id, default=None)
            else:
                entrega = self.entregas.order_by('id').first()
            return entrega.fecha_hora_entrega if entrega else None
        except Exception:
            return None

    @fecha_entregado.setter
    def fecha_entregado(self, value):
        """Permite asignar o simular timestamp de entrega en memoria/tests (RF16)"""
        self._fecha_entregado_override = value

    def _calcular_delta_segundos(self, dt_fin, dt_inicio):
        """Calcula la diferencia en segundos entre dos datetimes de forma robusta con zonas horarias (RF16)"""
        if not dt_fin or not dt_inicio:
            return None
        if timezone.is_naive(dt_fin) and timezone.is_aware(dt_inicio):
            dt_fin = timezone.make_aware(dt_fin, timezone.get_current_timezone())
        elif timezone.is_aware(dt_fin) and timezone.is_naive(dt_inicio):
            dt_inicio = timezone.make_aware(dt_inicio, timezone.get_current_timezone())
        return (dt_fin - dt_inicio).total_seconds()

    def get_tiempo_cola_minutos(self, en_curso=False):
        """Retorna el tiempo en cola en minutos desde creación hasta inicio de preparación (RF16)"""
        if self.creado_en and self.fecha_inicio_preparacion:
            segundos = self._calcular_delta_segundos(self.fecha_inicio_preparacion, self.creado_en)
            return max(0.0, round(segundos / 60.0, 1)) if segundos is not None else None
        if en_curso and self.creado_en and self.estado == 'PENDIENTE':
            segundos = self._calcular_delta_segundos(timezone.now(), self.creado_en)
            return max(0.0, round(segundos / 60.0, 1)) if segundos is not None else None
        return None

    def get_tiempo_cola_segundos(self, en_curso=False):
        """Retorna el tiempo en cola en segundos (RF16)"""
        minutos = self.get_tiempo_cola_minutos(en_curso=en_curso)
        return int(minutos * 60) if minutos is not None else None

    def get_tiempo_preparacion_minutos(self, en_curso=False):
        """Retorna el tiempo de preparación en minutos desde inicio hasta marcado como listo (RF16)"""
        if self.fecha_inicio_preparacion and self.fecha_listo:
            segundos = self._calcular_delta_segundos(self.fecha_listo, self.fecha_inicio_preparacion)
            return max(0.0, round(segundos / 60.0, 1)) if segundos is not None else None
        if en_curso and self.fecha_inicio_preparacion and self.estado == 'EN_PREPARACION':
            segundos = self._calcular_delta_segundos(timezone.now(), self.fecha_inicio_preparacion)
            return max(0.0, round(segundos / 60.0, 1)) if segundos is not None else None
        return None

    def get_tiempo_preparacion_segundos(self, en_curso=False):
        """Retorna el tiempo de preparación en segundos (RF16)"""
        minutos = self.get_tiempo_preparacion_minutos(en_curso=en_curso)
        return int(minutos * 60) if minutos is not None else None

    def get_tiempo_despacho_minutos(self, en_curso=False):
        """Retorna el tiempo de despacho en minutos desde que estuvo listo hasta su entrega (RF16)"""
        fe = self.fecha_entregado
        if self.fecha_listo and fe:
            segundos = self._calcular_delta_segundos(fe, self.fecha_listo)
            return max(0.0, round(segundos / 60.0, 1)) if segundos is not None else None
        if en_curso and self.fecha_listo and self.estado == 'LISTO':
            segundos = self._calcular_delta_segundos(timezone.now(), self.fecha_listo)
            return max(0.0, round(segundos / 60.0, 1)) if segundos is not None else None
        return None

    def get_tiempo_despacho_segundos(self, en_curso=False):
        """Retorna el tiempo de despacho en segundos (RF16)"""
        minutos = self.get_tiempo_despacho_minutos(en_curso=en_curso)
        return int(minutos * 60) if minutos is not None else None

    def get_tiempo_espera_total_minutos(self, en_curso=False):
        """
        Retorna el tiempo transcurrido desde la creación del pedido hasta su entrega (RF16).
        Si el pedido aún no está entregado y no se solicita cálculo en curso, retorna None para no inventar tiempos.
        """
        fe = self.fecha_entregado
        if not fe and not en_curso:
            return None
        fin = fe if fe else timezone.now()
        if self.creado_en and fin:
            segundos = self._calcular_delta_segundos(fin, self.creado_en)
            return max(0.0, round(segundos / 60.0, 1)) if segundos is not None else None
        return None

    def get_tiempo_espera_total_segundos(self, en_curso=False):
        """Retorna el tiempo de espera total en segundos (RF16)"""
        minutos = self.get_tiempo_espera_total_minutos(en_curso=en_curso)
        return int(minutos * 60) if minutos is not None else None

    def validar_orden_temporal(self):
        """
        Valida que la secuencia de timestamps sea cronológicamente coherente:
        creado_en <= fecha_inicio_preparacion <= fecha_listo <= fecha_entregado.
        Retorna (es_valido, lista_inconsistencias).
        """
        inconsistencias = []
        fe = self.fecha_entregado

        if self.creado_en and self.fecha_inicio_preparacion:
            seg = self._calcular_delta_segundos(self.fecha_inicio_preparacion, self.creado_en)
            if seg is not None and seg < 0:
                inconsistencias.append(
                    f"fecha_inicio_preparacion ({self.fecha_inicio_preparacion}) es anterior a creado_en ({self.creado_en})"
                )

        if self.fecha_inicio_preparacion and self.fecha_listo:
            seg = self._calcular_delta_segundos(self.fecha_listo, self.fecha_inicio_preparacion)
            if seg is not None and seg < 0:
                inconsistencias.append(
                    f"fecha_listo ({self.fecha_listo}) es anterior a fecha_inicio_preparacion ({self.fecha_inicio_preparacion})"
                )

        if self.fecha_listo and fe:
            seg = self._calcular_delta_segundos(fe, self.fecha_listo)
            if seg is not None and seg < 0:
                inconsistencias.append(
                    f"fecha_entregado ({fe}) es anterior a fecha_listo ({self.fecha_listo})"
                )

        if self.creado_en and fe:
            seg = self._calcular_delta_segundos(fe, self.creado_en)
            if seg is not None and seg < 0:
                inconsistencias.append(
                    f"fecha_entregado ({fe}) es anterior a creado_en ({self.creado_en})"
                )

        es_valido = len(inconsistencias) == 0
        return (es_valido, inconsistencias)

    def get_metricas_tiempos(self, en_curso=False):
        """Retorna un diccionario estructurado con todas las métricas de tiempos de atención (RF16)"""
        valido, inconsistencias = self.validar_orden_temporal()
        return {
            'pedido_id': self.id,
            'estado': self.estado,
            'creado_en': self.creado_en,
            'fecha_inicio_preparacion': self.fecha_inicio_preparacion,
            'fecha_listo': self.fecha_listo,
            'fecha_entregado': self.fecha_entregado,
            'tiempo_cola_minutos': self.get_tiempo_cola_minutos(en_curso=en_curso),
            'tiempo_cola_segundos': self.get_tiempo_cola_segundos(en_curso=en_curso),
            'tiempo_preparacion_minutos': self.get_tiempo_preparacion_minutos(en_curso=en_curso),
            'tiempo_preparacion_segundos': self.get_tiempo_preparacion_segundos(en_curso=en_curso),
            'tiempo_despacho_minutos': self.get_tiempo_despacho_minutos(en_curso=en_curso),
            'tiempo_despacho_segundos': self.get_tiempo_despacho_segundos(en_curso=en_curso),
            'tiempo_espera_total_minutos': self.get_tiempo_espera_total_minutos(en_curso=en_curso),
            'tiempo_espera_total_segundos': self.get_tiempo_espera_total_segundos(en_curso=en_curso),
            'orden_temporal_valido': valido,
            'inconsistencias_temporales': inconsistencias,
            'esta_entregado': self.fecha_entregado is not None,
            'en_curso': en_curso,
        }

    def __str__(self):
        return f"Pedido #{self.id} (Venta #{self.venta.id}) - {self.get_estado_display()}"

    class Meta:
        verbose_name = "Pedido / Comanda"
        verbose_name_plural = "Pedidos / Comandas"
        ordering = ['-creado_en']
        indexes = [
            models.Index(fields=['estado', 'creado_en']),
            models.Index(fields=['estado_cocina', 'creado_en']),
            models.Index(fields=['estado_barra', 'creado_en']),
            models.Index(fields=['venta', 'estado']),
            models.Index(fields=['venta', 'creado_en']),
        ]


# ==============================================================================
# 13. DETALLE DE PEDIDO
# ==============================================================================
class DetallePedido(models.Model):
    """Ítem específico del pedido con observaciones individuales"""
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name='detalles')
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name='detalles_pedido')
    cantidad = models.PositiveIntegerField(default=1)
    observaciones = models.CharField(max_length=100, blank=True, null=True, help_text="Ej: sin sal, sin hielo, término medio (máx. 100 caracteres)")

    def clean(self):
        super().clean()
        if self.observaciones:
            from ventas.utils import sanitizar_observacion
            self.observaciones = sanitizar_observacion(self.observaciones, max_length=100)
        else:
            self.observaciones = None

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.cantidad}x {self.producto.nombre} (Pedido #{self.pedido.id})"

    class Meta:
        verbose_name = "Detalle de Pedido"
        verbose_name_plural = "Detalles de Pedido"


# ==============================================================================
# 14. TICKETS DE PRODUCCIÓN E IMPRESIÓN (RF10 - Tickets Cocina / Barra / Cliente)
# ==============================================================================
class Ticket(models.Model):
    """Ticket físico/virtual con destino operativo (Cocina, Barra o Comprobante) (RF08)"""
    DESTINOS = [
        ('COCINA', 'Cocina Caliente'),
        ('BARRA', 'Barra / Cafetería'),
        ('COMPROBANTE', 'Comprobante de Cliente'),
    ]
    ESTADOS = [
        ('EMITIDO', 'Emitido'),
        ('EN_PROCESO', 'En Proceso'),
        ('FINALIZADO', 'Finalizado'),
    ]
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, null=True, blank=True, related_name='tickets')
    venta = models.ForeignKey('Venta', on_delete=models.CASCADE, null=True, blank=True, related_name='tickets_asociados', help_text="Venta asociada al ticket (RF08)")
    codigo = models.CharField(max_length=30, unique=True, help_text="Ej: COM-0085, TIK-C-0102")
    tipo_destino = models.CharField(max_length=20, choices=DESTINOS, default='COCINA', db_index=True)
    estado = models.CharField(max_length=20, choices=ESTADOS, default='EMITIDO', db_index=True)
    fecha_hora = models.DateTimeField(auto_now_add=True, db_index=True)
    contenido_impresion = models.TextField(blank=True, null=True, help_text="Texto listo para impresora térmica futura")
    # Campos RF08.6: Reimpresión Trazable
    es_reimpresion = models.BooleanField(default=False, help_text="Indica si este ticket ha sido reimpreso (RF08.6)")
    numero_reimpresiones = models.PositiveIntegerField(default=0, help_text="Contador de veces reimpreso")
    ultima_reimpresion_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='tickets_reimpresos')
    fecha_hora_reimpresion = models.DateTimeField(null=True, blank=True)
    # Campos RF09: Gestión de Impresión y Despacho
    punto_venta = models.ForeignKey(PuntoVenta, on_delete=models.SET_NULL, null=True, blank=True, related_name='tickets', help_text="Local/Punto de Venta emisor (RF09)")
    punto_impresion = models.ForeignKey('PuntoImpresion', on_delete=models.SET_NULL, null=True, blank=True, related_name='tickets_despachados', help_text="Punto de impresión enrutado (RF09)")
    estado_impresion = models.CharField(
        max_length=20,
        choices=[('PENDIENTE', 'Pendiente de Envío'), ('IMPRESO', 'Impreso / Enviado'), ('FALLO', 'Fallo de Impresión')],
        default='IMPRESO',
        help_text="Estado del despacho físico o digital (RF09)"
    )
    error_impresion = models.TextField(blank=True, null=True, help_text="Detalle del error si falló la impresión (RF09)")
    intentos_impresion = models.PositiveIntegerField(default=1, help_text="Contador de intentos de despacho (RF09)")

    def get_punto_venta(self):
        if self.punto_venta:
            return self.punto_venta
        if self.venta and self.venta.punto_venta:
            return self.venta.punto_venta
        if self.pedido and self.pedido.venta:
            if self.pedido.venta.punto_venta:
                return self.pedido.venta.punto_venta
            if self.pedido.venta.mesa and self.pedido.venta.mesa.punto_venta:
                return self.pedido.venta.mesa.punto_venta
        return None

    def __str__(self):
        return f"Ticket #{self.codigo} [{self.get_tipo_destino_display()}] - {self.get_estado_display()} (Impresión: {self.get_estado_impresion_display()})"

    class Meta:
        verbose_name = "Ticket de Producción"
        verbose_name_plural = "Tickets de Producción"
        ordering = ['-fecha_hora']
        indexes = [
            models.Index(fields=['punto_venta', 'tipo_destino']),
            models.Index(fields=['estado_impresion', 'fecha_hora']),
            models.Index(fields=['estado', 'fecha_hora']),
        ]


# ==============================================================================


# ==============================================================================
# 14.1 PUNTOS DE IMPRESIÓN Y AUDITORÍA DE DESPACHO (RF09)
# ==============================================================================
class PuntoImpresion(models.Model):
    """Punto de impresión físico o digital para restaurante/bar/caja (RF09)"""
    TIPO_DESTINOS = [
        ('COCINA', 'Cocina Caliente'),
        ('BARRA', 'Barra / Cafetería'),
        ('COMPROBANTE', 'Caja / Boleta de Venta'),
    ]
    TIPO_CONEXION = [
        ('DIGITAL', 'Digital / Previsualización en Pantalla (Navegador)'),
        ('RED', 'Impresora Térmica de Red (Ethernet / WiFi RAW ESC/POS)'),
        ('USB', 'Impresora Térmica USB / Spooler'),
    ]
    ESTADOS = [
        ('ONLINE', 'En Línea / Operativa'),
        ('OFFLINE', 'Fuera de Línea / Desconectada'),
        ('SIN_PAPEL', 'Sin Papel'),
        ('ERROR', 'Error de Comunicación'),
    ]

    nombre = models.CharField(max_length=100, help_text="Ej: Impresora Térmica Cocina Central")
    punto_venta = models.ForeignKey(PuntoVenta, on_delete=models.CASCADE, related_name='puntos_impresion')
    tipo_destino = models.CharField(max_length=20, choices=TIPO_DESTINOS)
    tipo_conexion = models.CharField(max_length=20, choices=TIPO_CONEXION, default='DIGITAL')
    direccion_ip = models.CharField(max_length=100, blank=True, null=True, help_text="Ej: 192.168.1.201")
    puerto = models.PositiveIntegerField(default=9100, help_text="Puerto RAW ESC/POS (típicamente 9100)")
    ancho_papel_mm = models.PositiveIntegerField(default=80, choices=[(80, '80 mm'), (58, '58 mm')])
    estado_operativo = models.CharField(max_length=20, choices=ESTADOS, default='ONLINE')
    activo = models.BooleanField(default=True)
    simular_fallo = models.BooleanField(default=False, help_text="Para pruebas y contingencia: simula fallo físico de impresión sin bloquear venta")
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Punto de Impresión"
        verbose_name_plural = "Puntos de Impresión"
        unique_together = ('punto_venta', 'tipo_destino')

    def __str__(self):
        return f"{self.nombre} [{self.get_tipo_destino_display()}] - {self.punto_venta.nombre} ({self.get_estado_operativo_display()})"


class RegistroImpresion(models.Model):
    """Auditoría de despachos y reintentos de impresión (RF09)"""
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='registros_impresion')
    punto_impresion = models.ForeignKey(PuntoImpresion, on_delete=models.SET_NULL, null=True, blank=True, related_name='registros_despacho')
    exitoso = models.BooleanField(default=True)
    modo = models.CharField(max_length=20, default='DIGITAL')
    mensaje_error = models.TextField(blank=True, null=True)
    es_reintento = models.BooleanField(default=False)
    usuario = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='despachos_impresion')
    fecha_hora = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Registro de Impresión"
        verbose_name_plural = "Registros de Impresión"
        ordering = ['-fecha_hora']

    def __str__(self):
        estado_str = "EXITOSO" if self.exitoso else "FALLIDO"
        return f"Registro #{self.id} Ticket #{self.ticket.codigo} [{estado_str}] - {self.fecha_hora.strftime('%d/%m/%Y %H:%M')}"

# 15. ENTREGA DE PEDIDOS (RF11 - Medición de tiempos de entrega)
# ==============================================================================
class Entrega(models.Model):
    """Marca de tiempo de entrega final al comensal para auditoría de tiempos de servicio"""
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name='entregas')
    ticket = models.ForeignKey(Ticket, on_delete=models.SET_NULL, null=True, blank=True, related_name='entregas')
    usuario_entrega = models.ForeignKey(User, on_delete=models.PROTECT, related_name='entregas_realizadas', null=True, blank=True)
    fecha_hora_entrega = models.DateTimeField(auto_now_add=True)
    observaciones = models.CharField(max_length=200, blank=True, null=True)

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError
        if self.pedido:
            if self.pedido.estado == 'CANCELADO':
                raise ValidationError("No se puede registrar entrega para un pedido cancelado.")
            if self.pedido.estado not in ['LISTO', 'ENTREGADO']:
                raise ValidationError(f"El pedido #{self.pedido.id} debe estar en estado 'LISTO' para ser entregado (estado actual: {self.pedido.get_estado_display()}) (RF13.1).")
            if not self.pk and Entrega.objects.filter(pedido=self.pedido).exists():
                raise ValidationError(f"El pedido #{self.pedido.id} ya registra una entrega previa (RF13.4).")
        if self.observaciones:
            from ventas.utils import sanitizar_observacion
            self.observaciones = sanitizar_observacion(self.observaciones, max_length=200)

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def get_ubicacion(self):
        """Retorna la ubicación operativa formal de la comanda (RF11 / RF13)"""
        if self.pedido and self.pedido.venta:
            return self.pedido.venta.get_ubicacion_despacho()
        return "Retiro Rápido / Mostrador"

    def get_punto_venta(self):
        """Retorna el Punto de Venta donde se despachó el pedido (RF13.2)"""
        if self.pedido and self.pedido.venta:
            if self.pedido.venta.punto_venta:
                return self.pedido.venta.punto_venta
            if self.pedido.venta.mesa and self.pedido.venta.mesa.punto_venta:
                return self.pedido.venta.mesa.punto_venta
        if self.ticket and self.ticket.punto_venta:
            return self.ticket.punto_venta
        return None

    def get_tiempo_desde_creacion_minutos(self):
        """Retorna los minutos transcurridos desde que se generó la comanda hasta su entrega final (RF13 / RF16)"""
        if self.pedido and self.pedido.creado_en and self.fecha_hora_entrega:
            delta = self.fecha_hora_entrega - self.pedido.creado_en
            return max(0.0, round(delta.total_seconds() / 60.0, 1))
        return 0.0

    def get_tiempo_desde_creacion_segundos(self):
        """Retorna los segundos transcurridos desde la creación del pedido hasta su entrega (RF13 / RF16)"""
        if self.pedido and self.pedido.creado_en and self.fecha_hora_entrega:
            delta = self.fecha_hora_entrega - self.pedido.creado_en
            return max(0, int(delta.total_seconds()))
        return 0

    def get_tiempo_desde_listo_minutos(self):
        """Retorna los minutos transcurridos desde que el pedido estuvo listo hasta su entrega (RF16)"""
        if self.pedido and self.pedido.fecha_listo and self.fecha_hora_entrega:
            delta = self.fecha_hora_entrega - self.pedido.fecha_listo
            return max(0.0, round(delta.total_seconds() / 60.0, 1))
        return None

    def get_tiempo_desde_listo_segundos(self):
        """Retorna los segundos transcurridos desde que el pedido estuvo listo hasta su entrega (RF16)"""
        if self.pedido and self.pedido.fecha_listo and self.fecha_hora_entrega:
            delta = self.fecha_hora_entrega - self.pedido.fecha_listo
            return max(0, int(delta.total_seconds()))
        return None

    def __str__(self):
        return f"Entrega Pedido #{self.pedido.id} ({self.fecha_hora_entrega.strftime('%H:%M:%S')}) - {self.get_ubicacion()}"

    class Meta:
        verbose_name = "Entrega de Pedido"
        verbose_name_plural = "Entregas de Pedidos"
        ordering = ['-fecha_hora_entrega']
        indexes = [
            models.Index(fields=['fecha_hora_entrega']),
        ]


# ==============================================================================
# 16. CONSUMO INTERNO DE TRABAJADORES (RF12 - Registro de Fiado / Consumo Personal)
# ==============================================================================
class ConsumoInterno(models.Model):
    """Registro de colaciones o consumos de colaboradores para descuento de personal / fiado (RF10)"""
    ESTADOS = [
        ('REGISTRADO', 'Registrado / Pendiente Descuento'),
        ('DESCONTADO', 'Descontado por Planilla'),
        ('ANULADO', 'Anulado'),
    ]
    TIPOS_CONSUMO = [
        ('FIADO', 'Fiado / Descuento Planilla'),
        ('COLACION', 'Colación Autorizada'),
        ('CORTESIA', 'Cortesía Institucional'),
    ]
    empleado = models.ForeignKey(User, on_delete=models.PROTECT, related_name='consumos_internos', help_text="Trabajador beneficiario")
    punto_venta = models.ForeignKey(PuntoVenta, on_delete=models.PROTECT, related_name='consumos_internos', help_text="Local donde se consumió")
    total = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    estado = models.CharField(max_length=20, choices=ESTADOS, default='REGISTRADO')
    tipo_consumo = models.CharField(max_length=20, choices=TIPOS_CONSUMO, default='FIADO', help_text="Modalidad de consumo (RF10.2)")
    registrado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='consumos_registrados', help_text="Cajero/Admin que registró (RF10.2)")
    caja = models.ForeignKey('Caja', on_delete=models.SET_NULL, null=True, blank=True, related_name='consumos_internos', help_text="Caja operativa del turno")
    fecha_hora = models.DateTimeField(auto_now_add=True)
    observaciones = models.TextField(blank=True, null=True)
    descontado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='consumos_liquidados', help_text="Supervisor que liquidó")
    fecha_hora_descuento = models.DateTimeField(null=True, blank=True)

    def recalcular_total(self):
        from django.db.models import Sum
        total_calc = self.detalles.aggregate(total=Sum('subtotal'))['total'] or Decimal('0.00')
        self.total = total_calc
        self.save(update_fields=['total'])
        return self.total

    def __str__(self):
        nombre = self.empleado.get_full_name() or self.empleado.username
        return f"Consumo #{self.id} - {nombre} (${self.total:,.0f})"

    class Meta:
        verbose_name = "Consumo Interno"
        verbose_name_plural = "Consumos Internos"
        ordering = ['-fecha_hora']
        indexes = [
            models.Index(fields=['empleado', 'estado', 'tipo_consumo']),
            models.Index(fields=['fecha_hora', 'estado']),
        ]


# ==============================================================================
# 17. DETALLE DE CONSUMO INTERNO
# ==============================================================================
class DetalleConsumoInterno(models.Model):
    """Productos y cantidades consumidas por el colaborador"""
    consumo = models.ForeignKey(ConsumoInterno, on_delete=models.CASCADE, related_name='detalles')
    producto = models.ForeignKey(Producto, on_delete=models.PROTECT, related_name='detalles_consumo_interno')
    cantidad = models.PositiveIntegerField(default=1)
    precio_unitario = models.DecimalField(max_digits=10, decimal_places=2)
    subtotal = models.DecimalField(max_digits=10, decimal_places=2)

    def __str__(self):
        return f"{self.cantidad}x {self.producto.nombre} en Consumo #{self.consumo.id}"

    class Meta:
        verbose_name = "Detalle de Consumo Interno"
        verbose_name_plural = "Detalles de Consumos Internos"


# ==============================================================================
# 18. ALERTAS DE TRASLADO DE PERSONAL (Gestión y Auditoría de Trabajadores)
# ==============================================================================
class AlertaTraslado(models.Model):
    """Alerta generada cuando un trabajador es trasladado o reasignado a otro punto de venta"""
    empleado = models.ForeignKey(User, on_delete=models.CASCADE, related_name='alertas_traslado')
    punto_venta_origen = models.ForeignKey(PuntoVenta, on_delete=models.SET_NULL, null=True, blank=True, related_name='traslados_salientes')
    punto_venta_destino = models.ForeignKey(PuntoVenta, on_delete=models.CASCADE, null=True, blank=True, related_name='traslados_entrantes')
    autorizado_por = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='traslados_autorizados')
    motivo = models.CharField(max_length=255, blank=True, null=True, default="Reasignación operativa de personal")
    fecha_hora = models.DateTimeField(auto_now_add=True)
    leida = models.BooleanField(default=False)

    def __str__(self):
        nombre = self.empleado.get_full_name() or self.empleado.username
        origen = self.punto_venta_origen.nombre if self.punto_venta_origen else "Sin Asignar"
        destino = self.punto_venta_destino.nombre if self.punto_venta_destino_id else "Sin Asignar"
        return f"Alerta Traslado: {nombre} ({origen} -> {destino})"

    class Meta:
        verbose_name = "Alerta de Traslado"
        verbose_name_plural = "Alertas de Traslado"
        ordering = ['-fecha_hora']
        indexes = [
            models.Index(fields=['leida', 'fecha_hora']),
        ]

# ==============================================================================
# 19. CONVENIOS Y PASES HUESPEDES (CABANAS, DESAYUNO INCLUIDO Y DESCUENTOS QR)
# ==============================================================================
class ConvenioHuesped(models.Model):
    """Pases y convenios para visitantes y huespedes de cabanas de Parque Safari (RF13 / Tarea 7)"""
    TIPOS_BENEFICIO = [
        ('DESAYUNO_INCLUIDO', 'Desayuno Incluido (100% Bonificado)'),
        ('DESCUENTO_PORCENTAJE', 'Descuento Porcentual'),
        ('DESCUENTO_MONTO', 'Descuento Monto Fijo ($)'),
    ]
    codigo_qr = models.CharField(max_length=64, unique=True, db_index=True, help_text="Codigo unico de barra o QR")
    numero_cabana = models.CharField(max_length=50, help_text="Ej: Cabana 12, Suite Los Leones")
    nombre_titular = models.CharField(max_length=150, help_text="Nombre del huesped o titular de la reserva")
    rut_titular = models.CharField(max_length=15, blank=True, null=True, help_text="RUT o pasaporte")
    tipo_beneficio = models.CharField(max_length=30, choices=TIPOS_BENEFICIO, default='DESAYUNO_INCLUIDO')
    valor_descuento = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('100.00'), help_text="100 para desayuno total, % descuento o monto en pesos")
    limite_diario = models.PositiveIntegerField(default=1, help_text="Numero maximo de consumos bonificados por dia")
    fecha_checkin = models.DateField(default=timezone.now)
    fecha_checkout = models.DateField()
    activo = models.BooleanField(default=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    def es_valido_hoy(self):
        """Verifica que el pase este activo y dentro de las fechas de estadia"""
        hoy = timezone.localdate()
        return self.activo and (self.fecha_checkin <= hoy <= self.fecha_checkout)

    def consumos_hoy_count(self):
        """Calcula cuantas veces ha utilizado el beneficio durante la jornada de hoy"""
        hoy = timezone.localdate()
        return self.consumos.filter(fecha_hora__date=hoy).count()

    def puede_consumir_hoy(self):
        """Valida si aun le quedan consumos disponibles hoy"""
        return self.es_valido_hoy() and (self.consumos_hoy_count() < self.limite_diario)

    @property
    def token_qr_firmado(self):
        """Retorna el pase QR completo sellado con HMAC-SHA256 (`CODIGO:FIRMA`)."""
        from ventas.utils import generar_firma_qr_convenio
        return f"{self.codigo_qr}:{generar_firma_qr_convenio(self.codigo_qr)}"

    def __str__(self):
        return f"{self.numero_cabana} - {self.nombre_titular} [{self.codigo_qr}] ({self.get_tipo_beneficio_display()})"

    class Meta:
        verbose_name = "Convenio / Pase Huesped"
        verbose_name_plural = "Convenios / Pases Huespedes"
        ordering = ['-creado_en']


# ==============================================================================
# 20. REGISTRO DE CONSUMOS DE HUESPEDES (Auditoria y Trazabilidad)
# ==============================================================================
class ConsumoHuesped(models.Model):
    """Anotacion detallada de consumos de desayunos y descuentos aplicados a huespedes de cabanas"""
    convenio = models.ForeignKey(ConvenioHuesped, on_delete=models.CASCADE, related_name='consumos')
    ticket = models.ForeignKey('Ticket', on_delete=models.SET_NULL, null=True, blank=True, related_name='consumos_huesped')
    venta = models.ForeignKey('Venta', on_delete=models.SET_NULL, null=True, blank=True, related_name='consumos_huesped')
    monto_original = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    monto_bonificado = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    monto_pagado = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'))
    fecha_hora = models.DateTimeField(auto_now_add=True)
    registrado_por = models.ForeignKey(User, on_delete=models.PROTECT, related_name='consumos_huesped_registrados')
    observaciones = models.CharField(max_length=255, blank=True, null=True)

    def __str__(self):
        return f"Consumo {self.convenio.numero_cabana} - Bonificado: ${self.monto_bonificado:,.0f} ({self.fecha_hora.strftime('%d/%m/%Y %H:%M')})"

    class Meta:
        verbose_name = "Consumo de Huesped"
        verbose_name_plural = "Consumos de Huespedes"
        ordering = ['-fecha_hora']
        indexes = [
            models.Index(fields=['convenio', 'fecha_hora']),
        ]


# ==============================================================================
# 21. OFERTAS DE TEMPORADA (Activacion / Desactivacion por Administrador)
# ==============================================================================
class OfertaTemporada(models.Model):
    """Campanas, promociones y ofertas gestionadas por el Administrador con reglas flexibles"""
    TIPOS_CAMPANA = [
        ('GENERAL', 'Descuento General de Temporada'),
        ('MEDIO_PAGO', 'Descuento por Medio de Pago (Tarjeta/Efectivo)'),
        ('SEGUNDA_UNIDAD', 'Segunda Unidad a Precio Especial'),
        ('HAPPY_HOUR', 'Happy Hour / Franja Horaria'),
    ]

    MEDIOS_PAGO_CHOICES = [
        ('TODOS', 'Todos los medios de pago'),
        ('DEBITO', 'Tarjeta de Débito (Redcompra)'),
        ('CREDITO', 'Tarjeta de Crédito (Transbank/Bancos)'),
        ('EFECTIVO', 'Efectivo'),
        ('TRANSFERENCIA', 'Transferencia Bancaria'),
    ]

    nombre = models.CharField(max_length=120)
    descripcion = models.TextField(blank=True, null=True)
    tipo_campana = models.CharField(max_length=25, choices=TIPOS_CAMPANA, default='GENERAL')
    descuento_porcentaje = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.00'), help_text="Porcentaje de descuento global (0 - 100)")
    medio_pago_requerido = models.CharField(max_length=25, choices=MEDIOS_PAGO_CHOICES, default='TODOS', help_text="Medio de pago requerido para activar la promoción")
    banco_convenio = models.CharField(max_length=100, blank=True, null=True, help_text="Banco o tarjeta específica (ej. BancoEstado, Santander, Tarjeta Safari)")
    precio_segunda_unidad = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, help_text="Precio fijo de la segunda unidad (ej: 1, 5, 500)")
    monto_minimo_compra = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'), help_text="Monto mínimo de ticket para aplicar")
    tope_descuento_clp = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0.00'), help_text="Tope máximo de descuento en pesos (0 = sin tope)")
    limite_usos = models.PositiveIntegerField(default=0, help_text="Límite máximo de usos permitidos (0 = ilimitado)")
    usos_actuales = models.PositiveIntegerField(default=0, help_text="Usos registrados hasta el momento")
    hora_inicio = models.TimeField(null=True, blank=True, help_text="Hora inicio para Happy Hour")
    hora_fin = models.TimeField(null=True, blank=True, help_text="Hora fin para Happy Hour")
    dias_aplicables = models.CharField(max_length=50, default='TODOS', help_text="Días aplicables (TODOS, o LUN,MIE,VIE)")
    fecha_inicio = models.DateField(default=timezone.now)
    fecha_fin = models.DateField()
    activa = models.BooleanField(default=False, help_text="Interruptor maestro de activacion")
    categoria_aplicable = models.ForeignKey('Categoria', on_delete=models.SET_NULL, null=True, blank=True, related_name='ofertas_temporada', help_text="Categoria especifica o en blanco para toda la carta")
    producto_especifico = models.ForeignKey('Producto', on_delete=models.SET_NULL, null=True, blank=True, related_name='ofertas_asociadas', help_text="Producto específico si aplica")
    creada_en = models.DateTimeField(auto_now_add=True)

    def es_vigente(self, ahora=None):
        if not self.activa:
            return False
        if ahora is None:
            ahora_local = timezone.localtime()
        elif timezone.is_aware(ahora):
            ahora_local = timezone.localtime(ahora)
        else:
            ahora_local = ahora

        hoy = ahora_local.date()
        f_ini = self.fecha_inicio.date() if isinstance(self.fecha_inicio, datetime.datetime) else self.fecha_inicio
        f_fin = self.fecha_fin.date() if isinstance(self.fecha_fin, datetime.datetime) else self.fecha_fin
        if not (f_ini <= hoy <= f_fin):
            return False
        if self.limite_usos > 0 and self.usos_actuales >= self.limite_usos:
            return False

        dias_raw = (self.dias_aplicables or '').strip().upper()
        if dias_raw and dias_raw != 'TODOS':
            mapa_dias = {
                0: {'LUN', 'LUNES', 'MON', 'MONDAY', '0'},
                1: {'MAR', 'MARTES', 'TUE', 'TUESDAY', '1'},
                2: {'MIE', 'MIÉ', 'MIERCOLES', 'MIÉRCOLES', 'WED', 'WEDNESDAY', '2'},
                3: {'JUE', 'JUEVES', 'THU', 'THURSDAY', '3'},
                4: {'VIE', 'VIERNES', 'FRI', 'FRIDAY', '4'},
                5: {'SAB', 'SÁB', 'SABADO', 'SÁBADO', 'SAT', 'SATURDAY', '5'},
                6: {'DOM', 'DOMINGO', 'SUN', 'SUNDAY', '6'},
            }
            tokens = {t.strip() for t in dias_raw.replace(';', ',').split(',') if t.strip()}
            if tokens and not (tokens & mapa_dias[hoy.weekday()]):
                return False

        if self.hora_inicio is not None or self.hora_fin is not None:
            hora_actual = ahora_local.time()
            if self.hora_inicio is not None and self.hora_fin is not None:
                if self.hora_inicio <= self.hora_fin:
                    if not (self.hora_inicio <= hora_actual <= self.hora_fin):
                        return False
                else:
                    if not (hora_actual >= self.hora_inicio or hora_actual <= self.hora_fin):
                        return False
            elif self.hora_inicio is not None and hora_actual < self.hora_inicio:
                return False
            elif self.hora_fin is not None and hora_actual > self.hora_fin:
                return False

        return True

    def _monto_objetivo_por_alcance(self, total_monto, items=None, producto=None, categoria=None):
        """Determina el monto elegible considerando producto_especifico y categoria_aplicable si están poblados."""
        segunda = self.tipo_campana == 'SEGUNDA_UNIDAD'
        if segunda and (self.precio_segunda_unidad is None or items is None):
            return Decimal('0')
        if not segunda and not self.producto_especifico_id and not self.categoria_aplicable_id:
            return total_monto

        if items is not None:
            monto_elegible = Decimal('0')
            for item in items:
                if isinstance(item, dict):
                    prod = item.get('producto')
                    prod_id = item.get('producto_id') or getattr(prod, 'id', None)
                    cat = item.get('categoria')
                    cat_id = item.get('categoria_id') or getattr(cat, 'id', None) or getattr(prod, 'categoria_id', None)
                    sub = item.get('subtotal')
                    if sub is None:
                        precio = Decimal(str(item.get('precio_aplicado', item.get('precio', 0)) or 0))
                        cant = Decimal(str(item.get('cantidad', 1) or 0))
                        sub = precio * cant
                else:
                    prod = getattr(item, 'producto', None)
                    prod_id = getattr(item, 'producto_id', None) or getattr(prod, 'id', None)
                    cat = getattr(item, 'categoria', None)
                    cat_id = getattr(item, 'categoria_id', None) or getattr(cat, 'id', None) or getattr(prod, 'categoria_id', None)
                    sub = getattr(item, 'subtotal', None)
                    if sub is None:
                        precio = Decimal(str(getattr(item, 'precio_aplicado', getattr(item, 'precio', 0)) or 0))
                        cant = Decimal(str(getattr(item, 'cantidad', 1) or 0))
                        sub = precio * cant

                if self.producto_especifico_id and prod_id != self.producto_especifico_id:
                    continue
                if self.categoria_aplicable_id and cat_id != self.categoria_aplicable_id:
                    continue
                if segunda:
                    # Comparar por producto con el importe ya rebajado evita duplicar un 2x1.
                    cantidad = int(item.get('cantidad', 1) if isinstance(item, dict) else item.cantidad)
                    pares = cantidad // 2
                    if pares and prod:
                        objetivo = (cantidad - pares) * prod.precio_base + pares * self.precio_segunda_unidad
                        monto_elegible += max(Decimal('0'), Decimal(str(sub)) - objetivo)
                else:
                    monto_elegible += Decimal(str(sub or 0))
            return min(max(Decimal('0'), monto_elegible), total_monto)

        if producto is not None or categoria is not None:
            prod_id = getattr(producto, 'id', producto) if producto is not None else None
            cat_id = getattr(categoria, 'id', categoria) if categoria is not None else getattr(producto, 'categoria_id', None)
            if self.producto_especifico_id and prod_id != self.producto_especifico_id:
                return Decimal('0')
            if self.categoria_aplicable_id and cat_id != self.categoria_aplicable_id:
                return Decimal('0')
            return total_monto

        return Decimal('0')

    def calcular_descuento(self, total_monto, medio_pago='TODOS', items=None, producto=None, categoria=None):
        """Calcula el descuento aplicable a un monto dado respetando topes, medios de pago y alcance"""
        if not self.es_vigente():
            return Decimal('0')
        if self.medio_pago_requerido != 'TODOS' and medio_pago != 'TODOS' and self.medio_pago_requerido != medio_pago:
            return Decimal('0')
        total_dec = Decimal(str(total_monto or 0))
        if self.monto_minimo_compra > 0 and total_dec < self.monto_minimo_compra:
            return Decimal('0')

        monto_objetivo = self._monto_objetivo_por_alcance(total_dec, items=items, producto=producto, categoria=categoria)
        if monto_objetivo <= 0:
            return Decimal('0')

        pct = min(max(Decimal(str(self.descuento_porcentaje or 0)), Decimal('0')), Decimal('100'))
        descuento = Decimal('0')
        if self.tipo_campana == 'SEGUNDA_UNIDAD':
            descuento = monto_objetivo.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        elif pct > 0:
            descuento = (monto_objetivo * (pct / Decimal('100'))).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

        if self.tope_descuento_clp > 0 and descuento > self.tope_descuento_clp:
            descuento = self.tope_descuento_clp
        return min(max(Decimal('0'), descuento), monto_objetivo)

    def __str__(self):
        estado = "ACTIVA" if self.activa else "INACTIVA"
        return f"{self.nombre} ({self.descuento_porcentaje}%) [{estado}]"

    class Meta:
        verbose_name = "Oferta de Temporada"
        verbose_name_plural = "Ofertas de Temporada"
        ordering = ['-fecha_inicio']
        indexes = [
            models.Index(fields=['activa', 'fecha_inicio', 'fecha_fin']),
        ]


# ==============================================================================
# 16. PRIVACIDAD, CONSENTIMIENTOS Y RETENCIÓN DE DATOS (LEY 19.628 / 21.719)
# ==============================================================================
class RegistroConsentimiento(models.Model):
    """
    Registro auditable de aceptación explícita (opt-in sin casilla premarcada)
    de Política de Privacidad, Términos Académicos y Cookies de Análisis.
    Registra QUIÉN aceptó, CUÁNDO y sella integridad criptográfica con HMAC-SHA256.
    """
    ORIGENES = [
        ('LOGIN_PORTAL', 'Portal de Acceso'),
        ('MI_PRIVACIDAD', 'Portal Derechos ARCO / Mi Privacidad'),
        ('COOKIE_BANNER', 'Preferencias de Cookies'),
        ('REVOKE_ARCO', 'Revocación / Baja ARCO'),
    ]

    usuario = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='consentimientos',
    )
    username_snapshot = models.CharField(
        max_length=150,
        help_text="Identificador del colaborador o visitante al momento del consentimiento",
    )
    rol_snapshot = models.CharField(max_length=30, blank=True, default='')
    origen = models.CharField(max_length=40, choices=ORIGENES, default='LOGIN_PORTAL')
    version_politica = models.CharField(max_length=30, default='1.0-academica')
    version_terminos = models.CharField(max_length=30, default='1.0-academica')
    acepto_privacidad = models.BooleanField(default=False)
    acepto_terminos = models.BooleanField(default=False)
    acepto_cookies_analisis = models.BooleanField(default=False)
    aceptado_en = models.DateTimeField(default=timezone.now, db_index=True)
    ip_hash = models.CharField(
        max_length=64,
        blank=True,
        default='',
        help_text="Resumen SHA-256 con sal de la IP cliente para minimizar exposición de datos de red",
    )
    user_agent_hash = models.CharField(max_length=64, blank=True, default='')
    hash_integridad = models.CharField(
        max_length=64,
        blank=True,
        default='',
        help_text="Firma HMAC-SHA256 que garantiza inmutabilidad de la prueba de consentimiento",
    )

    def save(self, *args, **kwargs):
        if not self.aceptado_en:
            self.aceptado_en = timezone.now()
        if not self.hash_integridad:
            from ventas.security import firmar_registro_consentimiento
            self.hash_integridad = firmar_registro_consentimiento(
                username=self.username_snapshot,
                version_politica=self.version_politica,
                version_terminos=self.version_terminos,
                acepto_privacidad=self.acepto_privacidad,
                acepto_terminos=self.acepto_terminos,
                acepto_cookies_analisis=self.acepto_cookies_analisis,
                timestamp_iso=self.aceptado_en.isoformat(),
            )
        super().save(*args, **kwargs)

    def es_integro(self):
        from ventas.security import verificar_integridad_consentimiento
        return verificar_integridad_consentimiento(self)

    def __str__(self):
        estado = "ACEPTADO" if (self.acepto_privacidad and self.acepto_terminos) else "REVOCADO/PARCIAL"
        return f"[{estado}] {self.username_snapshot} @ {self.aceptado_en:%Y-%m-%d %H:%M} ({self.origen})"

    class Meta:
        verbose_name = "Registro de Consentimiento y Privacidad"
        verbose_name_plural = "Registros de Consentimiento y Privacidad"
        ordering = ['-aceptado_en']
        indexes = [
            models.Index(fields=['username_snapshot', 'aceptado_en'], name='idx_cons_user_fecha'),
        ]


def registrar_evento_consentimiento(
    request,
    usuario=None,
    username_override='',
    origen='LOGIN_PORTAL',
    acepto_privacidad=False,
    acepto_terminos=False,
    acepto_cookies_analisis=False,
    minimizar_metadatos=False,
):
    """Registra de forma centralizada un evento verificable de aceptación o actualización ARCO/Cookies."""
    from ventas.security import (
        VERSION_POLITICA_ACTUAL,
        VERSION_TERMINOS_ACTUAL,
        hash_dato_sensible,
        obtener_ip_segura,
    )

    user_obj = usuario if (usuario and getattr(usuario, 'is_authenticated', False)) else None
    username_val = username_override or (user_obj.username if user_obj else 'visitante_anonimo')
    perfil = getattr(user_obj, 'perfil', None) if user_obj else None
    rol_val = perfil.rol if perfil else ('ANONIMO' if not user_obj else 'SIN_ROL')
    if minimizar_metadatos or request is None:
        ip_h = ''
        ua_h = ''
    else:
        ip_h = hash_dato_sensible(obtener_ip_segura(request), contexto='consent-ip')
        ua_h = hash_dato_sensible(request.META.get('HTTP_USER_AGENT', ''), contexto='consent-ua')

    return RegistroConsentimiento.objects.create(
        usuario=user_obj,
        username_snapshot=username_val[:150],
        rol_snapshot=rol_val[:30],
        origen=origen,
        version_politica=VERSION_POLITICA_ACTUAL,
        version_terminos=VERSION_TERMINOS_ACTUAL,
        acepto_privacidad=bool(acepto_privacidad),
        acepto_terminos=bool(acepto_terminos),
        acepto_cookies_analisis=bool(acepto_cookies_analisis),
        ip_hash=ip_h,
        user_agent_hash=ua_h,
    )


def anonimizar_datos_usuario(usuario, request=None, motivo='Solicitud de eliminación ARCO'):
    """
    Anonimiza datos personales identificables (PII) del usuario y su perfil conservando
    la integridad referencial contable/académica de ventas o jornadas históricas.
    """
    from ventas.security import hash_dato_sensible

    anon_tag = hash_dato_sensible(f"{usuario.id}:{usuario.username}:{timezone.now().isoformat()}", contexto='anon')[:12]
    nuevo_username = f"anon_{anon_tag}"

    if request is not None:
        registrar_evento_consentimiento(
            request=request,
            usuario=None,
            username_override=f"{nuevo_username} (baja)",
            origen='REVOKE_ARCO',
            acepto_privacidad=False,
            acepto_terminos=False,
            acepto_cookies_analisis=False,
            minimizar_metadatos=True,
        )

    usuario.first_name = 'Usuario'
    usuario.last_name = 'Anonimizado'
    usuario.email = ''
    usuario.username = nuevo_username
    usuario.is_active = False
    usuario.set_unusable_password()
    usuario.save(update_fields=['first_name', 'last_name', 'email', 'username', 'is_active', 'password'])

    perfil = getattr(usuario, 'perfil', None)
    if perfil:
        perfil.rut = None
        perfil.telefono = ''
        perfil.activo = False
        perfil.save(update_fields=['rut', 'telefono', 'activo'])

    RegistroConsentimiento.objects.filter(usuario=usuario).update(
        usuario=None,
        username_snapshot=nuevo_username,
        ip_hash='',
        user_agent_hash='',
    )
    return nuevo_username


def purgar_datos_por_retencion(dias_consentimiento=365, dias_inactivos=180):
    """
    Ejecuta las reglas automáticas de retención definida:
    - Depura huellas IP/User-Agent de registros con antigüedad mayor a logs_seguridad_ip (30 días).
    - Elimina registros de preferencias de cookies anónimos antiguos (> 30 días) y auditorías expiradas (> dias_consentimiento).
    - Anonimiza cuentas desactivadas sin actividad reciente mayor a `dias_inactivos`.
    """
    from ventas.security import RETENCION_DATOS_DIAS

    ahora = timezone.now()
    dias_ip = int(RETENCION_DATOS_DIAS.get('logs_seguridad_ip', 30))
    limite_ip = ahora - timedelta(days=dias_ip)
    limite_cons = ahora - timedelta(days=int(dias_consentimiento))
    limite_inact = ahora - timedelta(days=int(dias_inactivos))

    eliminados_cookies, _ = RegistroConsentimiento.objects.filter(
        origen='COOKIE_BANNER',
        usuario__isnull=True,
        aceptado_en__lt=limite_ip,
    ).delete()

    hashes_ip_purgados = RegistroConsentimiento.objects.filter(
        aceptado_en__lt=limite_ip,
    ).filter(
        models.Q(ip_hash__gt='') | models.Q(user_agent_hash__gt='')
    ).update(ip_hash='', user_agent_hash='')

    eliminados_antiguos, _ = RegistroConsentimiento.objects.filter(
        aceptado_en__lt=limite_cons,
    ).delete()

    perfiles_inactivos = PerfilEmpleado.objects.filter(
        activo=False,
        usuario__is_active=False,
        fecha_cambio_clave__lt=limite_inact,
    ).exclude(usuario__username__startswith='anon_').select_related('usuario')

    anonimizados = 0
    for perfil in perfiles_inactivos:
        anonimizar_datos_usuario(perfil.usuario, motivo='Retención académica expirada')
        anonimizados += 1

    return {
        'cookies_anonimas_purgadas': eliminados_cookies,
        'hashes_ip_purgados': hashes_ip_purgados,
        'consentimientos_expirados_purgados': eliminados_antiguos,
        'cuentas_anonimizadas_retencion': anonimizados,
    }




class LecturaPedidoListo(models.Model):
    """Acuse por colaborador y estación; leer un aviso no entrega la comanda."""
    usuario = models.ForeignKey(User, on_delete=models.CASCADE, related_name='lecturas_pedidos_listos')
    pedido = models.ForeignKey(Pedido, on_delete=models.CASCADE, related_name='lecturas_listo')
    estacion = models.CharField(max_length=10, choices=[('COCINA', 'Cocina'), ('BARRA', 'Barra'), ('GENERAL', 'General')])
    leida_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['usuario', 'pedido', 'estacion'], name='unique_lectura_pedido_estacion')]


class ConfiguracionBeneficioTrabajador(models.Model):
    """Configuración global vigente de tarifa y tope diario para descuento a trabajadores en POS."""
    porcentaje_descuento = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('50.00'),
        help_text="Porcentaje de descuento global por defecto para trabajadores (0-100%).",
    )
    tope_diario_pedidos = models.PositiveIntegerField(
        default=2,
        help_text="Máximo de pedidos con descuento trabajador permitidos por persona en el día.",
    )
    actualizado_en = models.DateTimeField(auto_now=True)
    actualizado_por = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='configuraciones_beneficio_trabajador',
    )

    @classmethod
    def obtener_vigente(cls):
        """Retorna el registro singleton vigente o lo crea con los valores por defecto (50% y tope 2)."""
        obj = cls.objects.order_by('id').first()
        if obj is None:
            obj, _ = cls.objects.get_or_create(
                id=1,
                defaults={
                    'porcentaje_descuento': Decimal('50.00'),
                    'tope_diario_pedidos': 2,
                },
            )
        return obj

    def clean(self):
        from django.core.exceptions import ValidationError
        super().clean()
        if self.porcentaje_descuento is None or self.porcentaje_descuento < Decimal('0') or self.porcentaje_descuento > Decimal('100'):
            raise ValidationError({'porcentaje_descuento': 'El porcentaje global debe estar entre 0% y 100%.'})
        if not self.tope_diario_pedidos or not (1 <= int(self.tope_diario_pedidos) <= 50):
            raise ValidationError({'tope_diario_pedidos': 'El tope diario debe estar entre 1 y 50 pedidos.'})

    def __str__(self):
        return f"Tarifa Trabajador {self.porcentaje_descuento}% (Tope {self.tope_diario_pedidos}/día)"

    class Meta:
        verbose_name = "Configuración Beneficio Trabajador"
        verbose_name_plural = "Configuración Beneficio Trabajador"
