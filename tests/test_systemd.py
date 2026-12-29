"""Prueba el gestor contra un systemd de verdad, pero el de la sesión y con servicios de mentira.

Nunca toca los servicios del sistema ni pide contraseña.
"""
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from churros_servicios import terminal
from churros_servicios.nucleo import Error, Systemd
from churros_servicios.explicar import explicar

from gi.repository import GLib

P = f'prueba-gestor-{os.getpid()}-'     # así se pueden correr varias a la vez
DIR = Path(os.environ.get('XDG_RUNTIME_DIR', '/nada')) / 'systemd/user'
UNIDADES = {
    'base': '[Unit]\nDescription=Base\n[Service]\nExecStart=sleep 1000\n[Install]\nWantedBy=default.target\n',
    'hija': f'[Unit]\nRequires={P}base.service\nAfter={P}base.service\n[Service]\nExecStart=sleep 1000\n',
    'vital': '[Service]\nExecStart=sleep 1000\n',
    'rota': '[Service]\nExecStart=/no/existe/programa\n',
    'bucle': '[Unit]\nStartLimitIntervalSec=0\n[Service]\nExecStart=sh -c "sleep 0.1; exit 1"\nRestart=always\nRestartSec=0.2\n',
    'tropieza': f'[Service]\nExecStart=sh -c "test -e %t/systemd/user/{P}marca && exec sleep 1000; '
                f'touch %t/systemd/user/{P}marca; exit 1"\nRestart=on-failure\nRestartSec=0.2\n',
    'permiso': '[Service]\nExecStart=sh -c "cat /etc/shadow"\n',
}


def ctl(*a):
    return subprocess.run(['systemctl', '--user', *a], capture_output=True, text=True).stdout.strip()


def activo(corto):
    return ctl('is-active', f'{P}{corto}.service')


def girar(ms):
    bucle = GLib.MainLoop()
    GLib.timeout_add(ms, bucle.quit)
    bucle.run()


def hasta(condicion, segundos=8):
    for _ in range(segundos * 20):
        if condicion():
            return True
        girar(50)
    return False


