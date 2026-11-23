from django.db import migrations, models


class Migration(migrations.Migration):
    """Agrega el municipio al perfil del especialista.

    Los perfiles que ya existen reciben '' (vacío) para no romperlos.
    preserve_default=False: ese '' solo se usa en esta migración; en el modelo
    el municipio sigue siendo obligatorio, igual que la ciudad.
    """

    dependencies = [
        ('usuarios', '0005_indices_busqueda'),
    ]

    operations = [
        migrations.AddField(
            model_name='perfilespecialista',
            name='municipio',
            field=models.CharField(default='', max_length=100, verbose_name='municipio'),
            preserve_default=False,
        ),
        migrations.AddIndex(
            model_name='perfilespecialista',
            index=models.Index(fields=['estado'], name='perfil_estado_idx'),
        ),
        migrations.AddIndex(
            model_name='perfilespecialista',
            index=models.Index(fields=['municipio'], name='perfil_municipio_idx'),
        ),
    ]
