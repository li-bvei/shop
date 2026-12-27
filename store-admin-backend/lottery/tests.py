import json
from datetime import date
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.hashers import make_password
from django.core.management import call_command
from django.core.management.base import CommandError
from rest_framework.test import APIClient

from common.test_utils import ApiTestCase, TwoOrganizationApiTestCase

from .access import COOKIE_NAME
from .models import DabingPerson, DabingRecord, DabingStore, KyotoDrawBatch, KyotoPerson, KyotoRecord, LotteryAccess

PASSCODE = '70418263'


def sign_in(client, organization, name='DEMO 记录人', passcode=PASSCODE):
    access = LotteryAccess.objects.create(organization=organization, name=name, passcode_hash=make_password(passcode))
    response = client.post('/api/lottery/session/', {'passcode': passcode}, format='json')
    assert response.status_code == 200, response.data
    return access


class LotteryAccessTests(ApiTestCase):
    def test_a_shop_account_does_not_open_the_lottery_page(self):
        for user in (self.admin, self.branch_a_user, self.staff_user):
            self.login_as(user)
            self.assertEqual(self.client.get('/api/lottery/session/').status_code, 401)
            self.assertEqual(self.client.get('/api/lottery/dabing-people/').status_code, 401)
            self.assertEqual(self.client.post('/api/lottery/kyoto-people/', {'name': 'x'}, format='json').status_code, 401)

    def test_a_passcode_opens_the_lottery_page_and_nothing_else(self):
        sign_in(self.client, self.org)
        self.assertEqual(self.client.get('/api/lottery/session/').data, {'name': 'DEMO 记录人'})
        self.assertEqual(self.client.get('/api/lottery/dabing-people/').status_code, 200)
        for path in ('/api/auth/me/', '/api/branches/', '/api/daily-reports/'):
            self.assertEqual(self.client.get(path).status_code, 401, path)

    def test_the_device_cookie_is_not_readable_by_scripts_nor_sent_elsewhere(self):
        sign_in(self.client, self.org)
        cookie = self.client.cookies[COOKIE_NAME]
        self.assertTrue(cookie['httponly'])
        self.assertEqual((cookie['samesite'], cookie['path']), ('Strict', '/api/lottery/'))
        self.assertNotIn(PASSCODE, cookie.value)

    def test_wrong_passcodes_are_refused_and_limited(self):
        LotteryAccess.objects.create(organization=self.org, name='DEMO', passcode_hash=make_password(PASSCODE))
        for body in ({'passcode': '00000000'}, {'passcode': ''}, {'passcode': None}, {}, ['x']):
            response = self.client.post('/api/lottery/session/', body, format='json')
            self.assertEqual(response.status_code, 400)
            self.assertNotIn(COOKIE_NAME, response.cookies)
        statuses = {self.client.post('/api/lottery/session/', {'passcode': '00000000'}, format='json').status_code for _ in range(20)}
        self.assertIn(429, statuses)

    def test_guessing_from_many_addresses_is_limited_too(self):
        statuses = [
            self.client.post('/api/lottery/session/', {}, format='json', HTTP_X_FORWARDED_FOR=f'203.0.113.{n}').status_code
            for n in range(61)
        ]
        self.assertEqual((statuses[0], statuses[-1]), (400, 429))

    def test_changing_or_removing_a_passcode_signs_its_devices_out(self):
        access = sign_in(self.client, self.org)
        other = APIClient()
        sign_in(other, self.org, name='DEMO 另一人', passcode='59302718')
        access.passcode_hash = make_password('81726354')
        access.save()
        self.assertEqual(self.client.get('/api/lottery/dabing-people/').status_code, 401)
        self.assertEqual(other.get('/api/lottery/dabing-people/').status_code, 200)
        LotteryAccess.objects.get(name='DEMO 另一人').delete()
        self.assertEqual(other.get('/api/lottery/dabing-people/').status_code, 401)

    def test_signing_out_forgets_the_device(self):
        sign_in(self.client, self.org)
        self.assertEqual(self.client.delete('/api/lottery/session/').status_code, 204)
        self.assertEqual(self.client.get('/api/lottery/session/').status_code, 401)


class LotteryPasscodeCommandTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        # The command picks the organization that holds the lottery data.
        store = DabingStore.objects.create(organization=self.org, name='梅田')
        person = DabingPerson.objects.create(organization=self.org, name='DEMO')
        DabingRecord.objects.create(organization=self.org, store=store, person=person, draw_date=date(2026, 8, 1))

    def run_command(self, *args, typed=()):
        with patch('lottery.management.commands.lottery_passcode.getpass', side_effect=list(typed)):
            call_command('lottery_passcode', *args, stdout=StringIO())

    def test_creates_changes_and_removes_a_passcode(self):
        self.run_command('DEMO 妈妈', typed=[PASSCODE, PASSCODE])
        self.assertEqual(self.client.post('/api/lottery/session/', {'passcode': PASSCODE}, format='json').status_code, 200)
        self.run_command('DEMO 妈妈', typed=['59302718', '59302718'])
        self.assertEqual(LotteryAccess.objects.get().organization, self.org)
        self.assertEqual(self.client.post('/api/lottery/session/', {'passcode': PASSCODE}, format='json').status_code, 400)
        self.run_command('DEMO 妈妈', '--remove')
        self.assertEqual(LotteryAccess.objects.count(), 0)

    def test_asks_again_until_the_passcode_is_usable(self):
        weak = ['', '1234', '12345678', '11112222', 'abcdefgh']
        self.run_command('DEMO 妈妈', typed=[*weak, PASSCODE, '70418264', PASSCODE, PASSCODE])
        self.assertEqual(self.client.post('/api/lottery/session/', {'passcode': PASSCODE}, format='json').status_code, 200)

        self.run_command('DEMO 爸爸', typed=[PASSCODE, '59302718', '59302718'])
        self.assertEqual(self.client.post('/api/lottery/session/', {'passcode': PASSCODE}, format='json').data, {'name': 'DEMO 妈妈'})
        self.assertEqual(LotteryAccess.objects.count(), 2)

    def test_cancelling_changes_nothing(self):
        for stop in (KeyboardInterrupt, EOFError):
            with self.assertRaises(CommandError):
                self.run_command('DEMO 妈妈', typed=['1234', stop])
        self.assertEqual(LotteryAccess.objects.count(), 0)


class LotteryImportKyotoCommandTests(ApiTestCase):
    def test_corrects_names_and_adds_draws_once(self):
        old = KyotoPerson.objects.create(organization=self.org, name='DEMO 旧名', phone='090-5555-0001')
        shared = KyotoPerson.objects.create(organization=self.org, name='DEMO 误登', phone='09055550002')
        batch = KyotoDrawBatch.objects.create(
            organization=self.org, draw_start_date=date(2026, 8, 14), draw_end_date=date(2026, 8, 16), publish_date=date(2026, 8, 27),
        )
        KyotoRecord.objects.create(organization=self.org, batch=batch, person=old, phone_snapshot=old.phone)
        data = {
            'people': [
                {'name': 'DEMO 新名', 'phone': '09055550001'}, {'name': 'DEMO 本人', 'phone': '09055550002'}, {'name': 'DEMO 误登', 'phone': ''},
            ],
            'phone_removed': [{'name': 'DEMO 误登', 'phone': '09055550002'}],
            'batches': [{
                'start': '2026-08-14', 'end': '2026-08-16', 'publish': '2026-08-27', 'products': ['1号', '4号'],
                'entries': [
                    {'name': 'DEMO 新名', 'phone': '09055550001', 'won': ['1号', '4号']},
                    {'name': 'DEMO 本人', 'phone': '09055550002', 'won': ['1号']},
                    {'name': 'DEMO 本人', 'phone': '09055550002', 'won': ['1号']},
                    {'name': 'DEMO 误登', 'phone': '', 'won': []},
                ],
            }],
        }

        def run(*args):
            with patch('sys.stdin', StringIO(json.dumps(data))):
                call_command('lottery_import_kyoto', *args, stdout=StringIO())

        run('--dry-run')
        self.assertEqual((KyotoPerson.objects.count(), KyotoRecord.objects.count()), (2, 1))
        for _ in range(2):
            run()
            self.assertEqual((KyotoPerson.objects.count(), KyotoDrawBatch.objects.count(), KyotoRecord.objects.count()), (3, 1, 4))
        old.refresh_from_db()
        shared.refresh_from_db()
        self.assertEqual((old.name, shared.name, shared.phone), ('DEMO 新名', 'DEMO 误登', ''))
        self.assertEqual(old.records.get().won_products, ['1号', '4号'])


class LotteryWorkflowTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        sign_in(self.client, self.org)

    def test_dabing_stores_are_seeded_separately_from_operational_branches(self):
        response = self.client.get('/api/lottery/dabing-stores/?is_active=true')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row['name'] for row in response.data], ['天王寺', '高岛屋', '梅田'])
        self.assertEqual(DabingStore.objects.count(), 3)

    def test_dabing_record_snapshots_person_data_and_lists_by_store_and_date(self):
        store = DabingStore.objects.create(organization=self.org, name='京都', sort_order=10)
        person = DabingPerson.objects.create(
            organization=self.org, name='DEMO/TEST 大饼', phone='09012341749', birthday=date(1990, 1, 2), mobile_model='povo',
        )
        response = self.client.post('/api/lottery/dabing-records/', {
            'store': store.id, 'person': person.id, 'draw_date': '2026-08-31', 'draw_time': '10点',
        }, format='json')
        self.assertEqual(response.status_code, 201)
        record = DabingRecord.objects.get()
        self.assertEqual(record.organization_id, self.org.id)
        self.assertEqual(record.phone_snapshot, '09012341749')
        self.assertEqual(record.birthday_snapshot, date(1990, 1, 2))
        self.assertEqual(response.data['phone_last_four'], '1749')

        listed = self.client.get(f'/api/lottery/dabing-records/?draw_date=2026-08-31&store={store.id}')
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.data), 1)
        self.assertEqual(listed.data[0]['store_name'], '京都')

        duplicate = self.client.post('/api/lottery/dabing-records/', {
            'store': store.id, 'person': person.id, 'draw_date': '2026-08-31', 'draw_time': '10点',
        }, format='json')
        self.assertEqual(duplicate.status_code, 400)
        self.assertIn('record-already-exists', str(duplicate.data))

    def test_kyoto_record_uses_its_own_batch_and_person_tables(self):
        batch = KyotoDrawBatch.objects.create(
            organization=self.org, draw_start_date=date(2026, 8, 14), draw_end_date=date(2026, 8, 16), publish_date=date(2026, 8, 27),
        )
        person = KyotoPerson.objects.create(organization=self.org, name='DEMO/TEST 京都', phone='09055556666')
        response = self.client.post('/api/lottery/kyoto-records/', {'batch': batch.id, 'person': person.id}, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(KyotoRecord.objects.count(), 1)
        self.assertEqual(response.data['batch_label'], '2026-08-14〜2026-08-16')
        self.assertEqual(response.data['phone_last_four'], '6666')

        duplicate = self.client.post('/api/lottery/kyoto-records/', {'batch': batch.id, 'person': person.id}, format='json')
        self.assertEqual(duplicate.status_code, 400)

    def test_kyoto_results_mark_who_was_drawn(self):
        batch = KyotoDrawBatch.objects.create(
            organization=self.org, draw_start_date=date(2026, 8, 14), draw_end_date=date(2026, 8, 16), publish_date=date(2026, 8, 27),
        )
        a, b, c = (
            KyotoRecord.objects.create(
                organization=self.org, batch=batch, phone_snapshot=f'0905555000{n}',
                person=KyotoPerson.objects.create(organization=self.org, name=f'DEMO {n}'),
            ) for n in range(3)
        )
        url = '/api/lottery/kyoto-records/results/'
        winners = lambda: {row['id'] for row in self.client.get('/api/lottery/kyoto-records/').data if row['won']}
        self.assertEqual(winners(), set())
        send = lambda *results: self.client.post(url, {'results': list(results)}, format='json').status_code
        self.assertEqual(send({'won': [a.id, b.id]}), 204)
        self.assertEqual(winners(), {a.id, b.id})
        self.assertEqual(send({'won': [c.id], 'not_won': [a.id]}), 204)
        self.assertEqual(winners(), {b.id, c.id})
        # Nothing is saved when one of the entries is wrong.
        for bad in ({'won': [a.id, 999999]}, {'won': [a.id], 'not_won': [a.id]}, {'won': 'x'}, {'won': [a.id], 'product': '1号'}):
            self.assertEqual(send({'won': [a.id]}, bad), 400, bad)
        self.assertEqual(winners(), {b.id, c.id})

    def kyoto_batch(self, **fields):
        return self.client.post('/api/lottery/kyoto-batches/', {
            'draw_start_date': '2026-12-04', 'draw_end_date': '2026-12-06', 'publish_date': '2026-12-24', **fields,
        }, format='json')

    def test_kyoto_batch_is_saved_with_its_products_and_people(self):
        a, b, c = (KyotoPerson.objects.create(organization=self.org, name=f'DEMO {n}', phone=f'0905555000{n}') for n in range(3))
        created = self.kyoto_batch(products=[' 1号', 'OP-18', '1号'], add_people=[a.id, b.id])
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data['products'], ['1号', 'OP-18'])
        url = f"/api/lottery/kyoto-batches/{created.data['id']}/"
        entered = lambda: {row['person'] for row in self.client.get(f"/api/lottery/kyoto-records/?batch={created.data['id']}").data}
        self.assertEqual(entered(), {a.id, b.id})
        row = self.client.get('/api/lottery/kyoto-records/').data[0]
        self.assertEqual((row['phone'], row['created_by_name']), (KyotoPerson.objects.get(pk=row['person']).phone, 'DEMO 记录人'))

        self.assertEqual(self.client.patch(url, {'add_people': [b.id, c.id], 'remove_people': [a.id]}, format='json').status_code, 200)
        self.assertEqual(entered(), {b.id, c.id})
        self.assertEqual(KyotoRecord.objects.count(), 2)

        # An unknown person: neither the batch nor the others are saved.
        self.assertEqual(self.kyoto_batch(add_people=[a.id, 999999]).status_code, 400)
        self.assertEqual(KyotoDrawBatch.objects.count(), 1)

    def test_kyoto_results_by_product(self):
        a, b = (KyotoPerson.objects.create(organization=self.org, name=f'DEMO {n}') for n in range(2))
        batch = self.kyoto_batch(products=['1号', '4号', '9号'], add_people=[a.id, b.id]).data
        first, second = KyotoRecord.objects.order_by('person_id')
        url = '/api/lottery/kyoto-records/results/'
        send = lambda *results: self.client.post(url, {'results': list(results)}, format='json').status_code
        won = lambda: [(row.won, row.won_products) for row in KyotoRecord.objects.order_by('person_id')]
        self.assertEqual(send({'product': '9号', 'won': [first.id]}, {'product': '1号', 'won': [first.id, second.id]}), 204)
        self.assertEqual(won(), [(True, ['1号', '9号']), (True, ['1号'])])
        self.assertEqual(send({'product': '1号', 'not_won': [first.id, second.id]}), 204)
        self.assertEqual(won(), [(True, ['9号']), (False, [])])

        batch_url = f"/api/lottery/kyoto-batches/{batch['id']}/"
        for body in ({'products': ['1号']}, {'remove_people': [a.id, b.id]}):
            self.assertEqual(self.client.patch(batch_url, body, format='json').status_code, 400, body)
        self.assertEqual(KyotoRecord.objects.count(), 2)
        self.assertEqual(self.client.patch(batch_url, {'products': ['9号'], 'remove_people': [b.id]}, format='json').status_code, 200)
        self.assertEqual(won(), [(True, ['9号'])])

    def test_dabing_records_filter_by_date_range_and_name_search(self):
        store = DabingStore.objects.create(organization=self.org, name='梅田', sort_order=1)
        alice = DabingPerson.objects.create(organization=self.org, name='DEMO Alice', phone='09011112222')
        bob = DabingPerson.objects.create(organization=self.org, name='DEMO Bob', phone='09033334444')
        DabingRecord.objects.create(organization=self.org, store=store, person=alice, draw_date=date(2026, 8, 1))
        DabingRecord.objects.create(organization=self.org, store=store, person=bob, draw_date=date(2026, 8, 20), phone_snapshot='09033334444')
        DabingRecord.objects.create(organization=self.org, store=store, person=alice, draw_date=date(2026, 9, 5))

        ranged = self.client.get('/api/lottery/dabing-records/?date_from=2026-08-01&date_to=2026-08-31')
        self.assertEqual(ranged.status_code, 200)
        self.assertEqual(len(ranged.data), 2)

        searched = self.client.get('/api/lottery/dabing-records/?date_from=2026-01-01&date_to=2026-12-31&search=alice')
        self.assertEqual([row['person_name'] for row in searched.data], ['DEMO Alice', 'DEMO Alice'])

        by_tail = self.client.get('/api/lottery/dabing-records/?search=3333')
        self.assertEqual(len(by_tail.data), 1)
        self.assertEqual(by_tail.data[0]['person_name'], 'DEMO Bob')

    def test_kyoto_records_filter_across_batches_by_publish_date_and_name(self):
        early = KyotoDrawBatch.objects.create(
            organization=self.org, draw_start_date=date(2026, 7, 1), draw_end_date=date(2026, 7, 3), publish_date=date(2026, 7, 15),
        )
        late = KyotoDrawBatch.objects.create(
            organization=self.org, draw_start_date=date(2026, 8, 1), draw_end_date=date(2026, 8, 3), publish_date=date(2026, 8, 27),
        )
        carol = KyotoPerson.objects.create(organization=self.org, name='DEMO Carol', phone='09055556666')
        dave = KyotoPerson.objects.create(organization=self.org, name='DEMO Dave', phone='09077778888')
        KyotoRecord.objects.create(organization=self.org, batch=early, person=carol)
        KyotoRecord.objects.create(organization=self.org, batch=late, person=carol)
        KyotoRecord.objects.create(organization=self.org, batch=late, person=dave)

        all_rows = self.client.get('/api/lottery/kyoto-records/')
        self.assertEqual(len(all_rows.data), 3)

        windowed = self.client.get('/api/lottery/kyoto-records/?publish_from=2026-08-01&publish_to=2026-08-31')
        self.assertEqual(len(windowed.data), 2)

        by_name = self.client.get('/api/lottery/kyoto-records/?search=carol')
        self.assertEqual(len(by_name.data), 2)
        self.assertTrue(all(row['person_name'] == 'DEMO Carol' for row in by_name.data))

    def test_months_with_records_are_listed_newest_first(self):
        store = DabingStore.objects.create(organization=self.org, name='梅田')
        person = DabingPerson.objects.create(organization=self.org, name='DEMO')
        for day in (date(2025, 12, 31), date(2026, 9, 1), date(2026, 9, 30)):
            DabingRecord.objects.create(organization=self.org, store=store, person=person, draw_date=day)
        response = self.client.get('/api/lottery/dabing-records/months/')
        self.assertEqual(response.data, [{'month': '2026-09', 'count': 2}, {'month': '2025-12', 'count': 1}])

    def test_people_report_when_they_were_last_used(self):
        store = DabingStore.objects.create(organization=self.org, name='梅田')
        person = DabingPerson.objects.create(organization=self.org, name='DEMO Used')
        for day in (date(2026, 8, 1), date(2026, 9, 5)):
            DabingRecord.objects.create(organization=self.org, store=store, person=person, draw_date=day)
        batch = KyotoDrawBatch.objects.create(
            organization=self.org, draw_start_date=date(2026, 8, 14), draw_end_date=date(2026, 8, 16), publish_date=date(2026, 8, 27),
        )
        kyoto = KyotoPerson.objects.create(organization=self.org, name='DEMO Kyoto')
        KyotoRecord.objects.create(organization=self.org, batch=batch, person=kyoto)

        self.assertEqual(self.client.get('/api/lottery/dabing-people/').data[0]['last_used'], '2026-09-05')
        self.assertEqual(self.client.get('/api/lottery/kyoto-people/').data[0]['last_used'], '2026-08-27')
        created = self.client.post('/api/lottery/dabing-people/', {'name': 'DEMO New'}, format='json')
        self.assertEqual(created.status_code, 201)
        self.assertIsNone(created.data['last_used'])

    def test_rescheduling_a_record_keeps_snapshots_and_rejects_duplicates(self):
        store = DabingStore.objects.create(organization=self.org, name='梅田')
        person = DabingPerson.objects.create(organization=self.org, name='DEMO Move', phone='09000000002')
        first = DabingRecord.objects.create(
            organization=self.org, store=store, person=person, draw_date=date(2026, 9, 1), draw_time='3点', phone_snapshot='09000000001',
        )
        DabingRecord.objects.create(organization=self.org, store=store, person=person, draw_date=date(2026, 9, 2), draw_time='3点')
        url = f'/api/lottery/dabing-records/{first.id}/'

        clash = self.client.patch(url, {'draw_date': '2026-09-02'}, format='json')
        self.assertEqual(clash.status_code, 400)
        self.assertIn('record-already-exists', str(clash.data))

        moved = self.client.patch(url, {'draw_date': '2026-09-02', 'draw_time': '4点'}, format='json')
        self.assertEqual(moved.status_code, 200)
        first.refresh_from_db()
        self.assertEqual((first.draw_date, first.draw_time), (date(2026, 9, 2), '4点'))
        self.assertEqual(first.phone_snapshot, '09000000001')

        store.is_active = False
        store.save()
        self.assertEqual(self.client.patch(url, {'draw_time': '5点'}, format='json').status_code, 200)

    def test_records_show_who_entered_them(self):
        store = DabingStore.objects.create(organization=self.org, name='共享店铺')
        person = DabingPerson.objects.create(organization=self.org, name='DEMO/TEST 多用户')
        response = self.client.post('/api/lottery/dabing-records/', {
            'store': store.id, 'person': person.id, 'draw_date': '2026-08-31', 'draw_time': '10点',
        }, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['created_by_name'], 'DEMO 记录人')

        DabingRecord.objects.create(organization=self.org, store=store, person=person, draw_date=date(2026, 8, 1), created_by=self.admin)
        DabingRecord.objects.create(organization=self.org, store=store, person=person, draw_date=date(2026, 7, 1))
        rows = self.client.get('/api/lottery/dabing-records/').data
        self.assertEqual([row['created_by_name'] for row in rows], ['DEMO 记录人', self.admin.username, None])


