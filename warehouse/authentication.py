"""Per-session bearer tokens: several concurrent sessions per user, individually revocable, expiring."""
import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework import exceptions
from rest_framework.authentication import BaseAuthentication, get_authorization_header

from .models import AuthToken

TOKEN_TTL = timedelta(hours=getattr(settings, "AUTH_TOKEN_TTL_HOURS", 12))


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def issue_token(user) -> str:
    AuthToken.objects.filter(user=user, expires_at__lt=timezone.now()).delete()  # opportunistic cleanup
    raw = secrets.token_urlsafe(32)
    AuthToken.objects.create(key_hash=_hash(raw), user=user, expires_at=timezone.now() + TOKEN_TTL)
    return raw


def revoke_all(user) -> None:
    AuthToken.objects.filter(user=user).delete()


class SessionTokenAuthentication(BaseAuthentication):
    keyword = "Token"

    def authenticate_header(self, request):
        return self.keyword

    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if not parts or parts[0].lower() != self.keyword.lower().encode():
            return None
        if len(parts) != 2:
            raise exceptions.AuthenticationFailed("Invalid token header.")
        try:
            raw = parts[1].decode()
        except UnicodeError:
            raise exceptions.AuthenticationFailed("Invalid token header.")
        token = AuthToken.objects.select_related("user").filter(key_hash=_hash(raw)).first()
        if token is None or token.expires_at <= timezone.now() or not token.user.is_active:
            raise exceptions.AuthenticationFailed("Session expired or invalid. Please sign in again.")
        return token.user, token
