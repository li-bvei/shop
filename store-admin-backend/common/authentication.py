from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import AuthenticationFailed

from organizations.demo import DEMO_ORG_CODE
from organizations.demo_session import validate_and_touch_demo_session


class OrganizationScopedJWTAuthentication(JWTAuthentication):
    """Same as simplejwt's own authentication, plus three immediate guards:
      1. Tokens belonging to a suspended Organization (`active=False` or
         `subscription_status='suspended'`) are rejected on the very next request.
      2. Tokens carrying a stale `tv` (token_version) claim are rejected
         immediately after the user's password is changed or reset. Legacy
         tokens lacking `tv` default to version 1 so password changes revoke
         them too.
      3. Tokens belonging to the public demo tenant must carry an active
         `demo_sid`; if the demo was reset or the session timed out/closed,
         the request is rejected with `demo-session-expired`."""

    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        token_version = validated_token.get('tv', 1)
        if token_version != (user.token_version or 1):
            raise AuthenticationFailed('token-revoked', code='token_revoked')
        if not user.is_superuser and user.organization.effective_subscription_status == 'suspended':
            raise AuthenticationFailed('organization-suspended', code='organization_suspended')
        if not user.is_superuser and user.organization_id and user.organization.code == DEMO_ORG_CODE:
            validate_and_touch_demo_session(validated_token.get('demo_sid'))
        return user
