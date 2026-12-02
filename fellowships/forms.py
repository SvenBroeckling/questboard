from django import forms

from .models import Fellowship, FellowshipInvitation, FellowshipMembership


class FellowshipForm(forms.ModelForm):
    class Meta:
        model = Fellowship
        fields = ["name", "description", "image", "is_public"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "image": forms.ClearableFileInput(attrs={"accept": "image/*"}),
        }


class FellowshipImageForm(forms.ModelForm):
    class Meta:
        model = Fellowship
        fields = ["image"]
        widgets = {"image": forms.ClearableFileInput(attrs={"accept": "image/*"})}


class FellowshipVisibilityForm(forms.ModelForm):
    class Meta:
        model = Fellowship
        fields = ["is_public"]


class FellowshipDiscordForm(forms.ModelForm):
    class Meta:
        model = Fellowship
        fields = ["discord_webhook", "poll_links_admit_members"]
        widgets = {"discord_webhook": forms.URLInput(attrs={"autocomplete": "off"})}


class FellowshipMembershipTypeForm(forms.ModelForm):
    class Meta:
        model = FellowshipMembership
        fields = ["membership_type"]


class EmailInvitationForm(forms.ModelForm):
    class Meta:
        model = FellowshipInvitation
        fields = ["email"]

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()
