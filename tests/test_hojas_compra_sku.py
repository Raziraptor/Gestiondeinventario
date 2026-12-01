"""Paso 2 — SKU del proveedor en alta y edición de producto."""

from app.extensions import db
from app.models import Producto
from tests.conftest import do_login


def test_formulario_muestra_el_campo(client, admin_user):
    do_login(client, admin_user.username)
    html = client.get('/producto/nuevo').data.decode('utf-8')
    assert 'name="sku_proveedor"' in html


def test_alta_y_edicion_guardan_sku(client, org, admin_user):
    do_login(client, admin_user.username)
    r = client.post('/producto/nuevo', data={'nombre': 'Tornillo', 'codigo': 'TOR-9', 'sku_proveedor': '  FN-1 '})
    assert r.status_code == 302
    p = Producto.query.filter_by(codigo='TOR-9').one()
    assert p.sku_proveedor == 'FN-1'
    r = client.post(f'/producto/editar/{p.id}', data={'nombre': 'Tornillo', 'codigo': 'TOR-9', 'sku_proveedor': ''})
    assert r.status_code == 302
    db.session.expire_all()
    assert db.session.get(Producto, p.id).sku_proveedor is None
