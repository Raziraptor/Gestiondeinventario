"""Hojas de compra semanales: rutas (blueprint hojas-compra-semanales).

La lógica vive en app/services/hojas_compra.py; aquí solo se valida acceso, se llama al servicio,
se registra en el audit log, se hace commit, se notifica y se responde.
"""

import re

from flask import abort, flash, redirect, render_template, request, url_for, make_response
from flask_login import current_user, login_required
from sqlalchemy.orm import joinedload, selectinload

from app.extensions import db
from app.helpers import _flash_err, check_org_permission, log_actividad, now_mx
from app.models import Almacen, FormatoProveedor, Producto, Proveedor, ProyectoOC, ProyectoOCDetalle
from app.services import hojas_compra as hc
from app.services.notifications import notificar

from . import purchasing_bp


def _org():
    """Org del usuario; 403 si no tiene org o no puede capturar ni ver hojas."""
    if not current_user.organizacion_id or not hc.puede_entrar(current_user):
        abort(403)
    return current_user.organizacion_id


def sugerencias_proveedor(org_id):
    """Nombres para el datalist: proveedores registrados + nombres libres ya usados en hojas."""
    registrados = [p.nombre for p in Proveedor.query.filter_by(organizacion_id=org_id)]
    otros = [n for (n,) in db.session.query(ProyectoOC.proveedor_nombre).filter(
        ProyectoOC.organizacion_id == org_id, ProyectoOC.semana_inicio.isnot(None),
        ProyectoOC.proveedor_id.is_(None)).distinct()]
    return sorted(set(registrados) | set(otros), key=str.lower)


def _tarjeta(nombre, params, hoja, user, registrado):
    visibles = hc.detalles_visibles(hoja, user) if hoja else []
    return {'nombre': nombre, 'params': params, 'hoja': hoja, 'registrado': registrado,
            'mis_items': sum(1 for d in visibles if d.solicitante_id == user.id),
            'total_items': len(visibles) if hc.puede_ver_completa(user) else None}


def tarjetas_y_anteriores(org_id, user, ahora=None):
    """Tarjetas de la semana en curso (todo proveedor registrado + 'otros' con hoja) y hojas anteriores visibles."""
    semana = hc.inicio_semana(ahora)
    hojas = (ProyectoOC.query.filter_by(organizacion_id=org_id, semana_inicio=semana)
             .options(selectinload(ProyectoOC.detalles)).all())
    por_proveedor = {h.proveedor_id: h for h in hojas if h.proveedor_id}
    tarjetas = [_tarjeta(p.nombre, {'proveedor_id': p.id}, por_proveedor.get(p.id), user, True)
                for p in Proveedor.query.filter_by(organizacion_id=org_id).order_by(Proveedor.nombre)]
    tarjetas += [_tarjeta(h.proveedor_nombre, {'nombre': h.proveedor_nombre}, h, user, False)
                 for h in sorted((h for h in hojas if not h.proveedor_id), key=lambda h: h.proveedor_nombre.lower())]
    previas = (ProyectoOC.query.filter(ProyectoOC.organizacion_id == org_id, ProyectoOC.semana_inicio.isnot(None),
                                       ProyectoOC.semana_inicio < semana)
               .options(selectinload(ProyectoOC.detalles))
               .order_by(ProyectoOC.semana_inicio.desc(), ProyectoOC.proveedor_nombre).limit(100).all())
    anteriores = [(h, len(hc.detalles_visibles(h, user))) for h in previas]
    anteriores = [(h, n) for h, n in anteriores if n or hc.puede_ver_completa(user)]
    return tarjetas, anteriores


def _items_del_form():
    campos = ('producto_id', 'descripcion', 'cantidad', 'costo_unitario', 'sku_proveedor', 'proyecto')
    columnas = {c: request.form.getlist(f'{c}[]') for c in campos}
    filas = max((len(v) for v in columnas.values()), default=0)
    items = []
    for i in range(filas):
        it = {c: (columnas[c][i].strip() if i < len(columnas[c]) else '') for c in campos}
        if it['producto_id'] or it['descripcion'] or it['cantidad']:  # fila vacía: se ignora
            items.append(it)
    return items


