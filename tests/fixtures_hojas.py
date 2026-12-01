"""Fixtures y helpers de tests/test_hojas_compra_*.py (blueprint hojas-compra-semanales).

Uso: from tests.fixtures_hojas import mundo, entrar, agregar, AHORA, SEMANA_PASADA  # noqa: F401
pytest encuentra el fixture `mundo` importado en el namespace del módulo de test.
"""

from datetime import datetime
from types import SimpleNamespace

import pytest

from app.extensions import db
from app.models import Almacen, Organizacion, Producto, Proveedor, User
from app.services import hojas_compra as hc
from tests.conftest import do_login, do_logout

PASSWORD = 'Pass1234!'
# Martes 01/12/2026 12:00 (hora de México): semana del viernes 27/11 al jueves 03/12/2026.
AHORA = datetime(2026, 12, 1, 12, 0, 0)
JUEVES_FIN = datetime(2026, 12, 3, 23, 59, 59)
VIERNES_INICIO = datetime(2026, 12, 4, 0, 0, 0)
# Semana ya cerrada para cualquier reloj real posterior a enero de 2026 (viernes 09/01 a jueves 15/01).
SEMANA_PASADA = datetime(2026, 1, 14, 12, 0, 0)


def _usuario(username, org, rol='user', **perms):
    u = User(username=username, email=f'{username}@hojas.test', rol=rol, organizacion_id=org.id,
             nombre_completo=f'{username.capitalize()} Prueba', **perms)
    u.set_password(PASSWORD)
    db.session.add(u)
    db.session.commit()
    return u


@pytest.fixture
def mundo(app):
    org = Organizacion(nombre='Org Hojas', codigo_invitacion='HOJA01')
    beta = Organizacion(nombre='Org Hojas Beta', codigo_invitacion='HOJA02')
    db.session.add_all([org, beta])
    db.session.commit()
    m = SimpleNamespace(org=org, beta=beta)
    m.admin = _usuario('admin_h', org, rol='admin')
    m.ana = _usuario('ana', org, perm_create_oc_proyecto=True)
    m.beto = _usuario('beto', org, perm_create_oc_proyecto=True)
    m.vera = _usuario('vera', org, perm_ver_hojas_compra=True)
    m.gus = _usuario('gus', org, perm_create_oc_proyecto=True, perm_gestionar_hojas_compra=True)
    m.nadie = _usuario('nadie', org)
    m.beta_admin = _usuario('admin_hb', beta, rol='admin')
    m.prov = Proveedor(nombre='Ferretería Norte', organizacion_id=org.id)
    m.prov2 = Proveedor(nombre='Aceros del Sur', organizacion_id=org.id)
    m.prov_beta = Proveedor(nombre='Proveedor Beta Secreto', organizacion_id=beta.id)
    db.session.add_all([m.prov, m.prov2, m.prov_beta])
    db.session.commit()
    m.producto = Producto(nombre='Tornillo 1/4', codigo='TOR-14', precio_unitario=2.5, organizacion_id=org.id,
                          proveedor_id=m.prov.id, sku_proveedor='FN-7781')
    m.almacen = Almacen(nombre='Bodega Central', organizacion_id=org.id)
    db.session.add_all([m.producto, m.almacen])
    db.session.commit()
    return m


def entrar(client, user):
    """Cierra la sesión anterior (login no cambia de usuario si ya hay sesión) y entra como `user`."""
    do_logout(client)
    return do_login(client, user.username, PASSWORD)


def agregar(m, user, proveedor=None, nombre=None, items=None, ahora=AHORA):
    """Captura vía servicio (sin rutas) y hace commit. Por omisión un artículo fuera de catálogo
    'Cable<Usuario>' (2 piezas, $10, proyecto 'Lobby')."""
    prov, nom, clave = hc.resolver_proveedor(m.org.id, proveedor_id=proveedor.id if proveedor else None,
                                             nombre=nombre)
    preparados = hc.preparar_items(m.org.id, items or [{
        'descripcion': f'Cable{user.username.capitalize()}', 'cantidad': '2',
        'costo_unitario': '10', 'proyecto': 'Lobby'}])
    hoja = hc.obtener_o_crear_hoja(m.org.id, user.id, prov, nom, clave, ahora)
    nuevos = hc.agregar_items(hoja, user, preparados, ahora)
    db.session.commit()
    return hoja, nuevos
