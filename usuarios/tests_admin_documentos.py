"""Panel interno con archivos de la carpeta privada (rama fix/panel-y-leyendas).

El error: al abrir en el panel el perfil de un especialista con foto, Django mostraba el
campo de archivo con su widget normal, que llama a url(). Los archivos privados no tienen
URL (usuarios/almacen.py) y salía NotImplementedError. Ahora esos campos se quitan del
formulario (ArchivosPrivadosMixin en usuarios/admin.py) y se muestran en solo lectura como
enlace a la vista protegida que revisa permisos.

Las pruebas entran como superusuario con el doble factor ACTIVADO y VERIFICADO (el alta
completa, igual que una persona), así no se saltan nada del panel.

QuitarFotoTests: el botón "Quitar foto de perfil" del detalle y la acción de la lista.

Correr solo estas: python manage.py test usuarios.tests_admin_documentos --noinput
"""
import pyotp
from django.contrib import admin
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.messages import get_messages
from django.db import models
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse

from . import doble_factor
from .almacen import AlmacenDocumentos, almacen_documentos, descifrar
from .models import (
    ImagenIncidencia, Incidencia, Notificacion, PerfilEspecialista, RegistroAuditoria,
    SolicitudVerificacion, Usuario,
)
from .tests import crear_especialista, imagen_en_memoria
from .tests_seguridad_2 import CarpetaPrivadaTemporal, crear_admin, crear_usuario


def campos_privados(modelo):
    """Campos de archivo guardados en la carpeta privada (sin URL pública)."""
    return {campo.name for campo in modelo._meta.concrete_fields
            if isinstance(campo, models.FileField)
            and isinstance(campo.storage, AlmacenDocumentos)}


@override_settings(DOBLE_FACTOR_ADMIN=True)
class PanelBase(CarpetaPrivadaTemporal, TestCase):
    """Administradora con doble factor, especialista con foto, título y cédula, e
    incidencia con imagen. Sin pruebas propias: las heredan las clases de abajo."""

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

    def activar_doble_factor(self, usuario=None, cliente=None):
        """Alta completa del doble factor: después de esto la sesión ya está verificada."""
        usuario, cliente = usuario or self.admin, cliente or self.client
        cliente.force_login(usuario)
        cliente.get(reverse('doble_factor_activar'))
        secreto = descifrar(
            cliente.session[doble_factor.CLAVE_SECRETO_PENDIENTE].encode()).decode()
        respuesta = cliente.post(reverse('doble_factor_activar'),
                                 {'codigo': pyotp.TOTP(secreto).now()})
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(doble_factor.tiene_doble_factor(usuario))
        self.assertEqual(cliente.session[doble_factor.CLAVE_SESION], usuario.pk)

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


class PanelConArchivosPrivadosTests(PanelBase):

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
        peticion.session = {doble_factor.CLAVE_SESION: self.admin.pk}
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


MOTIVO = {'motivo': 'no_es_la_persona'}


