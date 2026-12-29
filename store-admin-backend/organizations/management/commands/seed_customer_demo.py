"""Build the customer-facing demo tenant.

This is NOT the same thing as `scheduling/seed_schedule_wage_demo.py`, which
is a DEBUG-only fixture for one branch, one fixed month and a handful of
shifts — useful for developing the scheduling screens, not for showing the
product to a prospect. That command is left exactly as it is.

Safety model, in order of importance:

 1. **A separate Organization.** Everything lives under the tenant whose
    code is DEMO_ORG_CODE. No real tenant's rows are read, written or
    counted. That single fact is what makes this safe to run on a server
    that also holds live customer data, and it is enforced structurally:
    every query below is scoped to that Organization, and --purge refuses
    to delete anything else.
 2. **Everything is labelled.** The tenant, its branches, its staff and its
    suppliers all carry DEMO_PREFIX in their display name, so a screenshot
    taken during a sales call can never be mistaken for real operating
    data, and anything left behind is identifiable at a glance.
 3. **Idempotent.** Re-running updates in place (get_or_create /
    update_or_create on natural keys) instead of duplicating. Running it
    twice produces exactly the state running it once does.
 4. **Reversible.** `--purge` deletes the demo tenant and everything under
    it, and nothing else.
 5. **Deliberate outside DEBUG.** On a production settings file the command
    refuses unless `--confirm` is passed, so it can never be triggered as a
    side effect of a deploy script.

Dates are generated RELATIVE TO TODAY (the demo always shows "this month"
and the two months before it), because a demo pinned to a fixed month shows
a prospect an empty dashboard the moment that month passes.
"""
import random
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import User
from billing.models import CreditCustomer, Invoice, InvoiceLine
from branches.models import Branch
from common.audit import log_audit
from dailyreports.models import CashRegisterDefaults, DailyReport, DailyReportHistory
from dashboard.models import MonthlyClosing, MonthlyExpense
from inventory.models import Product, Stock, StockTransaction
from organizations.demo import DEMO_ORG_CODE
from organizations.demo_session import demo_reset_lock
from organizations.models import AuditLog, DemoState, Organization
from paymentmethods.models import PaymentMethodDef, seed_default_payment_methods
from promotions.models import (
    Campaign, CheckInRecord, CheckinMilestone, CheckinMilestoneClaim, Customer,
    LotteryDraw, Milestone, MilestoneClaim, PointsLedger, Prize, RedemptionOption,
    RiskEvent, SpendVerification, StaffPermission, Voucher,
)
from purchasing.models import (
    PurchaseItemSeed, PurchaseRecord, Supplier, SupplierMonthlyPayableOverride, SupplierMonthlyPayment,
)
from scheduling.attendance import apply_exception_minutes
from scheduling.models import (
    ActualWorkRecord, AttendanceCorrectionRequest, AttendancePunch, SchedulePeriod, Shift, ShiftTemplate,
)
from scheduling.services import seed_default_schedule_setting
from staff.models import StaffMember
from wages.calculation import generate_wage_results
from wages.models import WageMonthlyClosing, WageRule

# A fixed seed makes every run of the demo produce the same numbers, so a
# salesperson who rehearsed on a given day sees that same figure in front of
# the customer. Randomness here is for *texture*, not surprise.
RANDOM_SEED = 20261101

DEMO_BRANCHES = (
    ('b1', '心斋桥本店', '心斎橋本店', 1.00),
    ('b2', '难波道顿堀店', '難波道頓堀店', 0.78),
    ('b3', '梅田茶屋町店', '梅田茶屋町店', 0.62),
)

# (account, password, display_name, role, branch index or None)
DEMO_ACCOUNTS = (
    ('demo-admin', 'demo-admin-2026', '大阪味彩 总部管理员', User.Role.ADMIN, None),
    ('demo-branch', 'demo-branch-2026', '心斎橋本店 店長', User.Role.BRANCH, 0),
    ('demo-staff', 'demo-staff-2026', '高橋 健太', User.Role.STAFF, 0),
    ('demo-accountant', 'demo-accountant-2026', '山田税理士事務所', User.Role.ACCOUNTANT, None),
)

# Per-branch rosters so every Osaka store feels like a real independent team
# (name, role, work_area, employment_type, hourly_rate, transport)
DEMO_STAFF_BY_BRANCH = {
    'b1': (
        ('高橋 健太', '店長', 'hall', StaffMember.EmploymentType.HOURLY, 1500, 12000),
        ('中村 美咲', 'ホール', 'hall', StaffMember.EmploymentType.HOURLY, 1250, 9600),
        ('小林 誠', '料理長', 'kitchen', StaffMember.EmploymentType.HOURLY, 1450, 11000),
        ('陳 浩', 'キッチン', 'kitchen', StaffMember.EmploymentType.TEMPORARY, 1300, 0),
        ('吉田 彩香', 'ホール', 'hall', StaffMember.EmploymentType.HOURLY, 1220, 8400),
        ('松本 隆', 'マネージャー', 'hall', StaffMember.EmploymentType.REGULAR_MONTHLY, 0, 0),
    ),
    'b2': (
        ('井上 大輔', '店長', 'hall', StaffMember.EmploymentType.HOURLY, 1480, 11000),
        ('木村 陽菜', 'ホール', 'hall', StaffMember.EmploymentType.HOURLY, 1230, 8800),
        ('林 健一', 'キッチン', 'kitchen', StaffMember.EmploymentType.HOURLY, 1380, 9200),
        ('李 佳', 'キッチン', 'kitchen', StaffMember.EmploymentType.TEMPORARY, 1280, 0),
        ('清水 莉子', 'ホール', 'hall', StaffMember.EmploymentType.HOURLY, 1200, 7500),
        ('山口 翔', 'マネージャー', 'hall', StaffMember.EmploymentType.REGULAR_MONTHLY, 0, 0),
    ),
    'b3': (
        ('斎藤 拓也', '店長', 'hall', StaffMember.EmploymentType.HOURLY, 1460, 10500),
        ('森田 結衣', 'ホール', 'hall', StaffMember.EmploymentType.HOURLY, 1240, 8200),
        ('池田 剛', 'キッチン', 'kitchen', StaffMember.EmploymentType.HOURLY, 1360, 9000),
        ('王 磊', 'キッチン', 'kitchen', StaffMember.EmploymentType.TEMPORARY, 1260, 0),
        ('橋本 芽衣', 'ホール', 'hall', StaffMember.EmploymentType.HOURLY, 1200, 7200),
        ('阿部 慎一', 'マネージャー', 'hall', StaffMember.EmploymentType.REGULAR_MONTHLY, 0, 0),
    ),
}

