from django.urls import include, path
from rest_framework.routers import DefaultRouter

from billing.views import CreditCustomerViewSet, InvoiceViewSet

router = DefaultRouter()
router.register('customers', CreditCustomerViewSet, basename='billing-customers')
router.register('invoices', InvoiceViewSet, basename='billing-invoices')

urlpatterns = [
    path('', include(router.urls)),
]
