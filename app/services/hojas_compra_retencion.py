"""Retención de hojas de compra semanales (blueprint hojas-compra-semanales).

`flask limpiar-hojas-compra [--dry-run]` desde un cron diario. Una hoja semanal cerrada queda COMPLETA cuando
todo lo no rechazado se recibió por entero (o todo se rechazó, o quedó vacía). DIAS_RETENCION días después se
borra con sus artículos y solicitudes; aviso DIAS_AVISO días antes. Movimientos de stock y audit log se
conservan. Nunca toca OC legadas (semana_inicio NULL) ni hojas con algo pendiente de recibir.
"""

from datetime import timedelta

from flask import current_app

from app.extensions import db
from app.helpers import now_mx
from app.models import AuditLog, ProyectoOC, SolicitudAprobacion
from app.services.hojas_compra import destinatarios_gestion, hoja_abierta, inicio_semana
from app.services.notifications import notificar

DIAS_RETENCION = 30
DIAS_AVISO = 5


def hoja_completa(hoja, ahora=None):
    if hoja.semana_inicio is None or hoja_abierta(hoja, ahora):
        return False
    return all(d.cantidad_pendiente == 0 for d in hoja.detalles if not d.rechazado)


def ejecutar_retencion_hojas(ahora=None, dry_run=False, echo=print) -> dict:
    ahora = ahora or now_mx()
    r = {'completadas': 0, 'por_avisar': 0, 'avisadas': 0, 'por_eliminar': 0, 'eliminadas': 0, 'errores': 0}
    semanales = ProyectoOC.semana_inicio.isnot(None)

    # 1) Marcar completadas las hojas cerradas que ya no esperan nada.
    for hoja in ProyectoOC.query.filter(semanales, ProyectoOC.completada_en.is_(None),
                                        ProyectoOC.semana_inicio < inicio_semana(ahora)).order_by(ProyectoOC.id):
        if hoja_completa(hoja, ahora):
            r['completadas'] += 1
            echo(f'COMPLETA hoja #{hoja.id} org={hoja.organizacion_id} {hoja.proveedor_nombre}')
            if not dry_run:
                hoja.completada_en = ahora
    if not dry_run:
        db.session.commit()

    limite = ahora - timedelta(days=DIAS_RETENCION)

    # 2) Aviso único cuando faltan DIAS_AVISO días o menos.
    por_avisar = ProyectoOC.query.filter(
        semanales, ProyectoOC.completada_en.isnot(None), ProyectoOC.completada_en >= limite,
        ProyectoOC.completada_en <= limite + timedelta(days=DIAS_AVISO),
        ProyectoOC.aviso_expiracion_enviado.is_(False)).order_by(ProyectoOC.id).all()
    for hoja in por_avisar:
        r['por_avisar'] += 1
        hid, org_id, nombre = hoja.id, hoja.organizacion_id, hoja.proveedor_nombre
        expira = hoja.completada_en + timedelta(days=DIAS_RETENCION)
        semana = f'{hoja.semana_inicio:%d/%m/%Y}'
        echo(f'AVISO hoja #{hid} org={org_id} se eliminará el {expira:%d/%m/%Y}')
        if dry_run:
            continue
        try:
            destinatarios = {d.solicitante_id for d in hoja.detalles} | set(destinatarios_gestion(org_id))
            hoja.aviso_expiracion_enviado = True
            db.session.commit()
            notificar(org_id, destinatarios, f'Se eliminará el {expira:%d/%m/%Y} — hoja de {nombre}',
                      f'La hoja de {nombre} (semana del {semana}) se eliminará el {expira:%d/%m/%Y}; '
                      f'descarga el Excel si lo necesitas.', f'/hojas-compra/{hid}')
            r['avisadas'] += 1
        except Exception as exc:
            db.session.rollback()
            r['errores'] += 1
            current_app.logger.error('[Retención hojas] aviso #%s: %s', hid, exc)

    # 3) Borrar las vencidas (re-verifica que sigan completas: nunca una con algo pendiente).
    vencidas = ProyectoOC.query.filter(semanales, ProyectoOC.completada_en.isnot(None),
                                       ProyectoOC.completada_en < limite).order_by(ProyectoOC.id).all()
    for hoja in vencidas:
        hid, org_id = hoja.id, hoja.organizacion_id
        if not hoja_completa(hoja, ahora):
            echo(f'OMITIR hoja #{hid}: tiene productos pendientes de recibir')
            if not dry_run:
                hoja.completada_en = None
                db.session.commit()
            continue
        r['por_eliminar'] += 1
        descripcion = (f'Hoja de compra #{hid} ({hoja.proveedor_nombre}, semana del '
                       f'{hoja.semana_inicio:%d/%m/%Y}) eliminada por vigencia')
        echo(f'ELIMINAR hoja #{hid} org={org_id} productos={len(hoja.detalles)}')
        if dry_run:
            continue
        try:
            SolicitudAprobacion.query.filter_by(entidad_tipo='proyecto_oc', entidad_id=hid,
                                                organizacion_id=org_id).delete(synchronize_session=False)
            db.session.add(AuditLog(usuario_id=None, organizacion_id=org_id, accion='eliminar',
                                    entidad='hoja_compra', entidad_id=hid, descripcion=descripcion))
            db.session.delete(hoja)
            db.session.commit()
            r['eliminadas'] += 1
        except Exception as exc:
            db.session.rollback()
            r['errores'] += 1
            current_app.logger.error('[Retención hojas] eliminar #%s: %s', hid, exc)
    return r