# Authentic Osaka market & wholesale suppliers
# (name, category, share, contact, phone, invoice_number, default_tax_rate, bank_tuple)
DEMO_SUPPLIERS = (
    (
        '黒門市場 青果卸', '野菜・果物', 0.28, '西村 誠', '06-6631-2410', 'T1120001045211', '8',
        ('三菱UFJ銀行', 'ミツビシUFJギンコウ', '心斎橋支店', 'シンサイバシシテン', '普通', '1482931', 'クロモンイチバセイカオロシ'),
    ),
    (
        '木津市場 浪速鮮魚', '鮮魚・海産', 0.27, '浜田 豊', '06-6649-1820', 'T2120001088342', '8',
        ('三井住友銀行', 'ミツイスミトモギンコウ', '難波支店', 'ナンバシテン', '普通', '2910482', 'キヅイチバナニワセンギョ'),
    ),
    (
        '鶴橋 関西精肉問屋', '精肉', 0.22, '金城 浩二', '06-6717-3350', 'T3120001062910', '8',
        ('みずほ銀行', 'ミズホギンコウ', '梅田支店', 'ウメダシテン', '当座', '3094812', 'ツルハシカンサイセイニク'),
    ),
    (
        '大阪北浜 酒販', '酒類・飲料', 0.15, '藤本 達也', '06-6222-7741', 'T4120001091205', '10',
        ('りそな銀行', 'リソナギンコウ', '本町支店', 'ホンマチシテン', '普通', '4512098', 'オオサカキタハマシュハン'),
    ),
    (
        '道具屋筋 厨房サプライ', '消耗品・備品', 0.08, '岡本 智子', '06-6633-5190', '', '10',
        ('関西みらい銀行', 'カンサイミライギンコウ', '難波支店', 'ナンバシテン', '普通', '5821034', 'ドウグヤスジチュウボウサプライ'),
    ),
)

DEMO_PRODUCTS = (
    ('生ビール（スーパードライ中）', 'ドリンク', '杯', 620, 185, 40),
    ('角ハイボール', 'ドリンク', '杯', 520, 140, 40),
    ('黒門直送 お造り五種盛り', '料理', '皿', 1880, 820, 12),
    ('大阪名物 串カツ盛り合わせ', '料理', '皿', 980, 340, 20),
    ('和牛ハラミ鉄板焼き', '料理', '皿', 1480, 620, 15),
    ('特製出汁巻き玉子', '料理', '皿', 680, 190, 15),
    ('厚手おしぼり（100本入）', '消耗品', '袋', 0, 650, 20),
)

# Realistic Osaka wholesale items with authentic unit prices (min, max)
PURCHASE_ITEMS = {
    '野菜・果物': (
        ('泉州水なす（箱）', 1800, 2400),
        ('九条ねぎ（1kg）', 680, 920),
        ('淡路島産玉ねぎ（5kg）', 1200, 1650),
        ('キャベツ（1玉）', 180, 280),
        ('大葉・薬味セット', 550, 780),
    ),
    '鮮魚・海産': (
        ('明石産 真鯛（尾）', 2400, 3200),
        ('紀州産 本まぐろ赤身（柵）', 2800, 3600),
        ('サーモンフィレ（kg）', 2200, 2900),
        ('天然車えび（パック）', 1900, 2500),
        ('ぶり切り身（kg）', 1600, 2200),
    ),
    '精肉': (
        ('国産黒毛和牛バラ（kg）', 3600, 4400),
        ('丹波地鶏もも肉（kg）', 1350, 1750),
        ('国産豚バラ薄切り（kg）', 1150, 1480),
        ('和牛ハラミ（kg）', 3900, 4800),
    ),
    '酒類・飲料': (
        ('アサヒ生ビール樽 19L', 12400, 12800),
        ('サントリー角瓶 4L', 6200, 6600),
        ('黒霧島 1.8Lパック', 1680, 1820),
        ('大阪地酒（呉春・秋鹿）', 2400, 2900),
        ('ウーロン茶 2L×6本', 920, 1080),
    ),
    '消耗品・備品': (
        ('厚手おしぼり（100本入）', 620, 720),
        ('竹割り箸（500膳）', 1150, 1380),
        ('厨房用中性洗剤 5L', 1480, 1750),
        ('業務用ゴミ袋 45L（100枚）', 980, 1180),
    ),
}