@unittest.skipUnless(ctl('is-system-running') in ('running', 'degraded'), 'no hay systemd de usuario')
class ConSystemd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        DIR.mkdir(parents=True, exist_ok=True)
        for n, texto in UNIDADES.items():
            (DIR / f'{P}{n}.service').write_text(texto)
        ctl('daemon-reload')

    @classmethod
    def tearDownClass(cls):
        nombres = [f'{P}{n}.service' for n in UNIDADES]
        ctl('disable', *nombres)
        ctl('stop', *nombres)
        ctl('reset-failed', *nombres)
        for n in nombres:
            (DIR / n).unlink(missing_ok=True)
        ctl('daemon-reload')

    def setUp(self):
        self.sd = Systemd(usuario=True)
        ctl('stop', *[f'{P}{n}.service' for n in UNIDADES])

    def pide(self, f, *a):
        return terminal.esperar(f, *a)

    def test_encender_apagar(self):
        self.pide(self.sd.encender, P + 'base.service')
        self.assertEqual(activo('base'), 'active')
        self.pide(self.sd.apagar, P + 'base.service')
        self.assertEqual(activo('base'), 'inactive')

    def test_deshacer_levanta_tambien_lo_arrastrado(self):
        self.pide(self.sd.encender, P + 'hija.service')
        self.assertEqual(self.pide(self.sd.arrastrados, P + 'base.service'), [P + 'hija.service'])
        apagado = self.pide(self.sd.apagar, P + 'base.service')
        self.assertEqual((activo('base'), activo('hija')), ('inactive', 'inactive'))
        self.pide(self.sd.restaurar, apagado)
        self.assertEqual((activo('base'), activo('hija')), ('active', 'active'))

    def test_no_apaga_si_arrastra_algo_vital(self):
        self.pide(self.sd.encender, P + 'hija.service')
        with mock.patch('churros_servicios.nucleo.PROTEGIDOS', {P + 'hija.service'}):
            for orden in (self.sd.apagar, self.sd.reiniciar):
                with self.assertRaises(Error):
                    self.pide(orden, P + 'base.service')
        self.assertEqual(activo('base'), 'active')

    def test_protegido_no_se_toca(self):
        self.pide(self.sd.encender, P + 'vital.service')
        with mock.patch('churros_servicios.nucleo.PROTEGIDOS', {P + 'vital.service'}):
            with self.assertRaises(Error):
                self.pide(self.sd.apagar, P + 'vital.service')
            with self.assertRaises(Error):
                self.pide(self.sd.arranque, P + 'vital.service', False)
        self.assertEqual(activo('vital'), 'active')

    def test_arranque(self):
        n = P + 'base.service'
        self.pide(self.sd.arranque, n, True)
        self.assertEqual(ctl('is-enabled', n), 'enabled')
        self.assertEqual(activo('base'), 'inactive')
        self.pide(self.sd.arranque, n, False)
        self.assertNotEqual(ctl('is-enabled', n), 'enabled')

    def test_arranque_sin_instalacion_avisa(self):
        with self.assertRaises(Error):
            self.pide(self.sd.arranque, P + 'vital.service', True)

    def test_avisa_de_cambios_ajenos(self):
        vistos = []
        self.pide(self.sd.cargar)
        self.sd.al_cambiar = lambda n: vistos.append((n, self.sd.servicios[n].activo))
        self.sd.vigilar()
        girar(200)
        ctl('start', P + 'base.service')
        self.assertTrue(hasta(lambda: (P + 'base.service', 'active') in vistos))

    def test_explica_fallos_reales(self):
        for corto, palabra in (('rota', 'no está instalado'), ('permiso', 'permiso')):
            n = f'{P}{corto}.service'
            subprocess.run(['systemctl', '--user', 'start', n], capture_output=True)
            girar(500)
            e = explicar(n, self.pide(self.sd.detalles, n), self.pide(self.sd.registro, n))
            self.assertIn(palabra, e.causa)
            self.assertTrue(e.evidencia)

    def test_bucle_de_reinicios_no_parpadea(self):
        n = P + 'bucle.service'
        self.pide(self.sd.cargar)
        self.sd.vigilar()
        girar(100)
        ctl('start', n)
        girar(700)
        vistos = set()
        self.sd.al_cambiar = lambda x: x == n and vistos.add((self.sd.servicios[n].activo, self.sd.servicios[n].fallo))
        girar(1500)
        self.assertGreater(len(vistos), 1)      # sí cambió de estado…
        self.assertEqual({f for _a, f in vistos}, {True})   # …y siempre contó como fallo

    def test_se_recupera_si_aguanta(self):
        n = P + 'tropieza.service'
        (DIR / f'{P}marca').unlink(missing_ok=True)
        self.addCleanup((DIR / f'{P}marca').unlink, missing_ok=True)
        self.pide(self.sd.cargar)
        self.sd.vigilar()
        girar(100)
        with mock.patch('churros_servicios.nucleo.ESTABLE', 1):
            ctl('start', n)
            # Se cayó una vez y systemd ya lo levantó: todavía cuenta como fallo.
            self.assertTrue(hasta(lambda: self.sd.servicios[n].cayendo and self.sd.servicios[n].activo == 'active'))
            self.assertTrue(hasta(lambda: not self.sd.servicios[n].fallo))
        self.assertEqual(self.sd.servicios[n].activo, 'active')

    def test_releer_no_pisa_un_cambio_reciente(self):
        """Instalar un paquete hace releer la lista; un servicio puede cambiar en ese rato."""
        n = P + 'base.service'
        self.pide(self.sd.cargar)
        self.sd.vigilar()
        girar(100)
        original = self.sd._llamar

        def lento(metodo, *a, **k):
            if metodo == 'ListUnitFilesByPatterns':
                ctl('start', n)
                girar(300)
                self.assertEqual(self.sd.servicios[n].activo, 'active')
            original(metodo, *a, **k)
        with mock.patch.object(self.sd, '_llamar', lento):
            self.pide(self.sd.cargar)
        self.assertEqual(self.sd.servicios[n].activo, 'active')

    def test_servicio_desinstalado_desaparece(self):
        n = P + 'efimera.service'
        (DIR / n).write_text('[Service]\nExecStart=sleep 1000\n')
        self.addCleanup((DIR / n).unlink, missing_ok=True)
        ctl('daemon-reload')
        self.pide(self.sd.cargar)
        self.assertIn(n, self.sd.servicios)
        (DIR / n).unlink()
        ctl('daemon-reload')
        self.pide(self.sd.cargar)
        self.assertNotIn(n, self.sd.servicios)

    def test_primero_llega_antes_que_el_final(self):
        orden = []
        self.pide(lambda cb: self.sd.cargar(lambda v, e: (orden.append('fin'), cb(v, e)),
                                            lambda: orden.append('primero')))
        self.assertEqual(orden, ['primero', 'fin'])

    def test_servicio_inexistente(self):
        n = 'esto-no-existe-xyz.service'
        with mock.patch.object(self.sd, '_llamar', wraps=self.sd._llamar) as llamar:
            for orden, *a in ((self.sd.encender, n), (self.sd.apagar, n), (self.sd.reiniciar, n),
                              (self.sd.arranque, n, True), (self.sd.arranque, n, False)):
                with self.assertRaisesRegex(Error, 'no existe'):
                    self.pide(orden, *a)
            # Nunca llegó a pedir la contraseña.
            self.assertFalse([c for c in llamar.call_args_list if c.kwargs.get('permiso')])

    def _apagar_por_terminal(self, escrito):
        lee, escribe = os.pipe()
        os.write(escribe, escrito)
        with open(lee) as entrada, mock.patch('sys.stdin', entrada), mock.patch.object(terminal, 'ESPERA', 1), \
                mock.patch('builtins.print'):
            codigo = terminal.principal(['apagar', P + 'base'], usuario=True)
        os.close(escribe)
        self.assertEqual(codigo, 0)

    def test_terminal_deshace_si_nadie_confirma(self):
        self.pide(self.sd.encender, P + 'base.service')
        self._apagar_por_terminal(b'')
        self.assertEqual(activo('base'), 'active')

    def test_terminal_respeta_la_confirmacion(self):
        self.pide(self.sd.encender, P + 'base.service')
        self._apagar_por_terminal(b's\n')
        self.assertEqual(activo('base'), 'inactive')


if __name__ == '__main__':
    unittest.main()
