"""Modelos de compras: proveedores, órdenes de compra, OC proyectos, HD Pro."""

import os
import json

from sqlalchemy import func

from app.extensions import db
from app.helpers import now_mx


class Proveedor(db.Model):
    id                = db.Column(db.Integer, primary_key=True)
    nombre            = db.Column(db.String(100), nullable=False, unique=True)
    contacto_email    = db.Column(db.String(100), nullable=True)
    contacto_telefono = db.Column(db.String(50),  nullable=True)
    organizacion_id   = db.Column(db.Integer, db.ForeignKey('organizacion.id'), nullable=False)


class ProveedorIntegracion(db.Model):
    """Credenciales cifradas para integraciones con proveedores externos."""
    __tablename__ = 'proveedor_integracion'
    id              = db.Column(db.Integer, primary_key=True)
    proveedor_id    = db.Column(db.Integer, db.ForeignKey('proveedor.id'),    nullable=False)
    proveedor       = db.relationship('Proveedor', backref=db.backref('integracion', uselist=False))
    organizacion_id = db.Column(db.Integer, db.ForeignKey('organizacion.id'), nullable=False)
    tipo            = db.Column(db.String(30), nullable=False, default='homedepot')
    _credenciales   = db.Column('credenciales', db.Text, nullable=True)
    activo          = db.Column(db.Boolean, default=True, nullable=False)

    @property
    def credenciales(self):
        if not self._credenciales:
            return {}
        from cryptography.fernet import Fernet, InvalidToken
        key = os.environ.get('FERNET_KEY', '').encode()
        if not key:
            return {}
        try:
            return json.loads(Fernet(key).decrypt(self._credenciales.encode()).decode())
        except (InvalidToken, Exception):
            return {}

    @credenciales.setter
    def credenciales(self, value):
        from cryptography.fernet import Fernet
        key = os.environ.get('FERNET_KEY', '').encode()
        if not key:
            raise ValueError('FERNET_KEY no configurada en variables de entorno')
        self._credenciales = Fernet(key).encrypt(json.dumps(value).encode()).decode()


class FormatoProveedor(db.Model):
    """Mapeo de columnas para exportar OC en el formato propio del proveedor."""
    __tablename__ = 'formato_proveedor'
    __table_args__ = (
        db.UniqueConstraint('proveedor_id', 'organizacion_id',
                            name='uq_formato_proveedor_org'),
    )
    id              = db.Column(db.Integer, primary_key=True)
    proveedor_id    = db.Column(db.Integer, db.ForeignKey('proveedor.id'), nullable=False)
    proveedor       = db.relationship('Proveedor',
                                      backref=db.backref('formato_oc', uselist=False))
    organizacion_id = db.Column(db.Integer, db.ForeignKey('organizacion.id'), nullable=False)
    tipo_archivo    = db.Column(db.String(10),  nullable=False, default='xlsx')
    nombre_archivo  = db.Column(db.String(100), nullable=False, default='OC-{id}')
    # [{"campo": "producto.codigo", "header": "Item Number"}, ...]
    columnas        = db.Column(db.JSON, nullable=False, default=list)
    activo          = db.Column(db.Boolean, default=True, nullable=False)


class EncabezadoOCProveedor(db.Model):
    """Encabezado personalizado (membrete + campos rellenables) del PDF de OC por proveedor."""
    __tablename__ = 'encabezado_oc_proveedor'
    __table_args__ = (
        db.UniqueConstraint('proveedor_id', 'organizacion_id',
                            name='uq_encabezado_oc_proveedor_org'),
    )
    id              = db.Column(db.Integer, primary_key=True)
    proveedor_id    = db.Column(db.Integer, db.ForeignKey('proveedor.id', ondelete='CASCADE'), nullable=False)
    proveedor       = db.relationship('Proveedor',
                                      backref=db.backref('encabezado_oc', uselist=False,
                                                         cascade='all, delete-orphan'))
    organizacion_id = db.Column(db.Integer, db.ForeignKey('organizacion.id', ondelete='CASCADE'), nullable=False)
    activo          = db.Column(db.Boolean, default=True, nullable=False)
    # Membrete: vacío = usar el de la organización.
    logo_url        = db.Column(db.String(255), nullable=True)
    titulo          = db.Column(db.String(200), nullable=True)
    subtitulo       = db.Column(db.Text, nullable=True)
    facturar_a      = db.Column(db.Text, nullable=True)
    # [{"clave", "etiqueta", "valor", "activo", "multilinea", "seccion"}, ...]
    campos          = db.Column(db.JSON, nullable=False, default=list)


