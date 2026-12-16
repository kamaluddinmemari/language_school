"""مسیردهی بارگذاری موبایلی فایل‌های قرارداد و تسویه بر اساس شماره قرارداد."""
from io import BytesIO

from django.core.files.base import ContentFile
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import SettlementRecord
from .models import StaffContract

MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_TOTAL_BYTES = 30 * 1024 * 1024
UPLOAD_ROLES = {'admin', 'office', 'employee', 'evaluator'}
KINDS = {'employee', 'teacher'}


def _error(message, code=status.HTTP_400_BAD_REQUEST):
    return Response({'error': message}, status=code)


def _prepare_upload(request, number):
    """file=PDF یا images[]=چند عکس را می‌پذیرد؛ دو عکس یا بیشتر به یک PDF تبدیل می‌شوند."""
    pdf = request.FILES.get('file')
    images = request.FILES.getlist('images')
    if pdf and images:
        return None, _error('هم‌زمان PDF و عکس ارسال نکنید؛ یکی از دو روش را انتخاب کنید')
    if pdf:
        if pdf.size > MAX_FILE_BYTES:
            return None, _error('حجم PDF بیش از ۱۵ مگابایت است')
        head = pdf.read(8)
        pdf.seek(0)
        if not head.startswith(b'%PDF'):
            return None, _error('فایل انتخاب‌شده PDF معتبر نیست')
        pdf.name = f'{number}.pdf'
        return ('pdf', pdf), None
    if not images:
        return None, _error('یک PDF یا دست‌کم یک تصویر انتخاب کنید')
    if len(images) > 30:
        return None, _error('حداکثر ۳۰ تصویر برای هر پرونده مجاز است')
    total = sum(item.size for item in images)
    if any(item.size > MAX_FILE_BYTES for item in images) or total > MAX_TOTAL_BYTES:
        return None, _error('حجم هر تصویر باید کمتر از ۱۵ و مجموع تصاویر کمتر از ۳۰ مگابایت باشد')

    try:
        from PIL import Image, ImageOps
        prepared = []
        for item in images:
            item.seek(0)
            with Image.open(item) as source:
                source.verify()
            item.seek(0)
            with Image.open(item) as source:
                image = ImageOps.exif_transpose(source).convert('RGB')
                image.thumbnail((2480, 3508), Image.Resampling.LANCZOS)
                prepared.append(image.copy())
        if len(prepared) == 1:
            output = BytesIO()
            prepared[0].save(output, format='JPEG', quality=88, optimize=True)
            prepared[0].close()
            content = ContentFile(output.getvalue(), name=f'{number}.jpg')
            if content.size > MAX_FILE_BYTES:
                return None, _error('تصویر بیش از ۱۵ مگابایت است؛ تصویر را کم‌حجم‌تر کنید')
            return ('image', content), None
        output = BytesIO()
        prepared[0].save(output, format='PDF', save_all=True, append_images=prepared[1:], resolution=150.0, quality=82)
        for image in prepared:
            image.close()
        content = ContentFile(output.getvalue(), name=f'{number}.pdf')
        if content.size > MAX_FILE_BYTES:
            return None, _error('PDF حاصل از تصاویر بیش از ۱۵ مگابایت است؛ تصاویر را کم‌حجم‌تر کنید یا PDF آماده انتخاب کنید')
        return ('pdf', content), None
    except Exception:
        return None, _error('فایل تصویر قابل‌خواندن نیست؛ فقط عکس JPG، PNG یا WEBP معتبر بفرستید')


def _can_upload_any(user):
    return getattr(user, 'role', '') in UPLOAD_ROLES


def _owns_record(user, record):
    if record.user_id and record.user_id == user.pk:
        return True
    own_code = str(getattr(user, 'national_code', '') or '').strip()
    return bool(own_code and own_code == str(record.national_code or '').strip())


def _replace_contract_file(contract, field, upload):
    old_names = [getattr(contract, name).name for name in ('image', 'pdf') if getattr(contract, name)]
    other = 'image' if field == 'pdf' else 'pdf'
    setattr(contract, other, None)
    setattr(contract, field, upload)
    contract.signed = True
    if not contract.signed_at:
        from django.utils import timezone
        contract.signed_at = timezone.now()
    contract.save()
    for name in old_names:
        if name not in {contract.image.name if contract.image else '', contract.pdf.name if contract.pdf else ''}:
            contract.image.storage.delete(name)


