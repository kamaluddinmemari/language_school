"""فرم تسویه‌حساب پایان قرارداد: ثبت، شمارهٔ خودکار، بایگانی نسخهٔ امضاشده، جستجو و هشدار سررسید."""
import mimetypes

import jdatetime
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import FileResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import SettlementRecord

from .models import StaffContract

KINDS = {'employee', 'teacher'}
ALERT_DAYS = 15
MAX_FILE_BYTES = 15 * 1024 * 1024
_FA_DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')


def _is_admin(user):
    return getattr(user, 'role', '') == 'admin'


def _deny():
    return Response({'error': 'فقط مدیر به تسویه‌حساب‌ها دسترسی دارد'}, status=status.HTTP_403_FORBIDDEN)


def _not_found():
    return Response({'error': 'فرم تسویه‌حساب پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)


def _bad(text):
    return Response({'error': text}, status=status.HTTP_400_BAD_REQUEST)


def _en(value):
    return str(value or '').strip().translate(_FA_DIGITS)


def _today_jalali():
    return jdatetime.date.fromgregorian(date=timezone.localdate()).strftime('%Y/%m/%d')


def _next_number(kind):
    prefix = 'STL-E' if kind == 'employee' else 'STL-T'
    head = f"{prefix}-{_today_jalali()[:4]}-"
    seqs = [int(n[len(head):]) for n in SettlementRecord.objects.filter(number__startswith=head).values_list('number', flat=True)
            if n[len(head):].isdigit()]
    return f'{head}{(max(seqs) if seqs else 0) + 1:03d}'


def _payload(row):
    return {
        'id': row.pk, 'kind': row.kind, 'number': row.number, 'settle_date': row.settle_date_jalali,
        'user': row.user_id, 'person_name': row.person_name, 'father_name': row.father_name,
        'national_code': row.national_code, 'contract_id': row.contract_id_ref, 'contract_number': row.contract_number,
        'data': row.data or {}, 'signed': bool(row.signed_file),
        'file_is_pdf': bool(row.signed_file) and row.signed_file.name.lower().endswith('.pdf'),
        'signed_uploaded_at': row.signed_uploaded_at.isoformat() if row.signed_uploaded_at else None,
        'created_at': row.created_at.isoformat(),
    }


def _apply(row, body):
    """مقادیر درخواست را روی رکورد می‌گذارد؛ در صورت خطا متن خطا را برمی‌گرداند."""
    if 'data' in body:
        if not isinstance(body.get('data'), dict):
            return 'اطلاعات فرم نامعتبر است'
        row.data = body['data']
    if 'person_name' in body:
        row.person_name = str(body.get('person_name') or '').strip()[:200]
    if 'father_name' in body:
        row.father_name = str(body.get('father_name') or '').strip()[:150]
    if 'national_code' in body:
        row.national_code = _en(body.get('national_code'))[:20]
    if 'contract_number' in body:
        row.contract_number = _en(body.get('contract_number'))[:40]
    if 'contract_id' in body:
        raw = _en(body.get('contract_id'))
        row.contract_id_ref = int(raw) if raw.isdigit() else None
    if 'user' in body:
        raw = _en(body.get('user'))
        row.user_id = int(raw) if raw.isdigit() else None
    if 'settle_date' in body and _en(body.get('settle_date')):
        parts = _en(body.get('settle_date')).replace('-', '/').split('/')
        try:
            date = jdatetime.date(int(parts[0]), int(parts[1]), int(parts[2]))
            if len(parts) != 3 or date.year < 1300:
                raise ValueError
        except (ValueError, IndexError):
            return 'تاریخ تسویه نامعتبر است (نمونه: ۱۴۰۵/۰۹/۰۵)'
        row.settle_date_jalali = date.strftime('%Y/%m/%d')
    if not row.person_name:
        return 'نام استاد/کارمند را وارد کنید'
    return None


class SettlementListCreateView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def get(self, request):
        if not _is_admin(request.user):
            return _deny()
        rows = SettlementRecord.objects.all()
        kind = request.query_params.get('kind')
        if kind in KINDS:
            rows = rows.filter(kind=kind)
        q = _en(request.query_params.get('q'))
        if q:
            rows = rows.filter(Q(number__icontains=q) | Q(person_name__icontains=q) | Q(national_code__icontains=q)
                               | Q(father_name__icontains=q) | Q(contract_number__icontains=q) | Q(settle_date_jalali__icontains=q))
        return Response([_payload(r) for r in rows])

    def post(self, request):
        if not _is_admin(request.user):
            return _deny()
        kind = str(request.data.get('kind') or '')
        if kind not in KINDS:
            return _bad('نوع فرد (استاد/کارمند) نامعتبر است')
        row = SettlementRecord(kind=kind, created_by=request.user, settle_date_jalali=_today_jalali())
        error = _apply(row, request.data)
        if error:
            return _bad(error)
        # شماره همیشه سمت سرور تولید می‌شود؛ در ثبت هم‌زمان دوباره تلاش می‌شود
        for _ in range(5):
            row.number = _next_number(kind)
            try:
                with transaction.atomic():
                    row.save()
                return Response(_payload(row), status=status.HTTP_201_CREATED)
            except IntegrityError:
                row.pk = None
        return Response({'error': 'تولید شمارهٔ تسویه انجام نشد؛ دوباره تلاش کنید'}, status=status.HTTP_409_CONFLICT)


class SettlementDetailView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def patch(self, request, pk):
        if not _is_admin(request.user):
            return _deny()
        row = SettlementRecord.objects.filter(pk=pk).first()
        if not row:
            return _not_found()
        if row.signed_file:
            return _bad('نسخهٔ امضاشده بایگانی شده است؛ برای اصلاح ابتدا فایل امضاشده را حذف کنید')
        error = _apply(row, request.data)
        if error:
            return _bad(error)
        row.save()
        return Response(_payload(row))

    def delete(self, request, pk):
        if not _is_admin(request.user):
            return _deny()
        row = SettlementRecord.objects.filter(pk=pk).first()
        if not row:
            return _not_found()
        if row.signed_file:
            return _bad('این تسویه نسخهٔ امضاشده دارد؛ ابتدا فایل را حذف کنید')
        row.delete()
        return Response({'deleted': True})


class SettlementFileView(APIView):
    """تصویر یا PDF فرم امضاشده؛ فقط با ورود مدیر قابل دریافت است."""
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request, pk):
        if not _is_admin(request.user):
            return _deny()
        row = SettlementRecord.objects.filter(pk=pk).first()
        if not row or not row.signed_file:
            return _not_found()
        name = row.signed_file.name.rsplit('/', 1)[-1]
        return FileResponse(row.signed_file.open('rb'), content_type=mimetypes.guess_type(name)[0] or 'application/octet-stream', filename=name)

    def post(self, request, pk):
        if not _is_admin(request.user):
            return _deny()
        row = SettlementRecord.objects.filter(pk=pk).first()
        if not row:
            return _not_found()
        upload = request.FILES.get('file')
        if not upload:
            return _bad('فایلی ارسال نشد')
        if upload.size > MAX_FILE_BYTES:
            return _bad('حجم فایل بیش از ۱۵ مگابایت است')
        head = upload.read(12)
        upload.seek(0)
        if head.startswith(b'%PDF'):
            ext = 'pdf'
        elif head.startswith(b'\xff\xd8\xff'):
            ext = 'jpg'
        elif head.startswith(b'\x89PNG'):
            ext = 'png'
        elif head[:4] == b'RIFF' and head[8:12] == b'WEBP':
            ext = 'webp'
        else:
            return _bad('فقط عکس (JPG، PNG، WEBP) یا PDF مجاز است')
        old_name = row.signed_file.name if row.signed_file else ''
        # نام فایل مطابق شمارهٔ مدرک
        upload.name = f'{row.number}.{ext}'
        row.signed_file = upload
        row.signed_uploaded_at = timezone.now()
        row.save()
        if old_name and old_name != row.signed_file.name:
            row.signed_file.storage.delete(old_name)
        return Response(_payload(row))

    def delete(self, request, pk):
        if not _is_admin(request.user):
            return _deny()
        row = SettlementRecord.objects.filter(pk=pk).first()
        if not row:
            return _not_found()
        if row.signed_file:
            row.signed_file.delete(save=False)
            row.signed_file = None
            row.signed_uploaded_at = None
            row.save()
        return Response(_payload(row))


class SettlementDueView(APIView):
    """قراردادهای ۱۵ روز مانده تا پایان (یا تمام‌شده) که هنوز تسویهٔ امضاشده ندارند."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _is_admin(request.user):
            return Response({'items': [], 'alert_days': ALERT_DAYS})
        today = timezone.localdate()
        contracts = list(StaffContract.objects.filter(end_date__isnull=False))
        records = list(SettlementRecord.objects.all())
        items = []
        for c in contracts:
            days_left = (c.end_date - today).days
            if days_left > ALERT_DAYS:
                continue
            mine = [r for r in records if r.kind == c.kind and r.contract_id_ref == c.pk]
            if any(r.signed_file for r in mine):
                continue
            renewed = any(
                o.pk != c.pk and o.kind == c.kind and o.end_date > c.end_date
                and ((c.user_id and o.user_id == c.user_id) or (c.national_code and o.national_code == c.national_code))
                for o in contracts
            )
            items.append({
                'contract_id': c.pk, 'kind': c.kind, 'number': c.number, 'person_name': c.person_name,
                'end_date': c.end_date_jalali, 'days_left': days_left, 'renewed': renewed,
                'settlement_number': mine[0].number if mine else '',
            })
        items.sort(key=lambda x: x['days_left'])
        return Response({'items': items, 'alert_days': ALERT_DAYS})
