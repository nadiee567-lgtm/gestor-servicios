"""Habla con systemd por D-Bus. No importa GTK: lo comparten la ventana y la terminal.

Todo es asíncrono. Cada operación recibe `cb(valor, error)`; uno de los dos es None.
"""
from dataclasses import dataclass, field

from gi.repository import Gio, GLib

BUS = 'org.freedesktop.systemd1'
RUTA = '/org/freedesktop/systemd1'
MANAGER = BUS + '.Manager'
UNIDAD = BUS + '.Unit'
SERVICIO = BUS + '.Service'
PROPIEDADES = 'org.freedesktop.DBus.Properties'
ESTABLE = 20             # segundos encendido sin caerse para darlo por sano
SIN_LIMITE = 2**31 - 1  # escribir la contraseña puede tardar más que los 25 s de D-Bus

# Apagarlos cierra la sesión o deja al gestor sin forma de volver a encenderlos.
PROTEGIDOS = {
    'dbus.service', 'dbus-broker.service', 'polkit.service',
    'gdm.service', 'gdm3.service', 'sddm.service', 'lightdm.service', 'greetd.service',
    'lxdm.service', 'plasmalogin.service', 'display-manager.service',
    'basic.target', 'sysinit.target', 'multi-user.target', 'graphical.target',
}
PREFIJOS_PROTEGIDOS = ('systemd-', 'user@', 'user-runtime-dir@')

VERBOS = {'encender': 'StartUnit', 'apagar': 'StopUnit', 'reiniciar': 'RestartUnit'}
FALLOS_DE_TRABAJO = {
    'failed': 'El servicio no pudo arrancar.',
    'timeout': 'El servicio tardó demasiado en responder.',
    'dependency': 'Falló otro servicio que este necesita.',
    'canceled': 'Otra orden canceló esta.',
    'skipped': 'No hacía falta: el servicio no aplica en su estado actual.',
}


NO_EXISTE = 'Ese servicio no existe en esta PC.'


class Error(Exception):
    """Un fallo que se le puede enseñar a la persona tal cual."""


@dataclass(slots=True)
class Servicio:
    nombre: str
    descripcion: str = ''
    activo: str = 'inactive'
    sub: str = 'dead'
    arranque: str = ''
    cayendo: bool = False   # systemd lo levanta y se vuelve a caer

    @property
    def encendido(self):
        return self.activo in ('active', 'activating', 'reloading')

    @property
    def fallo(self):
        return self.activo == 'failed' or self.cayendo

    @property
    def arranca_solo(self):
        return self.arranque in ('enabled', 'enabled-runtime')

    @property
    def arranque_editable(self):
        return self.arranque in ('enabled', 'disabled')


    def poner(self, activo, sub):
        self.activo, self.sub = activo, sub
        if sub == 'auto-restart':
            self.cayendo = True
        elif activo in ('inactive', 'failed'):
            self.cayendo = False


@dataclass(slots=True)
class Apagado:
    """Lo que se apagó, para poder dejarlo como estaba."""
    nombre: str
    arrastrados: list = field(default_factory=list)


def protegido(nombre):
    return nombre in PROTEGIDOS or nombre.startswith(PREFIJOS_PROTEGIDOS)


def nombre_de_ruta(ruta):
    """'/org/…/unit/cups_2eservice' -> 'cups.service'"""
    cola = ruta.rsplit('/', 1)[-1]
    trozos = cola.split('_')
    crudo = trozos[0].encode() + b''.join(
        bytes([int(t[:2], 16)]) + t[2:].encode() for t in trozos[1:])
    return crudo.decode('utf-8', 'replace')


def props_hora(props):
    return props.get('ActiveEnterTimestampMonotonic', 0)


def normalizar(nombre):
    return nombre if nombre.endswith('.service') else nombre + '.service'


def _traducir(e, permiso):
    remoto = Gio.DBusError.get_remote_error(e) or ''
    if remoto.endswith(('InteractiveAuthorizationRequired', 'AccessDenied', 'AuthFailed')):
        return Error('No se dio permiso: hace falta la contraseña de administrador.')
    if remoto.endswith(('NoReply', 'TimedOut')):
        return Error('Se acabó el tiempo para dar permiso. Inténtalo otra vez.' if permiso
                     else 'systemd tardó demasiado en contestar.')
    if remoto.endswith(('NoSuchUnit', 'NoSuchUnitFile')):
        return Error(NO_EXISTE)
    if remoto.endswith('UnitMasked'):
        return Error('El servicio está bloqueado (masked) y no se puede encender.')
    Gio.DBusError.strip_remote_error(e)
    return Error(e.message)


