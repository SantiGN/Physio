from django.test import RequestFactory, SimpleTestCase, override_settings

from .ip import obtener_ip


class ObtenerIpTests(SimpleTestCase):
    def pedir(self, **extra):
        return RequestFactory().get('/', REMOTE_ADDR='172.16.0.1', **extra)

    @override_settings(DETRAS_DE_CLOUDFLARE=False)
    def test_sin_cloudflare_ignora_el_encabezado(self):
        peticion = self.pedir(HTTP_CF_CONNECTING_IP='203.0.113.7')
        self.assertEqual(obtener_ip(peticion), '172.16.0.1')

    @override_settings(DETRAS_DE_CLOUDFLARE=True)
    def test_con_cloudflare_usa_el_encabezado(self):
        peticion = self.pedir(HTTP_CF_CONNECTING_IP='203.0.113.7')
        self.assertEqual(obtener_ip(peticion), '203.0.113.7')

    @override_settings(DETRAS_DE_CLOUDFLARE=True)
    def test_encabezado_invalido_o_ausente_usa_la_conexion(self):
        self.assertEqual(obtener_ip(self.pedir(HTTP_CF_CONNECTING_IP='basura')), '172.16.0.1')
        self.assertEqual(obtener_ip(self.pedir()), '172.16.0.1')
