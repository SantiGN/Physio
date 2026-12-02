"""Pruebas de Ayuda (menú, Olvidé mi usuario, incidencias) y del panel de Soporte.

Están en su propio archivo para no chocar con usuarios/tests.py.
Ejecutar solo estas:  python manage.py test usuarios.tests_ayuda --noinput
"""
import io
import os
import re
import shutil
import tempfile

from django.contrib.auth.models import Permission
from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .models import ImagenIncidencia, Incidencia, PerfilEspecialista, SolicitudVerificacion, Usuario
from .tests import limites_fijos
from .tests_admin import codigo_negado

CONTRASENA = 'Fisio-2026-segura'


def crear_usuario(nombre, rol=Usuario.Rol.PACIENTE, **extra):
    return Usuario.objects.create_user(
        nombre, f'{nombre}@example.com', CONTRASENA, rol=rol, **extra)


def crear_admin(nombre='jefa'):
    return crear_usuario(nombre, Usuario.Rol.ADMIN, is_staff=True, is_superuser=True)


def imagen(formato='JPEG', nombre='foto.jpg', con_gps=False):
    """Imagen real de 20x20 en memoria. con_gps=True le pone EXIF con ubicación."""
    salida = io.BytesIO()
    opciones = {}
    if con_gps:
        exif = Image.Exif()
        exif[0x010F] = 'CelularDePrueba'
        exif.get_ifd(0x8825)[1] = 'N'
        opciones['exif'] = exif
    Image.new('RGB', (20, 20), (52, 81, 117)).save(salida, formato, **opciones)
    tipo = 'image/png' if formato == 'PNG' else 'image/jpeg'
    return SimpleUploadedFile(nombre, salida.getvalue(), content_type=tipo)


def crear_incidencia(**datos):
    datos.setdefault('correo_contacto', 'alguien@example.com')
    datos.setdefault('tipo', Incidencia.Tipo.FALLO)
    datos.setdefault('descripcion', 'La página se queda en blanco.')
    return Incidencia.objects.create(**datos)


@limites_fijos  # límites de Ayuda y Recuperar con sus valores por defecto, no los del .env
class AyudaBase(TestCase):
    """Carpeta privada temporal (no la del proyecto) y caché limpia en cada prueba."""

    @classmethod
    def setUpClass(cls):
        cls.carpeta = tempfile.mkdtemp(prefix='physio-ayuda-')
        cls._ajuste = override_settings(DOCUMENTOS_PRIVADOS_ROOT=cls.carpeta)
        cls._ajuste.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._ajuste.disable()
        shutil.rmtree(cls.carpeta, ignore_errors=True)

    def setUp(self):
        cache.clear()  # el límite por hora usa la caché
        self.addCleanup(cache.clear)

    def tearDown(self):
        super().tearDown()
        shutil.rmtree(os.path.join(self.carpeta, 'incidencias'), ignore_errors=True)

    def archivos_guardados(self):
        carpeta = os.path.join(self.carpeta, 'incidencias')
        return sorted(os.listdir(carpeta)) if os.path.isdir(carpeta) else []


# ===== Menú de Ayuda =====

class MenuAyudaTests(AyudaBase):
    def test_es_publico_y_tiene_las_cinco_opciones(self):
        respuesta = self.client.get(reverse('ayuda'))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, '¿Con qué necesitas ayuda?')
        opciones = {
            'Olvidé mi contraseña': reverse('recuperar_contrasena') + '?desde=ayuda',
            'Olvidé mi usuario': reverse('olvide_usuario'),
            'No puedo iniciar sesión': reverse('reportar_incidencia', args=['no-puedo-entrar']),
            'Reportar un fallo': reverse('reportar_incidencia', args=['fallo']),
            'Otro': reverse('reportar_incidencia', args=['otro']),
        }
        html = respuesta.content.decode()
        for texto, url in opciones.items():
            with self.subTest(opcion=texto):
                self.assertRegex(html, rf'href="{re.escape(url)}">\s*<span>{texto}</span>')
        self.assertNotContains(respuesta, 'Próximamente')
        self.assertNotContains(respuesta, 'Reportar usuario')  # queda para otra rama

    def test_regresar_lleva_al_inicio_y_carga_el_aviso_de_sesion(self):
        self.client.force_login(crear_usuario('ana'))
        respuesta = self.client.get(reverse('ayuda'))
        self.assertContains(respuesta, f'class="boton-regresar" href="{reverse("inicio")}"')
        self.assertContains(respuesta, 'js/sesion.js')  # extiende base.html
        self.assertContains(respuesta, 'css/ayuda.css')