class HDSesion(db.Model):
    """Sesión persistente de HD Pro: cookies cifradas, TTL 7 días."""
    __tablename__ = 'hd_sesion'
    id           = db.Column(db.Integer,  primary_key=True)
    org_id       = db.Column(db.Integer,  db.ForeignKey('organizacion.id'), nullable=False)
    proveedor_id = db.Column(db.Integer,  db.ForeignKey('proveedor.id'),    nullable=False)
    _cookies     = db.Column('cookies_json_cifrado', db.Text, nullable=True)
    expira_en    = db.Column(db.DateTime, nullable=False)
    creada_en    = db.Column(db.DateTime, nullable=False, default=now_mx)


class OrdenCompra(db.Model):
    id                   = db.Column(db.Integer, primary_key=True)
    fecha_creacion       = db.Column(db.DateTime, nullable=False, default=now_mx)
    fecha_recepcion      = db.Column(db.DateTime, nullable=True)
    estado               = db.Column(db.String(20), nullable=False, default='borrador')
    proveedor_id         = db.Column(db.Integer, db.ForeignKey('proveedor.id'),    nullable=False)
    proveedor            = db.relationship('Proveedor', backref='ordenes_compra',  lazy=True)
    almacen_id           = db.Column(db.Integer, db.ForeignKey('almacen.id'),      nullable=True)
    almacen              = db.relationship('Almacen', foreign_keys='OrdenCompra.almacen_id')
    creador_id           = db.Column(db.Integer, db.ForeignKey('user.id'),         nullable=False)
    cancelado_por_id     = db.Column(db.Integer, db.ForeignKey('user.id'),         nullable=True)
    organizacion_id      = db.Column(db.Integer, db.ForeignKey('organizacion.id'), nullable=False)
    integracion_status   = db.Column(db.String(20), nullable=True)
    integracion_resultado= db.Column(db.Text,       nullable=True)

    detalles = db.relationship('OrdenCompraDetalle', backref='orden', lazy=True,
                               cascade='all, delete-orphan')

    @property
    def costo_total(self):
        return sum(d.subtotal for d in self.detalles)

    @property
    def totalmente_recibida(self):
        return bool(self.detalles) and all(d.cantidad_pendiente == 0 for d in self.detalles)


class OrdenCompraDetalle(db.Model):
    id                       = db.Column(db.Integer, primary_key=True)
    orden_id                 = db.Column(db.Integer, db.ForeignKey('orden_compra.id'), nullable=False)
    producto_id              = db.Column(db.Integer, db.ForeignKey('producto.id'),     nullable=False)
    producto                 = db.relationship('Producto')
    almacen_id               = db.Column(db.Integer, db.ForeignKey('almacen.id'),     nullable=True)
    almacen                  = db.relationship('Almacen')
    cantidad_solicitada      = db.Column(db.Integer,      nullable=False, default=1)
    cantidad_recibida        = db.Column(db.Integer,      nullable=False, default=0, server_default='0')
    cajas                    = db.Column(db.Float,        nullable=True,  default=0.0)
    costo_unitario_estimado  = db.Column(db.Numeric(10, 2), nullable=True, default=0)
    enlace_proveedor         = db.Column(db.Text,         nullable=True)
    # Distribución por almacén para detalles multi-almacén de OC Rápida.
    # Formato: [{"almacen_id": int, "almacen_nombre": str, "cantidad": int, "recibida": int}]
    # Si es None, el detalle usa almacen_id simple (comportamiento legacy).
    distribucion_almacenes   = db.Column(db.JSON,         nullable=True)

    @property
    def cantidad_pendiente(self):
        return max(0, self.cantidad_solicitada - (self.cantidad_recibida or 0))

    @property
    def subtotal(self):
        return self.cantidad_solicitada * (self.costo_unitario_estimado or 0)


