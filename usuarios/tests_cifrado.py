"""Pruebas del cifrado en disco de las fotos del título y la cédula (RNF-04).

Correr solo estas: python manage.py test usuarios.tests_cifrado --noinput
"""
import io
import os
import shutil
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from cryptography.fernet import Fernet
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from . import almacen, legal
from .almacen import (
    AlmacenCifrado, ClaveDocumentosFaltante, DocumentoNoDescifrable, almacen_cifrado,
    almacen_documentos,
)
from .apps import revisar_clave_de_documentos
from .models import (
    ImagenIncidencia, PerfilEspecialista, SolicitudVerificacion, Usuario,
)
from .tests import imagen_en_memoria

CONTRASENA = 'Fisio-2026-segura'
CLAVE_A = Fernet.generate_key().decode()
CLAVE_B = Fernet.generate_key().decode()
INICIO_JPG = b'\xff\xd8'
INICIO_PNG = b'\x89PNG'


def crear_usuario(usuario, rol=Usuario.Rol.PACIENTE, **extra):
    return Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=usuario.capitalize(), last_name='Prueba', rol=rol, **extra)


def crear_especialista(usuario):
    doctor = crear_usuario(usuario, Usuario.Rol.DOCTOR)
    PerfilEspecialista.objects.create(
        usuario=doctor, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
        municipio='Zapopan', estado='Jalisco', direccion='Calle 1',
        estado_verificacion=PerfilEspecialista.Verificacion.PENDIENTE)
    return doctor


def bytes_de(archivo_subido):
    archivo_subido.seek(0)
    return archivo_subido.read()


class BaseCifrado(TestCase):
    """Cada prueba usa su propia carpeta privada temporal y la clave A."""

    def setUp(self):
        self.carpeta = tempfile.mkdtemp(prefix='physio-cifrado-')
        self.addCleanup(shutil.rmtree, self.carpeta, ignore_errors=True)
        for ajuste in (override_settings(DOCUMENTOS_PRIVADOS_ROOT=self.carpeta),
                       override_settings(DOCUMENTOS_CLAVE=CLAVE_A)):
            ajuste.enable()
            self.addCleanup(ajuste.disable)

    def ruta(self, relativa):
        return Path(self.carpeta) / relativa

    def en_disco(self, subcarpeta=''):
        base = Path(self.carpeta) / subcarpeta
        return sorted(p for p in base.rglob('*') if p.is_file()) if base.is_dir() else []

    def solicitud_cifrada(self, doctor=None, titulo=None, cedula=None):
        """Una solicitud guardada como lo hace la app (pasa por el almacén cifrado)."""
        doctor = doctor or crear_especialista('luis')
        titulo = titulo or imagen_en_memoria()
        cedula = cedula or imagen_en_memoria('PNG', 'cedula.png')
        solicitud = SolicitudVerificacion(especialista=doctor, numero_cedula='1234567')
        solicitud.ruta_titulo.save('titulo.jpg', titulo, save=False)
        solicitud.ruta_cedula.save('cedula.png', cedula, save=False)
        solicitud.save()
        return solicitud

    def escribir_plano(self, relativa, datos):
        destino = self.ruta(relativa)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(datos)
        return destino

    def solicitud_antigua(self, doctor=None, titulo=None, cedula=None):
        """Una solicitud de ANTES del cambio: fotos sin cifrar directo en la carpeta."""
        doctor = doctor or crear_especialista('luis')
        titulo = titulo or bytes_de(imagen_en_memoria())
        cedula = cedula or bytes_de(imagen_en_memoria('PNG', 'cedula.png'))
        self.escribir_plano('verificacion/viejo-titulo.jpg', titulo)
        self.escribir_plano('verificacion/viejo-cedula.png', cedula)
        solicitud = SolicitudVerificacion.objects.create(
            especialista=doctor, numero_cedula='1234567',
            ruta_titulo='verificacion/viejo-titulo.jpg',
            ruta_cedula='verificacion/viejo-cedula.png')
        return solicitud, titulo, cedula


# ===== 1. Se guardan cifradas =====

