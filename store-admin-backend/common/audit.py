"""Lightweight immutable tenant audit log helper."""
from __future__ import annotations


def log_audit(
    *,
    organization,
    actor=None,
    action: str,
    target_type: str = '',
    target_id: str = '',
    summary: str = '',
    metadata: dict | None = None,
):
    from organizations.models import AuditLog

    if organization is None:
        return None
    return AuditLog.objects.create(
        organization=organization,
        actor=actor if getattr(actor, 'pk', None) else None,
        actor_username=getattr(actor, 'username', '') or '',
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else '',
        summary=(summary or '')[:255],
        metadata=metadata or {},
    )
