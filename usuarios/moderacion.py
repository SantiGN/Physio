"""Acciones del administrador sobre un reporte de usuario escalado (RF-18).

Desde el detalle de un reporte escalado en el panel interno, el administrador elige:
- Ocultar perfil (solo especialistas): sale de la búsqueda, su perfil público da 404
  y no se le agenda. Su cuenta sigue activa: puede iniciar sesión.
- Suspender cuenta: se desactiva y se cancelan sus citas futuras avisando a la otra
  persona (citas.cancelar_por_suspension).
- Quitar foto: se borra la foto del disco y vuelven las iniciales.
- No hacer nada: se cierra el reporte sin cambios.

Reglas (las revisa revisar(), también dentro de la transacción de aplicar()):
- Solo reportes de usuario ESCALADOS. Nunca sobre un administrador.
- Motivo obligatorio. Se guarda con quién decidió y cuándo (AccionModeracion).
- La incidencia queda RESUELTA con Incidencia.cambiar_estado, así salen los avisos que
  ya existen (a quien reportó y a la cuenta de Soporte que la escaló).
- Ocultar y suspender se revierten desde el panel (revertir()). Quitar la foto no.
- Ocultar, suspender y quitar foto mandan un correo a la persona afectada con el motivo.
  El correo NUNCA dice quién reportó ni que hubo un reporte.
"""
import logging

from django import forms
from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from . import auditoria, citas, notificaciones
from .almacen import borrar_archivo
from .models import AccionModeracion, Incidencia, PerfilEspecialista, Usuario

logger = logging.getLogger(__name__)

Accion = AccionModeracion.Accion

# Cómo se llama cada acción en el registro de auditoría (usuarios/auditoria.py)
AUDITORIA_DE = {
    Accion.OCULTAR_PERFIL: auditoria.Accion.OCULTAR_PERFIL,
    Accion.SUSPENDER: auditoria.Accion.SUSPENDER,
    Accion.QUITAR_FOTO: auditoria.Accion.QUITAR_FOTO,
    Accion.NADA: auditoria.Accion.NO_HACER_NADA,
}
AUDITORIA_REVERTIR = {
    Accion.OCULTAR_PERFIL: auditoria.Accion.REVERTIR_OCULTAR_PERFIL,
    Accion.SUSPENDER: auditoria.Accion.REVERTIR_SUSPENSION,
}

# Lista cerrada: el valor de la dirección (…/accion/<esto>/) -> acción. Otro valor da 404.
ACCIONES = {
    'ocultar-perfil': Accion.OCULTAR_PERFIL,
    'suspender': Accion.SUSPENDER,
    'quitar-foto': Accion.QUITAR_FOTO,
    'no-hacer-nada': Accion.NADA,
}
DIRECCION_DE = {accion: clave for clave, accion in ACCIONES.items()}

# Textos de la pantalla de confirmación y del panel de acciones
TEXTOS = {
    Accion.OCULTAR_PERFIL: {
        'boton': 'Ocultar perfil',
        'ayuda': 'Sale de la búsqueda, su perfil público da 404 y no se le agenda. '
                 'Puede iniciar sesión. Se le envía un correo con el motivo.',
        'confirmar': 'Confirmar: ocultar perfil',
    },
    Accion.SUSPENDER: {
        'boton': 'Suspender cuenta',
        'ayuda': 'No podrá iniciar sesión, su perfil deja de aparecer y se cancelan sus '
                 'citas futuras (la otra persona recibe un aviso). Se le envía un correo '
                 'con el motivo.',
        'confirmar': 'Confirmar: suspender cuenta',
    },
    Accion.QUITAR_FOTO: {
        'boton': 'Quitar foto',
        'ayuda': 'Se borra su foto y se muestran sus iniciales. No se puede deshacer. '
                 'Se le envía un correo con el motivo.',
        'confirmar': 'Confirmar: quitar foto',
    },
    Accion.NADA: {
        'boton': 'No hacer nada',
        'ayuda': 'Se cierra el reporte sin cambios. No se envía ningún correo.',
        'confirmar': 'Confirmar: cerrar sin cambios',
    },
}

