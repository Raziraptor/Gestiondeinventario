"""
Application Factory — punto de entrada del paquete app/.
create_app() inicializa Flask, extensiones, blueprints y CLI.
"""

import json
import secrets
import time
from decimal import Decimal

_badge_cache: dict = {}   # {org_id: (expires_at, payload)}
_BADGE_TTL = 30           # seconds
_BADGE_CACHE_MAX = 500    # L-13: cap size to prevent unbounded growth

from flask import Flask
from flask.json.provider import DefaultJSONProvider
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import config
from .extensions import db, login_manager, csrf, limiter, mail


class _JSONProvider(DefaultJSONProvider):
    @staticmethod
    def default(o):
        if isinstance(o, Decimal):
            return float(o)
        return DefaultJSONProvider.default(o)


def create_app(config_name=None):
    """Crea y configura la aplicación Flask."""
    import os
    if config_name is None:
        config_name = os.environ.get('FLASK_ENV', 'production')

    app = Flask(
        __name__,
        template_folder='../templates',
        static_folder='../static',
    )
    app.config.from_object(config[config_name])

    # nginx es el único proxy delante: sin esto el limitador ve siempre 127.0.0.1
    # y todos los usuarios comparten un mismo contador de intentos.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1)

    # Werkzeug 2.x lee max_form_parts directo del request_class (Flask 3.x lo lee
    # del config automáticamente; esto cubre ambas versiones).
    if hasattr(app.request_class, 'max_form_parts'):
        app.request_class.max_form_parts = app.config.get('MAX_FORM_PARTS', 5000)

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    mail.init_app(app)

    limiter._storage_uri = app.config.get('RATELIMIT_STORAGE_URI', 'memory://')
    limiter.init_app(app)

    app.json_provider_class = _JSONProvider
    app.json = _JSONProvider(app)

    app.jinja_env.add_extension('jinja2.ext.do')
    app.jinja_env.filters['fromjson'] = lambda s: json.loads(s) if s else {}

    login_manager.login_view = 'auth.login'
    login_manager.login_message = 'Por favor, inicia sesión para acceder a esta página.'
    login_manager.login_message_category = 'info'

    from .models.auth import User

    @login_manager.user_loader
    def load_user(user_id):
        # H-02: user_id puede ser "uid:pw_suffix" para invalidar sesiones al cambiar contraseña
        parts = str(user_id).split(':', 1)
        try:
            uid = int(parts[0])
        except (ValueError, IndexError):
            return None
        u = User.query.get(uid)
        if not u or not u.is_active:
            return None
        if len(parts) == 2 and u.password_hash and parts[1] != u.password_hash[-16:]:
            return None
        return u

    from . import models  # noqa: F401 — registra todos los modelos en SQLAlchemy

    _register_blueprints(app)

    from .cli.commands import register_commands
    register_commands(app)

    _register_security_headers(app)
    _register_context_processors(app)
    _register_static_cache_busting(app)

    return app


def _register_static_cache_busting(app):
    """url_for('static', ...) agrega ?v=<mtime> para que navegador y service
    worker (cache-first en /static/) descarguen el archivo nuevo tras un deploy."""
    import os

    @app.url_defaults
    def _static_version(endpoint, values):
        if endpoint != 'static' or 'filename' not in values or 'v' in values:
            return
        try:
            values['v'] = int(os.stat(os.path.join(app.static_folder, values['filename'])).st_mtime)
        except OSError:
            pass


def _register_blueprints(app):
    from .blueprints.main import main_bp
    app.register_blueprint(main_bp)

    from .blueprints.auth import auth_bp
    app.register_blueprint(auth_bp)

    from .blueprints.inventory import inventory_bp
    app.register_blueprint(inventory_bp)

    from .blueprints.purchasing import purchasing_bp
    app.register_blueprint(purchasing_bp)

    from .blueprints.finance import finance_bp
    app.register_blueprint(finance_bp)

    from .blueprints.admin import admin_bp
    app.register_blueprint(admin_bp)

    from .blueprints.reports import reports_bp
    app.register_blueprint(reports_bp)

    from .blueprints.api import api_bp
    app.register_blueprint(api_bp)

    from .blueprints.incidents import incidents_bp
    app.register_blueprint(incidents_bp)

    from .blueprints.chatbot import chatbot_bp
    app.register_blueprint(chatbot_bp)


