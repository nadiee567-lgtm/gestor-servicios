"""La ventana. Solo usa GTK 4.18 y libadwaita 1.7 (Debian 13), sin nada propio de un
compositor: por eso sirve igual en Niri, KDE Plasma y Xfce, en Wayland o en Xorg."""
from collections import Counter

import gi

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Adw, Gdk, GLib, Gtk, Pango  # noqa: E402

from . import APP_ID, VERSION  # noqa: E402
from .catalogo import CATALOGO, GRUPOS, OTROS, aviso, grupo, que_hace, titulo  # noqa: E402
from .errores import informe, log  # noqa: E402
from .explicar import explicar  # noqa: E402
from .nucleo import NO_EXISTE, Error, Systemd, protegido  # noqa: E402

ESPERA = 15
CSS = ':root { --accent-bg-color: #EA580C; }'


def estado(s):
    if s.cayendo:
        return 'Se cae y reinicia'
    return {'failed': 'Falló', 'activating': 'Encendiendo…', 'deactivating': 'Apagando…',
            'active': 'Encendido', 'reloading': 'Encendido'}.get(s.activo, 'Apagado')


def fila_texto(texto, sub=''):
    return Adw.ActionRow(title=texto, subtitle=sub, use_markup=False, subtitle_selectable=bool(sub))


class Interruptor(Gtk.Switch):
    """Se mueve cuando systemd confirma, no cuando se toca."""

    def __init__(self, al_tocar):
        super().__init__(valign=Gtk.Align.CENTER)
        self._id = self.connect('state-set', lambda _w, on: al_tocar(on) or True)

    def poner(self, encendido):
        with self.handler_block(self._id):
            self.set_active(encendido)
            self.set_state(encendido)


class Fila(Adw.ActionRow):
    def __init__(self, ventana, s, letrero):
        super().__init__(title=letrero, subtitle=que_hace(s), use_markup=False,
                         activatable=True, subtitle_lines=2)
        self.nombre = s.nombre
        self.busqueda = f'{s.nombre} {titulo(s.nombre)} {que_hace(s)}'.casefold()
        self.letrero = Gtk.Label(css_classes=['caption', 'dim-label'])
        self.add_suffix(self.letrero)
        self.interruptor = Interruptor(lambda on: ventana.cambiar(s.nombre, on))
        self.interruptor.update_property([Gtk.AccessibleProperty.LABEL], [letrero])
        self.add_suffix(self.interruptor)
        if protegido(s.nombre):
            self.interruptor.set_sensitive(False)
            self.interruptor.set_tooltip_text('Tu PC lo necesita para funcionar')
        self.connect('activated', lambda _f: ventana.abrir(s.nombre))
        self.actualizar(s)

    def actualizar(self, s):
        self.letrero.set_label(estado(s))
        (self.letrero.add_css_class if s.fallo else self.letrero.remove_css_class)('error')
        self.interruptor.poner(s.encendido)


