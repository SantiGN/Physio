"""Pruebas del buscador: búsqueda por texto y lugar, sugerencias, filtros y sin resultados."""
import re

from django.test import TestCase
from django.urls import reverse

from .models import PerfilEspecialista
from .tests import crear_especialista


class BuscadorBase(TestCase):
    def setUp(self):
        self.url = reverse('buscar_especialistas')
        self.onco = crear_especialista(
            'onco', 'Rosa', 'Luna', 'Fisioterapia oncológica y cuidados paliativos',
            ciudad='Ciudad de México', estado='Ciudad de México', municipio='Coyoacán')
        self.gdl = crear_especialista(
            'gdl', 'Luis', 'Pérez', 'Fisioterapia deportiva',
            ciudad='Guadalajara', estado='Jalisco', municipio='Zapopan')
        self.pendiente = crear_especialista(
            'pend', 'Pedro', 'Pendiente', 'Fisioterapia deportiva',
            ciudad='Mérida', estado='Yucatán', municipio='Progreso',
            verificacion=PerfilEspecialista.Verificacion.PENDIENTE)

    def nombres(self, **parametros):
        respuesta = self.client.get(self.url, parametros)
        return [p.usuario.get_full_name() for p in respuesta.context['pagina'].object_list]


class BusquedaDeTextoTests(BuscadorBase):
    def test_busca_por_lugar(self):
        for texto, esperado in (('Jalisco', ['Luis Pérez']), ('guadalajara', ['Luis Pérez']),
                                ('Zapopan', ['Luis Pérez']), ('Coyoacán', ['Rosa Luna'])):
            with self.subTest(texto=texto):
                self.assertEqual(self.nombres(q=texto), esperado)

    def test_sin_acentos_ni_mayusculas(self):
        self.assertEqual(self.nombres(q='ciudad de mexico'), ['Rosa Luna'])
        self.assertEqual(self.nombres(q='CIUDAD DE MÉXICO'), ['Rosa Luna'])
        self.assertEqual(self.nombres(q='coyoacan'), ['Rosa Luna'])
        self.assertEqual(self.nombres(q='perez'), ['Luis Pérez'])

    def test_oncologia_encuentra_oncologica(self):
        self.assertEqual(self.nombres(q='oncologia'), ['Rosa Luna'])
        self.assertEqual(self.nombres(q='ONCOLÓGICA'), ['Rosa Luna'])

    def test_cdmx_es_ciudad_de_mexico(self):
        self.assertEqual(self.nombres(q='CDMX'), ['Rosa Luna'])
        self.assertEqual(self.nombres(q='cdmx oncologia'), ['Rosa Luna'])
        self.assertEqual(self.nombres(q='cdmx deportiva'), [])

    def test_no_verificado_no_aparece(self):
        for texto in ('Pedro', 'Yucatán', 'Progreso', 'Mérida'):
            with self.subTest(texto=texto):
                self.assertEqual(self.nombres(q=texto), [])

    def test_filtro_de_especialidad(self):
        self.assertEqual(self.nombres(especialidad='Fisioterapia deportiva'), ['Luis Pérez'])
        # un valor inventado se ignora
        self.assertEqual(len(self.nombres(especialidad='no existe')), 2)


class SugerenciasTests(BuscadorBase):
    def html(self):
        return self.client.get(reverse('inicio')).content.decode()

    def test_tres_grupos_con_titulo(self):
        html = self.html()
        for titulo in ('Especialidades', 'Especialistas', 'Lugares'):
            self.assertRegex(html, rf'data-encabezado>{titulo}</div>')

    def test_lugares_son_estados_y_municipios_de_verificados(self):
        html = self.html()
        lugares = re.findall(r'data-grupo="lugar" data-buscar="([^"]*)"', html)
        self.assertCountEqual(lugares, ['Ciudad de México', 'Coyoacán', 'Jalisco', 'Zapopan'])
        self.assertNotIn('Yucatán', html)
        self.assertNotIn('Progreso', html)

    def test_solo_nombres_de_verificados_y_ningun_dato_personal(self):
        html = self.html()
        self.assertIn('Rosa Luna', html)
        self.assertNotIn('Pedro Pendiente', html)
        self.assertNotIn('correo-privado', html)
        self.assertNotIn('55 9876 5432', html)

    def test_cada_lugar_aplica_su_filtro(self):
        html = self.html()
        self.assertIn('data-estado="Jalisco" data-ciudad="Guadalajara" data-municipio="Zapopan"', html)
        self.assertIn('data-estado="Jalisco" data-ciudad="" data-municipio=""', html)

    def test_el_script_limita_a_2_letras_y_5_por_grupo(self):
        from django.contrib.staticfiles import finders
        with open(finders.find('js/sugerencias.js'), encoding='utf-8') as archivo:
            codigo = archivo.read()
        self.assertIn('MAX_POR_GRUPO = 5', codigo)
        self.assertIn('MIN_LETRAS = 2', codigo)


class FiltrosYSinResultadosTests(BuscadorBase):
    def test_boton_filtros_con_icono_y_panel(self):
        html = self.client.get(self.url).content.decode()
        self.assertIn('data-filtros-boton', html)
        self.assertIn('aria-controls="panel-filtros"', html)
        self.assertIn('id="panel-filtros"', html)
        for campo in ('id_especialidad', 'id_estado', 'id_ciudad', 'id_municipio'):
            self.assertIn(f'id="{campo}"', html)
        self.assertIn('js/filtros.js', html)

    def test_cuenta_filtros_activos_y_enlace_quitar(self):
        respuesta = self.client.get(self.url, {'estado': 'Jalisco', 'ciudad': 'Guadalajara'})
        self.assertEqual(respuesta.context['filtros_activos'], 2)
        self.assertContains(respuesta, '2 filtros activos.')
        self.assertContains(respuesta, f'href="{self.url}">Quitar filtros')
        self.assertEqual(self.client.get(self.url).context['filtros_activos'], 0)

    def test_sin_resultados_muestra_pantalla_de_error(self):
        respuesta = self.client.get(self.url, {'q': 'zzzz'})
        self.assertContains(respuesta, 'No encontramos especialistas para')
        self.assertContains(respuesta, 'zzzz')
        self.assertContains(respuesta, 'Quitar filtros')
        self.assertNotContains(respuesta, 'Buscar en todo el estado')

    def test_buscar_en_todo_el_estado_si_habia_municipio(self):
        respuesta = self.client.get(self.url, {
            'estado': 'Jalisco', 'ciudad': 'Guadalajara', 'municipio': 'Zapopan',
            'q': 'oncologia'})
        self.assertContains(respuesta, 'No encontramos especialistas para')
        self.assertContains(respuesta, 'Buscar en todo el estado')
        enlace = respuesta.context['url_todo_el_estado']
        self.assertNotIn('municipio', enlace)
        self.assertNotIn('ciudad', enlace)
        self.assertIn('estado=Jalisco', enlace)
