"""Calendario: tarjeta del horario elegido y cuadro del mes (fix/barra-calendario).

Antes era una barra fija al fondo de la pantalla, encima del pie de página.
Ahora es una tarjeta dentro de "Calendario disponible", debajo de la leyenda
(y de "Ver más horarios" en el perfil). Aquí se revisa:
  - dónde va la tarjeta y que ya no sea fija;
  - el texto inicial "Elige un día y una hora" y el botón deshabilitado;
  - el texto del botón: "Agendar cita" o "Reprogramar cita";
  - que el JS no mueva la página al elegir una hora;
  - que el servidor siga revisando la hora elegida (no confiamos en el navegador).

feature/interfaz-compacta: sin leyenda ni pasos. La barra "día · hora" va al final del
calendario, empieza oculta, aparece al elegir y se queda abajo de la pantalla (sticky).
En el calendario completo los días se pliegan y quien no puede reservar ve un aviso.
"""
import re
from datetime import date
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.urls import reverse

from .citas import AVISO_CITA_CON_ESPECIALISTA
from .models import Cita, HorarioAtencion
from .tests import CitasBase, ReprogramarBase, crear_cita, en_mexico

CSS = Path(settings.BASE_DIR, 'static', 'css', 'estilos.css')
CSS_CALENDARIO = Path(settings.BASE_DIR, 'static', 'css', 'calendario.css')
JS = Path(settings.BASE_DIR, 'static', 'js', 'calendario.js')
PLANTILLAS = Path(settings.BASE_DIR, 'templates')


def tarjeta_de(html):
    """El HTML de la tarjeta (desde data-barra-cita hasta su </div>)."""
    inicio = re.search(r'<div class="tarjeta-cita[^"]*" data-barra-cita', html).start()
    return html[inicio:html.index('</div>', inicio) + len('</div>')]


def regla_css(selector, archivo=CSS):
    """Texto de la regla CSS de un selector exacto (vacío si no existe)."""
    encontrada = re.search(r'(?m)^' + re.escape(selector) + r'\s*\{([^}]*)\}', archivo.read_text('utf-8'))
    return encontrada.group(1) if encontrada else ''


class TarjetaBase(CitasBase):
    """Luis atiende los lunes de 9:00 a 13:00; hoy es lunes 23 de nov., 10:30."""

    def assertTarjetaInicial(self, html, texto_boton):
        tarjeta = tarjeta_de(html)
        # Empieza oculta: aparece hasta que se elige una hora
        self.assertIn('data-barra-cita hidden', tarjeta)
        self.assertIn('data-barra-texto aria-live="polite"></p>', tarjeta)
        # Botón deshabilitado: sin href (no se puede tocar) y con aria-disabled
        boton = re.search(r'<a [^>]*data-barra-boton[^>]*>([^<]*)</a>', tarjeta)
        self.assertIsNotNone(boton)
        self.assertEqual(boton.group(1), texto_boton)
        self.assertIn('aria-disabled="true"', boton.group(0))
        self.assertNotIn('href=', boton.group(0))
        self.assertNotIn('Solicitar cita', html)
        return tarjeta

    def assertSinGuia(self, html):
        """Ya no hay leyenda de colores ni cuadro de instrucciones."""
        for texto in ('leyenda-explica', 'tarjeta-cita-pasos', 'Elige un día y una hora',
                      'El botón se activa'):
            self.assertNotIn(texto, html)


