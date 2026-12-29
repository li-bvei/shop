from django.urls import path

from .views import (
    PlatformBranchDetailView, PlatformOrganizationBranchesView, PlatformOrganizationDetailView,
    PlatformOrganizationFeaturesView, PlatformOrganizationListView, PlatformOrganizationUsersView,
    PlatformOverviewView, PlatformRegistrationApproveView, PlatformRegistrationListView,
    PlatformRegistrationRejectView, PlatformUserDetailView, PlatformUserResetPasswordView,
    PlatformUserSetActiveView, PublicRegistrationView,
)

urlpatterns = [
    path('public/register/', PublicRegistrationView.as_view(), name='public-register'),
    path('platform/overview/', PlatformOverviewView.as_view(), name='platform-overview'),
    path('platform/registrations/', PlatformRegistrationListView.as_view(), name='platform-registrations'),
    path(
        'platform/registrations/<int:reg_id>/approve/',
        PlatformRegistrationApproveView.as_view(),
        name='platform-registration-approve',
    ),
    path(
        'platform/registrations/<int:reg_id>/reject/',
        PlatformRegistrationRejectView.as_view(),
        name='platform-registration-reject',
    ),
    path('platform/organizations/', PlatformOrganizationListView.as_view(), name='platform-organizations'),
    path(
        'platform/organizations/<int:org_id>/',
        PlatformOrganizationDetailView.as_view(),
        name='platform-organization-detail',
    ),
    path(
        'platform/organizations/<int:org_id>/features/',
        PlatformOrganizationFeaturesView.as_view(),
        name='platform-organization-features',
    ),
    path(
        'platform/organizations/<int:org_id>/branches/',
        PlatformOrganizationBranchesView.as_view(),
        name='platform-organization-branches',
    ),
    path(
        'platform/organizations/<int:org_id>/users/',
        PlatformOrganizationUsersView.as_view(),
        name='platform-organization-users',
    ),
    path('platform/branches/<str:branch_id>/', PlatformBranchDetailView.as_view(), name='platform-branch-detail'),
    path('platform/users/<int:user_id>/', PlatformUserDetailView.as_view(), name='platform-user-detail'),
    path(
        'platform/users/<int:user_id>/reset_password/',
        PlatformUserResetPasswordView.as_view(),
        name='platform-user-reset-password',
    ),
    path(
        'platform/users/<int:user_id>/set_active/',
        PlatformUserSetActiveView.as_view(),
        name='platform-user-set-active',
    ),
]