class Pendiente(Gtk.Box):
    """«Apagaste X»: si nadie confirma en 15 s, se deshace."""

    def __init__(self, ventana, apagado):
        super().__init__(spacing=12, margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
        self.ventana, self.apagado, self.quedan = ventana, apagado, ESPERA
        self.texto = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        self.append(self.texto)
        for letrero, f in (('Deshacer', self.deshacer), ('Dejar apagado', self.confirmar)):
            b = Gtk.Button(label=letrero, valign=Gtk.Align.CENTER)
            b.connect('clicked', lambda _b, f=f: f())
            self.append(b)
        self._pintar()
        self.reloj = GLib.timeout_add_seconds(1, self._segundo)

    def _pintar(self):
        self.texto.set_label(f'Apagaste {titulo(self.apagado.nombre)}. '
                             f'Se vuelve a encender en {self.quedan} s.')

    def _segundo(self):
        self.quedan -= 1
        if self.quedan <= 0:
            self.reloj = 0
            self.deshacer()
            return GLib.SOURCE_REMOVE
        self._pintar()
        return GLib.SOURCE_CONTINUE

    def _quitar(self):
        if self.reloj:
            GLib.source_remove(self.reloj)
            self.reloj = 0
        if self in self.ventana.pendientes:
            self.ventana.pendientes.remove(self)
            self.ventana.barra.remove(self)

    def confirmar(self):
        self._quitar()

    def deshacer(self, al_terminar=None):
        self._quitar()

        def fin(_v, error):
            self.ventana.decir(f'No se pudo volver a encender: {error}' if error
                               else f'{titulo(self.apagado.nombre)} volvió a como estaba.')
            if al_terminar:
                al_terminar()
        self.ventana.sd.restaurar(self.apagado, fin)


class Detalle(Adw.NavigationPage):
    def __init__(self, ventana, nombre):
        super().__init__(title=titulo(nombre))
        self.ventana, self.sd, self.nombre = ventana, ventana.sd, nombre
        self.turno = 0
        vista = Adw.ToolbarView()
        vista.add_top_bar(Adw.HeaderBar())
        self.hueco = Adw.Bin()
        vista.set_content(self.hueco)
        self.set_child(vista)
        self.actualizar()

    def actualizar(self):
        """Lee todo y pinta de una vez. `turno` descarta lecturas viejas."""
        self.turno += 1
        turno, datos = self.turno, {}

        def props(valor, error):
            if turno != self.turno:
                return
            if error or self.nombre not in self.sd.servicios:
                self.hueco.set_child(Adw.StatusPage(
                    title='No se pudo leer', description=str(error or NO_EXISTE)))
                return
            datos['props'] = valor
            self.sd.arrastrados(self.nombre, otros)

        def otros(valor, _error):
            datos['otros'] = valor or []
            self.sd.registro(self.nombre, diario)

        def diario(valor, error):
            if turno == self.turno:
                self._pintar(datos['props'], datos['otros'], valor or [], error)
        self.sd.detalles(self.nombre, props)

    def _pintar(self, props, otros, lineas, error_diario):
        s = self.sd.servicios[self.nombre]
        s.arranque = props.get('UnitFileState') or s.arranque
        pagina = Adw.PreferencesPage()
        e = explicar(self.nombre, props, lineas)
        if e:
            g = Adw.PreferencesGroup(title='Por qué falló')
            g.add(fila_texto(e.causa, e.consejo))
            if e.evidencia:
                g.add(fila_texto('Mensaje original', e.evidencia))
            pagina.add(g)

        g = Adw.PreferencesGroup(description=que_hace(s))
        fila = Adw.ActionRow(title='Encendido ahora', subtitle=estado(s))
        ahora = Interruptor(lambda on: self.ventana.cambiar(self.nombre, on))
        ahora.poner(s.encendido)
        ahora.set_sensitive(not protegido(self.nombre))
        fila.add_suffix(ahora)
        fila.set_activatable_widget(ahora)
        g.add(fila)
        fila = Adw.ActionRow(title='Arrancar con la PC')
        solo = Interruptor(self._arranque)
        solo.poner(s.arranca_solo)
        if protegido(self.nombre):
            fila.set_subtitle('Tu PC lo necesita para funcionar')
        elif not s.arranque_editable:
            fila.set_subtitle('Lo decide el sistema: otro servicio lo enciende cuando hace falta')
        solo.set_sensitive(s.arranque_editable and not protegido(self.nombre))
        fila.add_suffix(solo)
        fila.set_activatable_widget(solo)
        g.add(fila)
        if not protegido(self.nombre):
            b = Adw.ButtonRow(title='Reiniciar' if s.encendido else 'Encender otra vez' if s.fallo
                              else 'Encender')
            b.connect('activated', lambda _b: self.ventana.reiniciar(self.nombre))
            g.add(b)
        pagina.add(g)

        impacto = [fila_texto(aviso(self.nombre))] if aviso(self.nombre) else []
        impacto += [fila_texto(f'También se apaga {titulo(o)}', o) for o in otros]
        despiertan = [d for d in props.get('TriggeredBy', []) if d not in otros]
        if despiertan:
            impacto.append(fila_texto('Puede encenderse solo', 'Lo despierta ' + ', '.join(despiertan)))
        if impacto and not protegido(self.nombre):
            g = Adw.PreferencesGroup(title='Si lo apagas')
            for fila in impacto:
                g.add(fila)
            pagina.add(g)

        g = Adw.PreferencesGroup()
        tecnico = Adw.ExpanderRow(title='Detalles técnicos', subtitle=self.nombre)
        tecnico.add_row(fila_texto('Estado', f'{s.activo} ({s.sub}) · arranque: {s.arranque or "—"}'))
        texto = '\n'.join(lineas) or str(error_diario or 'El diario no tiene nada de este arranque.')
        tecnico.add_row(Gtk.Label(
            label=texto, selectable=True, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0,
            css_classes=['monospace', 'caption'], margin_start=12, margin_end=12,
            margin_top=12, margin_bottom=12))
        g.add(tecnico)
        copiar = Adw.ButtonRow(title='Copiar informe')
        copiar.connect('activated', lambda _b: self._copiar(informe(self.nombre, props, e, lineas)))
        g.add(copiar)
        pagina.add(g)
        self.hueco.set_child(pagina)

    def _copiar(self, texto):
        self.get_clipboard().set(texto)
        self.ventana.decir('Informe copiado. Revísalo antes de compartirlo.')

    def _arranque(self, activar):
        def fin(_v, error):
            self.ventana.decir(str(error) if error else 'Arrancará con la PC.' if activar
                               else 'Ya no arrancará con la PC.')
            self.actualizar()
        self.sd.arranque(self.nombre, activar, fin)


def acerca(ventana):
    d = Adw.AboutDialog(
        application_name='Servicios', application_icon='preferences-system-symbolic', version=VERSION,
        developer_name='nadiee567', website='https://churroslinux.org', copyright='© 2026 nadiee567',
        license_type=Gtk.License.GPL_3_0_ONLY,
        comments='Hecho para ChurrOS. Puedes usarlo, compartirlo y cambiarlo, pero conserva los créditos y la licencia GPL 3.')
    d.add_link('Código fuente', 'https://github.com/nadiee567-lgtm/gestor-servicios')
    d.present(ventana)


class Ventana(Adw.ApplicationWindow):
    def __init__(self, app, sd):
        super().__init__(application=app, title='Servicios', default_width=640, default_height=720,
                         width_request=360, height_request=300)
        self.sd, self.filas, self.pendientes, self.cerrando = sd, {}, [], False
        self.con_fallos = []
        self.lista = False      # ya se dibujó por primera vez

        self.buscador = Gtk.SearchEntry(placeholder_text='Buscar un servicio', hexpand=True)
        self.buscador.connect('search-changed', lambda _e: self._armar())
        lupa = Gtk.SearchBar(child=self.buscador, key_capture_widget=self)
        lupa.connect_entry(self.buscador)
        cabeza = Adw.HeaderBar()
        boton = Gtk.ToggleButton(icon_name='system-search-symbolic', tooltip_text='Buscar')
        boton.bind_property('active', lupa, 'search-mode-enabled', 2 | 1)
        cabeza.pack_start(boton)
        self.b_acerca = Gtk.Button(icon_name='dialog-information-symbolic', tooltip_text='Acerca de')
        self.b_acerca.connect('clicked', lambda _b: acerca(self))
        cabeza.pack_start(self.b_acerca)
        self.todos = Gtk.ToggleButton(label='Ver todos')
        self.todos.connect('toggled', lambda _b: self._armar())
        cabeza.pack_end(self.todos)

        self.hueco = Adw.Bin(vexpand=True)
        self.hueco.set_child(Adw.StatusPage(title='Leyendo los servicios…'))
        vista = Adw.ToolbarView(content=self.hueco)
        vista.add_top_bar(cabeza)
        vista.add_top_bar(lupa)
        self.nav = Adw.NavigationView()
        self.nav.add(Adw.NavigationPage(title='Servicios', child=vista))

        # La barra va fuera de la navegación: el aviso se ve desde cualquier página.
        self.barra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        fuera = Adw.ToolbarView(content=self.nav, bottom_bar_style=Adw.ToolbarStyle.RAISED)
        fuera.add_bottom_bar(self.barra)
        self.avisos = Adw.ToastOverlay(child=fuera)
        self.set_content(self.avisos)
        self.connect('close-request', self._cerrar)

        sd.al_cambiar = self._cambio
        sd.vigilar()
        sd.cargar(self._cargado, self._armar)

    def decir(self, texto, boton=None, f=None):
        t = Adw.Toast(title=texto, use_markup=False)
        if boton:
            t.set_button_label(boton)
            t.connect('button-clicked', lambda _t: f())
        self.avisos.add_toast(t)

    # ── Lista ────────────────────────────────────────────────────────────
    def _cargado(self, _servicios, error):
        if error:
            self.hueco.set_child(Adw.StatusPage(
                icon_name='dialog-error-symbolic', title='No se pudo leer systemd', description=str(error)))
            return
        self._armar()

    def _armar(self):
        self.lista = True
        busca = self.buscador.get_text().strip().casefold()
        self.filas = {}
        grupos = {}
        servicios = sorted(self.sd.servicios.values(), key=lambda s: titulo(s.nombre).casefold())
        self.con_fallos = sorted(s.nombre for s in servicios if s.fallo)
        iguales = Counter(titulo(s.nombre) for s in servicios)      # iwd y wpa_supplicant se llaman igual
        for s in servicios:
            if not (busca or self.todos.get_active() or s.fallo or s.nombre in CATALOGO):
                continue
            letrero = titulo(s.nombre)
            if iguales[letrero] > 1:
                letrero += f" ({s.nombre.removesuffix('.service')})"
            fila = Fila(self, s, letrero)
            if busca and busca not in fila.busqueda:
                continue
            self.filas[s.nombre] = fila
            grupos.setdefault('Necesitan atención' if s.fallo else grupo(s.nombre), []).append(fila)
        if not grupos:
            self.hueco.set_child(Adw.StatusPage(
                icon_name='system-search-symbolic', title='Nada con ese nombre'))
            return
        pagina = Adw.PreferencesPage()
        for nombre in ('Necesitan atención', *GRUPOS, OTROS):
            if nombre in grupos:
                g = Adw.PreferencesGroup(title=nombre)
                for fila in grupos[nombre]:
                    g.add(fila)
                pagina.add(g)
        self.hueco.set_child(pagina)

    def _cambio(self, nombre):
        if not self.lista:
            return
        if nombre is None:
            self._armar()
            return
        s = self.sd.servicios[nombre]
        if (nombre in self.con_fallos) != s.fallo:
            self._armar()
            if s.fallo:
                self.decir(f'{titulo(nombre)} falló.', 'Ver por qué', lambda: self.abrir(nombre))
        elif nombre in self.filas:
            self.filas[nombre].actualizar(s)
        pagina = self.nav.get_visible_page()
        if isinstance(pagina, Detalle) and pagina.nombre == nombre:
            pagina.actualizar()

    def abrir(self, nombre):
        pagina = self.nav.get_visible_page()
        if not (isinstance(pagina, Detalle) and pagina.nombre == nombre):
            self.nav.push(Detalle(self, nombre))

    # ── Acciones ─────────────────────────────────────────────────────────
    def _listo(self, nombre, error, bien=None):
        if error:
            log.warning('%s: %s', nombre, error)
            self.decir(str(error), 'Ver detalles', lambda: self.abrir(nombre))
        elif bien:
            self.decir(bien)
        if nombre in self.sd.servicios:
            self._cambio(nombre)    # el interruptor vuelve a lo que diga systemd

    def cambiar(self, nombre, encender):
        if encender:
            self.sd.encender(nombre, lambda _v, e: self._listo(nombre, e))
            return

        def otros(caen, error):
            if error:
                self._listo(nombre, error)
            elif caen or aviso(nombre):
                self._preguntar(nombre, caen)
            else:
                self._apagar(nombre)
        self.sd.arrastrados(nombre, otros)

    def _preguntar(self, nombre, caen):
        cuerpo = [aviso(nombre)] if aviso(nombre) else []
        if caen:
            cuerpo.append('También se apaga: ' + ', '.join(titulo(o) for o in caen) + '.')
        d = Adw.AlertDialog(heading=f'¿Apagar {titulo(nombre)}?', body='\n\n'.join(cuerpo))
        d.add_response('no', 'Cancelar')
        d.add_response('si', 'Apagar')
        d.set_response_appearance('si', Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_default_response('no')
        d.set_close_response('no')
        d.connect('response', lambda _d, r: self._apagar(nombre) if r == 'si' else self._listo(nombre, None))
        d.present(self)

    def _apagar(self, nombre):
        def fin(apagado, error):
            self._listo(nombre, error)
            if apagado:
                p = Pendiente(self, apagado)
                self.pendientes.append(p)
                self.barra.append(p)
        self.sd.apagar(nombre, fin)

    def reiniciar(self, nombre):
        s = self.sd.servicios[nombre]
        if s.encendido:
            self.sd.reiniciar(nombre, lambda _v, e: self._listo(nombre, e, f'{titulo(nombre)} se reinició.'))
        else:
            self.cambiar(nombre, True)

    def _cerrar(self, _w):
        """Cerrar con algo sin confirmar cuenta como «no confirmé»: se deshace y luego se cierra.

        shortcut: si matan la app a la fuerza no se deshace; para eso haría falta un temporizador
        de systemd, que pide otro permiso.
        """
        if not self.pendientes or self.cerrando:
            return False
        self.cerrando = True
        self.set_visible(False)
        faltan = list(self.pendientes)

        def uno():
            faltan.pop()
            if not faltan:
                self.destroy()
        for p in list(self.pendientes):
            p.deshacer(uno)
        return True


def principal(usuario=False):
    app = Adw.Application(application_id=APP_ID)

    def activar(app):
        ventana = app.get_active_window()
        if not ventana:
            css = Gtk.CssProvider()
            css.load_from_string(CSS)
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            try:
                ventana = Ventana(app, Systemd(usuario))
            except Error as e:
                ventana = Adw.ApplicationWindow(application=app, default_width=480, default_height=320)
                ventana.set_content(Adw.StatusPage(
                    icon_name='dialog-error-symbolic', title='No se pudo abrir', description=str(e)))
        ventana.present()
    app.connect('activate', activar)
    return app.run(None)
