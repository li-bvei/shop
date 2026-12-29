from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import (
    AuditLogListView, ChangePasswordView, DemoLeaveView, DemoLoginView,
    MeView, OrganizationView, PreferenceView, UserViewSet,
)

router = DefaultRouter()
router.register('users', UserViewSet, basename='user')

urlpatterns = [
    path('public/demo-login/', DemoLoginView.as_view(), name='public-demo-login'),
    path('public/demo-leave/', DemoLeaveView.as_view(), name='public-demo-leave'),
    path('auth/me/', MeView.as_view(), name='auth-me'),
    path('auth/change-password/', ChangePasswordView.as_view(), name='auth-change-password'),
    path('auth/preference/', PreferenceView.as_view(), name='auth-preference'),
    path('organization/', OrganizationView.as_view(), name='organization'),
    path('audit-logs/', AuditLogListView.as_view(), name='audit-logs'),
] + router.urls
