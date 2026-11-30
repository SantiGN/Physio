"""Registro de auditoría del administrador (RNF-11).

Un solo lugar para anotar lo que el administrador hace en el panel interno:
consultar un chat, ocultar o mostrar una reseña, aprobar, rechazar o devolver a
pendiente una verificación, las acciones sobre un reporte (ocultar perfil, suspender,
quitar foto), sus reversiones y los borrados.

Reglas:
- Solo se INSERTA (ver RegistroAuditoria en models.py). En el panel solo se consulta.
- Se anota dentro de la misma transacción que la acción: si la acción falla, el
  registro tampoco queda; y si el registro falla, la acción no se hace.
- Guarda quién (el administrador), qué se hizo, el tipo y el número del objeto y cuándo.
  NUNCA el texto de un mensaje, la descripción de un reporte, el motivo escrito ni
  datos de salud.
"""
from .models import RegistroAuditoria

Accion = RegistroAuditoria.Accion


def registrar(admin, accion, objeto):
    """Anota que `admin` hizo `accion` sobre `objeto` (cualquier modelo guardado).

    Devuelve el registro. Si no hay una cuenta que actúe, da error a propósito: una
    acción del panel sin responsable no debe pasar sin quedar anotada.
    """
    if admin is None or not getattr(admin, 'pk', None):
        raise ValueError('El registro de auditoría necesita la cuenta que actúa.')
    if accion not in Accion.values:
        raise ValueError(f'Acción de auditoría desconocida: {accion}')
    if objeto.pk is None:
        raise ValueError('El objeto debe estar guardado para anotarlo.')
    return RegistroAuditoria.objects.create(
        admin=admin, admin_usuario=admin.get_username(), accion=accion,
        tipo_objeto=objeto._meta.model_name, objeto_id=objeto.pk)
