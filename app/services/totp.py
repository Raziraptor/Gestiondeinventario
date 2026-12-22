"""Verificación en dos pasos (TOTP, RFC 6238) con la biblioteca estándar.

El secreto se guarda cifrado con FERNET_KEY; los códigos de recuperación, como hashes SHA-256.
shortcut: un código TOTP vale por toda su ventana (±30 s) y no se marca como usado; el límite de
intentos de la ruta lo compensa. Si hiciera falta, guardar el último contador aceptado por usuario.
"""

import base64
import hashlib
import hmac
import os
import secrets
import struct
import time
from urllib.parse import quote

EMISOR = 'Gestion de Inventario'


def nuevo_secreto():
    return base64.b32encode(os.urandom(20)).decode()


def _codigo(secreto, contador):
    h = hmac.new(base64.b32decode(secreto), struct.pack('>Q', contador), hashlib.sha1).digest()
    o = h[-1] & 15
    return f'{(struct.unpack(">I", h[o:o + 4])[0] & 0x7fffffff) % 10**6:06d}'


def verificar(secreto, codigo, ahora=None):
    """True si `codigo` es el de la ventana actual o de la anterior o siguiente."""
    codigo = ''.join(c for c in (codigo or '') if c.isdigit())
    if len(codigo) != 6:
        return False
    contador = int((ahora if ahora is not None else time.time()) // 30)
    return any(hmac.compare_digest(_codigo(secreto, contador + d), codigo) for d in (-1, 0, 1))


def uri(secreto, usuario):
    return f'otpauth://totp/{quote(EMISOR)}:{quote(usuario)}?secret={secreto}&issuer={quote(EMISOR)}'


def _fernet():
    from cryptography.fernet import Fernet
    key = os.environ.get('FERNET_KEY', '').encode()
    if not key:
        raise ValueError('FERNET_KEY no configurada en variables de entorno')
    return Fernet(key)


def cifrar(secreto):
    return _fernet().encrypt(secreto.encode()).decode()


def descifrar(token):
    return _fernet().decrypt(token.encode()).decode()


def _hash(codigo):
    return hashlib.sha256(''.join(c for c in codigo.lower() if c.isalnum()).encode()).hexdigest()


def activar(user, secreto):
    """Guarda el secreto cifrado, activa el 2FA y devuelve los códigos de recuperación (se muestran una sola vez). No hace commit."""
    codigos = [f'{secrets.token_hex(3)}-{secrets.token_hex(3)}' for _ in range(8)]
    user.totp_secret = cifrar(secreto)
    user.totp_activo = True
    user.totp_recovery = ','.join(_hash(c) for c in codigos)
    return codigos


def desactivar(user):
    user.totp_secret = None
    user.totp_activo = False
    user.totp_recovery = None


def usar_recuperacion(user, codigo):
    """Consume un código de recuperación. True si era válido. No hace commit."""
    if len(''.join(c for c in codigo if c.isalnum())) != 12:
        return False
    hashes = (user.totp_recovery or '').split(',')
    h = _hash(codigo)
    if h not in hashes:
        return False
    hashes.remove(h)
    user.totp_recovery = ','.join(hashes)
    return True


def codigo_valido(user, codigo):
    """Código de la app o de recuperación. True si es válido (un código de recuperación se consume; no hace commit)."""
    return verificar(descifrar(user.totp_secret), codigo) or usar_recuperacion(user, codigo)
