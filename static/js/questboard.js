document.addEventListener("DOMContentLoaded", () => {
  const themeToggle = document.querySelector("[data-theme-toggle]");
  const themeIcon = document.querySelector("[data-theme-icon]");
  const themeColor = document.querySelector('meta[name="theme-color"]');
  const applyTheme = (theme) => {
    document.documentElement.dataset.theme = theme;
    themeToggle?.setAttribute("aria-pressed", String(theme === "dark"));
    themeToggle?.setAttribute(
      "aria-label",
      theme === "dark" ? themeToggle.dataset.lightLabel : themeToggle.dataset.darkLabel,
    );
    if (themeIcon) {
      themeIcon.textContent = theme === "dark" ? "☀" : "☾";
    }
    if (themeColor) {
      themeColor.content = theme === "dark" ? "#18201c" : "#f2ead8";
    }
  };

  applyTheme(document.documentElement.dataset.theme || "light");
  themeToggle?.addEventListener("click", () => {
    const nextTheme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    localStorage.setItem("qb-theme", nextTheme);
    applyTheme(nextTheme);
  });

  document.querySelectorAll("input[readonly]").forEach((input) => {
    input.addEventListener("focus", () => input.select());
  });

  document.querySelectorAll("[data-copy-target], [data-copy-value]").forEach((button) => {
    const originalText = button.textContent;
    button.addEventListener("click", async () => {
      const target = document.getElementById(button.dataset.copyTarget);
      const value = button.dataset.copyValue || target?.value;
      if (!value) {
        return;
      }
      target?.select();
      try {
        await navigator.clipboard.writeText(value);
      } catch {
        if (!target) {
          return;
        }
        document.execCommand("copy");
      }
      button.textContent = button.dataset.copyDoneText || "Copied";
      window.setTimeout(() => {
        button.textContent = originalText;
      }, 2000);
    });
  });

  // RPG preference search dropdowns: close with Escape or an outside click.
  // Delegated listeners keep working after HTMX swaps the results or cards.
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") {
      return;
    }
    const searchInput = event.target.closest?.(".qb-rpg-search input[type='search']");
    const combobox = searchInput?.closest(".qb-rpg-combobox");
    const results = combobox?.querySelector(".qb-rpg-results");
    if (results && results.innerHTML.trim() !== "") {
      results.innerHTML = "";
      // Keep the browser's native Escape-to-clear from re-triggering a search.
      event.preventDefault();
    }
  });

  document.addEventListener("click", (event) => {
    document.querySelectorAll(".qb-rpg-combobox").forEach((combobox) => {
      const results = combobox.querySelector(".qb-rpg-results");
      if (results && results.innerHTML.trim() !== "" && !combobox.contains(event.target)) {
        results.innerHTML = "";
      }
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

  const calendar = document.querySelector("[data-fellowship-calendar]");
  const calendarEditToggle = document.querySelector("[data-calendar-edit-toggle]");
  const calendarModeDescription = document.querySelector("[data-calendar-mode-description]");
  if (calendar) {
    let isEditing = false;
    let activePopover = null;
    const closePopover = () => {
      activePopover?.dispose();
      activePopover = null;
    };
    const csrfToken = document.cookie.split(";").map((item) => item.trim()).find((item) => item.startsWith("csrftoken="))?.split("=")[1];
    const availabilityMarkerStacks = (count) => {
      const slotCount = Math.min(count, 3);
      if (!slotCount) return [];
      const baseCount = Math.floor(count / slotCount);
      return Array.from({ length: slotCount }, (_, index) => baseCount + (index < count % slotCount ? 1 : 0));
    };
    calendar.querySelectorAll("[data-calendar-day]").forEach((day) => {
      day.addEventListener("click", async () => {
        if (!isEditing) {
          closePopover();
          const template = document.getElementById(day.dataset.popoverTemplate);
          if (!template || !window.bootstrap) return;
          activePopover = new bootstrap.Popover(day, {
            container: "body", content: template.innerHTML, html: true, placement: "auto", title: day.dataset.label,
            trigger: "manual", sanitize: false,
          });
          activePopover.show();
          return;
        }
        closePopover();
        day.disabled = true;
        try {
          const response = await fetch(calendar.dataset.toggleUrl, {
            method: "POST",
            headers: { "Content-Type": "application/x-www-form-urlencoded", "X-CSRFToken": decodeURIComponent(csrfToken || "") },
            body: new URLSearchParams({ date: day.dataset.date }),
          });
          if (!response.ok) throw new Error("Availability update failed");
          const result = await response.json();
          day.dataset.availabilityCount = result.count;
          day.classList.toggle("qb-calendar-day--own-availability", result.available);
          day.classList.toggle("qb-calendar-day--available", result.count > 0);
          day.classList.toggle("qb-calendar-day--all-available", result.count > 0 && result.count === Number(day.dataset.memberCount));
          day.setAttribute("aria-pressed", String(result.available));
          const availabilityDots = day.querySelector(".qb-calendar-availability-dots");
          availabilityDots.replaceChildren(...availabilityMarkerStacks(result.count).map((stackCount) => {
            const dot = document.createElement("span");
            dot.className = `qb-calendar-availability-marker qb-calendar-availability-marker--${stackCount}`;
            return dot;
          }));
        } catch {
          day.classList.add("qb-calendar-day--error");
        } finally {
          day.disabled = false;
        }
      });
    });
    document.addEventListener("click", (event) => {
      if (!event.target.closest(".popover") && !event.target.closest("[data-calendar-day]")) closePopover();
    });
    calendarEditToggle?.addEventListener("click", () => {
      isEditing = !isEditing;
      closePopover();
      calendar.classList.toggle("qb-calendar-editing", isEditing);
      calendarEditToggle.textContent = isEditing ? calendarEditToggle.dataset.editLabel : calendarEditToggle.dataset.viewLabel;
      calendarEditToggle.setAttribute("aria-pressed", String(isEditing));
      calendarModeDescription.textContent = isEditing ? calendarEditToggle.dataset.editDescription : calendarEditToggle.dataset.viewDescription;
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

  const selectAllDateSuggestions = document.querySelector("[data-select-all-date-suggestions]");
  const dateSuggestionCheckboxes = Array.from(document.querySelectorAll('input[name="date_suggestions"]'));
  if (selectAllDateSuggestions && dateSuggestionCheckboxes.length > 0) {
    const syncSelectAllDateSuggestions = () => {
      const checkedCount = dateSuggestionCheckboxes.filter((checkbox) => checkbox.checked).length;
      selectAllDateSuggestions.checked = checkedCount === dateSuggestionCheckboxes.length;
      selectAllDateSuggestions.indeterminate = checkedCount > 0 && checkedCount < dateSuggestionCheckboxes.length;
    };

    selectAllDateSuggestions.addEventListener("change", () => {
      dateSuggestionCheckboxes.forEach((checkbox) => {
        checkbox.checked = selectAllDateSuggestions.checked;
      });
      syncSelectAllDateSuggestions();
    });

    dateSuggestionCheckboxes.forEach((checkbox) => {
      checkbox.addEventListener("change", syncSelectAllDateSuggestions);
    });
    syncSelectAllDateSuggestions();
  }

  const suggestionRows = document.querySelector("[data-suggestion-rows]");
  const suggestionTemplate = document.getElementById("date-suggestion-template");
  const addSuggestionButton = document.querySelector("[data-add-suggestion]");
  const totalSuggestionForms = document.getElementById("id_suggestions-TOTAL_FORMS");
  const applySeriesButton = document.querySelector("[data-apply-series]");
  const seriesStart = document.querySelector("[data-series-start]");
  const seriesEnd = document.querySelector("[data-series-end]");
  const seriesPattern = document.querySelector("[data-series-pattern]");
  const seriesWeekday = document.querySelector("[data-series-weekday]");
  const seriesTime = document.querySelector("[data-series-time]");
  const seriesError = document.querySelector("[data-series-error]");

  const formatDateValue = (date) => {
    const year = date.getFullYear();
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
  };

  const parseDateValue = (value) => {
    if (!value) {
      return null;
    }
    const [year, month, day] = value.split("-").map((part) => Number.parseInt(part, 10));
    if (!year || !month || !day) {
      return null;
    }
    return new Date(year, month - 1, day);
  };

  const addDays = (date, days) => {
    const nextDate = new Date(date);
    nextDate.setDate(nextDate.getDate() + days);
    return nextDate;
  };

  const renumberSuggestionRows = () => {
    if (!suggestionRows || !totalSuggestionForms) {
      return;
    }
    suggestionRows.querySelectorAll("[data-suggestion-row]").forEach((row, index) => {
      row.querySelectorAll("input, label").forEach((element) => {
        ["name", "id", "for"].forEach((attribute) => {
          const value = element.getAttribute(attribute);
          if (value) {
            element.setAttribute(attribute, value.replace(/suggestions-\d+-/g, `suggestions-${index}-`));
          }
        });
      });
    });
    totalSuggestionForms.value = suggestionRows.querySelectorAll("[data-suggestion-row]").length;
  };

  const addSuggestionRow = () => {
    if (!suggestionRows || !suggestionTemplate || !totalSuggestionForms) {
      return null;
    }
    const emptyRow = Array.from(suggestionRows.querySelectorAll("[data-suggestion-row]")).find((row) => {
      const dateInput = row.querySelector('input[name$="-date"]');
      const timeInput = row.querySelector('input[name$="-time"]');
      return dateInput && timeInput && !dateInput.value && !timeInput.value;
    });
    if (emptyRow) {
      return emptyRow;
    }
    const index = Number.parseInt(totalSuggestionForms.value, 10);
    const html = suggestionTemplate.innerHTML.replaceAll("__prefix__", index);
    suggestionRows.insertAdjacentHTML("beforeend", html);
    totalSuggestionForms.value = index + 1;
    return suggestionRows.querySelector("[data-suggestion-row]:last-child");
  };

  const setSuggestionRow = (row, date, time) => {
    if (!row) {
      return;
    }
    const dateInput = row.querySelector('input[name$="-date"]');
    const timeInput = row.querySelector('input[name$="-time"]');
    if (dateInput) {
      dateInput.value = date;
    }
    if (timeInput) {
      timeInput.value = time || "";
    }
  };

  const buildSeriesDates = (start, end, pattern, weekday) => {
    const dates = [];
    let current = new Date(start);
    while (current <= end) {
      if (pattern === "daily") {
        dates.push(new Date(current));
        current = addDays(current, 1);
      } else if (pattern === "every_second_day") {
        dates.push(new Date(current));
        current = addDays(current, 2);
      } else if (pattern === "weekend_days") {
        if ([5, 6].includes(current.getDay())) {
          dates.push(new Date(current));
        }
        current = addDays(current, 1);
      } else {
        if (current.getDay() === weekday) {
          dates.push(new Date(current));
          current = addDays(current, pattern === "every_second_week_weekday" ? 14 : 7);
        } else {
          current = addDays(current, 1);
        }
      }
    }
    return dates;
  };

  const showSeriesError = (message) => {
    if (!seriesError) {
      return;
    }
    seriesError.textContent = message;
    seriesError.classList.remove("d-none");
    seriesError.focus();
  };

  const clearSeriesError = () => {
    if (!seriesError) {
      return;
    }
    seriesError.textContent = "";
    seriesError.classList.add("d-none");
  };

  if (suggestionRows && suggestionTemplate && addSuggestionButton && totalSuggestionForms) {
    addSuggestionButton.addEventListener("click", () => {
      const row = addSuggestionRow();
      row?.querySelector('input[name$="-date"]')?.focus();
    });

    suggestionRows.addEventListener("click", (event) => {
      const removeButton = event.target.closest("[data-remove-suggestion]");
      if (!removeButton) {
        return;
      }
      const row = removeButton.closest("[data-suggestion-row]");
      if (row && suggestionRows.querySelectorAll("[data-suggestion-row]").length > 1) {
        row.remove();
        renumberSuggestionRows();
      }
    });

    if (applySeriesButton && seriesStart && seriesEnd && seriesPattern && seriesWeekday) {
      applySeriesButton.addEventListener("click", () => {
        clearSeriesError();
        const start = parseDateValue(seriesStart.value);
        const end = parseDateValue(seriesEnd.value);
        if (!start || !end) {
          showSeriesError(applySeriesButton.dataset.missingDatesError || "Choose a start and end date.");
          return;
        }
        if (start > end) {
          showSeriesError(applySeriesButton.dataset.invalidRangeError || "The end date must be after the start date.");
          return;
        }
        const dates = buildSeriesDates(
          start,
          end,
          seriesPattern.value,
          Number.parseInt(seriesWeekday.value, 10),
        );
        if (dates.length === 0) {
          showSeriesError(applySeriesButton.dataset.emptySeriesError || "No dates match this series.");
          return;
        }
        dates.forEach((date) => {
          setSuggestionRow(addSuggestionRow(), formatDateValue(date), seriesTime ? seriesTime.value : "");
        });
        const modalElement = document.getElementById("dateSeriesModal");
        if (modalElement && window.bootstrap) {
          bootstrap.Modal.getOrCreateInstance(modalElement).hide();
        }
      });
    }
  }
});
