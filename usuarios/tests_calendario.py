"""Calendario: tarjeta del horario elegido y cuadro del mes (fix/barra-calendario).

Antes era una barra fija al fondo de la pantalla, encima del pie de página.
Ahora es una tarjeta dentro de "Calendario disponible", debajo de la leyenda
(y de "Ver más horarios" en el perfil). Aquí se revisa:
  - dónde va la tarjeta y que ya no sea fija;
  - el texto inicial "Elige un día y una hora" y el botón deshabilitado;
  - el texto del botón: "Agendar cita" o "Reprogramar cita";
  - que el JS no mueva la página al elegir una hora;
  - que el servidor siga revisando la hora elegida (no confiamos en el navegador).
"""
import re
from datetime import date
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.urls import reverse

from .models import Cita, HorarioAtencion
from .tests import CitasBase, ReprogramarBase, crear_cita, en_mexico

CSS = Path(settings.BASE_DIR, 'static', 'css', 'estilos.css')
JS = Path(settings.BASE_DIR, 'static', 'js', 'calendario.js')


def tarjeta_de(html):
    """El HTML de la tarjeta (desde data-barra-cita hasta su </div>)."""
    inicio = html.index('<div class="tarjeta-cita" data-barra-cita')
    return html[inicio:html.index('</div>', inicio) + len('</div>')]


def regla_css(selector):
    """Texto de la regla CSS de un selector exacto (vacío si no existe)."""
    encontrada = re.search(r'(?m)^' + re.escape(selector) + r'\s*\{([^}]*)\}', CSS.read_text('utf-8'))
    return encontrada.group(1) if encontrada else ''


class TarjetaBase(CitasBase):
    """Luis atiende los lunes de 9:00 a 13:00; hoy es lunes 23 de nov., 10:30."""

    def assertTarjetaInicial(self, html, texto_boton):
        tarjeta = tarjeta_de(html)
        # Empieza oculta: sin JavaScript cada hora ya es un enlace normal
        self.assertIn('data-barra-cita hidden', tarjeta)
        self.assertIn('>Elige un día y una hora</p>', tarjeta)
        # Botón deshabilitado: sin href (no se puede tocar) y con aria-disabled
        boton = re.search(r'<a [^>]*data-barra-boton[^>]*>([^<]*)</a>', tarjeta)
        self.assertIsNotNone(boton)
        self.assertEqual(boton.group(1), texto_boton)
        self.assertIn('aria-disabled="true"', boton.group(0))
        self.assertNotIn('href=', boton.group(0))
        self.assertNotIn('Solicitar cita', html)
        return tarjeta


class TarjetaEnAgendarCitaTests(TarjetaBase):
    def setUp(self):
        super().setUp()
        self.html = self.client.get(self.url_agendar).content.decode()

    def test_va_justo_debajo_de_la_leyenda_dentro_del_calendario(self):
        calendario = self.html.split('id="calendario"', 1)[1].split('</section>\n', 1)[0]
        self.assertIn('data-barra-cita', calendario)
        despues_de_leyenda = self.html.split('class="leyenda"', 1)[1]
        # Después de la leyenda lo primero es la tarjeta, antes del primer día
        self.assertLess(despues_de_leyenda.index('data-barra-cita'),
                        despues_de_leyenda.index('class="calendario-seccion"'))
        self.assertEqual(self.html.count('data-barra-cita'), 1)

    def test_texto_inicial_y_boton_agendar_cita_deshabilitado(self):
        tarjeta = self.assertTarjetaInicial(self.html, 'Agendar cita')
        self.assertIn('Cada cita dura una hora', tarjeta)

    def test_ya_no_hay_clase_para_hacer_espacio_a_la_barra_fija(self):
        self.assertNotIn('con-barra-cita', self.html)

    def test_sin_horario_no_hay_tarjeta(self):
        HorarioAtencion.objects.filter(especialista=self.luis.usuario).delete()
        html = self.client.get(self.url_agendar).content.decode()
        self.assertNotIn('data-barra-cita', html)


class TarjetaEnPerfilTests(TarjetaBase):
    def setUp(self):
        super().setUp()
        self.html = self.client.get(
            reverse('perfil_especialista', args=[self.luis.pk])).content.decode()

    def test_va_debajo_de_la_leyenda_y_de_ver_mas_horarios(self):
        seccion = self.html.split('class="calendario-corto"', 1)[1].split('</section>', 1)[0]
        self.assertIn('data-barra-cita', seccion)
        self.assertLess(seccion.index('class="leyenda"'), seccion.index('Ver más horarios'))
        self.assertLess(seccion.index('Ver más horarios'), seccion.index('data-barra-cita'))
        self.assertEqual(self.html.count('data-barra-cita'), 1)

    def test_texto_inicial_y_boton_agendar_cita_deshabilitado(self):
        self.assertTarjetaInicial(self.html, 'Agendar cita')
        self.assertNotIn('con-barra-cita', self.html)


class TarjetaEnReprogramarTests(TarjetaBase, ReprogramarBase):
    def test_paciente_ve_reprogramar_cita(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00', Cita.Estado.CONFIRMADA)
        self.client.force_login(self.ana)
        html = self.client.get(reverse('reprogramar_cita', args=[cita.pk])).content.decode()
        self.assertTarjetaInicial(html, 'Reprogramar cita')

    def test_especialista_ve_reprogramar_cita(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.client.force_login(self.luis.usuario)
        html = self.client.get(
            reverse('reprogramar_cita_especialista', args=[cita.pk])).content.decode()
        self.assertTarjetaInicial(html, 'Reprogramar cita')

    def test_otro_especialista_recibe_404(self):
        cita = crear_cita(self.ana, self.luis, '2026-11-30 09:00')
        self.client.force_login(self.marta.usuario)
        respuesta = self.client.get(reverse('reprogramar_cita_especialista', args=[cita.pk]))
        self.assertEqual(respuesta.status_code, 404)


class EstilosYScriptTests(CitasBase):
    """La tarjeta ya no es fija y elegir una hora no mueve la página."""

    def test_la_tarjeta_no_es_fija_y_tiene_el_estilo_de_la_leyenda(self):
        regla = regla_css('.tarjeta-cita')
        self.assertIn('background: var(--oscuro)', regla)
        self.assertIn('border-radius: var(--radio)', regla)
        self.assertNotIn('position', regla)
        css = CSS.read_text('utf-8')
        self.assertNotIn('.barra-cita', css)
        self.assertNotIn('con-barra-cita', css)

    def test_el_texto_reserva_su_alto_para_que_nada_se_mueva(self):
        self.assertIn('min-height', regla_css('.tarjeta-cita-texto'))

    def test_el_script_no_usa_scroll_into_view(self):
        # scrollIntoView movía la página hacia arriba al elegir una hora
        self.assertNotIn('scrollIntoView(', JS.read_text('utf-8'))

    def test_al_elegir_quita_el_estado_deshabilitado(self):
        codigo = JS.read_text('utf-8')
        self.assertIn("botonBarra.removeAttribute('aria-disabled')", codigo)
        self.assertIn('botonBarra.href = enlace.href', codigo)
        self.assertIn('evento.preventDefault(); // no sale de la página', codigo)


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
