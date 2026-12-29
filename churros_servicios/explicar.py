"""Convierte un fallo de systemd en una explicación que se entienda.

Regla: si no se reconoce la causa, se dice y se enseña el mensaje original. Nunca se inventa.
"""
import re
from typing import NamedTuple

from .nucleo import normalizar


class Explicacion(NamedTuple):
    causa: str
    consejo: str
    evidencia: str = ''     # línea original del diario
    conocida: bool = True


# Códigos que pone systemd cuando ni siquiera pudo lanzar el programa (systemd-analyze exit-status).
CODIGOS = {
    200: ('No existe la carpeta donde tenía que trabajar.',
          'Revisa WorkingDirectory en la configuración del servicio.'),
    203: ('El programa del servicio no está instalado o no se puede ejecutar.',
          'Reinstala el paquete de este servicio.'),
    216: ('El grupo de usuarios con el que debía correr no existe.', 'Reinstala el paquete de este servicio.'),
    217: ('El usuario con el que debía correr no existe.', 'Reinstala el paquete de este servicio.'),
    226: ('No se pudo preparar la zona aislada donde corre.',
          'Suele faltar una carpeta que el servicio espera encontrar.'),
    238: ('No pudo crear su carpeta de datos en /var/lib.', 'Revisa el espacio y los permisos del disco.'),
}

# Se busca en lo que escribió el programa, en inglés y en español.
PISTAS = [(re.compile(p, re.I), causa, consejo) for p, causa, consejo in [
    (r'address already in use|direcci[oó]n ya se est[aá] usando|eaddrinuse',
     'Otro programa ya está usando el puerto que necesita.',
     'Cierra el otro programa, o cambia el puerto de uno de los dos.'),
    (r'no space left on device|no queda espacio',
     'El disco está lleno.', 'Libera espacio y vuelve a intentarlo.'),
    (r'read-only file system|sistema de (ficheros|archivos) de s[oó]lo lectura',
     'El disco está en modo de solo lectura.',
     'Reinicia la PC. Si sigue igual, el disco puede tener un problema.'),
    (r'modulenotfounderror|importerror|error while loading shared libraries|cannot open shared object',
     'Le falta una pieza (una librería) para funcionar.', 'Actualiza el sistema o reinstala el paquete.'),
    (r'command not found|orden no encontrada',
     'Intenta usar un programa que no está instalado.', 'Instala el programa que dice el mensaje.'),
    (r'permission denied|permiso denegado|operation not permitted|operaci[oó]n no permitida',
     'No tiene permiso para usar un archivo o un programa.',
     'Revisa los permisos de lo que dice el mensaje.'),
    (r'no such file or directory|no existe el (fichero|archivo)',
     'Falta un archivo que necesita.', 'Revisa si existe el archivo que dice el mensaje.'),
    (r'temporary failure in name resolution|network is unreachable|la red es inaccesible',
     'No tenía internet cuando arrancó.', 'Revisa tu conexión y vuelve a intentarlo.'),
    (r'connection refused|conexi[oó]n rehusada',
     'Quiso conectarse con otro programa y no le contestó.', 'Revisa si el otro programa está encendido.'),
    (r'syntax error|parse error|invalid config|configuration error|error in config|unknown directive',
     'Su archivo de configuración tiene un error.', 'Corrige la línea que dice el mensaje.'),
]]

RESULTADOS = {
    'timeout': ('Tardó demasiado en responder y systemd lo detuvo.', 'Vuelve a intentarlo.'),
    'watchdog': ('Se quedó congelado y systemd lo detuvo.', 'Vuelve a intentarlo.'),
    'oom-kill': ('La PC se quedó sin memoria y tuvo que cerrarlo.', 'Cierra programas y vuelve a intentarlo.'),
    'resources': ('El sistema no pudo ni lanzarlo.', 'Mira el mensaje original para saber qué faltó.'),
    'core-dump': ('El programa se cerró de golpe por un error interno.',
                  'Actualiza el sistema. Si sigue, repórtalo con el informe.'),
    'signal': ('Algo cerró el programa a la fuerza.', 'Vuelve a intentarlo.'),
}


def lineas_del_programa(nombre, lineas):
    """Quita lo que dice systemd y deja lo que dijo el programa."""
    nombre = normalizar(nombre)
    ruido = re.compile(r'^(Start(ed|ing)|Stopp(ed|ing)|Failed to start|Finished|Reload(ed|ing)) ')
    return [x for x in lineas if not x.startswith(nombre + ': ') and not ruido.match(x)]


def explicar(nombre, props, lineas):
    """Devuelve una Explicacion, o None si el servicio no está fallando."""
    if props.get('ActiveState') != 'failed' and props.get('SubState') != 'auto-restart':
        return None
    propias = lineas_del_programa(nombre, lineas)
    ultima = propias[-1] if propias else (lineas[-1] if lineas else '')
    resultado = props.get('Result', '')
    codigo = props.get('ExecMainStatus', 0) if props.get('ExecMainCode') == 1 else 0

    if resultado in ('timeout', 'watchdog', 'oom-kill'):
        return Explicacion(*RESULTADOS[resultado], ultima)
    if codigo in CODIGOS:
        # Aquí el detalle útil lo escribe systemd, no el programa.
        detalle = next((x for x in reversed(lineas) if 'Failed at step' in x or 'Unable to' in x), ultima)
        return Explicacion(*CODIGOS[codigo], detalle)
    for linea in reversed(propias):
        for patron, causa, consejo in PISTAS:
            if patron.search(linea):
                return Explicacion(causa, consejo, linea)
    if resultado in RESULTADOS:
        return Explicacion(*RESULTADOS[resultado], ultima)
    return Explicacion('No reconozco la causa de este fallo.',
                       'Copia el informe y pide ayuda con él.', ultima, conocida=False)
