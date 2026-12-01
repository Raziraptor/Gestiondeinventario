"""Paso 1 — esquema de hojas de compra semanales (blueprint hojas-compra-semanales)."""

from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import Producto, Proveedor, ProyectoOC, ProyectoOCDetalle, User


def _hoja(org, user, clave='ferretería norte', semana=date(2026, 11, 27)):
    h = ProyectoOC(nombre_proyecto='Hoja', creador_id=user.id, organizacion_id=org.id,
                   semana_inicio=semana, proveedor_nombre='Ferretería Norte', proveedor_clave=clave)
    db.session.add(h)
    db.session.commit()
    return h


def test_columnas_nuevas_guardan_y_leen(app, org, admin_user):
    prov = Proveedor(nombre='Ferretería Norte', organizacion_id=org.id)
    prod = Producto(nombre='Tornillo', codigo='TOR-1', organizacion_id=org.id, sku_proveedor='FN-7781')
    db.session.add_all([prov, prod])
    db.session.commit()
    h = _hoja(org, admin_user)
    h.proveedor_id = prov.id
    d = ProyectoOCDetalle(proyecto_oc_id=h.id, producto_id=prod.id, cantidad=3, costo_unitario=2,
                          solicitante_id=admin_user.id, sku_proveedor='FN-7781',
                          proyecto_descripcion='Remodelación lobby')
    db.session.add(d)
    db.session.commit()
    db.session.expire_all()
    d = db.session.get(ProyectoOCDetalle, d.id)
    assert (d.sku_proveedor, d.proyecto_descripcion, d.solicitante.id, d.rechazado, d.motivo_rechazo) == (
        'FN-7781', 'Remodelación lobby', admin_user.id, False, None)
    assert d.descripcion == 'Tornillo'
    assert d.proyecto_oc.es_semanal and d.proyecto_oc.proveedor.nombre == 'Ferretería Norte'
    assert d.proyecto_oc.aviso_expiracion_enviado is False and d.proyecto_oc.completada_en is None
    assert db.session.get(Producto, prod.id).sku_proveedor == 'FN-7781'
    u = db.session.get(User, admin_user.id)
    assert u.perm_ver_hojas_compra is False and u.perm_gestionar_hojas_compra is False


def test_una_hoja_por_org_proveedor_semana(app, org, admin_user):
    _hoja(org, admin_user)
    with pytest.raises(IntegrityError):
        _hoja(org, admin_user)
    db.session.rollback()
    _hoja(org, admin_user, semana=date(2026, 12, 4))   # otra semana: permitido
    _hoja(org, admin_user, clave='aceros del sur')     # otro proveedor: permitido
    assert ProyectoOC.query.filter(ProyectoOC.semana_inicio.isnot(None)).count() == 3


def test_oc_legadas_no_chocan_y_no_son_semanales(app, org, admin_user):
    for _ in range(2):
        db.session.add(ProyectoOC(nombre_proyecto='Legada', creador_id=admin_user.id, organizacion_id=org.id))
    db.session.commit()
    legadas = ProyectoOC.query.filter_by(nombre_proyecto='Legada').all()
    assert len(legadas) == 2 and not any(p.es_semanal for p in legadas)
    det = ProyectoOCDetalle(proyecto_oc_id=legadas[0].id, descripcion_nuevo='Cable', cantidad=1, costo_unitario=0)
    db.session.add(det)
    db.session.commit()
    assert det.descripcion == 'Cable' and det.solicitante_id is None and det.rechazado is False


def test_comando_fix_dos_veces(app):
    runner = app.test_cli_runner()
    for _ in range(2):
        r = runner.invoke(args=['fix-hojas-compra-semanales'])
        assert r.exit_code == 0, r.output
        assert 'fix-hojas-compra-semanales completado.' in r.output