class GuardarCifradoTests(BaseCifrado):

    def test_los_campos_del_titulo_y_la_cedula_usan_el_almacen_cifrado(self):
        for campo in ('ruta_titulo', 'ruta_cedula'):
            almacen = SolicitudVerificacion._meta.get_field(campo).storage
            self.assertIsInstance(almacen, AlmacenCifrado)
            self.assertIs(almacen, almacen_cifrado)

    def test_la_foto_de_perfil_y_las_imagenes_de_reportes_no_se_cifran(self):
        self.assertIs(PerfilEspecialista._meta.get_field('foto').storage, almacen_documentos)
        self.assertIs(ImagenIncidencia._meta.get_field('archivo').storage, almacen_documentos)

    def test_en_el_disco_no_hay_una_imagen_sino_texto_cifrado(self):
        original = imagen_en_memoria()
        datos_originales = bytes_de(original)
        solicitud = self.solicitud_cifrada(titulo=original)
        guardado = Path(solicitud.ruta_titulo.path).read_bytes()
        self.assertNotEqual(guardado, datos_originales)
        self.assertTrue(guardado.startswith(b'gAAAA'))
        self.assertFalse(guardado.startswith(INICIO_JPG))
        self.assertNotIn(b'JFIF', guardado)
        with self.assertRaises(Exception):
            Image.open(io.BytesIO(guardado)).verify()

    def test_con_la_clave_se_recupera_exactamente_la_foto(self):
        original = imagen_en_memoria()
        datos_originales = bytes_de(original)
        solicitud = self.solicitud_cifrada(titulo=original)
        guardado = Path(solicitud.ruta_titulo.path).read_bytes()
        self.assertEqual(Fernet(CLAVE_A.encode()).decrypt(guardado), datos_originales)

    def test_los_dos_documentos_quedan_cifrados_con_nombre_aleatorio(self):
        self.solicitud_cifrada()
        archivos = self.en_disco('verificacion')
        self.assertEqual(len(archivos), 2)
        for archivo in archivos:
            self.assertRegex(archivo.name, r'^[0-9a-f]{32}\.(jpg|png)$')
            self.assertTrue(archivo.read_bytes().startswith(b'gAAAA'))

    def test_abrir_desde_el_modelo_devuelve_la_foto_descifrada(self):
        solicitud = self.solicitud_cifrada(cedula=imagen_en_memoria('PNG', 'cedula.png'))
        with solicitud.ruta_cedula.open('rb') as abierto:
            imagen = Image.open(abierto)
            imagen.load()
            self.assertEqual(imagen.format, 'PNG')

    def test_guardar_de_nuevo_no_deja_la_foto_vieja_ni_cifra_dos_veces(self):
        solicitud = self.solicitud_cifrada()
        nueva = bytes_de(imagen_en_memoria())
        solicitud.ruta_titulo.save('otra.jpg', ContentFile(nueva), save=True)
        guardado = Path(solicitud.ruta_titulo.path).read_bytes()
        self.assertEqual(Fernet(CLAVE_A.encode()).decrypt(guardado), nueva)


# ===== 2. Sin clave no se guarda nada =====

class SinClaveTests(BaseCifrado):

    def test_sin_clave_guardar_da_un_error_claro_y_no_escribe_nada(self):
        with override_settings(DOCUMENTOS_CLAVE=''):
            with self.assertRaises(ClaveDocumentosFaltante) as error:
                almacen_cifrado.save('verificacion/x.jpg', ContentFile(b'datos'))
        self.assertIn('DOCUMENTOS_CLAVE', str(error.exception))
        self.assertIn('Fernet.generate_key', str(error.exception))
        self.assertEqual(self.en_disco(), [])

    def test_solo_espacios_cuenta_como_sin_clave(self):
        with override_settings(DOCUMENTOS_CLAVE='   '):
            with self.assertRaises(ClaveDocumentosFaltante):
                almacen_cifrado.save('verificacion/x.jpg', ContentFile(b'datos'))
        self.assertEqual(self.en_disco(), [])

    def test_clave_invalida_da_un_error_claro_y_no_escribe_nada(self):
        for clave in ('esto-no-es-una-clave', 'abc', CLAVE_A[:-3]):
            with self.subTest(clave=clave), override_settings(DOCUMENTOS_CLAVE=clave):
                with self.assertRaises(ClaveDocumentosFaltante) as error:
                    almacen_cifrado.save('verificacion/x.jpg', ContentFile(b'datos'))
                self.assertIn('no es una clave válida', str(error.exception))
        self.assertEqual(self.en_disco(), [])

    def test_subir_documentos_sin_clave_no_guarda_ni_la_solicitud_ni_los_archivos(self):
        doctor = crear_especialista('luis')
        self.client.force_login(doctor)
        with override_settings(DOCUMENTOS_CLAVE=''):
            with self.assertRaises(ClaveDocumentosFaltante):
                self.client.post(reverse('enviar_documentos'), {
                    'numero_cedula': '12345678',
                    'ruta_titulo': imagen_en_memoria(),
                    'ruta_cedula': imagen_en_memoria('PNG', 'cedula.png')})
        self.assertEqual(SolicitudVerificacion.objects.count(), 0)
        self.assertEqual(self.en_disco(), [])

    def test_sin_clave_tampoco_se_abre_un_documento(self):
        solicitud = self.solicitud_cifrada()
        nombre = solicitud.ruta_titulo.name
        with override_settings(DOCUMENTOS_CLAVE=''):
            with self.assertRaises(ClaveDocumentosFaltante):
                almacen_cifrado.open(nombre)

    def test_hay_una_advertencia_al_arrancar_si_falta_la_clave(self):
        with override_settings(DOCUMENTOS_CLAVE=''):
            avisos = revisar_clave_de_documentos(None)
        self.assertEqual([a.id for a in avisos], ['usuarios.W001'])
        self.assertIn('Fernet.generate_key', avisos[0].hint)
        self.assertEqual(revisar_clave_de_documentos(None), [])  # con clave: nada