class MobileStaffContractUploadView(APIView):
    """آپلود نسخهٔ امضاشدهٔ قرارداد استاد/کارمند با شمارهٔ قرارداد."""
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        if not _can_upload_any(request.user):
            return _error('دسترسی بارگذاری برای این نقش فعال نیست', status.HTTP_403_FORBIDDEN)
        kind = str(request.data.get('kind') or '').strip()
        number = str(request.data.get('number') or '').strip()
        if kind not in KINDS or not number:
            return _error('نوع قرارداد و شمارهٔ آن را وارد کنید')
        contract = StaffContract.objects.filter(kind=kind, number=number).first()
        if not contract:
            return _error('قراردادی با این نوع و شماره در بایگانی پیدا نشد؛ ابتدا قرارداد را در پنل ثبت کنید', status.HTTP_404_NOT_FOUND)
        if request.user.role == 'employee' and (kind != 'employee' or not _owns_record(request.user, contract)):
            return _error('کارمند فقط می‌تواند قرارداد ثبت‌شدهٔ خودش را بارگذاری کند', status.HTTP_403_FORBIDDEN)
        prepared, error = _prepare_upload(request, number)
        if error:
            return error
        field, upload = prepared
        try:
            _replace_contract_file(contract, field, upload)
        except Exception:
            return _error('ذخیرهٔ فایل قرارداد انجام نشد؛ لطفاً فایل معتبر و کم‌حجم‌تری انتخاب کنید')
        return Response({'ok': True, 'kind': kind, 'number': contract.number, 'person_name': contract.person_name,
                         'file_type': 'pdf' if field == 'pdf' else 'image', 'message': 'فایل قرارداد در بایگانی ذخیره شد'})


class MobileSettlementUploadView(APIView):
    """آپلود نسخهٔ امضاشدهٔ تسویه با شمارهٔ قرارداد (و اگر قرارداد نداشت، با شمارهٔ تسویه)؛ آخرین تسویهٔ متناظر هدف قرار می‌گیرد."""
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        if not _can_upload_any(request.user):
            return _error('دسترسی بارگذاری برای این نقش فعال نیست', status.HTTP_403_FORBIDDEN)
        kind = str(request.data.get('kind') or '').strip()
        number = str(request.data.get('number') or '').strip()
        if kind not in KINDS or not number:
            return _error('نوع تسویه و شمارهٔ قرارداد را وارد کنید')
        contract = StaffContract.objects.filter(kind=kind, number=number).first()
        query = SettlementRecord.objects.filter(kind=kind).filter(
            Q(contract_number=number) | (Q(contract_id_ref=contract.pk) if contract else Q(pk__in=[]))
        ).order_by('-created_at', '-id')
        record = query.first()
        if not record:
            # فرد قرارداد ثبت‌شده ندارد: همان عدد به‌عنوان «شمارهٔ تسویه» جست‌وجو می‌شود
            record = SettlementRecord.objects.filter(kind=kind, number=number).order_by('-created_at', '-id').first()
        if not record:
            return _error('تسویه‌ای با این شمارهٔ قرارداد یا شمارهٔ تسویه در بایگانی پیدا نشد؛ ابتدا فرم تسویه را در پنل ثبت کنید', status.HTTP_404_NOT_FOUND)
        if request.user.role == 'employee' and (kind != 'employee' or not _owns_record(request.user, record)):
            return _error('کارمند فقط می‌تواند تسویهٔ ثبت‌شدهٔ خودش را بارگذاری کند', status.HTTP_403_FORBIDDEN)
        prepared, error = _prepare_upload(request, record.number)
        if error:
            return error
        _field, upload = prepared
        old_name = record.signed_file.name if record.signed_file else ''
        try:
            record.signed_file = upload
            record.signed_uploaded_at = timezone.now()
            record.save()
        except Exception:
            return _error('ذخیرهٔ فایل تسویه انجام نشد؛ لطفاً فایل معتبر و کم‌حجم‌تری انتخاب کنید')
        if old_name and old_name != record.signed_file.name:
            record.signed_file.storage.delete(old_name)
        return Response({'ok': True, 'kind': kind, 'number': record.number, 'contract_number': number,
                         'person_name': record.person_name, 'file_type': 'pdf' if upload.name.lower().endswith('.pdf') else 'image',
                         'message': 'فایل تسویه در بایگانی ذخیره شد'})