class TarjetaEnAgendarCitaTests(TarjetaBase):
    def setUp(self):
        super().setUp()
        self.html = self.client.get(self.url_agendar).content.decode()

    def test_primero_el_especialista_y_enseguida_los_horarios(self):
        self.assertSinGuia(self.html)
        self.assertNotIn('class="leyenda', self.html)
        self.assertLess(self.html.index('agendar-resumen-compacto'),
                        self.html.index('class="calendario-seccion"'))

    def test_la_barra_va_al_final_del_calendario(self):
        self.assertEqual(self.html.count('data-barra-cita'), 1)
        self.assertLess(self.html.rindex('class="calendario-seccion"'),
                        self.html.index('data-barra-cita'))
        tarjeta = self.assertTarjetaInicial(self.html, 'Agendar cita')
        self.assertIn('tarjeta-cita-fija', tarjeta)
        self.assertIn('Cada cita dura una hora', self.html)

    def test_sin_horario_no_hay_barra(self):
        HorarioAtencion.objects.filter(especialista=self.luis.usuario).delete()
        html = self.client.get(self.url_agendar).content.decode()
        self.assertNotIn('data-barra-cita', html)

    def test_solo_el_primer_dia_con_horas_libres_empieza_abierto(self):
        # 4 lunes con horario: 4 días plegables y solo el primero abierto
        self.assertEqual(self.html.count('<details class="calendario-plegable"'), 4)
        self.assertEqual(self.html.count('<details class="calendario-plegable" open>'), 1)
        primero = self.html.split('id="dia-2026-11-23"', 1)[1].split('</section>', 1)[0]
        self.assertIn('<details class="calendario-plegable" open>', primero)
        self.assertIn('2 libres', primero)  # 11:00 y 12:00

    def test_si_hoy_esta_lleno_se_abre_el_siguiente_con_horas(self):
        for hora in ('11:00', '12:00'):
            crear_cita(self.beto, self.luis, f'2026-11-23 {hora}')
        html = self.client.get(self.url_agendar).content.decode()
        hoy = html.split('id="dia-2026-11-23"', 1)[1].split('</section>', 1)[0]
        self.assertIn('Sin horas libres', hoy)
        self.assertNotIn(' open>', hoy)
        siguiente = html.split('id="dia-2026-11-30"', 1)[1].split('</section>', 1)[0]
        self.assertIn('<details class="calendario-plegable" open>', siguiente)

    def test_sin_sesion_la_barra_dice_que_hay_que_entrar_o_registrarse(self):
        tarjeta = tarjeta_de(self.html)
        self.assertIn(AVISO_SESION, tarjeta)
        # "entrar" regresa a esta misma página después de iniciar sesión
        self.assertIn(f'href="{reverse("entrar")}?next={self.url_agendar}">entrar</a>', tarjeta)
        self.assertIn(f'href="{reverse("registro")}">registrarte</a>', tarjeta)

    def test_con_sesion_no_sale_el_aviso_de_entrar(self):
        self.client.force_login(self.ana)
        self.assertNotIn(AVISO_SESION, self.client.get(self.url_agendar).content.decode())

    def test_ya_no_hay_mes_con_flechas_ni_fila_de_dias(self):
        # En esta página todos los días ya se ven en lista: eran redundantes
        for texto in ('data-calendario-dias', 'class="calendario-dia', 'data-dias-anterior',
                      'data-dias-siguiente', 'class="calendario-mes"', 'calendario-mes-nombre',
                      'Diciembre 2026', 'Noviembre 2026'):
            with self.subTest(texto=texto):
                self.assertNotIn(texto, self.html)
        # Los 28 días siguen en la lista
        self.assertEqual(self.html.count('class="calendario-seccion"'), 28)

    def test_cada_dia_dice_su_mes(self):
        # Sin el encabezado del mes, cada título lleva el mes (la lista cruza de mes)
        for dia, titulo in (('dia-2026-11-23', 'lunes 23 de noviembre'),
                            ('dia-2026-11-30', 'lunes 30 de noviembre'),
                            ('dia-2026-12-07', 'lunes 7 de diciembre'),
                            ('dia-2026-12-20', 'domingo 20 de diciembre')):
            with self.subTest(dia=dia):
                self.assertIn(f'<h3 class="calendario-fecha" id="{dia}-titulo">{titulo}</h3>',
                              self.html)
        # El CSS pone en mayúscula solo la primera letra: "Lunes 7 de diciembre"
        self.assertIn('text-transform: uppercase', regla_css('.calendario-fecha::first-letter'))


