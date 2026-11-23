from urllib.parse import urlencode

from axes.helpers import get_client_ip_address
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView, PasswordChangeView, PasswordResetView
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseServerError, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template import loader
from django.urls import reverse, reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import CreateView, FormView, TemplateView

from .especialidades import ESPECIALIDADES
from .forms import (
    CambiarContrasenaForm,
    EliminarCuentaForm,
    EntrarForm,
    MiCuentaForm,
    PerfilEspecialistaForm,
    RecuperarContrasenaForm,
    RegistroEspecialistaForm,
    RegistroPacienteForm,
)
from .middleware import segundos_restantes
from .models import PerfilEspecialista, Usuario


class RegistroPacienteView(CreateView):
    form_class = RegistroPacienteForm
    template_name = 'usuarios/registro_paciente.html'
    destino = 'inicio'  # el paciente llega al buscador de especialistas

    def form_valid(self, form):
        usuario = form.save()
        # Con varios backends (axes + Django) hay que decir cuál se usó
        login(self.request, usuario, backend='django.contrib.auth.backends.ModelBackend')  # inicia sesión de inmediato
        return redirect(self.destino)


class RegistroEspecialistaView(RegistroPacienteView):
    form_class = RegistroEspecialistaForm
    template_name = 'usuarios/registro_especialista.html'
    destino = 'mi_cuenta'  # ahí ve el aviso "pendiente de verificación"


# Pantallas desde las que se puede llegar a Términos/Privacidad.
# Es una lista cerrada para que nadie pueda mandar al usuario a otra ruta.
ORIGENES_LEGALES = ('registro_paciente', 'registro_especialista')


class LegalView(TemplateView):
    """Términos y Privacidad. "Regresar" vuelve a la pantalla de origen (?desde=...)."""

    template_name = 'paginas/legal.html'
    pestana = ''
    titulo = ''
    clausulas = ()
    ultima_actualizacion = ''

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        desde = self.request.GET.get('desde')
        if desde not in ORIGENES_LEGALES:
            desde = 'registro_paciente'
        contexto.update(
            pestana=self.pestana,
            titulo=self.titulo,
            clausulas=self.clausulas,
            ultima_actualizacion=self.ultima_actualizacion,
            desde=desde,
        )
        return contexto


class EntrarView(LoginView):
    template_name = 'usuarios/entrar.html'
    authentication_form = EntrarForm
    redirect_authenticated_user = True  # si ya hay sesión, manda al inicio


class RecuperarContrasenaView(PasswordResetView):
    """Recuperar contraseña con límite: máximo RECUPERAR_MAX_POR_HORA solicitudes por IP.

    Cuenta cada envío del formulario (exista o no el correo), así no revela nada.
    """

    template_name = 'usuarios/recuperar.html'
    form_class = RecuperarContrasenaForm
    email_template_name = 'usuarios/recuperar_correo.txt'
    subject_template_name = 'usuarios/recuperar_asunto.txt'
    success_url = reverse_lazy('recuperar_enviado')

    def post(self, request, *args, **kwargs):
        clave = f'recuperar:{get_client_ip_address(request)}'
        # add() crea el contador con vencimiento de 1 hora solo la primera vez
        cache.add(clave, 0, timeout=3600)
        if cache.incr(clave) > settings.RECUPERAR_MAX_POR_HORA:
            formulario = self.get_form()
            formulario.add_error(
                None, 'Hiciste demasiadas solicitudes. Intenta de nuevo en una hora.')
            respuesta = self.render_to_response(self.get_context_data(form=formulario))
            respuesta.status_code = 429
            return respuesta
        return super().post(request, *args, **kwargs)


def error_csrf(request, reason=''):
    """Página para cuando falla la comprobación CSRF (formulario viejo o sesión vencida).

    Se configura en settings.CSRF_FAILURE_VIEW. No se muestra "reason" al usuario
    porque son detalles técnicos internos.
    """
    return render(request, '403_csrf.html', status=403)


