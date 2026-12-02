from django.core.checks import Error, Warning
from django.core.checks.registry import registry
from django.test import SimpleTestCase, override_settings

from ..checks import (
    check_admins_configured,
    check_debug_email,
    check_secret_key,
    check_sender_addresses,
    check_site_url,
)
from ..envparse import parse_admins

DEPLOY_CHECKS = {check_site_url, check_secret_key, check_admins_configured, check_debug_email, check_sender_addresses}


class DeploymentCheckRegistrationTests(SimpleTestCase):
    """These must stay deployment-only.

    Django's test runner forces DEBUG=False, so a check registered as an
    ordinary one would fire during every test run and abort the suite.
    """

    def test_checks_do_not_run_outside_deployment(self):
        ordinary = set(registry.get_checks(include_deployment_checks=False))

        self.assertEqual(DEPLOY_CHECKS & ordinary, set())

    def test_checks_run_under_deploy(self):
        deployment = set(registry.get_checks(include_deployment_checks=True))

        self.assertEqual(DEPLOY_CHECKS - deployment, set())


class SiteUrlCheckTests(SimpleTestCase):
    @override_settings(SITE_URL="https://questboard.example")
    def test_configured_site_url_passes(self):
        self.assertEqual(check_site_url(None), [])

    @override_settings(SITE_URL="")
    def test_missing_site_url_is_an_error(self):
        messages = check_site_url(None)

        self.assertEqual(len(messages), 1)
        self.assertIsInstance(messages[0], Error)
        self.assertEqual(messages[0].id, "base.E001")


class SecretKeyCheckTests(SimpleTestCase):
    @override_settings(SECRET_KEY="a-real-secret-key-with-enough-entropy-to-be-useful")
    def test_real_secret_key_passes(self):
        self.assertEqual(check_secret_key(None), [])

    @override_settings(SECRET_KEY="django-insecure-dev-only-change-me")
    def test_placeholder_secret_key_is_an_error(self):
        messages = check_secret_key(None)

        self.assertEqual(len(messages), 1)
        self.assertIsInstance(messages[0], Error)
        self.assertEqual(messages[0].id, "base.E002")


class AdminsCheckTests(SimpleTestCase):
    @override_settings(ADMINS=[("Ops", "ops@example.org")])
    def test_configured_admins_pass(self):
        self.assertEqual(check_admins_configured(None), [])

    @override_settings(ADMINS=[])
    def test_empty_admins_is_a_warning(self):
        messages = check_admins_configured(None)

        self.assertEqual(len(messages), 1)
        self.assertIsInstance(messages[0], Warning)
        self.assertEqual(messages[0].id, "base.W001")


class DebugEmailCheckTests(SimpleTestCase):
    @override_settings(DEBUG_EMAIL=False)
    def test_debug_email_off_passes(self):
        self.assertEqual(check_debug_email(None), [])

    @override_settings(DEBUG_EMAIL=True)
    def test_debug_email_on_is_a_warning(self):
        messages = check_debug_email(None)

        self.assertEqual(len(messages), 1)
        self.assertIsInstance(messages[0], Warning)
        self.assertEqual(messages[0].id, "base.W002")


class SenderAddressCheckTests(SimpleTestCase):
    @override_settings(
        DEFAULT_FROM_EMAIL="QuestBoard <noreply@example.org>",
        SERVER_EMAIL="errors@example.org",
    )
    def test_named_and_bare_addresses_pass(self):
        self.assertEqual(check_sender_addresses(None), [])

    @override_settings(
        DEFAULT_FROM_EMAIL='"QuestBoard <noreply@example.org>"',
        SERVER_EMAIL="QuestBoard <noreply@example.org>",
    )
    def test_quoted_env_file_value_is_an_error(self):
        messages = check_sender_addresses(None)

        self.assertEqual(len(messages), 1)
        self.assertIsInstance(messages[0], Error)
        self.assertEqual(messages[0].id, "base.E003")
        self.assertIn("DEFAULT_FROM_EMAIL", messages[0].msg)


class ParseAdminsTests(SimpleTestCase):
    def test_parses_name_and_address(self):
        self.assertEqual(
            parse_admins(["Sven <sven@example.org>", "Ops <ops@example.org>"]),
            [("Sven", "sven@example.org"), ("Ops", "ops@example.org")],
        )

    def test_accepts_a_bare_address(self):
        self.assertEqual(parse_admins(["ops@example.org"]), [("", "ops@example.org")])

    def test_keeps_multi_word_names_intact(self):
        self.assertEqual(
            parse_admins(["Ops On Call <ops@example.org>"]),
            [("Ops On Call", "ops@example.org")],
        )

    def test_tolerates_surrounding_whitespace(self):
        self.assertEqual(
            parse_admins(["  Sven   <sven@example.org>  "]),
            [("Sven", "sven@example.org")],
        )

    def test_drops_entries_without_an_address(self):
        self.assertEqual(parse_admins(["", "   ", "<>"]), [])

    def test_no_entries_disables_admin_mail(self):
        self.assertEqual(parse_admins([]), [])
