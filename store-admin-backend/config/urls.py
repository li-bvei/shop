from django.contrib import admin
from django.urls import include, path

from accounts.views import OrganizationScopedTokenObtainPairView, VersionedTokenRefreshView
from config.views import HealthCheckView

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/health/', HealthCheckView.as_view(), name='health-check'),
    path('api/token/', OrganizationScopedTokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('api/token/refresh/', VersionedTokenRefreshView.as_view(), name='token_refresh'),
    path('api/', include('accounts.urls')),
    path('api/', include('organizations.urls')),
    path('api/', include('branches.urls')),
    path('api/', include('staff.urls')),
    path('api/', include('paymentmethods.urls')),
    path('api/', include('dailyreports.urls')),
    path('api/', include('purchasing.urls')),
    path('api/', include('dashboard.urls')),
    path('api/', include('scheduling.urls')),
    path('api/', include('wages.urls')),
    path('api/', include('inventory.urls')),
    path('api/', include('lottery.urls')),
    path('api/', include('promotions.urls')),
    path('api/billing/', include('billing.urls')),
]