class QuitarFotoTests(PanelBase):
    """Quitar una foto de perfil inapropiada desde el panel (sin reporte)."""

    def setUp(self):
        super().setUp()
        self.archivo = self.perfil.foto.name
        self.detalle = reverse('admin:usuarios_perfilespecialista_change', args=[self.perfil.pk])
        self.lista = reverse('admin:usuarios_perfilespecialista_changelist')
        self.url = reverse('admin:usuarios_perfilespecialista_quitar_foto', args=[self.perfil.pk])

    # --- Ayudas ---

    def sigue_la_foto(self):
        self.perfil.refresh_from_db()
        self.assertEqual(self.perfil.foto.name, self.archivo)
        self.assertTrue(almacen_documentos.exists(self.archivo))
        self.assertFalse(RegistroAuditoria.objects.filter(
            accion=RegistroAuditoria.Accion.QUITAR_FOTO).exists())

    def quitar(self, cliente=None, **motivo):
        """POST de confirmación del botón del detalle (ejecuta lo que espera al commit).
        Por defecto con un motivo de la lista (es obligatorio)."""
        with self.captureOnCommitCallbacks(execute=True):
            return (cliente or self.client).post(self.url, motivo or MOTIVO)

    def accion_lista(self, *perfiles, confirmar=False, **motivo):
        datos = {'action': 'quitar_foto', ACTION_CHECKBOX_NAME: [p.pk for p in perfiles]}
        if confirmar:
            datos['confirmar'] = '1'
            datos.update(motivo or MOTIVO)
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(self.lista, datos)

    def mensajes(self, respuesta):
        return [str(m) for m in get_messages(respuesta.wsgi_request)]

    def perfil_sin_foto(self):
        otro = crear_especialista('pepe', 'Pepe', 'Prueba', municipio='Zapopan')
        self.assertFalse(otro.foto)
        return otro

    # --- Botón del detalle ---

    def test_el_detalle_muestra_el_boton_junto_al_enlace(self):
        html = self.client.get(self.detalle).content.decode()
        self.assertIn('Ver la foto de perfil', html)
        self.assertIn(f'href="{self.url}"', html)
        self.assertIn('Quitar foto de perfil</a>', html)
        self.assertLess(html.index('Ver la foto de perfil'), html.index('Quitar foto de perfil'))

    def test_sin_foto_no_hay_boton(self):
        otro = self.perfil_sin_foto()
        html = self.client.get(reverse('admin:usuarios_perfilespecialista_change',
                                       args=[otro.pk])).content.decode()
        self.assertIn('Sin foto', html)
        self.assertNotIn('Quitar foto de perfil</a>', html)

    def test_abrir_el_boton_solo_pide_confirmacion(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, 'admin/usuarios/perfilespecialista/quitar_foto.html')
        self.assertContains(respuesta, 'Confirmar: quitar foto')
        self.assertContains(respuesta, 'Laura Prueba')
        self.assertContains(respuesta, 'csrfmiddlewaretoken')
        self.assertNotContains(respuesta, self.archivo)  # ni el nombre del archivo
        self.sigue_la_foto()

    def test_confirmar_quita_la_foto_y_borra_el_archivo(self):
        respuesta = self.quitar()
        self.assertRedirects(respuesta, self.detalle, fetch_redirect_response=False)
        self.perfil.refresh_from_db()
        self.assertFalse(self.perfil.foto)
        self.assertFalse(almacen_documentos.exists(self.archivo))
        self.assertIn('Se quitó la foto de 1 perfil(es). Ahora se muestran sus iniciales.',
                      self.mensajes(respuesta))

    def test_el_perfil_publico_muestra_las_iniciales(self):
        url_foto = reverse('foto_perfil', args=[self.perfil.pk])
        publico = reverse('perfil_especialista', args=[self.perfil.pk])
        self.assertIn(url_foto, Client().get(publico).content.decode())
        self.quitar()
        html = Client().get(publico).content.decode()
        self.assertNotIn(url_foto, html)
        self.assertEqual(Client().get(url_foto).status_code, 404)

    def test_queda_en_auditoria_y_en_el_registro_de_seguridad(self):
        with self.assertLogs('seguridad', 'INFO') as registro:
            self.quitar()
        auditoria = RegistroAuditoria.objects.get(accion=RegistroAuditoria.Accion.QUITAR_FOTO)
        self.assertEqual(auditoria.admin, self.admin)
        self.assertEqual(auditoria.admin_usuario, self.admin.username)
        self.assertEqual((auditoria.tipo_objeto, auditoria.objeto_id),
                         ('perfilespecialista', self.perfil.pk))
        self.assertIsNotNone(auditoria.fecha_hora)
        lineas = '\n'.join(registro.output)
        self.assertIn(f'admin_quitar_foto ip=127.0.0.1 usuario_id={self.admin.pk} '
                      f'perfil_id={self.perfil.pk} motivo=no_es_la_persona', lineas)
        self.assertIn('accion=quitar_foto', lineas)  # la copia de la auditoría
        self.assertNotIn(self.archivo, lineas)  # nunca el archivo ni la imagen

    # --- Motivo obligatorio y aviso al especialista (feature/pendientes-demo) ---

    def avisos(self):
        return Notificacion.objects.filter(usuario=self.perfil.usuario)

    def test_la_confirmacion_pide_el_motivo_con_sus_opciones(self):
        respuesta = self.client.get(self.url)
        for valor, texto in (('ofensiva', 'Lenguaje o imagen ofensiva'),
                             ('no_es_la_persona', 'No es una foto de la persona'),
                             ('datos_personales', 'Muestra datos personales'),
                             ('otro', 'Otro')):
            with self.subTest(motivo=valor):
                self.assertContains(respuesta, f'value="{valor}"')
                self.assertContains(respuesta, texto)
        self.assertContains(respuesta, 'name="detalle"')

    def test_sin_motivo_no_quita_nada(self):
        for datos in ({}, {'motivo': ''}, {'motivo': 'inventado'}):
            with self.subTest(datos=datos):
                with self.captureOnCommitCallbacks(execute=True):
                    respuesta = self.client.post(self.url, datos)
                self.assertEqual(respuesta.status_code, 400)
                self.assertTemplateUsed(respuesta,
                                        'admin/usuarios/perfilespecialista/quitar_foto.html')
                self.sigue_la_foto()
        self.assertFalse(self.avisos().exists())

    def test_otro_sin_explicar_no_quita_nada(self):
        for detalle in ('', '   ', 'corto'):
            with self.subTest(detalle=detalle):
                respuesta = self.quitar(motivo='otro', detalle=detalle)
                self.assertEqual(respuesta.status_code, 400)
                # En el HTML las comillas salen escapadas: se revisa el error del formulario
                errores = respuesta.context['form'].errors['detalle']
                self.assertIn('Si eliges "Otro", explica el motivo', errores[0])
                self.sigue_la_foto()
        self.assertFalse(self.avisos().exists())

    def test_avisa_al_especialista_con_el_motivo_y_enlace_a_mi_perfil(self):
        """Antes no se avisaba (test_no_avisa_al_especialista_todavia): ahora hay un tipo
        de notificación para esto (migración 0029)."""
        self.quitar()
        aviso = self.avisos().get()
        self.assertEqual(aviso.tipo, Notificacion.Tipo.FOTO_RETIRADA)
        self.assertEqual(aviso.get_tipo_display(), 'Foto de perfil retirada')
        self.assertEqual(aviso.mensaje, 'Retiramos tu foto de perfil. Motivo: No es una foto '
                                        'de la persona. Puedes subir otra en Mi perfil.')
        self.assertFalse(aviso.leida)
        from .notificaciones import enlace_de
        self.assertEqual(enlace_de(aviso), reverse('mi_perfil'))
        # Solo a él: ni a la administradora ni a nadie más
        self.assertEqual(Notificacion.objects.count(), 1)

    def test_con_otro_el_aviso_lleva_el_texto_escrito(self):
        self.quitar(motivo='otro', detalle='La foto tiene un logotipo de otra clínica.')
        self.assertEqual(self.avisos().get().mensaje,
                         'Retiramos tu foto de perfil. Motivo: La foto tiene un logotipo de '
                         'otra clínica. Puedes subir otra en Mi perfil.')

    def test_con_un_motivo_de_la_lista_se_ignora_el_texto_libre(self):
        self.quitar(motivo='ofensiva', detalle='Esto no se debe guardar en ningún lado')
        self.assertEqual(self.avisos().get().mensaje,
                         'Retiramos tu foto de perfil. Motivo: Lenguaje o imagen ofensiva. '
                         'Puedes subir otra en Mi perfil.')

    def test_el_aviso_se_ve_escapado_en_la_campana_y_lleva_a_mi_perfil(self):
        self.quitar(motivo='otro', detalle='<script>alert(1)</script> no permitida')
        especialista = Client()
        especialista.force_login(self.perfil.usuario)
        html = especialista.get(reverse('notificaciones')).content.decode()
        self.assertIn('Foto de perfil retirada', html)
        self.assertIn('&lt;script&gt;', html)
        self.assertNotIn('<script>alert(1)</script>', html)

    def test_la_auditoria_no_cambia_y_no_guarda_el_motivo(self):
        """Decisión del equipo: el motivo NO va en RegistroAuditoria (sigue igual); la
        categoría queda en el historial del panel y en el registro de seguridad."""
        self.quitar(motivo='otro', detalle='Texto libre que no va en la auditoría')
        auditoria = RegistroAuditoria.objects.get(accion=RegistroAuditoria.Accion.QUITAR_FOTO)
        for campo in RegistroAuditoria._meta.concrete_fields:
            self.assertNotIn('Texto libre', str(getattr(auditoria, campo.attname)))
        from django.contrib.admin.models import LogEntry
        historial = LogEntry.objects.get(object_id=str(self.perfil.pk))
        self.assertIn('Motivo: Otro.', historial.get_change_message())
        self.assertNotIn('Texto libre', historial.get_change_message())

    def test_si_ya_no_tenia_foto_no_hay_aviso(self):
        self.quitar()
        self.quitar()  # la segunda vez el perfil ya no tiene foto
        self.assertEqual(self.avisos().count(), 1)

    def test_la_accion_de_la_lista_tambien_pide_el_motivo(self):
        respuesta = self.accion_lista(self.perfil, confirmar=True, motivo='')
        self.assertEqual(respuesta.status_code, 400)
        self.assertContains(respuesta, 'Elige el motivo.', status_code=400)
        # Reenvía las casillas y la acción para volver a intentarlo
        self.assertContains(respuesta, f'value="{self.perfil.pk}"', status_code=400)
        self.sigue_la_foto()
        self.assertFalse(self.avisos().exists())

    def test_la_accion_de_la_lista_avisa_a_cada_especialista(self):
        otro = crear_especialista('rosa', 'Rosa', 'Prueba', municipio='Zapopan')
        otro.foto.save('foto.jpg', imagen_en_memoria())  # su propia foto
        self.accion_lista(self.perfil, otro, confirmar=True, motivo='datos_personales')
        for perfil in (self.perfil, otro):
            with self.subTest(perfil=perfil.usuario.username):
                aviso = Notificacion.objects.get(usuario=perfil.usuario)
                self.assertIn('Motivo: Muestra datos personales.', aviso.mensaje)

    def test_perfil_sin_foto_no_hace_nada(self):
        otro = self.perfil_sin_foto()
        url = reverse('admin:usuarios_perfilespecialista_quitar_foto', args=[otro.pk])
        for metodo in (self.client.get, self.client.post):
            respuesta = metodo(url)
            self.assertRedirects(respuesta, reverse(
                'admin:usuarios_perfilespecialista_change', args=[otro.pk]),
                fetch_redirect_response=False)
            self.assertIn('Este perfil no tiene foto.', self.mensajes(respuesta))
        self.assertFalse(RegistroAuditoria.objects.filter(
            accion=RegistroAuditoria.Accion.QUITAR_FOTO).exists())

    def test_perfil_que_no_existe_da_404(self):
        url = reverse('admin:usuarios_perfilespecialista_quitar_foto', args=[999999])
        self.assertEqual(self.client.post(url).status_code, 404)

    # --- Acción de la lista ---

    def test_la_accion_esta_en_la_lista(self):
        self.assertContains(self.client.get(self.lista),
                            '<option value="quitar_foto">Quitar foto de perfil</option>')

    def test_accion_sin_confirmar_solo_muestra_la_confirmacion(self):
        respuesta = self.accion_lista(self.perfil)
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, 'admin/usuarios/perfilespecialista/quitar_foto.html')
        self.assertContains(respuesta, '<input type="hidden" name="confirmar" value="1">',
                            html=True)
        self.sigue_la_foto()

    def test_accion_con_confirmacion_quita_las_fotos(self):
        sin_foto = self.perfil_sin_foto()
        respuesta = self.accion_lista(self.perfil, sin_foto, confirmar=True)
        self.assertEqual(respuesta.status_code, 302)
        self.perfil.refresh_from_db()
        self.assertFalse(self.perfil.foto)
        self.assertFalse(almacen_documentos.exists(self.archivo))
        self.assertEqual(RegistroAuditoria.objects.filter(
            accion=RegistroAuditoria.Accion.QUITAR_FOTO).count(), 1)

    def test_accion_con_perfiles_sin_foto_avisa(self):
        respuesta = self.accion_lista(self.perfil_sin_foto(), confirmar=True)
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn('Ninguno de los perfiles elegidos tiene foto.', self.mensajes(respuesta))

    # --- Quién puede ---

    def test_sin_token_csrf_no_se_quita(self):
        # La misma sesión verificada de la administradora, pero revisando el token CSRF
        cliente = Client(enforce_csrf_checks=True)
        cliente.cookies = self.client.cookies
        self.assertEqual(cliente.get(self.url).status_code, 200)  # la sesión sí sirve
        self.assertEqual(cliente.post(self.url).status_code, 403)
        self.sigue_la_foto()

    def test_admin_sin_doble_factor_verificado_no_puede(self):
        cliente = Client()
        cliente.force_login(self.admin)  # sesión nueva: aún no escribe su código
        for respuesta in (cliente.get(self.url), cliente.post(self.url)):
            self.assertEqual(respuesta.status_code, 302)
            self.assertTrue(respuesta['Location'].startswith(reverse('doble_factor_verificar')))
        self.sigue_la_foto()

    def test_soporte_con_doble_factor_no_puede(self):
        """Soporte (aunque sea staff y superusuario) no es "el Administrador": 403 y sin
        botón ni acción."""
        soporte = crear_usuario('sofi', Usuario.Rol.SOPORTE, is_staff=True, is_superuser=True)
        cliente = Client()
        self.activar_doble_factor(soporte, cliente)
        self.assertEqual(cliente.get(self.url).status_code, 403)
        self.assertEqual(cliente.post(self.url).status_code, 403)
        detalle = cliente.get(self.detalle)
        self.assertContains(detalle, 'Ver la foto de perfil')
        self.assertNotContains(detalle, 'Quitar foto de perfil</a>')
        self.assertNotContains(cliente.get(self.lista), 'value="quitar_foto"')
        self.sigue_la_foto()

    def test_sin_sesion_o_sin_staff_no_puede(self):
        especialista = Client()
        especialista.force_login(self.perfil.usuario)
        for cliente in (Client(), especialista):
            respuesta = cliente.post(self.url)
            self.assertEqual(respuesta.status_code, 302)
            self.assertNotIn(self.detalle, respuesta['Location'])
        self.sigue_la_foto()
