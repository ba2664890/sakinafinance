"""
Django settings for SakinaFinance project.
Système d'Intelligence Financière Universel
"""

import os
import dj_database_url
from pathlib import Path
from dotenv import load_dotenv
from django.core.exceptions import ImproperlyConfigured
from django.core.management.utils import get_random_secret_key

load_dotenv()

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = os.getenv('DEBUG', 'False').lower() == 'true'

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.getenv('DJANGO_SECRET_KEY')
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = get_random_secret_key()
    else:
        raise ImproperlyConfigured(
            'DJANGO_SECRET_KEY must be defined when DEBUG is disabled.'
        )

raw_allowed_hosts = os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1,0.0.0.0,.onrender.com')
ALLOWED_HOSTS = [host.strip() for host in raw_allowed_hosts.split(',') if host.strip() and host.strip() != '*']

# Security header for Render/Proxies
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Application definition
DJANGO_APPS = [
    'jazzmin',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.sites',
    'django.contrib.humanize',
]

THIRD_PARTY_APPS = [
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.google',
    'rest_framework',
    'rest_framework.authtoken',
    'corsheaders',
    'crispy_forms',
    'crispy_bootstrap5',
    'django_filters',
    'social_django',
    'django_otp',
    'django_otp.plugins.otp_static',
    'django_otp.plugins.otp_totp',
    'django_otp.plugins.otp_email',
    'otp_yubikey',
    'two_factor',
    'two_factor.plugins.phonenumber',
    'two_factor.plugins.email',
    'two_factor.plugins.yubikey',
]

LOCAL_APPS = [
    'sakinafinance.core',
    'sakinafinance.accounts',
    'sakinafinance.accounting',
    'sakinafinance.treasury',
    'sakinafinance.reporting',
    'sakinafinance.hr',
    'sakinafinance.procurement',
    'sakinafinance.compliance',
    'sakinafinance.projects',
    'sakinafinance.ai_engine',
    'sakinafinance.payments',
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'allauth.account.middleware.AccountMiddleware',
    'django_otp.middleware.OTPMiddleware',
]

ROOT_URLCONF = 'sakinafinance.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'social_django.context_processors.backends',
                'social_django.context_processors.login_redirect',
            ],
        },
    },
]

WSGI_APPLICATION = 'sakinafinance.wsgi.application'

# Database
DATABASES = {
    'default': dj_database_url.config(
        default=os.getenv('DATABASE_URL', f"sqlite:///{BASE_DIR / 'db.sqlite3'}"),
        conn_max_age=600,
        ssl_require=True if os.getenv('DATABASE_URL') and 'neon.tech' in os.getenv('DATABASE_URL') else False
    )
}

# Specific SSL options for Neon if needed
if 'neon.tech' in str(DATABASES['default'].get('HOST', '')):
    DATABASES['default']['OPTIONS'] = {
        'sslmode': 'require',
    }

# Password validation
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
LANGUAGE_CODE = 'fr-fr'
TIME_ZONE = 'Africa/Dakar'
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [
    BASE_DIR / 'static',
]

# Whitenoise storage for compression and manifest (helpful for Render)
STATICFILES_STORAGE = 'whitenoise.storage.CompressedManifestStaticFilesStorage'

# Media files (local fallback)
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Cloudinary (optional)
CLOUDINARY_URL = os.getenv('CLOUDINARY_URL', '').strip()
USE_CLOUDINARY = bool(CLOUDINARY_URL)
if USE_CLOUDINARY:
    INSTALLED_APPS += [
        'cloudinary',
        'cloudinary_storage',
    ]
    STORAGES = {
        'default': {
            'BACKEND': 'cloudinary_storage.storage.MediaCloudinaryStorage',
        },
        'staticfiles': {
            'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage',
        },
    }

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Crispy Forms
CRISPY_ALLOWED_TEMPLATE_PACKS = "bootstrap5"
CRISPY_TEMPLATE_PACK = "bootstrap5"

# Django REST Framework
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
        'rest_framework.authentication.TokenAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
    'DEFAULT_FILTER_BACKENDS': [
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ],
}

# CORS
CORS_ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:8000",
    "https://sakinafinance.onrender.com",
]