# Texto del correo (qué se hizo y qué significa). No menciona reportes.
MEDIDAS = {
    Accion.OCULTAR_PERFIL: (
        'Ocultamos tu perfil',
        'Tu perfil ya no aparece en la búsqueda ni se puede ver en público, y no pueden '
        'agendarte citas nuevas. Puedes seguir entrando a tu cuenta.'),
    Accion.SUSPENDER: (
        'Suspendimos tu cuenta',
        'Ya no puedes iniciar sesión y se cancelaron tus citas futuras.'),
    Accion.QUITAR_FOTO: (
        'Quitamos tu foto de perfil',
        'Ahora se muestran tus iniciales. Puedes subir otra foto desde Mi perfil y '
        'verificación.'),
}


class NoSePuede(Exception):
    """No se hizo nada. El mensaje es el aviso que se muestra al administrador."""


class MotivoModeracionForm(forms.Form):
    """Solo el motivo, obligatorio. Es el único campo que se acepta del formulario:
    a quién y qué acción lo decide el servidor."""

    motivo = forms.CharField(
        label='Motivo', strip=True, min_length=10, max_length=AccionModeracion.MAX_MOTIVO,
        widget=forms.Textarea(attrs={'rows': 4, 'maxlength': AccionModeracion.MAX_MOTIVO}),
        error_messages={'required': 'Escribe el motivo.',
                        'min_length': 'Explica el motivo con al menos 10 caracteres.'})


# ===== Quitar foto desde el panel (sin reporte): motivo obligatorio =====

# Lista cerrada de motivos. El texto es lo que lee el especialista en su aviso.
OTRO = 'otro'
MOTIVOS_FOTO = (
    ('ofensiva', 'Lenguaje o imagen ofensiva'),
    ('no_es_la_persona', 'No es una foto de la persona'),
    ('datos_personales', 'Muestra datos personales'),
    (OTRO, 'Otro'),
)
MAX_DETALLE_FOTO = 200
MIN_DETALLE_FOTO = 10


class MotivoQuitarFotoForm(forms.Form):
    """Motivo para quitar una foto de perfil. Solo estos dos campos: a quién se le quita
    lo decide el servidor. El texto libre solo se pide (y solo se usa) con "Otro"."""

    motivo = forms.ChoiceField(
        label='Motivo', choices=MOTIVOS_FOTO, widget=forms.RadioSelect,
        error_messages={'required': 'Elige el motivo.',
                        'invalid_choice': 'Elige uno de los motivos de la lista.'})
    detalle = forms.CharField(
        label='Si elegiste "Otro", explica el motivo', required=False, strip=True,
        max_length=MAX_DETALLE_FOTO,
        widget=forms.Textarea(attrs={'rows': 3, 'maxlength': MAX_DETALLE_FOTO}))

    def clean(self):
        datos = super().clean()
        if datos.get('motivo') == OTRO:
            if len(datos.get('detalle', '')) < MIN_DETALLE_FOTO:
                self.add_error('detalle', f'Si eliges "Otro", explica el motivo con al menos '
                                          f'{MIN_DETALLE_FOTO} caracteres.')
        else:
            datos['detalle'] = ''  # con un motivo de la lista no se guarda texto libre
        return datos


def texto_motivo_foto(motivo, detalle=''):
    """Lo que lee el especialista: el texto de la lista o, con "Otro", lo que se escribió."""
    if motivo == OTRO:
        return detalle.strip().rstrip('.')
    return dict(MOTIVOS_FOTO)[motivo]


def es_intocable(usuario):
    """Nunca se actúa sobre un administrador (ni un superusuario)."""
    return usuario.is_superuser or usuario.es_administrador


def perfil_de(usuario):
    return PerfilEspecialista.objects.filter(usuario=usuario).first()


