"""Registro de auditoría del administrador (RNF-11).

Solo se inserta y se anota en la misma transacción que la acción: si una falla, la
otra tampoco queda. Nunca guarda textos de mensajes, descripciones, motivos ni datos de salud.
"""
from .models import RegistroAuditoria

Accion = RegistroAuditoria.Accion


def registrar(admin, accion, objeto):
    """Anota que `admin` hizo `accion` sobre `objeto`. Sin admin falla a propósito."""
    if admin is None or not getattr(admin, 'pk', None):
        raise ValueError('El registro de auditoría necesita la cuenta que actúa.')
    if accion not in Accion.values:
        raise ValueError(f'Acción de auditoría desconocida: {accion}')
    if objeto.pk is None:
        raise ValueError('El objeto debe estar guardado para anotarlo.')
    return RegistroAuditoria.objects.create(
        admin=admin, admin_usuario=admin.get_username(), accion=accion,
        tipo_objeto=objeto._meta.model_name, objeto_id=objeto.pk)
