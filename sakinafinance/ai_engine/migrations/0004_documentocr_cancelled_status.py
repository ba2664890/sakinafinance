from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('ai_engine', '0003_chatsession_chatmessage'),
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