# Authentication
AUTHENTICATION_BACKENDS = [
    'django.contrib.auth.backends.ModelBackend',
    'allauth.account.auth_backends.AuthenticationBackend',
    'social_core.backends.google.GoogleOAuth2',
]

# Django AllAuth Settings
SITE_ID = 1
ACCOUNT_EMAIL_REQUIRED = True
ACCOUNT_EMAIL_VERIFICATION = 'none' # Disabled for testing on Render (Resend free tier restriction)
ACCOUNT_AUTHENTICATION_METHOD = 'email'
ACCOUNT_USERNAME_REQUIRED = False
ACCOUNT_USER_MODEL_USERNAME_FIELD = None

# 2FA Settings
LOGIN_URL = 'two_factor:login' if DEBUG else 'login'
LOGIN_REDIRECT_URL = 'dashboard'
TWO_FACTOR_REMEMBER_COOKIE_PREFIX = 'tf_cookie'

# Google OAuth2 Settings
SOCIALACCOUNT_PROVIDERS = {
    'google': {
        'APPS': [
            {
                'client_id': os.getenv('GOOGLE_CLIENT_ID', ''),
                'secret': os.getenv('GOOGLE_CLIENT_SECRET', ''),
                'key': ''
            },
        ],
        'SCOPE': [
            'profile',
            'email',
        ],
        'AUTH_PARAMS': {
            'access_type': 'online',
        },
        'OAUTH_PKCE_ENABLED': True,
    }
}

SOCIALACCOUNT_ADAPTER = 'sakinafinance.accounts.adapters.SakinaFinanceSocialAccountAdapter'
ACCOUNT_ADAPTER = 'sakinafinance.accounts.adapters.SakinaFinanceAccountAdapter'

SOCIAL_AUTH_GOOGLE_OAUTH2_KEY = os.getenv('GOOGLE_CLIENT_ID', '')
SOCIAL_AUTH_GOOGLE_OAUTH2_SECRET = os.getenv('GOOGLE_CLIENT_SECRET', '')

# Stripe Settings
STRIPE_PUBLISHABLE_KEY = os.getenv('STRIPE_PUBLISHABLE_KEY', '')
STRIPE_SECRET_KEY = os.getenv('STRIPE_SECRET_KEY', '')
STRIPE_WEBHOOK_SECRET = os.getenv('STRIPE_WEBHOOK_SECRET', '')

# Subscription Plans
SUBSCRIPTION_PLANS = {
    'startup': {
        'name': 'Startup',
        'price_monthly': 49,
        'price_yearly': 490,
        'stripe_price_id_monthly': '',
        'stripe_price_id_yearly': '',
        'features': [
            'Dashboard IA',
            'Forecasting 3 mois',
            'Comptabilité de base',
            'Trésorerie',
            '1 utilisateur',
            'Support email',
        ],
    },
    'pme': {
        'name': 'PME',
        'price_monthly': 149,
        'price_yearly': 1490,
        'stripe_price_id_monthly': '',
        'stripe_price_id_yearly': '',
        'features': [
            'Tout Startup +',
            'Forecasting 12 mois',
            'Comptabilité OHADA',
            'Paie & RH',
            'Achats',
            '5 utilisateurs',
            'Support prioritaire',
        ],
    },
    'enterprise': {
        'name': 'Enterprise',
        'price_monthly': 499,
        'price_yearly': 4990,
        'stripe_price_id_monthly': '',
        'stripe_price_id_yearly': '',
        'features': [
            'Tout PME +',
            'Forecasting 18 mois',
            'Multi-entités',
            'Consolidation',
            'IFRS',
            'Contrôle de gestion',
            'Utilisateurs illimités',
            'Support dédié',
        ],
    },
    'groupe': {
        'name': 'Groupe',
        'price_monthly': 1499,
        'price_yearly': 14990,
        'stripe_price_id_monthly': '',
        'stripe_price_id_yearly': '',
        'features': [
            'Tout Enterprise +',
            'Multi-pays',
            'Consolidation groupe',
            'API complète',
            'On-premise option',
            'Account manager dédié',
            'SLA 99.9%',
        ],
    },
}

# Celery Configuration
CELERY_BROKER_URL = os.getenv('REDIS_URL', 'redis://localhost:6379/0')
CELERY_RESULT_BACKEND = os.getenv('REDIS_URL', 'redis://localhost:6379/0')
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE

