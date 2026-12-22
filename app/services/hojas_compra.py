"""Hojas de compra semanales: una ProyectoOC por proveedor + semana (viernes 00:00 a jueves 23:59:59,
hora de México vía now_mx()). Sin cron: la hoja de la semana en curso es la única abierta.

Diseño: blueprints/hojas-compra-semanales-blueprint.md. Las rutas validan acceso y llaman aquí.
Nada en este módulo hace commit salvo obtener_o_crear_hoja (necesita el INSERT para detectar la carrera).
"""

from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.helpers import now_mx
from app.models import Movimiento, Producto, Proveedor, ProyectoOC, ProyectoOCDetalle, Stock, User

ROLES_ADMIN = ('admin', 'super_admin')
CANTIDAD_MAX = 1_000_000
COSTO_MAX = Decimal('99999999.99')  # Numeric(10, 2)


# ── Semana ────────────────────────────────────────────────────────────────────

def inicio_semana(ahora=None):
    """Fecha del viernes que abre la semana que contiene `ahora` (naive, hora de México)."""
    ahora = ahora or now_mx()
    return ahora.date() - timedelta(days=(ahora.weekday() - 4) % 7)


def cierre_semana(semana_inicio):
    """Jueves 23:59:59 de la semana que abre `semana_inicio`."""
    return datetime.combine(semana_inicio + timedelta(days=6), time(23, 59, 59))


def hoja_abierta(hoja, ahora=None):
    return hoja.semana_inicio is not None and hoja.semana_inicio == inicio_semana(ahora)


# ── Permisos ──────────────────────────────────────────────────────────────────

def puede_capturar(user):
    return user.rol in ROLES_ADMIN or bool(user.perm_create_oc_proyecto)


def puede_gestionar(user):
    return user.rol in ROLES_ADMIN or bool(user.perm_gestionar_hojas_compra)


def puede_ver_completa(user):
    return puede_gestionar(user) or bool(user.perm_ver_hojas_compra)


def es_hd_hoja(hoja):
    """El CSV de HD Pro Quick Order solo tiene sentido para hojas de Home Depot."""
    return 'home depot' in (hoja.proveedor_nombre or '').lower()


def puede_entrar(user):
    return puede_capturar(user) or puede_ver_completa(user)


def detalles_visibles(hoja, user):
    """Artículos que `user` puede ver. Una OC legada (sin semana) conserva su regla de siempre."""
    if hoja.semana_inicio is None:
        return list(hoja.detalles)
    if hoja.organizacion_id != user.organizacion_id:
        return []
    if puede_ver_completa(user):
        return list(hoja.detalles)
    return [d for d in hoja.detalles if d.solicitante_id == user.id]


# ── Proveedor y hoja ──────────────────────────────────────────────────────────

def normalizar_proveedor(nombre):
    """'  Ferretería   NORTE ' -> 'ferretería norte': la clave que agrupa la hoja."""
    return ' '.join((nombre or '').split()).lower()


def resolver_proveedor(org_id, proveedor_id=None, nombre=None):
    """(Proveedor | None, nombre a mostrar, clave). Nunca crea un Proveedor.

    Un nombre escrito que coincide (sin mayúsculas ni espacios extra) con un proveedor registrado de la
    org se resuelve a ese proveedor, para que ambos caminos caigan en la misma hoja.
    """
    if proveedor_id:
        prov = Proveedor.query.filter_by(id=proveedor_id, organizacion_id=org_id).first()
        if prov is None:
            raise ValueError('Proveedor no válido.')
        return prov, prov.nombre, normalizar_proveedor(prov.nombre)
    limpio = ' '.join((nombre or '').split())
    if not limpio:
        raise ValueError('Escribe el nombre del proveedor.')
    if len(limpio) > 100:
        raise ValueError('El nombre del proveedor admite máximo 100 caracteres.')
    clave = limpio.lower()
    for prov in Proveedor.query.filter_by(organizacion_id=org_id).all():
        if normalizar_proveedor(prov.nombre) == clave:
            return prov, prov.nombre, clave
    return None, limpio, clave


