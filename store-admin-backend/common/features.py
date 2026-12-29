"""Per-organization feature modules.

A platform super admin (Django `is_superuser`) can switch a module off for
one Organization; every account in that Organization — admin, branch and
staff alike — then loses it, and hitting the API directly returns 403
`feature-disabled` so the frontend can show a "contact your administrator"
page.

Absence of an `OrganizationFeature` row means enabled, so nothing changes
for existing tenants until the operator flips something. Adding a new
gateable module is just a new entry in `FEATURE_REGISTRY` + its path
prefixes here — no migration.
"""

# key -> display names (both locales, matching the Branch/Org name_zh/name_ja
# convention — the backend never picks a display locale).
FEATURE_REGISTRY = {
    'products': {'name_zh': '商品管理', 'name_ja': '商品管理'},
    'inventory': {'name_zh': '库存管理', 'name_ja': '在庫管理'},
    'purchasing': {'name_zh': '进货管理', 'name_ja': '仕入管理'},
    'suppliers': {'name_zh': '供应商', 'name_ja': '仕入先管理'},
    'scheduling': {'name_zh': '排班管理', 'name_ja': 'シフト管理'},
    'attendance': {'name_zh': '员工出勤', 'name_ja': '勤怠管理'},
    'wages': {'name_zh': '工资计算', 'name_ja': '給与計算'},
    'wages_total': {'name_zh': '月报工资总额', 'name_ja': '月次給与総額'},
    'promotions': {'name_zh': '积分卡活动', 'name_ja': 'ポイントカード'},
    'billing': {'name_zh': '挂账与请求书', 'name_ja': '売掛・請求書'},
    'tax': {'name_zh': '消费税率与发票号', 'name_ja': '消費税率・インボイス'},
}

# API path (relative to /api/) prefix -> feature key. The guest loyalty
# endpoints (/api/promotions/guest/...) are deliberately absent: a customer
# holding a card is never blocked by their chain's subscription state.
_PATH_FEATURE_PREFIXES = (
    ('products', 'products'),
    ('stock-transactions', 'inventory'),
    ('stock', 'inventory'),
    ('purchases', 'purchasing'),
    ('suppliers', 'suppliers'),
    ('branch-schedule-settings', 'scheduling'),
    ('shift-templates', 'scheduling'),
    ('schedule-periods', 'scheduling'),
    ('availability-requests', 'scheduling'),
    ('shifts', 'scheduling'),
    ('actual-work-records', 'attendance'),
    ('attendance-punches', 'attendance'),
    ('attendance-corrections', 'attendance'),
    ('attendance-change-logs', 'attendance'),
    ('wage-rules', 'wages'),
    ('wage-monthly-closings', 'wages'),
    ('wage-employee-results', 'wages'),
    ('promotions/campaigns', 'promotions'),
    ('promotions/customers', 'promotions'),
    ('promotions/spend-verifications', 'promotions'),
    ('promotions/prizes', 'promotions'),
    ('promotions/milestones', 'promotions'),
    ('promotions/checkin-milestones', 'promotions'),
    ('promotions/vouchers', 'promotions'),
    ('promotions/risk-events', 'promotions'),
    ('promotions/staff-permissions', 'promotions'),
    ('promotions/redemption-options', 'promotions'),
    ('billing', 'billing'),
)


def feature_for_path(path: str):
    """The feature key gating `path` (a request.path like '/api/products/3/'),
    or None if the path isn't module-gated."""
    prefix = '/api/'
    if not path.startswith(prefix):
        return None
    rest = path[len(prefix):]
    for p, feature in _PATH_FEATURE_PREFIXES:
        if rest == p or rest.startswith(p + '/'):
            return feature
    return None


import time

_FEATURES_CACHE_TTL = 15.0
# In-process TTL cache (not Django's DatabaseCache) so feature checks cost
# zero MySQL queries on cache hit and never add promotions_cache_table traffic.
_LOCAL_CACHE: dict = {}


def invalidate_org_features_cache(organization_id=None) -> None:
    if organization_id is None:
        _LOCAL_CACHE.clear()
    else:
        _LOCAL_CACHE.pop(organization_id, None)


def _disabled_features(organization_id) -> set:
    from organizations.models import OrganizationFeature

    if not organization_id:
        return set()
    now = time.monotonic()
    entry = _LOCAL_CACHE.get(organization_id)
    if entry is not None and entry[0] > now:
        return set(entry[1])
    disabled = frozenset(
        OrganizationFeature.objects
        .filter(organization_id=organization_id, enabled=False)
        .values_list('feature', flat=True)
    )
    _LOCAL_CACHE[organization_id] = (now + _FEATURES_CACHE_TTL, disabled)
    return set(disabled)


def org_feature_enabled(organization_id, feature: str) -> bool:
    if feature not in FEATURE_REGISTRY:
        return True
    return feature not in _disabled_features(organization_id)


def enabled_features_for_org(organization_id) -> list:
    """Ordered list of the feature keys this organization is entitled to."""
    disabled = _disabled_features(organization_id)
    return [key for key in FEATURE_REGISTRY if key not in disabled]


def visible_features_for_org(organization) -> list:
    """Entitled features minus any modules the tenant's own admin hid in Settings."""
    if not organization:
        return []
    hidden = set(getattr(organization, 'hidden_features', None) or [])
    return [key for key in enabled_features_for_org(organization.id) if key not in hidden]


def org_visible_feature_enabled(organization, feature: str) -> bool:
    """True only when BOTH platform-entitled AND not hidden by the tenant."""
    if not organization:
        return False
    if not org_feature_enabled(organization.id, feature):
        return False
    hidden = set(getattr(organization, 'hidden_features', None) or [])
    return feature not in hidden


def feature_state_for_org(organization_id) -> list:
    """Every registered module + whether this org has it — for the platform
    admin UI."""
    disabled = _disabled_features(organization_id)
    return [
        {'feature': key, 'enabled': key not in disabled, **meta}
        for key, meta in FEATURE_REGISTRY.items()
    ]
