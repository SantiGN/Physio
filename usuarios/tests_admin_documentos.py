"""Panel interno con archivos de la carpeta privada (rama fix/panel-y-leyendas).

El error: al abrir en el panel el perfil de un especialista con foto, Django mostraba el
campo de archivo con su widget normal, que llama a url(). Los archivos privados no tienen
URL (usuarios/almacen.py) y salía NotImplementedError. Ahora esos campos se quitan del
formulario (ArchivosPrivadosMixin en usuarios/admin.py) y se muestran en solo lectura como
enlace a la vista protegida que revisa permisos.

Las pruebas entran como superusuario con el doble factor ACTIVADO y VERIFICADO (el alta
completa, igual que una persona), así no se saltan nada del panel.

Correr solo estas: python manage.py test usuarios.tests_admin_documentos --noinput
"""
import pyotp
from django.contrib import admin
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from django.db import models

from . import doble_factor
from .almacen import AlmacenDocumentos, descifrar
from .models import ImagenIncidencia, Incidencia, PerfilEspecialista, SolicitudVerificacion
from .tests import crear_especialista, imagen_en_memoria
from .tests_seguridad_2 import CarpetaPrivadaTemporal, crear_admin


def campos_privados(modelo):
    """Campos de archivo guardados en la carpeta privada (sin URL pública)."""
    return {campo.name for campo in modelo._meta.concrete_fields
            if isinstance(campo, models.FileField)
            and isinstance(campo.storage, AlmacenDocumentos)}