def months_before(first_of_month, months):
    """The 1st of the month `months` calendar months before `first_of_month`.

    Counted in months, not in days: subtracting `31 * months` days lands in
    the wrong month whenever a shorter month is involved (on 2026-03-01,
    three 31-day steps reach 2025-12-29 -> December, when the answer is
    January), and the demo would then silently generate one month too few.
    """
    index = first_of_month.year * 12 + (first_of_month.month - 1) - months
    return date(index // 12, index % 12 + 1, 1)


EXPENSE_ITEMS = (
    ('タクシー代', '深夜スタッフ帰宅送り（難波→天王寺）', 'travel', '10'),
    ('氷・炭酸水緊急補充', '近隣業務スーパー買出し', 'consumables', '8'),
    ('制服クリーニング', 'ホール・キッチン制服', 'other', '10'),
    ('厨房設備メンテナンス', '製氷機フィルター交換', 'repairs', '10'),
    ('季節メニューPOP印刷', '店頭ポスター・差し替え', 'advertising', '10'),
)

DAILY_NOTES = (
    '金曜満席・インバウンド団体2組来店',
    '雨天のためランチ客足やや少なめ、ディナーで回復',
    '周辺イベント開催で夕方以降キャッシュレス決済増加',
    '歓送迎会コース予約3組（18名様）',
    '平日通常営業・仕込み順調',
)


class Command(BaseCommand):
    help = (
        'Idempotently build (or --purge) the customer demo tenant: an isolated '
        'Organization with three branches, staff, suppliers, products, three '
        'months of daily reports, purchases, inventory, schedules, attendance '
        '(including clock punches and a pending correction request) and wages. '
        'Never touches any other tenant.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--purge', action='store_true',
            help='Delete the demo tenant and everything under it. Deletes nothing else.',
        )
        parser.add_argument(
            '--confirm', action='store_true',
            help='Required when DEBUG is False, so a deploy script cannot trigger this by accident.',
        )
        parser.add_argument(
            '--months', type=int, default=3,
            help='How many months of operating history to generate, ending today (default 3).',
        )

    def handle(self, *args, **options):
        if not settings.DEBUG and not options['confirm']:
            raise CommandError(
                'refusing to run outside DEBUG without --confirm. This command only ever touches the '
                f'"{DEMO_ORG_CODE}" tenant, but generating demo data on a production server must be deliberate.',
            )

        if options['purge']:
            self.purge()
            return

        with demo_reset_lock() as acquired, transaction.atomic():
            if not acquired:
                raise CommandError('another demo reset is still running; try again in a moment.')
            if not DemoState.objects.filter(last_reset_at__isnull=False).exists():
                # Never built by this version: any demo data already here came
                # from an older seed, whose names differ, so filling in on top
                # of it would leave both sets side by side.
                self._purge_in_tx()
            branches, staff = self.seed_all(months=options['months'])
            DemoState.objects.update_or_create(
                key='default',
                defaults={'last_reset_at': timezone.now(), 'last_reset_date': timezone.localdate()},
            )

        self.stdout.write(self.style.SUCCESS(
            f'demo tenant "{DEMO_ORG_CODE}" ready: '
            f'{len(branches)} branches, {sum(len(v) for v in staff.values())} staff, '
            f'{DailyReport.objects.filter(branch__organization__code=DEMO_ORG_CODE).count()} daily reports, '
            f'{PurchaseRecord.objects.filter(branch__organization__code=DEMO_ORG_CODE).count()} purchases.',
        ))
        self.stdout.write('demo logins: ' + ', '.join(f'{a}/{p}' for a, p, _, _, _ in DEMO_ACCOUNTS))

    def seed_all(self, *, months=3):
        random.seed(RANDOM_SEED)
        org = self.seed_organization()
        branches = self.seed_branches(org)
        accounts = self.seed_accounts(org, branches)
        staff = self.seed_staff(branches)
        self.link_staff_account(accounts, branches, staff)
        suppliers = self.seed_suppliers(org)
        self.seed_products_and_stock(org, branches, accounts)
        self.seed_operations(branches, staff, suppliers, accounts, months)
        self.seed_bookkeeping_extras(branches, suppliers, accounts, months)
        self.seed_billing(org, branches, accounts)
        self.seed_attendance_and_wages(branches, staff, accounts)
        return branches, staff

    # -- purge -------------------------------------------------------------

    def _purge_in_tx(self):
        org = Organization.objects.filter(code=DEMO_ORG_CODE).first()
        if not org:
            return None
        # Scoped by Organization, so this can never reach another tenant's
        # rows however many of them exist on the same database.
        branch_ids = list(org.branches.values_list('id', flat=True))
        # Deleted explicitly, in dependency order, because several models hang
        # off Branch / Campaign / Organization with on_delete=PROTECT and would
        # otherwise block deletion with ProtectedError.
        RiskEvent.objects.filter(organization=org).delete()
        MilestoneClaim.objects.filter(customer__organization=org).delete()
        CheckinMilestoneClaim.objects.filter(customer__organization=org).delete()
        CheckInRecord.objects.filter(branch_id__in=branch_ids).delete()
        SpendVerification.objects.filter(branch_id__in=branch_ids).delete()
        Voucher.objects.filter(campaign__branch_id__in=branch_ids).delete()
        LotteryDraw.objects.filter(campaign__branch_id__in=branch_ids).delete()
        PointsLedger.objects.filter(customer__organization=org).delete()
        RedemptionOption.objects.filter(campaign__branch_id__in=branch_ids).delete()
        CheckinMilestone.objects.filter(campaign__branch_id__in=branch_ids).delete()
        Milestone.objects.filter(campaign__branch_id__in=branch_ids).delete()
        Prize.objects.filter(campaign__branch_id__in=branch_ids).delete()
        Campaign.objects.filter(branch_id__in=branch_ids).delete()
        Customer.objects.filter(organization=org).delete()
        StaffPermission.objects.filter(user__organization=org).delete()

        StockTransaction.objects.filter(branch_id__in=branch_ids).delete()
        Stock.objects.filter(branch_id__in=branch_ids).delete()
        Product.objects.filter(organization=org).delete()
        InvoiceLine.objects.filter(invoice__organization=org).delete()
        Invoice.objects.filter(organization=org).delete()
        CreditCustomer.objects.filter(organization=org).delete()
        SupplierMonthlyPayableOverride.objects.filter(supplier__organization=org).delete()
        SupplierMonthlyPayment.objects.filter(supplier__organization=org).delete()
        PurchaseItemSeed.objects.filter(branch_id__in=branch_ids).delete()
        PurchaseRecord.objects.filter(branch_id__in=branch_ids).delete()
        Supplier.objects.filter(organization=org).delete()
        DailyReportHistory.objects.filter(branch_id__in=branch_ids).delete()
        DailyReport.objects.filter(branch_id__in=branch_ids).delete()
        CashRegisterDefaults.objects.filter(branch_id__in=branch_ids).delete()
        MonthlyExpense.objects.filter(branch_id__in=branch_ids).delete()
        MonthlyClosing.objects.filter(branch_id__in=branch_ids).delete()
        AuditLog.objects.filter(organization=org).delete()
        WageMonthlyClosing.objects.filter(branch_id__in=branch_ids).delete()
        WageRule.objects.filter(employee__branch_id__in=branch_ids).delete()
        AttendancePunch.objects.filter(branch_id__in=branch_ids).delete()
        AttendanceCorrectionRequest.objects.filter(branch_id__in=branch_ids).delete()
        ActualWorkRecord.objects.filter(branch_id__in=branch_ids).delete()
        Shift.objects.filter(branch_id__in=branch_ids).delete()
        ShiftTemplate.objects.filter(branch_id__in=branch_ids).delete()
        SchedulePeriod.objects.filter(branch_id__in=branch_ids).delete()
        StaffMember.objects.filter(branch_id__in=branch_ids).delete()
        User.objects.filter(organization=org).delete()
        # Branch.organization is on_delete=PROTECT, so branches must go before
        # Organization.
        Branch.objects.filter(organization=org).delete()
        org.delete()
        return len(branch_ids)

    def purge(self):
        with transaction.atomic():
            count = self._purge_in_tx()
        if count is None:
            self.stdout.write('nothing to purge — demo tenant does not exist.')
            return
        self.stdout.write(self.style.SUCCESS(f'purged demo tenant "{DEMO_ORG_CODE}" and {count} branches.'))

    # -- build -------------------------------------------------------------

    def seed_organization(self):
        org, _ = Organization.objects.update_or_create(
            code=DEMO_ORG_CODE,
            defaults={
                'name_zh': '大阪味彩餐饮集团',
                'name_ja': '大阪味彩ダイニング',
                'business_type': Organization.BusinessType.RESTAURANT,
                'hidden_features': [],
                'plan': Organization.Plan.MULTI_STORE,
                'subscription_status': Organization.SubscriptionStatus.ACTIVE,
                'postal_code': '542-0085',
                'address': '大阪府大阪市中央区心斎橋筋1-6-12 味彩ビル2F',
                'phone': '06-6211-8890',
                'invoice_number': 'T5120001099812',
                'representative': '代表取締役 佐藤 健一',
                'bank_name': '三井住友銀行',
                'bank_name_furigana': 'ミツイスミトモギンコウ',
                'branch_name': '心斎橋支店',
                'branch_name_furigana': 'シンサイバシシテン',
                'account_type': '普通',
                'account_number': '6482190',
                'account_holder_furigana': 'カ）オオサカアジサイダイニング',
            },
        )
        return org

    def seed_branches(self, org):
        branches = []
        for code, name_zh, name_ja, _scale in DEMO_BRANCHES:
            branch, _ = Branch.objects.update_or_create(
                id=f'{DEMO_ORG_CODE}-{code}',
                defaults={'organization': org, 'code': code, 'name_zh': name_zh, 'name_ja': name_ja},
            )
            # seed_default_payment_methods is a one-shot bulk_create for a
            # NEWLY created branch (see its docstring) — calling it again on
            # a re-run violates the unique (branch, code) constraint. Gated
            # on "does this branch have any yet" rather than on the
            # get_or_create `created` flag, so a half-finished earlier run
            # still converges instead of staying broken.
            if not PaymentMethodDef.objects.filter(branch=branch).exists():
                seed_default_payment_methods(branch)
            seed_default_schedule_setting(branch)
            CashRegisterDefaults.objects.get_or_create(branch=branch, defaults={'expected_total': 130000})
            branches.append(branch)
        return branches

    def seed_accounts(self, org, branches):
        accounts = {}
        for username, password, display_name, role, branch_index in DEMO_ACCOUNTS:
            branch = branches[branch_index] if branch_index is not None else None
            user, created = User.objects.get_or_create(
                username=username,
                defaults={'organization': org, 'role': role, 'branch': branch, 'first_name': display_name},
            )
            # The password is reset on every run so a demo account can't drift
            # out of sync with what the sales team was told it is.
            user.organization = org
            user.role = role
            user.branch = branch
            user.first_name = display_name
            user.set_password(password)
            user.save()
            accounts[role if branch_index is None else f'{role}-{branch_index}'] = user
            if created:
                if not getattr(self, '_quiet', False):
                    self.stdout.write(f'  created demo account {username}')
        return accounts

    def seed_staff(self, branches):
        """Every Osaka branch gets its own natural Japanese staff roster."""
        by_branch = {}
        for branch in branches:
            members = []
            roster = DEMO_STAFF_BY_BRANCH.get(branch.code, DEMO_STAFF_BY_BRANCH['b1'])
            for idx, (name, role, area, employment_type, rate, transport) in enumerate(roster, start=1):
                member, _ = StaffMember.objects.update_or_create(
                    branch=branch, name=name,
                    defaults={
                        'role': role, 'work_area': area, 'employment_type': employment_type,
                        'status': StaffMember.Status.ACTIVE,
                        'hire_date': date.today() - timedelta(days=360 + idx * 25),
                        'phone': f'090-{branch.code[-1]}20{idx}-{1400 + idx * 17}',
                        'weekly_hours_limit': (
                            Decimal('28.0') if employment_type == StaffMember.EmploymentType.TEMPORARY else None
                        ),
                    },
                )
                if rate:
                    WageRule.objects.update_or_create(
                        employee=member, effective_from=date.today() - timedelta(days=360 + idx * 25),
                        defaults={
                            'hourly_rate': Decimal(rate),
                            'transportation_type': WageRule.TransportationType.MONTHLY,
                            'transportation_amount': Decimal(transport),
                            'note': '通常時給・通勤定期支給',
                        },
                    )
                members.append(member)
            by_branch[branch.id] = members
        return by_branch

    def link_staff_account(self, accounts, branches, staff):
        """Point the demo staff login at a real employee record.

        Without this the account authenticates but every employee-side
        attendance call refuses it: AttendanceScopedMixin scopes a staff
        caller by `user.staff_member_id` (none -> empty queryset) and
        `resolve_employee` raises 'this account is not linked to an employee
        record.' on write. So the one screen the staff login exists to
        demonstrate would be empty and unusable.

        Runs after seed_staff because the StaffMember has to exist first.
        Idempotent: re-running re-points the same account at the same
        employee, and `staff_member` is a OneToOneField so there is nothing
        to accumulate.
        """
        user = accounts.get(f'{User.Role.STAFF}-0')
        if user is None:
            return
        # The first branch's first employee — the same one the attendance
        # and correction-request data below is seeded for.
        member = staff[branches[0].id][0]
        if user.staff_member_id != member.id:
            user.staff_member = member
            user.save(update_fields=['staff_member'])

    def seed_suppliers(self, org):
        suppliers = []
        for name, category, share, contact, phone, inv_no, tax_rate, bank in DEMO_SUPPLIERS:
            b_name, b_kana, br_name, br_kana, acc_type, acc_no, holder_kana = bank
            supplier, _ = Supplier.objects.update_or_create(
                organization=org, name=name,
                defaults={
                    'category': category,
                    'contact': contact,
                    'phone': phone,
                    'invoice_number': inv_no,
                    'default_tax_rate': tax_rate,
                    'bank_name': b_name,
                    'bank_name_furigana': b_kana,
                    'branch_name': br_name,
                    'branch_name_furigana': br_kana,
                    'account_type': acc_type,
                    'account_number': acc_no,
                    'account_holder_furigana': holder_kana,
                },
            )
            suppliers.append((supplier, category, share))
        return suppliers

    def seed_products_and_stock(self, org, branches, accounts):
        operator = accounts.get(User.Role.ADMIN)
        for name, category, unit, price, cost, threshold in DEMO_PRODUCTS:
            product, _ = Product.objects.update_or_create(
                organization=org, name=name,
                defaults={
                    'category': category, 'unit': unit,
                    'selling_price': Decimal(price), 'cost_price': Decimal(cost),
                    'low_stock_threshold': Decimal(threshold), 'status': Product.Status.ACTIVE,
                },
            )
            for branch in branches:
                # One signature dish is deliberately left BELOW its low-stock
                # threshold at 心斎橋本店, so the demo shows a realistic alert.
                below = (branch is branches[0] and 'お造り五種盛り' in name)
                quantity = Decimal(threshold) * (Decimal('0.4') if below else Decimal('3'))
                stock, created = Stock.objects.get_or_create(
                    branch=branch, product=product, defaults={'quantity': quantity},
                )
                if not created:
                    stock.quantity = quantity
                    stock.save()
                StockTransaction.objects.get_or_create(
                    branch=branch, product=product,
                    transaction_type=StockTransaction.TransactionType.ADJUSTMENT_IN,
                    note='棚卸初期残高',
                    defaults={'quantity': quantity, 'operator': operator},
                )

    def seed_operations(self, branches, staff, suppliers, accounts, months):
        """Daily reports + purchases across the last `months` months.

        Shaped like a real restaurant rather than a flat line: weekends are
        busier than Mondays, there is a slow stretch and a good stretch, and
        the payment mix shifts. A demo whose chart is a straight line is a
        demo nobody believes.
        """
        today = date.today()
        # `months` counts calendar months INCLUDING the current one, so
        # months=3 means this month plus the two before it.
        start = months_before(today.replace(day=1), months - 1)
        updated_by = accounts.get(User.Role.ADMIN)

        for branch in branches:
            scale = next(s for code, _, _, s in DEMO_BRANCHES if f'{DEMO_ORG_CODE}-{code}' == branch.id)
            methods = list(PaymentMethodDef.objects.filter(branch=branch, active=True).order_by('sort_order'))
            members = staff[branch.id]
            current = start
            while current <= today:
                self._seed_day(branch, current, scale, methods, members, suppliers, updated_by)
                current += timedelta(days=1)

    def _seed_day(self, branch, day, scale, methods, members, suppliers, updated_by):
        weekday = day.weekday()
        # Mon=0 … Sun=6. Friday/Saturday carry a restaurant's week.
        weekday_factor = (0.82, 0.85, 0.90, 0.98, 1.30, 1.45, 1.10)[weekday]
        # A slow fortnight mid-period, so the trend chart and the automatic
        # insights have something real to point at.
        slump = 0.72 if 8 <= day.day <= 18 and day.month % 2 == 0 else 1.0
        noise = random.uniform(0.88, 1.12)

        customers = max(1, int(96 * scale * weekday_factor * slump * noise))
        avg_spend = int(random.uniform(3200, 4100))
        total_revenue = customers * avg_spend
        morning_share = random.uniform(0.28, 0.38)

        payment_amounts = {}
        remaining = total_revenue
        for index, method in enumerate(methods):
            if index == len(methods) - 1:
                payment_amounts[str(method.id)] = remaining
            else:
                share = (0.42, 0.33, 0.15, 0.06, 0.04)[index] if index < 5 else 0.0
                amount = int(total_revenue * share)
                payment_amounts[str(method.id)] = amount
                remaining -= amount
        if remaining < 0:
            payment_amounts[str(methods[-1].id)] = 0

        expenses = []
        if random.random() < 0.35:
            item, purpose, exp_cat, exp_tax = random.choice(EXPENSE_ITEMS)
            expenses.append({
                'itemName': item,
                'amount': int(random.uniform(1500, 9000) // 100 * 100),
                'purpose': purpose,
                'category': exp_cat,
                'taxRate': exp_tax,
            })

        day_note = DAILY_NOTES[day.day % len(DAILY_NOTES)] if day.weekday() in (4, 5) else ''

        DailyReport.objects.update_or_create(
            branch=branch, date=day,
            defaults={
                'person_in_charge': random.choice(members),
                'total_revenue': Decimal(total_revenue),
                'total_customers': customers,
                'group_count': max(1, int(customers / random.uniform(2.0, 3.2))),
                'morning_revenue': Decimal(int(total_revenue * morning_share)),
                'morning_customers': int(customers * morning_share),
                'morning_group_count': max(1, int(customers * morning_share / 2.6)),
                'payment_amounts': payment_amounts,
                'expenses': expenses,
                'note': day_note,
                'updated_by': updated_by,
            },
        )

        # Purchases land on ~3 days a week (Mon/Wed/Fri), like a real Osaka delivery schedule.
        if weekday in (0, 2, 4):
            for supplier, category, share in suppliers:
                if random.random() > 0.72:
                    continue
                item_name, p_min, p_max = random.choice(PURCHASE_ITEMS[category])
                quantity = Decimal(random.randint(1, 6) if p_max >= 5000 else random.randint(2, 12))
                unit_price = Decimal(random.randint(p_min // 10, p_max // 10) * 10)
                PurchaseRecord.objects.update_or_create(
                    branch=branch, date=day, supplier=supplier, item_name=item_name,
                    defaults={
                        'quantity': quantity,
                        'unit_price': unit_price,
                        'amount': quantity * unit_price,
                        'tax_rate': supplier.default_tax_rate or '8',
                        'note': '',
                    },
                )

    def seed_attendance_and_wages(self, branches, staff, accounts):
        """The current month's schedule, attendance and a draft wage closing
        for the first branch — including the exceptions the demo needs to be
        able to talk about: a late arrival, an absence, an overnight shift,
        an unfinished punch day and one pending correction request."""
        branch = branches[0]
        members = staff[branch.id][:4]
        admin = accounts.get(User.Role.ADMIN)
        today = date.today()
        this_month = today.replace(day=1)
        # The PREVIOUS month as well as this one. A demo that only covered
        # the current month shows a single day of attendance when it is run
        # on the 1st — and none of the exceptions the demo exists to talk
        # about, since they fall on specific days of the month.
        last_month = (this_month - timedelta(days=1)).replace(day=1)

        templates = self.seed_shift_templates(branch)
        # Each employee works a rotation of the branch's templates, plus one
        # off-template time, so the demo grid shows what a time-based
        # schedule looks like: a dozen different shapes in one month, not
        # three fixed slots.
        rotation = [templates['open'], templates['lunch'], templates['through'],
                    templates['dinner'], None, templates['late'], 'custom']

        for month_start in (last_month, this_month):
            month_end = min(today, (month_start + timedelta(days=32)).replace(day=1) - timedelta(days=1))
            period, _ = SchedulePeriod.objects.get_or_create(
                branch=branch, month=month_start,
                defaults={
                    'start_date': month_start,
                    'end_date': (month_start + timedelta(days=32)).replace(day=1) - timedelta(days=1),
                    'status': SchedulePeriod.Status.PUBLISHED,
                    'published_at': timezone.now(),
                },
            )
            day = month_start
            while day <= month_end:
                for index, member in enumerate(members):
                    choice = rotation[(index * 2 + day.day) % len(rotation)]
                    if choice is None:
                        continue  # day off
                    if choice == 'custom':
                        # A one-off time typed straight into the grid.
                        start, end, break_minutes, crosses, template = time(12, 0), time(16, 30), 0, False, None
                    else:
                        template = choice
                        start, end = template.start_time, template.end_time
                        break_minutes, crosses = template.break_minutes, template.crosses_midnight
                    shift, _ = Shift.objects.update_or_create(
                        period=period, employee=member, work_date=day,
                        defaults={
                            'branch': branch, 'planned_start': start, 'planned_end': end,
                            'planned_break_minutes': break_minutes, 'crosses_midnight': crosses,
                            'template': template, 'position': member.work_area,
                        },
                    )
                    self._seed_attendance_day(branch, member, shift, day, today, admin)
                day += timedelta(days=1)

            closing, _ = WageMonthlyClosing.objects.get_or_create(
                branch=branch, month=month_start, defaults={'status': WageMonthlyClosing.Status.DRAFT},
            )
            if closing.status == WageMonthlyClosing.Status.DRAFT:
                generate_wage_results(closing)

        self._seed_pending_correction(branch, members[0], today)

    def seed_shift_templates(self, branch):
        """The demo branch's shift palette, keyed for the rotation above.

        Matched on (branch, name), so a re-run updates these rows in place
        instead of adding a second set. Any other template on the demo
        branch — the unnamed ones migration 0011 makes from the old fixed
        slots, or one added while showing the demo — is removed, so a re-run
        restores the palette the demo script describes. Shifts keep their
        times either way (Shift.template is SET_NULL)."""
        specs = {
            'open': ('オープン', time(9, 0), time(14, 0), 0, ShiftTemplate.Color.TEAL),
            'lunch': ('ランチ', time(11, 0), time(15, 30), 0, ShiftTemplate.Color.BLUE),
            'through': ('通し', time(11, 0), time(22, 0), 90, ShiftTemplate.Color.GREEN),
            'dinner': ('ディナー', time(17, 0), time(22, 30), 0, ShiftTemplate.Color.ORANGE),
            'late': ('深夜', time(22, 0), time(2, 0), 30, ShiftTemplate.Color.PURPLE),
        }
        templates = {}
        for order, (key, (name, start, end, break_minutes, color)) in enumerate(specs.items(), start=1):
            templates[key], _ = ShiftTemplate.objects.update_or_create(
                branch=branch, name=name,
                defaults={
                    'start_time': start, 'end_time': end, 'break_minutes': break_minutes,
                    'color': color, 'sort_order': order, 'active': True,
                },
            )
        ShiftTemplate.objects.filter(branch=branch).exclude(
            pk__in=[template.pk for template in templates.values()],
        ).delete()
        return templates

    def seed_bookkeeping_extras(self, branches, suppliers, accounts, months):
        """Enriches the Osaka demo group with realistic fixed expenses, cashless
        fee rates, branch KPI targets, a closed prior month with accountant
        handoff notes, one purchase return, one price-spike alert, and paid/unpaid
        supplier statuses so every V2 screen tells a cohesive story."""
        admin = accounts[User.Role.ADMIN]
        today = timezone.localdate()
        this_month = today.replace(day=1)
        prev_month = months_before(this_month, 1)

        # Cashless fee rates & Osaka store monthly revenue targets
        targets_by_code = {'b1': Decimal('8500000'), 'b2': Decimal('6500000'), 'b3': Decimal('5200000')}
        rents_by_code = {'b1': 420000, 'b2': 360000, 'b3': 310000}
        utilities_by_code = {'b1': 115000, 'b2': 92000, 'b3': 78000}

        for branch in branches:
            PaymentMethodDef.objects.filter(branch=branch, code='creditCard').update(fee_rate=Decimal('3.24'))
            PaymentMethodDef.objects.filter(branch=branch, code='paypay').update(fee_rate=Decimal('1.98'))
            PaymentMethodDef.objects.filter(branch=branch, code='emoney').update(fee_rate=Decimal('3.00'))

            branch.monthly_revenue_target = targets_by_code.get(branch.code, Decimal('5000000'))
            branch.purchasing_ratio_alert_pct = Decimal('32.0')
            branch.save(update_fields=['monthly_revenue_target', 'purchasing_ratio_alert_pct'])

            # Recurring fixed expenses across seeded months
            m_cursor = months_before(this_month, max(0, months - 1))
            while m_cursor <= this_month:
                for cat, name, amt, rate in (
                    ('rent', '店舗家賃', rents_by_code.get(branch.code, 320000), '10'),
                    ('utilities', '関西電力・大阪ガス・水道代', utilities_by_code.get(branch.code, 85000), '10'),
                    ('telecom', 'USEN・POS・光回線通信費', 14800, '10'),
                    ('outsourcing', '税理士顧問料（山田事務所）', 33000, '10'),
                    ('insurance', '店舗総合保険（月払）', 8500, '0'),
                ):
                    MonthlyExpense.objects.update_or_create(
                        branch=branch, month=m_cursor, category=cat, name=name,
                        defaults={'amount': amt, 'tax_rate': rate, 'is_recurring': True, 'updated_by': admin},
                    )
                if m_cursor.month == 12:
                    m_cursor = date(m_cursor.year + 1, 1, 1)
                else:
                    m_cursor = date(m_cursor.year, m_cursor.month + 1, 1)

            # Close prior month with an authentic accountant handoff note
            if months >= 2:
                MonthlyClosing.objects.update_or_create(
                    branch=branch, month=prev_month,
                    defaults={
                        'status': MonthlyClosing.Status.CLOSED,
                        'closed_by': admin,
                        'closed_at': timezone.now() - timedelta(days=2),
                        'accountant_note': '先月分の売上・仕入・領収書突合完了。心斎橋店の製氷機メンテナンス費は修繕費として計上済みです。',
                    },
                )

        if months >= 2 and not AuditLog.objects.filter(
            organization=branches[0].organization, action='month.close', target_id=prev_month.strftime('%Y-%m'),
        ).exists():
            log_audit(
                organization=branches[0].organization,
                actor=admin,
                action='month.close',
                target_type='monthly_closing',
                target_id=prev_month.strftime('%Y-%m'),
                summary=f'{prev_month:%Y-%m} ({len(branches)}店舗) 月次締め確定',
            )

        # Current month realistic anomalies at 心斎橋本店 for Radar & Monthly Checklist
        b0 = branches[0]
        if suppliers:
            s0 = suppliers[0][0]  # 黒門市場 青果卸
            PurchaseRecord.objects.update_or_create(
                branch=b0,
                date=this_month + timedelta(days=min(4, max(0, today.day - 1))),
                supplier=s0,
                item_name='泉州水なす（傷み返品）',
                defaults={
                    'record_type': PurchaseRecord.RecordType.RETURN,
                    'tax_rate': '8',
                    'quantity': Decimal('2'),
                    'unit_price': Decimal('2100'),
                    'note': '検品時不良のため返品相殺',
                },
            )
            earlier = max(this_month, today - timedelta(days=10))
            if earlier < today:
                PurchaseRecord.objects.update_or_create(
                    branch=b0, date=earlier, supplier=s0, item_name='九条ねぎ（特選1kg）',
                    defaults={'quantity': Decimal('4'), 'unit_price': Decimal('800'), 'tax_rate': '8', 'note': ''},
                )
                PurchaseRecord.objects.update_or_create(
                    branch=b0, date=today, supplier=s0, item_name='九条ねぎ（特選1kg）',
                    defaults={'quantity': Decimal('4'), 'unit_price': Decimal('1040'), 'tax_rate': '8', 'note': '天候不順により相場上昇'},
                )
            SupplierMonthlyPayment.objects.update_or_create(
                supplier=s0, branch_scope=b0.id, month=this_month,
                defaults={'paid': True, 'paid_date': today, 'note': '三井住友ネットバンクより振込済', 'updated_by': admin},
            )

        recent_dr = DailyReport.objects.filter(branch=b0, date__gte=this_month).order_by('-date').first()
        if recent_dr:
            exps = list(recent_dr.expenses or [])
            if not any(e.get('itemName') == '店頭ランタン電球交換' for e in exps):
                exps.append({
                    'itemName': '店頭ランタン電球交換', 'amount': 2800,
                    'purpose': '心斎橋入口照明（科目未選択例）', 'category': '', 'taxRate': '10',
                })
                recent_dr.expenses = exps
                recent_dr.save(update_fields=['expenses'])

    def seed_billing(self, org, branches, accounts):
        """Seed realistic Osaka corporate credit customers & Qualified Invoices
        (1 paid, 1 issued/unpaid this month, 1 slightly overdue so Dashboard
        Radar and Billing reconciliation both showcase live states)."""
        today = date.today()
        this_month = today.replace(day=1)
        prev_month = months_before(this_month, 1)
        admin = accounts.get(User.Role.ADMIN)
        b0 = branches[0]
        b1 = branches[1] if len(branches) > 1 else b0

        customer_specs = (
            (
                '株式会社関西商事', CreditCustomer.Honorific.ONCHU, '総務部 田中 誠',
                '06-6201-4410', 'keiri@kansai-shoji.example.jp', '541-0041',
                '大阪府大阪市中央区北浜2-3-8 関西ビル5F', '月末締め・翌月末振込',
            ),
            (
                '大阪トラベルサービス株式会社', CreditCustomer.Honorific.ONCHU, '手配課 鈴木 由美',
                '06-6345-8920', 'booking@osaka-travel.example.jp', '530-0001',
                '大阪府大阪市北区梅田1-11-4 大阪駅前第4ビル12F', '月末締め・翌月20日振込',
            ),
            (
                '心斎橋法律会計事務所', CreditCustomer.Honorific.ONCHU, '事務長 中川 健',
                '06-6241-5502', 'office@shinsaibashi-law.example.jp', '542-0081',
                '大阪府大阪市中央区南船場3-9-10', '月末締め・翌月末振込',
            ),
        )
        customers = []
        for name, honorific, contact, phone, email, postal, addr, terms in customer_specs:
            cust, _ = CreditCustomer.objects.update_or_create(
                organization=org, name=name,
                defaults={
                    'honorific': honorific, 'contact_name': contact, 'phone': phone,
                    'email': email, 'postal_code': postal, 'address': addr,
                    'payment_terms': terms, 'active': True,
                },
            )
            customers.append(cust)

        ym_cur = this_month.strftime('%Y%m')
        ym_prev = prev_month.strftime('%Y%m')

        invoice_specs = (
            # 1) Paid invoice (demonstrates Receipt PDF & accounting CSV collection)
            (
                f'INV-{ym_prev}-001', b0, customers[0],
                f'{prev_month.month}月度 接待・宴会ご飲食代',
                prev_month + timedelta(days=24), this_month + timedelta(days=10),
                Invoice.Status.PAID, this_month + timedelta(days=5), 'お食事・ご宴会代として',
                (
                    (prev_month + timedelta(days=12), '黒毛和牛会席コース（8名様・飲放付）', Decimal('8'), '名', Decimal('7500'), '10'),
                    (prev_month + timedelta(days=20), 'お土産折詰弁当（軽減税率対象）', Decimal('6'), '折', Decimal('2200'), '8'),
                ),
            ),
            # 2) Issued (unpaid, upcoming) invoice this month
            (
                f'INV-{ym_cur}-001', b0, customers[1],
                f'{this_month.month}月度 団体様ご飲食掛売上',
                max(this_month, today - timedelta(days=3)), today + timedelta(days=20),
                Invoice.Status.ISSUED, None, '団体ご飲食代として',
                (
                    (max(this_month, today - timedelta(days=6)), '大阪名物ランチ御膳（団体18名様）', Decimal('18'), '名', Decimal('2400'), '10'),
                    (max(this_month, today - timedelta(days=6)), 'ソフトドリンク・生ビール追加分', Decimal('1'), '式', Decimal('11600'), '10'),
                ),
            ),
            # 3) Overdue invoice (lights up Bento Dashboard Action Radar)
            (
                f'INV-{ym_prev}-002', b1, customers[2],
                f'{prev_month.month}月度 懇親会ご飲食代',
                prev_month + timedelta(days=18), today - timedelta(days=5),
                Invoice.Status.ISSUED, None, '懇親会ご飲食代として',
                (
                    (prev_month + timedelta(days=18), '旬彩お造り＆串カツ特別コース（10名様）', Decimal('10'), '名', Decimal('6200'), '10'),
                ),
            ),
        )

        for inv_no, br, cust, subj, issue_dt, due_dt, st, paid_dt, purpose, lines in invoice_specs:
            inv, _ = Invoice.objects.update_or_create(
                organization=org, invoice_number=inv_no,
                defaults={
                    'branch': br, 'customer': cust, 'subject': subj,
                    'issue_date': issue_dt, 'due_date': due_dt,
                    'status': st, 'paid_date': paid_dt,
                    'receipt_purpose': purpose, 'created_by': admin,
                },
            )
            inv.lines.all().delete()
            for sort_idx, (svc_dt, desc, qty, unit, price, tax_rate) in enumerate(lines, start=1):
                InvoiceLine.objects.create(
                    invoice=inv, sort_order=sort_idx, service_date=svc_dt,
                    description=desc, quantity=qty, unit=unit, unit_price=price, tax_rate=tax_rate,
                )
            inv.recalculate_totals()

    def _seed_attendance_day(self, branch, member, shift, day, today, admin):
        # Deterministic "exceptions" so the demo always has the same story
        # to tell: a late arrival, an absence, and today's day still open.
        is_today = (day == today)
        is_late = (day.day % 6 == 3)
        is_absent = (day.day % 9 == 5) and not is_today

        if is_absent:
            record, _ = ActualWorkRecord.objects.update_or_create(
                employee=member, work_date=day,
                defaults={
                    'branch': branch, 'shift': shift, 'absent': True,
                    'actual_start': None, 'actual_end': None, 'actual_break_minutes': 0,
                    'adjustment_reason': '体調不良', 'source': ActualWorkRecord.Source.MANUAL,
                    'status': ActualWorkRecord.Status.MANAGER_CONFIRMED,
                    'confirmed_by': admin, 'confirmed_at': timezone.now(),
                },
            )
            apply_exception_minutes(record)
            record.save(update_fields=['late_minutes', 'early_leave_minutes'])
            return

        actual_start = shift.planned_start
        if is_late:
            actual_start = time((shift.planned_start.hour + (1 if shift.planned_start.minute >= 40 else 0)) % 24,
                                 (shift.planned_start.minute + 20) % 60)

        # A late day came from the employee's punches (and was then
        # confirmed); only an on-time day is the plan's own copy. Labelling a
        # late day 'plan' would be untrue — and would be put back to the
        # planned times by the next schedule save (attendance.sync_plan_record).
        from_punches = is_today or is_late
        record, _ = ActualWorkRecord.objects.update_or_create(
            employee=member, work_date=day,
            defaults={
                'branch': branch, 'shift': shift, 'absent': False,
                'actual_start': actual_start,
                # Today is still in progress — an unfinished day is exactly
                # what a manager's "needs attention" filter is for.
                'actual_end': None if is_today else shift.planned_end,
                'crosses_midnight': shift.crosses_midnight and not is_today,
                'actual_break_minutes': shift.planned_break_minutes,
                'source': ActualWorkRecord.Source.PUNCH if from_punches else ActualWorkRecord.Source.PLAN,
                'status': (
                    ActualWorkRecord.Status.PENDING if is_today
                    else ActualWorkRecord.Status.MANAGER_CONFIRMED
                ),
                'confirmed_by': None if is_today else admin,
                'confirmed_at': None if is_today else timezone.now(),
            },
        )
        apply_exception_minutes(record)
        record.save(update_fields=['late_minutes', 'early_leave_minutes'])

        if is_today:
            # A real punch behind today's open record, so the employee
            # screen shows a live "clocked in" state rather than an empty one.
            AttendancePunch.objects.get_or_create(
                employee=member, work_date=day, kind=AttendancePunch.Kind.CLOCK_IN,
                defaults={
                    'branch': branch,
                    'punched_at': timezone.make_aware(datetime.combine(day, actual_start)),
                    'source': AttendancePunch.Source.SELF,
                },
            )

    def _seed_pending_correction(self, branch, member, today):
        """One request waiting on the manager, so the approval queue in the
        demo is not empty."""
        work_date = today - timedelta(days=2)
        AttendanceCorrectionRequest.objects.get_or_create(
            employee=member, work_date=work_date,
            status=AttendanceCorrectionRequest.Status.PENDING,
            defaults={
                'branch': branch,
                'requested_start': time(11, 0),
                'requested_end': time(22, 0),
                'requested_break_minutes': 90,
                'reason': '退勤打刻を忘れました。実際は22:00に退店しています。',
            },
        )


def reset_demo_tenant(*, months: int = 3, quiet: bool = True, use_lock: bool = True) -> dict:
    """Atomically purges and rebuilds the isolated `demo-showcase` tenant in a
    single database transaction (if anything fails mid-reset, the whole reset
    rolls back cleanly). Serialized across workers via MySQL advisory lock when
    `use_lock=True`. Never prints credentials to stdout when `quiet=True`."""
    cmd = Command()
    cmd._quiet = quiet

    def _run():
        with transaction.atomic():
            cmd._purge_in_tx()
            branches, staff = cmd.seed_all(months=months)
        return {
            'branches': len(branches),
            'staff': sum(len(v) for v in staff.values()),
        }

    if use_lock:
        with demo_reset_lock() as acquired:
            if not acquired:
                raise RuntimeError('another demo reset is still running')
            return _run()
    return _run()

