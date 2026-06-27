from django.test import TestCase

from .forms import ProfileForm, QuestBoardRegistrationForm


class ProfileFormTests(TestCase):
    def test_registration_form_includes_nickname(self):
        form = QuestBoardRegistrationForm()

        self.assertIn("nickname", form.fields)

    def test_profile_form_includes_nickname(self):
        form = ProfileForm()

        self.assertIn("nickname", form.fields)
