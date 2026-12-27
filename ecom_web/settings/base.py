"""
Cấu hình dùng chung cho mọi môi trường. Không trỏ DJANGO_SETTINGS_MODULE vào file này,
hãy dùng dev.py, prod.py hoặc test.py.

For more information on this file, see
https://docs.djangoproject.com/en/4.2/topics/settings/

For the full list of settings and their values, see
https://docs.djangoproject.com/en/4.2/ref/settings/
"""

from datetime import timedelta
from pathlib import Path

from django.contrib import messages
from django.core.exceptions import ImproperlyConfigured
from environs import Env

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = Env()
# Biến môi trường thật luôn được ưu tiên hơn giá trị trong .env.
env.read_env(BASE_DIR / '.env', recurse=False)


def env_list(name):
    """Đọc danh sách phân tách bằng dấu phẩy, bỏ khoảng trắng và phần tử rỗng."""
    return [item.strip() for item in env(name, '').split(',') if item.strip()]


# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/4.2/howto/deployment/checklist/

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = env("SECRET_KEY")

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = env.bool("DEBUG", False)

ALLOWED_HOSTS = env_list("ALLOWED_HOSTS")
if '*' in ALLOWED_HOSTS:
    raise ImproperlyConfigured(
        "ALLOWED_HOSTS không được chứa '*': kẻ tấn công có thể giả Host header để "
        "đầu độc link đặt lại mật khẩu. Hãy liệt kê từng domain."
    )

CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")
SECURE_CROSS_ORIGIN_OPENER_POLICY = 'same-origin-allow-popups'

# Application definition
INSTALLED_APPS = [
    'jazzmin',

    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.humanize',
    'django.contrib.staticfiles',

    'userauths',
    'store',
    'vendor',
    'customer',
    'blog',

    'django_ckeditor_5',
    'anymail',
    'django_recaptcha',
    'import_export',
    'axes',
]

MIDDLEWARE = [
    # Phải đứng đầu: /healthz/ trả lời trước khi kiểm tra HTTPS và Host.
    'ecom_web.healthcheck.HealthCheckMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    # Phải đứng cuối: đổi response đăng nhập thành 429 khi tài khoản đang bị khóa.
    'axes.middleware.AxesMiddleware',
]

ROOT_URLCONF = 'ecom_web.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'store.context.default',
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'ecom_web.wsgi.application'


# Database
# https://docs.djangoproject.com/en/4.2/ref/settings/#databases

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': env('DB_NAME', ''),
        'USER': env('DB_USER', ''),
        'PASSWORD': env('DB_PASSWORD', ''),
        'HOST': env('DB_HOST', ''),
        'PORT': env('DB_PORT', ''),
        # Số giây giữ kết nối giữa các request. 0 = đóng sau mỗi request.
        'CONN_MAX_AGE': env.int('DB_CONN_MAX_AGE', 0),
        'OPTIONS': {
            # 'prefer' là mặc định của libpq. prod.py nâng lên 'require'.
            'sslmode': env('DB_SSLMODE', 'prefer'),
        },
    }
}


# Cache và hàng đợi
# Không có REDIS_URL thì mỗi tiến trình có cache riêng, nên giới hạn tần suất không dùng chung giữa các worker.
REDIS_URL = env("REDIS_URL", "")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": REDIS_URL,
            "KEY_PREFIX": "fastcart",
            "OPTIONS": {"SOCKET_CONNECT_TIMEOUT": 2, "SOCKET_TIMEOUT": 2},
        }
    }
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}

CELERY_BROKER_URL = env("CELERY_BROKER_URL", "") or REDIS_URL
# Không task nào cần đọc kết quả, nên mặc định không lưu.
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", "") or None
CELERY_TASK_IGNORE_RESULT = CELERY_RESULT_BACKEND is None
# Không có broker (ví dụ máy local chưa cài Redis) thì task chạy ngay trong request.
CELERY_TASK_ALWAYS_EAGER = not CELERY_BROKER_URL
CELERY_TIMEZONE = "UTC"
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# Redis hỏng thì request chỉ chờ vài giây rồi bỏ qua việc xếp hàng.
CELERY_BROKER_TRANSPORT_OPTIONS = {"socket_connect_timeout": 2, "socket_timeout": 10}
CELERY_TASK_PUBLISH_RETRY_POLICY = {"max_retries": 1, "interval_start": 0, "interval_max": 0.2}
CELERY_BEAT_SCHEDULE = {
    "expire-unpaid-orders": {
        "task": "store.tasks.expire_unpaid_orders_task",
        "schedule": timedelta(minutes=5),
        # Worker tắt lâu thì bỏ các lượt đã cũ, không chạy dồn.
        "options": {"expires": 240},
    },
}