def sesion_expirada(request):
    """Página a la que llega quien perdió la sesión por inactividad (RNF-12).

    El botón "Iniciar sesión" lleva a Entrar con ?next=<página donde estaba>.
    next solo se acepta si es una ruta de ESTE sitio (empieza con "/" y no
    apunta a otro dominio); si no, el botón lleva a Entrar sin next.
    """
    siguiente = request.GET.get('next', '')
    es_ruta_local = siguiente.startswith('/') and url_has_allowed_host_and_scheme(
        siguiente, allowed_hosts={request.get_host()}, require_https=request.is_secure())
    url_entrar = reverse('entrar')
    if es_ruta_local:
        url_entrar += '?' + urlencode({'next': siguiente})
    return render(request, 'sesion_expirada.html', {
        'url_entrar': url_entrar,
        'minutos': settings.SESION_INACTIVIDAD_MINUTOS,
    })


def respuesta_estado(request, status=200):
    """JSON con SOLO dos datos: si la sesión sigue activa y cuántos segundos le quedan.
    Nunca incluye nombre, correo ni nada del usuario."""
    activa = request.user.is_authenticated
    return JsonResponse({
        'activa': activa,
        'segundos_restantes': segundos_restantes(request) if activa else 0,
    }, status=status)


@never_cache
@require_GET
def sesion_estado(request):
    """Lo consulta js/sesion.js. No renueva la hora (ver usuarios/middleware.py).
    Si la sesión ya venció, el middleware la cerró antes y aquí sale activa: false."""
    return respuesta_estado(request)


@never_cache
@require_POST
def sesion_renovar(request):
    """Botón "Seguir conectado". Exige sesión y token CSRF (CsrfViewMiddleware).

    No hace nada más: al ser una petición válida con sesión, el middleware
    guarda la hora actual. Por eso aquí respondemos con el tiempo completo.
    """
    if not request.user.is_authenticated:
        return respuesta_estado(request, status=401)
    return JsonResponse({
        'activa': True,
        'segundos_restantes': settings.SESION_INACTIVIDAD_MINUTOS * 60,
    })


def error_500(request):
    """Página de error 500.

    Django dibuja la página 500 sin el contexto normal (sesión, usuario...), porque
    el error pudo venir justo de ahí (por ejemplo, la base de datos caída).
    Aquí solo pasamos el nombre y el logo, que vienen de settings y no pueden fallar.
    """
    plantilla = loader.get_template('500.html')
    contexto = {'NOMBRE_APP': settings.NOMBRE_APP, 'LOGO_APP': settings.LOGO_APP}
    return HttpResponseServerError(plantilla.render(contexto))


# ===== Mi cuenta (RF-03) =====
# Las tres vistas trabajan solo con request.user: no hay id en la dirección,
# así que nadie puede abrir ni cambiar la cuenta de otra persona.

class MiCuentaView(LoginRequiredMixin, TemplateView):
    template_name = 'usuarios/mi_cuenta.html'

    def _formularios(self, datos=None):
        # Copias frescas de la base: si hay errores, no se "ensucia" el usuario de la barra
        usuario = Usuario.objects.get(pk=self.request.user.pk)
        perfil = PerfilEspecialista.objects.filter(usuario=usuario).first()
        form = MiCuentaForm(datos, instance=usuario)
        perfil_form = PerfilEspecialistaForm(datos, instance=perfil) if perfil else None
        return form, perfil_form

    def get(self, request, *args, **kwargs):
        form, perfil_form = self._formularios()
        return self.render_to_response(
            self.get_context_data(form=form, perfil_form=perfil_form))

    def post(self, request, *args, **kwargs):
        form, perfil_form = self._formularios(request.POST)
        form_ok = form.is_valid()
        perfil_ok = perfil_form is None or perfil_form.is_valid()
        if not (form_ok and perfil_ok):
            return self.render_to_response(
                self.get_context_data(form=form, perfil_form=perfil_form))

        cambio_nombre = bool({'first_name', 'last_name'} & set(form.changed_data))
        with transaction.atomic():
            form.save()
            if perfil_form:
                perfil = perfil_form.save(commit=False)
                # El nombre debe coincidir con la cédula: si cambia, el admin revisa de nuevo
                if cambio_nombre and perfil.estado_verificacion == PerfilEspecialista.Verificacion.VERIFICADO:
                    perfil.estado_verificacion = PerfilEspecialista.Verificacion.PENDIENTE
                    messages.warning(
                        request,
                        'Cambiaste tu nombre: tu cuenta vuelve a revisión porque '
                        'debe coincidir con tu cédula.')
                perfil.save()
        messages.success(request, 'Tus cambios se guardaron.')
        return redirect('mi_cuenta')


