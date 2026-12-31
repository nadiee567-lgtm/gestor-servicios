# Servicios (prototipo para ChurrOS)

Gestor de servicios de systemd para cualquiera: los enciende, los apaga, decide cuáles arrancan
con la PC y explica por qué falló uno. Python, GTK 4 y libadwaita.

## Usarlo

```sh
./churros-servicios                  # la ventana
./churros-servicios lista --fallos   # sin escritorio (edición server)
./churros-servicios explica cups
./churros-servicios apagar cups      # si no confirmas en 15 s, se vuelve a encender
```

Necesita `python3-gi`, `gir1.2-adw-1` y systemd en Debian 13; `python-gobject` y `libadwaita` en Arch.
Para pedir la contraseña hace falta un agente de polkit en la sesión.

## Cómo está hecho

| Archivo | Qué hace |
|---|---|
| `nucleo.py` | Habla con systemd por D-Bus. No conoce GTK. |
| `explicar.py` | Convierte un fallo en causa y consejo. Si no reconoce la causa, lo dice. |
| `catalogo.json` | Nombres y descripciones. Se puede ampliar sin saber programar. |
| `ventana.py` | La ventana. |
| `terminal.py` | Lo mismo por comandos. |
| `errores.py` | Registro de fallos del gestor, con archivo y línea. |

- La app nunca corre como root: polkit pide la contraseña cuando hace falta.
- systemd avisa de los cambios, así que no hay consultas repetidas ni nada en segundo plano.
- Los servicios que cierran la sesión o impiden deshacer están protegidos y no se pueden apagar.
- Los fallos de la app quedan en `~/.local/state/churros-servicios/`.

## Límites

- Si matan la app a la fuerza durante los 15 segundos, el servicio se queda apagado.
- Solo explica los fallos comunes que hay en `explicar.py`.
- Probado con servicios reales y contraseña en ChurrOS 1.6 (Niri). Falta: sesiones completas de Plasma y Xfce, y ARM.

## Pruebas

```sh
/usr/bin/python3 -m unittest discover -s tests -t .
```

Usan servicios de mentira en el systemd de tu sesión y abren ventanas de prueba.

## Licencia

[GPL-3.0-only](LICENSE), la misma que ChurrOS. © 2026 nadiee567.

Puedes usarlo, compartirlo y cambiarlo. Si lo distribuyes, conserva los créditos y esta licencia, di qué cambiaste y
entrega el código.
