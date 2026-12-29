import unittest

from churros_servicios.catalogo import CATALOGO, GRUPOS
from churros_servicios.explicar import explicar
from churros_servicios.nucleo import Servicio, nombre_de_ruta, protegido

FALLO = {'ActiveState': 'failed', 'SubState': 'failed', 'Result': 'exit-code',
         'ExecMainCode': 1, 'ExecMainStatus': 1}


class Explicar(unittest.TestCase):
    def test_sano_no_se_explica(self):
        self.assertIsNone(explicar('a', {'ActiveState': 'active', 'SubState': 'running'}, ['Permission denied']))

    def test_bucle_de_reinicios_se_explica(self):
        e = explicar('a', {**FALLO, 'ActiveState': 'activating', 'SubState': 'auto-restart'}, ['No space left on device'])
        self.assertIn('lleno', e.causa)

    def test_permiso_en_espanol(self):
        e = explicar('ejemplo', {**FALLO, 'ExecMainStatus': 126},
                     ['Started ejemplo.service - Ejemplo.', '/opt/x: línea 2: python3: Permiso denegado',
                      "ejemplo.service: Failed with result 'exit-code'."])
        self.assertIn('permiso', e.causa)
        self.assertIn('/opt/x', e.evidencia)

    def test_programa_que_no_existe(self):
        e = explicar('a', {**FALLO, 'ExecMainStatus': 203},
                     ['a.service: Unable to locate executable \'/no/hay\': No such file or directory'])
        self.assertIn('no está instalado', e.causa)
        self.assertIn('/no/hay', e.evidencia)

    def test_codigo_203_de_una_senal_no_cuenta(self):
        e = explicar('a', {**FALLO, 'Result': 'signal', 'ExecMainCode': 2, 'ExecMainStatus': 9}, [])
        self.assertIn('a la fuerza', e.causa)

    def test_desconocido_no_inventa(self):
        e = explicar('a', FALLO, ['algo rarísimo pasó'])
        self.assertFalse(e.conocida)
        self.assertEqual(e.evidencia, 'algo rarísimo pasó')

    def test_sin_diario(self):
        self.assertFalse(explicar('a', FALLO, []).conocida)

    def test_memoria_gana_al_texto(self):
        self.assertIn('memoria', explicar('a', {**FALLO, 'Result': 'oom-kill'}, ['Permission denied']).causa)


class Nucleo(unittest.TestCase):
    def test_ruta(self):
        self.assertEqual(nombre_de_ruta('/x/unit/cups_2eservice'), 'cups.service')
        self.assertEqual(nombre_de_ruta('/x/unit/user_401000_2eservice'), 'user@1000.service')
        self.assertEqual(nombre_de_ruta('/x/unit/a_5fb_c3_b1_2eservice'), 'a_bñ.service')

    def test_protegidos(self):
        for n in ('gdm.service', 'dbus.service', 'systemd-logind.service', 'user@1000.service', 'graphical.target'):
            self.assertTrue(protegido(n), n)
        self.assertFalse(protegido('bluetooth.service'))

    def test_estados(self):
        s = Servicio('a')
        s.poner('activating', 'auto-restart')
        self.assertTrue(s.fallo)
        s.poner('active', 'running')    # lo levantó, pero se va a volver a caer
        self.assertTrue(s.fallo)
        s.poner('inactive', 'dead')
        self.assertFalse(s.fallo)
        self.assertFalse(Servicio('a', arranque='static').arranque_editable)


class Catalogo(unittest.TestCase):
    def test_fichas(self):
        self.assertTrue(CATALOGO)
        for n, f in CATALOGO.items():
            self.assertTrue(n.endswith('.service'), n)
            self.assertIn(f['grupo'], GRUPOS, n)
            self.assertTrue(f['nombre'] and f['que'], n)
            self.assertFalse(protegido(n), f'{n} está en el catálogo pero protegido')
