from django.utils.dateparse import parse_datetime
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.utils import timezone
from django.db import transaction
from core.background import run_in_background
from django.db.models import Q, Count, Sum, OuterRef, Subquery
from .models import NewLead, NewLeadFollowup, UnregisteredStudent, UnregisteredStudentFollowup, DropoutFollowup, Debtor, DebtorFollowup, DiscountedPerson, build_identity_key, build_person_key, get_current_term
from .serializers import (
    NewLeadSerializer,
    UnregisteredStudentSerializer,
    DebtorSerializer,
    DiscountedPersonSerializer,
)
from accounts.menu_permissions import can_edit_menu
from level_tests.models import LevelTest, StandardLevel
from class_management.teacher_status import teacher_display as _teacher_display


def duplicate_warning(queryset, identity_key, term):
    if not term or not identity_key:
        return None
    same = queryset.filter(term=term, identity_key=identity_key).first()
    if same:
        return {'error': 'این شخص در ترم انتخاب‌شده قبلاً ثبت شده است و ثبت تکراری مجاز نیست.', 'duplicate_in_term': True, 'existing_record_id': same.id, 'existing_term': getattr(same.term, 'title', None)}
    history = queryset.filter(identity_key=identity_key).exclude(term=term).select_related('term').order_by('-created_at')
    if history.exists():
        return {'warning': 'این شخص در ترم دیگری سابقه دارد. آیا می‌خواهید برای ترم فعلی هم ثبت شود؟', 'existing_in_other_terms': True, 'history': [{'id': row.id, 'term': getattr(row.term, 'title', None)} for row in history[:10]]}
    return None


# ---------------------------------------------------------------------------
# لیست انتظار ورودی‌های جدید — فقط مدیر
# ---------------------------------------------------------------------------

ARCHIVE_KEEP_DAYS = 5


def purge_old_archives():
    """سوابق حل‌شده برای بایگانی بر اساس ترم نگهداری می‌شوند و اینجا سخت‌حذف نمی‌شوند."""
    return None


def _delete_followup_notices(label, employee_ids):
    from notifications.followup_tasks import delete_followup_notices
    return delete_followup_notices(label, employee_ids)



_FA_DIGITS = str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')


def _lead_digits(value):
    return ''.join(ch for ch in str(value or '').translate(_FA_DIGITS) if ch.isdigit())


def _lead_name(first, last):
    text = f'{first or ""} {last or ""}'.replace('ي', 'ی').replace('ك', 'ک')
    return ''.join(text.replace('\u200c', '').split()).lower()


def _find_lead_student_loosely(lead):
    """
    پروندهٔ دانش‌آموزِ متناظر سرنخ را با تطبیق منعطف پیدا می‌کند (فقط خواندنی):
    کد ملی (ارقام فارسی/انگلیسی) ← شماره همراه (۱۰ رقم آخر، همراه/دوم؛ با ترجیح نام یکسان) ← نام کامل یکتا.
    """
    from accounts.models import User
    students = User.objects.filter(role='student')
    name = _lead_name(lead.first_name, lead.last_name)
    code = _lead_digits(lead.national_code)
    if len(code) >= 8:
        found = students.filter(national_code__in={code, code.lstrip('0'), code.zfill(10)}).first()
        if found:
            return found
    phone = _lead_digits(lead.phone)[-10:]
    if len(phone) == 10:
        candidates = list(students.filter(Q(phone__endswith=phone) | Q(phone2__endswith=phone))[:10])
        if candidates:
            same = [c for c in candidates if _lead_name(c.first_name, c.last_name) == name]
            return (same or candidates)[0]
    if name:
        same = [c for c in students.filter(first_name=lead.first_name, last_name=lead.last_name)[:2]]
        if len(same) == 1:
            return same[0]
        loose = [c for c in students.filter(last_name=lead.last_name)[:200] if _lead_name(c.first_name, c.last_name) == name]
        if len(loose) == 1:
            return loose[0]
    return None


def _registered_class_map(leads):
    """
    کلاس مقصدِ افرادِ «ثبت‌نام شد» لیست انتظار (از هر راهی: ثبت در کلاس، ثبت‌نام مستقیم، اپ، ...):
    دانش‌آموزِ متناظر سرنخ پیدا می‌شود و ثبت‌نام قطعیِ او خوانده می‌شود؛ اولویت با ترمِ سرنخ،
    بعد ترم‌های بعدی (پیش‌ثبت‌نام)، و در نهایت آخرین ثبت‌نام قطعی او.
    خروجی: {lead_id: {number, level, day, time_slot, teacher}} یا اگر پیدا نشد {'missing': دلیل}.
    """
    import logging
    from class_management.models import ClassSlotEnrollment
    result = {}
    for lead in leads:
        try:
            student = None
            try:
                student = _find_lead_student_loosely(lead)
            except Exception as exc:  # تطبیق منعطف نباید مانع تطبیق ساده شود
                logging.getLogger(__name__).warning('lead student lookup failed for %s: %s', lead.id, exc)
            if not student:
                try:
                    student = _new_lead_student(lead, create=False)
                except Exception as exc:
                    logging.getLogger(__name__).warning('lead student fallback failed for %s: %s', lead.id, exc)
            if not student:
                result[lead.id] = {'missing': 'پرونده دانش‌آموزی با این کد ملی/شماره/نام پیدا نشد'}
                continue
            rows = list(ClassSlotEnrollment.objects.filter(student=student).select_related('class_slot', 'class_slot__term')
                        .exclude(is_carryover=True, carryover_confirmed=False).order_by('-id')[:30])
            if not rows:
                result[lead.id] = {'missing': 'برای این فرد ثبت‌نام قطعی در هیچ کلاسی ثبت نشده است'}
                continue
            lead_term = lead.term
            chosen = next((r for r in rows if lead_term and r.class_slot.term_id == lead_term.id), None)
            if chosen is None and lead_term:
                later = [r for r in rows if r.class_slot.term and (r.class_slot.term.year, r.class_slot.term.term_number) >= (lead_term.year, lead_term.term_number)]
                chosen = later[-1] if later else None
            if chosen is None:
                chosen = rows[0]
            slot = chosen.class_slot
            slot_term = slot.term
            result[lead.id] = {
                'class_slot': slot.id, 'number': slot.number, 'level': slot.assigned_level or '',
                'day': slot.get_day_type_display() if slot.day_type else '',
                'time_slot': slot.time_slot or '', 'teacher': _teacher_display(slot),
                'term_title': slot_term.title if slot_term else '',
            }
        except Exception as exc:
            logging.getLogger(__name__).exception('registered class lookup failed for lead %s', lead.id)
            result[lead.id] = {'missing': f'خطای محاسبه: {type(exc).__name__}: {exc}'}
    return result


