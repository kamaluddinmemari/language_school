from rest_framework import serializers
from django.contrib.auth.password_validation import validate_password
from django.db import IntegrityError
from .models import User, PriceSetting, AppearanceSettings, AttendanceAccessSettings, AppAccessSettings, MobileMenuVisibility
from .validators import username_validator, password_validator


class RegisterSerializer(serializers.ModelSerializer):
    """ثبت‌نام عمومی — همیشه با نقش دانش‌آموز (نقش از سمت کاربر قابل تغییر نیست)"""

    password = serializers.CharField(
        write_only=True,
        required=True,
        validators=[validate_password, password_validator]
    )
    password2 = serializers.CharField(
        write_only=True,
        required=True
    )
    national_code = serializers.CharField(required=True, max_length=10)

    class Meta:
        model = User
        fields = [
            'username', 'password', 'password2',
            'first_name', 'last_name', 'phone',
            'national_code', 'gender'
        ]

    def validate(self, attrs):
        if attrs['password'] != attrs['password2']:
            raise serializers.ValidationError(
                {'password': 'رمزهای عبور یکسان نیستند'}
            )
        return attrs

    def create(self, validated_data):
        validated_data.pop('password2')
        validated_data['role'] = User.Role.STUDENT
        user = User.objects.create_user(**validated_data)
        return user


class TeacherSerializer(serializers.ModelSerializer):
    """ثبت/ویرایش اطلاعات استاد — فقط برای مدیر"""

    password = serializers.CharField(write_only=True, required=False, validators=[validate_password, password_validator])
    average_rating = serializers.ReadOnlyField()
    birth_date_jalali = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'password', 'first_name', 'last_name', 'father_name',
            'national_code', 'birth_date', 'birth_date_jalali',
            'phone', 'phone2', 'teacher_level', 'education_level', 'education_field', 'address',
            'sheba_number', 'bank_name',
            'avatar', 'average_rating', 'role', 'is_teaching_active'
        ]
        read_only_fields = ['role']

    def get_birth_date_jalali(self, obj):
        if not obj.birth_date:
            return None
        import jdatetime
        return jdatetime.date.fromgregorian(date=obj.birth_date).strftime('%Y/%m/%d')

    def create(self, validated_data):
        password = validated_data.pop('password', None)
        validated_data['role'] = User.Role.TEACHER
        validated_data.setdefault('username', validated_data.get('phone'))
        validated_data.setdefault('national_code', None)
        user = User(**validated_data)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save()
        return user

    def update(self, instance, validated_data):
        password = validated_data.pop('password', None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if password:
            instance.set_password(password)
        instance.save()
        return instance


class OfficeStaffSerializer(serializers.ModelSerializer):
    """
    ثبت/ویرایش کارمند اداری — فقط برای مدیر.
    اطلاعات پرسنلی تکمیلی (مدرک تحصیلی، رشته، تاریخ استخدام، آدرس، تاهل، فرزندان) در
    اپ payroll (`EmployeeProfile`) نگه‌داری می‌شود، نه اینجا — این سریالایزر فقط فیلدهای
    سطح حساب کاربری (`User`) را می‌سازد/ویرایش می‌کند.
    """

    password = serializers.CharField(write_only=True, required=False, validators=[validate_password, password_validator])
    birth_date_jalali = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ['id', 'username', 'password', 'first_name', 'last_name', 'father_name',
                   'national_code', 'birth_date', 'birth_date_jalali', 'phone', 'phone2', 'avatar', 'role']
        read_only_fields = ['role']

    def get_birth_date_jalali(self, obj):
        if not obj.birth_date:
            return None
        import jdatetime
        return jdatetime.date.fromgregorian(date=obj.birth_date).strftime('%Y/%m/%d')

    def create(self, validated_data):
        password = validated_data.pop('password', None)
        validated_data['role'] = User.Role.OFFICE
        validated_data.setdefault('username', validated_data.get('phone'))
        validated_data.setdefault('national_code', None)
        user = User(**validated_data)
        if password:
            user.set_password(password)
            user.last_generated_password = password
        else:
            user.set_unusable_password()
        user.save()
        return user

    def update(self, instance, validated_data):
        password = validated_data.pop('password', None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if password:
            instance.set_password(password)
            instance.last_generated_password = password
        instance.save()
        return instance


class ForgotPasswordSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=11)


class ResetPasswordSerializer(serializers.Serializer):
    phone = serializers.CharField(max_length=11)
    code = serializers.CharField(max_length=6)
    new_password = serializers.CharField(
        write_only=True,
        validators=[validate_password, password_validator]
    )
    new_password2 = serializers.CharField(write_only=True)

    def validate(self, attrs):
        if attrs['new_password'] != attrs['new_password2']:
            raise serializers.ValidationError(
                {'new_password': 'رمزهای عبور یکسان نیستند'}
            )
        return attrs


class UserProfileSerializer(serializers.ModelSerializer):

    average_rating = serializers.ReadOnlyField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'first_name', 'last_name',
            'phone', 'phone2', 'national_code', 'birth_date',
            'language_level', 'teacher_level', 'avatar', 'role', 'last_login',
            'average_rating'
        ]
        read_only_fields = ['username', 'role']


class AppearanceSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = AppearanceSettings
        fields = ['id', 'key', 'settings', 'updated_at']
        read_only_fields = ['id', 'key', 'updated_at']


class AttendanceAccessSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = AttendanceAccessSettings
        fields = ['id', 'key', 'office_attendance_enabled', 'teacher_attendance_enabled', 'updated_at']
        read_only_fields = ['id', 'key', 'updated_at']


