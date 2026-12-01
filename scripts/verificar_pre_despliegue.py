"""Revision reproducible con SQLite en memoria; no lee ni modifica la BD operativa.

Genera vistas de datos ficticios para inspeccion visual y mide consultas antes y
despues de agregar 20 comandas. Ejecutar desde la raiz del proyecto.
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'Venta_safari.settings')


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--servir', action='store_true')
    parser.add_argument('--puerto', type=int, default=8766)
    args = parser.parse_args()
    if not 1024 <= args.puerto <= 65535:
        parser.error('El puerto debe estar entre 1024 y 65535.')
    import Venta_safari.settings as config
    config.DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}}
    config.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    config.SESSION_COOKIE_NAME = f'safari_revision_{args.puerto}'
    config.CSRF_COOKIE_NAME = f'safari_csrf_{args.puerto}'
    config.DEBUG = True
    config.ALLOWED_HOSTS = ['testserver']
    config.SESSION_COOKIE_SECURE = False
    config.CSRF_COOKIE_SECURE = False
    config.SECURE_SSL_REDIRECT = False

    import django
    django.setup()
    from django.contrib.auth.models import User
    from django.core.management import call_command
    from django.db import connection
    from django.test import Client
    from django.test.utils import CaptureQueriesContext
    from django.urls import reverse
    from ventas.models import (
        AlertaTraslado, Caja, Categoria, ConsumoInterno, DetalleConsumoInterno,
        DetallePedido, DetalleVenta, Jornada, Menu, Mesa, Pedido,
        PerfilEmpleado, Producto, PuntoVenta, Venta,
    )

    call_command('migrate', verbosity=0, interactive=False)
    output = ROOT / 'cosas para entregas futuras' / 'revision_pythonanywhere_20261201'
    output.mkdir(parents=True, exist_ok=True)
    local = PuntoVenta.objects.create(nombre='Restaurante Safari de prueba', tipo='Restaurante')
    users = {}
    for role in ('ADMINISTRADOR', 'CAJERO', 'MESERO', 'COCINERO', 'BARRA'):
        user = User.objects.create_user(username='revision_' + role.lower(), first_name='Colaborador de prueba', last_name=role)
        PerfilEmpleado.objects.create(usuario=user, rol=role, punto_venta_actual=local, debe_cambiar_clave=False)
        users[role] = user
    menu = Menu.objects.create(nombre='Carta de prueba', punto_venta=local)
    products = []
    for station, name in (
        ('COCINA', 'Hamburguesa americana con nombre extenso de prueba'),
        ('BARRA', 'Jugo natural grande de prueba'),
    ):
        category = Categoria.objects.create(nombre=station, destino_defecto=station)
        product = Producto.objects.create(nombre=name, categoria=category, precio_base=5000, destino_operativo=station)
        product.puntos_venta.add(local)
        menu.productos.add(product)
        products.append(product)
    mesa = Mesa.objects.create(punto_venta=local, identificador='Terraza 12', estado='OCUPADA')
    for numero in range(2, 7):
        Mesa.objects.create(punto_venta=local, identificador=f'Mesa {numero}')
    jornada = Jornada.objects.create(usuario_apertura=users['ADMINISTRADOR'], estado='ABIERTA')
    caja = Caja.objects.create(jornada=jornada, cajero=users['CAJERO'], punto_venta=local, nombre='Caja de prueba', estado='ABIERTA', monto_apertura=50000)

    def add_order(index, ready=False):
        venta = Venta.objects.create(caja=caja, cajero=users['CAJERO'], punto_venta=local, mesa=mesa if index == 0 else None, total=10000, estado='ABIERTA')
        state = 'LISTO' if ready else 'PENDIENTE'
        pedido = Pedido.objects.create(venta=venta, estado=state, estado_cocina=state, estado_barra=state, observaciones='Sin mayonesa. Revisar cocina y barra.')
        for product in products:
            DetalleVenta.objects.create(venta=venta, producto=product, cantidad=1, precio_aplicado=5000, subtotal=5000)
            DetallePedido.objects.create(pedido=pedido, producto=product, cantidad=1, observaciones='SINMAYONESA' * 9)

    add_order(0, ready=True)
    AlertaTraslado.objects.create(empleado=users['MESERO'], punto_venta_origen=local, punto_venta_destino=local, motivo='Alerta ficticia con texto extenso para comprobar su ajuste en pantallas pequenas.')
    consumo = ConsumoInterno.objects.create(empleado=users['MESERO'], punto_venta=local, caja=caja, registrado_por=users['CAJERO'], total=5000)
    DetalleConsumoInterno.objects.create(consumo=consumo, producto=products[0], cantidad=1, precio_unitario=5000, subtotal=5000)
    routes = [
        ('administrador', 'ADMINISTRADOR'), ('vendedor', 'CAJERO'),
        ('mesero', 'MESERO'), ('cocina', 'COCINERO'), ('barra', 'BARRA'),
        ('api_sincronizacion_estado', 'CAJERO'), ('administrador_consumos', 'ADMINISTRADOR'),
    ]
    clients = {}
    for route, role in routes:
        client = Client()
        client.force_login(users[role])
        clients[route] = client
        warm = client.get(reverse(route))
        if warm.status_code != 200:
            raise RuntimeError(f'{route}: HTTP {warm.status_code}')

    def measure():
        measurements = {}
        for route, _ in routes:
            with CaptureQueriesContext(connection) as queries:
                response = clients[route].get(reverse(route))
            if response.status_code != 200:
                raise RuntimeError(f'{route}: HTTP {response.status_code}')
            measurements[route] = len(queries)
        return measurements

    before = measure()
    for index in range(1, 21):
        add_order(index, ready=index % 3 == 0)
    after = measure()
    metrics = {'motor': 'SQLite en memoria', 'comandas_antes': 1, 'comandas_despues': 21, 'consultas_antes': before, 'consultas_despues': after, 'vistas': []}
    for route, _ in routes:
        if route.startswith('api_'):
            continue
        response = clients[route].get(reverse(route))
        html = response.content.decode('utf-8').replace('"/static/', '"' + (ROOT / 'static').as_uri() + '/')
        file = output / f'{route}.html'
        file.write_text(html, encoding='utf-8')
        metrics['vistas'].append(str(file))
    metrics_file = output / 'verificacion_local.json'
    metrics_file.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(metrics, ensure_ascii=True, indent=2))
    growing = {route: (before[route], after[route]) for route in before if after[route] > before[route]}
    if growing:
        raise RuntimeError(f'Consultas que crecen con las comandas: {growing}')
    if args.servir:
        # Solo datos ficticios en memoria, contrasenas inutilizables y socket loopback.
        # No instala rutas ni accesos en el proyecto o en su base real.
        from django.conf import settings
        from django.contrib.auth import login
        from django.contrib.staticfiles.handlers import StaticFilesHandler
        from django.core.wsgi import get_wsgi_application
        from django.http import HttpResponse, HttpResponseForbidden
        from django.shortcuts import redirect
        from django.urls import clear_url_caches, path
        from wsgiref.simple_server import make_server
        from Venta_safari.urls import urlpatterns as application_urls

        destinations = {route: role for route, role in routes if not route.startswith('api_')}
        destinations['crear_ticket'] = 'CAJERO'

        def review_index(request):
            links = ''.join(f'<li><a href="{name}/">{name}</a></li>' for name in destinations)
            return HttpResponse('<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Revision aislada Safari</title></head><body><h1>Datos ficticios: revision previa al despliegue</h1><ul>' + links + '</ul></body></html>')

        def review_login(request, screen):
            if request.META.get('REMOTE_ADDR') != '127.0.0.1' or screen not in destinations:
                return HttpResponseForbidden()
            login(request, users[destinations[screen]], backend='django.contrib.auth.backends.ModelBackend')
            return redirect(screen)

        sys.modules[__name__].urlpatterns = [
            path('__revision__/', review_index),
            path('__revision__/<str:screen>/', review_login),
            *application_urls,
        ]
        settings.ROOT_URLCONF = __name__
        settings.ALLOWED_HOSTS = ['localhost', '127.0.0.1']
        clear_url_caches()
        print(f'Revision TEMPORAL: http://127.0.0.1:{args.puerto}/__revision__/', flush=True)
        print('Detener con Ctrl+C; todos los datos de prueba se descartan.', flush=True)
        with make_server('127.0.0.1', args.puerto, StaticFilesHandler(get_wsgi_application())) as server:
            server.serve_forever()


if __name__ == '__main__':
    main()
