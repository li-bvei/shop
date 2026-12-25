from getpass import getpass

from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import CommonPasswordValidator
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from lottery.models import DabingRecord, KyotoRecord, LotteryAccess
from organizations.models import Organization

MIN_DIGITS = 8


class Command(BaseCommand):
    help = (
        'Set, change or remove the passcode one person uses to open /lottery. The passcode is typed in, '
        'never passed as an argument. Changing or removing it signs out the devices that used it.'
    )

    def add_arguments(self, parser):
        parser.add_argument('name', help='Who uses this passcode; shown as 登记人 on the records they enter.')
        parser.add_argument('--remove', action='store_true')
        parser.add_argument('--org', type=int, help='Organization id holding the lottery data (only needed when it is not obvious).')

    def handle(self, *args, **options):
        name = options['name'].strip()
        if not name:
            raise CommandError('The name must not be empty.')
        organization = self._organization(options['org'])
        existing = LotteryAccess.objects.filter(organization=organization, name=name).first()

        if options['remove']:
            if existing is None:
                raise CommandError(f'No passcode for {name}.')
            existing.delete()
            self.stdout.write(self.style.SUCCESS(f'Removed: {name}'))
            return

        passcode = self._ask(exclude=existing)
        LotteryAccess.objects.update_or_create(
            organization=organization, name=name, defaults={'passcode_hash': make_password(passcode)},
        )
        self.stdout.write(self.style.SUCCESS(f'{"Changed" if existing else "Created"}: {name}'))

    def _organization(self, org_id):
        if org_id:
            organization = Organization.objects.filter(pk=org_id).first()
            if organization is None:
                raise CommandError(f'No organization with id {org_id}.')
            return organization
        ids = {*DabingRecord.objects.order_by().values_list('organization_id', flat=True).distinct(),
               *KyotoRecord.objects.order_by().values_list('organization_id', flat=True).distinct()}
        candidates = Organization.objects.filter(pk__in=ids) if ids else Organization.objects.all()
        if len(candidates) != 1:
            listed = ', '.join(f'{org.pk}={org.name_zh}' for org in candidates) or 'none'
            raise CommandError(f'Add --org with the id of the organization holding the lottery data ({listed}).')
        return candidates[0]

    def _ask(self, exclude):
        """Keeps asking until the passcode is usable; Ctrl+C gives up."""
        others = LotteryAccess.objects.exclude(pk=exclude.pk) if exclude else LotteryAccess.objects.all()
        self.stdout.write(f'口令：{MIN_DIGITS} 位以上的数字。输入时屏幕上不会显示，输完按回车。按 Ctrl+C 取消。')
        try:
            while True:
                passcode = getpass('请输入口令: ').strip()
                problem = self._problem(passcode, others)
                if problem is None and getpass('再输一遍: ').strip() != passcode:
                    problem = '两次输入的不一样'
                if problem is None:
                    return passcode
                self.stdout.write(self.style.ERROR(f'{problem}，请重新输入。'))
        except (KeyboardInterrupt, EOFError):
            raise CommandError('已取消，没有任何改动。')

    @staticmethod
    def _problem(passcode, others):
        if not (passcode.isascii() and passcode.isdigit()):
            return '只能用数字'
        if len(passcode) < MIN_DIGITS:
            return f'只有 {len(passcode)} 位，至少要 {MIN_DIGITS} 位'
        if len(set(passcode)) < 3:
            return '重复的数字太多，容易被猜到（如 88886666）'
        try:
            CommonPasswordValidator().validate(passcode)
        except ValidationError:
            return '这是很多人用的号码，容易被猜到（如 12345678、11223344）'
        # The passcode alone decides who is signing in, so two people cannot share one.
        if any(check_password(passcode, access.passcode_hash) for access in others):
            return '已经有别人在用这个口令'
        return None
