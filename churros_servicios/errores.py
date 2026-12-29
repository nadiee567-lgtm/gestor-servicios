"""Guarda los fallos del propio gestor, con archivo y línea, y arma los informes."""
import faulthandler
import logging
import logging.handlers
import os
import platform
import sys
from pathlib import Path

from . import VERSION

log = logging.getLogger('churros-servicios')


def carpeta():
    base = os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state'
    return Path(base) / 'churros-servicios'


def preparar():
    """Si no se puede escribir el registro, la app sigue: solo avisa en la terminal."""
    try:
        carpeta().mkdir(parents=True, exist_ok=True)
        salida = logging.handlers.RotatingFileHandler(
            carpeta() / 'errores.log', maxBytes=256_000, backupCount=1, encoding='utf-8')
        # GTK está en C: si se cierra de golpe no hay excepción, solo queda esto.
        faulthandler.enable(open(carpeta() / 'cierres.log', 'a', encoding='utf-8'))
    except OSError as e:
        print(f'No se pudo abrir el registro de errores: {e}', file=sys.stderr)
        return
    salida.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    log.addHandler(salida)
    original = sys.excepthook

    def anotar(tipo, valor, rastro):
        if not issubclass(tipo, KeyboardInterrupt):
            log.error('Fallo sin atrapar', exc_info=(tipo, valor, rastro))
        original(tipo, valor, rastro)
    sys.excepthook = anotar


def _sistema():
    try:
        return platform.freedesktop_os_release().get('PRETTY_NAME', 'Linux')
    except OSError:
        return 'Linux'


def informe(nombre, props, explicacion, lineas):
    """Texto para pedir ayuda. Quita la carpeta personal; el resto conviene revisarlo."""
    partes = [
        f'Servicio: {nombre}',
        f'Sistema: {_sistema()} · escritorio {os.environ.get("XDG_CURRENT_DESKTOP", "ninguno")}'
        f' · gestor {VERSION}',
        f'Estado: {props.get("ActiveState")} ({props.get("SubState")})'
        f' · resultado {props.get("Result")} · código {props.get("ExecMainStatus")}'
        f' · reinicios {props.get("NRestarts")}',
    ]
    if explicacion:
        partes.append(f'Causa: {explicacion.causa}')
    partes += ['', 'Últimas líneas del diario:', *lineas[-20:]]
    return '\n'.join(partes).replace(str(Path.home()), '~')