# ===== Botón "Regresar" de las pantallas a las que se llega desde Ayuda =====

class RegresarDesdeAyudaTests(AyudaBase):
    """"Regresar" vuelve a la pantalla de origen. En "Restablecer tu contraseña"
    el origen viene en ?desde= y solo se aceptan 'ayuda' y 'entrar'."""

    url_recuperar = reverse('recuperar_contrasena')

    def regresar(self, respuesta):
        """A dónde lleva el botón Regresar de la página."""
        encontrado = re.search(r'class="boton-regresar" href="([^"]*)"', respuesta.content.decode())
        self.assertIsNotNone(encontrado, 'La página no tiene botón Regresar')
        return encontrado.group(1)

    def test_recuperar_desde_ayuda_regresa_a_ayuda(self):
        respuesta = self.client.get(self.url_recuperar, {'desde': 'ayuda'})
        self.assertEqual(self.regresar(respuesta), reverse('ayuda'))

    def test_recuperar_desde_entrar_regresa_a_entrar(self):
        respuesta = self.client.get(self.url_recuperar, {'desde': 'entrar'})
        self.assertEqual(self.regresar(respuesta), reverse('entrar'))

    def test_recuperar_sin_desde_o_con_otro_valor_regresa_a_entrar(self):
        for valor in (None, '', 'inicio', 'AYUDA', 'https://malo.example.com', '//malo.example.com',
                      '/ayuda/', 'javascript:alert(1)', '"><script>'):
            with self.subTest(desde=valor):
                datos = {} if valor is None else {'desde': valor}
                respuesta = self.client.get(self.url_recuperar, datos)
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(self.regresar(respuesta), reverse('entrar'))
                self.assertNotContains(respuesta, 'malo.example.com')
                self.assertNotContains(respuesta, '<script>')

    def test_recuperar_con_errores_conserva_el_origen(self):
        # El formulario se envía a la misma dirección (con ?desde=ayuda)
        respuesta = self.client.post(f'{self.url_recuperar}?desde=ayuda', {'email': 'no-es-correo'})
        self.assertEqual(self.regresar(respuesta), reverse('ayuda'))
        self.assertNotRegex(respuesta.content.decode(), r'<form[^>]*action=')

    def test_revisa_tu_correo_conserva_el_origen(self):
        enviado = reverse('recuperar_enviado')
        for desde in ('ayuda', 'entrar'):
            with self.subTest(desde=desde):
                cache.clear()
                respuesta = self.client.post(f'{self.url_recuperar}?desde={desde}',
                                             {'email': 'alguien@example.com'})
                self.assertRedirects(respuesta, f'{enviado}?desde={desde}')
                # "Revisa tu correo" -> Restablecer (con el origen) -> pantalla de origen
                regreso = self.regresar(self.client.get(respuesta.url))
                self.assertEqual(regreso, f'{self.url_recuperar}?desde={desde}')
                self.assertEqual(self.regresar(self.client.get(regreso)), reverse(desde))

    def test_el_limite_de_recuperar_sigue_funcionando_con_origen(self):
        url = f'{self.url_recuperar}?desde=ayuda'
        for _ in range(5):
            self.client.post(url, {'email': 'alguien@example.com'})
        respuesta = self.client.post(url, {'email': 'alguien@example.com'})
        self.assertContains(respuesta, 'demasiadas solicitudes', status_code=429)
        self.assertEqual(self.regresar(respuesta), reverse('ayuda'))

    def test_revisa_tu_correo_sin_origen_valido_regresa_hacia_entrar(self):
        enviado = reverse('recuperar_enviado')
        for valor in (None, 'inicio', 'https://malo.example.com'):
            with self.subTest(desde=valor):
                cache.clear()
                url = self.url_recuperar if valor is None else f'{self.url_recuperar}?desde={valor}'
                respuesta = self.client.post(url, {'email': 'alguien@example.com'})
                self.assertRedirects(respuesta, enviado)  # el valor inválido no se copia
        for valor in (None, 'inicio', '//malo.example.com', '"><script>'):
            with self.subTest(pagina='enviado', desde=valor):
                datos = {} if valor is None else {'desde': valor}
                respuesta = self.client.get(enviado, datos)
                self.assertEqual(self.regresar(respuesta), f'{self.url_recuperar}?desde=entrar')
                self.assertNotContains(respuesta, 'malo.example.com')
                self.assertNotContains(respuesta, '<script>')

    def test_los_enlaces_mandan_su_origen(self):
        self.assertContains(self.client.get(reverse('ayuda')),
                            f'href="{self.url_recuperar}?desde=ayuda"')
        self.assertContains(self.client.get(reverse('entrar')),
                            f'href="{self.url_recuperar}?desde=entrar"')

    def test_olvide_usuario_y_formulario_de_incidencia_regresan_a_ayuda(self):
        paginas = [reverse('olvide_usuario'), reverse('olvide_usuario_enviado')]
        paginas += [reverse('reportar_incidencia', args=[c])
                    for c in ('olvide-usuario', 'no-puedo-entrar', 'fallo', 'otro')]
        for url in paginas:
            with self.subTest(url=url):
                self.assertEqual(self.regresar(self.client.get(url)), reverse('ayuda'))
        # También con errores (POST que vuelve a mostrar el formulario)
        con_errores = [
            self.client.post(reverse('olvide_usuario'), {'email': ''}),
            self.client.post(reverse('reportar_incidencia', args=['fallo']), {'descripcion': ''}),
        ]
        for respuesta in con_errores:
            with self.subTest(url=respuesta.request['PATH_INFO']):
                self.assertEqual(respuesta.status_code, 400)
                self.assertEqual(self.regresar(respuesta), reverse('ayuda'))


