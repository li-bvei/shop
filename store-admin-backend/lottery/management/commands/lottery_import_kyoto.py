import json
import sys
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from lottery.management.commands.lottery_passcode import lottery_organization
from lottery.models import KyotoDrawBatch, KyotoPerson, KyotoRecord


def digits(phone):
    return ''.join(ch for ch in phone if ch.isdigit())


class Command(BaseCommand):
    help = (
        'Bring the 京都爱电王 names, draws and results in line with a checked list, read as JSON from standard input: '
        '{"people": [{"name", "phone"}], "phone_removed": [{"name", "phone"}], "batches": [{"start", "end", "publish", '
        '"products": [], "entries": [{"name", "phone", "won": [product]}]}]}. One entry per line of the list, also when a phone '
        'is on it twice. Nothing is deleted; running it again changes nothing.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Show what would change, save nothing.')
        parser.add_argument('--org', type=int, help='Organization id holding the lottery data (only needed when it is not obvious).')

    def handle(self, *args, **options):
        data = json.load(sys.stdin)
        self.organization = lottery_organization(options['org'])
        with transaction.atomic():
            for row in data['phone_removed']:
                self._remove_phone(**row)
            people = {(row['name'], row['phone']): self._person(**row) for row in data['people']}
            for row in data['batches']:
                self._batch(people, **row)
            if options['dry_run']:
                transaction.set_rollback(True)
        self.stdout.write(self.style.SUCCESS('试运行，没有保存' if options['dry_run'] else '已保存'))

    def _remove_phone(self, name, phone):
        for person in KyotoPerson.objects.filter(organization=self.organization, name=name):
            if digits(person.phone) == phone:
                self.stdout.write(f'去掉号码：{name} {phone}')
                person.phone = ''
                person.save(update_fields=['phone', 'updated_at'])
                person.records.update(phone_snapshot='')

    def _person(self, name, phone):
        everyone = KyotoPerson.objects.filter(organization=self.organization).order_by('id')
        found = [row for row in everyone if digits(row.phone) == phone and (phone or row.name == name)]
        if not found:
            self.stdout.write(f'新增：{name} {phone}')
            return KyotoPerson.objects.create(organization=self.organization, name=name, phone=phone)
        for person in found:
            if person.name != name:
                self.stdout.write(f'改名：{person.name} → {name} {phone}')
                person.name = name
                person.save(update_fields=['name', 'updated_at'])
        return found[0]

    def _batch(self, people, start, end, publish, products, entries):
        if any((row['name'], row['phone']) not in people or set(row['won']) - set(products) for row in entries):
            raise CommandError(f'{start}〜{end}：名单或商品对不上')
        batch, created = KyotoDrawBatch.objects.get_or_create(
            organization=self.organization, draw_start_date=date.fromisoformat(start), draw_end_date=date.fromisoformat(end),
            defaults={'publish_date': date.fromisoformat(publish)},
        )
        batch.publish_date = date.fromisoformat(publish)
        batch.products = list(dict.fromkeys([*products, *batch.products]))
        batch.save(update_fields=['publish_date', 'products'])
        existing = list(batch.records.select_related('person').order_by('id'))
        added = 0
        for row in entries:
            person = people[row['name'], row['phone']]
            match = next((
                record for record in existing
                if digits(record.phone_snapshot) == row['phone'] and (row['phone'] or record.person_id == person.pk)
            ), None)
            if match:
                existing.remove(match)
            else:
                match = KyotoRecord(organization=self.organization, batch=batch, person=person, phone_snapshot=row['phone'])
                added += 1
            names = {*match.won_products, *row['won']}
            match.won_products = [product for product in batch.products if product in names]
            match.won = match.won or bool(names)
            match.save()
        totals = '、'.join(f"{product} {sum(product in row['won'] for row in entries)}" for product in products)
        self.stdout.write(f'{"新增" if created else "已有"}抽选 {start}〜{end}：名单补 {added} 个，共 {batch.records.count()} 个；中奖 {totals or "无"}')
