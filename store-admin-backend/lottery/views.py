import django_filters
from django.db import transaction
from django.db.models import Count, Max, Q
from django.db.models.functions import ExtractMonth, ExtractYear
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .access import (
    LotteryAuthentication, PasscodeIpThrottle, PasscodeTotalThrottle, find_by_passcode, forget_device, remember_device,
)
from .models import DabingPerson, DabingRecord, DabingStore, KyotoDrawBatch, KyotoPerson, KyotoRecord
from .serializers import (
    DabingPersonSerializer,
    DabingRecordSerializer,
    DabingStoreSerializer,
    KyotoDrawBatchSerializer,
    KyotoPersonSerializer,
    KyotoRecordSerializer,
    KyotoResultsSerializer,
)


class LotterySessionView(APIView):
    """GET: is this device signed in? POST {passcode}: sign it in.
    DELETE: sign it out."""

    authentication_classes = [LotteryAuthentication]

    def get_permissions(self):
        return [IsAuthenticated() if self.request.method == 'GET' else AllowAny()]

    def get_throttles(self):
        return [PasscodeIpThrottle(), PasscodeTotalThrottle()] if self.request.method == 'POST' else []

    def get(self, request):
        # Renewed on every visit: a device in use never has to sign in again.
        return remember_device(Response({'name': request.user.name}), request.user)

    def post(self, request):
        passcode = request.data.get('passcode') if isinstance(request.data, dict) else None
        access = find_by_passcode(passcode.strip()) if isinstance(passcode, str) else None
        if access is None:
            raise ValidationError({'code': ['lottery-passcode-wrong']})
        return remember_device(Response({'name': access.name}), access)

    def delete(self, request):
        return forget_device(Response(status=204))


class LotteryViewSet(viewsets.ModelViewSet):
    """Independent from the shops: no Branch, and not opened by a shop
    account. `request.user` is the LotteryAccess of the passcode used; rows
    are limited to the organization that passcode was made for."""

    authentication_classes = [LotteryAuthentication]
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return super().get_queryset().filter(organization_id=self.request.user.organization_id)

    def perform_create(self, serializer):
        serializer.save(organization=self.request.user.organization)


class DabingStoreViewSet(LotteryViewSet):
    serializer_class = DabingStoreSerializer
    queryset = DabingStore.objects.all()
    filterset_fields = ['is_active']

    def list(self, request, *args, **kwargs):
        qs = self.get_queryset()
        if not qs.exists():
            for index, name in enumerate(('天王寺', '高岛屋', '梅田')):
                DabingStore.objects.get_or_create(
                    organization=request.user.organization, name=name,
                    defaults={'sort_order': index},
                )
            qs = self.get_queryset()
        return super().list(request, *args, **kwargs)


class DabingPersonViewSet(LotteryViewSet):
    serializer_class = DabingPersonSerializer
    # last_used orders the phone picker: whoever was entered recently first.
    queryset = DabingPerson.objects.annotate(last_used=Max('records__draw_date'))
    filterset_fields = ['is_active']

    def get_queryset(self):
        qs = super().get_queryset()
        keyword = self.request.query_params.get('search', '').strip()
        if keyword:
            qs = qs.filter(Q(name__icontains=keyword) | Q(phone__icontains=keyword))
        return qs


class DabingRecordFilter(django_filters.FilterSet):
    """Exact `draw_date` keeps the single-day "today" view; `date_from` /
    `date_to` power the browse-by-range and month views; `search` matches a
    person name or the phone snapshot for cross-day history lookups."""

    date_from = django_filters.DateFilter(field_name='draw_date', lookup_expr='gte')
    date_to = django_filters.DateFilter(field_name='draw_date', lookup_expr='lte')
    search = django_filters.CharFilter(method='filter_search')

    class Meta:
        model = DabingRecord
        fields = ['store', 'draw_date', 'person']

    def filter_search(self, queryset, name, value):
        value = (value or '').strip()
        if not value:
            return queryset
        return queryset.filter(Q(person__name__icontains=value) | Q(phone_snapshot__icontains=value))