# Password validation
# https://docs.djangoproject.com/en/4.2/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/4.2/topics/i18n/

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/4.2/howto/static-files/


STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'

# prod.py đổi "staticfiles" sang WhiteNoise, và "default" (media) sang S3 khi USE_S3=True.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

AUTH_USER_MODEL = 'userauths.User'

AUTHENTICATION_BACKENDS = [
    # Phải đứng đầu để chặn trước khi mật khẩu được kiểm tra.
    'axes.backends.AxesStandaloneBackend',
    'django.contrib.auth.backends.ModelBackend',
]

# Số proxy tin cậy đứng trước app. 0 = client nối thẳng tới app, bỏ qua X-Forwarded-For.
TRUSTED_PROXY_COUNT = env.int("TRUSTED_PROXY_COUNT", 0)

# Khóa đăng nhập (kể cả trang quản trị) theo cặp email + IP, nên người lạ không thể
# khóa tài khoản của người khác từ IP của họ.
AXES_ENABLED = True
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = timedelta(minutes=30)
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
AXES_RESET_ON_SUCCESS = True
AXES_RESET_COOL_OFF_ON_FAILURE_DURING_LOCKOUT = False
AXES_LOCKOUT_TEMPLATE = "429.html"
AXES_CLIENT_IP_CALLABLE = "plugin.rate_limit.client_ip"
AXES_USERNAME_CALLABLE = "plugin.rate_limit.axes_username"

# scope: (số request POST tối đa, trong bao nhiêu giây)
RATE_LIMIT_ENABLED = True
RATE_LIMITS = {
    "login": (30, 900),
    "sign_up": (10, 3600),
    "password_reset_ip": (10, 3600),
    # Số email chứa mã gửi tới cùng một địa chỉ, tính cả gửi lại.
    "email_code": (5, 3600),
    "verify_code": (30, 900),
    "change_password": (5, 900),
    "coupon_apply": (10, 600),
    "contact": (5, 3600),
    "create_comment": (5, 600),
    "order_tracker": (10, 600),
    "review": (10, 600),
}


# Mã xác nhận gửi qua email khi đăng ký và quên mật khẩu.
EMAIL_CODE_TTL_MINUTES = env.int("EMAIL_CODE_TTL_MINUTES", 10)
if not 1 <= EMAIL_CODE_TTL_MINUTES <= 60:
    raise ImproperlyConfigured("EMAIL_CODE_TTL_MINUTES phải trong khoảng 1 đến 60.")
EMAIL_CODE_MAX_ATTEMPTS = 5  # Sai quá số lần này thì phải lấy mã mới.
EMAIL_CODE_RESEND_SECONDS = 60


# Stripe API Keys 
STRIPE_PUBLIC_KEY = env("STRIPE_PUBLIC_KEY", "")
STRIPE_SECRET_KEY = env("STRIPE_SECRET_KEY", "")
# Để trống thì /webhooks/stripe/ từ chối mọi request, vì không xác minh được chữ ký.
STRIPE_WEBHOOK_SECRET = env("STRIPE_WEBHOOK_SECRET", "")

# Paypal API Keys 
PAYPAL_CLIENT_ID = env('PAYPAL_CLIENT_ID', '')
PAYPAL_SECRET_ID = env('PAYPAL_SECRET_ID', '')
PAYPAL_WEBHOOK_ID = env('PAYPAL_WEBHOOK_ID', '')
PAYPAL_MODE = env('PAYPAL_MODE', 'sandbox').strip().lower()
PAYPAL_API_URLS = {
    'sandbox': 'https://api-m.sandbox.paypal.com',
    'live': 'https://api-m.paypal.com',
}
if PAYPAL_MODE not in PAYPAL_API_URLS:
    raise ImproperlyConfigured("PAYPAL_MODE phải là 'sandbox' hoặc 'live'.")
PAYPAL_API_BASE_URL = PAYPAL_API_URLS[PAYPAL_MODE]

# Đơn chưa trả tiền giữ hàng trong bao nhiêu phút. Stripe yêu cầu tối thiểu 30.
# Phiên Stripe hết hạn sau khoảng này, các đơn còn lại do expire_unpaid_orders_task dọn.
ORDER_PAYMENT_TIMEOUT_MINUTES = env.int('ORDER_PAYMENT_TIMEOUT_MINUTES', 60)
if not 30 <= ORDER_PAYMENT_TIMEOUT_MINUTES <= 1438:
    raise ImproperlyConfigured("ORDER_PAYMENT_TIMEOUT_MINUTES phải trong khoảng 30 đến 1438.")

# Số đơn chưa trả tiền tối đa của một tài khoản, để một người không giữ hết kho.
MAX_UNPAID_ORDERS_PER_USER = env.int('MAX_UNPAID_ORDERS_PER_USER', 3)
if MAX_UNPAID_ORDERS_PER_USER < 1:
    raise ImproperlyConfigured("MAX_UNPAID_ORDERS_PER_USER phải từ 1 trở lên.")