# ===== Perfil público del especialista (RF-06) =====

def perfiles_publicos():
    """Perfiles que se pueden ver en público: verificados, cuenta activa y rol doctor."""
    return PerfilEspecialista.objects.select_related('usuario').filter(
        estado_verificacion=PerfilEspecialista.Verificacion.VERIFICADO,
        usuario__is_active=True,
        usuario__rol=Usuario.Rol.DOCTOR,
    )


def perfil_especialista(request, pk):
    """Perfil que cualquiera puede ver, aunque no tenga sesión.

    Solo se muestran especialistas verificados y con la cuenta activa.
    Si el perfil está pendiente, rechazado o no existe, respondemos 404
    (igual en los tres casos, así no se revela cuáles existen).
    """
    perfil = get_object_or_404(perfiles_publicos(), pk=pk)
    # Los botones llevan el número del perfil, para que "Regresar" vuelva aquí
    return render(request, 'usuarios/perfil_especialista.html', {
        'perfil': perfil,
        'url_chat': f"{reverse('chat')}?perfil={perfil.pk}",
        'url_cita': f"{reverse('solicitar_cita')}?perfil={perfil.pk}",
        'regresar_url': url_regresar_a_busqueda(request.GET),
    })


# ===== Directorio y búsqueda de especialistas (RF-07) =====

LARGO_MAX_BUSQUEDA = 100  # caracteres del campo "Nombre o especialidad"
POR_PAGINA = 10


def ciudades_con_especialistas():
    """Ciudades de los perfiles públicos, sin repetir y en orden alfabético.

    Usa perfiles_publicos(): así no aparecen ciudades de perfiles pendientes,
    rechazados o de cuentas desactivadas.
    """
    return list(
        perfiles_publicos().order_by('ciudad')
        .values_list('ciudad', flat=True).distinct()
    )


def nombres_sugeridos():
    """Nombres completos para las sugerencias del buscador, en orden alfabético.

    Usa perfiles_publicos(): solo verificados con cuenta activa, los mismos del
    directorio. Pedimos a la base SOLO nombre y apellidos (values_list), así
    nunca llegan a la plantilla el usuario, el correo ni el teléfono.
    dict.fromkeys() quita los nombres repetidos sin cambiar el orden.
    """
    filas = perfiles_publicos().order_by(
        'usuario__first_name', 'usuario__last_name', 'pk',
    ).values_list('usuario__first_name', 'usuario__last_name')
    completos = (f'{nombre} {apellidos}'.strip() for nombre, apellidos in filas)
    return list(dict.fromkeys(nombre for nombre in completos if nombre))


def leer_filtros(datos, ciudades):
    """Limpia los filtros que llegan en la dirección (?q=...&ciudad=...&pagina=...).

    Nunca confiamos en lo que escribe el usuario:
    - q: se recorta a 100 caracteres.
    - ciudad: solo se acepta si está en la lista de ciudades; si no, "Todas" ('').
    - pagina: solo un número corto; si no, ''.
    """
    q = ' '.join(datos.get('q', '').split())[:LARGO_MAX_BUSQUEDA]  # quita espacios de más

    # Comparamos sin mayúsculas y devolvemos el nombre tal como está en la lista
    por_minusculas = {c.casefold(): c for c in ciudades}
    ciudad = por_minusculas.get(datos.get('ciudad', '').strip().casefold(), '')

    pagina = datos.get('pagina', '')
    if not (pagina.isascii() and pagina.isdigit() and len(pagina) <= 4):
        pagina = ''
    return {'q': q, 'ciudad': ciudad, 'pagina': pagina}


