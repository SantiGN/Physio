"""Pruebas de las palabras marcadas en el chat: alerta silenciosa para el administrador.

La lista está en palabras_marcadas.txt (se relee sola al cambiar). Si un mensaje trae una
palabra o frase de la lista, el mensaje se envía normal y el administrador recibe una alerta
en el panel (con enlace a la conversación y "marcar como revisada").

Correr solo estas: python manage.py test usuarios.tests_chat_palabras --noinput
"""
import json
import os
import tempfile
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import Permission
from django.db import DatabaseError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from . import legal, notificaciones, palabras_marcadas
from .models import AlertaChat, Conversacion, Mensaje, Notificacion, PerfilEspecialista, Usuario

CONTRASENA = 'Fisio-2026-segura'
Tipo = Notificacion.Tipo
LISTA = """\
# Comentario: esta línea se ignora
puta

   pendejo
hijo de puta
quiero coger contigo
# otra línea comentada: cabrón
"""
TEXTO_MARCADO = 'Eres una puta horrible, no vuelvas a escribirme'
TEXTO_NORMAL = 'Hola, ¿a qué hora me puedes atender?'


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


class ListaBase(TestCase):
    """Cada prueba usa su propio archivo de palabras en una carpeta temporal."""

    def setUp(self):
        carpeta = tempfile.TemporaryDirectory()
        self.addCleanup(carpeta.cleanup)
        self.archivo = Path(carpeta.name) / 'palabras_marcadas.txt'
        self.enterContext(override_settings(PALABRAS_MARCADAS_ARCHIVO=self.archivo))
        # Fecha fija de inicio (14/nov/2023) que cada escritura adelanta 5 segundos
        self.fecha_ns = 1_700_000_000 * 1_000_000_000
        self.escribir(LISTA)

    def escribir(self, texto, codificacion='utf-8'):
        self.archivo.write_bytes(texto.encode(codificacion))
        # La fecha del archivo se pone a mano y SIEMPRE es distinta de la anterior. Antes
        # se sumaban 5 s a la fecha que ponía Windows, pero Windows la toma de un reloj que
        # avanza a saltos (~15 ms): dos escrituras seguidas podían quedar con la misma
        # fecha y el mismo tamaño, y la lista no se recargaba (la prueba fallaba a veces).
        self.fecha_ns += 5_000_000_000
        os.utime(self.archivo, ns=(self.fecha_ns, self.fecha_ns))


# ===== La lista y cómo se compara =====

