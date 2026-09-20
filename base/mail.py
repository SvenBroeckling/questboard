from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string


def send_templated_mail(
    template_base,
    context,
    recipients,
    *,
    from_email=None,
    fail_silently=False,
    attachments=(),
):
    """Render and send one multipart mail from a template triplet.

    ``template_base`` names three templates: ``<base>_subject.txt``,
    ``<base>.txt`` and ``<base>.html``. Recipients each get their own message,
    so addresses are never disclosed to one another.

    Returns the number of messages accepted for delivery.
    """
    recipients = [recipient for recipient in recipients if recipient]
    if not recipients:
        return 0

    subject = render_to_string(f"{template_base}_subject.txt", context).strip()
    body = render_to_string(f"{template_base}.txt", context)
    html_body = render_to_string(f"{template_base}.html", context)

    sent = 0
    for recipient in recipients:
        message = EmailMultiAlternatives(
            subject,
            body,
            from_email or settings.DEFAULT_FROM_EMAIL,
            [recipient],
        )
        message.attach_alternative(html_body, "text/html")
        for attachment in attachments:
            message.attach(attachment)
        sent += message.send(fail_silently=fail_silently)
    return sent
