"""Pruebas del cambio de clave de cifrado (rotar_clave_documentos y MultiFernet).

Correr solo estas: python manage.py test usuarios.tests_rotar_clave --noinput
"""
import os
import shutil
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from cryptography.fernet import Fernet, InvalidToken
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from .almacen import DocumentoNoDescifrable, almacen_cifrado
from .apps import revisar_clave_de_documentos
from .management.commands import rotar_clave_documentos as comando
from .models import DobleFactor, Usuario

CLAVE_VIEJA = Fernet.generate_key().decode()
CLAVE_NUEVA = Fernet.generate_key().decode()
OTRA_CLAVE = Fernet.generate_key().decode()
VIEJA = Fernet(CLAVE_VIEJA.encode())
NUEVA = Fernet(CLAVE_NUEVA.encode())

TITULO = b'\xff\xd8foto-del-titulo'
CEDULA = b'\x89PNGfoto-de-la-cedula'
INCIDENCIA = b'\xff\xd8imagen-de-un-reporte'
SEMILLA = b'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP'


class BaseRotar(TestCase):
    """Carpeta privada temporal; en el .env: clave vieja como ANTERIOR y la nueva."""

    def setUp(self):
        self.carpeta = tempfile.mkdtemp(prefix='physio-rotar-')
        self.addCleanup(shutil.rmtree, self.carpeta, ignore_errors=True)
        self.ajustar(DOCUMENTOS_PRIVADOS_ROOT=self.carpeta, DOCUMENTOS_CLAVE=CLAVE_NUEVA,
                     DOCUMENTOS_CLAVE_ANTERIOR=CLAVE_VIEJA)

    def ajustar(self, **ajustes):
        ajuste = override_settings(**ajustes)
        ajuste.enable()
        self.addCleanup(ajuste.disable)

    def escribir(self, relativa, datos):
        destino = Path(self.carpeta) / relativa
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(datos)
        return destino

    def archivos_con_clave_vieja(self):
        return (self.escribir('verificacion/titulo.jpg', VIEJA.encrypt(TITULO)),
                self.escribir('verificacion/cedula.png', VIEJA.encrypt(CEDULA)),
                self.escribir('incidencias/reporte.jpg', VIEJA.encrypt(INCIDENCIA)))

    def semilla_con_clave_vieja(self, usuario='admin'):
        cuenta = Usuario.objects.create_user(usuario, f'{usuario}@correo-privado.example',
                                             'Fisio-2026-segura', is_staff=True)
        return DobleFactor.objects.create(
            usuario=cuenta, secreto_cifrado=VIEJA.encrypt(SEMILLA).decode(),
            ultimo_paso=0, activado_en=timezone.now())

    def rotar(self, *args):
        salida, errores = StringIO(), StringIO()
        call_command('rotar_clave_documentos', *args, stdout=salida, stderr=errores)
        return salida.getvalue(), errores.getvalue()

    def rotar_con_error(self, *args):
        salida, errores = StringIO(), StringIO()
        with self.assertRaises(CommandError) as error:
            call_command('rotar_clave_documentos', *args, stdout=salida, stderr=errores)
        return salida.getvalue(), errores.getvalue(), str(error.exception)

    def temporales(self):
        return list(Path(self.carpeta).rglob('*.rotando'))


# ===== 1. La app lee con las dos claves mientras se rota (MultiFernet) =====

