"""Paso 11 — retención: completar, avisar a 5 días, borrar a 30; nunca parciales ni legadas."""

from datetime import datetime, timedelta

from app.extensions import db
from app.models import AuditLog, Movimiento, Notificacion, ProyectoOC, ProyectoOCDetalle, SolicitudAprobacion
from app.services import hojas_compra as hc
from app.services.hojas_compra_retencion import ejecutar_retencion_hojas
from tests.fixtures_hojas import SEMANA_PASADA, agregar, mundo  # noqa: F401

T0 = datetime(2026, 3, 2, 3, 30, 0)


def _correr(ahora, dry_run=False):
    return ejecutar_retencion_hojas(ahora=ahora, dry_run=dry_run, echo=lambda _mensaje: None)


def _recibida(m, proveedor):
    hoja, (d,) = agregar(m, m.ana, proveedor, ahora=SEMANA_PASADA)
    d.cantidad_recibida = d.cantidad
    hoja.estado = 'recibida'
    db.session.commit()
    return hoja.id


def test_completa_solo_lo_recibido_por_entero(mundo):
    completa = _recibida(mundo, mundo.prov)
    parcial, (d,) = agregar(mundo, mundo.ana, mundo.prov2, ahora=SEMANA_PASADA)
    d.cantidad_recibida = 1
    legada = ProyectoOC(nombre_proyecto='Legada', creador_id=mundo.admin.id, organizacion_id=mundo.org.id)
    db.session.add(legada)
    db.session.commit()
    pid, lid = parcial.id, legada.id
    assert _correr(T0)['completadas'] == 1
    assert db.session.get(ProyectoOC, completa).completada_en == T0
    assert db.session.get(ProyectoOC, pid).completada_en is None
    assert _correr(T0 + timedelta(days=60))['eliminadas'] == 1
    assert db.session.get(ProyectoOC, pid) is not None and db.session.get(ProyectoOC, lid) is not None


def test_aviso_una_sola_vez_a_5_dias(mundo):
    _recibida(mundo, mundo.prov)
    _correr(T0)
    r = _correr(T0 + timedelta(days=26))
    assert (r['por_avisar'], r['avisadas']) == (1, 1)
    assert {n.user_id for n in Notificacion.query.all()} == {mundo.ana.id, mundo.admin.id, mundo.gus.id}
    assert _correr(T0 + timedelta(days=27))['avisadas'] == 0
    assert Notificacion.query.count() == 3


def test_borrado_conserva_movimientos_y_auditoria(mundo):
    hid = _recibida(mundo, mundo.prov)
    db.session.add(SolicitudAprobacion(entidad_tipo='proyecto_oc', entidad_id=hid, solicitante_id=mundo.ana.id,
                                       organizacion_id=mundo.org.id))
    db.session.add(Movimiento(producto_id=mundo.producto.id, cantidad=2, tipo='entrada',
                              motivo=f'Recepción hoja de compra #{hid}', organizacion_id=mundo.org.id))
    db.session.commit()
    _correr(T0)
    antes = (ProyectoOC.query.count(), ProyectoOCDetalle.query.count())
    assert _correr(T0 + timedelta(days=31), dry_run=True)['eliminadas'] == 0
    assert (ProyectoOC.query.count(), ProyectoOCDetalle.query.count()) == antes
    assert _correr(T0 + timedelta(days=31))['eliminadas'] == 1
    assert db.session.get(ProyectoOC, hid) is None
    assert ProyectoOCDetalle.query.filter_by(proyecto_oc_id=hid).count() == 0
    assert SolicitudAprobacion.query.count() == 0
    assert Movimiento.query.count() == 1
    assert AuditLog.query.filter_by(accion='eliminar', entidad='hoja_compra', entidad_id=hid).count() == 1


def test_hoja_vacia_cerrada_se_limpia(mundo):
    prov, nombre, clave = hc.resolver_proveedor(mundo.org.id, proveedor_id=mundo.prov2.id)
    vid = hc.obtener_o_crear_hoja(mundo.org.id, mundo.ana.id, prov, nombre, clave, SEMANA_PASADA).id
    assert _correr(T0)['completadas'] == 1
    assert _correr(T0 + timedelta(days=31))['eliminadas'] == 1
    assert db.session.get(ProyectoOC, vid) is None


def test_comando_cli_dos_veces(app, mundo):
    runner = app.test_cli_runner()
    for _ in range(2):
        r = runner.invoke(args=['limpiar-hojas-compra', '--dry-run'])
        assert r.exit_code == 0, r.output
        assert ('limpiar-hojas-compra (dry-run): completadas=0 por_avisar=0 avisadas=0 '
                'por_eliminar=0 eliminadas=0 errores=0') in r.output
    r = runner.invoke(args=['limpiar-hojas-compra'])
    assert r.exit_code == 0 and 'limpiar-hojas-compra: completadas=0' in r.output