class Systemd:
    def __init__(self, usuario=False):
        self.usuario = usuario
        tipo = Gio.BusType.SESSION if usuario else Gio.BusType.SYSTEM
        try:
            self.bus = Gio.bus_get_sync(tipo)
        except GLib.Error as e:
            raise Error(f'No se pudo hablar con systemd: {e.message}') from e
        self.servicios = {}
        self.al_cambiar = None      # f(nombre): cambió un servicio; f(None): se instaló o quitó alguno
        self._esperando = {}        # ruta del trabajo -> cb
        self._terminados = {}       # trabajos que acabaron antes de llegar la respuesta
        self._en_vuelo = 0
        self._relectura = 0
        self._oir(MANAGER, 'JobRemoved', self._trabajo_terminado)

    # ── D-Bus ────────────────────────────────────────────────────────────
    def _oir(self, interfaz, senal, f, arg0=None):
        self.bus.signal_subscribe(BUS, interfaz, senal, None, arg0, Gio.DBusSignalFlags.NONE,
                                  lambda _c, _e, ruta, _i, _s, datos: f(ruta, datos))

    def _llamar(self, metodo, args, cb, ruta=RUTA, interfaz=MANAGER, permiso=False):
        def fin(bus, res):
            try:
                valor = bus.call_finish(res)
            except GLib.Error as e:
                cb(None, _traducir(e, permiso))
                return
            cb(valor.unpack(), None)
        self.bus.call(
            BUS, ruta, interfaz, metodo, args, None,
            Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION if permiso else Gio.DBusCallFlags.NONE,
            SIN_LIMITE if permiso else -1, None, fin)

    # ── Leer ─────────────────────────────────────────────────────────────
    def cargar(self, cb, primero=None):
        """Pide la lista una vez. Después, `vigilar` la mantiene al día.

        `primero()` avisa cuando ya están los servicios cargados (milisegundos). Leer del disco
        cuáles arrancan con la PC puede pasar de un segundo; `cb` llega al final, con todo.
        """
        patron = GLib.Variant('(asas)', ([], ['*.service']))

        existen = set()

        # Se actualiza siempre la lista viva: guardar una copia para el final pisaría los avisos
        # que lleguen mientras systemd lee el disco.
        def cargadas(valor, error):
            if error:
                cb(None, error)
                return
            for nombre, descripcion, carga, activo, sub, *_ in valor[0]:
                if carga != 'not-found':
                    existen.add(nombre)
                    s = self.servicios.setdefault(nombre, Servicio(nombre))
                    s.descripcion = descripcion
                    s.poner(activo, sub)
            for nombre, s in self.servicios.items():
                if nombre not in existen:
                    s.poner('inactive', 'dead')
            if primero:
                primero()
            self._llamar('ListUnitFilesByPatterns', patron, archivos)

        def archivos(valor, error):
            if error:
                cb(None, error)
                return
            for ruta, estado in valor[0]:
                nombre = ruta.rsplit('/', 1)[-1]
                if nombre.endswith('@.service') or estado == 'alias':
                    continue
                existen.add(nombre)
                self.servicios.setdefault(nombre, Servicio(nombre)).arranque = estado
            for nombre in [n for n, s in self.servicios.items() if n not in existen and not s.encendido]:
                del self.servicios[nombre]
            cb(self.servicios, None)

        self._llamar('ListUnitsByPatterns', patron, cargadas)

    def vigilar(self):
        """systemd avisa de cada cambio: no hay que preguntar cada segundo."""
        self._llamar('Subscribe', None, lambda _v, _e: None)
        self._oir(PROPIEDADES, 'PropertiesChanged', self._cambio, UNIDAD)
        self._oir(MANAGER, 'UnitFilesChanged', self._cambiaron_archivos)

    def _cambio(self, ruta, datos):
        nombre = nombre_de_ruta(ruta)
        cambios = datos.unpack()[1]
        if not nombre.endswith('.service') or 'ActiveState' not in cambios:
            return
        s = self.servicios.setdefault(nombre, Servicio(nombre))
        antes = (s.activo, s.sub, s.cayendo)
        s.poner(cambios['ActiveState'], cambios.get('SubState', s.sub))
        if s.cayendo and s.activo == 'active':
            GLib.timeout_add_seconds(ESTABLE, self._ya_aguanto, nombre, props_hora(cambios))
        if antes != (s.activo, s.sub, s.cayendo) and self.al_cambiar:
            self.al_cambiar(nombre)

    def _ya_aguanto(self, nombre, desde):
        """Se da por sano si sigue encendido desde la misma hora, sin caerse en medio."""
        def leido(props, error):
            s = self.servicios.get(nombre)
            if s and not error and s.activo == 'active' and props_hora(props) == desde:
                s.cayendo = False
                if self.al_cambiar:
                    self.al_cambiar(nombre)
        self.detalles(nombre, leido, solo_unidad=True)
        return GLib.SOURCE_REMOVE

    def _cambiaron_archivos(self, _ruta, _datos):
        # Instalar un paquete manda muchos avisos seguidos: se juntan en una lectura.
        if self._relectura:
            GLib.source_remove(self._relectura)
        self._relectura = GLib.timeout_add(300, self._releer)

    def _releer(self):
        self._relectura = 0
        antes = {n: (s.activo, s.arranque) for n, s in self.servicios.items()}

        def fin(nuevos, error):
            if error or not self.al_cambiar:
                return
            if antes.keys() != nuevos.keys():
                self.al_cambiar(None)
                return
            for nombre, s in list(nuevos.items()):
                if antes[nombre] != (s.activo, s.arranque):
                    self.al_cambiar(nombre)
        self.cargar(fin)
        return GLib.SOURCE_REMOVE

    def detalles(self, nombre, cb, solo_unidad=False):
        """cb(dict con las propiedades de systemd, error)"""
        def cargada(valor, error):
            if error:
                cb(None, error)
                return
            ruta = valor[0]
            self._llamar('GetAll', GLib.Variant('(s)', (UNIDAD,)),
                         lambda v, e: unidad(ruta, v, e), ruta, PROPIEDADES)

        def unidad(ruta, valor, error):
            if error or solo_unidad:
                cb(valor and valor[0], error)
                return
            self._llamar('GetAll', GLib.Variant('(s)', (SERVICIO,)),
                         lambda v, e: cb(None if e else {**valor[0], **v[0]}, e), ruta, PROPIEDADES)

        self._llamar('LoadUnit', GLib.Variant('(s)', (nombre,)), cargada)

    def arrastrados(self, nombre, cb):
        """cb(unidades encendidas que se apagarían junto con `nombre`, error)"""
        vistos, encendidas, cola = {nombre}, [], [nombre]

        def siguiente():
            if not cola:
                cb(encendidas, None)
                return
            actual = cola.pop(0)
            self.detalles(actual, lambda p, e: leido(actual, p, e), solo_unidad=True)

        def leido(actual, props, error):
            if error:
                cb(None, error)
                return
            if actual != nombre:
                if props['ActiveState'] not in ('active', 'activating', 'reloading'):
                    siguiente()
                    return
                encendidas.append(actual)
            for clave in ('RequiredBy', 'BoundBy', 'ConsistsOf'):
                for otro in props.get(clave, []):
                    if otro not in vistos:
                        vistos.add(otro)
                        cola.append(otro)
            siguiente()

        siguiente()

    def registro(self, nombre, cb, lineas=40):
        """cb(últimas líneas del diario, error)"""
        lanzador = Gio.SubprocessLauncher.new(
            Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE)
        lanzador.setenv('LC_ALL', 'C.UTF-8', True)
        try:
            proceso = lanzador.spawnv([
                'journalctl', '--user-unit' if self.usuario else '--unit', nombre,
                '--boot', '--lines', str(lineas), '--output', 'cat', '--no-pager'])
        except GLib.Error as e:
            cb(None, Error(f'No se pudo leer el diario: {e.message}'))
            return

        def fin(p, res):
            try:
                _ok, salida, errores = p.communicate_utf8_finish(res)
            except GLib.Error as e:
                cb(None, Error(f'No se pudo leer el diario: {e.message}'))
                return
            texto = [x for x in (salida or '').splitlines() if x.strip() and not x.startswith('-- ')]
            if not texto and 'not seeing messages' in (errores or ''):
                cb(None, Error('Tu usuario no tiene permiso para leer el diario del sistema.'))
                return
            cb(texto, None)
        proceso.communicate_utf8_async(None, None, fin)

    # ── Actuar ───────────────────────────────────────────────────────────
    def encender(self, nombre, cb):
        self._si_existe(nombre, cb, lambda: self._trabajo('encender', nombre, cb))

    def reiniciar(self, nombre, cb):
        self._sin_protegidos(nombre, cb, lambda _otros: self._trabajo('reiniciar', nombre, cb))

    def apagar(self, nombre, cb):
        """cb(Apagado, error). El Apagado sirve para `restaurar`."""
        self._sin_protegidos(nombre, cb, lambda otros: self._trabajo(
            'apagar', nombre, lambda _v, e: cb(None if e else Apagado(nombre, otros), e)))

    def restaurar(self, apagado, cb):
        """Vuelve a encender el servicio y todo lo que cayó con él."""
        cola = [apagado.nombre, *apagado.arrastrados]
        errores = []

        def siguiente(_v=None, error=None):
            if error:
                errores.append(error)
            if cola:
                self._trabajo('encender', cola.pop(0), siguiente)
            else:
                cb(not errores or None, errores[0] if errores else None)
        siguiente()

    def arranque(self, nombre, activar, cb):
        """Decide si el servicio arranca solo con la PC. No lo enciende ni lo apaga ahora."""
        if not activar and protegido(nombre):
            cb(None, self._error_protegido(nombre))
            return
        if activar:
            metodo, args = 'EnableUnitFiles', GLib.Variant('(asbb)', ([nombre], False, False))
        else:
            metodo, args = 'DisableUnitFiles', GLib.Variant('(asb)', ([nombre], False))

        def fin(_valor, error):
            if error:
                cb(None, error)
                return
            self._llamar('GetUnitFileState', GLib.Variant('(s)', (nombre,)), estado)

        def estado(valor, error):
            if error:
                cb(None, error)
                return
            self.servicios.setdefault(nombre, Servicio(nombre)).arranque = valor[0]
            if (valor[0] == 'enabled') != activar:
                cb(None, Error('systemd aceptó el cambio, pero el servicio sigue '
                               f'como «{valor[0]}».'))
                return
            cb(True, None)
        self._si_existe(nombre, cb, lambda: self._llamar(metodo, args, fin, permiso=True))

    @staticmethod
    def _error_protegido(nombre, causa=None):
        if causa:
            return Error(f'No se puede: también se apagaría {causa}, y tu PC lo necesita.')
        return Error(f'{nombre} está protegido: tu PC lo necesita para funcionar.')

    def _sin_protegidos(self, nombre, cb, seguir):
        if protegido(nombre):
            cb(None, self._error_protegido(nombre))
            return

        def fin(otros, error):
            if error:
                cb(None, error)
                return
            vital = next((o for o in otros if protegido(o)), None)
            if vital:
                cb(None, self._error_protegido(nombre, vital))
                return
            seguir(otros)
        self._si_existe(nombre, cb, lambda: self.arrastrados(nombre, fin))

    def _si_existe(self, nombre, cb, seguir):
        """systemd pide la contraseña antes de mirar si el servicio existe; aquí es al revés."""
        def leido(props, error):
            if error or props['LoadState'] == 'not-found':
                cb(None, error or Error(NO_EXISTE))
            else:
                seguir()
        self.detalles(nombre, leido, solo_unidad=True)

    def _trabajo(self, verbo, nombre, cb):
        self._en_vuelo += 1

        def aceptado(valor, error):
            self._en_vuelo -= 1
            if error:
                cb(None, error)
                return
            trabajo = valor[0]
            if trabajo in self._terminados:
                self._avisar(cb, self._terminados.pop(trabajo))
            else:
                self._esperando[trabajo] = cb
            if not self._en_vuelo:
                self._terminados.clear()
        self._llamar(VERBOS[verbo], GLib.Variant('(ss)', (nombre, 'replace')), aceptado, permiso=True)

    def _trabajo_terminado(self, _ruta, datos):
        _id, trabajo, _unidad, resultado = datos.unpack()
        cb = self._esperando.pop(trabajo, None)
        if cb:
            self._avisar(cb, resultado)
        elif self._en_vuelo:
            self._terminados[trabajo] = resultado

    @staticmethod
    def _avisar(cb, resultado):
        if resultado == 'done':
            cb(True, None)
        else:
            cb(None, Error(FALLOS_DE_TRABAJO.get(resultado, f'systemd respondió «{resultado}».')))
