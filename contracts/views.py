import mimetypes
import re

import jdatetime
from django.db import IntegrityError
from django.http import FileResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .doc_checks import contract_user_id, sync_contract_docs
from .models import ContractTemplate, StaffContract, StaffContractDocument

KINDS = {k for k, _ in StaffContract.Kind.choices}
MAX_FILE_BYTES = 15 * 1024 * 1024
STAGE_DAYS = (60, 30, 7)
_FA_DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')


def _is_admin(user):
    return getattr(user, 'role', '') == 'admin'


def _deny():
    return Response({'error': 'فقط مدیر به قراردادها دسترسی دارد'}, status=status.HTTP_403_FORBIDDEN)


def _parse_jalali(text):
    """'۱۴۰۵/۰۹/۰۳' یا '1405-9-3' → date میلادی؛ نامعتبر یا خالی → None."""
    value = str(text or '').strip().translate(_FA_DIGITS)
    match = re.fullmatch(r'(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})', value)
    if not match:
        return None
    try:
        return jdatetime.date(int(match.group(1)), int(match.group(2)), int(match.group(3))).togregorian()
    except (ValueError, TypeError):
        return None


def _norm_jalali(text):
    value = str(text or '').strip().translate(_FA_DIGITS)
    match = re.fullmatch(r'(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})', value)
    return f'{int(match.group(1)):04d}/{int(match.group(2)):02d}/{int(match.group(3)):02d}' if match else value[:10]


def _file_url(contract, which):
    return f'/api/staff-contracts/{contract.pk}/file/{which}/'


def _status_info(contract):
    """وضعیت زمانی قرارداد: بدون تاریخ پایان / جاری / نزدیک به پایان / منقضی."""
    if not contract.end_date:
        return None, 'no_end'
    days_left = (contract.end_date - timezone.localdate()).days
    if days_left < 0:
        return days_left, 'expired'
    if days_left <= (contract.alert_days or 30):
        return days_left, 'expiring'
    return days_left, 'active'


def _payload(contract, with_data=True):
    days_left, state = _status_info(contract)
    payload = {
        'id': contract.pk, 'kind': contract.kind, 'kind_label': contract.get_kind_display(), 'number': contract.number,
        'contract_date': contract.contract_date_jalali, 'start_date': contract.start_date_jalali, 'end_date': contract.end_date_jalali,
        'alert_days': contract.alert_days, 'days_left': days_left, 'state': state,
        'user': contract.user_id, 'person_name': contract.person_name, 'national_code': contract.national_code,
        'signed': contract.signed, 'signed_at': contract.signed_at.isoformat() if contract.signed_at else None,
        'has_image': bool(contract.image), 'has_pdf': bool(contract.pdf),
        'image_url': _file_url(contract, 'image') if contract.image else '', 'pdf_url': _file_url(contract, 'pdf') if contract.pdf else '',
        'created_at': contract.created_at.isoformat(), 'updated_at': contract.updated_at.isoformat(),
    }
    payload['documents'] = [
        {'id': d.pk, 'title': d.title, 'is_pdf': d.file.name.lower().endswith('.pdf'), 'created_at': d.created_at.isoformat()}
        for d in contract.documents.all()
    ]
    if with_data:
        payload['data'] = contract.data or {}
    return payload


def _apply_fields(contract, body):
    """فیلدهای قابل‌جستجو/هشدار را از بدنهٔ درخواست روی مدل می‌گذارد. خطا → متن خطا."""
    data = body.get('data')
    if data is not None:
        if not isinstance(data, dict):
            return 'اطلاعات قرارداد نامعتبر است'
        contract.data = data
    for field in ('contract_date', 'start_date', 'end_date'):
        if field in body:
            raw = body.get(field)
            normalized = _norm_jalali(raw) if str(raw or '').strip() else ''
            if normalized and _parse_jalali(normalized) is None:
                label = {'contract_date': 'تاریخ قرارداد', 'start_date': 'تاریخ شروع', 'end_date': 'تاریخ پایان'}[field]
                return f'{label} نامعتبر است (قالب صحیح: ۱۴۰۵/۰۹/۰۳)'
            setattr(contract, f'{field}_jalali', normalized)
    contract.start_date = _parse_jalali(contract.start_date_jalali)
    contract.end_date = _parse_jalali(contract.end_date_jalali)
    if contract.start_date and contract.end_date and contract.end_date < contract.start_date:
        return 'تاریخ پایان قرارداد نمی‌تواند قبل از تاریخ شروع باشد'
    if 'alert_days' in body:
        try:
            contract.alert_days = max(1, min(365, int(body.get('alert_days'))))
        except (TypeError, ValueError):
            return 'تعداد روز هشدار نامعتبر است'
    if 'person_name' in body:
        contract.person_name = str(body.get('person_name') or '').strip()[:200]
    if 'national_code' in body:
        contract.national_code = str(body.get('national_code') or '').strip().translate(_FA_DIGITS)[:20]
    if 'user' in body:
        contract.user_id = body.get('user') or None
    if not contract.person_name:
        return 'نام طرف قرارداد را وارد کنید'
    return None


