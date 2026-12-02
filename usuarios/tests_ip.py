from django.test import RequestFactory, SimpleTestCase, override_settings

from .ip import obtener_ip


class ObtenerIpTests(SimpleTestCase):
    """cloudflared corre en la misma computadora: sus conexiones llegan de 127.0.0.1."""

    def pedir(self, remota='127.0.0.1', **extra):
        return RequestFactory().get('/', REMOTE_ADDR=remota, **extra)

    @override_settings(DETRAS_DE_CLOUDFLARE=False)
    def test_sin_cloudflare_ignora_el_encabezado(self):
        peticion = self.pedir(HTTP_CF_CONNECTING_IP='203.0.113.7')
        self.assertEqual(obtener_ip(peticion), '127.0.0.1')

    @override_settings(DETRAS_DE_CLOUDFLARE=True)
    def test_con_cloudflare_usa_el_encabezado(self):
        peticion = self.pedir(HTTP_CF_CONNECTING_IP='203.0.113.7')
        self.assertEqual(obtener_ip(peticion), '203.0.113.7')
        peticion = self.pedir('::1', HTTP_CF_CONNECTING_IP='2001:db8::5')
        self.assertEqual(obtener_ip(peticion), '2001:db8::5')

    @override_settings(DETRAS_DE_CLOUDFLARE=True)
    def test_encabezado_invalido_o_ausente_usa_la_conexion(self):
        self.assertEqual(obtener_ip(self.pedir(HTTP_CF_CONNECTING_IP='basura')), '127.0.0.1')
        self.assertEqual(obtener_ip(self.pedir(HTTP_CF_CONNECTING_IP='1.2.3.4, 5.6.7.8')),
                         '127.0.0.1')
        self.assertEqual(obtener_ip(self.pedir()), '127.0.0.1')

    @override_settings(DETRAS_DE_CLOUDFLARE=True)
    def test_con_cloudflare_quien_llega_directo_por_la_red_no_cambia_su_ip(self):
        """Si alguien se conecta sin pasar por cloudflared, su encabezado no vale."""
        peticion = self.pedir('172.16.0.1', HTTP_CF_CONNECTING_IP='203.0.113.7')
        self.assertEqual(obtener_ip(peticion), '172.16.0.1')
