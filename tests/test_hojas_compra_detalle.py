"""Paso 6 — detalle de hoja, quitar y cambiar cantidad por rutas."""

from app.extensions import db
from app.helpers import now_mx
from app.models import ProyectoOC, ProyectoOCDetalle
from tests.fixtures_hojas import SEMANA_PASADA, agregar, entrar, mundo  # noqa: F401


def test_cada_quien_ve_lo_suyo_y_ver_completa_todo(client, mundo):
    hoja, _ = agregar(mundo, mundo.ana, mundo.prov, ahora=now_mx())
    agregar(mundo, mundo.beto, mundo.prov, ahora=now_mx())
    hid = hoja.id
    entrar(client, mundo.ana)
    html = client.get(f'/hojas-compra/{hid}').data.decode('utf-8')
    assert 'CableAna' in html and 'CableBeto' not in html
    entrar(client, mundo.vera)
    html = client.get(f'/hojas-compra/{hid}').data.decode('utf-8')
    assert 'CableAna' in html and 'CableBeto' in html
    assert 'Ana Prueba (ana)' in html and 'Beto Prueba (beto)' in html


def test_otra_org_sin_permiso_y_oc_legada(client, mundo):
    hoja, _ = agregar(mundo, mundo.ana, mundo.prov, ahora=now_mx())
    hid = hoja.id
    legada = ProyectoOC(nombre_proyecto='Legada', creador_id=mundo.admin.id, organizacion_id=mundo.org.id)
    db.session.add(legada)
    db.session.commit()
    lid = legada.id
    entrar(client, mundo.beta_admin)
    assert client.get(f'/hojas-compra/{hid}').status_code == 404
    entrar(client, mundo.nadie)
    assert client.get(f'/hojas-compra/{hid}').status_code == 403
    entrar(client, mundo.admin)
    assert client.get(f'/hojas-compra/{lid}').status_code == 404
    assert f'/hojas-compra/{hid}' in client.get('/proyectos-oc').data.decode('utf-8')


def test_quitar_propio_y_ajeno(client, mundo):
    _, (mio,) = agregar(mundo, mundo.ana, mundo.prov, ahora=now_mx())
    _, (ajeno,) = agregar(mundo, mundo.beto, mundo.prov, ahora=now_mx())
    mio_id, ajeno_id = mio.id, ajeno.id
    entrar(client, mundo.ana)
    assert client.post(f'/hojas-compra/detalle/{ajeno_id}/quitar').status_code == 404
    assert client.post(f'/hojas-compra/detalle/{mio_id}/quitar').status_code == 302
    assert db.session.get(ProyectoOCDetalle, mio_id) is None
    entrar(client, mundo.gus)
    assert client.post(f'/hojas-compra/detalle/{ajeno_id}/quitar').status_code == 302
    assert db.session.get(ProyectoOCDetalle, ajeno_id) is None


def test_cantidad_en_hoja_cerrada_solo_baja(client, mundo):
    hoja, (mio,) = agregar(mundo, mundo.ana, mundo.prov, ahora=SEMANA_PASADA)
    hid, mio_id = hoja.id, mio.id
    entrar(client, mundo.ana)
    assert f'/hojas-compra/{hid}' in client.get('/proyectos-oc').data.decode('utf-8')  # hojas anteriores
    assert client.post(f'/hojas-compra/detalle/{mio_id}/cantidad', data={'cantidad': '5'}).status_code == 302
    db.session.expire_all()
    assert db.session.get(ProyectoOCDetalle, mio_id).cantidad == 2
    assert client.post(f'/hojas-compra/detalle/{mio_id}/cantidad', data={'cantidad': '1'}).status_code == 302
    db.session.expire_all()
    assert db.session.get(ProyectoOCDetalle, mio_id).cantidad == 1