class ComparacionTests(ListaBase):

    def test_palabras_completas(self):
        buscar = palabras_marcadas.buscar
        self.assertEqual(buscar('eres una puta'), 'puta')
        self.assertEqual(buscar('puta!'), 'puta')
        self.assertEqual(buscar('¿puta?'), 'puta')
        for texto in ('computadora', 'disputa', 'putas', 'reputación', 'pendejos', 'xpendejo'):
            with self.subTest(texto=texto):
                self.assertIsNone(buscar(texto))

    def test_sin_distinguir_mayusculas_ni_acentos(self):
        for texto in ('PUTA', 'Puta', 'pÚta', 'PÙTA', 'Hijo De PUTA', 'QUIERO COGER CONTIGO'):
            with self.subTest(texto=texto):
                self.assertIsNotNone(palabras_marcadas.buscar(texto))

    def test_las_entradas_con_acento_tambien_coinciden_sin_el(self):
        self.escribir('mándame nudes\ncabrón\n')
        self.assertEqual(palabras_marcadas.buscar('mandame nudes'), 'mándame nudes')
        self.assertEqual(palabras_marcadas.buscar('CABRON'), 'cabrón')
        self.assertEqual(palabras_marcadas.buscar('cabrón'), 'cabrón')

    def test_la_ene_no_es_la_n(self):
        self.escribir('peña\n')
        self.assertIsNotNone(palabras_marcadas.buscar('PEÑA'))
        self.assertIsNone(palabras_marcadas.buscar('pena'))
        self.escribir('pena\n')
        self.assertIsNone(palabras_marcadas.buscar('peña'))

    def test_frases_juntas_y_en_orden(self):
        buscar = palabras_marcadas.buscar
        self.assertEqual(buscar('eres hijo de puta'), 'hijo de puta')
        self.assertEqual(buscar('hijo   de\tputa'), 'hijo de puta')
        self.assertEqual(buscar('hijo, de... puta'), 'hijo de puta')
        self.assertEqual(buscar('quiero coger contigo mañana'), 'quiero coger contigo')
        for texto in ('quiero contigo coger', 'quiero coger', 'coger contigo quiero'):
            with self.subTest(texto=texto):
                self.assertIsNone(buscar(texto))

    def test_comentarios_y_lineas_vacias_se_ignoran(self):
        self.assertIsNone(palabras_marcadas.buscar('cabrón'))  # estaba en un comentario
        self.assertEqual(len(palabras_marcadas.cargar().entradas), 4)

    def test_acepta_bom_y_saltos_de_windows(self):
        self.escribir('﻿puta\r\npendejo\r\n')
        self.assertEqual(palabras_marcadas.buscar('Pendejo'), 'pendejo')
        self.assertEqual(palabras_marcadas.buscar('puta'), 'puta')

    def test_la_frase_larga_gana_sobre_la_palabra_suelta(self):
        self.assertEqual(palabras_marcadas.buscar('hijo de puta'), 'hijo de puta')

    def test_una_entrada_solo_de_simbolos_se_ignora(self):
        self.escribir('...\n---\nputa\n')
        self.assertEqual(len(palabras_marcadas.cargar().entradas), 1)

    def test_una_entrada_muy_larga_se_recorta_y_no_rompe(self):
        self.escribir('a ' * 500 + '\nputa\n')
        self.assertEqual(palabras_marcadas.buscar('puta'), 'puta')

    def test_caracteres_raros_en_el_mensaje_no_rompen(self):
        for texto in ('\x00\x01 puta', 'puta' * 500, '😀 puta 😀', '(((puta)))', '[puta]',
                      'púta', 'p.u.t.a'):
            with self.subTest(texto=texto[:20]):
                palabras_marcadas.buscar(texto)

    def test_entradas_con_signos_de_expresion_regular_se_toman_literal(self):
        self.escribir('a.b\n(x\n[y\n.*\n')
        self.assertIsNone(palabras_marcadas.buscar('azb'))
        self.assertIsNotNone(palabras_marcadas.buscar('hola a.b'))