# ===== Formulario de incidencia =====

class ReportarIncidenciaTests(AyudaBase):
    def url(self, categoria='fallo'):
        return reverse('reportar_incidencia', args=[categoria])

    def enviar(self, categoria='fallo', ip='10.0.0.1', **datos):
        datos.setdefault('descripcion', 'Al guardar mi horario aparece un error.')
        datos.setdefault('correo_contacto', 'alguien@example.com')
        return self.client.post(self.url(categoria), datos, REMOTE_ADDR=ip)

    def test_cada_categoria_muestra_su_formulario(self):
        for categoria, texto in (('fallo', 'Fallo de la aplicación'), ('otro', 'Otro'),
                                 ('no-puedo-entrar', 'No puedo iniciar sesión'),
                                 ('olvide-usuario', 'Olvidé mi usuario')):
            with self.subTest(categoria=categoria):
                respuesta = self.client.get(self.url(categoria))
                self.assertContains(respuesta, f'Categoría: {texto}')
                self.assertContains(respuesta, 'enctype="multipart/form-data"')
                self.assertContains(respuesta, 'maxlength="500"')
                self.assertContains(respuesta, '0</span> / 500')
                self.assertContains(respuesta, 'No incluyas tu contraseña ni datos médicos.')

    def test_categoria_desconocida_da_404(self):
        self.assertEqual(self.client.get(self.url('reporte-usuario')).status_code, 404)
        self.assertEqual(self.enviar('cualquiera').status_code, 404)
        self.assertFalse(Incidencia.objects.exists())

    def test_sin_sesion_guarda_la_incidencia_y_muestra_el_folio(self):
        respuesta = self.enviar()
        # fetch_redirect_response=False: si no, la prueba abriría la confirmación aquí
        self.assertRedirects(respuesta, reverse('incidencia_enviada'),
                             fetch_redirect_response=False)
        incidencia = Incidencia.objects.get()
        self.assertRegex(incidencia.folio, r'^INC-\d{4}-\d{6}$')
        self.assertEqual(incidencia.folio[-6:], f'{incidencia.pk:06d}')
        self.assertEqual(incidencia.tipo, Incidencia.Tipo.FALLO)
        self.assertEqual(incidencia.estado, Incidencia.Estado.ABIERTA)
        self.assertIsNone(incidencia.reportante)
        self.assertIsNone(incidencia.atendida_por)
        self.assertIsNone(incidencia.fecha_cierre)
        self.assertEqual(incidencia.correo_contacto, 'alguien@example.com')

        confirmacion = self.client.get(reverse('incidencia_enviada'))
        self.assertContains(confirmacion, incidencia.folio)
        # Se muestra una sola vez: al volver, ya no hay folio y regresa al menú
        self.assertRedirects(self.client.get(reverse('incidencia_enviada')), reverse('ayuda'))

    def test_tipos_segun_la_opcion_del_menu(self):
        esperado = {'olvide-usuario': 'cuenta', 'no-puedo-entrar': 'cuenta',
                    'fallo': 'fallo', 'otro': 'otro'}
        for categoria, tipo in esperado.items():
            with self.subTest(categoria=categoria):
                self.enviar(categoria)
                self.assertEqual(Incidencia.objects.latest('pk').tipo, tipo)

    def test_sin_sesion_el_correo_es_obligatorio(self):
        respuesta = self.enviar(correo_contacto='')
        self.assertContains(respuesta, 'Escribe un correo para poder responderte.', status_code=400)
        self.assertContains(self.enviar(correo_contacto='no-es-correo'), 'correo', status_code=400)
        self.assertFalse(Incidencia.objects.exists())

    def test_con_sesion_se_guarda_quien_reporta_y_su_correo(self):
        ana = crear_usuario('ana')
        self.client.force_login(ana)
        self.assertContains(self.client.get(self.url()), 'value="ana@example.com"')
        self.enviar(correo_contacto='')
        incidencia = Incidencia.objects.get()
        self.assertEqual(incidencia.reportante, ana)
        self.assertEqual(incidencia.correo_contacto, 'ana@example.com')

    def test_descripcion_obligatoria_y_maximo_500(self):
        self.assertContains(self.enviar(descripcion='   '), 'Cuéntanos qué pasó.', status_code=400)
        self.assertEqual(self.enviar(descripcion='x' * 501).status_code, 400)
        self.assertFalse(Incidencia.objects.exists())
        self.assertRedirects(self.enviar(descripcion='x' * 500), reverse('incidencia_enviada'))

    def test_no_se_pueden_mandar_otros_campos(self):
        soporte = crear_usuario('sop', Usuario.Rol.SOPORTE)
        self.enviar(estado='resuelta', folio='INC-0000-999999', atendida_por=soporte.pk,
                    tipo='reporte_usuario', usuario_reportado=soporte.pk, reportante=soporte.pk,
                    nota='hackeado')
        incidencia = Incidencia.objects.get()
        self.assertEqual(incidencia.estado, Incidencia.Estado.ABIERTA)
        self.assertEqual(incidencia.tipo, Incidencia.Tipo.FALLO)
        self.assertNotEqual(incidencia.folio, 'INC-0000-999999')
        self.assertIsNone(incidencia.atendida_por)
        self.assertIsNone(incidencia.usuario_reportado)
        self.assertIsNone(incidencia.reportante)
        self.assertEqual(incidencia.nota, '')

    # --- Imágenes ---

    def test_hasta_tres_imagenes_en_la_carpeta_privada_con_nombre_aleatorio(self):
        respuesta = self.enviar(imagenes=[imagen(nombre='mi-cara.jpg', con_gps=True),
                                          imagen('PNG', 'captura.png'), imagen()])
        self.assertRedirects(respuesta, reverse('incidencia_enviada'))
        imagenes = Incidencia.objects.get().imagenes.all()
        self.assertEqual(len(imagenes), 3)
        for guardada in imagenes:
            self.assertRegex(guardada.archivo.name, r'^incidencias/[0-9a-f]{32}\.(jpg|png)$')
            self.assertNotIn('mi-cara', guardada.archivo.name)
        self.assertEqual(len(self.archivos_guardados()), 3)
        # La foto se re-guardó sin metadatos (EXIF con GPS). En el disco está cifrada:
        # se abre con el almacén, que la descifra en memoria.
        archivo = imagenes[0].archivo
        with Image.open(archivo.storage.open(archivo.name)) as abierta:
            self.assertFalse(abierta.getexif())

    def test_cuatro_imagenes_se_rechazan(self):
        respuesta = self.enviar(imagenes=[imagen() for _ in range(4)])
        self.assertContains(respuesta, 'Puedes adjuntar hasta 3 fotos.', status_code=400)
        self.assertFalse(Incidencia.objects.exists())
        self.assertEqual(self.archivos_guardados(), [])

    def test_archivo_que_no_es_jpg_ni_png_se_rechaza(self):
        falsos = [
            SimpleUploadedFile('virus.jpg', b'esto no es una imagen', content_type='image/jpeg'),
            SimpleUploadedFile('doc.png', b'%PDF-1.4\n%%EOF', content_type='image/png'),
        ]
        gif = io.BytesIO()
        Image.new('RGB', (5, 5)).save(gif, 'GIF')
        falsos.append(SimpleUploadedFile('anim.gif', gif.getvalue(), content_type='image/gif'))
        for falso in falsos:
            with self.subTest(archivo=falso.name):
                self.assertEqual(self.enviar(imagenes=[falso]).status_code, 400)
        self.assertFalse(Incidencia.objects.exists())

    def test_imagen_de_mas_de_5_mb_se_rechaza(self):
        grande = SimpleUploadedFile('grande.jpg', b'0' * (5 * 1024 * 1024 + 1),
                                    content_type='image/jpeg')
        self.assertContains(self.enviar(imagenes=[grande]), 'pesa más de 5 MB', status_code=400)
        self.assertFalse(Incidencia.objects.exists())

    def test_al_borrar_la_incidencia_se_borran_sus_imagenes_del_disco(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.enviar(imagenes=[imagen(), imagen()])
        self.assertEqual(len(self.archivos_guardados()), 2)
        with self.captureOnCommitCallbacks(execute=True):
            Incidencia.objects.get().delete()
        self.assertEqual(self.archivos_guardados(), [])

    # --- Límite de envíos ---

    def test_cinco_envios_por_hora_por_ip_y_el_sexto_no(self):
        for _ in range(5):
            self.assertRedirects(self.enviar(), reverse('incidencia_enviada'))
        respuesta = self.enviar(descripcion='Sexto intento')
        self.assertContains(respuesta, 'Hiciste demasiados envíos', status_code=429)
        self.assertContains(respuesta, 'Sexto intento', status_code=429)  # no pierde lo escrito
        self.assertEqual(Incidencia.objects.count(), 5)
        # Otra IP sí puede
        self.assertRedirects(self.enviar(ip='10.0.0.2'), reverse('incidencia_enviada'))

    def test_los_envios_con_errores_tambien_cuentan(self):
        for _ in range(5):
            self.enviar(descripcion='')
        self.assertEqual(self.enviar().status_code, 429)
        self.assertFalse(Incidencia.objects.exists())


# ===== Olvidé mi usuario =====

class OlvideUsuarioTests(AyudaBase):
    url = reverse('olvide_usuario')
    MENSAJE = 'Si el correo está registrado, te enviamos tu usuario.'

    def pedir(self, correo, ip='10.0.0.1'):
        return self.client.post(self.url, {'email': correo}, REMOTE_ADDR=ip)

    def test_es_publico(self):
        self.assertContains(self.client.get(self.url), 'Recuperar tu usuario')

    def test_correo_registrado_recibe_su_usuario(self):
        crear_usuario('ana_lopez')
        self.assertRedirects(self.pedir('ANA_LOPEZ@example.com'), reverse('olvide_usuario_enviado'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['ana_lopez@example.com'])
        self.assertIn('ana_lopez', mail.outbox[0].body)
        self.assertNotIn(CONTRASENA, mail.outbox[0].body)

    def test_mismo_mensaje_exista_o_no_la_cuenta(self):
        crear_usuario('ana')
        existe = self.client.get(self.pedir('ana@example.com').url)
        no_existe = self.client.get(self.pedir('nadie@example.com').url)
        self.assertEqual(len(mail.outbox), 1)  # solo a la cuenta que existe
        self.assertContains(existe, self.MENSAJE)
        self.assertContains(no_existe, self.MENSAJE)
        self.assertEqual(existe.content, no_existe.content)

    def test_cuenta_desactivada_no_recibe_correo(self):
        crear_usuario('ana', is_active=False)
        self.assertRedirects(self.pedir('ana@example.com'), reverse('olvide_usuario_enviado'))
        self.assertEqual(len(mail.outbox), 0)

    def test_limite_de_cinco_por_hora_por_ip(self):
        crear_usuario('ana')
        for _ in range(5):
            self.pedir('ana@example.com')
        respuesta = self.pedir('ana@example.com')
        self.assertContains(respuesta, 'Hiciste demasiados envíos', status_code=429)
        self.assertEqual(len(mail.outbox), 5)
        self.assertRedirects(self.pedir('ana@example.com', ip='10.0.0.2'),
                             reverse('olvide_usuario_enviado'))

    def test_su_limite_es_aparte_del_de_incidencias(self):
        for _ in range(5):
            self.pedir('nadie@example.com')
        respuesta = self.client.post(
            reverse('reportar_incidencia', args=['otro']),
            {'descripcion': 'Hola', 'correo_contacto': 'a@example.com'}, REMOTE_ADDR='10.0.0.1')
        self.assertRedirects(respuesta, reverse('incidencia_enviada'))


# ===== Panel de Soporte =====

class SoporteBase(AyudaBase):
    def setUp(self):
        super().setUp()
        self.soporte = crear_usuario('sop', Usuario.Rol.SOPORTE)
        self.incidencia = crear_incidencia()

    def otros_roles(self):
        """Paciente, especialista y administrador: ninguno es Soporte."""
        return [crear_usuario('paci'), crear_usuario('doc', Usuario.Rol.DOCTOR), crear_admin()]


class PanelSoporteAccesoTests(SoporteBase):
    def rutas(self):
        pk = self.incidencia.pk
        return [reverse('panel_soporte'), reverse('detalle_incidencia', args=[pk])]

    def test_sin_sesion_lleva_a_entrar_y_regresa(self):
        for ruta in self.rutas():
            with self.subTest(ruta=ruta):
                self.assertRedirects(self.client.get(ruta), f"{reverse('entrar')}?next={ruta}")

    def test_otros_roles_reciben_403(self):
        for usuario in self.otros_roles():
            self.client.force_login(usuario)
            for ruta in self.rutas():
                with self.subTest(rol=usuario.rol, ruta=ruta):
                    self.assertEqual(self.client.get(ruta).status_code, codigo_negado(usuario, 403))
            for ruta in (reverse('cambiar_estado_incidencia', args=[self.incidencia.pk]),
                         reverse('escalar_incidencia', args=[self.incidencia.pk])):
                with self.subTest(rol=usuario.rol, ruta=ruta):
                    respuesta = self.client.post(ruta, {'estado': 'resuelta', 'escalar-nota': 'x'})
                    self.assertEqual(respuesta.status_code, codigo_negado(usuario, 403))
        self.incidencia.refresh_from_db()
        self.assertEqual(self.incidencia.estado, Incidencia.Estado.ABIERTA)

    def test_soporte_al_entrar_llega_a_su_panel(self):
        respuesta = self.client.post(reverse('entrar'), {'username': 'sop', 'password': CONTRASENA})
        self.assertRedirects(respuesta, reverse('panel_soporte'))

    def test_incidencia_que_no_existe_da_404(self):
        self.client.force_login(self.soporte)
        self.assertEqual(self.client.get(reverse('detalle_incidencia', args=[9999])).status_code, 404)
        self.assertEqual(self.client.post(
            reverse('cambiar_estado_incidencia', args=[9999]), {'estado': 'resuelta'}).status_code, 404)

    def test_soporte_no_ve_documentos_de_verificacion(self):
        doc = crear_usuario('doc', Usuario.Rol.DOCTOR)
        PerfilEspecialista.objects.create(usuario=doc, especialidad='Fisioterapia', ciudad='Puebla',
                                          municipio='Puebla', estado='Puebla', direccion='Calle 1')
        solicitud = SolicitudVerificacion.objects.create(
            especialista=doc, numero_cedula='1234567',
            ruta_titulo=imagen(nombre='t.jpg'), ruta_cedula=imagen(nombre='c.jpg'))
        self.client.force_login(self.soporte)
        for tipo in ('titulo', 'cedula'):
            respuesta = self.client.get(reverse('ver_documento', args=[solicitud.pk, tipo]))
            self.assertEqual(respuesta.status_code, 404)
        shutil.rmtree(os.path.join(self.carpeta, 'verificacion'), ignore_errors=True)


class PanelSoporteListaTests(SoporteBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.soporte)

    def test_lista_con_folio_tipo_y_estado(self):
        respuesta = self.client.get(reverse('panel_soporte'))
        self.assertContains(respuesta, self.incidencia.folio)
        self.assertContains(respuesta, 'Fallo de la aplicación')
        self.assertContains(respuesta, 'estado-incidencia-abierta">Abierta<')
        self.assertContains(respuesta, 'Sin atender')
        self.assertContains(respuesta, 'js/sesion.js')

    def test_filtra_por_estado(self):
        resuelta = crear_incidencia(estado=Incidencia.Estado.RESUELTA)
        respuesta = self.client.get(reverse('panel_soporte'), {'estado': 'resuelta'})
        self.assertContains(respuesta, resuelta.folio)
        self.assertNotContains(respuesta, self.incidencia.folio)
        # Un valor desconocido muestra todas
        todas = self.client.get(reverse('panel_soporte'), {'estado': '<script>'})
        self.assertContains(todas, resuelta.folio)
        self.assertContains(todas, self.incidencia.folio)
        self.assertNotContains(todas, '<script>')

    def test_detalle_escapa_lo_que_escribio_la_persona(self):
        incidencia = crear_incidencia(descripcion='<script>alert(1)</script>',
                                      correo_contacto='x@example.com')
        respuesta = self.client.get(reverse('detalle_incidencia', args=[incidencia.pk]))
        self.assertNotContains(respuesta, '<script>alert(1)</script>')
        self.assertContains(respuesta, '&lt;script&gt;alert(1)&lt;/script&gt;')
        self.assertContains(respuesta, 'x@example.com')
        self.assertContains(respuesta, 'Escalar al administrador')


class CambiarEstadoTests(SoporteBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.soporte)
        self.url_estado = reverse('cambiar_estado_incidencia', args=[self.incidencia.pk])
        self.url_escalar = reverse('escalar_incidencia', args=[self.incidencia.pk])

    def test_en_atencion_anota_quien_la_atiende_y_la_nota(self):
        respuesta = self.client.post(self.url_estado, {'estado': 'en_atencion',
                                                       'nota': 'Ya lo estoy revisando.'})
        self.assertRedirects(respuesta, reverse('detalle_incidencia', args=[self.incidencia.pk]))
        self.incidencia.refresh_from_db()
        self.assertEqual(self.incidencia.estado, Incidencia.Estado.EN_ATENCION)
        self.assertEqual(self.incidencia.atendida_por, self.soporte)
        self.assertIsNone(self.incidencia.fecha_cierre)
        self.assertIn('sop (En atención): Ya lo estoy revisando.', self.incidencia.nota)

    def test_resuelta_llena_la_fecha_de_cierre(self):
        self.client.post(self.url_estado, {'estado': 'en_atencion'})
        self.client.post(self.url_estado, {'estado': 'resuelta', 'nota': 'Listo.'})
        self.incidencia.refresh_from_db()
        self.assertEqual(self.incidencia.estado, Incidencia.Estado.RESUELTA)
        self.assertIsNotNone(self.incidencia.fecha_cierre)
        self.assertEqual(len(self.incidencia.nota.splitlines()), 2)  # historial, no se borra

    def test_no_se_puede_poner_otro_estado_por_este_formulario(self):
        for estado in ('escalada', 'abierta', 'inventado'):
            with self.subTest(estado=estado):
                self.assertEqual(self.client.post(self.url_estado, {'estado': estado}).status_code, 400)
        self.incidencia.refresh_from_db()
        self.assertEqual(self.incidencia.estado, Incidencia.Estado.ABIERTA)

    def test_solo_por_post(self):
        self.assertEqual(self.client.get(self.url_estado).status_code, 405)
        self.assertEqual(self.client.get(self.url_escalar).status_code, 405)

    def test_escalar_pide_motivo_y_cambia_a_escalada(self):
        respuesta = self.client.post(self.url_escalar, {'escalar-nota': ''})
        self.assertContains(respuesta, 'Escribe por qué la escalas', status_code=400)
        self.client.post(self.url_escalar, {'escalar-nota': 'Parece un error de pagos.'})
        self.incidencia.refresh_from_db()
        self.assertEqual(self.incidencia.estado, Incidencia.Estado.ESCALADA)
        self.assertEqual(self.incidencia.atendida_por, self.soporte)
        self.assertIn('(Escalada): Parece un error de pagos.', self.incidencia.nota)

    def test_escalada_o_resuelta_ya_no_la_cambia_soporte(self):
        for estado in (Incidencia.Estado.ESCALADA, Incidencia.Estado.RESUELTA):
            with self.subTest(estado=estado):
                Incidencia.objects.filter(pk=self.incidencia.pk).update(estado=estado)
                self.client.post(self.url_estado, {'estado': 'en_atencion'})
                self.client.post(self.url_escalar, {'escalar-nota': 'otra vez'})
                self.incidencia.refresh_from_db()
                self.assertEqual(self.incidencia.estado, estado)
                self.assertEqual(self.incidencia.nota, '')
                detalle = self.client.get(reverse('detalle_incidencia', args=[self.incidencia.pk]))
                self.assertNotContains(detalle, 'Guardar estado')


# ===== Imágenes de una incidencia (vista protegida) =====

class ImagenIncidenciaTests(AyudaBase):
    def setUp(self):
        super().setUp()
        self.reportante = crear_usuario('ana')
        self.incidencia = crear_incidencia(reportante=self.reportante)
        self.imagen = ImagenIncidencia.objects.create(
            incidencia=self.incidencia, archivo=imagen('PNG', 'captura.png'))
        self.url = reverse('imagen_incidencia', args=[self.imagen.pk])

    def test_soporte_y_administrador_la_ven(self):
        for usuario in (crear_usuario('sop', Usuario.Rol.SOPORTE), crear_admin()):
            with self.subTest(rol=usuario.rol):
                self.client.force_login(usuario)
                respuesta = self.client.get(self.url)
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(respuesta['Content-Type'], 'image/png')
                self.assertEqual(respuesta['X-Content-Type-Options'], 'nosniff')
                self.assertIn('no-store', respuesta['Cache-Control'])

    def test_nadie_mas_la_ve_ni_quien_la_reporto(self):
        staff_sin_permiso = crear_usuario('staff', Usuario.Rol.ADMIN, is_staff=True)
        for usuario in (self.reportante, crear_usuario('otro'),
                        crear_usuario('doc', Usuario.Rol.DOCTOR), staff_sin_permiso):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_staff_con_permiso_de_ver_incidencias_si_la_ve(self):
        staff = crear_usuario('staff', Usuario.Rol.ADMIN, is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename='view_incidencia'))
        self.client.force_login(staff)
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)

    def test_sin_sesion_lleva_a_entrar(self):
        self.assertRedirects(self.client.get(self.url), f"{reverse('entrar')}?next={self.url}")

    def test_imagen_que_no_existe_da_404(self):
        self.client.force_login(crear_usuario('sop', Usuario.Rol.SOPORTE))
        self.assertEqual(self.client.get(
            reverse('imagen_incidencia', args=[9999])).status_code, 404)

    def test_soporte_ve_las_miniaturas_en_el_detalle(self):
        self.client.force_login(crear_usuario('sop', Usuario.Rol.SOPORTE))
        detalle = self.client.get(reverse('detalle_incidencia', args=[self.incidencia.pk]))
        self.assertContains(detalle, f'src="{self.url}"')
        self.assertNotContains(detalle, 'incidencias/')  # nunca la ruta del disco