def filtros_en_url(filtros):
    """Convierte los filtros limpios en texto para la dirección: "q=luis&ciudad=Puebla".

    urlencode codifica espacios, acentos, & y = para que nadie meta otros parámetros.
    Solo incluye los filtros que tienen valor.
    """
    return urlencode({clave: valor for clave, valor in filtros.items() if valor})


# Páginas con el buscador desde las que se puede abrir un perfil.
# ?desde=<clave> -> nombre de la ruta. Es una lista cerrada: nadie puede
# mandar al usuario a otra dirección.
ORIGENES_BUSQUEDA = {'inicio': 'inicio', 'busqueda': 'buscar_especialistas'}


def url_regresar_a_busqueda(datos):
    """Dirección del botón Regresar del perfil.

    Si se llegó desde el buscador (?desde=inicio o ?desde=busqueda), vuelve a esa
    página con sus filtros; si no, devuelve None y la plantilla usa el inicio.
    La dirección se ARMA aquí con reverse() y filtros ya limpios: nunca usamos
    una URL escrita por el usuario.
    """
    ruta = ORIGENES_BUSQUEDA.get(datos.get('desde'))
    if ruta is None:
        return None
    filtros = leer_filtros(datos, ciudades_con_especialistas())
    texto = filtros_en_url(filtros)
    return reverse(ruta) + (f'?{texto}' if texto else '')


def ordenar_alfabeticamente(perfiles):
    """Por nombre y apellido (el pk desempata para que la paginación no cambie)."""
    return perfiles.order_by('usuario__first_name', 'usuario__last_name', 'pk')


def ordenar_por_calificacion(perfiles):
    """"El mejor de tu ciudad" (RF-07): primero el de mayor calificación.

    PENDIENTE (RF-10): las reseñas todavía no existen, así que NO inventamos
    calificaciones y por ahora ordenamos por nombre.
    Cuando exista el modelo de reseñas, cambiar el cuerpo por algo como:

        from django.db.models import Avg, F
        return perfiles.annotate(
            calificacion=Avg('usuario__resenas_recibidas__calificacion')
        ).order_by(F('calificacion').desc(nulls_last=True),
                   'usuario__first_name', 'usuario__last_name', 'pk')

    y en la plantilla separar el primero ("El mejor de tu ciudad")
    del resto ("Otras opciones").
    """
    return ordenar_alfabeticamente(perfiles)