class SinReservaTests(TarjetaBase, ReprogramarBase):
    """Quien no puede reservar ve un aviso breve, sin barra ni horas que se puedan tocar."""

    def assertSinReserva(self, html, texto):
        self.assertEqual(html.count(texto), 1)
        self.assertNotIn('data-barra-cita', html)
        self.assertNotIn('<a class="boton-hora"', html)
        self.assertIn('boton-hora-inerte', html)  # los horarios se siguen viendo

    def agendar_como(self, usuario):
        self.client.force_login(usuario)
        return self.client.get(self.url_agendar).content.decode()

    def test_ya_tiene_cita_con_este_especialista(self):
        crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        html = self.agendar_como(self.ana)
        self.assertSinReserva(html, AVISO_CITA_CON_ESPECIALISTA)
        self.assertIn(f'href="{reverse("mis_citas")}">Ver mis citas</a>', html)

    def test_otro_paciente_si_puede(self):
        crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.assertIn('data-barra-cita', self.agendar_como(self.beto))

    def test_un_especialista_no_agenda(self):
        self.assertSinReserva(self.agendar_como(self.marta.usuario),
                              'Solo los pacientes pueden agendar citas.')

    def test_sin_horas_libres(self):
        for fecha in ('2026-11-23', '2026-11-30', '2026-12-07', '2026-12-14'):
            for hora in ('09:00', '10:00', '11:00', '12:00'):
                crear_cita(self.beto, self.luis, f'{fecha} {hora}')
        html = self.client.get(self.url_agendar).content.decode()
        self.assertIn('No hay horarios libres en los próximos 28 días.', html)
        self.assertNotIn('data-barra-cita', html)

    def test_al_regresar_de_confirmar_el_aviso_no_se_repite(self):
        crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.client.force_login(self.ana)
        respuesta = self.client.get(reverse('solicitar_cita'), {
            'perfil': self.luis.pk, 'fecha': '2026-12-07', 'hora': '09:00'}, follow=True)
        self.assertSinReserva(respuesta.content.decode(), AVISO_CITA_CON_ESPECIALISTA)

    def test_al_reprogramar_la_propia_cita_no_cuenta(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)
        self.client.force_login(self.ana)
        html = self.client.get(reverse('reprogramar_cita', args=[cita.pk])).content.decode()
        self.assertIn('data-barra-cita', html)


class TarjetaEnPerfilTests(TarjetaBase):
    def setUp(self):
        super().setUp()
        self.url = reverse('perfil_especialista', args=[self.luis.pk])
        self.html = self.client.get(self.url).content.decode()

    def test_va_despues_de_ver_mas_horarios_y_sin_guia(self):
        seccion = self.html.split('class="calendario-corto"', 1)[1].split('</section>', 1)[0]
        self.assertLess(seccion.index('Ver más horarios'), seccion.index('data-barra-cita'))
        self.assertEqual(self.html.count('data-barra-cita'), 1)
        self.assertSinGuia(self.html)
        for texto in ('Horarios del lunes 23', '<dialog', 'Ver más horarios'):
            self.assertIn(texto, self.html)

    def test_misma_barra_que_agendar_cita(self):
        tarjeta = self.assertTarjetaInicial(self.html, 'Agendar cita')
        self.assertIn('tarjeta-cita-fija', tarjeta)
        self.assertIn(f'href="{reverse("entrar")}?next={self.url}">entrar</a>', tarjeta)

    def test_credenciales_y_trayectoria_van_plegadas(self):
        self.luis.credenciales, self.luis.trayectoria = 'Cédula en trámite', 'Diez años'
        self.luis.save()
        html = self.client.get(self.url).content.decode()
        for titulo in ('Credenciales', 'Trayectoria'):
            # Sin "open": empiezan cerradas
            self.assertRegex(html, r'<details class="perfil-tarjeta perfil-plegable">\s+'
                                   rf'<summary><h2 class="perfil-titulo">{titulo}</h2></summary>')

    def test_vista_previa_sin_barra(self):
        self.client.force_login(self.luis.usuario)
        html = self.client.get(reverse('vista_previa_perfil')).content.decode()
        self.assertNotIn('data-barra-cita', html)

    def test_sin_horario_no_carga_el_calendario(self):
        HorarioAtencion.objects.filter(especialista=self.luis.usuario).delete()
        self.assertNotIn('calendario.css', self.client.get(self.url).content.decode())