@override_settings(DOBLE_FACTOR_ADMIN=True)
class PanelConArchivosPrivadosTests(CarpetaPrivadaTemporal, TestCase):

    def setUp(self):
        super().setUp()
        self.admin = crear_admin()
        self.activar_doble_factor()

        # Especialista con foto de perfil, título y cédula (como ejemplo_laura)
        self.perfil = crear_especialista('laura', 'Laura', 'Prueba', municipio='Zapopan')
        self.perfil.foto.save('foto.jpg', imagen_en_memoria())
        self.solicitud = SolicitudVerificacion.objects.create(
            especialista=self.perfil.usuario, numero_cedula='1234567',
            ruta_titulo=imagen_en_memoria(nombre='titulo.jpg'),
            ruta_cedula=imagen_en_memoria('PNG', 'cedula.png'))
        # Incidencia (reporte) con una imagen de evidencia cifrada
        self.incidencia = Incidencia.objects.create(
            tipo=Incidencia.Tipo.FALLO, estado=Incidencia.Estado.ESCALADA,
            descripcion='Algo pasó', correo_contacto='persona@correo-privado.example')
        self.imagen = ImagenIncidencia.objects.create(
            incidencia=self.incidencia, archivo=imagen_en_memoria())

    def activar_doble_factor(self):
        """Alta completa del doble factor: después de esto la sesión ya está verificada."""
        self.client.force_login(self.admin)
        self.client.get(reverse('doble_factor_activar'))
        secreto = descifrar(
            self.client.session[doble_factor.CLAVE_SECRETO_PENDIENTE].encode()).decode()
        respuesta = self.client.post(reverse('doble_factor_activar'),
                                     {'codigo': pyotp.TOTP(secreto).now()})
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(doble_factor.tiene_doble_factor(self.admin))
        self.assertEqual(self.client.session[doble_factor.CLAVE_SESION], self.admin.pk)

    def nombres_en_disco(self):
        """Los nombres aleatorios de los archivos: nunca deben salir en el HTML."""
        return [self.perfil.foto.name, self.solicitud.ruta_titulo.name,
                self.solicitud.ruta_cedula.name, self.imagen.archivo.name]

    def abrir(self, url, estado=200):
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.status_code, estado, url)
        html = respuesta.content.decode()
        for nombre in self.nombres_en_disco():
            self.assertNotIn(nombre, html)  # ningún enlace directo al archivo
        return html

    # --- Perfil del especialista (foto de perfil) ---

    def test_editar_perfil_con_foto_no_falla_y_muestra_el_enlace_protegido(self):
        html = self.abrir(reverse('admin:usuarios_perfilespecialista_change',
                                  args=[self.perfil.pk]))
        self.assertIn(f'href="{reverse("foto_perfil", args=[self.perfil.pk])}"', html)
        self.assertIn('Ver la foto de perfil', html)
        self.assertNotIn('name="foto"', html)  # no se sube desde aquí (sin limpiar_imagen)

    def test_editar_perfil_se_puede_guardar_sin_tocar_la_foto(self):
        url = reverse('admin:usuarios_perfilespecialista_change', args=[self.perfil.pk])
        formulario = self.client.get(url).context['adminform'].form
        # Lo que mandaría el navegador con el formulario tal como está (casillas sin
        # marcar no se mandan; vacíos como texto vacío)
        datos = {}
        for campo in formulario:
            valor = campo.value()
            if valor is True:
                datos[campo.html_name] = 'on'
            elif valor not in (None, False):
                datos[campo.html_name] = valor
        datos['especialidad'] = 'Fisioterapia deportiva'
        respuesta = self.client.post(url, datos)
        errores = respuesta.context['adminform'].form.errors if respuesta.context else None
        self.assertEqual(respuesta.status_code, 302, errores)
        self.perfil.refresh_from_db()
        self.assertEqual(self.perfil.especialidad, 'Fisioterapia deportiva')
        self.assertTrue(self.perfil.foto)  # la foto sigue ahí

    def test_alta_de_perfil_no_tiene_campo_para_subir_foto(self):
        html = self.abrir(reverse('admin:usuarios_perfilespecialista_add'))
        self.assertNotIn('name="foto"', html)
        self.assertIn('Sin foto', html)

    def test_lista_de_perfiles(self):
        self.abrir(reverse('admin:usuarios_perfilespecialista_changelist'))

    # --- Solicitudes de verificación (título y cédula cifrados) ---

    def test_editar_solicitud_enlaza_a_ver_documento(self):
        html = self.abrir(reverse('admin:usuarios_solicitudverificacion_change',
                                  args=[self.solicitud.pk]))
        for tipo in ('titulo', 'cedula'):
            self.assertIn(f'href="{reverse("ver_documento", args=[self.solicitud.pk, tipo])}"',
                          html)
        self.assertNotIn('name="ruta_titulo"', html)
        self.assertNotIn('name="ruta_cedula"', html)

    def test_alta_de_solicitud_no_existe_en_el_panel(self):
        self.abrir(reverse('admin:usuarios_solicitudverificacion_add'), estado=403)

    def test_lista_de_solicitudes(self):
        html = self.abrir(reverse('admin:usuarios_solicitudverificacion_changelist'))
        self.assertIn(reverse('ver_documento', args=[self.solicitud.pk, 'titulo']), html)

    def test_ver_documento_funciona_con_el_doble_factor_verificado(self):
        respuesta = self.client.get(reverse('ver_documento', args=[self.solicitud.pk, 'titulo']))
        self.assertEqual(respuesta.status_code, 200)
        respuesta = self.client.get(reverse('foto_perfil', args=[self.perfil.pk]))
        self.assertEqual(respuesta.status_code, 200)

    # --- Incidencias y reportes (imágenes y evidencia cifradas) ---

    def test_editar_incidencia_enlaza_a_imagen_incidencia(self):
        html = self.abrir(reverse('admin:usuarios_incidencia_change', args=[self.incidencia.pk]))
        self.assertIn(f'href="{reverse("imagen_incidencia", args=[self.imagen.pk])}"', html)

    def test_alta_de_incidencia_no_existe_en_el_panel(self):
        self.abrir(reverse('admin:usuarios_incidencia_add'), estado=403)

    def test_lista_de_incidencias(self):
        self.abrir(reverse('admin:usuarios_incidencia_changelist') + '?estado=todas')

    # --- Ninguna pantalla del panel muestra un archivo privado con el widget de Django ---

    def test_ningun_panel_muestra_un_archivo_privado_directo(self):
        """Revisa TODOS los modelos registrados (también los inlines): ningún campo de la
        carpeta privada puede estar en el formulario, en solo lectura ni en la lista.
        Si alguien agrega un modelo nuevo con documentos, esta prueba lo avisa."""
        peticion = RequestFactory().get('/')
        peticion.user = self.admin
        revisados = set()
        for modelo, panel in admin.site._registry.items():
            paneles = [panel] + [inline(modelo, admin.site) for inline in panel.inlines]
            for p in paneles:
                privados = set(campos_privados(p.model))
                if not privados:
                    continue
                revisados.add(p.model)
                with self.subTest(panel=type(p).__name__):
                    formulario = p.get_form(peticion) if p is panel else p.get_formset(
                        peticion).form
                    self.assertFalse(privados & set(formulario.base_fields))
                    self.assertFalse(privados & set(p.get_readonly_fields(peticion)))
                    if p is panel:
                        self.assertFalse(privados & set(p.get_list_display(peticion)))
        self.assertEqual(revisados, {PerfilEspecialista, SolicitudVerificacion})
