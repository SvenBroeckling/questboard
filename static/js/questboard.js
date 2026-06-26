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
});