class ProyectoOC(db.Model):
    id              = db.Column(db.Integer, primary_key=True)
    nombre_proyecto = db.Column(db.String(255), nullable=False)
    fecha_creacion  = db.Column(db.DateTime,    nullable=False, default=now_mx)
    estado          = db.Column(db.String(20),  nullable=False, default='borrador')
    creador_id      = db.Column(db.Integer, db.ForeignKey('user.id'),         nullable=False)
    organizacion_id = db.Column(db.Integer, db.ForeignKey('organizacion.id'), nullable=False)
    almacen_id      = db.Column(db.Integer, db.ForeignKey('almacen.id'),      nullable=True)
    almacen         = db.relationship('Almacen', foreign_keys='ProyectoOC.almacen_id')
    fecha_envio     = db.Column(db.DateTime, nullable=True)
    fecha_recepcion = db.Column(db.DateTime, nullable=True)
    recibido_por_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    recibido_por    = db.relationship('User', foreign_keys='ProyectoOC.recibido_por_id',
                                      overlaps='proyectos_oc_creados')

    # Hoja de compra semanal (blueprint hojas-compra-semanales). Todo NULL en una OC de proyecto legada.
    semana_inicio    = db.Column(db.Date, nullable=True, index=True)
    proveedor_id     = db.Column(db.Integer, db.ForeignKey('proveedor.id', ondelete='SET NULL'), nullable=True)
    proveedor        = db.relationship('Proveedor', foreign_keys='ProyectoOC.proveedor_id')
    proveedor_nombre = db.Column(db.String(100), nullable=True)
    proveedor_clave  = db.Column(db.String(100), nullable=True)
    completada_en    = db.Column(db.DateTime, nullable=True)
    aviso_expiracion_enviado = db.Column(db.Boolean, nullable=False, default=False)

    __table_args__ = (
        db.UniqueConstraint('organizacion_id', 'proveedor_clave', 'semana_inicio',
                            name='uq_proyecto_oc_hoja_semana'),
    )

    detalles = db.relationship('ProyectoOCDetalle', backref='proyecto_oc', lazy=True,
                               cascade='all, delete-orphan')

    @property
    def costo_total(self):
        return sum(d.subtotal for d in self.detalles)

    @property
    def totalmente_recibida(self):
        return bool(self.detalles) and all(d.cantidad_pendiente == 0 for d in self.detalles)

    @property
    def es_semanal(self):
        return self.semana_inicio is not None

    @staticmethod
    def filtro_proveedor(nombre):
        """Criterio: algún artículo tiene ese proveedor sugerido (sin distinguir mayúsculas/espacios)."""
        # Normalizar ambos lados en SQL para que coincida la misma regla de lower() de la BD.
        return ProyectoOC.detalles.any(
            func.lower(func.trim(ProyectoOCDetalle.proveedor_sugerido)) == func.lower(func.trim(nombre))
        )


class ProyectoOCDetalle(db.Model):
    id                  = db.Column(db.Integer, primary_key=True)
    proyecto_oc_id      = db.Column(db.Integer, db.ForeignKey('proyecto_oc.id'), nullable=False)
    producto_id         = db.Column(db.Integer, db.ForeignKey('producto.id'),    nullable=True)
    producto            = db.relationship('Producto')
    descripcion_nuevo   = db.Column(db.Text,         nullable=True)
    proveedor_sugerido  = db.Column(db.String(255),  nullable=True)
    cantidad            = db.Column(db.Integer,      nullable=False, default=1)
    cantidad_recibida   = db.Column(db.Integer,      nullable=False, default=0, server_default='0')
    costo_unitario      = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    enlace_proveedor    = db.Column(db.Text,         nullable=True)
    comentarios_detalle = db.Column(db.Text,         nullable=True)

    # Hoja semanal: quién lo pidió, SKU del proveedor, proyecto y rechazo. NULL/False en OC legadas.
    solicitante_id       = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='SET NULL'), nullable=True)
    solicitante          = db.relationship('User', foreign_keys='ProyectoOCDetalle.solicitante_id')
    rechazado_por_id     = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='SET NULL'), nullable=True)
    sku_proveedor        = db.Column(db.String(60),  nullable=True)
    proyecto_descripcion = db.Column(db.String(200), nullable=True)
    rechazado            = db.Column(db.Boolean, nullable=False, default=False)
    motivo_rechazo       = db.Column(db.String(300), nullable=True)

    @property
    def cantidad_pendiente(self):
        return max(0, self.cantidad - (self.cantidad_recibida or 0))

    @property
    def subtotal(self):
        return self.cantidad * self.costo_unitario

    @property
    def descripcion(self):
        return self.producto.nombre if self.producto else (self.descripcion_nuevo or '')
