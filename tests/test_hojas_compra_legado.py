"""Paso 7 — rutas legadas ante hojas semanales y visibilidad en PDF y reporte Excel."""

import io

import openpyxl
from reportlab import rl_config

from app.extensions import db
from app.models import ProyectoOC, ProyectoOCDetalle, SolicitudAprobacion, User
from tests.fixtures_hojas import SEMANA_PASADA, agregar, entrar, mundo  # noqa: F401


def _hoja_con_dos(m):
    hoja, _ = agregar(m, m.ana, m.prov, ahora=SEMANA_PASADA)
    agregar(m, m.beto, m.prov, ahora=SEMANA_PASADA)
    return hoja.id


def test_ver_legado_redirige_a_la_hoja(client, mundo):
    hid = _hoja_con_dos(mundo)
    entrar(client, mundo.ana)
    r = client.get(f'/proyecto-oc/{hid}')
    assert r.status_code == 302 and r.headers['Location'].endswith(f'/hojas-compra/{hid}')


def test_acciones_legadas_no_tocan_la_hoja(client, mundo):
    hid = _hoja_con_dos(mundo)
    entrar(client, mundo.admin)
    for accion in ('editar', 'solicitar-aprobacion', 'enviar', 'cancelar'):
        r = client.post(f'/proyecto-oc/{hid}/{accion}', data={})
        assert r.status_code == 302 and f'/hojas-compra/{hid}' in r.headers['Location'], accion
    r = client.get(f'/proyecto-oc/{hid}/recibir')
    assert r.status_code == 302 and f'/hojas-compra/{hid}' in r.headers['Location']
    db.session.expire_all()
    hoja = db.session.get(ProyectoOC, hid)
    assert hoja.estado == 'borrador' and len(hoja.detalles) == 2
    assert SolicitudAprobacion.query.count() == 0


def test_hd_csv_de_hoja_de_otra_org_es_404_para_super_admin(client, mundo):
    hid = _hoja_con_dos(mundo)
    sa = User(username='super_h', email='super_h@hojas.test', rol='super_admin', organizacion_id=None)
    sa.set_password('Pass1234!')
    db.session.add(sa)
    db.session.commit()
    entrar(client, sa)
    assert client.get(f'/proyecto-oc/{hid}/exportar-hd-csv').status_code == 404


def test_nueva_oc_legada_redirige_a_las_tarjetas(client, mundo):
    entrar(client, mundo.ana)
    r = client.get('/proyecto-oc/nueva')
    assert r.status_code == 302 and '/proyectos-oc' in r.headers['Location']


def test_pdf_filtra_por_solicitante(client, mundo, monkeypatch):
    monkeypatch.setattr(rl_config, 'pageCompression', 0)  # texto legible dentro del PDF
    hid = _hoja_con_dos(mundo)
    _, (rech,) = agregar(mundo, mundo.ana, mundo.prov, ahora=SEMANA_PASADA,
                         items=[{'descripcion': 'CableRechazado', 'cantidad': '1', 'proyecto': 'Lobby'}])
    rech.rechazado = True
    db.session.commit()
    entrar(client, mundo.ana)
    pdf = client.get(f'/proyecto-oc/{hid}/pdf').data
    assert b'CableAna' in pdf and b'CableBeto' not in pdf and b'CableRechazado' not in pdf
    entrar(client, mundo.gus)
    pdf = client.get(f'/proyecto-oc/{hid}/pdf').data
    assert b'CableAna' in pdf and b'CableBeto' in pdf and b'CableRechazado' not in pdf
    solo_beto, _ = agregar(mundo, mundo.beto, mundo.prov2, ahora=SEMANA_PASADA)
    sid = solo_beto.id
    entrar(client, mundo.ana)
    assert client.get(f'/proyecto-oc/{sid}/pdf').status_code == 404


def test_reporte_excel_y_lista_filtran(client, mundo):
    _hoja_con_dos(mundo)
    legada = ProyectoOC(nombre_proyecto='Legada visible', creador_id=mundo.admin.id, organizacion_id=mundo.org.id)
    db.session.add(legada)
    db.session.flush()
    db.session.add(ProyectoOCDetalle(proyecto_oc_id=legada.id, descripcion_nuevo='ItemLegado', cantidad=1,
                                     costo_unitario=1))
    _, (rech,) = agregar(mundo, mundo.ana, mundo.prov, ahora=SEMANA_PASADA,
                         items=[{'descripcion': 'CableRechazado', 'cantidad': '1', 'proyecto': 'Lobby'}])
    rech.rechazado = True
    db.session.commit()
    entrar(client, mundo.ana)
    r = client.get('/proyecto-oc/exportar.xlsx')
    ws = openpyxl.load_workbook(io.BytesIO(r.data))['Artículos']
    descripciones = {fila[4] for fila in ws.iter_rows(min_row=2, values_only=True)}
    assert {'CableAna', 'ItemLegado'} <= descripciones
    assert 'CableBeto' not in descripciones and 'CableRechazado' not in descripciones
    html = client.get('/proyectos-oc').data.decode('utf-8')
    assert 'Legada visible' in html and 'CableBeto' not in html
