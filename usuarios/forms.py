from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import AuthenticationForm
from django.utils import timezone

from .models import Usuario


USUARIO_MIN = 4
USUARIO_MAX = 30


class RegistroPacienteForm(forms.ModelForm):
    """Formulario de alta para pacientes. La contraseña se pide una sola vez."""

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
        usuario.rol = Usuario.Rol.PACIENTE
        usuario.terminos_aceptados_en = timezone.now()
        if commit:
            usuario.save()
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
