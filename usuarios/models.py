from django.contrib.auth.models import AbstractUser
from django.db import models


class Usuario(AbstractUser):
    class Rol(models.TextChoices):
        # valor guardado en la base de datos, etiqueta que ve la persona
        PACIENTE = 'paciente', 'Paciente'
        DOCTOR = 'doctor', 'Especialista'
        SOPORTE = 'soporte', 'Soporte'
        ADMIN = 'admin', 'Administrador'

    rol = models.CharField(max_length=10, choices=Rol.choices, default=Rol.PACIENTE)

    # Reemplaza el email de AbstractUser: ahora es obligatorio y no se puede repetir.
    email = models.EmailField('correo electrónico', unique=True)
    telefono = models.CharField('teléfono', max_length=20, blank=True)
    mostrar_telefono = models.BooleanField('mostrar teléfono', default=False)
    terminos_aceptados_en = models.DateTimeField(
        'términos aceptados en', null=True, blank=True
    )

    class Meta:
        verbose_name = 'usuario'
        verbose_name_plural = 'usuarios'


class PerfilEspecialista(models.Model):
    """Datos profesionales de un usuario con rol doctor (uno a uno con Usuario)."""

    class Verificacion(models.TextChoices):
        PENDIENTE = 'pendiente', 'Pendiente'
        VERIFICADO = 'verificado', 'Verificado'
        RECHAZADO = 'rechazado', 'Rechazado'

    usuario = models.OneToOneField(
        Usuario, on_delete=models.CASCADE, related_name='perfil_especialista'
    )
    especialidad = models.CharField('especialidad', max_length=100)
    ciudad = models.CharField('ciudad', max_length=100)
    estado = models.CharField('estado', max_length=100)
    direccion = models.CharField('dirección', max_length=255)
    estado_verificacion = models.CharField(
        'estado de verificación', max_length=10,
        choices=Verificacion.choices, default=Verificacion.PENDIENTE,
    )

    class Meta:
        verbose_name = 'perfil de especialista'
        verbose_name_plural = 'perfiles de especialistas'

    def __str__(self):
        return f'{self.usuario.get_full_name() or self.usuario.username} ({self.especialidad})'