class LeerConLasDosClavesTests(BaseRotar):

    def test_abre_un_archivo_cifrado_con_la_clave_anterior(self):
        self.escribir('verificacion/viejo.jpg', VIEJA.encrypt(TITULO))
        with almacen_cifrado.open('verificacion/viejo.jpg') as archivo:
            self.assertEqual(archivo.read(), TITULO)

    def test_abre_un_archivo_cifrado_con_la_clave_nueva(self):
        self.escribir('verificacion/nuevo.jpg', NUEVA.encrypt(TITULO))
        with almacen_cifrado.open('verificacion/nuevo.jpg') as archivo:
            self.assertEqual(archivo.read(), TITULO)

    def test_lo_nuevo_se_guarda_con_la_clave_nueva(self):
        nombre = almacen_cifrado.save('verificacion/x.jpg', ContentFile(TITULO))
        en_disco = (Path(self.carpeta) / nombre).read_bytes()
        self.assertEqual(NUEVA.decrypt(en_disco), TITULO)
        with self.assertRaises(InvalidToken):
            VIEJA.decrypt(en_disco)

    def test_sin_la_clave_anterior_ya_no_abre_lo_viejo(self):
        self.escribir('verificacion/viejo.jpg', VIEJA.encrypt(TITULO))
        self.ajustar(DOCUMENTOS_CLAVE_ANTERIOR='')
        with self.assertRaises(DocumentoNoDescifrable):
            almacen_cifrado.open('verificacion/viejo.jpg')

    def test_check_recuerda_quitar_la_clave_anterior(self):
        avisos = revisar_clave_de_documentos(None)
        self.assertEqual([a.id for a in avisos], ['usuarios.W003'])
        self.ajustar(DOCUMENTOS_CLAVE_ANTERIOR='')
        self.assertEqual(revisar_clave_de_documentos(None), [])

    def test_check_avisa_si_la_clave_anterior_esta_mal_escrita(self):
        self.ajustar(DOCUMENTOS_CLAVE_ANTERIOR='no-es-una-clave')
        avisos = revisar_clave_de_documentos(None)
        self.assertEqual([a.id for a in avisos], ['usuarios.W001'])
        self.assertIn('DOCUMENTOS_CLAVE_ANTERIOR', avisos[0].hint)


# ===== 2. El comando =====