def buscar_especialistas(request):
    """Directorio público de especialistas con filtros. No pide sesión.

    Es la página de inicio (/) y también vive en /especialistas/: las dos rutas
    usan esta misma vista y plantilla.

    Solo usa el ORM (icontains / iexact): Django escapa los valores, sin SQL crudo.
    La base usa la colación utf8mb4_unicode_ci, que no distingue mayúsculas
    ni acentos: "perez" encuentra "Pérez".
    """
    ciudades = ciudades_con_especialistas()
    filtros = leer_filtros(request.GET, ciudades)

    perfiles = perfiles_publicos()
    # Cada palabra debe aparecer en el nombre, el apellido o la especialidad.
    # Así "luis deportiva" encuentra a Luis, especialista en fisioterapia deportiva.
    for palabra in filtros['q'].split()[:10]:
        perfiles = perfiles.filter(
            Q(usuario__first_name__icontains=palabra)
            | Q(usuario__last_name__icontains=palabra)
            | Q(especialidad__icontains=palabra)
        )

    if filtros['ciudad']:
        perfiles = ordenar_por_calificacion(perfiles.filter(ciudad__iexact=filtros['ciudad']))
        titulo = f"Especialistas en {filtros['ciudad']}"
    else:
        perfiles = ordenar_alfabeticamente(perfiles)
        titulo = 'Especialistas'

    # get_page() acepta números inválidos o fuera de rango sin fallar
    pagina = Paginator(perfiles, POR_PAGINA).get_page(filtros['pagina'] or 1)
    # Filtros sin la página: se reusan en los enlaces de paginación
    sin_pagina = {'q': filtros['q'], 'ciudad': filtros['ciudad']}
    filtros_url = filtros_en_url(sin_pagina)
    # Lo que se agrega a "Ver perfil" para que Regresar vuelva a ESTA página con todo
    es_inicio = request.resolver_match.url_name == 'inicio'
    desde = 'inicio' if es_inicio else 'busqueda'
    pagina_actual = str(pagina.number) if pagina.number > 1 else ''
    url_desde_busqueda = filtros_en_url(dict(desde=desde, **sin_pagina, pagina=pagina_actual))

    return render(request, 'usuarios/buscar_especialistas.html', {
        'q': filtros['q'],
        'ciudad': filtros['ciudad'],
        'ciudades': ciudades,
        'titulo': titulo,
        'pagina': pagina,
        'filtros_url': filtros_url,
        'url_desde_busqueda': url_desde_busqueda,
        'hay_filtros': bool(filtros_url),
        'largo_max': LARGO_MAX_BUSQUEDA,
        'es_inicio': es_inicio,
        # Sugerencias del campo de texto (js/sugerencias.js)
        'especialidades': ESPECIALIDADES,
        'nombres_sugeridos': nombres_sugeridos(),
        'url_sin_filtros': request.path,  # esta misma página, sin ?q= ni ?ciudad=
    })


class ProximamentePerfilView(LoginRequiredMixin, TemplateView):
    """Página "Próximamente" del chat y de solicitar cita.

    Recibe ?perfil=<número>. Si es un perfil público, "Regresar" vuelve a él;
    si no (texto, número inexistente, perfil pendiente...), vuelve al inicio.
    Solo usamos el NÚMERO y armamos la dirección con reverse(): nunca
    redirigimos a una URL que escribió el usuario.
    Pide sesión: sin ella, Django manda a Entrar y luego regresa aquí con ?perfil=.
    """

    template_name = 'paginas/proximamente.html'
    titulo = ''

    def url_perfil(self):
        valor = self.request.GET.get('perfil', '')
        # isascii() evita dígitos raros como "²"; el largo evita números gigantes
        if not (valor.isascii() and valor.isdigit() and len(valor) <= 9):
            return None
        pk = int(valor)
        if not perfiles_publicos().filter(pk=pk).exists():
            return None
        return reverse('perfil_especialista', args=[pk])

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        contexto.update(titulo=self.titulo, regresar='inicio', regresar_url=self.url_perfil())
        return contexto


class CambiarContrasenaView(PasswordChangeView):
    """Ya exige sesión iniciada y mantiene la sesión abierta tras el cambio."""

    template_name = 'usuarios/cambiar_contrasena.html'
    form_class = CambiarContrasenaForm
    success_url = reverse_lazy('mi_cuenta')

    def form_valid(self, form):
        respuesta = super().form_valid(form)
        messages.success(self.request, 'Tu contraseña se cambió.')
        return respuesta


class EliminarCuentaView(LoginRequiredMixin, FormView):
    template_name = 'usuarios/eliminar_cuenta.html'
    form_class = EliminarCuentaForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['usuario'] = self.request.user
        return kwargs

    def form_valid(self, form):
        usuario = self.request.user
        logout(self.request)  # primero se cierra la sesión
        usuario.delete()      # se borran la cuenta y su perfil al instante (RNF-15)
        messages.success(self.request, 'Tu cuenta se eliminó.')
        return redirect('inicio')