# ===== Panel del administrador (/panel-interno/) =====

class IncidenciasEnElAdminTests(AyudaBase):
    def setUp(self):
        super().setUp()
        self.admin = crear_admin()
        self.client.force_login(self.admin)
        self.abierta = crear_incidencia()
        self.escalada = crear_incidencia(estado=Incidencia.Estado.ESCALADA)
        self.lista = reverse('admin:usuarios_incidencia_changelist')

    def test_por_defecto_muestra_las_escaladas(self):
        respuesta = self.client.get(self.lista)
        self.assertContains(respuesta, self.escalada.folio)
        self.assertNotContains(respuesta, self.abierta.folio)
        todas = self.client.get(self.lista, {'estado': 'todas'})
        self.assertContains(todas, self.abierta.folio)

    def test_no_se_crean_desde_el_admin(self):
        self.assertEqual(self.client.get(
            reverse('admin:usuarios_incidencia_add')).status_code, 403)

    def test_resolver_llena_fecha_de_cierre_quien_atiende_y_la_nota(self):
        url = reverse('admin:usuarios_incidencia_change', args=[self.escalada.pk])
        self.assertContains(self.client.get(url), self.escalada.folio)
        respuesta = self.client.post(url, {'estado': 'resuelta', 'agregar_nota': 'Ya quedó.',
                                           'descripcion': 'cambiada', 'folio': 'X'})
        self.assertEqual(respuesta.status_code, 302)
        self.escalada.refresh_from_db()
        self.assertEqual(self.escalada.estado, Incidencia.Estado.RESUELTA)
        self.assertEqual(self.escalada.atendida_por, self.admin)
        self.assertIsNotNone(self.escalada.fecha_cierre)
        self.assertIn('jefa (Resuelta): Ya quedó.', self.escalada.nota)
        self.assertEqual(self.escalada.descripcion, 'La página se queda en blanco.')  # solo lectura
        self.assertNotEqual(self.escalada.folio, 'X')
