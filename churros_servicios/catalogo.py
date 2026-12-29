"""Nombres y descripciones para personas. Los textos viven en catalogo.json."""
import json
from pathlib import Path

GRUPOS = ('Conexiones', 'Aparatos', 'Protección', 'Mantenimiento', 'Programas')
OTROS = 'Otros servicios'


def _leer():
    crudo = json.loads(Path(__file__).with_name('catalogo.json').read_text(encoding='utf-8'))
    return {nombre: ficha for clave, ficha in crudo.items() for nombre in clave.split()}


CATALOGO = _leer()


def titulo(nombre):
    ficha = CATALOGO.get(nombre)
    return ficha['nombre'] if ficha else nombre.removesuffix('.service')


def que_hace(servicio):
    ficha = CATALOGO.get(servicio.nombre)
    return ficha['que'] if ficha else servicio.descripcion


def aviso(nombre):
    return CATALOGO.get(nombre, {}).get('avisar', '')


def grupo(nombre):
    return CATALOGO.get(nombre, {}).get('grupo', OTROS)
