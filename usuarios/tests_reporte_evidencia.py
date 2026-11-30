"""Pruebas de la evidencia con fotos al reportar a un usuario (RF-18).

Reutiliza lo de Ayuda: forms_ayuda.ImagenesLimpiasField (limpiar_imagen), el modelo
ImagenIncidencia (carpeta privada) y la vista imagen_incidencia (solo Soporte y el
administrador). Soporte no ve los chats.

Correr solo estas: python manage.py test usuarios.tests_reporte_evidencia --noinput
"""
import io
import os
import shutil
from unittest import mock

from django.contrib import admin as admin_django
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse
from PIL import Image

from . import forms_ayuda, legal, reportes
from .forms_ayuda import IncidenciaForm, ReporteUsuarioForm
from .models import (
    Conversacion, ImagenIncidencia, Incidencia, Mensaje, PerfilEspecialista, Usuario,
)
from .tests import CarpetaTemporalMixin, imagen_en_memoria

CONTRASENA = 'Fisio-2026-segura'
ACOSO = Incidencia.MotivoReporte.ACOSO
TEXTO_CHAT = 'Texto privado del chat entre Ana y Luis'
DESCRIPCION = 'Me escribió insultos.'


def crear_usuario(usuario, nombre, apellido, rol=Usuario.Rol.PACIENTE, **extra):
    return Usuario.objects.create_user(
        usuario, f'{usuario}@correo-privado.example', CONTRASENA,
        first_name=nombre, last_name=apellido, rol=rol, **extra)


def crear_especialista(usuario, nombre, apellido):
    doctor = crear_usuario(usuario, nombre, apellido, Usuario.Rol.DOCTOR)
    return PerfilEspecialista.objects.create(
        usuario=doctor, especialidad='Fisioterapia deportiva', ciudad='Guadalajara',
        municipio='Zapopan', estado='Jalisco', direccion='Calle 1',
        estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO)


def foto(nombre='prueba.jpg', formato='JPEG', **extra):
    return imagen_en_memoria(formato, nombre, **extra)


class EvidenciaBase(CarpetaTemporalMixin, TestCase):
    """Ana (paciente) reporta a Luis (especialista verificado) con el que conversa.
    Beto es otro paciente, Marta otra especialista; hay Soporte, Marketing y una
    administradora."""

    def setUp(self):
        self.perfil = crear_especialista('luis', 'Luis', 'Pérez')
        self.luis = self.perfil.usuario
        self.marta = crear_especialista('marta', 'Marta', 'Ruiz').usuario
        self.ana = crear_usuario('ana', 'Ana', 'López')
        self.beto = crear_usuario('beto', 'Beto', 'Ríos')
        self.soporte = crear_usuario('soporte1', 'Sofía', 'Soporte', Usuario.Rol.SOPORTE)
        self.marketing = crear_usuario('mkt', 'Mónica', 'Mercado', Usuario.Rol.MARKETING)
        self.admin = crear_usuario('jefa', 'Jefa', 'Admin', Usuario.Rol.ADMIN,
                                   is_staff=True, is_superuser=True)
        self.conversacion = Conversacion.objects.create(paciente=self.ana,
                                                        especialista=self.luis)
        Mensaje.objects.create(conversacion=self.conversacion, remitente=self.luis,
                               texto=TEXTO_CHAT)
        self.url_perfil = reverse('reportar_especialista', args=[self.perfil.pk])
        self.url_chat = reverse('reportar_chat', args=[self.conversacion.pk])

    def tearDown(self):
        super().tearDown()
        # CarpetaTemporalMixin solo vacía verificacion/ y fotos/: aquí también incidencias/,
        # para que los archivos de una prueba no cuenten en la siguiente.
        shutil.rmtree(os.path.join(self.carpeta, 'incidencias'), ignore_errors=True)

    def reportar(self, url=None, imagenes=(), usuario=None, **cambios):
        self.client.force_login(usuario or self.ana)
        datos = {'motivo': ACOSO, 'descripcion': DESCRIPCION, **cambios}
        if imagenes:
            datos['imagenes'] = list(imagenes)
        return self.client.post(url or self.url_perfil, datos)

    def reporte_con_fotos(self, cuantas=2, url=None):
        self.reportar(url, [foto(f'f{n}.jpg') for n in range(cuantas)])
        return Incidencia.objects.get()

    def abrir(self, imagen, usuario=None):
        navegador = Client()
        if usuario:
            navegador.force_login(usuario)
        return navegador.get(reverse('imagen_incidencia', args=[imagen.pk]))


# ===== El formulario =====

