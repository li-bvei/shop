from django.db import migrations, models
import organizations.models


def apply_a2_switch_defaults(apps, schema_editor):
    Organization = apps.get_model('organizations', 'Organization')
    OrganizationFeature = apps.get_model('organizations', 'OrganizationFeature')

    for org in Organization.objects.all():
        # Monthly wage totals default OFF for existing real tenants; demo-showcase keeps all switches ON.
        if org.code != 'demo-showcase':
            hidden = list(org.hidden_features or [])
            if 'wages_total' not in hidden:
                hidden.append('wages_total')
                org.hidden_features = sorted(set(hidden))
                org.save(update_fields=['hidden_features'])

        # If platform already turned off `scheduling` for an org, keep `attendance` off too
        # so separating attendance from scheduling does not suddenly expose it.
        if OrganizationFeature.objects.filter(
            organization=org, feature='scheduling', enabled=False,
        ).exists():
            OrganizationFeature.objects.update_or_create(
                organization=org, feature='attendance', defaults={'enabled': False},
            )


class Migration(migrations.Migration):

    dependencies = [
        ('organizations', '0009_organization_account_holder_furigana_and_more'),
    ]

    operations = [
        migrations.AlterField(
            model_name='organization',
            name='hidden_features',
            field=models.JSONField(blank=True, default=organizations.models.default_hidden_features),
        ),
        migrations.RunPython(apply_a2_switch_defaults, migrations.RunPython.noop),
    ]
