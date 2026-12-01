"""Paso 8 — aviso por envío, rechazo por artículo, volver a solicitar y marcar enviada."""

from app.extensions import db
from app.helpers import now_mx
from app.models import Notificacion, ProyectoOC, ProyectoOCDetalle
from app.services import hojas_compra as hc
from tests.fixtures_hojas import SEMANA_PASADA, agregar, entrar, mundo  # noqa: F401


def _notifs(user):
    return Notificacion.query.filter_by(user_id=user.id).all()


def test_cada_envio_avisa_a_gestion_una_vez(client, mundo):
    entrar(client, mundo.ana)
    r = client.post('/hojas-compra/agregar', data={
        'proveedor_id': str(mundo.prov.id), 'producto_id[]': ['', ''], 'descripcion[]': ['Lija', 'Brocha'],
        'sku_proveedor[]': ['', ''], 'cantidad[]': ['1', '2'], 'costo_unitario[]': ['', ''],
        'proyecto[]': ['Lobby', 'Lobby']})
    assert r.status_code == 302
    for gestor in (mundo.admin, mundo.gus):
        (n,) = _notifs(gestor)
        assert n.titulo == 'Solicitud de compra — Ferretería Norte'
        assert n.cuerpo == 'Ana Prueba (ana) solicita 2 productos de Ferretería Norte para su aprobación'
    assert _notifs(mundo.ana) == [] and _notifs(mundo.vera) == [] and _notifs(mundo.beto) == []


def test_rechazo_avisa_al_solicitante(client, mundo):
    _, (item,) = agregar(mundo, mundo.beto, mundo.prov, ahora=SEMANA_PASADA)
    iid = item.id
    entrar(client, mundo.gus)
    r = client.post(f'/hojas-compra/detalle/{iid}/rechazar', data={'motivo': 'Fuera de presupuesto'})
    assert r.status_code == 302
    d = db.session.get(ProyectoOCDetalle, iid)
    assert (d.rechazado, d.motivo_rechazo, d.rechazado_por_id) == (True, 'Fuera de presupuesto', mundo.gus.id)
    (n,) = _notifs(mundo.beto)
    assert n.titulo == 'Producto rechazado — Ferretería Norte' and n.cuerpo == 'CableBeto: Fuera de presupuesto'
    entrar(client, mundo.beto)
    assert client.post(f'/hojas-compra/detalle/{iid}/quitar').status_code == 302
    assert db.session.get(ProyectoOCDetalle, iid) is not None  # rechazado: el dueño ya no lo quita


def test_sin_gestion_no_rechaza_y_lo_recibido_no_se_rechaza(client, mundo):
    _, (mio,) = agregar(mundo, mundo.ana, mundo.prov, ahora=SEMANA_PASADA)
    mio_id = mio.id
    entrar(client, mundo.ana)
    assert client.post(f'/hojas-compra/detalle/{mio_id}/rechazar').status_code == 403
    db.session.get(ProyectoOCDetalle, mio_id).cantidad_recibida = 1
    db.session.commit()
    entrar(client, mundo.gus)
    assert client.post(f'/hojas-compra/detalle/{mio_id}/rechazar').status_code == 302
    db.session.expire_all()
    assert db.session.get(ProyectoOCDetalle, mio_id).rechazado is False


def test_volver_a_solicitar_va_a_la_semana_en_curso(client, mundo):
    _, (item,) = agregar(mundo, mundo.beto, mundo.prov, ahora=SEMANA_PASADA)
    iid = item.id
    hc.rechazar_item(item, mundo.gus, 'Otro modelo')
    db.session.commit()
    entrar(client, mundo.beto)
    assert client.post(f'/hojas-compra/detalle/{iid}/solicitar-de-nuevo').status_code == 302
    actual = ProyectoOC.query.filter_by(semana_inicio=hc.inicio_semana()).one()
    (copia,) = actual.detalles
    assert (copia.descripcion, copia.solicitante_id, copia.rechazado) == ('CableBeto', mundo.beto.id, False)
    assert db.session.get(ProyectoOCDetalle, iid).rechazado is True
    assert client.post(f'/hojas-compra/detalle/{iid}/solicitar-de-nuevo').status_code == 302  # no duplica
    db.session.expire_all()
    assert len(ProyectoOC.query.filter_by(semana_inicio=hc.inicio_semana()).one().detalles) == 1
    assert any(n.cuerpo == 'Beto Prueba (beto) solicita 1 productos de Ferretería Norte para su aprobación'
               for n in _notifs(mundo.gus))


def test_marcar_enviada_solo_cerrada_y_rechazo_despues_de_enviar(client, mundo):
    cerrada, (item,) = agregar(mundo, mundo.ana, mundo.prov, ahora=SEMANA_PASADA)
    abierta, _ = agregar(mundo, mundo.ana, mundo.prov, ahora=now_mx())
    cid, aid, iid = cerrada.id, abierta.id, item.id
    entrar(client, mundo.gus)
    assert client.post(f'/hojas-compra/{aid}/enviada').status_code == 302
    assert client.post(f'/hojas-compra/{cid}/enviada').status_code == 302
    db.session.expire_all()
    assert db.session.get(ProyectoOC, aid).estado == 'borrador'
    assert db.session.get(ProyectoOC, cid).estado == 'enviada'
    assert client.post(f'/hojas-compra/detalle/{iid}/rechazar').status_code == 302
    db.session.expire_all()
    assert db.session.get(ProyectoOCDetalle, iid).rechazado is True