class LotteryOrganizationIsolationTests(TwoOrganizationApiTestCase):
    def test_organization_cannot_read_or_write_another_organizations_lottery_data(self):
        foreign_store = DabingStore.objects.create(organization=self.org_b, name='B店')
        foreign_person = DabingPerson.objects.create(organization=self.org_b, name='B人员')
        sign_in(self.client, self.org_a)
        response = self.client.get('/api/lottery/dabing-stores/')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('B店', [row['name'] for row in response.data])

        response = self.client.post('/api/lottery/dabing-records/', {
            'store': foreign_store.id, 'person': foreign_person.id, 'draw_date': '2026-08-31', 'draw_time': '10点',
        }, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(DabingRecord.objects.count(), 0)

        foreign_record = KyotoRecord.objects.create(
            organization=self.org_b, person=KyotoPerson.objects.create(organization=self.org_b, name='B京都'),
            batch=KyotoDrawBatch.objects.create(
                organization=self.org_b, draw_start_date=date(2026, 8, 14), draw_end_date=date(2026, 8, 16), publish_date=date(2026, 8, 27),
            ),
        )
        response = self.client.post('/api/lottery/kyoto-records/results/', {'results': [{'won': [foreign_record.id]}]}, format='json')
        self.assertEqual(response.status_code, 400)
        foreign_record.refresh_from_db()
        self.assertFalse(foreign_record.won)

        response = self.client.post('/api/lottery/kyoto-batches/', {
            'draw_start_date': '2026-08-14', 'draw_end_date': '2026-08-16', 'publish_date': '2026-08-27', 'add_people': [foreign_record.person_id],
        }, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(KyotoDrawBatch.objects.filter(organization=self.org_a).exists())
