"""توضیحات الزامی هنگام ثبت نتیجهٔ پیگیری (قابل روشن/خاموش برای هر کار از تنظیمات ددلاین)."""
import json
import re

from django.http import JsonResponse
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication

from .models import CallNote, FollowupNoteRequirement, NewLead

DEFAULT_REQUIRED = {'unregistered', 'debtors'}


def setting(followup_type):
    row = FollowupNoteRequirement.objects.filter(followup_type=followup_type).first()
    if not row:
        return {'required': followup_type in DEFAULT_REQUIRED, 'required_admin': False, 'user_overrides': {}}
    return {'required': row.required, 'required_admin': row.required_admin, 'user_overrides': row.user_overrides or {}}


def is_required(followup_type, user):
    value = setting(followup_type)
    override = value['user_overrides'].get(str(user.pk))
    if override is not None:
        return bool(override)
    return value['required'] and (user.role != 'admin' or value['required_admin'])


def _lead_type(pk):
    lead = NewLead.objects.filter(pk=pk).only('lt_listed_at').first()
    return 'level-test-unregistered' if lead and lead.lt_listed_at else 'waiting-list'


def _no_answer_text(body):
    note = str(body.get('note') or '')
    return any(w in note for w in ('جواب نداد', 'پاسخگو نبود', 'جوابگو نبود'))


def detect(path, body):
    """نوع کاری که این درخواست نتیجهٔ تماسش را ثبت می‌کند؛ «پاسخگو نبود» توضیح نمی‌خواهد."""
    def m(pattern):
        return re.search(r'/api/' + pattern + r'$', path)

    if m(r'leads/unregistered-students/\d+/followup/'):
        return None if _no_answer_text(body) else 'unregistered'
    if m(r'leads/debtors/\d+/followup/'):
        return None if _no_answer_text(body) else 'debtors'
    found = m(r'leads/new-leads/(\d+)/(?:followup[12]?|cancel)/')
    if found:
        return _lead_type(found[1])
    if m(r'leads/level-test-followups/') and body.get('action') in ('contacted', 'not_coming'):
        return 'level-test-unregistered'
    if m(r'leads/dropout-students/\d+/followup/') and not _no_answer_text(body):
        return 'consecutive-dropouts'
    if m(r'class-management/dropout-extract/followups/') and any(
            (i.get('contacted') or i.get('not_coming')) and not i.get('no_answer') for i in body.get('items') or []):
        return 'consecutive-dropouts'
    if m(r'class-management/surveys/\d+/responses/') and (
            body.get('completed') or (body.get('record_call') and body.get('call_status') != 'no_answer')):
        return 'class-survey'
    if m(r'class-management/missed-exams/') and body.get('action') == 'call' and not body.get('no_answer'):
        return 'missed-exam'
    if m(r'class-management/weak-students/\d+/parent-call/') and not body.get('no_answer'):
        return 'weak-students'
    if m(r'class-management/graduated-students/') and body.get('action') == 'save':
        return 'graduate-information'
    return None


def box_note(path, body):
    """توضیحی که کارمند در کادرِ خودِ ردیف نوشته و همراه همین درخواست آمده است."""
    if path.endswith('/class-management/dropout-extract/followups/'):
        notes = [str(i.get('note') or '').strip() for i in body.get('items') or []
                 if isinstance(i, dict) and (i.get('contacted') or i.get('not_coming'))]
        return ' / '.join(notes) if notes and all(notes) else ''
    return ''


class NoteRequiredMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in ('POST', 'PATCH') or not (request.content_type or '').endswith('json'):
            return self.get_response(request)
        try:
            body = json.loads(request.body or b'{}')
            followup_type = detect(request.path, body) if isinstance(body, dict) else None
            auth = JWTAuthentication().authenticate(request) if followup_type else None
        except Exception:  # خطای ورودی/توکن را خود ویو گزارش می‌کند
            return self.get_response(request)
        if not auth:
            return self.get_response(request)
        user = auth[0]
        note = str(request.GET.get('call_note') or '').strip() or box_note(request.path, body)
        if not note and is_required(followup_type, user):
            return JsonResponse({'code': 'note_required', 'error': 'توضیحات این کار الزامی است.'}, status=400)
        response = self.get_response(request)
        if note and response.status_code < 400:
            CallNote.objects.create(followup_type=followup_type, user=user, note=note[:500])
        return response


class FollowupNoteSettingView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        followup_type = str(request.query_params.get('type') or '')
        # mine = آیا برای همین کاربر الزامی است
        return Response({**setting(followup_type), 'mine': is_required(followup_type, request.user)})

    def post(self, request):
        if request.user.role != 'admin':
            return Response({'error': 'فقط مدیر'}, status=403)
        followup_type = str(request.data.get('type') or '')[:40]
        value = {**setting(followup_type), **{k: bool(request.data[k]) for k in ('required', 'required_admin') if k in request.data}}
        if isinstance(request.data.get('user_overrides'), dict):
            value['user_overrides'] = {str(k): bool(v) for k, v in request.data['user_overrides'].items() if v is not None}
        FollowupNoteRequirement.objects.update_or_create(followup_type=followup_type, defaults=value)
        return Response(value)
