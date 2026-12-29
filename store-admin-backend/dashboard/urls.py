from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import (
    AccountantPackView, AccountingExportView, DashboardRadarView, DashboardSummaryView,
    MonthlyAnalysisView, MonthlyChecklistView, MonthlyClosingView, MonthlyExpenseViewSet,
    OnboardingStatusView, TenantFullExportView, YearlyAnalysisView,
)

router = DefaultRouter()
router.register('monthly-expenses', MonthlyExpenseViewSet, basename='monthly-expense')

urlpatterns = [
    path('dashboard/summary/', DashboardSummaryView.as_view(), name='dashboard-summary'),
    path('dashboard/radar/', DashboardRadarView.as_view(), name='dashboard-radar'),
    path('dashboard/onboarding-status/', OnboardingStatusView.as_view(), name='dashboard-onboarding-status'),
    path('dashboard/monthly-analysis/', MonthlyAnalysisView.as_view(), name='dashboard-monthly-analysis'),
    path('dashboard/yearly-analysis/', YearlyAnalysisView.as_view(), name='dashboard-yearly-analysis'),
    path('dashboard/accounting-export/', AccountingExportView.as_view(), name='dashboard-accounting-export'),
    path('dashboard/monthly-closing/', MonthlyClosingView.as_view(), name='dashboard-monthly-closing'),
    path('dashboard/monthly-checklist/', MonthlyChecklistView.as_view(), name='dashboard-monthly-checklist'),
    path('dashboard/accountant-pack/', AccountantPackView.as_view(), name='dashboard-accountant-pack'),
    path('dashboard/tenant-export/', TenantFullExportView.as_view(), name='dashboard-tenant-export'),
    *router.urls,
]
