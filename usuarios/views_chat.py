"""Pantallas del chat (RF-09) para pacientes y especialistas.

Las reglas (quién puede escribir, límite por minuto, marcar como leído) están
en usuarios/chat.py; aquí solo se arman las páginas.

Rutas (usuarios/urls.py):
  /chat/                          lista de conversaciones                 'chat'
  /chat/especialista/<perfil>/    botón "¡Escríbeme!" del perfil          'chat_especialista'
  /chat/<conversación>/           la conversación y su caja de texto      'chat_conversacion'
  /chat/<conversación>/nuevos/    JSON con los mensajes nuevos (chat.js)  'chat_nuevos'

Seguridad:
- Todas piden sesión. Sin sesión, Django manda a Entrar y luego regresa aquí.
- Una conversación solo la ven sus dos participantes; los demás reciben 404
  (también Soporte y un administrador). La lista de conversaciones y el botón
  del perfil son solo para pacientes y especialistas: los demás roles, 403.
- Enviar es solo POST con token CSRF. El remitente es siempre request.user.
- El texto se muestra siempre escapado (nunca |safe); chat.js usa textContent.
- El JSON solo trae número, texto, fecha y si el mensaje es mío: nunca
  nombres, correos ni teléfonos.
- La ruta 'chat_nuevos' NO renueva la sesión (ver usuarios/middleware.py).
- Regresar: si se llegó por "¡Escríbeme!" del perfil, vuelve a ese perfil
  (?desde=perfil-<n>, lista cerrada y validado en regreso_de_conversacion);
  desde la lista del chat o con cualquier otro valor, vuelve a /chat/.
"""
import re
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from django.views.generic import TemplateView

from . import chat
from .forms import MensajeForm
from .models import Conversacion, Mensaje
from .views import es_paciente, numero_de_parametro, perfiles_publicos

# Mismo formato en la página (filtro |date) y en el JSON: "27/11/2026 10:30"
FORMATO_FECHA = 'd/m/Y G:i'
AVISO_SOLO_PACIENTES = 'Solo los pacientes pueden iniciar una conversación con un especialista.'


def perfil_publico_de(usuario):
    """El perfil público del especialista, o None (pendiente, rechazado o inactivo)."""
    return perfiles_publicos().filter(usuario=usuario).first()


# ===== A dónde regresa la conversación (?desde=) =====
# Lista cerrada, igual que los demás regresos de la app:
#   desde=perfil-<número del perfil>  -> ese perfil público (llegó por "¡Escríbeme!")
#   cualquier otro valor, o ninguno   -> la lista /chat/
# Solo [0-9] (re.ASCII): "²" u otros dígitos raros no pasan. Máximo 9 cifras.
DESDE_PERFIL = re.compile(r'perfil-([0-9]{1,9})', re.ASCII)


def desde_perfil(perfil):
    """'perfil-12': el valor de ?desde= para el botón "¡Escríbeme!" de ese perfil."""
    return f'perfil-{perfil.pk}'


def con_desde(url, desde):
    """La dirección con ?desde= solo si `desde` ya está validado (si no, sin nada)."""
    return f'{url}?{urlencode({"desde": desde})}' if desde else url


def regreso_de_conversacion(request, conversacion):
    """(dirección de Regresar, valor de ?desde= ya validado o '').

    Va al perfil SOLO si: quien mira es el paciente de la conversación, el número
    es de un perfil que sigue siendo público y ese perfil es el del especialista
    de ESTA conversación. En cualquier otro caso, a /chat/.
    """
    encontrado = DESDE_PERFIL.fullmatch(request.GET.get('desde', ''))
    if encontrado and request.user.pk == conversacion.paciente_id:
        perfil = perfiles_publicos().filter(
            pk=int(encontrado.group(1)), usuario_id=conversacion.especialista_id).first()
        if perfil:
            return reverse('perfil_especialista', args=[perfil.pk]), desde_perfil(perfil)
    return reverse('chat'), ''


def datos_mensaje(mensaje, usuario):
    """Lo ÚNICO que el JSON dice de un mensaje. Sin nombres, correos ni teléfonos."""
    return {
        'id': mensaje.pk,
        'texto': mensaje.texto,  # JsonResponse lo codifica y chat.js lo pone con textContent
        'mio': mensaje.remitente_id == usuario.pk,
        'fecha': date_format(timezone.localtime(mensaje.fecha_hora), FORMATO_FECHA),
    }


