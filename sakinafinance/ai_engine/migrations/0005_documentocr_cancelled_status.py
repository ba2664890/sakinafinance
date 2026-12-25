from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('ai_engine', '0004_alter_documentocr_document_type'),
    ]

    operations = [
        migrations.AlterField(
            model_name='documentocr',
            name='status',
            field=models.CharField(
                choices=[
                    ('uploaded', 'Téléchargé'),
                    ('processing', 'Traitement en cours'),
                    ('extracted', 'Données extraites'),
                    ('validated', 'Validé'),
                    ('failed', 'Échec'),
                    ('cancelled', 'Annulé'),
                ],
                default='uploaded',
                max_length=20,
            ),
        ),
    ]
