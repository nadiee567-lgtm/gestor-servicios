import os
import sys

from . import errores


def main():
    errores.preparar()
    # Pruebas: usa los servicios de tu sesión en vez de los del sistema.
    usuario = os.environ.get('CHURROS_SERVICIOS_USUARIO') == '1'
    if len(sys.argv) > 1:
        from .terminal import principal
        return principal(sys.argv[1:], usuario)
    from .ventana import principal
    return principal(usuario)


if __name__ == '__main__':
    sys.exit(main())