class DabingRecordViewSet(LotteryViewSet):
    serializer_class = DabingRecordSerializer
    queryset = DabingRecord.objects.select_related('store', 'person', 'created_by', 'entered_by').all()
    filterset_class = DabingRecordFilter

    @action(detail=False)
    def months(self, request):
        """The months that have records (by draw date), newest first."""
        rows = (
            self.get_queryset().order_by()
            .values(year=ExtractYear('draw_date'), month=ExtractMonth('draw_date'))
            .annotate(count=Count('id')).order_by('-year', '-month')
        )
        return Response([{'month': f"{row['year']}-{row['month']:02d}", 'count': row['count']} for row in rows])

    def perform_create(self, serializer):
        person = serializer.validated_data['person']
        store = serializer.validated_data['store']
        if not store.is_active:
            raise ValidationError({'store': ['store-inactive']})
        if DabingRecord.objects.filter(
            organization=self.request.user.organization,
            store=store,
            person=person,
            draw_date=serializer.validated_data['draw_date'],
            draw_time=serializer.validated_data.get('draw_time', ''),
        ).exists():
            raise ValidationError({'code': ['record-already-exists']})
        serializer.save(
            organization=self.request.user.organization,
            phone_snapshot=person.phone,
            contact_snapshot=person.contact,
            mobile_model_snapshot=person.mobile_model,
            birthday_snapshot=person.birthday,
            entered_by=self.request.user,
        )

    def perform_update(self, serializer):
        record = serializer.instance
        data = serializer.validated_data
        person = data.get('person', record.person)
        store = data.get('store', record.store)
        # A record already at a since-closed store can still have its date or
        # time corrected; it just can't be moved to one.
        if store != record.store and not store.is_active:
            raise ValidationError({'store': ['store-inactive']})
        if DabingRecord.objects.filter(
            organization=record.organization,
            store=store,
            person=person,
            draw_date=data.get('draw_date', record.draw_date),
            draw_time=data.get('draw_time', record.draw_time),
        ).exclude(pk=record.pk).exists():
            raise ValidationError({'code': ['record-already-exists']})
        # Snapshots describe the person at entry time: rescheduling keeps
        # them, only switching to another person retakes them.
        snapshots = {}
        if person != record.person:
            snapshots = {
                'phone_snapshot': person.phone,
                'contact_snapshot': person.contact,
                'mobile_model_snapshot': person.mobile_model,
                'birthday_snapshot': person.birthday,
            }
        serializer.save(**snapshots)


class KyotoPersonViewSet(LotteryViewSet):
    serializer_class = KyotoPersonSerializer
    queryset = KyotoPerson.objects.annotate(last_used=Max('records__batch__publish_date'))
    filterset_fields = ['is_active']

    def get_queryset(self):
        qs = super().get_queryset()
        keyword = self.request.query_params.get('search', '').strip()
        if keyword:
            qs = qs.filter(Q(name__icontains=keyword) | Q(phone__icontains=keyword))
        return qs


class KyotoDrawBatchViewSet(LotteryViewSet):
    serializer_class = KyotoDrawBatchSerializer
    queryset = KyotoDrawBatch.objects.all()
    filterset_fields = ['is_active', 'publish_date']

    @transaction.atomic
    def perform_create(self, serializer):
        add, remove = self._people(serializer)
        batch = serializer.save(organization=self.request.user.organization)
        self._change_entries(batch, add, remove)

    @transaction.atomic
    def perform_update(self, serializer):
        add, remove = self._people(serializer)
        batch = serializer.instance
        products = serializer.validated_data.get('products', batch.products)
        dropped = set(batch.products) - set(products)
        if dropped and any(dropped & set(names) for names in batch.records.values_list('won_products', flat=True)):
            raise ValidationError({'code': ['product-already-won']})
        self._change_entries(serializer.save(), add, remove)

    @staticmethod
    def _people(serializer):
        return set(serializer.validated_data.pop('add_people', [])), set(serializer.validated_data.pop('remove_people', []))

    def _change_entries(self, batch, add, remove):
        """People already in the batch are not entered twice; an entry that
        was drawn cannot be taken out."""
        organization = self.request.user.organization
        leaving = batch.records.filter(person_id__in=remove)
        if leaving.filter(won=True).exists():
            raise ValidationError({'code': ['entry-already-won']})
        leaving.delete()
        people = KyotoPerson.objects.filter(organization=organization, pk__in=add)
        if len(people) != len(add):
            raise ValidationError({'code': ['person-outside-organization']})
        entered = set(batch.records.values_list('person_id', flat=True))
        KyotoRecord.objects.bulk_create([
            KyotoRecord(organization=organization, batch=batch, person=person, phone_snapshot=person.phone, entered_by=self.request.user)
            for person in people if person.pk not in entered
        ])