class ArchivoTests(ListaBase):

    def test_cambios_se_aplican_sin_reiniciar(self):
        self.assertIsNone(palabras_marcadas.buscar('eres un baboso'))
        self.escribir(LISTA + 'baboso\n')
        self.assertEqual(palabras_marcadas.buscar('eres un baboso'), 'baboso')
        self.escribir('# la lista quedó vacía\n')
        self.assertIsNone(palabras_marcadas.buscar('eres una puta'))

    def test_mismo_tamano_pero_otra_fecha_tambien_recarga(self):
        self.escribir('abc\n')
        self.assertIsNotNone(palabras_marcadas.buscar('abc'))
        self.escribir('xyz\n')  # mismo largo, otro contenido
        self.assertIsNone(palabras_marcadas.buscar('abc'))
        self.assertIsNotNone(palabras_marcadas.buscar('xyz'))

    def test_no_vuelve_a_leer_si_no_cambio(self):
        palabras_marcadas.cargar()
        with mock.patch.object(Path, 'read_text') as leer:
            palabras_marcadas.cargar()
            palabras_marcadas.buscar('puta')
        leer.assert_not_called()

    def test_archivo_que_falta(self):
        self.archivo.unlink()
        self.assertIsNone(palabras_marcadas.buscar('puta'))
        self.assertFalse(palabras_marcadas.cargar())
        self.escribir('puta\n')  # al volver a crearlo, funciona sin reiniciar
        self.assertEqual(palabras_marcadas.buscar('puta'), 'puta')

    def test_archivo_vacio_o_solo_con_comentarios(self):
        for contenido in ('', '\n\n', '# solo comentarios\n# otro\n', '   \n'):
            with self.subTest(contenido=contenido):
                self.escribir(contenido)
                self.assertIsNone(palabras_marcadas.buscar('puta'))
                self.assertFalse(palabras_marcadas.cargar())

    def test_archivo_que_no_es_utf8_no_rompe(self):
        self.escribir('puta ñandú\n', codificacion='latin-1')
        with self.assertLogs('usuarios.palabras_marcadas', level='WARNING'):
            self.assertIsNone(palabras_marcadas.buscar('puta'))

    def test_una_carpeta_con_ese_nombre_no_rompe(self):
        self.archivo.unlink()
        self.archivo.mkdir()
        with self.assertLogs('usuarios.palabras_marcadas', level='WARNING'):
            self.assertIsNone(palabras_marcadas.buscar('puta'))

    def test_el_archivo_del_proyecto_esta_bien_ubicado_y_se_lee(self):
        with override_settings():
            del settings.PALABRAS_MARCADAS_ARCHIVO
            ruta = palabras_marcadas.ruta_del_archivo()
            self.assertEqual(ruta, Path(settings.BASE_DIR) / 'palabras_marcadas.txt')
            self.assertTrue(ruta.is_file())
            lista = palabras_marcadas.cargar()
            self.assertTrue(lista)
            self.assertLessEqual(len(lista.entradas), 30)  # pocos ejemplos: el usuario completa
            # UTF-8 válido
            ruta.read_bytes().decode('utf-8')

    def test_el_archivo_no_esta_en_static_ni_media(self):
        ruta = (Path(settings.BASE_DIR) / 'palabras_marcadas.txt').resolve()
        carpetas = [settings.MEDIA_ROOT, settings.STATIC_ROOT, *settings.STATICFILES_DIRS]
        for carpeta in carpetas:
            if carpeta:
                self.assertNotIn(Path(carpeta).resolve(), ruta.parents)

    def test_no_se_sirve_por_la_web(self):
        for ruta in ('/palabras_marcadas.txt', '/static/palabras_marcadas.txt',
                     '/media/palabras_marcadas.txt'):
            self.assertEqual(Client().get(ruta).status_code, 404, ruta)

    def test_la_lista_de_ejemplo_no_trae_terminos_clinicos_ni_de_pagos(self):
        """Solo lenguaje sexual explícito u ofensivo: nada que un paciente diga normal."""
        prohibidas = {
            'pene', 'vagina', 'senos', 'seno', 'pecho', 'gluteos', 'gluteo', 'cadera',
            'muslo', 'ano', 'recto', 'mama', 'testiculo', 'vulva', 'cuerpo', 'desnudo',
            'pago', 'pagos', 'pagar', 'precio', 'costo', 'transferencia', 'deposito',
            'efectivo', 'tarjeta', 'cuenta', 'dinero', 'factura', 'cobrar', 'consulta',
        }
        ruta = Path(settings.BASE_DIR) / 'palabras_marcadas.txt'
        entradas = palabras_marcadas.leer_entradas(ruta.read_text(encoding='utf-8-sig'))
        for entrada in entradas:
            palabras = set(palabras_marcadas._palabras(entrada))
            self.assertFalse(palabras & prohibidas, entrada)


# ===== El chat =====

class ChatBase(ListaBase):
    """Ana (paciente) conversa con Luis (especialista). Beto es otro paciente. Hay Soporte,
    Marketing y dos administradoras (una desactivada)."""

    def setUp(self):
        super().setUp()
        self.perfil = crear_especialista('luis', 'Luis', 'Pérez')
        self.luis = self.perfil.usuario
        self.ana = crear_usuario('ana', 'Ana', 'López')
        self.beto = crear_usuario('beto', 'Beto', 'Ríos')
        self.soporte = crear_usuario('soporte1', 'Sofía', 'Soporte', Usuario.Rol.SOPORTE)
        self.marketing = crear_usuario('mkt', 'Mónica', 'Mercado', Usuario.Rol.MARKETING)
        self.admin = crear_usuario('jefa', 'Jefa', 'Admin', Usuario.Rol.ADMIN,
                                   is_staff=True, is_superuser=True)
        self.otra = crear_usuario('otra', 'Otra', 'Admin', Usuario.Rol.ADMIN, is_staff=True)
        self.inactiva = crear_usuario('vieja', 'Vieja', 'Admin', Usuario.Rol.ADMIN,
                                      is_staff=True, is_active=False)
        self.conversacion = Conversacion.objects.create(paciente=self.ana,
                                                        especialista=self.luis)
        self.url = reverse('chat_conversacion', args=[self.conversacion.pk])

    def escribir_ana(self, texto, url=None):
        self.client.force_login(self.ana)
        return self.client.post(url or self.url, {'texto': texto})

    def escribir_luis(self, texto):
        self.client.force_login(self.luis)
        return self.client.post(self.url, {'texto': texto})

    def avisos_alerta(self, usuario=None):
        consulta = Notificacion.objects.filter(tipo=Tipo.ALERTA_CHAT)
        return consulta.filter(usuario=usuario) if usuario else consulta