class TarjetaEnReprogramarTests(TarjetaBase, ReprogramarBase):
    def test_paciente_ve_reprogramar_cita(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)
        self.client.force_login(self.ana)
        html = self.client.get(reverse('reprogramar_cita', args=[cita.pk])).content.decode()
        self.assertTarjetaInicial(html, 'Reprogramar cita')
        self.assertMismaPaginaCompleta(html)

    def test_especialista_ve_reprogramar_cita(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.client.force_login(self.luis.usuario)
        html = self.client.get(
            reverse('reprogramar_cita_especialista', args=[cita.pk])).content.decode()
        self.assertTarjetaInicial(html, 'Reprogramar cita')
        self.assertMismaPaginaCompleta(html)

    def assertMismaPaginaCompleta(self, html):
        """Reprogramar usa el mismo calendario completo: barra abajo y días plegables."""
        self.assertIn('tarjeta-cita-fija', html)
        self.assertIn('calendario-plegable', html)
        self.assertNotIn('data-calendario-dias', html)
        self.assertSinGuia(html)

    def test_otro_especialista_recibe_404(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.client.force_login(self.marta.usuario)
        respuesta = self.client.get(reverse('reprogramar_cita_especialista', args=[cita.pk]))
        self.assertEqual(respuesta.status_code, 404)


AVISO_SESION = 'Para agendar necesitas'


class EstilosYScriptTests(CitasBase):
    """La barra se queda abajo sin tapar el pie y elegir una hora no mueve la página."""

    def test_la_barra_usa_los_colores_de_siempre(self):
        regla = regla_css('.tarjeta-cita')
        self.assertIn('background: var(--oscuro)', regla)
        self.assertIn('border-radius: var(--radio)', regla)
        self.assertNotIn('position', regla)  # la posición está en calendario.css
        css = CSS.read_text('utf-8')
        self.assertNotIn('.barra-cita', css)
        self.assertNotIn('con-barra-cita', css)

    def test_la_barra_aparece_al_elegir(self):
        codigo = JS.read_text('utf-8')
        elegir = codigo.split('function elegir(enlace)', 1)[1]
        self.assertIn('barra.hidden = false', elegir)
        self.assertEqual(codigo.count('barra.hidden = false'), 1)

    def test_el_script_no_usa_scroll_into_view(self):
        # scrollIntoView movía la página hacia arriba al elegir una hora
        self.assertNotIn('scrollIntoView(', JS.read_text('utf-8'))

    def test_elegir_no_mueve_nada(self):
        # Antes, al elegir, se movía la fila de días hasta el día elegido. Ya no hay fila
        # y la página no se desplaza sola (ni de lado ni hacia la tarjeta).
        codigo = JS.read_text('utf-8')
        # (scrollLeft = 0 sí se queda: el perfil regresa su franja al inicio al cambiar de día)
        for texto in ('scrollTo(', 'scrollTop =', 'marcarDia', 'mostrarChip',
                      'data-calendario-dias', 'data-dias-anterior'):
            with self.subTest(texto=texto):
                self.assertNotIn(texto, codigo)
        css = CSS.read_text('utf-8')
        self.assertNotIn('.calendario-dias', css)
        self.assertNotIn('.calendario-dia ', css)

    def test_la_barra_se_queda_abajo(self):
        regla = regla_css('.tarjeta-cita-fija', CSS_CALENDARIO)
        self.assertIn('position: sticky', regla)  # sticky: al final no tapa el pie
        self.assertIn('bottom: 8px', regla)
        # Debajo de la barra de arriba (30) y de las pestañas (29): nunca tapa el menú
        self.assertIn('z-index: 20', regla)

    def test_las_reglas_de_la_tarjeta_fija_estan_en_un_solo_archivo(self):
        # Si quedaran también en estilos.css, una copia vieja de ese archivo podría pisarlas
        self.assertNotIn('tarjeta-cita-fija', CSS.read_text('utf-8'))
        self.assertNotIn('calendario-completo', CSS.read_text('utf-8'))

    def test_ningun_contenedor_rompe_el_sticky(self):
        # Sticky deja de funcionar si html, body, main o la sección tienen overflow
        # (hidden, auto, scroll, clip) o transform. Se revisan sus reglas en los dos CSS.
        for archivo in (CSS, CSS_CALENDARIO):
            for selector in ('html', 'body', 'main', '.contenedor', '.calendario',
                             '.calendario-completo'):
                with self.subTest(archivo=archivo.name, selector=selector):
                    regla = regla_css(selector, archivo)
                    self.assertNotRegex(regla, r'overflow(-x|-y)?\s*:\s*(hidden|auto|scroll|clip)')
                    self.assertNotIn('transform', regla)
                    self.assertNotIn('contain:', regla)

    def test_con_el_teclado_lo_enfocado_no_queda_debajo_de_la_barra(self):
        self.assertIn('scroll-margin-bottom', CSS_CALENDARIO.read_text('utf-8'))

    def test_al_elegir_quita_el_estado_deshabilitado(self):
        codigo = JS.read_text('utf-8')
        self.assertIn("botonBarra.removeAttribute('aria-disabled')", codigo)
        self.assertIn('botonBarra.href = enlace.href', codigo)
        self.assertIn('evento.preventDefault(); // no sale de la página', codigo)


class SinComentariosVisiblesTests(TarjetaBase, ReprogramarBase):
    """Un comentario {# #} de varias líneas no es comentario para Django: sale como texto.

    Pasó en el calendario completo: se veía "{# Con el mes, ... #}" encima de cada día.
    Los comentarios largos van con {% comment %}...{% endcomment %}.
    """

    def assertSinComentarios(self, html):
        self.assertNotIn('{#', html)
        self.assertNotIn('#}', html)

    def test_ninguna_pagina_del_calendario_muestra_comentarios(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)
        paginas = [('agendar sin sesión', None, self.url_agendar),
                   ('perfil', None, reverse('perfil_especialista', args=[self.luis.pk])),
                   ('agendar con sesión', self.ana, self.url_agendar),
                   ('reprogramar paciente', self.ana, reverse('reprogramar_cita', args=[cita.pk])),
                   ('reprogramar especialista', self.luis.usuario,
                    reverse('reprogramar_cita_especialista', args=[cita.pk])),
                   ('vista previa', self.luis.usuario, reverse('vista_previa_perfil'))]
        for nombre, usuario, url in paginas:
            with self.subTest(pagina=nombre):
                if usuario:
                    self.client.force_login(usuario)
                respuesta = self.client.get(url)
                self.assertEqual(respuesta.status_code, 200)
                self.assertSinComentarios(respuesta.content.decode())

    def test_ninguna_plantilla_tiene_comentarios_de_varias_lineas(self):
        carpeta = Path(settings.BASE_DIR, 'templates')
        for plantilla in carpeta.rglob('*.html'):
            texto = plantilla.read_text('utf-8')
            for encontrado in re.finditer(r'\{#((?:(?!#\}).)*)', texto, re.S):
                with self.subTest(plantilla=str(plantilla.relative_to(carpeta))):
                    self.assertNotIn('\n', encontrado.group(1),
                                     'Usa {% comment %} para comentarios de varias líneas')


class VersionDeArchivosTests(TarjetaBase, ReprogramarBase):
    """calendario.css y calendario.js llevan ?v= para que el navegador no use copias viejas.

    En desarrollo la versión la pone VERSION_ESTATICOS (sola). En producción y en las
    pruebas (DEBUG=False) VERSION_ESTATICOS está vacío y queda el ?v= fijo de respaldo.
    """

    def version(self, plantilla, archivo):
        texto = (PLANTILLAS / 'includes' / plantilla).read_text('utf-8')
        encontrada = re.search(
            re.escape(archivo) + r"' %\}\{\{ VERSION_ESTATICOS\|default:'\?v=(\d+)' \}\}", texto)
        self.assertIsNotNone(encontrada, f'{plantilla} debe cargar {archivo} con ?v=')
        return encontrada.group(1)

    def test_las_dos_versiones_son_iguales(self):
        self.assertEqual(self.version('calendario_estilos.html', 'css/calendario.css'),
                         self.version('calendario_script.html', 'js/calendario.js'))

    def test_las_paginas_cargan_los_archivos_con_version(self):
        v = self.version('calendario_estilos.html', 'css/calendario.css')
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)
        css = f'<link rel="stylesheet" href="/static/css/calendario.css?v={v}">'
        js = f'<script src="/static/js/calendario.js?v={v}"></script>'
        paginas = [('agendar sin sesión', None, self.url_agendar, True),
                   # beto: ana ya tiene cita con Luis y no le saldría la barra
                   ('agendar con sesión', self.beto, self.url_agendar, True),
                   ('reprogramar paciente', self.ana, reverse('reprogramar_cita', args=[cita.pk]), True),
                   ('reprogramar especialista', self.luis.usuario,
                    reverse('reprogramar_cita_especialista', args=[cita.pk]), True),
                   # El perfil también carga calendario.css (estilos de la guía)
                   ('perfil', None, reverse('perfil_especialista', args=[self.luis.pk]), True)]
        for nombre, usuario, url, con_css in paginas:
            with self.subTest(pagina=nombre):
                if usuario:
                    self.client.force_login(usuario)
                html = self.client.get(url).content.decode()
                self.assertIn(js, html)
                self.assertNotIn('js/calendario.js"', html)  # ninguna etiqueta sin versión
                if con_css:
                    self.assertEqual(html.count(css), 1)
                    # El CSS va en el <head> (antes que la tarjeta)
                    self.assertLess(html.index(css), html.index('</head>'))
                    self.assertLess(html.index(css), html.index('data-barra-cita'))
                else:
                    self.assertNotIn('calendario.css', html)


class ValidacionEnServidorTests(CitasBase):
    """Aunque alguien cambie el enlace del botón, el servidor revisa la hora."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.ana)

    def assertRechazada(self, respuesta):
        self.assertRedirects(respuesta, self.url_agendar, fetch_redirect_response=False)
        self.assertFalse(Cita.objects.filter(paciente=self.ana).exists())

    def test_hora_que_no_atiende(self):
        self.assertRechazada(self.ver_resumen(hora='15:00'))
        self.assertRechazada(self.confirmar(hora='15:00'))

    def test_dia_que_no_atiende(self):
        self.assertRechazada(self.confirmar(fecha='2026-12-01'))  # martes

    def test_hora_reservada(self):
        crear_cita(self.beto, self.luis, '2026-11-30 09:00')
        self.assertRechazada(self.confirmar(hora='09:00'))
        self.assertEqual(Cita.objects.count(), 1)

    def test_hora_que_ya_paso(self):
        self.assertRechazada(self.confirmar(fecha='2026-11-23', hora='09:00'))

    def test_hora_con_formato_invalido(self):
        self.assertRechazada(self.confirmar(hora='9h'))

    def test_hora_libre_si_se_guarda(self):
        self.confirmar(hora='11:00')
        self.assertTrue(Cita.objects.filter(paciente=self.ana).exists())

    def test_sin_sesion_el_boton_pasa_por_entrar(self):
        self.client.logout()
        respuesta = self.ver_resumen(hora='11:00')
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(respuesta['Location'].startswith(reverse('entrar')))


# ===== Cuadro del mes en el calendario corto del perfil =====
# Hoy (AHORA) es lunes 23 de nov. de 2026, 10:30. Los 28 días van del 23 de
# noviembre al 20 de diciembre. Luis atiende los lunes de 9:00 a 13:00.

class MesesDelCalendarioTests(CitasBase):
    """views.meses_del_calendario: arma la cuadrícula con los datos del servidor."""

    def meses(self):
        from .views import calendario_publico, meses_del_calendario
        return meses_del_calendario(calendario_publico(self.luis))

    def estados(self):
        return {celda['fecha']: celda['estado']
                for mes in self.meses() for semana in mes['semanas'] for celda in semana if celda}

    def test_solo_los_meses_que_tocan_los_28_dias(self):
        self.assertEqual([mes['nombre'] for mes in self.meses()],
                         ['Noviembre 2026', 'Diciembre 2026'])

    def test_semanas_de_lunes_a_domingo(self):
        noviembre = self.meses()[0]['semanas']
        for semana in noviembre:
            self.assertEqual(len(semana), 7)
        # El 1 de noviembre de 2026 es domingo: seis huecos y luego el 1
        self.assertEqual(noviembre[0][:6], [None] * 6)
        self.assertEqual(noviembre[0][6]['numero'], 1)
        # El lunes 23 va en la primera columna
        lunes = [semana[0] for semana in noviembre if semana[0]]
        self.assertIn(date(2026, 11, 23), [celda['fecha'] for celda in lunes])

    def test_estados(self):
        for hora in ('09:00', '10:00', '11:00', '12:00'):
            crear_cita(self.beto, self.luis, f'2026-11-30 {hora}')
        estados = self.estados()
        self.assertEqual(estados[date(2026, 11, 23)], 'libre')       # hoy, quedan 11 y 12
        self.assertEqual(estados[date(2026, 12, 7)], 'libre')
        self.assertEqual(estados[date(2026, 11, 30)], 'lleno')       # todo reservado
        self.assertEqual(estados[date(2026, 11, 24)], 'no-atiende')  # martes
        self.assertEqual(estados[date(2026, 11, 22)], 'fuera')       # ayer
        self.assertEqual(estados[date(2026, 12, 21)], 'fuera')       # día 29
        self.assertEqual(estados[date(2026, 12, 28)], 'fuera')       # lunes, pero lejos

    def test_hoy_sin_horas_que_queden_esta_lleno(self):
        with mock.patch('usuarios.agenda.ahora_local',
                        return_value=en_mexico('2026-11-23 13:30')):
            self.assertEqual(self.estados()[date(2026, 11, 23)], 'lleno')

    def test_sin_horario_no_hay_meses(self):
        HorarioAtencion.objects.all().delete()
        self.assertEqual(self.meses(), [])


class CuadroDelMesEnPerfilTests(CitasBase):
    def setUp(self):
        super().setUp()
        for hora in ('09:00', '10:00', '11:00', '12:00'):
            crear_cita(self.beto, self.luis, f'2026-11-30 {hora}')
        self.url_perfil = reverse('perfil_especialista', args=[self.luis.pk])
        self.html = self.client.get(self.url_perfil).content.decode()
        self.dialogo = self.html.split('<dialog', 1)[1].split('</dialog>', 1)[0]

    def test_el_titulo_con_icono_lleva_a_ver_mas_horarios_sin_javascript(self):
        enlace = re.search(r'<a class="calendario-corto-abrir" href="([^"]+)" data-abrir-mes'
                           r'[^>]*>(.*?)</a>', self.html, re.S)
        self.assertIsNotNone(enlace)
        self.assertEqual(enlace.group(1), self.url_agendar)
        self.assertIn('<svg', enlace.group(2))
        self.assertIn('Horarios del lunes 23', enlace.group(2))

    def test_es_un_dialog_accesible_con_boton_cerrar(self):
        self.assertIn('class="dialogo-mes" data-dialogo-mes aria-labelledby="dialogo-mes-titulo"',
                      self.html)
        self.assertIn('id="dialogo-mes-titulo">Elige un día</h3>', self.dialogo)
        self.assertIn('data-cerrar-mes aria-label="Cerrar"', self.dialogo)
        self.assertNotIn('<dialog open', self.html)  # empieza cerrado
        self.assertEqual(self.html.count('<dialog'), 1)

    def test_dos_meses_con_flechas_y_lunes_a_domingo(self):
        self.assertEqual(self.dialogo.count('data-mes-panel'), 2)
        self.assertIn('data-nombre="Noviembre 2026">', self.dialogo)
        self.assertIn('data-nombre="Diciembre 2026" hidden>', self.dialogo)
        self.assertIn('data-mes-anterior', self.dialogo)
        self.assertIn('data-mes-siguiente', self.dialogo)
        encabezados = re.findall(r'<th scope="col" abbr="([^"]+)">', self.dialogo)
        self.assertEqual(encabezados[:7], ['lunes', 'martes', 'miércoles', 'jueves',
                                           'viernes', 'sábado', 'domingo'])

    def test_solo_los_dias_con_horas_libres_son_botones(self):
        fechas = re.findall(r'<button type="button" class="mes-dia mes-dia-libre" '
                            r'data-fecha="([\d-]+)"', self.dialogo)
        # Lunes dentro de los 28 días, sin el 30 (lleno)
        self.assertEqual(fechas, ['2026-11-23', '2026-12-07', '2026-12-14'])

    def test_los_apagados_no_son_botones_y_dicen_su_estado(self):
        for clase, texto in (('mes-dia-lleno', 'lunes 30 de noviembre, sin horas libres'),
                             ('mes-dia-no-atiende', 'martes 24 de noviembre, no atiende'),
                             ('mes-dia-fuera', 'domingo 22 de noviembre, fuera de los próximos 28 días'),
                             ('mes-dia-fuera', 'lunes 21 de diciembre, fuera de los próximos 28 días')):
            with self.subTest(texto=texto):
                self.assertRegex(self.dialogo,
                                 rf'<span class="mes-dia {clase}" aria-disabled="true">'
                                 rf'<span aria-hidden="true">\d+</span>'
                                 rf'<span class="solo-lector">{texto}</span></span>')
        self.assertNotRegex(self.dialogo, r'<button[^>]*mes-dia-(lleno|no-atiende|fuera)')

    def test_leyenda_con_los_estados(self):
        for texto in ('Libre', 'Elegido', 'Lleno', 'No atiende', 'Fuera de fechas'):
            self.assertIn(f'</span>{texto}</li>', self.dialogo)

    def test_cada_panel_de_dia_lleva_su_fecha(self):
        for fecha in ('2026-11-23', '2026-11-30', '2026-12-07', '2026-12-14'):
            self.assertIn(f'data-dia-panel data-fecha="{fecha}"', self.html)

    def test_sin_horario_no_hay_cuadro(self):
        HorarioAtencion.objects.all().delete()
        html = self.client.get(self.url_perfil).content.decode()
        self.assertNotIn('<dialog', html)
        self.assertNotIn('data-abrir-mes', html)

    def test_no_muestra_datos_de_otras_citas(self):
        for dato in ('Beto', 'Ríos', 'beto@correo-privado.example'):
            self.assertNotIn(dato, self.dialogo)


class CuadroDelMesEnVistaPreviaTests(CitasBase):
    def test_vista_previa_sin_cuadro_ni_enlace(self):
        self.client.force_login(self.luis.usuario)
        html = self.client.get(reverse('vista_previa_perfil')).content.decode()
        self.assertIn('Horarios del lunes 23', html)
        self.assertNotIn('<dialog', html)
        self.assertNotIn('data-abrir-mes', html)


class CuadroDelMesScriptTests(CitasBase):
    """Lo que el navegador hace con el cuadro (revisado en el código de calendario.js)."""

    def setUp(self):
        super().setUp()
        self.js = JS.read_text('utf-8')

    def test_usa_show_modal_para_dejar_el_foco_dentro(self):
        self.assertIn('dialogo.showModal()', self.js)
        # Sin soporte de <dialog> no hace nada: el título sigue siendo un enlace
        self.assertIn("typeof dialogo.showModal !== 'function'", self.js)

    def test_se_cierra_con_la_x_y_tocando_fuera(self):
        self.assertIn("cerrar.addEventListener('click', cerrarCuadro)", self.js)
        self.assertIn('evento.target === dialogo', self.js)

    def test_no_mueve_la_pagina(self):
        self.assertIn('preventScroll: true', self.js)
        self.assertNotIn('scrollIntoView(', self.js)

    def test_no_calcula_disponibilidad_en_el_navegador(self):
        # Solo usa los botones que mandó el servidor; nada de fechas armadas en JS
        self.assertIn("lista('button[data-fecha]', dialogo)", self.js)
        self.assertNotIn('new Date', self.js)

    def test_el_css_del_dialogo_no_tiene_padding(self):
        # Si el <dialog> tuviera padding, tocar su orilla contaría como "fuera"
        self.assertIn('padding: 0', regla_css('.dialogo-mes'))
        self.assertIn('::backdrop', CSS.read_text('utf-8'))
