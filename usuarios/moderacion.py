"""Acciones del administrador sobre un reporte de usuario escalado (RF-18).

- Ocultar perfil (solo especialistas): fuera de la búsqueda y sin citas; puede entrar.
- Suspender: desactiva la cuenta y cancela sus citas futuras avisando a la otra persona.
- Quitar foto: se borra del disco.
- No hacer nada: se cierra sin cambios.

Solo reportes escalados, nunca sobre un administrador, con motivo obligatorio. La
incidencia queda resuelta con cambiar_estado. Ocultar y suspender se revierten. El
correo a la persona afectada nunca dice quién reportó ni que hubo un reporte.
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

# Lista cerrada: otro valor en la dirección da 404.
ACCIONES = {
    'ocultar-perfil': Accion.OCULTAR_PERFIL,
    'suspender': Accion.SUSPENDER,
    'quitar-foto': Accion.QUITAR_FOTO,
    'no-hacer-nada': Accion.NADA,
}
DIRECCION_DE = {accion: clave for clave, accion in ACCIONES.items()}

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

# No menciona reportes.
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
    """Solo el motivo: a quién y qué acción lo decide el servidor."""

    motivo = forms.CharField(
        label='Motivo', strip=True, min_length=10, max_length=AccionModeracion.MAX_MOTIVO,
        widget=forms.Textarea(attrs={'rows': 4, 'maxlength': AccionModeracion.MAX_MOTIVO}),
        error_messages={'required': 'Escribe el motivo.',
                        'min_length': 'Explica el motivo con al menos 10 caracteres.'})


# Quitar foto desde el panel sin reporte

# El texto es lo que lee el especialista en su aviso.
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
    """Motivo para quitar una foto. A quién se le quita lo decide el servidor."""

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
            datos['detalle'] = ''
        return datos


def texto_motivo_foto(motivo, detalle=''):
    """El texto de la lista o, con "Otro", lo que se escribió."""
    if motivo == OTRO:
        return detalle.strip().rstrip('.')
    return dict(MOTIVOS_FOTO)[motivo]


def es_intocable(usuario):
    """Nunca se actúa sobre un administrador (ni un superusuario)."""
    return usuario.is_superuser or usuario.es_administrador


def perfil_de(usuario):
    return PerfilEspecialista.objects.filter(usuario=usuario).first()


def revisar(incidencia, accion):
    """Devuelve (afectado, perfil) o lanza NoSePuede. `incidencia` ya viene apartada."""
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
    """Las cuatro acciones para el panel, con si están disponibles y por qué no."""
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
    """Hace la acción, la registra y resuelve el reporte, todo en una transacción.

    Aparta la incidencia: si dos administradores actúan a la vez, el segundo la ve resuelta.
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
    """Quita la foto de un perfil desde el panel, sin reporte. True si la quitó.

    El archivo se borra con on_commit para no perderlo si algo falla. Queda en auditoría
    (sin imagen ni motivo) y el especialista recibe el aviso con el motivo. Aparta el perfil
    para que dos administradores no la quiten a la vez.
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
    """Correo a la persona afectada con el motivo. True si se mandó.

    Si falla no se deshace la acción. Nunca dice quién reportó ni que hubo un reporte.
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
            from_email=None,
            recipient_list=[afectado.email],
        )
    except Exception:
        logger.exception('No se pudo enviar el correo de la acción %s', registro.pk)
        return False
    return True


def revertir(registro_pk, admin):
    """Deshace ocultar o suspender y lo anota. Las citas canceladas no se restauran."""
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
    """Al reactivar la cuenta desde Usuarios, la suspensión abierta queda como revertida."""
    return AccionModeracion.objects.filter(
        afectado=usuario, accion=Accion.SUSPENDER, revertida_en__isnull=True,
    ).update(revertida_por=admin, revertida_en=timezone.now())
