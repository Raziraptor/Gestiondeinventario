"""
CLI commands del ERP — registrados en create_app().
Extraídos de app.py sección 3 (Comandos CLI).
"""

import click
from flask.cli import with_appcontext
from sqlalchemy import text, inspect


def register_commands(app):
    """Registra todos los comandos flask CLI en la app."""

    @app.cli.command('create-db')
    @with_appcontext
    def create_db():
        """Crea todas las tablas de la base de datos."""
        from app.extensions import db
        db.create_all()
        print('Base de datos y tablas creadas.')

    @app.cli.command('fix-db-proyectos')
    @with_appcontext
    def fix_db_proyectos():
        """Amplía columnas de proyecto_oc_detalle. Idempotente."""
        from app.extensions import db
        stmts = [
            "ALTER TABLE proyecto_oc_detalle ADD COLUMN IF NOT EXISTS enlace_proveedor VARCHAR(500)",
            "ALTER TABLE proyecto_oc_detalle ADD COLUMN IF NOT EXISTS comentarios_detalle TEXT",
            "ALTER TABLE proyecto_oc_detalle ALTER COLUMN descripcion_nuevo TYPE TEXT",
            "ALTER TABLE proyecto_oc_detalle ALTER COLUMN proveedor_sugerido TYPE VARCHAR(255)",
        ]
        with db.engine.connect() as conn:
            for stmt in stmts:
                try:
                    conn.execute(text(stmt)); conn.commit(); print(f'OK: {stmt[:60]}')
                except Exception as e:
                    conn.rollback(); print(f'Omitido: {e}')

    @app.cli.command('fix-movimiento-tipo')
    @with_appcontext
    def fix_movimiento_tipo():
        """Amplía movimiento.tipo: 'transferencia-entrada' mide 21. Idempotente."""
        from app.extensions import db
        if db.engine.dialect.name == 'postgresql':
            with db.engine.connect() as conn:
                conn.execute(text("ALTER TABLE movimiento ALTER COLUMN tipo TYPE VARCHAR(30)"))
                conn.commit()
        print('OK: movimiento.tipo VARCHAR(30)')

    @app.cli.command('fix-float-to-numeric')
    @with_appcontext
    def fix_float_to_numeric():
        """Migra montos de DOUBLE PRECISION → NUMERIC(10,2). Idempotente."""
        from app.extensions import db
        columnas = [
            ('producto', 'precio_unitario'),
            ('orden_compra_detalle', 'costo_unitario_estimado'),
            ('gasto', 'monto'), ('pago_servicio', 'monto'),
            ('factura_proveedor', 'monto'), ('proyecto_oc_detalle', 'costo_unitario'),
            ('presupuesto', 'monto'),
        ]
        with db.engine.connect() as conn:
            for tabla, columna in columnas:
                row = conn.execute(text(
                    "SELECT data_type FROM information_schema.columns "
                    "WHERE table_name=:t AND column_name=:c"
                ), {'t': tabla, 'c': columna}).fetchone()
                if not row:
                    print(f'OMITIDO: {tabla}.{columna} no encontrada'); continue
                if row[0] != 'double precision':
                    print(f'OMITIDO: {tabla}.{columna} ya es {row[0]}'); continue
                try:
                    conn.execute(text(
                        f"ALTER TABLE {tabla} ALTER COLUMN {columna} "
                        f"TYPE NUMERIC(10,2) USING ROUND({columna}::NUMERIC, 2)"
                    )); conn.commit(); print(f'OK: {tabla}.{columna} → NUMERIC(10,2)')
                except Exception as e:
                    conn.rollback(); print(f'ERROR {tabla}.{columna}: {e}')

    @app.cli.command('fix-add-totp')
    @with_appcontext
    def fix_add_totp():
        """Agrega las columnas de verificación en dos pasos a "user". Idempotente."""
        from app.extensions import db
        if db.engine.dialect.name == 'postgresql':
            with db.engine.connect() as conn:
                conn.execute(text('ALTER TABLE "user" ADD COLUMN IF NOT EXISTS totp_secret TEXT'))
                conn.execute(text('ALTER TABLE "user" ADD COLUMN IF NOT EXISTS totp_activo BOOLEAN NOT NULL DEFAULT FALSE'))
                conn.execute(text('ALTER TABLE "user" ADD COLUMN IF NOT EXISTS totp_recovery TEXT'))
                conn.commit()
        print('fix-add-totp completado.')

    @app.cli.command('reset-2fa')
    @click.argument('username')
    @with_appcontext
    def reset_2fa(username):
        """Quita la verificación en dos pasos de un usuario que perdió su teléfono y sus códigos."""
        from app.extensions import db
        from app.models import User
        from app.services import totp
        user = User.query.filter_by(username=username).first()
        if not user:
            print(f'No existe el usuario {username}.'); return
        totp.desactivar(user)
        db.session.commit()
        print(f'Verificación en dos pasos desactivada para {username}.')

    @app.cli.command('fix-add-token-usado')
    @with_appcontext
    def fix_add_token_usado():
        """Crea tabla token_usado (blocklist de resets). Idempotente."""
        from app.extensions import db
        with db.engine.connect() as conn:
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS token_usado (
                    id SERIAL PRIMARY KEY,
                    token_hash VARCHAR(64) NOT NULL UNIQUE,
                    usado_en TIMESTAMP NOT NULL DEFAULT NOW(),
                    expira_en TIMESTAMP NOT NULL
                )
            """))
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS ix_token_usado_token_hash ON token_usado(token_hash)"
            ))
            conn.commit()
        print('fix-add-token-usado completado.')

    @app.cli.command('limpiar-tokens-expirados')
    @with_appcontext
    def limpiar_tokens():
        """Elimina tokens de reset ya expirados."""
        from app.extensions import db
        with db.engine.connect() as conn:
            r = conn.execute(text("DELETE FROM token_usado WHERE expira_en < NOW()"))
            conn.commit()
        print(f'limpiar-tokens-expirados: {r.rowcount} registros eliminados.')

    @app.cli.command('migrate-fase-c')
    @with_appcontext
    def migrate_fase_c():
        """Añade centro_costo_id a tablas financieras. Idempotente."""
        from app.extensions import db
        stmts = [
            "ALTER TABLE gasto ADD COLUMN IF NOT EXISTS centro_costo_id INTEGER REFERENCES centro_costo(id) ON DELETE SET NULL",
            "ALTER TABLE pago_servicio ADD COLUMN IF NOT EXISTS centro_costo_id INTEGER REFERENCES centro_costo(id) ON DELETE SET NULL",
            "ALTER TABLE factura_proveedor ADD COLUMN IF NOT EXISTS centro_costo_id INTEGER REFERENCES centro_costo(id) ON DELETE SET NULL",
        ]
        with db.engine.connect() as conn:
            for stmt in stmts:
                try:
                    conn.execute(text(stmt)); conn.commit(); print(f'OK: {stmt[:60]}')
                except Exception as e:
                    conn.rollback(); print(f'Omitido: {e}')

    @app.cli.command('add-hd-integration')
    @with_appcontext
    def add_hd_integration():
        """Crea tabla proveedor_integracion y columnas HD. Idempotente."""
        from app.extensions import db
        conn = db.engine.connect()
        inspector = inspect(db.engine)
        existing = inspector.get_table_names()
        if 'proveedor_integracion' not in existing:
            conn.execute(text("""
                CREATE TABLE proveedor_integracion (
                    id SERIAL PRIMARY KEY,
                    proveedor_id INTEGER NOT NULL REFERENCES proveedor(id),
                    organizacion_id INTEGER NOT NULL REFERENCES organizacion(id),
                    tipo VARCHAR(30) NOT NULL DEFAULT 'homedepot',
                    credenciales TEXT,
                    activo BOOLEAN NOT NULL DEFAULT TRUE
                )
            """)); conn.commit()
            print('add-hd-integration: tabla proveedor_integracion creada.')
        def col_exists(t, c):
            return c in [x['name'] for x in inspector.get_columns(t)]
        for tabla, col, tipo in [
            ('producto', 'hd_sku', 'VARCHAR(30)'),
            ('orden_compra', 'integracion_status', 'VARCHAR(20)'),
            ('orden_compra', 'integracion_resultado', 'TEXT'),
        ]:
            if not col_exists(tabla, col):
                conn.execute(text(f"ALTER TABLE {tabla} ADD COLUMN {col} {tipo}"))
                conn.commit(); print(f'add-hd-integration: {tabla}.{col} añadida.')
        conn.close()
        print('add-hd-integration completado.')

    @app.cli.command('add-hd-session-table')
    @with_appcontext
    def add_hd_session_table():
        """Crea tabla hd_sesion para cookies persistentes HD Pro. Idempotente."""
        from app.extensions import db
        conn = db.engine.connect()
        inspector = inspect(db.engine)
        if 'hd_sesion' not in inspector.get_table_names():
            conn.execute(text("""
                CREATE TABLE hd_sesion (
                    id SERIAL PRIMARY KEY,
                    org_id INTEGER NOT NULL REFERENCES organizacion(id),
                    proveedor_id INTEGER NOT NULL REFERENCES proveedor(id),
                    cookies_json_cifrado TEXT,
                    expira_en TIMESTAMP NOT NULL,
                    creada_en TIMESTAMP NOT NULL DEFAULT NOW(),
                    UNIQUE(org_id, proveedor_id)
                )
            """)); conn.commit()
            print('add-hd-session-table: tabla hd_sesion creada.')
        else:
            print('add-hd-session-table: hd_sesion ya existe.')
        conn.close()

    @app.cli.command('gen-hd-fernet-key')
    @with_appcontext
    def gen_hd_fernet_key():
        """Genera clave Fernet para cifrar credenciales de proveedores."""
        from cryptography.fernet import Fernet
        key = Fernet.generate_key().decode()
        print(f'\nFERNET_KEY={key}\n')
        print('Añade esta línea a tu .env o al servicio de systemd.')

    @app.cli.command('make-super-admin')
    @with_appcontext
    @click.argument('username')
    def make_super_admin(username):
        """Asigna rol super_admin a un usuario existente."""
        from app.extensions import db
        from app.models.auth import User
        user = User.query.filter_by(username=username).first()
        if user:
            user.rol = 'super_admin'; user.organizacion_id = None
            db.session.commit(); print(f"'{username}' ahora es Super Admin.")
        else:
            print(f"Usuario '{username}' no encontrado.")

    @app.cli.command('fix-add-cantidad-recibida')
    @with_appcontext
    def fix_add_cantidad_recibida():
        """Añade cantidad_recibida a detalles de OC para recepción parcial. Idempotente."""
        from app.extensions import db
        stmts = [
            "ALTER TABLE orden_compra_detalle ADD COLUMN IF NOT EXISTS cantidad_recibida INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE proyecto_oc_detalle ADD COLUMN IF NOT EXISTS cantidad_recibida INTEGER NOT NULL DEFAULT 0",
        ]
        with db.engine.connect() as conn:
            for stmt in stmts:
                try:
                    conn.execute(text(stmt)); conn.commit(); print(f'OK: {stmt[:70]}')
                except Exception as e:
                    conn.rollback(); print(f'Omitido: {e}')
        print('fix-add-cantidad-recibida completado.')

    @app.cli.command('fix-oc-detalle-almacen')
    @with_appcontext
    def fix_oc_detalle_almacen():
        """Añade almacen_id a orden_compra_detalle y relaja orden_compra.almacen_id a nullable. Idempotente."""
        from app.extensions import db
        stmts = [
            "ALTER TABLE orden_compra_detalle ADD COLUMN IF NOT EXISTS almacen_id INTEGER REFERENCES almacen(id) ON DELETE SET NULL",
            "ALTER TABLE orden_compra ALTER COLUMN almacen_id DROP NOT NULL",
        ]
        with db.engine.connect() as conn:
            for stmt in stmts:
                try:
                    conn.execute(text(stmt)); conn.commit(); print(f'OK: {stmt[:70]}')
                except Exception as e:
                    conn.rollback(); print(f'Omitido: {e}')
        print('fix-oc-detalle-almacen completado.')

    @app.cli.command('fix-add-user-is-active')
    @with_appcontext
    def fix_add_user_is_active():
        """Añade columna is_active a user. Idempotente."""
        from app.extensions import db
        stmts = [
            "ALTER TABLE \"user\" ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE",
        ]
        with db.engine.connect() as conn:
            for stmt in stmts:
                try:
                    conn.execute(text(stmt)); conn.commit(); print(f'OK: {stmt}')
                except Exception as e:
                    conn.rollback(); print(f'Omitido: {e}')
        print('fix-add-user-is-active completado.')

    @app.cli.command('fix-oc-distribucion-almacenes')
    @with_appcontext
    def fix_oc_distribucion_almacenes():
        """Añade distribucion_almacenes (JSONB) a orden_compra_detalle. Idempotente."""
        from app.extensions import db
        from sqlalchemy import text
        stmt = ('ALTER TABLE orden_compra_detalle '
                'ADD COLUMN IF NOT EXISTS distribucion_almacenes JSONB')
        with db.engine.connect() as conn:
            try:
                conn.execute(text(stmt)); conn.commit(); print(f'OK: {stmt}')
            except Exception as e:
                conn.rollback(); print(f'Omitido: {e}')
        print('fix-oc-distribucion-almacenes completado.')

    @app.cli.command('fix-add-formato-proveedor')
    @with_appcontext
    def fix_add_formato_proveedor():
        """Crea tabla formato_proveedor para formatos de OC por proveedor. Idempotente."""
        from app.extensions import db
        with db.engine.connect() as conn:
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS formato_proveedor (
                        id SERIAL PRIMARY KEY,
                        proveedor_id INTEGER NOT NULL REFERENCES proveedor(id) ON DELETE CASCADE,
                        organizacion_id INTEGER NOT NULL REFERENCES organizacion(id) ON DELETE CASCADE,
                        tipo_archivo VARCHAR(10) NOT NULL DEFAULT 'xlsx',
                        nombre_archivo VARCHAR(100) NOT NULL DEFAULT 'OC-{id}',
                        columnas JSONB NOT NULL DEFAULT '[]',
                        activo BOOLEAN NOT NULL DEFAULT TRUE,
                        CONSTRAINT uq_formato_proveedor_org UNIQUE (proveedor_id, organizacion_id)
                    )
                """)); conn.commit()
                print('fix-add-formato-proveedor: tabla creada.')
            except Exception as e:
                conn.rollback(); print(f'Omitido: {e}')
            try:
                conn.execute(text(
                    'CREATE INDEX IF NOT EXISTS ix_formato_proveedor_org '
                    'ON formato_proveedor(organizacion_id)'
                )); conn.commit()
                print('fix-add-formato-proveedor: índice creado.')
            except Exception as e:
                conn.rollback(); print(f'Omitido índice: {e}')
        print('fix-add-formato-proveedor completado.')

    @app.cli.command('add-encabezado-oc-table')
    @with_appcontext
    def add_encabezado_oc_table():
        """Crea tabla encabezado_oc_proveedor (encabezado PDF de OC por proveedor). Idempotente."""
        from app.extensions import db
        stmts = [
            """
            CREATE TABLE IF NOT EXISTS encabezado_oc_proveedor (
                id SERIAL PRIMARY KEY,
                proveedor_id INTEGER NOT NULL REFERENCES proveedor(id) ON DELETE CASCADE,
                organizacion_id INTEGER NOT NULL REFERENCES organizacion(id) ON DELETE CASCADE,
                activo BOOLEAN NOT NULL DEFAULT TRUE,
                logo_url VARCHAR(255),
                titulo VARCHAR(200),
                subtitulo TEXT,
                facturar_a TEXT,
                campos JSONB NOT NULL DEFAULT '[]',
                CONSTRAINT uq_encabezado_oc_proveedor_org UNIQUE (proveedor_id, organizacion_id)
            )
            """,
            'CREATE INDEX IF NOT EXISTS ix_encabezado_oc_proveedor_org '
            'ON encabezado_oc_proveedor(organizacion_id)',
        ]
        with db.engine.connect() as conn:
            for stmt in stmts:
                try:
                    conn.execute(text(stmt)); conn.commit()
                    print(f'OK: {" ".join(stmt.split())[:70]}')
                except Exception as e:
                    conn.rollback(); print(f'Omitido: {e}')
        print('add-encabezado-oc-table completado.')

    @app.cli.command('fix-almacen-delete-nullable')
    @with_appcontext
    def fix_almacen_delete_nullable():
        """Hace nullable movimiento.almacen_id y salida.almacen_id para permitir eliminar almacenes. Idempotente."""
        from app.extensions import db
        stmts = [
            "ALTER TABLE movimiento ALTER COLUMN almacen_id DROP NOT NULL",
            "ALTER TABLE salida ALTER COLUMN almacen_id DROP NOT NULL",
        ]
        with db.engine.connect() as conn:
            for stmt in stmts:
                try:
                    conn.execute(text(stmt)); conn.commit(); print(f'OK: {stmt}')
                except Exception as e:
                    conn.rollback(); print(f'Omitido: {e}')
        print('fix-almacen-delete-nullable completado.')

    @app.cli.command('limpiar-push-subs')
    @with_appcontext
    def limpiar_push_subs():
        """Elimina todas las suscripciones push (usar tras cambiar claves VAPID)."""
        from app.extensions import db
        from app.models.system import PushSubscription
        n = PushSubscription.query.delete(); db.session.commit()
        print(f'limpiar-push-subs: {n} suscripciones eliminadas.')

    @app.cli.command('fix-add-incidencias')
    @with_appcontext
    def fix_add_incidencias():
        """Crea las tablas del módulo de incidencias. Idempotente."""
        from app.extensions import db
        with db.engine.connect() as conn:
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS incidencia (
                    id               SERIAL PRIMARY KEY,
                    folio            VARCHAR(20)  NOT NULL,
                    titulo           VARCHAR(300) NOT NULL,
                    fecha            DATE         NOT NULL,
                    hora             VARCHAR(10)  NOT NULL,
                    ubicacion        VARCHAR(200) NOT NULL,
                    reportado_por    VARCHAR(150) NOT NULL,
                    cargo_reporta    VARCHAR(150),
                    contacto_reporta VARCHAR(100),
                    tipo             VARCHAR(50)  NOT NULL,
                    tipo_otro        VARCHAR(150),
                    prioridad        VARCHAR(20)  NOT NULL,
                    severidad        VARCHAR(20)  NOT NULL,
                    lesionados       BOOLEAN      NOT NULL DEFAULT FALSE,
                    descripcion      TEXT         NOT NULL,
                    foto1_path       VARCHAR(300), foto1_desc VARCHAR(300),
                    foto2_path       VARCHAR(300), foto2_desc VARCHAR(300),
                    foto3_path       VARCHAR(300), foto3_desc VARCHAR(300),
                    responsable_nombre   VARCHAR(150),
                    responsable_puesto   VARCHAR(150),
                    asignado_por         VARCHAR(150),
                    fecha_asignacion     DATE,
                    fecha_compromiso     DATE,
                    contacto_responsable VARCHAR(100),
                    estado           VARCHAR(30)  NOT NULL DEFAULT 'Abierto',
                    progreso         INTEGER      NOT NULL DEFAULT 0,
                    causa_raiz       TEXT,
                    impacto          TEXT,
                    mostrar_costos   BOOLEAN      NOT NULL DEFAULT TRUE,
                    estado_final       VARCHAR(50),
                    fecha_cierre       DATE,
                    comentarios_cierre TEXT,
                    firma_reporto      VARCHAR(150),
                    firma_responsable  VARCHAR(150),
                    firma_vobo         VARCHAR(150),
                    organizacion_id  INTEGER NOT NULL REFERENCES organizacion(id) ON DELETE CASCADE,
                    creador_id       INTEGER NOT NULL REFERENCES "user"(id),
                    creado_en        TIMESTAMP NOT NULL DEFAULT NOW(),
                    actualizado_en   TIMESTAMP NOT NULL DEFAULT NOW(),
                    CONSTRAINT _uc_incidencia_folio_org UNIQUE (folio, organizacion_id)
                )
            """))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS incidencia_avance (
                    id            SERIAL PRIMARY KEY,
                    incidencia_id INTEGER NOT NULL REFERENCES incidencia(id) ON DELETE CASCADE,
                    texto         TEXT    NOT NULL,
                    porcentaje    INTEGER NOT NULL DEFAULT 0,
                    concluido     BOOLEAN NOT NULL DEFAULT FALSE,
                    foto_path     VARCHAR(300),
                    autor_id      INTEGER NOT NULL REFERENCES "user"(id),
                    creado_en     TIMESTAMP NOT NULL DEFAULT NOW()
                )
            """))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS incidencia_accion (
                    id            SERIAL PRIMARY KEY,
                    incidencia_id INTEGER NOT NULL REFERENCES incidencia(id) ON DELETE CASCADE,
                    accion        VARCHAR(500) NOT NULL,
                    responsable   VARCHAR(150),
                    fecha_limite  DATE
                )
            """))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS incidencia_costo (
                    id            SERIAL PRIMARY KEY,
                    incidencia_id INTEGER NOT NULL REFERENCES incidencia(id) ON DELETE CASCADE,
                    concepto      VARCHAR(200) NOT NULL,
                    descripcion   VARCHAR(500),
                    monto         NUMERIC(10,2) NOT NULL DEFAULT 0
                )
            """))
            conn.commit()
        print('fix-add-incidencias: tablas incidencia, incidencia_avance, incidencia_accion, incidencia_costo creadas.')

    @app.cli.command('fix-incidencias-v2')
    @with_appcontext
    def fix_incidencias_v2():
        """Agrega columnas descripcion_lesionados y asignado_user_id a incidencia. Idempotente."""
        from app.extensions import db
        with db.engine.connect() as conn:
            conn.execute(db.text("""
                ALTER TABLE incidencia
                    ADD COLUMN IF NOT EXISTS descripcion_lesionados TEXT,
                    ADD COLUMN IF NOT EXISTS asignado_user_id INTEGER REFERENCES "user"(id)
            """))
            conn.commit()
        print('fix-incidencias-v2: columnas descripcion_lesionados y asignado_user_id agregadas.')

    @app.cli.command('fix-add-chatbot')
    @with_appcontext
    def fix_add_chatbot():
        """Crea tablas del chatbot de soporte. Idempotente."""
        from app.extensions import db
        with db.engine.connect() as conn:
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS chat_conversacion (
                    id SERIAL PRIMARY KEY,
                    organizacion_id INTEGER NOT NULL REFERENCES organizacion(id) ON DELETE CASCADE,
                    usuario_id INTEGER NOT NULL REFERENCES "user"(id) ON DELETE CASCADE,
                    creado_en TIMESTAMP NOT NULL DEFAULT NOW()
                )
            """))
            conn.commit()
            print('OK: chat_conversacion')

            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS chat_mensaje (
                    id SERIAL PRIMARY KEY,
                    conversacion_id INTEGER NOT NULL REFERENCES chat_conversacion(id) ON DELETE CASCADE,
                    rol VARCHAR(10) NOT NULL,
                    contenido TEXT NOT NULL,
                    creado_en TIMESTAMP NOT NULL DEFAULT NOW()
                )
            """))
            conn.commit()
            print('OK: chat_mensaje')

            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS soporte_reporte (
                    id SERIAL PRIMARY KEY,
                    organizacion_id INTEGER NOT NULL REFERENCES organizacion(id) ON DELETE CASCADE,
                    usuario_id INTEGER NOT NULL REFERENCES "user"(id) ON DELETE CASCADE,
                    titulo VARCHAR(300) NOT NULL,
                    descripcion TEXT NOT NULL,
                    conversacion_id INTEGER REFERENCES chat_conversacion(id) ON DELETE SET NULL,
                    estado VARCHAR(20) NOT NULL DEFAULT 'abierto',
                    nota_admin TEXT,
                    creado_en TIMESTAMP NOT NULL DEFAULT NOW(),
                    actualizado_en TIMESTAMP NOT NULL DEFAULT NOW()
                )
            """))
            conn.commit()
            print('OK: soporte_reporte')
        print('fix-add-chatbot completado.')

    @app.cli.command('fix-incidencias-v3')
    @with_appcontext
    def fix_incidencias_v3():
        """Incidencias v3: tablas nuevas, columnas nuevas y backfill de pendientes. Idempotente."""
        from app.extensions import db
        from app.models import (Departamento, DepartamentoMiembro, Notificacion,
                                Pendiente, PendienteFoto)
        from app.services.incidencias_migracion import backfill_pendientes, conceder_permiso_crear_a_creadores

        db.metadata.create_all(db.engine, checkfirst=True, tables=[
            Departamento.__table__, DepartamentoMiembro.__table__, Pendiente.__table__,
            PendienteFoto.__table__, Notificacion.__table__,
        ])
        print('OK: tablas departamento, departamento_miembro, pendiente, pendiente_foto, notificacion')
        permiso_nuevo = 'perm_crear_incidencias' not in {c['name'] for c in inspect(db.engine).get_columns('user')}
        if db.engine.dialect.name == 'postgresql':
            stmts = [
                'ALTER TABLE incidencia ADD COLUMN IF NOT EXISTS expira_en TIMESTAMP',
                'CREATE INDEX IF NOT EXISTS ix_incidencia_expira_en ON incidencia(expira_en)',
                'ALTER TABLE incidencia ADD COLUMN IF NOT EXISTS aviso_expiracion_enviado BOOLEAN NOT NULL DEFAULT FALSE',
                'ALTER TABLE incidencia_avance ADD COLUMN IF NOT EXISTS pendiente_id INTEGER REFERENCES pendiente(id) ON DELETE SET NULL',
                'CREATE INDEX IF NOT EXISTS ix_incidencia_avance_pendiente_id ON incidencia_avance(pendiente_id)',
                'ALTER TABLE "user" ADD COLUMN IF NOT EXISTS nombre_completo VARCHAR(120)',
                'ALTER TABLE "user" ADD COLUMN IF NOT EXISTS perm_crear_incidencias BOOLEAN NOT NULL DEFAULT FALSE',
            ]
            with db.engine.connect() as conn:
                for stmt in stmts:
                    conn.execute(text(stmt)); conn.commit(); print(f'OK: {stmt[:70]}')
        else:
            print(f'DDL de columnas omitido ({db.engine.dialect.name}): create_all ya las creó.')
        if permiso_nuevo:
            print(f'permiso perm_crear_incidencias concedido a {conceder_permiso_crear_a_creadores()} usuario(s) que ya habían creado incidencias')
        c = backfill_pendientes()
        print(f"fix-incidencias-v3: pendientes creados={c['pendientes']} fotos={c['fotos']} "
              f"avances={c['avances']} gracia={c['gracia']}")

    @app.cli.command('limpiar-incidencias-cerradas')
    @click.option('--dry-run', is_flag=True, help='Solo muestra qué se avisaría y qué se borraría.')
    @with_appcontext
    def limpiar_incidencias_cerradas(dry_run):
        """Avisa a 5 días y borra incidencias cerradas vencidas (cron diario). Idempotente."""
        from app.services.incidencias_retencion import ejecutar_retencion
        r = ejecutar_retencion(dry_run=dry_run)
        prefijo = 'limpiar-incidencias-cerradas (dry-run)' if dry_run else 'limpiar-incidencias-cerradas'
        print(f"{prefijo}: por_avisar={r['por_avisar']} avisadas={r['avisadas']} "
              f"por_eliminar={r['por_eliminar']} eliminadas={r['eliminadas']} "
              f"archivos_borrados={r['archivos_borrados']} archivos_rechazados={r['archivos_rechazados']} "
              f"errores={r['errores']}")

    @app.cli.command('fix-hojas-compra-semanales')
    @with_appcontext
    def fix_hojas_compra_semanales():
        """Hojas de compra semanales: columnas e índices nuevos. Idempotente."""
        from app.extensions import db
        if db.engine.dialect.name == 'postgresql':
            stmts = [
                'ALTER TABLE proyecto_oc ADD COLUMN IF NOT EXISTS semana_inicio DATE',
                'ALTER TABLE proyecto_oc ADD COLUMN IF NOT EXISTS proveedor_id INTEGER REFERENCES proveedor(id) ON DELETE SET NULL',
                'ALTER TABLE proyecto_oc ADD COLUMN IF NOT EXISTS proveedor_nombre VARCHAR(100)',
                'ALTER TABLE proyecto_oc ADD COLUMN IF NOT EXISTS proveedor_clave VARCHAR(100)',
                'ALTER TABLE proyecto_oc ADD COLUMN IF NOT EXISTS completada_en TIMESTAMP',
                'ALTER TABLE proyecto_oc ADD COLUMN IF NOT EXISTS aviso_expiracion_enviado BOOLEAN NOT NULL DEFAULT FALSE',
                'CREATE INDEX IF NOT EXISTS ix_proyecto_oc_semana_inicio ON proyecto_oc(semana_inicio)',
                'CREATE UNIQUE INDEX IF NOT EXISTS uq_proyecto_oc_hoja_semana ON proyecto_oc(organizacion_id, proveedor_clave, semana_inicio)',
                'ALTER TABLE proyecto_oc_detalle ADD COLUMN IF NOT EXISTS solicitante_id INTEGER REFERENCES "user"(id) ON DELETE SET NULL',
                'ALTER TABLE proyecto_oc_detalle ADD COLUMN IF NOT EXISTS rechazado_por_id INTEGER REFERENCES "user"(id) ON DELETE SET NULL',
                'ALTER TABLE proyecto_oc_detalle ADD COLUMN IF NOT EXISTS sku_proveedor VARCHAR(60)',
                'ALTER TABLE proyecto_oc_detalle ADD COLUMN IF NOT EXISTS proyecto_descripcion VARCHAR(200)',
                'ALTER TABLE proyecto_oc_detalle ADD COLUMN IF NOT EXISTS rechazado BOOLEAN NOT NULL DEFAULT FALSE',
                'ALTER TABLE proyecto_oc_detalle ADD COLUMN IF NOT EXISTS motivo_rechazo VARCHAR(300)',
                'ALTER TABLE producto ADD COLUMN IF NOT EXISTS sku_proveedor VARCHAR(60)',
                'ALTER TABLE "user" ADD COLUMN IF NOT EXISTS perm_ver_hojas_compra BOOLEAN NOT NULL DEFAULT FALSE',
                'ALTER TABLE "user" ADD COLUMN IF NOT EXISTS perm_gestionar_hojas_compra BOOLEAN NOT NULL DEFAULT FALSE',
            ]
            with db.engine.connect() as conn:
                for stmt in stmts:
                    conn.execute(text(stmt)); conn.commit(); print(f'OK: {stmt[:70]}')
        else:
            print(f'DDL de columnas omitido ({db.engine.dialect.name}): create_all ya las creó.')
        print('fix-hojas-compra-semanales completado.')

    @app.cli.command('limpiar-hojas-compra')
    @click.option('--dry-run', is_flag=True, help='Solo muestra qué se completaría, avisaría y borraría.')
    @with_appcontext
    def limpiar_hojas_compra(dry_run):
        """Retención de hojas de compra semanales: aviso a 5 días y borrado a 30 (cron diario). Idempotente."""
        from app.services.hojas_compra_retencion import ejecutar_retencion_hojas
        r = ejecutar_retencion_hojas(dry_run=dry_run)
        prefijo = 'limpiar-hojas-compra (dry-run)' if dry_run else 'limpiar-hojas-compra'
        print(f"{prefijo}: completadas={r['completadas']} por_avisar={r['por_avisar']} avisadas={r['avisadas']} "
              f"por_eliminar={r['por_eliminar']} eliminadas={r['eliminadas']} errores={r['errores']}")