class AlertaTests(ChatBase):

    def test_un_mensaje_marcado_se_envia_normal_y_crea_la_alerta(self):
        respuesta = self.escribir_ana(TEXTO_MARCADO)
        self.assertEqual(respuesta.status_code, 302)
        mensaje = Mensaje.objects.get()
        self.assertEqual(mensaje.texto, TEXTO_MARCADO)  # el texto no se cambia
        self.assertEqual(mensaje.remitente, self.ana)
        alerta = AlertaChat.objects.get()
        self.assertEqual(alerta.conversacion, self.conversacion)
        self.assertEqual(alerta.mensaje, mensaje)
        self.assertEqual(alerta.palabra, 'puta')
        self.assertEqual(alerta.coincidencias, 1)
        self.assertFalse(alerta.revisada)

    def test_un_mensaje_normal_no_crea_alerta(self):
        self.escribir_ana(TEXTO_NORMAL)
        self.assertEqual(Mensaje.objects.count(), 1)
        self.assertFalse(AlertaChat.objects.exists())
        self.assertFalse(self.avisos_alerta().exists())

    def test_tambien_si_escribe_el_especialista(self):
        Mensaje.objects.create(conversacion=self.conversacion, remitente=self.ana, texto='Hola')
        self.escribir_luis('quiero COGER contigo')
        self.assertEqual(AlertaChat.objects.get().palabra, 'quiero coger contigo')

    def test_el_primer_mensaje_desde_el_perfil_tambien_se_revisa(self):
        self.conversacion.delete()
        self.client.force_login(self.ana)
        self.client.post(reverse('chat_especialista', args=[self.perfil.pk]),
                         {'texto': 'hijo de puta'})
        self.assertEqual(Mensaje.objects.count(), 1)
        alerta = AlertaChat.objects.get()
        self.assertEqual(alerta.conversacion, Conversacion.objects.get())

    def test_el_aviso_llega_a_cada_administrador_activo_y_solo_a_ellos(self):
        self.escribir_ana(TEXTO_MARCADO)
        for admin in (self.admin, self.otra):
            with self.subTest(admin=admin.username):
                aviso = self.avisos_alerta(admin).get()
                self.assertEqual(aviso.alerta, AlertaChat.objects.get())
                self.assertFalse(aviso.leida)
        for nadie in (self.inactiva, self.soporte, self.marketing, self.ana, self.luis,
                      self.beto):
            self.assertFalse(self.avisos_alerta(nadie).exists(), nadie.username)

    def test_el_aviso_no_lleva_el_mensaje_ni_la_palabra_ni_nombres(self):
        self.escribir_ana(TEXTO_MARCADO)
        aviso = self.avisos_alerta(self.admin).get()
        self.assertEqual(
            aviso.mensaje,
            f'Alerta de chat: la conversación {self.conversacion.pk} tiene un mensaje con '
            'palabras marcadas. Revísala en el panel.')
        for privado in ('puta', 'horrible', 'Eres', 'Ana', 'López', 'Luis', 'Pérez', 'ana',
                        'luis'):
            self.assertNotIn(privado, aviso.mensaje)

    def test_la_alerta_no_guarda_el_texto_del_mensaje(self):
        self.escribir_ana(TEXTO_MARCADO)
        alerta = AlertaChat.objects.get()
        for campo in AlertaChat._meta.get_fields():
            if getattr(campo, 'concrete', False) and not campo.is_relation:
                self.assertNotIn(TEXTO_MARCADO, str(getattr(alerta, campo.name)))
        self.assertNotIn(TEXTO_MARCADO, str(alerta))
        self.assertEqual(alerta.palabra, 'puta')  # solo la entrada de la lista

    def test_sin_administradores_la_alerta_se_crea_igual(self):
        Usuario.objects.filter(is_staff=True).delete()
        self.escribir_ana(TEXTO_MARCADO)
        self.assertEqual(AlertaChat.objects.count(), 1)
        self.assertFalse(self.avisos_alerta().exists())

    def test_el_aviso_normal_de_mensaje_nuevo_sigue_igual(self):
        self.escribir_ana(TEXTO_MARCADO)
        aviso = Notificacion.objects.get(usuario=self.luis)
        self.assertEqual(aviso.tipo, Tipo.MENSAJE)
        self.assertEqual(aviso.mensaje, 'Ana López te envió un mensaje.')


