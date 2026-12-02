"""ذخیرهٔ دائمی تیک «بررسی مدارک» و همگام نگه داشتن آن با قراردادهای همان فرد."""
from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import ContractTemplate, StaffContract, StaffDocumentCheck

_FA_DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')


def norm_title(value):
    return ' '.join(str(value or '').split())[:500]


def _docs_of(data):
    docs = ((data or {}).get('form') or {}).get('docs')
    return [d for d in docs if isinstance(d, dict)] if isinstance(docs, list) else []


def contract_user_id(contract):
    if contract.user_id:
        return contract.user_id
    code = str(contract.national_code or '').translate(_FA_DIGITS).strip()
    if not code:
        return None
    return get_user_model().objects.filter(national_code=code).values_list('pk', flat=True).first()


def _contracts_of(kind, user_id):
    return [c for c in StaffContract.objects.filter(kind=kind) if str(contract_user_id(c)) == str(user_id)]


def _write_docs(contract, docs):
    data = dict(contract.data or {})
    data['form'] = {**(data.get('form') or {}), 'docs': docs}
    contract.data = data
    contract.save(update_fields=['data', 'updated_at'])


def _push_to_contracts(kind, user_id, title, checked, skip_pk=None):
    for contract in _contracts_of(kind, user_id):
        if contract.pk == skip_pk:
            continue
        docs = [dict(d) for d in _docs_of(contract.data)]
        matches = [d for d in docs if norm_title(d.get('t')) == title]
        if not matches and checked:
            docs.append({'t': title, 'got': True})
        elif all(bool(d.get('got')) == checked for d in matches):
            continue
        for d in matches:
            d['got'] = checked
        _write_docs(contract, docs)


@transaction.atomic
def set_check(kind, user_id, title, checked, skip_pk=None):
    StaffDocumentCheck.objects.update_or_create(kind=kind, user_id=user_id, title=title, defaults={'checked': checked})
    _push_to_contracts(kind, user_id, title, checked, skip_pk)


def sync_contract_docs(contract, old_data=None):
    """بعد از ثبت/ویرایش قرارداد: تغییر دستی تیک‌ها ذخیره می‌شود و تیک‌های قبلی روی قرارداد می‌نشیند."""
    user_id = contract_user_id(contract)
    docs = [dict(d) for d in _docs_of(contract.data)]
    if not user_id or not docs:
        return
    old = {norm_title(d.get('t')): bool(d.get('got')) for d in _docs_of(old_data)}
    saved = dict(StaffDocumentCheck.objects.filter(kind=contract.kind, user_id=user_id).values_list('title', 'checked'))
    changed = False
    for d in docs:
        title = norm_title(d.get('t'))
        if not title:
            continue
        got = bool(d.get('got'))
        manual = (title in old and old[title] != got) or (title not in old and got)
        if manual:
            set_check(contract.kind, user_id, title, got, skip_pk=contract.pk)
        elif title in saved and saved[title] != got:
            d['got'] = saved[title]
            changed = True
    if changed:
        _write_docs(contract, docs)


def apply_doc_edit(docs, items, removed, checks=None):
    """مدارک یک قرارداد را با فهرست جدید «مدارک مورد نیاز» هماهنگ می‌کند: تغییر نام، حذف و افزودن.
    مدارکی که فقط روی همان قرارداد اضافه شده‌اند (و حذف نشده‌اند) می‌مانند."""
    checks = checks or {}
    removed = {norm_title(t) for t in removed}
    current = [dict(d) for d in docs]
    used, result = set(), []
    for item in items:
        title, old = item['t'], item.get('old') or item['t']
        source = next((i for i, d in enumerate(current) if i not in used and norm_title(d.get('t')) == old), None)
        if source is None:
            source = next((i for i, d in enumerate(current) if i not in used and norm_title(d.get('t')) == title), None)
        if source is not None:
            used.add(source)
        entry = {**(current[source] if source is not None else {'got': False}), 't': title}
        if title in checks:
            entry['got'] = checks[title]
        result.append(entry)
    for index, doc in enumerate(current):
        if index not in used and norm_title(doc.get('t')) not in removed:
            result.append(doc)
    return result