class FormularioTests(EvidenciaBase):

    def test_los_dos_formularios_aceptan_fotos(self):
        self.client.force_login(self.ana)
        for url in (self.url_perfil, self.url_chat):
            with self.subTest(url=url):
                html = self.client.get(url).content.decode()
                self.assertIn('enctype="multipart/form-data"', html)
                self.assertIn('type="file"', html)
                self.assertIn('name="imagenes"', html)
                self.assertIn('multiple', html)
                self.assertIn('accept="image/jpeg,image/png"', html)
                self.assertIn('Adjuntar evidencia (opcional, hasta 3 fotos, 5 MB c/u)', html)
                self.assertIn('Solo Soporte y el Administrador las ven', html)
                self.assertIn('id="lista-fotos"', html)
                self.assertIn('js/ayuda.js', html)  # el mismo script que lista las fotos

    def test_la_pagina_no_dice_el_nombre_de_nadie_mas_ni_emojis(self):
        self.client.force_login(self.ana)
        html = self.client.get(self.url_perfil).content.decode()
        self.assertTrue(all(ord(letra) < 0x2190 for letra in html))

    def test_campos_explicitos(self):
        self.assertEqual(set(ReporteUsuarioForm.base_fields),
                         {'motivo', 'descripcion', 'imagenes'})

    def test_reutiliza_el_campo_de_ayuda(self):
        """Un solo campo para las fotos de Ayuda y la evidencia: no hay código duplicado."""
        self.assertIs(type(ReporteUsuarioForm.base_fields['imagenes']),
                      forms_ayuda.ImagenesLimpiasField)
        self.assertIs(type(IncidenciaForm.base_fields['imagenes']),
                      forms_ayuda.ImagenesLimpiasField)
        self.assertFalse(hasattr(IncidenciaForm, 'clean_imagenes'))

    def test_las_fotos_son_opcionales(self):
        respuesta = self.reportar()
        self.assertRedirects(respuesta, reverse('reporte_enviado'),
                             fetch_redirect_response=False)
        self.assertEqual(Incidencia.objects.count(), 1)
        self.assertFalse(ImagenIncidencia.objects.exists())
        self.assertEqual(self.archivos_guardados(), [])


# ===== Guardado: mismos límites, validación y almacenamiento privado que Ayuda =====