class AppAccessSettingsSerializer(serializers.ModelSerializer):
    class Meta:
        model = AppAccessSettings
        fields = ['id', 'key', 'teacher_app_enabled', 'student_app_enabled', 'office_app_enabled', 'updated_at']
        read_only_fields = ['id', 'key', 'updated_at']


class MobileMenuVisibilitySerializer(serializers.ModelSerializer):
    class Meta:
        model = MobileMenuVisibility
        fields = ['id', 'key', 'hidden_keys', 'updated_at']
        read_only_fields = ['id', 'key', 'updated_at']

    def validate_hidden_keys(self, value):
        from .mobile_menus import all_mobile_menu_keys
        if not isinstance(value, list):
            raise serializers.ValidationError('باید یک لیست باشد')
        valid = set(all_mobile_menu_keys())
        for k in value:
            if k not in valid:
                raise serializers.ValidationError(f'کلید نامعتبر: {k}')
        return value


class PriceSettingSerializer(serializers.ModelSerializer):
    """تنظیمات قیمت فعلی — برای محاسبه‌ی پیش‌نمایش قیمت در اپ دانش‌آموز"""

    class Meta:
        model = PriceSetting
        fields = [
            'id', 'one_hour_price', 'one_half_hour_price',
            'two_person_one_hour_price', 'two_person_one_half_hour_price',
            'three_plus_person_one_hour_price', 'three_plus_person_one_half_hour_price',
            'teacher_share_percent', 'school_share_percent', 'updated_at'
        ]
        read_only_fields = ['updated_at']


class StudentSerializer(serializers.ModelSerializer):
    """
    نمایش/ساخت/ویرایش اطلاعات دانش‌آموزان برای مدیر (هم آن‌هایی که از کانتر ثبت شدند هم از طریق اپ).
    username/password اختیاری‌اند: اگر موقع ساخت پر نشوند، حساب بدون رمز قابل‌استفاده ساخته می‌شود
    (بعداً هم از همین‌جا با ویرایش قابل تنظیم است).
    """
    username = serializers.CharField(required=False, allow_blank=True, validators=[username_validator])
    password = serializers.CharField(write_only=True, required=False, allow_blank=True, validators=[password_validator])
    national_code = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=10)
    has_app_account = serializers.SerializerMethodField()
    not_in_recent_terms = serializers.SerializerMethodField()
    class_info = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'first_name', 'last_name', 'father_name', 'phone', 'phone2',
            'national_code', 'birth_date', 'gender', 'language_level',
            'username', 'password', 'has_app_account', 'wallet_balance', 'needs_editing',
            'not_in_recent_terms', 'class_info',
        ]
        read_only_fields = ['wallet_balance']

    def get_has_app_account(self, obj):
        return obj.has_usable_password()

    def get_class_info(self, obj):
        """مشخصات آخرین کلاس فرد (سطح، استاد، روز، ساعت، شماره کلاس، ترم)؛ فقط در لیست دانش‌آموزان محاسبه می‌شود."""
        info = self.context.get('student_class_info')
        if info is None:
            return None
        return info.get(obj.id)

    def get_not_in_recent_terms(self, obj):
        """True: در دو ترم اخیر (و ترم‌های بعدتر) در هیچ کلاسی ثبت‌نام نشده؛ فقط در لیست دانش‌آموزان محاسبه می‌شود."""
        registered = self.context.get('recent_registered_ids')
        if registered is None:
            return None
        return obj.id not in registered

    def validate_national_code(self, value):
        return value or None

    def validate_username(self, value):
        if not value:
            return value
        qs = User.objects.filter(username=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError('این نام کاربری قبلاً استفاده شده است')
        return value

    def create(self, validated_data):
        password = validated_data.pop('password', '')
        validated_data['national_code'] = validated_data.get('national_code') or None
        username = validated_data.pop('username', '') or validated_data.get('national_code') or validated_data.get('phone')
        validated_data['role'] = User.Role.STUDENT
        # چون موبایل دیگر یکتا نیست (چند خواهر/برادر می‌توانند شماره‌ی مشترک داشته باشند)،
        # اگه نام‌کاربریِ پیش‌فرض (کدملی یا موبایل) از قبل برای یک حساب دیگر گرفته شده باشد،
        # به‌جای خطای خام دیتابیس، خودمان یک پسوند عددی اضافه می‌کنیم تا ثبت‌نام گیر نکند.
        base_username = username
        suffix = 2
        while User.objects.filter(username=username).exists():
            username = f'{base_username}-{suffix}'
            suffix += 1
        user = User(username=username, **validated_data)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        try:
            user.save()
        except IntegrityError as exc:
            msg = str(exc)
            if 'national_code' in msg:
                raise serializers.ValidationError({'national_code': 'این کد ملی قبلاً برای یک کاربر دیگر ثبت شده است'})
            raise serializers.ValidationError({'non_field_errors': 'ثبت اطلاعات با خطا مواجه شد؛ لطفاً دوباره تلاش کنید'})
        return user

    def update(self, instance, validated_data):
        password = validated_data.pop('password', None)
        username = validated_data.pop('username', None)
        if username:
            instance.username = username
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        if password:
            instance.set_password(password)
        instance.save()
        return instance


class UserRoleSerializer(serializers.ModelSerializer):
    """برای تغییر نقش یک کاربر (مثلاً کاربری که از اپ ثبت‌نام کرده) توسط مدیر"""

    class Meta:
        model = User
        fields = ['id', 'username', 'first_name', 'last_name', 'phone', 'role']
        read_only_fields = ['id', 'username', 'first_name', 'last_name', 'phone']
