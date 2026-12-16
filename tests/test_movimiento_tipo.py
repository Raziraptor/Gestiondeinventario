import re
from pathlib import Path

from app.models import Movimiento


def test_tipos_de_movimiento_caben_en_la_columna():
    # SQLite no valida el largo de VARCHAR; PostgreSQL sí.
    raiz = Path(__file__).resolve().parents[1] / 'app'
    tipos = {
        t
        for f in raiz.rglob('*.py')
        for t in re.findall(r"'((?:transferencia|ajuste|entrada|salida)(?:-[a-z]+)?)'",
                            f.read_text(encoding='utf-8'))
    }
    assert 'transferencia-entrada' in tipos
    assert max(map(len, tipos)) <= Movimiento.tipo.type.length
