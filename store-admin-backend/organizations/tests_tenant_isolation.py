"""Regression tests for the 2026-12 audit: request-body ids that point at
another tenant's (or another branch's) rows must never steer validation."""
from datetime import date
from decimal import Decimal

from common.features import feature_for_path
from common.test_utils import TwoOrganizationApiTestCase
from dailyreports.models import DailyReport, DailyReportHistory
from organizations.models import OrganizationFeature
from purchasing.models import PurchaseRecord
from scheduling.models import ActualWorkRecord


class BodyBranchCannotPointAtAnotherTenantTests(TwoOrganizationApiTestCase):
    def test_branch_account_cannot_snapshot_another_orgs_daily_report(self):
        DailyReport.objects.create(
            branch=self.branch_b1, date=date(2026, 12, 1), total_revenue=Decimal('987654'),
        )
        self.login_as(self.branch_a1_user)
        resp = self.client.post('/api/daily-report-history/', {
            'branch': self.branch_b1.id, 'date': '2026-12-01', 'data': {},
        }, format='json')
        if resp.status_code == 201:
            row = DailyReportHistory.objects.get(id=resp.data['id'])
            self.assertEqual(row.branch_id, self.branch_a1.id)
            self.assertNotEqual(row.total_revenue, Decimal('987654'))
        else:
            self.assertEqual(resp.status_code, 400)
        self.assertFalse(DailyReportHistory.objects.filter(total_revenue=Decimal('987654')).exists())

    def test_admin_cannot_name_another_orgs_branch(self):
        self.login_as(self.admin_a)
        resp = self.client.post('/api/daily-report-history/', {
            'branch': self.branch_b1.id, 'date': '2026-12-01', 'data': {},
        }, format='json')
        self.assertEqual(resp.status_code, 400)

    def test_branch_account_cannot_record_attendance_for_another_orgs_employee(self):
        self.login_as(self.branch_a1_user)
        resp = self.client.post('/api/actual-work-records/', {
            'branch': self.branch_b1.id, 'employee': self.staff_b1.id,
            'work_date': '2026-12-01', 'actual_start': '10:00', 'actual_end': '18:00',
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(ActualWorkRecord.objects.filter(employee=self.staff_b1).exists())

    def test_purchase_cannot_reference_another_orgs_supplier(self):
        self.login_as(self.branch_a1_user)
        resp = self.client.post('/api/purchases/', {
            'branch': self.branch_b1.id, 'supplier': self.supplier_b.id, 'date': '2026-12-01',
            'item_name': 'x', 'quantity': 1, 'unit_price': 100,
        }, format='json')
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(PurchaseRecord.objects.filter(supplier=self.supplier_b).exists())

    def test_admin_expense_suggestions_ignore_foreign_branch(self):
        DailyReport.objects.create(
            branch=self.branch_b1, date=date(2026, 12, 1),
            expenses=[{'itemName': 'secret-item', 'amount': 1, 'purpose': ''}],
        )
        self.login_as(self.admin_a)
        resp = self.client.get(f'/api/daily-reports/expense_suggestions/?branch={self.branch_b1.id}')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data, [])


class FeatureGatePrefixTests(TwoOrganizationApiTestCase):
    def test_previously_ungated_paths_now_map_to_their_module(self):
        self.assertEqual(feature_for_path('/api/lottery/dabing-stores/'), 'lottery')
        self.assertEqual(feature_for_path('/api/promotions/redemption-options/'), 'promotions')

    def test_disabled_lottery_is_actually_blocked(self):
        OrganizationFeature.objects.create(organization=self.org_a, feature='lottery', enabled=False)
        self.login_as(self.admin_a)
        resp = self.client.get('/api/lottery/dabing-stores/')
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()['detail'], 'feature-disabled')