def _buscar_hoja(org_id, semana, proveedor_id, clave):
    q = ProyectoOC.query.filter_by(organizacion_id=org_id, semana_inicio=semana)
    if proveedor_id:
        hoja = q.filter_by(proveedor_id=proveedor_id).first()
        if hoja is not None:
            return hoja
    return q.filter_by(proveedor_clave=clave).first()


def obtener_o_crear_hoja(org_id, user_id, proveedor, nombre, clave, ahora=None):
    """La hoja de la semana en curso para ese proveedor; la crea (con commit) si no existe.

    Dos primeras capturas simultáneas: la segunda choca con uq_proyecto_oc_hoja_semana,
    hace rollback y relee la hoja que creó la primera.
    """
    semana = inicio_semana(ahora)
    pid = proveedor.id if proveedor else None
    hoja = _buscar_hoja(org_id, semana, pid, clave)
    if hoja is None:
        hoja = ProyectoOC(
            nombre_proyecto=f'Hoja {nombre} — semana del {semana:%d/%m/%Y}',
            creador_id=user_id, organizacion_id=org_id, estado='borrador',
            semana_inicio=semana, proveedor_id=pid, proveedor_nombre=nombre, proveedor_clave=clave,
        )
        db.session.add(hoja)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            hoja = _buscar_hoja(org_id, semana, pid, clave)
            if hoja is None:
                raise
    if pid and hoja.proveedor_id is None:  # hoja de "otro proveedor" que después se registró
        hoja.proveedor_id = pid
    return hoja


# ── Artículos ─────────────────────────────────────────────────────────────────

def _cantidad(valor):
    try:
        cantidad = int(str(valor).strip())
    except ValueError:
        raise ValueError('La cantidad debe ser un número entero.') from None
    if cantidad <= 0 or cantidad > CANTIDAD_MAX:
        raise ValueError('La cantidad debe ser mayor a 0.')
    return cantidad


def _costo(valor):
    try:
        costo = Decimal(str(valor).strip())
    except InvalidOperation:
        raise ValueError('El costo no es un número válido.') from None
    if not costo.is_finite() or costo < 0 or costo > COSTO_MAX:
        raise ValueError('El costo debe estar entre 0 y 99,999,999.99.')
    return costo.quantize(Decimal('0.01'))


def preparar_items(org_id, items):
    """Valida las filas del formulario (todo o nada) y devuelve dicts listos para agregar_items."""
    preparados = []
    for it in items:
        producto = None
        pid = str(it.get('producto_id') or '').strip()
        if pid:
            producto = Producto.query.filter_by(id=int(pid) if pid.isdigit() else -1,
                                                organizacion_id=org_id).first()
            if producto is None:
                raise ValueError('Producto no válido.')
        descripcion = (it.get('descripcion') or '').strip()
        if producto is None and not descripcion:
            raise ValueError('Describe cada producto fuera de catálogo.')
        proyecto = (it.get('proyecto') or '').strip()
        if not proyecto:
            raise ValueError('Indica para qué proyecto es cada producto.')
        costo_txt = str(it.get('costo_unitario') or '').strip()
        if costo_txt:
            costo = _costo(costo_txt)
        else:
            costo = _costo(producto.precio_unitario or 0) if producto else Decimal('0.00')
        sku = (it.get('sku_proveedor') or '').strip()[:60] or (producto.sku_proveedor if producto else None)
        preparados.append({
            'producto_id': producto.id if producto else None,
            'descripcion_nuevo': None if producto else descripcion[:500],
            'cantidad': _cantidad(it.get('cantidad')),
            'costo_unitario': costo,
            'sku_proveedor': sku or None,
            'proyecto_descripcion': proyecto[:200],
        })
    if not preparados:
        raise ValueError('Agrega al menos un producto.')
    return preparados