class SinDuplicadosTests(ChatBase):

    def test_mensajes_marcados_seguidos_son_una_sola_alerta_y_un_solo_aviso(self):
        self.escribir_ana(TEXTO_MARCADO)
        self.escribir_ana('puta madre, contéstame')
        self.escribir_luis('pendejo')
        alerta = AlertaChat.objects.get()
        self.assertEqual(alerta.coincidencias, 3)
        self.assertEqual(alerta.palabra, 'puta')  # la del primer mensaje
        self.assertEqual(Mensaje.objects.count(), 3)
        self.assertEqual(self.avisos_alerta(self.admin).count(), 1)
        self.assertEqual(self.avisos_alerta(self.otra).count(), 1)

    def test_los_mensajes_normales_en_medio_no_cuentan(self):
        self.escribir_ana(TEXTO_MARCADO)
        self.escribir_ana(TEXTO_NORMAL)
        self.assertEqual(AlertaChat.objects.get().coincidencias, 1)

    def test_despues_de_revisarla_el_siguiente_mensaje_marcado_crea_otra(self):
        self.escribir_ana(TEXTO_MARCADO)
        primera = AlertaChat.objects.get()
        self.assertTrue(primera.marcar_revisada(self.admin))
        self.escribir_ana('pendejo')
        self.assertEqual(AlertaChat.objects.count(), 2)
        nueva = AlertaChat.objects.get(revisada=False)
        self.assertNotEqual(nueva.pk, primera.pk)
        self.assertEqual(nueva.coincidencias, 1)
        self.assertEqual(self.avisos_alerta(self.admin).count(), 2)

    def test_otra_conversacion_tiene_su_propia_alerta(self):
        otra = Conversacion.objects.create(paciente=self.beto, especialista=self.luis)
        self.escribir_ana(TEXTO_MARCADO)
        self.client.force_login(self.beto)
        self.client.post(reverse('chat_conversacion', args=[otra.pk]), {'texto': 'puta'})
        self.assertEqual(AlertaChat.objects.count(), 2)
        self.assertEqual(self.avisos_alerta(self.admin).count(), 2)

    def test_marcar_revisada_deja_leidos_los_avisos_y_dos_veces_no_cambia(self):
        self.escribir_ana(TEXTO_MARCADO)
        alerta = AlertaChat.objects.get()
        self.assertTrue(alerta.marcar_revisada(self.admin))
        self.assertFalse(alerta.marcar_revisada(self.otra))
        alerta.refresh_from_db()
        self.assertEqual((alerta.revisada_por, bool(alerta.revisada_en)), (self.admin, True))
        self.assertFalse(self.avisos_alerta().filter(leida=False).exists())


# ===== Los usuarios no ven nada, y el chat nunca se rompe =====

class SilencioTests(ChatBase):

    def setUp(self):
        super().setUp()
        self.escribir_ana(TEXTO_MARCADO)
        self.escribir_luis('Hola, ya vi tu mensaje.')

    def test_ninguna_pantalla_de_los_participantes_muestra_la_marca(self):
        for usuario in (self.ana, self.luis):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                for ruta in (self.url, reverse('chat'), reverse('notificaciones')):
                    html = self.client.get(ruta).content.decode().lower()
                    for prohibida in ('alerta', 'marcad', 'palabras', 'revisión automática'):
                        self.assertNotIn(prohibida, html, f'{ruta}: {prohibida}')

    def test_la_consulta_automatica_del_chat_no_trae_nada_extra(self):
        self.client.force_login(self.luis)
        respuesta = self.client.get(reverse('chat_nuevos', args=[self.conversacion.pk]))
        datos = json.loads(respuesta.content)
        self.assertNotIn('alerta', json.dumps(datos).lower())

    def test_el_destinatario_recibe_el_mensaje_tal_cual(self):
        self.client.force_login(self.luis)
        self.assertContains(self.client.get(self.url), TEXTO_MARCADO.split(',')[0])

    def test_nadie_mas_puede_abrir_la_alerta_ni_la_conversacion(self):
        alerta = AlertaChat.objects.get()
        for usuario in (self.ana, self.luis, self.beto, self.soporte, self.marketing):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                respuesta = self.client.get(
                    reverse('admin:usuarios_alertachat_change', args=[alerta.pk]))
                self.assertIn(respuesta.status_code, (302, 403, 404))