class ChatMixin(LoginRequiredMixin):
    """Sin sesión: a Entrar con ?next=. Soporte o administrador (sin chat): 403."""

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not chat.usa_el_chat(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


@method_decorator(never_cache, name='dispatch')
class ListaChatView(ChatMixin, TemplateView):
    """/chat/: las conversaciones del usuario, la del mensaje más reciente primero.

    De cada una: nombre del otro, su último mensaje (recortado en la plantilla),
    la hora y cuántos mensajes del otro no ha leído.
    """

    template_name = 'chat/lista.html'

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        usuario = self.request.user
        contexto.update(
            conversaciones=[
                {'conversacion': c, 'otro': c.otro(usuario),
                 'url': reverse('chat_conversacion', args=[c.pk])}
                # Como mucho las CONVERSACIONES_EN_LISTA más recientes (página ligera)
                for c in chat.conversaciones_de(usuario)[:chat.CONVERSACIONES_EN_LISTA]
            ],
            hoy=timezone.localdate(),
            es_paciente=es_paciente(usuario),
        )
        return contexto


class PantallaConversacionMixin(LoginRequiredMixin, TemplateView):
    """Dibuja la pantalla de la conversación (nueva o existente).

    Sin sesión: a Entrar con ?next=. No responde 403 por rol: en una conversación,
    quien no participa (también Soporte y un administrador) recibe 404.
    """

    template_name = 'chat/conversacion.html'

    def mostrar(self, form=None, status=200, **datos):
        datos.setdefault('mensajes_chat', [])
        datos.setdefault('hay_mas', False)
        respuesta = self.render_to_response(self.get_context_data(
            form=form or MensajeForm(), formato_fecha=FORMATO_FECHA,
            max_texto=Mensaje.MAX_TEXTO, **datos))
        respuesta.status_code = status
        return respuesta

    def enviar_y_responder(self, form, guardar, datos, desde=''):
        """Revisa el formulario y guarda con guardar(texto). Errores: misma página.

        400 si el texto no es válido (vacío, solo espacios o muy largo) y 429 si
        pasó el límite por minuto. Si se guarda, redirige a la conversación
        (con ?desde= si ya venía validado, así Regresar sigue yendo al perfil).
        """
        if not form.is_valid():
            return self.mostrar(form, status=400, **datos)
        try:
            conversacion, mensaje = guardar(form.cleaned_data['texto'])
        except chat.LimiteDeMensajes as limite:
            form.add_error(None, str(limite))
            return self.mostrar(form, status=429, **datos)
        except chat.NoSePuedeEscribir:
            messages.error(self.request, chat.AVISO_NO_DISPONIBLE)
            return redirect('chat')
        # #mensaje-N: sin JavaScript, la página baja hasta el mensaje recién enviado
        url = con_desde(reverse('chat_conversacion', args=[conversacion.pk]), desde)
        return redirect(f'{url}#mensaje-{mensaje.pk}')


class ChatConEspecialistaView(ChatMixin, PantallaConversacionMixin):
    """/chat/especialista/<perfil>/: el botón "¡Escríbeme!" del perfil público.

    - El número es el del PERFIL y se valida aquí: si no es un especialista
      verificado y activo, 404.
    - Si el paciente ya tiene conversación con él, lo lleva a esa conversación.
    - Si no, muestra la conversación vacía ("prepara"): todavía NO se crea nada.
      Se crea al enviar el primer mensaje (POST), con chat.empezar().
    - Solo pacientes: un especialista no inicia conversaciones; ve un aviso y
      regresa al perfil. Soporte y administrador: 403 (ChatMixin).
    """

    def get_perfil(self):
        return get_object_or_404(perfiles_publicos(), pk=self.kwargs['pk'])

    def datos(self, perfil):
        url_perfil = reverse('perfil_especialista', args=[perfil.pk])
        return {'otro': perfil.usuario, 'perfil_otro': perfil, 'url_perfil': url_perfil,
                'regresar_url': url_perfil, 'nueva': True, 'puede_escribir': True,
                'url_enviar': self.request.path}

    def solo_pacientes(self, perfil):
        messages.info(self.request, AVISO_SOLO_PACIENTES)
        return redirect('perfil_especialista', pk=perfil.pk)

    def get(self, request, *args, **kwargs):
        perfil = self.get_perfil()
        if not es_paciente(request.user):
            return self.solo_pacientes(perfil)
        existente = Conversacion.objects.filter(
            paciente=request.user, especialista=perfil.usuario).first()
        if existente:
            # Llegó desde el perfil: Regresar de la conversación vuelve a ese perfil
            return redirect(con_desde(reverse('chat_conversacion', args=[existente.pk]),
                                      desde_perfil(perfil)))
        return self.mostrar(**self.datos(perfil))

    def post(self, request, *args, **kwargs):
        perfil = self.get_perfil()
        if not es_paciente(request.user):
            return self.solo_pacientes(perfil)
        return self.enviar_y_responder(
            MensajeForm(request.POST),
            lambda texto: chat.empezar(request.user, perfil.usuario, texto),
            self.datos(perfil), desde=desde_perfil(perfil))


class ConversacionView(PantallaConversacionMixin):
    """/chat/<conversación>/: burbujas (las mías a la derecha) y caja de texto.

    Solo para los dos participantes; cualquier otra persona recibe 404.
    Al abrirla se marcan como leídos los mensajes del otro.
    """

    def get_conversacion(self):
        conversacion = chat.conversacion_de(self.request.user, self.kwargs['pk'])
        if conversacion is None:
            raise Http404
        return conversacion

    def datos(self, conversacion):
        usuario = self.request.user
        otro = conversacion.otro(usuario)
        regresar_url, desde = regreso_de_conversacion(self.request, conversacion)
        # El paciente puede ir al perfil público del especialista (si sigue público)
        perfil_otro = perfil_publico_de(otro) if es_paciente(usuario) else None
        mensajes_chat, hay_mas = chat.ultimos_mensajes(conversacion)
        return {
            'conversacion': conversacion, 'otro': otro, 'perfil_otro': perfil_otro,
            'url_perfil': (reverse('perfil_especialista', args=[perfil_otro.pk])
                           if perfil_otro else None),
            'mensajes_chat': mensajes_chat, 'hay_mas': hay_mas,
            'ultimo_id': mensajes_chat[-1].pk if mensajes_chat else 0,
            'puede_escribir': chat.se_puede_escribir(conversacion),
            'aviso_no_disponible': chat.AVISO_NO_DISPONIBLE,
            # Con ?desde= (ya validado): al enviar, Regresar sigue yendo al mismo lugar
            'url_enviar': con_desde(self.request.path, desde),
            'url_nuevos': reverse('chat_nuevos', args=[conversacion.pk]),
            # Botón "!" de la cabecera: reportar a la otra persona (views_reportes.py)
            'url_reportar': reverse('reportar_chat', args=[conversacion.pk]),
            # El perfil si llegó por "¡Escríbeme!" (validado); si no, la lista /chat/
            'regresar_url': regresar_url,
            'desde': desde,
        }

    def get(self, request, *args, **kwargs):
        conversacion = self.get_conversacion()
        chat.marcar_leidos(conversacion, request.user)
        return self.mostrar(**self.datos(conversacion))

    def post(self, request, *args, **kwargs):
        conversacion = self.get_conversacion()
        datos = self.datos(conversacion)
        return self.enviar_y_responder(
            MensajeForm(request.POST),
            lambda texto: (conversacion, chat.enviar(conversacion, request.user, texto)),
            datos, desde=datos['desde'])


@never_cache
@require_GET
def mensajes_nuevos(request, pk):
    """/chat/<conversación>/nuevos/?despues=<número>: lo consulta chat.js cada 1.5 segundos.

    Devuelve SOLO los mensajes de esta conversación con número mayor a "despues"
    (máximo 50 por consulta) y marca como leídos los del otro, porque la persona
    tiene la conversación abierta y los está viendo.
    No renueva la sesión: está excluida en usuarios/middleware.py.
    """
    if not request.user.is_authenticated:
        return JsonResponse({'mensajes': []}, status=401)
    conversacion = chat.conversacion_de(request.user, pk)
    if conversacion is None:
        raise Http404
    despues = numero_de_parametro(request.GET.get('despues', ''))
    if despues is None:
        return JsonResponse({'mensajes': []}, status=400)
    nuevos = chat.mensajes_despues_de(conversacion, despues)
    if nuevos:
        chat.marcar_leidos(conversacion, request.user)
    return JsonResponse({'mensajes': [datos_mensaje(m, request.user) for m in nuevos]})
