"""El mismo gestor sin ventana, para la edición server."""
import argparse
import os
import select
import shutil
import subprocess
import sys

from gi.repository import GLib

from .catalogo import CATALOGO, que_hace, titulo
from .errores import informe
from .explicar import explicar
from .nucleo import NO_EXISTE, Error, Servicio, Systemd, normalizar, protegido

ESPERA = 15


def esperar(f, *args):
    """Corre una operación del núcleo y devuelve su valor, o lanza su Error."""
    bucle, salida = GLib.MainLoop(), []

    def cb(valor, error):
        salida.extend((valor, error))
        bucle.quit()
    f(*args, cb)
    if not salida:
        bucle.run()
    if salida[1]:
        raise salida[1]
    return salida[0]


def agente():
    """Sin escritorio nadie pide la contraseña: pkttyagent lo hace en la terminal."""
    if os.geteuid() == 0 or not sys.stdin.isatty() or not shutil.which('pkttyagent'):
        return None
    lee, escribe = os.pipe()
    p = subprocess.Popen(['pkttyagent', '--process', str(os.getpid()), '--notify-fd', str(escribe),
                          '--fallback'], pass_fds=[escribe])
    os.close(escribe)
    os.read(lee, 1)     # se cierra cuando el agente ya está listo
    os.close(lee)
    return p


def confirma(segundos):
    """True solo si la persona escribe «s» a tiempo. Sin respuesta, se deshace."""
    print(f'¿Lo dejo apagado? Escribe s y Enter. Si no, en {segundos} s se vuelve a encender: ',
          end='', flush=True)
    listo, _, _ = select.select([sys.stdin], [], [], segundos)
    respuesta = sys.stdin.readline().strip().lower() if listo else ''
    if not respuesta:
        print()
    return respuesta in ('s', 'si', 'sí')


def estado(s):
    if s.fallo:
        return 'falló'
    return 'encendido' if s.encendido else 'apagado'


def lista(sd, args):
    servicios = esperar(sd.cargar).values()
    if args.fallos:
        servicios = [s for s in servicios if s.fallo]
    elif not args.todos:
        servicios = [s for s in servicios if s.fallo or s.nombre in CATALOGO]
    if not servicios:
        print('Ningún servicio está fallando.' if args.fallos else 'No hay servicios que mostrar.')
        return
    for s in sorted(servicios, key=lambda s: (not s.fallo, titulo(s.nombre).lower())):
        print(f'{estado(s):<10} {titulo(s.nombre)[:32]:<33} {s.nombre}')


def explica(sd, args):
    props = esperar(sd.detalles, args.servicio)
    if props['LoadState'] == 'not-found':
        raise Error(NO_EXISTE)
    lineas = esperar(sd.registro, args.servicio)
    e = explicar(args.servicio, props, lineas)
    if args.informe:
        print(informe(args.servicio, props, e, lineas))
        return
    servicio = Servicio(args.servicio, props['Description'])
    servicio.poner(props['ActiveState'], props['SubState'])
    print(f'{titulo(args.servicio)}: {que_hace(servicio)}')
    if not e:
        print(f'No está fallando. Estado: {estado(servicio)}.')
        return
    print(f'Por qué falló: {e.causa}\nQué hacer: {e.consejo}')
    if e.evidencia:
        print(f'Mensaje original: {e.evidencia}')


def encender(sd, args):
    esperar(sd.encender, args.servicio)
    print(f'{titulo(args.servicio)}: encendido.')


def reiniciar(sd, args):
    esperar(sd.reiniciar, args.servicio)
    print(f'{titulo(args.servicio)}: reiniciado.')


def apagar(sd, args):
    if not protegido(args.servicio):
        otros = esperar(sd.arrastrados, args.servicio)
        if otros:
            print('También se apaga: ' + ', '.join(titulo(o) for o in otros))
    apagado = esperar(sd.apagar, args.servicio)
    print(f'{titulo(args.servicio)}: apagado.')
    if args.si:
        return
    try:
        seguro = confirma(ESPERA)
    except KeyboardInterrupt:
        seguro = False
    if not seguro:
        esperar(sd.restaurar, apagado)
        print('Todo volvió a como estaba.')


def activar(sd, args):
    esperar(sd.arranque, args.servicio, True)
    print(f'{titulo(args.servicio)}: arrancará con la PC.')


def desactivar(sd, args):
    esperar(sd.arranque, args.servicio, False)
    print(f'{titulo(args.servicio)}: ya no arrancará con la PC.')


def principal(argv, usuario=False):
    p = argparse.ArgumentParser(prog='churros-servicios', description='Gestor de servicios de ChurrOS. '
                                'Sin argumentos abre la ventana.')
    subs = p.add_subparsers(dest='orden', required=True)
    s = subs.add_parser('lista', help='servicios conocidos y los que fallan')
    s.add_argument('--todos', action='store_true')
    s.add_argument('--fallos', action='store_true')
    s.set_defaults(f=lista)
    for f, ayuda in ((explica, 'dice por qué falló'), (encender, 'lo enciende ahora'),
                     (apagar, f'lo apaga; se deshace solo en {ESPERA} s si no confirmas'),
                     (reiniciar, 'lo apaga y lo enciende'), (activar, 'que arranque con la PC'),
                     (desactivar, 'que no arranque con la PC')):
        s = subs.add_parser(f.__name__, help=ayuda)
        s.add_argument('servicio', type=normalizar)
        s.set_defaults(f=f)
        if f is explica:
            s.add_argument('--informe', action='store_true', help='texto para pedir ayuda')
        if f is apagar:
            s.add_argument('--si', action='store_true', help='déjalo apagado sin preguntar')
    args = p.parse_args(argv)
    ayudante = None
    try:
        sd = Systemd(usuario)
        if args.f not in (lista, explica) and not usuario:
            ayudante = agente()
        args.f(sd, args)
    except Error as e:
        print(f'Error: {e}', file=sys.stderr)
        return 1
    finally:
        if ayudante:
            ayudante.terminate()
            ayudante.wait()
    return 0