class ResilienciaTests(ChatBase):

    def mensaje_se_envia(self, texto=TEXTO_MARCADO):
        respuesta = self.escribir_ana(texto)
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(Mensaje.objects.filter(texto=texto).count(), 1)

    def test_archivo_que_falta(self):
        self.archivo.unlink()
        self.mensaje_se_envia()
        self.assertFalse(AlertaChat.objects.exists())

    def test_archivo_vacio(self):
        self.escribir('')
        self.mensaje_se_envia()
        self.assertFalse(AlertaChat.objects.exists())

    def test_archivo_ilegible(self):
        self.escribir('puta\n', codificacion='latin-1' if False else 'utf-16')
        with self.assertLogs('usuarios.palabras_marcadas', level='WARNING'):
            self.mensaje_se_envia()
        self.assertFalse(AlertaChat.objects.exists())

    def test_si_la_busqueda_falla_el_mensaje_se_guarda_igual(self):
        with mock.patch('usuarios.palabras_marcadas.buscar', side_effect=RuntimeError('falla')), \
                self.assertLogs('usuarios.palabras_marcadas', level='ERROR'):
            self.mensaje_se_envia()
        self.assertFalse(AlertaChat.objects.exists())

    def test_si_la_base_de_datos_falla_al_crear_la_alerta_el_chat_sigue(self):
        with mock.patch('usuarios.palabras_marcadas.AlertaChat.objects.create',
                        side_effect=DatabaseError('falla')), \
                self.assertLogs('usuarios.palabras_marcadas', level='ERROR'):
            self.mensaje_se_envia()
        self.assertFalse(AlertaChat.objects.exists())
        # La transacción sigue usable: el siguiente mensaje y su alerta funcionan
        self.escribir_ana('pendejo')
        self.assertEqual(Mensaje.objects.count(), 2)
        self.assertEqual(AlertaChat.objects.count(), 1)

    def test_si_falla_el_aviso_al_administrador_el_mensaje_se_guarda(self):
        with mock.patch('usuarios.notificaciones.avisar_administradores',
                        side_effect=RuntimeError('falla')), \
                self.assertLogs('usuarios.palabras_marcadas', level='ERROR'):
            self.mensaje_se_envia()
        self.assertFalse(AlertaChat.objects.exists())  # se deshizo junto con su aviso

    def test_el_limite_de_mensajes_por_minuto_sigue_igual(self):
        from .chat import MAX_MENSAJES_POR_MINUTO
        for _ in range(MAX_MENSAJES_POR_MINUTO):
            self.escribir_ana(TEXTO_MARCADO)
        respuesta = self.escribir_ana(TEXTO_MARCADO)
        self.assertEqual(Mensaje.objects.count(), MAX_MENSAJES_POR_MINUTO)
        self.assertNotEqual(respuesta.status_code, 500)
        self.assertEqual(AlertaChat.objects.get().coincidencias, MAX_MENSAJES_POR_MINUTO)

    def test_un_mensaje_largo_se_revisa_rapido(self):
        texto = ('palabra ' * 120)[:1000]
        self.mensaje_se_envia(texto)


# ===== El panel =====

