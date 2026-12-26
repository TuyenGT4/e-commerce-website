"""Cấu hình STORAGES: WhiteNoise cho static ở production, S3/R2 cho media khi USE_S3=True."""

from django.test import SimpleTestCase

from ecom_web.tests import load_settings

PROD = "ecom_web.settings.prod"
FILES = "django.core.files.storage.FileSystemStorage"
MANIFEST = "whitenoise.storage.CompressedManifestStaticFilesStorage"


class StorageSettingsTests(SimpleTestCase):
    def load(self, expression, module=PROD, **env):
        result = load_settings(module, expression, **env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_prod_compresses_and_hashes_static_files_and_keeps_local_media(self):
        value = self.load("[s.STORAGES['default']['BACKEND'], s.STORAGES['staticfiles']['BACKEND']]", USE_S3="False")

        self.assertEqual(value, f'["{FILES}", "{MANIFEST}"]')

    def test_dev_never_uses_s3_or_manifest(self):
        value = self.load(
            "[s.STORAGES['default']['BACKEND'], s.STORAGES['staticfiles']['BACKEND']]",
            module="ecom_web.settings.dev", USE_S3="True",
        )

        self.assertEqual(value, f'["{FILES}", "django.contrib.staticfiles.storage.StaticFilesStorage"]')

    def test_use_s3_moves_media_only_and_never_overwrites(self):
        value = self.load(
            "[s.STORAGES['default']['BACKEND'], s.STORAGES['default']['OPTIONS']['bucket_name'],"
            " s.STORAGES['default']['OPTIONS']['endpoint_url'],"
            " s.STORAGES['default']['OPTIONS']['file_overwrite'], s.STORAGES['staticfiles']['BACKEND']]",
            USE_S3="True", AWS_STORAGE_BUCKET_NAME="media", AWS_S3_ENDPOINT_URL="https://x.r2.cloudflarestorage.com",
            AWS_S3_CUSTOM_DOMAIN="media.example.com",
        )

        self.assertEqual(
            value,
            f'["storages.backends.s3.S3Storage", "media", "https://x.r2.cloudflarestorage.com", false, "{MANIFEST}"]',
        )

    def test_use_s3_without_bucket_fails_fast(self):
        result = load_settings(PROD, "1", USE_S3="True", AWS_STORAGE_BUCKET_NAME="")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("AWS_STORAGE_BUCKET_NAME", result.stderr)

    def test_use_s3_without_public_domain_fails_fast(self):
        # Không có domain thì URL được ký, và link ảnh CKEditor lưu trong bài sẽ chết sau 1 giờ.
        result = load_settings(PROD, "1", USE_S3="True", AWS_STORAGE_BUCKET_NAME="media", AWS_S3_CUSTOM_DOMAIN="")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("AWS_S3_CUSTOM_DOMAIN", result.stderr)
