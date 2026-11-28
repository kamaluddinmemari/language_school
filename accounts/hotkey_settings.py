import json

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import UserHotkeySetting

MAX_HOTKEYS = 200
DAILY_TASK_SETTINGS_KEYS = {
    'alertSettings',
    'compactChat',
    'displayMode',
    'chatThemes',
    'chatRepeatSettings',
    'taskAlertPreferences',
    'buttonTitle',
    'stars',
}
MAX_DAILY_TASK_SETTINGS_BYTES = 128000


def _clean_hotkeys(raw):
    """فقط فیلدهای مجاز و طول‌های معقول نگه داشته می‌شود."""
    cleaned = []
    for item in (raw if isinstance(raw, list) else [])[:MAX_HOTKEYS]:
        if not isinstance(item, dict):
            continue
        cleaned.append({
            'id': str(item.get('id') or '')[:40],
            'combo': str(item.get('combo') or '')[:60],
            'target': str(item.get('target') or '')[:80],
            'path': str(item.get('path') or '')[:300],
            'label': str(item.get('label') or '')[:80],
        })
    return cleaned


def _clean_daily_task_settings(raw):
    if not isinstance(raw, dict):
        raise ValueError('daily_task_settings باید یک شیء باشد')

    cleaned = {key: value for key, value in raw.items() if key in DAILY_TASK_SETTINGS_KEYS}
    for key in ('alertSettings', 'chatThemes', 'chatRepeatSettings', 'taskAlertPreferences'):
        if key in cleaned and not isinstance(cleaned[key], dict):
            raise ValueError(f'{key} باید یک شیء باشد')

    if 'compactChat' in cleaned and not isinstance(cleaned['compactChat'], bool):
        raise ValueError('compactChat باید مقدار بولی باشد')
    if 'displayMode' in cleaned and cleaned['displayMode'] not in ('chat', 'normal'):
        raise ValueError('displayMode نامعتبر است')
    if 'buttonTitle' in cleaned:
        if not isinstance(cleaned['buttonTitle'], str):
            raise ValueError('buttonTitle باید متن باشد')
        cleaned['buttonTitle'] = cleaned['buttonTitle'][:80]
    if 'stars' in cleaned:
        if not isinstance(cleaned['stars'], list):
            raise ValueError('stars باید فهرست باشد')
        cleaned['stars'] = [str(value)[:80] for value in cleaned['stars'][:1000]]

    for key in ('chatThemes', 'chatRepeatSettings', 'taskAlertPreferences'):
        if key in cleaned and len(cleaned[key]) > 1000:
            raise ValueError(f'{key} بیش از حد بزرگ است')
    try:
        size = len(json.dumps(cleaned, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
    except (TypeError, ValueError):
        raise ValueError('تنظیمات شامل دادهٔ JSON معتبر نیست')
    if size > MAX_DAILY_TASK_SETTINGS_BYTES:
        raise ValueError('حجم تنظیمات روزانه بیش از حد مجاز است')
    return cleaned


def _merge_daily_task_settings(current, patch):
    merged = dict(current or {})
    for key, value in patch.items():
        if key in ('alertSettings', 'chatThemes', 'chatRepeatSettings', 'taskAlertPreferences') and isinstance(merged.get(key), dict) and isinstance(value, dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


def _settings_payload(obj):
    return {
        'hotkeys': obj.hotkeys,
        'toast_enabled': obj.toast_enabled,
        'sound_enabled': obj.sound_enabled,
        'initialized': True,
        'daily_task_settings': obj.daily_task_settings or {},
        'daily_task_settings_initialized': bool(obj.daily_task_settings),
    }


class HotkeySettingView(APIView):
    """GET/PUT تنظیمات کاربر جاری را روی سرور ذخیره می‌کند تا بین دستگاه‌های همان حساب مشترک باشد."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        obj = UserHotkeySetting.objects.filter(user=request.user).first()
        if not obj:
            return Response({
                'hotkeys': [],
                'toast_enabled': True,
                'sound_enabled': True,
                'initialized': False,
                'daily_task_settings': {},
                'daily_task_settings_initialized': False,
            })
        return Response(_settings_payload(obj))

    def put(self, request):
        obj, _created = UserHotkeySetting.objects.get_or_create(user=request.user)
        if 'hotkeys' in request.data:
            obj.hotkeys = _clean_hotkeys(request.data.get('hotkeys'))
        if 'toast_enabled' in request.data:
            obj.toast_enabled = bool(request.data.get('toast_enabled'))
        if 'sound_enabled' in request.data:
            obj.sound_enabled = bool(request.data.get('sound_enabled'))
        if 'daily_task_settings' in request.data:
            try:
                patch = _clean_daily_task_settings(request.data.get('daily_task_settings'))
            except ValueError as exc:
                return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            obj.daily_task_settings = _merge_daily_task_settings(obj.daily_task_settings, patch)
        obj.save()
        return Response(_settings_payload(obj), status=status.HTTP_200_OK)
