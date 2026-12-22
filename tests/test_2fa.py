import pytest
from cryptography.fernet import Fernet

from app.extensions import db
from app.models import User
from app.services import totp

SECRETO = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'  # "12345678901234567890", vector de RFC 6238


@pytest.fixture(autouse=True)
def fernet(monkeypatch):
    monkeypatch.setenv('FERNET_KEY', Fernet.generate_key().decode())


def do_login(client, username, password='Pass1234!'):
    return client.post('/login', data={'username': username, 'password': password})  # sin seguir la redirección


def _codigo_ahora(secreto):
    import time
    return totp._codigo(secreto, int(time.time() // 30))


def _con_2fa(user):
    codigos = totp.activar(user, SECRETO)
    db.session.commit()
    return codigos


def test_vector_rfc6238_y_ventana():
    assert totp.verificar(SECRETO, '287082', ahora=59)
    assert totp.verificar(SECRETO, '287 082', ahora=59 + 30)   # ventana siguiente
    assert not totp.verificar(SECRETO, '287082', ahora=59 + 90)
    assert not totp.verificar(SECRETO, '12345', ahora=59)


def test_secreto_cifrado_y_codigo_de_recuperacion_de_un_solo_uso(app, admin_user):
    codigos = _con_2fa(admin_user)
    assert admin_user.totp_secret != SECRETO and totp.descifrar(admin_user.totp_secret) == SECRETO
    assert totp.usar_recuperacion(admin_user, codigos[0].upper())
    assert not totp.usar_recuperacion(admin_user, codigos[0])
    assert totp.usar_recuperacion(admin_user, codigos[1])


def test_login_con_2fa_pide_segundo_paso(client, regular_user):
    _con_2fa(regular_user)
    r = do_login(client, regular_user.username)
    assert r.status_code == 302 and '/login/2fa' in r.headers['Location']
    assert client.get('/account').status_code == 302            # aún sin sesión
    client.post('/login/2fa', data={'codigo': '000000'})
    assert client.get('/account').status_code == 302            # código malo
    r = client.post('/login/2fa', data={'codigo': _codigo_ahora(SECRETO)})
    assert r.status_code == 302
    assert client.get('/account').status_code == 200


def test_login_con_codigo_de_recuperacion(client, regular_user):
    codigos = _con_2fa(regular_user)
    do_login(client, regular_user.username)
    assert client.post('/login/2fa', data={'codigo': codigos[0]}).status_code == 302
    assert client.get('/account').status_code == 200
    assert len(db.session.get(User, regular_user.id).totp_recovery.split(',')) == 7


def test_cinco_intentos_fallidos_vuelven_al_login(client, regular_user):
    _con_2fa(regular_user)
    do_login(client, regular_user.username)
    for _ in range(5):
        r = client.post('/login/2fa', data={'codigo': '000000'})
    assert r.status_code == 302 and r.headers['Location'].endswith('/login')
    assert client.get('/login/2fa').status_code == 302


def test_activar_desde_la_cuenta(client, regular_user):
    do_login(client, regular_user.username)
    assert client.get('/cuenta/2fa').status_code == 200
    with client.session_transaction() as s:
        secreto = s['totp_setup']
    r = client.post('/cuenta/2fa', data={'accion': 'activar', 'codigo': '000000'})
    assert not db.session.get(User, regular_user.id).totp_activo
    r = client.post('/cuenta/2fa', data={'accion': 'activar', 'codigo': _codigo_ahora(secreto)})
    assert r.status_code == 200 and b'no se volver' in r.data
    assert db.session.get(User, regular_user.id).totp_activo


def test_usuario_puede_desactivar_pero_admin_no(client, app, regular_user, admin_user):
    _con_2fa(regular_user); _con_2fa(admin_user)
    do_login(client, regular_user.username)
    client.post('/login/2fa', data={'codigo': _codigo_ahora(SECRETO)})
    client.post('/cuenta/2fa', data={'accion': 'desactivar', 'password': 'Pass1234!', 'codigo': _codigo_ahora(SECRETO)})
    assert not db.session.get(User, regular_user.id).totp_activo
    client.post('/logout')
    do_login(client, admin_user.username)
    client.post('/login/2fa', data={'codigo': _codigo_ahora(SECRETO)})
    client.post('/cuenta/2fa', data={'accion': 'desactivar', 'password': 'Pass1234!', 'codigo': _codigo_ahora(SECRETO)})
    assert db.session.get(User, admin_user.id).totp_activo


def test_admin_sin_2fa_es_enviado_a_activarla(client, app, admin_user, regular_user):
    app.config['REQUIRE_2FA_ADMIN'] = True
    do_login(client, admin_user.username)
    r = client.get('/account')
    assert r.status_code == 302 and '/cuenta/2fa' in r.headers['Location']
    assert client.get('/cuenta/2fa').status_code == 200
    client.post('/logout')
    do_login(client, regular_user.username)
    assert client.get('/account').status_code == 200          # usuarios no obligados


def test_fix_add_totp_corre_dos_veces(app):
    cols = {c.name for c in User.__table__.columns}
    assert {'totp_secret', 'totp_activo', 'totp_recovery'} <= cols
    runner = app.test_cli_runner()
    assert runner.invoke(args=['fix-add-totp']).exit_code == 0
    assert runner.invoke(args=['fix-add-totp']).exit_code == 0


def test_reset_2fa_por_cli(app, regular_user):
    _con_2fa(regular_user)
    assert app.test_cli_runner().invoke(args=['reset-2fa', regular_user.username]).exit_code == 0
    assert not db.session.get(User, regular_user.id).totp_activo