# ===== 3. Se descifran solo al mostrarlas, con los permisos de siempre =====

class MostrarDocumentoTests(BaseCifrado):

    def setUp(self):
        super().setUp()
        self.doctor = crear_especialista('luis')
        self.admin = crear_usuario('jefa', Usuario.Rol.ADMIN, is_staff=True, is_superuser=True)
        self.original_titulo = bytes_de(imagen_en_memoria())
        self.solicitud = self.solicitud_cifrada(
            self.doctor, titulo=ContentFile(self.original_titulo, name='titulo.jpg'))
        self.url = reverse('ver_documento', args=[self.solicitud.pk, 'titulo'])

    def comprobar_foto(self, respuesta):
        self.assertEqual(respuesta.status_code, 200)
        contenido = b''.join(respuesta.streaming_content)
        self.assertEqual(Image.open(io.BytesIO(contenido)).format, 'JPEG')
        self.assertFalse(contenido.startswith(b'gAAAA'))
        # No se sirve lo que hay en el disco
        self.assertNotEqual(contenido, Path(self.solicitud.ruta_titulo.path).read_bytes())

    def test_el_dueno_la_ve_descifrada(self):
        self.client.force_login(self.doctor)
        self.comprobar_foto(self.client.get(self.url))

    def test_el_administrador_la_ve_descifrada(self):
        self.client.force_login(self.admin)
        self.comprobar_foto(self.client.get(self.url))

    def test_la_cedula_png_tambien(self):
        self.client.force_login(self.doctor)
        respuesta = self.client.get(reverse('ver_documento', args=[self.solicitud.pk, 'cedula']))
        contenido = b''.join(respuesta.streaming_content)
        self.assertEqual(Image.open(io.BytesIO(contenido)).format, 'PNG')
        self.assertEqual(respuesta['Content-Type'], 'image/png')

    def test_cabeceras_de_privacidad_siguen_igual(self):
        self.client.force_login(self.doctor)
        respuesta = self.client.get(self.url)
        self.assertIn('private', respuesta['Cache-Control'])
        self.assertIn('no-store', respuesta['Cache-Control'])
        self.assertEqual(respuesta['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(respuesta['Content-Disposition'], 'inline')

    def test_otro_especialista_paciente_soporte_y_marketing_reciben_404(self):
        otros = [crear_especialista('otro'), crear_usuario('ana'),
                 crear_usuario('sop', Usuario.Rol.SOPORTE),
                 crear_usuario('mkt', Usuario.Rol.MARKETING)]
        for usuario in otros:
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_sin_sesion_pide_entrar_y_no_entrega_nada(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn('/entrar/', respuesta['Location'])

    def test_con_la_clave_equivocada_no_se_entrega_nada(self):
        self.client.force_login(self.doctor)
        with override_settings(DOCUMENTOS_CLAVE=CLAVE_B):
            with self.assertRaises(DocumentoNoDescifrable) as error:
                self.client.get(self.url)
        self.assertIn('DOCUMENTOS_CLAVE', str(error.exception))

    def test_un_documento_que_falta_en_el_disco_da_404(self):
        Path(self.solicitud.ruta_titulo.path).unlink()
        self.client.force_login(self.doctor)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_un_archivo_antiguo_sin_cifrar_se_sigue_mostrando(self):
        solicitud, titulo, _ = self.solicitud_antigua(self.doctor)
        self.client.force_login(self.doctor)
        respuesta = self.client.get(reverse('ver_documento', args=[solicitud.pk, 'titulo']))
        self.assertEqual(b''.join(respuesta.streaming_content), titulo)

    def test_nada_descifrado_se_escribe_en_el_disco(self):
        antes = {p: p.read_bytes() for p in self.en_disco()}
        self.client.force_login(self.doctor)
        self.client.get(self.url)
        despues = {p: p.read_bytes() for p in self.en_disco()}
        self.assertEqual(antes, despues)


# ===== 4. Comando cifrar_documentos =====

class ComandoTests(BaseCifrado):

    def correr(self, *args):
        salida, errores = StringIO(), StringIO()
        call_command('cifrar_documentos', *args, stdout=salida, stderr=errores)
        return salida.getvalue(), errores.getvalue()

    def test_cifra_los_archivos_que_ya_existian_y_la_app_los_sigue_mostrando(self):
        solicitud, titulo, cedula = self.solicitud_antigua()
        salida, _ = self.correr()
        self.assertIn('Cifrados ahora: 2', salida)
        for archivo in self.en_disco('verificacion'):
            datos = archivo.read_bytes()
            self.assertTrue(datos.startswith(b'gAAAA'))
            self.assertNotIn(b'JFIF', datos)
        with solicitud.ruta_titulo.open('rb') as abierto:
            self.assertEqual(abierto.read(), titulo)
        with solicitud.ruta_cedula.open('rb') as abierto:
            self.assertEqual(abierto.read(), cedula)

    def test_repetirlo_no_cifra_dos_veces(self):
        solicitud, titulo, _ = self.solicitud_antigua()
        self.correr()
        despues_de_la_primera = {p: p.read_bytes() for p in self.en_disco('verificacion')}
        salida, _ = self.correr()
        self.assertIn('Cifrados ahora: 0', salida)
        self.assertIn('Ya estaban cifrados: 2', salida)
        self.assertEqual({p: p.read_bytes() for p in self.en_disco('verificacion')},
                         despues_de_la_primera)
        with solicitud.ruta_titulo.open('rb') as abierto:
            self.assertEqual(abierto.read(), titulo)

    def test_no_toca_lo_que_la_app_ya_guardo_cifrado(self):
        self.solicitud_cifrada()
        antes = {p: p.read_bytes() for p in self.en_disco('verificacion')}
        salida, _ = self.correr()
        self.assertIn('Cifrados ahora: 0', salida)
        self.assertEqual({p: p.read_bytes() for p in self.en_disco('verificacion')}, antes)

    def test_mezcla_de_cifrados_y_sin_cifrar(self):
        self.solicitud_cifrada(doctor=crear_especialista('uno'))
        self.solicitud_antigua(crear_especialista('dos'))
        salida, _ = self.correr()
        self.assertIn('Cifrados ahora: 2', salida)
        self.assertIn('Ya estaban cifrados: 2', salida)

    def test_simulacro_no_cambia_nada(self):
        _, titulo, _ = self.solicitud_antigua()
        antes = {p: p.read_bytes() for p in self.en_disco()}
        salida, _ = self.correr('--simulacro')
        self.assertIn('Se cifrarían: 2', salida)
        self.assertEqual({p: p.read_bytes() for p in self.en_disco()}, antes)

    def test_no_se_pierde_ningun_archivo(self):
        self.solicitud_antigua()
        nombres = [p.name for p in self.en_disco()]
        self.correr()
        self.assertEqual([p.name for p in self.en_disco()], nombres)
        self.assertFalse([p for p in self.en_disco() if p.name.endswith('.cifrando')])

    def test_sin_clave_no_hace_nada_y_explica_que_falta(self):
        self.solicitud_antigua()
        antes = {p: p.read_bytes() for p in self.en_disco()}
        with override_settings(DOCUMENTOS_CLAVE=''):
            with self.assertRaises(CommandError) as error:
                self.correr()
        self.assertIn('DOCUMENTOS_CLAVE', str(error.exception))
        self.assertEqual({p: p.read_bytes() for p in self.en_disco()}, antes)

    def test_un_archivo_cifrado_con_otra_clave_no_se_toca_y_termina_con_error(self):
        self.solicitud_antigua()
        ajeno = self.escribir_plano(
            'verificacion/ajeno.jpg', Fernet(CLAVE_B.encode()).encrypt(b'otra foto'))
        contenido_ajeno = ajeno.read_bytes()
        with self.assertRaises(CommandError) as error:
            self.correr()
        self.assertIn('1 archivo', str(error.exception))
        self.assertEqual(ajeno.read_bytes(), contenido_ajeno)
        # Lo demás sí se cifró
        cifrados = [p for p in self.en_disco('verificacion')
                    if p.read_bytes().startswith(b'gAAAA')]
        self.assertEqual(len(cifrados), 3)

    def test_si_falla_el_reemplazo_el_original_queda_intacto(self):
        _, titulo, _ = self.solicitud_antigua()
        antes = {p: p.read_bytes() for p in self.en_disco()}
        with mock.patch('usuarios.management.commands.cifrar_documentos.os.replace',
                        side_effect=OSError('disco lleno')):
            with self.assertRaises(CommandError):
                self.correr()
        self.assertEqual({p: p.read_bytes() for p in self.en_disco()}, antes)

    def test_si_el_cifrado_no_se_puede_comprobar_no_se_reemplaza(self):
        self.solicitud_antigua()
        antes = {p: p.read_bytes() for p in self.en_disco()}
        with mock.patch('usuarios.management.commands.cifrar_documentos.descifrar',
                        return_value=b'otra cosa'):
            with self.assertRaises(CommandError):
                self.correr()
        self.assertEqual({p: p.read_bytes() for p in self.en_disco()}, antes)

    def test_un_archivo_que_la_base_menciona_y_no_esta_en_disco_solo_se_avisa(self):
        solicitud, _, _ = self.solicitud_antigua()
        self.ruta('verificacion/viejo-cedula.png').unlink()
        salida, _ = self.correr()
        self.assertIn('verificacion/viejo-cedula.png', salida)
        self.assertIn('Faltan en el disco: 1', salida)
        self.assertIn('Cifrados ahora: 1', salida)

    def test_un_archivo_suelto_en_la_carpeta_tambien_se_cifra(self):
        self.escribir_plano('verificacion/huerfano.png', bytes_de(imagen_en_memoria('PNG', 'a.png')))
        salida, _ = self.correr()
        self.assertIn('Cifrados ahora: 1', salida)
        self.assertTrue(self.ruta('verificacion/huerfano.png').read_bytes().startswith(b'gAAAA'))

    def test_no_toca_fotos_de_perfil_ni_imagenes_de_reportes(self):
        foto = self.escribir_plano('fotos/perfil.jpg', bytes_de(imagen_en_memoria()))
        reporte = self.escribir_plano('incidencias/captura.png',
                                      bytes_de(imagen_en_memoria('PNG', 'c.png')))
        antes = (foto.read_bytes(), reporte.read_bytes())
        self.solicitud_antigua()
        self.correr()
        self.assertEqual((foto.read_bytes(), reporte.read_bytes()), antes)

    def test_sin_carpeta_de_documentos_no_falla(self):
        salida, _ = self.correr()
        self.assertIn('Cifrados ahora: 0', salida)

    def test_se_puede_hacer_con_documentos_y_bases_vacias(self):
        salida, _ = self.correr('--simulacro')
        self.assertIn('Se cifrarían: 0', salida)


# ===== 5. Configuración, dependencias y textos =====

class ConfiguracionTests(TestCase):

    def raiz(self, nombre):
        return (Path(settings.BASE_DIR) / nombre).read_text(encoding='utf-8')

    def test_env_example_tiene_la_variable_sin_valor_real(self):
        lineas = [l for l in self.raiz('.env.example').splitlines()
                  if l.startswith('DOCUMENTOS_CLAVE')]
        self.assertEqual(lineas, ['DOCUMENTOS_CLAVE='])
        # y ninguna línea del ejemplo trae algo con forma de clave Fernet (44 caracteres)
        for linea in self.raiz('.env.example').splitlines():
            valor = linea.split('=', 1)[-1].strip()
            self.assertFalse(len(valor) == 44 and valor.endswith('='), linea)

    def test_env_example_explica_como_generar_la_clave(self):
        self.assertIn('Fernet.generate_key()', self.raiz('.env.example'))

    def test_cryptography_esta_en_requirements(self):
        nombres = [l.split('==')[0].lower() for l in self.raiz('requirements.txt').splitlines()]
        self.assertIn('cryptography', nombres)

    def test_la_clave_se_lee_de_settings_y_no_esta_escrita_en_el_codigo(self):
        codigo = self.raiz('usuarios/almacen.py') + self.raiz('usuarios/models.py')
        self.assertIn("settings, 'DOCUMENTOS_CLAVE'", codigo)
        self.assertNotRegex(codigo, r"[A-Za-z0-9_-]{43}=")

    def test_el_aviso_legal_habla_del_cifrado(self):
        textos = ' '.join(' '.join((c.titulo,) + c.parrafos)
                          for c in legal.CLAUSULAS_PRIVACIDAD)
        self.assertIn('cifrad', textos.split('Documentos de especialistas')[1])
        self.assertIn('cifrad', (Path(settings.BASE_DIR) / 'docs' / 'legal'
                                 / 'REVISION_LEGAL.md').read_text(encoding='utf-8'))