def agregar_items(hoja, user, preparados, ahora=None):
    """Agrega artículos ya validados a una hoja abierta. No hace commit."""
    if not hoja_abierta(hoja, ahora):
        raise ValueError('La hoja de esa semana ya cerró: no se pueden agregar productos.')
    nuevos = [ProyectoOCDetalle(proyecto_oc_id=hoja.id, proveedor_sugerido=hoja.proveedor_nombre,
                                solicitante_id=user.id, **p) for p in preparados]
    db.session.add_all(nuevos)
    return nuevos


def _exigir_borrador(hoja):
    if hoja.estado != 'borrador':
        raise ValueError('La hoja ya se envió al proveedor: pide a quien gestiona las hojas que rechace el producto.')


def _exigir_no_rechazado(detalle):
    if detalle.rechazado:
        raise ValueError('Ese producto fue rechazado; usa «Solicitar de nuevo».')


def quitar_item(detalle, user):
    """Borra un artículo no recibido ni rechazado de una hoja no enviada. Cada quien el suyo; gestión, cualquiera."""
    if detalle.solicitante_id != user.id and not puede_gestionar(user):
        raise PermissionError('Solo puedes quitar tus propios productos.')
    _exigir_no_rechazado(detalle)
    _exigir_borrador(detalle.proyecto_oc)
    if (detalle.cantidad_recibida or 0) > 0:
        raise ValueError('Ese producto ya se recibió.')
    db.session.delete(detalle)


def cambiar_cantidad(detalle, user, nueva, ahora=None):
    """Con la hoja cerrada solo se puede bajar la cantidad, nunca subirla. No hace commit."""
    if detalle.solicitante_id != user.id and not puede_gestionar(user):
        raise PermissionError('Solo puedes cambiar tus propios productos.')
    _exigir_no_rechazado(detalle)
    _exigir_borrador(detalle.proyecto_oc)
    nueva = _cantidad(nueva)
    if nueva > detalle.cantidad and not hoja_abierta(detalle.proyecto_oc, ahora):
        raise ValueError('La hoja ya cerró: solo puedes bajar la cantidad.')
    detalle.cantidad = nueva


# ── Gestión: avisos, rechazo, reenvío, enviada ────────────────────────────────

def destinatarios_gestion(org_id):
    """Ids de admins activos de la org y de quienes tienen 'gestionar hojas'."""
    return [u.id for u in User.query.filter(
        User.organizacion_id == org_id, User.is_active.is_(True),
        db.or_(User.rol == 'admin', User.perm_gestionar_hojas_compra.is_(True)))]


def rechazar_item(detalle, user, motivo=''):
    """Rechaza un artículo no recibido (también después de marcar la hoja enviada). No hace commit."""
    if not puede_gestionar(user):
        raise PermissionError('No puedes rechazar productos.')
    if detalle.rechazado:
        raise ValueError('Ese producto ya estaba rechazado.')
    if (detalle.cantidad_recibida or 0) > 0:
        raise ValueError('Ese producto ya se recibió: ya no se puede rechazar.')
    detalle.rechazado = True
    detalle.motivo_rechazo = (motivo or '').strip()[:300] or None
    detalle.rechazado_por_id = user.id


def solicitar_de_nuevo(detalle, user, ahora=None):
    """Copia un artículo rechazado propio a la hoja de la semana en curso del mismo proveedor.
    Puede hacer commit al crear la hoja (obtener_o_crear_hoja); el artículo nuevo queda sin commit."""
    if detalle.solicitante_id != user.id:
        raise PermissionError('Solo quien lo pidió puede volver a solicitarlo.')
    if not detalle.rechazado:
        raise ValueError('Solo se vuelve a solicitar un producto rechazado.')
    origen = detalle.proyecto_oc
    prov = origen.proveedor
    copia = {'producto_id': detalle.producto_id, 'descripcion_nuevo': detalle.descripcion_nuevo,
             'cantidad': detalle.cantidad, 'costo_unitario': detalle.costo_unitario,
             'sku_proveedor': detalle.sku_proveedor, 'proyecto_descripcion': detalle.proyecto_descripcion}
    nombre = prov.nombre if prov else origen.proveedor_nombre
    clave = normalizar_proveedor(prov.nombre) if prov else origen.proveedor_clave
    hoja = obtener_o_crear_hoja(origen.organizacion_id, user.id, prov, nombre, clave, ahora)
    if any(not x.rechazado and x.solicitante_id == user.id and x.producto_id == detalle.producto_id
           and x.descripcion_nuevo == detalle.descripcion_nuevo for x in hoja.detalles):
        raise ValueError('Ya volviste a solicitar ese producto en la hoja de esta semana.')
    (nuevo,) = agregar_items(hoja, user, [copia], ahora)
    return hoja, nuevo