def _next_number(kind):
    prefix = 'EMP' if kind == 'employee' else 'TCH'
    year = jdatetime.date.today().year
    head = f'{prefix}-{year}-'
    seqs = []
    for number in StaffContract.objects.filter(kind=kind, number__startswith=head).values_list('number', flat=True):
        tail = number[len(head):]
        if tail.isdigit():
            seqs.append(int(tail))
    return f'{head}{(max(seqs) if seqs else 0) + 1:03d}'


class StaffContractListCreateView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def get(self, request):
        if not _is_admin(request.user):
            return _deny()
        rows = StaffContract.objects.all().prefetch_related('documents')
        kind = request.query_params.get('kind')
        if kind:
            if kind not in KINDS:
                return Response({'error': 'نوع قرارداد نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
            rows = rows.filter(kind=kind)
        return Response([_payload(row) for row in rows])

    def post(self, request):
        if not _is_admin(request.user):
            return _deny()
        kind = str(request.data.get('kind') or '').strip()
        if kind not in KINDS:
            return Response({'error': 'نوع قرارداد نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        number = str(request.data.get('number') or '').strip()[:40] or _next_number(kind)
        if StaffContract.objects.filter(kind=kind, number=number).exists():
            return Response({'error': f'شمارهٔ {number} قبلاً ثبت شده است'}, status=status.HTTP_409_CONFLICT)
        contract = StaffContract(kind=kind, number=number, created_by=request.user)
        error = _apply_fields(contract, request.data)
        if error:
            return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
        if 'signed' in request.data:
            contract.signed = bool(request.data.get('signed'))
            contract.signed_at = timezone.now() if contract.signed else None
        try:
            contract.save()
        except IntegrityError:
            return Response({'error': f'شمارهٔ {number} قبلاً ثبت شده است'}, status=status.HTTP_409_CONFLICT)
        sync_contract_docs(contract)
        return Response(_payload(contract), status=status.HTTP_201_CREATED)


class StaffContractDetailView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def _get(self, pk):
        return StaffContract.objects.filter(pk=pk).first()

    def get(self, request, pk):
        if not _is_admin(request.user):
            return _deny()
        contract = self._get(pk)
        return Response(_payload(contract)) if contract else Response({'error': 'قرارداد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)

    def patch(self, request, pk):
        if not _is_admin(request.user):
            return _deny()
        contract = self._get(pk)
        if not contract:
            return Response({'error': 'قرارداد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        if 'number' in request.data:
            number = str(request.data.get('number') or '').strip()[:40]
            if not number:
                return Response({'error': 'شمارهٔ قرارداد الزامی است'}, status=status.HTTP_400_BAD_REQUEST)
            if StaffContract.objects.filter(kind=contract.kind, number=number).exclude(pk=contract.pk).exists():
                return Response({'error': f'شمارهٔ {number} قبلاً ثبت شده است'}, status=status.HTTP_409_CONFLICT)
            contract.number = number
        old_data, old_user = contract.data, contract_user_id(contract)
        error = _apply_fields(contract, request.data)
        if error:
            return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
        if 'signed' in request.data:
            new_signed = bool(request.data.get('signed'))
            if new_signed and not contract.signed:
                contract.signed_at = timezone.now()
            if not new_signed:
                contract.signed_at = None
            contract.signed = new_signed
        contract.save()
        if 'data' in request.data:
            # اگر طرف قرارداد عوض شده، تیک‌های قبلی مال فرد دیگری است
            sync_contract_docs(contract, old_data if contract_user_id(contract) == old_user else None)
        return Response(_payload(contract))

    def delete(self, request, pk):
        if not _is_admin(request.user):
            return _deny()
        contract = self._get(pk)
        if not contract:
            return Response({'error': 'قرارداد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        contract.delete()
        return Response({'deleted': True})


class StaffContractFileView(APIView):
    """بارگذاری/نمایش/حذف عکس یا PDF قرارداد (which = image | pdf). فایل‌ها فقط با ورود مدیر قابل‌دریافت‌اند."""
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def _field(self, which):
        return which if which in ('image', 'pdf') else None

    def get(self, request, pk, which):
        if not _is_admin(request.user):
            return _deny()
        contract = StaffContract.objects.filter(pk=pk).first()
        field = self._field(which)
        if not contract or not field or not getattr(contract, field):
            return Response({'error': 'فایلی ثبت نشده است'}, status=status.HTTP_404_NOT_FOUND)
        stored = getattr(contract, field)
        content_type = mimetypes.guess_type(stored.name)[0] or 'application/octet-stream'
        return FileResponse(stored.open('rb'), content_type=content_type, as_attachment=False, filename=stored.name.rsplit('/', 1)[-1])

    def post(self, request, pk, which):
        if not _is_admin(request.user):
            return _deny()
        contract = StaffContract.objects.filter(pk=pk).first()
        field = self._field(which)
        if not contract or not field:
            return Response({'error': 'قرارداد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        upload = request.FILES.get('file')
        if not upload:
            return Response({'error': 'فایلی ارسال نشد'}, status=status.HTTP_400_BAD_REQUEST)
        if upload.size > MAX_FILE_BYTES:
            return Response({'error': 'حجم فایل بیش از ۱۵ مگابایت است'}, status=status.HTTP_400_BAD_REQUEST)
        head = upload.read(8)
        upload.seek(0)
        if field == 'pdf':
            if not head.startswith(b'%PDF'):
                return Response({'error': 'فایل انتخاب‌شده PDF معتبر نیست'}, status=status.HTTP_400_BAD_REQUEST)
        else:
            is_image = head.startswith(b'\xff\xd8\xff') or head.startswith(b'\x89PNG') or head[:4] == b'RIFF' or head[:3] == b'GIF'
            if not is_image:
                return Response({'error': 'فقط عکس JPG، PNG، WEBP یا GIF مجاز است'}, status=status.HTTP_400_BAD_REQUEST)
        old = getattr(contract, field)
        old_name = old.name if old else ''
        setattr(contract, field, upload)
        try:
            contract.save()
        except Exception:
            return Response({'error': 'ذخیرهٔ فایل انجام نشد؛ فایل معتبر انتخاب کنید'}, status=status.HTTP_400_BAD_REQUEST)
        if old_name and old_name != getattr(contract, field).name:
            from django.core.files.storage import default_storage
            default_storage.delete(old_name)
        return Response(_payload(contract))

    def delete(self, request, pk, which):
        if not _is_admin(request.user):
            return _deny()
        contract = StaffContract.objects.filter(pk=pk).first()
        field = self._field(which)
        if not contract or not field:
            return Response({'error': 'قرارداد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        stored = getattr(contract, field)
        if stored:
            stored.delete(save=False)
            setattr(contract, field, None)
            contract.save()
        return Response(_payload(contract))


class StaffContractDocumentView(APIView):
    """مدارک پروندهٔ فیزیکی: POST (title + file) افزودن؛ GET <doc_id> نمایش؛ PATCH <doc_id> تغییر عنوان؛ DELETE <doc_id> حذف."""
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def _doc(self, pk, doc_id):
        return StaffContractDocument.objects.filter(pk=doc_id, contract_id=pk).first()

    def get(self, request, pk, doc_id=None):
        if not _is_admin(request.user):
            return _deny()
        doc = self._doc(pk, doc_id)
        if not doc or not doc.file:
            return Response({'error': 'مدرک پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        content_type = mimetypes.guess_type(doc.file.name)[0] or 'application/octet-stream'
        return FileResponse(doc.file.open('rb'), content_type=content_type, as_attachment=False, filename=doc.file.name.rsplit('/', 1)[-1])

    def post(self, request, pk, doc_id=None):
        if not _is_admin(request.user):
            return _deny()
        contract = StaffContract.objects.filter(pk=pk).first()
        if not contract:
            return Response({'error': 'قرارداد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        upload = request.FILES.get('file')
        title = str(request.data.get('title') or '').strip()[:200]
        if not upload or not title:
            return Response({'error': 'عنوان مدرک و فایل را وارد کنید'}, status=status.HTTP_400_BAD_REQUEST)
        if upload.size > MAX_FILE_BYTES:
            return Response({'error': 'حجم فایل بیش از ۱۵ مگابایت است'}, status=status.HTTP_400_BAD_REQUEST)
        head = upload.read(8)
        upload.seek(0)
        ok = head.startswith(b'%PDF') or head.startswith(b'\xff\xd8\xff') or head.startswith(b'\x89PNG') or head[:4] == b'RIFF' or head[:3] == b'GIF'
        if not ok:
            return Response({'error': 'فقط عکس (JPG، PNG، WEBP، GIF) یا PDF مجاز است'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            StaffContractDocument.objects.create(contract=contract, title=title, file=upload)
        except Exception:
            return Response({'error': 'ذخیرهٔ فایل انجام نشد؛ فایل معتبر انتخاب کنید'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(_payload(StaffContract.objects.prefetch_related('documents').get(pk=pk)))

    def patch(self, request, pk, doc_id=None):
        if not _is_admin(request.user):
            return _deny()
        doc = self._doc(pk, doc_id)
        title = str(request.data.get('title') or '').strip()[:200]
        if not doc or not title:
            return Response({'error': 'مدرک پیدا نشد یا عنوان خالی است'}, status=status.HTTP_400_BAD_REQUEST)
        doc.title = title
        doc.save(update_fields=['title'])
        return Response(_payload(StaffContract.objects.prefetch_related('documents').get(pk=pk)))

    def delete(self, request, pk, doc_id=None):
        if not _is_admin(request.user):
            return _deny()
        doc = self._doc(pk, doc_id)
        if doc:
            doc.delete()
        contract = StaffContract.objects.prefetch_related('documents').filter(pk=pk).first()
        return Response(_payload(contract)) if contract else Response({'error': 'قرارداد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)


class StaffContractNextNumberView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _is_admin(request.user):
            return _deny()
        kind = request.query_params.get('kind')
        if kind not in KINDS:
            return Response({'error': 'نوع قرارداد نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'number': _next_number(kind)})


class StaffContractAlertsView(APIView):
    """شمارندهٔ هشدارها برای صفحهٔ اصلی: نزدیک به پایان، منقضی‌شده و امضا‌نشده."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _is_admin(request.user):
            return Response({'expiring': 0, 'expired': 0, 'unsigned': 0, 'total': 0})
        expiring = expired = unsigned = 0
        items = []
        stage_items = []
        for row in StaffContract.objects.all():
            days_left, state = _status_info(row)
            if state == 'expiring':
                expiring += 1
                items.append({'id': row.pk, 'kind': row.kind, 'number': row.number, 'person_name': row.person_name, 'days_left': days_left, 'state': state})
            elif state == 'expired':
                expired += 1
                items.append({'id': row.pk, 'kind': row.kind, 'number': row.number, 'person_name': row.person_name, 'days_left': days_left, 'state': state})
            if not row.signed:
                unsigned += 1
            # هشدار سه‌مرحله‌ای پنجرهٔ صفحهٔ اصلی: مرحله ۱ تا ۶۰ روز، مرحله ۲ تا ۳۰ روز، مرحله ۳ تا ۷ روز مانده یا منقضی
            if days_left is not None and days_left <= STAGE_DAYS[0]:
                stage = 3 if days_left <= STAGE_DAYS[2] else (2 if days_left <= STAGE_DAYS[1] else 1)
                stage_items.append({'id': row.pk, 'kind': row.kind, 'kind_label': row.get_kind_display(), 'number': row.number,
                                    'person_name': row.person_name, 'end_date': row.end_date_jalali, 'days_left': days_left, 'stage': stage})
        stage_items.sort(key=lambda x: x['days_left'])
        return Response({'expiring': expiring, 'expired': expired, 'unsigned': unsigned, 'total': expiring + expired,
                         'items': items[:50], 'stage_days': STAGE_DAYS, 'stages': stage_items[:100]})


class ContractTemplateView(APIView):
    """بندهای پیش‌فرضِ قابل‌ویرایشِ هر نوع قرارداد. clauses=null یعنی متن پیش‌فرض داخل برنامه."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def get(self, request, kind):
        if not _is_admin(request.user):
            return _deny()
        if kind not in KINDS:
            return Response({'error': 'نوع قرارداد نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        template = ContractTemplate.objects.filter(kind=kind).first()
        return Response({'kind': kind, 'clauses': template.clauses if template else None, 'settings': template.settings if template else {}})

    def put(self, request, kind):
        if not _is_admin(request.user):
            return _deny()
        if kind not in KINDS:
            return Response({'error': 'نوع قرارداد نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        clauses = request.data.get('clauses')
        settings_data = request.data.get('settings') or {}
        if clauses is not None and (not isinstance(clauses, list) or len(clauses) > 200):
            return Response({'error': 'فهرست بندها نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(settings_data, dict):
            return Response({'error': 'تنظیمات نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        template, _ = ContractTemplate.objects.get_or_create(kind=kind)
        template.clauses = clauses
        template.settings = settings_data
        template.updated_by = request.user
        template.save()
        return Response({'kind': kind, 'clauses': template.clauses, 'settings': template.settings})
