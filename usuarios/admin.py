from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from .models import Usuario

@admin.register(Usuario)
class UsuarioAdmin(UserAdmin):
    # Formulario para editar un usuario existente
    fieldsets = UserAdmin.fieldsets + (
        ('Rol en el sistema', {'fields': ('rol',)}),
        ('Contacto', {'fields': ('telefono', 'mostrar_telefono')}),
        ('Legal', {'fields': ('terminos_aceptados_en',)}),
    )
    # Formulario para crear un usuario nuevo
    add_fieldsets = UserAdmin.add_fieldsets + (
        ('Datos de contacto', {'fields': ('email',)}),
        ('Rol en el sistema', {'fields': ('rol',)}),
    )
    list_display = ('username', 'email', 'first_name', 'last_name', 'rol', 'is_staff')
    list_filter = ('rol', 'is_staff', 'is_active')