class PanelTests(ChatBase):

    def setUp(self):
        super().setUp()
        self.escribir_ana(TEXTO_MARCADO)
        self.alerta = AlertaChat.objects.get()
        self.lista = reverse('admin:usuarios_alertachat_changelist')
        self.detalle = reverse('admin:usuarios_alertachat_change', args=[self.alerta.pk])
        self.marcar = reverse('admin:usuarios_alertachat_marcar', args=[self.alerta.pk])
        self.url_conversacion = reverse('admin:usuarios_conversacion_change',
                                        args=[self.conversacion.pk])

    def test_la_lista_muestra_las_pendientes_con_enlace_a_la_conversacion(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(self.lista)
        self.assertContains(respuesta, f'href="{self.url_conversacion}"')
        self.assertContains(respuesta, 'Ver la conversación')
        self.assertContains(respuesta, 'Pendiente de revisar')
        self.assertContains(respuesta, 'puta')
        self.assertContains(respuesta, 'Ana López')

    def test_la_lista_no_muestra_el_texto_del_mensaje(self):
        self.client.force_login(self.admin)
        self.assertNotContains(self.client.get(self.lista), 'horrible')
        self.assertNotContains(self.client.get(self.detalle), 'horrible')

    def test_por_defecto_solo_las_pendientes_y_el_filtro_muestra_las_demas(self):
        self.alerta.marcar_revisada(self.admin)
        self.client.force_login(self.admin)
        self.assertNotContains(self.client.get(self.lista), self.url_conversacion)
        self.assertContains(self.client.get(self.lista, {'estado': 'revisadas'}),
                            self.url_conversacion)
        self.assertContains(self.client.get(self.lista, {'estado': 'todas'}),
                            self.url_conversacion)
        self.assertNotContains(self.client.get(self.lista, {'estado': 'pendientes'}),
                               self.url_conversacion)

    def test_el_detalle_tiene_el_boton_con_post_y_csrf(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(self.detalle)
        self.assertContains(respuesta, 'Marcar como revisada')
        self.assertContains(respuesta, f'action="{self.marcar}"')
        self.assertContains(respuesta, 'csrfmiddlewaretoken')
        self.assertContains(respuesta, f'href="{self.url_conversacion}"')

    def test_marcar_como_revisada(self):
        self.client.force_login(self.admin)
        respuesta = self.client.post(self.marcar)
        self.assertRedirects(respuesta, self.detalle, fetch_redirect_response=False)
        self.alerta.refresh_from_db()
        self.assertTrue(self.alerta.revisada)
        self.assertEqual(self.alerta.revisada_por, self.admin)
        self.assertIsNotNone(self.alerta.revisada_en)
        detalle = self.client.get(self.detalle)
        self.assertContains(detalle, 'Revisada')
        self.assertNotContains(detalle, 'Marcar como revisada')

    def test_marcar_dos_veces_avisa_que_ya_estaba(self):
        self.client.force_login(self.admin)
        self.client.post(self.marcar)
        respuesta = self.client.post(self.marcar, follow=True)
        self.assertContains(respuesta, 'Esta alerta ya estaba revisada.')

    def test_solo_por_post_y_con_csrf(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.marcar).status_code, 405)
        navegador = Client(enforce_csrf_checks=True)
        navegador.force_login(self.admin)
        self.assertEqual(navegador.post(self.marcar).status_code, 403)
        self.alerta.refresh_from_db()
        self.assertFalse(self.alerta.revisada)

    def test_la_accion_de_la_lista(self):
        otra = Conversacion.objects.create(paciente=self.beto, especialista=self.luis)
        self.client.force_login(self.beto)
        self.client.post(reverse('chat_conversacion', args=[otra.pk]), {'texto': 'puta'})
        self.client.force_login(self.admin)
        respuesta = self.client.post(self.lista, {
            'action': 'marcar_revisadas', '_selected_action': list(
                AlertaChat.objects.values_list('pk', flat=True))}, follow=True)
        self.assertContains(respuesta, '2 alerta(s) marcada(s) como revisada(s).')
        self.assertFalse(AlertaChat.objects.filter(revisada=False).exists())

    def test_solo_el_administrador(self):
        """Soporte, aunque entre al panel y tenga el permiso, no ve ni marca las alertas."""
        staff = crear_usuario('soporte2', 'Saúl', 'Soporte', Usuario.Rol.SOPORTE, is_staff=True)
        staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='usuarios', codename__contains='alertachat'))
        especialista_staff = crear_usuario('doc2', 'Doc', 'Staff', Usuario.Rol.DOCTOR,
                                           is_staff=True, is_superuser=True)
        for usuario in (staff, especialista_staff):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                for ruta in (self.lista, self.detalle):
                    self.assertEqual(self.client.get(ruta).status_code, 403, ruta)
                self.assertEqual(self.client.post(self.marcar).status_code, 403)
                self.assertNotContains(self.client.get(reverse('admin:index')),
                                       'Alertas de chat')
        self.alerta.refresh_from_db()
        self.assertFalse(self.alerta.revisada)

    def test_pacientes_especialistas_y_visitantes_no_entran(self):
        for usuario in (self.ana, self.luis, self.beto, self.soporte, self.marketing, None):
            with self.subTest(usuario=getattr(usuario, 'username', 'visitante')):
                navegador = Client()
                if usuario:
                    navegador.force_login(usuario)
                for ruta in (self.lista, self.detalle):
                    respuesta = navegador.get(ruta)
                    self.assertIn(respuesta.status_code, (302, 403))
                    if respuesta.status_code == 302:
                        self.assertIn(reverse('admin:login'), respuesta.url)
                self.assertIn(navegador.post(self.marcar).status_code, (302, 403))
        self.alerta.refresh_from_db()
        self.assertFalse(self.alerta.revisada)

    def test_alerta_que_no_existe_da_404(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(
            reverse('admin:usuarios_alertachat_marcar', args=[99999])).status_code, 404)

    def test_solo_lectura(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('admin:usuarios_alertachat_add'))
                         .status_code, 403)
        self.assertEqual(self.client.post(self.detalle, {'palabra': 'otra'}).status_code, 403)
        self.assertEqual(self.client.post(
            reverse('admin:usuarios_alertachat_delete', args=[self.alerta.pk]),
            {'post': 'yes'}).status_code, 403)
        self.alerta.refresh_from_db()
        self.assertEqual(self.alerta.palabra, 'puta')

    def test_aparece_en_el_indice_del_panel_del_administrador(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse('admin:index')), 'Alertas de chat')