def marcar_enviada(hoja, user, ahora=None):
    """Solo una hoja ya cerrada, en borrador y con algo no rechazado. No hace commit."""
    if not puede_gestionar(user):
        raise PermissionError('No puedes marcar hojas como enviadas.')
    if hoja_abierta(hoja, ahora):
        raise ValueError('La hoja sigue abierta hasta el jueves 23:59; márcala como enviada cuando cierre.')
    if hoja.estado != 'borrador':
        raise ValueError('La hoja ya estaba marcada como enviada.')
    if not any(not d.rechazado for d in hoja.detalles):
        raise ValueError('La hoja no tiene productos por enviar.')
    hoja.estado = 'enviada'
    hoja.fecha_envio = ahora or now_mx()


# ── Recepción ─────────────────────────────────────────────────────────────────

def recibibles(hoja, user):
    """Artículos no rechazados con pendiente que `user` puede recibir: los suyos; gestión, todos."""
    return [d for d in detalles_visibles(hoja, user)
            if not d.rechazado and d.cantidad_pendiente > 0
            and (d.solicitante_id == user.id or puede_gestionar(user))]


def recibir_items(hoja, user, cantidades, almacen, ahora=None):
    """cantidades: {detalle_id: n}. Ids ajenos o no recibibles se ignoran. Catálogo entra a stock
    (Stock + Movimiento 'entrada'); fuera de catálogo solo se marca. No hace commit.
    Devuelve (procesados, descripciones_fuera_de_catalogo)."""
    if hoja.estado not in ('enviada', 'recibida_parcial'):
        raise ValueError('Solo se recibe una hoja marcada como enviada.')
    ahora = ahora or now_mx()
    procesados, externos, stocks = 0, [], {}
    with db.session.no_autoflush:
        for d in recibibles(hoja, user):
            n = min(max(int(cantidades.get(d.id, 0) or 0), 0), d.cantidad_pendiente)
            if n == 0:
                continue
            if d.producto_id:
                # Un Stock por producto en este envío: con no_autoflush, uno recién creado no sale en la consulta.
                stock = stocks.get(d.producto_id) or Stock.query.filter_by(
                    producto_id=d.producto_id, almacen_id=almacen.id).first()
                if stock is None:
                    stock = Stock(producto_id=d.producto_id, almacen_id=almacen.id, cantidad=0,
                                  stock_minimo=5, stock_maximo=100)
                    db.session.add(stock)
                stocks[d.producto_id] = stock
                stock.cantidad += n
                db.session.add(Movimiento(
                    producto_id=d.producto_id, cantidad=n, tipo='entrada', fecha=ahora,
                    motivo=f'Recepción hoja de compra #{hoja.id} — {hoja.proveedor_nombre}',
                    almacen_id=almacen.id, organizacion_id=hoja.organizacion_id))
            else:
                externos.append(d.descripcion_nuevo or f'artículo #{d.id}')
            d.cantidad_recibida = (d.cantidad_recibida or 0) + n
            procesados += 1
    if procesados:
        activos = [d for d in hoja.detalles if not d.rechazado]
        hoja.estado = 'recibida' if all(d.cantidad_pendiente == 0 for d in activos) else 'recibida_parcial'
        hoja.recibido_por_id = user.id
        if hoja.estado == 'recibida':
            hoja.fecha_recepcion = ahora
    return procesados, externos
