from django.contrib.auth.models import AbstractUser
from django.db import models

class Usuario(AbstractUser):
    class Rol(models.TextChoices):
        PACIENTE = 'paciente'
        DOCTOR = 'doctor'
        SOPORTE = 'soporte'
        ADMIN = 'admin'
    rol = models.CharField(max_length=10, choices=Rol.choices, default=Rol.PACIENTE)