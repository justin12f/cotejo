import os
import time

import pytest

from cotejo.aislar import aislar


def medir(texto):
    return len(texto), os.getpid()


def fallar():
    raise ValueError("no me gusta")


class Rara(Exception):
    def __init__(self, uno, dos):
        super().__init__(f"{uno} {dos}")


def fallar_raro():
    raise Rara("muy", "raro")


def dormir():
    time.sleep(60)


def acaparar():
    return len(bytearray(400 * 1024**2))


def morir():
    os._exit(3)


def probar(funcion, *args, plazo=10, memoria=300 * 1024**2):
    return aislar(funcion, *args, plazo=plazo, memoria=memoria)


def test_devuelve_el_resultado_de_otro_proceso():
    largo, pid = probar(medir, "ñ" * 1_000_000)

    assert largo == 1_000_000
    assert pid != os.getpid()


def test_propaga_el_error():
    with pytest.raises(ValueError, match="no me gusta"):
        probar(fallar)


def test_un_error_que_no_viaja_se_cuenta_igual():
    with pytest.raises(RuntimeError, match="muy raro"):
        probar(fallar_raro)


def test_plazo():
    inicio = time.monotonic()
    with pytest.raises(TimeoutError):
        probar(dormir, plazo=0.3)
    assert time.monotonic() - inicio < 5


def test_memoria():
    with pytest.raises(MemoryError):
        probar(acaparar)


def test_si_el_proceso_muere_lanza_error():
    with pytest.raises(RuntimeError, match="murió"):
        probar(morir)