def _avisar_solicitud(org_id, hoja, n):
    """Un aviso por envío a admins + gestores (sin el actor). Siempre después del commit."""
    notificar(org_id, hc.destinatarios_gestion(org_id), f'Solicitud de compra — {hoja.proveedor_nombre}',
              f'{current_user.nombre_mostrado} solicita {n} productos de {hoja.proveedor_nombre} para su aprobación',
              f'/hojas-compra/{hoja.id}', actor_id=current_user.id)


@purchasing_bp.route('/hojas-compra/agregar', methods=['GET', 'POST'])
@login_required
@check_org_permission
def agregar_hoja_compra():
    org_id = _org()
    if not hc.puede_capturar(current_user):
        abort(403)
    origen = request.form if request.method == 'POST' else request.args
    try:
        proveedor, nombre, clave = hc.resolver_proveedor(
            org_id, proveedor_id=origen.get('proveedor_id', type=int), nombre=origen.get('nombre'))
    except ValueError as e:
        flash(str(e), 'warning')
        return redirect(url_for('purchasing.lista_proyectos_oc'))
    ahora = now_mx()
    contexto = dict(
        titulo=f'Agrega tus productos — {nombre}', proveedor=proveedor, nombre=nombre,
        registrado=proveedor is not None, cierre=hc.cierre_semana(hc.inicio_semana(ahora)),
        productos=Producto.query.filter_by(organizacion_id=org_id).order_by(Producto.nombre).all(),
    )
    if request.method == 'GET':
        return render_template('hoja_compra_agregar.html', **contexto)
    try:
        preparados = hc.preparar_items(org_id, _items_del_form())  # valida ANTES de crear la hoja
        hoja = hc.obtener_o_crear_hoja(org_id, current_user.id, proveedor, nombre, clave, ahora)
        nuevos = hc.agregar_items(hoja, current_user, preparados, ahora)
        log_actividad('agregar', 'hoja_compra',
                      f'{len(nuevos)} producto(s) agregados a la hoja de {hoja.proveedor_nombre} '
                      f'(semana del {hoja.semana_inicio:%d/%m/%Y}).', entidad_id=hoja.id)
        db.session.commit()
    except ValueError as e:
        db.session.rollback()
        flash(str(e), 'warning')
        return render_template('hoja_compra_agregar.html', **contexto), 400
    except Exception as e:
        db.session.rollback()
        _flash_err('No se pudieron agregar los productos. Intenta de nuevo.', e)
        return render_template('hoja_compra_agregar.html', **contexto), 500
    _avisar_solicitud(org_id, hoja, len(nuevos))
    flash(f'{len(nuevos)} producto(s) agregados a la hoja de {hoja.proveedor_nombre}.', 'success')
    return redirect(url_for('purchasing.lista_proyectos_oc'))


# ── Detalle, quitar y cantidad ────────────────────────────────────────────────

def _volver(hoja_id):
    return redirect(url_for('purchasing.ver_hoja_compra', id=hoja_id))


def _hoja_o_404(id):
    org_id = _org()
    return (ProyectoOC.query.filter_by(id=id, organizacion_id=org_id)
            .filter(ProyectoOC.semana_inicio.isnot(None))
            .options(selectinload(ProyectoOC.detalles).joinedload(ProyectoOCDetalle.producto))
            .first_or_404())


def _detalle_o_404(did):
    """Artículo de una hoja semanal de la org del usuario y visible para él; si no, 404."""
    org_id = _org()
    d = (ProyectoOCDetalle.query.join(ProyectoOC)
         .filter(ProyectoOCDetalle.id == did, ProyectoOC.organizacion_id == org_id,
                 ProyectoOC.semana_inicio.isnot(None))
         .first_or_404())
    if d not in hc.detalles_visibles(d.proyecto_oc, current_user):
        abort(404)
    return d


@purchasing_bp.route('/hojas-compra/<int:id>')
@login_required
@check_org_permission
def ver_hoja_compra(id):
    hoja = _hoja_o_404(id)
    visibles = sorted(hc.detalles_visibles(hoja, current_user), key=lambda d: d.id)
    grupos = {}
    for d in visibles:
        grupos.setdefault(d.solicitante.nombre_mostrado if d.solicitante else 'Sin solicitante', []).append(d)
    return render_template('hoja_compra_detalle.html', titulo=f'Hoja de {hoja.proveedor_nombre}',
                           hoja=hoja, grupos=grupos, abierta=hc.hoja_abierta(hoja),
                           cierre=hc.cierre_semana(hoja.semana_inicio),
                           ver_completa=hc.puede_ver_completa(current_user),
                           gestionar=hc.puede_gestionar(current_user),
                           puede_pdf=hc.puede_capturar(current_user),
                           puede_hd_csv=current_user.rol in ('super_admin', 'admin') and hc.es_hd_hoja(hoja),
                           total=sum(d.subtotal for d in visibles if not d.rechazado))