class RotarClaveTests(BaseRotar):

    def test_simulacro_no_cambia_nada(self):
        rutas = self.archivos_con_clave_vieja()
        antes = [r.read_bytes() for r in rutas]
        semilla = self.semilla_con_clave_vieja()
        salida, _ = self.rotar('--simulacro')
        self.assertEqual([r.read_bytes() for r in rutas], antes)
        semilla.refresh_from_db()
        self.assertEqual(VIEJA.decrypt(semilla.secreto_cifrado.encode()), SEMILLA)
        self.assertIn('Se rotarían: 4.', salida)
        self.assertIn('Con error: 0.', salida)
        self.assertIn('no se cambió nada', salida)

    def test_rota_archivos_y_semilla_y_dice_cuantos(self):
        rutas = self.archivos_con_clave_vieja()
        semilla = self.semilla_con_clave_vieja()
        salida, errores = self.rotar()
        for ruta, original in zip(rutas, (TITULO, CEDULA, INCIDENCIA)):
            datos = ruta.read_bytes()
            self.assertEqual(NUEVA.decrypt(datos), original)
            with self.assertRaises(InvalidToken):
                VIEJA.decrypt(datos)
        semilla.refresh_from_db()
        self.assertEqual(NUEVA.decrypt(semilla.secreto_cifrado.encode()), SEMILLA)
        self.assertIn('TOTAL. Rotados: 4.', salida)
        self.assertIn('Con error: 0.', salida)
        self.assertIn('Ya puedes borrar DOCUMENTOS_CLAVE_ANTERIOR', salida)
        self.assertEqual(errores, '')
        self.assertEqual(self.temporales(), [])

    def test_despues_de_rotar_se_lee_sin_la_clave_anterior(self):
        self.archivos_con_clave_vieja()
        self.rotar()
        self.ajustar(DOCUMENTOS_CLAVE_ANTERIOR='')
        with almacen_cifrado.open('incidencias/reporte.jpg') as archivo:
            self.assertEqual(archivo.read(), INCIDENCIA)

    def test_se_puede_repetir_sin_cambiar_lo_ya_rotado(self):
        rutas = self.archivos_con_clave_vieja()
        self.semilla_con_clave_vieja()
        self.rotar()
        despues = [r.read_bytes() for r in rutas]
        salida, _ = self.rotar()
        self.assertEqual([r.read_bytes() for r in rutas], despues)
        self.assertIn('TOTAL. Rotados: 0. Ya tenían la clave nueva: 4.', salida)

    def test_no_toca_las_fotos_de_perfil(self):
        foto = self.escribir('fotos/perfil.jpg', TITULO)
        self.rotar()
        self.assertEqual(foto.read_bytes(), TITULO)

    def test_cuenta_los_que_estan_sin_cifrar_sin_tocarlos(self):
        plano = self.escribir('verificacion/plano.jpg', TITULO)
        salida, _ = self.rotar()
        self.assertEqual(plano.read_bytes(), TITULO)
        self.assertIn('Sin cifrar: 1.', salida)
        self.assertIn('cifrar_documentos', salida)

    def test_lo_que_no_abre_con_ninguna_clave_no_se_toca_y_es_error(self):
        rutas = self.archivos_con_clave_vieja()
        ajeno = Fernet(OTRA_CLAVE.encode()).encrypt(TITULO)
        raro = self.escribir('verificacion/raro.jpg', ajeno)
        salida, errores, mensaje = self.rotar_con_error()
        self.assertEqual(raro.read_bytes(), ajeno)
        for ruta in rutas:  # los demás sí se rotaron
            NUEVA.decrypt(ruta.read_bytes())
        self.assertIn('TOTAL. Rotados: 3.', salida)
        self.assertIn('Con error: 1.', salida)
        self.assertIn('verificacion/raro.jpg', errores)
        self.assertIn('NO borres DOCUMENTOS_CLAVE_ANTERIOR', mensaje)

    def test_si_falla_a_la_mitad_no_se_pierde_nada(self):
        rutas = self.archivos_con_clave_vieja()
        reemplazo_real = os.replace
        llamadas = []

        def falla_en_el_segundo(origen, destino):
            llamadas.append(destino)
            if len(llamadas) == 2:
                raise OSError('se fue la luz')
            reemplazo_real(origen, destino)

        with mock.patch.object(comando.os, 'replace', side_effect=falla_en_el_segundo):
            salida, errores, _ = self.rotar_con_error()
        self.assertIn('TOTAL. Rotados: 2.', salida)
        self.assertIn('Con error: 1.', salida)
        self.assertIn('El archivo original sigue igual', errores)
        self.assertEqual(self.temporales(), [])
        # Todo se sigue leyendo (la app tiene las dos claves) y nada está a medias
        originales = {'verificacion/titulo.jpg': TITULO, 'verificacion/cedula.png': CEDULA,
                      'incidencias/reporte.jpg': INCIDENCIA}
        for nombre, original in originales.items():
            with almacen_cifrado.open(nombre) as archivo:
                self.assertEqual(archivo.read(), original)
        # Volver a correrlo termina el trabajo
        salida, _ = self.rotar()
        self.assertIn('TOTAL. Rotados: 1. Ya tenían la clave nueva: 2.', salida)
        for ruta in rutas:
            NUEVA.decrypt(ruta.read_bytes())

    def test_borra_temporales_de_una_corrida_cortada(self):
        self.archivos_con_clave_vieja()
        self.escribir('verificacion/titulo.jpg.rotando', b'a medias')
        salida, _ = self.rotar()
        self.assertEqual(self.temporales(), [])
        self.assertIn('TOTAL. Rotados: 3.', salida)

    def test_semillas_todas_o_ninguna(self):
        primera = self.semilla_con_clave_vieja('admin1')
        self.semilla_con_clave_vieja('admin2')
        recifrar_real = comando.recifrar
        llamadas = []

        def falla_en_la_segunda(original, nuevo):
            llamadas.append(1)
            if len(llamadas) == 2:
                raise RuntimeError('se cortó la base')
            return recifrar_real(original, nuevo)

        with mock.patch.object(comando, 'recifrar', side_effect=falla_en_la_segunda):
            with self.assertRaises(RuntimeError):
                self.rotar()
        primera.refresh_from_db()  # la transacción deshizo también la primera
        self.assertEqual(VIEJA.decrypt(primera.secreto_cifrado.encode()), SEMILLA)

    def test_sin_clave_anterior_no_hace_nada(self):
        self.ajustar(DOCUMENTOS_CLAVE_ANTERIOR='')
        rutas = self.archivos_con_clave_vieja()
        antes = [r.read_bytes() for r in rutas]
        _, _, mensaje = self.rotar_con_error()
        self.assertIn('Falta DOCUMENTOS_CLAVE_ANTERIOR', mensaje)
        self.assertEqual([r.read_bytes() for r in rutas], antes)

    def test_claves_iguales_no_hace_nada(self):
        self.ajustar(DOCUMENTOS_CLAVE_ANTERIOR=CLAVE_NUEVA)
        _, _, mensaje = self.rotar_con_error()
        self.assertIn('son iguales', mensaje)

    def test_clave_nueva_mal_escrita_no_hace_nada(self):
        self.ajustar(DOCUMENTOS_CLAVE='no-es-una-clave')
        rutas = self.archivos_con_clave_vieja()
        antes = [r.read_bytes() for r in rutas]
        _, _, mensaje = self.rotar_con_error()
        self.assertIn('no es una clave válida', mensaje)
        self.assertEqual([r.read_bytes() for r in rutas], antes)