# Email Configuration
_EMAIL_USER = os.getenv('EMAIL_HOST_USER')
_EMAIL_PASS = os.getenv('EMAIL_HOST_PASSWORD')
_RESEND_KEY = os.getenv('RESEND_API_KEY')

if _RESEND_KEY:
    EMAIL_BACKEND = 'anymail.backends.resend.EmailBackend'
    ANYMAIL = {
        'RESEND_API_KEY': _RESEND_KEY,
    }
elif os.getenv('EMAIL_BACKEND'):
    EMAIL_BACKEND = os.getenv('EMAIL_BACKEND')
elif _EMAIL_USER and _EMAIL_PASS:
    EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
else:
    EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend' if DEBUG else 'django.core.mail.backends.smtp.EmailBackend'

EMAIL_HOST = os.getenv('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = int(os.getenv('EMAIL_PORT', 587))
EMAIL_USE_TLS = os.getenv('EMAIL_USE_TLS', 'True').lower() == 'true'
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', 'SakinaFinance <onboarding@resend.dev>') # Warning: Update this when using custom domain

# AI/ML Configuration
OPENAI_API_KEY = os.getenv('OPENAI_API_KEY', '')
ML_MODEL_PATH = BASE_DIR / 'ml_models'

# Gemini Configuration (RAG LLM Inference)
GEMINI_API_KEY = os.getenv('GEMINI_API_KEY', os.getenv('GOOGLE_API_KEY', ''))
GEMINI_MODEL = os.getenv('GEMINI_MODEL', 'gemini-2.5-flash-lite')
GEMINI_FALLBACK_MODELS = [
    model.strip()
    for model in os.getenv('GEMINI_FALLBACK_MODELS', 'gemini-3.6-flash,gemini-3.1-flash-lite').split(',')
    if model.strip()
]
GEMINI_CACHE_TTL = int(os.getenv('GEMINI_CACHE_TTL', 900))

# ------------------------------------------------------------------------------
# PINECONE CONFIGURATION
# ------------------------------------------------------------------------------
PINECONE_API_KEY = os.getenv('PINECONE_API_KEY', '')
PINECONE_INDEX_NAME = os.getenv('PINECONE_INDEX_NAME', 'sakina-vect')

# HuggingFace Configuration (RAG embeddings + OCR vision fallback)
HUGGINGFACE_API_TOKEN = os.getenv('HUGGINGFACE_API_TOKEN', '')
HF_API_KEY = os.getenv('HF_API_KEY', os.getenv('HUGGINGFACE_API_TOKEN', ''))
HF_OCR_MODEL = os.getenv('HF_OCR_MODEL', 'Qwen/Qwen2-VL-7B-Instruct')

# OCR Configuration
OCR_PROVIDER_ORDER = [
    provider.strip()
    for provider in os.getenv('OCR_PROVIDER_ORDER', 'native_pdf,gemini_vision,openai_vision,huggingface_vision,tesseract').split(',')
    if provider.strip()
]
OCR_GEMINI_MODEL = os.getenv('OCR_GEMINI_MODEL', 'gemini-3.6-flash')
OCR_OPENAI_MODEL = os.getenv('OCR_OPENAI_MODEL', 'gpt-4o-mini')
OCR_MAX_PDF_PAGES = int(os.getenv('OCR_MAX_PDF_PAGES', 6))
OCR_MIN_PDF_TEXT_CHARS = int(os.getenv('OCR_MIN_PDF_TEXT_CHARS', 160))
OCR_TESSERACT_LANGUAGES = os.getenv('OCR_TESSERACT_LANGUAGES', 'fra+eng')
OCR_TESSERACT_TIMEOUT = int(os.getenv('OCR_TESSERACT_TIMEOUT', 45))

# ChromaDB — Vector Store persistence path
CHROMA_DB_PATH = str(BASE_DIR / 'chroma_db')

# Logging
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'file': {
            'level': 'INFO',
            'class': 'logging.FileHandler',
            'filename': BASE_DIR / 'logs' / 'sakinafinance.log',
        },
        'console': {
            'level': 'INFO',
            'class': 'logging.StreamHandler',
        },
    },
    'loggers': {
        'django': {
            'handlers': ['file', 'console'],
            'level': 'INFO',
            'propagate': True,
        },
        'sakinafinance': {
            'handlers': ['file', 'console'],
            'level': 'INFO',
            'propagate': True,
        },
    },
}