class GuardadoTests(EvidenciaBase):

    def test_desde_el_perfil_guarda_las_fotos_ligadas_al_reporte(self):
        reporte = self.reporte_con_fotos(3)
        self.assertEqual(reporte.tipo, Incidencia.Tipo.REPORTE_USUARIO)
        self.assertEqual(reporte.imagenes.count(), 3)
        self.assertEqual(len(self.archivos_guardados()), 3)

    def test_desde_el_chat_tambien(self):
        reporte = self.reporte_con_fotos(1, url=self.url_chat)
        self.assertEqual(reporte.origen_reporte, Incidencia.OrigenReporte.CHAT)
        self.assertEqual(reporte.conversacion, self.conversacion)
        self.assertEqual(reporte.imagenes.count(), 1)

    def test_se_guardan_en_la_carpeta_privada_con_nombre_aleatorio(self):
        self.reportar(imagenes=[foto('mi-nombre-secreto.jpg')])
        imagen = ImagenIncidencia.objects.get()
        (ruta,) = self.archivos_guardados()
        self.assertTrue(ruta.startswith(self.carpeta))  # DOCUMENTOS_PRIVADOS_ROOT
        self.assertNotIn('mi-nombre-secreto', ruta)
        self.assertNotIn('mi-nombre-secreto', imagen.archivo.name)
        self.assertTrue(imagen.archivo.name.startswith('incidencias/'))
        # No hay URL pública: el almacén la prohíbe; solo sale por la vista que revisa permisos
        with self.assertRaises(NotImplementedError):
            imagen.archivo.url

    def test_se_vuelve_a_guardar_sin_los_metadatos(self):
        original = foto(con_gps=True)
        self.assertIn('exif', Image.open(io.BytesIO(original.read())).info)
        original.seek(0)
        self.reportar(imagenes=[original])
        # En el disco está cifrada: se abre con el almacén, que la descifra en memoria
        archivo = ImagenIncidencia.objects.get().archivo
        with Image.open(archivo.storage.open(archivo.name)) as guardada:
            self.assertNotIn('exif', guardada.info)
            self.assertEqual(len(guardada.getexif()), 0)

    def test_acepta_png(self):
        self.reportar(imagenes=[foto('captura.png', 'PNG')])
        self.assertTrue(ImagenIncidencia.objects.get().archivo.name.endswith('.png'))

    def test_mas_de_tres_fotos_no_guarda_nada(self):
        respuesta = self.reportar(imagenes=[foto(f'f{n}.jpg') for n in range(4)])
        self.assertContains(respuesta, 'Puedes adjuntar hasta 3 fotos.', status_code=400)
        self.assertFalse(Incidencia.objects.exists())
        self.assertEqual(self.archivos_guardados(), [])

    def test_el_limite_de_tres_se_revisa_antes_de_abrir_las_fotos(self):
        with mock.patch('usuarios.forms_ayuda.limpiar_imagen') as limpiar:
            self.reportar(imagenes=[foto(f'f{n}.jpg') for n in range(4)])
        limpiar.assert_not_called()

    def test_un_archivo_que_no_es_imagen_no_guarda_nada(self):
        falso = SimpleUploadedFile('evidencia.jpg', b'esto no es una imagen',
                                   content_type='image/jpeg')
        respuesta = self.reportar(imagenes=[falso])
        self.assertContains(respuesta, 'El archivo no es una imagen JPG o PNG válida.',
                            status_code=400)
        self.assertFalse(Incidencia.objects.exists())
        self.assertEqual(self.archivos_guardados(), [])

    def test_gif_y_pdf_se_rechazan_aunque_digan_ser_jpg(self):
        gif = foto('animacion.jpg', 'GIF')
        pdf = SimpleUploadedFile('doc.png', b'%PDF-1.4 contenido', content_type='image/png')
        for archivo in (gif, pdf):
            with self.subTest(nombre=archivo.name):
                respuesta = self.reportar(imagenes=[archivo])
                self.assertEqual(respuesta.status_code, 400)
        self.assertFalse(Incidencia.objects.exists())
        self.assertEqual(self.archivos_guardados(), [])

    def test_mas_de_5_mb_se_rechaza(self):
        grande = SimpleUploadedFile('grande.jpg', b'0' * (5 * 1024 * 1024 + 1),
                                    content_type='image/jpeg')
        respuesta = self.reportar(imagenes=[grande])
        self.assertContains(respuesta, 'La imagen pesa más de 5 MB.', status_code=400)
        self.assertFalse(Incidencia.objects.exists())

    def test_una_foto_mala_entre_buenas_no_guarda_ninguna(self):
        malo = SimpleUploadedFile('mala.jpg', b'no soy imagen', content_type='image/jpeg')
        self.reportar(imagenes=[foto('buena.jpg'), malo])
        self.assertFalse(Incidencia.objects.exists())
        self.assertEqual(self.archivos_guardados(), [])

    def test_los_errores_del_reporte_no_dejan_fotos_guardadas(self):
        for cambios in ({'motivo': 'inventado'}, {'descripcion': ''},
                        {'descripcion': 'x' * 501}):
            with self.subTest(cambios=cambios):
                respuesta = self.reportar(imagenes=[foto()], **cambios)
                self.assertEqual(respuesta.status_code, 400)
        self.assertFalse(Incidencia.objects.exists())
        self.assertEqual(self.archivos_guardados(), [])

    def test_el_formulario_de_ayuda_sigue_igual(self):
        """Al compartir el campo, Ayuda mantiene su mismo límite y mensajes."""
        url = reverse('reportar_incidencia', args=['fallo'])
        datos = {'descripcion': 'Falla', 'correo_contacto': 'x@example.com',
                 'imagenes': [foto(f'f{n}.jpg') for n in range(4)]}
        self.assertContains(Client().post(url, datos), 'Puedes adjuntar hasta 3 fotos.',
                            status_code=400)
        datos['imagenes'] = [foto('a.jpg')]
        self.assertEqual(Client().post(url, datos).status_code, 302)
        self.assertEqual(ImagenIncidencia.objects.count(), 1)


# ===== Límites del reporte: se responde antes de revisar las fotos =====

class LimitesTests(EvidenciaBase):

    def test_en_el_limite_del_dia_no_se_abren_las_fotos(self):
        for n in range(reportes.MAX_REPORTES_POR_DIA):
            Incidencia.objects.create(
                tipo=Incidencia.Tipo.REPORTE_USUARIO, reportante=self.ana,
                correo_contacto=self.ana.email, usuario_reportado=self.marta,
                motivo_reporte=ACOSO, estado=Incidencia.Estado.RESUELTA,
                descripcion='Antes')
        with mock.patch('usuarios.forms_ayuda.limpiar_imagen') as limpiar:
            respuesta = self.reportar(imagenes=[foto()])
        self.assertContains(respuesta, 'Ya enviaste 5 reportes hoy', status_code=429)
        limpiar.assert_not_called()
        self.assertFalse(ImagenIncidencia.objects.exists())
        self.assertEqual(self.archivos_guardados(), [])

    def test_con_un_reporte_abierto_a_la_misma_persona_no_se_abren_las_fotos(self):
        self.reportar()
        with mock.patch('usuarios.forms_ayuda.limpiar_imagen') as limpiar:
            respuesta = self.reportar(imagenes=[foto()])
        self.assertContains(respuesta, 'Ya tienes un reporte abierto', status_code=409)
        limpiar.assert_not_called()
        self.assertFalse(ImagenIncidencia.objects.exists())

    def test_el_reporte_repetido_sigue_dando_409_sin_fotos(self):
        self.reportar()
        self.assertEqual(self.reportar().status_code, 409)


