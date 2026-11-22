from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import (
    AuthenticationForm, PasswordChangeForm, PasswordResetForm, SetPasswordForm,
)
from django.db import transaction
from django.utils import timezone

from .models import PerfilEspecialista, Usuario


USUARIO_MIN = 4
USUARIO_MAX = 30


class RegistroBaseForm(forms.ModelForm):
    """Base del registro (paciente y especialista). La contraseña se pide una sola vez.

    Cada formulario hijo define el rol que se asigna a la cuenta nueva."""

    rol = None

    password = forms.CharField(
        label='Contraseña',
        strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text='Al menos 8 caracteres. Evita contraseñas comunes o solo con números.',
    )
    terminos = forms.BooleanField(
        required=True,
        error_messages={
            'required': 'Debes aceptar los Términos y condiciones y la Política de privacidad.'
        },
    )

    # Orden en que se muestran los campos
    field_order = ['email', 'first_name', 'last_name', 'username', 'password', 'terminos']

    class Meta:
        model = Usuario
        fields = ['email', 'first_name', 'last_name', 'username']
        labels = {
            'email': 'Correo electrónico',
            'first_name': 'Nombre(s)',
            'last_name': 'Apellido(s)',
            'username': 'Usuario',
        }
        help_texts = {
            'username': f'Entre {USUARIO_MIN} y {USUARIO_MAX} caracteres. '
                        'Solo letras, números y @ . + - _',
        }
        widgets = {
            'email': forms.EmailInput(attrs={'autocomplete': 'email'}),
            'first_name': forms.TextInput(attrs={'autocomplete': 'given-name'}),
            'last_name': forms.TextInput(attrs={'autocomplete': 'family-name'}),
            'username': forms.TextInput(attrs={'autocomplete': 'username'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # En el modelo nombre y apellido son opcionales; aquí los hacemos obligatorios.
        self.fields['first_name'].required = True
        self.fields['last_name'].required = True
        # El modelo permite 150 caracteres; en el registro limitamos a 30.
        self.fields['username'].widget.attrs['maxlength'] = USUARIO_MAX

    def clean_email(self):
        email = self.cleaned_data['email'].strip()
        if Usuario.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('Ya existe una cuenta con este correo electrónico.')
        return email

    def clean_username(self):
        username = self.cleaned_data['username']
        if not USUARIO_MIN <= len(username) <= USUARIO_MAX:
            raise forms.ValidationError(
                f'El usuario debe tener entre {USUARIO_MIN} y {USUARIO_MAX} caracteres '
                f'(escribiste {len(username)}).'
            )
        if Usuario.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError('Ese nombre de usuario ya está en uso. Elige otro.')
        return username

    def _post_clean(self):
        super()._post_clean()
        # Revisa la contraseña con las reglas de AUTH_PASSWORD_VALIDATORS
        # (largo mínimo, no muy común, no parecida al usuario, etc.).
        password = self.cleaned_data.get('password')
        if password:
            try:
                password_validation.validate_password(password, self.instance)
            except forms.ValidationError as error:
                self.add_error('password', error)

    def save(self, commit=True):
        usuario = super().save(commit=False)
        usuario.set_password(self.cleaned_data['password'])  # se guarda cifrada
        usuario.rol = self.rol
        usuario.terminos_aceptados_en = timezone.now()
        if commit:
            usuario.save()
        return usuario


class RegistroPacienteForm(RegistroBaseForm):
    rol = Usuario.Rol.PACIENTE


class RegistroEspecialistaForm(RegistroBaseForm):
    """Alta de especialistas: crea el usuario (rol doctor) y su perfil en pendiente."""

    rol = Usuario.Rol.DOCTOR

    especialidad = forms.CharField(label='Especialidad', max_length=100)
    ciudad = forms.CharField(label='Ciudad', max_length=100)
    estado = forms.CharField(label='Estado', max_length=100)
    direccion = forms.CharField(label='Dirección', max_length=255)

    field_order = [
        'email', 'first_name', 'last_name', 'especialidad', 'ciudad', 'estado',
        'direccion', 'username', 'password', 'telefono', 'terminos',
    ]

    class Meta(RegistroBaseForm.Meta):
        fields = RegistroBaseForm.Meta.fields + ['telefono']
        labels = {**RegistroBaseForm.Meta.labels, 'telefono': 'Teléfono'}
        widgets = {
            **RegistroBaseForm.Meta.widgets,
            'telefono': forms.TextInput(attrs={'type': 'tel', 'autocomplete': 'tel'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['telefono'].required = True
        self.fields['especialidad'].widget.attrs['autocomplete'] = 'off'
        self.fields['estado'].widget.attrs['autocomplete'] = 'address-level1'
        self.fields['ciudad'].widget.attrs['autocomplete'] = 'address-level2'
        self.fields['direccion'].widget.attrs['autocomplete'] = 'street-address'

    def clean_telefono(self):
        telefono = self.cleaned_data['telefono'].strip()
        digitos = [c for c in telefono if c.isdigit()]
        if len(digitos) < 10 or any(not (c.isdigit() or c in '+ -()') for c in telefono):
            raise forms.ValidationError('Escribe un teléfono válido de al menos 10 dígitos.')
        return telefono

    def save(self, commit=True):
        usuario = super().save(commit=False)
        if not commit:
            return usuario
        # Usuario y perfil se guardan juntos: si uno falla, no se guarda ninguno.
        with transaction.atomic():
            usuario.save()
            PerfilEspecialista.objects.create(
                usuario=usuario,
                especialidad=self.cleaned_data['especialidad'],
                ciudad=self.cleaned_data['ciudad'],
                estado=self.cleaned_data['estado'],
                direccion=self.cleaned_data['direccion'],
            )
        return usuario


class EntrarForm(AuthenticationForm):
    """Formulario de inicio de sesión de Django con textos propios."""

    error_messages = {
        **AuthenticationForm.error_messages,
        'invalid_login': 'Usuario o contraseña incorrectos.',
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = 'Usuario'
        self.fields['password'].label = 'Contraseña'

        
class RecuperarContrasenaForm(PasswordResetForm):
    """Pide el correo para enviar el enlace de recuperación."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['email'].label = 'Correo electrónico'


class NuevaContrasenaForm(SetPasswordForm):
    """Contraseña nueva con textos en "tú" (los de Django dicen "Su contraseña")."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['new_password1'].label = 'Contraseña nueva'
        self.fields['new_password1'].help_text = (
            'Al menos 8 caracteres. Evita contraseñas comunes o solo con números.')
        self.fields['new_password2'].label = 'Confirma tu contraseña nueva'
        self.fields['new_password2'].help_text = 'Escríbela otra vez, igual que arriba.'
        

# ===== Mi cuenta (RF-03) =====

class MiCuentaForm(forms.ModelForm):
    """Datos personales. Rol, is_staff y verificación NO están aquí: solo los cambia el admin."""

    class Meta:
        model = Usuario
        fields = ['email', 'first_name', 'last_name', 'telefono', 'mostrar_telefono']
        labels = {
            'email': 'Correo electrónico',
            'first_name': 'Nombre(s)',
            'last_name': 'Apellido(s)',
            'telefono': 'Teléfono',
            'mostrar_telefono': 'Mostrar mi teléfono en mi perfil',
        }
        widgets = {
            'email': forms.EmailInput(attrs={'autocomplete': 'email'}),
            'telefono': forms.TextInput(attrs={'type': 'tel', 'autocomplete': 'tel'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['first_name'].required = True
        self.fields['last_name'].required = True
        es_especialista = self.instance.rol == Usuario.Rol.DOCTOR
        # El especialista necesita teléfono; el paciente no, y no tiene perfil público
        self.fields['telefono'].required = es_especialista
        if not es_especialista:
            del self.fields['mostrar_telefono']

    def clean_email(self):
        email = self.cleaned_data['email'].strip()
        otros = Usuario.objects.filter(email__iexact=email).exclude(pk=self.instance.pk)
        if otros.exists():
            raise forms.ValidationError('Ya existe una cuenta con este correo electrónico.')
        return email

    def clean_telefono(self):
        telefono = self.cleaned_data['telefono'].strip()
        if telefono:
            digitos = [c for c in telefono if c.isdigit()]
            if len(digitos) < 10 or any(not (c.isdigit() or c in '+ -()') for c in telefono):
                raise forms.ValidationError('Escribe un teléfono válido de al menos 10 dígitos.')
        return telefono


class PerfilEspecialistaForm(forms.ModelForm):
    """Datos profesionales del especialista (sin estado_verificacion)."""

    class Meta:
        model = PerfilEspecialista
        fields = [
            'especialidad', 'ciudad', 'estado', 'direccion',
            'precio_min', 'precio_max', 'fecha_nacimiento', 'credenciales', 'trayectoria',
        ]
        labels = {
            'especialidad': 'Especialidad',
            'ciudad': 'Ciudad',
            'estado': 'Estado',
            'direccion': 'Dirección del consultorio',
            'precio_min': 'Precio mínimo por sesión (pesos)',
            'precio_max': 'Precio máximo por sesión (pesos)',
            'fecha_nacimiento': 'Fecha de nacimiento',
            'credenciales': 'Credenciales',
            'trayectoria': 'Trayectoria',
        }
        help_texts = {
            'precio_min': 'Opcional. Solo números, sin signo de pesos.',
            'credenciales': 'Opcional. Por ejemplo: licenciatura, cédula, certificaciones.',
            'trayectoria': 'Opcional. Tu experiencia en pocas líneas.',
        }
        widgets = {
            # type="date" muestra el selector de fecha del navegador.
            # El formato %Y-%m-%d es el que ese selector necesita para mostrar el valor guardado.
            'fecha_nacimiento': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'precio_min': forms.NumberInput(attrs={'min': 1, 'inputmode': 'numeric'}),
            'precio_max': forms.NumberInput(attrs={'min': 1, 'inputmode': 'numeric'}),
            'credenciales': forms.Textarea(attrs={'rows': 3}),
            'trayectoria': forms.Textarea(attrs={'rows': 4}),
        }


class CambiarContrasenaForm(PasswordChangeForm):
    """Cambiar contraseña con sesión iniciada, con textos en "tú"."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['old_password'].label = 'Contraseña actual'
        self.fields['new_password1'].label = 'Contraseña nueva'
        self.fields['new_password1'].help_text = (
            'Al menos 8 caracteres. Evita contraseñas comunes o solo con números.')
        self.fields['new_password2'].label = 'Confirma tu contraseña nueva'
        self.fields['new_password2'].help_text = 'Escríbela otra vez, igual que arriba.'


class EliminarCuentaForm(forms.Form):
    """Pide la contraseña antes de borrar, por si alguien dejó la sesión abierta."""

    password = forms.CharField(
        label='Escribe tu contraseña para confirmar',
        strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'current-password'}),
    )

    def __init__(self, *args, usuario, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario

    def clean_password(self):
        password = self.cleaned_data['password']
        if not self.usuario.check_password(password):
            raise forms.ValidationError('La contraseña no es correcta.')
        return password