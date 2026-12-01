"""Paso 3 — semana, normalización, carrera de la primera captura, validación y visibilidad."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from app.extensions import db
from app.models import Proveedor, ProyectoOC, ProyectoOCDetalle
from app.services import hojas_compra as hc
from tests.fixtures_hojas import AHORA, JUEVES_FIN, SEMANA_PASADA, VIERNES_INICIO, agregar, mundo  # noqa: F401


def test_limites_de_semana():
    assert hc.inicio_semana(AHORA) == date(2026, 11, 27)
    assert hc.inicio_semana(JUEVES_FIN) == date(2026, 11, 27)
    assert hc.inicio_semana(VIERNES_INICIO) == date(2026, 12, 4)
    assert hc.inicio_semana(datetime(2026, 11, 27, 0, 0, 0)) == date(2026, 11, 27)
    assert hc.cierre_semana(date(2026, 11, 27)) == JUEVES_FIN


def test_hoja_abierta_hasta_jueves_2359_y_cerrada_el_viernes(mundo):
    hoja, _ = agregar(mundo, mundo.ana, mundo.prov, ahora=AHORA)
    assert hc.hoja_abierta(hoja, JUEVES_FIN)
    assert not hc.hoja_abierta(hoja, VIERNES_INICIO)
    with pytest.raises(ValueError):
        hc.agregar_items(hoja, mundo.ana, hc.preparar_items(mundo.org.id, [
            {'descripcion': 'Tarde', 'cantidad': '1', 'proyecto': 'Lobby'}]), VIERNES_INICIO)
    nueva, _ = agregar(mundo, mundo.ana, mundo.prov, ahora=VIERNES_INICIO)
    assert nueva.id != hoja.id and nueva.semana_inicio == date(2026, 12, 4)


def test_nombres_iguales_comparten_hoja_y_nunca_crean_proveedor(mundo):
    total_prov = Proveedor.query.count()
    a, _ = agregar(mundo, mundo.ana, mundo.prov)
    b, _ = agregar(mundo, mundo.beto, nombre='  ferretería   NORTE ')
    assert a.id == b.id
    c, _ = agregar(mundo, mundo.ana, nombre='Tlapalería Juárez')
    d, _ = agregar(mundo, mundo.beto, nombre='TLAPALERÍA  juárez')
    assert c.id == d.id and c.proveedor_id is None and c.proveedor_nombre == 'Tlapalería Juárez'
    assert Proveedor.query.count() == total_prov
    nuevo = Proveedor(nombre='Tlapalería JUÁREZ', organizacion_id=mundo.org.id)
    db.session.add(nuevo)
    db.session.commit()
    e, _ = agregar(mundo, mundo.ana, nuevo)
    assert e.id == c.id and e.proveedor_id == nuevo.id
    with pytest.raises(ValueError):
        hc.resolver_proveedor(mundo.org.id, proveedor_id=mundo.prov_beta.id)


def test_carrera_de_la_primera_captura_reusa_la_hoja(mundo, monkeypatch):
    prov, nombre, clave = hc.resolver_proveedor(mundo.org.id, proveedor_id=mundo.prov.id)
    primera = hc.obtener_o_crear_hoja(mundo.org.id, mundo.ana.id, prov, nombre, clave, AHORA)
    primera_id = primera.id
    real, llamadas = hc._buscar_hoja, []

    def ciega_la_primera_vez(*args):
        llamadas.append(args)
        return None if len(llamadas) == 1 else real(*args)

    monkeypatch.setattr(hc, '_buscar_hoja', ciega_la_primera_vez)
    segunda = hc.obtener_o_crear_hoja(mundo.org.id, mundo.beto.id, prov, nombre, clave, AHORA)
    assert segunda.id == primera_id and len(llamadas) == 2
    assert ProyectoOC.query.filter(ProyectoOC.semana_inicio.isnot(None)).count() == 1


def test_validacion_todo_o_nada(mundo):
    org = mundo.org.id
    for malo in ({'descripcion': 'X', 'cantidad': '0', 'proyecto': 'P'},
                 {'descripcion': 'X', 'cantidad': 'dos', 'proyecto': 'P'},
                 {'descripcion': 'X', 'cantidad': '1', 'proyecto': ''},
                 {'descripcion': '', 'cantidad': '1', 'proyecto': 'P'},
                 {'descripcion': 'X', 'cantidad': '1', 'proyecto': 'P', 'costo_unitario': '-1'},
                 {'producto_id': '999999', 'cantidad': '1', 'proyecto': 'P'}):
        with pytest.raises(ValueError):
            hc.preparar_items(org, [{'descripcion': 'Bueno', 'cantidad': '1', 'proyecto': 'P'}, malo])
    with pytest.raises(ValueError):
        hc.preparar_items(org, [])
    (cat,) = hc.preparar_items(org, [{'producto_id': str(mundo.producto.id), 'cantidad': '3', 'proyecto': 'Lobby'}])
    assert (cat['sku_proveedor'], cat['costo_unitario'], cat['descripcion_nuevo']) == ('FN-7781', Decimal('2.50'), None)


def test_visibilidad_y_permisos(mundo):
    hoja, _ = agregar(mundo, mundo.ana, mundo.prov)
    agregar(mundo, mundo.beto, mundo.prov)

    def nombres(u):
        return sorted(d.descripcion for d in hc.detalles_visibles(hoja, u))

    assert nombres(mundo.ana) == ['CableAna']
    assert nombres(mundo.vera) == nombres(mundo.gus) == nombres(mundo.admin) == ['CableAna', 'CableBeto']
    assert nombres(mundo.beta_admin) == []
    assert (hc.puede_capturar(mundo.vera), hc.puede_ver_completa(mundo.vera), hc.puede_gestionar(mundo.vera)) == (
        False, True, False)
    assert (hc.puede_capturar(mundo.gus), hc.puede_ver_completa(mundo.gus), hc.puede_gestionar(mundo.gus)) == (
        True, True, True)
    assert not hc.puede_entrar(mundo.nadie)


def test_quitar_y_cambiar_cantidad(mundo):
    hoja, (mio,) = agregar(mundo, mundo.ana, mundo.prov, ahora=SEMANA_PASADA)
    _, (ajeno,) = agregar(mundo, mundo.beto, mundo.prov, ahora=SEMANA_PASADA)
    ajeno_id = ajeno.id
    with pytest.raises(PermissionError):
        hc.quitar_item(ajeno, mundo.ana)
    with pytest.raises(ValueError):
        hc.cambiar_cantidad(mio, mundo.ana, 5, AHORA)  # cerrada: no se sube
    hc.cambiar_cantidad(mio, mundo.ana, 1, AHORA)
    assert mio.cantidad == 1
    hc.quitar_item(ajeno, mundo.gus)
    db.session.commit()
    assert db.session.get(ProyectoOCDetalle, ajeno_id) is None
    hoja.estado = 'enviada'
    db.session.commit()
    with pytest.raises(ValueError):
        hc.quitar_item(mio, mundo.ana)