def _register_security_headers(app):
    from flask import g

    @app.before_request
    def _generate_csp_nonce():
        g.csp_nonce = secrets.token_urlsafe(16)

    @app.after_request
    def add_security_headers(response):
        nonce = g.get('csp_nonce', '')
        response.headers['X-Frame-Options'] = 'SAMEORIGIN'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
        response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        response.headers['Permissions-Policy'] = 'geolocation=(), microphone=()'
        response.headers['X-XSS-Protection'] = '1; mode=block'
        csp = (
            "default-src 'self'; "
            f"script-src 'self' 'nonce-{nonce}' cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' cdn.jsdelivr.net fonts.googleapis.com; "
            "font-src 'self' data: cdn.jsdelivr.net fonts.gstatic.com; "
            "img-src 'self' data: blob: https:; "
            "connect-src 'self';"
        )
        response.headers['Content-Security-Policy'] = csp
        return response


def _register_context_processors(app):
    from flask import g
    from flask_login import current_user

    @app.context_processor
    def inject_csp_nonce():
        return {'csp_nonce': lambda: g.get('csp_nonce', '')}

    @app.context_processor
    def inject_nav_badges():
        if not current_user.is_authenticated or not current_user.organizacion_id:
            return {'nav_badges': {}, 'aprobaciones_badge': 0, 'servicios_badge': 0, 'soporte_badge': 0}
        try:
            org_id = current_user.organizacion_id
            cached = _badge_cache.get(org_id)
            if cached and time.time() < cached[0]:
                return cached[1]

            from datetime import date
            from .models import OrdenCompra, PagoServicio, Servicio, Stock, Almacen, SolicitudAprobacion, SoporteReporte
            servicios_vencidos = PagoServicio.query.join(Servicio).filter(
                Servicio.organizacion_id == org_id,
                PagoServicio.estado.in_(['pendiente', 'vencido']),
                PagoServicio.fecha_vencimiento <= date.today()
            ).count()
            aprobaciones = SolicitudAprobacion.query.filter_by(
                organizacion_id=org_id, estado='pendiente'
            ).count()
            soporte_abiertos = SoporteReporte.query.filter_by(
                organizacion_id=org_id, estado='abierto'
            ).count() if current_user.rol in ('admin', 'super_admin') else 0
            payload = {'nav_badges': {
                'oc_pendientes': OrdenCompra.query.filter_by(
                    organizacion_id=org_id, estado='aprobada').count(),
                'servicios_vencidos': servicios_vencidos,
                'aprobaciones_pendientes': aprobaciones,
                'stock_critico': Stock.query.join(Almacen).filter(
                    Almacen.organizacion_id == org_id,
                    Stock.cantidad <= Stock.stock_minimo
                ).count(),
            },
            'aprobaciones_badge': aprobaciones,
            'servicios_badge': servicios_vencidos,
            'soporte_badge': soporte_abiertos,
            }
            # L-13: evict expired entries if cache is at capacity
            if len(_badge_cache) >= _BADGE_CACHE_MAX:
                _now = time.time()
                for _k in [k for k, v in _badge_cache.items() if v[0] < _now]:
                    del _badge_cache[_k]
                if len(_badge_cache) >= _BADGE_CACHE_MAX:
                    _badge_cache.clear()
            _badge_cache[org_id] = (time.time() + _BADGE_TTL, payload)
            return payload
        except Exception:
            return {'nav_badges': {}, 'aprobaciones_badge': 0, 'servicios_badge': 0, 'soporte_badge': 0}

    @app.context_processor
    def inject_vapid_key():
        import os
        return {'vapid_public_key': os.environ.get('VAPID_PUBLIC_KEY', '')}