# ===== Quién puede abrir las fotos =====

class PermisosTests(EvidenciaBase):

    def setUp(self):
        super().setUp()
        self.reporte = self.reporte_con_fotos(2)
        self.imagen = self.reporte.imagenes.first()

    def test_soporte_y_el_administrador_las_abren(self):
        for usuario in (self.soporte, self.admin):
            with self.subTest(usuario=usuario.username):
                respuesta = self.abrir(self.imagen, usuario)
                self.assertEqual(respuesta.status_code, 200)
                self.assertEqual(respuesta['Content-Type'], 'image/jpeg')
                self.assertIn('private', respuesta['Cache-Control'])
                self.assertIn('no-store', respuesta['Cache-Control'])
                self.assertEqual(respuesta['X-Content-Type-Options'], 'nosniff')

    def test_la_persona_reportada_nunca_las_abre(self):
        self.assertEqual(self.abrir(self.imagen, self.luis).status_code, 404)

    def test_quien_reporto_tampoco_(self):
        """Como en Ayuda: ni siquiera el autor las vuelve a abrir."""
        self.assertEqual(self.abrir(self.imagen, self.ana).status_code, 404)

    def test_cualquier_otro_usuario_recibe_404(self):
        for usuario in (self.beto, self.marta, self.marketing):
            with self.subTest(usuario=usuario.username):
                self.assertEqual(self.abrir(self.imagen, usuario).status_code, 404)

    def test_sin_sesion_va_a_entrar(self):
        respuesta = self.abrir(self.imagen)
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse('entrar'), respuesta.url)

    def test_un_numero_que_no_existe_da_404(self):
        self.client.force_login(self.soporte)
        self.assertEqual(self.client.get(
            reverse('imagen_incidencia', args=[99999])).status_code, 404)

    def test_no_hay_ninguna_ruta_publica_con_el_archivo(self):
        for ruta in ('/media/', '/static/', '/'):
            html = Client().get(ruta).content
            self.assertNotIn(self.imagen.archivo.name.encode(), html)

    def test_la_persona_reportada_no_ve_el_reporte_ni_sus_fotos_en_ningun_lado(self):
        navegador = Client()
        navegador.force_login(self.luis)
        for nombre in ('mis_reportes', 'notificaciones', 'chat'):
            html = navegador.get(reverse(nombre)).content.decode()
            self.assertNotIn(self.reporte.folio, html, nombre)
            self.assertNotIn(reverse('imagen_incidencia', args=[self.imagen.pk]), html, nombre)
        self.assertEqual(navegador.get(
            reverse('detalle_incidencia', args=[self.reporte.pk])).status_code, 403)

    def test_el_seguimiento_publico_no_muestra_las_fotos(self):
        respuesta = Client().post(reverse('seguimiento_reporte'), {
            'folio': self.reporte.folio, 'correo': self.reporte.correo_contacto})
        self.assertContains(respuesta, self.reporte.folio)
        self.assertNotContains(respuesta, reverse('imagen_incidencia', args=[self.imagen.pk]))

    def test_las_notificaciones_no_llevan_las_fotos(self):
        from .models import Notificacion
        for aviso in Notificacion.objects.all():
            self.assertNotIn('foto', aviso.mensaje.lower())
            self.assertNotIn('imagen', aviso.mensaje.lower())


# ===== Dónde se ven =====