class NovedadesTests(ChatBase):

    def setUp(self):
        super().setUp()
        self.escribir_ana(TEXTO_MARCADO)
        self.alerta = AlertaChat.objects.get()
        self.aviso = self.avisos_alerta(self.admin).get()

    def test_sale_en_novedades_de_la_portada(self):
        self.client.force_login(self.admin)
        portada = self.client.get(reverse('admin:index'))
        self.assertContains(portada, 'Alerta de chat')
        self.assertContains(portada, f'la conversación {self.conversacion.pk}')
        self.assertNotContains(portada, 'horrible')

    def test_abrirla_la_marca_leida_y_lleva_a_la_alerta(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse('admin:usuarios_notificacion_abrir',
                                            args=[self.aviso.pk]))
        self.assertRedirects(respuesta, reverse('admin:usuarios_alertachat_change',
                                                args=[self.alerta.pk]),
                             fetch_redirect_response=False)
        self.aviso.refresh_from_db()
        self.assertTrue(self.aviso.leida)
        self.assertEqual(notificaciones.enlace_de(self.aviso),
                         reverse('admin:usuarios_alertachat_change', args=[self.alerta.pk]))

    def test_el_aviso_de_otro_administrador_da_404(self):
        self.client.force_login(self.otra)
        respuesta = self.client.get(reverse('admin:usuarios_notificacion_abrir',
                                            args=[self.aviso.pk]))
        self.assertEqual(respuesta.status_code, 404)

    def test_es_un_aviso_del_panel_y_no_sale_en_la_campana_de_la_app(self):
        self.assertIn(Tipo.ALERTA_CHAT, Notificacion.TIPOS_DEL_PANEL)
        self.client.force_login(self.soporte)
        self.assertNotContains(self.client.get(reverse('notificaciones')), 'palabras marcadas')

    def test_se_borra_con_la_conversacion(self):
        self.conversacion.delete()
        self.assertFalse(AlertaChat.objects.exists())
        self.assertFalse(self.avisos_alerta().exists())

    def test_se_borra_con_la_cuenta_de_un_participante(self):
        self.ana.delete()
        self.assertFalse(AlertaChat.objects.exists())

    def test_los_textos_legales_lo_mencionan(self):
        terminos = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_TERMINOS)
        self.assertIn('Revisión automática', terminos)
        self.assertIn('ninguna de las dos personas ve que hubo una coincidencia', terminos)
        privacidad = ' '.join(' '.join(c.parrafos) for c in legal.CLAUSULAS_PRIVACIDAD)
        self.assertIn('alertas por palabras marcadas', privacidad)
        self.assertIn('No se guarda una copia del mensaje', privacidad)
