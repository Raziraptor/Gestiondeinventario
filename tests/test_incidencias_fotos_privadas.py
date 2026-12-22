import os

from app.extensions import db
from app.models.incidencias import PendienteFoto
from tests.fixtures_incidencias import crear_incidencia, entrar, mundo, png_bytes, uploads_tmp  # noqa: F401


def _con_foto(m, uploads_tmp, nombre='a1b2c3d4e5f60718293a4b5c6d7e8f90.png'):
    inc = crear_incidencia(m.org, m.creador, pendientes=(('Fuga', m.depto_a),))
    carpeta = uploads_tmp / 'incidencias' / str(m.org.id)
    carpeta.mkdir(parents=True)
    (carpeta / nombre).write_bytes(png_bytes().getvalue())
    db.session.add(PendienteFoto(pendiente_id=inc.pendientes[0].id, path=f'uploads/incidencias/{m.org.id}/{nombre}'))
    db.session.commit()
    return inc, f'/incidencias/foto/{m.org.id}/{nombre}'


def test_sin_sesion_no_hay_foto(client, mundo, uploads_tmp):
    _, url = _con_foto(mundo, uploads_tmp)
    r = client.get(url)
    assert r.status_code == 302 and '/login' in r.headers['Location']


def test_quien_ve_la_incidencia_recibe_la_foto(client, mundo, uploads_tmp):
    _, url = _con_foto(mundo, uploads_tmp)
    entrar(client, mundo.enc_a)                       # encargado del departamento del pendiente
    r = client.get(url)
    assert r.status_code == 200 and r.mimetype == 'image/png' and 'private' in r.headers['Cache-Control']


def test_otra_organizacion_y_otro_departamento_no_la_ven(client, mundo, uploads_tmp):
    _, url = _con_foto(mundo, uploads_tmp)
    entrar(client, mundo.admin_beta)
    assert client.get(url).status_code == 404
    client.post('/logout')
    entrar(client, mundo.ajeno)                       # de la misma org, sin relación con la incidencia
    assert client.get(url).status_code == 404


def test_ruta_inventada_o_con_traversal_da_404(client, mundo, uploads_tmp):
    _con_foto(mundo, uploads_tmp)
    entrar(client, mundo.admin)
    org = mundo.org.id
    for nombre in ('no-existe.png', '..%2f..%2f.env', 'a1b2c3d4e5f60718293a4b5c6d7e8f90.exe'):
        assert client.get(f'/incidencias/foto/{org}/{nombre}').status_code == 404


def test_el_detalle_usa_la_ruta_protegida(client, mundo, uploads_tmp):
    inc, url = _con_foto(mundo, uploads_tmp)
    entrar(client, mundo.admin)
    html = client.get(f'/incidencias/{inc.id}').data.decode()
    assert url in html and '/static/uploads/incidencias/' not in html
