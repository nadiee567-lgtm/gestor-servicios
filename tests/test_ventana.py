"""Usa la ventana como una persona, contra servicios de mentira de la sesión.

Con CAPTURAS=/carpeta guarda una imagen de cada pantalla.
"""
import os
import time
import unittest
from unittest import mock

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, GLib, Graphene, Gtk

from churros_servicios import VERSION
from churros_servicios import ventana as v
from churros_servicios.nucleo import Systemd
from tests import test_systemd as base

P = base.P
CAPTURAS = os.environ.get('CAPTURAS')


def hasta(condicion, segundos=5):
    fin, ctx = time.monotonic() + segundos, GLib.MainContext.default()
    while not condicion():
        if time.monotonic() > fin:
            return False
        while ctx.pending():    # una sola vuelta deja sin dibujar a la ventana en Xorg
            ctx.iteration(False)
        time.sleep(0.005)
    return True


@unittest.skipUnless(Gtk.init_check(), 'no hay pantalla')
class Ventana(base.ConSystemd):
    # Hereda la preparación; las pruebas del núcleo ya corren en su archivo.
    for _n in [n for n in dir(base.ConSystemd) if n.startswith('test_')]:
        locals()[_n] = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.app = Adw.Application(application_id=f'org.churros.servicios.p{os.getpid()}')
        cls.app.register(None)

    def setUp(self):
        super().setUp()
        self.espera, v.ESPERA = v.ESPERA, 2
        self.w = v.Ventana(self.app, Systemd(usuario=True))
        self.w.present()
        self.assertTrue(hasta(lambda: self.w.sd.servicios))
        self.w.todos.set_active(True)
        self.assertTrue(hasta(lambda: P + 'base.service' in self.w.filas))

    def tearDown(self):
        v.ESPERA = self.espera
        for p in list(self.w.pendientes):
            p.confirmar()
        self.w.sd.al_cambiar = None
        self.w.destroy()

    def foto(self, nombre):
        if not CAPTURAS:
            return
        hasta(lambda: False, 0.6)
        pintura = Gtk.WidgetPaintable(widget=self.w)
        an, al = self.w.get_width(), self.w.get_height()
        s = Gtk.Snapshot()
        pintura.snapshot(s, an, al)
        r = Graphene.Rect().init(0, 0, an, al)
        self.w.get_native().get_renderer().render_texture(s.to_node(), r).save_to_png(
            f'{CAPTURAS}/{nombre}.png')

    def fila(self, corto):
        return self.w.filas[f'{P}{corto}.service']

    def tocar(self, corto):
        self.fila(corto).interruptor.activate()

    def prender(self):
        self.tocar('base')
        self.assertTrue(hasta(lambda: base.activo('base') == 'active'))
        self.assertTrue(hasta(lambda: self.fila('base').interruptor.get_state()))

    def test_01_apagar_se_deshace_solo(self):
        self.prender()
        self.tocar('base')
        self.assertTrue(hasta(lambda: self.w.pendientes))
        self.assertEqual(base.activo('base'), 'inactive')
        self.foto('deshacer')
        self.assertTrue(hasta(lambda: base.activo('base') == 'active', 6))
        self.assertFalse(self.w.pendientes)
        self.assertTrue(hasta(lambda: self.fila('base').interruptor.get_state()))

    def test_02_dejar_apagado(self):
        self.prender()
        self.tocar('base')
        self.assertTrue(hasta(lambda: self.w.pendientes))
        self.w.pendientes[0].confirmar()
        hasta(lambda: False, 2.5)
        self.assertEqual(base.activo('base'), 'inactive')

    def test_03_cerrar_sin_confirmar_deshace(self):
        self.prender()
        self.tocar('base')
        self.assertTrue(hasta(lambda: self.w.pendientes))
        self.w.close()
        self.assertTrue(hasta(lambda: base.activo('base') == 'active'))

    def test_04_pregunta_si_arrastra_otros(self):
        self.w.sd.encender(P + 'hija.service', lambda *_: None)
        self.assertTrue(hasta(lambda: self.fila('base').interruptor.get_state()))
        self.tocar('base')
        self.assertTrue(hasta(lambda: self.w.get_visible_dialog()))
        d = self.w.get_visible_dialog()
        self.assertIn('hija', d.get_body())
        self.foto('pregunta')
        d.close()
        self.assertTrue(hasta(lambda: self.fila('base').interruptor.get_active()))
        self.assertEqual(base.activo('base'), 'active')

    def test_05_fallo_explicado(self):
        self.tocar('rota')
        self.assertTrue(hasta(lambda: P + 'rota.service' in self.w.con_fallos))
        self.foto('lista-fallo')
        self.w.abrir(P + 'rota.service')
        pagina = self.w.nav.get_visible_page()
        self.assertTrue(hasta(lambda: isinstance(pagina.hueco.get_child(), Adw.PreferencesPage)))
        self.foto('detalle-fallo')
        base.ctl('reset-failed', P + 'rota.service')

    def test_06_buscar(self):
        self.w.todos.set_active(False)
        self.assertNotIn(P + 'base.service', self.w.filas)
        self.w.buscador.set_text((P + 'base').upper())
        self.assertTrue(hasta(lambda: list(self.w.filas) == [P + 'base.service']))
        self.w.buscador.set_text('zzzz')
        self.assertTrue(hasta(lambda: isinstance(self.w.hueco.get_child(), Adw.StatusPage)))

    def test_07_dos_con_el_mismo_nombre_se_distinguen(self):
        ficha = {'nombre': 'Wi-Fi', 'que': 'x', 'grupo': 'Conexiones'}
        with mock.patch.dict(v.CATALOGO, {P + 'base.service': ficha, P + 'hija.service': ficha}):
            self.w._armar()
            self.assertEqual([self.fila(n).get_title() for n in ('base', 'hija', 'vital')],
                             [f'Wi-Fi ({P}base)', f'Wi-Fi ({P}hija)', P + 'vital'])

    def test_08_acerca_de(self):
        self.w.b_acerca.emit('clicked')
        self.assertTrue(hasta(self.w.get_visible_dialog))
        d = self.w.get_visible_dialog()
        self.assertEqual((d.get_license_type(), d.get_website(), d.get_version()),
                         (Gtk.License.GPL_3_0_ONLY, 'https://churroslinux.org', VERSION))
        self.foto('acerca')


if __name__ == '__main__':
    unittest.main()