@purchasing_bp.route('/hojas-compra/detalle/<int:did>/quitar', methods=['POST'])
@login_required
@check_org_permission
def quitar_item_hoja(did):
    d = _detalle_o_404(did)
    hoja_id, descripcion = d.proyecto_oc_id, d.descripcion
    try:
        hc.quitar_item(d, current_user)
        log_actividad('quitar', 'hoja_compra', f'Producto "{descripcion}" quitado de la hoja #{hoja_id}.',
                      entidad_id=hoja_id)
        db.session.commit()
        flash('Producto quitado de la hoja.', 'success')
    except PermissionError:
        db.session.rollback()
        abort(403)
    except ValueError as e:
        db.session.rollback()
        flash(str(e), 'warning')
    return _volver(hoja_id)


@purchasing_bp.route('/hojas-compra/detalle/<int:did>/cantidad', methods=['POST'])
@login_required
@check_org_permission
def cambiar_cantidad_hoja(did):
    d = _detalle_o_404(did)
    hoja_id = d.proyecto_oc_id
    try:
        hc.cambiar_cantidad(d, current_user, request.form.get('cantidad', ''))
        log_actividad('editar', 'hoja_compra', f'Cantidad de "{d.descripcion}" cambiada a {d.cantidad} en la hoja #{hoja_id}.',
                      entidad_id=hoja_id)
        db.session.commit()
        flash('Cantidad actualizada.', 'success')
    except PermissionError:
        db.session.rollback()
        abort(403)
    except ValueError as e:
        db.session.rollback()
        flash(str(e), 'warning')
    return _volver(hoja_id)


# ── Gestión ───────────────────────────────────────────────────────────────────

@purchasing_bp.route('/hojas-compra/detalle/<int:did>/rechazar', methods=['POST'])
@login_required
@check_org_permission
def rechazar_item_hoja(did):
    d = _detalle_o_404(did)
    hoja_id, org_id, proveedor = d.proyecto_oc_id, d.proyecto_oc.organizacion_id, d.proyecto_oc.proveedor_nombre
    try:
        hc.rechazar_item(d, current_user, request.form.get('motivo', ''))
        log_actividad('rechazar', 'hoja_compra',
                      f'Producto "{d.descripcion}" de la hoja #{hoja_id} rechazado. Motivo: {d.motivo_rechazo or "—"}',
                      entidad_id=hoja_id)
        db.session.commit()
    except PermissionError:
        db.session.rollback()
        abort(403)
    except ValueError as e:
        db.session.rollback()
        flash(str(e), 'warning')
        return _volver(hoja_id)
    notificar(org_id, [d.solicitante_id], f'Producto rechazado — {proveedor}',
              f'{d.descripcion}: {d.motivo_rechazo or "sin motivo"}', f'/hojas-compra/{hoja_id}',
              actor_id=current_user.id)
    flash('Producto rechazado; se avisó a quien lo pidió.', 'success')
    return _volver(hoja_id)


@purchasing_bp.route('/hojas-compra/detalle/<int:did>/solicitar-de-nuevo', methods=['POST'])
@login_required
@check_org_permission
def solicitar_de_nuevo_item(did):
    d = _detalle_o_404(did)
    origen_id, org_id = d.proyecto_oc_id, current_user.organizacion_id
    if not hc.puede_capturar(current_user):
        abort(403)
    try:
        hoja, nuevo = hc.solicitar_de_nuevo(d, current_user)
        log_actividad('agregar', 'hoja_compra',
                      f'Producto "{d.descripcion}" solicitado de nuevo en la hoja #{hoja.id}.', entidad_id=hoja.id)
        db.session.commit()
    except PermissionError:
        db.session.rollback()
        abort(403)
    except ValueError as e:
        db.session.rollback()
        flash(str(e), 'warning')
        return _volver(origen_id)
    _avisar_solicitud(org_id, hoja, 1)
    flash('Producto agregado de nuevo a la hoja de esta semana.', 'success')
    return _volver(hoja.id)