class NewLeadTermStatsView(APIView):
    """GET: آمار ورودی‌های لیست انتظار به تفکیک ترم — کل ورودی، ثبت‌نام‌شده، در انتظار، کنسل، بیعانه‌دار و جمع بیعانه."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not can_edit_menu(request.user, "new-leads"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from class_management.models import Term
        rows = list(NewLead.objects.order_by().values('term_id').annotate(
            total=Count('id'),
            registered=Count('id', filter=Q(status=NewLead.Status.REGISTERED)),
            pending=Count('id', filter=Q(status=NewLead.Status.PENDING)),
            cancelled=Count('id', filter=Q(status=NewLead.Status.CANCELLED)),
            with_deposit=Count('id', filter=Q(deposit_amount__gt=0)),
            deposit_sum=Sum('deposit_amount', filter=Q(deposit_amount__gt=0)),
        ))
        terms = {t.id: t for t in Term.objects.filter(id__in=[r['term_id'] for r in rows if r['term_id']])}
        out = []
        for r in rows:
            term = terms.get(r['term_id'])
            out.append({
                'term_id': r['term_id'], 'term_title': term.title if term else 'بدون ترم',
                '_sort': (term.year * 100 + term.term_number) if term else -1,
                'total': r['total'], 'registered': r['registered'], 'pending': r['pending'], 'cancelled': r['cancelled'],
                'with_deposit': r['with_deposit'], 'deposit_sum': r['deposit_sum'] or 0,
                'registered_percent': round(r['registered'] * 100 / r['total'], 1) if r['total'] else 0,
            })
        out.sort(key=lambda x: -x['_sort'])
        for x in out:
            x.pop('_sort')
        return Response(out)


class NewLeadListView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = NewLeadSerializer

    def get_queryset(self):
        if not can_edit_menu(self.request.user, "new-leads"):
            return NewLead.objects.none()
        if self.request.method == 'GET':
            from .level_test_followup import sync_level_test_leads
            run_in_background('level-test-sync', sync_level_test_leads)
        qs = NewLead.objects.all().select_related('assigned_to', 'term', 'level_test').prefetch_related('followups__followed_up_by')
        if self.request.method == 'GET':
            # تعیین‌سطح‌شده‌ای که ثبت‌نام کرده از فهرست و آمار حذف می‌شود
            qs = qs.exclude(lt_listed_at__isnull=False, status=NewLead.Status.REGISTERED)
        term_id = self.request.query_params.get('term_id')
        if term_id:
            return qs.filter(term_id=term_id)
        return qs

    def get_serializer_context(self):
        """
        همه‌ی آزمون‌های تعیین‌سطح را یک‌بار می‌خوانیم و بر اساس کد ملی/موبایلِ نرمال‌شده
        (ارقام فارسی/عربی، صفر ابتدایی، پیش‌شماره ۹۸) نگاشت می‌کنیم، تا سریالایزر برای
        هر سرنخ به‌جای یک کوئری جداگانه، فقط از این دیکشنری در حافظه استفاده کند
        (جلوگیری از N+1 روی لیست ورودی‌های جدید).
        """
        context = super().get_serializer_context()
        from level_tests.models import LevelTest
        from .models import normalize_national_code, normalize_phone
        by_national, by_phone = {}, {}
        for t in LevelTest.objects.all().order_by('id'):
            national = normalize_national_code(t.national_code)
            phone = normalize_phone(t.phone)
            if national:
                by_national.setdefault(national, []).append(t)
            if phone:
                by_phone.setdefault(phone, []).append(t)
        context['level_test_by_national'] = by_national
        context['level_test_by_phone'] = by_phone
        if self.request.method == 'GET':
            try:
                from .services import auto_register_waiting_leads
                run_in_background('auto-register', auto_register_waiting_leads)  # ثبت‌نام‌شده‌ها (از هر راهی) خودکار از لیست انتظار خارج می‌شوند
            except Exception:
                import logging
                logging.getLogger(__name__).exception('auto register waiting leads failed')
            context['registered_class_map'] = _registered_class_map(self.get_queryset().filter(status=NewLead.Status.REGISTERED))
            try:
                from .class_match import build_slot_pool, sync_class_match_task
                context['class_match_pool'] = build_slot_pool()
                sync_class_match_task()  # هر بار که لیست باز می‌شود، «کار امروز» هم به‌روز می‌شود
            except Exception:
                import logging
                logging.getLogger(__name__).exception('class match failed')
        return context

    def create(self, request, *args, **kwargs):
        from accounts.services import sync_student_from_lead
        if not can_edit_menu(request.user, "new-leads"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        data = request.data.copy()
        confirmed = str(data.pop('confirm_new_term', '')).lower() in ('1', 'true', 'yes')
        term = data.get('term') or get_current_term()
        data['term'] = getattr(term, 'pk', term) if term else None
        identity = build_identity_key(data.get('national_code'), data.get('phone'), data.get('first_name'), data.get('last_name'))
        warning = duplicate_warning(NewLead.objects, identity, term)
        if warning and warning.get('duplicate_in_term'):
            return Response(warning, status=status.HTTP_409_CONFLICT)
        if warning and warning.get('existing_in_other_terms') and not confirmed:
            return Response(warning, status=status.HTTP_409_CONFLICT)
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        lead = serializer.save(created_by=request.user, term=term)
        sync_student_from_lead(
            first_name=lead.first_name, last_name=lead.last_name,
            phone=lead.phone, national_code=lead.national_code,
        )
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class NewLeadDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = NewLeadSerializer
    queryset = NewLead.objects.all()

    def _forbidden_if_not_admin(self, request):
        return not can_edit_menu(request.user, "new-leads")

    def update(self, request, *args, **kwargs):
        if self._forbidden_if_not_admin(request):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        instance = self.get_object()
        previous_employee_id = instance.assigned_to_id
        response = super().update(request, *args, **kwargs)
        if response.status_code < 400 and previous_employee_id and request.data.get('assigned_to') in (None, '', 0, '0'):
            _delete_followup_notices('لیست انتظار', [previous_employee_id])
        return response

    def destroy(self, request, *args, **kwargs):
        if self._forbidden_if_not_admin(request):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        return super().destroy(request, *args, **kwargs)


class NewLeadActionView(APIView):
    """POST: یکی از اکشن‌های followup (نامحدود) / register / cancel / flag_level_test / unflag_level_test روی یک سرنخ"""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk, action):
        if not can_edit_menu(request.user, "new-leads"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            lead = NewLead.objects.get(pk=pk)
        except NewLead.DoesNotExist:
            return Response({'error': 'مورد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)

        now = timezone.now()
        if action == 'followup':
            # ثبت پیگیری جدید، نتیجهٔ قبلی «پاسخگو نبود» را منقضی می‌کند.
            NewLeadFollowup.objects.create(lead=lead, followed_up_by=request.user)
            if lead.no_response:
                lead.no_response = False
                lead.save(update_fields=['no_response'])
            lead.refresh_from_db()
            return Response(NewLeadSerializer(lead).data)
        if action == 'followup1':
            lead.followup1_at = now
            lead.followup1_by = request.user
            lead.no_response = False
        elif action == 'followup2':
            lead.followup2_at = now
            lead.followup2_by = request.user
            lead.no_response = False
        elif action == 'no_answer':
            # هر تلاشِ بی‌پاسخ یک تماسِ جداگانه است (برخلاف کلیدِ قدیمیِ «پاسخگو نبود»)
            NewLeadFollowup.objects.create(lead=lead, followed_up_by=request.user, answered=False)
            lead.no_response = True
        elif action == 'toggle_no_response':
            lead.no_response = not lead.no_response
            # نتیجهٔ آخرین تماس هم ثبت شود تا «پاسخگو نبود» در گزارش جذب حساب نشود
            last = lead.followups.order_by('-followed_up_at').first()
            if last:
                last.answered = not lead.no_response
                last.save(update_fields=['answered'])
            elif lead.no_response:
                NewLeadFollowup.objects.create(lead=lead, followed_up_by=request.user, answered=False)
        elif action == 'register':
            lead.status = NewLead.Status.REGISTERED
            lead.registered_at = now
            lead.no_response = False
        elif action == 'cancel':
            lead.status = NewLead.Status.CANCELLED
            lead.cancelled_at = now
        elif action == 'flag_level_test':
            from level_tests.models import LevelTest
            from .models import normalize_national_code, normalize_phone
            from django.utils.dateparse import parse_datetime

            # تاریخ/ساعتِ تیک را کاربر دستی وارد می‌کند (نه لزوماً همین لحظه)؛ اگر نفرستد یا
            # نامعتبر باشد، به لحظه‌ی فعلی برمی‌گردیم.
            marked_at = now
            raw_marked_at = request.data.get('marked_at')
            if raw_marked_at:
                parsed = parse_datetime(raw_marked_at)
                if parsed is not None:
                    if timezone.is_naive(parsed):
                        parsed = timezone.make_aware(parsed)
                    marked_at = parsed
            lead.needs_level_test = True
            lead.needs_level_test_marked_at = marked_at
            if not lead.level_test:
                try:
                    test = LevelTest.objects.create(
                        first_name=lead.first_name, last_name=lead.last_name, father_name=lead.father_name,
                        birth_date=lead.birth_date,
                        # نرمال‌سازی و کوتاه‌کردن به حداکثر طول فیلدهای LevelTest تا با کد ملی/موبایلِ
                        # دارای فاصله یا خط تیره یا رقم فارسی، خطای «مقدار طولانی‌تر از فیلد» رخ ندهد.
                        national_code=normalize_national_code(lead.national_code)[:10],
                        phone=normalize_phone(lead.phone)[:11],
                        created_by=request.user,
                    )
                    # created_at با auto_now_add پر می‌شود و مستقیم قابل ست‌کردن نیست؛ برای اینکه صفِ
                    # تعیین سطح بر اساس همان تاریخ/ساعتِ دستیِ انتخاب‌شده مرتب شود (نه لحظه‌ی کلیک)،
                    # با یک UPDATE جداگانه (که auto_now_add را دور می‌زند) اصلاحش می‌کنیم.
                    LevelTest.objects.filter(pk=test.pk).update(created_at=marked_at)
                    test.created_at = marked_at
                    lead.level_test = test
                except Exception as exc:
                    return Response({'error': f'ساخت آزمون تعیین‌سطح ناموفق بود: {exc}'}, status=status.HTTP_400_BAD_REQUEST)
        elif action == 'schedule_level_test':
            # «ثبت و تعیین سطح»: فقط تایم گرفته می‌شود و آزمون به همین سرنخ وصل می‌شود
            from django.db import transaction
            from django.utils.dateparse import parse_date, parse_datetime
            from level_tests.models import LevelTest, LevelTestPriceSetting
            from level_tests.serializers import _ensure_slot_free
            from class_management.disciplinary import disciplinary_guard, pseudo_person
            from .models import normalize_national_code, normalize_phone
            if not can_edit_menu(request.user, 'level-tests'):
                return Response({'error': 'دسترسی ثبت تعیین سطح ندارید'}, status=status.HTTP_403_FORBIDDEN)
            test_date = parse_datetime(str(request.data.get('test_date') or ''))
            if not test_date:
                return Response({'error': 'تایم تعیین سطح را انتخاب کنید'}, status=status.HTTP_400_BAD_REQUEST)
            if timezone.is_naive(test_date):
                test_date = timezone.make_aware(test_date)
            warning = disciplinary_guard(request, [pseudo_person(lead.first_name, lead.last_name, lead.national_code, lead.phone)],
                                         skip_disciplinary=True, title='هشدار هنگام ثبت درخواست تعیین سطح')
            if warning:
                return warning
            test = lead.level_test if lead.level_test and lead.level_test.status == LevelTest.Status.PENDING else None
            force = str(request.data.get('force_time_override', '')).lower() in ('1', 'true', 'yes')
            _ensure_slot_free({'test_date': test_date}, test, force=force)
            birth_date = parse_date(str(request.data.get('birth_date') or '')) or lead.birth_date
            father_name = str(request.data.get('father_name') or lead.father_name or '')[:150]
            gender = str(request.data.get('gender') or lead.gender or '')[:10]
            setting = LevelTestPriceSetting.objects.order_by('-updated_at').first()
            price = str(request.data.get('price') or '')
            with transaction.atomic():
                if not test:
                    test = LevelTest(
                        first_name=lead.first_name, last_name=lead.last_name, created_by=request.user,
                        national_code=normalize_national_code(lead.national_code or request.data.get('national_code'))[:10],
                        phone=normalize_phone(lead.phone)[:11],
                        price=int(price) if price.isdigit() else (setting.price if setting else 0),
                        payment_status='paid' if request.data.get('payment_status') == 'paid' else 'unpaid',
                    )
                test.father_name, test.birth_date, test.gender, test.test_date = father_name, birth_date, gender, test_date
                test.save()
                lead.level_test = test
                lead.needs_level_test = True
                lead.needs_level_test_marked_at = now
                lead.father_name, lead.birth_date, lead.gender = father_name, birth_date, gender
                lead.save()
            lead.refresh_from_db()
            return Response(NewLeadSerializer(lead).data)
        elif action == 'unflag_level_test':
            from level_tests.models import LevelTest
            # اگر آزمونی که خودکار ساخته شده هنوز دست‌نخورده و در انتظار است، پاکش می‌کنیم؛
            # اگر مدیر آموزش رویش کار کرده (تکمیل شده)، برای جلوگیری از گم‌شدن نتیجه فقط لینکش را نگه می‌داریم.
            if lead.level_test and lead.level_test.status == LevelTest.Status.PENDING and not lead.level_test.self_requested:
                lead.level_test.delete()
                lead.level_test = None
            lead.needs_level_test = False
            lead.needs_level_test_marked_at = None
        elif action == 'deposit':
            amount = request.data.get('amount')
            if amount in (None, ''):
                return Response({'error': 'مبلغ بیعانه را وارد کنید'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                lead.deposit_amount = int(amount)
            except (TypeError, ValueError):
                return Response({'error': 'مبلغ بیعانه نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
            lead.deposit_paid_at = now
        else:
            return Response({'error': 'اکشن نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        lead.save()
        return Response(NewLeadSerializer(lead).data)


# ---------------------------------------------------------------------------
# زبان‌آموزان ثبت‌نام‌نشده — ثبت توسط استاد، پیگیری فقط توسط مدیر
# ---------------------------------------------------------------------------

class UnregisteredStudentListView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = UnregisteredStudentSerializer

    def get_queryset(self):
        if not can_edit_menu(self.request.user, "followups"):
            return UnregisteredStudent.objects.none()
        purge_old_archives()
        qs = UnregisteredStudent.objects.exclude(followup_category=UnregisteredStudent.FollowupCategory.WAITING).all().select_related('term', 'assigned_to', 'submitted_by', 'reported_slot', 'dropout_from_term', 'misplaced_from_slot').prefetch_related('followups__followed_up_by').order_by('created_at', 'id')
        term_id = self.request.query_params.get('term_id')
        if term_id:
            from class_management.models import Term
            from django.db.models import Q
            if not str(term_id).isdigit():
                return qs.none()
            try:
                term = Term.objects.get(pk=int(term_id))
            except (Term.DoesNotExist, ValueError, TypeError):
                return qs.none()
            if str(self.request.query_params.get('archive') or '').lower() not in ('1', 'true', 'yes'):
                from .models import reconcile_unregistered_for_term
                reconcile_unregistered_for_term(term.pk)
            if str(self.request.query_params.get('archive') or '').lower() in ('1', 'true', 'yes'):
                qs = qs.filter(term_id=term_id)
            else:
                # جدول بالای پیگیری با شروع تاریخی ترم جدید باید کاملاً خالی از
                # رکوردهای ترم‌های قبل باشد؛ سوابق قبلی فقط از مسیر archive=1
                # و با انتخاب دقیق همان ترم قابل مشاهده‌اند. جدول پایین انتظار
                # endpoint مستقل دارد و از این فیلتر تأثیر نمی‌گیرد.
                from class_management.withdrawals import hidden_codes
                qs = qs.filter(term_id=term_id).exclude(national_code__in=hidden_codes(term.pk))
        return qs

    def create(self, request, *args, **kwargs):
        # انتقال گروهیِ «منتظر ثبت‌نام» روی همین مسیرِ همیشه‌موجود (بدون نیاز به مسیر تازه در urls.py)
        if isinstance(request.data, dict) and request.data.get('bulk_clear_assignments'):
            if not can_edit_menu(request.user, "followups"):
                return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
            ids = request.data.get('ids') or []
            if not isinstance(ids, list) or not ids:
                return Response({'error': 'شناسه‌ای برای حذف ارجاع ارسال نشده است'}, status=status.HTTP_400_BAD_REQUEST)
            rows = UnregisteredStudent.objects.filter(
                pk__in=ids[:5000], status=UnregisteredStudent.Status.TRACKING,
            ).exclude(assigned_to__isnull=True)
            employee_ids = list(rows.values_list('assigned_to_id', flat=True).distinct())
            cleared = rows.update(assigned_to=None)
            _delete_followup_notices('ثبت‌نام‌نکرده‌ها', employee_ids)
            return Response({'cleared': cleared})
        if isinstance(request.data, dict) and (
            request.data.get('bulk_from_waiting')
            or request.data.get('restore_last_waiting')
            or request.data.get('restore_last_waiting_preview')
        ):
            return WaitingTransferView().post(request)
        from accounts.models import User
        from accounts.services import sync_student_from_lead
        from .models import get_current_term
        if request.user.role not in User.TEACHER_LIKE_ROLES and request.user.role not in ('admin', 'office', 'employee') and not can_edit_menu(request.user, 'followups'):
            return Response({'error': 'فقط استاد یا مدیر می‌تواند ثبت کند'}, status=status.HTTP_403_FORBIDDEN)
        data = request.data.copy()
        confirmed = str(data.pop('confirm_new_term', '')).lower() in ('1', 'true', 'yes')
        # سطح خودکار از کلاسی که فرد در آن قرار دارد (نیازی به تایپ سطح نیست)
        class_slot_id = data.pop('class_slot', None)
        if isinstance(class_slot_id, list):
            class_slot_id = class_slot_id[0] if class_slot_id else None
        if class_slot_id not in (None, ''):
            from class_management.models import ClassSlot
            picked_slot = ClassSlot.objects.filter(pk=class_slot_id).first()
            if not picked_slot:
                return Response({'error': 'کلاس انتخاب‌شده پیدا نشد'}, status=status.HTTP_400_BAD_REQUEST)
            data['class_level'] = picked_slot.assigned_level or data.get('class_level') or ''
            # جنسیت خودکار از نوع کلاس (دخترانه/پسرانه)؛ کلاس مختلط = نامشخص
            data['gender'] = {'girls': 'female', 'boys': 'male'}.get(picked_slot.gender, '')
            if not data.get('term') and picked_slot.term_id:
                data['term'] = picked_slot.term_id
        # برای انتقال از «منتظر ثبت‌نام» ممکن است هنوز کلاس/روز مقصد مشخص نشده باشد؛
        # فرد باید بدون خطا وارد پیگیری شود و کلاس بعداً قابل تکمیل باشد.
        if not str(data.get('class_level') or '').strip():
            data['class_level'] = 'نامشخص'
        data['phone'] = str(data.get('phone') or '').strip()
        data['national_code'] = str(data.get('national_code') or '').strip()
        term = data.get('term') or get_current_term()
        if term is not None and not hasattr(term, 'pk'):
            from class_management.models import Term as _Term
            term = _Term.objects.filter(pk=term).first()
        data['term'] = getattr(term, 'pk', term) if term else None
        identity = build_identity_key(data.get('national_code'), data.get('phone'), data.get('first_name'), data.get('last_name'), data.get('class_level'))
        person_prefix = build_person_key(data.get('national_code'), data.get('phone'), data.get('first_name'), data.get('last_name')) + '|level:'
        exact_person = UnregisteredStudent.objects.filter(term=term, identity_key__startswith=person_prefix).order_by('-created_at', '-id')
        waiting_existing = exact_person.filter(
            followup_category=UnregisteredStudent.FollowupCategory.WAITING, status=UnregisteredStudent.Status.TRACKING,
        ).first()
        if waiting_existing and exact_person.count() == 1:
            # فرد در لیست پایین (منتظر ثبت‌نام) است؛ با ثبت دستی به لیست بالا می‌آید و از پایین برداشته می‌شود (یکتایی بین دو جدول)
            before = waiting_existing.category_before_move
            waiting_existing.followup_category = before if before in ('unpaid', 'dropout', 'none') else UnregisteredStudent.FollowupCategory.UNPAID
            waiting_existing.category_before_move = ''
            waiting_existing.move_direction, waiting_existing.moved_at = 'up', timezone.now()
            waiting_existing.save()
            from .followup_sync import mark_moved, pull_from_dropout
            if not pull_from_dropout(waiting_existing, request.user):
                mark_moved(waiting_existing, 'انتقال دستی از لیست پایین به بالا', request.user)
            return Response(self.get_serializer(waiting_existing).data, status=status.HTTP_201_CREATED)
        if exact_person.exists():
            # فردی که قبلاً «کلاً نیامده» گزارش شده بود و حالا در کلاس دیگری ثبت شد: همان ردیف پیگیری به‌روز می‌شود
            _prev = exact_person.first()
            if _prev.attendance_transfer == 'never_came' and _prev.status == UnregisteredStudent.Status.TRACKING and class_slot_id not in (None, ''):
                from .alerts import apply_found_elsewhere
                if apply_found_elsewhere(_prev, picked_slot, request.user):
                    return Response({'message': 'این فرد قبلاً «کلاً نیامده» ثبت شده بود؛ در کلاس جدید پیدا شد و توضیح جابجایی (زرد) ثبت شد', 'found_elsewhere': True, 'id': _prev.id}, status=status.HTTP_200_OK)
            return Response({'error': '⚠ این فرد از قبل در لیست پیگیری (جدول بالا) این ترم هست؛ ثبت دوباره حتی با سطح متفاوت مجاز نیست.', 'duplicate_in_term': True, 'existing_record_id': exact_person.first().id}, status=status.HTTP_409_CONFLICT)

        normalized_level = ' '.join(str(data.get('class_level') or '').split()).casefold()
        # وقتی کد ملی موجود است، identity_key بالا تشخیص تکرار را انجام می‌دهد؛
        # افراد هم‌نام با کد ملی متفاوت افراد جداگانه‌اند و نباید هشدار/توقف بگیرند.
        if not data.get('national_code'):
            same_name = UnregisteredStudent.objects.filter(
                term=term, first_name__iexact=data.get('first_name', ''), last_name__iexact=data.get('last_name', '')
            ).order_by('-created_at', '-id')
            if same_name.exists():
                same_level = same_name.filter(identity_key__endswith=f'|level:{normalized_level}').first()
                if same_level:
                    return Response({'error': 'فردی با همین نام و همین سطح در این ترم قبلاً ثبت شده است.', 'duplicate_in_term': True, 'existing_record_id': same_level.id}, status=status.HTTP_409_CONFLICT)
                if not confirmed:
                    return Response({'warning': 'فردی با نام و نام‌خانوادگی مشابه در این ترم وجود دارد، اما شناسهٔ فرد متفاوت و سطح متفاوت است. آیا ثبت شود؟', 'same_name_different_person': True, 'existing_levels': list(same_name.values_list('class_level', flat=True))}, status=status.HTTP_409_CONFLICT)

        other_term = UnregisteredStudent.objects.filter(identity_key__startswith=person_prefix).exclude(term=term).select_related('term').order_by('-created_at', '-id').first()
        warning = None
        if other_term and not confirmed:
            warning = {
                'warning': 'این شخص در ترم دیگری سابقه دارد. آیا می‌خواهید برای ترم فعلی و سطح جدید هم ثبت شود؟',
                'existing_in_other_terms': True,
                'history': [{'id': other_term.id, 'term': other_term.term.title if other_term.term else None}],
                'same_person_latest_level': UnregisteredStudent.objects.filter(term=term, identity_key__startswith=person_prefix).order_by('-created_at', '-id').values_list('class_level', flat=True).first(),
            }
            return Response(warning, status=status.HTTP_409_CONFLICT)
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        lead = serializer.save(submitted_by=request.user, term=term, **({'reported_slot': picked_slot} if class_slot_id not in (None, '') else {}))
        synced = sync_student_from_lead(
            first_name=lead.first_name, last_name=lead.last_name,
            phone=lead.phone, national_code=lead.national_code,
            language_level=lead.class_level,
        )
        try:
            user_obj = synced[0] if isinstance(synced, (tuple, list)) else synced
            if lead.gender and user_obj is not None and not getattr(user_obj, 'gender', ''):
                user_obj.gender = lead.gender
                user_obj.save(update_fields=['gender'])
        except Exception:
            pass
        return Response(serializer.data, status=status.HTTP_201_CREATED)


def _propagate_not_coming(record):
    """برچسب «فرد کلاً نمی‌آید» روی همهٔ ردیف‌های همان فرد (همان ترم) در جدول ثبت‌نام‌نشده‌ها و بدهکاران یکسان می‌شود."""
    from .services import _same_person
    value = bool(record.not_coming)
    if isinstance(record, UnregisteredStudent):
        prefix = build_person_key(record.national_code, record.phone, record.first_name, record.last_name) + '|level:'
        UnregisteredStudent.objects.filter(term=record.term, identity_key__startswith=prefix).exclude(pk=record.pk).exclude(not_coming=value).update(not_coming=value)
    else:
        for other in UnregisteredStudent.objects.filter(term=record.term).exclude(not_coming=value):
            if _same_person(other, record):
                UnregisteredStudent.objects.filter(pk=other.pk).update(not_coming=value)
    for other in Debtor.objects.filter(term=record.term).exclude(pk=record.pk if isinstance(record, Debtor) else None).exclude(not_coming=value):
        if _same_person(other, record):
            Debtor.objects.filter(pk=other.pk).update(not_coming=value)
    if isinstance(record, UnregisteredStudent):
        from .followup_sync import sync_from_unregistered
        sync_from_unregistered(record, None)


class UnregisteredStudentDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = UnregisteredStudentSerializer
    queryset = UnregisteredStudent.objects.all()

    def update(self, request, *args, **kwargs):
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        if request.data.get('return_to_followup'):
            instance = self.get_object()
            instance.status = UnregisteredStudent.Status.TRACKING
            instance.registered_at = None
            instance.save(update_fields=['status', 'registered_at', 'updated_at'])
            return Response(self.get_serializer(instance).data)
        if request.data.get('contacted') is True or str(request.data.get('contacted', '')).lower() in ('1', 'true', 'yes'):
            return Response({'error': 'ثبت تیک تماس فقط با دکمهٔ «پیگیری» یا «جواب نداد» مجاز است؛ تیک موجود را می‌توانید بردارید.'}, status=status.HTTP_400_BAD_REQUEST)
        if 'in_class' in request.data:
            from .followup_sync import change_text, state_label, sync_from_unregistered
            item = self.get_object()
            item.in_class = str(request.data.get('in_class')).lower() in ('1', 'true', 'yes')
            if item.in_class:
                item.contacted = item.no_answer = item.not_coming = False
            item.last_change_at = timezone.now()
            item.last_change_text = change_text(state_label(False, False, False, True) if item.in_class else 'وضعیت «سر کلاس» برداشته شد', 'ثبت‌نام‌نشده‌ها', request.user)
            item.save(update_fields=['in_class', 'contacted', 'no_answer', 'not_coming', 'last_change_at', 'last_change_text', 'updated_at'])
            _propagate_not_coming(item)
            sync_from_unregistered(item, request.user)
            return Response(self.get_serializer(item).data)
        # برگشت به لیست «منتظر ثبت‌نام» (پایین): تاریخ/ساعت جابه‌جایی ثبت می‌شود
        category_before = self.get_object().followup_category
        going_down = (
            request.data.get('followup_category') == UnregisteredStudent.FollowupCategory.WAITING
            and category_before != UnregisteredStudent.FollowupCategory.WAITING
        )
        response = super().update(request, *args, **kwargs)
        if 'not_coming' in request.data and response.status_code < 300:
            _propagate_not_coming(self.get_object())
        if ('not_coming' in request.data or 'contacted' in request.data) and response.status_code < 300:
            from .followup_sync import sync_from_unregistered
            changed = self.get_object()
            if 'contacted' in request.data and not changed.contacted:
                changed.no_answer = False
            changed.last_change_at, changed.last_change_text = None, ''
            changed.save(update_fields=['no_answer', 'last_change_at', 'last_change_text', 'updated_at'])
            sync_from_unregistered(changed, request.user)
            response.data = self.get_serializer(changed).data
        if going_down and response.status_code < 300:
            # برچسب ردیف همراهش به لیست پایین می‌رود (و با برگشت به بالا دوباره برمی‌گردد)
            UnregisteredStudent.objects.filter(pk=kwargs.get('pk')).update(
                move_direction='down', moved_at=timezone.now(), category_before_move=category_before,
            )
            instance = self.get_object()
            response.data = self.get_serializer(instance).data
        return response

    def destroy(self, request, *args, **kwargs):
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        return super().destroy(request, *args, **kwargs)


class UnregisteredStudentFollowupView(APIView):
    """POST: ثبت یک پیگیری جدید — بدون محدودیت تعداد"""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            student = UnregisteredStudent.objects.get(pk=pk)
        except UnregisteredStudent.DoesNotExist:
            return Response({'error': 'مورد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        UnregisteredStudentFollowup.objects.create(
            student=student, followed_up_by=request.user, note=request.data.get('note', '')
        )
        note = str(request.data.get('note') or '')
        no_answer = any(t in note for t in ('جواب نداد', 'پاسخگو نبود', 'جوابگو نبود'))
        student.contacted, student.no_answer = not no_answer, no_answer
        student.in_class = False
        student.last_change_at, student.last_change_text = None, ''
        student.save(update_fields=['contacted', 'no_answer', 'in_class', 'last_change_at', 'last_change_text', 'updated_at'])
        from .followup_sync import sync_from_unregistered
        sync_from_unregistered(student, request.user, new_try=no_answer)
        return Response(UnregisteredStudentSerializer(student).data, status=status.HTTP_201_CREATED)


def _resolve_unregistered_student(item, create=False):
    from accounts.models import User
    from accounts.services import sync_student_from_lead
    students = User.objects.filter(role='student')
    found = None
    if item.national_code:
        found = students.filter(national_code=item.national_code).first()
    elif item.phone:
        # شمارهٔ همراه ممکن است بین اعضای خانواده مشترک باشد؛ در نبود کد ملی
        # فقط شماره همراهِ همراه با نام کامل و تطبیق یکتا قابل استفاده است.
        same_person = students.filter(
            phone=item.phone, first_name=item.first_name, last_name=item.last_name,
        )
        matches = list(same_person[:2])
        found = matches[0] if len(matches) == 1 else None
    else:
        same_name = list(students.filter(first_name=item.first_name, last_name=item.last_name)[:2])
        found = same_name[0] if len(same_name) == 1 else None
    if not found and create:
        found, _ = sync_student_from_lead(
            first_name=item.first_name, last_name=item.last_name, phone=item.phone,
            national_code=item.national_code, language_level=item.class_level,
        )
    return found


class UnregisteredStudentRegisterOptionsView(APIView):
    """GET: کلاس‌های پیشنهادی برای «ثبت در کلاس» یک فرد ثبت‌نام‌نشده (از جمله ریزشی‌های استخراج‌شده)."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            item = UnregisteredStudent.objects.select_related('term').get(pk=pk)
        except UnregisteredStudent.DoesNotExist:
            return Response({'error': 'مورد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        from class_management.models import Term
        from class_management.carryover import gray_enrollments
        term_param = request.query_params.get('term_id')
        requested_term = Term.objects.filter(pk=term_param).first() if str(term_param or '').isdigit() else None
        # برای موردی که ترمش ثبت شده، همان ترم همواره مبناست؛ حتی اگر فیلتر صفحه
        # به‌دلیل شروع پیش‌ثبت‌نام روی ترم بعد قرار گرفته باشد. query فقط fallback
        # امنی برای رکوردهای قدیمیِ بدون ترم است.
        term = item.term or requested_term or get_current_term()
        term_id = getattr(term, 'pk', None)
        student = _resolve_unregistered_student(item, create=False)
        gray_slot_ids = [row.class_slot_id for row in gray_enrollments(student, term_id)] if (student and term_id) else []
        level, classes = _register_class_options(term_id, student, (getattr(item, 'suggested_level', '') or item.class_level), gray_slot_ids, item.gender)
        return Response({
            'id': item.id, 'student_id': getattr(student, 'id', None),
            'student_name': f'{item.first_name} {item.last_name}', 'level': level,
            'term': term_id, 'term_title': getattr(term, 'title', ''),
            'standard_level': _standard_level(student),
            'debt_amount': getattr(item, 'tuition_price', 0) or 0, 'has_gray_class': bool(gray_slot_ids),
            'classes': classes,
        })


class UnregisteredStudentRegisterView(APIView):
    """
    POST: ثبت‌نام شد — بایگانی می‌شود ولی همیشه قابل ویرایش باقی می‌ماند.
    با class_slot_id (همراه payment_method و tuition_amount): فرد واقعاً در همان کلاس ثبت‌نام قطعی می‌شود.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from django.db import transaction
        with transaction.atomic():
            try:
                student = UnregisteredStudent.objects.select_for_update().get(pk=pk)
            except UnregisteredStudent.DoesNotExist:
                return Response({'error': 'مورد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            slot_id = request.data.get('class_slot_id')
            registered_class = None
            tuition_amount = 0
            if slot_id:
                from class_management.models import ClassSlot, ClassSlotEnrollment
                from class_management.carryover import register_student_in_slot
                try:
                    slot = ClassSlot.objects.select_for_update().get(pk=slot_id)
                except (ClassSlot.DoesNotExist, ValueError, TypeError):
                    return Response({'error': 'کلاس انتخاب‌شده پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
                if student.term_id and slot.term_id != student.term_id:
                    transaction.set_rollback(True)
                    return Response({'error': 'کلاس انتخاب‌شده باید متعلق به همان ترمِ ثبت اطلاعات این فرد باشد.'}, status=status.HTTP_400_BAD_REQUEST)
                real_student = _resolve_unregistered_student(student, create=True)
                if not real_student:
                    return Response({'error': 'ساخت/پیدا کردن پرونده‌ی دانش‌آموز ممکن نشد'}, status=status.HTTP_400_BAD_REQUEST)
                from class_management.disciplinary import disciplinary_guard
                warning = disciplinary_guard(request, [real_student], skip_unregistered=True)
                if warning:
                    transaction.set_rollback(True)
                    return warning
                person_gender = real_student.gender or student.gender
                if not _slot_gender_ok(slot, person_gender):
                    transaction.set_rollback(True)
                    return Response({'error': 'جنسیت این فرد با کلاس انتخاب‌شده (دخترانه/پسرانه) مغایرت دارد؛ ثبت‌نام انجام نشد'}, status=status.HTTP_400_BAD_REQUEST)
                payment_method = str(request.data.get('payment_method') or ClassSlotEnrollment.PaymentMethod.CASH)
                if payment_method not in {v for v, _l in ClassSlotEnrollment.PaymentMethod.choices}:
                    return Response({'error': 'روش پرداخت نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
                try:
                    tuition_amount = max(int(request.data.get('tuition_amount') or 0), 0)
                except (TypeError, ValueError):
                    return Response({'error': 'مبلغ نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
                _enrollment, error = register_student_in_slot(
                    real_student, slot, payment_method=payment_method, tuition_amount=tuition_amount,
                    pos_reference_code=str(request.data.get('pos_reference_code') or '')[:50],
                )
                if error:
                    transaction.set_rollback(True)
                    return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
                registered_class = slot.number
                # پشتیبان صریح در همین مسیر: همهٔ ردیف‌های فعال این هویت در ترم جاری
                # و ترم‌های قبلی را هم‌زمان ببند؛ به اجرای سیگنال وابسته نباشد.
                from .models import auto_mark_unregistered_registered
                auto_mark_unregistered_registered(real_student, term_id=slot.term_id, slot_id=slot.pk)
            student.status = UnregisteredStudent.Status.REGISTERED
            student.registered_at = timezone.now()
            if slot_id and tuition_amount:
                student.tuition_price = tuition_amount  # شهریه‌ی محقق‌شده = مبلغ واقعاً دریافتی
            student.save()
        data = UnregisteredStudentSerializer(student).data
        data['registered_class_number'] = registered_class
        return Response(data)


class StudentStatusRegisterOptionsView(APIView):
    """کلاس‌های مناسب برای دانش‌آموزی که ردیف فعالی در فهرست ثبت‌نام‌نشده‌ها ندارد."""
    permission_classes = [IsAuthenticated]

    def get(self, request, student_id):
        if not can_edit_menu(request.user, 'followups'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from accounts.models import User
        from class_management.models import ClassSlot, Term
        from class_management.carryover import gray_enrollments
        from class_management.views import _compute_level_suggestion, _normalize_level
        from level_tests.models import StandardLevel
        term_param = request.query_params.get('term_id')
        if not str(term_param or '').isdigit():
            return Response({'error': 'انتخاب ترم الزامی است'}, status=status.HTTP_400_BAD_REQUEST)
        term = Term.objects.filter(pk=term_param).first()
        if not term:
            return Response({'error': 'ترم انتخاب‌شده پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        student = User.objects.filter(pk=student_id, role='student').first()
        if not student:
            return Response({'error': 'پروندهٔ دانش‌آموز پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        standard_level = _compute_level_suggestion(student).get('level') or student.language_level or ''
        term_slots = list(ClassSlot.objects.filter(term=term).order_by('number', 'day_type', 'time_slot'))
        levels_by_key = {}
        for slot in term_slots:
            code = str(slot.assigned_level or '').strip()
            if code and _slot_gender_ok(slot, student.gender):
                levels_by_key.setdefault(_normalize_level(code), code)
        available_levels = []
        for standard in StandardLevel.objects.all():
            key = _normalize_level(standard.code)
            if key in levels_by_key:
                available_levels.append({'value': levels_by_key.pop(key), 'label': standard.code})
        available_levels.extend({'value': code, 'label': code} for code in levels_by_key.values())
        requested_level = request.query_params.get('level')
        if requested_level is None:
            selected_level = next((item['value'] for item in available_levels if _normalize_level(item['value']) == _normalize_level(standard_level)), '')
        elif not str(requested_level).strip():
            selected_level = ''
        else:
            selected_level = next((item['value'] for item in available_levels if _normalize_level(item['value']) == _normalize_level(requested_level)), '')
            if not selected_level:
                return Response({'error': 'سطح انتخاب‌شده در ترم انتخابی کلاس ندارد'}, status=status.HTTP_400_BAD_REQUEST)
        gray_slot_ids = [row.class_slot_id for row in gray_enrollments(student, term.id)]
        level, classes = ('', [])
        if selected_level:
            level, classes = _register_class_options(term.id, student, selected_level, gray_slot_ids, student.gender)
            classes = [item for item in classes if _normalize_level(item.get('assigned_level')) == _normalize_level(selected_level)]
        return Response({
            'student_id': student.id, 'student_name': f'{student.first_name} {student.last_name}'.strip(),
            'level': level, 'standard_level': standard_level, 'latest_level': standard_level,
            'available_levels': available_levels, 'selected_level': selected_level,
            'term': term.id, 'term_title': term.title, 'has_gray_class': bool(gray_slot_ids),
            'debt_amount': 0, 'classes': classes,
        })


class StudentStatusRegisterView(APIView):
    """ثبت مستقیم دانش‌آموزِ بدون ردیف پیگیری در کلاس ترم انتخاب‌شده."""
    permission_classes = [IsAuthenticated]

    def post(self, request, student_id):
        if not can_edit_menu(request.user, 'followups'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from django.db import transaction
        from accounts.models import User
        from class_management.models import ClassSlot, ClassSlotEnrollment, Term
        from class_management.carryover import register_student_in_slot
        term_id = request.data.get('term_id')
        slot_id = request.data.get('class_slot_id')
        if not str(term_id or '').isdigit():
            return Response({'error': 'ترم انتخاب‌شده الزامی است'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            tuition_amount = max(int(request.data.get('tuition_amount') or 0), 0)
        except (TypeError, ValueError):
            return Response({'error': 'مبلغ شهریه نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        payment_method = str(request.data.get('payment_method') or ClassSlotEnrollment.PaymentMethod.CASH)
        if payment_method not in {value for value, _label in ClassSlotEnrollment.PaymentMethod.choices}:
            return Response({'error': 'روش پرداخت نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            student = User.objects.select_for_update().filter(pk=student_id, role='student').first()
            if not student:
                return Response({'error': 'پروندهٔ دانش‌آموز پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            if not Term.objects.filter(pk=term_id).exists():
                return Response({'error': 'ترم انتخاب‌شده پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            try:
                slot = ClassSlot.objects.select_for_update().get(pk=slot_id)
            except (ClassSlot.DoesNotExist, TypeError, ValueError):
                return Response({'error': 'کلاس انتخاب‌شده پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            if str(slot.term_id or '') != str(term_id):
                return Response({'error': 'کلاس انتخاب‌شده متعلق به ترم انتخابی نیست'}, status=status.HTTP_400_BAD_REQUEST)
            if not _slot_gender_ok(slot, student.gender):
                return Response({'error': 'جنسیت دانش‌آموز با این کلاس همخوانی ندارد'}, status=status.HTTP_400_BAD_REQUEST)
            existing = ClassSlotEnrollment.objects.filter(student=student, class_slot=slot).first()
            if not existing:
                occupied = ClassSlotEnrollment.objects.filter(class_slot=slot, payment_verified=True).count()
                if occupied >= slot.capacity:
                    return Response({'error': 'ظرفیت کلاس تکمیل است'}, status=status.HTTP_400_BAD_REQUEST)
            from class_management.disciplinary import disciplinary_guard
            warning = disciplinary_guard(request, [student], skip_unregistered=True)
            if warning:
                transaction.set_rollback(True)
                return warning
            _enrollment, register_error = register_student_in_slot(
                student, slot, payment_method=payment_method, tuition_amount=tuition_amount,
                pos_reference_code=str(request.data.get('pos_reference_code') or '')[:50],
            )
            if register_error:
                transaction.set_rollback(True)
                return Response({'error': register_error}, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            'student_id': student.id, 'student_name': f'{student.first_name} {student.last_name}'.strip(),
            'registered_class_number': slot.number, 'term_id': slot.term_id,
        })


def _new_lead_student(lead, create=False):
    """پروندهٔ دانش‌آموزیِ متناظر با سرنخ لیست انتظار (اگر create=True و نبود، ساخته می‌شود)."""
    from types import SimpleNamespace
    proxy = SimpleNamespace(
        national_code=lead.national_code, phone=lead.phone, first_name=lead.first_name,
        last_name=lead.last_name, class_level=lead.requested_level,
    )
    return _resolve_unregistered_student(proxy, create=create)


class NewLeadRegisterOptionsView(APIView):
    """GET: کلاس‌های پیشنهادی (هم‌سطح و هم‌جنسیت با سطح درخواستی) برای «ثبت در کلاس» یک فرد لیست انتظار."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        if not can_edit_menu(request.user, "new-leads"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            lead = NewLead.objects.select_related('term').get(pk=pk)
        except NewLead.DoesNotExist:
            return Response({'error': 'مورد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        from class_management.models import Term
        term_param = request.query_params.get('term_id')
        term = Term.objects.filter(pk=term_param).first() if str(term_param or '').isdigit() else None
        term = term or get_current_term() or lead.term
        term_id = getattr(term, 'pk', None)
        student = _new_lead_student(lead, create=False)
        level, classes = _register_class_options(term_id, student, lead.requested_level, [], lead.gender)
        return Response({
            'id': lead.id, 'student_id': getattr(student, 'id', None),
            'student_name': f'{lead.first_name} {lead.last_name}', 'level': level,
            'term': term_id, 'term_title': getattr(term, 'title', ''), 'classes': classes,
        })


class NewLeadRegisterView(APIView):
    """POST: ثبت قطعی فرد لیست انتظار در یک کلاس (class_slot_id، payment_method، tuition_amount) و علامت‌گذاری «ثبت‌نام شد»."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not can_edit_menu(request.user, "new-leads"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from django.db import transaction
        from class_management.models import ClassSlot, ClassSlotEnrollment
        from class_management.carryover import register_student_in_slot
        from class_management.disciplinary import disciplinary_guard
        with transaction.atomic():
            try:
                lead = NewLead.objects.select_for_update().get(pk=pk)
            except NewLead.DoesNotExist:
                return Response({'error': 'مورد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            try:
                slot = ClassSlot.objects.select_for_update().get(pk=request.data.get('class_slot_id'))
            except (ClassSlot.DoesNotExist, ValueError, TypeError):
                return Response({'error': 'کلاس انتخاب‌شده پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            student = _new_lead_student(lead, create=True)
            if not student:
                return Response({'error': 'ساخت/پیدا کردن پرونده‌ی دانش‌آموز ممکن نشد'}, status=status.HTTP_400_BAD_REQUEST)
            warning = disciplinary_guard(request, [student])
            if warning:
                transaction.set_rollback(True)
                return warning
            if not _slot_gender_ok(slot, student.gender or lead.gender):
                transaction.set_rollback(True)
                return Response({'error': 'جنسیت این فرد با کلاس انتخاب‌شده (دخترانه/پسرانه) مغایرت دارد؛ ثبت‌نام انجام نشد'}, status=status.HTTP_400_BAD_REQUEST)
            payment_method = str(request.data.get('payment_method') or ClassSlotEnrollment.PaymentMethod.CASH)
            if payment_method not in {v for v, _l in ClassSlotEnrollment.PaymentMethod.choices}:
                return Response({'error': 'روش پرداخت نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                tuition_amount = max(int(request.data.get('tuition_amount') or 0), 0)
            except (TypeError, ValueError):
                return Response({'error': 'مبلغ نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
            _enrollment, error = register_student_in_slot(
                student, slot, payment_method=payment_method, tuition_amount=tuition_amount,
                pos_reference_code=str(request.data.get('pos_reference_code') or '')[:50],
            )
            if error:
                transaction.set_rollback(True)
                return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
            lead.status = NewLead.Status.REGISTERED
            lead.registered_at = timezone.now()
            lead.save()
        return Response({'id': lead.id, 'status': lead.status, 'registered_class_number': slot.number})


def _term_scoped_stats_qs(qs, term_id, resolved_status, archive=False):
    """آمار جدول بالایی: فعال فقط همان ترم، آرشیو فقط همان ترم انتخابی."""
    if not term_id:
        return qs
    if not str(term_id).isdigit():
        return qs.none()
    from class_management.models import Term
    term = Term.objects.filter(pk=int(term_id)).first()
    if not term:
        return qs.none()
    if archive:
        return qs.filter(term_id=term.pk)
    return qs.filter(term_id=term.pk)


class UnregisteredStudentStatsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        archive = str(request.query_params.get('archive') or '').lower() in ('1', 'true', 'yes')
        qs = _term_scoped_stats_qs(UnregisteredStudent.objects.all(), request.query_params.get('term_id'), UnregisteredStudent.Status.REGISTERED, archive=archive)
        tracking_all = qs.filter(status=UnregisteredStudent.Status.TRACKING)
        tracking_not_coming = tracking_all.filter(not_coming=True)
        tracking = tracking_all.filter(not_coming=False)
        registered = qs.filter(status=UnregisteredStudent.Status.REGISTERED)
        now_local = timezone.localtime(timezone.now())
        import jdatetime
        from class_management.carryover import _tuition_for_level
        from class_management.models import ClassSlotEnrollment

        level_price = {}  # شهریهٔ ترم هر فرد یک‌بار محاسبه شود

        def potential_price(s):
            # مبلغ ثبت‌شدهٔ واقعی در آمار حفظ می‌شود؛ برای ردیف‌های بدون مبلغ،
            # تعرفهٔ ترم همان فرد از تنظیمات ترم دریافت می‌شود.
            try:
                stored = max(int(s.tuition_price or 0), 0)
                if stored > 0:
                    return stored
            except (TypeError, ValueError):
                pass
            try:
                level = s.latest_level or s.class_level
                term = getattr(s, 'term', None)
                key = (getattr(s, 'term_id', None), level)
                if key not in level_price:
                    level_price[key] = int(_tuition_for_level(level, term) or 0)
                if level_price[key] > 0:
                    return level_price[key]
            except Exception:
                pass
            return int(s.tuition_price or 0)

        def realized_tuition_by_registered_level():
            # فقط افراد یکتای ثبت‌نام‌شده در همین فهرست و enrollment قطعیِ کلاس شمرده می‌شوند؛
            # مبلغ بر اساس تعرفهٔ مصوب سطحِ کلاس است، نه tuition_price پیشنهادیِ سرنخ یا مبلغ پرداختیِ ممکن است تخفیف‌خورده باشد.
            lead_rows = list(registered.only('national_code', 'phone', 'first_name', 'last_name'))
            codes, phone_names, phone_names_without_code, names_without_contact = set(), set(), set(), set()
            for lead in lead_rows:
                code = _lead_digits(lead.national_code)
                phone = _lead_digits(lead.phone)[-10:]
                name = _lead_name(lead.first_name, lead.last_name)
                if code:
                    codes.add(code)
                if phone and name:
                    phone_names.add((phone, name))
                    if not code:
                        phone_names_without_code.add((phone, name))
                elif name and not code:
                    names_without_contact.add(name)

            enrollments = ClassSlotEnrollment.objects.filter(
                student__role='student',
            ).select_related('student', 'class_slot').order_by('-payment_verified', '-created_at')
            selected_term_id = request.query_params.get('term_id')
            if selected_term_id and str(selected_term_id).isdigit():
                enrollments = enrollments.filter(class_slot__term_id=int(selected_term_id))
            enrollments = enrollments.filter(payment_verified=True).exclude(
                is_carryover=True, carryover_confirmed=False,
            )

            seen_students, total = set(), 0
            for enrollment in enrollments.iterator(chunk_size=1000):
                student = enrollment.student
                if student.pk in seen_students:
                    continue
                code = _lead_digits(student.national_code)
                phone = _lead_digits(student.phone)[-10:]
                name = _lead_name(student.first_name, student.last_name)
                matched = bool(code and code in codes)
                if not matched and phone and name:
                    matched = (phone, name) in (phone_names_without_code if code else phone_names)
                if not matched and not code and not phone and name:
                    matched = name in names_without_contact
                if not matched:
                    continue

                seen_students.add(student.pk)
                level = str(enrollment.class_slot.assigned_level or student.latest_level or '').strip()
                term = enrollment.class_slot.term
                key = (getattr(term, 'id', None), level)
                if key not in level_price:
                    try:
                        level_price[key] = max(int(_tuition_for_level(level, term) or 0), 0)
                    except Exception:
                        level_price[key] = 0
                total += level_price[key]
            return len(seen_students), total

        realized_registered_count, realized_registered_tuition = realized_tuition_by_registered_level()

        return Response({
            'total': qs.count(),
            'tracking_count': tracking.count(),
            'not_coming_count': tracking_not_coming.count(),
            'registered_count': realized_registered_count,
            'total_tuition_potential': sum(potential_price(s) for s in tracking),
            'total_tuition_registered': realized_registered_tuition,
            'generated_at_jalali': jdatetime.datetime.fromgregorian(datetime=now_local).strftime('%Y/%m/%d - %H:%M:%S'),
        })


# ---------------------------------------------------------------------------
# دانشجویان ریزشی — دانش‌آموز ترم مبدأ که در ترم مقصد ثبت‌نام ندارد
# ---------------------------------------------------------------------------

class DropoutStudentListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not can_edit_menu(request.user, "dropout-students"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from class_management.models import Term, ClassSlotEnrollment
        from accounts.models import User
        from django.utils.dateparse import parse_date
        from datetime import date
        from_term_id = request.query_params.get('from_term_id')
        to_term_id = request.query_params.get('to_term_id')
        date_from = parse_date(request.query_params.get('date_from', '')) if request.query_params.get('date_from') else None
        date_to = parse_date(request.query_params.get('date_to', '')) if request.query_params.get('date_to') else None
        try:
            from_term = Term.objects.get(pk=from_term_id) if from_term_id else None
            to_term = Term.objects.get(pk=to_term_id) if to_term_id else None
        except Term.DoesNotExist:
            return Response({'error': 'ترم انتخاب‌شده پیدا نشد'}, status=status.HTTP_400_BAD_REQUEST)
        if from_term and to_term and from_term.id == to_term.id:
            return Response({'error': 'ترم مبدأ و مقصد باید متفاوت باشند'}, status=status.HTTP_400_BAD_REQUEST)

        source_qs = ClassSlotEnrollment.objects.filter(student__role='student').select_related('student', 'class_slot', 'class_slot__term')
        if from_term:
            source_qs = source_qs.filter(class_slot__term=from_term)
        if date_from:
            source_qs = source_qs.filter(created_at__date__gte=date_from)
        if date_to:
            source_qs = source_qs.filter(created_at__date__lte=date_to)
        source_rows = list(source_qs.order_by('student_id', '-created_at'))
        latest_by_student = {}
        for row in source_rows:
            latest_by_student.setdefault(row.student_id, row)
        target_ids = set()
        if to_term:
            target_ids = set(ClassSlotEnrollment.objects.filter(class_slot__term=to_term, student_id__in=latest_by_student).values_list('student_id', flat=True))
        rows = []
        today = timezone.localdate()
        for student_id, last in latest_by_student.items():
            if to_term and student_id in target_ids:
                continue
            student = last.student
            last_date = timezone.localtime(last.created_at).date()
            days_missing = max(0, (today - last_date).days)
            missing_terms = 1
            if from_term and to_term:
                terms = list(Term.objects.order_by('year', 'term_number'))
                positions = {t.id: i for i, t in enumerate(terms)}
                missing_terms = max(1, positions.get(to_term.id, positions.get(from_term.id, 0)) - positions.get(from_term.id, 0))
            followups = DropoutFollowup.objects.filter(student=student, from_term=from_term, to_term=to_term).select_related('followed_up_by').order_by('-followed_up_at')
            rows.append({
                'student_id': student.id, 'first_name': student.first_name, 'last_name': student.last_name,
                'father_name': getattr(student, 'father_name', ''), 'national_code': getattr(student, 'national_code', ''),
                'phone': getattr(student, 'phone', ''), 'gender': getattr(student, 'gender', ''),
                'last_level': last.class_slot.assigned_level or getattr(student, 'language_level', ''),
                'last_enrollment_date': last.created_at.date().isoformat(),
                'last_enrollment_date_jalali': getattr(last, 'created_at_jalali', None),
                'days_since_last_registration': days_missing, 'missing_terms': missing_terms,
                'needs_retest': days_missing > 60,
                'followups': [{'id': f.id, 'date': f.followed_up_at_jalali, 'by': f.followed_up_by_name, 'note': f.note} for f in followups],
            })
        if to_term:
            from .models import ExcelDropout
            have = {row['student_id'] for row in rows}
            extracted_qs = ExcelDropout.objects.filter(to_term=to_term)
            if from_term:
                extracted_qs = extracted_qs.filter(Q(from_term=from_term) | Q(from_term__isnull=True))
            for extracted in extracted_qs.select_related('student'):
                student = extracted.student
                if student.id in have or ClassSlotEnrollment.objects.filter(class_slot__term=to_term, student=student).exists():
                    continue
                days_missing = max(0, (today - from_term.end_date).days) if from_term and getattr(from_term, 'end_date', None) else 0
                followups = DropoutFollowup.objects.filter(student=student, from_term=extracted.from_term, to_term=to_term).select_related('followed_up_by').order_by('-followed_up_at')
                rows.append({
                    'student_id': student.id, 'first_name': student.first_name, 'last_name': student.last_name,
                    'father_name': getattr(student, 'father_name', ''), 'national_code': getattr(student, 'national_code', ''),
                    'phone': getattr(student, 'phone', ''), 'gender': getattr(student, 'gender', ''),
                    'last_level': extracted.level or getattr(student, 'language_level', ''),
                    'last_enrollment_date': extracted.created_at.date().isoformat(),
                    'last_enrollment_date_jalali': None,
                    'days_since_last_registration': days_missing, 'missing_terms': 1,
                    'needs_retest': days_missing > 60, 'from_excel': True,
                    'followups': [{'id': f.id, 'date': f.followed_up_at_jalali, 'by': f.followed_up_by_name, 'note': f.note} for f in followups],
                })
        return Response(rows)


class DropoutStudentFollowupView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, student_id):
        if not can_edit_menu(request.user, "dropout-students"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from class_management.models import Term
        from_term = Term.objects.filter(pk=request.data.get('from_term_id')).first() if request.data.get('from_term_id') else None
        to_term = Term.objects.filter(pk=request.data.get('to_term_id')).first() if request.data.get('to_term_id') else None
        item = DropoutFollowup.objects.create(student_id=student_id, from_term=from_term, to_term=to_term, followed_up_by=request.user, note=request.data.get('note', ''))
        return Response({'id': item.id, 'date': item.followed_up_at_jalali, 'by': item.followed_up_by_name, 'note': item.note}, status=status.HTTP_201_CREATED)


# ---------------------------------------------------------------------------
# بدهکاران — فقط مدیر
# ---------------------------------------------------------------------------

class DebtorListView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = DebtorSerializer

    def get_queryset(self):
        if not can_edit_menu(self.request.user, "followups"):
            return Debtor.objects.none()
        purge_old_archives()
        qs = Debtor.objects.all().select_related('student', 'term', 'assigned_to', 'source_slot', 'carried_from_term').prefetch_related('followups__followed_up_by').order_by('created_at', 'id')
        term_id = self.request.query_params.get('term_id')
        if term_id:
            from class_management.models import Term
            from django.db.models import Q
            if not str(term_id).isdigit():
                return qs.none()
            try:
                term = Term.objects.get(pk=int(term_id))
            except (Term.DoesNotExist, ValueError, TypeError):
                return qs.none()
            if self.request.query_params.get('up_to_term') == '1':
                qs = qs.filter(_debtors_up_to_q(term.pk))
            elif str(self.request.query_params.get('archive') or '').lower() in ('1', 'true', 'yes'):
                qs = qs.filter(term_id=term_id)
            else:
                # بدهکاران ترم‌های قبل در آرشیو باقی می‌مانند و نباید در
                # فهرست فعال ترم جدید تکرار شوند.
                qs = qs.filter(term_id=term_id)
        return qs

    def create(self, request, *args, **kwargs):
        from accounts.services import sync_student_from_lead
        from .models import get_current_term
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        if isinstance(request.data, dict) and request.data.get('bulk_clear_assignments'):
            ids = request.data.get('ids') or []
            if not isinstance(ids, list) or not ids:
                return Response({'error': 'شناسه‌ای برای حذف ارجاع ارسال نشده است'}, status=status.HTTP_400_BAD_REQUEST)
            rows = Debtor.objects.filter(
                pk__in=ids[:5000], status=Debtor.Status.PENDING,
            ).exclude(assigned_to__isnull=True)
            employee_ids = list(rows.values_list('assigned_to_id', flat=True).distinct())
            cleared = rows.update(assigned_to=None)
            _delete_followup_notices('بدهکاران', employee_ids)
            return Response({'cleared': cleared})
        data = request.data.copy()
        data.pop('confirm_new_term', None)
        data.pop('confirm_merge', None)
        data.pop('national_code', None)
        # کلاسی که فرد در آن قرار دارد: سطح، (و در نبود مبلغ) شهریهٔ ترم و شمارهٔ کلاس خودکار پر می‌شود
        class_slot_id = data.pop('class_slot', None)
        if isinstance(class_slot_id, list):
            class_slot_id = class_slot_id[0] if class_slot_id else None
        source_slot = None
        if class_slot_id not in (None, ''):
            from class_management.models import ClassSlot
            source_slot = ClassSlot.objects.select_related('term').filter(pk=class_slot_id).first()
            if not source_slot:
                return Response({'error': 'کلاس انتخاب‌شده پیدا نشد'}, status=status.HTTP_400_BAD_REQUEST)
            data['class_level'] = source_slot.assigned_level or data.get('class_level') or ''
            if not data.get('term') and source_slot.term_id:
                data['term'] = source_slot.term_id
        # مبلغ خالی فقط برای بدهیِ «شهریه» خودکار از روی تعرفهٔ ترم پر می‌شود؛ بدهی کتاب/سایر موارد هرگز شهریه نمی‌گیرد.
        auto_flag = str(data.pop('auto_tuition', '')).strip().lower()
        desc_text = str(data.get('description') or '')
        non_tuition_words = ('کتاب', 'جزوه', 'جریمه', 'غیبت', 'ثبت‌نام‌نشده')
        if auto_flag in ('1', 'true', 'yes'):
            auto_tuition = True
        elif auto_flag in ('0', 'false', 'no'):
            auto_tuition = False
        else:
            auto_tuition = not any(w in desc_text for w in non_tuition_words)
        if auto_tuition and (not str(data.get('debt_amount') or '').strip() or str(data.get('debt_amount')).strip() == '0'):
            from class_management.carryover import _tuition_for_level
            from class_management.models import Term
            debt_term = source_slot.term if source_slot and source_slot.term_id else Term.objects.filter(pk=data.get('term')).first()
            data['debt_amount'] = _tuition_for_level(data.get('class_level'), debt_term)
        data['phone'] = str(data.get('phone') or '').strip()
        term = data.get('term') or get_current_term()
        if term is not None and not hasattr(term, 'pk'):
            from class_management.models import Term as _Term
            term = _Term.objects.filter(pk=term).first()
        data['term'] = getattr(term, 'pk', term) if term else None
        identity = build_identity_key('', data.get('phone'), data.get('first_name'), data.get('last_name'))
        national = _lead_digits(request.data.get('national_code'))
        # ---- بدهکارِ تکراری: فقط اگر همین فرد قبلاً در لیست بدهکاران هست هشدار بده؛ با تأیید، بدهی جدید به بدهی قبلی اضافه می‌شود ----
        # (کد ملی یا شماره‌ی تکراری در بخش‌های دیگر/حساب‌های دیگر هیچ مانعی برای ثبت نیست.)
        match_q = Q(pk__in=[])
        if identity:
            match_q |= Q(identity_key=identity)
        if national:
            match_q |= Q(student__national_code=national)
        candidates = list(Debtor.objects.filter(match_q).select_related('term', 'student').order_by('-created_at'))
        existing = next((d for d in candidates if term is not None and d.term_id == getattr(term, 'pk', None)), None) \
            or next((d for d in candidates if d.status != Debtor.Status.SETTLED), None)
        if existing:
            if not str(request.data.get('confirm_merge', '')).lower() in ('1', 'true', 'yes'):
                return Response({
                    'merge_required': True,
                    'warning': (f'«{existing.first_name} {existing.last_name}» قبلاً در لیست بدهکاران ثبت شده است'
                                f'{" (ترم " + existing.term.title + ")" if existing.term else ""} با مبلغ {existing.debt_amount:,} تومان'
                                f'{" — تسویه‌شده" if existing.status == Debtor.Status.SETTLED else ""}.\n'
                                'آیا بدهی جدید با توضیحات جدید به همان بدهی قبلی اضافه شود؟'),
                    'existing_debtor': {'id': existing.id, 'name': f'{existing.first_name} {existing.last_name}'.strip(),
                                        'debt_amount': existing.debt_amount, 'description': existing.description,
                                        'term': getattr(existing.term, 'title', None), 'status': existing.status},
                }, status=status.HTTP_409_CONFLICT)
            try:
                add_amount = int(float(data.get('debt_amount') or 0))
            except (TypeError, ValueError):
                add_amount = 0
            from django.utils import timezone as _tz
            from .models import _jalali
            new_desc = str(data.get('description') or '').strip()
            stamp = (_jalali(_tz.now()) or '')[:10]
            line = f'[بدهی جدید {stamp}{" — " + str(add_amount) + " تومان" if add_amount else ""}] {new_desc}'.strip()
            existing.debt_amount = (existing.debt_amount or 0) + max(0, add_amount)
            existing.description = f'{existing.description}\n{line}'.strip() if existing.description else line
            reopen = existing.status == Debtor.Status.SETTLED
            if reopen:
                existing.status = Debtor.Status.PENDING
                existing.settled_at = None
                existing.claims_settled = False
                existing.claim_reviewed = False
            if data.get('class_level') and not existing.class_level:
                existing.class_level = str(data.get('class_level'))
            existing.save()
            payload = DebtorSerializer(existing).data
            payload['merged'] = True
            return Response(payload, status=status.HTTP_200_OK)
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        debtor = serializer.save(created_by=request.user, term=term, source_slot=source_slot)
        # ساخت/اتصال حساب دانش‌آموزی فقط یک کمک است و نباید مانع ثبت بدهکار شود
        try:
            from django.db import transaction, IntegrityError
            from accounts.models import User as _User
            link_code = national
            if link_code and _User.objects.filter(national_code=link_code).exclude(role='student').exists():
                link_code = ''
            with transaction.atomic():
                student, _created = sync_student_from_lead(
                    first_name=debtor.first_name, last_name=debtor.last_name,
                    phone=debtor.phone, language_level=debtor.class_level, national_code=link_code,
                )
                if student and not debtor.student_id:
                    debtor.student = student
                    debtor.save(update_fields=['student'])
                if student and source_slot and not getattr(student, 'gender', ''):
                    slot_gender = {'girls': 'female', 'boys': 'male'}.get(source_slot.gender, '')
                    if slot_gender:
                        student.gender = slot_gender
                        student.save(update_fields=['gender'])
        except Exception:
            import logging
            logging.getLogger(__name__).exception('debtor student sync failed')
        return Response(DebtorSerializer(debtor).data, status=status.HTTP_201_CREATED)


class DebtorDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = DebtorSerializer
    queryset = Debtor.objects.all()

    def update(self, request, *args, **kwargs):
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        if request.data.get('return_to_followup'):
            instance = self.get_object()
            instance.status = UnregisteredStudent.Status.TRACKING
            instance.registered_at = None
            instance.save(update_fields=['status', 'registered_at', 'updated_at'])
            return Response(self.get_serializer(instance).data)
        if request.data.get('contacted') is True or str(request.data.get('contacted', '')).lower() in ('1', 'true', 'yes'):
            return Response({'error': 'ثبت تیک تماس فقط با دکمهٔ «پیگیری» یا «جواب نداد» مجاز است؛ تیک موجود را می‌توانید بردارید.'}, status=status.HTTP_400_BAD_REQUEST)
        response = super().update(request, *args, **kwargs)
        if 'not_coming' in request.data and response.status_code < 300:
            _propagate_not_coming(self.get_object())
        return response

    def destroy(self, request, *args, **kwargs):
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        return super().destroy(request, *args, **kwargs)


class DebtorFollowupView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            debtor = Debtor.objects.get(pk=pk)
        except Debtor.DoesNotExist:
            return Response({'error': 'مورد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        DebtorFollowup.objects.create(debtor=debtor, followed_up_by=request.user, note=request.data.get('note', ''))
        if not debtor.contacted:
            debtor.contacted = True
            debtor.save(update_fields=['contacted', 'updated_at'])
        return Response(DebtorSerializer(debtor).data, status=status.HTTP_201_CREATED)


def _resolve_debtor_student(debtor, create=False):
    """دانش‌آموز واقعی را با FK، سپس موبایل+نام کاملِ یکتا پیدا می‌کند؛ موبایل تنها کافی نیست."""
    from accounts.models import User
    from accounts.services import sync_student_from_lead
    if debtor.student_id:
        return debtor.student
    students = User.objects.filter(role='student')
    phone = (debtor.phone or '').strip()
    if phone:
        matches = list(students.filter(
            phone=phone, first_name=debtor.first_name, last_name=debtor.last_name,
        ).order_by('id')[:2])
        found = matches[0] if len(matches) == 1 else None
    else:
        same_name = list(students.filter(first_name=debtor.first_name, last_name=debtor.last_name)[:2])
        found = same_name[0] if len(same_name) == 1 else None
    if not found and create:
        found, _ = sync_student_from_lead(
            first_name=debtor.first_name, last_name=debtor.last_name,
            phone=debtor.phone, language_level=debtor.class_level,
        )
    if found and not debtor.student_id:
        debtor.student = found
        debtor.save(update_fields=['student'])
    return found


def _slot_gender_ok(slot, gender):
    """کلاس مختلط یا جنسیت نامشخص = مجاز؛ وگرنه جنسیت باید با کلاس بخواند."""
    from class_management.models import ClassSlot
    if not gender or slot.gender == ClassSlot.Gender.MIXED:
        return True
    return (slot.gender == ClassSlot.Gender.GIRLS and gender == 'female') or (slot.gender == ClassSlot.Gender.BOYS and gender == 'male')


def _gender_from_enrolled_slot(slot):
    """روز فرد را آقا و روز زوج را خانم می‌گیرد؛ جنسیت صریحِ ناسازگارِ کلاس مقدم است."""
    if not slot:
        return ''
    day_gender = {'even': 'female', 'odd': 'male'}.get(slot.day_type, '')
    class_gender = {'girls': 'female', 'boys': 'male'}.get(slot.gender, '')
    if class_gender and day_gender and class_gender != day_gender:
        return class_gender
    return day_gender or class_gender or ''


def _standard_level(student):
    """سطح استاندارد (پیشنهادیِ سیستم) دانش‌آموز؛ اگر دانش‌آموز پرونده ندارد خالی."""
    if not student:
        return ''
    try:
        from class_management.views import _compute_level_suggestion
        return _compute_level_suggestion(student).get('level') or ''
    except Exception:
        return ''


def _register_class_options(term_id, student, level_hint, gray_slot_ids, gender_hint='', progressive_levels=False):
    """
    کلاس‌های پیشنهادی برای ثبت در کلاس: اول کلاس خاکستری (پیشنهاد اصلی)، بعد هم‌سطح و هم‌جنسیت.
    اگر سطح نامشخص باشد همه‌ی کلاس‌های هم‌جنسیت ترم نشان داده می‌شود (هیچ‌وقت خطای نبودن سطح نمی‌دهد).
    در حالت progressive_levels، از سطح فعلی به بعد و سپس همه‌ی سطح‌های گروه‌های سنی بعدی پیشنهاد می‌شوند.
    """
    from class_management.models import ClassSlot
    from class_management.serializers import ClassSlotSerializer
    from class_management.views import _compute_level_suggestion, _normalize_level
    from level_tests.models import StandardLevel
    from types import SimpleNamespace
    import re

    slots = list(ClassSlot.objects.filter(term_id=term_id).order_by('number', 'day_type', 'time_slot')) if term_id else []
    by_id = {slot.id: slot for slot in slots}
    level = ''
    if progressive_levels:
        # برای استخراج ریزشی، مبنا سطح استاندارد فعلی فرد است؛ نه سطح کلاس آخر یا کلاس خاکستری.
        level = (level_hint or '').strip()
        if not level and student:
            level = _compute_level_suggestion(student).get('level') or ''
    if not level:
        for slot_id in gray_slot_ids:
            if by_id.get(slot_id) and by_id[slot_id].assigned_level:
                level = by_id[slot_id].assigned_level
                break
    if not level:
        level = (level_hint or '').strip()
    if not level and student:
        level = _compute_level_suggestion(student).get('level') or ''
    # جنسیت ثبت‌نام‌شده از روی کلاس مبدأ تعیین می‌شود، نه از جنسیت پروفایل قدیمی فرد.
    enrolled_slot = next((by_id.get(slot_id) for slot_id in gray_slot_ids if by_id.get(slot_id)), None)
    gender = _gender_from_enrolled_slot(enrolled_slot) or (getattr(student, 'gender', '') if student else '') or gender_hint or ''

    def gender_ok(slot):
        if slot.gender == ClassSlot.Gender.MIXED or not gender:
            return True
        return (slot.gender == ClassSlot.Gender.GIRLS and gender == 'female') or (slot.gender == ClassSlot.Gender.BOYS and gender == 'male')

    def canon(code):
        # «Teen 2»، «teen2»، «TEEN-2» و «Teen_2» همه یک سطح‌اند؛ فاصله/خط‌تیره/زیرخط و حروف بزرگ‌وکوچک نادیده گرفته می‌شوند.
        return re.sub(r'[\s_\-]+', '', str(code or '')).lower()

    db_levels = {canon(item.code): item for item in StandardLevel.objects.all()}
    kids_prefixes = ('e', 's', 'g', 'u', 'm', 'h', 'i')

    def natural_level(code):
        """
        (گروه سنی، شماره‌ی ترتیبی) مستقیم از خودِ کد سطح: teenstarter=۰، teen1..teen15، کودک E1..I5، بزرگسال ۱۰۱..۶۰۶.
        ترتیبِ سطح‌ها فقط از روی همین کد گرفته می‌شود تا به ستون order جدول (که ممکن است خالی/تکراری/یک‌واحد جابه‌جا
        باشد) یا به شکل نوشتن کد (فاصله/حروف) وابسته نباشد — وابستگی قبلی باعث می‌شد سطح خودِ فرد (مثلاً teen2)
        پیشنهاد داده نشود و فهرست از teen3 شروع شود.
        """
        c = canon(code)
        if c == 'teenstarter':
            return 'teen', 0
        m = re.fullmatch(r'teen(\d{1,2})', c)
        if m:
            return 'teen', int(m.group(1))
        m = re.fullmatch(r'([a-z])(\d)', c)
        if m and m.group(1) in kids_prefixes:
            return 'kids', kids_prefixes.index(m.group(1)) * 10 + int(m.group(2))
        if re.fullmatch(r'\d{3}', c):
            return 'adult', int(c)
        return None

    def level_meta(code):
        raw = str(code or '').strip()
        if not raw:
            return None
        natural = natural_level(raw)
        db_level = db_levels.get(canon(raw))
        if db_level:
            # گروه سنی از جدول سطوح استاندارد؛ ترتیب از خودِ کد (در صورت قابل‌تشخیص بودن) وگرنه ستون order
            return SimpleNamespace(
                age_group=db_level.age_group,
                order=natural[1] if natural and natural[0] == db_level.age_group else db_level.order,
            )
        if natural:
            return SimpleNamespace(age_group=natural[0], order=natural[1])
        return None

    target_level = _normalize_level(level)
    current_standard = level_meta(level)
    age_rank = {'kids': 0, 'teen': 1, 'adult': 2}
    current_age_rank = age_rank.get(current_standard.age_group) if current_standard else None
    allowed_age_groups = {
        'kids': {'kids', 'teen'},
        'teen': {'teen', 'adult'},
        'adult': {'adult'},
    }
    slot_level_meta = {
        canon(slot.assigned_level): level_meta(slot.assigned_level)
        for slot in slots if slot.assigned_level
    }

    def progressive_ok(slot):
        """سطح فعلی و همه‌ی سطح‌های بعدی؛ بعد از کودک، نوجوان و بعد از نوجوان، بزرگسال هم مجاز است."""
        if not progressive_levels:
            return True
        slot_level = slot_level_meta.get(canon(slot.assigned_level))
        if not current_standard:
            return bool(canon(slot.assigned_level) and canon(slot.assigned_level) == canon(level))
        if canon(slot.assigned_level) == canon(level):
            return True  # خودِ سطح فرد همیشه پیشنهاد می‌شود (مثلاً teen2 ← teen2 و بالاتر)
        if not slot_level:
            return False
        slot_age_rank = age_rank.get(slot_level.age_group)
        if slot_age_rank is None or current_age_rank is None or slot_level.age_group not in allowed_age_groups.get(current_standard.age_group, set()):
            return False
        return slot_age_rank > current_age_rank or slot_level.order >= current_standard.order

    suggested, same_level, progressive_others, others = [], [], [], []
    for slot in slots:
        if not gender_ok(slot):
            continue
        if not progressive_ok(slot):
            continue
        if slot.id in gray_slot_ids:
            suggested.append(slot)
        elif target_level and canon(slot.assigned_level) == canon(level):
            same_level.append(slot)
        elif progressive_levels and current_standard:
            progressive_others.append(slot)
        else:
            others.append(slot)
    rest = (same_level + progressive_others) if progressive_levels and current_standard else (same_level if (target_level and (same_level or suggested)) else (same_level + others))
    def slot_tuition(slot):
        return slot.term.tuition_for_registration() if slot.term_id else 0

    ordered = [(sl, 'suggested') for sl in suggested] + [(sl, 'other') for sl in rest]
    if progressive_levels and current_standard:
        # سطح‌ها از کم به زیاد؛ کلاس خاکستری فقط در سطح خودش اولویت دارد، نه اینکه
        # ترتیب سطح‌ها را به‌هم بزند. در یک سطح، شماره/ترتیب کلاس همان ترتیب قبلی است.
        ordered.sort(key=lambda pair: (
            age_rank.get(slot_level_meta.get(canon(pair[0].assigned_level)).age_group, 99)
            if slot_level_meta.get(canon(pair[0].assigned_level)) else 99,
            slot_level_meta.get(canon(pair[0].assigned_level)).order
            if slot_level_meta.get(canon(pair[0].assigned_level)) else 999999,
            0 if pair[1] == 'suggested' else 1,
            pair[0].number,
            pair[0].day_type,
            pair[0].time_slot,
        ))

    classes = []
    for slot, tag in ordered:
        item = ClassSlotSerializer(slot).data
        item['suggested'] = tag == 'suggested'
        item['tuition_amount'] = slot_tuition(slot)
        item['suggestion_reason'] = 'اسم فرد در این کلاس به‌صورت «منتظر ثبت‌نام» (خاکستری) آمده است' if tag == 'suggested' else (
            'هم‌سطح و هم‌جنسیت' if target_level and canon(slot.assigned_level) == canon(level) else ('از این سطح به بعد و گروه سنی بعدی' if progressive_levels and current_standard else 'سطح فرد مشخص نیست / کلاس هم‌جنسیت')
        )
        classes.append(item)
    return level, classes


class DebtorRegisterOptionsView(APIView):
    """
    GET: کلاس‌های پیشنهادی برای ثبت در کلاس؛ این endpoint بدهی را تسویه نمی‌کند.
    اول کلاسی که اسم فرد در آن خاکستری است (پیشنهاد اصلی)، بعد سایر کلاس‌های هم‌سطح و هم‌جنسیتِ همان ترم.
    هیچ‌وقت به‌خاطر نداشتن سطح خطا نمی‌دهد: اگر سطح مشخص نباشد، همه‌ی کلاس‌های هم‌جنسیتِ ترم نشان داده می‌شود.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            debtor = Debtor.objects.select_related('term', 'source_slot').get(pk=pk)
        except Debtor.DoesNotExist:
            return Response({'error': 'مورد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        from class_management.models import ClassSlot
        from class_management.serializers import ClassSlotSerializer
        from class_management.carryover import gray_enrollments
        from class_management.views import _compute_level_suggestion, _normalize_level

        from class_management.models import Term
        term_param = request.query_params.get('term_id')
        requested_term = Term.objects.filter(pk=term_param).first() if str(term_param or '').isdigit() else None
        # ترم ذخیره‌شده‌ی بدهکار/انتقالی بر درخواست URL اولویت دارد تا کلاس‌های
        # ترم بعدِ پیش‌ثبت‌نام به اشتباه پیشنهاد یا انتخاب نشوند.
        term = debtor.term or requested_term or get_current_term()
        term_id = getattr(term, 'pk', None)
        student = _resolve_debtor_student(debtor, create=False)
        gray_slot_ids = []
        if student and term_id:
            gray_slot_ids = [row.class_slot_id for row in gray_enrollments(student, term_id)]
        if debtor.source_slot_id and debtor.source_slot_id not in gray_slot_ids and debtor.awaiting_registration:
            gray_slot_ids.append(debtor.source_slot_id)

        level, classes = _register_class_options(term_id, student, debtor.class_level, gray_slot_ids)
        return Response({
            'debtor_id': debtor.id, 'student_id': getattr(student, 'id', None),
            'student_name': f'{debtor.first_name} {debtor.last_name}', 'level': level,
            'term': term_id, 'term_title': getattr(term, 'title', ''),
            'standard_level': _standard_level(student),
            'debt_amount': debtor.debt_amount, 'has_gray_class': bool(gray_slot_ids),
            'classes': classes,
        })


class DebtorRegisterView(APIView):
    """ثبت بدهکار/انتقالی در کلاس، بدون تسویه یا تغییر وضعیت بدهی."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        slot_id = request.data.get('class_slot_id')
        if not slot_id:
            return Response({'error': 'کلاس مقصد الزامی است'}, status=status.HTTP_400_BAD_REQUEST)
        from django.db import transaction
        from class_management.models import ClassSlot, ClassSlotEnrollment
        from class_management.carryover import register_student_in_slot

        with transaction.atomic():
            try:
                debtor = Debtor.objects.select_for_update().get(pk=pk)
            except Debtor.DoesNotExist:
                return Response({'error': 'مورد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            try:
                slot = ClassSlot.objects.select_for_update().get(pk=slot_id)
            except (ClassSlot.DoesNotExist, ValueError, TypeError):
                return Response({'error': 'کلاس انتخاب‌شده پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            if debtor.term_id and slot.term_id != debtor.term_id:
                transaction.set_rollback(True)
                return Response({'error': 'کلاس انتخاب‌شده باید متعلق به همان ترمِ ثبت اطلاعات این فرد باشد.'}, status=status.HTTP_400_BAD_REQUEST)
            student = _resolve_debtor_student(debtor, create=True)
            if not student:
                return Response({'error': 'ساخت/پیدا کردن پرونده‌ی دانش‌آموز ممکن نشد'}, status=status.HTTP_400_BAD_REQUEST)
            from class_management.disciplinary import disciplinary_guard
            warning = disciplinary_guard(request, [student], skip_debtor=True)
            if warning:
                transaction.set_rollback(True)
                return warning
            if not _slot_gender_ok(slot, student.gender):
                transaction.set_rollback(True)
                return Response({'error': 'جنسیت این فرد با کلاس انتخاب‌شده (دخترانه/پسرانه) مغایرت دارد؛ ثبت‌نام انجام نشد'}, status=status.HTTP_400_BAD_REQUEST)
            payment_method = str(request.data.get('payment_method') or ClassSlotEnrollment.PaymentMethod.CASH)
            if payment_method not in {value for value, _label in ClassSlotEnrollment.PaymentMethod.choices}:
                return Response({'error': 'روش پرداخت نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                tuition_amount = max(int(request.data.get('tuition_amount') or 0), 0)
            except (TypeError, ValueError):
                return Response({'error': 'مبلغ نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
            _enrollment, error = register_student_in_slot(
                student, slot, payment_method=payment_method, tuition_amount=tuition_amount,
                pos_reference_code=str(request.data.get('pos_reference_code') or '')[:50],
            )
            if error:
                transaction.set_rollback(True)
                return Response({'error': error}, status=status.HTTP_400_BAD_REQUEST)
            if debtor.awaiting_registration:
                debtor.awaiting_registration = False
                debtor.save(update_fields=['awaiting_registration', 'student'])

        data = DebtorSerializer(debtor).data
        data['registered_class_number'] = slot.number
        return Response(data)


class DebtorSettleView(APIView):
    """POST: فقط وضعیت بدهی را تسویه می‌کند؛ ثبت‌نام کلاسی endpoint جداگانه دارد."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        if request.data.get('class_slot_id'):
            return Response({'error': 'تسویه بدهی از ثبت در کلاس جداست؛ برای ثبت در کلاس از دکمهٔ مربوط استفاده کنید.'}, status=status.HTTP_400_BAD_REQUEST)
        from django.db import transaction
        with transaction.atomic():
            try:
                debtor = Debtor.objects.select_for_update().get(pk=pk)
            except Debtor.DoesNotExist:
                return Response({'error': 'مورد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            if debtor.awaiting_registration:
                return Response({'error': 'این مورد بدهی نیست؛ باید جداگانه در کلاس ثبت شود.'}, status=status.HTTP_400_BAD_REQUEST)
            debtor.status = Debtor.Status.SETTLED
            debtor.settled_at = timezone.now()
            debtor.save(update_fields=['status', 'settled_at'])
        return Response(DebtorSerializer(debtor).data)


class DebtorStatsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        archive = str(request.query_params.get('archive') or '').lower() in ('1', 'true', 'yes')
        term_id = request.query_params.get('term_id')
        if request.query_params.get('up_to_term') == '1' and str(term_id or '').isdigit():
            qs = Debtor.objects.filter(_debtors_up_to_q(int(term_id)))
        else:
            qs = _term_scoped_stats_qs(Debtor.objects.all(), term_id, Debtor.Status.SETTLED, archive=archive)
        # «منتظر ثبت‌نام»های انتقالی در واقع ثبت‌نام‌نشده‌اند و در جمع بدهی‌ها نمی‌آیند
        pending_filter = Q(status=Debtor.Status.PENDING, awaiting_registration=False, not_coming=False)
        stats = qs.aggregate(
            total=Count('pk'),
            pending_count=Count('pk', filter=pending_filter),
            not_coming_count=Count('pk', filter=Q(status=Debtor.Status.PENDING, awaiting_registration=False, not_coming=True)),
            settled_count=Count('pk', filter=Q(status=Debtor.Status.SETTLED)),
            total_debt_pending=Sum('debt_amount', filter=pending_filter),
            total_debt_settled=Sum('debt_amount', filter=Q(status=Debtor.Status.SETTLED)),
        )
        now_local = timezone.localtime(timezone.now())
        import jdatetime
        return Response({
            'total': stats['total'],
            'pending_count': stats['pending_count'],
            'not_coming_count': stats['not_coming_count'],
            'settled_count': stats['settled_count'],
            'total_debt_pending': stats['total_debt_pending'] or 0,
            'total_debt_settled': stats['total_debt_settled'] or 0,
            'generated_at_jalali': jdatetime.datetime.fromgregorian(datetime=now_local).strftime('%Y/%m/%d - %H:%M:%S'),
        })


# ---------------------------------------------------------------------------
# افراد دارای تخفیف — فقط مدیر
# ---------------------------------------------------------------------------

class DiscountedPersonListView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = DiscountedPersonSerializer

    def get_queryset(self):
        if not can_edit_menu(self.request.user, "discounts"):
            return DiscountedPerson.objects.none()
        return DiscountedPerson.objects.all()

    def create(self, request, *args, **kwargs):
        if not can_edit_menu(request.user, "discounts"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(created_by=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class DiscountedPersonDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = DiscountedPersonSerializer
    queryset = DiscountedPerson.objects.all()

    def update(self, request, *args, **kwargs):
        if not can_edit_menu(request.user, "discounts"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        return super().update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        if not can_edit_menu(request.user, "discounts"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        return super().destroy(request, *args, **kwargs)


class FollowupStaffListView(APIView):
    """GET: فهرست کارمندان دفتر برای «ارجاع پیگیری» ثبت‌نام‌نشده‌ها و بدهکاران."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not (can_edit_menu(request.user, 'followups') or can_edit_menu(request.user, 'new-leads')):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from accounts.models import User
        users = User.objects.filter(role__in=('admin', 'office', 'employee'), is_active=True).order_by('first_name', 'last_name')
        return Response([
            {'id': u.id, 'name': (f'{u.first_name} {u.last_name}'.strip() or u.username), 'role': u.role}
            for u in users
        ])


class AutoAssignWaitingListView(APIView):
    """تخصیص خودکار موارد در انتظارِ تخصیص‌نیافته، بدون محدودیت ترم و با حفظ ارجاع‌های قبلی."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, 'new-leads'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from accounts.models import User
        from django.db import transaction
        active_staff = User.objects.filter(
            role__in=('admin', 'office', 'employee'), is_active=True,
        )
        level_assignments = request.data.get('level_assignments')
        if level_assignments is not None:
            if not isinstance(level_assignments, list) or not level_assignments:
                return Response({'error': 'برای تخصیص سطحی، حداقل یک نگاشت سطح و کارمند وارد کنید'}, status=status.HTTP_400_BAD_REQUEST)
            from level_tests.models import StandardLevel
            valid_codes = set(StandardLevel.objects.values_list('code', flat=True))
            active_ids = set(active_staff.values_list('id', flat=True))
            mapping = {}
            try:
                for entry in level_assignments:
                    code, employee_id = str(entry.get('level_code') or ''), int(entry.get('employee_id'))
                    if code not in valid_codes or employee_id not in active_ids:
                        raise ValueError
                    mapping[code] = employee_id
            except (AttributeError, TypeError, ValueError):
                return Response({'error': 'سطح یا کارمند یکی از ردیف‌های تخصیص معتبر نیست'}, status=status.HTTP_400_BAD_REQUEST)
            with transaction.atomic():
                updated = 0
                for code, employee_id in mapping.items():
                    records = NewLead.objects.select_for_update().filter(
                        status=NewLead.Status.PENDING, requested_level=code,
                    ).exclude(assigned_to_id=employee_id)
                    updated += records.update(assigned_to_id=employee_id)
            return Response({'assigned': updated, 'level_assignments': mapping, 'scope': 'all_terms'})
        if request.data.get('standard_only'):
            raw_ids = request.data.get('employee_ids') or []
            try:
                staff_ids = list(dict.fromkeys(int(value) for value in raw_ids))
            except (TypeError, ValueError):
                return Response({'error': 'فهرست کارکنان نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
            valid_ids = set(active_staff.filter(id__in=staff_ids).values_list('id', flat=True))
            if not staff_ids or valid_ids != set(staff_ids):
                return Response({'error': 'یک یا چند کارمند انتخاب نشده یا فعال نیست'}, status=status.HTTP_400_BAD_REQUEST)
            from level_tests.models import StandardLevel
            standard_codes = list(StandardLevel.objects.values_list('code', flat=True))
            if not standard_codes:
                return Response({'error': 'سطح استانداردی در سامانه تعریف نشده است'}, status=status.HTTP_400_BAD_REQUEST)
            with transaction.atomic():
                counts = {staff_id: NewLead.objects.filter(
                    assigned_to_id=staff_id, status=NewLead.Status.PENDING,
                ).count() for staff_id in staff_ids}
                eligible = list(NewLead.objects.select_for_update().filter(
                    status=NewLead.Status.PENDING, assigned_to__isnull=True,
                    requested_level__in=standard_codes,
                ).order_by('created_at', 'id'))
                for lead in eligible:
                    target_id = min(staff_ids, key=lambda staff_id: (counts[staff_id], staff_ids.index(staff_id)))
                    lead.assigned_to_id = target_id
                    lead.save(update_fields=['assigned_to'])
                    counts[target_id] += 1
            return Response({'assigned': len(eligible), 'counts': counts, 'scope': 'all_terms', 'standard_only': True})
        reset = bool(request.data.get('reset'))
        with transaction.atomic():
            # Lock the whole pending list so auto-assign/reset cannot race with another refresh.
            if reset:
                pending = list(NewLead.objects.select_for_update().filter(
                    status=NewLead.Status.PENDING,
                ).order_by('created_at', 'id'))
                active_ids = set(active_staff.values_list('id', flat=True))
                staff_ids = sorted({lead.assigned_to_id for lead in pending if lead.assigned_to_id in active_ids})
                if not staff_ids:
                    staff_ids = list(active_staff.order_by('id').values_list('id', flat=True))
                for lead in pending:
                    lead.assigned_to_id = None
                NewLead.objects.bulk_update(pending, ['assigned_to'])
                counts = {staff_id: 0 for staff_id in staff_ids}
            else:
                # Keep using the currently established allocation group where possible.
                staff_ids = list(NewLead.objects.filter(
                    status=NewLead.Status.PENDING, lt_listed_at__isnull=True, assigned_to__in=active_staff,
                ).order_by().values_list('assigned_to_id', flat=True).distinct())
                if not staff_ids:
                    staff_ids = list(active_staff.order_by('id').values_list('id', flat=True))
                else:
                    staff_ids.sort()
                if not staff_ids:
                    return Response({'assigned': 0, 'unassigned': NewLead.objects.filter(status=NewLead.Status.PENDING, assigned_to__isnull=True).count()})
                counts = {staff_id: NewLead.objects.filter(assigned_to_id=staff_id, status=NewLead.Status.PENDING).count() for staff_id in staff_ids}
                pending = list(NewLead.objects.select_for_update().filter(
                    status=NewLead.Status.PENDING, assigned_to__isnull=True,
                ).order_by('created_at', 'id'))
            if not staff_ids:
                return Response({'assigned': 0, 'unassigned': len(pending)})
            for lead in pending:
                target_id = min(staff_ids, key=lambda staff_id: (counts[staff_id], staff_ids.index(staff_id)))
                lead.assigned_to_id = target_id
                lead.save(update_fields=['assigned_to'])
                counts[target_id] += 1
        return Response({'assigned': len(pending), 'counts': counts, 'scope': 'all_terms', 'reset': reset})


def _misplaced_enrollment(item):
    """ثبت‌نامِ فعلیِ فردِ «در کلاس درست ثبت‌نام نشده» در همان کلاس اشتباه."""
    from django.db.models import Q
    from class_management.models import ClassSlotEnrollment
    q = Q(student__first_name=item.first_name, student__last_name=item.last_name)
    if item.national_code:
        q |= Q(student__national_code=item.national_code)
    if item.phone:
        q |= Q(student__phone=item.phone)
    qs = ClassSlotEnrollment.objects.filter(q).select_related('student', 'class_slot')
    if item.misplaced_from_slot_id:
        return qs.filter(class_slot_id=item.misplaced_from_slot_id).first()
    return qs.filter(class_slot__term_id=item.term_id).exclude(is_carryover=True, carryover_confirmed=False).order_by('-created_at').first()


class UnregisteredMoveOptionsView(APIView):
    """
    GET: برای «انتقال کلاس» / «تغییر سطح» فردِ «در این کلاس نیست».
    بدون level: کلاس‌های هم‌سطح (سطح کلاس فعلی)؛ با level: کلاس‌های همان سطح.
    همیشه: همان ترم، همه‌ی روزهای هفته، فقط هم‌جنس یا مختلط. به‌علاوه فهرست سطح‌های دارای کلاس برای «تغییر سطح».
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        if not can_edit_menu(request.user, 'followups'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            item = UnregisteredStudent.objects.select_related('misplaced_from_slot').get(pk=pk)
        except UnregisteredStudent.DoesNotExist:
            return Response({'error': 'مورد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        enrollment = _misplaced_enrollment(item)
        if not enrollment:
            return Response({'error': 'ثبت‌نام فعلی این فرد در کلاس مبدأ پیدا نشد (شاید قبلاً جابجا شده است)'}, status=status.HTTP_404_NOT_FOUND)
        from class_management.models import ClassSlot
        from class_management.serializers import ClassSlotSerializer
        from class_management.views import _normalize_level, tuition_difference
        source = enrollment.class_slot
        gender = _gender_from_enrolled_slot(source)
        level = (request.query_params.get('level') or '').strip() or source.assigned_level or ''
        pool = [
            c for c in ClassSlot.objects.filter(term_id=source.term_id).exclude(pk=source.pk).order_by('number', 'day_type', 'time_slot')
            if _slot_gender_ok(c, gender)
        ]
        # همه‌ی سطوح استاندارد؛ available=False یعنی در این ترم (برای این جنسیت/مختلط) کلاسی با آن سطح نداریم
        from level_tests.models import StandardLevel
        have = {}
        for c in pool:
            if c.assigned_level:
                have.setdefault(_normalize_level(c.assigned_level), c.assigned_level)
        group_labels = dict(StandardLevel.AgeGroup.choices)
        all_levels, seen = [], set()
        for lv in StandardLevel.objects.all().order_by('age_group', 'order', 'code'):
            key = _normalize_level(lv.code)
            if key in seen:
                continue
            seen.add(key)
            all_levels.append({
                'value': have.get(key, lv.code), 'label': lv.code, 'group': lv.age_group,
                'group_label': group_labels.get(lv.age_group, lv.age_group), 'available': key in have,
            })
        for key, label in have.items():  # سطح‌هایی که کلاس دارند ولی جزو سطوح استاندارد نیستند
            if key not in seen:
                all_levels.append({'value': label, 'label': label, 'group': 'other', 'group_label': 'سایر', 'available': True})
        levels = [l['value'] for l in all_levels if l['available']]
        target = _normalize_level(level)
        classes = []
        for c in pool:
            if target and _normalize_level(c.assigned_level) != target:
                continue
            row = ClassSlotSerializer(c).data
            row['seats_left'] = c.real_seats_left
            diff = tuition_difference(enrollment, c)
            row['tuition_amount'] = diff['target_due']
            row['tuition_difference'] = diff['difference']
            row['tuition_message'] = diff['message']
            classes.append(row)
        return Response({
            'id': item.id, 'student_id': enrollment.student_id,
            'student_name': f'{item.first_name} {item.last_name}',
            'source_slot': source.id, 'source_number': source.number, 'source_level': source.assigned_level,
            'gender': gender, 'level': level, 'levels': levels, 'all_levels': all_levels, 'classes': classes,
        })


class UnregisteredMoveView(APIView):
    """
    POST {target_slot_id, change_level?, force_over_capacity?}: فرد از کلاس اشتباه به کلاس مقصد منتقل می‌شود
    (در لیست کلاسیِ مدیریت کلاس‌ها هم جابجا می‌شود) و از لیست ثبت‌نام‌نشده‌ها خارج می‌شود.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not can_edit_menu(request.user, 'followups'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from django.db import transaction
        from class_management.models import ClassSlot, ClassSlotEnrollment
        from class_management.views import _same_term_enrollments, _enrollment_class_label, tuition_difference
        with transaction.atomic():
            try:
                item = UnregisteredStudent.objects.select_for_update().get(pk=pk)
            except UnregisteredStudent.DoesNotExist:
                return Response({'error': 'مورد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            enrollment = _misplaced_enrollment(item)
            if not enrollment:
                return Response({'error': 'ثبت‌نام فعلی این فرد در کلاس مبدأ پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            try:
                target = ClassSlot.objects.select_for_update().get(pk=request.data.get('target_slot_id'))
            except (ClassSlot.DoesNotExist, ValueError, TypeError):
                return Response({'error': 'کلاس مقصد پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
            source = enrollment.class_slot
            student = enrollment.student
            if target.pk == source.pk:
                return Response({'error': 'کلاس مقصد نمی‌تواند همان کلاس فعلی باشد'}, status=status.HTTP_400_BAD_REQUEST)
            if not _slot_gender_ok(target, _gender_from_enrolled_slot(source)):
                return Response({'error': 'جنسیت این فرد با کلاس مقصد (دخترانه/پسرانه) مغایرت دارد؛ جابجایی انجام نشد'}, status=status.HTTP_400_BAD_REQUEST)
            force = str(request.data.get('force_over_capacity', '')).lower() in ('1', 'true', 'yes')
            if target.real_seats_left <= 0 and not force:
                return Response({'error': 'کلاس مقصد ظرفیت خالی ندارد', 'over_capacity': True}, status=status.HTTP_400_BAD_REQUEST)
            others = list(_same_term_enrollments(target, [student.id]).exclude(pk=enrollment.pk))
            if others:
                labels = '؛ '.join(_enrollment_class_label(o.class_slot) for o in others)
                return Response({'error': f'این فرد در همین ترم در {labels} هم ثبت‌نام دارد'}, status=status.HTTP_400_BAD_REQUEST)
            ClassSlotEnrollment.objects.create(
                class_slot=target, student=student,
                payment_method=enrollment.payment_method, tuition_amount=enrollment.tuition_amount,
                discount_percent=enrollment.discount_percent, pos_reference_code=enrollment.pos_reference_code,
                is_carryover=enrollment.is_carryover,
                carryover_confirmed=(enrollment.carryover_confirmed or (enrollment.is_carryover and source.term_id == target.term_id)),
                carried_from_term=enrollment.carried_from_term,
            )
            tuition_note = tuition_difference(enrollment, target)
            enrollment.delete()
            if str(request.data.get('change_level', '')).lower() in ('1', 'true', 'yes') and target.assigned_level:
                student.language_level = target.assigned_level
                student.save(update_fields=['language_level'])
                item.class_level = target.assigned_level
            item.status = UnregisteredStudent.Status.REGISTERED
            item.registered_at = timezone.now()
            item.save()
        return Response({
            'message': f'{item.first_name} {item.last_name} به کلاس {target.number} منتقل شد',
            'target_number': target.number, 'tuition_difference': tuition_note,
        })


class PersonFinanceStatusView(APIView):
    """
    برای پنجره‌ی «جستجو در میان کلیه دانش‌آموزان»: آیا فرد در ثبت‌نام‌نشده‌ها و/یا بدهکاران (همان ترم یا ترم‌های قبل‌تر که هنوز حل نشده) هست؟
    GET ?student_id=<id>&term_id=<id>
    """
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _unreg_row(u):
        from .serializers import _slot_desc, reported_candidates
        slot, cands, exact = reported_candidates(u)
        level = u.latest_level or u.class_level
        if slot:
            text = _slot_desc(slot)
        elif level and cands:
            text = f'سطح {level} — کلاس‌های محتمل: ' + ' | '.join(_slot_desc(c) for c in cands)
        else:
            text = f'سطح {level}' if level else ''
        return {
            'id': u.id, 'tuition_price': u.tuition_price, 'term_title': u.term_title,
            'app_class_text': text, 'app_class_exact': bool(slot or cands),
        }

    def get(self, request):
        from accounts.models import User
        from accounts.menu_permissions import can_view_menu
        if not (can_edit_menu(request.user, 'followups') or can_view_menu(request.user, 'followups')
                or can_edit_menu(request.user, 'class-management') or can_view_menu(request.user, 'class-management')):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        student = User.objects.filter(pk=request.query_params.get('student_id'), role='student').first()
        if not student:
            return Response({'unregistered': [], 'debtors': []})
        term_id = request.query_params.get('term_id')
        if student.national_code:
            person = Q(national_code=student.national_code)
        elif student.phone:
            person = Q(phone=student.phone, first_name=student.first_name, last_name=student.last_name)
        else:
            person = Q(first_name=student.first_name, last_name=student.last_name)
        dperson = Q(student_id=student.pk)
        if student.phone:
            dperson |= Q(phone=student.phone, first_name=student.first_name, last_name=student.last_name)
        unreg = UnregisteredStudent.objects.filter(person).exclude(status=UnregisteredStudent.Status.REGISTERED)
        debt = Debtor.objects.filter(dperson).exclude(status=Debtor.Status.SETTLED)
        if term_id:
            from class_management.models import Term
            term = Term.objects.filter(pk=term_id).first()
            if term:
                earlier = Term.objects.filter(Q(year__lt=term.year) | Q(year=term.year, term_number__lt=term.term_number))
                unreg = unreg.filter(Q(term_id=term.pk) | Q(term__in=earlier))
                debt = debt.filter(Q(term_id=term.pk) | Q(term__in=earlier))
        return Response({
            'unregistered': [self._unreg_row(u) for u in unreg.select_related('reported_slot', 'submitted_by')[:5]],
            'debtors': [{'id': d.id, 'debt_amount': d.debt_amount, 'term_title': d.term_title, 'awaiting_registration': d.awaiting_registration} for d in debt[:5]],
        })


class EmployeeFollowupDeadlineView(APIView):
    """مدیریت ددلاین‌های دوره‌ای و ددلاین تکی هر نوع پیگیری."""
    permission_classes = [IsAuthenticated]

    def _allowed(self, user):
        return can_edit_menu(user, 'followups') or can_edit_menu(user, 'new-leads')

    @staticmethod
    def _types():
        from .models import EmployeeFollowupDeadlineRule
        return [value for value, _label in EmployeeFollowupDeadlineRule.FollowupType.choices]

    @staticmethod
    def _week_count(term):
        duration = max(1, (term.end_date - term.start_date).days + 1)
        return max(1, (duration + 6) // 7)

    def _rule_payload(self, rule, term):
        due = rule.resolved_deadline_at() if rule else None
        end_due = rule.resolved_deadline_end_at() if rule else None
        due_jalali = ''; end_due_jalali = ''
        if due or end_due:
            import jdatetime
            if due:
                due_jalali = jdatetime.datetime.fromgregorian(datetime=timezone.localtime(due)).strftime('%Y/%m/%d - %H:%M')
            if end_due:
                end_due_jalali = jdatetime.datetime.fromgregorian(datetime=timezone.localtime(end_due)).strftime('%Y/%m/%d - %H:%M')
        return {
            'term_id': term.pk, 'term_title': term.title,
            'enabled': bool(rule.enabled) if rule else False,
            'is_recurring': bool(rule.is_recurring) if rule else False,
            'alert_enabled': bool(rule.alert_enabled) if rule else True,
            'alert_days_before': int(rule.alert_days_before) if rule else 2,
            'alert_title': rule.alert_title if rule else '',
            'alert_body': rule.alert_body if rule else '',
            'alert_is_starred': bool(rule.alert_is_starred) if rule else True,
            'alert_is_information': bool(rule.alert_is_information) if rule else True,
            'alert_show_body_with_title': bool(rule.alert_show_body_with_title) if rule else True,
            'mode': rule.mode if rule else 'date',
            'deadline_date': rule.deadline_date.isoformat() if rule and rule.deadline_date else '',
            'deadline_time': str(rule.deadline_time)[:5] if rule and rule.deadline_time else '23:59',
            'deadline_end_date': rule.deadline_end_date.isoformat() if rule and rule.deadline_end_date else (rule.deadline_date.isoformat() if rule and rule.deadline_date else ''),
            'deadline_end_time': str(rule.deadline_end_time)[:5] if rule and rule.deadline_end_time else (str(rule.deadline_time)[:5] if rule and rule.deadline_time else '23:59'),
            'deadline_week': rule.deadline_week if rule and rule.deadline_week else 1,
            'deadline_end_week': rule.deadline_end_week if rule and rule.deadline_end_week else (rule.deadline_week if rule and rule.deadline_week else 1),
            'deadline_session_number': rule.deadline_session_number if rule and rule.deadline_session_number else 1,
            'deadline_end_session_number': rule.deadline_end_session_number if rule and rule.deadline_end_session_number else (rule.deadline_session_number if rule and rule.deadline_session_number else 1),
            'reference_slot_id': rule.reference_slot_id if rule else None,
            'session_count': 15, 'week_count': self._week_count(term),
            'due_at': due.isoformat() if due else '', 'due_at_jalali': due_jalali,
            'end_at': end_due.isoformat() if end_due else '', 'end_at_jalali': end_due_jalali,
            'is_overdue': bool(end_due and end_due <= timezone.now()),
            'assigned_employee_ids': list(rule.assigned_employees.order_by('first_name', 'last_name').values_list('id', flat=True)) if rule else [],
        }

    def _future_term_deadlines(self, rule, term):
        if not rule or not rule.enabled or not rule.is_recurring:
            return []
        from class_management.models import Term
        import copy
        result = []
        future_terms = Term.objects.filter(start_date__gt=term.start_date).order_by('start_date', 'id')[:12]
        for future in future_terms:
            preview = copy.copy(rule)
            preview.term = future
            if preview.mode == preview.Mode.TERM_SESSION:
                preview.reference_slot = future.class_slots.order_by('id').first()
            due = preview.resolved_deadline_at()
            end_due = preview.resolved_deadline_end_at()
            if due:
                import jdatetime
                result.append({'term_id': future.pk, 'term_title': future.title, 'due_at': due.isoformat(), 'due_at_jalali': jdatetime.datetime.fromgregorian(datetime=timezone.localtime(due)).strftime('%Y/%m/%d - %H:%M'), 'end_at': end_due.isoformat() if end_due else '', 'end_at_jalali': jdatetime.datetime.fromgregorian(datetime=timezone.localtime(end_due)).strftime('%Y/%m/%d - %H:%M') if end_due else ''})
        return result

    def _inherited_payload(self, followup_type, term):
        import copy
        from .models import EmployeeFollowupDeadlineRule
        source = EmployeeFollowupDeadlineRule.objects.filter(
            followup_type=followup_type, is_recurring=True, enabled=True, term__start_date__lt=term.start_date,
        ).order_by('-term__start_date', '-id').first()
        if not source:
            return None
        preview = copy.copy(source)
        preview.term = term
        if preview.mode == preview.Mode.TERM_SESSION:
            preview.reference_slot = term.class_slots.order_by('id').first()
        payload = self._rule_payload(preview, term)
        payload['assigned_employee_ids'] = list(source.assigned_employees.values_list('id', flat=True))
        return payload

    def _serialize(self, selected, term, followup_type, recurring=None, one_off=None):
        payload = self._rule_payload(selected, term)
        payload.update({
            'followup_type': followup_type,
            'recurring_rule': self._rule_payload(recurring, term),
            'one_off_rule': self._rule_payload(one_off, term),
            'future_term_deadlines': self._future_term_deadlines(recurring, term),
        })
        return payload

    def get(self, request):
        if not self._allowed(request.user):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from class_management.models import Term
        from .models import EmployeeFollowupDeadlineRule
        term = Term.objects.filter(pk=request.query_params.get('term_id')).first()
        if not term:
            return Response({'error': 'ترم انتخاب‌شده پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        rules = {(rule.followup_type, rule.is_recurring): rule for rule in EmployeeFollowupDeadlineRule.objects.filter(term=term)}
        followup_type = request.query_params.get('followup_type')
        if followup_type and followup_type not in self._types():
            return Response({'error': 'نوع پیگیری نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        types = [followup_type] if followup_type else self._types()
        from .effective_rules import one_off_finished
        items = {}
        for kind in types:
            recurring = rules.get((kind, True))
            one_off = rules.get((kind, False))
            items[kind] = self._serialize(one_off or recurring, term, kind, recurring, one_off)
            # ددلاین دوره‌ایِ ترم‌های قبل هم روی این ترم اثر دارد؛ برای تشخیص تداخل فرستاده می‌شود
            if not recurring and not one_off:
                items[kind]['inherited_rule'] = self._inherited_payload(kind, term)
            inherited = items[kind].get('inherited_rule') if not recurring else None
            if not recurring and one_off:
                inherited = self._inherited_payload(kind, term)
                if inherited:
                    items[kind]['inherited_rule'] = inherited
            # ددلاین تکیِ تمام‌شده یا شروع‌نشده: نمایش و مسئولان از دوره‌ای خوانده می‌شود
            fallback = items[kind]['recurring_rule'] if recurring else inherited
            if one_off and one_off.enabled and fallback and fallback['enabled'] and fallback['end_at']:
                source = recurring or EmployeeFollowupDeadlineRule(
                    enabled=True, term=term, mode='date',
                    deadline_date=timezone.localdate(parse_datetime(fallback['due_at'])),
                    deadline_time=timezone.localtime(parse_datetime(fallback['due_at'])).time(),
                    deadline_end_date=timezone.localdate(parse_datetime(fallback['end_at'])),
                    deadline_end_time=timezone.localtime(parse_datetime(fallback['end_at'])).time())
                if one_off_finished(one_off, source):
                    for field in ('due_at', 'due_at_jalali', 'end_at', 'end_at_jalali', 'is_overdue', 'assigned_employee_ids'):
                        items[kind][field] = fallback[field]
            items[kind]['has_recurring'] = bool(recurring.enabled if recurring else inherited)
        return Response(items[kind] if followup_type else {'term_id': term.pk, 'term_title': term.title, 'items': items})

    def post(self, request):
        if not self._allowed(request.user):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from class_management.models import Term
        from .models import EmployeeFollowupDeadlineRule
        term = Term.objects.filter(pk=request.data.get('term_id')).first()
        if not term:
            return Response({'error': 'ترم انتخاب‌شده پیدا نشد'}, status=status.HTTP_404_NOT_FOUND)
        followup_type = str(request.data.get('followup_type') or '')
        if followup_type not in self._types():
            return Response({'error': 'نوع پیگیری را مشخص کنید'}, status=status.HTTP_400_BAD_REQUEST)
        is_recurring = str(request.data.get('is_recurring', '')).lower() in ('1', 'true', 'yes', 'on')
        assigned_employee_ids = None
        if 'assigned_employee_ids' in request.data:
            raw_employee_ids = request.data.get('assigned_employee_ids')
            if not isinstance(raw_employee_ids, list):
                return Response({'error': 'فهرست کارمندان مسئول نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
            try:
                assigned_employee_ids = list(dict.fromkeys(int(value) for value in raw_employee_ids))
            except (TypeError, ValueError):
                return Response({'error': 'شناسهٔ یکی از کارمندان نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
            from accounts.models import User
            valid_ids = set(User.objects.filter(id__in=assigned_employee_ids, role__in=('admin', 'office', 'employee', 'evaluator'), is_active=True).values_list('id', flat=True))
            if valid_ids != set(assigned_employee_ids):
                return Response({'error': 'یکی از کارمندان انتخاب‌شده فعال یا مجاز نیست'}, status=status.HTTP_400_BAD_REQUEST)
        enabled = str(request.data.get('enabled', '')).lower() in ('1', 'true', 'yes', 'on')
        if followup_type in (EmployeeFollowupDeadlineRule.FollowupType.LIBRARY, EmployeeFollowupDeadlineRule.FollowupType.WEAK_STUDENTS) and enabled and not assigned_employee_ids:
            return Response({'error': 'برای فعال‌کردن این پیگیری، حداقل یک کارمند مسئول انتخاب کنید'}, status=status.HTTP_400_BAD_REQUEST)
        alert_enabled = str(request.data.get('alert_enabled', 'true')).lower() in ('1', 'true', 'yes', 'on')
        try:
            alert_days_before = int(request.data.get('alert_days_before', 2))
        except (TypeError, ValueError):
            alert_days_before = 2
        if alert_days_before < 0 or alert_days_before > 365:
            return Response({'error': 'تعداد روزهای هشدار باید بین ۰ تا ۳۶۵ باشد'}, status=status.HTTP_400_BAD_REQUEST)
        alert_title = str(request.data.get('alert_title') or '')[:180]
        alert_body = str(request.data.get('alert_body') or '')
        alert_is_starred = str(request.data.get('alert_is_starred', 'true')).lower() in ('1', 'true', 'yes', 'on')
        alert_is_information = str(request.data.get('alert_is_information', 'true')).lower() in ('1', 'true', 'yes', 'on')
        alert_show_body_with_title = str(request.data.get('alert_show_body_with_title', 'true')).lower() in ('1', 'true', 'yes', 'on')
        mode = str(request.data.get('mode') or EmployeeFollowupDeadlineRule.Mode.DATE)
        if mode not in (EmployeeFollowupDeadlineRule.Mode.DATE, EmployeeFollowupDeadlineRule.Mode.TERM_WEEK, EmployeeFollowupDeadlineRule.Mode.TERM_SESSION):
            return Response({'error': 'مبنای ددلاین نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        week_count = self._week_count(term); due_date = due_time = due_week = due_session = reference_slot = None
        due_end_date = due_end_time = due_end_week = due_end_session = None
        if enabled and mode == EmployeeFollowupDeadlineRule.Mode.DATE:
            from django.utils.dateparse import parse_date, parse_time
            due_date = parse_date(str(request.data.get('deadline_date') or '')); due_time = parse_time(str(request.data.get('deadline_time') or '23:59'))
            due_end_date = parse_date(str(request.data.get('deadline_end_date') or request.data.get('deadline_date') or '')); due_end_time = parse_time(str(request.data.get('deadline_end_time') or request.data.get('deadline_time') or '23:59'))
            if not due_date or not due_time or not due_end_date or not due_end_time:
                return Response({'error': 'تاریخ و ساعت شروع و پایان ددلاین را کامل وارد کنید'}, status=status.HTTP_400_BAD_REQUEST)
            if due_end_date < due_date or (due_end_date == due_date and due_end_time < due_time):
                return Response({'error': 'پایان ددلاین باید بعد از شروع ددلاین باشد'}, status=status.HTTP_400_BAD_REQUEST)
        elif enabled and mode == EmployeeFollowupDeadlineRule.Mode.TERM_WEEK:
            try: due_week = int(request.data.get('deadline_week')); due_end_week = int(request.data.get('deadline_end_week') or due_week)
            except (TypeError, ValueError): due_week = due_end_week = 0
            if due_week < 1 or due_week > week_count or due_end_week < due_week or due_end_week > week_count:
                return Response({'error': f'هفتهٔ شروع و پایان باید بین ۱ تا {week_count} و پایان بعد از شروع باشد'}, status=status.HTTP_400_BAD_REQUEST)
            from datetime import time
            due_time = due_end_time = time(23, 59)
        elif enabled:
            try: due_session = int(request.data.get('deadline_session_number')); due_end_session = int(request.data.get('deadline_end_session_number') or due_session)
            except (TypeError, ValueError): due_session = due_end_session = 0
            if due_session < 1 or due_session > 15 or due_end_session < 1 or due_end_session > 15:
                return Response({'error': 'جلسهٔ شروع و پایان باید بین ۱ تا ۱۵ باشد'}, status=status.HTTP_400_BAD_REQUEST)
            from class_management.models import ClassSlot
            reference_slot = ClassSlot.objects.filter(pk=request.data.get('reference_slot_id'), term=term).first() if request.data.get('reference_slot_id') else term.class_slots.order_by('id').first()
            if not reference_slot:
                return Response({'error': 'برای محاسبه ددلاین جلسه‌ای، حداقل یک کلاس متصل به این ترم لازم است'}, status=status.HTTP_400_BAD_REQUEST)
            from datetime import time
            due_time = time(23, 59)
        rule, _ = EmployeeFollowupDeadlineRule.objects.get_or_create(term=term, followup_type=followup_type, is_recurring=is_recurring)
        rule.enabled = enabled; rule.is_recurring = is_recurring; rule.alert_enabled = alert_enabled; rule.alert_days_before = alert_days_before
        rule.alert_title = alert_title; rule.alert_body = alert_body; rule.alert_is_starred = alert_is_starred
        rule.alert_is_information = alert_is_information; rule.alert_show_body_with_title = alert_show_body_with_title
        rule.mode = mode; rule.deadline_date = due_date
        from datetime import time
        rule.deadline_time = due_time or time(23, 59); rule.deadline_end_time = due_end_time or rule.deadline_time
        rule.deadline_date = due_date; rule.deadline_end_date = due_end_date or due_date
        rule.deadline_week = due_week; rule.deadline_end_week = due_end_week or due_week
        rule.deadline_session_number = due_session; rule.deadline_end_session_number = due_end_session or due_session
        rule.reference_slot = reference_slot; rule.updated_by = request.user
        rule.save()
        if assigned_employee_ids is not None: rule.assigned_employees.set(assigned_employee_ids)
        recurring = EmployeeFollowupDeadlineRule.objects.filter(term=term, followup_type=followup_type, is_recurring=True).first()
        one_off = EmployeeFollowupDeadlineRule.objects.filter(term=term, followup_type=followup_type, is_recurring=False).first()
        return Response(self._serialize(one_off or recurring, term, followup_type, recurring, one_off))


def _note_no_answer_q(field):
    """همان معیار «پاسخگو نبود» که در یادداشت پیگیری‌ها ثبت می‌شود."""
    return (
        Q(**{f'{field}__icontains': 'جواب نداد'})
        | Q(**{f'{field}__icontains': 'پاسخگو نبود'})
        | Q(**{f'{field}__icontains': 'جوابگو نبود'})
    )


def _followup_count_triplet(queryset, completed_q, no_answer_q, distinct=True):
    """محاسبهٔ سه شمارنده با یک round-trip به پایگاه داده، به‌جای سه count جداگانه."""
    counts = queryset.aggregate(
        total=Count('pk', distinct=distinct),
        completed=Count('pk', filter=completed_q, distinct=distinct),
        no_answer=Count('pk', filter=no_answer_q, distinct=distinct),
    )
    return counts['total'] or 0, counts['completed'] or 0, counts['no_answer'] or 0


UNREGISTERED_STATUS_FILTER_OPTIONS = ('in_class', 'likely', 'no_answer')


def _unregistered_status_filter_values():
    """انتخاب مشترک مدیر برای دسته‌های وضعیت فهرست ثبت‌نام‌نشده‌ها؛ انتخاب خالی یعنی همه."""
    from .models import UnregisteredFollowupStatusFilter
    selected = UnregisteredFollowupStatusFilter.objects.filter(pk=1).values_list('selected_statuses', flat=True).first() or []
    if not isinstance(selected, (list, tuple, set)):
        return []
    return [value for value in UNREGISTERED_STATUS_FILTER_OPTIONS if value in selected]


def _apply_unregistered_status_filter(queryset, selected=None):
    selected = _unregistered_status_filter_values() if selected is None else [
        value for value in UNREGISTERED_STATUS_FILTER_OPTIONS if value in selected
    ]
    if not selected:
        return queryset
    status_q = Q(pk__in=[])
    if 'in_class' in selected:
        status_q |= Q(in_class=True, not_coming=False)
    if 'likely' in selected:
        status_q |= Q(contacted=True, no_answer=False, in_class=False, not_coming=False)
    if 'no_answer' in selected:
        status_q |= Q(no_answer=True, in_class=False, not_coming=False)
    return queryset.filter(status_q)


def _six_type_stats(term_id, who):
    """برای شش عنوان مبتنی بر فهرست: {کلید: (کل، تماس‌گرفته‌شده، پاسخگو نبود)}.

    «تماس‌گرفته‌شده» شامل پاسخ‌دهندگان و بی‌پاسخ‌ها است (فقط تماس‌نگرفته‌ها جزو پیشرفت نیستند)؛
    «پاسخگو نبود» فقط مواردی است که هنوز نیاز به تماس مجدد دارند.
    who: {'assigned_to_id': id} برای یک کارمند، یا {'assigned_to__isnull': False} برای همهٔ کارمندان.
    """
    from .dropout_progress import dropout_followup_ids
    from class_management.models import ClassSurveyResponse, DropoutExtractFollowUp, MissedExamFollowup
    stats = {}

    waiting = _waiting_followup_qs(who)
    from .class_match import matches_for_pending_leads, only_matching_enabled
    if only_matching_enabled():  # بی‌کلاس‌های تماس‌نگرفته موقتاً از آمار کنار می‌روند؛ تماس‌های قبلی می‌ماند
        waiting = waiting.filter(Q(pk__in=list(matches_for_pending_leads()))
                                 | Q(pk__in=NewLead.objects.filter(_waiting_done_q()).values('pk')))
    stats['waiting-list'] = _followup_count_triplet(
        waiting, _waiting_done_q(), Q(no_response=True), distinct=True,
    )

    latest_unregistered_note = UnregisteredStudentFollowup.objects.filter(student_id=OuterRef('pk')).order_by('-followed_up_at', '-id').values('note')[:1]
    unregistered = _apply_unregistered_status_filter(
        _unregistered_followup_qs(term_id, who),
    ).annotate(_latest_followup_note=Subquery(latest_unregistered_note))
    stats['unregistered'] = _followup_count_triplet(
        unregistered, _unregistered_done_q(),
        ~Q(not_coming=True) & _note_no_answer_q('_latest_followup_note'), distinct=False,
    )

    latest_debtor_note = DebtorFollowup.objects.filter(debtor_id=OuterRef('pk')).order_by('-followed_up_at', '-id').values('note')[:1]
    debtors = Debtor.objects.filter(_all_terms_debtors_q(term_id), **who).annotate(_latest_followup_note=Subquery(latest_debtor_note)).order_by('created_at', 'id')
    stats['debtors'] = _followup_count_triplet(
        debtors, _debtor_done_q(),
        ~Q(status=Debtor.Status.SETTLED) & ~Q(not_coming=True) & _note_no_answer_q('_latest_followup_note'),
        distinct=False,
    )

    dropout = DropoutExtractFollowUp.objects.filter(pk__in=dropout_followup_ids(term_id, who, exclude_refunded=True))
    stats['consecutive-dropouts'] = _followup_count_triplet(
        dropout, _dropout_done_q(), Q(no_answer=True) & ~Q(not_coming=True), distinct=False,
    )

    # ردیف‌های نظرسنجی تک‌تک ارجاع می‌شوند. فهرست‌های قدیمی/واردشده ممکن است ترم فهرست با ترم کلاس
    # فرق داشته باشد؛ پس ترم انتخابی از هر دو مسیر بررسی می‌شود.
    survey = ClassSurveyResponse.objects.filter(
        Q(survey_list__term_id=term_id) | Q(class_slot__term_id=term_id), **who,
    ).distinct()
    stats['class-survey'] = _followup_count_triplet(
        survey, _survey_done_q(), Q(call_status='no_answer', completed=False), distinct=True,
    )

    missed = MissedExamFollowup.objects.filter(term_id=term_id, **who)
    stats['missed-exam'] = _followup_count_triplet(
        missed, Q(completed=True) | Q(no_answer=True), Q(no_answer=True), distinct=False,
    )

    tested = _level_test_followup_qs(term_id, who)
    stats['level-test-unregistered'] = _followup_count_triplet(
        tested, _level_test_done_q(), Q(no_response=True, status=NewLead.Status.PENDING), distinct=True,
    )
    return stats


_RETRY_KINDS = ('waiting-list', 'unregistered', 'debtors', 'consecutive-dropouts', 'class-survey',
                'missed-exam', 'level-test-unregistered', 'weak-students')


class EmployeeFollowupProgressView(APIView):
    """تعداد کل و انجام‌شدهٔ پیگیری‌های قابل‌شمارش برای یک کارمند و ترم."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .level_test_followup import sync_level_test_leads
        run_in_background('level-test-sync', sync_level_test_leads)
        if not (can_edit_menu(request.user, 'followups') or can_edit_menu(request.user, 'new-leads')):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        employee_id, term_id = request.query_params.get('employee_id'), request.query_params.get('term_id')
        # employee_ids=1,2,3: آمار همهٔ کارمندان در یک درخواست (به‌روزرسانی ثبت‌نام‌ها فقط یک‌بار)
        many = request.query_params.get('employee_ids')
        if not (employee_id or many) or not term_id:
            return Response({'items': {}})
        try:
            term_id = int(term_id)
            ids = [int(i) for i in (many.split(',') if many else [employee_id]) if i]
        except (TypeError, ValueError):
            return Response({'error': 'شناسه کارمند یا ترم نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        _refresh_registrations(term_id)
        if many:
            return Response({'term_id': term_id, 'employees': {str(i): self._items(i, term_id) for i in ids}})
        return Response({'employee_id': ids[0], 'term_id': term_id, 'items': self._items(ids[0], term_id)})

    def _with_retries(self, items, employee_id, term_id):
        """درصد = (تماس اول + تماس مجدد) ÷ (همهٔ ردیف‌ها + کسانی که بار اول پاسخ ندادند)."""
        from class_management.models import Term
        from .followup_outcomes import retry_stats
        cache = self.__dict__.setdefault('_retry', {})
        term = Term.objects.filter(pk=term_id).first()
        for key, item in items.items():
            if key not in _RETRY_KINDS:
                continue
            if key not in cache:
                cache[key] = retry_stats(key, term) if term else {}
            stat = cache[key].get(employee_id) or {'done': 0, 'total': 0, 'left': 0, 'percent': 0}
            total, done = item['total'] + stat['total'], item['completed'] + stat['done']
            item.update(retry_total=stat['total'], retry_done=stat['done'], silent_left=stat['left'],
                        retry_percent=stat['percent'], percent=min(100, round(done * 100 / total)) if total else 0)
        return items

    def _items(self, employee_id, term_id):
        from class_management.models import WeakStudent, WeakStudentParentCall
        from .models import EmployeeFollowupDeadlineRule
        items = {}
        for key, (total, done, no_answer) in _six_type_stats(term_id, {'assigned_to_id': employee_id}).items():
            total, done = int(total), min(int(done), int(total))
            items[key] = {'total': total, 'completed': done, 'no_answer': int(no_answer), 'percent': round(done * 100 / total) if total else 0}

        # Weak-student parent calls are recorded per student/session; one student is one dashboard task.
        weak_assigned = EmployeeFollowupDeadlineRule.objects.filter(
            term_id=term_id, followup_type='weak-students', assigned_employees__id=employee_id,
        ).exists()
        if weak_assigned:
            # مخرج درصد: فقط کسانی که تماس لازم دارند (تکلیف تحویل نشده و هنوز در لیست فعال)
            # یا قبلاً با والدینشان تماس گرفته شده. سابقهٔ تماس‌ها بعد از خروج از لیست هم می‌ماند.
            from class_management.models import WeakStudentDelivery, WeakStudentSession
            needs_call = (Q(pk__in=WeakStudentSession.objects.filter(exercises_done=False).values('weak_id'))
                          | Q(pk__in=WeakStudentDelivery.objects.filter(status='not_delivered').values('weak_id')))
            called_any = Q(pk__in=WeakStudentParentCall.objects.values('weak_id'))
            weak_students = WeakStudent.objects.filter(term_id=term_id).filter(
                called_any | (Q(status=WeakStudent.Status.ACTIVE) & needs_call))
            latest_weak_call = WeakStudentParentCall.objects.filter(
                weak_id=OuterRef('pk'),
            ).order_by('-called_at', '-id')
            weak_students = weak_students.annotate(
                _latest_call_no_answer=Subquery(latest_weak_call.values('no_answer')[:1]),
            )
            # تماسِ همکار یا مدیر هم آن مورد را تمام‌شده می‌کند
            completed_weak = weak_students.filter(called_any)
            unanswered_weak = weak_students.filter(status=WeakStudent.Status.ACTIVE, _latest_call_no_answer=True)
            items['weak-students'] = {
                'total': weak_students.count(),
                'completed': completed_weak.count(),
                'no_answer': unanswered_weak.count(),
                'completed_ids': list(completed_weak.values_list('pk', flat=True)),
                'no_answer_ids': list(unanswered_weak.values_list('pk', flat=True)),
            }
        else:
            items['weak-students'] = {'total': 0, 'completed': 0, 'no_answer': 0, 'completed_ids': [], 'no_answer_ids': []}
        total = items['weak-students']['total']
        items['weak-students']['percent'] = round(items['weak-students']['completed'] * 100 / total) if total else 0
        return self._with_retries(items, employee_id, term_id)


def _all_terms_debtors_q(term_id):
    """بدهکاران پیگیری کارمندان: تسویه‌نشده‌ها از ابتدا تا ترم انتخابی + تسویه‌شده‌های همان ترم."""
    return Q(awaiting_registration=False) & _debtors_up_to_q(term_id) & (~Q(status=Debtor.Status.SETTLED) | Q(term_id=term_id))


def _debtors_up_to_q(term_id):
    """ترم‌هایی که از ترم انتخابی جلوتر نیستند (ردیف‌های قدیمیِ بدون ترم هم حساب می‌شوند)."""
    from class_management.models import Term
    term = Term.objects.filter(pk=term_id).first()
    if not term:
        return Q(term_id=term_id)
    return Q(term__start_date__lte=term.start_date) | Q(term__isnull=True)


def _level_test_done_q():
    return Q(followups__isnull=False) | Q(status__in=[NewLead.Status.CANCELLED, NewLead.Status.REGISTERED])


def _waiting_followup_qs(who):
    """فهرست فعال پیگیری لیست انتظار؛ کنسل‌شده‌ها و ثبت‌نام‌شده‌ها در آن نیستند."""
    return NewLead.objects.filter(**who).exclude(
        status__in=[NewLead.Status.CANCELLED, NewLead.Status.REGISTERED],
    )


def _waiting_done_q():
    return (Q(followup1_at__isnull=False) | Q(followup2_at__isnull=False)
            | Q(followups__isnull=False) | Q(no_response=True))


def _unregistered_followup_qs(term_id, who):
    """ثبت‌نام‌نشده‌های قابل پیگیری؛ ردیفِ تماس‌نگرفته‌ای که به جدول پایین رفته دیگر در فهرست کارمند نیست."""
    from class_management.withdrawals import hidden_codes, refunded_codes
    called = UnregisteredStudentFollowup.objects.values('student_id')
    return UnregisteredStudent.objects.filter(term_id=term_id, **who).exclude(
        national_code__in=refunded_codes(term_id),
    ).exclude(
        Q(national_code__in=hidden_codes(term_id)) & ~_unregistered_done_q(),
    ).exclude(
        status=UnregisteredStudent.Status.REGISTERED,
    ).filter(~Q(followup_category=UnregisteredStudent.FollowupCategory.WAITING) | Q(pk__in=called) | Q(not_coming=True)).order_by('created_at', 'id')


def _unregistered_done_q():
    return (Q(pk__in=UnregisteredStudentFollowup.objects.values('student_id'))
            | Q(contacted=True) | Q(no_answer=True) | Q(not_coming=True) | Q(in_class=True))


def _debtor_done_q():
    return (Q(pk__in=DebtorFollowup.objects.values('debtor_id'))
            | Q(status=Debtor.Status.SETTLED) | Q(not_coming=True))


def _dropout_done_q():
    return Q(contacted=True) | Q(no_answer=True) | Q(not_coming=True) | Q(in_class=True)


def _survey_done_q():
    return Q(completed=True) | Q(call_status__in=['answered', 'no_answer'])


def _level_test_followup_qs(term_id, who):
    return NewLead.objects.filter(lt_listed_at__isnull=False, term_id=term_id, **who).exclude(
        status=NewLead.Status.REGISTERED,
    )


def _refresh_registrations(term_id):
    """پیش از شمارش، ثبت‌نام‌های تازه از فهرست‌های پیگیری خارج می‌شوند."""
    import logging
    from django.core.cache import cache
    from .models import reconcile_unregistered_for_term
    from .services import auto_register_waiting_leads_throttled
    # چند درخواستِ هم‌زمانِ صفحه این تطبیق سنگین را تکرار نکنند
    if not cache.add(f'followup_refresh:{term_id}', 1, 30):
        return
    try:
        reconcile_unregistered_for_term(term_id)
        run_in_background('auto-register', auto_register_waiting_leads_throttled)
    except Exception:
        logging.getLogger(__name__).exception('followup registration refresh failed')


def _followup_querysets(term_id, employee_id=None):
    """برای هر عنوان: (کل ارجاع‌شده‌ها، ارجاع‌شده‌های انجام‌شده) در کل کارکنان."""
    from .dropout_progress import dropout_followup_ids
    from class_management.models import ClassSurveyResponse, DropoutExtractFollowUp, MissedExamFollowup
    who = {'assigned_to_id': employee_id} if employee_id else {'assigned_to__isnull': False}
    waiting = _waiting_followup_qs(who)
    unregistered = _apply_unregistered_status_filter(_unregistered_followup_qs(term_id, who))
    tested = _level_test_followup_qs(term_id, who)
    debtors = Debtor.objects.filter(_all_terms_debtors_q(term_id), **who)
    dropout = DropoutExtractFollowUp.objects.filter(pk__in=dropout_followup_ids(term_id, who, exclude_refunded=True))
    survey = ClassSurveyResponse.objects.filter(
        (Q(survey_list__term_id=term_id) | Q(class_slot__term_id=term_id)), **who,
    ).distinct()
    missed = MissedExamFollowup.objects.filter(term_id=term_id, **who)
    return {
        'waiting-list': (waiting, waiting.filter(_waiting_done_q()).distinct()),
        'unregistered': (unregistered, unregistered.filter(_unregistered_done_q())),
        'debtors': (debtors, debtors.filter(_debtor_done_q())),
        'consecutive-dropouts': (dropout, dropout.filter(_dropout_done_q())),
        'class-survey': (survey, survey.filter(_survey_done_q())),
        'missed-exam': (missed, missed.filter(Q(completed=True) | Q(no_answer=True))),
        'level-test-unregistered': (tested, tested.filter(_level_test_done_q()).distinct()),
    }


def _round_payload(round_obj):
    import jdatetime
    local = timezone.localtime(round_obj.completed_at)
    j = jdatetime.datetime.fromgregorian(datetime=local)
    completed_by = round_obj.completed_by
    completed_by_name = completed_by.get_full_name().strip() if completed_by else ''
    if not completed_by_name and completed_by:
        completed_by_name = completed_by.username
    return {
        'completed_at': round_obj.completed_at.isoformat(),
        'date': j.strftime('%Y/%m/%d'),
        'time': j.strftime('%H:%M'),
        'completed_by_name': completed_by_name,
    }


def _retry_left(key, term_id, total_qs):
    """«پاسخگو نبود»هایی که هنوز تماس دوم برایشان ثبت نشده است؛ صفر یعنی دور دوم هم تمام شده."""
    from class_management.models import Term
    from .followup_outcomes import NO_ANSWER, build_rows
    from .no_answer import retry_state
    term = Term.objects.filter(pk=term_id).first()
    if not term:
        return 0
    ids = set(total_qs.values_list('pk', flat=True))
    silent = {r['id'] for r in build_rows(key, term) if r['state'] == NO_ANSWER} & ids
    if key == 'unregistered':  # ردیف‌های لیست پایین هم هنوز بی‌پاسخ‌اند
        silent |= set(total_qs.filter(no_answer=True, not_coming=False).values_list('pk', flat=True))
    from class_management.withdrawals import hidden_ids
    silent -= hidden_ids(key, term.pk)
    first, again = retry_state(key, term, ids, silent)
    return len(first - again)


def _employee_stamp(term_id, key, employee_id):
    """اتمام کارِ ثبت‌شدهٔ کارمند در این ترم؛ تا ترم جدید پابرجاست (مگر مدیر ارجاع‌ها را بردارد)."""
    from .models import EmployeeFollowupRound
    stamp = EmployeeFollowupRound.objects.filter(
        term_id=term_id, followup_type=key, employee_id=employee_id, reset_by_admin=False,
    ).select_related('completed_by').order_by('completed_at').first()
    if stamp and stamp.closed_at:  # قبلاً با اضافه شدن ردیف تازه بسته شده بود
        stamp.closed_at, stamp.closed_by = None, None
        stamp.save(update_fields=['closed_at', 'closed_by'])
    return stamp


class EmployeeFollowupRoundView(APIView):
    """وقتی همهٔ مواردِ ارجاع‌شدهٔ یک عنوان پیگیری انجام شد، «تمام شد» با تاریخ و ساعت ثبت می‌شود؛
    با «شروع پیگیری جدید» ارجاع‌های آن عنوان پاک و عنوان برای ایجاد پیگیری تازه آماده می‌شود."""
    permission_classes = [IsAuthenticated]

    def _allowed(self, request):
        return can_edit_menu(request.user, 'followups') or can_edit_menu(request.user, 'new-leads')

    def get(self, request):
        from .level_test_followup import sync_level_test_leads
        run_in_background('level-test-sync', sync_level_test_leads)
        if not self._allowed(request):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            term_id = int(request.query_params.get('term_id'))
        except (TypeError, ValueError):
            return Response({'items': {}})
        _refresh_registrations(term_id)
        try:
            employee_id = int(request.query_params.get('employee_id')) if request.query_params.get('employee_id') else None
        except (TypeError, ValueError):
            employee_id = None
        return Response({'term_id': term_id, 'items': self._build(request, term_id, employee_id)})

    def _manage(self, request):
        """دکمه‌های مدیر: اتمام/فعال‌سازی مجدد (تکی یا گروهی) و بایگانی."""
        if request.user.role not in ('admin', 'office'):
            return Response({'error': 'فقط مدیر می‌تواند وضعیت اتمام و بایگانی را تغییر دهد'}, status=status.HTTP_403_FORBIDDEN)
        from .followup_state import save_archive, toggle
        from .models import EmployeeFollowupArchive
        action = request.data.get('action')
        try:
            # targets: برای فعال‌سازی گروهی از صفحهٔ بایگانی
            raw = request.data.get('targets') or [request.data]
            targets = [(int(t.get('term_id')), str(t.get('followup_type')),
                        int(t.get('employee_id')) if t.get('employee_id') else None) for t in raw]
        except (TypeError, ValueError, AttributeError):
            return Response({'error': 'ورودی نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        finished = str(request.data.get('finished', '')).lower() in ('1', 'true', 'yes', 'on')
        built, changed = {}, 0
        for term_id, key, employee_id in targets:
            if (term_id, employee_id) not in built:
                built[(term_id, employee_id)] = self._build(request, term_id, employee_id)
            item = built[(term_id, employee_id)].get(key)
            was_archived = EmployeeFollowupArchive.objects.filter(term_id=term_id, followup_type=key, employee_id=employee_id).exists()
            if action == 'archive':
                if not item or not item.get('finished'):
                    return Response({'error': 'فقط کارِ اتمام‌خورده بایگانی می‌شود'}, status=status.HTTP_400_BAD_REQUEST)
                save_archive(term_id, key, employee_id, item, request.user)
            else:
                if not was_archived and not (item and item.get('toggleable')):
                    return Response({'error': 'این کار هنوز اتمام نخورده است'}, status=status.HTTP_400_BAD_REQUEST)
                queryset = _followup_querysets(term_id).get(key)
                if queryset:
                    employee_ids = list(queryset[0].order_by().values_list('assigned_to_id', flat=True).distinct())
                else:
                    employee_ids = self._weak_ids(term_id) if key == 'weak-students' else []
                toggle(term_id, key, employee_id, finished, request.user, employee_ids)
            changed += 1
        return Response({'ok': True, 'changed': changed})

    def _build(self, request, term_id, employee_id):
        from .models import EmployeeFollowupRound
        filter_active = bool(_unregistered_status_filter_values())
        items = {}
        per_employee_qs = {}
        for key, (total_qs, done_qs) in _followup_querysets(term_id, employee_id).items():
            total, done = total_qs.count(), done_qs.count()
            filtered_unregistered = key == 'unregistered' and filter_active
            # فقط وقتی لازم است که همه تماس گرفته شده باشند
            no_answer = _retry_left(key, term_id, total_qs) if total > 0 and done >= total else 0
            open_round = EmployeeFollowupRound.objects.filter(term_id=term_id, followup_type=key, employee_id=employee_id, closed_at__isnull=True).select_related('completed_by').first()
            # «تمام شد»: همهٔ موارد تماس گرفته شده و همهٔ «پاسخگو نبود»ها هم یک بار دیگر پیگیری شده باشند.
            finished = total > 0 and done >= total and no_answer == 0
            if employee_id:
                if filtered_unregistered:
                    stored_round = None
                else:
                    stored_round = _employee_stamp(term_id, key, employee_id)
                    open_round = stored_round
                    finished = finished or open_round is not None
            if filtered_unregistered:
                # انتخاب فیلتر موقت است؛ مهر اتمامِ فهرست کامل نباید درصد زیرمجموعه را قفل کند.
                open_round = None
            if finished and open_round is None and not filtered_unregistered:
                open_round = EmployeeFollowupRound.objects.create(term_id=term_id, followup_type=key, employee_id=employee_id, completed_by=request.user)
            elif not finished and open_round is not None and not filtered_unregistered:
                # سابقهٔ آخرین تکمیل حفظ می‌شود؛ فقط با ارجاع/دستور جدید این دور بسته می‌شود.
                open_round.closed_at = timezone.now()
                open_round.closed_by = request.user
                open_round.save(update_fields=['closed_at', 'closed_by'])
                open_round = None
            payload = {'total': total, 'completed': min(done, total), 'no_answer': no_answer, 'all_contacted': total > 0 and done >= total, 'finished': finished, **(_round_payload(open_round) if open_round else {})}
            if not employee_id:
                employee_ids = list(total_qs.order_by().values_list('assigned_to_id', flat=True).distinct())
                employee_items = []
                for assigned_employee_id in employee_ids:
                    if assigned_employee_id not in per_employee_qs:
                        per_employee_qs[assigned_employee_id] = _followup_querysets(term_id, assigned_employee_id)
                    employee_total_qs, employee_done_qs = per_employee_qs[assigned_employee_id][key]
                    employee_total, employee_done = employee_total_qs.count(), employee_done_qs.count()
                    if employee_total <= 0 or not assigned_employee_id:
                        continue
                    employee_filtered_unregistered = key == 'unregistered' and filter_active
                    employee_round = None if employee_filtered_unregistered else _employee_stamp(term_id, key, assigned_employee_id)
                    employee_no_answer = _retry_left(key, term_id, employee_total_qs)
                    employee_finished = (employee_done >= employee_total and employee_no_answer == 0) if employee_filtered_unregistered else (employee_round is not None or (employee_done >= employee_total and employee_no_answer == 0))
                    if employee_finished and employee_round is None and not employee_filtered_unregistered:
                        employee_round = EmployeeFollowupRound.objects.create(
                            term_id=term_id, followup_type=key, employee_id=assigned_employee_id,
                            completed_by=request.user,
                        )
                    if employee_round:
                        employee_items.append({
                            'employee_id': assigned_employee_id,
                            'total': employee_total,
                            'completed': min(employee_done, employee_total),
                            'no_answer': employee_no_answer,
                            **_round_payload(employee_round),
                        })
                payload['employee_completions'] = employee_items
            items[key] = payload
        weak = self._weak_item(term_id, employee_id)
        if weak:
            items['weak-students'] = weak
        from .followup_state import apply_states
        return apply_states(items, term_id, employee_id)

    def _weak_ids(self, term_id):
        from .models import EmployeeFollowupDeadlineRule
        ids = EmployeeFollowupDeadlineRule.objects.filter(term_id=term_id, followup_type='weak-students').values_list('assigned_employees__id', flat=True)
        return sorted({i for i in ids if i})

    def _weak_item(self, term_id, employee_id):
        """لیست دانش‌آموزان ضعیف ارجاع تک‌تک ندارد؛ اتمامش از درصد پیشرفت مسئولان به‌دست می‌آید."""
        ids = [i for i in self._weak_ids(term_id) if not employee_id or i == employee_id]
        if not ids:
            return None
        item = EmployeeFollowupProgressView()._items(ids[0], term_id)['weak-students']
        total, done = item['total'], item['completed']
        payload = {'total': total, 'completed': done, 'no_answer': 0, 'all_contacted': total > 0 and done >= total,
                   'finished': total > 0 and item.get('percent') == 100}
        if not employee_id:
            payload['employee_completions'] = []
        return payload

    def post(self, request):
        if not self._allowed(request):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        try:
            term_id = int(request.data.get('term_id'))
        except (TypeError, ValueError):
            return Response({'error': 'ترم نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        key = request.data.get('followup_type')
        try:
            employee_id = int(request.data.get('employee_id')) if request.data.get('employee_id') else None
        except (TypeError, ValueError):
            return Response({'error': 'کارمند نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        querysets = _followup_querysets(term_id, employee_id)
        if key not in querysets:
            return Response({'error': 'عنوان پیگیری نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        total_qs, done_qs = querysets[key]
        force_clear = request.data.get('action') == 'clear'  # برداشتن ارجاع‌ها حتی وقتی صددرصد انجام نشده است
        if total_qs.count() == 0:
            return Response({'error': 'موردی برای برداشتن ارجاع نیست'}, status=status.HTTP_400_BAD_REQUEST)
        if not force_clear:
            if done_qs.count() < total_qs.count():
                return Response({'error': 'این پیگیری هنوز تمام نشده است'}, status=status.HTTP_400_BAD_REQUEST)
            pending_no_answer = _retry_left(key, term_id, total_qs)
            if pending_no_answer:
                return Response({'error': f'{pending_no_answer} مورد پاسخگو نبوده و هنوز نیاز به تماس مجدد دارد؛ بعد از تماس مجدد می‌توانید بایگانی کنید'}, status=status.HTTP_400_BAD_REQUEST)
        from .models import EmployeeFollowupRound
        employee_ids = list(total_qs.order_by().values_list('assigned_to_id', flat=True).distinct())
        with transaction.atomic():
            cleared_ids = list(total_qs.values_list('pk', flat=True))
            total_qs.model.objects.filter(pk__in=cleared_ids).update(assigned_to=None)
            cleared = len(cleared_ids)
            if key == 'consecutive-dropouts':  # نسخه‌های دیگرِ همین ارجاع‌ها هم برداشته می‌شوند
                who = {'assigned_to_id': employee_id} if employee_id else {'assigned_to__isnull': False}
                total_qs.model.objects.filter(term_id=term_id, **who).update(assigned_to=None)
            rounds = EmployeeFollowupRound.objects.filter(term_id=term_id, followup_type=key)
            if employee_id:
                rounds = rounds.filter(employee_id=employee_id)
            rounds.filter(closed_at__isnull=True).update(closed_at=timezone.now(), closed_by=request.user)
            rounds.update(reset_by_admin=True)
            from .models import EmployeeFollowupState
            states = EmployeeFollowupState.objects.filter(term_id=term_id, followup_type=key)
            (states.filter(employee_id=employee_id) if employee_id else states).delete()
        labels = {
            'unregistered': 'ثبت‌نام‌نکرده‌ها', 'debtors': 'بدهکاران', 'waiting-list': 'لیست انتظار',
            'consecutive-dropouts': 'ریزشی‌های متوالی', 'class-survey': 'نظرسنجی کلاس‌ها',
            'graduate-information': 'ارسال و دریافت اطلاعات فارغ‌التحصیلان', 'library': 'پیگیری کتابخانه',
            'weak-students': 'اخذ لیست دانش‌آموزان ضعیف', 'missed-exam': 'پیگیری دانش‌آموزانی که امتحان نداده‌اند',
            'level-test-unregistered': 'پیگیری افراد تعیین سطح شده و ثبت‌نام نکرده',
        }
        _delete_followup_notices(labels.get(key, key), employee_ids)
        return Response({'ok': True, 'cleared': cleared})


class EmployeeFollowupPauseView(APIView):
    """غیرفعال‌سازی/فعال‌سازی مجدد موقت هر عنوان پیگیری در یک ترم (فقط مدیر)؛ برای کارمندان هم اعمال می‌شود."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not (can_edit_menu(request.user, 'followups') or can_edit_menu(request.user, 'new-leads')):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from .models import EmployeeFollowupPause
        try:
            term_id = int(request.query_params.get('term_id'))
        except (TypeError, ValueError):
            return Response({'items': {}, 'can_manage': request.user.role in ('admin', 'office')})
        items = {p.followup_type: True for p in EmployeeFollowupPause.objects.filter(term_id=term_id)}
        employee_id = request.query_params.get('employee_id')
        if employee_id and str(employee_id).isdigit():
            from .models import EmployeeFollowupEmployeePause
            items.update({p.followup_type: True for p in EmployeeFollowupEmployeePause.objects.filter(term_id=term_id, employee_id=employee_id)})
        return Response({'items': items, 'can_manage': request.user.role in ('admin', 'office')})

    def post(self, request):
        if request.user.role not in ('admin', 'office'):
            return Response({'error': 'فقط مدیر می‌تواند پیگیری را موقتاً غیرفعال یا فعال کند'}, status=status.HTTP_403_FORBIDDEN)
        from .models import EmployeeFollowupPause, EmployeeFollowupDeadlineRule
        try:
            term_id = int(request.data.get('term_id'))
        except (TypeError, ValueError):
            return Response({'error': 'ترم نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        key = request.data.get('followup_type')
        if key not in dict(EmployeeFollowupDeadlineRule.FollowupType.choices):
            return Response({'error': 'عنوان پیگیری نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        paused = str(request.data.get('paused', '')).lower() in ('1', 'true', 'yes', 'on')
        employee_id = request.data.get('employee_id')
        if employee_id:  # فقط همین کارمند؛ روی کارت کلی و بقیه اثری ندارد
            from .models import EmployeeFollowupEmployeePause
            if not str(employee_id).isdigit():
                return Response({'error': 'کارمند نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
            if not paused and EmployeeFollowupPause.objects.filter(term_id=term_id, followup_type=key).exists():
                return Response({'error': 'این کار به‌صورت کلی متوقف است؛ از کارت کلی (بدون انتخاب کارمند) فعالش کنید'}, status=status.HTTP_400_BAD_REQUEST)
            mine = EmployeeFollowupEmployeePause.objects.filter(term_id=term_id, followup_type=key, employee_id=employee_id)
            if not paused:
                mine.delete()
            elif not mine.exists():
                EmployeeFollowupEmployeePause.objects.create(term_id=term_id, followup_type=key, employee_id=employee_id)
            return Response({'ok': True, 'paused': paused})
        if not paused:  # فعال‌سازی کلی، توقف‌های تکی را هم برمی‌دارد
            from .models import EmployeeFollowupEmployeePause
            EmployeeFollowupEmployeePause.objects.filter(term_id=term_id, followup_type=key).delete()
        if paused:
            EmployeeFollowupPause.objects.get_or_create(term_id=term_id, followup_type=key, defaults={'paused_by': request.user})
        else:
            EmployeeFollowupPause.objects.filter(term_id=term_id, followup_type=key).delete()
        return Response({'ok': True, 'paused': paused})


class EmployeeFollowupArchiveView(APIView):
    """فهرست برگه‌های بایگانی؛ کارمند عادی فقط برگه‌های خودش را می‌بیند."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not (can_edit_menu(request.user, 'followups') or can_edit_menu(request.user, 'new-leads')):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from .followup_state import archive_rows
        manager = request.user.role in ('admin', 'office')
        rows = archive_rows()
        if not manager:
            rows = [r for r in rows if r['employee_id'] == request.user.id]
        return Response({'items': rows, 'can_manage': manager})


def _term_session15(term):
    """تاریخ جلسهٔ ۱۵ ترم (دیرترین بین الگوهای روز)؛ بدون کلاس = پایان ترم."""
    from class_management.attendance import session_dates_for_slot, DEFAULT_SESSION_COUNT
    from class_management.models import ClassSlot
    patterns = {slot.day_type: slot for slot in ClassSlot.objects.filter(term=term).select_related('term')}
    found = []
    for slot in patterns.values():
        dates = session_dates_for_slot(slot, DEFAULT_SESSION_COUNT)
        if len(dates) >= DEFAULT_SESSION_COUNT:
            found.append(dates[DEFAULT_SESSION_COUNT - 1])
    return max(found) if found else term.end_date


def _term_session_numbers(term):
    """{تاریخ: شمارهٔ جلسه} برای روزهای زوج و فرد (تعطیلات رسمی ترم لحاظ می‌شود)."""
    from class_management.attendance import session_dates_for_slot, DEFAULT_SESSION_COUNT
    from class_management.models import ClassSlot
    numbers = {}
    for day_type in ('even', 'odd'):
        dates = session_dates_for_slot(ClassSlot(term=term, day_type=day_type), DEFAULT_SESSION_COUNT)
        numbers.update({day.isoformat(): index for index, day in enumerate(dates, start=1)})
    return numbers


def followup_main_term():
    """ترم اصلی پیگیری (همان پیش‌فرض صفحه‌ها)."""
    from class_management.models import Term, get_current_term
    from django.utils import timezone
    current = get_current_term()
    today = timezone.localdate()
    ordered = Term.objects.filter(start_date__isnull=False).order_by('start_date', 'id')
    # فهرست ترم جاری تا سه روز مانده به شروع ترم بعد فعال می‌ماند؛ در همان روز
    # (شامل مرز) ترم بعد اصلی می‌شود و ترم قبلی به آرشیو منتقل می‌شود.
    next_term = ordered.filter(start_date__gt=today).first()
    if next_term and (next_term.start_date - today).days <= 3:
        followup_main = next_term
    else:
        followup_main = ordered.filter(start_date__lte=today).order_by('-start_date', '-id').first() or ordered.first()
        # از تاریخ جلسهٔ ۱۵ ترم جاری (آخرین کلاس‌های ترم) به بعد، ترم پیش‌فرض ترم آینده می‌شود
        try:
            if followup_main and followup_main.start_date <= today:
                from class_management.attendance import session_dates_for_slot, DEFAULT_SESSION_COUNT
                from class_management.models import ClassSlot
                last15 = None
                for slot in ClassSlot.objects.filter(term=followup_main).select_related('term'):
                    dates = session_dates_for_slot(slot, DEFAULT_SESSION_COUNT)
                    if len(dates) >= DEFAULT_SESSION_COUNT and (last15 is None or dates[DEFAULT_SESSION_COUNT - 1] > last15):
                        last15 = dates[DEFAULT_SESSION_COUNT - 1]
                following = ordered.filter(start_date__gt=followup_main.start_date).first()
                if last15 and today >= last15 and following:
                    followup_main = following
        except Exception:
            pass
    return followup_main


class EmployeeFollowupTermListView(APIView):
    """فهرست ترم‌ها برای Hub پیگیری، با همان مجوزهای دسترسی به پیگیری‌ها."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not (can_edit_menu(request.user, 'followups') or can_edit_menu(request.user, 'new-leads')):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        from class_management.models import Term, get_current_term
        from django.utils import timezone
        current = get_current_term()
        ordered = Term.objects.filter(start_date__isnull=False).order_by('start_date', 'id')
        today = timezone.localdate()
        followup_main = followup_main_term()
        return Response([
            {
                'id': term.id, 'year': term.year, 'term_number': term.term_number,
                'title': term.title, 'start_date': term.start_date.isoformat(),
                'end_date': term.end_date.isoformat(),
                'start_date_jalali': term.start_date_jalali,
                'end_date_jalali': term.end_date_jalali,
                'is_current': bool(current and term.id == current.id),
                'is_followup_main': bool(followup_main and term.id == followup_main.id),
                'session15_date': _term_session15(term).isoformat(),
                'sessions': _term_session_numbers(term),
            }
            for term in Term.objects.all().order_by('-start_date', '-id')
        ])


class ClearFollowupLabelsView(APIView):
    """
    POST {term?}: برداشتن برچسب همهٔ ردیف‌ها در هر دو جدول.
    - جدول بالا (ثبت‌نام‌نشده‌ها و بدهکاران): برچسب «شهریه نداده/ریزشی» برداشته می‌شود (none)
    - جدول پایین (منتظر ثبت‌نام): برچسب ردیف‌های برگشته به لیست پایین برداشته می‌شود
    فقط برچسب عوض می‌شود؛ خودِ افراد، وضعیت و پیگیری‌هایشان دست‌نخورده می‌ماند.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not can_edit_menu(request.user, "followups"):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        term_id = request.data.get('term')
        students = UnregisteredStudent.objects.all()
        debtors = Debtor.objects.all()
        if term_id not in (None, ''):
            students = students.filter(term_id=term_id)
            debtors = debtors.filter(term_id=term_id)
        Cat = UnregisteredStudent.FollowupCategory
        top = students.exclude(followup_category__in=[Cat.WAITING, Cat.NONE]).update(followup_category=Cat.NONE)
        bottom = students.filter(followup_category=Cat.WAITING).exclude(category_before_move='none').update(category_before_move='none')
        top_debtors = debtors.exclude(followup_category=Debtor.FollowupCategory.NONE).update(followup_category=Debtor.FollowupCategory.NONE)
        return Response({'top': top + top_debtors, 'bottom': bottom})


class WaitingTransferView(APIView):
    """
    انتقال گروهیِ «منتظر ثبت‌نام» ← «پیگیری ثبت‌نام‌نشده‌ها» در یک درخواست.
    هر ردیف جدا و داخل try/except پردازش می‌شود؛ خطای یک نفر هرگز کل انتقال را خراب نمی‌کند (خطای ۵۰۰ نمی‌دهد) و
    دلیل دقیق شکست هر نفر برگردانده می‌شود.
    ورودی: {term: <id>, rows: [{student_name, national_code, phone, class_level, gender}]}
    خروجی: {moved, already, marked, failures: [{name, reason}]}
    """
    permission_classes = [IsAuthenticated]
    NOTE = 'منتقل‌شده از فهرست منتظر ثبت‌نام — نیازمند پیگیری'
    BATCH_PREFIX = '__WAITING_TRANSFER_BATCH_'

    def post(self, request):
        from django.db import transaction, IntegrityError
        import re
        from uuid import uuid4
        from datetime import timedelta
        if isinstance(request.data, dict) and (
            request.data.get('restore_last_waiting')
            or request.data.get('restore_last_waiting_preview')
        ):
            if request.user.role not in ('admin', 'office', 'employee') and not can_edit_menu(request.user, 'followups'):
                return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
            from class_management.models import Term
            term_id = request.data.get('term')
            term = Term.objects.filter(pk=term_id).first() if term_id not in (None, '') else get_current_term()
            if term is None:
                return Response({'error': 'ترم مقصد پیدا نشد'}, status=status.HTTP_400_BAD_REQUEST)
            active_rows = UnregisteredStudent.objects.filter(term=term, status=UnregisteredStudent.Status.TRACKING)
            requested_marker = str(request.data.get('restore_batch_marker') or '').strip()
            latest = active_rows.filter(row_description__contains=requested_marker).order_by('-created_at', '-id').first() if requested_marker else None
            # در مرحلهٔ تأیید، فقط همان گروهی که پیش‌نمایش شده قابل بازگردانی است؛
            # هرگز در صورت حذف/تغییر گروه، به‌صورت خاموش سراغ گروه جدیدتر نرو.
            if requested_marker and not latest:
                return Response({'restored': 0, 'message': 'گروه پیش‌نمایش‌داده‌شده دیگر در فهرست فعال نیست؛ پیش‌نمایش را دوباره بگیرید.'})
            if not latest:
                latest = active_rows.filter(row_description__contains=self.BATCH_PREFIX).order_by('-created_at', '-id').first()
            if not latest:
                latest = active_rows.filter(row_description__contains=self.NOTE).order_by('-created_at', '-id').first()
            if not latest:
                return Response({'restored': 0, 'message': 'آخرین گروه انتقال‌یافته پیدا نشد'})
            match = re.search(r'__WAITING_TRANSFER_BATCH_[0-9a-f]+__', latest.row_description or '')
            marker = match.group(0) if match else None
            if marker:
                rows = list(active_rows.filter(
                    row_description__contains=marker,
                ).prefetch_related('followups', 'reported_slot'))
            else:
                # سازگاری با انتقال‌های قدیمی که هنوز شناسهٔ گروه نداشتند؛
                # فقط رکوردهای حداکثر ۱۰ ثانیهٔ آخرِ همان انتقال انتخاب می‌شوند.
                rows = list(active_rows.filter(
                    row_description__contains=self.NOTE,
                    created_at__gte=latest.created_at - timedelta(seconds=10),
                ).prefetch_related('followups', 'reported_slot'))
            if request.data.get('restore_last_waiting_preview'):
                preview = []
                for item in rows:
                    slot = getattr(item, 'reported_slot', None)
                    preview.append({
                        'id': item.id,
                        'name': f'{item.first_name} {item.last_name}'.strip(),
                        'phone': item.phone or '',
                        'national_code': item.national_code or '',
                        'class_level': item.class_level or '',
                        'destination_class': getattr(slot, 'number', None) or 'مشخص نشده',
                        'destination_day': getattr(slot, 'day_display', None) or getattr(slot, 'day', None) or 'مشخص نشده',
                        'transferred_at': item.created_at_jalali or 'نامشخص',
                    })
                return Response({'preview': preview, 'count': len(preview), 'batch_marker': marker or ''})
            restored = 0
            for item in rows:
                description = (item.row_description or '').replace(marker or '', '').replace(self.NOTE, '')
                description = '\n'.join(line.strip() for line in description.splitlines() if line.strip()).strip()
                if not item.followups.exists() and not description:
                    item.delete()
                else:
                    item.row_description = description
                    item.save(update_fields=['row_description', 'updated_at'])
                restored += 1
            return Response({'restored': restored, 'message': 'آخرین گروه به فهرست منتظر ثبت‌نام بازگردانده شد'})
        if request.user.role not in ('admin', 'office', 'employee') and not can_edit_menu(request.user, 'followups'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        rows = request.data.get('rows') or []
        if not isinstance(rows, list) or not rows:
            return Response({'error': 'هیچ ردیفی ارسال نشد'}, status=status.HTTP_400_BAD_REQUEST)
        term = None
        term_id = request.data.get('term')
        if term_id not in (None, ''):
            from class_management.models import Term
            term = Term.objects.filter(pk=term_id).first()
        if term is None:
            term = get_current_term()
        digits = lambda v: ''.join(ch for ch in str(v or '').translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789')) if ch.isdigit())
        moved = already = marked = 0
        failures = []
        duplicates = []
        batch_marker = f'{self.BATCH_PREFIX}{uuid4().hex}__'
        for raw in rows[:500]:
            raw = raw if isinstance(raw, dict) else {}
            parts = str(raw.get('student_name') or '').strip().split()
            first = (parts.pop(0) if parts else 'نامشخص')[:150]
            last = (' '.join(parts) or 'نامشخص')[:150]
            label = f'{first} {last}'.strip()
            national, phone = digits(raw.get('national_code'))[:20], digits(raw.get('phone'))[:20]
            level = (str(raw.get('class_level') or '').strip() or 'نامشخص')[:50]
            gender = raw.get('gender') if raw.get('gender') in ('male', 'female') else ''
            try:
                with transaction.atomic():
                    prefix = build_person_key(national, phone, first, last) + '|level:'
                    existing = UnregisteredStudent.objects.filter(term=term, identity_key__startswith=prefix).order_by('-created_at', '-id').first()
                    if existing:
                        already += 1
                        if existing.status != UnregisteredStudent.Status.REGISTERED:
                            if existing.followup_category != UnregisteredStudent.FollowupCategory.WAITING:
                                # فرد از قبل در لیست بالا هست؛ ثبت دوباره نمی‌شود و فقط هشدار برمی‌گردد (یک فرد = یک جدول)
                                duplicates.append(label)
                            else:
                                if self.NOTE not in (existing.row_description or ''):
                                    existing.row_description = f'{existing.row_description}\n{self.NOTE}\n{batch_marker}'.strip()
                                before = existing.category_before_move
                                existing.followup_category = before if before in ('unpaid', 'dropout', 'none') else UnregisteredStudent.FollowupCategory.DROPOUT
                                existing.category_before_move = ''
                                existing.move_direction, existing.moved_at = 'up', timezone.now()
                                existing.save()
                                from .followup_sync import mark_moved, pull_from_dropout
                                if not pull_from_dropout(existing, request.user):
                                    mark_moved(existing, 'انتقال دستی از لیست پایین به بالا', request.user)
                                marked += 1
                        continue
                    created = UnregisteredStudent.objects.create(
                        first_name=first, last_name=last, class_level=level, national_code=national, phone=phone,
                        term=term, row_description=f'{self.NOTE}\n{batch_marker}', gender=gender, submitted_by=request.user,
                        followup_category=UnregisteredStudent.FollowupCategory.DROPOUT,
                        move_direction='up', moved_at=timezone.now(),
                    )
                    from .followup_sync import mark_moved, pull_from_dropout
                    if not pull_from_dropout(created, request.user):
                        mark_moved(created, 'انتقال دستی از لیست پایین به بالا', request.user)
                    moved += 1
            except IntegrityError:
                already += 1
            except Exception as exc:  # noqa: BLE001 — دلیل شکست هر فرد گزارش می‌شود، نه خطای ۵۰۰
                failures.append({'name': label, 'reason': f'{type(exc).__name__}: {str(exc)[:120]}'})
                continue
            # ساخت/تطبیق حساب زبان‌آموز (مثل ثبت دستی)؛ شکست آن نباید انتقال را خراب کند
            try:
                from accounts.services import sync_student_from_lead
                sync_student_from_lead(first_name=first, last_name=last, phone=phone, national_code=national, language_level=level)
            except Exception:  # noqa: BLE001
                pass
        return Response({'moved': moved, 'already': already, 'marked': marked, 'failures': failures, 'duplicates': duplicates})


# نام دیگری که core/urls.py شما به آن اشاره می‌کند (همان انتقال گروهی منتظر ثبت‌نام)
SelectedWaitingTransferView = WaitingTransferView


class EmployeeFollowupActiveView(APIView):
    """GET: تعداد پیگیری‌های فعال (برای شمارندهٔ دکمهٔ صفحهٔ اصلی).

    شمارنده از «موارد فعالِ واقعی» می‌آید (موعدرسیده و تمام‌نشده، به‌علاوهٔ عنوان‌های
    دارای ردیفِ ارجاع‌شدهٔ انجام‌نشده برای همین کاربر)؛ پایان بازهٔ موعد آن را خاموش نمی‌کند.
    هم‌زمان تخصیص خودکارِ موعدرسیده‌های بدون ارجاع (فقط داخل بازهٔ موعد) اجرا می‌شود.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .followup_auto import active_followup_count, throttled_auto_assign
        if request.user.role not in ('admin', 'office', 'employee', 'evaluator'):
            return Response({'count': 0, 'items': []})
        from .level_test_followup import sync_level_test_leads
        run_in_background('level-test-sync', sync_level_test_leads)
        created = throttled_auto_assign()
        from .followup_titles import followup_titles
        labels = followup_titles()
        count, pairs = active_followup_count(request.user)
        from class_management.models import Term
        term_titles = {t.id: t.title for t in Term.objects.filter(id__in=[p[0] for p in pairs])}
        items = [{'term_id': term_id, 'term_title': term_titles.get(term_id, ''), 'followup_type': ftype,
                  'title': labels.get(ftype, ftype)}
                 for term_id, ftype in sorted(pairs)]
        return Response({'count': count, 'items': items, 'auto_assigned': len(created)})


class WaitingListFollowupSettingView(APIView):
    """کلید «فقط افراد دارای کلاس مناسب» در پیگیری لیست انتظار."""
    permission_classes = [IsAuthenticated]

    def _payload(self, request):
        from .class_match import matches_for_pending_leads, only_matching_enabled
        pending = NewLead.objects.filter(status=NewLead.Status.PENDING, lt_listed_at__isnull=True)
        matching = pending.filter(pk__in=list(matches_for_pending_leads())).count()
        return {'only_matching': only_matching_enabled(), 'pending': pending.count(), 'matching': matching,
                'can_manage': request.user.role in ('admin', 'office')}

    def get(self, request):
        return Response(self._payload(request))

    def post(self, request):
        if request.user.role not in ('admin', 'office'):
            return Response({'error': 'فقط مدیر می‌تواند این تنظیم را تغییر دهد'}, status=status.HTTP_403_FORBIDDEN)
        from .models import WaitingListFollowupSetting
        value = str(request.data.get('only_matching', '')).lower() in ('1', 'true', 'yes', 'on')
        WaitingListFollowupSetting.objects.update_or_create(pk=1, defaults={'only_matching': value, 'updated_by': request.user})
        return Response(self._payload(request))


class UnregisteredFollowupStatusFilterView(APIView):
    """تنظیم سراسری سه وضعیت فهرست ثبت‌نام‌نشده‌ها؛ کارمندان فقط آن را می‌خوانند."""
    permission_classes = [IsAuthenticated]

    def _payload(self, request):
        return {'filters': _unregistered_status_filter_values(),
                'can_manage': request.user.role in ('admin', 'office')}

    def get(self, request):
        if not can_edit_menu(request.user, 'followups'):
            return Response({'error': 'دسترسی ندارید'}, status=status.HTTP_403_FORBIDDEN)
        return Response(self._payload(request))

    def post(self, request):
        if request.user.role not in ('admin', 'office'):
            return Response({'error': 'فقط مدیر می‌تواند این تنظیم را تغییر دهد'}, status=status.HTTP_403_FORBIDDEN)
        raw = request.data.get('filters', [])
        if not isinstance(raw, list):
            return Response({'error': 'فهرست فیلترها نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)
        selected = [value for value in UNREGISTERED_STATUS_FILTER_OPTIONS if value in raw]
        from .models import UnregisteredFollowupStatusFilter
        UnregisteredFollowupStatusFilter.objects.update_or_create(
            pk=1, defaults={'selected_statuses': selected, 'updated_by': request.user},
        )
        return Response(self._payload(request))
