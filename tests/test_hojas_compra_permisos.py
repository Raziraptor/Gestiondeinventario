"""Paso 5 — los dos permisos nuevos en el panel de admin y su efecto en el acceso."""

from app.extensions import db
from app.models import User
from tests.fixtures_hojas import entrar, mundo  # noqa: F401


def test_panel_muestra_los_interruptores(client, mundo):
    entrar(client, mundo.admin)
    html = client.get('/admin_panel').data.decode('utf-8')
    assert 'data-perm="perm_ver_hojas_compra"' in html
    assert 'data-perm="perm_gestionar_hojas_compra"' in html


def test_api_y_formulario_guardan(client, mundo):
    entrar(client, mundo.admin)
    r = client.post(f'/api/permisos/{mundo.ana.id}', json={'perm': 'perm_gestionar_hojas_compra', 'value': True})
    assert r.status_code == 200 and r.get_json()['ok'] is True
    assert db.session.get(User, mundo.ana.id).perm_gestionar_hojas_compra is True
    r = client.post(f'/admin_panel/update/{mundo.beto.id}',
                    data={'perm_create_oc_proyecto': 'y', 'perm_ver_hojas_compra': 'y'})
    assert r.status_code == 302
    db.session.expire_all()
    beto = db.session.get(User, mundo.beto.id)
    assert (beto.perm_ver_hojas_compra, beto.perm_gestionar_hojas_compra) == (True, False)


def test_ver_sin_capturar_entra_pero_no_captura(client, mundo):
    entrar(client, mundo.vera)
    assert client.get('/proyectos-oc').status_code == 200
    assert client.get(f'/hojas-compra/agregar?proveedor_id={mundo.prov.id}').status_code == 403
    entrar(client, mundo.nadie)
    assert client.get('/proyectos-oc').status_code == 302


def test_menu_muestra_oc_proyectos_a_quien_ve_hojas(client, mundo):
    entrar(client, mundo.vera)
    assert 'OC Proyectos' in client.get('/notificaciones').data.decode('utf-8')
    entrar(client, mundo.nadie)
    assert 'OC Proyectos' not in client.get('/notificaciones').data.decode('utf-8')