# Security Settings
if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = 'DENY'
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True

# Custom User Model
AUTH_USER_MODEL = 'accounts.User'

# Jazzmin Settings
JAZZMIN_SETTINGS = {
    "site_title": "SakinaFinance Admin",
    "site_header": "SakinaFinance",
    "site_brand": "SakinaFinance",
    "welcome_sign": "Bienvenue sur SakinaFinance Administration",
    "copyright": "SakinaFinance Ltd",
    "search_model": "accounts.User",
    "user_avatar": "avatar",
    "default_theme_mode": "auto",
    "topmenu_links": [
        {"name": "Accueil", "url": "admin:index", "permissions": ["auth.view_user"]},
        {"model": "accounts.User", "label": "Utilisateurs"},
        {"model": "accounts.Company", "label": "Entreprises"},
    ],
    "show_sidebar": True,
    "navigation_expanded": True,
    "order_with_respect_to": [
        "accounts", "accounting", "payments", "hr", 
        "procurement", "projects", "compliance", "ai_engine", "core"
    ],
    "icons": {
        "auth": "fas fa-users-cog",
        "auth.user": "fas fa-user",
        "accounts.User": "fas fa-user",
        "accounts.Company": "fas fa-building",
        "accounts.Entity": "fas fa-sitemap",
        "accounts.UserActivity": "fas fa-history",
        "accounts.Notification": "fas fa-bell",
        
        "accounting.Account": "fas fa-list",
        "accounting.Journal": "fas fa-book",
        "accounting.Transaction": "fas fa-exchange-alt",
        "accounting.Invoice": "fas fa-file-invoice-dollar",
        "accounting.FixedAsset": "fas fa-chair",
        
        "payments.Subscription": "fas fa-crown",
        "payments.Plan": "fas fa-tags",
        "payments.Invoice": "fas fa-receipt",
        
        "hr.Employee": "fas fa-user-tie",
        "hr.Department": "fas fa-users",
        "hr.PayrollPeriod": "fas fa-money-check-alt",
        "hr.LeaveRequest": "fas fa-calendar-alt",
        
        "procurement.Supplier": "fas fa-truck",
        "procurement.PurchaseOrder": "fas fa-shopping-cart",
        "procurement.InventoryItem": "fas fa-boxes",
        
        "projects.Project": "fas fa-project-diagram",
        "projects.Task": "fas fa-tasks",
        
        "compliance.TaxFiling": "fas fa-file-contract",
        "compliance.ComplianceRisk": "fas fa-exclamation-triangle",
        
        "ai_engine.AIAnalysis": "fas fa-brain",
        "ai_engine.CashFlowForecast": "fas fa-chart-line",
        "ai_engine.AIInsight": "fas fa-lightbulb",
        "ai_engine.DocumentOCR": "fas fa-file-alt",
        
        "core.SystemSetting": "fas fa-cog",
        "core.AuditLog": "fas fa-clipboard-list",
        "core.Integration": "fas fa-plug",
    },
    "default_icon_parents": "fas fa-folder",
    "default_icon_children": "fas fa-circle",
    "related_modal_active": True,
    "changeform_format": "horizontal_tabs",
}

JAZZMIN_UI_TWEAKS = {
    "navbar_small_text": False,
    "footer_small_text": False,
    "body_small_text": False,
    "brand_small_text": False,
    "brand_colour": "navbar-primary",
    "accent": "accent-primary",
    "navbar": "navbar-dark",
    "no_navbar_border": False,
    "navbar_fixed": True,
    "layout_fixed": True,
    "footer_fixed": False,
    "sidebar_fixed": True,
    "sidebar": "sidebar-dark-primary",
    "sidebar_nav_small_text": False,
    "sidebar_disable_expand": False,
    "sidebar_nav_child_indent": False,
    "sidebar_nav_compact_style": False,
    "sidebar_nav_legacy_style": False,
    "sidebar_nav_flat_style": False,
    "theme": "flatly",
    "button_classes": {
        "primary": "btn-primary",
        "secondary": "btn-secondary",
        "info": "btn-info",
        "warning": "btn-warning",
        "danger": "btn-danger",
        "success": "btn-success"
    }
}
