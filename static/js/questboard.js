document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("input[readonly]").forEach((input) => {
    input.addEventListener("focus", () => input.select());
  });
});
