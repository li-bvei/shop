"""Who may open /lottery.

The tool is personal and has nothing to do with the shops, so it has its own
sign-in: a numeric passcode per person (LotteryAccess), set on the server
with `manage.py lottery_passcode`. A shop account's token opens nothing here,
and a passcode opens nothing else.

After the passcode is entered once, the device keeps an HttpOnly cookie
(limited to /api/lottery/) that is renewed on every visit. The cookie is tied
to the passcode's hash: changing or removing a passcode signs out every
device that used it.
"""
from django.conf import settings
from django.contrib.auth.hashers import check_password
from django.core import signing
from django.utils.crypto import constant_time_compare, salted_hmac
from rest_framework.authentication import BaseAuthentication
from rest_framework.throttling import SimpleRateThrottle

from promotions.utils import client_ip

from .models import LotteryAccess

COOKIE_NAME = 'lottery_access'
COOKIE_PATH = '/api/lottery/'
COOKIE_MAX_AGE = 180 * 24 * 60 * 60
SALT = 'lottery.access'


def _fingerprint(access):
    return salted_hmac(SALT, access.passcode_hash).hexdigest()[:32]


def find_by_passcode(passcode):
    """The person this passcode belongs to, or None. Every row is checked, so
    the answer takes the same time whichever one matches."""
    matches = [access for access in LotteryAccess.objects.all() if check_password(passcode, access.passcode_hash)]
    return matches[0] if matches else None


def remember_device(response, access):
    response.set_cookie(
        COOKIE_NAME, signing.dumps({'id': access.pk, 'f': _fingerprint(access)}, salt=SALT),
        max_age=COOKIE_MAX_AGE, path=COOKIE_PATH, httponly=True, samesite='Strict', secure=settings.GUEST_COOKIE_SECURE,
    )
    return response


def forget_device(response):
    response.delete_cookie(COOKIE_NAME, path=COOKIE_PATH, samesite='Strict')
    return response


class LotteryAuthentication(BaseAuthentication):
    """Sets request.user to the LotteryAccess behind the device's cookie."""

    def authenticate(self, request):
        try:
            data = signing.loads(request.COOKIES.get(COOKIE_NAME, ''), salt=SALT, max_age=COOKIE_MAX_AGE)
        except signing.BadSignature:
            return None
        access = LotteryAccess.objects.select_related('organization').filter(pk=data['id']).first()
        if access is None or not constant_time_compare(data['f'], _fingerprint(access)):
            return None
        return access, None

    def authenticate_header(self, request):
        return 'LotteryPasscode'  # makes DRF answer 401 instead of 403


class PasscodeIpThrottle(SimpleRateThrottle):
    scope = 'lottery_passcode_ip'

    def get_cache_key(self, request, view):
        return self.cache_format % {'scope': self.scope, 'ident': client_ip(request) or 'unknown'}


class PasscodeTotalThrottle(SimpleRateThrottle):
    """All sources together: a passcode alone (no account name) must not be
    guessable by spreading the attempts over many addresses. Devices that
    already hold a cookie are not affected."""

    scope = 'lottery_passcode_total'

    def get_cache_key(self, request, view):
        return self.cache_format % {'scope': self.scope, 'ident': 'all'}