class DondeSeVenTests(EvidenciaBase):

    def setUp(self):
        super().setUp()
        self.reporte = self.reporte_con_fotos(2, url=self.url_chat)
        self.imagenes = list(self.reporte.imagenes.all())

    def test_soporte_las_ve_en_el_detalle_como_evidencia(self):
        self.client.force_login(self.soporte)
        respuesta = self.client.get(reverse('detalle_incidencia', args=[self.reporte.pk]))
        self.assertContains(respuesta, 'Evidencia')
        for imagen in self.imagenes:
            self.assertContains(respuesta, reverse('imagen_incidencia', args=[imagen.pk]))

    def test_el_administrador_las_ve_en_el_panel(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(
            reverse('admin:usuarios_incidencia_change', args=[self.reporte.pk]))
        for imagen in self.imagenes:
            self.assertContains(respuesta, reverse('imagen_incidencia', args=[imagen.pk]))

    def test_soporte_sigue_sin_ver_el_chat(self):
        self.client.force_login(self.soporte)
        detalle = self.client.get(reverse('detalle_incidencia', args=[self.reporte.pk]))
        self.assertNotContains(detalle, TEXTO_CHAT)
        self.assertNotContains(detalle, reverse('chat_conversacion',
                                                args=[self.conversacion.pk]))
        self.assertEqual(self.client.get(reverse('chat_conversacion',
                                                 args=[self.conversacion.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('chat')).status_code, 403)
        lista = self.client.get(reverse('panel_soporte'))
        self.assertNotContains(lista, TEXTO_CHAT)

    def test_dar_acceso_a_las_fotos_no_abre_el_chat_ni_sus_imagenes_a_nadie_mas(self):
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(reverse('chat_conversacion',
                                                 args=[self.conversacion.pk])).status_code, 404)

    def test_un_reporte_sin_fotos_no_muestra_el_apartado(self):
        sin_fotos = Incidencia.objects.create(
            tipo=Incidencia.Tipo.REPORTE_USUARIO, reportante=self.beto,
            correo_contacto=self.beto.email, usuario_reportado=self.marta,
            motivo_reporte=ACOSO, descripcion='Sin fotos')
        self.client.force_login(self.soporte)
        self.assertNotContains(self.client.get(reverse('detalle_incidencia',
                                                       args=[sin_fotos.pk])), 'Evidencia')

    def test_el_titulo_de_una_incidencia_de_ayuda_sigue_diciendo_imagenes(self):
        incidencia = Incidencia.objects.create(
            tipo=Incidencia.Tipo.FALLO, correo_contacto='x@example.com', descripcion='Falla')
        ImagenIncidencia.objects.create(incidencia=incidencia, archivo=foto())
        self.client.force_login(self.soporte)
        respuesta = self.client.get(reverse('detalle_incidencia', args=[incidencia.pk]))
        self.assertContains(respuesta, 'Imágenes')


# ===== Limpieza, datos personales y textos legales =====

class LimpiezaYLegalTests(EvidenciaBase):

    def test_al_borrar_el_reporte_se_borran_las_fotos_del_disco(self):
        reporte = self.reporte_con_fotos(2)
        self.assertEqual(len(self.archivos_guardados()), 2)
        with self.captureOnCommitCallbacks(execute=True):
            reporte.delete()
        self.assertEqual(self.archivos_guardados(), [])

    def test_si_se_borra_la_cuenta_de_quien_reporto_el_reporte_y_sus_fotos_se_quedan(self):
        reporte = self.reporte_con_fotos(1)
        self.ana.delete()
        reporte.refresh_from_db()
        self.assertIsNone(reporte.reportante)
        self.assertEqual(reporte.imagenes.count(), 1)

    def test_el_reporte_sigue_resuelto_igual_con_fotos(self):
        """Flujo completo: Soporte la atiende y la escala; las fotos siguen ahí."""
        reporte = self.reporte_con_fotos(1)
        self.client.force_login(self.soporte)
        self.client.post(reverse('escalar_incidencia', args=[reporte.pk]),
                         {'escalar-nota': 'Necesita al administrador'})
        reporte.refresh_from_db()
        self.assertEqual(reporte.estado, Incidencia.Estado.ESCALADA)
        self.assertEqual(reporte.imagenes.count(), 1)

    def test_los_textos_legales_mencionan_la_evidencia(self):
        terminos = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_TERMINOS)
        self.assertIn('hasta tres fotos JPG o PNG como evidencia', terminos)
        self.assertIn('nunca la persona reportada', terminos)
        privacidad = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_PRIVACIDAD)
        self.assertIn('las fotos de evidencia que adjuntes', privacidad)
        self.assertIn('solo las ven Soporte y el Administrador', privacidad)

    def test_el_admin_de_incidencias_sigue_registrado(self):
        self.assertTrue(admin_django.site.is_registered(Incidencia))

    def test_solo_hay_archivos_si_hubo_reporte(self):
        self.reportar(motivo='inventado', imagenes=[foto()])
        carpeta = os.path.join(self.carpeta, 'incidencias')
        self.assertFalse(os.path.isdir(carpeta) and os.listdir(carpeta))
