from django.urls import reverse

from ventas.models import Categoria, DetallePedido, Mesa, Pedido, Producto, Ticket, Venta
from ventas.test_suites.base import SafariDemoTestCase


class ServicioPorEstacionTests(SafariDemoTestCase):
    def setUp(self):
        super().setUp()
        _, caja = self.abrir_jornada_y_caja(self.pv_central, self.cajero_user, self.admin_user)
        self.mesa = Mesa.objects.create(identificador="Mixta", punto_venta=self.pv_central)
        self.mesa.ocupar(usuario=self.mesero_user)
        venta = Venta.objects.create(
            caja=caja, cajero=self.cajero_user, punto_venta=self.pv_central,
            modalidad="MESA", estado="ABIERTA", mesa=self.mesa, total=6000,
        )
        self.pedido = Pedido.objects.create(venta=venta)
        for estacion in ("COCINA", "BARRA"):
            categoria = Categoria.objects.create(nombre=f"Mixto {estacion}", destino_defecto=estacion)
            producto = Producto.objects.create(
                nombre=f"Producto {estacion}", destino_operativo=estacion,
                categoria=categoria, precio_base=3000,
            )
            DetallePedido.objects.create(pedido=self.pedido, producto=producto, cantidad=1)
            Ticket.objects.create(pedido=self.pedido, codigo=f"MIX-{estacion}", tipo_destino=estacion)

    def cambiar(self, estacion, estado, codigo=200):
        respuesta = self.client.post(
            reverse("cambiar_estado_pedido"),
            {"pedido_id": self.pedido.pk, "nuevo_estado": estado, "estacion": estacion},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(respuesta.status_code, codigo, respuesta.content)
        self.pedido.refresh_from_db()
        return respuesta.json()

    def preparar(self, estacion):
        self.client.force_login(self.admin_user)
        self.cambiar(estacion, "EN_PREPARACION")
        self.cambiar(estacion, "LISTO")
        self.client.force_login(self.mesero_user)

    def verificar_botones(self, estaciones):
        pagina = self.client.get(reverse("mesero"))
        self.assertEqual(pagina.status_code, 200)
        activos = pagina.context["pedidos_mesa_activos_data"][str(self.mesa.pk)]
        self.assertEqual(activos[0]["estaciones_listas"], estaciones)
        claves = [f"{self.pedido.pk}:{estacion}" for estacion in estaciones]
        self.assertContains(pagina, f'data-ready-keys="{",".join(claves)}"')
        for estacion in estaciones:
            self.assertContains(pagina, f'name="estacion" value="{estacion}"')
        delta = self.client.get(reverse("api_sincronizacion_estado")).json()
        self.assertCountEqual([item["key"] for item in delta["listos_detalle"]], claves)

    def test_servir_barra_antes_de_cocina_sin_cerrar_comanda(self):
        self.client.force_login(self.cajero_user)
        self.cambiar("BARRA", "LISTO", 403)
        self.preparar("BARRA")
        self.assertIsNone(self.pedido.fecha_listo)
        self.verificar_botones(["BARRA"])
        self.cambiar("COCINA", "ENTREGADO", 400)
        parcial = self.cambiar("BARRA", "ENTREGADO")
        self.assertEqual(parcial["estado_global"], "EN_PREPARACION")
        self.assertEqual(self.pedido.estado_cocina, "PENDIENTE")
        self.assertEqual(self.pedido.estado_barra, "ENTREGADO")
        self.assertFalse(self.pedido.entregas.exists())
        self.assertEqual(self.pedido.tickets.get(tipo_destino="BARRA").estado, "FINALIZADO")
        self.cambiar("BARRA", "ENTREGADO", 400)
        self.preparar("COCINA")
        self.assertIsNotNone(self.pedido.fecha_listo)
        self.verificar_botones(["COCINA"])
        self.cambiar("COCINA", "ENTREGADO")
        self.assertEqual(self.pedido.estado, "ENTREGADO")
        self.assertEqual(self.pedido.entregas.count(), 1)

    def test_dos_estaciones_listas_se_sirven_independientes(self):
        self.preparar("COCINA")
        self.preparar("BARRA")
        self.verificar_botones(["COCINA", "BARRA"])
        self.cambiar("INEXISTENTE", "ENTREGADO", 400)
        self.cambiar("COCINA", "ENTREGADO")
        self.assertEqual(self.pedido.estado, "LISTO")
        self.verificar_botones(["BARRA"])
        self.cambiar("BARRA", "ENTREGADO")
        self.assertEqual(self.pedido.entregas.count(), 1)
