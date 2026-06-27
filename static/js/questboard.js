document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("input[readonly]").forEach((input) => {
    input.addEventListener("focus", () => input.select());
  });

  document.querySelectorAll("[data-copy-target]").forEach((button) => {
    const originalText = button.textContent;
    button.addEventListener("click", async () => {
      const target = document.getElementById(button.dataset.copyTarget);
      if (!target) {
        return;
      }
      target.select();
      try {
        await navigator.clipboard.writeText(target.value);
      } catch {
        document.execCommand("copy");
      }
      button.textContent = button.dataset.copyDoneText || "Copied";
      window.setTimeout(() => {
        button.textContent = originalText;
      }, 1600);
    });
  });

  const notificationToggle = document.getElementById("id_notifications_enabled");
  const notificationEmail = document.getElementById("notification-email-collapse");
  if (notificationToggle && notificationEmail && window.bootstrap) {
    const collapse = bootstrap.Collapse.getOrCreateInstance(notificationEmail, { toggle: false });
    notificationToggle.addEventListener("change", () => {
      if (notificationToggle.checked) {
        collapse.show();
      } else {
        collapse.hide();
      }
    });
  }

  const discordToggle = document.getElementById("id_post_to_discord");
  const discordSettings = document.getElementById("discord-settings-collapse");
  if (discordToggle && discordSettings && window.bootstrap) {
    const collapse = bootstrap.Collapse.getOrCreateInstance(discordSettings, { toggle: false });
    discordToggle.addEventListener("change", () => {
      if (discordToggle.checked) {
        collapse.show();
      } else {
        collapse.hide();
      }
    });
  }
});