class KyotoRecordFilter(django_filters.FilterSet):
    """`batch` keeps the single-batch view; `publish_from` / `publish_to`
    (against the batch publish date) and `search` power the cross-batch
    "all" view."""

    publish_from = django_filters.DateFilter(field_name='batch__publish_date', lookup_expr='gte')
    publish_to = django_filters.DateFilter(field_name='batch__publish_date', lookup_expr='lte')
    search = django_filters.CharFilter(method='filter_search')

    class Meta:
        model = KyotoRecord
        fields = ['batch', 'person']

    def filter_search(self, queryset, name, value):
        value = (value or '').strip()
        if not value:
            return queryset
        return queryset.filter(Q(person__name__icontains=value) | Q(phone_snapshot__icontains=value))


class KyotoRecordViewSet(LotteryViewSet):
    serializer_class = KyotoRecordSerializer
    queryset = KyotoRecord.objects.select_related('batch', 'person', 'created_by', 'entered_by').all()
    filterset_class = KyotoRecordFilter

    @action(detail=False, methods=['post'])
    def results(self, request):
        """Who was drawn: {results: [{product, won: [ids], not_won: [ids]}]},
        saved together or not at all. Entries in neither list keep their
        result, so two people can record results at the same time."""
        serializer = KyotoResultsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        results = serializer.validated_data['results']
        ids = {pk for row in results for pk in (*row['won'], *row['not_won'])}
        with transaction.atomic():
            rows = self.get_queryset().select_related(None).prefetch_related('batch').select_for_update().filter(pk__in=ids)
            records = {row.pk: row for row in rows}
            if len(records) != len(ids):
                raise ValidationError({'code': ['record-not-found']})
            for row in results:
                for won, pks in ((True, row['won']), (False, row['not_won'])):
                    for pk in pks:
                        self._set_result(records[pk], row['product'], won)
            for record in records.values():
                record.save(update_fields=['won', 'won_products', 'updated_at'])
        return Response(status=204)

    @staticmethod
    def _set_result(record, product, won):
        if not product:
            record.won = won
            if not won:
                record.won_products = []
            return
        if product not in record.batch.products:
            raise ValidationError({'code': ['product-not-in-batch']})
        names = {*record.won_products, product} if won else {*record.won_products} - {product}
        record.won_products = [name for name in record.batch.products if name in names]
        record.won = bool(record.won_products)

    def perform_create(self, serializer):
        person = serializer.validated_data['person']
        batch = serializer.validated_data['batch']
        if not batch.is_active:
            raise ValidationError({'batch': ['batch-inactive']})
        if KyotoRecord.objects.filter(
            organization=self.request.user.organization, batch=batch, person=person,
        ).exists():
            raise ValidationError({'code': ['record-already-exists']})
        serializer.save(
            organization=self.request.user.organization,
            phone_snapshot=person.phone,
            entered_by=self.request.user,
        )

    def perform_update(self, serializer):
        person = serializer.validated_data.get('person', serializer.instance.person)
        batch = serializer.validated_data.get('batch', serializer.instance.batch)
        if not batch.is_active:
            raise ValidationError({'batch': ['batch-inactive']})
        serializer.save(batch=batch, person=person, phone_snapshot=person.phone)