def revisar(incidencia, accion):
    """Devuelve (afectado, perfil) o lanza NoSePuede con la razón.

    `incidencia` debe venir ya actualizada (dentro de la transacción, apartada).
    """
    if incidencia.tipo != Incidencia.Tipo.REPORTE_USUARIO:
        raise NoSePuede('Solo se actúa sobre reportes de usuario.')
    if incidencia.estado != Incidencia.Estado.ESCALADA:
        raise NoSePuede('Solo se actúa sobre reportes escalados que siguen sin resolver.')
    afectado = incidencia.usuario_reportado
    if afectado is None:
        raise NoSePuede('La cuenta reportada ya no existe.')
    if es_intocable(afectado):
        raise NoSePuede('No se puede actuar sobre un administrador.')
    perfil = perfil_de(afectado)
    if accion == Accion.OCULTAR_PERFIL:
        if perfil is None or afectado.rol != Usuario.Rol.DOCTOR:
            raise NoSePuede('Solo se puede ocultar el perfil de un especialista.')
        if perfil.oculto:
            raise NoSePuede('Este perfil ya está oculto.')
    elif accion == Accion.SUSPENDER:
        if not afectado.is_active:
            raise NoSePuede('Esta cuenta ya está suspendida.')
    elif accion == Accion.QUITAR_FOTO:
        if perfil is None or not perfil.foto:
            raise NoSePuede('Esta persona no tiene foto de perfil.')
    return afectado, perfil


def opciones(incidencia):
    """Las cuatro acciones para el panel, cada una con si está disponible y, si no, por qué."""
    resultado = []
    for clave, accion in ACCIONES.items():
        try:
            revisar(incidencia, accion)
            disponible, razon = True, ''
        except NoSePuede as aviso:
            disponible, razon = False, str(aviso)
        resultado.append({'accion': accion, 'clave': clave, 'disponible': disponible,
                          'razon': razon, **TEXTOS[accion]})
    return resultado


def aplicar(incidencia_pk, accion, admin, motivo):
    """Hace la acción, la registra y marca el reporte como resuelto. Devuelve el registro.

    Todo en una transacción: si algo falla no queda nada a medias. Aparta (select_for_update)
    la incidencia: si dos administradores actúan a la vez, el segundo ve el reporte ya resuelto.
    Quién actúa (admin) debe ser el Administrador: la vista lo comprueba antes.
    """
    with transaction.atomic():
        incidencia = (Incidencia.objects.select_for_update()
                      .select_related('usuario_reportado').get(pk=incidencia_pk))
        afectado, perfil = revisar(incidencia, accion)
        canceladas = 0
        if accion == Accion.OCULTAR_PERFIL:
            perfil.oculto = True
            perfil.save(update_fields=['oculto'])
        elif accion == Accion.SUSPENDER:
            afectado.is_active = False
            afectado.save(update_fields=['is_active'])
            canceladas = citas.cancelar_por_suspension(afectado)
        elif accion == Accion.QUITAR_FOTO:
            anterior = perfil.foto
            perfil.foto = ''
            perfil.save(update_fields=['foto'])
            transaction.on_commit(lambda: borrar_archivo(anterior))
        registro = AccionModeracion.objects.create(
            incidencia=incidencia, afectado=afectado, accion=accion, motivo=motivo,
            realizada_por=admin, citas_canceladas=canceladas)
        auditoria.registrar(admin, AUDITORIA_DE[accion], afectado)
        incidencia.cambiar_estado(
            Incidencia.Estado.RESUELTA, admin, f'{Accion(accion).label}. Motivo: {motivo}',
            solo_si_soporte=False)
    return registro


