"""Paso 9 — Excel por proveedor (con y sin formato), OC estándar intacta y HD CSV sin rechazados."""

import csv
import io
from types import SimpleNamespace

import openpyxl

from app.extensions import db
from app.models import FormatoProveedor
from app.services import hojas_compra as hc
from integrations.formato_proveedor import generar_archivo
from tests.fixtures_hojas import SEMANA_PASADA, agregar, entrar, mundo  # noqa: F401


def _hoja(m, proveedor=None, nombre=None):
    items = [{'producto_id': str(m.producto.id), 'cantidad': '3', 'proyecto': 'Lobby'},
             {'descripcion': 'CableAna', 'sku_proveedor': 'CB-1', 'cantidad': '2', 'costo_unitario': '10',
              'proyecto': 'Lobby'}]
    hoja, _ = agregar(m, m.ana, proveedor, nombre, items=items, ahora=SEMANA_PASADA)
    _, (rechazado,) = agregar(m, m.beto, proveedor, nombre, ahora=SEMANA_PASADA, items=[
        {'descripcion': 'CableBeto', 'sku_proveedor': 'BT-9', 'cantidad': '1', 'proyecto': 'Bodega'}])
    hc.rechazar_item(rechazado, m.gus, 'No')
    db.session.commit()
    return hoja.id


def _filas(data):
    return [list(f) for f in openpyxl.load_workbook(io.BytesIO(data)).active.iter_rows(values_only=True)]


def test_excel_con_formato_del_proveedor(client, mundo):
    db.session.add(FormatoProveedor(
        proveedor_id=mundo.prov.id, organizacion_id=mundo.org.id, tipo_archivo='xlsx', nombre_archivo='OC-{id}',
        activo=True, columnas=[
            {'campo': 'sku_proveedor', 'header': 'SKU'}, {'campo': 'descripcion', 'header': 'Desc'},
            {'campo': 'cantidad_solicitada', 'header': 'Cant'}, {'campo': 'solicitante', 'header': 'Pide'},
            {'campo': 'proyecto_descripcion', 'header': 'Proyecto'},
            {'campo': 'orden.proveedor.nombre', 'header': 'Proveedor'}]))
    db.session.commit()
    hid = _hoja(mundo, mundo.prov)
    entrar(client, mundo.vera)
    r = client.get(f'/hojas-compra/{hid}/excel')
    assert r.status_code == 200 and 'attachment' in r.headers['Content-Disposition']
    assert _filas(r.data) == [
        ['SKU', 'Desc', 'Cant', 'Pide', 'Proyecto', 'Proveedor'],
        ['FN-7781', 'Tornillo 1/4', '3', 'Ana Prueba (ana)', 'Lobby', 'Ferretería Norte'],
        ['CB-1', 'CableAna', '2', 'Ana Prueba (ana)', 'Lobby', 'Ferretería Norte'],
    ]


def test_excel_sin_formato_usa_columnas_por_defecto(client, mundo):
    hid = _hoja(mundo, nombre='Tlapalería Juárez')
    entrar(client, mundo.gus)
    filas = _filas(client.get(f'/hojas-compra/{hid}/excel').data)
    assert filas[0] == ['Proveedor', 'SKU del proveedor', 'Descripción', 'Cantidad', 'Costo unitario',
                        'Subtotal', 'Solicitante', 'Proyecto']
    assert [f[2] for f in filas[1:]] == ['Tornillo 1/4', 'CableAna']


def test_excel_requiere_ver_completa(client, mundo):
    hid = _hoja(mundo, mundo.prov)
    entrar(client, mundo.ana)
    assert client.get(f'/hojas-compra/{hid}/excel').status_code == 403


def test_oc_estandar_sigue_omitiendo_filas_sin_producto():
    formato = SimpleNamespace(tipo_archivo='csv', columnas=[{'campo': 'producto.codigo', 'header': 'Código'},
                                                            {'campo': 'cantidad_solicitada', 'header': 'Cant'}])
    orden = SimpleNamespace(detalles=[
        SimpleNamespace(id=9, producto=None),
        SimpleNamespace(id=10, producto=SimpleNamespace(codigo='A1'), cantidad_solicitada=2)])
    archivo, mimetype, omitidos = generar_archivo(orden, formato)
    assert mimetype.startswith('text/csv') and omitidos == ['Detalle #9 sin producto']
    assert list(csv.reader(io.StringIO(archivo.decode('utf-8')))) == [['Código', 'Cant'], ['A1', '2']]


def test_hd_csv_excluye_rechazados_y_usa_sku_proveedor(client, mundo):
    hid = _hoja(mundo, None, 'Home Depot')
    entrar(client, mundo.admin)
    r = client.get(f'/proyecto-oc/{hid}/exportar-hd-csv')
    assert r.status_code == 200
    filas = list(csv.reader(io.StringIO(r.data.decode('utf-8'))))
    assert filas[0] == ['Item Number', 'Quantity']
    assert sorted(filas[1:]) == [['CB-1', '2'], ['FN-7781', '3']]


def test_hd_csv_solo_para_hojas_de_home_depot(client, mundo):
    hid = _hoja(mundo, mundo.prov)
    entrar(client, mundo.admin)
    r = client.get(f'/proyecto-oc/{hid}/exportar-hd-csv')
    assert r.status_code == 302 and f'/hojas-compra/{hid}' in r.headers['Location']


def test_botones_pdf_y_csv_hd_en_la_hoja(client, mundo):
    hd, otra = _hoja(mundo, None, 'Home Depot'), _hoja(mundo, mundo.prov)
    entrar(client, mundo.admin)
    h_hd = client.get(f'/hojas-compra/{hd}').data.decode()
    h_otra = client.get(f'/hojas-compra/{otra}').data.decode()
    assert f'/proyecto-oc/{hd}/pdf' in h_hd and f'/proyecto-oc/{hd}/exportar-hd-csv' in h_hd
    assert f'/proyecto-oc/{otra}/pdf' in h_otra and 'exportar-hd-csv' not in h_otra
