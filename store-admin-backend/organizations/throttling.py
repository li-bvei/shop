"""Rate limits on public self-registration (`/api/public/register/`).

Two independent ceilings using the shared DB cache: per-IP stops one host
flooding pending applications, and a global total stops distributed spam
from overwhelming the platform operator's approval queue.
"""
from rest_framework.throttling import SimpleRateThrottle

from promotions.utils import client_ip


class RegistrationIpThrottle(SimpleRateThrottle):
    scope = 'registration_ip'

    def get_cache_key(self, request, view):
        ident = client_ip(request) or 'unknown'
        return self.cache_format % {'scope': self.scope, 'ident': ident}


class RegistrationTotalThrottle(SimpleRateThrottle):
    scope = 'registration_total'

    def get_cache_key(self, request, view):
        return self.cache_format % {'scope': self.scope, 'ident': 'all'}