def quitar_foto_de_perfil(perfil_pk, admin, motivo, detalle=''):
    """Quitar la foto de un perfil desde el panel, sin que haya un reporte
    (botón del detalle del perfil y acción de la lista, en usuarios/admin.py).

    Igual que "Quitar foto" de un reporte: el campo queda vacío (el perfil vuelve a
    mostrar las iniciales) y el archivo se borra de la carpeta privada cuando la base
    confirma el cambio (on_commit: si algo falla, la foto no se pierde). Queda en el
    registro de auditoría (quién y cuándo, nunca la imagen ni el motivo: decisión del
    equipo, la auditoría no cambia), que también se copia al registro de seguridad.
    Aparta el perfil (select_for_update): si dos administradores la quitan a la vez, el
    segundo ya no encuentra foto.
    motivo: una clave de MOTIVOS_FOTO (ya revisada con MotivoQuitarFotoForm); detalle:
    el texto libre de "Otro". Al especialista le llega el aviso "Foto de perfil
    retirada" con el motivo y un enlace a Mi perfil, en la misma transacción.
    Devuelve True si la quitó y False si el perfil ya no tenía foto.
    La vista revisa antes que `admin` sea el Administrador con el doble factor verificado.
    """
    texto = texto_motivo_foto(motivo, detalle)
    with transaction.atomic():
        perfil = (PerfilEspecialista.objects.select_for_update().select_related('usuario')
                  .get(pk=perfil_pk))
        if not perfil.foto:
            return False
        anterior = perfil.foto
        perfil.foto = ''
        perfil.save(update_fields=['foto'])
        auditoria.registrar(admin, auditoria.Accion.QUITAR_FOTO, perfil)
        notificaciones.foto_retirada(perfil.usuario, texto)
        transaction.on_commit(lambda: borrar_archivo(anterior))
    return True


def avisar_por_correo(registro):
    """Correo a la persona afectada con el motivo. Devuelve True si se mandó.

    No se manda al "no hacer nada", ni si la cuenta ya no existe o no tiene correo.
    Si el correo falla, no se deshace la acción (queda en el registro de errores).
    El correo no dice quién reportó ni que hubo un reporte.
    """
    afectado = registro.afectado
    if registro.accion == Accion.NADA or afectado is None or not afectado.email:
        return False
    medida, consecuencia = MEDIDAS[registro.accion]
    contexto = {'usuario': afectado, 'medida': medida, 'consecuencia': consecuencia,
                'motivo': registro.motivo, 'NOMBRE_APP': settings.NOMBRE_APP}
    try:
        send_mail(
            subject=render_to_string('moderacion/correo_asunto.txt', contexto).strip(),
            message=render_to_string('moderacion/correo.txt', contexto),
            from_email=None,  # usa DEFAULT_FROM_EMAIL
            recipient_list=[afectado.email],
        )
    except Exception:
        logger.exception('No se pudo enviar el correo de la acción %s', registro.pk)
        return False
    return True


def revertir(registro_pk, admin):
    """Deshace ocultar perfil o suspender cuenta y lo anota. Devuelve el registro.

    Las citas que se cancelaron al suspender NO se restauran. Quitar la foto no se revierte.
    """
    with transaction.atomic():
        registro = (AccionModeracion.objects.select_for_update()
                    .select_related('afectado').get(pk=registro_pk))
        if not registro.se_puede_revertir:
            raise NoSePuede('Esta acción ya se revirtió o no se puede revertir.')
        afectado = registro.afectado
        if afectado is None:
            raise NoSePuede('La cuenta ya no existe.')
        if registro.accion == Accion.OCULTAR_PERFIL:
            PerfilEspecialista.objects.filter(usuario=afectado).update(oculto=False)
        else:
            afectado.is_active = True
            afectado.save(update_fields=['is_active'])
        registro.revertida_por = admin
        registro.revertida_en = timezone.now()
        registro.save(update_fields=['revertida_por', 'revertida_en'])
        auditoria.registrar(admin, AUDITORIA_REVERTIR[registro.accion], afectado)
    return registro


def cerrar_suspensiones(usuario, admin):
    """Si el administrador reactiva la cuenta desde Usuarios, la suspensión que seguía
    abierta en el registro queda como revertida (quién y cuándo)."""
    return AccionModeracion.objects.filter(
        afectado=usuario, accion=Accion.SUSPENDER, revertida_en__isnull=True,
    ).update(revertida_por=admin, revertida_en=timezone.now())
