"""Paso 10 — recepción por artículo: cada quien lo suyo, gestión todo, rechazados fuera."""

from app.extensions import db
from app.models import Movimiento, ProyectoOC, ProyectoOCDetalle, Stock
from app.services import hojas_compra as hc
from tests.fixtures_hojas import SEMANA_PASADA, agregar, entrar, mundo  # noqa: F401


def _hoja_enviada(m):
    items = [{'producto_id': str(m.producto.id), 'cantidad': '3', 'proyecto': 'Lobby'},
             {'descripcion': 'CableAna', 'cantidad': '2', 'proyecto': 'Lobby'}]
    hoja, (cat, ext) = agregar(m, m.ana, m.prov, items=items, ahora=SEMANA_PASADA)
    _, (ajeno,) = agregar(m, m.beto, m.prov, ahora=SEMANA_PASADA)
    ids = (hoja.id, cat.id, ext.id, ajeno.id)
    db.session.get(ProyectoOC, ids[0]).estado = 'enviada'
    db.session.commit()
    return ids


def _estado(hid):
    db.session.expire_all()
    return db.session.get(ProyectoOC, hid).estado


def test_cada_quien_recibe_lo_suyo_y_gestion_el_resto(client, mundo):
    hid, cat, ext, ajeno = _hoja_enviada(mundo)
    alm = str(mundo.almacen.id)
    entrar(client, mundo.ana)
    html = client.get(f'/hojas-compra/{hid}/recibir').data.decode('utf-8')
    assert 'Tornillo 1/4' in html and 'CableBeto' not in html
    r = client.post(f'/hojas-compra/{hid}/recibir', data={'almacen_id': alm, f'recibir_{cat}': '3', f'recibir_{ajeno}': '1'})
    assert r.status_code == 302
    assert Stock.query.filter_by(producto_id=mundo.producto.id, almacen_id=mundo.almacen.id).one().cantidad == 3
    assert Movimiento.query.filter_by(producto_id=mundo.producto.id, tipo='entrada').count() == 1
    assert db.session.get(ProyectoOCDetalle, ajeno).cantidad_recibida == 0
    assert _estado(hid) == 'recibida_parcial'
    assert client.post(f'/hojas-compra/{hid}/recibir', data={'almacen_id': alm, f'recibir_{ext}': '2'}).status_code == 302
    db.session.expire_all()
    assert db.session.get(ProyectoOCDetalle, ext).cantidad_recibida == 2
    assert Stock.query.filter_by(almacen_id=mundo.almacen.id).count() == 1
    entrar(client, mundo.gus)
    assert client.post(f'/hojas-compra/{hid}/recibir', data={'almacen_id': alm, f'recibir_{ajeno}': '2'}).status_code == 302
    assert _estado(hid) == 'recibida'


def test_rechazado_no_se_recibe_ni_bloquea(client, mundo):
    hid, cat, ext, ajeno = _hoja_enviada(mundo)
    hc.rechazar_item(db.session.get(ProyectoOCDetalle, ajeno), mundo.gus, 'No')
    db.session.commit()
    entrar(client, mundo.gus)
    r = client.post(f'/hojas-compra/{hid}/recibir', data={
        'almacen_id': str(mundo.almacen.id), f'recibir_{cat}': '3', f'recibir_{ext}': '2', f'recibir_{ajeno}': '2'})
    assert r.status_code == 302
    db.session.expire_all()
    assert db.session.get(ProyectoOCDetalle, ajeno).cantidad_recibida == 0
    assert _estado(hid) == 'recibida'


def test_mismo_producto_de_dos_solicitantes_un_solo_stock(client, mundo):
    items = [{'producto_id': str(mundo.producto.id), 'cantidad': '3', 'proyecto': 'Lobby'}]
    hoja, (a,) = agregar(mundo, mundo.ana, mundo.prov, items=items, ahora=SEMANA_PASADA)
    _, (b,) = agregar(mundo, mundo.beto, mundo.prov, items=items, ahora=SEMANA_PASADA)
    hid, aid, bid = hoja.id, a.id, b.id
    db.session.get(ProyectoOC, hid).estado = 'enviada'
    db.session.commit()
    entrar(client, mundo.gus)
    r = client.post(f'/hojas-compra/{hid}/recibir', data={
        'almacen_id': str(mundo.almacen.id), f'recibir_{aid}': '3', f'recibir_{bid}': '3'})
    assert r.status_code == 302
    (stock,) = Stock.query.filter_by(producto_id=mundo.producto.id, almacen_id=mundo.almacen.id).all()
    assert stock.cantidad == 6
    assert _estado(hid) == 'recibida'


def test_sin_enviar_no_se_recibe(client, mundo):
    hoja, (item,) = agregar(mundo, mundo.ana, mundo.prov, ahora=SEMANA_PASADA)
    hid, iid = hoja.id, item.id
    entrar(client, mundo.ana)
    r = client.post(f'/hojas-compra/{hid}/recibir', data={'almacen_id': str(mundo.almacen.id), f'recibir_{iid}': '2'})
    assert r.status_code == 302
    db.session.expire_all()
    assert db.session.get(ProyectoOCDetalle, iid).cantidad_recibida == 0
