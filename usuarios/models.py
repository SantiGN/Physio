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
