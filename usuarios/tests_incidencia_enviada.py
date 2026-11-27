"""Confirmación "Gracias, recibimos tu reporte" y seguimiento de reportes."""
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from .models import Incidencia
from .tests_ayuda import AyudaBase, crear_incidencia, crear_usuario


class ConfirmacionTests(AyudaBase):
    def enviar(self, **extra):
        return self.client.post(
            reverse('reportar_incidencia', args=['fallo']),
            {'descripcion': 'Se traba la pantalla.', 'correo_contacto': 'ana@example.com'},
            REMOTE_ADDR='10.0.0.1', **extra)

    def test_despues_de_enviar_redirige_a_la_confirmacion(self):
        self.assertRedirects(self.enviar(), reverse('incidencia_enviada'))

    def test_muestra_agradecimiento_y_folio(self):
        self.enviar()
        incidencia = Incidencia.objects.get()
        html = self.client.get(reverse('incidencia_enviada')).content.decode()
        self.assertIn('Gracias, recibimos tu reporte', html)
        self.assertIn('menos de 48 horas', html)
        self.assertIn(incidencia.folio, html)
        self.assertIn(reverse('seguimiento_reporte'), html)

    def test_con_sesion_el_boton_lleva_a_mis_reportes(self):
        self.client.force_login(crear_usuario('ana'))
        self.enviar()
        html = self.client.get(reverse('incidencia_enviada')).content.decode()
        self.assertIn(reverse('mis_reportes'), html)

    def test_entrar_directo_redirige_a_ayuda(self):
        self.assertRedirects(self.client.get(reverse('incidencia_enviada')), reverse('ayuda'))

    def test_el_folio_de_otro_usuario_nunca_se_muestra(self):
        ajena = crear_incidencia(correo_contacto='otra@example.com')
        # Otra persona no puede forzar el folio: no viaja en la dirección
        respuesta = self.client.get(reverse('incidencia_enviada') + f'?folio={ajena.folio}')
        self.assertRedirects(respuesta, reverse('ayuda'))
        # Y su propia confirmación muestra solo su folio
        self.enviar()
        propia = Incidencia.objects.exclude(pk=ajena.pk).get()
        html = self.client.get(reverse('incidencia_enviada')).content.decode()
        self.assertIn(propia.folio, html)
        self.assertNotIn(ajena.folio, html)


class MisReportesTests(AyudaBase):
    def setUp(self):
        super().setUp()
        self.ana = crear_usuario('ana')
        self.beto = crear_usuario('beto')
        self.de_ana = crear_incidencia(reportante=self.ana, nota='[x] soporte1: nota interna')
        self.de_beto = crear_incidencia(reportante=self.beto)
        self.url = reverse('mis_reportes')

    def test_sin_sesion_va_a_entrar_y_regresa(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse('entrar'), respuesta.url)
        self.assertIn('next=', respuesta.url)

    def test_solo_muestra_los_reportes_propios(self):
        self.client.force_login(self.ana)
        html = self.client.get(self.url).content.decode()
        self.assertIn(self.de_ana.folio, html)
        self.assertNotIn(self.de_beto.folio, html)

    def test_muestra_estado_con_texto_y_no_las_notas_internas(self):
        self.client.force_login(self.ana)
        html = self.client.get(self.url).content.decode()
        self.assertIn('Abierta', html)
        self.assertNotIn('nota interna', html)
        self.assertNotIn('La página se queda en blanco.', html)

    def test_sin_reportes_muestra_aviso(self):
        self.client.force_login(crear_usuario('carla'))
        self.assertContains(self.client.get(self.url), 'Todavía no has enviado reportes')

    def test_el_menu_de_ayuda_enlaza_al_seguimiento(self):
        self.assertContains(self.client.get(reverse('ayuda')), reverse('seguimiento_reporte'))
        self.client.force_login(self.ana)
        self.assertContains(self.client.get(reverse('ayuda')), self.url)


class SeguimientoPublicoTests(AyudaBase):
    def setUp(self):
        super().setUp()
        self.incidencia = crear_incidencia(
            correo_contacto='ana@example.com', nota='[x] soporte1: nota interna')
        self.url = reverse('seguimiento_reporte')

    def consultar(self, folio=None, correo='ana@example.com', ip='10.0.0.1'):
        return self.client.post(
            self.url, {'folio': folio or self.incidencia.folio, 'correo': correo},
            REMOTE_ADDR=ip)

    def test_sin_sesion_muestra_el_formulario(self):
        self.assertContains(self.client.get(self.url), 'Consultar')

    def test_folio_y_correo_correctos_muestran_el_estado(self):
        respuesta = self.consultar()
        self.assertContains(respuesta, self.incidencia.folio)
        self.assertContains(respuesta, 'Abierta')
        self.assertNotContains(respuesta, 'nota interna')
        self.assertNotContains(respuesta, self.incidencia.descripcion)

    def test_ignora_mayusculas_y_espacios(self):
        respuesta = self.consultar(folio=f' {self.incidencia.folio.lower()} ', correo='ANA@example.com')
        self.assertContains(respuesta, 'Abierta')

    def test_correo_equivocado_y_folio_inexistente_dan_el_mismo_aviso(self):
        malo_correo = self.consultar(correo='otra@example.com')
        malo_folio = self.consultar(folio='INC-2026-999999')
        for respuesta in (malo_correo, malo_folio):
            self.assertEqual(respuesta.status_code, 404)
            self.assertContains(respuesta, 'No encontramos un reporte', status_code=404)
            self.assertNotContains(respuesta, 'Abierta', status_code=404)

    def test_limite_de_cinco_consultas_por_hora_por_ip(self):
        for _ in range(5):
            self.assertEqual(self.consultar(correo='otra@example.com').status_code, 404)
        sexta = self.consultar()  # aunque ahora sea correcta
        self.assertEqual(sexta.status_code, 429)
        self.assertNotContains(sexta, self.incidencia.descripcion, status_code=429)
        cache.clear()
        self.assertEqual(self.consultar(ip='10.0.0.2').status_code, 200)

    def test_exige_token_csrf(self):
        from django.test import Client
        cliente = Client(enforce_csrf_checks=True)
        respuesta = cliente.post(self.url, {'folio': self.incidencia.folio,
                                            'correo': 'ana@example.com'})
        self.assertEqual(respuesta.status_code, 403)