# True: chỉ đánh giá được khi đơn hoặc món hàng đã ở trạng thái "Fulfilled". False: trả tiền xong là đánh giá được.
REVIEW_REQUIRE_DELIVERED = env.bool("REVIEW_REQUIRE_DELIVERED", True)

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "webmaster@localhost")
FROM_EMAIL = env("FROM_EMAIL", DEFAULT_FROM_EMAIL)
SERVER_EMAIL = env("SERVER_EMAIL", DEFAULT_FROM_EMAIL)
EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
# Chỉ dùng khi EMAIL_BACKEND là SMTP.
EMAIL_HOST = env("EMAIL_HOST", "localhost")
EMAIL_PORT = env.int("EMAIL_PORT", 25)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", False)
EMAIL_TIMEOUT = 10  # Mail server treo thì không giữ worker mãi.

ANYMAIL = {
    "MAILGUN_API_KEY": env("MAILGUN_API_KEY", None),
    "MAILGUN_SENDER_DOMAIN": env("MAILGUN_SENDER_DOMAIN", None),
}

MESSAGE_TAGS = {
    messages.ERROR: 'danger',
}

LOGIN_URL = "userauths:sign-in"
LOGIN_REDIRECT_URL = ""
LOGOUT_REDIRECT_URL = "userauths:sign-in"

RECAPTCHA_PUBLIC_KEY = env("DJANGO_RECAPTCHA_PUBLIC_KEY", "")
RECAPTCHA_PRIVATE_KEY = env("DJANGO_RECAPTCHA_PRIVATE_KEY", "")
SILENCED_SYSTEM_CHECKS = ['django_recaptcha.recaptcha_test_key_error']

# Đường dẫn trang quản trị, ví dụ "admin/". Để rỗng thì urls.py không mở trang quản trị.
ADMIN_URL = env("ADMIN_URL", "admin/")

# Logging: ghi ra console, mọi dòng log của app đều đi qua bộ lọc dữ liệu nhạy cảm.
LOG_LEVEL = env("LOG_LEVEL", "INFO").upper()

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'filters': {
        'redact_sensitive': {
            '()': 'ecom_web.logging_filters.RedactSensitiveFilter',
        },
    },
    'formatters': {
        'verbose': {
            'format': '{asctime} {levelname} {name} {process:d} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'filters': ['redact_sensitive'],
            'formatter': 'verbose',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'WARNING',
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': 'INFO',
            'propagate': False,
        },
        **{
            app: {'handlers': ['console'], 'level': LOG_LEVEL, 'propagate': False}
            for app in ('blog', 'celery', 'customer', 'ecom_web', 'plugin', 'store', 'userauths', 'vendor')
        },
    },
}

# Custom Admin Settings
JAZZMIN_SETTINGS = {
    "site_title": "FastCart Ecommerce",
    "site_header": "FastCart Ecommerce",
    "site_brand": "FastCart Ecommerce ",
    # "site_icon": "images/favicon.ico",
    # "site_logo": "images/logos/logo.jpg",
    "welcome_sign": "Welcome To Administrator Dashboard",
    "copyright": "TuyenGT",
    "user_avatar": "images/photos/logo.jpg",
    "show_sidebar": True,
    "navigation_expanded": True,
    "order_with_respect_to": [
        "store",
        "store.product",
        "store.cartorder",
        "store.cartorderitem",
        "store.cart",
        "store.category",
        "store.brand",
        "store.productfaq",
        "store.review",
        "vendor.Coupon",
        "vendor.DeliveryCouriers",
        "userauths",
        "userauths.user",
        "userauths.profile",
        "donations",
        "blog",
        'newsfeed',
        "contacts",
        "addon",
    ],
    "icons": {
        "admin.LogEntry": "fas fa-file",

        "auth": "fas fa-users-cog",
        "auth.user": "fas fa-user",

        "userauths.User": "fas fa-user",
        "userauths.Profile":"fas fa-address-card",

        "donations.Donation": "fas fa-hand-holding-usd",
        "donations.Payment": "fas fa-credit-card",

        "newsfeed.Newsletter": "fas fa-envelope",
        "newsfeed.SubscribedUser": "fas fa-at",

        "contacts.Inquiry": "fas fa-phone",
        "addon.BasicAddon": "fas fa-cog",

        "store.Product": "fas fa-th",
        "store.CartOrder":"fas fa-shopping-cart",
        "store.Cart":"fas fa-cart-plus",
        "store.CartOrderItem":"fas fa-shopping-basket",
        "store.Brand":"fas fa-check-circle",
        "store.productfaq":"fas fa-question",
        "store.Review":"fas fa-star fa-beat",
        "store.Category":"fas fa-tag",
        "store.Tag":"fas fa-tag",
        "store.Notification":"fas fa-bell",
        
        "customer.Address":"fas fa-location-arrow",
        "customer.Wishlist":"fas fa-heart",

        "vendor.DeliveryCouriers":"fas fa-truck",
        "vendor.Coupon":"fas fa-percentage",
        "vendor.Vendor":"fas fa-store",
        "vendor.Notification":"fas fa-bell",
        "vendor.PayoutTracker":"fas fa-wallet",
        "vendor.ChatMessage":"fas fa-envelope",

        "addons.BecomeAVendor":"fas fa-user-plus",
        "addons.AboutUS":"fas fa-users",
        "addons.Company":"fas fa-university",
        "addons.BasicAddon":"fas fa-cog",
    },
    "default_icon_parents": "fas fa-chevron-circle-right",
    "default_icon_children": "fas fa-arrow-circle-right",
    "related_modal_active": False,
    
    "custom_js": None,
    "show_ui_builder": True,
    
    "changeform_format": "horizontal_tabs",
    "changeform_format_overrides": {
        "auth.user": "collapsible",
        "auth.group": "vertical_tabs",
    },
}


