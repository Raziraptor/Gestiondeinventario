"""Paso 4 — tarjetas de la semana y captura por rutas (reloj real: la hoja es la de la semana en curso)."""

from decimal import Decimal

from app.extensions import db
from app.models import Proveedor, ProyectoOC, ProyectoOCDetalle
from app.services import hojas_compra as hc
from tests.fixtures_hojas import entrar, mundo  # noqa: F401


def _hojas():
    return ProyectoOC.query.filter(ProyectoOC.semana_inicio.isnot(None)).all()


def _form(proveedor_id=None, nombre=None, **listas):
    data = {'producto_id[]': [''], 'descripcion[]': ['Lija fina'], 'sku_proveedor[]': ['LJ-120'],
            'cantidad[]': ['5'], 'costo_unitario[]': ['4.50'], 'proyecto[]': ['Lobby']}
    data.update(listas)
    if proveedor_id:
        data['proveedor_id'] = str(proveedor_id)
    if nombre:
        data['nombre'] = nombre
    return data


def test_tarjeta_por_cada_proveedor_registrado(client, mundo):
    entrar(client, mundo.admin)
    html = client.get('/proyectos-oc').data.decode('utf-8')
    assert 'Ferretería Norte' in html and 'Aceros del Sur' in html
    assert 'Agrega tus productos' in html
    assert 'Proveedor Beta Secreto' not in html


def test_captura_crea_la_hoja_y_guarda_solicitante_y_sku(client, mundo):
    entrar(client, mundo.ana)
    r = client.post('/hojas-compra/agregar', data=_form(
        mundo.prov.id, **{'producto_id[]': [str(mundo.producto.id), ''], 'descripcion[]': ['', 'Lija fina'],
                          'sku_proveedor[]': ['', 'LJ-120'], 'cantidad[]': ['3', '5'],
                          'costo_unitario[]': ['', '4.50'], 'proyecto[]': ['Lobby', 'Lobby']}))
    assert r.status_code == 302
    (hoja,) = _hojas()
    assert (hoja.proveedor_id, hoja.semana_inicio, hoja.estado) == (mundo.prov.id, hc.inicio_semana(), 'borrador')
    cat, ext = sorted(hoja.detalles, key=lambda d: d.id)
    assert (cat.producto_id, cat.sku_proveedor, cat.costo_unitario, cat.cantidad) == (
        mundo.producto.id, 'FN-7781', Decimal('2.50'), 3)
    assert (ext.descripcion_nuevo, ext.sku_proveedor, ext.costo_unitario) == ('Lija fina', 'LJ-120', Decimal('4.50'))
    assert {d.solicitante_id for d in hoja.detalles} == {mundo.ana.id}
    assert {d.proveedor_sugerido for d in hoja.detalles} == {'Ferretería Norte'}


def test_mismo_proveedor_por_tarjeta_o_por_nombre_usa_una_hoja(client, mundo):
    entrar(client, mundo.ana)
    client.post('/hojas-compra/agregar', data=_form(mundo.prov.id))
    entrar(client, mundo.beto)
    client.post('/hojas-compra/agregar', data=_form(nombre='  ferretería   NORTE '))
    (hoja,) = _hojas()
    assert ProyectoOCDetalle.query.filter_by(proyecto_oc_id=hoja.id).count() == 2


def test_otro_proveedor_no_registrado(client, mundo):
    total_prov = Proveedor.query.count()
    entrar(client, mundo.ana)
    html = client.get('/hojas-compra/agregar?nombre=Tlapaler%C3%ADa%20Ju%C3%A1rez').data.decode('utf-8')
    assert 'Proveedor no registrado' in html
    assert client.post('/hojas-compra/agregar', data=_form(nombre='Tlapalería Juárez')).status_code == 302
    (hoja,) = _hojas()
    assert hoja.proveedor_id is None and hoja.proveedor_nombre == 'Tlapalería Juárez'
    assert Proveedor.query.count() == total_prov
    html = client.get('/proyectos-oc').data.decode('utf-8')
    assert 'Tlapalería Juárez' in html


def test_validacion_no_crea_hoja(client, mundo):
    entrar(client, mundo.ana)
    r = client.post('/hojas-compra/agregar', data=_form(mundo.prov.id, **{'cantidad[]': ['0']}))
    assert r.status_code == 400
    assert _hojas() == []


def test_sin_permiso_u_otra_org(client, mundo):
    entrar(client, mundo.nadie)
    assert client.get(f'/hojas-compra/agregar?proveedor_id={mundo.prov.id}').status_code == 403
    entrar(client, mundo.vera)
    assert client.post('/hojas-compra/agregar', data=_form(mundo.prov.id)).status_code == 403
    entrar(client, mundo.beta_admin)
    assert client.post('/hojas-compra/agregar', data=_form(mundo.prov.id)).status_code == 302
    assert _hojas() == []
    db.session.rollback()