class StaffDocTitlesView(APIView):
    """ویرایش فهرست «مدارک مورد نیاز» هر نوع قرارداد؛ روی پیش‌فرض فرم، همهٔ قراردادها و تیک‌های ذخیره‌شده اعمال می‌شود."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if getattr(request.user, 'role', '') != 'admin':
            return Response({'error': 'فقط مدیر به مدارک دسترسی دارد'}, status=status.HTTP_403_FORBIDDEN)
        kind = str(request.data.get('kind') or '')
        raw, removed_raw = request.data.get('docs'), request.data.get('removed') or []
        if kind not in StaffContract.Kind.values or not isinstance(raw, list) or not isinstance(removed_raw, list) or len(raw) > 60:
            return Response({'error': 'اطلاعات فهرست مدارک نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        items, seen = [], set()
        for entry in raw:
            title = norm_title(entry.get('t')) if isinstance(entry, dict) else ''
            if not title or title in seen:
                return Response({'error': 'عنوان مدرک خالی یا تکراری است'}, status=status.HTTP_400_BAD_REQUEST)
            seen.add(title)
            items.append({'t': title, 'old': norm_title(entry.get('old'))})
        removed = [t for t in (norm_title(x) for x in removed_raw) if t and t not in seen]
        with transaction.atomic():
            template, _ = ContractTemplate.objects.get_or_create(kind=kind)
            settings_data = dict(template.settings or {})
            settings_data['docs'] = [{'t': item['t']} for item in items]
            template.settings = settings_data
            template.updated_by = request.user
            template.save()
            for item in items:
                if item['old'] and item['old'] != item['t']:
                    for check in StaffDocumentCheck.objects.filter(kind=kind, title=item['old']):
                        if StaffDocumentCheck.objects.filter(kind=kind, user_id=check.user_id, title=item['t']).exists():
                            check.delete()
                        else:
                            check.title = item['t']
                            check.save(update_fields=['title', 'updated_at'])
            StaffDocumentCheck.objects.filter(kind=kind, title__in=removed).delete()
            checks_by_user = {}
            for user_id, title, checked in StaffDocumentCheck.objects.filter(kind=kind).values_list('user_id', 'title', 'checked'):
                checks_by_user.setdefault(user_id, {})[title] = checked
            for contract in StaffContract.objects.filter(kind=kind):
                docs = _docs_of(contract.data)
                new_docs = apply_doc_edit(docs, items, removed, checks_by_user.get(contract_user_id(contract)))
                if new_docs != docs:
                    _write_docs(contract, new_docs)
        return Response({'kind': kind, 'docs': [item['t'] for item in items]})


class StaffDocumentCheckView(APIView):
    permission_classes = [IsAuthenticated]

    def _denied(self, request):
        if getattr(request.user, 'role', '') != 'admin':
            return Response({'error': 'فقط مدیر به مدارک دسترسی دارد'}, status=status.HTTP_403_FORBIDDEN)
        return None

    def get(self, request):
        denied = self._denied(request)
        if denied:
            return denied
        rows = StaffDocumentCheck.objects.all()
        if request.query_params.get('kind'):
            rows = rows.filter(kind=request.query_params['kind'])
        return Response(list(rows.values('kind', 'user', 'title', 'checked')))

    def post(self, request):
        denied = self._denied(request)
        if denied:
            return denied
        kind = str(request.data.get('kind') or '')
        title = norm_title(request.data.get('title'))
        user_id = str(request.data.get('user') or '')
        checked = request.data.get('checked')
        if (kind not in StaffContract.Kind.values or not title or not user_id.isdigit()
                or not isinstance(checked, bool) or not get_user_model().objects.filter(pk=user_id).exists()):
            return Response({'error': 'اطلاعات تیک مدرک نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        set_check(kind, int(user_id), title, checked)
        return Response({'kind': kind, 'user': int(user_id), 'title': title, 'checked': checked})