@purchasing_bp.route('/hojas-compra/<int:id>/enviada', methods=['POST'])
@login_required
@check_org_permission
def marcar_hoja_enviada(id):
    hoja = _hoja_o_404(id)
    try:
        hc.marcar_enviada(hoja, current_user)
        log_actividad('enviar', 'hoja_compra', f'Hoja #{hoja.id} de {hoja.proveedor_nombre} marcada como enviada.',
                      entidad_id=hoja.id)
        db.session.commit()
        flash('Hoja marcada como enviada.', 'success')
    except PermissionError:
        db.session.rollback()
        abort(403)
    except ValueError as e:
        db.session.rollback()
        flash(str(e), 'warning')
    return _volver(id)


# ── Excel por proveedor ───────────────────────────────────────────────────────

@purchasing_bp.route('/hojas-compra/<int:id>/excel')
@login_required
@check_org_permission
def excel_hoja_compra(id):
    hoja = _hoja_o_404(id)
    if not hc.puede_ver_completa(current_user):
        abort(403)
    formato = None
    if hoja.proveedor_id:
        formato = FormatoProveedor.query.filter_by(proveedor_id=hoja.proveedor_id,
                                                   organizacion_id=hoja.organizacion_id, activo=True).first()
    from integrations.formato_proveedor import generar_archivo_hoja
    try:
        archivo, mimetype = generar_archivo_hoja(hoja, formato)
    except ValueError as e:
        flash(str(e), 'warning')
        return _volver(id)
    ext = 'csv' if 'csv' in mimetype else 'xlsx'
    nombre = re.sub(r'[^\w\-. ]', '_', f'Hoja-{hoja.proveedor_nombre}-{hoja.semana_inicio:%Y-%m-%d}', flags=re.ASCII)[:80]
    respuesta = make_response(archivo)
    respuesta.headers['Content-Type'] = mimetype
    respuesta.headers['Content-Disposition'] = f'attachment; filename="{nombre}.{ext}"'
    return respuesta


# ── Recepción ─────────────────────────────────────────────────────────────────

@purchasing_bp.route('/hojas-compra/<int:id>/recibir', methods=['GET', 'POST'])
@login_required
@check_org_permission
def recibir_hoja_compra(id):
    hoja = _hoja_o_404(id)
    if hoja.estado not in ('enviada', 'recibida_parcial'):
        flash('Solo se recibe una hoja marcada como enviada.', 'warning')
        return _volver(id)
    almacenes = Almacen.query.filter_by(organizacion_id=hoja.organizacion_id).order_by(Almacen.nombre).all()
    contexto = dict(titulo=f'Recibir — {hoja.proveedor_nombre}', hoja=hoja, almacenes=almacenes,
                    items=hc.recibibles(hoja, current_user))
    if request.method == 'GET':
        return render_template('hoja_compra_recibir.html', **contexto)
    almacen = Almacen.query.filter_by(id=request.form.get('almacen_id', type=int),
                                      organizacion_id=hoja.organizacion_id).first()
    if almacen is None:
        flash('Selecciona un almacén válido.', 'warning')
        return render_template('hoja_compra_recibir.html', **contexto), 400
    cantidades = {int(k[len('recibir_'):]): request.form.get(k, type=int) or 0
                  for k in request.form if k.startswith('recibir_') and k[len('recibir_'):].isdigit()}
    try:
        procesados, externos = hc.recibir_items(hoja, current_user, cantidades, almacen)
        if not procesados:
            flash('No indicaste ninguna cantidad a recibir.', 'warning')
            return redirect(url_for('purchasing.recibir_hoja_compra', id=id))
        log_actividad('recibir', 'hoja_compra',
                      f'Hoja #{hoja.id} ({hoja.proveedor_nombre}): {procesados} producto(s) recibidos en "{almacen.nombre}".',
                      entidad_id=hoja.id)
        db.session.commit()
    except ValueError as e:
        db.session.rollback()
        flash(str(e), 'warning')
        return _volver(id)
    except Exception as e:
        db.session.rollback()
        _flash_err('Error al registrar la recepción. Intenta de nuevo.', e)
        return _volver(id)
    flash(f'{procesados} producto(s) recibidos.', 'success')
    if externos:
        flash(f'Fuera de catálogo (sin ingreso a stock): {", ".join(externos)}.', 'info')
    return _volver(id)
