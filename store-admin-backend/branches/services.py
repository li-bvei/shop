from django.contrib.admin.utils import NestedObjects
from django.db import router
from rest_framework.exceptions import ValidationError

from .models import Branch

# Rows every branch gets automatically at creation (see
# organizations.services.create_branch_for_organization) — losing them with
# the branch loses nothing anyone entered.
_SEED_ONLY_MODELS = {
    ('branches', 'branch'),
    ('paymentmethods', 'paymentmethoddef'),
    ('scheduling', 'branchschedulesetting'),
}


def guard_branch_deletion(branch: Branch):
    """Raise unless deleting `branch` is harmless.

    Almost every business table (daily reports, purchases, staff, shifts,
    wages, loyalty data…) hangs off Branch with on_delete=CASCADE, so a
    plain delete would silently wipe the branch's whole history. Only a
    branch with no accounts and nothing but its seed rows may be deleted.
    Shared by the tenant admin's Settings screen and the platform console.
    """
    if branch.users.exists():
        raise ValidationError({'detail': ['branch-has-accounts']})

    collector = NestedObjects(using=router.db_for_write(Branch))
    collector.collect([branch])
    if collector.protected:
        raise ValidationError({'detail': ['branch-has-data']})
    for model, objs in collector.model_objs.items():
        if objs and (model._meta.app_label, model._meta.model_name) not in _SEED_ONLY_MODELS:
            raise ValidationError({'detail': ['branch-has-data']})