customColorPalette = [
    {"color": "hsl(4, 90%, 58%)", "label": "Red"},
    {"color": "hsl(340, 82%, 52%)", "label": "Pink"},
    {"color": "hsl(291, 64%, 42%)", "label": "Purple"},
    {"color": "hsl(262, 52%, 47%)", "label": "Deep Purple"},
    {"color": "hsl(231, 48%, 48%)", "label": "Indigo"},
    {"color": "hsl(207, 90%, 54%)", "label": "Blue"},
]

CKEDITOR_5_CONFIGS = {
    "default": {
        "toolbar": [
            "heading",
            "|",
            "bold",
            "italic",
            "link",
            "bulletedList",
            "numberedList",
            "blockQuote",
            "imageUpload"
        ],
    },
    "comment": {
        "language": {"ui": "en", "content": "en"},
        "toolbar": [
            "heading",
            "|",
            "bold",
            "italic",
            "link",
            "bulletedList",
            "numberedList",
            "blockQuote",
        ],
    },
    "extends": {
        "language": "en",
        "blockToolbar": [
            "paragraph",
            "heading1",
            "heading2",
            "heading3",
            "|",
            "bulletedList",
            "numberedList",
            "|",
            "blockQuote",
        ],
        "toolbar": [
            # "heading",
            # "codeBlock",
            # "|",
            # "outdent",
            # "indent",
            # "|",
            "bold",
            "italic",
            "underline",
            "|",
            "link",
            "strikethrough",
            "code",
            "subscript",
            "superscript",
            "highlight",
            "|",
            "bulletedList",
            "numberedList",
            "todoList",
            "|",
            "blockQuote",
            "insertImage",
            "|",
            "fontSize",
            "fontFamily",
            "fontColor",
            "fontBackgroundColor",
            "mediaEmbed",
            "removeFormat",
            "insertTable",
            "sourceEditing",
        ],
        "image": {
            "toolbar": [
                "imageTextAlternative",
                "|",
                "imageStyle:alignLeft",
                "imageStyle:alignRight",
                "imageStyle:alignCenter",
                "imageStyle:side",
                "|",
                "toggleImageCaption",
                "|"
            ],
            "styles": [
                "full",
                "side",
                "alignLeft",
                "alignRight",
                "alignCenter",
            ],
        },
        "table": {
            "contentToolbar": [
                "tableColumn",
                "tableRow",
                "mergeTableCells",
                "tableProperties",
                "tableCellProperties",
            ],
            "tableProperties": {
                "borderColors": customColorPalette,
                "backgroundColors": customColorPalette,
            },
            "tableCellProperties": {
                "borderColors": customColorPalette,
                "backgroundColors": customColorPalette,
            },
        },
        "heading": {
            "options": [
                {
                    "model": "paragraph",
                    "title": "Paragraph",
                    "class": "ck-heading_paragraph",
                },
                {
                    "model": "heading1",
                    "view": "h1",
                    "title": "Heading 1",
                    "class": "ck-heading_heading1",
                },
                {
                    "model": "heading2",
                    "view": "h2",
                    "title": "Heading 2",
                    "class": "ck-heading_heading2",
                },
                {
                    "model": "heading3",
                    "view": "h3",
                    "title": "Heading 3",
                    "class": "ck-heading_heading3",
                },
            ]
        },
        "list": {
            "properties": {
                "styles": True,
                "startIndex": True,
                "reversed": True,
            }
        },
        "htmlSupport": {
            "allow": [
                {"name": "/.*/", "attributes": True, "classes": True, "styles": True}
            ]
        },
    },
}
